"""tmux runner: host daemon-spawned harness sessions in attachable tmux sessions.

The dispatcher starts the harness's *interactive* TUI inside a detached, named
tmux session (``loop-<work-item-slug>``); webhook events are bracketed-pasted
into the TUI; humans attach locally, over SSH, or via the optional ttyd web
terminal. This is the **only** runner — the headless one-shot subprocess
runner was removed (issue-156, decision-056). tmux/ttyd are native host
binaries (a wheel can't carry them), verified by ``check_dependencies`` at
receiver start.

Spec: docs/specs/issue-32/design.md (decision-021); docs/specs/issue-156/.
"""

from __future__ import annotations

import logging
import os
import uuid
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
    Union,
)

from .cli_config import CLI_CONFIG_ENV
from . import envstate, eventlog, sessioncreds
from .envstate import SessionEnvironment
from .harness.base import UnsupportedRunnerError
from .sessions import Session, WorkItemRef, tmux_session_name

if TYPE_CHECKING:  # pragma: no cover — type-only
    from .harness.base import HarnessAdapter
    from .webhook.dispatcher import WebTerminalConfig

__all__ = [
    "HUB_SESSION",
    "SESSION_ABSENT",
    "SESSION_DEAD",
    "SESSION_LIVE",
    "SESSION_UNKNOWN",
    "TmuxResult",
    "TmuxRunner",
    "UnsupportedRunnerError",
    "check_dependencies",
    "web_terminal_argv",
    "start_web_terminal",
    "stop_web_terminal",
]

logger = logging.getLogger("the-loop.runner")

# tmux paste buffers used for event delivery; -d deletes each after its paste.
# Two names rather than one so nothing depends on the ordering of a delete and
# the next load, and so a delivery in flight is readable in `tmux list-buffers`.
_EVENT_BUFFER = "the-loop-evt"
_SUBMIT_BUFFER = "the-loop-submit"
# The submit, as bytes rather than as a key (issue-240). `tmux send-keys … Enter`
# cannot be used: it carries CMD_CLIENT_CFLAG, so tmux resolves its *target
# client* from `-c` — and with no `-c` from the session's current client, never
# from `-t`. When the only client attached is a read-only observer
# (`tmux attach -r`, which `sessions attach --read-only` is), tmux >= 3.7 refuses
# the command with "client is read-only" and the session's sole input path dies.
# `paste-buffer` consults no client at all: it writes straight into the `-t`
# pane. So the submit travels as a second, *unbracketed* paste — unbracketed
# because a bracketed one is by definition literal text the TUI must not act on.
#
# `\r` and not `\n`: `\r` is what a terminal sends for Return, what `send-keys …
# Enter` produced, and what paste-buffer already uses as its own default line
# separator. A `\n` is a line feed, which many TUIs bind to "insert a newline".
# A module constant, never caller data — nothing about the prompt reaches it.
_SUBMIT_BYTES = "\r"
# Clear whatever is on the input line BEFORE pasting an event (issue O7). A
# leftover unsent line at the `❯` prompt — seen in the e2e run, from a source
# outside the-loop's delivery path — would otherwise be prepended to the pasted
# reply and submitted with it, corrupting the message the daemon actually sent.
# `\x01\x15` is Ctrl-A (move to line start) then Ctrl-U (kill to start of line):
# together they clear the whole line whether the leftover cursor sat at its end
# (Ctrl-U alone suffices) or somewhere within it. Sent as an UNBRACKETED paste,
# the same client-free path as the submit — a bracketed paste would deliver the
# control bytes as literal text instead of acting on them. Harmless on an empty
# line. A separate buffer so its delete never races the event load.
_CLEAR_BYTES = "\x01\x15"
_CLEAR_BUFFER = "the-loop-clear"
# Shared hub session the web terminal (ttyd) drops browser clients into; the
# loop-* sessions are one `switch-client`/`choose-tree` away from it.
HUB_SESSION = "the-loop-hub"

#: The pane command that admits a session credential (issue-533, R3). A constant:
#: the file's path arrives as ``$1`` and is never interpolated, and stays there — no
#: shell variable holds it, so a credential the file assigns (even one named ``f``)
#: cannot redirect the ``rm`` (critic CR1-1). The values are
#: in the file, never on an argv. ``set -a`` exports what the file assigns; the file
#: is deleted before ``exec``, so it is gone once the harness runs.
CREDENTIAL_LOADER = (
    'set -a; [ -r "$1" ] && . "$1"; set +a; rm -f -- "$1"; shift; exec "$@"'
)

#: A delivery file older than this is a leftover (a crash between the write and the
#: pane's read) and is swept at the next spawn (issue-533, R3.4). The file normally
#: lives for the milliseconds between ``new-session`` and the pane's ``rm``.
CREDENTIAL_FILE_MAX_AGE_SECONDS = 600
# How often `terminate_harness` re-reads pane liveness while waiting out its
# SIGTERM grace period. Stepped (not wall-clock) so an injected sleeper in tests
# cannot spin.
_TERMINATE_POLL_SECONDS = 0.2
# Shape a tmux target must have before the-loop will signal the processes inside
# it: the `loop-<slug>` names `target_for` mints. The registry is a plain file,
# and terminating reaches OS processes — so a corrupted/hand-edited `tmuxTarget`
# must not be able to aim a SIGTERM at some other tmux session's panes.
#
# `.` and `:` are excluded (issue-154): they are tmux's own target grammar
# (`session:window.pane`), so a name carrying them does not merely fail to
# resolve — tmux re-parses it into a *different kind* of target. `target_for`
# and `Session.__post_init__` both rewrite them, so nothing that came through
# the normal path is rejected here; this keeps the shape unreachable for
# anything that did not.
_LOOP_TARGET_RE = re.compile(r"^loop-[A-Za-z0-9_-]+$")

