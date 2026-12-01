"""The quiz gates — ``post-quiz-attestation`` and ``quiz-attested`` (issue-488).

``spec-quiz`` (before code generation) and ``code-quiz`` (before review is
requested) are HUMAN nodes: the agent node before each wrote an explainer and a
quiz and left a record naming where it was published; these two hooks then ask
the author to read it and take the quiz, and wait for them to say so.

**Ticking the box is the answer.** The entry hook posts one comment carrying a
single checkbox and a marker naming the node, its round and — for the spec quiz
— a digest of the spec files. The exit hook passes once that box is ticked by an
**authorized** user. Who ticked is read from GitHub's GraphQL edit history
(``userContentEdits``), never from the comment's author (the-loop) or a webhook
payload: phase-selection's "the reply is the signature" rule rested on REST
being unable to say who edited a comment (``selection.py``), which GraphQL can.
The latest edit decides; anything that cannot be attributed — no history, a
deleted account, a failed query — keeps the gate waiting (decision-143).

**A typed reply is the fallback.** An authorized comment that itself carries the
ticked attestation line passes too — Jira cannot say who edited a comment, and
a missed edit should never strand the author.

The quiz is self-attested by design: the-loop records *who said they took it*,
never a score.
"""

from __future__ import annotations

import hashlib
import logging
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from ... import eventlog, quizbanner, strings
from ...authz import is_authorized, is_self_authored, mark_self_authored
from ...quizmarks import (
    ATTESTATIONS,
    NO_QUIZ,
    QUIZ_MARKER_PREFIX,
    artifact_url,
    UNVERIFIED,
    attestation_ticked,
    is_quiz_comment,
    quiz_marker_text,
)
from ...quizmarks import _repo_of, location_repository
from ...quizmarks import quiz_marker as _marker
from ...quiztaken import QuizTakenStore
from ...quizmarks import view_commands as _view_commands
from ..contract import HookContext, HookResult, Message
from ..integrations.base import OperationUnsupported
from ..registry import hook

logger = logging.getLogger("the-loop.graph.quiz")

__all__ = [
    "ATTESTATIONS",
    "QUIZ_MARKER_PREFIX",
    "attestation_ticked",
    "is_quiz_comment",
    "spec_digest",
]

_TITLES = strings.section("quiz.title")  # issue-540: the string catalog

_LOCATION = re.compile(r"^\|\s*Location\s*\|\s*(?P<value>[^|]+?)\s*\|\s*$", re.M)

_ARTIFACT = re.compile(r"^\|\s*Artifact\s*\|\s*(?P<value>[^|]+?)\s*\|\s*$", re.M)

_PART_ONE = re.compile(r"^\|\s*Part 1\s*\|\s*(?P<value>[^|]+?)\s*\|\s*$", re.M)

_DEPTH = re.compile(r"^\|\s*Depth\s*\|\s*`?(?P<value>[a-z]+)`?\s*\|\s*$", re.M)


# --------------------------------------------------------------------- parsing


def spec_digest(spec_dir: Path, names: Sequence[str]) -> str:
    """The first 12 hex of sha256 over the named files' bytes, in order.

    ``a|b`` names one artifact by either of its accepted names (the first that
    exists counts); an absent artifact contributes nothing. No file at all is
    ``-`` — there is nothing to be stale against.
    """
    digest = hashlib.sha256()
    seen = False
    for name in names:
        for candidate in str(name).split("|"):
            path = Path(spec_dir) / candidate.strip()
            if path.is_file():
                digest.update(candidate.strip().encode() + b"\0" + path.read_bytes())
                seen = True
                break
    return digest.hexdigest()[:12] if seen else "-"


def record_path(spec_dir: Path, record: str) -> Path:
    """The record a hook was given, as a path under ``spec_dir``.

    ``a|b`` names one record by either of its names, like a spec artifact: the
    first that exists is read, so a gate entered before issue-557 renamed the
    records still finds the one its work item wrote. With none on disk the
    first — the current name — is returned, for the message that says so.
    """
    names = [n.strip() for n in str(record).split("|") if n.strip()]
    for name in names:
        if (Path(spec_dir) / name).is_file():
            return Path(spec_dir) / name
    return Path(spec_dir) / (names[0] if names else "")


