"""The seam between the ingress and the process graph (issue-113).

Before this module, the two halves of the-loop's automation never met. The
ingress (webhook receiver, poller) discovered work items and spawned harness
sessions; the process graph (issue-109) modelled the PDLC and knew how to walk
it — and ``graph/runtime.py`` had exactly one importer in the tree, the CLI
command. So on the automated path **no node was ever entered**: no entry chain
ran, the ``loop:<phase>`` labels stayed unpopulated, and ``HookContext.event``
— read by ``classify-feedback``, written by nobody — left every human gate
waiting for feedback it could not be given.

This module is the missing call. Two entry points, both invoked by the
**dispatcher** (which both ingresses share, so wiring it here means a webhook
deployment and a polling one behave identically):

* :meth:`GraphLink.on_arm` — a work item was armed, before any session exists:
  it enters the graph, its first human gate is evaluated against the arming
  event, and the caller is told whether the pointer parked there (issue-358, R8).
  A parked pointer means **do not spawn yet** — the gate's work is the daemon's,
  and the session that eventually starts carries the model the gate froze;
* :meth:`GraphLink.on_spawn` — a session just started for a work item, so the
  work item enters the graph (and, when the node it enters is a human gate, that
  gate is evaluated once against the spawning event — issue-199). After
  :meth:`on_arm` has run, ``start`` is a no-op and this records the session
  binding alone;
* :meth:`GraphLink.on_event` — an event reached an existing session, so the
  graph takes at most one node boundary, with the event's comments attached.

**Everything here is best-effort.** Both entry points return ``None`` and never
raise: hooks run lint, subprocesses and outbound HTTP, and none of those failing
is a reason to drop a webhook delivery. The blanket ``except`` is paired with a
narrow scope and an event-log record, so a swallowed failure is still visible in
``the-loop events``.

Every skip path leaves the graph exactly where it was. There is no input to this
code that moves a work item **forward** — inputs can only cause a move not to
happen. That asymmetry is what makes it safe to let untrusted comment text reach
a hook chain at all.

Spec: docs/specs/issue-113/design.md.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import eventlog, prompts
from .authz import JIRA_GATE_PREFIX, JIRA_RELAY_GATE_AUTHOR, gate_authorized_users
from .ghhost import repo_slug as _repo_slug
from .control import START, ControlConfig, ControlStore
from .sessions import WorkItemRef
from .sessions.refs import UnknownJiraProject, origin_ref, origin_repository
from .webhook.router import event_provider, event_relayed

if TYPE_CHECKING:  # `the_loop.core` imports the dispatcher, which imports this
    from .core.handoff import HandoffRecord

logger = logging.getLogger("the-loop.graph")

__all__ = [
    "GraphContext",
    "GraphLink",
    "GraphLinkConfig",
    "comments_from",
    "render_graph_context",
    "SpecFolderConflict",
    "spec_folder_for",
    "spec_id_for",
]

# Events that carry human-authored prose a gate may route on. `pull_request_review`
# holds its text under `review`; the two comment events under `comment`.
_COMMENT_EVENTS = {
    "issue_comment": "comment",
    "pull_request_review_comment": "comment",
    "pull_request_review": "review",
}

#: The actions that do NOT require ``<specDir>/<id>/`` to already exist (issue-273).
#:
#: ``docs/specs/<id>/`` is created by the work the graph exists to gate, so keying
#: every action on it is a chicken-and-egg for a work item that begins life as a plain
#: ticket: the one ``required: true`` node of ``pdlc-work-item-loop`` —
#: ``phase-selection``, "where every work item starts" (issue-177, decision-067/068) —
#: is the node that runs *before* any spec exists, and gating it on the spec folder is
#: what routed it around every ticket not minted by ``/create-ticket``.
#:
#: * ``start`` places the work item on that node. It produces no artifact, and
#:   :func:`the_loop.graph.state.state_lock` / :meth:`WorkItemState.save` create the
#:   directory they write into, so nothing here has to pre-create it.
#: * ``context`` is a pure read that renders the spawn prompt's process-state block.
#:   Without the exemption the block is empty for exactly the items that need it, and
#:   the spawned session walks into ``requirements-definition`` unguarded.
#:
#: ``advance`` and ``clean`` keep the predicate. Neither can be the *first* thing that
#: happens to a work item, so for them a missing directory still means "this graph was
#: never placed here" — and keeping it there preserves the module's asymmetry: no input
#: moves an unplaced work item forward.
#:
#: ``archive`` (issue-452) is a read that answers ``None`` for a missing directory
#: itself: a ticket that closes without ever having had one is the common case, and
#: recording a ``graph.skipped`` for every such closure would be noise.
_SPEC_DIR_OPTIONAL_ACTIONS = frozenset({"start", "context", "archive"})

#: The pure reads (issue-452 added ``archive``): run outside the state lock,
#: like ``context`` always was — they write nothing a second writer could race.
_READ_ACTIONS = frozenset({"context", "archive"})


@dataclass
class GraphLinkConfig:
    """Mirror of ``routing.graph``.

    ``enabled`` defaults to true: a graph nothing drives is the bug this work
    item fixes. It stays configurable because an operator who does not keep
    specs in the repo gets nothing from the coupling — though for them it is
    already inert, since a work item with no spec directory is skipped.

    ``spec_dir`` is ``routing.graph.specDir``: where the work items' specs live
    in every checkout this daemon drives. Empty means the shipped default
    (``docs/specs``). Until issue-352 an empty value deferred to each
    repository's own harness config (issue-123); the CLI reads no harness
    config any more, so the operator's one value is the answer for every
    repository it watches — and the loop's convention is ``docs/specs``, so the
    value is set only for an instance laid out differently.
    """

    enabled: bool = True
    spec_dir: str = ""

    @classmethod
    def from_mapping(cls, data: Optional[dict]) -> "GraphLinkConfig":
        data = data or {}
        return cls(
            enabled=bool(data.get("enabled", True)),
            # `or ""` rather than a default, so an explicit `specDir: null` reads
            # as unset instead of as the string "None".
            spec_dir=str(data.get("specDir") or ""),
        )


def spec_id_for(ref: WorkItemRef) -> Optional[str]:
    """``github:owner/repo#113`` → ``"issue-113"``; ``jira:<site>/PROJ-7`` →
    ``"jira-proj-7"``; ``None`` for a provider with no convention.

    The ingress and the graph name the same work item differently — a
    provider-qualified ref versus a spec-directory id — and this is the whole of
    the translation between them. It is :attr:`WorkItemRef.spec_id`, the one
    derivation every caller shares (issue-475, R2.4).

    ``ref.number`` is an ``int`` parsed by :meth:`WorkItemRef.parse`, so the
    result cannot contain a path separator however the ref arrived on the wire
    (issue-113 A5); a Jira key is ``[A-Z][A-Z0-9_]`` by its grammar. Other
    providers return ``None`` rather than a guess: a wrong directory name would
    silently start the wrong work item's graph.
    """
    return ref.spec_id


class SpecFolderConflict(ValueError):
    """A work item already has a spec folder under an id other than the one its
    ref now derives (issue-475, R2.3) — a Jira ticket whose key moved."""


def spec_folder_for(
    spec_root: Path, ref: WorkItemRef, moved_from: Sequence[WorkItemRef] = ()
) -> Optional[Path]:
    """The spec folder ``ref`` derives under ``spec_root``, or ``None`` when its
    provider has no convention.

    ``moved_from`` names the refs this work item was known by before (a Jira key
    that moved projects). When one of them already has a folder, opening a second
    one under the new id would split the work item's state in two, so it is
    refused with :class:`SpecFolderConflict` naming both paths. Nothing is
    created either way.
    """
    item_id = ref.spec_id
    if item_id is None:
        return None
    target = Path(spec_root) / item_id
    for previous in moved_from:
        previous_id = previous.spec_id
        if previous_id is None or previous_id == item_id:
            continue
        existing = Path(spec_root) / previous_id
        if existing.is_dir():
            raise SpecFolderConflict(
                f"{ref.ref} was {previous.ref}, whose spec folder is {existing}; "
                f"refusing to open a second one at {target}"
            )
    return target


def _pr_repo(
    work_item: WorkItemRef,
    pr: WorkItemRef,
    cli_config: Optional[Mapping[str, Any]] = None,
) -> str:
    """The repository qualifier for ``pr``'s inner loop — ``""`` in the origin repo.

    A work item may be delivered by pull requests in several repositories
    (issue-183), and a PR number is unique only within one. Derived from the two
    refs the caller already holds, so nothing new has to reach the dispatcher:
    same repository as the ticket ⇒ the shipped ``pr-loops/pr-<n>/`` path;
    another repository ⇒ ``pr-loops/<owner>__<repo>/pr-<n>/``, still under the
    ONE spec directory in the origin repository's checkout.

    "The same repository" is the work item's **origin** (issue-475): a GitHub
    issue's own, a Jira ticket's mapped one — so a Jira item's pull request in
    that repository keeps the shipped layout too. A Jira item this deployment
    cannot place has no origin, and every pull request is qualified.
    """
    try:
        origin = origin_ref(work_item, cli_config)
    except UnknownJiraProject:
        return pr.path
    if pr.host != origin.host:
        # A ref on github.com writes no host, so its path alone reads as a
        # repository on this deployment's own host. Name the host, and the
        # repository resolver refuses it.
        return f"{pr.host}/{pr.owner}/{pr.repo}"
    return "" if pr.path == origin.path else pr.path


def _layout_origin(
    work_item: WorkItemRef, cli_config: Optional[Mapping[str, Any]]
) -> str:
    """The origin a Jira item's recorded PR layout is derived against; ``""`` —
    "read it off the state" — for every other item, or one that cannot be placed."""
    if work_item.repo:
        return ""
    try:
        return origin_repository(work_item, cli_config)
    except UnknownJiraProject:
        return ""


def _is_contained(root: Path, spec_dir: str) -> bool:
    """Whether ``root / spec_dir`` stays inside ``root`` (issue-123 R4.3).

    ``spec_dir`` now comes from a repository rather than from the operator, so
    an absolute or ``../``-escaping value would let a checkout name a write
    target elsewhere on the operator's machine. Only whoever can commit to the
    work item's own repository can set it — the ownership proof runs first — but
    "already trusted" is not a reason to hand out the whole filesystem.

    Enforced on the daemon path only. ``the-loop check`` and ``the-loop graph``
    resolve the same key from the same file and are unchanged: they run inside
    the repository at the user's own invocation, where the value is the user's.

    Fails closed on an ``OSError``: a path that cannot be resolved is not a
    path that has been shown to be contained.
    """
    candidate = Path(spec_dir)
    if candidate.is_absolute():
        return False
    try:
        resolved = (root / candidate).resolve()
        base = root.resolve()
    except OSError:
        return False
    return resolved == base or base in resolved.parents


def comments_from(routed, authorized: Sequence[str] = ()) -> List[Dict[str, str]]:
    """The human-authored comments an event carries, each with its author.

    Author and body travel **together, always**: ``classify-feedback`` decides
    authorization by author, so a body with no author is text the gate cannot
    authorize. Such an entry is dropped here rather than passed with an empty
    author, which would arrive at the hook looking like an anonymous review.

    Note what this deliberately does *not* do: it does not filter by
    ``authorizedUsers`` and does not drop self-authored bodies. That decision
    already lives in ``classify-feedback``, and an authorization check
    implemented in two places is one that will eventually disagree with itself.

    One thing it does do, since issue-309 (decision-103 D4): a comment carrying a
    ledger **envelope** — the bus's record of a gate answer given on a channel —
    is attributed to the person the envelope names, so ``approvedBy`` records a
    person rather than the credential that relayed them. **Only** when the
    comment's real poster is in ``authorized`` and the named GitHub login is too:
    an envelope is comment text, so it may narrow from one authorized identity
    to another and never widen. A work-item collaborator's forged envelope
    (A3) rewrites nothing.

    A **Jira** event (issue-475) names its author in the gate's Jira namespace,
    ``jira:<accountId>`` — which no GitHub login can spell — and a relay the
    Jira ingress verified as the operator's words is
    :data:`~the_loop.authz.JIRA_RELAY_GATE_AUTHOR`. The gate's allow-list
    (:func:`~the_loop.authz.gate_authorized_users`) carries both on a deployment
    with Jira; the gate itself still decides.
    """
    key = _COMMENT_EVENTS.get(getattr(routed, "event", ""))
    if not key:
        return []
    raw = (getattr(routed, "payload", None) or {}).get(key) or {}
    body = str(raw.get("body") or "").strip()
    author = str((raw.get("user") or {}).get("login") or "").strip()
    if not body or not author:
        return []
    if event_provider(routed) == "jira":
        # A Jira comment (issue-475): its author in the gate's Jira namespace
        # — `jira:<accountId>` — or, for a relay the ingress verified, the
        # operator's words. No envelope narrowing: Jira keeps no envelope.
        if event_relayed(routed):
            return [{"author": JIRA_RELAY_GATE_AUTHOR, "body": body}]
        return [{"author": f"{JIRA_GATE_PREFIX}{author}", "body": body}]
    return [{"author": _attributed(author, body, authorized), "body": body}]


def _attributed(author: str, body: str, authorized: Sequence[str]) -> str:
    """The envelope's GitHub login when both the poster and it are authorized."""
    if not authorized or author not in set(authorized):
        return author
    from .channels.envelope import parse as parse_envelope

    envelope = parse_envelope(body)
    if envelope is None:
        return author
    named = str(envelope.actor.get("github") or "").strip()
    if named and named in set(authorized):
        return named
    return author


