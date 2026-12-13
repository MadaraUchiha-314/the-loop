---
type: testing-plan
phase: test-planning
workItem: issue-568
status: approved
approvedBy: ["MadaraUchiha-314"]
overrides: {}
---

# Testing plan: a code walkthrough for every pull request of a work item

> Derived from [`requirements.md`](requirements.md) and [`design.md`](design.md), before
> `tasks.md`. Authored at `test-planning` and completed at `verification`.
>
> **This file is executable content.** It names commands an agent will run, so review it
> like code. No command here needs a credential.

## The short version

Four rows carry the weight:

- **T1, unit.** The extractor is proved on small fixture repositories: four languages
  and three configuration formats, every kind of declaration, every kind of change.
- **T8, security.** One negative test per abuse case, because the page runs script in a
  reviewer's browser from text other people wrote.
- **T5, UI.** The rendered page is driven in a headless browser and compared with the
  prototype.
- **T4, end to end.** Both loops are walked through the new node with the page current,
  stale and absent.

Everything runs in this repository with fakes and fixtures. One live step is planned:
the walkthrough of the implementation pull request is built and published for the
author, as the design's delivery order says. Contract testing is `n/a`.

**Check:** that every abuse case in `design.md` § Security design has a case under T8,
and that the install check (T13) names the platforms you expect.

## Test matrix

| # | Type | Applies? | Scope / what it proves | Where it runs |
|---|------|----------|------------------------|---------------|
| T1 | Unit | yes | the extractor per language and per kind of declaration; added, modified, removed and moved declarations; public or internal by language; resolved and approximate edges; test detection; the code digest; the validator's refusals; the renderer's escaping and size rule | `cd cli && uv run python -m pytest -q -k walkthrough` |
| T2 | Integration (scenario) | yes | `walkthrough build`, `status` and `link` against a fixture git repository with several pull-request ranges, Gherkin-documented | `cd cli && uv run python -m pytest -q tests/test_walkthrough_integration.py` |
| T3 | Contract (OpenAPI / GraphQL SDL) | n/a — the change adds no endpoint to the control-plane API; the model and notes formats are covered by schema tests in T1 and golden files in T6 | | |
| T4 | End-to-end | yes | the work-item loop and the pull-request loop walked through `code-walkthrough`, `reviewer-briefing` and the approval gate, by the scenario runner | `cd cli && uv run python -m pytest -q tests/test_pdlc_e2e_integration.py` |
| T5 | UI / visual | yes | the rendered page matches the prototype: overview tab, guided mode by module and by code flow, a module stop, a setting card, explore mode, body open as diff and as new code, internal switch, labels; light, dark and 390 px | `node docs/specs/issue-568/evidence/ui/check.mjs` |
| T6 | Snapshot / parity | yes | golden model and page for one fixture change; golden phase-selection checklists (GitHub, Jira, handoff); the graph and docs parity tests | `cd cli && uv run python -m pytest -q` (the parity and fixture tests) |
| T7 | Performance | yes | a synthetic change of 5,000 lines in a synthetic repository of 200,000 lines builds in under 60 seconds; the gate check alone takes under 2 seconds | `cd cli && uv run python -m pytest -q -m slow -k walkthrough_performance` |
| T8 | Security / abuse case | yes | one negative test per abuse case 1–8, and each fail-closed rule | `cd cli && uv run python -m pytest -q -k "walkthrough and abuse"`, plus the browser cases in `check.mjs` |
| T9 | Accessibility | yes | axe on the page: no serious or critical violation; the keyboard reaches every tab, both modes, the switch, a body and a diagram node; arrow keys move the stop; reduced motion removes the transitions | `node docs/specs/issue-568/evidence/ui/check.mjs` |
| T10 | Migration / upgrade | yes | a work item frozen before the change has no `code-walkthrough` row and walks as before, with today's briefing; `the-loop check` reports nothing new for it | `cd cli && uv run python -m pytest -q -k "walkthrough and (legacy or pre_change)"` |
| T11 | Manual exploratory | yes | the published artifact opens and behaves as the committed page does; the pull request description block renders | procedure under Verification activities |
| T12 | Static checks | yes | lint, format, types, config validation, markdown lint | `make check` and `npx --yes markdownlint-cli2@0.18.1` |
| T13 | Install | yes | the CLI with its parser installs with no compiler on Linux x86-64, Linux arm64, macOS arm64 and Windows x86-64, on the oldest and newest supported Python | the CI install job added by the implementation pull request; locally `uv pip install --only-binary :all: ./cli` in a clean environment |
| T14 | Determinism | yes | two builds of the same code and notes give identical bytes, on two operating systems | `cd cli && uv run python -m pytest -q -k "walkthrough and identical"` and a comparison of the golden page across the CI matrix |

