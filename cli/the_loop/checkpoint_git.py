"""The git operations of ``checkpoint save`` / ``resume`` / ``show``.

``save`` records a checkout's unfinished work in one ordinary commit and pushes
the branch; ``resume`` brings a checkout up to the pushed branch and never
overwrites local work; ``show`` only reads. This module is the one place those
verbs touch git, and it keeps four rules for all of them:

* **No shell.** Every command is an argv list handed to ``subprocess.run``.
* **Bounded.** Every command has a time limit, and reaching it raises
  :class:`GitTimeoutError`, which says so.
* **Names are checked before they are used.** A repository, branch, remote or
  revision read from a comment or a pushed file is validated *before* any
  command runs with it, and then reaches git only after an end-of-options
  marker or inside a fully-qualified ref, so a name that begins with a dash
  is never read as an option.
* **Never forced.** Nothing here pushes with force, rewrites a commit, or
  moves a branch anywhere but forward.

Errors carry their facts as attributes so a caller can render them from the
strings catalogue: a refused value has a ``kind`` and a ``code`` (both closed
vocabularies, :data:`VALUE_KINDS` and :data:`INVALID_CODES`), a failed command
a ``command`` and, when this module and not git found the fault, a ``code``.
The messages here are for logs and tracebacks; no caller prints them.
"""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import (
    Any,
    Dict,
    List,
    Mapping,
    NamedTuple,
    Optional,
    Sequence,
    Tuple,
    Union,
)

from . import cli_config
from .instance import NAME_RE as INSTANCE_NAME_RE
from .state import layout_from_config

__all__ = [
    "CHECKPOINT_TRAILER",
    "INSTANCE_TRAILER",
    "INVALID_CODES",
    "LOCAL_TIMEOUT",
    "MACHINE_LOCAL_PATHS",
    "PROJECT_FILES",
    "NETWORK_TIMEOUT",
    "VALUE_KINDS",
    "CheckoutStatus",
    "CheckpointGitError",
    "CommitResult",
    "FastForwardResult",
    "GitCommandError",
    "GitTimeoutError",
    "InvalidRefNameError",
    "InvalidRepositoryError",
    "InvalidValueError",
    "LocalWorkWouldBeLostError",
    "MachineLocalPath",
    "NotOnBranchError",
    "PushRejectedError",
    "PushResult",
    "WrongBranchError",
    "changed_since_push",
    "checkpoint_commit",
    "default_branch",
    "exclusions",
    "fetch_and_fast_forward",
    "instance_paths",
    "is_checkpoint_commit",
    "is_commit_id",
    "local_branch_unpushed",
    "origin_repository",
    "push",
    "remote_branch_exists",
    "status",
    "validate_ref_name",
    "validate_repository",
]

#: The trailer that makes a commit a checkpoint commit. Recognition reads this
#: trailer alone, never the subject's wording.
CHECKPOINT_TRAILER = "The-Loop-Checkpoint"
#: The trailer that names the instance that saved.
INSTANCE_TRAILER = "The-Loop-Instance"

#: Seconds allowed to a command that works on the local repository only.
LOCAL_TIMEOUT = 60.0
#: Seconds allowed to a command that talks to the remote.
NETWORK_TIMEOUT = 180.0

Checkout = Union[str, Path]


class MachineLocalPath(NamedTuple):
    """One path the-loop writes into a worktree that a checkpoint leaves out.

    ``pattern`` is a git glob pathspec relative to the checkout's top level.
    ``untracked_only`` is for a file the project may own as well: it is left
    out only while the branch does not track it.

    ``literal`` makes ``pattern`` a path taken character for character: a file,
    or a directory with everything in it. It is the form for a path read from
    configuration or from a directory listing, where ``*``, ``?`` or ``[`` in a
    name must not be read as a wildcard.

    With ``keep``, ``pattern`` is a directory and the entry stands for every
    file and directory directly in it **except** the names ``keep`` lists
    (``fnmatch`` patterns). The directory is listed each time the entry is
    used, and each name found becomes a literal entry of its own.
    """

    pattern: str
    writer: str
    untracked_only: bool = False
    literal: bool = False
    keep: Optional[Tuple[str, ...]] = None


#: What in ``.the-loop/`` belongs to the project and travels with a checkpoint:
#: the portable half of the state, the files ``the-loop init`` writes for the
#: repository, and their schemas. Names directly in the directory.
PROJECT_FILES: Tuple[str, ...] = (
    "portable",
    "harness-config.yaml",
    "collaborators.yaml",
    "manifest.yaml",
    "*.schema.json",
)


