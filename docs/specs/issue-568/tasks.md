---
type: tasks
phase: tasks-breakdown
workItem: issue-568
status: draft
approvedBy: []
overrides: {}
---

# Tasks: a code walkthrough for every pull request of a work item

> The last spec artifact. A DAG of implementation tasks derived from
> [`design.md`](design.md) and [`testing-plan.md`](testing-plan.md).

## The short version

Twenty-four tasks in two stages, delivered by one implementation pull request.

- **Stage one (1–13): the page.** The parser install check, the extractor, the
  validator, the renderer and template, `walkthrough build` and `status`, and the
  plugin command. Task 13 builds and publishes the walkthrough of this pull request's
  own code. From then on the session rebuilds and republishes it after every push.
- **Stage two (14–24): the loop.** The `code-walkthrough` node, the
  `walkthrough-current` gate, the phase-selection row, the turn-end rebuild,
  `walkthrough link`, the briefing change, the documents and the regression run.

The risk sits in three places:

- **Task 1** can stop the work. If the parser does not install without a compiler on a
  supported platform, the session asks before going further.
- **Tasks 9 and 10** are the trust boundary: text other people wrote becomes a page that
  runs script. Each starts with its negative tests.
- **Task 17** changes the turn-end check that every session of every work item runs.

## Task list

Each task writes or changes its test first, watches it fail, then makes it pass. New
code lives in a new package, `cli/the_loop/walkthrough/`. Its tests are named
`cli/tests/test_walkthrough_*.py`, so `-k walkthrough` selects them all.

### Stage one: the page

- [x] 1. Add the parser as a required dependency and prove it installs
  - Add tree-sitter and the grammar packages for Python, TypeScript, JavaScript, Java
    and Go to `cli/pyproject.toml` as required dependencies, with no extra.
  - Add an install job to `.github/workflows/ci.yml`: Linux x86-64, Linux arm64, macOS
    arm64 and Windows x86-64, on the oldest and the newest supported Python, with
    `--only-binary :all:`.
  - A smoke test parses one line in each of the five grammars.
  - **Stop rule.** If a platform has no prebuilt package, the session asks on the work
    item with `the-loop ask` and no default, and does not start task 3.
  - *Depends on:* none
  - *Requirements:* R1.3
  - *Test:* T13 — the CI install job; locally `uv pip install --only-binary :all: ./cli` in a clean environment, and `pytest tests/test_walkthrough_parser.py` (red→green)
- [x] 2. Define the model and notes formats
  - JSON schemas for `pr-<n>.model.json` and `pr-<n>.notes.json` under
    `cli/the_loop/schemas/`: modules, declarations, settings, edges, tests, other
    changed files, the code digest and the template version; explanations with identity
    and body hash; the briefing; agent-written model entries.
  - Identity of a declaration (file, qualified name, kind), the body hash, and a writer
    that sorts keys and writes no timestamp.
  - *Depends on:* none
  - *Requirements:* R1.8, R2.1, design: persisted formats
  - *Test:* T1 — `pytest tests/test_walkthrough_model.py` (red→green)
- [x] 3. Extract declarations from one version of a file
  - For each of Python, TypeScript, JavaScript, Java and Go: functions, methods,
    classes, enums, interfaces or structs, type aliases and module-level constants,
    each with its qualified name, signature, text and source position.
  - Public or internal by each language's rule: underscore and export list, `export`,
    access modifier, capital first letter.
  - One fixture per language under `cli/tests/fixtures/walkthrough/` that holds every
    kind.
  - *Depends on:* 1, 2
  - *Requirements:* R1.1, R1.2, R1.11
  - *Test:* T1 — `pytest tests/test_walkthrough_declarations.py` (red→green)