@dataclass(frozen=True)
class GraphContext:
    """A work item's work-item state, as the dispatcher reads it (issue-148, D2).

    Pure data, resolved read-only **before** anything is delivered — this is
    what lets a prompt say which node the item stands on, and what lets the
    dispatcher notice an item parked at a human gate. Everything here derives
    from the-loop's own state and graph definition: no comment body, no payload
    text, so nothing in it widens what untrusted input can reach a prompt.
    """

    current_node: str
    phase: str
    #: pending | in-progress | waiting | blocked | parked | complete | escalated.
    #: ``pending`` (issue-273) is the one status that describes a node the work item
    #: has **not** entered: the graph knows where it is about to be placed, and the
    #: spawn prompt is rendered before the placement happens (issue-148, D5 — the
    #: write only follows a successful spawn). It is deliberately not part of
    #: :attr:`at_human_gate`: nothing has been entered, so there is no gate to hand
    #: an event to.
    status: str
    reason: str
    messages: Tuple[str, ...]
    next_command: str
    actor: str  # agent | human — who the current node waits on
    #: Where the OUTER loop's artifacts are iterated for THIS work item
    #: (issue-183): ``pull-request``, or empty for the default — the work item
    #: itself. Chosen by its author at `phase-selection` and frozen into
    #: `work-item-state.json`, never a repository or machine setting. The INNER
    #: loop ignores it: a pull request's loop runs on that pull request.
    surface: str = ""
    #: Which loop this state walks, as recorded at its first entry (issue-185).
    #: Read here for one reason (issue-199): a contribution has no outer loop,
    #: so the prompt must not tell its session where to put one.
    loop: str = ""
    #: Whether the current node is one the graph ends on (issue-405 P2). With
    #: ``status`` this names the **endgame**: a terminal node entered but not
    #: yet exited is a session finishing (`finish-tasks` — the completion
    #: summary, the closing claim), which the close path now waits for; a
    #: terminal node with an outcome is ``status: complete``.
    terminal: bool = False
    #: Whether a pull request recorded on this work item is merged upstream
    #: (issue-405 P2) — what lets an issue's closure say it was delivered by a
    #: merge, which its own close event cannot say.
    delivered_by_merge: bool = False
    #: Whether the spec chain is also published as one Claude artifact
    #: (issue-471), frozen at `phase-selection` and already resolved against
    #: the harness. Rendered for the outer loop only — the one with a spec chain.
    claude_artifact: bool = False
    #: Whether it is published as one Claude doc instead (issue-536) — the
    #: same reading, never true beside :attr:`claude_artifact`.
    claude_doc: bool = False
    #: The handoff record this work item arrived with (issue-517, design §C9):
    #: ``state.handoff`` as the runtime froze it at start — validated closed
    #: values (stage, entry, carrier) plus the record's URL from the API's
    #: comment metadata. Empty for every item that was not handed off.
    handoff: Mapping[str, Any] = field(default_factory=dict, hash=False)
    #: The spec-chain Claude artifact the handoff imported (issue-517, R7.4):
    #: the URL the session republishes to rather than publishing a new one.
    claude_artifact_url: str = ""
    #: The spec-chain Claude doc the handoff imported (issue-536): the doc the
    #: session keeps in step rather than creating a second one.
    claude_doc_url: str = ""
    #: Whether ``current-state.md`` exists in the work item's spec folder
    #: (issue-553) — one boolean, read where this context is filled. The prompt
    #: then names the file by its fixed name; no byte of the file is read.
    current_state: bool = False

    @property
    def at_human_gate(self) -> bool:
        """Parked/waiting on a human node — the consult-first case (D4)."""
        return self.actor == "human" and self.status in ("waiting", "parked")


def _is_contribution(loop: str) -> bool:
    """Whether ``loop`` is the shipped contribution loop (issue-199).

    One import, one comparison — but kept a named predicate because two very
    different readers ask it: the prompt block here, and the phase-selection
    gate's surface question. Both mean "this work item has no outer loop".
    """
    from .graph.model import PDLC_CONTRIBUTION_LOOP

    return loop == PDLC_CONTRIBUTION_LOOP


