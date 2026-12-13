"""Read a repository through git objects, never through the working tree.

Every ref, range and path reaches git as an argument of an argv list; nothing
goes through a shell (design: command injection). Content is read from blobs
by the paths git itself reports, so a path in a note can never choose what is
read (design: path injection).
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = ["ChangedFile", "Git", "GitError", "plain", "shown"]


def plain(path: str) -> bool:
    """Whether a file name is text this package can carry.

    git allows any bytes in a name. The model is JSON, the page is UTF-8 and
    git is asked for several files one per line, so a name that is not valid
    UTF-8 or that holds a line break is listed and never read.
    """
    if "\n" in path or "\r" in path or "\0" in path:
        return False
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def shown(path: str) -> str:
    """A file name as text, with what cannot be shown replaced."""
    text = path.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    return " ".join(text.split())


_BOTH_RE = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
_HUNK_RE = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
_NULL_SHA = "0" * 40


class GitError(RuntimeError):
    """git refused, or the repository cannot answer."""


@dataclass(frozen=True)
class ChangedFile:
    path: str
    status: str  # "added" | "modified" | "removed"
    base_blob: Optional[str]
    head_blob: Optional[str]


class Git:
    def __init__(self, repo: str):
        self.repo = repo

    def run(
        self, *args: str, check: bool = True, stdin: Optional[bytes] = None
    ) -> bytes:
        try:
            done = subprocess.run(
                ["git", "-C", self.repo, *args],
                input=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
        except OSError as exc:
            raise GitError(f"git could not run: {exc}") from exc
        if check and done.returncode != 0:
            detail = done.stderr.decode("utf-8", "replace").strip().splitlines()
            raise GitError(detail[-1] if detail else f"git {args[0]} failed")
        return done.stdout

    def resolve(self, ref: str) -> str:
        """The commit id of ``ref``. A ref that looks like an option is refused."""
        if not ref or ref.startswith("-"):
            raise GitError(f"not a revision: {ref!r}")
        out = self.run(
            "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}"
        )
        return out.decode().strip()

    def merge_base(self, base: str, head: str) -> str:
        return self.run("merge-base", base, head).decode().strip()

    def toplevel(self) -> str:
        return self.run("rev-parse", "--show-toplevel").decode().strip()

    def changed(self, base: str, head: str) -> List[ChangedFile]:
        """Files that differ between two commits, renames shown as remove + add."""
        raw = self.run("diff", "--raw", "-z", "--no-renames", "--abbrev=40", base, head)
        parts = raw.split(b"\0")
        files = []
        for i in range(0, len(parts) - 1, 2):
            meta = parts[i].decode().split()
            path = parts[i + 1].decode("utf-8", "surrogateescape")
            if len(meta) < 5:
                continue
            old, new, letter = meta[2], meta[3], meta[4][:1]
            status = {"A": "added", "D": "removed"}.get(letter, "modified")
            files.append(
                ChangedFile(
                    path=path,
                    status=status,
                    base_blob=None if old == _NULL_SHA else old,
                    head_blob=None if new == _NULL_SHA else new,
                )
            )
        return sorted(files, key=lambda f: f.path)

    def blobs(self, specs: Sequence[str]) -> Dict[str, Optional[bytes]]:
        """Content of several objects in one git process. Missing -> ``None``."""
        result: Dict[str, Optional[bytes]] = {}
        if not specs:
            return result
        # One spec per line: a name with a line break cannot be asked for here.
        specs, odd = [s for s in specs if plain(s)], [s for s in specs if not plain(s)]
        result.update({spec: None for spec in odd})
        if not specs:
            return result
        out = self.run("cat-file", "--batch", stdin=("\n".join(specs) + "\n").encode())
        pos = 0
        for spec in specs:
            end = out.index(b"\n", pos)
            header = out[pos:end]
            pos = end + 1
            if header.endswith(b" missing") or header.endswith(b" ambiguous"):
                result[spec] = None
                continue
            size = int(header.rsplit(b" ", 1)[1])
            result[spec] = out[pos : pos + size]
            pos += size + 1
        return result

    def blob(self, spec: str) -> Optional[bytes]:
        return self.blobs([spec])[spec]

    def tree_paths(self, commit: str) -> List[str]:
        raw = self.run("ls-tree", "-r", "-z", "--name-only", commit)
        paths = [p.decode("utf-8", "surrogateescape") for p in raw.split(b"\0") if p]
        return [p for p in paths if plain(p)]

    def grep_files(
        self, commit: str, words: Iterable[str], extensions: Sequence[str]
    ) -> List[str]:
        """Paths at ``commit`` that contain any of ``words`` as a whole word."""
        found = set()
        words = sorted(set(words))
        globs = [f"*{ext}" for ext in extensions]
        for i in range(0, len(words), 200):
            args = ["grep", "-l", "-z", "-w", "-F"]
            for word in words[i : i + 200]:
                args += ["-e", word]
            args += [commit, "--", *globs]
            done = self.run(*args, check=False)
            for item in done.split(b"\0"):
                if item:
                    name = item.decode("utf-8", "surrogateescape").split(":", 1)[1]
                    if plain(name):
                        found.add(name)
        return sorted(found)

    def _diff_of(self, base: str, head: str, path: str, context: int = 0) -> bytes:
        # A file name is a name here, never a pattern: `a*.py` is one file.
        # Every choice git would take from the reader's own settings is given
        # here, so the same two commits give the same diff on every machine.
        return self.run(
            "--literal-pathspecs",
            "diff",
            f"-U{context}",
            "--inter-hunk-context=0",
            "--diff-algorithm=myers",
            "--indent-heuristic",
            "--no-renames",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            base,
            head,
            "--",
            path,
        )

    def file_hunks(
        self, base: str, head: str, path: str, context: int = 3
    ) -> List[Tuple[int, int, List[str]]]:
        """The diff of ``path``: each hunk as old start, new start and its lines.

        A line starts with ``+``, ``-`` or a space. The counts of a hunk's
        header say where it ends, so no line of the file can pass for a header.
        """
        lines = self._diff_of(base, head, path, context).split(b"\n")
        found: List[Tuple[int, int, List[str]]] = []
        at = 0
        while at < len(lines):
            header = _BOTH_RE.match(lines[at])
            at += 1
            if header is None:
                continue
            old_start, old_count, new_start, new_count = header.groups()
            old_left = int(old_count) if old_count else 1
            new_left = int(new_count) if new_count else 1
            body: List[str] = []
            while at < len(lines) and (old_left > 0 or new_left > 0):
                line = lines[at]
                at += 1
                mark = line[:1]
                if mark == b"\\":
                    continue  # "\ No newline at end of file"
                if mark == b"+":
                    new_left -= 1
                elif mark == b"-":
                    old_left -= 1
                else:
                    mark = b" "
                    old_left -= 1
                    new_left -= 1
                body.append(mark.decode() + line[1:].decode("utf-8", "replace"))
            found.append((int(old_start), int(new_start), body))
        return found

    def hunks(self, base: str, head: str, path: str) -> List[Tuple[int, int, int, int]]:
        """Each hunk of ``path`` as old start, old count, new start, new count."""
        raw = self._diff_of(base, head, path)
        return [
            (int(a), int(b) if b else 1, int(c), int(d) if d else 1)
            for a, b, c, d in _BOTH_RE.findall(raw)
        ]

    def changed_ranges(self, base: str, head: str, path: str) -> List[Tuple[int, int]]:
        """Line ranges of ``path`` at ``head`` that the change touches."""
        raw = self._diff_of(base, head, path)
        ranges = []
        for start, count in _HUNK_RE.findall(raw):
            n = int(count) if count else 1
            first = int(start)
            ranges.append((first, first + max(n, 1) - 1))
        return ranges