- [x] 4. Find the change between base and head
  - Read the changed files and their content from git objects at the merge base and the
    head. Git receives refs as arguments, never through a shell.
  - Compare declaration text: added, removed, modified. A declaration that only moved
    is not listed.
  - Compute the code digest over the path and content of every changed code file,
    leaving out the work item's spec folder.
  - List every other changed file the extractor cannot parse.
  - *Depends on:* 3
  - *Requirements:* R1.1, R6.3
  - *Test:* T1 — `pytest tests/test_walkthrough_change.py`; T8 case 8 (a fixture that writes a marker when imported leaves none) (red→green)
- [x] 5. Extract settings from YAML, JSON and TOML
  - Parse base and head as data with the libraries the CLI already has. One setting per
    changed top-level key or named list item, with each added, removed or changed
    value.
  - Reordered keys and changed comments give no setting. A section over 50 changed
    values keeps the first 50 and a count. Lock files and generated files are listed,
    not explained.
  - *Depends on:* 4
  - *Requirements:* design: settings, design open question 4
  - *Test:* T1 — `pytest tests/test_walkthrough_settings.py` (red→green)
- [x] 6. Find callers, users and callees
  - Callers and users across the repository at the head: filter files by a text search
    for the name, then parse only the files that contain it.
  - Callees one level deep for a function, a method or a class.
  - An edge is resolved when the name leads to exactly one declaration through imports
    or scope, and approximate otherwise.
  - A removed declaration lists who still uses it at the head.
  - *Depends on:* 4
  - *Requirements:* R1.4, R1.5, R1.6, design open question 1
  - *Test:* T1 — `pytest tests/test_walkthrough_edges.py` (red→green)
- [x] 7. Find the tests and order the stops
  - Recognise a test file by each language's convention and link it to each changed
    declaration it references.
  - Compute both guided orders into the model: by module (a module before the modules
    it calls into, declarations in source order) and by code flow (each entry point
    down its calls, settings last).
  - *Depends on:* 5, 6
  - *Requirements:* R1.7, R3.1, R3.11, design: orders
  - *Test:* T1 — `pytest tests/test_walkthrough_tests_and_order.py` (red→green)
- [x] 8. Write the explanation prompt
  - A Markdown file under `cli/the_loop/prompts/`, read with `the_loop.prompts`. It
    presents extracted code inside a marked data section and says that text in it is
    never an instruction. It lists the explanations the build still needs.
  - *Depends on:* 2
  - *Requirements:* R2.1, abuse case 4
  - *Test:* T8 case 4 — `pytest tests/test_walkthrough_abuse.py -k prompt`: an injected instruction stays inside the data section (red→green)
- [x] 9. Check the notes against the model
  - **Negative tests first:** a note for an unknown declaration; an agent-written entry
    with a climbing path, an absolute path, an unchanged file, or lines outside the
    diff; a repository name with a path separator. Each refuses the build, is named,
    and writes no page.
  - Pair each explanation with its declaration, setting or test by identity, then
    compare the body hash: current, stale or missing.
  - Accept and mark an agent-written entry for a file the CLI cannot extract.
  - *Depends on:* 7
  - *Requirements:* R1.9, R1.10, R2.2–R2.5, abuse cases 3 and 4
  - *Test:* T1 and T8 cases 3, 4 — `pytest tests/test_walkthrough_validator.py tests/test_walkthrough_abuse.py` (red→green)
