"""The seam between the two loops (issue-172, PR #173 review).

The **outer** loop (``pdlc-work-item-loop``) walks a work item through the
PDLC. The **inner** loop (``pdlc-pr-loop``) walks one pull request through the
subset that delivers a component, in service of the work item. They meet at
exactly one point: the outer ``implementation`` node *waits for the inner loops
to finish* — the owner's phrasing on PR #173, verbatim — before the work item
moves on to verification across all the PRs.

``await-inner-loops`` is that wait, expressed the way every other gate in the
graph is expressed: a hook over checked-in files. Each inner loop keeps its
state at ``docs/specs/<id>/pr-loops/<pr-number>/work-item-state.json`` — beside
the outer ``work-item-state.json``, on the work item's branch, surviving machine and
session changes for the same reasons (decision-041). The hook reads those
files and nothing else: no registry, no GitHub, no network, so ``the-loop
check`` in CI evaluates it identically to the daemon.

A work item with **no** inner loops passes vacuously. That is load-bearing: a
single-repo work item whose agent commits from the work item's own session —
every work item before issue-172, and every simple one after it — never waits
on a loop nobody started.

**Several repositories, one work item (issue-183).** The outer loop runs in the
repository the ticket was created in — the *origin* repository — and that is
where the one spec chain lives, so a pull request in a *contributing*
repository keeps its inner state under the same spec directory, qualified by
its repository: ``pr-loops/<owner>__<repo>/pr-<n>/``. Two layouts rather than
one, deliberately: an origin-repo PR keeps the shipped ``pr-loops/pr-<n>/``
path, so no work item in flight has to be migrated to gain the feature.

The vacuous pass has one gap that only shows up across repositories — a
contribution that was *planned* and never opened is indistinguishable from one
that was never planned. So a work item may **declare** the repositories it
contributes to, at `phase-selection`, and this
gate then holds until each of them has an inner loop. Declaring nothing keeps
the pre-issue-183 behaviour exactly.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

from ..contract import HookContext, HookResult, Message
from ..registry import hook
from ...sessions.refs import DEFAULT_GITHUB_HOST
from ...sessions.registry import is_github_host, is_github_name
from ..state import LEGACY_STATE_FILENAME, STATE_FILENAME, WorkItemState

__all__ = [
    "PR_LOOPS_DIRNAME",
    "await_inner_loops",
    "declared_repos",
    "waits_on_inner_loops",
    "inner_loop_candidates",
    "inner_loop_dir",
    "inner_loop_state_dir",
    "repo_state_key",
    "short_repo",
]

#: Where a work item's inner-loop states live, under its spec directory.
PR_LOOPS_DIRNAME = "pr-loops"

#: The inner loop's terminal success node. One constant, shared by the hook
#: that reads inner states and the code that advances them, so "finished"
#: cannot mean two different things.
INNER_COMPLETE_NODE = "complete"

#: One segment of a repository path (``owner``, ``repo``, or a GHE ``host``).
#: Deliberately narrow: this value becomes a **directory name**, and it arrives
#: from a webhook payload or an operator's ``--pr-repo`` argument.
_REPO_SEGMENT = re.compile(r"[A-Za-z0-9._-]+")


def repo_state_key(repo: str) -> str:
    """``owner/repo`` (or ``host/owner/repo``) → ``owner__repo`` — or raise.

    The trust boundary between a repository name and the filesystem (issue-183).
    A payload may say anything, so this **rejects** rather than sanitizes: a
    name quietly rewritten into a valid one would file one repository's
    inner-loop state under another repository's name, which is worse than a
    refusal. At least two segments, each ``[A-Za-z0-9._-]+``, and never ``.``
    or ``..`` — which that class would otherwise admit.
    """
    parts = str(repo).strip().split("/")
    if len(parts) < 2:
        raise ValueError(f"repository must be <owner>/<repo>: {repo!r}")
    for part in parts:
        if part in (".", "..") or not _REPO_SEGMENT.fullmatch(part):
            raise ValueError(f"unusable repository segment {part!r} in {repo!r}")
    return "__".join(parts)


def inner_loop_state_dir(spec_dir: Path, pr_number: int, repo: str = "") -> Path:
    """One PR's inner-loop state directory, under the work item's spec directory.

    ``<spec_dir>/pr-loops/pr-<n>`` for a pull request in the **origin**
    repository — the shipped layout, unchanged — and
    ``<spec_dir>/pr-loops/<owner>__<repo>/pr-<n>`` for one in a contributing
    repository (issue-183). Keyed by number alone within a repository, because a
    PR's number is unique there; qualified across repositories, because it is
    not unique between them.
    """
    root = spec_dir / PR_LOOPS_DIRNAME
    if repo:
        root = root / repo_state_key(repo)
    return root / f"pr-{int(pr_number)}"


def short_repo(repo: str, host: str = "") -> str:
    """``[host/]owner/repo`` → ``owner/repo`` on this deployment's ``host`` — or raise.

    The one place two spellings of a repository become one (issue-576). On
    GitHub Enterprise a pull request's ref carries the host and an operator's
    ``--pr-repo`` may or may not, and each spelling used to become its own
    folder under ``pr-loops/``.

    A host that is not this deployment's is **refused, never dropped**: dropping
    it would file one repository's state under another's name. ``host`` empty
    means github.com, which is what the host resolver answers when nothing is
    configured. ``""`` stays ``""`` — no repository named is the origin's.
    """
    value = str(repo).strip()
    if not value:
        return ""
    parts = value.split("/")
    if len(parts) == 3:
        ours = (host or DEFAULT_GITHUB_HOST).strip().lower()
        if not is_github_host(parts[0]) or parts[0].lower() != ours:
            raise ValueError(
                f"repository {value!r} is not on this deployment's GitHub host ({ours})"
            )
        parts = parts[1:]
    if len(parts) != 2 or not all(is_github_name(part) for part in parts):
        raise ValueError(f"repository must be [<host>/]<owner>/<repo>: {value!r}")
    short = "/".join(parts)
    repo_state_key(short)  # the filesystem boundary: `.` and `..` are refused there
    return short


def inner_loop_candidates(
    spec_dir: Path, pr_number: int, repo: str = "", origin: str = "", host: str = ""
) -> List[Path]:
    """Every folder one pull request's inner-loop state may be in, preferred first.

    ``repo`` and ``origin`` are short names (:func:`short_repo`). The first
    entry is where new state is written: ``pr-loops/pr-<n>`` for the origin
    repository, ``pr-loops/<owner>__<repo>/pr-<n>`` for any other. The rest are
    spellings an earlier version wrote and this one still reads (issue-576): the
    origin's qualified folder, and on an enterprise host the host-qualified one.
    """
    root = spec_dir / PR_LOOPS_DIRNAME
    leaf = f"pr-{int(pr_number)}"
    is_origin = not repo or (bool(origin) and repo.lower() == origin.lower())
    out = [root / leaf] if is_origin else []
    name = origin if is_origin else repo
    if name:
        key = repo_state_key(name)
        out.append(root / key / leaf)
        named = (host or "").strip().lower()
        if named and named != DEFAULT_GITHUB_HOST:
            out.append(root / f"{named}__{key}" / leaf)
    return out


def inner_loop_dir(
    spec_dir: Path, pr_number: int, repo: str = "", origin: str = "", host: str = ""
) -> Path:
    """The folder one pull request's inner loop lives in: the first candidate
    that already holds state, else the first candidate. Reads; creates nothing."""
    candidates = inner_loop_candidates(spec_dir, pr_number, repo, origin, host)
    for folder in candidates:
        if any(
            (folder / name).is_file()
            for name in (STATE_FILENAME, LEGACY_STATE_FILENAME)
        ):
            return folder
    return candidates[0]


def declared_repos(spec_dir: Path, work_item: str = "") -> List[str]:
    """The repositories this work item says it contributes to (issue-183).

    ``work-item-state.json``'s ``repos`` — ticked by an authorized human at
    `phase-selection` and frozen by the same signed reply as the surface, the
    PR-session mode, the model and the effort (issue-365, decision-127). It was
    front matter on a checked-in artifact until then, which made it editable by
    anyone who could edit the file; this input decides which repositories an
    unattended agent opens pull requests in, so it belongs where every other
    per-work-item choice already is.

    Read exactly like every other gate input: no network, no registry. An empty
    list is *no declaration*, not an empty one, and the gate then behaves as it
    did before the key existed.
    """
    return list(WorkItemState.load(spec_dir, work_item).repos)


def _inner_states(spec_dir: Path) -> List[Tuple[str, str]]:
    """``(inner-loop label, current node)`` per readable inner state, sorted.

    The label is the state directory's path under ``pr-loops/`` — ``pr-16`` for
    the origin repository, ``octo__infra/pr-7`` for a contributing one — so a
    waiting message names the loop unambiguously.

    An unreadable state file counts as *not finished* rather than being
    skipped: a corrupt inner loop must hold the outer gate (loudly, naming the
    PR) — skipping it would let the outer loop advance past work whose record
    is damaged, which is the silent-pass shape issue-124 exists to prevent.
    """
    root = spec_dir / PR_LOOPS_DIRNAME
    if not root.is_dir():
        return []
    # Both names: an inner loop started before issue-365 renamed the file still
    # has its pointer under the old one, and an outer gate that stopped seeing
    # it would release on a loop that never finished.
    paths = sorted(
        path
        for name in (STATE_FILENAME, LEGACY_STATE_FILENAME)
        for path in (*root.glob(f"pr-*/{name}"), *root.glob(f"*/pr-*/{name}"))
    )
    found: List[Tuple[str, str]] = []
    for state_path in paths:
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            current = str(data.get("currentNode", "")) if isinstance(data, dict) else ""
        except (OSError, json.JSONDecodeError):
            current = ""
        found.append((state_path.parent.relative_to(root).as_posix(), current))
    return sorted(set(found))


def _loop_key(label: str, origin_key: str, host: str) -> str:
    """The pull request a state folder is about, as the canonical folder label.

    ``<host>__<owner>__<repo>/pr-<n>`` (what an earlier version wrote on an
    enterprise host) and ``<owner>__<repo>/pr-<n>`` are one pull request, and
    the origin repository's qualified folder is the origin's ``pr-<n>``
    (issue-576). Anything else is its own key.
    """
    folder, sep, leaf = label.rpartition("/")
    if not sep:
        return label
    named = (host or "").strip().lower()
    if named and named != DEFAULT_GITHUB_HOST and folder.startswith(f"{named}__"):
        folder = folder[len(named) + 2 :]
    if origin_key and folder.lower() == origin_key.lower():
        return leaf
    return f"{folder}/{leaf}"


def _group_loops(
    states: Sequence[Tuple[str, str]], origin: str, host: str
) -> Dict[str, List[Tuple[str, str]]]:
    """``{pull request: [(folder label, current node), …]}`` — one entry per
    inner loop, however many folders hold state for it."""
    origin_key = ""
    if origin:
        try:
            origin_key = repo_state_key(short_repo(origin, host))
        except ValueError:
            origin_key = ""
    groups: Dict[str, List[Tuple[str, str]]] = {}
    for label, current in states:
        groups.setdefault(_loop_key(label, origin_key, host), []).append(
            (label, current)
        )
    for key, folders in groups.items():
        folders.sort(key=lambda entry: (entry[0] != key, entry[0]))  # canonical first
    return groups


def _repos_without_a_loop(
    declared: Sequence[str], loops: Sequence[str], origin: str, host: str = ""
) -> Tuple[List[str], bool]:
    """Declared repositories that have no inner loop at all, and whether the
    origin repository is unknown while it mattered.

    ``loops`` are canonical labels (:func:`_loop_key`). A declared repository is
    matched to its loops by :func:`repo_state_key`: the origin repository owns
    the **top-level** ``pr-<n>`` loops, every other repository owns its own
    subdirectory. Without a known origin (the work item's ref, or the
    checkout's ``origin`` remote) a top-level loop cannot be attributed to any
    repository, so the declaration goes unsatisfied and the caller says why —
    guessing which loop was meant is how a gate passes on the wrong evidence.
    """
    origin_key = ""
    if origin:
        try:
            origin_key = repo_state_key(short_repo(origin, host))
        except ValueError:
            origin_key = ""
    top_level = [label for label in loops if "/" not in label]
    missing: List[str] = []
    origin_unknown = False
    for repo in declared:
        # a malformed declaration raises: see the hook
        key = repo_state_key(short_repo(repo, host))
        if origin_key and key.lower() == origin_key.lower():
            found = bool(top_level)
        else:
            found = any(label.startswith(f"{key}/") for label in loops)
            if not found and not origin_key and top_level:
                origin_unknown = True
        if not found:
            missing.append(repo)
    return missing, origin_unknown


def waits_on_inner_loops(node) -> bool:
    """Does ``node``'s exit chain contain ``await-inner-loops`` (issue-538)?

    Matched by hook name, not by node id, so a graph that puts the gate on a
    different node gets the same daemon-side re-evaluation as the shipped
    ``implementation`` node. A chain entry is a hook name or a
    ``{hook: name, with: {...}}`` mapping (``graph.model._validate_chain``).
    """
    for spec in getattr(node, "exit", ()) or ():
        name = spec if isinstance(spec, str) else (spec or {}).get("hook")
        if name == "await-inner-loops":
            return True
    return False


@hook("await-inner-loops")
def await_inner_loops(ctx: HookContext) -> HookResult:
    """PASS when every started inner loop has finished and every declared
    repository has one; WAIT naming the rest.

    Vacuously PASS when no inner loop was ever started **and** the work item
    declared no contributing repositories — the pre-issue-172 single-session
    work item, unchanged.

    Two outcomes other than PASS, and the distinction is deliberate:

    * **WAIT** for an unfinished loop or a declared repository with no loop yet.
      Neither is a fault; both are work in progress, and the outer loop's
      posture toward work in progress is patience (the same reason a human gate
      is a ``wait``).
    * **BLOCK** for a ``repos`` entry that is not a usable repository name.
      That *is* a fault — a recorded human choice, checked in — and waiting for
      it would wait forever (issue-183).
    """
    name = "await-inner-loops"
    spec_dir = ctx.work_item.spec_dir
    states = _inner_states(spec_dir)
    declared = declared_repos(spec_dir, ctx.work_item.id)
    origin = str(ctx.config.get("originRepo") or "")
    host = str(ctx.config.get("githubHost") or "")
    groups = _group_loops(states, origin, host)
    try:
        missing, origin_unknown = _repos_without_a_loop(
            declared, list(groups), origin, host
        )
    except ValueError as exc:
        return HookResult(
            status="block",
            hook=name,
            messages=[
                Message(
                    text=(
                        f"this work item declares a repository the-loop cannot "
                        f"use: {exc}. `repos` entries are <owner>/<repo>; they "
                        f"are ticked at `phase-selection`."
                    ),
                    path=str(spec_dir / STATE_FILENAME),
                )
            ],
            data={"declared": list(declared)},
        )
    # One loop per pull request (issue-576). A loop is finished only when every
    # folder that holds state for it is: choosing one of two would let the gate
    # pass on the wrong file, and an unreadable one already counts as unfinished.
    pending = [
        key
        for key, folders in groups.items()
        if any(current != INNER_COMPLETE_NODE for _, current in folders)
    ]
    if not pending and not missing:
        return HookResult.ok(name, inner_loops=len(groups), declared=len(declared))
    parts: List[str] = []
    if pending:
        shown = [
            key
            if [label for label, _ in groups[key]] == [key]
            else (
                " and ".join(label for label, _ in groups[key])
                + (" (the same pull request)" if len(groups[key]) > 1 else "")
            )
            for key in pending
        ]
        parts.append(
            f"waiting for {len(pending)} inner loop(s) to finish: {', '.join(shown)}"
        )
    if missing:
        parts.append(
            f"{len(missing)} declared repository(ies) have no inner loop yet: "
            f"{', '.join(missing)}"
        )
    if origin_unknown:
        parts.append(
            "the origin repository is unknown (the checkout has no `origin` "
            "remote naming it), so pr-loops/pr-<n>/ cannot be attributed to a "
            "repository"
        )
    return HookResult(
        status="wait",
        hook=name,
        messages=[
            Message(
                text=(
                    "; ".join(parts) + " — each pull request completes its "
                    "pdlc-pr-loop (docs/specs/<id>/pr-loops/) before the work "
                    "item moves past implementation"
                ),
                severity="info",
            )
        ],
        data={
            "inner_loops": len(groups),
            "pending": pending,
            "missing_repos": missing,
        },
    )
