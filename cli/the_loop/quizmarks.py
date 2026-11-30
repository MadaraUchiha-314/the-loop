"""The quiz comment's vocabulary — markers and the attestation line (issue-488).

Kept apart from the graph hooks that post and judge the comment
(``graph/hooks/quiz.py``) because the router and the poller need the same two
questions — *is this a quiz comment?* and *is its box ticked?* — and must not
import the hook registry to ask them.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

__all__ = [
    "ATTESTATIONS",
    "LEGACY_ATTESTATIONS",
    "LEGACY_NO_QUIZ",
    "NO_QUIZ",
    "QUIZ_MARKER_PREFIX",
    "UNVERIFIED",
    "artifact_url",
    "attestation_ticked",
    "is_quiz_comment",
    "quiz_marker",
    "quiz_marker_text",
    "location_repository",
    "view_commands",
]

#: Every quiz comment carries this — the poller's cheap first test.
QUIZ_MARKER_PREFIX = "<!-- the-loop:quiz:"

#: One colon-separated name, the only marker shape Jira's format keeps
#: (``jiraformat``: ``the-loop:[a-z0-9:-]*``) — spaces or ``=`` would be dropped
#: as an ordinary HTML comment on the way to Jira, and the marker lost.
_MARKER = re.compile(
    r"<!--\s*the-loop:quiz:(?P<node>[a-z0-9-]+):r(?P<round>\d+)"
    r":d(?P<digest>[0-9a-f]{12}|-)\s*-->"
)

#: What a quiz gate says when it could not ask GitHub who ticked — a transient
#: failure, so the dispatcher releases the doorbell for the next poll to retry.
UNVERIFIED = "could not verify who ticked the quiz box"

#: The one line each quiz asks the author to tick, verbatim.
ATTESTATIONS: Dict[str, str] = {
    "spec-quiz": "I have taken the spec quiz.",
    "code-quiz": "I have taken the code quiz.",
}

#: The line when a quiz gate is entered although its quiz has no questions
#: (``micro``). The graph normally routes around the gate in that case
#: (issue-557); this is what the box says when it could not — the node before
#: the gate was declared skipped — so the gate is still answerable.
NO_QUIZ: Dict[str, str] = {
    "spec-quiz": "There is no spec quiz for this change; continue.",
    "code-quiz": "There is no code quiz for this change; continue.",
}

#: The lines quiz comments carried before issue-557, when a quiz came with an
#: explainer page. A comment posted then is still on its ticket, so a tick on
#: one of these still answers its gate — first the quiz lines, then the
#: ``micro`` (read-only) ones.
LEGACY_ATTESTATIONS: Dict[str, str] = {
    "spec-quiz": "I have read the spec explainer and taken the spec quiz.",
    "code-quiz": "I have read the explainer and taken the code quiz.",
}
LEGACY_NO_QUIZ: Dict[str, str] = {
    "spec-quiz": "I have read the spec explainer.",
    "code-quiz": "I have read the explainer.",
}

_BOX = re.compile(
    r"^[ \t]*[-*][ \t]+\[(?P<mark>[ xX])\][ \t]+(?P<text>.+?)[ \t]*$", re.M
)


def quiz_marker_text(node: str, round_: int, digest: str) -> str:
    """The marker a quiz comment carries — the producer of :func:`quiz_marker`."""
    return f"<!-- the-loop:quiz:{node}:r{round_}:d{digest} -->"


def is_quiz_comment(body: str) -> bool:
    """Does this body carry a quiz marker?"""
    return QUIZ_MARKER_PREFIX in str(body or "")


def quiz_marker(body: str) -> Optional[Mapping[str, str]]:
    """``{node, round, digest}`` from a quiz comment's marker, or ``None``."""
    found = _MARKER.search(str(body or ""))
    return found.groupdict() if found else None


