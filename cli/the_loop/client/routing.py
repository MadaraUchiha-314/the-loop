"""Whether this CLI invocation routes through the service (issue-161, R2.2).

The service is the default and **only** execution mode for core capabilities
(owner decision, PR #162). This module owns the single exception:
``THE_LOOP_SERVICE_LOCAL=1`` makes a command execute the core facade
in-process instead.

That marker used to exist for loop prevention, because core's control verbs
shelled back into the-loop's own CLI; that adapter is gone (core owns the
logic now), so what remains is a **test seam** — the suite exercises command
behaviour in-process rather than standing a live service up per test, and the
code under test is the same core the service calls. It is deliberately not a
documented operator switch: production installs route through the service.

:func:`routed` is the one-liner every routed command uses, so the decision, the
connection and the error mapping live here rather than being re-typed per
command.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable, Optional, Tuple

from .. import strings

#: Env var marking an invocation that must execute core in-process (tests).
SERVICE_LOCAL_ENV = "THE_LOOP_SERVICE_LOCAL"

#: The identifiers the-loop's daemon hands every session it spawns (issue-322,
#: issue-370, issue-393) — and, since issue-482, the only ones. Any of them set
#: means this CLI runs inside such a session.
SPAWNED_SESSION_ENVS = (
    "THE_LOOP_INSTANCE",
    "THE_LOOP_WORK_ITEM",
    "THE_LOOP_CLI_CONFIG",
)


def daemon_spawned() -> str:
    """The identifier that marks this CLI as running where the daemon hosts sessions.

    Empty when none is set (issue-482, R3.3). A session the daemon spawned holds no
    credential — the service holds them — so a harness verb there never runs
    in-process: it would only fail later on a token that is not there, or worse,
    find one the session should never have had.
    """
    return next((name for name in SPAWNED_SESSION_ENVS if os.environ.get(name)), "")


def via_service() -> bool:
    return os.environ.get(SERVICE_LOCAL_ENV) != "1"


def routed(
    remote: Callable[[Any], Any],
    local: Callable[[], Any],
    config: Optional[dict] = None,
) -> Any:
    """``remote(connection)`` through the service, else ``local()`` in-process.

    Raises :class:`~the_loop.client.ServiceUnavailable` when no service is
    reachable and none could be started — never a silent fallback to ``local``
    (R2.3). Commands render that as an error; :func:`service_error` turns any
    client-side failure into the ``(message, exit code)`` they print.
    """
    if not via_service():
        return local()
    from .. import client

    return remote(client.connect(config))


#: What a harness verb says when it runs in-process (issue-447, R2.2): the
#: fallback is never silent.
IN_PROCESS_NOTE = strings.t("client.routing.in-process-note")


# What a harness verb in a daemon-spawned session says when no service answers
# (issue-482, R3.2) is ``client.routing.no-service-in-session``: it does not run
# in-process, the session holds no credential. When the service that answers
# predates the verb it is ``client.routing.stale-service-in-session``.

#: What a harness verb says when the running service predates it.
STALE_SERVICE_NOTE = strings.t("client.routing.stale-service-note")


def harness_routed(
    remote: Callable[[Any], Any],
    local: Callable[[], Any],
    config: Optional[dict] = None,
) -> Any:
    """``remote`` through a **running** service, else ``local()`` — and say so.

    The harness's GitHub verbs (issue-447, decision-140 D2) differ from every
    other core verb in one way: their only state is on GitHub, and all a
    service adds is the daemon's token. So they prefer the service when one
    answers ``/health`` — the session then never holds a token — and otherwise
    run in-process on the session's own, as ``ask`` does, rather than failing.
    They never auto-start a service: in a cloud checkout that would only move the
    session's token into a second process. The fallback prints
    :data:`IN_PROCESS_NOTE` on stderr every time (A5).

    **A session the daemon spawned never falls back** (issue-482, R3.2): it holds no
    credential by design, so with no service — or one too old to serve the verb — it
    raises :class:`~the_loop.client.ServiceUnavailable` with a message that names the
    service and how to start it. The in-process fallback stays for everything else
    (a cloud checkout with no daemon, a person at a terminal) until its own opt-in is
    decided.
    """
    if not via_service():
        return local()
    from .. import client
    from ..api.config import base_url

    resolved = client.resolved_config(config)
    hosted = daemon_spawned()
    if client.healthy(resolved):
        try:
            return remote(client.Client(resolved))
        except client.ApiError as exc:
            # A service older than the verb answers `/health` but not the route
            # (FastAPI's bare 404/405). Run it here rather than fail, and say
            # why — a restart picks the route up.
            if exc.status not in (404, 405) or exc.detail not in (
                "Not Found",
                "Method Not Allowed",
            ):
                raise
            if hosted:
                raise client.ServiceUnavailable(
                    strings.t(
                        "client.routing.stale-service-in-session",
                        url=base_url(resolved),
                        marker=hosted,
                    )
                ) from None
            print(STALE_SERVICE_NOTE, file=sys.stderr)
            return local()
    if hosted:
        raise client.ServiceUnavailable(
            strings.t(
                "client.routing.no-service-in-session",
                url=base_url(resolved),
                marker=hosted,
            )
        )
    print(IN_PROCESS_NOTE, file=sys.stderr)
    return local()


def running_routed(
    remote: Callable[[Any], Any],
    local: Callable[[], Any],
    config: Optional[dict] = None,
) -> Any:
    """``remote`` through a **running** service, else ``local()`` — and say nothing.

    The ``checkpoint`` verbs (issue-566, R10.7). They act on this machine's own
    sessions and checkouts with this machine's own credentials, so the service
    adds no credential here; what it adds is one process doing the work while
    the daemon it hosts is up. They must also work on a machine where nothing
    runs, which is where a saved item is often resumed, so they never start a
    service and never fail for the lack of one. Both paths call the same core
    entry and print the same text, so there is no note to print.

    A service that answers ``/health`` but predates the verb is treated as no
    service, as :func:`harness_routed` treats it.
    """
    if not via_service():
        return local()
    from .. import client

    resolved = client.resolved_config(config)
    if not client.healthy(resolved):
        return local()
    try:
        return remote(client.Client(resolved))
    except client.ApiError as exc:
        if exc.status in (404, 405) and exc.detail in (
            "Not Found",
            "Method Not Allowed",
        ):
            return local()
        raise


def service_error(exc: Exception) -> Optional[Tuple[str, int]]:
    """``(message, exit code)`` for a client-side failure, or ``None``.

    Mirrors the API's own mapping back onto the CLI's conventions: a 400 is the
    caller's mistake (exit 2, same as an argparse rejection), a 404 is "not
    found" (exit 1, same as the local path's "no session recorded"), and an
    unreachable service is a lifecycle problem (exit 2).
    """
    from ..client import ApiError, ServiceUnavailable

    if isinstance(exc, ServiceUnavailable):
        return strings.t("client.routing.error", error=exc), 2
    if isinstance(exc, ApiError):
        detail = exc.detail or exc
        return strings.t("client.routing.error", error=detail), (
            2 if exc.status == 400 else 1
        )
    return None
