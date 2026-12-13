"""How long a build and a gate check take (issue-568 T7; NFR speed).

A measurement, not a unit test: it writes a repository of 200,000 lines and
times two calls. It runs only when selected — ``pytest -m slow -k
walkthrough_performance`` — so the ordinary suite does not pay for it and does
not fail on a busy machine.
"""

import json
import re
import time

import pytest

from the_loop.walkthrough import build as build_mod
from walkthrough_support import git

pytestmark = pytest.mark.slow

FILES = 2000
FUNCTIONS = 10  # per file; each is 10 lines, so a file is 100 lines
CHANGED_FILES = 65  # 80 changed lines in each: 5,200 changed lines
CHANGED_LINES = 5000
BUILD_SECONDS = 60
CHECK_SECONDS = 2


@pytest.fixture(autouse=True)
def _only_when_selected(request):
    if "slow" not in (request.config.getoption("-m") or ""):
        pytest.skip("a measurement: select it with -m slow")


def _module(index: int, salt: int) -> str:
    """One file of ``FUNCTIONS`` functions that call each other and one neighbour."""
    lines = [f"from pkg.m{(index + 1) % FILES:04d} import f0 as neighbour", ""]
    for n in range(FUNCTIONS):
        call = "neighbour" if n == 0 else f"f{n - 1}"
        # ``salt`` is in every line, so a changed file changes on every line.
        lines += [
            f"def f{n}(value, step={salt}):",
            f'    """Step {n} of module {index}, version {salt}."""',
            f"    total = value + {salt}",
            f"    for item in range(3 + {salt}):",
            f"        total += item + {salt}",
            f"    if total > {n} + {salt}:",
            f"        total = {call}(total - 1 - {salt})"
            if n or index % 7 == 0
            else f"        total -= 1 + {salt}",
            f"    return total + {salt}",
            "",
            "",
        ]
    return "\n".join(lines)


def test_walkthrough_performance_of_a_large_change(tmp_path, capsys):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    for index in range(FILES):
        (repo / "pkg" / f"m{index:04d}.py").write_text(_module(index, 0), "utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "change")
    for index in range(CHANGED_FILES):
        (repo / "pkg" / f"m{index:04d}.py").write_text(_module(index, 1), "utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")

    total = sum(
        len(p.read_text("utf-8").splitlines()) for p in (repo / "pkg").iterdir()
    )
    stat = git(repo, "diff", "--shortstat", "main", "change")
    found = re.search(r"(\d+) insertion", stat)
    assert total >= 200_000, total
    assert found and int(found.group(1)) >= CHANGED_LINES, stat

    out = tmp_path / "out"
    started = time.perf_counter()
    result = build_mod.build(str(repo), "main", "change", out, key="pr-1")
    build_seconds = time.perf_counter() - started

    model = json.loads(result.model_path.read_text("utf-8"))
    changed = sum(len(m["declarations"]) for m in model["modules"])
    assert changed == CHANGED_FILES * FUNCTIONS

    started = time.perf_counter()
    report = build_mod.status(str(repo), "main", "change", out, key="pr-1")
    check_seconds = time.perf_counter() - started
    assert report.built and not report.reasons  # only explanations are owed

    with capsys.disabled():
        print(
            f"\nwalkthrough performance: {total} lines in the repository;"
            f" {stat.strip()}; {changed} changed declarations;"
            f" build {build_seconds:.1f}s (limit {BUILD_SECONDS}s);"
            f" gate check {check_seconds:.2f}s (limit {CHECK_SECONDS}s)"
        )
    assert build_seconds < BUILD_SECONDS
    assert check_seconds < CHECK_SECONDS


def test_walkthrough_performance_of_one_file_of_many_functions(tmp_path, capsys):
    """A generated file: 2,000 small functions, each calling the next."""
    count = 2000
    source = "".join(
        f"def f{i}(x):\n    return f{i + 1}(x) + 1\n\n\n" for i in range(count)
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("x\n", "utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "change")
    (repo / "gen.py").write_text(source, "utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")

    started = time.perf_counter()
    result = build_mod.build(str(repo), "main", "change", tmp_path / "out", key="pr-1")
    seconds = time.perf_counter() - started
    model = json.loads(result.model_path.read_text("utf-8"))
    assert len(model["modules"][0]["declarations"]) == count
    with capsys.disabled():
        print(
            f"\nwalkthrough performance: one file of {count} functions;"
            f" build {seconds:.1f}s (limit {BUILD_SECONDS}s)"
        )
    assert seconds < BUILD_SECONDS
