"""Core capability: the process graph, repo-scoped (issue-161).

``check``/``status`` are pure reads (the ``the-loop check`` contract — no
network, no subprocess, no mutation — now holds of these functions; a client's
hop to the service is transport). The mutating verbs are the same runtime verbs
the graph command exposes; ``force`` requires a human-attributed reason and is
deliberately absent from the MCP surface (design §Security).

Every verb takes an optional ``pr`` (issue-172): a pull-request number selects
that PR's **inner loop** (``pdlc-pr-loop``, state under the work item's
``pr-loops/pr-<n>/``); ``None`` — the default and the whole pre-issue-172
surface — is the work item's outer ``pdlc-work-item-loop``. ``pr_repo``
qualifies that number by repository for a work item spanning several
(issue-183): ``pr-loops/<owner>__<repo>/pr-<n>/``, still under the one spec
directory in the origin repository. It is meaningless without ``pr``.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from ..graph.bootstrap import build_runtime
from ..graph import runtime as graph_runtime

logger = logging.getLogger("the-loop.graph")


def repo_resolves(repo: str) -> bool:
    """Does ``repo`` name a directory this process can use?

    The predicate behind :func:`resolve_repo`, factored out rather than copied so
    a caller can ask the boundary's question without catching its exception
    (issue-238). One predicate, one answer: the day these two disagree is the day
    a path one of them rejects reaches core through the other.
    """
    return Path(repo).expanduser().is_dir()


def resolve_repo(repo: str) -> Path:
    """Validate a repo path at the trust boundary: it must exist and be a
    directory (abuse case 3 — no core call on unvetted input)."""
    if not repo_resolves(repo):
        raise ValueError(f"repo path is not a directory: {repo}")
    return Path(repo).expanduser().resolve()


def work_item_id(work_item: str) -> str:
    """``github:octo/repo#396`` → ``issue-396``, ``jira:<site>/PROJ-7`` →
    ``jira-proj-7`` (issue-475); anything else unchanged (issue-396).

    The graph names a work item by its spec-directory id and the ingress by a
    provider-qualified ref, and the daemon translates one into the other with
    :func:`the_loop.graphlink.spec_id_for` before it writes a single byte of state.
    Until issue-396 the CLI's verbs took the positional as an id verbatim, so
    ``graph status github:…#1`` addressed ``docs/specs/github:…#1/`` — a
    directory that never exists — and reported the graph's start node in silence.

    Applied first in every verb here, so the API and the MCP tool accept a ref
    too. Total and narrow: only a parsable GitHub or Jira ref is translated, through
    the same parser and the same convention the daemon uses (``issue-<int>``,
    ``jira-<key>-<int>``), so no
    argument can name a path shape it could not name before; a bare id, another
    provider's ref or anything unparsable comes back exactly as it went in.
    """
    text = work_item.strip()
    if ":" not in text:
        return text
    from ..graphlink import spec_id_for
    from ..sessions import WorkItemRef

    try:
        ref = WorkItemRef.parse(text)
    except ValueError:
        return text
    return spec_id_for(ref) or text


def _recorded_loop(path: Path, work_item: str, spec_root: str) -> str:
    """The outer-path loop this work item's state records (issue-185).

    ``""`` — the shipped default — for a fresh item, a pre-issue-185 state
    file, or anything unreadable; only a non-default **outer-path** loop is ever
    returned, because the state file is agent-writable and must not choose
    arbitrary graphs. This is what lets `the-loop check`/`graph` address a
    contribution or an ad-hoc item (issue-225) with no new flags: the recorded
    fact travels with the checkout. An operator's own graph (issue-343) is
    returned when this machine's CLI config declares its name.
    """
    from ..graph.bootstrap import load_cli_config_best_effort
    from ..graph.catalog import read_catalog
    from ..graph.model import resolve_outer_loop
    from ..graph.state import WorkItemState

    try:
        state = WorkItemState.load(path / spec_root / work_item, work_item)
        recorded = str(getattr(state, "loop", "") or "")
    except Exception:  # noqa: BLE001 — an unreadable state reads as the default
        return ""
    # The operator's own graphs (issue-343) are selectable by the names they
    # declare, and by nothing else. A malformed declaration is not swallowed
    # here: `build_runtime` parses the same block next and raises it.
    try:
        declared = read_catalog(load_cli_config_best_effort()).names
    except Exception:  # noqa: BLE001 — reported by build_runtime, which follows
        declared = ()
    return resolve_outer_loop(recorded, declared)


def _runtime(
    repo: str,
    pr: Optional[int] = None,
    pr_repo: str = "",
    work_item: str = "",
    spec_dir: str = "",
):
    """A runtime for ``repo``.

    ``spec_dir`` is the caller's explicit choice (``--spec-dir``); unset, the CLI
    config's ``routing.graph.specDir`` answers, else ``docs/specs``
    (:func:`the_loop.graph.bootstrap.resolve_spec_root`). Resolved **once** here
    and handed to both the loop lookup and the runtime, so the directory the
    recorded loop is read from is the directory the state is written to.

    Nothing here writes to the checkout (issue-352): until then the four verbs
    that drive the graph adopted an unconfigured repository by writing the-loop's
    default harness config into it, a file the CLI no longer reads or owns.
    """
    from ..graph.bootstrap import resolve_spec_root

    if pr_repo and pr is None:
        raise ValueError("pr_repo names a repository, not a loop: pass pr as well")
    path = resolve_repo(repo)
    spec_root = resolve_spec_root(override=spec_dir)
    loop = (
        _recorded_loop(path, work_item, spec_root) if pr is None and work_item else ""
    )
    return build_runtime(
        path,
        spec_root=spec_root,
        pr_number=pr,
        pr_repo=pr_repo,
        loop=loop,
        origin_repo=_registered_origin(path, work_item),
    )


def _registered_origin(path: Path, work_item: str) -> str:
    """``<owner>/<repo>`` as ``work_item``'s registration spells it, else ``""``.

    The checkout's ``origin`` slug is lowercased (``ghhost.repo_slug``), so a ref
    derived from it alone names ``github:octo-cat/the-repo#7`` for a ticket
    registered as ``github:Octo-Cat/The-Repo#7`` — and every channel lookup keyed
    on the registered spelling missed it (issue-549 R11.2). The session registry
    is asked first: a record for the same number whose owner/repo match the
    remote's, case aside, lends its spelling. ``""`` — nothing registered, no
    remote, a bare id that is not ``issue-<n>`` — lets ``build_runtime`` fall back
    to the remote exactly as before. Never fatal: this is a read for a nicer
    spelling, and a registry it cannot read is "nothing registered".
    """
    from ..ghhost import origin_repo as origin_of
    from ..graph.refs import derive_ref, identity_key

    if not work_item:
        return ""
    remote = origin_of(path)
    wanted = identity_key(derive_ref(work_item, remote)) if remote else ""
    if not wanted:
        return ""
    try:
        from ..graph.bootstrap import load_cli_config_best_effort
        from ..sessions import SessionRegistry
        from ..state import layout_from_config

        config = load_cli_config_best_effort()
        registry_dir = (
            str((config.get("routing") or {}).get("registryDir") or "")
            or layout_from_config(config).local_dir
        )
        sessions = SessionRegistry(registry_dir).list_sessions()
    except Exception as exc:  # noqa: BLE001 — an unreadable registry is "none"
        logger.debug("could not consult the session registry: %s", exc)
        return ""
    for session in sessions:
        ref = session.work_item
        if ref.provider == "github" and identity_key(ref.ref) == wanted:
            return f"{ref.owner}/{ref.repo}"
    return ""


def check(
    repo: str,
    work_item: str,
    recompute: bool = False,
    pr: Optional[int] = None,
    pr_repo: str = "",
    spec_dir: str = "",
    config: Optional[dict] = None,
) -> Dict[str, Any]:
    """`the-loop check` for one work item: the status report as a dict.

    A ``repo`` that does not resolve is **answered, not raised** (issue-238). A
    checkout that has been cleaned up is expected state on the machine that
    cleaned it up, and the only honest report about it is "position unknown" —
    which is what the control plane already renders from the frozen record.
    Calling it a caller error made the dashboard log a 400 per stale session per
    poll tick, forever, in a place no `catch` can suppress.

    Only ``check`` behaves this way, and deliberately: it is the one verb a
    client polls. Somebody asking to *advance* or *force* a repository that is
    not there has made a mistake and wants to be told, so the mutating verbs keep
    :func:`resolve_repo`'s ``ValueError``.

    The early return sits **before** :func:`_runtime`, which is what makes
    "no core call on unvetted input" structural rather than incidental — there is
    no path through this function that reaches the graph with a path the boundary
    rejected. The body names nothing the caller did not already send: no path, no
    error text, so the 200 tells them strictly less than the 400 did.

    **An ended work item whose state is not here is answered from its archive**
    (issue-452). Normal cleanup removes the checkout that held
    `work-item-state.json`; the closure copied the ending into the portable
    record first. So when the outer loop's state file is not found, the work item
    was named by **ref**, and that ref's portable record carries an `ended` stamp,
    the report is the archived one — its outcome and terminal record, and no node
    findings against a directory that is not the work item's. A found state file
    always wins, and `--recompute` over a spec directory that is present still
    evaluates its artifacts.

    **A work item with a live session on this machine also carries `session`**:
    the state :mod:`sessionstate` derives from the event log.
    ``config`` is the operator's CLI config; without one it is read best-effort.
    """
    named = work_item
    work_item = work_item_id(work_item)
    if not repo_resolves(repo):
        return {
            "workItem": work_item,
            "currentNode": "",
            "ok": False,
            "parked": None,
            "nodes": [],
            "repoResolved": False,
        }
    report = _check_report(repo, named, work_item, recompute, pr, pr_repo, spec_dir)
    session = _session_view(repo, named, work_item, config)
    if session is not None:
        report["session"] = session
    return report


def _session_view(
    repo: str, named: str, work_item: str, config: Optional[dict]
) -> Optional[Dict[str, Any]]:
    """The contract's `session` object for the work item's live session on this
    machine, else ``None``.

    The session is the registered one whose ref ``named`` is, or — for a bare
    id, which names no repository — the one working that id in this checkout.
    A read of the registry and the event log: nothing is written or emitted,
    and a state that cannot be read is no state, never a failed check.
    """
    try:
        from ..graph.bootstrap import load_cli_config_best_effort
        from ..graph.refs import identity_key
        from ..sessions import SessionRegistry
        from ..state import layout_from_config
        from . import sessionsurface

        config = config or load_cli_config_best_effort()
        registry_dir = (
            str((config.get("routing") or {}).get("registryDir") or "")
            or layout_from_config(config).local_dir
        )
        wanted = identity_key(named.strip())
        here = Path(repo).resolve()
        for session in SessionRegistry(registry_dir).list_sessions():
            ref = session.work_item.ref
            if not session.is_live:
                continue
            if identity_key(ref) == wanted or (
                work_item_id(ref) == work_item
                and session.cwd
                and Path(session.cwd).resolve() == here
            ):
                # A record of the registry's top level: a work item's own.
                return sessionsurface.Reader(config, pull_requests=()).view(ref)
    except Exception as exc:  # noqa: BLE001 — the session line is a decoration
        logger.debug("could not read the session's state: %s", exc)
    return None


def _check_report(
    repo: str,
    named: str,
    work_item: str,
    recompute: bool,
    pr: Optional[int],
    pr_repo: str,
    spec_dir: str,
) -> Dict[str, Any]:
    runtime = _runtime(repo, pr, pr_repo, work_item, spec_dir=spec_dir)
    report = runtime.status(work_item, recompute=recompute).as_dict()
    if report["stateFound"] or pr is not None or named.strip() == work_item:
        return report
    if recompute and runtime.spec_dir(work_item).is_dir():
        return report
    from .. import archive

    stamp = archive.ended_for(named.strip())
    if stamp is None:
        return report
    return archive.archived_report(work_item, named.strip(), stamp, report["statePath"])


def _node_facts(node: Any) -> Dict[str, Any]:
    return {"actor": node.actor, "command": node.command, "terminal": node.terminal}


def stop_report(
    repo: str, work_item: str, spec_dir: str = ""
) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
    """What the stop check judges: the recomputed report of the outer
    loop, and every node's ``actor``, ``command`` and ``terminal`` by node id.

    The report is the one ``the-loop check --recompute`` gives. The node facts
    come from the graph definition, never from work-item state, which the
    session being judged can write. Raises ``ValueError`` for a ``repo`` that is
    not a directory.
    """
    work_item = work_item_id(work_item)
    runtime = _runtime(repo, work_item=work_item, spec_dir=spec_dir)
    report = runtime.status(work_item, recompute=True).as_dict()
    return report, {node.id: _node_facts(node) for node in runtime.graph.ordered()}


def pointer(repo: str, work_item: str, spec_dir: str = "") -> Dict[str, Any]:
    """The node work-item state places the outer loop at: ``node``
    and that node's ``actor``, ``command`` and ``terminal``. ``{}`` when the
    work item was never entered or the pointer names no node of its graph.

    A position, never a verdict: no exit chain runs.
    """
    from ..graph.state import WorkItemState

    work_item = work_item_id(work_item)
    runtime = _runtime(repo, work_item=work_item, spec_dir=spec_dir)
    state_dir = runtime.state_dir(runtime.work_item(work_item))
    node = runtime.graph.nodes.get(
        WorkItemState.load(state_dir, work_item).current_node
    )
    return {"node": node.id, **_node_facts(node)} if node is not None else {}


def node_facts(
    repo: str, work_item: str, node: str, spec_dir: str = ""
) -> Dict[str, Any]:
    """One node's ``actor``, ``command`` and ``terminal`` from the definition of
    the work item's outer loop; ``{}`` for a node it does not have.

    What the watcher's nudge names. Like :func:`stop_report`'s facts it reads
    the graph definition only: no exit chain runs and no state is believed.
    """
    work_item = work_item_id(work_item)
    found = _runtime(repo, work_item=work_item, spec_dir=spec_dir).graph.nodes.get(node)
    return _node_facts(found) if found is not None else {}


def complete(
    repo: str,
    work_item: str,
    node: str = "",
    actor: str = "",
    ref: str = "",
    pr: Optional[int] = None,
    pr_repo: str = "",
    spec_dir: str = "",
) -> Dict[str, Any]:
    """A completion claim for the current (or named) node — issue-148 semantics."""
    work_item = work_item_id(work_item)
    runtime = _runtime(repo, pr, pr_repo, work_item, spec_dir=spec_dir)
    if pr is not None:
        # The answer carries the entered node's assignment, and an
        # inner loop's names its pull request — the keys the daemon's delivery
        # sets for the same renderer (`GraphLink`).
        runtime.config = {
            **runtime.config,
            "assignmentPr": pr,
            "assignmentPrRepo": pr_repo,
        }
    return runtime.complete(work_item, ref=ref, node=node, actor=actor)


def advance(
    repo: str,
    work_item: str,
    ref: str = "",
    pr: Optional[int] = None,
    pr_repo: str = "",
    spec_dir: str = "",
) -> Dict[str, Any]:
    """Evaluate the current node's exit chain and take the matching edge."""
    work_item = work_item_id(work_item)
    return (
        _runtime(repo, pr, pr_repo, work_item, spec_dir=spec_dir)
        .advance(work_item, ref=ref)
        .as_dict()
    )


