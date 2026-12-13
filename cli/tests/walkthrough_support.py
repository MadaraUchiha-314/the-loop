"""A throwaway git repository for the walkthrough tests."""

import os
import subprocess
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from the_loop.walkthrough.extract import extract_model
from the_loop.walkthrough.gitio import Git

FIXTURES = Path(__file__).parent / "fixtures" / "walkthrough"


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "HOME": str(repo),
        },
    )
    return done.stdout.strip()


def commit(repo: Path, files: Mapping[str, Optional[str]], message: str) -> str:
    """Write (or, for ``None``, delete) files and commit. Returns the commit id."""
    for name, text in files.items():
        path = repo / name
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def make_repo(
    tmp_path: Path, base: Mapping[str, str], head: Mapping[str, Optional[str]]
):
    """A repository with a ``main`` commit and a ``change`` branch on top of it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    base_sha = commit(repo, base or {"README.md": "x\n"}, "base")
    git(repo, "checkout", "-q", "-b", "change")
    head_sha = commit(repo, head, "change")
    return repo, base_sha, head_sha


def model_of(
    tmp_path: Path,
    base: Mapping[str, str],
    head: Mapping[str, Optional[str]],
    **kw,
):
    repo, base_sha, head_sha = make_repo(tmp_path, base, head)
    return extract_model(Git(str(repo)), base_sha, head_sha, **kw)


def decls(model) -> Dict[str, dict]:
    """``{qualname: declaration}`` over every module (unique names in the tests)."""
    return {d["qualname"]: d for m in model["modules"] for d in m["declarations"]}


def read_model(path: Path) -> Dict[str, Any]:
    """A model file that must exist."""
    from the_loop.walkthrough.build import load_json

    model = load_json(path)
    assert model is not None, f"no model at {path}"
    return model


def page_data(page: str) -> Dict[str, Any]:
    """The one embedded data block of a rendered page."""
    import json
    import re

    blocks = re.findall(
        r'<script type="application/json" id="data">(.*?)</script>', page, re.S
    )
    assert len(blocks) == 1, "the page must have exactly one data block"
    return json.loads(blocks[0])