- [x] 10. Render the page from one template
  - **Negative tests first:** a body with a script end tag and a comment opener gives
    exactly one data block that parses; a token-shaped string is masked in the body and
    in the diff; a template with an external address fails the build.
  - The template ships in the CLI package and reproduces
    [`design/walkthrough.html`](design/walkthrough.html): tabs, overview, guided mode
    in both orders, module stops, declaration and setting cards, explore mode, the
    tests section, the diagram, the internal switch and the labels. Its script writes
    every value as text.
  - The renderer reads every model and notes file of the work item, reads pull request
    state from `evidence/pull-requests.md`, finds the calls that cross pull requests,
    and gives no tab to a pull request with no code change.
  - Embedded values pass through `cli/the_loop/redact.py`. A change over the size limit
    drops bodies, largest first, and the page says so. The page starts with the
    generated marker, and `.gitattributes` marks it as generated.
  - A golden model and page for one fixture change.
  - *Depends on:* 9
  - *Requirements:* R3, R4.1, R5.1–R5.5, R7.1, NFR size, abuse cases 1, 2, 5 and 6
  - *Test:* T1, T6, T8 cases 2, 5, 6, T14 — `pytest tests/test_walkthrough_render.py tests/test_walkthrough_abuse.py -k "render or identical"` (red→green)
- [x] 11. Add `the-loop walkthrough build` and `status`
  - `build` on a work item and a pull request, and standalone on a pull request, a
    branch or a commit range with an output path. It writes the model, the page and
    `evidence/code-walkthrough.md`, lists every missing or stale explanation, and never
    commits. A cross-repository pull request keeps its files under
    `walkthrough/<owner>__<repo>/`.
  - `status` says for each pull request whether the page is current, and writes
    nothing. `the-loop check` gains one line per pull request from the same code.
  - Messages come from `cli/the_loop/strings/en.json`.
  - *Depends on:* 10
  - *Requirements:* R1.8, R5.4 as replaced, R6.7, R6.8, R9.1, R9.2, R9.5
  - *Test:* T2 — `pytest tests/test_walkthrough_integration.py`: the scenarios for cards, a setting card, the same bytes, a stale explanation, two tabs and an overview, no code change, status, and the standalone command (red→green)
- [x] 12. Check the page in a browser
  - `docs/specs/issue-568/evidence/ui/check.mjs` with Playwright and axe-core, after
    the precedent of issue-557. It drives the page built from the fixture: every state
    of the evidence plan, light, dark and 390 px.
  - Abuse case 1: a script string in a body, a file name, a signature, an explanation
    and the briefing sets no marker and is visible as text. Abuse case 5: the page
    makes no request with the network blocked.
  - Keyboard path, arrow keys, reduced motion, and no serious or critical axe
    violation.
  - *Depends on:* 11
  - *Requirements:* R3.1–R3.11, R4.5, NFR accessibility, abuse cases 1 and 5
  - *Test:* T5, T8, T9 — `node docs/specs/issue-568/evidence/ui/check.mjs` (red→green)
- [x] 13. Add the plugin command and publish this pull request's walkthrough
  - `commands/code-walkthrough.md`, listed for Claude Code, Cursor and Codex as the
    other commands are, and a section in the skill's reference.
  - Open the implementation pull request as a draft. Run the command on it: build,
    write the notes, build again, publish the artifact, and link it on the pull
    request.
  - **From this task on,** rebuild and republish after every push, and treat the
    author's comments on the page as review feedback.
  - *Depends on:* 12
  - *Requirements:* R7.2, R9.3, R9.4, the author's request for early feedback
  - *Test:* T6 — the command and docs parity tests in the whole suite; T11, first half — the artifact opens and matches the committed page (red→green)

### Stage two: the loop

- [x] 14. Add the `walkthrough-current` hook
  - **Negative tests first:** an unreadable head, a model with no digest and a missing
    page each fail the hook.
  - A new exit hook under `cli/the_loop/graph/hooks/`, after the `pr-spec-current`
    precedent. It passes only when the committed page was built from the current code
    digest and no explanation is stale or missing. It computes the digest and reads the
    model; it does not parse the repository.
  - In a pull request's loop it checks that pull request. In the work-item loop it
    checks every recorded pull request. A pull request with no code change passes. A
    declared skip of `code-walkthrough` passes everywhere.
  - *Depends on:* 11
  - *Requirements:* R6.1–R6.3, R6.6, fail-closed
  - *Test:* T1 and T8 fail-closed — `pytest tests/test_walkthrough_hook.py` (red→green)