def force(
    repo: str,
    work_item: str,
    to_node: str,
    reason: str,
    actor: str = "",
    ref: str = "",
    pr: Optional[int] = None,
    pr_repo: str = "",
    spec_dir: str = "",
) -> Dict[str, Any]:
    """The authorized-operator escape hatch. Requires a reason; never forges a
    verdict. Not exposed over MCP (design §Security)."""
    work_item = work_item_id(work_item)
    runtime = _runtime(repo, pr, pr_repo, work_item, spec_dir=spec_dir)
    result = graph_runtime.force(
        runtime, work_item, to_node, reason, actor=actor, ref=ref
    )
    return {
        "workItem": result.work_item,
        "fromNode": result.from_node,
        "toNode": result.to_node,
        "reason": result.reason,
        "warnings": list(result.warnings),
    }


def skip(
    repo: str,
    work_item: str,
    nodes: list,
    reason: str,
    actor: str = "",
    ref: str = "",
    pr: Optional[int] = None,
    pr_repo: str = "",
    spec_dir: str = "",
) -> Dict[str, Any]:
    """Declare skips for a work item (issue-177) — the operator channel.

    ``force``'s sibling: human-attributed, reason required, audited on the
    ticket, and deliberately absent from the MCP surface. Tokens outside the
    graph's skip vocabulary, or naming nodes the pointer already reached, come
    back in ``rejected`` rather than taking effect.
    """
    work_item = work_item_id(work_item)
    runtime = _runtime(repo, pr, pr_repo, work_item, spec_dir=spec_dir)
    result = graph_runtime.declare_skips(
        runtime,
        work_item,
        [str(n) for n in (nodes or [])],
        reason,
        actor=actor,
        ref=ref,
    )
    return {
        "workItem": result.work_item,
        "declared": list(result.declared),
        "rejected": list(result.rejected),
        "reason": result.reason,
        # Best-effort steps that did not happen — the audit comment (issue-194).
        # A declaration whose paper trail never reached the ticket is still a
        # declaration, and the operator has to be told so they can post it.
        "warnings": list(result.warnings),
    }


