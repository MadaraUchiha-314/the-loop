"""``walkthrough-current``: was the committed code walkthrough built from the
pull request's current code? (issue-568)

The first gate in the-loop that compares an artifact with the pull request's
*code* rather than with the spec chain. It recomputes the digest of the changed
code files and compares it with the digest the page's model was built from; it
never parses the repository, so it costs one ``git diff`` and one render.

Three placements, one hook:

* the ``code-walkthrough`` node's exit — the page exists and is complete;
* the ``reviewer-briefing`` node's exit — it is still current when the briefing
  that links it is posted;
* the human approval gate after it — an approval is not taken over a page that
  describes older code.

On the two later nodes the hook skips when ``code-walkthrough`` was never
entered: its author unticked the phase, or the work item was frozen before the
phase existed. On the node itself it always checks.

Every unreadable input is a reason to block: an unreadable head, a model with
no digest, a missing page, a page that is not committed.
"""

from __future__ import annotations

from typing import List, Optional

from ... import strings
from ...walkthrough import verbs
from ...walkthrough.gitio import GitError
from ..contract import HookContext, HookResult, Message
from ..registry import hook

__all__ = ["walkthrough_current"]

NAME = "walkthrough-current"
NODE = "code-walkthrough"
_LISTED = 8


def _number(ctx: HookContext) -> Optional[int]:
    """The pull request an inner loop gates, ``None`` in the work-item loop.

    Raises ``ValueError`` for a ref that names no pull request.
    """
    ref = str(ctx.config.get("prRef") or "")
    if not ref:
        return None
    from ...sessions import WorkItemRef

    number = WorkItemRef.parse(ref).number
    if not number:
        raise ValueError(ref)
    return number


def _listed(ids: List[str], state: str) -> str:
    shown = ", ".join(ids[:_LISTED])
    if len(ids) > _LISTED:
        shown = strings.t(
            "graph.walkthrough.items.more", ids=shown, more=len(ids) - _LISTED
        )
    return strings.t("graph.walkthrough.items", count=len(ids), state=state, ids=shown)


@hook(NAME)
def walkthrough_current(ctx: HookContext) -> HookResult:
    """PASS when every pull request in scope has a current, committed page;
    BLOCK naming each one that has not, with the command that rebuilds it."""
    if ctx.node_id != NODE and NODE not in ctx.visited:
        return HookResult.skipped(NAME, strings.t("graph.walkthrough.not-run"))
    declared = next(
        (
            str(r.data["outcome"])
            for r in reversed(ctx.results)
            if r.data.get("outcome")
        ),
        "",
    )
    if declared == "changes-requested":
        # The reviewer asked for changes: the code is about to change, and the
        # request must reach implementation whatever the page says.
        return HookResult.skipped(NAME, strings.t("graph.walkthrough.changes"))
    item = ctx.work_item.id
    try:
        number = _number(ctx)
    except ValueError:
        text = strings.t(
            "graph.walkthrough.bad-ref", ref=str(ctx.config.get("prRef") or "")
        )
        return HookResult.blocked(NAME, [Message(text=text)])
    try:
        scope = verbs.context(ctx.repo, item, ctx.work_item.spec_dir)
        if number is None and not scope.prs:
            text = strings.t("graph.walkthrough.no-pull-request", work_item=item)
            return HookResult.blocked(NAME, [Message(text=text)])
        reports = verbs.status_all(scope, number)
        loose = verbs.uncommitted(scope)
    except (GitError, OSError, ValueError) as exc:
        text = strings.t("graph.walkthrough.unreadable", error=str(exc))
        return HookResult.blocked(NAME, [Message(text=text)])

    problems: List[str] = []
    for report in reports:
        if report.current:
            continue
        reasons = list(report.reasons)
        if report.missing:
            reasons.append(_listed(report.missing, "missing"))
        if report.stale:
            reasons.append(_listed(report.stale, "stale"))
        problems.append(
            strings.t(
                "graph.walkthrough.stale",
                key=report.key,
                reasons="; ".join(reasons),
                work_item=item,
                number=report.key.rsplit("-", 1)[-1],
            )
        )
    if loose and not problems:
        problems.append(
            strings.t("graph.walkthrough.uncommitted", paths=", ".join(loose[:4]))
        )
    if problems:
        page = str(scope.out_dir / "walkthrough.html")
        return HookResult.blocked(
            NAME, [Message(text=p, path=page) for p in problems], walkthrough="stale"
        )
    return HookResult.ok(NAME, walkthrough="current", checked=len(reports))