#: The files the-loop itself writes into a worktree as machine-local state or
#: session credentials. A checkpoint commit leaves them out **whether or not
#: git ignores them**, so that no credential or machine-local file is ever
#: pushed with a checkpoint: the ignore rules
#: belong to the repository, and a repository that never adopted the-loop has
#: none of them. This is the fixed list; :func:`instance_paths` adds the paths
#: the acting instance's configuration names, and nothing else decides what is
#: left out. ``.the-loop/portable/`` is deliberately absent — it is the half of
#: the state that travels with the work.
MACHINE_LOCAL_PATHS: Tuple[MachineLocalPath, ...] = (
    # state.py (StateLayout): session records, the event log's local half, and
    # `local/session-credentials/*.env`, which runner.py writes with the
    # credentials a session inherits.
    MachineLocalPath(".the-loop/local/**", "state.py / runner.py"),
    # eventlog.py and the daemon: this machine's log files.
    MachineLocalPath(".the-loop/logs/**", "eventlog.py"),
    # The daemon's pidfile.
    MachineLocalPath(".the-loop/*.pid", "the daemon (pidfile)"),
    # The poller's last-run status of this machine.
    MachineLocalPath(".the-loop/poll-status.json", "the poller"),
    # The self-diagnosis report and its rotations.
    MachineLocalPath(".the-loop/self-diagnosis.json*", "self-diagnosis"),
    # channels/state.py: per-machine channel cursors.
    MachineLocalPath(".the-loop/channels/**", "channels/state.py"),
    # state.py: a half-written portable file; the finished file is committed.
    MachineLocalPath(".the-loop/portable/*.tmp", "state.py (atomic write)"),
    # The older layout, still read once on upgrade.
    MachineLocalPath(".the-loop/sessions/**", "sessions registry (old layout)"),
    MachineLocalPath(".the-loop/poll-state.json", "the poller (old layout)"),
    # The per-work-item advisory lock beside work-item-state.json,
    # and its older name.
    MachineLocalPath("**/work-item-state.lock", "the graph runtime (lock)"),
    MachineLocalPath("**/graph-state.lock", "the graph runtime (old lock)"),
    # codex_support.prepare_instructions: the managed block holds this
    # machine's absolute paths. When the branch tracks the file, the block is
    # written to Codex's global instructions instead, and the file is the
    # project's own work.
    MachineLocalPath("AGENTS.md", "codex_support.py", untracked_only=True),
    MachineLocalPath("AGENTS.override.md", "codex_support.py", untracked_only=True),
    # The env file a CLI config in `.the-loop/` names with `env.file: .env`:
    # the daemon's secrets. Left out even when the branch tracks it.
    MachineLocalPath(".the-loop/.env", "the operator (env.file)", literal=True),
    # Everything else directly in `.the-loop/` that is not the project's: the
    # CLI config and the gateway config of one machine, and whatever a later
    # version writes there before this list names it. A name the branch
    # already tracks is the project's own choice and is committed.
    MachineLocalPath(
        ".the-loop", "the-loop (its directory)", untracked_only=True, keep=PROJECT_FILES
    ),
)


# --- errors ------------------------------------------------------------------


class CheckpointGitError(Exception):
    """Base of every error this module raises; ``checkout`` may be ``None``."""

    def __init__(self, message: str, *, checkout: Optional[Path] = None):
        super().__init__(message)
        self.checkout = checkout


#: What a refused value was to be: the ``kind`` of an :class:`InvalidValueError`.
VALUE_KINDS = (
    "ref-name",
    "revision",
    "repository",
    "commit-id",
    "remote-url",
    "commit-subject",
    "work-item-ref",
    "instance-name",
)

#: Why a value was refused: the ``code`` of an :class:`InvalidValueError`. The
#: sentence for each is in the strings catalogue (``checkpoint.invalid.<code>``).
INVALID_CODES = (
    "empty",
    "too-long",
    "leading-dash",
    "forbidden-character",
    "dot-sequence",
    "empty-component",
    "trailing-dot",
    "bad-component",
    "not-owner-repo",
    "directory-reference",
    "not-commit-id",
    "control-character",
    "remote-helper",
    "surrounding-space",
    "not-instance-name",
)

#: Why a command failed when this module found the fault and git did not say:
#: the ``code`` of a :class:`GitCommandError`. Empty when ``reason`` is git's
#: own output.
COMMAND_NO_COMMIT = "no-commit"
COMMAND_REMOTE_BRANCH_MISSING = "remote-branch-missing"
COMMAND_NOT_RUN = "not-run"


class InvalidValueError(CheckpointGitError, ValueError):
    """A value was refused before any command ran with it.

    ``kind`` is one of :data:`VALUE_KINDS` and ``code`` one of
    :data:`INVALID_CODES`; ``attributes`` holds the values the sentence for
    that code needs (the length limit, for one).
    """

    def __init__(self, kind: str, value: object, code: str, **attributes: Any):
        shown = repr(value)
        if len(shown) > 80:
            shown = shown[:77] + "..."
        super().__init__(f"refused {kind} {shown}: {code}")
        self.kind = kind
        self.value = value
        self.code = code
        self.attributes: Dict[str, Any] = dict(attributes)


class InvalidRefNameError(InvalidValueError):
    """A branch, remote or revision name is not a safe git ref name."""


class InvalidRepositoryError(InvalidValueError):
    """A repository name is not ``owner/repo`` of safe characters."""


class GitTimeoutError(CheckpointGitError):
    """A git command reached its time limit and was stopped."""

    def __init__(self, checkout: Optional[Path], command: str, limit: float):
        where = f" in {checkout}" if checkout else ""
        super().__init__(
            f"git {command}{where} reached its time limit of {limit:g}s "
            "and was stopped",
            checkout=checkout,
        )
        self.command = command
        self.limit = limit


class GitCommandError(CheckpointGitError):
    """A git command failed.

    With no ``code``, ``reason`` is git's own output. With one, this module
    found the fault: ``code`` and ``attributes`` say what it is, and ``reason``
    is text for the log only.
    """

    def __init__(
        self,
        checkout: Optional[Path],
        command: str,
        reason: str,
        returncode: Optional[int] = None,
        *,
        code: str = "",
        **attributes: Any,
    ):
        where = f" in {checkout}" if checkout else ""
        super().__init__(f"git {command} failed{where}: {reason}", checkout=checkout)
        self.command = command
        self.reason = reason
        self.returncode = returncode
        self.code = code
        self.attributes: Dict[str, Any] = dict(attributes)