def _record_name(record: str) -> str:
    """The current name of a possibly two-named record, for messages."""
    return str(record).split("|")[0].strip()


def _record_micro(path: Path) -> bool:
    """Does the record say ``micro`` — a quiz with no questions (R2.7)?

    Only that exact value counts: an unfilled template row (``micro · standard
    · deep``) is not a depth, and the quiz line is the safer default.

    A code quiz's record also says what its Part 1 is, and a page that carries
    the spec quiz's questions has questions whatever depth the change itself
    was given — so ``micro`` counts only beside a Part 1 of ``none`` (or no
    such row, as in a spec quiz's record).
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    found = _DEPTH.search(text)
    part_one = _PART_ONE.search(text)
    has_part_one = bool(part_one) and (
        part_one.group("value").strip().strip("`").lower() != "none"
    )
    return bool(found) and found.group("value") == "micro" and not has_part_one


def _record_location(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    found = _LOCATION.search(text)
    # Read through the inline-code backticks a markdown table cell often gets.
    value = found.group("value").strip().strip("`").strip() if found else ""
    # The template's own placeholder is not a location: a record copied and
    # never filled in must block, not link the author to "<…>". Nor is `none`,
    # which is what a quiz with no page records.
    unset = value.startswith("<") or value.lower() == "none"
    return "" if unset else value


def _record_artifact(path: Path) -> str:
    """The quiz's own artifact URL from the record, or ``""`` (issue-557).

    Only an ``https`` URL counts: ``none``, an unfilled template row and anything
    else mean the committed page is the only way in.
    """
    try:
        found = _ARTIFACT.search(path.read_text(encoding="utf-8"))
    except OSError:
        return ""
    return artifact_url(found.group("value")) if found else ""


def quiz_links(spec_dir: Path, record: str, ref: str) -> Tuple[str, List[str]]:
    """How a reader opens a quiz: ``(artifact URL or "", local-open commands)``.

    The artifact is the record's ``Artifact`` row — or, for a record written
    before issue-557, a ``Location`` that is a page rather than a committed
    file. The commands open the committed file; there are none when the record
    names no file in a repository.
    """
    path = record_path(spec_dir, record)
    location = _record_location(path)
    commands = _view_commands(location, ref) if location else []
    artifact = _record_artifact(path)
    if not artifact and location and not commands:
        artifact = artifact_url(location)
    return artifact, commands


# -------------------------------------------------------------------- targets


def _resolve(ctx: HookContext):
    """The work item's integration, resolved at call time (see selection.py)."""
    from ..integrations import integration_for

    return integration_for(ctx.work_item.ref, ctx.config)


def _state(ctx: HookContext):
    try:
        from ..state import WorkItemState

        return WorkItemState.load(ctx.work_item.spec_dir, ctx.work_item.id)
    except Exception:  # noqa: BLE001 — a missing/corrupt state is "no PRs, round 1"
        return None


def _round(ctx: HookContext) -> int:
    """How many times this node has been entered — its marker's ``round``.

    A code quiz walked again after `human-approval` asked for changes is a new
    round: a fresh comment is posted, and a box ticked in an earlier round is
    not an answer about the code as it is now.
    """
    state = _state(ctx)
    rec = getattr(state, "nodes", {}).get(ctx.node_id) if state is not None else None
    return max(1, int(getattr(rec, "attempts", 0) or 0))


def _targets(ctx: HookContext, where: str) -> List[str]:
    """Where the comment goes: the ticket, or every delivering pull request."""
    if where != "pull-requests":
        return [ctx.work_item.ref]
    state = _state(ctx)
    prs = list(getattr(state, "pull_requests", []) or []) if state is not None else []
    refs = [pr.ref for pr in prs if getattr(pr, "state", "open") == "open"]
    return refs or [ctx.work_item.ref]