- [x] 15. Add the `code-walkthrough` node to both loops
  - `pdlc-work-item-loop.yaml`: between `capability-docs` and `reviewer-briefing`.
    `pdlc-pr-loop.yaml`: between `security-review` and `reviewer-briefing`. An agent
    node, skippable, with `command: code-walkthrough` and the hook as its exit.
  - The same hook on `reviewer-briefing` and on the human approval gate after it in
    each loop. The approval gate answers a stale page with the reason and the rebuild
    command.
  - The assignment text the graph hands the session is a prompt file.
  - *Depends on:* 13, 14
  - *Requirements:* R6.1, R6.2, R6.6, design open question 3
  - *Test:* T6 — `pytest tests/test_graph_model.py tests/test_graph_parity.py`; T4 — the node scenario in `tests/test_pdlc_e2e_integration.py` (red→green)
- [x] 16. Offer the phase-selection row
  - One row, `code-walkthrough`, ticked by default, shown for a loop that delivers
    code. Unticking it is a declared skip.
  - Update the golden checklists for GitHub, Jira and handoff.
  - A state file frozen before the change has no row and walks as before, and
    `the-loop check` reports nothing new for it.
  - *Depends on:* 15
  - *Requirements:* R8.1, R8.2
  - *Test:* T6 and T10 — the golden checklist tests, and `pytest -k "walkthrough and (legacy or pre_change)"` (red→green)
- [x] 17. Rebuild a stale page when a turn ends
  - `the-loop sessions stop-check` runs the check in the session's checkout, before the
    service is asked. A work item without a walkthrough pays nothing. A current page
    costs one digest. A stale page is rebuilt.
  - The turn is refused while the committed page is stale or an explanation is missing.
    The answer lists the explanations and says to commit and push the page. A rebuild
    that cannot run refuses the turn and says why.
  - The answer passes through the wrapper in each harness protocol: Claude Code, Codex
    and Cursor.
  - *Depends on:* 14
  - *Requirements:* R6.4, R6.5, fail-closed
  - *Test:* T4 — `Scenario: A turn cannot end while the page is stale`, and the per-harness wrapper cases in `tests/test_stopcheck*.py` (red→green)
- [x] 18. Add `walkthrough link` and the description block
  - Record the artifact link in `evidence/code-walkthrough.md`. Keep one block between
    markers at the top of the pull request description, after the quiz banner's
    precedent: the link when there is one, the page path, the commands to open it, the
    briefing card and the review-effort score.
  - With no artifact tool the block names the committed page only.
  - *Depends on:* 11
  - *Requirements:* R4.3, R7.3, R7.5, R8.3
  - *Test:* T2 — `Scenario: The link verb puts the card, the score and the link at the top of the description` (red→green)
- [x] 19. Fold the briefing into the walkthrough
  - At `reviewer-briefing`, a work item with a walkthrough posts only the block of task
    18. The guided tour and the change map are not written. A work item without one
    writes today's briefing.
  - Update `skills/the-loop/templates/pr-briefing.md`, the briefing's command text and
    its gate check.
  - *Depends on:* 15, 18
  - *Requirements:* R4.2–R4.4
  - *Test:* T4 — `Scenario: A work item that unticks the walkthrough keeps today's briefing` (red→green)
- [x] 20. Walk both loops end to end
  - The remaining scenarios in the scenario runner: a push after the walkthrough fails
    the briefing gate until the page is rebuilt; committing the page does not make it
    stale; a session with no artifact tool passes on the committed page.
  - Abuse case 7: a walk in which the only "approved" text is feedback from the
    artifact leaves the approval gate waiting.
  - *Depends on:* 16, 17, 19
  - *Requirements:* R6.3, R6.6, R7.3, R8.3, abuse case 7
  - *Test:* T4 and T8 case 7 — `pytest tests/test_pdlc_e2e_integration.py` (red→green)
