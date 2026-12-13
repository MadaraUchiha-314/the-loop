"""Parse one file per language with the installed package, with no test runner.

    python cli/tests/walkthrough_smoke.py

The CI `install` job runs this on every platform, Windows included. The test suite
itself needs POSIX (its shared fixtures lock files with `fcntl`), so on Windows
this script is what proves the parser wheels install and load without a compiler.
Exit code 1 when a language yields no declaration.
"""

import sys
from pathlib import Path

from the_loop.walkthrough.declarations import extract
from the_loop.walkthrough.render import check_template, load_template

LANGUAGES = Path(__file__).parent / "fixtures" / "walkthrough" / "languages"


def main() -> int:
    failed = False
    for path in sorted(LANGUAGES.iterdir()):
        found = extract(path.name, path.read_bytes())
        print(f"{path.name}: {len(found)} declarations")
        failed = failed or not found
    check_template(load_template())
    print("template: ok")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