class NotOnBranchError(CheckpointGitError):
    """The checkout's HEAD is detached, so there is no branch to commit to or push."""

    def __init__(self, checkout: Path):
        self.reason = "it is not on a branch (detached HEAD)"
        super().__init__(f"checkout {checkout}: {self.reason}", checkout=checkout)


class WrongBranchError(CheckpointGitError):
    """The checkout is on another branch than the one asked for."""

    def __init__(self, checkout: Path, expected: str, actual: str):
        self.reason = f"it is on branch {actual}, not {expected}"
        super().__init__(f"checkout {checkout}: {self.reason}", checkout=checkout)
        self.expected = expected
        self.actual = actual


class PushRejectedError(CheckpointGitError):
    """The remote refused the push. Nothing was forced and nothing rewritten."""

    def __init__(self, checkout: Path, branch: str, reason: str):
        super().__init__(
            f"checkout {checkout}: the push of {branch} was rejected: {reason}",
            checkout=checkout,
        )
        self.branch = branch
        self.reason = reason


class LocalWorkWouldBeLostError(CheckpointGitError):
    """The checkout holds commits or changes the remote branch lacks."""

    def __init__(self, checkout: Path, branch: str, reason: str):
        super().__init__(
            f"checkout {checkout}: local work would be lost: {reason}",
            checkout=checkout,
        )
        self.branch = branch
        self.reason = reason


# --- results -----------------------------------------------------------------


@dataclass(frozen=True)
class CheckoutStatus:
    """What ``save`` and ``show`` need to know about one checkout."""

    #: The current branch's short name, or ``None`` on a detached HEAD.
    branch: Optional[str]
    #: The head commit, or ``None`` on a branch with no commit yet.
    head: Optional[str]
    #: Whether a tracked file is changed, staged or not.
    tracked_changes: bool
    #: Untracked files git does not ignore, sorted, relative to the top level.
    untracked: Tuple[str, ...]
    #: The remote branch's head as last fetched or pushed, if this checkout
    #: knows one. ``status`` does not contact the remote.
    remote_head: Optional[str]
    #: Commits the local branch has that the remote branch lacks, and the
    #: reverse; ``None`` when ``remote_head`` is.
    ahead: Optional[int]
    behind: Optional[int]
    #: Whether the head commit carries the checkpoint trailer.
    head_is_checkpoint: bool

    @property
    def dirty(self) -> bool:
        """Changes a checkpoint commit would record."""
        return self.tracked_changes or bool(self.untracked)


@dataclass(frozen=True)
class CommitResult:
    """The checkpoint commit that was made."""

    sha: str
    branch: str
    #: The files the commit added that the branch did not track before.
    untracked_added: Tuple[str, ...]


@dataclass(frozen=True)
class PushResult:
    """A push that the remote accepted."""

    branch: str
    #: The branch head that is now on the remote.
    sha: str
    remote: str


@dataclass(frozen=True)
class FastForwardResult:
    """The checkout's head before and after ``fetch_and_fast_forward``."""

    branch: str
    before: str
    after: str
    updated: bool


# --- validation --------------------------------------------------------------

_MAX_REF_LENGTH = 255
#: ASCII control characters, space, and the characters ``git check-ref-format``
#: refuses anywhere in a ref name.
_REF_FORBIDDEN = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")
_REPOSITORY_RE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,99})/[A-Za-z0-9._][A-Za-z0-9._-]{0,99}$"
)
_FULL_SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_HEX_RE = re.compile(r"^[0-9a-f]{7,64}$")
_REV_SUFFIX_RE = re.compile(r"^(.*?)((?:[~^][0-9]*)*)$", re.DOTALL)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_URL_CREDENTIALS_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^/@\s]+@")


def validate_ref_name(name: object) -> str:
    """Return ``name`` if it is a safe git ref name, else raise.

    The rules are those of ``git check-ref-format`` (one-level names allowed),
    plus two of ours: no leading ``-``, so the name can never be read as an
    option, and a length limit. They are applied here, in Python, so that a
    refused name has reached no command at all.
    """

    def refuse(code: str, **attributes: Any) -> InvalidRefNameError:
        return InvalidRefNameError("ref-name", name, code, **attributes)

    if not isinstance(name, str) or not name:
        raise refuse("empty")
    if len(name) > _MAX_REF_LENGTH:
        raise refuse("too-long", limit=_MAX_REF_LENGTH)
    if name.startswith("-"):
        raise refuse("leading-dash")
    if _REF_FORBIDDEN.search(name):
        raise refuse("forbidden-character")
    if ".." in name or "@{" in name or name == "@":
        raise refuse("dot-sequence")
    if name.startswith("/") or name.endswith("/") or "//" in name:
        raise refuse("empty-component")
    if name.endswith("."):
        raise refuse("trailing-dot")
    for component in name.split("/"):
        if component.startswith(".") or component.endswith(".lock"):
            raise refuse("bad-component")
    return name