def pr_spec(
    repo: str,
    work_item: str,
    pr: int,
    checkout: str,
    pr_repo: str = "",
    disclosure_approval: str = "",
    still_valid: str = "",
    spec_dir: str = "",
    client: Any = None,
) -> Dict[str, Any]:
    """Verify one delivery PR's PR spec and record it (issue-543).

    Online, unlike every other verb here: it reads the PR, both repositories'
    visibility and any comment URL it is given through the GitHub API, and runs
    ``git`` in ``checkout``. It writes exactly one file, ``pr-spec.json`` in the
    PR's inner-loop directory; the offline ``pr-spec-current`` hook gates on it.
    """
    from ..graph.hooks.loops import short_repo
    from ..graph.prspec_verb import PrSpecRequest, record_pr_spec
    from ..graph.refs import derive_ref
    from ..graph.state import WorkItemState, utc_now

    if pr is None or int(pr) <= 0:
        raise ValueError("pr must be a pull-request number")
    if not checkout:
        raise ValueError("checkout must name the pull request's working tree")
    work_item = work_item_id(work_item)
    runtime = _runtime(repo, pr, pr_repo, work_item, spec_dir=spec_dir)
    origin = str(runtime.config.get("originRepo") or "")
    if not origin:
        raise ValueError(
            "the origin repository is unknown: run from the origin checkout, whose "
            "`origin` remote names it"
        )
    item = runtime.work_item(work_item)
    outer = WorkItemState.load(item.spec_dir, work_item)
    host = str(runtime.config.get("githubHost") or "")
    work_item_ref = (
        outer.work_item
        if ":" in str(outer.work_item or "")
        else derive_ref(work_item, origin, host=host)
    )
    if client is None:
        from ..graph.bootstrap import load_cli_config_best_effort
        from .github_ops import _client

        client = _client(load_cli_config_best_effort(), None)
    request = PrSpecRequest(
        work_item_id=work_item,
        work_item_ref=work_item_ref,
        pr_ref=str(runtime.config.get("prRef") or ""),
        # The runtime's own answer (issue-576): the short name, whichever
        # spelling `--pr-repo` came in, so the API call and the record agree.
        pr_repo=short_repo(pr_repo, host) or origin,
        pr_number=int(pr),
        origin=origin,
        spec_dir=item.spec_dir,
        record_dir=runtime.state_dir(item),
        checkout=Path(checkout).expanduser(),
        pull_requests=list(outer.pull_requests),
        declared_repos=list(outer.repos),
        skips=dict(outer.skips or {}),
        authorized=list(runtime.config.get("authorizedUsers") or []),
        disclosure_approval=disclosure_approval,
        still_valid=still_valid,
        now=utc_now(),
        host=host,
    )
    result = record_pr_spec(request, client)
    from .. import eventlog

    eventlog.emit(
        "graph.pr_spec_recorded" if result.recorded else "graph.pr_spec_refused",
        work_item=work_item_ref,
        pull_request=request.pr_ref,
        findings=len(result.findings),
        required=bool(result.record.required) if result.record else None,
    )
    return {"workItem": work_item, "pullRequest": request.pr_ref, **result.as_dict()}