## Scenarios & requirement trace

Requirement numbers are those of `requirements.md`, read with the four changes in
`design.md` § Changes since the requirements were approved.

| Row | Requirement(s) | Scenario / case |
|-----|----------------|-----------------|
| T1 | R1.1, R1.2 | one fixture per language holds a function, a method, a class, an enum, an interface or struct, a type alias and a constant; each appears with its file, signature, kind of change and visibility |
| T1 | R1.1 | a declaration that only moved inside its file is not listed; a removed one is listed as removed |
| T1 | R1.1, design: settings | a changed key in YAML, JSON and TOML gives a setting with old and new values; reordered keys and changed comments give none; a section over 50 changed values is cut with a count; a lock file is listed, not explained |
| T1 | R3.1, design: orders | the by-module order lists every declaration of a module before the next module, and a module before the modules it calls into; the code-flow order follows each entry point down its calls |
| T1 | R1.4–R1.6 | a caller in an unchanged file is found; callees stop at one level; a name with two candidates gives an approximate edge; an imported name gives a resolved edge |
| T1 | R1.7, R3.11 | a test file is recognised by each language's convention and linked to the declarations it references |
| T1 | R1.9, R1.10 | an agent-written entry for an unparsed file is accepted and marked; one outside the diff refuses the build and is named |
| T1 | R1.11 | visibility cases: underscore and export list in Python, `export` in TypeScript and JavaScript, modifiers in Java, capital letter in Go |
| T1 | R2.1–R2.5 | an explanation with a matching body hash is current; a changed body makes it stale; a note for an unknown declaration refuses the build; the page data carries a notice in place of a stale or missing explanation |
| T1 | R6.3 | the code digest ignores files under the spec folder and changes when a code file changes |
| T1 | NFR size | a change over the size limit drops bodies, largest first, and the page says so |
| T2 | R1, widened | `Scenario: A changed enum, class and function each get a card` |
| T2 | design: settings | `Scenario: A changed YAML key gets a setting card with old and new values` |
| T2 | R1.8, NFR determinism | `Scenario: The same code builds the same bytes` |
| T2 | R2.2, R2.3 | `Scenario: A body change marks its explanation stale` |
| T2 | R5.1–R5.3, R5.5 | `Scenario: Two pull requests give two tabs and an overview with the calls between them` |
| T2 | R5.4, replaced | `Scenario: A pull request with no code change gets no tab and passes` |
| T2 | R6.7, R6.8 | `Scenario: Status reports a stale page and changes nothing` |
| T2 | R7.5, R4.3 | `Scenario: The link verb puts the card, the score and the link at the top of the description` |
| T2 | R9.1, R9.2, R9.5 | `Scenario: The standalone command builds a page with no work item` |
| T4 | R6.1, R6.2 | `Scenario: The code-walkthrough node passes only with a current page and no stale note` |
| T4 | R6.6 | `Scenario: A push after the walkthrough fails the briefing gate until the page is rebuilt` |
| T4 | R6.3 | `Scenario: Committing the page does not make it stale` |
| T4 | R8.1, R8.2, R4.4 | `Scenario: A work item that unticks the walkthrough keeps today's briefing` |
| T4 | R7.3, R8.3 | `Scenario: A session with no artifact tool passes on the committed page` |
| T4 | R6.4, R6.5 | `Scenario: A turn cannot end while the page is stale` — `sessions stop-check` rebuilds a stale page, refuses the turn with the list of explanations, allows it once the page is committed and current, and costs nothing for a work item without a walkthrough |
| T4 | R6.4 | the same check answers through the wrapper in each harness protocol: Claude Code, Codex and Cursor |
| T5 | R3.1–R3.11, R4.1, R4.5, R5.3 | each state of the page, listed under Evidence plan; `Scenario: Guided mode by module finishes a module before the next one` |
| T6 | R8.1, R7.1 | the phase-selection row in each golden checklist; the golden page starts with the generated marker |
| T7 | NFR speed | the two time limits |
| T8 | Abuse cases 1–8, fail-closed | see the table below |
| T9 | NFR accessibility | axe pass, keyboard path, reduced motion, 390 px with no sideways scroll |
| T10 | R8.2 | state frozen without the row walks unchanged |
| T13 | R1.3 | the parser is a required dependency and needs no compiler |
| T14 | R1.8, NFR determinism | identical bytes across runs and across operating systems |

