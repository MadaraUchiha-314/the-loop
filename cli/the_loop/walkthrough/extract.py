"""Turn one pull request's change into the walkthrough model.

The model is plain data with sorted keys and no timestamp, so the same code
gives the same bytes (requirement 1.8). It keeps the hierarchy the page shows:
pull request, module (one file), then that module's declarations or settings
in source order.
"""

from __future__ import annotations

import difflib
from dataclasses import replace
import hashlib
import os
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .. import redact
from . import highlight, parser, settings
from .declarations import (
    CALLABLE_KINDS,
    CONTAINER_KINDS,
    Declaration,
    body_hash,
    extract,
    LOOSE_REASON,
    loose_statements,
)
from .edges import (
    MAX_USERS,
    RepoIndex,
    is_fixture_path,
    is_test_data_path,
    is_test_path,
)
from .gitio import ChangedFile, Git, plain, shown

__all__ = ["MODEL_SCHEMA", "code_digest", "extract_model", "is_code_path"]

MODEL_SCHEMA = 2
_MAX_PARSE_BYTES = 1_000_000
_KEY_MASK = "<redacted:private-key>"
#: The most diff lines of one file the model keeps; the rest is counted.
_MAX_DIFF_LINES = 4000

#: Changed files of these types are prose or pictures, never code.
_NOT_CODE = {
    ".md", ".mdx", ".rst", ".txt", ".adoc",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".pdf",
}  # fmt: skip


def is_code_path(path: str, exclude: Sequence[str] = ()) -> bool:
    """Whether a changed file counts as code for the walkthrough."""
    normal = path.replace("\\", "/")
    for prefix in exclude:
        prefix = prefix.strip("/")
        if prefix and (normal == prefix or normal.startswith(prefix + "/")):
            return False
    return os.path.splitext(normal)[1].lower() not in _NOT_CODE


def code_digest(files: Sequence[ChangedFile], exclude: Sequence[str] = ()) -> str:
    """One hash over the path and content of every changed code file.

    Files under ``exclude`` (the work item's spec folder) are left out, so
    committing the page does not change the digest.
    """
    digest = hashlib.sha256()
    for file in sorted(files, key=lambda f: f.path):
        if not is_code_path(file.path, exclude):
            continue
        digest.update(file.path.encode("utf-8", "surrogateescape"))
        digest.update(b"\0")
        digest.update((file.head_blob or "removed").encode())
        digest.update(b"\n")
    return "sha256:" + digest.hexdigest()


def _diff_lines(old: Optional[str], new: Optional[str]) -> List[str]:
    """A whole-body diff: one line each, prefixed ``+``, ``-`` or a space."""
    before = old.splitlines() if old is not None else []
    after = new.splitlines() if new is not None else []
    if old is None:
        return ["+" + line for line in after]
    if new is None:
        return ["-" + line for line in before]
    lines = []
    for line in difflib.ndiff(before, after):
        if line[:1] in "+- ":
            lines.append(line[0] + line[2:])
    return lines