def validate_repository(name: object) -> str:
    """Return ``name`` if it is ``owner/repo`` of safe characters, else raise."""

    def refuse(code: str) -> InvalidRepositoryError:
        return InvalidRepositoryError("repository", name, code)

    if not isinstance(name, str) or not _REPOSITORY_RE.fullmatch(name):
        raise refuse("not-owner-repo")
    if name.split("/", 1)[1] in (".", ".."):
        raise refuse("directory-reference")
    return name


def _validate_rev(rev: object) -> str:
    """A revision to inspect: ``HEAD``, a commit id or a ref name, optionally
    followed by ``~n`` / ``^n`` steps."""
    if not isinstance(rev, str) or not rev:
        raise InvalidRefNameError("revision", rev, "empty")
    match = _REV_SUFFIX_RE.fullmatch(rev)
    base = match.group(1) if match else rev
    if base != "HEAD" and not _HEX_RE.fullmatch(base):
        validate_ref_name(base)
    return rev


def is_commit_id(value: object) -> bool:
    """Whether ``value`` is a full hexadecimal commit id (SHA-1 or SHA-256).

    The one grammar of a commit id: what a command is given, and what the
    resumed message names. Nothing else from a commit reaches a prompt: a
    full id cannot carry text written by whoever pushed.
    """
    return isinstance(value, str) and bool(_FULL_SHA_RE.fullmatch(value))


def _validate_commit_id(sha: object) -> str:
    if not is_commit_id(sha):
        raise InvalidValueError("commit-id", sha, "not-commit-id")
    assert isinstance(sha, str)
    return sha


def _validate_remote_url(url: object) -> str:
    if not isinstance(url, str) or not url:
        raise InvalidValueError("remote-url", url, "empty")
    if url.startswith("-"):
        raise InvalidValueError("remote-url", url, "leading-dash")
    if _CONTROL_RE.search(url):
        raise InvalidValueError("remote-url", url, "control-character")
    # `<helper>::<address>` runs a remote helper; `ext::` runs any command.
    if "::" in url:
        raise InvalidValueError("remote-url", url, "remote-helper")
    return url


def _validate_line(kind: str, value: object) -> str:
    """A value that becomes one line of a commit message: a second line could
    add a trailer of its own."""
    if not isinstance(value, str) or not value.strip():
        raise InvalidValueError(kind, value, "empty")
    if _CONTROL_RE.search(value):
        raise InvalidValueError(kind, value, "control-character")
    if value != value.strip():
        raise InvalidValueError(kind, value, "surrounding-space")
    return value


# --- running git -------------------------------------------------------------

#: Variables a git hook exports to its children. Inherited, they would point
#: `git -C <checkout>` at the hook's repository instead of the checkout.
_REPOSITORY_POINTERS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_COMMON_DIR",
    "GIT_PREFIX",
)


def _environment() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in _REPOSITORY_POINTERS}
    # A prompt for a credential would wait for the whole time limit.
    env["GIT_TERMINAL_PROMPT"] = "0"
    # Messages are parsed and reported; keep them in one language.
    env["LC_ALL"] = "C"
    # A read must stay a read: without this, `git status` rewrites the index to
    # refresh its cached file times, and `checkpoint show` changes no file.
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _reason(proc: subprocess.CompletedProcess) -> str:
    text = (proc.stderr or "").strip() or (proc.stdout or "").strip()
    # A remote URL may carry a token; the reason goes into logs and reports.
    text = _URL_CREDENTIALS_RE.sub(r"\1***@", text)
    return text[-1000:] if text else f"exit status {proc.returncode}"


def _run(
    checkout: Optional[Path],
    args: List[str],
    *,
    timeout: float = LOCAL_TIMEOUT,
    ok: Sequence[int] = (0,),
) -> subprocess.CompletedProcess:
    """Run one git command. The single place a command is started.

    ``ok`` lists the exit statuses that are answers rather than failures.
    """
    argv = ["git"] + (["-C", str(checkout)] if checkout is not None else []) + args
    command = args[0]
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_environment(),
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitTimeoutError(checkout, command, timeout) from exc
    except OSError as exc:
        raise GitCommandError(
            checkout, command, str(exc), code=COMMAND_NOT_RUN
        ) from exc
    if proc.returncode not in ok:
        raise GitCommandError(checkout, command, _reason(proc), proc.returncode)
    return proc


def _path(checkout: Checkout) -> Path:
    return checkout if isinstance(checkout, Path) else Path(checkout)


def _current_branch(checkout: Path) -> Optional[str]:
    proc = _run(checkout, ["symbolic-ref", "-q", "HEAD"], ok=(0, 1))
    ref = proc.stdout.strip()
    prefix = "refs/heads/"
    if proc.returncode != 0 or not ref.startswith(prefix):
        return None
    return ref[len(prefix) :]


def _require_branch(checkout: Path) -> str:
    branch = _current_branch(checkout)
    if branch is None:
        raise NotOnBranchError(checkout)
    return branch


def _resolve(checkout: Path, rev: str) -> Optional[str]:
    """The commit ``rev`` names, or ``None``. ``rev`` is ours or validated."""
    proc = _run(
        checkout,
        ["rev-parse", "-q", "--verify", "--end-of-options", rev + "^{commit}"],
        ok=(0, 1),
    )
    return proc.stdout.strip() or None if proc.returncode == 0 else None