def _comments(ctx: HookContext, ref: str) -> List[Mapping[str, Any]]:
    data = _resolve(ctx).call("list-comments", ref=ref)
    return [c for c in data.get("comments") or [] if isinstance(c, Mapping)]


def _author(comment: Mapping[str, Any]) -> str:
    raw = comment.get("author") or comment.get("user") or ""
    return str(raw.get("login") or "") if isinstance(raw, Mapping) else str(raw)


def _ours(
    comments: Iterable[Mapping[str, Any]], node: str, allowed: Sequence[str]
) -> List[Tuple[Mapping[str, Any], Mapping[str, str]]]:
    """This node's quiz comments the-loop posted, oldest first.

    Both markers are plain text anyone who can comment could copy, so a body
    alone proves nothing: the comment must also be AUTHORED by an authorized
    login. the-loop posts under the operator's own account (decision-023), so
    its real comment passes; a look-alike from anyone else is not a quiz
    comment at all — it can neither hide the real box nor fake a stale spec.
    On Jira the integration itself says which comments its service account
    wrote, which is the same fact read from the source.
    """
    out = []
    for comment in comments:
        body = str(comment.get("body") or "")
        marker = _marker(body)
        author = _author(comment)
        # Jira names the service account's own comments (`isSelf`); on GitHub
        # the-loop's login is the operator's, which must be authorized.
        written_by_us = comment.get("isSelf") is True or bool(
            author and is_authorized(author, list(allowed))
        )
        if (
            marker
            and marker["node"] == node
            and is_self_authored(body)
            and written_by_us
        ):
            out.append((comment, marker))
    return out


# ------------------------------------------------------------------ the banner


def _quiz_store(ctx: HookContext) -> Optional[QuizTakenStore]:
    """The daemon's record of who took the code quiz, or ``None`` where no CLI
    config resolves (CI, a bare checkout) — then there is no banner to keep."""
    portable = str((ctx.config or {}).get("portableDir") or "")
    return QuizTakenStore(portable) if portable else None


def _refresh_banners(
    ctx: HookContext,
    record: str = "",
    round_: int = 0,
    author: str = "",
    only: Optional[Sequence[str]] = None,
) -> List[str]:
    """Bring the quiz banner of every delivering pull request up to date
    (issue-557). Returns the pull requests it was asked to refresh.

    ``round_`` (with ``record``) is passed when the quiz comment was just
    posted: it says which round replies now belong to and where the quiz can be
    opened. ``author`` is passed when the gate passed: whose tick it was.
    ``only`` limits the work to the pull requests the quiz comment is actually
    on, so a round never starts where the comment failed to post.

    Best-effort, like every outbound hook step, and stricter: nothing here may
    change the gate's result (R9.4), so every failure is logged and swallowed.
    The banner writer itself never raises and records its own failures.
    """
    from ..integrations import integration_for

    store = _quiz_store(ctx)
    if store is None:
        return []
    item = ctx.work_item.ref
    spec_dir = Path(ctx.work_item.spec_dir)
    keywords = (ctx.config or {}).get("controlKeywords")
    keyword = keywords.get("quiz-taken") if isinstance(keywords, Mapping) else None
    done: List[str] = []
    for ref in _targets(ctx, "pull-requests"):
        if ref == item or (only is not None and ref not in only):
            continue  # the ticket itself, or a pull request without the comment
        try:
            if round_:
                artifact, _ = quiz_links(spec_dir, record, ref)
                location = _record_location(record_path(spec_dir, record))
                store.start_round(
                    item, ref, round_, location=location, artifact=artifact
                )
            if author and store.get(item, ref).round:
                store.set_author(item, ref, author)
            quizbanner.refresh(
                integration_for(ref, ctx.config),
                store,
                item,
                ref,
                keyword=None if keyword is None else str(keyword),
            )
            done.append(ref)
        except Exception as exc:  # noqa: BLE001 — never the gate's problem
            logger.warning("could not refresh the quiz banner on %s: %s", ref, exc)
    return done


# ----------------------------------------------------------------- the comment


