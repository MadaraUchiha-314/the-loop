"""Clone-and-worktree workspace for webhook/poll-spawned sessions (issue-76).

The CLI daemon runs independent of any one repo, but the harness it spawns
needs a checkout of the repo an event concerns. This module owns that checkout,
in one of two configurable **strategies** (``routing.workspace.strategy``,
decision-034):

* ``worktree`` (default) — one **clone per repo** under
  ``<root>/<host>/<owner>/<repo>`` (kept fresh with ``git fetch``, never worked
  in directly), plus one **git worktree per work item** under
  ``<root>/.worktrees/<host>/<owner>/<repo>/<slug>``. N concurrent work items on
  one repo share objects instead of paying for N full clones; the checkout tree
  ``<host>/<owner>/<repo>`` stays a clean mirror of the remote.
* ``clone`` — one **folder per work item** under ``<root>/.work-items/<slug>/``,
  into which each repo the work item touches is cloned at
  ``<root>/.work-items/<slug>/<host>/<owner>/<repo>``. No shared clone, no
  cross-repo worktree bookkeeping: a work item that spans several repos is one
  self-contained directory, and cleanup is a single ``rmtree`` of that folder.
  Costs a full clone per work item — the trade the operator opts into.

Both strategies key runtime state off the work-item slug and clean it up when
the work item's PR is merged/closed.

Git-only and provider-neutral: it shells out to ``git`` (the one native dep,
verified by ``is_available``) and derives the clone URL/host from the webhook
payload, falling back to a configured default host so the poller's leaner
``full_name``-only payloads work too. Auth is the operator's own git
credentials (e.g. ``gh auth setup-git`` for GitHub) — the workspace never
handles secrets.
"""

from __future__ import annotations

import errno
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional

from . import runlock

logger = logging.getLogger("the-loop.workspace")

__all__ = [
    "RepoTarget",
    "Workspace",
    "WorkspaceError",
    "repo_target_from_payload",
]

# A path component we are willing to derive from remote-controlled data
# (owner/repo/host). Anything with a slash, ``..`` or leading dot is rejected so
# a hostile payload can never escape the workspace root via the layout.
_SAFE_COMPONENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class WorkspaceError(Exception):
    """A clone/worktree git operation failed (spawn should fail + retry)."""


def _safe_component(value: str, kind: str) -> str:
    """Validate one host/owner/repo path segment (path-traversal guard)."""
    value = (value or "").strip()
    if value.endswith(".git"):
        value = value[: -len(".git")]
    if not _SAFE_COMPONENT_RE.match(value) or value in {".", ".."}:
        raise WorkspaceError(f"unsafe {kind} path component {value!r}")
    return value


def _host_from_url(url: str, default_host: str) -> str:
    """Pull the host out of a repo ``html_url``/``clone_url``, else the default."""
    match = re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*://(?:[^@/]+@)?([^/:]+)", url or "")
    return match.group(1) if match else default_host


@dataclass(frozen=True)
class RepoTarget:
    """The repo an event concerns, resolved to a filesystem layout + clone URL."""

    host: str
    owner: str
    repo: str
    clone_url: str

    @property
    def rel_path(self) -> Path:
        return Path(self.host) / self.owner / self.repo


def repo_target_from_payload(
    payload: dict,
    *,
    protocol: str = "https",
    default_host: str = "github.com",
) -> Optional[RepoTarget]:
    """Resolve a :class:`RepoTarget` from a (webhook or synthesised) payload.

    Uses the rich fields a real webhook carries (``clone_url``/``ssh_url``/
    ``html_url``) when present, and otherwise reconstructs them from
    ``full_name`` + ``default_host`` so the poller's ``full_name``-only payloads
    still resolve. Returns ``None`` when the payload names no repository.
    """
    repo = (payload or {}).get("repository") or {}
    full_name = repo.get("full_name") or ""
    owner, sep, name = full_name.partition("/")
    if not sep or not owner or not name:
        return None
    host = _safe_component(
        _host_from_url(repo.get("html_url") or "", default_host), "host"
    )
    owner = _safe_component(owner, "owner")
    name = _safe_component(name, "repo")
    if protocol == "ssh":
        clone_url = repo.get("ssh_url") or f"git@{host}:{owner}/{name}.git"
    else:
        clone_url = repo.get("clone_url") or f"https://{host}/{owner}/{name}.git"
    return RepoTarget(host=host, owner=owner, repo=name, clone_url=clone_url)


