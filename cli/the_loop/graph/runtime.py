"""The runtime: enter a node, run its chain, take an edge. A state machine.

No workflow engine, no scheduler, no task queue, no database, no async (R6b.3).
One work item advances at a time, which costs nothing because the dispatcher
already serialises per session.

``the-loop run``, the daemon and ``the-loop check`` all call the **same**
chain-execution code — which is what keeps ``check`` honest: CI runs the
runtime, not a reimplementation of it.
"""

from __future__ import annotations

import re

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from .. import eventlog, lifecycle, strings
from ..lifecycle import PhaseChanged, WaitingForInput
from ..lifecycle import WorkItem as LifecycleWorkItem
from .chain import ChainOutcome, hook_of, run_chain
from .contract import BLOCK, PASS, SKIP, WAIT, HookContext, WorkItem
from .model import Graph, GraphConfigError, artifact_names, load_graph
from .registry import reads_event
from ..sessions.refs import jira_site
from .refs import derive_ref
from .state import (
    LEGACY_STATE_FILENAME,
    STATE_FILENAME,
    StateLockBusy,
    WorkItemState,
    state_lock,
    utc_now,
)

logger = logging.getLogger("the-loop.graph")

__all__ = [
    "CLEANUP_NODE",
    "NodeReport",
    "ReposResult",
    "Runtime",
    "SkipResult",
    "StatusReport",
    "declare_repos",
    "declare_skips",
    "force",
]

#: The node a work-item-level loop enters when the-loop releases its LOCAL
#: resources (issue-186). Named here rather than in the graph files' shape
#: because :meth:`Runtime.cleanup` is what enters it — the two work-item loops
#: declare it, ``pdlc-pr-loop`` deliberately does not, and a loop without it
#: simply has nothing to record.
CLEANUP_NODE = "cleanup"


def _exclude_spec_root(repo: Path, spec_root: str) -> str:
    """Keep the spec tree out of an **uninitialized** repository's history.

    A contribution can join a repository that never adopted the-loop (issue-185,
    PR #187 review). Its working checkout still needs the spec tree —
    ``work-item-state.json``, ``tasks.md``, ``contribution.md`` are how the
    runtime and its gates work at all — but none of that may reach the
    repository's history: the contribution PR carries only the intervention.
    Rather than trusting every session to remember not to ``git add`` it, the
    tree is excluded structurally, in ``info/exclude`` — git's checkout-local
    ignore file, itself never committed. Resolved via ``rev-parse --git-path``
    so a worktree checkout (the workspace default) lands on the shared file.

    Best-effort by contract: a non-git root or an unwritable exclude file
    degrades to a warning — the guarantee then rests on the session
    instructions, and starting the loop still must not fail.

    Returns ``"added"``, ``"present"`` or ``""`` (could not / nothing to do).
    """
    from ..gitexclude import exclude_from_git

    return exclude_from_git(repo, "/" + spec_root.strip("/") + "/")


#: The ``via`` marker of a skip nobody declared: an **opt-in** node that was
#: simply never selected (issue-188). Kept distinct from every human-declared
#: provenance because the two are different facts — one names a person who
#: removed a phase that would otherwise have run, the other names a phase that
#: was offered and not asked for.
NOT_SELECTED = "not-selected"

#: The ``via`` marker of a ``requiresHandoff`` node on a work item that arrived
#: with no handoff record (issue-517): nobody declared it, and it is not a
#: phase anybody declined — there was simply nothing to import.
NO_HANDOFF = "no-handoff"

#: The only spec-chain artifact URL a handoff record may hand the session
#: (issue-517 R7.4): a claude.ai artifact link, nothing that renders as markup.
_CLAUDE_ARTIFACT_URL = re.compile(
    r"https://claude\.ai/(?:code/)?artifact/[A-Za-z0-9_-]+"
)

#: The provenance of a skippable node the work item's FROZEN selection never
#: listed (issue-488): the phase did not exist when its author answered
#: `phase-selection`, so nobody chose it and nobody declined it. Walking it
#: would hold an in-flight item at a gate its author was never offered.
NOT_OFFERED = "not-offered"

#: The provenance of an inner-loop node the work item's OUTER loop does not
#: walk. A pull request's loop has no `phase-selection` of its own, so a
#: phase its author unticked for the work item — or was never offered — must
#: not come back once per pull request.
OUTER_LOOP = "outer-loop"

#: The inner-loop nodes that follow the outer loop's declaration of the node of
#: the same id. Named one by one, never "every shared id": the inner loop's own
#: skippable node (`pr-spec`) has no outer twin and is declared per pull request.
FOLLOWS_OUTER = frozenset({"code-walkthrough"})


def _visited(state: Any) -> FrozenSet[str]:
    """Node ids the work item has entered, as opposed to routed around (issue-494).

    `_route_skips` writes a record for every node it walks past, with outcome
    ``skipped``; those were never entered, so they are left out.
    """
    return frozenset(
        node_id
        for node_id, rec in (getattr(state, "nodes", None) or {}).items()
        if rec.entered_at and rec.outcome != "skipped"
    )


def _frozen_node_ids(state: Any) -> frozenset:
    """The node ids the work item's `phase-selection` froze — empty when none.

    Empty means "no frozen graph to compare against" (a state from before
    issue-177, or a loop whose selection froze nothing), and then nothing is
    inferred: only a recorded list can say a phase was never offered.
    """
    decision = (getattr(state, "decisions", None) or {}).get("phase-selection")
    graph = decision.get("graph") if isinstance(decision, Mapping) else None
    nodes = graph.get("nodes") if isinstance(graph, Mapping) else None
    if not isinstance(nodes, list):
        return frozenset()
    return frozenset(
        str(n.get("id")) for n in nodes if isinstance(n, Mapping) and n.get("id")
    )


def _skip_provenance(decl: Mapping[str, Any]) -> str:
    """One line a reviewer can act on: who declared this skip, and how."""
    via = str(decl.get("via") or "unknown")
    if via == NOT_SELECTED:
        return (
            "not selected — an opt-in phase, off unless it is ticked at "
            "`phase-selection`"
        )
    if via == NO_HANDOFF:
        return "no handoff — this work item arrived without a handoff record"
    if via == OUTER_LOOP:
        return "outer loop — the work item's own loop does not walk this phase"
    if via == NOT_OFFERED:
        return (
            "not offered — the phase did not exist when this work item's "
            "`phase-selection` was answered"
        )
    token = str(decl.get("token") or "")
    by = str(decl.get("by") or "")
    reason = str(decl.get("reason") or "")
    handoff = str(decl.get("handoff") or "")
    if handoff:
        # issue-517 (R6.3): a phase before a handoff's starting step. Still a
        # declaration — the replier signed it — but the reason is the record.
        return f"skipped by handoff (declared by {by or 'unknown'}) — record {handoff}"
    parts = [f"skipped by declaration — via {via}"]
    if token:
        parts.append(f"token {token!r}")
    if by:
        parts.append(f"by {by}")
    if reason:
        parts.append(f"reason: {reason}")
    return ", ".join(parts)


def _degradations(outcome: ChainOutcome) -> List[Tuple[str, str]]:
    """``(hook, error)`` for every hook that **passed while recording a failure**.

    the-loop's outbound hooks are best-effort by contract: a GitHub outage must
    not wedge a work item, so `post-phase-selection`, `set-phase-label`,
    `request-review`, `publish-artifact` and `notify` all catch,
    record ``data["error"]`` and return ``pass``. Nothing read that field
    (issue-194), so the only trace of a *deterministically* failing call — an
    unusable ref, a missing token — was a warning on a logger nothing
    configures, and the command printed a clean answer over a ticket that never
    received the question its gate was waiting on.

    Keyed on ``error`` rather than on ``posted=False``: an entry hook that finds
    its own marker and declines to post a second checklist returns
    ``posted=False, reason="already asked"``, and that is a correct no-op. Only
    a recorded error is a degradation.
    """
    return [
        (result.hook, str(result.data["error"]))
        for result in outcome.results
        if str(result.data.get("error") or "")
    ]


@dataclass
class NodeReport:
    """One node's verdict, as ``the-loop check`` reports it."""

    node: str
    status: str
    outcome: str
    messages: List[str] = field(default_factory=list)
    forced: bool = False
    attempts: int = 0
    #: The node this advance moved the pointer INTO, ``""`` when it did not
    #: move. Not part of :meth:`as_dict`: `check` reports verdicts, and a
    #: claim's answer says where it landed in its own fields.
    entered: str = ""
    #: Whether that node's entry chain pushed its assignment into a session —
    #: the daemon's channel. A claim's answer then leaves the assignment out, so
    #: no session reads it twice.
    assignment_delivered: bool = False

    @property
    def satisfied(self) -> bool:
        return self.status in (PASS, SKIP)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "node": self.node,
            "status": self.status,
            "outcome": self.outcome,
            "messages": self.messages,
            "forced": self.forced,
            "attempts": self.attempts,
        }


@dataclass
class StatusReport:
    work_item: str
    current_node: str
    nodes: List[NodeReport] = field(default_factory=list)
    parked: Optional[Dict[str, Any]] = None
    #: The ``work-item-state.json`` this report was read from — or, when none
    #: exists, the path that was looked for (issue-396). A report that silently
    #: fell back to the graph's start node was indistinguishable from a work
    #: item that genuinely sits there; naming the file makes the miss visible.
    state_path: str = ""
    state_found: bool = False
    #: The node work-item state places the item at — ``""`` when no state file
    #: was found or the item was never entered (issue-429). Reported in BOTH
    #: modes: under ``recompute`` ``current_node`` is the first node the
    #: artifacts leave unmet, which runs ahead of the item whenever the nodes
    #: before it pass but the item was never advanced into it, and a caller
    #: that must not look past where the item *is* (the harness stop gate)
    #: needs the other answer too. A position, never a verdict.
    pointer: str = ""

    @property
    def ok(self) -> bool:
        """True when nothing up to and including the current node is unmet."""
        for report in self.nodes:
            if not report.satisfied:
                return False
            if report.node == self.current_node:
                break
        return True

    def as_dict(self) -> Dict[str, Any]:
        return {
            "workItem": self.work_item,
            "currentNode": self.current_node,
            "ok": self.ok,
            "parked": self.parked,
            "nodes": [n.as_dict() for n in self.nodes],
            "statePath": self.state_path,
            "stateFound": self.state_found,
            "pointer": self.pointer,
        }