def _file_diff(
    git: Git,
    base: str,
    head: str,
    path: str,
    old: Optional[bytes],
    new: Optional[bytes],
    language: Optional[str],
    data_format: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """The diff of one file as hunks with the marks that colour each line.

    Returns the hunks and how many lines were left out over the limit.
    """
    hunks: List[Dict[str, Any]] = []
    left, more = _MAX_DIFF_LINES, 0
    for old_start, new_start, lines in git.file_hunks(base, head, path):
        if len(lines) > left:
            more += len(lines) - left
            lines = lines[:left]
        left -= len(lines)
        if lines:
            hunks.append({"oldStart": old_start, "newStart": new_start, "lines": lines})
    wanted_old: List[int] = []
    wanted_new: List[int] = []
    numbered: List[List[Tuple[str, int]]] = []
    for hunk in hunks:
        old_at, new_at = hunk["oldStart"], hunk["newStart"]
        rows = []
        for line in hunk["lines"]:
            if line[:1] == "-":
                rows.append(("old", old_at))
                wanted_old.append(old_at)
                old_at += 1
            else:
                rows.append(("new", new_at))
                wanted_new.append(new_at)
                new_at += 1
                if line[:1] == " ":
                    old_at += 1
        numbered.append(rows)
    marks: Dict[str, Dict[int, List[int]]] = {"old": {}, "new": {}}
    if data_format is None:
        marks = {
            "old": highlight.code_marks(old, language, wanted_old),
            "new": highlight.code_marks(new, language, wanted_new),
        }
    # A hunk may show the middle of a private key without the line that opens
    # it, and then nothing in the hunk says it is a key. The whole file does.
    keys = {
        side: redact.private_key_lines(source.decode("utf-8", "replace"))
        if source
        else []
        for side, source in (("old", old), ("new", new))
    }
    for hunk, rows in zip(hunks, numbered):
        if data_format is None:
            found = [list(marks[side].get(number, [])) for side, number in rows]
        else:
            found = highlight.data_marks(
                [line[1:] for line in hunk["lines"]], data_format
            )
        for at, (side, number) in enumerate(rows):
            if any(first <= number <= last for first, last in keys[side]):
                hunk["lines"][at] = hunk["lines"][at][:1] + _KEY_MASK
                found[at] = []
        hunk["marks"] = found
    return hunks, more


def _unparsed(source: Optional[bytes]) -> Optional[str]:
    if source is None:
        return None
    if b"\0" in source[:8000]:
        return "binary file"
    if len(source) > _MAX_PARSE_BYTES:
        return "file too large to parse"
    return None


def _user_entry(ref, certainty: str, changed_ids: Set[str]) -> Dict[str, Any]:
    owner = ref.owner
    entry: Dict[str, Any] = {
        "name": owner.qualname if owner is not None else "(module level)",
        "file": ref.path,
        "line": ref.line,
        "certainty": certainty,
    }
    if owner is not None and owner.id in changed_ids:
        entry["id"] = owner.id
    return entry


def _explained_hash(decl: Declaration, siblings: Iterable[Declaration]) -> str:
    """The hash an explanation of ``decl`` is tied to.

    A class is explained once, and each of its members has its own card and its
    own explanation. So the hash of a container covers its own lines only: its
    header, its doc comment and whatever in its body is not a declaration.
    Otherwise every push that touches one method would ask for the words about
    the whole class again.
    """
    if decl.kind not in CONTAINER_KINDS:
        return decl.hash
    inside = sorted(
        (d.start_byte, d.end_byte)
        for d in siblings
        if d is not decl
        and d.start_byte >= decl.start_byte
        and d.end_byte <= decl.end_byte
        and (d.start_byte, d.end_byte) != (decl.start_byte, decl.end_byte)
    )
    raw = decl.text.encode("utf-8")
    if not inside or len(raw) != decl.end_byte - decl.start_byte:
        # No member, or text that was not valid UTF-8 and so has other offsets.
        return decl.hash
    # Members are cut out by position, not by line: a class's own code on a
    # line it shares with a member stays in the hash.
    own, at = [], decl.start_byte
    for start, end in inside:
        if start > at:
            own.append(raw[at - decl.start_byte : start - decl.start_byte])
        at = max(at, end)
    own.append(raw[at - decl.start_byte :])
    text = b"\n".join(own).decode("utf-8", "replace")
    # Blank lines only separate members: a new method must not change the hash.
    return body_hash("\n".join(line for line in text.split("\n") if line.strip()))


def _outside(
    hunks: Sequence[Tuple[int, int, int, int]],
    loose_old: Sequence[Tuple[int, int]],
    loose_new: Sequence[Tuple[int, int]],
    last_line: int,
) -> List[Tuple[int, int]]:
    """The changed lines that are in a statement no declaration holds.

    A file with a changed function can also change code at module level. Those
    lines have no card, so the file is listed with them.
    """

    def hit(first: int, count: int, loose: Sequence[Tuple[int, int]]) -> List[int]:
        return [
            n
            for n in range(first, first + count)
            if any(start <= n <= end for start, end in loose)
        ]

    found: List[int] = []
    for old_start, old_count, new_start, new_count in hunks:
        added = hit(new_start, new_count, loose_new)
        found.extend(added)
        # Removed code has no line at the head: it is shown at the line it left.
        if not added and hit(old_start, old_count, loose_old):
            found.append(max(1, min(new_start, last_line)))
    ranges: List[Tuple[int, int]] = []
    for number in sorted(set(found)):
        if ranges and number == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], number)
        else:
            ranges.append((number, number))
    return ranges