def _is_adhoc(loop: str) -> bool:
    """Whether ``loop`` is the shipped ad-hoc loop (issue-225).

    Its sibling above means "no outer loop"; this one means something stronger
    — **no process at all**, so no spec chain to place anywhere and no artifact
    to iterate. Separate predicates because the sentence each produces differs,
    and collapsing them would tell an ad-hoc session it is a guest.
    """
    from .graph.model import PDLC_ADHOC_LOOP

    return loop == PDLC_ADHOC_LOOP


def _is_review(loop: str) -> bool:
    """Whether ``loop`` is the shipped review loop (issue-279).

    The third sentence of the family: not "no outer loop", not "no process",
    but **no authorship at all** — the session is the reviewer of somebody
    else's change, so the prompt must say the one thing the other loops never
    need to: change no code.
    """
    from .graph.model import PDLC_REVIEW_LOOP

    return loop == PDLC_REVIEW_LOOP


def _has_current_state(spec_dir: Any) -> bool:
    """Whether the work item's spec folder holds a ``current-state.md`` (issue-553).

    Existence only — the file is never opened here. Fails closed: no folder, a
    symlink (which could point outside the repository) or an unreadable entry
    is "no", and the prompt then says nothing about the file.
    """
    if not spec_dir:
        return False
    try:
        path = Path(spec_dir) / "current-state.md"
        return path.is_file() and not path.is_symlink() and os.access(path, os.R_OK)
    except (OSError, TypeError, ValueError):
        return False


def _line(name: str, /, **slots: object) -> str:
    """One indented line of the ``$graph_context`` block, from its prompt file.

    The prose lives in ``the_loop/prompts/graph-context/`` (issue-540); this module
    keeps only the logic that picks which lines render.
    """
    return "  " + prompts.render(f"graph-context/{name}", inline=True, **slots)


#: The prompt line for a work item whose spec chain is also one Claude artifact
#: (issue-471). The CLI cannot publish one — a Claude artifact is a tool of the
#: session — so the whole contract is this sentence and the skill's procedure.
CLAUDE_ARTIFACT_LINE = _line("claude-artifact")


#: The prompt line for a work item whose spec chain is one Claude doc instead
#: (issue-536). Fixed text, like the artifact line: the doc is a tool of the
#: session (the Claude Docs connector), and the skill carries the procedure.
CLAUDE_DOC_LINE = _line("claude-doc")


def _claude_artifact_line(url: str) -> str:
    """The Claude artifact line, naming ``url`` when the handoff imported one
    (issue-517, R7.4). Only an ``https://`` URL with no whitespace is named — the
    value is the-loop's own state, but it is checked again before it reaches a
    prompt; anything else renders the line exactly as before."""
    if not _is_https_url(url):
        return CLAUDE_ARTIFACT_LINE
    return _line("claude-artifact-handoff", url=url)


def _claude_doc_line(url: str) -> str:
    """The Claude doc line, naming ``url`` when the handoff imported one
    (issue-536) — under the same check as :func:`_claude_artifact_line`."""
    if not _is_https_url(url):
        return CLAUDE_DOC_LINE
    return _line("claude-doc-handoff", url=url)


def _is_https_url(url: str) -> bool:
    return (
        bool(url)
        and url.startswith("https://")
        and len(url) > len("https://")
        and not any(ch.isspace() or ch in '`<>"' for ch in url)
    )


def _handoff_lines(handoff: Mapping[str, Any], item_id: str) -> List[str]:
    """The ``handed off:`` line and its instruction (issue-517, design §C9).

    Every value is one the parser validated against a closed set (stage, entry,
    carrier), or the record's URL taken from the API's comment metadata — no
    text of the record's body reaches the prompt.
    """
    if not handoff:
        return []
    stage = str(handoff.get("stage") or "")
    enter = str(handoff.get("enter") or "")
    carried = str(handoff.get("carriedBy") or "")
    url = str(handoff.get("commentUrl") or "")
    if not _is_https_url(url):
        url = "(unknown)"
    return [
        _line("handed-off", stage=stage, enter=enter, carried=carried, url=url),
        _line("import-handoff", item_id=item_id),
    ]


def _surface_line(surface: str) -> str:
    """One sentence naming where the OUTER loop's artifacts are iterated.

    Composed from the-loop's own vocabulary and a value that is one of two
    literals — no payload text enters it (R3.6). The value is this **work
    item's** own, chosen by its author at `phase-selection` (issue-183); an
    unset one is the default, the work item itself.
    """
    if surface == "pull-request":
        return prompts.load("graph-context/surface-pull-request", inline=True)
    return prompts.load("graph-context/surface-work-item", inline=True)


def render_graph_context(
    ctx: Optional["GraphContext"],
    item_id: str,
    verdict: str = "",
    pr_number: Optional[int] = None,
    pr_repo: str = "",
) -> str:
    """The ``$graph_context`` prompt block (issue-148, D3).

    Empty when there is no context — the templates carry the variable
    unconditionally, and an out-of-graph repository renders byte-identical
    prompts modulo this empty substitution (R3.4). ``verdict`` carries a
    gate-first outcome (D4) so the session knows what the gate just decided
    about the event it is receiving.

    ``pr_number`` marks an **inner-loop** prompt (issue-172): the block then
    names the PR's own loop and its claim command carries ``--pr <n>`` — the
    report-back channel must address the loop the session is actually walking,
    or a PR session's claim would evaluate the work item's outer gates instead.
    ``pr_repo`` adds ``--pr-repo <owner>/<repo>`` for a pull request in a
    contributing repository (issue-183), for the same reason: without it the
    claim would address a *different* loop in the origin repository.

    Every sentence is a prompt file under ``prompts/graph-context/`` (issue-540).
    """
    if ctx is None or not ctx.current_node:
        return ""
    scope = (
        prompts.render(
            "graph-context/scope-pr", inline=True, pr_number=pr_number, item_id=item_id
        )
        if pr_number is not None
        else item_id
    )
    phase = (
        prompts.render("graph-context/phase", inline=True, phase=ctx.phase)
        if ctx.phase
        else ""
    )
    lines = [
        prompts.render("graph-context/header", inline=True, scope=scope),
        _line("node", node=ctx.current_node, phase=phase, status=ctx.status),
    ]
    if ctx.status == "pending":
        # issue-273: the work item has not entered this node yet, and this block is
        # the only thing standing between the auto-execute prompt and a session that
        # starts a phase nobody selected. Everything below — the reason, the gate
        # messages, the resume command, the claim command — describes a node that was
        # entered; none of it is true yet, so none of it is rendered.
        #
        # Worded for BOTH prompts. At a spawn the entry follows within moments, which
        # is the case this exists for. But an *event* prompt can carry a pending
        # context too — a session that predates the coupling, or one whose entry
        # faulted — and there the assignment never comes. So the last line makes the
        # stall speak instead of waiting: an agent that is never placed says so on the
        # work item rather than deciding for itself that it may begin.
        lines.append(_line("not-entered"))
        if ctx.actor == "human":
            lines.append(_line("human-gate-pending"))
        lines.append(_line("no-assignment"))
        lines.append(_line("own-state"))
        return "\n".join(lines)
    lines.extend(_handoff_lines(ctx.handoff, item_id))
    if ctx.reason:
        lines.append(_line("reason", reason=ctx.reason))
    for message in ctx.messages:
        lines.append(_line("gate", message=message))
    if verdict:
        lines.append(_line("verdict", verdict=verdict))
    if ctx.next_command:
        from .graph.model import slash_command

        lines.append(
            _line("resume", command=slash_command(ctx.next_command), item_id=item_id)
        )
    claim_suffix = f" --pr {pr_number}" if pr_number is not None else ""
    if pr_number is not None and pr_repo:
        claim_suffix += f" --pr-repo {pr_repo}"
    if pr_number is not None:
        lines.append(_line("iterate-pr"))
        if ctx.current_state:
            # issue-553: the session that writes the code is the one that most
            # needs the description of today's system. Fixed text and the id.
            lines.append(_line("current-state", item_id=item_id))
    elif _is_contribution(ctx.loop):
        # A contribution has no outer loop to place (issue-199), so it is not
        # told where to put one: its single artifact and its results belong on
        # the thread it was invited into.
        lines.append(_line("iterate-contribution"))
    elif _is_adhoc(ctx.loop):
        # An ad-hoc task has no spec chain at all (issue-225), so there is
        # nothing to place and nothing to iterate: the thread is the whole
        # surface, and a pull request is opened only if the change needs one.
        lines.append(_line("iterate-adhoc"))
    elif _is_review(ctx.loop):
        # A review authors nothing (issue-279): its whole product is judgement
        # on the thread, so the session is told the one rule the other loops
        # never need — hands off the code.
        lines.append(_line("iterate-review"))
    else:
        lines.append(_line("iterate-outer", surface=_surface_line(ctx.surface)))
        if ctx.current_state:
            # issue-553: fixed text and the id the header already carries. The
            # file's own content never enters the prompt.
            lines.append(_line("current-state", item_id=item_id))
        if ctx.claude_artifact:
            # Fixed text and one boolean (issue-471): no payload enters it. A
            # handed-off artifact's URL (issue-517) is checked before it is named.
            lines.append(_claude_artifact_line(ctx.claude_artifact_url))
        elif ctx.claude_doc:
            # The same rule for the doc (issue-536): fixed text, one boolean.
            lines.append(_claude_doc_line(ctx.claude_doc_url))
    lines.append(_line("complete", item_id=item_id, claim_suffix=claim_suffix))
    lines.append(_line("own-state"))
    return "\n".join(lines)