def _quiz_body(
    node: str,
    artifact: str,
    commands: Sequence[str],
    round_: int,
    digest: str,
    ref: str,
    micro: bool = False,
) -> str:
    title = _TITLES.get(node, node)
    kind = "spec" if node == "spec-quiz" else "code"
    # A `micro` quiz has no questions and normally no comment at all: the graph
    # routes around its gate. This body is what a gate entered anyway says.
    what = strings.section("graph.quiz.take")[f"{kind}-micro" if micro else kind]
    line = (NO_QUIZ if micro else ATTESTATIONS)[node]
    lines = [strings.t("graph.quiz.heading", title=title, what=what)]
    if artifact and not micro:
        lines += ["", strings.t("graph.quiz.open-it", location=artifact)]
    if commands and not micro:
        lines += [
            "",
            strings.t("graph.quiz.committed")
            if artifact
            else strings.t("graph.quiz.committed-only"),
            "",
            "```sh",
            *commands,
            "```",
        ]
    if ref.startswith("jira:"):
        # Jira cannot say who edited a comment, so a tick here could never be
        # attributed: ask for the typed line instead. Inline code, so this very
        # comment never reads as ticked.
        lines += [
            "",
            strings.t("graph.quiz.jira-reply", line=line),
            "",
            strings.t("graph.quiz.jira-note"),
        ]
    else:
        lines += [
            "",
            f"- [ ] {line}",
            "",
            strings.t("graph.quiz.tick-note"),
        ]
    lines += ["", quiz_marker_text(node, round_, digest)]
    return mark_self_authored("\n".join(lines))


# ------------------------------------------------------------------ the hooks


@hook("post-quiz-attestation")
def post_quiz_attestation(ctx: HookContext) -> HookResult:
    """Ask the author to take the quiz (entry hook).

    Blocks when the agent node's record names no published page — a quiz
    pointing nowhere is a gate nobody can honestly answer. Posting itself is
    best-effort, like every outbound hook: an outage leaves the gate waiting,
    and ``quiz-attested`` re-posts on the next event that wakes it.
    """
    name = "post-quiz-attestation"
    node = str(ctx.params.get("node") or ctx.node_id)
    if node not in ATTESTATIONS:
        return HookResult.blocked(name, [Message(f"unknown quiz node {node!r}")])
    record = str(ctx.params.get("record") or "")
    spec_dir = Path(ctx.work_item.spec_dir)
    micro = bool(record) and _record_micro(record_path(spec_dir, record))
    if not micro and not _published(spec_dir, record, ctx.work_item.ref):
        return HookResult.blocked(
            name,
            [
                Message(
                    f"no published quiz: {_record_name(record) or '(no record)'} "
                    "names no `Location` — write the quiz and its record first",
                    path=_record_name(record),
                )
            ],
        )
    names = [str(n) for n in ctx.params.get("digest") or []]
    digest = spec_digest(ctx.work_item.spec_dir, names) if names else "-"
    round_ = _round(ctx)
    where = str(ctx.params.get("on") or _WHERE[node])
    present: List[str] = []
    posted = _post(ctx, node, record, round_, digest, where, micro, present)
    banners: List[str] = []
    if node == "code-quiz" and where == "pull-requests" and not micro:
        # The code quiz is for every reviewer too: announce it at the top of
        # each delivering pull request that now carries the quiz comment, with
        # the table of who has taken it.
        banners = _refresh_banners(ctx, record=record, round_=round_, only=present)
    return HookResult.ok(
        name, posted=posted, round=round_, digest=digest, banners=banners
    )


def _published(spec_dir: Path, record: str, ref: str) -> bool:
    """Does the record say where the quiz can be opened?"""
    if not record:
        return False
    artifact, commands = quiz_links(spec_dir, record, ref)
    return bool(artifact or commands)


#: Where each quiz's comment lives — the entry hook's default `on`, and where
#: the exit hook looks.
_WHERE = {"spec-quiz": "ticket", "code-quiz": "pull-requests"}