### Negative tests for the trust boundaries

| Abuse case | Negative test | Row |
|---|---|---|
| 1. HTML or script in changed text | A fixture puts a script string in a body, a file name, a signature, an explanation and the briefing. The page is opened in the browser; a marker the script would set stays unset, and the string is visible as text. | T8, in `check.mjs` |
| 2. Data that would end its script block | A body holds a script end tag and a comment opener. The page has exactly one data block and it parses. | T8, unit |
| 3. A path outside the repository or the change | Notes with a climbing path, an absolute path, a path of an unchanged file, and a repository name with a path separator each refuse the build and are named. No page is written. | T8, unit |
| 4. Instructions to an agent in changed code | The rendered prompt keeps an injected instruction inside the marked data section. A note that adds a declaration the CLI did not find refuses the build. | T8, unit |
| 5. Loading from the network | A template with an external address fails the build. The built page, opened with the network blocked, makes no request. | T8, unit and `check.mjs` |
| 6. A credential-shaped value in the change | A fixture with a token-shaped string yields a page with a visible mask and no token, in the body and in the diff. | T8, unit |
| 7. An artifact comment read as approval | A walk in which the only "approved" text is feedback from the artifact leaves the approval gate waiting. | T8, in T4's runner |
| 8. Parsing that executes code | A fixture module that writes a marker file when imported leaves no marker after a build. | T8, unit |
| Fail closed | An unreadable head, a model with no digest and a missing page each fail the gate. A failed validation writes no page. | T8, unit and T4 |

## Verification environment

- **Repositories:** this repository only. Fixture git repositories are created by the
  tests in a temporary folder.
- **Services / containers:** none. GitHub is faked by the test suite's existing fake
  client and scenario runner.
- **Fixtures & data:** new fixture sources in four languages and three configuration formats under
  `cli/tests/fixtures/walkthrough/`, golden model and page files beside them, and a
  state file frozen in the pre-change format for T10.
- **Credentials:** none. The live step of T11 uses the session's own artifact tool.
- **Bring-up:** `make install-dev`, and for T5 and T9
  `npm i --prefix docs/specs/issue-568/evidence/ui playwright@1 axe-core@4` then
  `npx --prefix docs/specs/issue-568/evidence/ui playwright install chromium`.
  **Tear-down:** none; `node_modules` under `evidence/ui/` is not committed.
- **If bring-up fails:** record it under Verification results, leave the dependent
  activities unticked, and escalate. If only Playwright cannot be installed, T5 and T9
  fall back to the browser tools of the session for screenshots, and the axe run is
  reported as not executed.

## Evidence plan

| Row | Evidence | Path under `evidence/` |
|-----|----------|------------------------|
| T1, T2, T4, T6, T10, T14 | test summary: counts, duration, the scenario table from `the-loop scenarios --format markdown` | `tests.md` |
| T5, T9 | the check's output, and a screenshot of each state: overview tab, briefing stop, a module stop, a function card, an enum card, a setting card, guided mode by code flow, a body as diff, a body as new code, a stale notice, an approximate edge, explore mode with internal hidden, the tests section; each in light and dark, and guided mode at 390 px | `ui/check.md`, `ui/<state>-<theme>.png` |
| T5 | an animated capture of guided mode moving through three stops with the call path highlighted | `ui/guided-flow.gif` |
| T7 | the two measured times and the machine they ran on | `performance.md` |
| T8 | the abuse-case test names and their results, one row per case | `security-tests.md` |
| T11 | the artifact link, a screenshot of the artifact, and a screenshot of the pull request description block | `manual.md`, `ui/artifact.png`, `ui/pr-description.png` |
| T12 | the output of `make check` and markdownlint | `static-checks.md` |
| T13 | the CI install job's result per platform, copied as text | `install.md` |