def attestation_ticked(body: str, node: str = "", micro: Optional[bool] = None) -> bool:
    """Is a node's attestation line present AND ticked in ``body``?

    Without ``node`` any quiz's line counts — the poller and the router do not
    know which gate is waiting, only that a quiz box changed. ``micro`` is the
    quiz's depth when the gate knows it: then only that depth's lines count,
    so a no-quiz line never answers a quiz that was there to take (R2.7). The
    pre-issue-557 wording of each line counts alongside the current one.
    """
    nodes = [node] if node in ATTESTATIONS else list(ATTESTATIONS)
    with_quiz, without = (ATTESTATIONS, LEGACY_ATTESTATIONS), (NO_QUIZ, LEGACY_NO_QUIZ)
    tables = with_quiz + without if micro is None else (without if micro else with_quiz)
    lines = [table[n] for n in nodes for table in tables]
    for match in _BOX.finditer(str(body or "")):
        if match.group("mark") in "xX" and match.group("text").strip() in lines:
            return True
    return False


#: A quiz artifact's URL as the-loop will print it: ``https`` and characters
#: that mean nothing in markdown — no space, pipe, bracket, backtick or angle
#: bracket — so the value can sit in a comment, a table or a banner as it is.
_ARTIFACT_URL = re.compile(r"^https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9._~/?#=&%+:@-]*)?$")


def artifact_url(raw: object) -> str:
    """``raw`` when it is a printable ``https`` URL, else ``""`` (issue-557)."""
    text = str(raw or "").strip().strip("<>")
    return text if _ARTIFACT_URL.match(text) else ""


_GITHUB_BLOB = re.compile(
    r"^/(?P<owner>[^/]+)/(?P<repo>[^/]+)/blob/(?P<branch>[^/]+)/(?P<path>.+)$"
)

_SAFE = re.compile(r"^[A-Za-z0-9._/-]+$")


def _repo_of(ref: str) -> Tuple[str, str]:
    body = ref.split(":", 1)[1] if ":" in ref else ref
    parts = body.partition("#")[0].split("/")
    return (parts[-2], parts[-1]) if len(parts) >= 2 else ("", "")


def location_repository(location: str) -> str:
    """``owner/repo``, lower-cased, of a GitHub blob URL — ``""`` for anything
    else, a repository-relative path included (it names no repository)."""
    parsed = urlparse(str(location or ""))
    if parsed.scheme in ("http", "https") and parsed.netloc == "github.com":
        found = _GITHUB_BLOB.match(parsed.path)
        if found:
            return f"{found.group('owner')}/{found.group('repo')}".lower()
    return ""


def view_commands(location: str, ref: str) -> List[str]:
    """Copy-paste commands that open a committed quiz page in a local browser.

    Built only from the owner, repository, branch and path — values the-loop
    already holds, each checked against a conservative character set — so no
    ticket text can reach a reader's shell. Nothing goes to a third-party
    renderer: one command uses the reader's own `gh` login (private repositories
    too), the other plain `curl` (public ones).
    """
    owner, repo, branch, path = "", "", "", ""
    parsed = urlparse(location)
    if parsed.scheme in ("http", "https") and parsed.netloc == "github.com":
        found = _GITHUB_BLOB.match(parsed.path)
        if found:
            owner, repo = found.group("owner"), found.group("repo")
            # A branch may hold a slash (`feat/x`), which a blob URL cannot
            # delimit — but the page always lives in the spec tree, so split
            # where `docs/specs/` begins and take the rest as the branch.
            rest = f"{found.group('branch')}/{found.group('path')}"
            cut = rest.find("/docs/specs/")
            branch, path = (
                (rest[:cut], rest[cut + 1 :])
                if cut > 0
                else (found.group("branch"), found.group("path"))
            )
    elif not parsed.scheme:
        owner, repo = _repo_of(ref)
        path = location.lstrip("./")
    if not all(_SAFE.match(v) for v in (owner, repo, path)) or (
        branch and not _SAFE.match(branch)
    ):
        return []
    if ".." in f"{owner}/{repo}/{branch}/{path}".split("/"):
        # A parent-directory segment has no business in a repository path, and
        # a command that walks out of one is not a command the-loop prints.
        return []
    out = f"/tmp/{repo}-{Path(path).stem}.html"
    query = f"?ref={branch}" if branch else ""
    raw_branch = branch or "HEAD"
    return [
        f"gh api -H 'Accept: application/vnd.github.raw' "
        f"'repos/{owner}/{repo}/contents/{path}{query}' > {out} "
        f"&& python3 -m webbrowser {out}",
        f"curl -fsSL 'https://raw.githubusercontent.com/{owner}/{repo}/{raw_branch}/{path}' "
        f"-o {out} && python3 -m webbrowser {out}",
    ]
