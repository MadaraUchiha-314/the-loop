"""``the-loop walkthrough build|status`` — the code walkthrough (issue-568).

``build`` extracts the model of one pull request, checks the agent's notes
against it and renders the work item's page. ``status`` says whether each
pull request's page is current and writes nothing. Both read the checkout
they are run in and need no credential and no network.

Exit codes of ``build``: 0 the page is built and every explanation is current;
1 the page is built and explanations are missing or stale; 2 the build was
refused and nothing was written.

Spec: docs/specs/issue-568/  ·  Decision: 161
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from .base import Command, register
from .. import strings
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