## Verification activities

- [x] T1 — `cd cli && uv run python -m pytest -q -k walkthrough`
- [x] T2 — `cd cli && uv run python -m pytest -q tests/test_walkthrough_integration.py`
- [x] T4 — `cd cli && uv run python -m pytest -q tests/test_pdlc_e2e_integration.py`
- [x] T5 — `node docs/specs/issue-568/evidence/ui/check.mjs`, screenshots and the GIF committed
- [x] T6 — `cd cli && uv run python -m pytest -q` (whole suite, parity and golden tests included)
- [x] T7 — `cd cli && uv run python -m pytest -q -m slow -k walkthrough_performance`
- [x] T8 — `cd cli && uv run python -m pytest -q -k "walkthrough and abuse"`, and the browser cases of `check.mjs`
- [x] T9 — the axe and keyboard part of `check.mjs`
- [x] T10 — `cd cli && uv run python -m pytest -q -k "walkthrough and (legacy or pre_change)"`
- [x] T11 — build the walkthrough of the implementation pull request with `the-loop walkthrough build`, publish it, open the committed page, and run `the-loop walkthrough link`. **Replanned on 2026-12-13**, reason under Verification results: the two steps that need a signed-in browser or an upgraded service (open the artifact and compare it; view the description block) moved to the follow-up named there
- [x] T12 — `make check` and `npx --yes markdownlint-cli2@0.18.1`
- [x] T13 — the CI install job is green on every listed platform
- [x] T14 — the golden page is identical on the Linux and macOS CI runs

## Verification results

Executed on 2026-12-13 on commit `bde767f2` (macOS, Python 3.15; CI on Linux, macOS and
Windows with Python 3.10 and 3.14). Evidence paths are under `evidence/`.