class Runtime:
    """Walks one repository's work items through the graph."""

    def __init__(
        self,
        repo: Path,
        graph: Optional[Graph] = None,
        spec_root: str = "docs/specs",
        config: Optional[Mapping[str, Any]] = None,
        state_subpath: str = "",
        state_fallbacks: Sequence[str] = (),
    ):
        self.repo = Path(repo)
        self.graph = graph or load_graph(repo=self.repo)
        self.spec_root = spec_root
        self.config = dict(config or {})
        # Where this runtime's work-item-state lives, RELATIVE to the work item's
        # spec directory (issue-172). "" is the outer loop's state beside the
        # artifacts; an inner loop passes "pr-loops/pr-<n>" so each pull
        # request's pdlc-pr-loop keeps its own pointer while every artifact
        # gate still resolves against the work item's one spec chain.
        self.state_subpath = state_subpath
        # Other spellings of the same inner loop's folder that an earlier version
        # wrote: state found under one of them is used where it is.
        self.state_fallbacks = tuple(state_fallbacks)

    # -- helpers --------------------------------------------------------------

    def spec_dir(self, work_item_id: str) -> Path:
        return self.repo / self.spec_root / work_item_id

    def state_dir(self, item: WorkItem) -> Path:
        """Where this runtime's work-item state lives for ``item``.

        The artifacts and the state deliberately split here: hooks resolve
        against ``item.spec_dir`` (the shared spec chain), state against this.
        """
        if self.state_subpath:
            from .hooks.loops import first_with_state

            return first_with_state(
                [
                    item.spec_dir / subpath
                    for subpath in (self.state_subpath, *self.state_fallbacks)
                ]
            )
        return item.spec_dir

    def work_item(self, work_item_id: str, ref: str = "") -> WorkItem:
        # Three tiers, in priority order (issue-194). An explicit `--ref` always
        # wins. Otherwise the ref is DERIVED from what this repository already
        # declares, because the bare id in the last tier is a value no
        # integration can use, and handing it to one is what made every outbound
        # hook a silent no-op. The bare id is kept as that last tier rather than
        # "": `WorkItem.ref` is also what the event log and the audit comments
        # call this work item, and they should print the id, not nothing.
        #
        # WHICH ref is derived depends on the loop. An **inner** loop (a
        # non-empty `state_subpath`) is about a PULL REQUEST, and its ref is
        # built by `build_runtime`, which is the only place that knows which one.
        # It deliberately does NOT fall through to the work item's ref: putting a
        # pull request's review comments on the ticket would be worse than the
        # silence this change removes.
        if ref:
            resolved = ref
        elif self.state_subpath:
            resolved = str(self.config.get("prRef") or "")
        else:
            resolved = derive_ref(
                work_item_id,
                str(self.config.get("originRepo") or ""),
                host=str(self.config.get("githubHost") or ""),
                jira_site=jira_site(self.config),
            )
        if not ref and resolved:
            logger.debug("derived ref %s for %s", resolved, work_item_id)
        spec_dir = self.spec_dir(work_item_id)
        tags: List[str] = []
        tier = 3
        for name in ("requirements.md", "bugfix.md", "design.md"):
            candidate = spec_dir / name
            if candidate.is_file():
                from .frontmatter import read_front_matter

                front = read_front_matter(candidate)
                raw_tags = front.get("tags") or []
                if isinstance(raw_tags, list):
                    tags = [str(t) for t in raw_tags]
                try:
                    tier = int(front.get("riskTier", tier))
                except (TypeError, ValueError):
                    pass
                break
        return WorkItem(
            ref=resolved or work_item_id,
            id=work_item_id,
            spec_dir=spec_dir,
            tags=tuple(tags),
            risk_tier=tier,
        )

    def resolve_session(
        self, node, state: "WorkItemState", item: Optional[WorkItem] = None
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        """The session a node runs in, and how it was arrived at (R7.3, R7.4).

        ``session: inherit`` reuses the session that produced the artifacts under
        review, so a reviewer's "this section is thin" reaches the agent that
        wrote it with its context intact. If that session has died the fallback
        is a **fresh** one seeded with the work item's artifacts — never a block:
        requirements.md, design.md and tasks.md are enough to restart (the third
        was the execution log until issue-365 retired it; the task list carries
        what the narrative claimed to — what is done, and what is next).

        The binding is read from **this machine's session registry** (issue-368,
        R3.2), not from a `session` block in the checked-in state file: a harness
        conversation id is a handle to one machine, so it lives in
        `<state.root>/local/<slug>.json` with every other handle and never in a
        repository. The ref asked for is this runtime's own — the work item's for
        the outer loop, the pull request's for an inner one — so a PR's
        conversation never becomes the inheritance target for the work item's
        human gates. No registry (CI, an embedded caller) means no live session
        to inherit, and the fallback is the right answer there.
        """
        if node.session != "inherit":
            return None, "new"
        bound = self._bound_session(item)
        if bound:
            return bound, "inherited"
        return (
            {
                "seed_artifacts": [
                    "requirements.md",
                    "design.md",
                    "tasks.md",
                ]
            },
            "fresh-with-artifacts",
        )

    def _bound_session(self, item: Optional[WorkItem]) -> Optional[Dict[str, Any]]:
        """This machine's live session for the ref this runtime walks (issue-368).

        ``{"id": <harness conversation>, "runner": "tmux", "alive": True}`` — the
        shape the gate consumed when the binding was a block in the state file —
        or ``None`` when there is no registry to ask, the ref will not parse, or
        nothing live serves it. The ref is **this runtime's own**: an inner loop's
        ``item.ref`` is its pull request's, so a PR's conversation is never the
        inheritance target for the work item's human gates. Every failure answers
        ``None``: a gate that cannot find a session gets a fresh one seeded with
        the artifacts, which is a slower answer and never a wrong one.
        """
        registry_dir = str(self.config.get("registryDir") or "")
        ref = str(getattr(item, "ref", "") or "")
        if not registry_dir or not ref:
            return None
        try:
            from ..sessions import SessionRegistry

            session = SessionRegistry(registry_dir).session_for(ref)
        except (ValueError, OSError) as exc:
            logger.debug("could not resolve a bound session for %s: %s", ref, exc)
            return None
        if session is None or not session.harness_session_id:
            return None
        return {"id": session.harness_session_id, "runner": "tmux", "alive": True}

    def _context(
        self,
        item: WorkItem,
        node,
        boundary: str,
        decisions: Optional[Mapping[str, Any]] = None,
        **extra,
    ) -> HookContext:
        return HookContext(
            work_item=item,
            node=node.as_mapping(),
            boundary=boundary,
            repo=self.repo,
            config=self.config,
            graph=self.graph,
            decisions=dict(decisions or {}),
            **extra,
        )

    # -- the lifecycle on the bus (issue-378) ----------------------------------

    def phase_of(self, node_id: str, before: str = "") -> str:
        """The phase ``node_id`` is in — its own ``phase``, or the phase it
        inherits from the node before it (issue-378 R1.3).

        The lifecycle follows the **label**: `set-phase-label` writes a node's own
        phase and leaves the label alone for a node that declares none, so an
        approval node sits under its author node's phase and the transition into
        it is silent. ``before`` is the phase the walk was in; ``""`` when the
        graph is being entered.
        """
        try:
            node = self.graph.node(node_id)
        except GraphConfigError:
            return before
        return node.phase or before

    def _lifecycle(
        self, item: WorkItem, event_type: str, node_id: str, phase: str, **detail
    ) -> None:
        """Publish one ``phase.*`` event for ``item`` — best-effort, never raising,
        and nothing at all when the config has no ``channels`` section.

        Called AFTER the state is saved and the entry chain has run, beside the
        ``graph.*`` line the runtime already emits, so a subscriber that reads the
        ticket on the event finds the label already set. The text is fixed words
        plus ids: nothing from an artifact, a comment or the environment.
        """
        if not phase:
            return
        try:
            node = self.graph.node(node_id)
            actor = node.actor
        except GraphConfigError:
            actor = ""
        loop = self.graph.name or ""
        if event_type == "phase.started":
            text = strings.t(
                "graph.runtime.lifecycle.started",
                work_item=item.id,
                phase=phase,
                node=node_id,
            )
            if actor == "human":
                text += strings.t("graph.runtime.lifecycle.waiting-on-person")
        elif event_type == "phase.progress":
            # A within-phase step (issue-393 R6.3): names the node reached, so the
            # room's edited-in-place progress line can say where the phase is now
            # (the classic rendering shows it as an ordinary lifecycle line).
            text = strings.t(
                "graph.runtime.lifecycle.progress",
                work_item=item.id,
                phase=phase,
                node=node_id,
            )
        else:
            outcome = str(detail.get("outcome") or "")
            text = strings.t(
                "graph.runtime.lifecycle.completed",
                work_item=item.id,
                phase=phase,
                node=node_id,
                outcome=": " + outcome if outcome else "",
            )
        fields = {"node": node_id, "phase": phase, "loop": loop, "actor": actor}
        fields.update({k: v for k, v in detail.items() if v})
        # Call-time import, the `_integration` rule: the seam tests patch is the
        # channels module, and a module-level binding would slip past them.
        from ..channels.publishers import publish_lifecycle

        try:
            publish_lifecycle(event_type, item.ref, text, fields, self.config)
        except Exception:  # noqa: BLE001 — belt and braces over the publisher's own
            logger.exception("lifecycle %s for %s raised", event_type, item.ref)

    def _gate_answered(self, item: WorkItem, node: Any, outcome: ChainOutcome) -> None:
        """A human gate was answered (issue-549 R11.6): publish ``gate.answered``
        naming the node, the outcome and who answered, so a channel that posted
        the gate's message can edit it. Who answered is the authors of the
        feedback the chain classified (``data["comments"]``), never text.
        Best-effort and never raising, as :meth:`_lifecycle` is; nothing at all
        for a node that is not a human gate or a chain that decided no outcome."""
        if getattr(node, "actor", "") != "human":
            return
        verdict = outcome.outcome
        if not verdict or verdict in (PASS, SKIP, "skipped"):
            return
        by: List[str] = []
        for result in outcome.results:
            for comment in (result.data or {}).get("comments") or []:
                author = (
                    str(comment.get("author") or "")
                    if isinstance(comment, Mapping)
                    else ""
                )
                if author and author not in by:
                    by.append(author)
        node_id = getattr(node, "id", "")
        text = strings.t(
            "graph.runtime.gate-answered",
            work_item=item.id,
            node=node_id,
            outcome=verdict,
        )
        fields = {"node": node_id, "outcome": verdict, "by": ", ".join(by)}
        from ..channels.publishers import publish_lifecycle

        try:
            publish_lifecycle("gate.answered", item.ref, text, fields, self.config)
        except Exception:  # noqa: BLE001 — belt and braces over the publisher's own
            logger.exception("gate.answered for %s raised", item.ref)

    def _phase_changed(
        self,
        item: WorkItem,
        from_node: str,
        to_node: str,
        from_phase: str,
        to_phase: str,
        outcome: str,
        terminal: bool = False,
    ) -> PhaseChanged:
        """Ask the lifecycle hooks about a phase transition (issue-344). Returns the
        decided context; ``notify`` says whether the channels are told."""
        try:
            actor = self.graph.node(to_node).actor if to_node else ""
        except GraphConfigError:
            actor = ""
        return lifecycle.run(
            PhaseChanged(
                work_item=LifecycleWorkItem.from_ref(item.ref, id=item.id),
                loop=self.graph.name or "",
                from_node=from_node,
                to_node=to_node,
                from_phase=from_phase,
                to_phase=to_phase,
                outcome=outcome,
                actor=actor,
                terminal=terminal,
            )
        )

    def _gate_waiting(self, item: WorkItem, node: Any) -> None:
        """A human node was entered — its entry chain has asked the person — so the
        lifecycle hooks are told the loop is waiting (issue-344, ``kind = gate``)."""
        if getattr(node, "actor", "") != "human":
            return
        lifecycle.run(
            WaitingForInput(
                work_item=LifecycleWorkItem.from_ref(item.ref, id=item.id),
                kind="gate",
                node=getattr(node, "id", ""),
                loop=self.graph.name or "",
            )
        )

    def _note_degradations(
        self, report: NodeReport, item: WorkItem, node_id: str, outcome: ChainOutcome
    ) -> None:
        """Surface a best-effort hook that did not do its job (issue-194).

        Two readers, because the two callers of a graph verb see different
        things: the message lands on the report the CLI prints, and the event
        lands in the log the daemon's operator reads. Neither changes the
        chain's verdict — the status, the outcome and the edge are whatever they
        already were. Best-effort stays best-effort; it stops being silent.
        """
        for hook_name, error in _degradations(outcome):
            report.messages.append(f"warning: {hook_name} did not complete: {error}")
            eventlog.emit(
                "graph.hook_degraded",
                level="warning",
                work_item=item.ref,
                node=node_id,
                hook=hook_name,
                error=error,
            )

    def _surface(self, state: "WorkItemState") -> str:
        """This work item's collaboration surface, as frozen at selection.

        Read from the state rather than from any config (issue-183, owner's call
        on PR #184): where a work item is collaborated on is a property of that
        work item, chosen by its author at `phase-selection`, not a setting the
        repository or the operator's machine carries.
        """
        return str(getattr(state, "surface", "") or "")

    # -- declared skips (issue-177) --------------------------------------------

    def declared_skips(self, state: "WorkItemState") -> Dict[str, Dict[str, Any]]:
        """The declarations the runtime will honour — the ONE defensive read.

        ``state.skips`` is agent-writable, like everything in the state file,
        so every consumer goes through this filter: an entry is honoured only
        when the compiled graph marks that node skippable (and not required).
        A hand-written declaration on ``security-review`` is therefore inert
        everywhere at once, and :meth:`invalid_skips` surfaces it.

        **An unselected opt-in node is one of these too** (issue-188). Nobody
        declared it, so it carries ``via: not-selected`` rather than a person's
        name — but it is not walked, and expressing that here means routing,
        ``check``, ``--recompute`` and ``skipped_artifacts`` all learn it at
        once, through code that already exists. A work item whose state predates
        the node therefore skips it rather than blocking on a phase that did not
        exist when it started.
        """
        out: Dict[str, Dict[str, Any]] = {}
        for node_id, decl in (state.skips or {}).items():
            node = self.graph.nodes.get(node_id)
            if node is not None and node.skippable and not node.required:
                out[node_id] = dict(decl) if isinstance(decl, Mapping) else {}
        for node in self.graph.ordered():
            if node.opt_in and node.id not in out and not self.selected(state, node.id):
                out[node.id] = {"via": NOT_SELECTED}
        if not getattr(state, "handoff", None):
            # issue-517: a node that imports a handoff has nothing to do on an
            # item that arrived without one, so it is routed around like any
            # other declared skip — the opt-in rule's twin.
            for node in self.graph.ordered():
                if node.requires_handoff and node.id not in out:
                    out[node.id] = {"via": NO_HANDOFF}
        offered = _frozen_node_ids(state)
        if offered:
            for node in self.graph.ordered():
                if (
                    node.skippable
                    and not node.required
                    and node.id not in out
                    and node.id not in offered
                ):
                    out[node.id] = {"via": NOT_OFFERED}
        if self.state_subpath:
            for node_id in self._outer_declines(state):
                node = self.graph.nodes.get(node_id)
                if node is not None and node.skippable and node_id not in out:
                    out[node_id] = {"via": OUTER_LOOP}
        return out

    def _outer_declines(self, state: "WorkItemState") -> List[str]:
        """The :data:`FOLLOWS_OUTER` nodes the work item's outer loop does not walk.

        Read from the outer loop's own state file: a declared skip of the node,
        or a frozen selection that never listed it. An outer state that cannot
        be read declines nothing, so the inner loop walks the node (fail closed).
        """
        outer = WorkItemState.load(self.spec_dir(state.work_item), state.work_item)
        frozen = _frozen_node_ids(outer)
        return sorted(
            node_id
            for node_id in FOLLOWS_OUTER
            if isinstance((outer.skips or {}).get(node_id), Mapping)
            or (frozen and node_id not in frozen)
        )

    def selected(self, state: "WorkItemState", node_id: str) -> bool:
        """Did a human select this opt-in node (issue-188)?

        The mirror of :meth:`declared_skips`' filter, and defensive for the same
        reason: ``state.optIns`` is agent-writable, so an entry counts only when
        the compiled graph marks that node ``optIn``. A forged entry on any
        other node grants nothing — a node that is not opt-in was never skipped
        by default — which is why it needs no separate refusal report.
        """
        node = self.graph.nodes.get(node_id)
        if node is None or not node.opt_in:
            return False
        return isinstance((state.opt_ins or {}).get(node_id), Mapping)

    def invalid_skips(self, state: "WorkItemState") -> List[str]:
        """Declared node ids the graph refuses — surfaced, never honoured."""
        valid = self.declared_skips(state)
        return [n for n in (state.skips or {}) if n not in valid]

    def _skipped_artifact_names(self, skips: Mapping[str, Any]) -> frozenset:
        """Every artifact name authored by a declared-skipped node — what lets
        a later gate tell a planned absence from a missing deliverable."""
        names: set = set()
        for node_id in skips:
            node = self.graph.nodes.get(node_id)
            if node is None:
                continue
            for entry in node.produces:
                names.update(artifact_names(entry))
        return frozenset(names)

    def _record_selected_skips(
        self, state: "WorkItemState", item: WorkItem, outcome: ChainOutcome
    ) -> bool:
        """Record the skips a passing chain declared (issue-177).

        The `phase-selection` gate reads an authorized user's reply and returns
        the chosen skips as a **fact** in its result data; writing them is the
        runtime's job, because the runtime is the single writer holding the
        state. Applied only through :meth:`declared_skips`' vocabulary on every
        later read, so a hook cannot declare a skip the graph does not permit —
        and only for nodes still ahead of the pointer, so this can never excuse
        a node already walked.
        """
        # The decision itself is durable, separately from the skips it produced:
        # a selection that keeps every phase records nothing in `skips`, and
        # `the-loop check` (which passes no event) must still see the gate as
        # answered rather than re-asking forever.
        decided = False
        for result in outcome.results:
            marker = result.data.get("decision")
            if marker:
                record: Dict[str, Any] = {"at": utc_now()}
                frozen = result.data.get("frozenGraph")
                if frozen:
                    # The selection FREEZES the graph (issue-177, owner review):
                    # what the item will walk stops being a live comment anyone
                    # can keep editing and becomes a recorded fact — here, and
                    # in the portable session record through the sink below.
                    record["graph"] = frozen
                    record["via"] = str(result.data.get("selectionSource") or "")
                chosen = str(result.data.get("surface") or "")
                if chosen:
                    # Frozen by the same signed reply as the phase selection —
                    # one human act, one record (issue-183).
                    record["surface"] = chosen
                    state.surface = chosen
                per_pr = str(result.data.get("sessionPerPr") or "")
                if per_pr:
                    # How many sessions this work item's pull requests get
                    # (issue-260) — the third thing the one signed reply freezes.
                    # A field of its own since issue-368: the daemon used to read
                    # it from the portable record's `graph` section, which was a
                    # second copy of a decision this file already held half of.
                    record["sessionPerPr"] = per_pr
                    state.session_per_pr = per_pr
                # What this work item runs AS (issue-358), frozen by the same
                # reply and recorded in the same place for the same reason.
                # "" is *no choice*, which is a different fact from "the
                # operator's default" — so an empty value is recorded as an
                # empty value rather than skipped.
                for key in ("harness", "model", "effort"):
                    value = str(result.data.get(key) or "")
                    if value:
                        record[key] = value
                        setattr(state, key, value)
                if result.data.get("claudeArtifact") is True:
                    # The spec chain as one Claude artifact (issue-471): only
                    # the boolean itself turns it on.
                    record["claudeArtifact"] = True
                    state.claude_artifact = True
                if result.data.get("claudeDoc") is True:
                    # Or as one Claude doc (issue-536); the hook never sets both.
                    record["claudeDoc"] = True
                    state.claude_doc = True
                goal = result.data.get("goal")
                if goal:
                    # The contribution loop's goal gate (issue-185): the goal
                    # and success criteria are frozen with provenance, exactly
                    # as a phase selection is — a recorded fact, not a live
                    # comment.
                    record["goal"] = dict(goal)
                brief = result.data.get("brief")
                if brief:
                    # The review loop's brief gate (issue-279): the reviewer's
                    # questions, angles and validations, frozen the same way —
                    # the contract every review round answers to.
                    record["brief"] = dict(brief)
                attested = str(result.data.get("attestedBy") or "")
                if attested:
                    # A quiz gate (issue-488): who ticked, when, where, and by
                    # which channel. Overwritten rather than kept: a quiz walked
                    # again is a new round, and the latest one is the answer.
                    record.update(
                        attestedBy=attested,
                        attestedAt=str(result.data.get("attestedAt") or ""),
                        comment=str(result.data.get("comment") or ""),
                        via=str(result.data.get("via") or ""),
                    )
                    state.decisions[str(marker)] = record
                state.decisions.setdefault(str(marker), record)
                decided = True
        declared: Dict[str, Any] = {}
        chosen_in: Dict[str, Any] = {}
        for result in outcome.results:
            for node_id, decl in (result.data.get("declaredSkips") or {}).items():
                node = self.graph.nodes.get(str(node_id))
                rec = state.nodes.get(str(node_id))
                if node is None or not node.skippable or (rec and rec.entered_at):
                    continue
                declared[str(node_id)] = {**dict(decl), "at": utc_now()}
            # The same fact in the other direction (issue-188): an opt-in phase
            # somebody asked for. Same two guards — the compiled graph marks the
            # node, and the pointer has not already walked past it — because a
            # selection is as much a recorded human input as a skip is.
            for node_id, decl in (result.data.get("optIns") or {}).items():
                node = self.graph.nodes.get(str(node_id))
                rec = state.nodes.get(str(node_id))
                if node is None or not node.opt_in or (rec and rec.entered_at):
                    continue
                chosen_in[str(node_id)] = {**dict(decl), "at": utc_now()}
        if not declared and not chosen_in:
            return decided
        for node_id, decl in declared.items():
            state.skips.setdefault(node_id, decl)
        for node_id, decl in chosen_in.items():
            state.opt_ins.setdefault(node_id, decl)
        if declared:
            eventlog.emit(
                "graph.skips_declared",
                work_item=item.ref,
                via="selection",
                nodes=sorted(declared),
            )
            logger.info(
                "%s: phase selection declared skips %s", item.ref, sorted(declared)
            )
        if chosen_in:
            eventlog.emit(
                "graph.opt_ins_selected",
                work_item=item.ref,
                via="selection",
                nodes=sorted(chosen_in),
            )
            logger.info(
                "%s: phase selection selected opt-in phases %s",
                item.ref,
                sorted(chosen_in),
            )
        return True

    @staticmethod
    def _record_handoff_locks(state: "WorkItemState", outcome: ChainOutcome) -> bool:
        """Record the sha256 of each lock the ``import-handoff`` hook wrote
        (self-review round 2), so a re-run recognises its own lock by content
        rather than by an ``approvedVia`` line anyone could write.

        Only for artifacts the developer approved in chat, and called on the
        blocked path too: a lock that landed beside one that failed must still
        be recognised when the gate is retried.
        """
        if not state.handoff:
            return False
        allowed = set(state.handoff.get("approvedInChat") or ())
        changed = False
        for result in outcome.results:
            if result.hook != "import-handoff":
                continue
            for name, sha in (result.data.get("handoffLocked") or {}).items():
                if str(name) not in allowed or not isinstance(sha, str):
                    continue
                locked = state.handoff.setdefault("lockedSha256", {})
                if isinstance(locked, dict) and locked.get(str(name)) != sha:
                    locked[str(name)] = sha
                    changed = True
        return changed

    @staticmethod
    def _record_handoff_findings(
        state: "WorkItemState", item: WorkItem, outcome: ChainOutcome
    ) -> bool:
        """Keep the shape findings ``import-handoff`` reported on verified files.

        A report only — nothing routes on it. It lives in the stored handoff,
        where the hook reads it back and knows not to post the same finding
        again. Called on the blocked path too: the hook has already posted by
        the time a later hook in the same chain blocks, and the retry must not
        post a second time.
        """
        if not state.handoff:
            return False
        reported = []
        for result in outcome.results:
            if result.hook != "import-handoff":
                continue
            for entry in result.data.get("handoffFindings") or ():
                if not isinstance(entry, Mapping):
                    continue
                finding = {
                    k: str(entry.get(k) or "") for k in ("node", "artifact", "reason")
                }
                known = state.handoff.get("shapeFindings")
                if not isinstance(known, list):
                    # A value the-loop did not write: start the list again
                    # rather than post the same finding on every run.
                    known = state.handoff["shapeFindings"] = []
                if finding not in known:
                    known.append(finding)
                    reported.append(finding["artifact"])
        if reported:
            eventlog.emit(
                "handoff.shape_findings",
                level="warning",
                work_item=item.ref,
                artifacts=reported,
            )
        return bool(reported)

    def _record_handoff_import(
        self, state: "WorkItemState", item: WorkItem, outcome: ChainOutcome
    ) -> bool:
        """Apply what the ``import-handoff`` hook found (issue-517, design §C8).

        The hook cannot write state, so — like the phase-selection gate's
        skips — it returns the fact and the runtime, the single writer, records
        it: each refused artifact appended to ``handoffDemoted``, the nodes it
        names removed from ``state.skips``, and each shape finding on an intact
        file kept under ``handoff.shapeFindings`` — a report, which
        removes nothing. **Removal only**: un-skipping
        adds work, so it widens nothing, and a node already walked is left as
        it is. Read only from the hook's own results.
        """
        changed = self._record_handoff_locks(state, outcome)
        changed = self._record_handoff_findings(state, item, outcome) or changed
        for result in outcome.results:
            if result.hook != "import-handoff":
                continue
            for entry in result.data.get("handoffDemoted") or ():
                if isinstance(entry, Mapping):
                    state.handoff_demoted.append(
                        {
                            k: str(entry.get(k) or "")
                            for k in ("node", "artifact", "reason")
                        }
                    )
                    changed = True
            unskipped = []
            for node_id in result.data.get("handoffUnskip") or ():
                rec = state.nodes.get(str(node_id))
                if str(node_id) in state.skips and not (rec and rec.entered_at):
                    del state.skips[str(node_id)]
                    unskipped.append(str(node_id))
            if unskipped:
                changed = True
                eventlog.emit(
                    "handoff.demoted",
                    work_item=item.ref,
                    nodes=unskipped,
                )
                logger.info("%s: handoff import un-skipped %s", item.ref, unskipped)
            # issue-553: a demotion whose producing node is opt-in. Such a node
            # has no declared skip to remove, so the demotion records the one
            # thing that turns it on. Guarded three ways, because it is the only
            # selection no human ticked: the compiled graph marks the node
            # opt-in, the same result demoted that very node, and the pointer
            # has not walked past it. Like every demotion it only adds work.
            refused = {
                str(e.get("node") or ""): str(e.get("artifact") or "")
                for e in result.data.get("handoffDemoted") or ()
                if isinstance(e, Mapping)
            }
            selected = []
            for node_id in result.data.get("handoffSelect") or ():
                node = self.graph.nodes.get(str(node_id))
                rec = state.nodes.get(str(node_id))
                if (
                    node is None
                    or not node.opt_in
                    or str(node_id) not in refused
                    or (rec and rec.entered_at)
                    or str(node_id) in state.opt_ins
                ):
                    continue
                state.opt_ins[str(node_id)] = {
                    "via": "handoff-demotion",
                    "artifact": refused[str(node_id)],
                    "at": utc_now(),
                }
                selected.append(str(node_id))
            if selected:
                changed = True
                eventlog.emit(
                    "graph.opt_ins_selected",
                    work_item=item.ref,
                    via="handoff-demotion",
                    nodes=selected,
                )
                logger.info("%s: handoff import selected opt-in %s", item.ref, selected)
        return changed

    def _handoff_landing(
        self,
        state: "WorkItemState",
        node_id: str,
        target: str,
        skips: Mapping[str, Any],
    ) -> str:
        """The handoff's starting step, when a skip edge would jump over it.

        issue-517 (R6 table, R7.3): a handed-off walk starts at the record's
        ``enter`` node, never later. Some ``on: skipped`` edges bypass a gate on
        purpose — a skipped ``brainstorming`` goes straight to requirements, as
        there is no brainstorm to approve — which is wrong for a *brainstorm
        settled* handoff that carried one. Applied only until ``enter`` is first
        entered, and never to an ``enter`` that is itself declared skipped.
        """
        enter = str((getattr(state, "handoff", None) or {}).get("enter") or "")
        if not enter or enter == target or enter in skips:
            return target
        rec = state.nodes.get(enter)
        if rec is not None and rec.entered_at:
            return target
        order = [n.id for n in self.graph.ordered()]
        if not {node_id, target, enter} <= set(order):
            return target
        if order.index(node_id) < order.index(enter) < order.index(target):
            return enter
        return target

    def _route_skips(
        self,
        state: "WorkItemState",
        item: WorkItem,
        node_id: str,
        skips: Mapping[str, Any],
    ) -> str:
        """Walk declared-skipped nodes along their ``on: skipped`` edges.

        Each skipped node gets outcome ``skipped`` on its record — a
        declaration honoured, not a verdict forged — and NONE of its entry or
        exit hooks run: no phase label, no log checkpoint, no assignment
        (R3.1, R3.5). Returns the first non-skipped node. Compile-time
        validation guarantees every skippable node has its edge; the visited
        guard makes a cyclic authoring mistake land fail-closed on the node
        itself rather than loop.
        """
        visited: set = set()
        while node_id in skips and node_id not in visited:
            visited.add(node_id)
            target = self.graph.next_node(node_id, "skipped")
            if target is None:
                break  # fail closed: walk the node rather than guess an exit
            target = self._handoff_landing(state, node_id, target, skips)
            rec = state.record(node_id)
            rec.entered_at = rec.entered_at or utc_now()
            rec.outcome = "skipped"
            rec.exited_at = utc_now()
            eventlog.emit(
                "graph.node_skipped",
                work_item=item.ref,
                node=node_id,
                **{k: v for k, v in (skips.get(node_id) or {}).items() if v},
            )
            logger.info(
                "%s skipped %s (%s)",
                item.ref,
                node_id,
                _skip_provenance(skips.get(node_id) or {}),
            )
            node_id = target
        return node_id

    # -- evaluation (pure: no network, no subprocess, no mutation) -------------

    def evaluate(
        self,
        node_id: str,
        item: WorkItem,
        event: Optional[Mapping[str, Any]] = None,
        skips: Optional[Mapping[str, Any]] = None,
        decisions: Optional[Mapping[str, Any]] = None,
        surface: str = "",
        visited: FrozenSet[str] = frozenset(),
        handoff: Optional[Mapping[str, Any]] = None,
    ) -> ChainOutcome:
        """Run one node's **exit** chain. This is what ``check`` calls.

        ``check`` passes no ``event`` — it reports what the artifacts alone say,
        which is what keeps it honest — so a gate awaiting human feedback reads
        as ``wait`` there and only resolves when a real event carries the reply.

        ``skips`` is the validated declared-skip set (issue-177): the chain
        needs it only to tell a *planned* absence (an artifact whose authoring
        node was declared-skipped) from a missing deliverable.
        """
        node = self.graph.node(node_id)
        return run_chain(
            node.exit,
            self._context(
                item,
                node,
                "exit",
                event=event,
                skipped_artifacts=self._skipped_artifact_names(skips or {}),
                decisions=decisions,
                surface=surface,
                visited=visited,
                handoff=dict(handoff or {}),
            ),
        )

    def status(self, work_item_id: str, recompute: bool = False) -> StatusReport:
        """Every node's verdict, in declaration order.

        ``recompute`` ignores work-item state entirely and derives completion from
        the artifacts alone (R8.4) — this is what CI uses, and it is why a
        tampered or optimistic state file cannot survive review.
        """
        item = self.work_item(work_item_id)
        state_dir = self.state_dir(item)
        state_file = WorkItemState.existing_path(state_dir)
        state = WorkItemState.load(state_dir, work_item_id)
        # Declared skips are honoured in BOTH modes (issue-177): a declaration
        # is a recorded human input with an off-repo audit trail, not the state
        # file scoring itself — while an invalid declaration is honoured in
        # NEITHER, and called out on the node it tried to touch.
        skips = self.declared_skips(state)
        refused = set(self.invalid_skips(state))
        reports: List[NodeReport] = []
        for node in self.graph.ordered():
            rec = state.nodes.get(node.id)
            if node.id in skips:
                reports.append(
                    NodeReport(
                        node=node.id,
                        status=SKIP,
                        outcome="skipped",
                        messages=[_skip_provenance(skips[node.id])],
                        attempts=rec.attempts if rec else 0,
                    )
                )
                continue
            outcome = self.evaluate(
                node.id,
                item,
                skips=skips,
                decisions=state.decisions,
                surface=self._surface(state),
                visited=_visited(state),
            )
            messages = [m.render() for m in outcome.messages]
            # A hook may say WHY a satisfied node is satisfied when that is not
            # the obvious reason (issue-557): a quiz gate the walk routed around
            # reads "no quiz (micro)", so it is told apart from an attested one.
            messages += [
                str(r.data["note"]) for r in outcome.results if r.data.get("note")
            ]
            if node.id in refused:
                messages.append(
                    "work-item state declares a skip on this node, which is not "
                    "skippable — the declaration is refused and has no effect"
                )
            reports.append(
                NodeReport(
                    node=node.id,
                    status=outcome.status,
                    outcome=outcome.outcome,
                    messages=messages,
                    forced=bool(rec and rec.forced) and not recompute,
                    attempts=rec.attempts if rec else 0,
                )
            )
        current = state.current_node or self.graph.start
        if recompute:
            current = self._first_unmet(reports) or current
        return StatusReport(
            work_item=work_item_id,
            current_node=current,
            nodes=reports,
            parked=None if recompute else state.parked,
            state_path=str(state_file or state_dir / STATE_FILENAME),
            state_found=state_file is not None,
            pointer=state.current_node,
        )

    @staticmethod
    def _first_unmet(reports: List[NodeReport]) -> str:
        for report in reports:
            if not report.satisfied:
                return report.node
        return reports[-1].node if reports else ""

    def reconstruct(self, work_item_id: str) -> str:
        """Derive the current node from the artifacts — the ground truth (R8.3)."""
        return self.status(work_item_id, recompute=True).current_node

    # -- advancement ----------------------------------------------------------

    def start(
        self, work_item_id: str, ref: str = "", handoff: Optional[Any] = None
    ) -> Optional[NodeReport]:
        """Enter the start node for a work item that has not begun (issue-113).

        The counterpart ``advance`` never was: ``advance`` evaluates the *current*
        node's exit chain, so on a work item nobody entered it silently reads the
        start node as current and gates it. Nothing ever *entered* that node, which
        is why the entry chain — the phase label, the log checkpoint — never ran on
        the automated path.

        Deliberately a separate method rather than a branch inside ``advance``:
        "begin" and "evaluate a gate" are different questions, and folding them
        together would make a work item's first ``advance`` run an entry chain as a
        side effect — the kind of implicit step issue-109 exists to remove.

        Idempotent: a work item that already has a pointer returns ``None`` and is
        left untouched, so a redelivered spawn can never rewind it.

        ``handoff`` (issue-517, design §C6) is the
        :class:`~the_loop.core.handoff.HandoffRecord` the poller found on the
        issue at arming. It is frozen into ``state.handoff`` here and only here —
        **inside** the no-pointer guard and before the first save — so a record
        posted or edited after the walk started never reaches state (abuse cases
        3 and 6). It is written before the declared skips are read, because a
        ``requiresHandoff`` node is routed around exactly when it is absent.
        """
        item = self.work_item(work_item_id, ref)
        state = WorkItemState.load(self.state_dir(item), work_item_id)
        if state.current_node:
            return None
        if handoff is not None:
            state.handoff = {**handoff.as_dict(), "recordedAt": utc_now()}
            # R7.4 (critic round 1): the developer's spec-chain artifact is
            # adopted here, once, so the session republishes to that URL
            # rather than publishing a second artifact. Only a claude.ai link
            # is taken; whether to publish at all stays the phase-selection
            # choice (`claudeArtifact`).
            url = str(getattr(handoff, "spec_artifact", "") or "")
            if _CLAUDE_ARTIFACT_URL.fullmatch(url):
                state.claude_artifact_url = url
            # issue-536: the same for a spec-chain doc. A Claude doc's link has
            # the artifact link's shape, so the same allow-list applies.
            doc = str(getattr(handoff, "spec_doc", "") or "")
            if _CLAUDE_ARTIFACT_URL.fullmatch(doc):
                state.claude_doc_url = doc

        # A guest loop — a contribution, a review — must not push the-loop's
        # spec tree into a repository it does not own (issue-185, PR #187
        # review; keyed on the loop since issue-352): exclude it from git
        # BEFORE the first state write creates it. `is True` on purpose — only
        # a bootstrap that positively established "guest" triggers this; a
        # hand-built runtime config without the key changes nothing.
        if self.config.get("guestLoop") is True:
            outcome = _exclude_spec_root(self.repo, self.spec_root)
            if outcome == "added":
                eventlog.emit(
                    "graph.spec_tree_excluded",
                    work_item=ref or work_item_id,
                    path=self.spec_root,
                )
                logger.info(
                    "%s: %s excluded from git — the-loop is a guest in this "
                    "repository, so its spec tree stays out of history",
                    ref or work_item_id,
                    self.spec_root,
                )

        node_id = self._route_skips(
            state, item, self.graph.start, self.declared_skips(state)
        )
        state.enter(node_id)
        # Which loop this state walks (issue-185): recorded once, at the only
        # moment the choice is made, so every later reader — the daemon, `the-loop
        # check`, the graph verbs — resolves the same graph without re-deriving
        # it from a control record that may live on another machine.
        state.loop = self.graph.name or state.loop
        state.phase = self.phase_of(node_id)  # what the label will say (issue-378)
        state.save(
            self.state_dir(item)
        )  # persist BEFORE any dependent side effect (R8.2)
        node = self.graph.node(node_id)
        entered = run_chain(
            node.entry,
            self._context(
                item,
                node,
                "entry",
                surface=self._surface(state),
                # The phase-selection checklist reads it (issue-517, C7).
                handoff=state.handoff,
            ),
        )
        eventlog.emit("graph.started", work_item=item.ref, node=node_id)
        logger.info("%s entered the graph at %s", item.ref, node_id)
        # The operator's hooks hear the first phase before the channels do
        # (issue-344), and a human start node is a wait they are told about.
        if (
            not state.phase
            or self._phase_changed(item, "", node_id, "", state.phase, "").notify
        ):
            self._lifecycle(item, "phase.started", node_id, state.phase)
        self._gate_waiting(item, node)
        report = NodeReport(
            node=node_id,
            status=PASS,
            outcome=PASS,
            attempts=state.record(node_id).attempts,
        )
        self._note_degradations(report, item, node_id, entered)
        return report

    def cleanup(
        self, work_item_id: str, ref: str = "", reason: str = ""
    ) -> Optional[NodeReport]:
        """Enter the ``cleanup`` node — the work item's local resources are going.

        A sibling of :meth:`start`, not of :func:`force`, and the distinction is
        the whole reason this exists. A force is an operator **bypassing a gate**:
        it warns, records the transition as forced, and posts an override
        announcement on the ticket. Cleanup bypasses nothing — the-loop is
        recording that it released the tmux sessions, the checkout and the local
        record — so it enters the node the same way ``start`` enters the first
        one: persist the pointer, then run the entry chain (issue-186, R5.2).

        Entering from **anywhere** is legitimate and honest. The ordinary path is
        from ``complete``; a work item closed as `wontfix` mid-flight is entered
        from wherever it stood, its earlier records untouched, so
        ``check --recompute`` still reports every gate that never ran.

        Returns ``None`` — a recorded no-op — in the three cases where there is
        nothing to record: the loop declares no ``cleanup`` node (``pdlc-pr-loop``),
        the work item never entered the graph, or the pointer is already there.
        """
        node = self.graph.nodes.get(CLEANUP_NODE)
        if node is None:
            logger.debug(
                "%s walks a loop with no %s node; nothing to record",
                work_item_id,
                CLEANUP_NODE,
            )
            return None
        item = self.work_item(work_item_id, ref)
        state = WorkItemState.load(self.state_dir(item), work_item_id)
        if not state.current_node:
            return None  # never entered the graph: there is no walk to end
        if state.current_node == CLEANUP_NODE:
            return None  # idempotent: a second cleanup re-runs no entry chain
        from_node = state.current_node
        state.enter(CLEANUP_NODE)
        state.phase = self.phase_of(CLEANUP_NODE, state.phase)
        state.save(self.state_dir(item))  # persist BEFORE any side effect (R8.2)
        entered = run_chain(
            node.entry,
            self._context(item, node, "entry", surface=self._surface(state)),
        )
        eventlog.emit(
            "graph.cleaned",
            work_item=item.ref,
            **{"from": from_node},
            reason=reason or None,
        )
        self._lifecycle(
            item, "phase.started", CLEANUP_NODE, state.phase, **{"from": from_node}
        )
        logger.info(
            "%s entered %s from %s — its local resources are being released",
            item.ref,
            CLEANUP_NODE,
            from_node,
        )
        report = NodeReport(
            node=CLEANUP_NODE,
            status=PASS,
            outcome=PASS,
            attempts=state.record(CLEANUP_NODE).attempts,
        )
        self._note_degradations(report, item, CLEANUP_NODE, entered)
        return report

    def complete(
        self,
        work_item_id: str,
        ref: str = "",
        node: str = "",
        actor: str = "",
    ) -> Dict[str, Any]:
        """A completion **claim**: the session says a node's work is done (issue-148).

        The claim carries no verdict and no event text — it is a prompt to run
        the current node's exit chain, nothing more (R1.2). The chain reads
        checked-in artifacts; a claim for work that is not actually done blocks
        on exactly what it would block on anyway.

        Claims name the node they are about (R1.4/R1.5): a replayed claim for a
        node the pointer has already left is a recorded no-op, and a claim for a
        node that is neither current nor past is refused naming the current one.
        The whole load→evaluate→save window runs under the work-item-state lock —
        this verb is the second writer beside the daemon's GraphLink.
        """
        item = self.work_item(work_item_id, ref)
        state_dir = self.state_dir(item)
        if self.state_subpath and not any(
            (state_dir / name).is_file()
            for name in (STATE_FILENAME, LEGACY_STATE_FILENAME)
        ):
            # An inner loop nobody started has no folder, and taking the lock
            # would create one — which `await-inner-loops` cannot tell from a
            # loop. Say what starts it, and write nothing.
            return {
                "node": node or "",
                "status": "refused",
                "outcome": "",
                "moved": False,
                "currentNode": "",
                "messages": [strings.t("graph.runtime.complete.inner-not-started")],
                "reason": "not-started",
            }
        try:
            with state_lock(state_dir):
                return self._complete_locked(item, work_item_id, ref, node, actor)
        except StateLockBusy:
            return {
                "node": node or "",
                "status": "busy",
                "outcome": "",
                "moved": False,
                "currentNode": "",
                "messages": ["another the-loop process holds the work-item-state lock"],
                "reason": "busy",
            }

    def _complete_locked(
        self, item: WorkItem, work_item_id: str, ref: str, node: str, actor: str
    ) -> Dict[str, Any]:
        state = WorkItemState.load(self.state_dir(item), work_item_id)
        if not state.current_node:
            return {
                "node": node or "",
                "status": "refused",
                "outcome": "",
                "moved": False,
                "currentNode": "",
                "messages": [
                    "this work item has not entered the graph; nothing to complete"
                ],
                "reason": "not-started",
            }
        current = state.current_node
        # A session assigned before a rename claims under the id it was given
        # (issue-557): read it as the node that replaced it.
        claimed = self.graph.current_name(node) if node else current
        order = [n.id for n in self.graph.ordered()]
        if claimed != current:
            past = (
                claimed in order
                and current in order
                and order.index(claimed) < order.index(current)
            )
            reason = "already-past" if past else "not-current"
            return {
                "node": claimed,
                "status": "noop" if past else "refused",
                "outcome": "",
                "moved": False,
                "currentNode": current,
                "messages": [
                    f"the current node is {current!r}"
                    + (" and the claimed node is behind it" if past else "")
                ],
                "reason": reason,
            }
        state.completions[claimed] = {"at": utc_now(), "by": actor or "cli"}
        state.save(self.state_dir(item))
        report = self.advance(work_item_id, ref=ref)
        landed = WorkItemState.load(self.state_dir(item), work_item_id)
        after = landed.current_node
        answer = {
            "node": claimed,
            "status": report.status,
            "outcome": report.outcome,
            "moved": after != current,
            "currentNode": after,
            "messages": report.messages,
            "reason": "",
        }
        if after != current and report.entered == after:
            answer.update(self._next_assignment(item, landed, report))
        return answer

    def _next_assignment(
        self, item: WorkItem, state: "WorkItemState", report: NodeReport
    ) -> Dict[str, Any]:
        """``assignment`` and ``next`` for the node a claim entered.

        ``advanced to <node>`` told the claiming session where it stood and not
        what to do there, and it ended its turn. Empty — both keys absent — when
        the entry chain already pushed the assignment into a session, and
        at a terminal node, where nothing is left to assign.
        """
        from .hooks.assignment import claim_assignment

        node = self.graph.node(report.entered)
        if report.assignment_delivered or node.terminal:
            return {}
        ctx = self._context(
            item, node, "entry", surface=self._surface(state), handoff=state.handoff
        )
        return {
            "assignment": claim_assignment(ctx),
            "next": {
                "node": node.id,
                "actor": node.actor,
                "command": str(node.command or ""),
                "continue": node.actor == "agent",
            },
        }

    def advance(
        self,
        work_item_id: str,
        ref: str = "",
        event: Optional[Mapping[str, Any]] = None,
    ) -> NodeReport:
        """Evaluate the current node's exit chain and take the matching edge.

        ``event`` is the inbound event that prompted this advance, passed to the
        chain as :attr:`HookContext.event` (issue-113). It is what lets a
        human-gate hook such as ``classify-feedback`` see the comments that just
        arrived; without it the gate has nothing to classify and waits forever.
        """
        return self._advance(work_item_id, ref, event, inbound=False)

    def advance_on_event(
        self,
        work_item_id: str,
        ref: str = "",
        event: Optional[Mapping[str, Any]] = None,
    ) -> NodeReport:
        """An inbound event reached the work item's session.

        A comment is not a claim. A human-owned node, or a node whose exit chain
        has a hook that declared it reads the event, is advanced exactly as
        :meth:`advance` does — the gate classifies what arrived. Any other node
        is read without the event: a met gate still advances, and an unmet one
        writes nothing — no block, no park, no escalation. Those now come only
        from the session's own claim (:meth:`complete`).
        """
        return self._advance(work_item_id, ref, event, inbound=True)

    def _exit_reads_event(self, node: Any) -> bool:
        """Whether a hook of ``node``'s exit chain declared ``reads_event``."""
        return any(
            reads_event(self.graph.hook_for(hook_of(spec))) for spec in node.exit
        )

    def _advance(
        self,
        work_item_id: str,
        ref: str,
        event: Optional[Mapping[str, Any]],
        inbound: bool,
    ) -> NodeReport:
        item = self.work_item(work_item_id, ref)
        state = WorkItemState.load(self.state_dir(item), work_item_id)
        skips = self.declared_skips(state)
        if state.current_node:
            node_id = state.current_node
        else:
            # The CLI-only path never calls start(), so routing past already
            # declared skips lands here too — otherwise a fresh item would gate
            # the very node its author declared away (issue-177).
            node_id = self._route_skips(state, item, self.graph.start, skips)
        node = self.graph.node(node_id)
        # An event nobody on this node reads only LOOKS at the gate:
        # the chain runs once, without it, and an unmet verdict is not recorded.
        read_only = (
            inbound and node.actor != "human" and not self._exit_reads_event(node)
        )
        if read_only:
            event = None

        outcome = self.evaluate(
            node_id,
            item,
            event=event,
            skips=skips,
            decisions=state.decisions,
            surface=self._surface(state),
            visited=_visited(state),
            # Only the walk itself hands the record to a hook (issue-517):
            # `check` stays a read of the artifacts alone.
            handoff=state.handoff,
        )
        report = NodeReport(
            node=node_id,
            status=outcome.status,
            outcome=outcome.outcome,
            messages=[m.render() for m in outcome.messages],
            attempts=state.record(node_id).attempts,
        )
        # An exit hook can degrade too — `classify-phase-selection` posts the
        # confirmation comment — and it does so on the wait and block paths as
        # much as on the passing one, so this is read before any of them return.
        self._note_degradations(report, item, node_id, outcome)

        if read_only and not outcome.satisfied:
            # The one write kept: a lock `import-handoff` already put on disk
            # must be recognised when the gate is next run.
            locked = self._record_handoff_locks(state, outcome)
            if self._record_handoff_findings(state, item, outcome) or locked:
                state.save(self.state_dir(item))
            return report

        if outcome.status == WAIT:
            state.park(node_id, outcome.render() or "awaiting a human")
            state.save(self.state_dir(item))
            eventlog.emit("graph.parked", work_item=item.ref, node=node_id)
            return report

        if outcome.status == BLOCK:
            self._record_handoff_locks(state, outcome)
            self._record_handoff_findings(state, item, outcome)
            rendered = outcome.render()
            repeated = state.note_block(node_id, rendered)
            rec = state.record(node_id)
            state.save(self.state_dir(item))
            if repeated or rec.attempts >= node.max_attempts:
                eventlog.emit(
                    "graph.escalated",
                    level="warning",
                    work_item=item.ref,
                    node=node_id,
                    attempts=rec.attempts,
                    repeated=repeated,
                )
                report.status = "escalated"
            else:
                eventlog.emit(
                    "graph.blocked",
                    work_item=item.ref,
                    node=node_id,
                    hook=outcome.blocking.hook if outcome.blocking else "",
                )
            return report

        # satisfied — record any skips this chain declared, then take the edge.
        # Order matters: the selection gate's own result decides which nodes the
        # very next hop routes around.
        if self._record_selected_skips(state, item, outcome):
            skips = self.declared_skips(state)
        if self._record_handoff_import(state, item, outcome):
            skips = self.declared_skips(state)
        # The phase this walk is in, before the pointer moves (issue-378): the
        # node's own, or the one it inherited from the nodes before it.
        left_phase = state.phase or self._current_phase(state, node_id)
        state.exit(node_id, outcome.outcome)
        target = self.graph.next_node(node_id, outcome.outcome)
        if target is not None:
            # A declared-skipped successor is walked around, not entered
            # (issue-177) — its record says `skipped`, its hooks never run.
            target = self._route_skips(state, item, target, skips)
        if target is None:
            if node.terminal:
                state.current_node = node_id
                state.save(self.state_dir(item))
                eventlog.emit("graph.completed", work_item=item.ref, node=node_id)
                self._gate_answered(item, node, outcome)
                if self._phase_changed(
                    item,
                    node_id,
                    node_id,
                    left_phase,
                    left_phase,
                    outcome.outcome,
                    terminal=True,
                ).notify:
                    self._lifecycle(
                        item,
                        "phase.completed",
                        node_id,
                        left_phase,
                        outcome=outcome.outcome,
                    )
                return report
            state.park(
                node_id, f"no declared edge from {node_id} on {outcome.outcome!r}"
            )
            state.save(self.state_dir(item))
            eventlog.emit(
                "graph.no_edge",
                level="warning",
                work_item=item.ref,
                node=node_id,
                outcome=outcome.outcome,
            )
            report.status = "escalated"
            report.messages.append(
                f"no declared edge from {node_id} on outcome {outcome.outcome!r}"
            )
            return report

        state.enter(target)
        entered_phase = self.phase_of(target, left_phase)
        state.phase = entered_phase
        entry_node = self.graph.node(target)
        if entry_node.actor == "human":
            # Park at publish (issue-393, B8/R4): a human node waits from the
            # moment its entry chain asks the human, not from the next
            # evaluation. Before this, the first answer arrived while `parked`
            # was still empty, `at_human_gate` read False, and an approval was
            # routed as a plain reply.
            state.park(target, "awaiting a human")
        state.save(
            self.state_dir(item)
        )  # persist BEFORE any dependent side effect (R8.2)
        # The gate just left was answered (issue-549 R11.6): said before the next
        # node's entry chain, so its message is closed before anything new posts.
        self._gate_answered(item, node, outcome)
        if entry_node.actor == "human":
            eventlog.emit("graph.parked", work_item=item.ref, node=target, via="entry")
            # `session: inherit` honoured for real (issue-148, R5): decide which
            # session this gate runs in, and record how it was arrived at. The
            # registry stays the dispatch authority — this is the graph's own
            # binding, consulted and logged, not a routing override.
            binding, how = self.resolve_session(entry_node, state, item)
            eventlog.emit(
                "graph.gate_session",
                work_item=item.ref,
                node=target,
                resolution=how,
                session=(binding or {}).get("id") or None,
            )
        entered = run_chain(
            entry_node.entry,
            self._context(
                item,
                entry_node,
                "entry",
                surface=self._surface(state),
                handoff=state.handoff,
            ),
        )
        eventlog.emit(
            "graph.advanced",
            work_item=item.ref,
            node=node_id,
            to=target,
            outcome=outcome.outcome,
        )
        report.messages.append(f"advanced to {target}")
        # Imported here: the hooks package reaches back into `the_loop.core`.
        from .hooks.assignment import DELIVER_ASSIGNMENT

        report.entered = target
        report.assignment_delivered = any(
            result.hook == DELIVER_ASSIGNMENT and result.data.get("delivered")
            for result in entered.results
        )
        # The entry chain of the node just ENTERED — attributed to that node,
        # not to the one this advance left. This is where the phase-selection
        # checklist and the phase label are posted, and where issue-194's silence
        # was loudest: the work item parked on a question nobody was asked.
        self._note_degradations(report, item, target, entered)
        self._gate_waiting(item, entry_node)
        # The lifecycle follows the label (issue-378): a phase completes and the
        # next starts only when the label changed — after the entry chain, so a
        # subscriber reading the ticket on the event finds the label already set.
        if entered_phase != left_phase:
            # One `phase_changed` hook point per transition (issue-344), asked
            # before the channels are told; `notify: false` silences both lines.
            if self._phase_changed(
                item, node_id, target, left_phase, entered_phase, outcome.outcome
            ).notify:
                self._lifecycle(
                    item,
                    "phase.completed",
                    node_id,
                    left_phase,
                    outcome=outcome.outcome,
                    to=target,
                )
                self._lifecycle(item, "phase.started", target, entered_phase)
        else:
            # A step WITHIN a phase (issue-393 R6.3): the graph moved to a new
            # node but the phase label did not change — the review chain walking
            # self-review → critic-review → security-review is the loud case, the
            # one the report's 55-minute silence lived in. Emit a progress event
            # so the room edits that phase's single message in place (RoomPolicy's
            # progress-edit rule) rather than saying nothing until the phase ends.
            self._lifecycle(
                item,
                "phase.progress",
                target,
                entered_phase,
                outcome=outcome.outcome,
                to=target,
            )
        return report

    def _current_phase(self, state: "WorkItemState", node_id: str) -> str:
        """The phase ``node_id`` is in, for a state file written before
        ``state.phase`` existed (issue-378): its own, else the phase of the
        nearest node before it in the walk's record that declares one. A best
        effort for one transition — the next one writes ``state.phase``."""
        own = self.phase_of(node_id)
        if own:
            return own
        entered = [nid for nid in state.nodes if nid != node_id]
        for previous in reversed(entered):
            phase = self.phase_of(previous)
            if phase:
                return phase
        return ""


def _announce_force(runtime: "Runtime", item: WorkItem, record: Dict[str, Any]) -> str:
    """Post the force to the ticket — the audit record a human actually reads.

    Best-effort: an integration outage must not prevent the operator unblocking
    their work item. The other two records (work-item state and the event log) are
    already durable, so a failure here degrades the trail rather than
    losing it.

    Returns the error when the comment did not go up, ``""`` otherwise — the
    caller reports it as a warning (issue-194). "Best-effort" was never meant to
    mean "the operator is told the audit trail exists when it does not".
    """
    from ..authz import mark_self_authored
    from .integrations import IntegrationError, integration_for

    warnings = "".join(f"\n- ⚠️ {w}" for w in record.get("warnings") or [])
    body = mark_self_authored(
        strings.t(
            "graph.runtime.force-comment",
            from_node=record["from"],
            to_node=record["to"],
            actor=record["actor"],
            reason=record["reason"],
            warnings=warnings,
        )
    )
    try:
        integration_for(item.ref, runtime.config).call(
            "add-comment", ref=item.ref, body=body
        )
    except (IntegrationError, Exception) as exc:  # noqa: BLE001
        logger.warning("could not post the force audit comment: %s", exc)
        return str(exc)
    return ""


# -- declared skips: the operator channel (issue-177) --------------------------


@dataclass
class SkipResult:
    work_item: str
    declared: List[str] = field(default_factory=list)
    rejected: List[Dict[str, str]] = field(default_factory=list)
    reason: str = ""
    #: Best-effort steps that did not happen — today, only the audit comment
    #: (issue-194). A declaration whose paper trail never reached the ticket is
    #: still a declaration, but the operator has to know to post it themselves.
    warnings: List[str] = field(default_factory=list)


def _announce_skips(
    runtime: "Runtime", item: WorkItem, declared: List[str], record: Dict[str, Any]
) -> str:
    """Post the declaration to the ticket — the audit record a human reads.

    Best-effort, like the force announcement: an integration outage must not
    prevent the operator declaring their skips; the state record and the event
    log are already durable. Returns the error when the comment did not go up,
    ``""`` otherwise (issue-194).
    """
    from ..authz import mark_self_authored
    from .integrations import IntegrationError, integration_for

    body = mark_self_authored(
        strings.t(
            "graph.runtime.skips-comment",
            nodes=", ".join(f"`{n}`" for n in declared),
            by=record["by"],
            reason=record["reason"],
        )
    )
    try:
        integration_for(item.ref, runtime.config).call(
            "add-comment", ref=item.ref, body=body
        )
    except (IntegrationError, Exception) as exc:  # noqa: BLE001
        logger.warning("could not post the skip audit comment: %s", exc)
        return str(exc)
    return ""


@dataclass
class ReposResult:
    """What a repository declaration did (issue-365, decision-127)."""

    work_item: str
    declared: List[str] = field(default_factory=list)
    rejected: List[Dict[str, str]] = field(default_factory=list)
    previous: List[str] = field(default_factory=list)


def declare_repos(
    runtime: Runtime,
    work_item_id: str,
    repos: Optional[List[str]] = None,
    ref: str = "",
    clear: bool = False,
) -> ReposResult:
    """Declare the repositories this work item raises pull requests in (issue-183).

    **The agent's channel, and deliberately not a human gate's.** Which
    repositories a change spans is not knowable when the work item starts — it
    follows from `design.md` and `tasks.md` — so this is called once the task DAG
    says what the change touches, at `tasks-breakdown` or `implementation`, and
    `await-inner-loops` reads it back to hold `implementation` until every
    declared repository's inner loop has finished. The declaration is the PLAN; a
    session record keyed by repository is the evidence, and only exists once a
    pull request has been opened. That gap is the whole reason the declaration
    exists: a contribution planned and never opened is otherwise
    indistinguishable from one that was never needed.

    **The flags are the full set**, not an append: re-running corrects a
    declaration rather than growing it, so an agent that learns of a fourth
    repository states all four. ``clear`` declares none, which is the state's own
    default and reads as *no declaration*.

    Bounded twice, both in the shrinking direction:

    * **Shape** — every value goes through ``repo_state_key``, the trust boundary
      between a repository name and the filesystem (issue-183), **and**
      ``parse_repo_path``, the grammar every repository path passes. The first is
      what refuses ``.`` and ``..``; without it a value the gate would later
      block on could be declared here and only fail at ``implementation``.
    * **The instance's own declaration** — when ``repositories`` is set, a
      repository outside it is refused. Nothing routes events for an undeclared
      repository, so its inner loop would never start and the gate would wait
      forever; refusing here, naming the set, is the difference between a message
      and a hang.

    No ticket comment: unlike a skip or a force, this takes nothing away and is a
    checked-in diff a reviewer reads in the pull request.
    """
    from ..repos import declared_repositories, parse_repo_path
    from .hooks.loops import repo_state_key, short_repo

    item = runtime.work_item(work_item_id, ref)
    state_dir = runtime.state_dir(item)
    state = WorkItemState.load(state_dir, work_item_id)
    previous = list(state.repos)
    if clear:
        with state_lock(state_dir):
            state = WorkItemState.load(state_dir, work_item_id)
            state.repos = []
            state.save(state_dir)
        return ReposResult(work_item=work_item_id, declared=[], previous=previous)

    config = runtime.config or {}
    allowed = {f"{entry.owner}/{entry.repo}" for entry in declared_repositories(config)}
    accepted: List[str] = []
    rejected: List[Dict[str, str]] = []
    for raw in repos or []:
        value = str(raw).strip()
        try:
            # The filesystem boundary first: this value becomes a directory name
            # under `pr-loops/`, and `..` is a segment `is_github_name` admits.
            repo_state_key(value)
            # A host that is not this deployment's is refused, not dropped:
            # `evil.example/acme/api` is not `acme/api` here.
            short_repo(value, str(config.get("githubHost") or ""))
            parsed = parse_repo_path(value, config)
        except Exception as exc:  # noqa: BLE001 — a malformed entry is not a candidate
            rejected.append({"repo": value, "why": str(exc)})
            continue
        name = f"{parsed.owner}/{parsed.repo}"
        if allowed and name not in allowed:
            rejected.append(
                {
                    "repo": value,
                    "why": (
                        "not in this instance's `repositories` — nothing routes "
                        f"its events, so its inner loop would never start "
                        f"({', '.join(sorted(allowed))})"
                    ),
                }
            )
            continue
        if name not in accepted:
            accepted.append(name)
    if rejected:
        # All or nothing: a partial declaration is a gate waiting on a set
        # nobody chose. Report what was wrong and change nothing.
        return ReposResult(
            work_item=work_item_id,
            declared=[],
            rejected=rejected,
            previous=previous,
        )
    with state_lock(state_dir):
        state = WorkItemState.load(state_dir, work_item_id)
        state.repos = accepted
        state.save(state_dir)
    eventlog.emit(
        "graph.repos_declared",
        work_item=item.ref,
        repos=accepted,
    )
    return ReposResult(work_item=work_item_id, declared=accepted, previous=previous)


def declare_skips(
    runtime: Runtime,
    work_item_id: str,
    tokens: List[str],
    reason: str,
    actor: str = "",
    ref: str = "",
) -> SkipResult:
    """Declare skips for a work item — the operator channel (issue-177, R2.3).

    The sibling of :func:`force`, with the same posture: human-attributed, a
    reason required, an audit comment posted, and **never a forged verdict** —
    a declaration makes the runtime route around a node and report it as
    *skipped by declaration*, it does not mark any gate satisfied.

    Bounded twice: a token must resolve inside the graph's skip vocabulary
    (skippable nodes and shipped skip sets — protected gates are simply not in
    it), and it must land ahead of the pointer — a node already entered or
    passed is refused, because a skip is a plan, not an amnesty (R2.6).
    """
    if not reason or not reason.strip():
        raise ValueError(
            "--reason is required: an unexplained skip is refused. Record why "
            "this work item does not walk the phase."
        )
    if not tokens:
        raise ValueError("name at least one node or skip set to declare")

    item = runtime.work_item(work_item_id, ref)
    state = WorkItemState.load(runtime.state_dir(item), work_item_id)

    accepted, bad_tokens = runtime.graph.expand_skip_tokens(tokens)
    rejected: List[Dict[str, str]] = [
        {"token": token, "why": "not a skippable node or shipped skip set"}
        for token in bad_tokens
    ]

    order = [n.id for n in runtime.graph.ordered()]
    current = state.current_node
    declared: List[str] = []
    at = utc_now()
    by = actor or "(shell)"
    for node_id, token in accepted.items():
        rec = state.nodes.get(node_id)
        entered = bool(rec and rec.entered_at)
        behind = bool(
            current
            and node_id in order
            and current in order
            and order.index(node_id) < order.index(current)
        )
        if node_id == current or entered or behind:
            rejected.append(
                {
                    "token": node_id,
                    "why": "already entered or behind the pointer — a skip is "
                    "a plan, not an amnesty",
                }
            )
            continue
        state.skips.setdefault(
            node_id,
            {
                "via": "cli",
                "token": token,
                "by": by,
                "reason": reason.strip(),
                "at": at,
            },
        )
        declared.append(node_id)

    warnings: List[str] = []
    if declared:
        state.save(runtime.state_dir(item))
        eventlog.emit(
            "graph.skips_declared",
            work_item=item.ref,
            via="cli",
            actor=by,
            reason=reason.strip(),
            nodes=list(declared),
        )
        logger.info("%s: declared skips %s (%s)", item.ref, declared, reason.strip())
        failed = _announce_skips(
            runtime, item, declared, {"by": by, "reason": reason.strip()}
        )
        if failed:
            warnings.append(f"could not post the audit comment: {failed}")
    for entry in rejected:
        eventlog.emit(
            "graph.skips_rejected",
            level="warning",
            work_item=item.ref,
            token=entry["token"],
            via="cli",
            why=entry["why"],
        )
    return SkipResult(
        work_item=item.ref,
        declared=declared,
        rejected=rejected,
        reason=reason.strip(),
        warnings=warnings,
    )


# -- the escape hatch ---------------------------------------------------------


@dataclass
class ForceResult:
    work_item: str
    from_node: str
    to_node: str
    reason: str
    warnings: List[str] = field(default_factory=list)


def force(
    runtime: Runtime,
    work_item_id: str,
    to_node: str,
    reason: str,
    actor: str = "",
    ref: str = "",
) -> ForceResult:
    """Move a work item to ``to_node`` regardless of gates (issue-109, R10).

    **A force moves the pointer. It never forges a verdict.** The transition is
    recorded as ``forced`` and the bypassed node's gate keeps whatever it
    actually evaluated to — so ``check --recompute`` still reports it unmet, and
    CI, the diff and any reviewer see a forced transition for exactly what it
    is. The operator gets unblocked; nobody gets misled.

    An override that also marked the gate satisfied would be a verdict-forging
    tool, and every guarantee in the design would then be worth only as much as
    the operator's discipline.
    """
    if not reason or not reason.strip():
        raise ValueError(
            "--reason is required: an unexplained override is refused. Record why "
            "you are bypassing the gate."
        )
    target = runtime.graph.node(to_node)  # raises GraphConfigError, listing valid ids

    item = runtime.work_item(work_item_id, ref)
    state = WorkItemState.load(runtime.state_dir(item), work_item_id)
    from_node = state.current_node or runtime.graph.start

    warnings: List[str] = []
    if runtime.graph.next_node(from_node, PASS) != to_node and not any(
        e.target == to_node for e in runtime.graph.edges_from(from_node)
    ):
        warnings.append(
            f"{from_node} → {to_node} is not a declared edge; you are deliberately "
            "outside the model"
        )
    if target.required or runtime.graph.node(from_node).required:
        bypassed = from_node if runtime.graph.node(from_node).required else to_node
        warnings.append(
            f"node {bypassed!r} is marked required — this force bypasses a "
            "guarantee the process treats as mandatory"
        )

    record = {
        "from": from_node,
        "to": to_node,
        "reason": reason.strip(),
        "actor": actor or "(shell)",
        "at": utc_now(),
        "warnings": list(warnings),
    }
    state.forced.append(record)
    # Mark the destination forced — NOT the bypassed gate satisfied.
    state.enter(to_node)
    state.record(to_node).forced = True
    # The phase pointer follows the move (issue-378) so the next ordinary
    # transition compares against where the walk actually is; nothing is
    # published — a force runs no entry chain and sets no label.
    state.phase = runtime.phase_of(to_node, state.phase)
    state.save(runtime.state_dir(item))

    eventlog.emit(
        "graph.forced",
        level="warning",
        work_item=item.ref,
        **{"from": from_node},
        to=to_node,
        actor=record["actor"],
        reason=record["reason"],
    )
    logger.warning(
        "FORCED %s: %s → %s (%s)%s",
        item.ref,
        from_node,
        to_node,
        record["reason"],
        "".join(f"\n  warning: {w}" for w in warnings),
    )
    failed = _announce_force(runtime, item, record)
    if failed:
        # Deliberately not in `record["warnings"]`: that list is the audit record
        # of what this force BYPASSED, written to work-item state before the comment
        # was attempted. This is a warning about the reporting, and it belongs
        # only to the result the operator is reading right now.
        warnings = warnings + [f"could not post the audit comment: {failed}"]
    return ForceResult(
        work_item=item.ref,
        from_node=from_node,
        to_node=to_node,
        reason=record["reason"],
        warnings=warnings,
    )