#: One thread lock per clone lock file, in front of its ``flock``.
_CLONE_LOCKS: Dict[str, threading.Lock] = {}
_CLONE_LOCKS_GUARD = threading.Lock()


class Workspace:
    """Provision per-work-item checkouts under ``root`` (worktree or clone)."""

    def __init__(self, root, *, strategy: str = "worktree", git_binary: str = "git"):
        self.root = Path(root).expanduser()
        self.strategy = strategy if strategy in ("worktree", "clone") else "worktree"
        self.git = git_binary

    # -- layout -----------------------------------------------------------------

    def repo_dir(self, target: RepoTarget) -> Path:
        """The primary shared clone (worktree strategy): ``<root>/<host>/<owner>/<repo>``."""
        return self.root / target.rel_path

    def worktree_dir(self, target: RepoTarget, slug: str) -> Path:
        """A work item's worktree, quarantined under ``<root>/.worktrees/…``."""
        return (
            self.root / ".worktrees" / target.rel_path / _safe_component(slug, "slug")
        )

    def workitem_dir(self, slug: str) -> Path:
        """A work item's own folder (clone strategy): ``<root>/.work-items/<slug>``."""
        return self.root / ".work-items" / _safe_component(slug, "slug")

    def clone_dir(self, target: RepoTarget, slug: str) -> Path:
        """A repo cloned inside a work item's folder (clone strategy)."""
        return self.workitem_dir(slug) / target.rel_path

    def is_available(self) -> bool:
        return shutil.which(self.git) is not None

    # -- git plumbing -----------------------------------------------------------

    def _git(
        self,
        args: List[str],
        *,
        cwd: Optional[Path] = None,
        timeout: Optional[float] = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess:
        if not self.is_available():
            raise WorkspaceError(
                f"git binary {self.git!r} not found on PATH; install git or point "
                "the workspace at the right binary"
            )
        cmd = [self.git] + args
        logger.debug("running %s (cwd=%s)", " ".join(cmd[:5]) + " …", cwd)
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd) if cwd else None,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise WorkspaceError(f"git {args[0]} timed out after {timeout}s") from exc
        except OSError as exc:
            raise WorkspaceError(f"could not run git: {exc}") from exc
        if check and proc.returncode != 0:
            raise WorkspaceError(
                f"git {args[0]} exited {proc.returncode}: "
                f"{proc.stderr.strip() or proc.stdout.strip()}"
            )
        return proc

    def _is_clone(self, repo_dir: Path) -> bool:
        return (repo_dir / ".git").exists()

    # -- strategy dispatch ------------------------------------------------------

    def prepare(
        self,
        target: RepoTarget,
        slug: str,
        *,
        branch: Optional[str] = None,
        require_branch: bool = False,
        timeout: Optional[float] = None,
    ) -> Path:
        """Provide a ready checkout for one work item, per the configured strategy.

        Returns the directory the session should run in. Raises
        :class:`WorkspaceError` on a git failure so the caller can fail+retry.

        ``require_branch`` (issue-258) makes a *checkout on the wrong branch* a
        failure rather than a degradation. Both strategies otherwise swallow a
        failed branch checkout and hand back the default branch, which is the
        right call for a pull request whose head origin has not seen yet — and
        the wrong one for a caller that only wants the tree **because** it is
        that pull request's. See :meth:`ensure_worktree`.
        """
        if self.strategy == "clone":
            return self.ensure_workitem_clone(
                target,
                slug,
                branch=branch,
                require_branch=require_branch,
                timeout=timeout,
            )
        return self.ensure_worktree(
            target,
            slug,
            branch=branch,
            require_branch=require_branch,
            timeout=timeout,
        )

    def cleanup(
        self, target: RepoTarget, slug: str, *, timeout: Optional[float] = None
    ) -> bool:
        """Remove a work item's runtime checkout (best-effort). True if it existed.

        ``worktree``: unregister+delete the worktree, keep the shared clone.
        ``clone``: delete the whole per-work-item folder (every repo it cloned).
        """
        if self.strategy == "clone":
            return self.remove_workitem_clone(slug)
        return self.remove_worktree(target, slug, timeout=timeout)

    # -- clone / worktree lifecycle ---------------------------------------------

    def _under_root(self, dest: Path) -> Path:
        """``dest`` relative to the root; refuses a path that leaves it."""
        try:
            rel = dest.relative_to(self.root)
        except ValueError:
            rel = None
        if rel is None or ".." in rel.parts or not rel.parts:
            raise WorkspaceError(f"clone destination {dest} is outside {self.root}")
        # A symlinked parent passes the lexical check and still leads elsewhere.
        root = self.root.resolve()
        for path in (
            dest,
            self.root / ".locks" / rel,
            self.root / ".clone-staging" / rel,
        ):
            if not path.resolve().is_relative_to(root):
                raise WorkspaceError(f"{path} resolves outside {self.root}")
        return rel

    @contextmanager
    def _locked(self, dest: Path, *, timeout: Optional[float] = None) -> Iterator[None]:
        """Hold ``dest``'s clone lock for the body of the ``with``.

        One caller at a time may check, clone, repair or fetch one destination:
        concurrent ``git clone`` runs into one directory abort and leave it
        half-built. An ``flock`` on ``<root>/.locks/<dest>.lock`` excludes other
        processes and is dropped by the kernel when its holder dies; the thread
        lock in front covers a platform without ``flock``. ``timeout`` bounds the
        wait (``None`` waits, as the git commands themselves then do).
        """
        rel = self._under_root(dest)
        path = self.root / ".locks" / rel.parent / f"{rel.name}.lock"
        with _CLONE_LOCKS_GUARD:
            thread_lock = _CLONE_LOCKS.setdefault(str(path), threading.Lock())
        deadline = None if timeout is None else time.monotonic() + timeout
        busy = WorkspaceError(f"clone lock {path} still held after {timeout}s")
        if not thread_lock.acquire(timeout=-1 if timeout is None else timeout):
            raise busy
        fd = None
        try:
            if runlock.HAVE_FLOCK:
                path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(str(path), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
                while True:  # flock has no timed wait
                    try:
                        runlock.fcntl.flock(
                            fd, runlock.fcntl.LOCK_EX | runlock.fcntl.LOCK_NB
                        )
                        break
                    except OSError as exc:
                        if exc.errno not in (errno.EACCES, errno.EAGAIN):
                            raise
                    if deadline is not None and time.monotonic() >= deadline:
                        raise busy
                    time.sleep(0.05)
            yield
        finally:
            if fd is not None:
                os.close(fd)  # releases the flock
            thread_lock.release()

    def _clone_staged(
        self, clone_url: str, dest: Path, *, timeout: Optional[float] = None
    ) -> None:
        """Clone into a staging directory, then rename it to ``dest``.

        The caller holds ``dest``'s lock. The rename is the commit point, so a
        clone that fails or is killed never sits at the real path. Each attempt
        clones into a directory of its own: the lock dies with this process but
        its ``git clone`` may not, and an orphan must not share a directory
        with the next attempt.
        """
        holder = self.root / ".clone-staging" / self._under_root(dest)
        shutil.rmtree(holder, ignore_errors=True)  # left by a dead process
        staging = holder / f"{os.getpid()}-{time.monotonic_ns()}"
        holder.mkdir(parents=True, exist_ok=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._git(["clone", clone_url, str(staging)], timeout=timeout)
            os.rename(staging, dest)
        finally:
            shutil.rmtree(holder, ignore_errors=True)

    def _head_resolves(self, dest: Path, *, timeout: Optional[float] = None) -> bool:
        proc = self._git(
            ["rev-parse", "--verify", "--quiet", "HEAD^{commit}"],
            cwd=dest,
            timeout=timeout,
            check=False,
        )
        return proc.returncode == 0

    def _repair(self, dest: Path, *, timeout: Optional[float] = None) -> None:
        """Give a half-built clone a HEAD that resolves, in place.

        An aborted ``git clone`` leaves ``.git`` with HEAD at a placeholder. The
        clone is never deleted: worktrees keep their git data inside its
        ``.git``. HEAD is detached, because a worktree may hold the default
        branch. Raises :class:`WorkspaceError`, leaving HEAD and every worktree
        as they were, when origin cannot be reached. The caller holds ``dest``'s lock.
        """
        self._git(["fetch", "--prune", "origin"], cwd=dest, timeout=timeout)
        refs = self._git(
            ["for-each-ref", "--count=1", "refs/remotes/origin"],
            cwd=dest,
            timeout=timeout,
        )
        if not refs.stdout.strip():
            return  # an origin with no commits: nothing to point HEAD at
        self._git(
            ["remote", "set-head", "origin", "--auto"],
            cwd=dest,
            timeout=timeout,
            check=False,
        )
        base = f"origin/{self.default_branch(dest, timeout=timeout)}"
        self._git(["checkout", "--detach", base], cwd=dest, timeout=timeout)
        logger.warning("repaired half-built clone %s (HEAD detached at %s)", dest, base)

    def _ensure_repo(
        self,
        clone_url: str,
        dest: Path,
        *,
        repair: bool = False,
        timeout: Optional[float] = None,
    ) -> bool:
        """Clone ``clone_url`` at ``dest`` if absent, else best-effort ``fetch``.

        True when this call made the clone. Runs under ``dest``'s lock.
        ``repair`` is for a clone nobody works in: there a HEAD that does not
        resolve can only be an aborted clone. In a session's own clone it may
        be the session's unborn branch, which must be left alone.
        """
        with self._locked(dest, timeout=timeout):
            if not self._is_clone(dest):
                logger.info("cloning %s -> %s", clone_url, dest)
                self._clone_staged(clone_url, dest, timeout=timeout)
                return True
            if repair and not self._head_resolves(dest, timeout=timeout):
                self._repair(dest, timeout=timeout)
                return False
            try:  # a stale mirror is fine; a network blip must not block dispatch
                self._git(["fetch", "--prune", "origin"], cwd=dest, timeout=timeout)
            except WorkspaceError as exc:
                logger.warning("fetch of %s failed (using cached clone): %s", dest, exc)
            return False

    def ensure_clone(
        self, target: RepoTarget, *, timeout: Optional[float] = None
    ) -> Path:
        """Clone ``target`` if absent, else best-effort ``fetch``; return its dir."""
        repo_dir = self.repo_dir(target)
        self._ensure_repo(target.clone_url, repo_dir, repair=True, timeout=timeout)
        return repo_dir

    def default_branch(self, repo_dir: Path, *, timeout: Optional[float] = None) -> str:
        """The clone's default branch (from ``origin/HEAD``), falling back to main."""
        try:
            proc = self._git(
                ["rev-parse", "--abbrev-ref", "origin/HEAD"],
                cwd=repo_dir,
                timeout=timeout,
                check=False,
            )
            ref = proc.stdout.strip()  # e.g. "origin/main"
            if proc.returncode == 0 and "/" in ref:
                return ref.split("/", 1)[1]
        except WorkspaceError:
            pass
        return "main"

    def ensure_worktree(
        self,
        target: RepoTarget,
        slug: str,
        *,
        branch: Optional[str] = None,
        require_branch: bool = False,
        timeout: Optional[float] = None,
    ) -> Path:
        """Return a ready worktree for one work item, cloning the repo if needed.

        With ``branch`` (a PR head ref), the worktree checks out that branch
        (fetched from origin). Without one (a fresh issue), it starts detached at
        the default branch's tip — the primary clone keeps that branch checked
        out, so a shared branch would otherwise be rejected — and the harness
        creates its own feature branch inside.

        ``require_branch`` (issue-258) turns the branch fallback into a raise.
        The fallback is right for a pull request whose head ref origin does not
        have yet: a tree in the right repository beats no session. It is wrong
        for a **same-repository** pull request under ``sessionPerPr: always``,
        where the work item's own session already holds that branch in a sibling
        worktree of this very clone — so ``git worktree add -B`` fails *by
        construction*, and the fallback would hand the endpoint a distinct path
        holding the default branch. A distinct path passes the caller's
        shared-tree guard, so the-loop would announce a session for pull request
        #N sitting on code that is not pull request #N's. Two worktrees of one
        clone cannot hold one branch; that is git, and the honest answer is to
        decline (or to run ``strategy: clone``, where the endpoint's clone is
        independent).
        """
        repo_dir = self.ensure_clone(target, timeout=timeout)
        worktree = self.worktree_dir(target, slug)
        if (worktree / ".git").exists():
            return worktree  # already prepared (restart / redelivery)
        worktree.parent.mkdir(parents=True, exist_ok=True)
        if branch:
            try:
                self._git(["fetch", "origin", branch], cwd=repo_dir, timeout=timeout)
                self._git(
                    [
                        "worktree",
                        "add",
                        "-B",
                        branch,
                        str(worktree),
                        f"origin/{branch}",
                    ],
                    cwd=repo_dir,
                    timeout=timeout,
                )
                return worktree
            except WorkspaceError as exc:
                # A PR head that origin doesn't have yet (or a fork ref) — don't
                # fail the spawn; fall back to a detached default-branch worktree.
                if require_branch:
                    raise WorkspaceError(
                        f"no worktree on branch {branch!r} for {slug}: {exc}"
                    ) from exc
                logger.warning(
                    "worktree on branch %r failed (%s); using detached default branch",
                    branch,
                    exc,
                )
        base = f"origin/{self.default_branch(repo_dir, timeout=timeout)}"
        self._git(
            ["worktree", "add", "--detach", str(worktree), base],
            cwd=repo_dir,
            timeout=timeout,
        )
        return worktree

    def remove_worktree(
        self, target: RepoTarget, slug: str, *, timeout: Optional[float] = None
    ) -> bool:
        """Remove a work item's worktree (best-effort). Returns True if it existed.

        Called on PR merge/close cleanup: unregister the worktree from git and
        delete its directory. The primary clone and any local branch are left
        untouched — cleanup is cheap and non-destructive by design.
        """
        repo_dir = self.repo_dir(target)
        worktree = self.worktree_dir(target, slug)
        existed = worktree.exists()
        if self._is_clone(repo_dir):
            try:
                self._git(
                    ["worktree", "remove", "--force", str(worktree)],
                    cwd=repo_dir,
                    timeout=timeout,
                    check=False,
                )
                self._git(
                    ["worktree", "prune"], cwd=repo_dir, timeout=timeout, check=False
                )
            except WorkspaceError as exc:  # never raise during cleanup
                logger.warning(
                    "worktree cleanup for %s hit git error: %s", worktree, exc
                )
        if worktree.exists():  # ensure the dir is gone even if git left it
            shutil.rmtree(worktree, ignore_errors=True)
            existed = True
        return existed

    def ensure_workitem_clone(
        self,
        target: RepoTarget,
        slug: str,
        *,
        branch: Optional[str] = None,
        require_branch: bool = False,
        timeout: Optional[float] = None,
    ) -> Path:
        """Clone ``target`` into the work item's own folder (clone strategy).

        Independent full clone (no shared object store), so — unlike a worktree —
        the default branch can be checked out directly and a PR head branch is
        checked out in place. Idempotent: an existing clone is reused (fetched).

        Being independent is also why this strategy is the one that serves
        ``sessionPerPr: always``: no sibling worktree holds the branch, so a
        same-repository pull request's endpoint really can sit on its own code.
        ``require_branch`` (issue-258) is honoured here too, for the case that
        remains — a head ref origin does not have.
        """
        dest = self.clone_dir(target, slug)
        if not self._ensure_repo(target.clone_url, dest, timeout=timeout):
            return dest  # reused: fetched
        if branch:
            try:
                self._git(["fetch", "origin", branch], cwd=dest, timeout=timeout)
                self._git(
                    ["checkout", "-B", branch, f"origin/{branch}"],
                    cwd=dest,
                    timeout=timeout,
                )
            except WorkspaceError as exc:
                # PR head origin doesn't have yet (or a fork ref) — keep the
                # default branch the clone already checked out; don't fail spawn.
                if require_branch:
                    raise WorkspaceError(
                        f"no clone on branch {branch!r} for {slug}: {exc}"
                    ) from exc
                logger.warning(
                    "checkout of branch %r failed (%s); staying on default branch",
                    branch,
                    exc,
                )
        return dest

    def remove_workitem_clone(self, slug: str) -> bool:
        """Delete a work item's whole folder — every repo it cloned (clone strategy)."""
        folder = self.workitem_dir(slug)
        if not folder.exists():
            return False
        shutil.rmtree(folder, ignore_errors=True)
        return True