def _post(
    ctx: HookContext,
    node: str,
    record: str,
    round_: int,
    digest: str,
    where: str,
    micro: bool = False,
    present: Optional[List[str]] = None,
) -> List[str]:
    """Post this round's comment wherever it is not already. Best-effort.

    Returns where it was posted now. ``present``, when given, collects every
    target that HAS the comment afterwards — posted now or there already — and
    leaves out one where the post failed: a reviewer's reply is only about a
    quiz whose comment is on the pull request.
    """
    allowed = [str(u) for u in (ctx.config.get("authorizedUsers") or [])]
    posted: List[str] = []
    for ref in _targets(ctx, where):
        try:
            already = any(
                m["round"] == str(round_) and m["digest"] == digest
                for _, m in _ours(_comments(ctx, ref), node, allowed)
            )
            if already:
                if present is not None:
                    present.append(ref)
                continue
            artifact, commands = quiz_links(Path(ctx.work_item.spec_dir), record, ref)
            _resolve(ctx).call(
                "add-comment",
                ref=ref,
                body=_quiz_body(node, artifact, commands, round_, digest, ref, micro),
            )
            posted.append(ref)
            if present is not None:
                present.append(ref)
        except Exception as exc:  # noqa: BLE001 — best-effort, never wedge
            logger.warning("could not post the %s comment on %s: %s", node, ref, exc)
    return posted


@hook("quiz-attested", reads_event=True)
def quiz_attested(ctx: HookContext) -> HookResult:
    """Pass once an authorized user ticked this round's box (exit hook).

    Reads GitHub only when an event woke the gate — `the-loop check` passes
    none and is told the gate waits, which is what it does. When this round's
    comment is on no thread it could read (the entry's post failed, and
    nothing re-enters a parked human node), it posts it again from ``record``.
    """
    name = "quiz-attested"
    node = ctx.node_id
    if node not in ATTESTATIONS:
        return HookResult.blocked(name, [Message(f"unknown quiz node {node!r}")])
    if ctx.event is None:
        record = str(ctx.params.get("record") or "")
        state = _state(ctx)
        waiting_here = getattr(state, "current_node", "") == node
        if (
            record
            and not waiting_here
            and _record_micro(record_path(Path(ctx.work_item.spec_dir), record))
        ):
            # The walk routed around this gate (`quiz-micro-bypass`): there is
            # no quiz to take. `check` scores every node, this one included, and
            # must not report a gate nobody is being asked at as waiting — nor
            # as attested. Only while the pointer is elsewhere: a gate the work
            # item is parked at (the node before it was declared skipped) still
            # waits for its box, whatever its record says.
            note = (
                "no quiz (micro) — the quiz has no questions, so nobody was "
                "asked to take it"
            )
            result = HookResult.skipped(name, note)
            result.data["note"] = note  # shown on this node's row by `check`
            return result
        return HookResult.waiting(name, "waiting for the author to tick the quiz box")
    allowed = [str(u) for u in (ctx.config.get("authorizedUsers") or [])]
    names = [str(n) for n in ctx.params.get("digest") or []]
    current = spec_digest(ctx.work_item.spec_dir, names) if names else "-"
    round_ = str(_round(ctx))
    record = str(ctx.params.get("record") or "")
    # The page's depth, when the record is known: it decides which line counts.
    spec_dir = Path(ctx.work_item.spec_dir)
    micro = _record_micro(record_path(spec_dir, record)) if record else None

    refused: List[str] = []
    read_any, found_any = False, False
    for ref in _targets(ctx, _WHERE[node]):
        try:
            mine = [
                (c, m)
                for c, m in _ours(_comments(ctx, ref), node, allowed)
                if m["round"] == round_
            ]
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not read %s for the %s gate: %s", ref, node, exc)
            continue
        read_any = True
        if not mine:
            continue
        found_any = True
        newest = mine[-1][1]
        if names and newest["digest"] != current:
            # The spec moved under the quiz: the quiz the author would attest
            # to is no longer about the spec. Back to the writing node for a new one.
            return HookResult.ok(
                name, outcome="stale", was=newest["digest"], now=current
            )
        # Every comment of this round counts (a retried post can leave two),
        # but only one carrying the spec as it is now.
        for comment, marker in reversed(mine):
            if names and marker["digest"] != current:
                continue
            if not attestation_ticked(str(comment.get("body") or ""), node, micro):
                continue
            verdict = _attributed(ctx, ref, comment, node, round_, allowed, micro)
            if verdict.get("by"):
                if node == "code-quiz":
                    _refresh_banners(ctx, author=str(verdict["by"]))
                return HookResult.ok(
                    name,
                    decision=node,
                    attestedBy=verdict["by"],
                    attestedAt=verdict.get("at", ""),
                    comment=str(comment.get("url") or comment.get("html_url") or ""),
                    via="tick",
                )
            refused.append(verdict.get("refused") or "unknown")

    typed = _typed_attestation(ctx, node, allowed, micro)
    if typed:
        if node == "code-quiz":
            _refresh_banners(ctx, author=str(typed.get("attestedBy") or ""))
        return HookResult.ok(name, decision=node, via="reply", **typed)
    if read_any and not found_any and record:
        ready = bool(micro) or _published(spec_dir, record, ctx.work_item.ref)
        landed: List[str] = []
        if ready and _post(
            ctx, node, record, int(round_), current, _WHERE[node], bool(micro), landed
        ):
            if node == "code-quiz" and not micro:
                # The comment had not landed, so neither had its banner.
                _refresh_banners(ctx, record=record, round_=int(round_), only=landed)
            return HookResult.waiting(
                name, "posted the quiz comment again — it had not landed"
            )
    if "unverified" in refused:
        return HookResult.waiting(name, UNVERIFIED, refused=refused)
    if refused:
        return HookResult.waiting(
            name,
            "the box was ticked or edited by someone not authorized to answer — "
            "an authorized user can reply with the ticked line instead",
            refused=refused,
        )
    return HookResult.waiting(name, "waiting for the author to tick the quiz box")


