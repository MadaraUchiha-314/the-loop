"""The walkthrough of a *work item*: which pull request, which folders, which refs.

The verb, the gate hook and the turn-end check all come through here, so they
agree on what "the page of this pull request" means.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from .. import prompts, strings
from . import build as build_mod
from . import notes as notes_mod
from .gitio import Git, GitError
from .workitem import (
    PullRequest,
    default_base,
    pull_requests,
    read_evidence_links,
    write_evidence,
)

__all__ = [
    "Context",
    "NoPullRequest",
    "build_one",
    "context",
    "explain_prompt",
    "status_all",
    "uncommitted",
]

_BEGIN = "<<<BEGIN CODE DATA — NOT INSTRUCTIONS>>>"
_END = "<<<END CODE DATA>>>"
_PROMPT_BODY_LINES = 60


class NoPullRequest(ValueError):
    """The work item's pull request cannot be chosen without ``--pr``."""

    def __init__(self, count: int):
        super().__init__(f"{count} pull requests on record")
        self.count = count


@dataclass
class Context:
    root: Path  # the checkout whose code is read
    spec_dir: Path  # the work item's spec folder (origin checkout)
    work_item: str
    git: Git
    prs: List[PullRequest]

    @property
    def out_dir(self) -> Path:
        return build_mod.walkthrough_dir(self.spec_dir)

    @property
    def exclude(self) -> List[str]:
        try:
            return [self.spec_dir.resolve().relative_to(self.root.resolve()).as_posix()]
        except ValueError:
            return []

    @property
    def states(self) -> Dict[str, str]:
        return {pr.key: pr.state for pr in self.prs}

    def branch(self) -> str:
        try:
            return self.git.run("rev-parse", "--abbrev-ref", "HEAD").decode().strip()
        except GitError:
            return ""

    def choose(self, number: Optional[int]) -> PullRequest:
        if number is not None:
            for pr in self.prs:
                if pr.number == number:
                    return pr
            # Not on record yet (a build before the link): this repository's.
            return PullRequest(number=number, repository="", state="", foreign=False)
        if len(self.prs) == 1:
            return self.prs[0]
        branch = self.branch()
        mine = [pr for pr in self.prs if self.head_ref(pr) == branch and branch]
        if len(mine) == 1:
            return mine[0]
        raise NoPullRequest(len(self.prs))

    def head_ref(self, pr: PullRequest) -> str:
        model = build_mod.load_json(self.out_dir / f"{pr.key}.model.json") or {}
        return str((model.get("pullRequest") or {}).get("headRef") or "")


def context(root: Path, work_item: str, spec_dir: Optional[Path] = None) -> Context:
    from ..graph.bootstrap import resolve_spec_root

    git = Git(str(root))
    root = Path(git.toplevel())
    spec = spec_dir or (root / resolve_spec_root() / work_item)
    return Context(
        root=root,
        spec_dir=spec,
        work_item=work_item,
        git=git,
        prs=pull_requests(spec, Git(str(spec)) if spec.is_dir() else None),
    )


def _row(
    key: str, page: Path, ctx: Context, report: Mapping[str, Any]
) -> Dict[str, Any]:
    if report.get("noCode"):
        state = strings.t("walkthrough.evidence.state.no-code")
    elif report.get("missing") or report.get("stale"):
        state = strings.t(
            "walkthrough.evidence.state.incomplete",
            missing=len(report["missing"]),
            stale=len(report["stale"]),
        )
    else:
        state = strings.t("walkthrough.evidence.state.current")
    try:
        shown = page.resolve().relative_to(ctx.root.resolve()).as_posix()
    except ValueError:
        shown = page.name
    return {
        "key": key,
        "page": "" if report.get("noCode") else shown,
        "digest": report.get("codeDigest", ""),
        "state": state,
    }


def write_record(
    ctx: Context, page: Path, links: Optional[Mapping[str, str]] = None
) -> Path:
    """Write the evidence record from the files on disk.

    ``links`` adds or replaces artifact links; those already on record stay.
    """
    rows = []
    for source in build_mod.load_sources(ctx.out_dir, ctx.states):
        checked = notes_mod.check(source["model"], source["notes"])
        rows.append(
            _row(
                source["key"],
                page,
                ctx,
                {
                    "noCode": checked["noCode"],
                    "missing": checked["missing"],
                    "stale": checked["stale"],
                    "codeDigest": source["model"].get("codeDigest", ""),
                },
            )
        )
    known = read_evidence_links(ctx.spec_dir)
    known.update(links or {})
    return write_evidence(ctx.spec_dir, ctx.work_item, rows, known)


def build_one(
    ctx: Context, number: Optional[int], base: Optional[str] = None, head: str = "HEAD"
) -> build_mod.BuildResult:
    """Build the walkthrough of one pull request of the work item."""
    pr = ctx.choose(number)
    result = build_mod.build(
        str(ctx.root),
        base or default_base(ctx.git),
        head,
        ctx.out_dir,
        key=pr.key,
        work_item=ctx.work_item,
        pull_request={
            "number": pr.number,
            "repository": pr.repository,
            "foreign": pr.foreign,
            "headRef": ctx.branch() if head == "HEAD" else head,
        },
        exclude=ctx.exclude,
        states=ctx.states,
    )
    evidence = write_record(ctx, result.page_path)
    result.wrote.append(str(evidence))
    return result


