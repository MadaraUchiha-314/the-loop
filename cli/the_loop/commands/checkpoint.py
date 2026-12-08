"""``the-loop checkpoint save|resume|show`` — move a work item between machines.

``save`` pauses a work item's sessions on this instance, commits unfinished work
as a marked checkpoint commit, pushes every branch and sets the ownership
comment on the ticket to ``saved``. ``resume`` reads that comment, rebuilds the
checkouts, starts or un-pauses every session and tells each one that it was
resumed. ``show`` prints who owns the item and what ``resume`` would do here,
and changes nothing.

This module is a renderer: the three verbs are
:func:`the_loop.core.checkpoint.save`, :func:`~the_loop.core.checkpoint.resume`
and :func:`~the_loop.core.checkpoint.show`. What is here is the argument rules
(one ref or ``--all``, never both and never neither), the selection under
``--all``, one block per item, and the exit code: zero only when every step for
every selected item succeeded.

Spec: docs/specs/issue-566/design.md § CLI.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Callable, List

from .base import Command, register
from .. import cli_config, durations, eventlog, strings
from ..core import checkpoint as core_checkpoint
from ..sessions import WorkItemRef

#: The exit code of a usage error, as every other command returns it.
USAGE = 2


def _cli_config() -> dict:
    return cli_config.load_cli_config(cli_config.default_cli_config_path())


def _usage(message: str) -> int:
    print(message, file=sys.stderr)
    return USAGE


@register
class CheckpointCommand(Command):
    name = "checkpoint"
    help = strings.t("cli.checkpoint.help")

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="_command", metavar="<verb>")

        save = sub.add_parser("save", help=strings.t("cli.checkpoint.save.help"))
        save.add_argument(
            "work_item", nargs="?", help=strings.t("cli.checkpoint.work-item.help")
        )
        save.add_argument(
            "--all",
            dest="all_items",
            action="store_true",
            help=strings.t("cli.checkpoint.save.all.help"),
        )
        save.add_argument(
            "--wait",
            metavar="DURATION",
            default="",
            help=strings.t("cli.checkpoint.save.wait.help"),
        )

        resume = sub.add_parser("resume", help=strings.t("cli.checkpoint.resume.help"))
        resume.add_argument(
            "work_item", nargs="?", help=strings.t("cli.checkpoint.work-item.help")
        )
        resume.add_argument(
            "--all",
            dest="all_items",
            action="store_true",
            help=strings.t("cli.checkpoint.resume.all.help"),
        )
        resume.add_argument(
            "--take-over",
            dest="take_over",
            action="store_true",
            help=strings.t("cli.checkpoint.resume.take-over.help"),
        )

        show = sub.add_parser("show", help=strings.t("cli.checkpoint.show.help"))
        show.add_argument(
            "work_item", nargs="?", help=strings.t("cli.checkpoint.work-item.help")
        )
        show.add_argument(
            "--json",
            dest="as_json",
            action="store_true",
            help=strings.t("cli.checkpoint.show.json.help"),
        )

    def run(self, args: argparse.Namespace) -> int:
        verb = getattr(args, "_command", None)
        if not verb:
            return _usage(strings.t("cli.checkpoint.no-verb"))
        if verb == "show":
            return self._show(args)
        # The arguments are judged in full before anything is read or changed
        # (R1.5): a ref with --all, neither, a ref that does not parse, and a
        # wait that is not a duration are all usage errors.
        named = getattr(args, "work_item", None)
        if bool(named) == bool(args.all_items):
            return _usage(
                strings.t("cli.checkpoint.both")
                if named
                else strings.t("cli.checkpoint.neither", verb=verb)
            )
        ref = ""
        if named:
            try:
                ref = WorkItemRef.parse(named).ref
            except ValueError as exc:
                return _usage(strings.t("cli.checkpoint.error", error=exc))
        wait = core_checkpoint.DEFAULT_WAIT_SECONDS
        if verb == "save" and args.wait:
            try:
                wait = float(durations.parse_duration(args.wait))
            except ValueError as exc:
                return _usage(strings.t("cli.checkpoint.error", error=exc))
        eventlog.configure_from_file("cli")
        config = _cli_config()
        if verb == "save":
            return self._each(
                [ref] if ref else core_checkpoint.select_for_save(config=config),
                lambda one: core_checkpoint.save(one, config=config, wait_seconds=wait),
                core_checkpoint.render_save,
            )
        return self._each(
            [ref] if ref else core_checkpoint.select_for_resume(config=config),
            lambda one: core_checkpoint.resume(
                one, config=config, take_over=bool(args.take_over)
            ),
            core_checkpoint.render_resume,
        )

    @staticmethod
    def _each(
        refs: List[str],
        act: Callable[[str], Any],
        render: Callable[[Any], str],
    ) -> int:
        """Apply ``act`` to every ref, one block per item. One item's failure
        does not stop the rest (R1.6); zero only when every item succeeded
        (R1.7)."""
        if not refs:
            print(strings.t("cli.checkpoint.nothing-selected"))
            return 0
        failed = 0
        for index, one in enumerate(refs):
            if index:
                print()
            try:
                report = act(one)
            except Exception as exc:  # noqa: BLE001 — this item failed; go on
                # In the item's own block, where its result line belongs.
                failed += 1
                print(strings.t("cli.checkpoint.item-error", ref=one, error=exc))
                continue
            print(render(report))
            if not report.ok:
                failed += 1
        if len(refs) > 1:
            print()
            print(
                strings.t(
                    "cli.checkpoint.summary",
                    succeeded=len(refs) - failed,
                    total=len(refs),
                )
            )
        return 1 if failed else 0

    @staticmethod
    def _show(args: argparse.Namespace) -> int:
        if not args.work_item:
            return _usage(strings.t("cli.checkpoint.show.no-ref"))
        try:
            ref = WorkItemRef.parse(args.work_item).ref
        except ValueError as exc:
            return _usage(strings.t("cli.checkpoint.error", error=exc))
        report = core_checkpoint.show(ref, config=_cli_config())
        if args.as_json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(core_checkpoint.render_show(report))
        # A lease that cannot be read is a step that did not succeed (R1.7).
        return 1 if report.lease.unreadable else 0