def _attributed(
    ctx: HookContext,
    ref: str,
    comment: Mapping[str, Any],
    node: str,
    round_: str,
    allowed: Sequence[str],
    micro: Optional[bool] = None,
) -> Dict[str, str]:
    """Who made the latest edit — ``{"by", "at"}``, or ``{"refused": who}``.

    Re-reads the comment by id so the body judged is the one the history
    belongs to, then re-checks it is still ours, still this node's round, and
    still ticked. Fails closed on anything it cannot establish.
    """
    try:
        found = _resolve(ctx).call("comment-edits", ref=ref, id=str(comment.get("id")))
    except OperationUnsupported:
        # Jira: a tick can never be attributed, and retrying will not change
        # that — refused, not "unverified" (which is a transient fault).
        return {"refused": "unsupported"}
    except Exception as exc:  # noqa: BLE001 — unverifiable is not verified
        logger.warning("could not read who edited the %s comment: %s", node, exc)
        return {"refused": "unverified"}
    body = str(found.get("body") or "")
    marker = _marker(body)
    author = str(found.get("author") or "")
    if not (
        author
        and is_authorized(author, list(allowed))
        and is_self_authored(body)
        and marker
        and marker["node"] == node
        and marker["round"] == round_
        and attestation_ticked(body, node, micro)
    ):
        return {"refused": "unverified"}
    edits = [e for e in found.get("edits") or [] if isinstance(e, Mapping)]
    editors = [str(e.get("editor") or "") for e in edits]
    editor = editors[0] if editors else ""
    # The history says who edited, never WHAT each edit changed: if anyone
    # unauthorized ever edited the comment, a later authorized edit (a typo
    # fixed, a link corrected) may have left THEIR tick in place. So every
    # editor must be authorized — and an unknown one never is: `is_authorized
    # (None, …)` is True for CI events, so it is refused HERE first.
    stranger = next(
        (who for who in editors if not who or not is_authorized(who, list(allowed))),
        None,
    )
    if stranger is not None:
        editor = stranger
    if not editor or not is_authorized(editor, list(allowed)):
        logger.warning(
            "%s: quiz box on %s ticked by %r, who may not answer this gate",
            ctx.work_item.ref,
            node,
            editor or "(unknown)",
        )
        eventlog.emit(
            "graph.quiz_refused",
            level="warning",
            work_item=ctx.work_item.ref,
            node=node,
            editor=editor or None,
            comment=str(found.get("url") or comment.get("url") or "") or None,
        )
        return {"refused": editor or "unknown"}
    return {"by": editor, "at": str(edits[0].get("editedAt") or "")}


