"""``the-loop checkpoint save|resume|show`` — move a work item between machines.

``save`` pauses a work item's sessions on this instance, commits unfinished work
as a marked checkpoint commit, pushes every branch and sets the ownership
comment on the ticket to ``saved``. ``resume`` reads that comment, rebuilds the
checkouts, starts or un-pauses every session and tells each one that it was
resumed. ``show`` prints who owns the item and what ``resume`` would do here,
and changes nothing.

This module is a renderer: the three verbs are
:func:`the_loop.core.checkpoint.save_items`,
:func:`~the_loop.core.checkpoint.resume_items` and
:func:`~the_loop.core.checkpoint.show_item`, the entries every surface calls.
What is here is the argument rules (one ref or ``--all``, never both and never
neither), one block per item, and the exit code: zero only when every step for
every selected item succeeded.

**Routing** is :func:`~the_loop.client.routing.running_routed`: through
the control-plane service when one is running, and in-process otherwise. Both
paths return the same document and this module prints from the document, so
the text and the exit code are the same on both.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Callable, Dict

from .base import Command, register
from .. import cli_config, durations, eventlog, strings
from ..client import ApiError
from ..client.routing import running_routed, service_error
from ..core import checkpoint as core_checkpoint
from ..sessions import WorkItemRef

#: The exit code of a usage error, as every other command returns it.
USAGE = 2


def _cli_config() -> dict:
    return cli_config.load_cli_config(cli_config.default_cli_config_path())


def _usage(message: str) -> int:
    print(message, file=sys.stderr)
    return USAGE


def _routed(
    remote: Callable[[Any], Any], local: Callable[[], Any], config: dict
) -> Dict[str, Any]:
    """The verb's document, from the service or from this process.

    The service answers 409 with the whole per-item document when an item
    failed; that document is the result here too, not an error to print.
    """
    try:
        return running_routed(remote, local, config)
    except ApiError as exc:
        if exc.status == 409 and isinstance(exc.body, dict) and "items" in exc.body:
            return exc.body
        raise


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
        # The arguments are judged in full before anything is read or changed:
        # a ref with --all, neither, a ref that does not parse, and a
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
                wait = core_checkpoint.checked_wait(durations.parse_duration(args.wait))
            except ValueError as exc:
                return _usage(strings.t("cli.checkpoint.error", error=exc))
        eventlog.configure_from_file("cli")
        config = _cli_config()
        everything = bool(args.all_items)
        try:
            if verb == "save":
                document = _routed(
                    lambda service: service.post(
                        "/checkpoint/save",
                        {"workItem": ref, "all": everything, "waitSeconds": wait},
                        timeout=wait + core_checkpoint.SERVICE_SECONDS,
                    ),
                    lambda: core_checkpoint.save_items(
                        ref, all_items=everything, wait_seconds=wait, config=config
                    ),
                    config,
                )
                return self._print(document, core_checkpoint.render_save)
            take_over = bool(args.take_over)
            document = _routed(
                lambda service: service.post(
                    "/checkpoint/resume",
                    {"workItem": ref, "all": everything, "takeOver": take_over},
                    timeout=core_checkpoint.SERVICE_SECONDS,
                ),
                lambda: core_checkpoint.resume_items(
                    ref, all_items=everything, take_over=take_over, config=config
                ),
                config,
            )
            return self._print(document, core_checkpoint.render_resume)
        except ValueError as exc:
            # An argument the verb itself refused, run in this process; the
            # service answers the same refusal with a 400.
            return _usage(strings.t("cli.checkpoint.error", error=exc))
        except Exception as exc:  # noqa: BLE001 — only a service failure is rendered
            return _service_failure(exc)

    @staticmethod
    def _print(document: Dict[str, Any], render: Callable[[Any], str]) -> int:
        """One block per item, then the count under ``--all``. One item's
        failure does not stop the rest; zero only when every item
        succeeded."""
        items = document["items"]
        if not items:
            print(strings.t("cli.checkpoint.nothing-selected"))
            return 0
        failed = 0
        for index, item in enumerate(items):
            if index:
                print()
            if item["outcome"] == core_checkpoint.OUTCOME_ERROR:
                # The verb raised for this item: its block is the error.
                print(
                    strings.t(
                        "cli.checkpoint.item-error",
                        ref=item["workItem"],
                        error=item["detail"],
                    )
                )
            else:
                print(render(item))
            if not item["ok"]:
                failed += 1
        if len(items) > 1:
            print()
            print(
                strings.t(
                    "cli.checkpoint.summary",
                    succeeded=len(items) - failed,
                    total=len(items),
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
        config = _cli_config()
        try:
            document = _routed(
                lambda service: service.get("/checkpoint", {"workItem": ref}),
                lambda: core_checkpoint.show_item(ref, config=config),
                config,
            )
        except ValueError as exc:
            # A ref the verb refused, run in this process (a host this
            # instance is not configured for); the service answers 400.
            return _usage(strings.t("cli.checkpoint.error", error=exc))
        except Exception as exc:  # noqa: BLE001 — only a service failure is rendered
            return _service_failure(exc)
        if args.as_json:
            print(json.dumps(document, indent=2))
        else:
            print(core_checkpoint.render_show(document))
        # A lease that cannot be read is a step that did not succeed.
        return 1 if document["lease"]["status"] == core_checkpoint.UNREADABLE else 0


def _service_failure(exc: Exception) -> int:
    """The exit code for a failure of the service itself, printed on stderr.
    Anything else is not this module's to render and is raised again."""
    rendered = service_error(exc)
    if rendered is None:
        raise exc
    message, code = rendered
    print(message, file=sys.stderr)
    return code