def _pathspecs(checkout: Path, exclude: Sequence[MachineLocalPath]) -> List[str]:
    """The whole tree minus the exclusions that apply to this checkout.

    A literal entry is excluded with git's ``literal`` pathspec magic, so no
    character of a configured or listed name is read as a wildcard.
    """
    specs = [":(top)"]
    top: Optional[Path] = None
    for entry in exclude:
        entries: Sequence[MachineLocalPath] = (entry,)
        if entry.keep is not None:
            top = top or _top_level(checkout)
            entries = _children(top, entry)
        for one in entries:
            if one.untracked_only and _tracked_in_head(checkout, one.pattern):
                continue
            magic = "top,literal,exclude" if one.literal else "top,glob,exclude"
            specs.append(f":({magic}){one.pattern}")
    return specs


def _top_level(checkout: Path) -> Path:
    """The checkout's top directory, which every exclusion is relative to."""
    shown = _run(checkout, ["rev-parse", "--show-toplevel"]).stdout
    return Path(shown[:-1] if shown.endswith("\n") else shown)


def _children(top: Path, entry: MachineLocalPath) -> Tuple[MachineLocalPath, ...]:
    """One literal entry per name in the directory ``entry`` names, minus the
    names it keeps. Nothing for a directory that is absent, and nothing for a
    symbolic link: git records a link as one file and refuses a path beyond it.
    """
    directory = top / entry.pattern
    if directory.is_symlink():
        return ()
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return ()
    return tuple(
        MachineLocalPath(
            f"{entry.pattern}/{name}", entry.writer, entry.untracked_only, literal=True
        )
        for name in names
        if not any(fnmatch.fnmatchcase(name, kept) for kept in entry.keep or ())
    )


def _inside(top: str, path: Union[str, Path, None]) -> Optional[str]:
    """``path`` relative to the checkout whose real top directory is ``top``,
    or ``None`` when it is not in it. ``""`` is the top directory itself.

    Both sides are compared as real paths, so a path that reaches the checkout
    through a symbolic link is found, and one that leaves it through a link is
    not taken for a file of the checkout.
    """
    if path is None or not str(path):
        return None
    real = os.path.realpath(os.path.expanduser(str(path)))
    if real == top:
        return ""
    if not real.startswith(top.rstrip(os.sep) + os.sep):
        return None
    return Path(os.path.relpath(real, top)).as_posix()


def _glob_escaped(path: str) -> str:
    """``path`` for use inside a git glob pathspec: its own characters, never
    wildcards."""
    return re.sub(r"([*?\[\]\\])", r"\\\1", path)


def instance_paths(
    checkout: Checkout,
    config: Optional[Mapping[str, Any]] = None,
    *,
    config_path: Union[str, Path, None] = None,
) -> Tuple[MachineLocalPath, ...]:
    """The files of the acting instance that lie in ``checkout``, by where its
    configuration puts them. A checkpoint commit leaves them out as it leaves
    out :data:`MACHINE_LOCAL_PATHS`.

    The fixed list knows the default places. An operator can put the state
    root, the registry, the event log and the env file anywhere, and may keep
    the CLI config in the repository that is being worked; a repository that
    does not ignore those files would otherwise publish them. ``config`` is the
    CLI config document and ``config_path`` the file it was read from (the
    default: the one this process resolves). Each of these is an entry only
    when its real path is inside the checkout's real top directory:

    * the state root (``state.root``): everything directly in it except
      ``portable/``, and the half-written ``*.tmp`` files in ``portable/``.
      A root that *is* ``.the-loop`` in the checkout is left to the fixed list,
      which keeps the project's files there. A root that is the checkout's top
      directory names only the layout's own directories and files;
    * the session registry (``routing.registryDir``) and the event log
      (``eventLog.path``), when they are set apart from the state root;
    * the env file (``env.file``), which holds the daemon's secrets;
    * the CLI config file itself — unless the branch tracks it, which makes it
      the project's file.

    Every entry is a literal path, so no character of a configured name acts
    as a wildcard. Reads configuration and asks git for the top directory;
    changes nothing.
    """
    document: Mapping[str, Any] = config or {}
    top = os.path.realpath(_top_level(_path(checkout)))
    source = Path(config_path or cli_config.default_cli_config_path())
    found: List[MachineLocalPath] = []

    def literal(path: Union[str, Path, None], writer: str, **more: Any) -> None:
        inside = _inside(top, path)
        if inside:
            found.append(MachineLocalPath(inside, writer, literal=True, **more))

    layout = layout_from_config(dict(document))
    root = _inside(top, layout.root_path)
    if root == "":
        # The state root is the project's own top directory: only the names
        # the layout itself uses can be told from the project's files.
        for path in (
            layout.local_dir,
            Path(layout.event_log).parent,
            layout.channels_dir,
            layout.pidfile,
            layout.poll_pidfile,
            layout.poll_status,
            layout.self_diagnosis,
            layout.root_path / ".env",
        ):
            literal(path, "state.root")
    elif root and root != ".the-loop":
        found.append(
            MachineLocalPath(root, "state.root", literal=True, keep=("portable",))
        )
        found.append(
            MachineLocalPath(
                f"{_glob_escaped(root)}/portable/*.tmp", "state.py (atomic write)"
            )
        )
    routing = document.get("routing")
    if isinstance(routing, Mapping):
        literal(routing.get("registryDir"), "routing.registryDir")
    event_log = document.get("eventLog")
    if isinstance(event_log, Mapping):
        literal(event_log.get("path"), "eventLog.path")
    literal(cli_config.resolve_env_file(document, source), "env.file")
    literal(source, "the CLI config", untracked_only=True)
    return tuple(found)