def _typed_attestation(
    ctx: HookContext, node: str, allowed: Sequence[str], micro: Optional[bool] = None
) -> Dict[str, str]:
    """An authorized comment carrying the ticked line itself — the fallback."""
    for comment in (ctx.event or {}).get("comments") or []:
        if not isinstance(comment, Mapping):
            continue
        body = str(comment.get("body") or "")
        author = _author(comment)
        if (
            is_self_authored(body)
            or not author
            or not is_authorized(author, list(allowed))
        ):
            continue
        if attestation_ticked(body, node, micro):
            return {
                "attestedBy": author,
                "attestedAt": str(
                    comment.get("created_at") or comment.get("createdAt") or ""
                ),
                "comment": str(comment.get("url") or comment.get("html_url") or ""),
            }
    return {}


# ------------------------------------------------------------ R5.6 at publish


def _git(repo: Path, *args: str) -> str:
    """One read-only git query; ``""`` when git or the repository is absent."""
    try:
        done = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


#: The record value that says Part 1 of a code quiz is the spec quiz's own
#: questions, copied.
CARRIED_OVER = "carried over"


def _part_one(path: Path) -> str:
    try:
        found = _PART_ONE.search(path.read_text(encoding="utf-8"))
    except OSError:
        return ""
    return found.group("value").strip().strip("`").lower() if found else ""


@hook("quiz-published")
def quiz_published(ctx: HookContext) -> HookResult:
    """Block a quiz-writing node until its quiz can be opened (issue-557, R5.7).

    A quiz with questions is committed to the branch every time — the artifact
    is private to the operator, so the committed page is the one a reviewer can
    open. The record must name it (``Location``) and the page (``page``, under
    the spec folder) must exist. A ``micro`` quiz has no page and passes.
    """
    name = "quiz-published"
    spec_dir = Path(ctx.work_item.spec_dir)
    record = str(ctx.params.get("record") or "")
    page = str(ctx.params.get("page") or "")
    path = record_path(spec_dir, record)
    if _record_micro(path):
        return HookResult.ok(name, depth="micro")
    problems = []
    location = _record_location(path)
    if not location:
        problems.append(
            f"{_record_name(record)} names no `Location` — commit the quiz page "
            "and record where it is"
        )
    elif not _view_commands(location, ctx.work_item.ref) or (
        page and not location.endswith(page)
    ):
        # The same test the gate applies when it builds the commands that open
        # the page. A value it could not use would pass here and then leave the
        # gate with nothing to post — a work item waiting on a comment nobody saw.
        problems.append(
            f"{_record_name(record)}'s `Location` is not the committed page as a "
            f"GitHub blob URL or a repository path ({location!r}) — record it as "
            f"https://github.com/<owner>/<repo>/blob/<branch>/docs/specs/<id>/{page}"
        )
    if page and not (spec_dir / page).is_file():
        problems.append(
            f"{page} is not in the spec folder — the quiz page is committed to "
            "the branch every time, with or without an artifact"
        )
    named = location_repository(location)
    ref = str(ctx.work_item.ref)
    home = "/".join(_repo_of(ref)).lower() if ref.startswith("github:") else ""
    if named and home and named != home:
        # The record is written by an agent that has just read untrusted spec
        # and diff text. The-loop turns its Location into a command people run
        # to open a page in their browser, so the page must be this work item's
        # own repository's, never one a record was talked into naming.
        problems.append(
            f"{_record_name(record)}'s `Location` names {named}, not this work "
            f"item's repository ({home}) — the quiz page is the one committed here"
        )
    if problems:
        return HookResult.blocked(
            name, [Message(text, path=_record_name(record)) for text in problems]
        )
    return HookResult.ok(name)