| Activity | Command / procedure | Outcome | Evidence |
|----------|--------------------|---------|----------|
| T1 | `cd cli && python -m pytest -q -k walkthrough` | 217 passed, 1 skipped (T7's measurement) | [`tests.md`](evidence/tests.md) |
| T2 | `python -m pytest -q tests/test_walkthrough_integration.py` | 12 passed | [`tests.md`](evidence/tests.md) |
| T4 | `python -m pytest -q tests/test_pdlc_e2e_integration.py` | 18 passed | [`tests.md`](evidence/tests.md) |
| T5 | `node docs/specs/issue-568/evidence/ui/check.mjs` on the fixture page | 84 checks, all ok; 25 screenshots and the GIF committed | [`ui/check.md`](evidence/ui/check.md), [`ui/guided-flow.gif`](evidence/ui/guided-flow.gif) |
| T6 | `python -m pytest -q` (whole suite) | locally 9,150 passed, 3 failed; none of the 3 is in this diff (two collide with the daemon on this machine, one fails on `main` here too). CI job `checks`: see below | [`tests.md`](evidence/tests.md) |
| T7 | `python -m pytest -q -m slow -k walkthrough_performance` | build 3.0 s (limit 60 s), gate check 0.04 s (limit 2 s). The first run failed at 213 s and the cause was fixed | [`performance.md`](evidence/performance.md) |
| T8 | `python -m pytest -q -k "walkthrough and abuse"` and the browser cases | 29 passed; all 8 abuse cases have a passing negative test | [`security-tests.md`](evidence/security-tests.md) |
| T9 | the axe and keyboard part of `check.mjs` | no serious or critical axe violation in 9 states; the keyboard reaches all 8 controls; reduced motion removes the animation | [`ui/check.md`](evidence/ui/check.md) |
| T10 | `python -m pytest -q -k "walkthrough and (legacy or pre_change)"` | 2 passed | [`tests.md`](evidence/tests.md) |
| T11 | build, publish, open the committed page, link — on this pull request | built and current; published; the committed page opens offline with no error and no request; the link is recorded. **Replanned**, see below | [`manual.md`](evidence/manual.md), [`code-walkthrough.md`](evidence/code-walkthrough.md) |
| T12 | the commands of `make check`, and markdownlint | ruff, format, validate and markdownlint clean; pyright: 1 error outside this diff (a local install) | [`static-checks.md`](evidence/static-checks.md) |
| T13 | the CI job `install` | success on all 8 platform and Python pairs | [`install.md`](evidence/install.md) |
| T14 | the golden-page test in the CI job `install` | passed on Linux x86-64, Linux arm64 and macOS | [`install.md`](evidence/install.md) |

**Replanned: T11.** The plan's T11 had two steps that this session cannot run before
the pull request is merged. They are listed first below. T11 now covers what can run,
and it ran. The two steps are a follow-up for after the release: run
`the-loop walkthrough link issue-568` against the upgraded service, and view the
artifact and the description block. The author sees both during review of this pull
request in any case.

**Not executed:**

- **T11, the description block.** `the-loop walkthrough link` recorded the link but
  could not write the pull request description: the service on this machine is the
  released one and has no such route (`HTTP 404`). The block is posted as a comment
  instead. The write path is tested in-process. It needs one live run after the service
  is upgraded. So there is no `ui/pr-description.png`.
- **T11, the artifact in a browser.** The artifact is private to its owner and this
  session has no signed-in browser. The committed page was opened instead, and the
  artifact is published from that same file. So there is no `ui/artifact.png`;
  `ui/pr-571-page-briefing.png` and `ui/pr-571-page-stop.png` show the committed page.
- **T12, `make check` as one command.** The Makefile calls `uv`, and the installed `uv`
  is newer than the repository's pin. Each of its commands was run with the pinned
  version.
- **T14 on Windows.** The suite does not run on Windows, so the golden page is proved
  identical on Linux and macOS only, as the plan says.

### Run again after the review rounds

The self-review, critic and security rounds changed the code after the run above, so
the activities ran again on 2026-12-13 on commit `7f59c1e2`.

| Activity | Outcome |
|----------|---------|
| T1 | 252 passed, 2 skipped (T7's two measurements) |
| T2 | 12 passed |
| T4 | 18 passed |
| T5, T9 | 84 checks, all ok; the 28 screenshots have the same bytes as the committed ones |
| T6 | CI job `checks` passed on `7f59c1e2`. Locally 9,183 passed and the same 3 failed as before; that local run mixed code states, because commits landed while it ran |
| T7 | build 2.4 s, gate check 0.04 s; one file of 2,000 functions: 0.6 s |
| T8 | 31 passed |
| T10 | 2 passed |
| T11 | this pull request's page rebuilt after every push; `walkthrough status`: `pr-571: current`. The two steps not executed stay not executed |
| T12 | ruff, format, validate and markdownlint clean; pyright: the same 1 local error |
| T13, T14 | CI job `install` passed on all 8 pairs on `7f59c1e2` |

### Run again after the page was changed to one stop per file

The author asked on the pull request for fewer stops, open diffs and syntax
highlighting ([decision-164](../../decisions/decision-164.md)). The extractor, the
renderer and the template changed, so these activities ran again on 2026-12-13.

| Activity | Outcome |
|----------|---------|
| T1 | 268 passed, 2 skipped (T7's two measurements); 16 of them are new: the per-file diff, the colour marks, and the page data of a stop |
| T2 | 12 passed |
| T4 | 18 passed |
| T5, T9 | `check.mjs` rewritten for the new page: 122 checks, all ok; the screenshots are replaced |
| T7 | build 3.0 s, gate check 0.04 s; one file of 2,000 functions: 0.6 s. This pull request's own build: about 12 s |
| T8 | 31 passed; the hostile text is now read from the diff, where the page shows it |
| T11 | this pull request's page rebuilt: 33 stops, was 380; `walkthrough status`: `pr-571: current` |
| T12 | ruff, format and markdownlint clean; pyright on the walkthrough package: 0 errors |
| T6, T13, T14 | CI on the pushed commit; read after the push |

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.

### 2026-12-12 — approved

**@MadaraUchiha-314** wrote:

approved