def exclusions(
    checkout: Checkout,
    config: Optional[Mapping[str, Any]] = None,
    *,
    config_path: Union[str, Path, None] = None,
) -> Tuple[MachineLocalPath, ...]:
    """Everything a checkpoint of ``checkout`` leaves out on the instance that
    ``config`` describes: the fixed list and :func:`instance_paths`."""
    return MACHINE_LOCAL_PATHS + instance_paths(
        checkout, config, config_path=config_path
    )


def _tracked_in_head(checkout: Path, path: str) -> bool:
    # Asked of the head commit, not the index: a stray `git add` of the-loop's
    # own file must not turn it into the project's work.
    proc = _run(
        checkout, ["cat-file", "-e", "--end-of-options", f"HEAD:{path}"], ok=(0, 1, 128)
    )
    return proc.returncode == 0


def _changes(checkout: Path, pathspecs: List[str]) -> Tuple[bool, Tuple[str, ...]]:
    """(a tracked file is changed, the untracked files git does not ignore)."""
    proc = _run(
        checkout,
        ["status", "--porcelain=v1", "-z", "--untracked-files=all", "--"] + pathspecs,
    )
    tracked = False
    untracked: List[str] = []
    fields = iter(proc.stdout.split("\0"))
    for field in fields:
        if len(field) < 4:
            continue
        code, path = field[:2], field[3:]
        if code == "??":
            untracked.append(path)
            continue
        tracked = True
        if "R" in code or "C" in code:
            next(fields, None)  # the path it was renamed or copied from
    return tracked, tuple(sorted(untracked))


def _no_commit(checkout: Path, command: str, branch: str) -> GitCommandError:
    return GitCommandError(
        checkout,
        command,
        f"branch {branch} has no commit",
        code=COMMAND_NO_COMMIT,
        branch=branch,
    )


# --- reading -----------------------------------------------------------------

_ORIGIN_PATH_RE = re.compile(r"[:/]([^/:\s]+/[^/:\s]+?)(?:\.git)?/?$")


def origin_repository(checkout: Checkout, *, remote: str = "origin") -> str:
    """``<owner>/<repo>`` from the URL of the checkout's ``remote``, or ``""``.

    For a checkout whose work item names no repository (a Jira ticket). Reads
    git's configuration and contacts nothing. Every doubt is ``""``: no such
    directory, no such remote, or a URL whose path is not a repository name.
    """
    try:
        validate_ref_name(remote)
        proc = _run(
            _path(checkout),
            ["config", "--get", f"remote.{remote}.url"],
            ok=(0, 1, 128),
        )
    except CheckpointGitError:
        return ""
    match = _ORIGIN_PATH_RE.search(proc.stdout.strip()) if not proc.returncode else None
    if match is None:
        return ""
    try:
        return validate_repository(match.group(1))
    except CheckpointGitError:
        return ""


_SYMREF_HEAD = re.compile(r"^ref: refs/heads/(\S+)\tHEAD$", re.MULTILINE)


def default_branch(
    checkout: Checkout, *, remote: str = "origin", timeout: float = NETWORK_TIMEOUT
) -> Optional[str]:
    """The default branch of ``remote``; ``None`` when nobody can say.

    Read from the remote's ``HEAD`` as this checkout recorded it
    (``refs/remotes/<remote>/HEAD``, which a clone writes), and nothing is
    contacted then. A checkout that holds none — one made with ``git init`` and
    ``git remote add``, or whose record was deleted — asks the remote itself
    (``git ls-remote --symref <remote> HEAD``, within ``timeout``).

    Never a guess: a caller that must keep work off the default branch cannot
    do so on the assumption that it is called ``main``. ``None`` is the answer
    when the remote does not say either, and the caller fails closed on it.
    """
    validate_ref_name(remote)
    path = _path(checkout)
    prefix = f"refs/remotes/{remote}/"
    proc = _run(path, ["symbolic-ref", "-q", prefix + "HEAD"], ok=(0, 1, 128))
    ref = proc.stdout.strip()
    if proc.returncode == 0 and ref.startswith(prefix) and ref != prefix + "HEAD":
        return ref[len(prefix) :]
    try:
        asked = _run(path, ["ls-remote", "--symref", remote, "HEAD"], timeout=timeout)
    except CheckpointGitError:
        # Unreachable, timed out, or no such remote: the answer is "unknown".
        return None
    match = _SYMREF_HEAD.search(asked.stdout)
    if match is None:
        return None
    try:
        return validate_ref_name(match.group(1))
    except InvalidValueError:
        return None


def local_branch_unpushed(
    repository: Checkout,
    branch: str,
    *,
    remote: str = "origin",
    timeout: float = NETWORK_TIMEOUT,
) -> int:
    """How many commits the LOCAL branch ``branch`` of ``repository`` has that
    the remote branch lacks; ``0`` when the repository has no such local branch.

    Asked before a worktree is built on ``branch``: building one moves the local
    branch to the remote head, which would drop those commits. Fetches
    the remote branch, so the answer is about the remote as it is now; a remote
    without the branch raises.
    """
    validate_ref_name(branch)
    validate_ref_name(remote)
    path = _path(repository)
    local = _resolve(path, f"refs/heads/{branch}")
    if local is None:
        return 0
    remote_ref = f"refs/remotes/{remote}/{branch}"
    _run(
        path,
        ["fetch", "--no-tags", "--", remote, f"+refs/heads/{branch}:{remote_ref}"],
        timeout=timeout,
    )
    target = _resolve(path, remote_ref)
    if target is None:
        raise GitCommandError(
            path,
            "fetch",
            f"{remote} has no branch {branch}",
            code=COMMAND_REMOTE_BRANCH_MISSING,
            remote=remote,
            branch=branch,
        )
    count = _run(
        path, ["rev-list", "--count", "--end-of-options", f"{target}..{local}"]
    ).stdout.strip()
    return int(count or 0)


