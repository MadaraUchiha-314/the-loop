"""``the-loop walkthrough build|status|link`` — the code walkthrough (issue-568).

``build`` extracts the model of one pull request, checks the agent's notes
against it and renders the work item's page. ``status`` says whether each
pull request's page is current and writes nothing. Both read the checkout
they are run in and need no credential and no network.

``link`` records where the page was published and puts the walkthrough block
at the top of the pull request description. It is the one action here that
reaches GitHub, through the service like every other GitHub verb.

Exit codes of ``build``: 0 the page is built and every explanation is current;
1 the page is built and explanations are missing or stale; 2 the build was
refused and nothing was written.

Spec: docs/specs/issue-568/  ·  Decision: 161
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Optional

from .base import Command, register
from .sessions_cmd import _cli_config, _render
from .. import strings
from ..client.routing import harness_routed, service_error
from ..core import github_ops
from ..walkthrough import prblock
from ..walkthrough import build as build_mod
from ..walkthrough import notes as notes_mod
from ..walkthrough import render, verbs
from ..walkthrough.gitio import Git, GitError

_EXIT_OK = 0
_EXIT_INCOMPLETE = 1
_EXIT_REFUSED = 2
_LISTED = 25


def _refuse(reason: object) -> int:
    print(strings.t("cli.walkthrough.refused", reason=reason), file=sys.stderr)
    return _EXIT_REFUSED


def _split_range(value: str) -> tuple:
    base, sep, head = value.partition("..")
    if not sep or not base or not head or head.startswith("."):
        raise ValueError(f"not a range BASE..HEAD: {value}")
    return base, head


@register
class WalkthroughCommand(Command):
    name = "walkthrough"
    help = strings.t("cli.walkthrough.help")

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="action", required=True)
        helps = {
            "build": strings.t("cli.walkthrough.build.help"),
            "status": strings.t("cli.walkthrough.status.help"),
            "link": strings.t("cli.walkthrough.link.help"),
        }
        for action, text in helps.items():
            p = sub.add_parser(action, help=text)
            p.add_argument(
                "work_item",
                nargs="?",
                default="",
                help=strings.t("cli.walkthrough.work-item.help"),
            )
            p.add_argument("--pr", type=int, help=strings.t("cli.walkthrough.pr.help"))
            p.add_argument("--base", help=strings.t("cli.walkthrough.base.help"))
            p.add_argument(
                "--repo", default=".", help=strings.t("cli.walkthrough.repo.help")
            )
            p.add_argument("--spec-dir", help=argparse.SUPPRESS)
            p.add_argument(
                "--json",
                action="store_true",
                help=strings.t("cli.walkthrough.json.help"),
            )
            if action == "link":
                p.add_argument("--url", help=strings.t("cli.walkthrough.url.help"))
            if action == "build":
                p.add_argument(
                    "--head",
                    default="HEAD",
                    help=strings.t("cli.walkthrough.head.help"),
                )
                p.add_argument("--range", help=strings.t("cli.walkthrough.range.help"))
                p.add_argument("--out", help=strings.t("cli.walkthrough.out.help"))
                p.add_argument(
                    "--prompt",
                    action="store_true",
                    help=strings.t("cli.walkthrough.prompt.help"),
                )

    def run(self, args: argparse.Namespace) -> int:
        try:
            if args.action == "status":
                return self._status(args)
            if args.action == "link":
                return self._link(args)
            return self._build(args)
        except verbs.NoPullRequest as exc:
            print(
                strings.t(
                    "cli.walkthrough.no-pr", work_item=args.work_item, count=exc.count
                ),
                file=sys.stderr,
            )
            return _EXIT_REFUSED
        except (GitError, notes_mod.Refused, render.TemplateRefused, ValueError) as exc:
            return _refuse(exc)

    # ------------------------------------------------------------------ build

    def _build(self, args: argparse.Namespace) -> int:
        base, head = args.base, args.head
        if args.range:
            base, head = _split_range(args.range)
        if args.work_item:
            ctx = self._context(args)
            if ctx is None:
                return _EXIT_REFUSED
            result = verbs.build_one(ctx, args.pr, base, head)
            label = f"PR #{ctx.choose(args.pr).number}"
            command = f"the-loop walkthrough build {args.work_item} --pr {ctx.choose(args.pr).number}"
        else:
            if not args.out:
                print(
                    strings.t("cli.walkthrough.standalone.needs-out"), file=sys.stderr
                )
                return _EXIT_REFUSED
            git = Git(args.repo)
            root = git.toplevel()
            label = (
                f"PR #{args.pr}"
                if args.pr is not None
                else f"{base or 'default branch'}..{head}"
            )
            from ..walkthrough.workitem import default_base

            result = build_mod.build(
                root,
                base or default_base(git),
                head,
                Path(args.out).expanduser(),
                key=build_mod.key_for(args.pr, label),
                pull_request={"number": args.pr, "label": label},
            )
            command = "the same command"
        if args.prompt:
            print(verbs.explain_prompt(result, label, command))
        elif args.json:
            print(json.dumps(result.as_dict(), indent=2, sort_keys=True))
        else:
            self._report(result, label)
        return _EXIT_OK if result.complete else _EXIT_INCOMPLETE

    @staticmethod
    def _report(result: build_mod.BuildResult, label: str) -> None:
        if result.no_code:
            print(strings.t("cli.walkthrough.built.no-code", label=label))
            return
        print(strings.t("cli.walkthrough.built", label=label, page=result.page_path))
        if result.complete:
            print(strings.t("cli.walkthrough.built.complete"))
            return
        print(
            strings.t(
                "cli.walkthrough.built.needs",
                missing=len(result.missing),
                stale=len(result.stale),
                notes=result.notes_path,
            )
        )
        model = build_mod.load_json(result.model_path) or {}
        hashes = dict(notes_mod.required(model))
        needs = [("stale", i) for i in result.stale] + [
            ("missing", i) for i in result.missing
        ]
        for state, item_id in needs[:_LISTED]:
            print(
                strings.t(
                    "cli.walkthrough.built.need-line",
                    state=state,
                    id=item_id,
                    hash=hashes.get(item_id, "-"),
                )
            )
        if len(needs) > _LISTED:
            print(strings.t("cli.walkthrough.built.more", count=len(needs) - _LISTED))

    # ----------------------------------------------------------------- status

    def _status(self, args: argparse.Namespace) -> int:
        ctx = self._context(args)
        if ctx is None:
            return _EXIT_REFUSED
        reports = verbs.status_all(ctx, args.pr, args.base)
        if args.json:
            print(json.dumps([r.as_dict() for r in reports], indent=2, sort_keys=True))
        elif not reports:
            print(strings.t("cli.walkthrough.status.none", work_item=args.work_item))
        for report in [] if args.json else reports:
            label = report.key
            if report.no_code:
                print(strings.t("cli.walkthrough.status.no-code", label=label))
            elif report.current:
                print(strings.t("cli.walkthrough.status.current", label=label))
            else:
                print(
                    strings.t(
                        "cli.walkthrough.status.stale",
                        label=label,
                        reasons="; ".join(report.all_reasons),
                    )
                )
                print(
                    strings.t(
                        "cli.walkthrough.status.rebuild",
                        work_item=args.work_item,
                        pr=label.rsplit("-", 1)[-1],
                    )
                )
        return _EXIT_OK if all(r.current for r in reports) else _EXIT_INCOMPLETE

    @staticmethod
    def _context(args: argparse.Namespace) -> Optional[verbs.Context]:
        spec_dir = Path(args.spec_dir).expanduser() if args.spec_dir else None
        ctx = verbs.context(Path(args.repo), args.work_item, spec_dir)
        if not ctx.spec_dir.is_dir():
            print(
                strings.t(
                    "cli.walkthrough.no-work-item",
                    work_item=args.work_item,
                    path=ctx.spec_dir,
                ),
                file=sys.stderr,
            )
            return None
        return ctx

    # ------------------------------------------------------------------- link

    def _link(self, args: argparse.Namespace) -> int:
        ctx = self._context(args)
        if ctx is None:
            return _EXIT_REFUSED
        pr = ctx.choose(args.pr)
        model = build_mod.load_json(ctx.out_dir / f"{pr.key}.model.json")
        if model is None:
            print(
                strings.t(
                    "cli.walkthrough.link.not-built",
                    label=f"PR #{pr.number}",
                    work_item=args.work_item,
                    number=pr.number,
                ),
                file=sys.stderr,
            )
            return _EXIT_REFUSED
        # Checked before anything is written: a refused link changes nothing.
        url = prblock.clean_url(args.url) if args.url else ""
        page = ctx.out_dir / build_mod.PAGE_NAME
        evidence = verbs.write_record(ctx, page, {pr.key: url} if url else None)
        url = url or verbs.read_evidence_links(ctx.spec_dir).get(pr.key, "")
        notes = build_mod.load_json(ctx.out_dir / f"{pr.key}.notes.json") or {}
        briefing = notes.get("briefing") if isinstance(notes, dict) else None
        briefing = briefing if isinstance(briefing, dict) else {}
        try:
            shown = page.resolve().relative_to(ctx.root.resolve()).as_posix()
        except ValueError:
            shown = page.name
        block = prblock.render(
            number=pr.number,
            page=shown,
            url=url,
            card=str(briefing.get("card") or ""),
            effort=briefing.get("effort")
            if isinstance(briefing.get("effort"), dict)
            else None,
        )
        ref = pr.ref or (
            f"github:{pr.repository}#{pr.number}" if pr.repository else str(pr.number)
        )
        work_item = os.environ.get("THE_LOOP_WORK_ITEM", "").strip()
        print(strings.t("cli.walkthrough.link.recorded", evidence=evidence))
        try:
            result = harness_routed(
                lambda c: c.post(
                    "/pull-requests/walkthrough-block",
                    {"ref": ref, "block": block, "workItem": work_item},
                ),
                lambda: github_ops.set_walkthrough_block(
                    ref, work_item, block, _cli_config()
                ),
            )
        except Exception as exc:  # noqa: BLE001 - mapped, or re-raised below
            mapped = service_error(exc)
            if mapped is None:
                raise
            # The link is on record; only the description was not written. A
            # service older than this CLI has no such route. The block is handed
            # back so the session can post it as a comment.
            print(mapped[0], file=sys.stderr)
            print(strings.t("cli.walkthrough.link.not-written"), file=sys.stderr)
            print(block)
            return mapped[1]
        return _render(result)