@hook("quiz-micro-bypass")
def quiz_micro_bypass(ctx: HookContext) -> HookResult:
    """Route around a quiz gate that has no quiz to ask about (issue-557, R3.3).

    The last hook of the node BEFORE a quiz gate. A human node parks the moment
    it is entered and moves only on an event, so it cannot pass itself; the
    route-around is declared instead, as an edge on the outcome ``micro``. No
    record — the quiz nodes were declared skipped — changes nothing.
    """
    name = "quiz-micro-bypass"
    record = str(ctx.params.get("record") or "")
    path = record_path(Path(ctx.work_item.spec_dir), record)
    if record and path.is_file() and _record_micro(path):
        return HookResult.ok(name, outcome="micro", record=_record_name(record))
    return HookResult.ok(name)


@hook("quiz-postdates-spec")
def quiz_postdates_spec(ctx: HookContext) -> HookResult:
    """Block while the spec changed after a quiz's record was written.

    R5.9 asks for a new quiz when the spec moves after the quiz was
    *published* — not only after its comment was posted, which `quiz-attested`'s
    digest covers. The record is written, and committed, when the quiz is
    published; so the spec's last commit must be an ancestor of the record's,
    and the spec must have no uncommitted change. A record not yet committed is
    newer than every commit. Outside a git checkout there is nothing to compare
    and the gate's digest check remains.

    ``carried:`` makes the check conditional (R4.2): it names the code quiz's
    record, and the check runs only when that record says Part 1 was carried
    over. ``record`` is then the SPEC quiz's — copied questions are only right
    while the spec they were written from has not moved.
    """
    name = "quiz-postdates-spec"
    spec_dir = Path(ctx.work_item.spec_dir)
    record = str(ctx.params.get("record") or "")
    carried = str(ctx.params.get("carried") or "")
    if carried:
        if _part_one(record_path(spec_dir, carried)) != CARRIED_OVER:
            return HookResult.ok(name)
        if not record_path(spec_dir, record).is_file():
            return HookResult.blocked(
                name,
                [
                    Message(
                        f"{_record_name(carried)} says Part 1 was carried over, "
                        "but there is no spec quiz record to carry it from",
                        path=_record_name(carried),
                    )
                ],
            )
    record = str(record_path(spec_dir, record).relative_to(spec_dir)) if record else ""
    files: List[str] = []
    for entry in ctx.params.get("spec") or []:
        for candidate in str(entry).split("|"):
            if (spec_dir / candidate.strip()).is_file():
                files.append(str(spec_dir / candidate.strip()))
                break
    if not files or not record:
        return HookResult.ok(name)
    repo = spec_dir
    if _git(repo, "status", "--porcelain", "--untracked-files=no", "--", *files):
        return HookResult.blocked(
            name,
            [
                Message(
                    "the spec has uncommitted changes — commit them, then write "
                    "the quiz from the spec as committed",
                    path=record,
                )
            ],
        )
    spec_commit = _git(repo, "log", "-1", "--format=%H", "--", *files)
    record_commit = _git(repo, "log", "-1", "--format=%H", "--", str(spec_dir / record))
    if not spec_commit or not record_commit:
        return HookResult.ok(name)
    ancestor = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "merge-base",
            "--is-ancestor",
            spec_commit,
            record_commit,
        ],
        capture_output=True,
        check=False,
    )
    if ancestor.returncode == 1:
        return HookResult.blocked(
            name,
            [
                Message(
                    (
                        "the spec changed after the spec quiz was written, so its "
                        "questions cannot be carried over (R4.2) — write Part 1 "
                        "from the current spec and record it as `regenerated`"
                    )
                    if carried
                    else (
                        "the spec changed after the quiz was published (R5.9) — "
                        "rewrite the quiz from the current spec, republish it, "
                        "and commit the record again"
                    ),
                    path=record,
                )
            ],
        )
    return HookResult.ok(name)
