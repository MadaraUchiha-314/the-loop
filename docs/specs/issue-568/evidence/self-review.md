---
type: evidence
phase: needs-review
workItem: "issue-568"
---

# Self-review: the code walkthrough

The operator's policy asks for two self-review rounds (`selfReviewCount: 2`). Both ran.
Round 2 still raised findings, so the loop did not converge on zero. The cap of two
rounds is reached and the critic round follows.

Each round had a reader that did not write the code: a fresh subagent that got the code
and a list of areas to attack, not the author's conclusions. It reproduced its findings
with scripts. Round 1 also had one pass by the author over the integration code, with
the two standing checks (production comments cite no process id; `design.md` holds no
code-level detail).

## Review cycles

| Round | Reviewer | Outcome | Findings → disposition | Link |
|-------|----------|---------|------------------------|------|
| 1 | self (`claude/fable-5.2`): the author over the integration code, one fresh reader over the new package | 13 findings | 12 fixed, each with a test: page bytes depended on the environment (`f65b5cfc`); changed code outside any declaration was invisible (`ddce973c`); a type-only setting change was dropped, and YAML aliases expanded without limit (`c2deee97`); build time grew with the cube of one file's declarations (`04c323ad`); a file name that is not text stopped the build (`00e6f658`); a class change on a line shared with a member escaped staleness, and a removed getter was diffed against its setter (`b4c8b65a`); marker removal was single-pass (`fc2915e1`); a committed page that is not text raised (`4cc9a720`); process ids in production comments (`446d9648`); gate reasons as Python literals (`0842e459`). 1 won't-fix: the gate trusts the committed model and compares against the default branch only. The design decided the gate parses nothing (decision-162); both limits go in the reviewer briefing. | [findings](https://github.com/MadaraUchiha-314/the-loop/pull/571#issuecomment-7668647966), [fixes](https://github.com/MadaraUchiha-314/the-loop/pull/571#issuecomment-7668831152) |
| 2 | self (`claude/fable-5.2`): one fresh reader, over the fixes of round 1 only | 6 findings, 2 of them introduced by round 1's fixes | All fixed, each with a test: a file listed for code outside a declaration could not be explained, that check was quadratic, and an export list without spaces counted as code (`a861dc46`); a YAML set made the model differ from process to process, and a date that became text gave no card (`747be457`); a file name with pattern characters was read as a pattern (`06beb6b5`). One part is not fixed and is named in `747be457`: a mapping key that changes only its type gives no card, and the file is listed as "no setting changed". | [findings](https://github.com/MadaraUchiha-314/the-loop/pull/571#issuecomment-7668909210) |

## Checks after the fixes

| Check | Result |
|---|---|
| `pytest -k walkthrough` | 244 passed, 2 skipped (the slow measurements) |
| `pytest -m slow -k walkthrough_performance` | 2 passed, run after round 1's fixes; not run again after round 2's |
| `ruff check`, `ruff format --check` | clean |
| `pyright --pythonversion 3.10 cli` | 1 error, local only: `tomli` is not installed on this machine's newer Python |
| CI on `5d1529fc` (round 1's fixes) | all 11 checks passed |
| whole test suite, local | not run again after the fixes; CI runs it |

## Not covered

- Round 2's reader could not create a file name that is not valid UTF-8 on macOS. The
  author's test writes one through the git index.
- A Go struct member's effect on the struct's hash was not tested by either round.
- No third round read the fixes of round 2. The critic round reads the whole diff.

## After the author's review: the page of one stop per file

The author asked on the pull request for fewer stops, open diffs and syntax
highlighting ([decision-164](../../../decisions/decision-164.md)). That change came
after the rounds above, so one fresh reader read its commit (`234c0d15`) on 2026-12-13.

| Reviewer | Outcome | Findings → disposition |
|----------|---------|------------------------|
| self (`claude/fable-5.2`): one fresh reader | 4 findings; no markup injection found, and the diff parser and the colour marks held under every case it ran | All fixed in `7122afff`, three with a test: the end of a private key shown by a hunk without its first line was not masked (high); a very long line was cut before it was masked (medium); two multi-line credentials in one block moved the line between them; a note sat between the removed and the added first line of its declaration (checked with the reader's script, no test in the suite) |

Checks after the fixes: `pytest -k "walkthrough or redact or pdlc_e2e"` 304 passed, 2
skipped; `check.mjs` 122 checks ok; ruff clean; pyright on the walkthrough package 0
errors.

Not covered: no critic round and no second security read ran on this change. The
reader did not run the rule that leaves out diffs over the page's size limit.