def _pair(
    before: Sequence[Declaration], after: Sequence[Declaration]
) -> Tuple[Dict[str, Declaration], List[Declaration]]:
    """Which old declaration each new one continues, and the old ones that ended.

    A name is normally declared once, and the id pairs the two versions. A name
    declared twice (a property's getter and setter, an overload) has ids that
    only count: remove the first and the second takes its id. So among
    declarations that share a name and kind, the ones with unchanged text are
    paired first, and only the rest by their order.
    """
    groups: Dict[Tuple[str, str], Tuple[List[Declaration], List[Declaration]]] = {}
    for decl in before:
        groups.setdefault((decl.qualname, decl.kind), ([], []))[0].append(decl)
    for decl in after:
        groups.setdefault((decl.qualname, decl.kind), ([], []))[1].append(decl)
    previous_of: Dict[str, Declaration] = {}
    removed: List[Declaration] = []
    taken = {d.id for d in after}
    for olds, news in groups.values():
        by_text: Dict[str, List[Declaration]] = {}
        for old in reversed(olds):
            by_text.setdefault(old.text, []).append(old)
        matched: Set[int] = set()
        left_new = []
        for new in news:
            same = by_text.get(new.text)
            if same:
                # The earliest old one with this text that is still free.
                old = same.pop()
                previous_of[new.id] = old
                matched.add(id(old))
            else:
                left_new.append(new)
        left_old = [o for o in olds if id(o) not in matched]
        for new, old in zip(left_new, left_old):
            previous_of[new.id] = old
        for old in left_old[len(left_new) :]:
            # An ended declaration keeps its id unless a new one now has it.
            ordinal = old.ordinal
            while replace(old, ordinal=ordinal).id in taken:
                ordinal += 1
            ended = replace(old, ordinal=ordinal)
            taken.add(ended.id)
            removed.append(ended)
    removed.sort(key=lambda d: (d.start_byte, d.id))
    return previous_of, removed


