"""Where a work item keeps its walkthrough, and which pull requests it has.

Read from the work item's spec folder only, so nothing here needs the network:
the pull requests come from ``work-item-state.json``, which the runtime writes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import strings
from .build import key_for, load_json
from .gitio import Git, GitError

__all__ = [
    "EVIDENCE_NAME",
    "PullRequest",
    "default_base",
    "foreign_key",
    "pull_requests",
    "read_evidence_links",
    "write_evidence",
]

EVIDENCE_NAME = "code-walkthrough.md"
_REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?/[A-Za-z0-9._-]+$")
_LINK_RE = re.compile(r"^\| `([^`|]+)` \|.*?\| (\S+) \| [^|]* \| [^|]* \|$")


@dataclass(frozen=True)
class PullRequest:
    number: int
    repository: str
    state: str
    foreign: bool  # not the repository the work item lives in
    ref: str = ""  # as the state file records it, e.g. github:owner/repo#12

    @property
    def key(self) -> str:
        stem = key_for(self.number)
        return f"{foreign_key(self.repository)}/{stem}" if self.foreign else stem


def foreign_key(repository: str) -> str:
    """``<owner>__<repo>``: the folder of a pull request in another repository.

    The name is validated, never cleaned up: a name that is not exactly
    ``owner/repo`` is refused (abuse case 3).
    """
    if not _REPO_RE.match(repository or "") or ".." in repository:
        raise ValueError(f"not a repository name: {repository!r}")
    owner, repo = repository.split("/", 1)
    return f"{owner}__{repo}"


def _origin_repository(git: Git) -> str:
    try:
        url = git.run("config", "--get", "remote.origin.url").decode().strip()
    except GitError:
        return ""
    found = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?/?$", url)
    return found.group(1) if found else ""


def pull_requests(spec_dir: Path, git: Optional[Git] = None) -> List[PullRequest]:
    """The pull requests recorded against the work item, lowest number first."""
    state = load_json(spec_dir / "work-item-state.json") or {}
    origin = _origin_repository(git).lower() if git is not None else ""
    found = []
    for entry in state.get("pullRequests") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("number"), int):
            continue
        repository = str(entry.get("repository") or "")
        foreign = bool(origin and repository and repository.lower() != origin)
        if foreign:
            foreign_key(repository)
        found.append(
            PullRequest(
                number=entry["number"],
                repository=repository,
                state=str(entry.get("state") or ""),
                foreign=foreign,
                ref=str(entry.get("ref") or ""),
            )
        )
    return sorted(found, key=lambda p: (p.number, p.repository))


def default_base(git: Git) -> str:
    """The default branch a pull request is compared with."""
    try:
        ref = (
            git.run("symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
            .decode()
            .strip()
        )
        if ref:
            return ref[len("refs/remotes/") :]
    except GitError:
        pass
    for candidate in ("origin/main", "origin/master", "main", "master"):
        try:
            git.resolve(candidate)
            return candidate
        except GitError:
            continue
    raise GitError("no default branch found; pass --base")


def read_evidence_links(spec_dir: Path) -> Dict[str, str]:
    """``{pull request key: artifact link}`` from the evidence record."""
    try:
        text = (spec_dir / "evidence" / EVIDENCE_NAME).read_text(encoding="utf-8")
    except OSError:
        return {}
    links = {}
    for line in text.splitlines():
        found = _LINK_RE.match(line.strip())
        if found and found.group(2) not in ("—", "-"):
            links[found.group(1)] = found.group(2)
    return links


def write_evidence(
    spec_dir: Path, work_item: str, rows: List[Dict[str, Any]], links: Dict[str, str]
) -> Path:
    """One row per pull request. No timestamp: the same state writes the same file."""
    lines = [
        "---",
        "type: evidence",
        f'workItem: "{work_item}"',
        "---",
        "",
        strings.t("walkthrough.evidence.title"),
        "",
        strings.t("walkthrough.evidence.intro"),
        "",
        strings.t("walkthrough.evidence.header"),
        "|---|---|---|---|---|",
    ]
    for row in sorted(rows, key=lambda r: r["key"]):
        lines.append(
            "| `{key}` | {page} | {link} | {digest} | {state} |".format(
                key=row["key"],
                page=f"`{row['page']}`" if row.get("page") else "—",
                link=links.get(row["key"], "—"),
                digest=f"`{row['digest']}`" if row.get("digest") else "—",
                state=row["state"],
            )
        )
    path = spec_dir / "evidence" / EVIDENCE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8", newline="\n")
    return path