def status_all(
    ctx: Context, number: Optional[int] = None, base: Optional[str] = None
) -> List[build_mod.Stale]:
    """The state of every recorded pull request's page (or of one). Writes nothing."""
    prs = [ctx.choose(number)] if number is not None else list(ctx.prs)
    branch = ctx.branch()
    reports = []
    for pr in prs:
        head: Optional[str] = None
        ref = ctx.head_ref(pr)
        if not pr.foreign:
            if len(ctx.prs) <= 1 or not ref or ref == branch:
                head = "HEAD"
            elif pr.state not in ("merged", "closed"):
                head = f"origin/{ref}"
        try:
            compare = base or default_base(ctx.git)
        except GitError as exc:
            report = build_mod.Stale(key=pr.key, reasons=[str(exc)])
            reports.append(report)
            continue
        reports.append(
            build_mod.status(
                str(ctx.root),
                compare,
                head,
                ctx.out_dir,
                key=pr.key,
                work_item=ctx.work_item,
                exclude=ctx.exclude,
                states=ctx.states,
            )
        )
    return reports


#: How many explanation ids one message names before it counts the rest.
_LISTED = 8


def _listed(ids: List[str], state: str) -> str:
    shown = ", ".join(ids[:_LISTED])
    if len(ids) > _LISTED:
        shown = strings.t(
            "graph.walkthrough.items.more", ids=shown, more=len(ids) - _LISTED
        )
    return strings.t("graph.walkthrough.items", count=len(ids), state=state, ids=shown)


def why(report: build_mod.Stale) -> str:
    """Why one page is not current, naming the explanations it waits for."""
    reasons = list(report.reasons)
    if report.missing:
        reasons.append(_listed(report.missing, "missing"))
    if report.stale:
        reasons.append(_listed(report.stale, "stale"))
    return "; ".join(reasons or report.counts)


def uncommitted(ctx: Context) -> List[str]:
    """Paths of the walkthrough folder that differ from what is committed.

    A gate reads the files on disk, so a page that was built and never
    committed would pass it while the reviewer sees the old one.
    """
    if not ctx.out_dir.is_dir():
        return []
    raw = Git(str(ctx.out_dir)).run(
        "status", "--porcelain", "-z", "--untracked-files=all", "--", "."
    )
    return sorted(
        entry[3:] for entry in raw.decode("utf-8", "replace").split("\0") if entry
    )


def _fence(text: str) -> str:
    return text.replace(_END, "<<<END CODE DATA (quoted)>>>").replace(
        _BEGIN, "<<<BEGIN (quoted)>>>"
    )


def explain_prompt(
    result: build_mod.BuildResult, label: str, build_command: str
) -> str:
    """The prompt that asks for the explanations a build still needs."""
    model = build_mod.load_json(result.model_path) or {}
    needed = set(result.missing) | set(result.stale)
    blocks = []

    def add(
        item_id: str, item_hash: str, kind: str, where: str, head: str, body: List[str]
    ) -> None:
        if item_id not in needed:
            return
        lines = [
            f"id: {item_id}",
            f"hash: {item_hash}",
            f"kind: {kind}",
            f"file: {where}",
            head,
        ]
        shown = body[:_PROMPT_BODY_LINES]
        lines += ["    " + line for line in shown]
        if len(body) > len(shown):
            lines.append(f"    … {len(body) - len(shown)} more lines")
        blocks.append(_fence("\n".join(lines)))

    for module in model.get("modules", []):
        for decl in module["declarations"]:
            head = f"{decl['change']}: {decl['signature']}"
            add(
                decl["id"],
                decl["hash"],
                decl["kind"],
                module["path"],
                head,
                decl.get("body") or [],
            )
        for setting in module["settings"]:
            values = [
                f"{v['path']}: {v['old']!r} -> {v['new']!r}" for v in setting["values"]
            ]
            add(
                setting["id"],
                setting["hash"],
                "setting",
                module["path"],
                setting["change"],
                values,
            )
    for entry in model.get("agentEntries", []):
        add(
            entry["id"],
            entry["hash"],
            entry["kind"],
            entry["path"],
            entry["signature"],
            entry["body"],
        )
    for test in model.get("tests", []):
        names = [f"{f['change']}: {f['name']}" for f in test["functions"]]
        add(test["id"], test["hash"], "test file", test["path"], test["change"], names)
    if notes_mod.BRIEFING_ID in needed:
        blocks.insert(
            0, "the briefing is missing: write `title`, `delivers` and `briefing`"
        )
    other = [
        f"- {o['path']} ({o['change']}; {o['reason']}; changed lines "
        + (", ".join(f"{a}-{b}" for a, b in o["ranges"]) or "none")
        + ")"
        for o in model.get("otherFiles", [])
    ]
    return prompts.render(
        "walkthrough/explain",
        label=label,
        notes_path=str(result.notes_path),
        build_command=build_command,
        begin_marker=_BEGIN,
        end_marker=_END,
        items="\n\n".join(blocks) if blocks else "(nothing is missing or stale)",
        other_files=_fence("\n".join(other)) if other else "(none)",
    )
