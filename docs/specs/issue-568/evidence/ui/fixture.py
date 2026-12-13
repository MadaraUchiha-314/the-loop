"""Build the page `check.mjs` drives: a two-pull-request work item with hostile text.

    cd cli && uv run python ../docs/specs/issue-568/evidence/ui/fixture.py <out-dir>

Writes `<out-dir>/walkthrough.html` and prints its path. The hostile string is in a
body, a file name, a signature, an explanation and the briefing (abuse case 1).
"""

import json
import subprocess
import sys
from pathlib import Path

from the_loop.walkthrough import notes
from the_loop.walkthrough.build import build, load_json

HOSTILE = (
    '</script><script>window.__pwned=1</script><img src=x onerror="window.__pwned=1">'
)
ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}
BASE = {
    "shop/cart.py": "RATE = 2\n\n\ndef total(n):\n    return n * RATE\n",
    "shop/config.yaml": "currency: EUR\nretries: 3\n",
    "tests/test_cart.py": "from shop.cart import total\n\n\ndef test_total():\n    assert total(1) == 2\n",
}
FIRST = {
    "shop/cart.py": (
        "from enum import Enum\n\nfrom shop.tax import rate_for\n\nRATE = 3\n_STEP = 1\n\n\n"
        "class Mode(Enum):\n    NET = 'net'\n    GROSS = 'gross'\n\n\n"
        f"def total(n, mode=Mode.NET, note='{HOSTILE}'):\n"
        f"    # {HOSTILE}\n"
        "    return _round(n * RATE * rate_for(mode))\n\n\n"
        "def _round(value):\n    return int(value) + _STEP - 1\n"
    ),
    "shop/tax.py": "def rate_for(mode):\n    return 1 if mode.value == 'net' else 2\n",
    "shop/a<img src=x onerror=window.__pwned=1>.py": "def odd_name():\n    return 1\n",
    "shop/config.yaml": "currency: EUR\nretries: 5\n",
    "tests/test_cart.py": "from shop.cart import total\n\n\ndef test_total():\n    assert total(1) == 3\n",
    "Makefile": "all:\n\techo hi\n",
}
SECOND = {
    "shop/checkout.py": "from shop.cart import total\n\n\ndef pay(n):\n    return total(n)\n",
}


def git(repo, *args):
    import os

    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **ENV},
    ).stdout.strip()


def commit(repo, files, message):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def write_notes(out, key, title, stale=None):
    model = load_json(out / f"{key}.model.json")
    assert model is not None
    data = notes.empty_notes()
    data["title"] = title
    data["delivers"] = f"{title}. {HOSTILE}"
    data["briefing"] = {
        "card": f"The cart rounds its total. {HOSTILE}",
        "effort": {"score": 2, "reason": "One module and one setting."},
        "decisions": ["Rounding is truncation.", HOSTILE],
        "evidence": ["evidence/tests.md"],
        "questions": ["Is truncation right for refunds?"],
    }
    data["explanations"] = {
        i: {
            "hash": "old" if i == stale else h,
            "text": f"Explains this change. {HOSTILE}",
        }
        for i, h in notes.required(model)
    }
    (out / f"{key}.notes.json").write_text(json.dumps(data), encoding="utf-8")


def main(out_dir):
    out = Path(out_dir).resolve()
    repo = out / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    base = commit(repo, BASE, "base")
    first = commit(repo, FIRST, "first")
    second = commit(repo, SECOND, "second")
    ranges = {
        "pr-7": (base, first, {"number": 7}),
        "pr-9": (first, second, {"number": 9}),
    }
    states = {"pr-7": "merged", "pr-9": "open"}
    for _ in range(2):  # once for the model, once with the notes written from it
        for key, (a, b, pull) in ranges.items():
            build(
                str(repo),
                a,
                b,
                out,
                key=key,
                work_item="issue-1",
                pull_request=pull,
                states=states,
            )
        write_notes(
            out, "pr-7", "Cart rounding", stale="shop/cart.py::_round::function"
        )
        write_notes(out, "pr-9", "Checkout")
    print(out / "walkthrough.html")


if __name__ == "__main__":
    main(sys.argv[1])