def extract_model(
    git: Git,
    base: str,
    head: str,
    *,
    exclude: Sequence[str] = (),
    pull_request: Optional[Dict[str, Any]] = None,
    template_version: int = 1,
) -> Dict[str, Any]:
    """The model of the change between two commits of one repository."""
    changed = [f for f in git.changed(base, head)]
    code = [f for f in changed if is_code_path(f.path, exclude) and plain(f.path)]
    unnamed = [f for f in changed if not plain(f.path)]

    specs = []
    for file in code:
        if file.base_blob:
            specs.append(file.base_blob)
        if file.head_blob:
            specs.append(file.head_blob)
    blobs = git.blobs(sorted(set(specs)))

    def content(blob: Optional[str]) -> Optional[bytes]:
        return blobs.get(blob) if blob else None

    index = RepoIndex(git, head)
    modules: List[Dict[str, Any]] = []
    tests: List[Dict[str, Any]] = []
    other: List[Dict[str, Any]] = [
        {
            "path": shown(f.path),
            "change": f.status,
            "reason": "file name is not plain text",
            "ranges": [],
        }
        for f in unnamed
    ]
    head_decls: Dict[str, Declaration] = {}  # id -> declaration at the head
    changed_decls: List[Tuple[Declaration, str, Optional[Declaration]]] = []
    entries: Dict[str, Dict[str, Any]] = {}

    def list_other(file: ChangedFile, reason: str) -> None:
        ranges = (
            [] if file.head_blob is None else git.changed_ranges(base, head, file.path)
        )
        other.append(
            {
                "path": file.path,
                "change": file.status,
                "reason": reason,
                "ranges": [list(r) for r in ranges],
            }
        )

    for file in code:
        old, new = content(file.base_blob), content(file.head_blob)
        language = parser.language_for(file.path)
        skip = (
            settings.listed_only(file.path)
            or ("test fixture" if is_fixture_path(file.path) else None)
            or ("test data" if is_test_data_path(file.path) else None)
            or _unparsed(old)
            or _unparsed(new)
        )
        if skip:
            list_other(file, skip)
            continue
        if language is None:
            if settings.format_for(file.path) is None:
                list_other(file, "no extractor for this file type")
                continue
            try:
                found = settings.diff_settings(file.path, old, new)
            except settings.ParseFailure:
                list_other(file, "could not be parsed as data")
                continue
            except (TypeError, ValueError, RecursionError):
                # Data the comparison cannot walk (a value of an unusual type,
                # nesting too deep). The file is still listed, never dropped,
                # and one odd file never stops the whole build.
                list_other(file, "could not be compared as data")
                continue
            if found:
                data_format = settings.format_for(file.path)
                diff, more = _file_diff(
                    git, base, head, file.path, old, new, None, data_format
                )
                modules.append(
                    {
                        "path": file.path,
                        "language": data_format,
                        "change": file.status,
                        "declarations": [],
                        "settings": found,
                        "diff": diff,
                        "diffMore": more,
                    }
                )
            elif old != new:
                # A comment or a layout change: no setting to explain, but the
                # file did change and the reviewer is told so.
                list_other(file, "no setting changed")
            continue

        before_list = extract(file.path, old, language) if old is not None else []
        after_list = extract(file.path, new, language) if new is not None else []
        after = {d.id: d for d in after_list}
        previous_of, removed = _pair(before_list, after_list)
        if new is not None:
            index.preload({file.path: new})
        head_decls.update(after)
        rows: List[Tuple[Declaration, str, Optional[Declaration]]] = []
        for decl in after_list:
            previous = previous_of.get(decl.id)
            if previous is None:
                rows.append((decl, "added", None))
            elif previous.text != decl.text:
                rows.append((decl, "modified", previous))
        for previous in removed:
            rows.append((previous, "removed", previous))
        rows.sort(key=lambda r: (r[1] == "removed", r[0].start_byte, r[0].id))

        diff, more = _file_diff(git, base, head, file.path, old, new, language)
        if is_test_path(file.path):
            functions = [
                {"name": d.qualname, "change": change}
                for d, change, _ in rows
                if d.kind in CALLABLE_KINDS
            ]
            tests.append(
                {
                    "id": f"{file.path}::tests::test",
                    "path": file.path,
                    "language": language,
                    "change": file.status,
                    "hash": body_hash((new or b"").decode("utf-8", "replace")),
                    "functions": functions,
                    "covers": [],
                    "diff": diff,
                    "diffMore": more,
                }
            )
            continue
        if not rows:
            if file.status != "modified" or old != new:
                list_other(file, "no declaration changed")
            continue
        loose = (
            _outside(
                git.hunks(base, head, file.path),
                loose_statements(old, language, before_list) if old else [],
                loose_statements(new, language, after_list),
                new.count(b"\n") + 1,
            )
            if new is not None
            else []
        )
        if loose:
            other.append(
                {
                    "path": file.path,
                    "change": file.status,
                    "reason": LOOSE_REASON,
                    "ranges": [list(r) for r in loose],
                }
            )
        declarations = []
        for decl, change, previous in rows:
            changed_decls.append((decl, change, previous))
            entry: Dict[str, Any] = {
                "id": decl.id,
                "name": decl.name,
                "qualname": decl.qualname,
                "kind": decl.kind,
                "change": change,
                "visibility": decl.visibility,
                "signature": decl.signature,
                "hash": _explained_hash(
                    decl, before_list if change == "removed" else after_list
                ),
                "startLine": decl.start_line,
                "endLine": decl.end_line,
                "headLine": decl.head_line,
                "body": _diff_lines(
                    previous.text if previous is not None else None,
                    None if change == "removed" else decl.text,
                ),
                "usedBy": [],
                "usedByMore": 0,
                "uses": [],
                "tests": [],
                "members": [],
            }
            entries[decl.id] = entry
            declarations.append(entry)
        modules.append(
            {
                "path": file.path,
                "language": language,
                "change": file.status,
                "declarations": declarations,
                "settings": [],
                "diff": diff,
                "diffMore": more,
            }
        )

    changed_ids = set(entries)
    for decl, _, _ in changed_decls:
        if decl.kind in CONTAINER_KINDS:
            prefix = decl.qualname + "."
            entries[decl.id]["members"] = sorted(
                d.id
                for d, _, _ in changed_decls
                if d.path == decl.path and d.qualname.startswith(prefix)
            )

    # Who uses each changed declaration, across the repository at the head.
    families: Dict[str, List[Declaration]] = {}
    for decl, _, _ in changed_decls:
        families.setdefault(parser.LANGUAGE_FAMILY[decl.language], []).append(decl)
    test_by_path = {t["path"]: t for t in tests}
    for family in sorted(families):
        users = index.users_of(families[family], family)
        for decl_id in sorted(users):
            entry = entries[decl_id]
            merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
            test_refs: Dict[Tuple[str, str], Dict[str, Any]] = {}
            for ref, certainty in users[decl_id]:
                item = _user_entry(ref, certainty, changed_ids)
                key = (item["file"], item["name"])
                bucket = test_refs if is_test_path(ref.path) else merged
                kept = bucket.get(key)
                if kept is None:
                    bucket[key] = item
                else:
                    kept["line"] = min(kept["line"], item["line"])
                    if certainty == "resolved":
                        kept["certainty"] = "resolved"
                if (
                    ref.path in test_by_path
                    and decl_id not in test_by_path[ref.path]["covers"]
                ):
                    test_by_path[ref.path]["covers"].append(decl_id)
            ordered = [merged[k] for k in sorted(merged)]
            entry["usedBy"] = ordered[:MAX_USERS]
            entry["usedByMore"] = max(0, len(ordered) - MAX_USERS)
            listed = [test_refs[k] for k in sorted(test_refs)]
            entry["tests"] = [
                {"name": t["name"], "file": t["file"], "line": t["line"]}
                for t in listed[:MAX_USERS]
            ]
            entry["testsMore"] = max(0, len(listed) - MAX_USERS)
    for test in tests:
        test["covers"].sort()

    # What each changed declaration calls or uses, one level deep.
    known: Dict[str, List[Declaration]] = {}
    for decl, change, _ in changed_decls:
        if change != "removed":
            known.setdefault(decl.name, []).append(decl)
    for decl, change, _ in changed_decls:
        if change == "removed" or decl.kind not in CALLABLE_KINDS + ("class", "struct"):
            continue
        uses = []
        for target, certainty in index.callees_of(decl, known):
            item: Dict[str, Any] = {
                "name": target.qualname,
                "file": target.path,
                "line": target.start_line,
                "certainty": certainty,
            }
            if target.id in changed_ids:
                item["id"] = target.id
            uses.append(item)
        uses.sort(key=lambda u: (u["file"], u["line"], u["name"]))
        entries[decl.id]["uses"] = uses

    modules.sort(key=lambda m: m["path"])
    tests.sort(key=lambda t: t["path"])
    other.sort(key=lambda o: o["path"])
    from .order import orders  # local: order imports nothing from here

    model: Dict[str, Any] = {
        "schema": MODEL_SCHEMA,
        "templateVersion": template_version,
        "pullRequest": pull_request or {},
        "base": base,
        "head": head,
        "codeDigest": code_digest(changed, exclude),
        "modules": modules,
        "tests": tests,
        "otherFiles": other,
    }
    model["order"] = orders(model)
    return model