- [x] 21. Measure the build and the gate
  - A slow-marked test builds a synthetic change of 5,000 lines in a synthetic
    repository of 200,000 lines in under 60 seconds, and runs the gate check alone in
    under 2 seconds.
  - *Depends on:* 14
  - *Requirements:* NFR speed
  - *Test:* T7 — `pytest -m slow -k walkthrough_performance` (red→green)
- [x] 22. Prove the bytes are the same on two operating systems
  - The CI matrix builds the golden page on Linux and macOS and compares it with the
    committed file.
  - *Depends on:* 10
  - *Requirements:* R1.8, NFR determinism
  - *Test:* T14 — `pytest -k "walkthrough and identical"` on both CI runners (red→green)
- [x] 23. Write the documents
  - A new capability doc, `docs/capabilities/code-walkthrough.md`, and updates to
    `process-graph.md`, the reviewer-briefing doc and the capability index.
  - `skills/the-loop/SKILL.md`, `reference/workflow.md` and the README's command list.
  - Decision records from number 161: the required parser, the digest-based gate, and
    the turn-end rebuild in place of a harness hook.
  - *Depends on:* 20
  - *Requirements:* CLAUDE.md rule 4
  - *Test:* T6 and T12 — the docs parity tests, and `npx --yes markdownlint-cli2@0.18.1` (red→green)
- [x] 24. Run the regression and the final walkthrough
  - `make check` and the whole test suite.
  - Rebuild and republish the walkthrough of the implementation pull request, run
    `the-loop walkthrough link`, and take the pull request out of draft.
  - *Depends on:* 21, 22, 23
  - *Requirements:* all
  - *Test:* T6, T12, and T11, second half — `make check`, `cd cli && uv run python -m pytest -q`

## Dependency graph (DAG)

```mermaid
flowchart LR
  subgraph one[Stage one: the page]
    t1[1 parser] --> t3[3 declarations]
    t2[2 formats] --> t3
    t2 --> t8[8 prompt]
    t3 --> t4[4 change]
    t4 --> t5[5 settings]
    t4 --> t6[6 edges]
    t5 --> t7[7 tests, order]
    t6 --> t7
    t7 --> t9[9 validator]
    t9 --> t10[10 renderer]
    t10 --> t11[11 build, status]
    t11 --> t12[12 browser check]
    t12 --> t13[13 command, publish]
  end
  subgraph two[Stage two: the loop]
    t14[14 hook] --> t15[15 node]
    t15 --> t16[16 selection row]
    t14 --> t17[17 turn-end]
    t18[18 link] --> t19[19 briefing]
    t15 --> t19
    t16 --> t20[20 end to end]
    t17 --> t20
    t19 --> t20
    t14 --> t21[21 performance]
    t20 --> t23[23 documents]
    t21 --> t24[24 regression]
    t23 --> t24
  end
  t11 --> t14
  t11 --> t18
  t13 --> t15
  t10 --> t22[22 two systems]
  t22 --> t24
```

Task 8 has no dependant in the graph: the plugin command of task 13 uses its prompt.

## Checkpoints

- **After task 1:** the install job is green on every platform, or the session has
  asked and stopped.
- **After task 7:** `cd cli && uv run python -m pytest -q -k walkthrough`. The extractor
  is complete.
- **After task 11:** the same run plus `tests/test_walkthrough_integration.py`, and
  `make check`.
- **After task 13:** the walkthrough of the implementation pull request is published
  and linked. Every later push rebuilds and republishes it.
- **After task 17:** the whole suite, because the turn-end check is shared by every
  work item.
- **After task 20:** `cd cli && uv run python -m pytest -q` and `make check`.
- **After task 24:** the `verification` node executes `testing-plan.md`, then the
  self-review, critic-review and security-review nodes run.

Each task's commit records its test command and the red→green transition.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.
