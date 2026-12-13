---
type: requirements
phase: requirements-definition
workItem: issue-568
status: approved
approvedBy: ["MadaraUchiha-314"]
collaborators: [product-manager, architect]
overrides: {}
---

# Requirements: a code walkthrough for every pull request of a work item

> Phase 1 of 3 (requirements → design → tasks). Following the Kiro spec approach
> (https://kiro.dev/docs/specs/). This phase MUST be reviewed and approved by the
> required collaborators before moving to design.

## The short version

the-loop gains a **code walkthrough**: one interactive page per work item that shows a
reviewer what changed, function by function, with a tab per pull request.

The CLI extracts the structure of the change, so the same code always gives the same
structure. The agent writes only short explanations. A gate and a rebuild after each
push keep the page current.

The walkthrough also **becomes the reviewer briefing**. The briefing's content moves
onto the page's first slide, so the agent writes it once.

Read these three closely:

- **Requirement 4** changes what the pull request description holds.
- **Requirement 6** is the first gate in the-loop that compares against code.
- **Requirement 1** adds a required parser dependency to the CLI.

```mermaid
flowchart LR
  code[Pull request code] --> cli[CLI: extract and render]
  agent[Agent: explanations<br/>and briefing] --> cli
  cli --> page[Walkthrough page<br/>committed HTML]
  page --> artifact[Claude artifact]
  page --> pr[Pull request description<br/>card and link]
  code --> gate{Gate: page built<br/>from this code?}
  gate -- no --> cli
```

## Introduction

A large pull request is hard to review as a flat diff. The reviewer briefing is a
markdown comment with a few stops, and no code rebuilds it when the pull request
changes. Ticket: [#568](https://github.com/MadaraUchiha-314/the-loop/issues/568).

This work item delivers the direction approved in [`brainstorm.md`](brainstorm.md),
Option D, with the seven answers its author gave on
[pull request #571](https://github.com/MadaraUchiha-314/the-loop/pull/571). The survey
there found no tool to adopt, so the-loop builds it.

Three terms are used throughout:

- **Model:** the structure the CLI extracts from one pull request's change.
- **Notes:** the text the agent writes: one explanation per changed function and
  test, plus the briefing content.
- **Page:** the single HTML file rendered from every model and notes file of a work
  item.

## Requirements

### Requirement 1 — The CLI extracts the structure of a change

**User story:** As a reviewer, I want the list of changed functions and their calls to
come from the code itself, so that I can trust it without checking it against the diff.

#### Acceptance criteria (EARS)

1. WHEN the CLI builds a model for a pull request THEN the system SHALL list every
   function, method and class that the change adds, modifies or removes, each with its
   file, its signature, its kind of change and whether it is public or internal.
2. WHEN a changed file is written in Python, TypeScript, Java or Go THEN the system
   SHALL extract its structure in the CLI, with no agent involved.
3. WHEN the CLI is installed THEN the system SHALL install the parser it needs for
   those four languages as a required dependency, with no optional extra to select.
4. WHEN the model lists a changed function THEN the system SHALL list the functions
   that call it, searched across the whole repository at the pull request's head.
5. WHEN the model lists a changed function THEN the system SHALL list the functions it
   calls, one level deep.
6. IF a call edge is matched by name only THEN the system SHALL mark that edge as
   approximate in the model.
7. WHEN the model lists a changed function THEN the system SHALL list the tests that
   exercise it, and SHALL list each changed test with the functions it exercises.
8. WHEN the CLI builds the model twice from the same code THEN the system SHALL
   produce byte-identical model files.
9. IF a changed file is in a language the CLI cannot extract THEN the system SHALL
   accept a model for that file written by the agent, in the same format, and SHALL
   mark every entry from it as written by the agent.
10. IF an agent-written model entry names a file, function or line range that is not in
    the pull request's change THEN the system SHALL refuse to build and SHALL name the
    entry.
11. WHEN the system decides whether a function is public or internal THEN it SHALL use
    the convention of the function's language, and SHALL record the result in the model.

### Requirement 2 — The agent writes only explanations

**User story:** As the operator, I want the agent to write as little as possible, so
that a walkthrough costs few output tokens and cannot contradict the code.

#### Acceptance criteria (EARS)

1. WHEN the agent writes notes THEN the system SHALL accept one explanation for each
   changed function and each changed test, each tied to the function it explains and
   to the content of that function's body.
2. IF a function's body changes after its explanation was written THEN the system
   SHALL mark that explanation stale.
3. WHEN the CLI rebuilds a page THEN the system SHALL keep every explanation that is
   not stale, and SHALL ask the agent only for the missing and stale ones.
4. IF a note names a function that is not in the model THEN the system SHALL refuse to
   build and SHALL name the note.
5. WHEN the page shows a stale or missing explanation THEN the system SHALL say so in
   its place and SHALL never show the old text as current.

### Requirement 3 — The page shows interfaces first and bodies on demand

**User story:** As a reviewer, I want to see what each changed function is for and how
the functions connect, and open a body only when I choose to, so that I can review a
large pull request quickly.

#### Acceptance criteria (EARS)

1. WHEN a reviewer opens a pull request's tab THEN the system SHALL offer a guided
   mode that shows one stop at a time, ordered from the entry points of the change
   down through the functions they call.
2. WHEN a reviewer is in guided mode THEN the system SHALL move between stops with the
   arrow keys and with on-screen controls, and SHALL show the reviewer's position.
3. WHEN a reviewer switches to explore mode THEN the system SHALL show every changed
   function grouped by file, with a diagram of the calls between them.
4. WHEN the page shows a function THEN the system SHALL show its signature, its
   explanation, the functions that call it, the functions it calls and the tests that
   exercise it.
5. WHEN a reviewer selects a function named in a caller, callee or test list THEN the
   system SHALL move to that function when it is part of the walkthrough.
6. WHEN the page first shows a function THEN the system SHALL hide its body, and SHALL
   show the body when the reviewer asks for it.
7. WHEN a reviewer opens a body THEN the system SHALL offer it as a diff and as the
   new code.
8. WHEN a reviewer turns off internal functions THEN the system SHALL hide every
   internal function from the lists and the diagram, and SHALL say how many are hidden.
9. WHEN a reviewer moves through guided mode THEN the system SHALL highlight the
   current function and its call path in the diagram, with a transition between stops.
10. WHEN the page shows a call edge marked approximate, or structure written by the
    agent, THEN the system SHALL label it as such.
11. WHEN a tab has changed tests THEN the system SHALL show them in a tests section of
    their own, each with its explanation and the functions it exercises.

### Requirement 4 — The walkthrough carries the reviewer briefing

**User story:** As the operator, I want the reviewer briefing and the walkthrough to be
one thing, so that the agent writes the content once.

#### Acceptance criteria (EARS)

1. WHEN a work item runs the code walkthrough THEN the system SHALL show on the first
   stop of each pull request's tab the briefing's card, review-effort score, key
   decisions, evidence and open questions.
2. WHEN a work item runs the code walkthrough THEN the system SHALL NOT require the
   briefing's guided tour or change map as separate text, because the page's stops and
   diagram replace them.
3. WHEN the reviewer briefing is posted for a pull request that has a walkthrough THEN
   the system SHALL put in the pull request description only the card, the
   review-effort score and a link to the walkthrough.
4. IF a work item does not run the code walkthrough THEN the system SHALL require the
   reviewer briefing in today's form.
5. WHEN the page shows evidence THEN the system SHALL link the records under the work
   item's `evidence/` folder and SHALL NOT copy their content.

### Requirement 5 — One page per work item, with a tab per pull request

**User story:** As a reviewer of a work item delivered by several pull requests, I want
one page that joins them, so that I can see how the parts fit.

#### Acceptance criteria (EARS)

1. WHEN a work item has a walkthrough THEN the system SHALL keep exactly one page for
   it, with one tab for each pull request that delivers the work item.
2. WHEN a new pull request is recorded against the work item THEN the system SHALL add
   its tab to the same page.
3. WHEN the work item has more than one pull request THEN the system SHALL show an
   overview tab first, listing each pull request, what it delivers, its state and the
   calls that cross from one pull request's change into another's.
4. IF a pull request changes no code that the walkthrough covers THEN the system SHALL
   show a tab that says so, and its gate SHALL pass.
5. WHEN a pull request is in another repository THEN the system SHALL keep its model
   and notes with the work item, in the repository the work item was created in.

### Requirement 6 — The page stays current without the agent remembering

**User story:** As a reviewer, I want the page to match the code I am about to approve,
so that I never review a stale walkthrough.

#### Acceptance criteria (EARS)

1. WHEN the review chain of a loop has finished THEN the system SHALL enter a
   `code-walkthrough` node, before `reviewer-briefing`, in the work-item loop and in
   each pull request's loop.
2. WHEN the `code-walkthrough` node is completed THEN the system SHALL pass its gate
   only if the committed page was built from the pull request's current code and has
   no missing or stale explanation.
3. WHEN the system compares the page with the code THEN it SHALL compare the content
   of the changed code files, so that committing the page itself does not make it stale.
4. WHEN a session pushes commits to a pull request that has a walkthrough THEN the
   system SHALL rebuild that pull request's model and the page without the agent
   choosing to.
5. IF that rebuild leaves a missing or stale explanation THEN the system SHALL tell the
   session which ones, and the gate SHALL block until they are written.
6. WHEN `reviewer-briefing` or a later gate is checked THEN the system SHALL fail it if
   the page no longer matches the pull request's current code.
7. WHEN `the-loop check` runs THEN the system SHALL report whether each pull request's
   walkthrough is current, without changing anything.
8. WHEN the page is built THEN the system SHALL record, for each pull request, where
   the page is, its artifact link when it has one, and what code it was built from, in
   `evidence/code-walkthrough.md`.

### Requirement 7 — Published as a Claude artifact, with standalone HTML always

**User story:** As a reviewer, I want to open the walkthrough as a Claude artifact, and
still have it when no artifact tool is available.

#### Acceptance criteria (EARS)

1. WHEN the page is built THEN the system SHALL write it as one self-contained HTML
   file that works with no network access, and SHALL commit it under the work item's
   spec folder, marked as generated.
2. WHEN the session has an artifact tool THEN the system SHALL also publish the page as
   one Claude artifact for the work item, and SHALL republish to the same link after
   each rebuild.
3. IF the session has no artifact tool THEN the system SHALL treat the committed page
   as the only copy, and the gate SHALL still pass.
4. WHEN the walkthrough is published THEN the system SHALL NOT make it a tab of the
   spec-chain artifact or doc.
5. WHEN a pull request has a walkthrough THEN the system SHALL keep a link to it at the
   top of the pull request description, with the commands to open the committed page.
6. WHEN the artifact is published THEN the system SHALL leave its sharing unchanged.

### Requirement 8 — A phase the work item can untick

**User story:** As the author of a work item, I want the walkthrough on by default and
removable for a change that does not need it.

#### Acceptance criteria (EARS)

1. WHEN the phase-selection comment is rendered for a loop that delivers code THEN the
   system SHALL offer `code-walkthrough` as a phase, ticked by default.
2. WHEN an authorized user replies `the-loop execute` with `code-walkthrough` unticked
   THEN the system SHALL record it as a declared skip, as for any phase, and SHALL
   apply Requirement 4.4.
3. WHEN the work item runs on a harness with no artifact tool THEN the system SHALL
   still run the phase and apply Requirement 7.3.

### Requirement 9 — A command anyone can run on its own

**User story:** As a user of the-loop's plugin, I want to generate a walkthrough for any
change, so that I can use it without running the full process.

#### Acceptance criteria (EARS)

1. WHEN a user runs `/the-loop:code-walkthrough` with a pull request, a branch or a
   commit range THEN the system SHALL build the same page for that change, with no work
   item, no graph and no gate.
2. WHEN the command runs outside a work item THEN the system SHALL write the page to a
   path the user can name, and SHALL NOT commit or push anything unless the user asks.
3. WHEN the command runs in a session with an artifact tool THEN the system SHALL
   offer to publish the page as an artifact.
4. WHEN the command runs in Claude Code, Cursor or Codex THEN the system SHALL be
   available from the plugin as the other commands are.
5. WHEN the command runs on a work item that has a walkthrough THEN the system SHALL
   rebuild that work item's page.

## Non-functional requirements

- **Determinism.** The same code and the same notes give a byte-identical page. The page
  carries no build time and no random value.
- **Size.** The page stays under the artifact limit of 16 MB. For a change too large to
  fit, the system leaves out bodies first, says so on the page, and keeps the structure.
- **Speed.** Building the model and page for a change of 5,000 lines in a repository of
  200,000 lines takes less than 60 seconds on a developer laptop, with no network.
- **Accessibility.** Every control works from the keyboard. The page follows the
  viewer's light or dark setting, and it is readable at phone width.
- **Token economy.** The agent writes each explanation once and never rewrites one that
  is not stale. The agent never writes structure the CLI can extract.
- **Observability.** A build logs what it extracted, what it took from the agent and
  what it refused, as the CLI's other verbs do.
- **Documentation.** The affected capability docs change in the same pull request as the
  code, and a new capability doc describes the walkthrough.
- **Prompts and strings.** Text the CLI sends to an agent lives under
  `cli/the_loop/prompts/`, and text the-loop posts lives in `strings/en.json`.

## Security considerations

The walkthrough adds one new surface: a page, opened in a browser, built from text that
other people wrote.

- **Actors & trust.** Source code, file names, commit content and the agent's notes are
  **untrusted**: anyone who can open a pull request writes the first three, and the
  agent's notes may repeat text from them. A model file written by the agent is
  untrusted too. The reviewer who opens the page is trusted, and so is the CLI.
- **Trust boundaries & data.** Untrusted text crosses into a page that runs script in
  the reviewer's browser. The page moves source code to two places: the repository,
  where it already is, and a Claude artifact under the operator's account. No secret or
  token is needed to build or read the page.
- **Abuse cases (EARS).**
  1. WHEN a changed file, file name, signature, explanation or briefing text contains
     HTML or script THEN the system SHALL show it as text and SHALL NOT execute it.
  2. WHEN the embedded data contains a sequence that would end its script block THEN
     the system SHALL escape it so the block stays intact.
  3. WHEN a model or notes file names a path outside the repository, or outside the
     pull request's change, THEN the system SHALL refuse to build.
  4. WHEN a changed file contains text that looks like instructions to an agent THEN
     the system SHALL treat it as code to display, and the prompt that asks for
     explanations SHALL mark all extracted code as data.
  5. WHEN the page is built THEN the system SHALL load no script, style, font or image
     from the network.
  6. WHEN the change contains a value that matches the-loop's redaction rule for
     evidence THEN the system SHALL redact it on the page before the page is committed
     or published.
  7. WHEN a comment is left on the published artifact THEN the system SHALL treat it as
     feedback and never as an approval.
  8. WHEN the CLI parses a changed file THEN the system SHALL NOT import, execute or
     build the code it parses.
- **Fail closed.** IF the system cannot tell what code a page was built from THEN the
  gate SHALL fail. IF a model, a note or the template fails validation THEN the system
  SHALL write no page and SHALL say why. IF publishing the artifact fails THEN the
  committed page stands and the failure is reported, never hidden.

## Out of scope

- Languages other than Python, TypeScript, Java and Go in the CLI extractor. They use
  the agent-written model of Requirement 1.9.
- Resolving calls through types across files. Call edges are matched by name within
  the repository and labelled approximate where they are not certain.
- Video, GIF or audio output.
- Review comments made inside the page. Review stays on the pull request.
- A walkthrough of the spec chain. The spec-chain doc already covers it.
- Rebuilding on a push made outside a the-loop session. The gate of Requirement 6.6
  catches it at the next check.

## Open questions

Each has the answer the design will assume if no one changes it.

1. **Are JavaScript files covered with TypeScript?** Assumed yes: `.js`, `.jsx`, `.ts`
   and `.tsx` are all extracted by the CLI.
2. **Does the pull request description lose the briefing's key decisions?** Assumed
   yes: under Requirement 4.3 they live only on the page, and the description links to
   it. The alternative keeps them in both places and costs the tokens twice.
3. **Is a spec-only pull request given a tab?** Assumed yes, as Requirement 5.4 says,
   so the overview tab lists every pull request of the work item.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.

### 2026-12-12 — approved

**@MadaraUchiha-314** wrote:

approved with comments

added a few comments on the claude artifact as well
