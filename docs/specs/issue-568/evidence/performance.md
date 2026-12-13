---
type: evidence
workItem: "issue-568"
---

# Performance of a build and of the gate check (T7)

Command: `cd cli && uv run python -m pytest -q -m slow -k walkthrough_performance`

Machine: Apple M6 laptop, 12 cores, 32 GB, macOS, Python 3.15, no network used.

The test writes a Python repository of 2,000 files and 202,000 lines, changes every
function of 65 files, builds the model and the page, and then runs the gate's check.

| Measure | Result | Limit |
|---|---|---|
| lines in the repository | 202,000 | at least 200,000 |
| changed lines | 6,370 insertions and 6,370 deletions | at least 5,000 |
| changed declarations | 650 | — |
| build (model and page) | 3.0 s | 60 s |
| gate check (`status`) | 0.04 s | 2 s |

```text
walkthrough performance: 202000 lines in the repository; 65 files changed, 6370 insertions(+), 6370 deletions(-); 650 changed declarations; build 3.0s (limit 60s); gate check 0.04s (limit 2s)
1 passed, 9159 deselected in 5.02s
```

## The first run failed

The first run of this test took **213 s** for the build, against the limit of 60 s. The
change then was 500 declarations with one changed line each.

The cause: for every use of a changed name, the certainty check filtered one flat list
of every declaration of that name in the repository. The time grew with the square of
the repository. The list is now kept by file, because each use asks only about its own
file (`cli/the_loop/walkthrough/edges.py`, commit `aaa5ff58`). The same
500-declaration change then took 2.2 s. The 217 walkthrough tests pass unchanged.

## A second measurement: one file of many functions

Self-review round 1 found that a build grew with the cube of the declarations in one
file: one file of 800 small functions, each calling the next, took 7.8 s. Every changed
declaration scanned the whole file for the same names. The uses are now found once per
file and looked up by position (commit `04c323ad`).

| Measure | Before | After | Limit |
|---|---|---|---|
| one file of 800 functions | 7.8 s | 0.2 s | — |
| one file of 2,000 functions (the test) | not run | 0.7 s | 60 s |

```text
walkthrough performance: 202000 lines in the repository; 65 files changed, 6370 insertions(+), 6370 deletions(-); 650 changed declarations; build 2.5s (limit 60s); gate check 0.04s (limit 2s)
walkthrough performance: one file of 2000 functions; build 0.7s (limit 60s)
2 passed, 9179 deselected in 5.62s
```

## What this does not measure

- Only Python is measured. The other four languages use the same index and the same
  check, with their own tree walks.
- The synthetic files are uniform. A real repository has larger files and more names
  that collide.
- This pull request itself (271 changed declarations in a repository of 656
  Python files) builds in 8 to 12 s on the same machine.

## Third measurement, after the page was changed to one stop per file

The model now also holds the diff of each changed file and the colour marks of each
diff line. Run on 2026-12-13, same machine, same command.

```text
walkthrough performance: 202000 lines in the repository; 65 files changed, 6370 insertions(+), 6370 deletions(-); 650 changed declarations; build 3.0s (limit 60s); gate check 0.04s (limit 2s)
walkthrough performance: one file of 2000 functions; build 0.6s (limit 60s)
```

This pull request's own build takes about 12 s, as before. A profile shows 8 s of it
in `git`: one `git diff` per changed file, which the build runs twice.
