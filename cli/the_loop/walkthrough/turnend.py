"""The walkthrough check a session's turn ends on (issue-568, R6.4, R6.5).

``the-loop sessions stop-check`` is the one thing every supported harness
(Claude Code, Codex, Cursor) calls when a turn is about to end, so the rebuild
of a stale page lives behind it and needs no harness hook of its own. It runs in
the session's checkout, before the service is asked: only the checkout has the
code.

**What it costs.** A work item with no walkthrough folder pays one directory
listing. A current page costs one digest of the changed files. Only a page that
no longer matches the code is rebuilt.

**What it answers.** ``None`` when there is nothing to hold the turn for.
Otherwise a refusal in the stop check's own shape, which the harness wrapper
hands back to the session: what is not current, and the command that lists the
explanations to write. It never raises: a check that cannot run refuses and
says why, and the wrapper's cap on refusals keeps that from holding a session
for ever. The gate on the page is the second net.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import prompts, strings
from . import verbs
from .gitio import GitError

__all__ = ["REASON", "check"]

#: The ``reason`` of a refusal made here, beside the stop check's own reasons.
REASON = "walkthrough-stale"


def _problems(reports: List[Any]) -> List[str]:
    return [f"{r.key}: {verbs.why(r)}" for r in reports if not r.current]


def _refusal(
    ref: str, messages: List[str], command: str, advice: str
) -> Dict[str, Any]:
    lines = [prompts.render("walkthrough/turn-end", inline=True)]
    lines += [
        prompts.render("stopcheck/check", inline=True, message=m) for m in messages
    ]
    lines.append(prompts.render(advice, inline=True, command=command))
    lines.append(prompts.render("stopcheck/ways-out", inline=True, ref=ref))
    return {
        "workItem": ref,
        "verdict": "refuse",
        "reason": REASON,
        "node": "",
        "nodeStatus": "",
        "messages": messages,
        "command": command,
        "text": "\n".join(lines),
    }


def check(root: Path, ref: str) -> Optional[Dict[str, Any]]:
    """Whether the walkthrough holds this turn. ``None``: it does not."""
    from ..core.graphs import work_item_id

    item = work_item_id(ref)
    build = f"the-loop walkthrough build {item}"
    try:
        try:
            ctx = verbs.context(Path(root), item)
        except GitError:
            return None  # not a checkout: no walkthrough to compare with anything
        if not ctx.out_dir.is_dir() or not any(ctx.out_dir.glob("*.model.json")):
            return None
        if all(r.current for r in verbs.status_all(ctx)) and not verbs.uncommitted(ctx):
            return None
        # Something is not current. Rebuild this checkout's pull request, then
        # read the state again: what is left is what the session must do.
        try:
            number = ctx.choose(None).number
        except verbs.NoPullRequest:
            number = None
        if number is not None:
            build = f"{build} --pr {number}"
            verbs.build_one(ctx, number)
        problems = _problems(verbs.status_all(ctx))
        if problems:
            return _refusal(
                ref, problems, f"{build} --prompt", "walkthrough/turn-end-explain"
            )
        loose = verbs.uncommitted(ctx)
        if loose:
            text = strings.t(
                "graph.walkthrough.uncommitted", paths=", ".join(loose[:4])
            )
            return _refusal(ref, [text], build, "walkthrough/turn-end-commit")
        return None
    except Exception as exc:  # noqa: BLE001 - a hook's check never raises
        text = strings.t("graph.walkthrough.unreadable", error=str(exc))
        return _refusal(ref, [text], build, "walkthrough/turn-end-fix")