def is_checkpoint_commit(
    checkout: Checkout, rev: str = "HEAD", *, timeout: float = LOCAL_TIMEOUT
) -> bool:
    """Whether ``rev`` is a checkpoint commit: it carries the checkpoint trailer.

    Git's own trailer parser decides, so text that merely looks like the
    trailer elsewhere in the message does not count, and the subject's wording
    never does.
    """
    _validate_rev(rev)
    proc = _run(
        _path(checkout),
        [
            "log",
            "-1",
            f"--format=%(trailers:key={CHECKPOINT_TRAILER},valueonly)",
            "--end-of-options",
            rev,
            "--",
        ],
        timeout=timeout,
    )
    return bool(proc.stdout.strip())


def status(
    checkout: Checkout,
    *,
    remote: str = "origin",
    exclude: Sequence[MachineLocalPath] = MACHINE_LOCAL_PATHS,
) -> CheckoutStatus:
    """Describe a checkout without changing it and without contacting the remote.

    The-loop's own machine-local files (``exclude``) are not counted as changes.
    """
    validate_ref_name(remote)
    path = _path(checkout)
    branch = _current_branch(path)
    head = _resolve(path, "HEAD")
    tracked, untracked = _changes(path, _pathspecs(path, exclude))
    remote_head = ahead = behind = None
    if branch is not None and head is not None:
        remote_ref = f"refs/remotes/{remote}/{branch}"
        remote_head = _resolve(path, remote_ref)
        if remote_head is not None:
            counts = _run(
                path,
                [
                    "rev-list",
                    "--left-right",
                    "--count",
                    "--end-of-options",
                    f"{head}...{remote_head}",
                ],
            ).stdout.split()
            ahead, behind = int(counts[0]), int(counts[1])
    return CheckoutStatus(
        branch=branch,
        head=head,
        tracked_changes=tracked,
        untracked=untracked,
        remote_head=remote_head,
        ahead=ahead,
        behind=behind,
        head_is_checkpoint=head is not None and is_checkpoint_commit(path, head),
    )


def changed_since_push(
    checkout: Checkout,
    pushed_sha: str,
    *,
    exclude: Sequence[MachineLocalPath] = MACHINE_LOCAL_PATHS,
) -> bool:
    """Whether the checkout moved on after ``pushed_sha`` was pushed.

    True when it holds changes a checkpoint commit would record, or when the
    head is no longer ``pushed_sha`` — a harness that wrote or committed after
    the turn wait ran out.
    """
    _validate_commit_id(pushed_sha)
    path = _path(checkout)
    if _resolve(path, "HEAD") != pushed_sha:
        return True
    tracked, untracked = _changes(path, _pathspecs(path, exclude))
    return tracked or bool(untracked)


def remote_branch_exists(
    source: Checkout,
    branch: str,
    *,
    remote: str = "origin",
    timeout: float = NETWORK_TIMEOUT,
) -> bool:
    """Whether ``branch`` exists on the remote. Only asks; creates nothing.

    ``source`` is a checkout when it is a :class:`~pathlib.Path` (its
    ``remote`` is asked) and a remote URL when it is a ``str``. A remote that
    cannot be read raises; it is never taken for "no such branch" (abuse
    case 3 fails closed).
    """
    validate_ref_name(branch)
    ref = f"refs/heads/{branch}"
    if isinstance(source, Path):
        validate_ref_name(remote)
        proc = _run(
            source, ["ls-remote", "--heads", "--", remote, ref], timeout=timeout
        )
    else:
        url = _validate_remote_url(source)
        proc = _run(None, ["ls-remote", "--heads", "--", url, ref], timeout=timeout)
    # The pattern also matches a ref that merely ends with it; compare in full.
    return any(
        line.split("\t", 1)[-1].strip() == ref for line in proc.stdout.splitlines()
    )


# --- writing -----------------------------------------------------------------


