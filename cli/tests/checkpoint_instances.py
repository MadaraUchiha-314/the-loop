"""Instances of the-loop side by side, for the checkpoint tests (issue-566).

``checkpoint save`` on one machine and ``checkpoint resume`` on another share two
things only: the ticket and the git remote. :func:`make_instance` builds one
"machine" in ``tmp_path`` — a state root with its session registry, a workspace
of checkouts cloned from a shared bare remote, a tmux double — on a ticket
(:class:`~checkpoint_fakes.FakeLeaseProvider`) that every instance of the test is
handed. Call it twice with one ``remote`` and one ``provider`` for two machines.

Nothing here reaches the network and nothing starts tmux.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from checkpoint_fakes import FakeLeaseProvider
from the_loop.core.lease import LeaseStore
from the_loop.runner import SESSION_ABSENT, SESSION_LIVE
from the_loop.sessions import Session, SessionRegistry, WorkItemRef

__all__ = [
    "FakeRunner",
    "Instance",
    "clone",
    "commit_file",
    "git",
    "isolate_git",
    "make_instance",
    "make_remote",
    "tree_bytes",
]


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=30
    )
    assert proc.returncode == 0, f"git {args}: {proc.stderr}"
    return proc.stdout.strip()


def isolate_git(monkeypatch: Any, tmp_path: Path) -> None:
    """Keep the operator's git configuration, and any repository a hook points
    at, out of the temporary repositories. Call it from an autouse fixture."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-global-config"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(tmp_path / "no-system-config"))


def _configure(repo: Path) -> None:
    git(repo, "config", "user.name", "Test Operator")
    git(repo, "config", "user.email", "operator@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")


def clone(remote: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "clone", "-q", str(remote), str(dest)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    _configure(dest)
    return dest


def commit_file(repo: Path, name: str, text: str, message: str = "work") -> str:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git(repo, "add", "--", name)
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def make_remote(tmp_path: Path, name: str = "remote.git") -> Path:
    """A bare repository with one commit on ``main``: the remote all instances share."""
    path = tmp_path / name
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(path)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    seed = clone(path, tmp_path / f"{name}.seed")
    git(seed, "checkout", "-q", "-B", "main")
    (seed / ".gitignore").write_text("*.log\nbuild/\n", encoding="utf-8")
    commit_file(seed, "README.md", "seed\n", "initial")
    git(seed, "add", "--", ".gitignore")
    git(seed, "commit", "-q", "-m", "ignore build output")
    git(seed, "push", "-q", "origin", "main")
    return path


def tree_bytes(root: Path) -> Dict[str, bytes]:
    """Every file under ``root`` with its bytes: what "changed no file" compares."""
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class FakeRunner:
    """The tmux probe, answered from a table. A target not in it is absent."""

    def __init__(self) -> None:
        self.states: Dict[str, str] = {}
        self.probes: List[str] = []

    def session_state(self, target: str) -> str:
        self.probes.append(target)
        return self.states.get(target, SESSION_ABSENT)


@dataclass
class Instance:
    """One machine: its name, state root, registry, checkouts and tmux double."""

    name: str
    root: Path
    remote: Path
    provider: FakeLeaseProvider
    config: Dict[str, Any]
    registry: SessionRegistry
    store: LeaseStore
    runner: FakeRunner = field(default_factory=FakeRunner)

    @property
    def workspace(self) -> Path:
        return self.root / "workspace"

    @property
    def local_dir(self) -> Path:
        return Path(self.registry.root)

    def state_file(self, ref: str) -> Path:
        return self.local_dir / f"{WorkItemRef.parse(ref).slug}.json"

    def checkout(
        self, branch: str, directory: Optional[str] = None, *, push: bool = True
    ) -> Path:
        """A clone of the shared remote on ``branch``, created (and pushed, so the
        remote knows it) when the remote has no such branch yet."""
        dest = self.workspace / (directory or branch.replace("/", "-"))
        clone(self.remote, dest)
        known = git(dest, "branch", "-r", "--list", f"origin/{branch}")
        if known:
            git(dest, "checkout", "-q", "-B", branch, f"origin/{branch}")
        else:
            git(dest, "checkout", "-q", "-b", branch)
            if push:
                git(dest, "push", "-q", "-u", "origin", branch)
        return dest

    def start(
        self,
        ref: str,
        checkout: Path,
        *,
        running: bool = True,
        conversation: str = "",
    ) -> Session:
        """Register the item's session on ``checkout``, with a tmux session the
        double reports live (``running``) or gone."""
        item = WorkItemRef.parse(ref)
        target = f"loop-{self.name}-{item.slug}"
        session = self.registry.register(
            Session(
                work_item=item,
                harness="claude",
                harness_session_id=conversation or f"conv-{self.name}-{item.number}",
                cwd=str(checkout),
                tmux_target=target,
            )
        )
        self.runner.states[target] = SESSION_LIVE if running else SESSION_ABSENT
        return session

    def start_pull_request(
        self, ref: str, pr_ref: str, checkout: Path, *, running: bool = True
    ) -> Session:
        """Give pull request ``pr_ref`` of item ``ref`` its own session."""
        pr = WorkItemRef.parse(pr_ref)
        target = f"loop-{self.name}-{pr.slug}"
        endpoint = Session(
            work_item=pr,
            harness="claude",
            harness_session_id=f"conv-{self.name}-{pr.number}",
            cwd=str(checkout),
            tmux_target=target,
        )
        self.registry.save_endpoint(ref, endpoint)
        self.runner.states[target] = SESSION_LIVE if running else SESSION_ABSENT
        return endpoint


def make_instance(
    tmp_path: Path, name: str, remote: Path, provider: FakeLeaseProvider
) -> Instance:
    """The instance called ``name``, with its own state root under ``tmp_path``.

    ``config`` is the CLI config document a verb is handed: the state root and
    the ``instance`` block, which is all the checkpoint verbs read from it.
    """
    root = tmp_path / name
    config: Dict[str, Any] = {
        "state": {"root": str(root / "state")},
        "instance": {"name": name},
    }
    registry = SessionRegistry(root / "state" / "local")
    return Instance(
        name=name,
        root=root,
        remote=remote,
        provider=provider,
        config=config,
        registry=registry,
        store=LeaseStore(provider),
    )