# What a tmux session named `loop-<slug>` can be, as far as the-loop is
# concerned (issue-146). The fourth value is the one this vocabulary exists for:
# before it, "tmux answered: no such session" and "tmux never answered" were the
# same `False`, so a busy server turned a live session into a respawn — which
# then collided with the very session it was replacing.
SESSION_LIVE = "live"  # exists, and at least one pane is still running
SESSION_DEAD = "dead"  # exists, every pane has exited (retained, issue-86)
SESSION_ABSENT = "absent"  # tmux answered: there is no such session
SESSION_UNKNOWN = "unknown"  # tmux did not answer (timeout, OSError, no binary)
# How long a read-only probe waits for tmux. Deliberately far shorter than
# `routing.dispatchTimeoutSeconds`, which governs the spawn — so a probe CAN time
# out while the spawn behind it gets a real answer. That asymmetry is fine now
# that an unanswered probe is `SESSION_UNKNOWN` rather than "absent".
_PROBE_TIMEOUT_SECONDS = 10
# tmux's refusal when `new-session -s <name>` names a session that already
# exists. Matched only to decide whether to *re-probe* — never to authorise the
# kill that may follow, which `session_state` decides.
_DUPLICATE_SESSION_RE = re.compile(r"duplicate session", re.IGNORECASE)
# `tmux new-session -e KEY=VALUE` arrived in tmux 3.2 (issue-322): the one way to
# hand a spawned harness its instance's name without touching the tmux server's
# own environment. Probed once per runner from `tmux -V` ("tmux 3.3a",
# "tmux next-3.4"); an older or unreadable version omits the flag with one warning
# rather than failing every spawn.
_TMUX_ENV_MIN_VERSION = (3, 2)
_TMUX_VERSION_RE = re.compile(r"(\d+)\.(\d+)")
#: The variable a spawned session finds when its instance is named (issue-322).
INSTANCE_ENV_VAR = "THE_LOOP_INSTANCE"
#: The work item a spawned session is *for* (issue-370, R5.1). The plugin's hooks
#: have read it since issue-109 — `hooks/the-loop-gate.py` gates on it, and
#: `hooks/the-loop-link-pr.py` records a pull request against it — and until now
#: nothing set it, so both were a no-op in every session the daemon spawned. Not
#: a name the-loop invents: it is the ref the tmux target is derived from.
WORK_ITEM_ENV_VAR = "THE_LOOP_WORK_ITEM"


def _cli_config_export() -> str:
    """The spawner's resolved CLI-config path, for export into spawned sessions.

    issue-393 (B6/R3): a daemon run with `--config`/`$THE_LOOP_CLI_CONFIG` used
    to spawn sessions that resolved the *default* config inside the work-item
    checkout — a state root and event bus nobody subscribes to — so every
    session-published event (`the-loop ask`'s wait above all) vanished.
    `default_cli_config_path()` already honours this process's own override and
    environment first (R3.4: an explicit value is preserved, never overridden),
    so its answer is exactly what the session must inherit. Absolute, because
    the daemon may resolve a cwd-relative path the session's checkout would
    re-resolve elsewhere; empty (⇒ not exported) when no config file exists.
    """
    from .cli_config import default_cli_config_path

    try:
        path = Path(default_cli_config_path()).expanduser()
        if path.is_file():
            return str(path.resolve())
    except OSError:
        pass
    return ""


_INSTALL_HINTS = {
    "tmux": (
        "macOS: `brew install tmux` · Debian/Ubuntu: `apt install tmux` · "
        "Fedora: `dnf install tmux`"
    ),
    "ttyd": (
        "macOS: `brew install ttyd` · Debian/Ubuntu: `apt install ttyd` · "
        "static builds: https://github.com/tsl0922/ttyd/releases"
    ),
}


@dataclass
class TmuxResult:
    """Outcome of one tmux operation (an ok/error result, never an exception)."""

    ok: bool
    error: str = ""
    # Set only when a delivery failed because the target tmux session is gone
    # (crashed/killed) or its pane is dead — the *terminal* fault the dispatcher
    # recovers from by respawning, as opposed to a transient tmux error
    # (issue-80).
    session_missing: bool = False
    # stdout of the invocation, for the queries that read tmux back
    # (``has_live_session``); empty for the fire-and-forget commands.
    output: str = ""
    # tmux's own exit status, or None when tmux never answered (probe timeout,
    # OSError, binary missing). The distinction :meth:`TmuxRunner.session_state`
    # is built on — see SESSION_UNKNOWN (issue-146).
    exit_code: Optional[int] = None
    # Set when an operation could not proceed because a session already holds the
    # target name — the collision tmux calls `duplicate session`. ``session_live``
    # then says whether that occupant still has a running harness, i.e. whether
    # the pending event can simply be delivered into it instead (issue-146).
    session_exists: bool = False
    session_live: bool = False


def check_dependencies(web_enabled: bool) -> List[str]:
    """Missing native dependencies for the daemon, with install hints.

    tmux is always required — it is the only runner (issue-156); ttyd only
    when the web terminal is enabled. Empty when everything needed is present
    (R6.2: silent on the happy path).
    """
    needed: List[str] = ["tmux"]
    if web_enabled:
        needed.append("ttyd")
    return [
        f"missing dependency: {binary} — install it ({_INSTALL_HINTS[binary]})"
        for binary in needed
        if shutil.which(binary) is None
    ]


def web_terminal_argv(host: str, port: int) -> List[str]:
    """ttyd command serving a shared tmux hub session as a browser terminal.

    Binds ``host`` (default 127.0.0.1 — access control is environmental,
    decision-021); each browser client attaches to ``the-loop-hub`` and reaches
    any loop-* session via tmux's own session switching.
    """
    return [
        "ttyd",
        "--writable",
        "-p",
        str(port),
        "-i",
        host,
        "tmux",
        "new-session",
        "-A",
        "-s",
        HUB_SESSION,
    ]


def start_web_terminal(web_terminal: "WebTerminalConfig") -> subprocess.Popen:
    """Launch ttyd serving the shared tmux hub session and log its URL.

    Shared by the receiver and the poller (issue-65) so both
    ingress paths spawn/log/terminate ttyd identically.
    """
    proc = subprocess.Popen(web_terminal_argv(web_terminal.host, web_terminal.port))
    logger.info(
        "web terminal (ttyd) serving tmux sessions on http://%s:%s "
        "— access control is environmental (decision-021)",
        web_terminal.host,
        web_terminal.port,
    )
    return proc