def repos(
    repo: str,
    work_item: str,
    repositories: Optional[list] = None,
    ref: str = "",
    clear: bool = False,
    pr: Optional[int] = None,
    pr_repo: str = "",
    spec_dir: str = "",
) -> Dict[str, Any]:
    """Declare (or read) the repositories a work item raises pull requests in.

    The AGENT's channel, unlike ``skip`` and ``force`` (issue-365,
    decision-127): which repositories a change spans follows from the design and
    the task DAG, so it is stated once those exist rather than guessed at the
    work item's first gate. Passing nothing reads the current declaration back.
    """
    work_item = work_item_id(work_item)
    runtime = _runtime(repo, pr, pr_repo, work_item, spec_dir=spec_dir)
    if repositories is None and not clear:
        from ..graph.state import WorkItemState

        declared = list(
            WorkItemState.load(
                runtime.state_dir(runtime.work_item(work_item, ref)), work_item
            ).repos
        )
        return {"workItem": work_item, "declared": declared, "rejected": []}
    result = graph_runtime.declare_repos(
        runtime,
        work_item,
        [str(r) for r in (repositories or [])],
        ref=ref,
        clear=clear,
    )
    return {
        "workItem": result.work_item,
        "declared": list(result.declared),
        "rejected": list(result.rejected),
        "previous": list(result.previous),
    }


def show(
    repo: str, pr: Optional[int] = None, pr_repo: str = "", spec_dir: str = ""
) -> Dict[str, Any]:
    """The process graph this repo runs on: its nodes and edges, as data.

    A read of *which* graph is in force — the shipped one, with the operator's
    own hooks attached — so it belongs on the same surface as the reports derived
    from it rather than being re-resolved by each client. With ``pr`` set it is
    the inner ``pdlc-pr-loop`` instead.
    """
    runtime = _runtime(repo, pr, pr_repo, spec_dir=spec_dir)
    graph = runtime.graph
    return {
        "version": graph.version,
        "name": graph.name,
        "start": graph.start,
        # Where this repo keeps its specs — the directory `check --all` walks,
        # so a client never has to build a runtime just to learn the layout.
        "specRoot": runtime.spec_root,
        "nodes": [n.as_mapping() for n in graph.ordered()],
        "edges": [{"from": e.source, "to": e.target, "on": e.on} for e in graph.edges],
    }