def checkpoint_commit(
    checkout: Checkout,
    *,
    work_item_ref: str,
    instance: str,
    message_subject: str,
    exclude: Sequence[MachineLocalPath] = MACHINE_LOCAL_PATHS,
    timeout: float = LOCAL_TIMEOUT,
) -> Optional[CommitResult]:
    """Record the checkout's unfinished work in one commit on its branch.

    The commit holds every tracked change and every untracked file git does
    not ignore, minus ``exclude``. It is an ordinary commit by the
    operator's configured git identity, with ``message_subject`` as its
    subject and the two trailers. Returns ``None`` and creates nothing when
    there is nothing to record. Raises :class:`NotOnBranchError` on a
    detached HEAD.

    The repository's commit hooks are skipped, always: a checkpoint holds
    unfinished work, which those hooks (lint, tests, message format) exist to
    refuse.
    """
    _validate_line("commit-subject", message_subject)
    _validate_line("work-item-ref", work_item_ref)
    if not isinstance(instance, str) or not INSTANCE_NAME_RE.fullmatch(instance):
        raise InvalidValueError("instance-name", instance, "not-instance-name")
    path = _path(checkout)
    branch = _require_branch(path)
    pathspecs = _pathspecs(path, exclude)
    tracked, untracked = _changes(path, pathspecs)
    if not tracked and not untracked:
        return None
    _run(path, ["add", "--all", "--"] + pathspecs, timeout=timeout)
    # Listed again: a file the-loop wrote into one of its directories while
    # the files were being added is then named, and stays out of the commit.
    pathspecs = _pathspecs(path, exclude)
    # Read from the index rather than from the listing above, so the result
    # names what the commit really adds even if a file appeared in between.
    added = _run(
        path,
        ["diff", "--cached", "--name-only", "--no-renames", "--diff-filter=A", "-z"]
        + ["--"]
        + pathspecs,
        timeout=timeout,
    ).stdout
    trailers = f"{CHECKPOINT_TRAILER}: {work_item_ref}\n{INSTANCE_TRAILER}: {instance}"
    # The pathspecs make this a commit of exactly those paths: an excluded
    # file that somebody staged stays out of it.
    _run(
        path,
        ["commit", "--quiet", "--no-verify"]
        + ["-m", message_subject, "-m", trailers, "--"]
        + pathspecs,
        timeout=timeout,
    )
    sha = _resolve(path, "HEAD")
    if sha is None:  # pragma: no cover - git committed, so HEAD resolves
        raise GitCommandError(
            path, "commit", "no head commit after the commit", code=COMMAND_NO_COMMIT
        )
    return CommitResult(
        sha=sha,
        branch=branch,
        untracked_added=tuple(sorted(p for p in added.split("\0") if p)),
    )


def push(
    checkout: Checkout,
    *,
    remote: str = "origin",
    timeout: float = NETWORK_TIMEOUT,
) -> PushResult:
    """Push the current branch to the same-named branch on ``remote``.

    Everything the remote lacks goes with it, including commits the agent made
    and never pushed. The push is never forced: when the remote
    refuses it, :class:`PushRejectedError` carries git's reason and both sides
    are as they were. The repository's push hooks are skipped, for the reason
    its commit hooks are (:func:`checkpoint_commit`).
    """
    validate_ref_name(remote)
    path = _path(checkout)
    branch = _require_branch(path)
    validate_ref_name(branch)
    sha = _resolve(path, "HEAD")
    if sha is None:
        raise _no_commit(path, "push", branch)
    ref = f"refs/heads/{branch}"
    proc = _run(
        path,
        # No leading '+' on the refspec: this is what keeps the push unforced.
        ["push", "--porcelain", "--no-verify", "--", remote, f"{ref}:{ref}"],
        timeout=timeout,
        ok=(0, 1, 128),
    )
    if proc.returncode == 0:
        return PushResult(branch=branch, sha=sha, remote=remote)
    for line in proc.stdout.splitlines():
        if line.startswith("!"):
            summary = line.split("\t")[-1].strip() or "rejected"
            raise PushRejectedError(path, branch, summary)
    raise GitCommandError(path, "push", _reason(proc), proc.returncode)


def fetch_and_fast_forward(
    checkout: Checkout,
    branch: str,
    *,
    remote: str = "origin",
    timeout: float = NETWORK_TIMEOUT,
    exclude: Sequence[MachineLocalPath] = MACHINE_LOCAL_PATHS,
) -> FastForwardResult:
    """Bring a checkout that is on ``branch`` up to the remote branch.

    The local branch only ever moves forward. If the checkout holds commits or
    changes the remote branch lacks, :class:`LocalWorkWouldBeLostError` names
    it and the checkout is left exactly as it was.
    """
    validate_ref_name(branch)
    validate_ref_name(remote)
    path = _path(checkout)
    current = _require_branch(path)
    if current != branch:
        raise WrongBranchError(path, branch, current)
    before = _resolve(path, "HEAD")
    if before is None:
        raise _no_commit(path, "fetch", branch)
    tracked, untracked = _changes(path, _pathspecs(path, exclude))
    if tracked or untracked:
        raise LocalWorkWouldBeLostError(
            path, branch, "it has changes that are not committed"
        )
    remote_ref = f"refs/remotes/{remote}/{branch}"
    # The '+' lets this checkout's *record* of the remote branch follow it
    # wherever it went; the local branch is moved below, forward only.
    _run(
        path,
        ["fetch", "--no-tags", "--", remote, f"+refs/heads/{branch}:{remote_ref}"],
        timeout=timeout,
    )
    target = _resolve(path, remote_ref)
    if target is None:
        raise GitCommandError(
            path,
            "fetch",
            f"{remote} has no branch {branch}",
            code=COMMAND_REMOTE_BRANCH_MISSING,
            remote=remote,
            branch=branch,
        )
    if target == before:
        return FastForwardResult(branch, before, before, updated=False)
    unpushed = int(
        _run(
            path,
            ["rev-list", "--count", "--end-of-options", f"{target}..{before}"],
        ).stdout.strip()
        or 0
    )
    if unpushed:
        raise LocalWorkWouldBeLostError(
            path, branch, f"it has {unpushed} commit(s) that {remote} lacks"
        )
    _run(path, ["merge", "--quiet", "--ff-only", "--end-of-options", target])
    return FastForwardResult(branch, before, target, updated=True)