def stop_web_terminal(proc: Optional[subprocess.Popen]) -> None:
    """Stop a ttyd child process, escalating to kill if it ignores SIGTERM."""
    if proc is None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


def _shell_quote(value: str) -> str:
    """``value`` single-quoted for ``sh``: nothing inside is expanded."""
    return "'" + value.replace("'", "'\\''") + "'"


def _discard(path: Optional[str]) -> None:
    if not path:
        return
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("could not delete a session credential file %s", path)


def _sweep_credential_files(directory: Path) -> None:
    """Remove delivery files older than the bound (issue-533, R3.4)."""
    cutoff = time.time() - CREDENTIAL_FILE_MAX_AGE_SECONDS
    try:
        entries = list(directory.iterdir())
    except OSError:
        return
    for entry in entries:
        try:
            if (
                entry.name.endswith(".env")
                and not entry.is_symlink()
                and entry.stat().st_mtime < cutoff
            ):
                entry.unlink()
        except OSError:
            continue


class TmuxRunner:
    """Spawn / deliver-to / kill harness TUIs hosted in named tmux sessions.

    ``remain_on_exit`` keeps a spawned session's pane — and with it the whole
    scrollback — after the harness process exits, so a finished session stays
    readable instead of tmux tearing the window down (issue-86).
    """

    def __init__(
        self,
        binary: str = "tmux",
        remain_on_exit: bool = True,
        instance: str = "",
        env_provider: Optional[
            Callable[[], Union[SessionEnvironment, Mapping[str, str]]]
        ] = None,
        credentials_dir: str = "",
    ):
        self.binary = binary
        self.remain_on_exit = remain_on_exit
        # The instance's name (issue-322), exported into every spawned session as
        # INSTANCE_ENV_VAR when set. A config value validated by
        # ``instance.NAME_RE`` — the only thing ever interpolated into the argv.
        self.instance = instance
        # The session boundary, re-read **per spawn** (issue-410, issue-482): what a
        # pane is given (`forward`, the operator's non-secret passthrough) and what it
        # must not hold (`remove`, every env-file and credential name). A plain
        # mapping is read as `forward` alone. `None` (the default, and every
        # construction site that spawns nothing) means "carry nothing extra".
        self.env_provider = env_provider
        # Where a session credential's delivery file is written (issue-533):
        # `<state.root>/local/session-credentials`. Empty means nowhere, so a
        # configured credential is not handed over (fail closed).
        self.credentials_dir = credentials_dir
        self._env_support: Optional[bool] = None

    def _supports_env(self, timeout: Optional[float] = None) -> bool:
        """Whether this tmux accepts ``new-session -e`` (3.2+), probed once."""
        if self._env_support is None:
            result = self._run(["-V"], timeout)
            match = _TMUX_VERSION_RE.search(result.output) if result.ok else None
            supported = bool(
                match
                and (int(match.group(1)), int(match.group(2))) >= _TMUX_ENV_MIN_VERSION
            )
            if not supported:
                logger.warning(
                    "tmux %s does not support `new-session -e`; spawned sessions "
                    "will not carry %s or %s, so the-loop's harness hooks (the "
                    "stop gate, the link-pr recorder) stay inert in them "
                    "(tmux 3.2 or newer does)",
                    (result.output.strip() or result.error or "version unknown"),
                    INSTANCE_ENV_VAR,
                    WORK_ITEM_ENV_VAR,
                )
            self._env_support = supported
        return self._env_support

    def is_available(self) -> bool:
        return shutil.which(self.binary) is not None

    def target_for(self, work_item: WorkItemRef) -> str:
        """tmux session name for a work item, spelled the way tmux will keep it.

        `-` separated, because `:` and `.` are tmux target syntax — but the slug
        is also the registry *file name* and deliberately keeps its dots
        (issue-130), so a repo like `octo/foo.js`, or any work item on a
        non-default host, still arrives here with one. Passing that through was
        issue-154: tmux created `loop-…foo_js-15`, the-loop recorded and posted
        `loop-…foo.js-15`, and every later probe addressed a target tmux read as
        `session.window`. :func:`tmux_session_name` applies tmux's own rule, so
        the name minted here is the name tmux ends up with — byte for byte, and
        unchanged for every slug without a `.`/`:`.

        Stored in the registry and never re-derived after.
        """
        return tmux_session_name(f"loop-{work_item.slug}")

    def _run(
        self,
        argv: List[str],
        timeout: Optional[float] = None,
        remove: Sequence[str] = (),
    ) -> TmuxResult:
        if not self.is_available():
            return TmuxResult(
                ok=False,
                error=(
                    f"tmux binary {self.binary!r} not found on PATH — install it "
                    f"({_INSTALL_HINTS['tmux']})"
                ),
            )
        cmd = [self.binary] + argv
        logger.debug("running %s", " ".join(cmd[:6]) + " …")
        try:
            extra: Dict[str, Any] = {}
            if remove:
                dropped = set(remove)
                extra["env"] = {
                    name: value
                    for name, value in os.environ.items()
                    if name not in dropped
                }
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout, **extra
            )
        except subprocess.TimeoutExpired:
            return TmuxResult(
                ok=False, error=f"tmux {argv[0]} timed out after {timeout}s"
            )
        except OSError as exc:
            return TmuxResult(ok=False, error=f"could not run tmux: {exc}")
        if proc.returncode != 0:
            return TmuxResult(
                ok=False,
                exit_code=proc.returncode,
                error=(
                    f"tmux {argv[0]} exited {proc.returncode}: "
                    f"{proc.stderr.strip() or proc.stdout.strip()}"
                ),
            )
        return TmuxResult(ok=True, exit_code=0, output=proc.stdout or "")

    def spawn(
        self,
        work_item: WorkItemRef,
        adapter: "HarnessAdapter",
        prompt: str,
        cwd: str,
        session_id: str,
        timeout: Optional[float] = None,
        resume: bool = False,
    ) -> TmuxResult:
        """Start the harness TUI detached in ``loop-<slug>`` with a pre-assigned id.

        With ``resume`` the TUI is asked to **continue** the conversation
        ``session_id`` names instead of starting a new one (issue-89) — the
        respawn path's way of not losing everything the agent knew about the
        work item.
        """
        return self.spawn_in(
            self.target_for(work_item),
            adapter,
            prompt,
            cwd=cwd,
            session_id=session_id,
            timeout=timeout,
            resume=resume,
            work_item=work_item.ref,
        )

    def spawn_in(
        self,
        target: str,
        adapter: "HarnessAdapter",
        prompt: str,
        cwd: str,
        session_id: str,
        timeout: Optional[float] = None,
        resume: bool = False,
        work_item: str = "",
    ) -> TmuxResult:
        """:meth:`spawn`, addressed by tmux target rather than by work item.

        The whole of the spawn — the argv, the collision handling, the
        ``remain-on-exit`` set — depends on nothing but the target, so a session
        that has no work item (issue-277's standing sessions) reuses it rather
        than growing a second, drifting copy.

        ``work_item`` is the ref the session is *for*, exported as
        :data:`WORK_ITEM_ENV_VAR` (issue-370, R5.1). Empty — a standing session —
        exports nothing, which is what keeps a hook that gates on a work item
        from firing in a session that has none.

        A ``cwd`` that is not an existing directory fails here, before tmux is
        asked (issue-564): ``new-session -c`` falls back to ``$HOME`` without an
        error, and a harness started there stalls at its folder-trust prompt.
        """
        if not os.path.isdir(cwd):
            return TmuxResult(
                ok=False,
                error=f"working directory {cwd!r} does not exist; not starting tmux",
            )
        try:
            if resume:
                session_id = adapter.resolve_session_id(cwd, session_id)
                if not session_id:
                    raise UnsupportedRunnerError(
                        "no positively identified harness conversation to resume"
                    )
            harness_argv = (
                adapter.interactive_resume_argv(prompt, session_id)
                if resume
                else adapter.interactive_argv(prompt, session_id)
            )
        except UnsupportedRunnerError as exc:
            return TmuxResult(ok=False, error=str(exc))
        env, cred_path = self._admit_credentials(target, work_item)
        argv = ["new-session", "-d", "-s", target, "-c", cwd]
        argv += self._env_flags(self._session_environment(work_item, env), timeout)
        argv += ["--"] + self._harness_command(adapter, harness_argv, env, cred_path)
        blocked = self._clear_target(target, timeout)
        if blocked is not None:
            _discard(cred_path)
            return blocked
        # The tmux client runs without the names the pane must not hold: when this
        # call starts the server, the server's own environment — which every later
        # pane inherits — carries none of them either (issue-482, R2.3). Nor an
        # inherited name (issue-533, R3.5): the value reaches the pane through the
        # file alone, and a same-named daemon token must not reach the server.
        client_remove = env.remove + tuple(env.inherit)
        result = self._run(argv, timeout, remove=client_remove)
        if not result.ok and _DUPLICATE_SESSION_RE.search(result.error):
            # tmux is the authority on the collision, and it disagrees with the
            # pre-flight probe — which can time out on a busy server and read as
            # "nothing there". Re-decide knowing the name IS taken, and if the
            # occupant was clearable spawn exactly once more: a straight line, so
            # a persistent collision costs one extra attempt and then reports
            # itself instead of recurring every cycle forever (issue-146).
            logger.info(
                "tmux refused to create %s (%s); re-checking what holds the name",
                target,
                result.error,
            )
            blocked = self._clear_target(target, timeout, present=True)
            if blocked is not None:
                _discard(cred_path)
                return blocked
            result = self._run(argv, timeout, remove=client_remove)
        if result.ok and self.remain_on_exit:
            self._set_remain_on_exit(target, timeout)
        self._settle_credentials(result, env, cred_path, target, work_item)
        return result

    def spawn_environment(self) -> SessionEnvironment:
        """The boundary for a pane spawned now; an empty one when there is no provider.

        Never raises and never logs a value. A provider that fails is a warning naming
        nothing, and the spawn proceeds with nothing forwarded and the **default**
        credential names still removed — fail closed (issue-482). The production
        provider (``envstate.spawn_environment``) never fails, so that degraded case
        is a test or an embedder's.
        """
        if self.env_provider is None:
            return SessionEnvironment()
        try:
            provided = self.env_provider()
        except Exception:  # noqa: BLE001 — a spawn never fails on the env file
            logger.warning(
                "could not read the session environment for this spawn; forwarding "
                "nothing and removing the default credential names"
            )
            return envstate.spawn_environment(dict)
        if isinstance(provided, SessionEnvironment):
            return provided
        return SessionEnvironment(
            forward={
                name: value
                for name, value in (provided or {}).items()
                if isinstance(value, str)
            }
        )

    def declared_environment(self) -> Dict[str, str]:
        """What a pane spawned now is given from the operator's environment."""
        return dict(self.spawn_environment().forward)

    def _session_environment(
        self, work_item: str, env: Optional[SessionEnvironment] = None
    ) -> List[Tuple[str, str]]:
        """The ``NAME``/``value`` pairs one spawned pane should carry, in order.

        The operator's passthrough first, the-loop's own three names **last** — so a
        passthrough that happens to name ``THE_LOOP_INSTANCE`` cannot redefine the
        identity the runner was constructed with. Nothing else: since issue-482 the
        env file's credentials never reach a pane, and never reach an argv.
        """
        if env is None:
            env = self.spawn_environment()
        own = [
            (INSTANCE_ENV_VAR, self.instance),
            (WORK_ITEM_ENV_VAR, work_item),
            (CLI_CONFIG_ENV, _cli_config_export()),
        ]
        # the-loop's own three are dropped when empty — an unnamed instance and a
        # standing session with no work item have nothing to export. A **forwarded**
        # name is kept whatever its value: `NAME=` is an operator blanking it, and
        # skipping it would leave the pane inheriting the very value they retired.
        return list(env.forward.items()) + [
            (name, value) for name, value in own if value
        ]

    def _env_flags(
        self, pairs: Sequence[Tuple[str, str]], timeout: Optional[float]
    ) -> List[str]:
        """``-e NAME=value`` for each pair, or nothing on a tmux < 3.2.

        An argv is public to the host: ``ps`` shows it to every local process, and when
        this ``new-session`` is what starts the tmux server, the server keeps it as its
        process name for its whole life (issue-485). So the pairs are only the-loop's
        own identifiers and the operator's **non-secret** passthrough — never a
        credential (issue-482, R2).
        """
        if not pairs or not self._supports_env(timeout):
            return []
        return [flag for name, value in pairs for flag in ("-e", f"{name}={value}")]

    @staticmethod
    def _harness_command(
        adapter: "HarnessAdapter",
        harness_argv: List[str],
        env: SessionEnvironment,
        cred_path: Optional[str] = None,
    ) -> List[str]:
        """The pane's command: the harness, behind ``env -u NAME …`` when needed.

        ``env -u`` strips every name the pane must not hold from what it would
        otherwise inherit from the tmux server — which, if the daemon started it,
        carries the env file the daemon loaded (issue-482, R1.3/R1.4). ``env`` then
        ``exec``s the harness, so the pane's pid is the harness's. Names only, never a
        value; and no prefix at all when there is nothing to remove.
        """
        prefix: List[str] = []
        if cred_path:
            # issue-533: the fixed loader sources the 0600 file, deletes it and execs
            # the rest. Only the path is on the argv.
            prefix = ["sh", "-c", CREDENTIAL_LOADER, "sh", cred_path]
        if env.remove:
            prefix += ["env"] + [flag for name in env.remove for flag in ("-u", name)]
        return prefix + [adapter.binary] + list(harness_argv)

    def _admit_credentials(
        self, target: str, work_item: str
    ) -> Tuple[SessionEnvironment, Optional[str]]:
        """The boundary for this pane, and the delivery file when it inherits any.

        A file that cannot be written safely means the session gets no credential and
        its names stay stripped (issue-533, fail closed) — never a value on an argv.
        """
        env = self.spawn_environment().for_work_item(work_item)
        # Every spawn sweeps, not only one that writes (critic CR1-3): a file a crash
        # left behind must go even after credentials are switched off or scoped away.
        if self.credentials_dir:
            directory = Path(self.credentials_dir)
            if directory.is_dir() and not directory.is_symlink():
                _sweep_credential_files(directory)
        if not env.inherit:
            return (env, None)
        # Whatever a pane is handed is masked in this process's event log (R5.1).
        sessioncreds.remember(env.inherit.values())
        path = self._write_credential_file(target, env.inherit)
        if path is None:
            return (env.without_inherit(), None)
        return (env, path)

    def _write_credential_file(
        self, target: str, inherit: Mapping[str, str]
    ) -> Optional[str]:
        names = ", ".join(sorted(inherit))
        if not self.credentials_dir:
            logger.warning(
                "no state directory for session credentials; spawning without %s",
                names,
            )
            return None
        directory = Path(self.credentials_dir)
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if directory.is_symlink() or not directory.is_dir():
                raise OSError("not a directory of our own")
            if directory.stat().st_uid != os.getuid():
                raise OSError("owned by another user")
            directory.chmod(0o700)
            _sweep_credential_files(directory)
            path = directory / f"{target}.{secrets.token_hex(8)}.env"
            fd = os.open(
                path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            try:
                body = "".join(
                    f"{name}={_shell_quote(value)}\n"
                    for name, value in sorted(inherit.items())
                ).encode("utf-8", "surrogateescape")
                while body:
                    body = body[os.write(fd, body) :]
                os.fsync(fd)
            except OSError:
                # A partial file still holds a value: never leave it for the sweep.
                _discard(str(path))
                raise
            finally:
                os.close(fd)
        except OSError as exc:
            logger.warning(
                "could not write the session credential file under %s (%s); "
                "spawning without %s",
                directory,
                type(exc).__name__ if not str(exc) else exc.strerror or str(exc),
                names,
            )
            return None
        return str(path)

    def _settle_credentials(
        self,
        result: "TmuxResult",
        env: SessionEnvironment,
        cred_path: Optional[str],
        target: str,
        work_item: str,
    ) -> None:
        """Delete the file of a spawn that failed; record one that handed any over."""
        if cred_path is None:
            return
        if not result.ok:
            # The pane never ran, so nothing will read and delete it (R3.4).
            _discard(cred_path)
            return
        eventlog.emit(
            "session.credentials_inherited",
            level="warning",
            work_item=work_item or None,
            tmux_target=target,
            names=sorted(env.inherit),
        )

    def respawn_in(
        self,
        target: str,
        adapter: "HarnessAdapter",
        prompt: str,
        cwd: str,
        session_id: str,
        timeout: Optional[float] = None,
        work_item: str = "",
    ) -> TmuxResult:
        """Replace the process in ``target``'s pane, resuming ``session_id`` (issue-410).

        ``respawn-pane -k`` replaces the harness **inside the existing pane**: the
        tmux session and its window keep their identity, so an operator attached to
        ``loop-…`` stays attached rather than being dropped, and nothing else has to
        re-find the name. Kill-and-``new-session`` would evict every attached client
        and race every other reader of the target.

        The pane's **scrollback does not survive** — ``respawn-pane`` clears it, as a
        fresh session would. That is the cost of the verb and it is documented for
        operators rather than glossed: what the agent said before the roll is in its
        transcript and its work item, not only in the pane.

        ``-c`` is passed explicitly because a respawned pane otherwise starts in
        the pane's *current* directory — whatever the agent last ``cd``-ed to —
        rather than in the checkout the session was registered against.

        Always a resume: relaunching a session is not a reason to lose what the
        agent knows, and a caller that cannot resume must not call this
        (``interactive_resume_argv`` raising is returned as a failed result).
        """
        if not _LOOP_TARGET_RE.match(target):
            # The same provenance rule that governs which pids the-loop will
            # signal: a respawn kills a running process, so the name must be one
            # `target_for` could have minted.
            return TmuxResult(
                ok=False, error=f"refusing to respawn an unrecognised target {target!r}"
            )
        try:
            session_id = adapter.resolve_session_id(cwd, session_id)
            if not session_id:
                raise UnsupportedRunnerError(
                    "no positively identified harness conversation to resume"
                )
            harness_argv = adapter.interactive_resume_argv(prompt, session_id)
        except UnsupportedRunnerError as exc:
            return TmuxResult(ok=False, error=str(exc))
        state = self.session_state(target)
        if state != SESSION_LIVE:
            return TmuxResult(
                ok=False,
                session_missing=state == SESSION_ABSENT,
                error=(
                    f"tmux session {target} is {state}; a respawn replaces a "
                    "running harness and will not start a stopped one"
                ),
            )
        env, cred_path = self._admit_credentials(target, work_item)
        argv = ["respawn-pane", "-k", "-t", target, "-c", cwd]
        argv += self._env_flags(self._session_environment(work_item, env), timeout)
        argv += ["--"] + self._harness_command(adapter, harness_argv, env, cred_path)
        result = self._run(argv, timeout, remove=env.remove + tuple(env.inherit))
        self._settle_credentials(result, env, cred_path, target, work_item)
        return result

    def _clear_target(
        self, target: str, timeout: Optional[float], present: bool = False
    ) -> Optional[TmuxResult]:
        """Make ``target`` free for ``new-session``; a result when it cannot be.

        ``None`` means "go ahead". Anything else is the result :meth:`spawn` must
        return, carrying ``session_exists``/``session_live`` so the caller can
        route the pending event into the occupant rather than retrying a spawn
        that can only fail the same way (issue-146).

        ``present=True`` says tmux has already *proved* the name is taken (it
        answered ``duplicate session``), which changes only what an **unreadable**
        probe means: not "try anyway" but "something is there that will not
        identify itself".

        The rule the whole method turns on: ``loop-<slug>`` is derived from the
        work item, so an occupant is almost always **this work item's own agent**.
        A live one is therefore never killed — an idle detached agent is
        indistinguishable from a busy one, and spawning over it would destroy work
        in progress. Only a definite "every pane is dead" ever licenses
        ``kill-session``.

        The one exception, recorded rather than hidden (issue-154): the name is
        tmux-normalised, so two work items whose slugs differ only in a ``.``/``_``
        position (``octo/foo.bar#15`` vs ``octo/foo_bar#15``) share it. The
        aliasing is tmux's — it cannot host both names at once either — and this
        method's refusal to spawn over a live occupant is exactly what keeps it
        harmless: the worst case is the *other* work item's event routed into an
        agent, never an agent destroyed.
        """
        state = self.session_state(target)
        if state == SESSION_ABSENT:
            return None
        if state == SESSION_UNKNOWN and not present:
            # The probe did not answer, so there is nothing to decide on. Let
            # `new-session` be the authority: it either succeeds (the name was
            # free) or reports the collision, which comes back here.
            logger.debug(
                "tmux did not answer for %s; letting new-session decide", target
            )
            return None
        if state in (SESSION_LIVE, SESSION_UNKNOWN):
            # Live, or held by an occupant tmux will not describe. Both are
            # reported as live: never destroy what you cannot see, and let the
            # caller *try delivering* into it — harmless if the occupant turns out
            # to be a dead pane (the paste simply fails and is retried), and
            # exactly right if there is an agent in there.
            return TmuxResult(
                ok=False,
                session_exists=True,
                session_live=True,
                error=(
                    f"tmux session {target} already exists and its harness is "
                    "still running; not spawning over a live session"
                    if state == SESSION_LIVE
                    else (
                        f"tmux session {target} already exists and tmux would not "
                        "say what holds it; not spawning over it"
                    )
                ),
            )
        # Dead: a pane retained by remain-on-exit (issue-86) — a leftover holding
        # the name, and nothing is lost by clearing it.
        logger.info("clearing stale tmux session %s before spawn", target)
        killed = self._run(["kill-session", "-t", target], timeout)
        if killed.ok or self.session_state(target) == SESSION_ABSENT:
            # A kill that reported failure against a session that is now gone is
            # a success in the only sense that matters: the name is free.
            return None
        return TmuxResult(
            ok=False,
            session_exists=True,
            session_live=False,
            error=(
                f"tmux session {target} already exists and could not be cleared "
                f"({killed.error}); not spawning over it"
            ),
        )

    def _set_remain_on_exit(self, target: str, timeout: Optional[float]) -> None:
        """Keep the pane (and its scrollback) after the harness exits (issue-86).

        Best-effort: ``remain-on-exit`` is a *window* option (hence ``-w``) and
        older tmux builds may reject the invocation — the session is perfectly
        usable without it, so a failure is a warning, never a failed spawn.
        """
        result = self._run(
            ["set-option", "-t", target, "-w", "remain-on-exit", "on"], timeout
        )
        if not result.ok:
            logger.warning(
                "could not set remain-on-exit on %s (%s) — the pane will close "
                "when the harness exits, losing its scrollback",
                target,
                result.error,
            )

    def session_state(self, target: str) -> str:
        """What holds ``target``: live / dead / absent, or *unknown* (issue-146).

        ``absent`` is returned **only** when tmux itself answered — any non-zero
        exit means "no such session" or "no server running", both of which mean
        the name is free. When tmux never answered (the probe timed out, the
        binary is missing, the call raised) the answer is ``unknown``, and no
        caller may read that as absence: doing so is what let a busy tmux server
        turn a live session into a respawn, which then collided with it.

        Classified from the exit *status*, never from tmux's wording, so nothing
        depends on a message tmux is free to change.
        """
        probe = self._run(["has-session", "-t", target], timeout=_PROBE_TIMEOUT_SECONDS)
        if not probe.ok:
            return SESSION_ABSENT if probe.exit_code is not None else SESSION_UNKNOWN
        panes = self._run(
            ["list-panes", "-t", target, "-F", "#{pane_dead}"],
            timeout=_PROBE_TIMEOUT_SECONDS,
        )
        if not panes.ok:
            return SESSION_LIVE
        flags = [line.strip() for line in panes.output.splitlines() if line.strip()]
        if not flags:
            return SESSION_LIVE
        return SESSION_LIVE if any(flag != "1" for flag in flags) else SESSION_DEAD

    def has_session(self, target: str) -> bool:
        """Whether a session holds ``target`` — dead or alive.

        Existence only — no pane read, so it stays a single tmux call. An
        unanswered probe reads False, which is what this method's callers
        (``terminate_harness``, ``sessions attach``) want: both are best-effort
        readers where "assume it is gone" is the safe answer. Callers that must
        not confuse silence with absence use :meth:`session_state` directly.
        """
        return self._run(
            ["has-session", "-t", target], timeout=_PROBE_TIMEOUT_SECONDS
        ).ok

    def has_live_session(self, target: str) -> bool:
        """True when the session exists AND at least one pane is still running.

        With ``remain-on-exit`` a session outlives its harness process, so
        ``has-session`` alone no longer means "there is something to talk to".
        Anything unreadable — a tmux too old to know ``#{pane_dead}``, empty
        output, or (issue-146) a probe tmux never answered at all — is treated as
        **live**, degrading to the pre-issue-86 behaviour rather than declaring
        healthy sessions dead. A delivery therefore *attempts the paste* on a
        doubtful probe and fails transiently if the session really is gone,
        instead of respawning over a session that is still running.
        """
        return self.session_state(target) in (SESSION_LIVE, SESSION_UNKNOWN)

    def survived(
        self,
        target: str,
        delay: float,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> bool:
        """True when ``target``'s pane is still running ``delay`` seconds on.

        ``tmux new-session -d`` returns as soon as tmux forks the pane, so a
        harness that refuses to start (``claude --resume <unknown-id>`` exits 1
        in well under a second) still looks like a successful spawn. This
        short grace period turns that into an answerable question — used by the
        resume-on-respawn path to fall back to a fresh session instead of
        registering a corpse (issue-89). ``delay <= 0`` reads the pane state
        immediately; ``sleeper`` is injectable so tests never wait.
        """
        if delay > 0:
            sleeper(delay)
        return self.has_live_session(target)

    def live_pane_pids(self, target: str) -> List[int]:
        """Pids of ``target``'s still-running panes (empty when none/unreadable).

        The only source of a pid the-loop ever signals: tmux's own view of the
        panes of a session the-loop itself spawned. A dead pane's pid is skipped
        — it names a process that has already exited (issue-94, R3.6).
        """
        result = self._run(
            ["list-panes", "-t", target, "-F", "#{pane_pid} #{pane_dead}"], timeout=10
        )
        if not result.ok:
            return []
        pids: List[int] = []
        for line in result.output.splitlines():
            parts = line.split()
            if not parts:
                continue
            dead = parts[1] if len(parts) > 1 else "0"
            if dead == "1":
                continue
            try:
                pid = int(parts[0])
            except ValueError:  # a tmux too old for the format: nothing to signal
                continue
            # Hard guard: os.kill treats 0/negative as "my whole process group"
            # / "that group". Only a real, positive pid is ever signalled.
            if pid > 0:
                pids.append(pid)
        return pids

    def live_pane_pids_by_session(self) -> Dict[str, List[int]]:
        """Every session's still-running pane pids, in **one** tmux call.

        :meth:`live_pane_pids` per target costs a subprocess each, which is fine for
        the one session a dispatch is about and not fine for `the-loop status` — a
        keepalive primitive that would otherwise spawn a tmux per registered session
        on every invocation (issue-410). Same dead-pane and positive-pid rules; an
        unreadable answer is an empty mapping, which every caller reads as "nothing
        observed" rather than "nothing running".
        """
        result = self._run(
            ["list-panes", "-a", "-F", "#{session_name} #{pane_pid} #{pane_dead}"],
            timeout=_PROBE_TIMEOUT_SECONDS,
        )
        if not result.ok:
            return {}
        found: Dict[str, List[int]] = {}
        for line in result.output.splitlines():
            parts = line.split()
            if len(parts) < 2 or (len(parts) > 2 and parts[2] == "1"):
                continue
            try:
                pid = int(parts[1])
            except ValueError:  # a tmux too old for the format
                continue
            if pid > 0:
                found.setdefault(parts[0], []).append(pid)
        return found

    def _signal(
        self,
        pids: Sequence[int],
        sig: int,
        killer: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        """Best-effort signal delivery — an unsignalable pid never raises."""
        send = killer or os.kill  # resolved per call, so it stays injectable
        for pid in pids:
            try:
                send(pid, sig)
            except ProcessLookupError:
                logger.debug("process %s already gone", pid)
            except (PermissionError, OSError) as exc:
                logger.warning("could not signal process %s: %s", pid, exc)

    def terminate_harness(
        self,
        session: Session,
        grace: float = 5.0,
        timeout: Optional[float] = None,
        sleeper: Callable[[float], None] = time.sleep,
        killer: Optional[Callable[[int, int], None]] = None,
    ) -> TmuxResult:
        """End the harness running in a *retained* session's pane (issue-94).

        Retention (issue-86) keeps the tmux session so its scrollback stays
        readable — but until now it also kept the harness **running**, so a
        finished work item left a writable `claude` TUI anyone could paste into.
        This ends the conversation while keeping the transcript: `remain-on-exit`
        is (re-)set first so the pane survives its process, then the pane's own
        pids get SIGTERM, escalating to SIGKILL if they outlive ``grace``.

        Best-effort throughout: a missing session, an unreadable pane list, an
        already-exited process or a refused signal are reported, never raised —
        closing the work item must not depend on it.
        """
        return self.terminate_harness_in(
            session.tmux_target,
            session.work_item.ref,
            grace=grace,
            timeout=timeout,
            sleeper=sleeper,
            killer=killer,
        )

    def terminate_harness_in(
        self,
        target: str,
        label: str,
        grace: float = 5.0,
        timeout: Optional[float] = None,
        sleeper: Callable[[float], None] = time.sleep,
        killer: Optional[Callable[[int, int], None]] = None,
    ) -> TmuxResult:
        """:meth:`terminate_harness`, addressed by tmux target.

        ``label`` names what the target belonged to, and is used only in the
        refusal log line — a work item's ref, or a standing session's name
        (issue-277). It never reaches tmux or a signal.
        """
        if not target:
            return TmuxResult(ok=True)
        if not _LOOP_TARGET_RE.match(target):
            logger.warning(
                "refusing to terminate processes in tmux target %r for %s: not a "
                "the-loop `loop-<slug>` session",
                target,
                label,
            )
            return TmuxResult(
                ok=False, error=f"{target!r} is not a the-loop tmux session name"
            )
        if not self.has_session(target):
            return TmuxResult(
                ok=True,
                session_missing=True,
                error=f"tmux session {target} is already gone",
            )
        # Without this the pane closes with its process — taking the window, the
        # session and the transcript the retention exists for.
        self._set_remain_on_exit(target, timeout)
        pids = self.live_pane_pids(target)
        if not pids:
            return TmuxResult(ok=True)  # nothing running in there any more
        logger.info("terminating harness in %s (pid(s) %s)", target, pids)
        self._signal(pids, signal.SIGTERM, killer)
        for _ in range(int(max(0.0, grace) / _TERMINATE_POLL_SECONDS)):
            if not self.has_live_session(target):
                return TmuxResult(ok=True)
            sleeper(_TERMINATE_POLL_SECONDS)
        if not self.has_live_session(target):
            return TmuxResult(ok=True)
        logger.warning(
            "harness in %s survived SIGTERM after %ss; sending SIGKILL",
            target,
            grace,
        )
        self._signal(self.live_pane_pids(target), signal.SIGKILL, killer)
        if self.has_live_session(target):
            return TmuxResult(
                ok=False,
                error=f"harness in {target} is still running after SIGKILL",
            )
        return TmuxResult(ok=True)

    @staticmethod
    def _buffer_file(content: str) -> str:
        """A temporary file holding ``content``, for ``load-buffer`` to read.

        Cleans up after itself if the write fails, so a full disk leaves no
        `/tmp/the-loop-evt-*` behind — the property the single inline
        ``mkstemp``/``finally`` this replaced already had.
        """
        fd, path = tempfile.mkstemp(prefix="the-loop-evt-")
        try:
            with os.fdopen(fd, "w") as handle:
                handle.write(content)
        except BaseException:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        return path

    def deliver(
        self, session: Session, prompt: str, timeout: Optional[float] = None
    ) -> TmuxResult:
        """Paste ``prompt`` into the session's TUI (bracketed paste) and submit.

        Both halves travel via tempfile → load-buffer → paste-buffer, so size and
        quoting are non-issues and **no tmux command here resolves a client**:
        the prompt pastes bracketed (``-p``) so the TUI reads it as one message,
        and the submit pastes unbracketed so the TUI acts on it. The submit was a
        ``send-keys`` until issue-240, which a read-only observer attached to the
        session made tmux refuse — see :data:`_SUBMIT_BYTES`.
        """
        target = session.tmux_target
        if not target:
            # A record with no tmux session yet: self-registered, or written by
            # the removed process runner (issue-156). Report it missing so the
            # caller's respawn path gives it one.
            return TmuxResult(
                ok=False,
                session_missing=True,
                error=(
                    f"no tmux session recorded for {session.work_item.ref}; "
                    "spawning one and delivering this event into it"
                ),
            )
        if not self.has_live_session(target):
            return TmuxResult(
                ok=False,
                session_missing=True,
                error=(
                    f"tmux session {target} not found or its harness has exited "
                    "(crashed, killed, or a retained dead pane); respawning a "
                    "fresh session and delivering this event into it"
                ),
            )
        return self.deliver_to(target, prompt, timeout)

    def deliver_to(
        self, target: str, prompt: str, timeout: Optional[float] = None
    ) -> TmuxResult:
        """:meth:`deliver`'s paste, addressed by tmux target.

        The liveness refusals stay with :meth:`deliver`, because their wording is
        the work item's ("respawning a fresh session…"): a caller with no work
        item — a standing session (issue-277) — owns a different remedy and
        checks liveness itself. What is shared is exactly the paste protocol,
        which is the part that must never be written twice.
        """
        # Written inside the `try` so the first file is cleaned up even if the
        # second one cannot be created.
        paths: List[str] = []
        # One set of buffer names per delivery (issue-538, critic C1). tmux paste
        # buffers are server-global, so with fixed names two deliveries in
        # flight at once — two work items' workers, or a notice beside an event
        # — could each load before either pasted, and one conversation would
        # receive the other's text. A suffix the caller never supplies.
        tag = uuid.uuid4().hex[:12]
        clear_buf = f"{_CLEAR_BUFFER}-{tag}"
        event_buf = f"{_EVENT_BUFFER}-{tag}"
        submit_buf = f"{_SUBMIT_BUFFER}-{tag}"
        try:
            paths.append(self._buffer_file(_CLEAR_BYTES))
            paths.append(self._buffer_file(prompt))
            paths.append(self._buffer_file(_SUBMIT_BYTES))
            for argv in (
                # Clear any leftover line first (issue O7) — unbracketed, so the
                # control bytes act rather than paste as text — THEN the event
                # (bracketed, one message) and the submit.
                ["load-buffer", "-b", clear_buf, paths[0]],
                ["paste-buffer", "-d", "-b", clear_buf, "-t", target],
                ["load-buffer", "-b", event_buf, paths[1]],
                ["paste-buffer", "-p", "-d", "-b", event_buf, "-t", target],
                ["load-buffer", "-b", submit_buf, paths[2]],
                ["paste-buffer", "-d", "-b", submit_buf, "-t", target],
            ):
                result = self._run(argv, timeout)
                if not result.ok:
                    return result
        finally:
            for path in paths:
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
        return TmuxResult(ok=True)

    def kill(self, session: Session, timeout: Optional[float] = None) -> TmuxResult:
        return self.kill_target(session.tmux_target, timeout)

    def kill_target(self, target: str, timeout: Optional[float] = None) -> TmuxResult:
        """:meth:`kill`, addressed by tmux target."""
        return self._run(["kill-session", "-t", target], timeout)