def _start(rt: Any, item: str, ref: str, handoff: Optional["HandoffRecord"]) -> Any:
    """``rt.start``, handing the record over only when there is one (issue-517)."""
    if handoff is None:
        return rt.start(item, ref)
    return rt.start(item, ref, handoff=handoff)


def _advance_on_event(rt: Any, item: str, ref: str, event: Mapping[str, Any]) -> Any:
    """Let the graph see an inbound event — the one seam for both loops.

    Every dispatcher call site reaches the runtime through here, so the rule that
    a comment does not grade an agent-owned node is decided once, in
    ``Runtime.advance_on_event``. An injected runtime (tests, embedders) that
    predates it has only ``advance``, and is driven as it always was.
    """
    settle = getattr(rt, "advance_on_event", None) or rt.advance
    return settle(item, ref=ref, event=event)


class GraphLink:
    """Drives the process graph from ingress events. Never raises."""

    def __init__(
        self,
        config: GraphLinkConfig,
        control: Optional[ControlConfig] = None,
        control_store: Optional[ControlStore] = None,
        authorized_users: Optional[Sequence[str]] = None,
        assignment_sink: Optional[Any] = None,
        cli_config: Optional[Mapping[str, Any]] = None,
        principals: Optional[Sequence[Any]] = None,
    ):
        self.config = config
        # The CLI config, read for one thing (issue-475): which repository a
        # Jira work item's code lives in (`integrations.jira.projects`). A
        # GitHub work item's repository is its ref's own, so None changes nothing.
        self.cli_config: Mapping[str, Any] = cli_config or {}
        self.control = control or ControlConfig()
        self.control_store = control_store
        self.authorized_users = list(authorized_users or [])
        # What a human gate accepts (issue-475): the GitHub logins, plus — on a
        # deployment with Jira — the Jira ids as `jira:<id>` and the relay
        # author. Exactly `authorized_users` on a GitHub-only one.
        from .sessions.refs import jira_site

        self.gate_authorized = gate_authorized_users(
            self.authorized_users,
            list(principals or []),
            jira=bool(jira_site(self.cli_config)),
        )
        # The graph-assigns channel (issue-172): a callable
        # ``(work_item, pr_number, text) -> bool`` the dispatcher provides so
        # the `deliver-assignment` entry hook can push an entered node's
        # assignment into the loop's bound session. None on the CLI path — the
        # hook then skips, because a claiming session already reads the same
        # facts from its command's envelope.
        self.assignment_sink = assignment_sink
        # The frozen-graph channel (issue-177): a callable
        # ``(work_item, frozen) -> None`` the dispatcher provides so the
        # phase-selection gate's frozen graph reaches the portable session
        # record. None on the CLI path — `work-item-state.json` is the
        # authoritative copy and is checked in anyway.

    # -- entry points -----------------------------------------------------------

    @staticmethod
    def _armed_on_its_own_pull_request(
        work_item: WorkItemRef, routed: Optional[Any]
    ) -> bool:
        """Whether the work item just armed **is** a pull request (issue-370, R7.1).

        Asked of the arming event, which is the one place that knows: GitHub
        said whether it was about a pull request or an issue, and
        :func:`~the_loop.webhook.router.pr_work_item` is the same parse the
        dispatcher already uses to name a PR. Not inferred from the loop that
        was selected — ``the-loop contribute`` can join an issue as readily as a
        pull request — and not asked of GitHub, which is the round trip this
        work item removed.

        ``False`` for anything it cannot read, which is the safe direction: a
        missing self row costs a reader the uniformity, while a wrong one would
        put a pull request in a work item's checked-in state on a guess.
        """
        if routed is None:
            return False
        from .webhook.router import pr_work_item

        try:
            pr = pr_work_item(
                getattr(routed, "event", ""), getattr(routed, "payload", {}) or {}
            )
        except Exception as exc:  # noqa: BLE001 — a payload never breaks arming
            logger.debug(
                "could not tell whether %s is a pull request: %s", work_item.ref, exc
            )
            return False
        return pr is not None and pr.ref == work_item.ref

    def _record_self_pull_request(self, rt, item, work_item: WorkItemRef) -> None:
        """Record "this pull request IS the work item" in its own state file.

        The other half of issue-370's rule, and the owner's ruling on PR #372:
        the abstract entity the-loop manages is a **work item**, whatever
        represents it — a GitHub issue, a Jira story, a pull request — so a pull
        request armed by ``the-loop review`` or ``the-loop contribute`` is
        recorded in ``pullRequests[]`` exactly as one the-loop opened for an
        issue is. One list, one answer to "which pull requests does this work
        item involve?", and ``self: true`` to say which of the two relations
        this row has.

        Idempotent through :meth:`WorkItemState.link_pr`, so every later arming
        event re-records nothing.
        """
        from .graph.state import WorkItemState

        state_dir = rt.state_dir(rt.work_item(item))
        state = WorkItemState.load(state_dir, item)
        entry = state.link_pr(
            work_item.ref,
            repository=origin_repository(work_item, self.cli_config),
            number=work_item.number,
            url=work_item.url,
            linked_by="session",
            is_self=True,
        )
        if entry is None:
            return
        state.save(state_dir)
        eventlog.emit(
            "graph.pull_request_linked",
            work_item=work_item.ref,
            pull_request=work_item.ref,
            via="self",
        )

    def on_arm(
        self,
        work_item: WorkItemRef,
        cwd: str,
        routed: Optional[Any] = None,
        handoff: Optional["HandoffRecord"] = None,
    ) -> bool:
        """Enter the graph for a work item that has just been armed — before any
        session exists — and say whether its spawn should WAIT (issue-358, R8).

        **True means "do not spawn yet".** The pointer is parked on the graph's
        own start node and that node is a *human* gate — ``phase-selection`` for
        the outer loop, ``goal-definition`` for a contribution — which is work
        the **daemon itself** does: the hook posts the checklist through the CLI's
        github integration, not through an agent. Until somebody answers it there
        is nothing for a session to do, so spawning one buys a tmux session and a
        harness process that sit at a gate. The first spawn then happens *after*
        the answer is frozen, which is what lets it already carry the work item's
        chosen model.

        The reorder keeps the reason the old order existed
        (``_spawn_tmux``: *"a failed spawn must not leave a labelled ticket
        pointing at a node nobody stands on"*), because a pointer parked here
        stands on a node the daemon services.

        Every event on the arming path passes through here while the pointer is
        parked, and each attempts one advance with that event's comments — which
        is how the ``the-loop execute`` comment freezes the selection and unparks
        the item when it has no session to be delivered into. issue-199's
        hand-off is unchanged, only earlier: the arming comment is attached to
        the same first advance it always was.

        Deliberately narrow, so nothing can be stranded: only the **start** node
        defers, and only while it is still the current one. A pointer that has
        moved, an agent node, a graph that is disabled, a foreign checkout, a
        missing spec-id convention — every one of them returns False and the
        caller spawns exactly as it does today.

        ``handoff`` (issue-517) is the record the dispatcher found on the issue;
        :meth:`Runtime.start` freezes it only on a fresh entry. Passed only when
        there is one, so a runtime built for the older call shape is unchanged.
        """

        def call(rt, item):
            _start(rt, item, work_item.ref, handoff)
            if self._armed_on_its_own_pull_request(work_item, routed):
                self._record_self_pull_request(rt, item, work_item)
            if not self._parked_on_a_human_start_gate(rt, item):
                return False
            rt.advance(
                item,
                ref=work_item.ref,
                event={"comments": comments_from(routed, self.gate_authorized)},
            )
            return self._parked_on_a_human_start_gate(rt, item)

        return bool(self._guarded("start", work_item, cwd, call))

    def on_spawn(
        self,
        work_item: WorkItemRef,
        cwd: str,
        session_id: str = "",
        runner: str = "",
        routed: Optional[Any] = None,
        handoff: Optional["HandoffRecord"] = None,
    ) -> None:
        """A session was spawned — enter the graph's start node.

        Idempotent by way of :meth:`Runtime.start`, which returns ``None`` for a
        work item that already has a pointer: a redelivered spawn, or a session
        respawned after a crash, never rewinds it. Either way the **session
        binding** is (re)recorded (issue-148, D6): `session: inherit` gates read
        it, and a respawned session is the new inheritance target.

        **A start node that is a human gate is then evaluated once** (issue-199),
        with the spawning event's comments attached. The comment that spawns a
        session is very often the one that answers the gate it lands on — the
        arming ``the-loop contribute`` carries the goal, by design (issue-185) —
        and it is the one comment a gate can never be handed later, because the
        control path consumes it rather than forwarding it. Without this the
        work item sits at its first node until some *unrelated* event happens to
        arrive, which is the second half of issue-199: a contribution that
        stated its goal up front still needed a second command to move.

        Deliberately narrow. Only a **fresh** entry evaluates (a respawn's
        ``start`` returns ``None``), and only a **human** node: an agent node's
        exit chain gates checked-in artifacts the session has not been given a
        chance to write, so running it here would count a failed attempt against
        work that has not begun. Waiting is the ordinary outcome and costs
        nothing but a parked pointer with a reason on it — which is more than the
        gate said before.
        """

        def call(rt, item):
            report = _start(rt, item, work_item.ref, handoff)
            if self._armed_on_its_own_pull_request(work_item, routed):
                # Also on the spawn path: `on_arm` records it for a work item
                # that parked at a gate, and this covers one that never did.
                self._record_self_pull_request(rt, item, work_item)
            if report is None or not self._entered_a_human_gate(rt, report):
                return
            rt.advance(
                item,
                ref=work_item.ref,
                event={"comments": comments_from(routed, self.gate_authorized)},
            )

        self._guarded("start", work_item, cwd, call)

    def on_event(self, work_item: WorkItemRef, cwd: str, routed) -> Optional[Any]:
        """An event reached a session — advance at most one node boundary.

        The event's comments ride along as ``HookContext.event["comments"]``, so
        a human-approval node's ``classify-feedback`` finally has the input it
        was written to read. ``block``/``wait`` need no handling here: the
        runtime leaves the pointer where it is — and, on an agent-owned node no
        hook of which reads the event, records nothing.

        Returns the runtime's :class:`NodeReport` when the graph ran, ``None``
        on any skip or fault (issue-148, D4) — the consult-first path renders
        the gate's verdict into the prompt it delivers.
        """
        event = {"comments": comments_from(routed, self.gate_authorized)}
        return self._guarded(
            "advance",
            work_item,
            cwd,
            lambda rt, item: _advance_on_event(rt, item, work_item.ref, event),
        )

    def on_close(self, work_item: WorkItemRef, cwd: str) -> None:
        """The item's session ended (issue-148, D6) — nothing to record here now.

        The graph kept a `session` block in the checked-in state file and marked
        it dead from here. Issue-368 moved the binding to the machine's own
        session registry, which the close path already transitions to ``closed``:
        `session: inherit` asks the registry, so a closed record answers "no live
        session" without a second copy of the fact in a repository. Kept as a
        no-op entry point because both ingresses call it on every close and the
        seam is worth keeping named.
        """
        return None

    def on_cleanup(self, work_item: WorkItemRef, cwd: str, reason: str = "") -> None:
        """The item's LOCAL resources are about to go — record it (issue-186).

        Called **before** anything is torn down, because the node's entry chain
        writes into the very checkout the cleanup then removes: the phase label
        reaches the ticket and the work-item state reaches the working tree while
        that tree still exists.

        One deliberate difference from every other entry point here: the
        ``_awaiting_start`` gate is not applied. That gate exists to stop work
        *starting* on an item nobody armed — but cleanup runs at the end of the
        life cycle, and a work item is disarmed by the very command that asks for
        it, so applying the gate would make the graph silently skip the one
        transition it is meant to record.

        Best-effort like everything here: a loop with no ``cleanup`` node, a
        checkout that is gone, or a work item with no spec directory all leave
        the teardown itself untouched.
        """
        self._guarded(
            "clean",
            work_item,
            cwd,
            lambda rt, item: rt.cleanup(item, ref=work_item.ref, reason=reason),
            require_started=False,
        )

    def context(self, work_item: WorkItemRef, cwd: str) -> Optional[GraphContext]:
        """Resolve the item's work-item state, read-only (issue-148, D2).

        Runs behind the same gate order as the driving entry points — the
        ownership proof still precedes any checkout read — but runs **no**
        chain and mutates nothing. ``None`` means "unknown or not applicable",
        and every caller treats that as "deliver without context" (R3.3).
        """
        return self._guarded(
            "context", work_item, cwd, lambda rt, item: self._context_from(rt, item)
        )

    def delivers(self, work_item: WorkItemRef, pr: WorkItemRef, cwd: str) -> bool:
        """Whether ``work_item``'s checked-in state lists ``pr`` as a delivery.

        The proof a collaborator grant is extended on. Only a row
        ``the-loop sessions link-pr`` wrote counts: ``linkedBy: session``, and not
        the work item itself. A ``linkedBy: event`` row is what routing inferred
        from a branch name or a closing keyword in older state files, and anyone who
        can open a pull request can author those.

        Read-only, behind the same gates as :meth:`context` — the checkout must
        be the work item's own — and ``False`` whenever it cannot tell: a
        disabled graph, a foreign checkout, a state file that is missing or does
        not parse.
        """

        def call(rt, item):
            from .graph.state import WorkItemState

            state = WorkItemState.load(rt.state_dir(rt.work_item(item)), item)
            entry = state.pull_request(pr.ref)
            return (
                entry is not None and entry.linked_by == "session" and not entry.is_self
            )

        return self._guarded("context", work_item, cwd, call) is True

    def terminal_record(
        self, work_item: WorkItemRef, cwd: str
    ) -> Optional[Dict[str, Any]]:
        """How the work item ended, copied from its checkout (issue-452).

        Read by the close path **before** the checkout is removed, because the
        state file it copies lives in that checkout and nothing else holds it.
        The same ownership and containment gates as :meth:`context`, run outside
        the state lock (it writes nothing), with two differences: the start
        requirement is off — the closure is about to disarm the item, and a
        finished item's ending is exactly what is wanted — and a checkout with
        no spec directory is simply ``None``, not a recorded skip: a ticket that
        never had one has no walk to record. ``None`` whenever it cannot tell.
        """
        from .archive import terminal_record

        return self._guarded(
            "archive",
            work_item,
            cwd,
            lambda rt, item: (
                terminal_record(rt, item) if rt.spec_dir(item).is_dir() else None
            ),
            require_started=False,
        )

    # -- the inner loop (issue-172): one pdlc-pr-loop per pull request ----------

    def on_pr_spawn(
        self,
        work_item: WorkItemRef,
        pr: WorkItemRef,
        cwd: str,
        session_id: str = "",
        runner: str = "",
    ) -> None:
        """A pull request's endpoint was spawned — enter its inner loop.

        The inner loop starts at ``implementation``: everything before it —
        requirements, design, the task DAG — is the work item's, decided once
        at the outer level. Idempotent exactly as :meth:`on_spawn` is.
        """

        def call(rt, item):
            rt.start(item, pr.ref)

        self._guarded(
            "start",
            work_item,
            cwd,
            call,
            pr_number=pr.number,
            pr_repo=_pr_repo(work_item, pr, self.cli_config),
        )

    def on_pr_event(
        self, work_item: WorkItemRef, pr: WorkItemRef, cwd: str, routed
    ) -> Optional[Any]:
        """An event reached a PR's endpoint — advance ITS loop, never the outer.

        The outer loop hears about the inner ones exactly once, at the
        ``await-inner-loops`` seam, by reading their checked-in state — not by
        being advanced from a PR's events. That one-way flow is what keeps a PR
        from walking the work item past gates the work item has not earned.
        """
        event = {"comments": comments_from(routed, self.gate_authorized)}
        return self._guarded(
            "advance",
            work_item,
            cwd,
            lambda rt, item: _advance_on_event(rt, item, pr.ref, event),
            pr_number=pr.number,
            pr_repo=_pr_repo(work_item, pr, self.cli_config),
        )

    def pr_context(
        self, work_item: WorkItemRef, pr: WorkItemRef, cwd: str
    ) -> Optional[GraphContext]:
        """The inner loop's state, read-only — the PR session's prompt context."""
        return self._guarded(
            "context",
            work_item,
            cwd,
            lambda rt, item: self._context_from(rt, item),
            pr_number=pr.number,
            pr_repo=_pr_repo(work_item, pr, self.cli_config),
        )

    def on_pr_linked(
        self,
        work_item: WorkItemRef,
        pr: WorkItemRef,
        cwd: str,
    ) -> None:
        """Record in the work item's own file that ``pr`` delivers it (issue-368).

        A pull request is a remote entity of the **repository**, so it belongs on
        the work item's branch — where CI, a reviewer and another machine can all
        see it — and not only in `<state.root>/local/<slug>.json`, which never
        travels and which a hand-off therefore lost.

        **One writer** (issue-370, R2.1): the session that opened the pull
        request, through `the-loop sessions link-pr`. Until then the first event
        that routed for a pull request wrote here too, with ``linkedBy:
        "event"`` — so a fork branch named `issue-<n>`, or a body saying
        `fixes #<n>`, was enough to add a row to a committed file for a pull
        request nobody on the work item had heard of. Delivery still reads those
        linkage sources; this list no longer does.

        Idempotent by ref, like the registry's own linking, so re-running the
        link costs nothing. Best-effort like everything here: a state write that
        could not be taken is reported and the session carries on.
        """

        def call(rt, item):
            from .graph.state import WorkItemState

            wi = rt.work_item(item)
            state_dir = rt.state_dir(wi)
            state = WorkItemState.load(state_dir, item)
            entry = state.link_pr(
                pr.ref,
                repository=origin_repository(pr, self.cli_config),
                number=pr.number,
                url=pr.url,
                linked_by="session",
                # A Jira item's state names it by id, so its origin repository —
                # which decides the PR's layout — is passed (issue-475). A GitHub
                # item's is read off the state as before.
                origin=_layout_origin(work_item, self.cli_config),
            )
            if entry is None:
                return
            state.save(state_dir)
            eventlog.emit(
                "graph.pull_request_linked",
                work_item=work_item.ref,
                pull_request=pr.ref,
                via="session",
            )

        self._guarded("advance", work_item, cwd, call)

    def on_pr_state(
        self, work_item: WorkItemRef, pr: WorkItemRef, cwd: str, state: str
    ) -> None:
        """Record a pull request's upstream state in the work item's own file.

        ``merged`` or ``closed``, written by the daemon's one close path
        (issue-368, R2.2). The session endpoint's own ``status`` is a handle's
        status and is closed separately — a tmux session retained after a merge
        is still attachable, which is a different fact from "this pull request
        is merged".
        """

        def call(rt, item):
            from .graph.state import WorkItemState

            wi = rt.work_item(item)
            state_dir = rt.state_dir(wi)
            recorded = WorkItemState.load(state_dir, item)
            if recorded.set_pr_state(pr.ref, state) is None:
                return
            recorded.save(state_dir)

        self._guarded("advance", work_item, cwd, call)

    def on_pr_close(
        self, work_item: WorkItemRef, pr: WorkItemRef, cwd: str, merged: bool
    ) -> None:
        """The PR closed. Merged → its loop is driven to ``complete``, audited.

        A merge is the PR's approval, delivered as a GitHub state change rather
        than a reviewable comment — so the pointer is moved with the runtime's
        ``force``, which records the transition as forced and leaves every
        bypassed gate's verdict intact (issue-109 R10: a force moves the
        pointer, never forges a verdict). ``await-inner-loops`` reads only the
        pointer, so the outer loop unblocks; ``check --recompute`` still shows
        exactly which inner gates never ran. A PR closed WITHOUT merging keeps
        its pointer where it was: the work was abandoned, not finished, and the
        outer gate holding on it is the process noticing.
        """
        if not merged:
            return

        def call(rt, item):
            from .graph.runtime import force
            from .graph.state import WorkItemState

            state = WorkItemState.load(rt.state_dir(rt.work_item(item)), item)
            if not state.current_node:
                return  # never started: nothing to finish, nothing to await
            if state.current_node == "complete":
                return
            force(
                rt,
                item,
                "complete",
                reason=f"pull request {pr.ref} merged",
                actor="the-loop",
                ref=pr.ref,
            )

        self._guarded(
            "advance",
            work_item,
            cwd,
            call,
            pr_number=pr.number,
            pr_repo=_pr_repo(work_item, pr, self.cli_config),
        )

    def on_inner_loop_finished(self, work_item: WorkItemRef, cwd: str) -> Optional[Any]:
        """An inner loop finished — re-run the OUTER node's exit chain (issue-538).

        Until issue-538 nothing re-evaluated ``await-inner-loops`` when an inner
        loop reached ``complete``, so a work item sat at ``implementation`` after
        its last pull request merged. The dispatcher calls this right after it
        drove (or saw) an inner loop to ``complete``.

        Only when the outer pointer is **parked** on its current node — a
        previous evaluation answered ``wait`` — and that node's exit chain
        contains ``await-inner-loops``. Anything else is left untouched: this is
        a re-run of a gate that was waiting on inner loops, never a way for an
        inner event to walk the work item. A pass advances through the runtime's
        ordinary ``advance``, so the entered node's ``deliver-assignment`` hook
        reaches the work item's session (the one-way rule holds: the pointer
        moves only on the outer node's own chain).

        Returns the runtime's :class:`NodeReport` when the chain ran, ``None``
        otherwise (skipped, not parked, no inner gate, or a fault).
        """

        def call(rt, item):
            from .graph.hooks.loops import waits_on_inner_loops
            from .graph.state import WorkItemState

            state = WorkItemState.load(rt.state_dir(rt.work_item(item)), item)
            node_id = state.current_node
            parked = state.parked or {}
            if not node_id or parked.get("node") != node_id:
                eventlog.emit(
                    "graph.outer_reevaluated",
                    work_item=work_item.ref,
                    node=node_id or None,
                    outcome="not-parked",
                )
                return None
            if not waits_on_inner_loops(rt.graph.node(node_id)):
                eventlog.emit(
                    "graph.outer_reevaluated",
                    work_item=work_item.ref,
                    node=node_id,
                    outcome="no-inner-gate",
                )
                return None
            report = rt.advance(item, ref=work_item.ref, event={"comments": []})
            eventlog.emit(
                "graph.outer_reevaluated",
                work_item=work_item.ref,
                node=node_id,
                status=report.status,
                outcome=report.outcome or None,
            )
            return report

        return self._guarded("advance", work_item, cwd, call)

    def inner_loop_gate(
        self, work_item: WorkItemRef, cwd: str
    ) -> Optional[Tuple[str, bool]]:
        """``(outer current node, does it wait on await-inner-loops)``, read-only.

        What a ``closed`` notice says about the gate a pull request closed
        without merging is now holding (issue-538, R1.6). ``None`` on any skip.
        """

        def call(rt, item):
            from .graph.hooks.loops import waits_on_inner_loops
            from .graph.state import WorkItemState

            state = WorkItemState.load(rt.state_dir(rt.work_item(item)), item)
            node_id = state.current_node
            if not node_id:
                return None
            return node_id, waits_on_inner_loops(rt.graph.node(node_id))

        return self._guarded("context", work_item, cwd, call)

    # -- internals --------------------------------------------------------------

    def _guarded(
        self,
        action: str,
        work_item: WorkItemRef,
        cwd: str,
        call,
        pr_number: Optional[int] = None,
        pr_repo: str = "",
        require_started: bool = True,
    ) -> Optional[Any]:
        """Run ``call`` behind every skip path, swallowing any failure.

        ``require_started`` is the one gate a caller may switch off, and exactly
        one does: :meth:`on_cleanup` (issue-186). Every other action here would
        be *starting work*, which is what the start requirement exists to hold
        back; releasing a finished item's resources is the opposite end of the
        life cycle, and the item is disarmed by the command that asks for it.

        The gate order is load-bearing: ``_checkout_belongs_to`` runs **before**
        anything in the checkout is touched, because the spec id is derived from
        the issue number alone and a foreign checkout's ``docs/specs/issue-15``
        belongs to a different project (issue-113 A6). The set of skipped work
        items is unchanged by the order — both are pure predicates over disjoint
        inputs — only which reason is reported when both would fire, and a
        foreign checkout is the more important of the two.
        """
        if not self.config.enabled:
            return None
        item_id = spec_id_for(work_item)
        if item_id is None:
            logger.debug(
                "no spec-id convention for %s; not %sing its graph",
                work_item.ref,
                action,
            )
            return None
        if require_started and self._awaiting_start(work_item):
            logger.debug(
                "%s has not been started; not %sing its graph", work_item.ref, action
            )
            return None
        root = Path(cwd or ".")
        if not self._checkout_belongs_to(root, work_item):
            logger.warning(
                "%s is not a checkout of %s/%s, so a work item directory there "
                "belongs to a different project; not %sing a graph in it",
                root,
                work_item.owner,
                work_item.repo,
                action,
            )
            return None
        spec_dir = self._spec_dir()
        if not _is_contained(root, spec_dir):
            logger.warning(
                "%s resolves its spec directory to %r, which is outside the "
                "checkout; not %sing a graph there",
                root,
                spec_dir,
                action,
            )
            self._skipped(action, work_item, "spec-dir-outside-checkout", spec_dir)
            return None
        loop = (
            self._outer_loop_name(root, spec_dir, item_id, work_item)
            if pr_number is None
            else ""
        )
        if (
            action not in _SPEC_DIR_OPTIONAL_ACTIONS
            and not (root / spec_dir / item_id).is_dir()
        ):
            logger.debug(
                "no %s/%s under %s; not %sing its graph",
                spec_dir,
                item_id,
                root,
                action,
            )
            self._skipped(action, work_item, "no-spec-dir", spec_dir)
            return None
        try:
            # The outer loop's call keeps its pre-issue-172 shape so an injected
            # runtime factory (tests, embedders) built for two arguments still
            # serves every outer-path caller. A contribution item (issue-185)
            # is the one exception: its resolved loop name rides along.
            origin = origin_repository(work_item, self.cli_config)
            if pr_number is None:
                runtime = (
                    self._build_runtime(
                        str(root), spec_dir, loop=loop, origin_repo=origin
                    )
                    if loop
                    else self._build_runtime(str(root), spec_dir, origin_repo=origin)
                )
            else:
                runtime = self._build_runtime(
                    str(root),
                    spec_dir,
                    pr_number=pr_number,
                    pr_repo=pr_repo,
                    origin_repo=origin,
                )
            if action in _READ_ACTIONS:
                return call(runtime, item_id)
            if self.assignment_sink is not None:
                # Bind the graph-assigns channel to THIS loop, so an entered
                # node's `deliver-assignment` hook reaches the session walking
                # it — the record's own for the outer loop, the PR's endpoint
                # for an inner one.
                sink, wi, prn = self.assignment_sink, work_item, pr_number
                runtime.config = {
                    **runtime.config,
                    "assignmentDeliver": lambda text: sink(wi, prn, text),
                    "assignmentPr": pr_number,
                    "assignmentPrRepo": pr_repo,
                }
            # Write actions hold the work-item-state lock (issue-148): the session's
            # `graph complete` is a second writer beside this daemon, and the
            # load→mutate→save windows must not interleave. `context` stays
            # outside the lock — it is a pure read, and a stale read costs a
            # slightly stale prompt, never a wrong pointer. flock is not
            # reentrant across file handles, so everything `call` reaches must
            # not re-acquire it.
            from .graph.state import state_lock

            # The lock lives beside the state it serialises: the outer loop's
            # writers contend on the spec dir, an inner loop's on its own
            # pr-loops/pr-<n>/ — so two PRs' loops never block each other.
            lock_dir = root / spec_dir / item_id
            if pr_number is not None:
                # The folder the runtime itself resolved, so the
                # lock sits beside the state whichever spelling named the PR.
                lock_dir = runtime.state_dir(runtime.work_item(item_id))
            with state_lock(lock_dir):
                return call(runtime, item_id)
        except Exception as exc:  # noqa: BLE001 — a graph fault must not cost a delivery
            logger.error(
                "graph %s for %s failed: %s", action, work_item.ref, exc, exc_info=True
            )
            eventlog.emit(
                "graph.link_failed",
                level="error",
                work_item=work_item.ref,
                action=action,
                error=str(exc),
            )
            return None

    @staticmethod
    def _parked_on_a_human_start_gate(rt: Any, item_id: str) -> bool:
        """Whether the pointer is still on the graph's own start node, and that
        node waits on a human (issue-358, R8).

        The predicate the deferred spawn turns on, and the reason it cannot
        strand anything: it is false the moment the pointer moves, false for an
        agent node, and false for any graph whose start node is not a gate — an
        inner ``pdlc-pr-loop`` among them. Anything unreadable answers *no*, so a
        fault spawns a session rather than withholding one.
        """
        from .graph.state import WorkItemState

        try:
            item = rt.work_item(item_id)
            state_dir = (
                rt.state_dir(item) if hasattr(rt, "state_dir") else item.spec_dir
            )
            current = WorkItemState.load(state_dir, item_id).current_node
            if not current or current != rt.graph.start:
                return False
            return rt.graph.node(current).actor == "human"
        except Exception as exc:  # noqa: BLE001 — a fake runtime, a vanished node
            logger.debug(
                "could not decide whether %s is parked at its gate: %s", item_id, exc
            )
            return False

    @staticmethod
    def _entered_a_human_gate(rt: Any, report: Any) -> bool:
        """Whether the node just entered waits on a human (issue-199).

        Read from the compiled graph the runtime is walking, so the contribution
        loop's ``goal-definition``, the outer loop's ``phase-selection`` and any
        graph a repository supplies all answer for themselves. Anything
        unreadable answers *no*: not evaluating a gate leaves the work item
        exactly where the pre-issue-199 code left it, which is the safe side.
        """
        try:
            return rt.graph.node(str(getattr(report, "node", ""))).actor == "human"
        except Exception as exc:  # noqa: BLE001 — a fake runtime, or a node that went
            logger.debug("could not resolve the entered node's actor: %s", exc)
            return False

    @staticmethod
    def _pending_context(rt: Any, state: Any) -> Optional[GraphContext]:
        """Where a work item that has not entered the graph is about to stand (issue-273).

        The dispatcher resolves the context **before** it spawns and enters the graph
        **after** (issue-148, D5: a failed spawn must not leave a labelled ticket
        pointing at a node nobody stands on). So at the one moment the auto-execute
        prompt is written, a fresh work item has no pointer — and returning ``None``
        there rendered an empty process-state block, which is how a spawned session
        came to walk into ``requirements-definition`` with the outer loop's one
        ``required: true`` node, ``phase-selection``, never having run.

        The graph's own ``start`` is that answer, and reading it costs nothing and
        writes nothing. Declared skips are deliberately **not** applied: they are made
        *at* ``phase-selection``, which is not skippable, so the start node is the start
        node — and re-deriving a route here would be this module guessing at a walk it
        is documented never to move.

        ``None`` when the graph cannot be read at all (a fake runtime, a graph that
        failed to compile): the block is then empty, exactly as before.
        """
        try:
            node = rt.graph.node(rt.graph.start)
        except Exception as exc:  # noqa: BLE001 — an unreadable graph renders nothing
            logger.debug("could not resolve the graph's start node: %s", exc)
            return None
        return GraphContext(
            current_node=node.id,
            phase=node.phase,
            status="pending",
            reason="",
            messages=(),
            # Not rendered for a pending node (see `render_graph_context`): a command
            # that has not been assigned is not a command to run.
            next_command=node.command,
            actor=node.actor,
            surface=str(getattr(state, "surface", "") or ""),
            loop=str(getattr(state, "loop", "") or ""),
            claude_artifact=getattr(state, "claude_artifact", False) is True,
            claude_doc=getattr(state, "claude_doc", False) is True,
            handoff=dict(getattr(state, "handoff", None) or {}),
            claude_artifact_url=str(getattr(state, "claude_artifact_url", "") or ""),
            claude_doc_url=str(getattr(state, "claude_doc_url", "") or ""),
        )

    @staticmethod
    def _context_from(rt: Any, item_id: str) -> Optional[GraphContext]:
        """Derive a :class:`GraphContext` from state + graph, mutating nothing.

        Reads the runtime's OWN state location (issue-172): an inner-loop
        runtime's context comes from its ``pr-loops/pr-<n>/`` state, so a PR
        session's prompt describes the loop that session is walking — never the
        outer pointer.
        """
        from .graph.state import WorkItemState

        item = rt.work_item(item_id)
        state_dir = rt.state_dir(item) if hasattr(rt, "state_dir") else item.spec_dir
        state = WorkItemState.load(state_dir, item_id)
        if not state.current_node:
            return GraphLink._pending_context(rt, state)
        node = rt.graph.node(state.current_node)
        rec = state.nodes.get(node.id)
        reason, messages = "", ()
        if node.terminal and rec is not None and rec.outcome:
            status = "complete"
        elif state.parked:
            status = "waiting" if node.actor == "human" else "parked"
            reason = str(state.parked.get("reason") or "")
        elif rec is not None and rec.last_block:
            status = "escalated" if rec.attempts >= node.max_attempts else "blocked"
            messages = (rec.last_block,)
        else:
            status = "in-progress"
        return GraphContext(
            current_node=node.id,
            phase=node.phase,
            status=status,
            reason=reason,
            messages=messages,
            next_command=node.command,
            actor=node.actor,
            # The work item's own frozen choice (issue-183) — read from the
            # same state this context comes from, because the prompt is
            # rendered far from the runtime and there is no config to ask.
            surface=str(getattr(state, "surface", "") or ""),
            # And which loop it is walking (issue-185), for the one prompt line
            # that differs between owning a work item and contributing to one.
            loop=str(getattr(state, "loop", "") or ""),
            terminal=bool(getattr(node, "terminal", False)),
            delivered_by_merge=any(
                getattr(pr, "state", "") == "merged"
                for pr in getattr(state, "pull_requests", []) or []
            ),
            claude_artifact=getattr(state, "claude_artifact", False) is True,
            claude_doc=getattr(state, "claude_doc", False) is True,
            handoff=dict(getattr(state, "handoff", None) or {}),
            claude_artifact_url=str(getattr(state, "claude_artifact_url", "") or ""),
            claude_doc_url=str(getattr(state, "claude_doc_url", "") or ""),
            current_state=_has_current_state(getattr(item, "spec_dir", None)),
        )

    @staticmethod
    def _skipped(
        action: str, work_item: WorkItemRef, reason: str, spec_dir: str
    ) -> None:
        """Record a skip that would otherwise be invisible (issue-123).

        A work item that is labelled, armed and spawned but whose graph never
        moves is worth one line in ``the-loop events``: at ``logger.debug`` the
        operator saw a successful delivery and an inert graph with nothing
        joining the two.

        Only the two spec-directory refusals record. The others already have a
        voice: ``enabled: false`` is the operator's own switch, a non-GitHub ref
        is not a work item the graph can name, ``_awaiting_start`` is already
        logged by the dispatcher as ``dispatch.dropped`` with
        ``reason: awaiting-start``, and a foreign checkout is a ``warning``.
        """
        eventlog.emit(
            "graph.skipped",
            work_item=work_item.ref,
            action=action,
            reason=reason,
            spec_dir=spec_dir,
        )

    def _outer_loop_name(
        self, root: Path, spec_dir: str, item_id: str, work_item: WorkItemRef
    ) -> str:
        """Which outer-path loop this work item walks — ``""`` for the default.

        State-first, control-record-second (issue-185): once a loop has
        started, `work-item-state.json`'s recorded ``loop`` is the fact and a later
        control command cannot re-shape a walk in progress; before the first
        start, the arming command recorded in the portable control record is
        the declared intent (``contribute`` → the contribution loop, ``do`` →
        the ad-hoc loop, issue-225; any arming command the operator bound to a
        graph of their own, issue-343). Only a shipped **outer-path** loop or a
        loop the operator declares is ever returned — the state file is
        agent-writable, so an invented name reads as the default rather than
        choosing a graph (fail closed).
        """
        from .graph.model import (
            LOOP_FOR_CONTROL_COMMAND,
            PDLC_WORK_ITEM_LOOP,
            resolve_outer_loop,
        )
        from .graph.state import WorkItemState

        declared = self.control.loops

        def selectable(name: str) -> Optional[str]:
            # A name that selects a loop: the default (as "") or a non-default
            # outer-path loop the operator may choose; None when it selects
            # nothing — empty, invented, or a graph no longer declared.
            if name == PDLC_WORK_ITEM_LOOP:
                return ""
            chosen = resolve_outer_loop(name, declared)
            return chosen or None

        try:
            state = WorkItemState.load(root / spec_dir / item_id, item_id)
            recorded = str(getattr(state, "loop", "") or "")
        except Exception as exc:  # noqa: BLE001 — an unreadable state is the default
            logger.debug("could not read %s's recorded loop: %s", item_id, exc)
            recorded = ""
        if recorded:
            return resolve_outer_loop(recorded, declared)
        command = START
        if self.control_store is not None:
            try:
                record = self.control_store.get(work_item)
                if record is not None:
                    # The operator's own loop the arming command selected
                    # (issue-343), through the same fail-closed resolver the
                    # state file goes through.
                    chosen = selectable(record.loop)
                    if chosen is not None:
                        return chosen
                    command = record.command
            except Exception as exc:  # noqa: BLE001
                logger.debug("could not read %s's control record: %s", item_id, exc)
        # No loop recorded — a CLI `sessions start`, a label spawn with no start
        # required, an older record, or a record naming a graph no longer
        # declared: the command's CURRENT binding (issue-343), else what it
        # selects when nobody bound it.
        bound = selectable(self.control.bindings.get(command, ""))
        if bound is not None:
            return bound
        return resolve_outer_loop(LOOP_FOR_CONTROL_COMMAND.get(command, ""))

    def _spec_dir(self) -> str:
        """Where this daemon's work items keep their specs, as the operator declared.

        ``routing.graph.specDir``, else the shipped default — one value for every
        checkout this daemon drives (issue-352). Resolved **once** per call and
        threaded into both the ``is_dir()`` gate and the runtime, so the directory
        the skip decision is made on and the directory ``work-item-state.json`` is
        written into cannot drift apart (issue-123 R2.1).

        Returned **whether or not it is usable**; containment is the caller's gate
        (:func:`_is_contained`), so a refused value can still be named in the log
        and the ``graph.skipped`` record.
        """
        from .graph.bootstrap import DEFAULT_SPEC_DIR

        return self.config.spec_dir or DEFAULT_SPEC_DIR

    def _awaiting_start(self, work_item: WorkItemRef) -> bool:
        """Whether an authorized user has yet to start this item (issue-106).

        The same gate the spawn path applies. Without it, every labelled item in
        the operator's repos would enter node one and fire its entry hooks —
        labels written, reviewers notified — for work nobody asked to run.
        """
        if not (self.control.enabled and self.control.require_start_command):
            return False
        if self.control_store is None:
            return True  # fail closed: the policy is on and its record is missing
        return not self.control_store.start_requested(work_item)

    def _checkout_belongs_to(self, root: Path, work_item: WorkItemRef) -> bool:
        """Whether ``root`` is a checkout of the work item's own repository.

        The spec id is derived from the issue **number** alone — `issue-15` names
        a directory, not a project — so without this check an event about *any*
        repository's issue #15 would drive `docs/specs/issue-15` in whatever
        checkout the daemon is pointed at. Under the default
        ``spawnWorkdir: "."`` that checkout is the operator's own repo, which
        means unrelated inbound events would write work-item state into their work
        items (issue-113, A6).

        Read from the checkout's ``origin`` remote via git itself rather than by
        parsing ``.git/config``, because the config a worktree uses is not the
        file next to its ``.git``. **Fails closed:** a directory that is not a
        checkout, has no origin, or cannot be interrogated is not a match — it
        is exactly the case where we cannot tell whose work item this is.
        """
        try:
            # A Jira work item's repository is the one its project maps to
            # (issue-475); one this deployment cannot place belongs nowhere.
            origin = origin_repository(work_item, self.cli_config)
        except UnknownJiraProject as exc:
            logger.debug("%s", exc)
            return False
        url = self._origin_url(root)
        if not url:
            return False
        return _repo_slug(url) == origin.lower()

    @staticmethod
    def _origin_url(root: Path) -> str:
        import subprocess

        try:
            proc = subprocess.run(
                ["git", "-C", str(root), "config", "--get", "remote.origin.url"],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("could not read the origin remote of %s: %s", root, exc)
            return ""
        return proc.stdout.strip() if proc.returncode == 0 else ""

    def _build_runtime(
        self,
        cwd: str,
        spec_dir: str,
        pr_number: Optional[int] = None,
        pr_repo: str = "",
        loop: str = "",
        origin_repo: str = "",
    ) -> Any:
        """The graph runtime rooted at the session's checkout.

        Not the daemon's cwd: with ``routing.workspace`` enabled each work item
        has its own git worktree, and ``work-item-state.json`` belongs in the tree
        the agent is working in — that is what gets committed and reviewed in
        the PR diff.

        Imported lazily so the ingress does not pay for the graph package (and
        its yaml parse of ``pdlc.yaml``) on a path where the coupling is off.

        ``spec_dir`` is the value :meth:`_spec_dir` already resolved, not the raw
        CLI key. Passing the resolved value is what makes the gate and the
        runtime agree on one directory (issue-123 R2.1); passing the raw key is
        what made them disagree.

        ``origin_repo`` is the work item's own ``owner/repo`` (issue-352): the
        daemon knows which repository the ticket lives in from the ref it is
        acting on, so the runtime need not ask the checkout.

        ``authorized_users`` is threaded through deliberately: it is what
        ``classify-feedback`` filters comments on, and a runtime built without
        it fails closed on every human gate — the coupling would deliver the
        comments and the gate would still never resolve.
        """
        from .graph.bootstrap import build_runtime

        return build_runtime(
            Path(cwd),
            spec_root=spec_dir,
            authorized_users=self.gate_authorized,
            pr_number=pr_number,
            pr_repo=pr_repo,
            loop=loop,
            origin_repo=origin_repo,
        )
