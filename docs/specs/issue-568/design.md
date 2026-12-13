---
type: design
phase: design
workItem: issue-568
status: approved
approvedBy: ["MadaraUchiha-314"]
overrides: {}
---

# Design: a code walkthrough for every pull request of a work item

> Phase 2 of 3 (requirements → design → tasks). Derives from the approved
> [`requirements.md`](requirements.md), and is reviewed with `testing-plan.md` at the
> `design-approval` gate.
>
> **Stay at the level of decisions.** This file holds the interfaces, the architecture
> and the technology choices. It carries no function or method names, signatures,
> class layouts, algorithms, code snippets, internal data structures or file-by-file
> change lists: that detail belongs in `tasks.md` and the code.

## The short version

The CLI gains a `walkthrough` verb with three steps: **extract** a model from the code,
**check** the agent's notes against it, and **render** one HTML page from a fixed
template. The agent writes only the notes.

Two things keep the page current. A new `code-walkthrough` node sits before
`reviewer-briefing` in both loops, and its gate compares a digest of the changed code
with the digest the page was built from. The CLI also rebuilds a stale page whenever a
session's turn ends, through the check every supported harness already runs.

Delivery is one implementation pull request. Its first tasks are the extractor and the
page, so the page can be reviewed on that pull request's own code while the rest is
built.

**Start with** *Changes since the requirements were approved*, then *Interfaces*. Open
the prototype, [`design/walkthrough.html`](design/walkthrough.html), to see the page.

```mermaid
flowchart LR
  subgraph cli[CLI: the-loop walkthrough]
    extract[Extract<br/>the model] --> check[Check<br/>the notes] --> render[Render<br/>the page]
  end
  code[(Pull request code<br/>base and head)] --> extract
  agent[Agent] -- notes --> check
  template[Fixed template<br/>shipped with the CLI] --> render
  render --> page[walkthrough.html<br/>committed]
  page --> artifact[Claude artifact<br/>published by the agent]
  code --> gate{Gate: same<br/>code digest?}
  page --> gate
```

## Changes since the requirements were approved

The author approved the requirements with four comments. The requirements file is
locked, so the changes are recorded here, and approving this design accepts them.

| Comment | Where it was made | What this design does | Requirement affected |
|---|---|---|---|
| "Don't restrict to functions, also need changes to enums, classes etc" | [review thread](https://github.com/MadaraUchiha-314/the-loop/pull/571#discussion_r4901981337) | The model lists every changed **declaration**: function, method, class, enum, interface, type alias, struct and module-level constant. Wherever the requirements say "function", read "declaration". | Widens 1.1, and with it 1.4–1.7, 2 and 3 |
| "No. Only code related pull requests get a tab" | Claude doc, open question 3 | A pull request that changes no code gets **no tab**. Its gate passes, and the evidence record says "no code changed". | Replaces 5.4 |
| "I want this PR also to get this feature so that I can give real time feedback before the code is complete" | Claude doc | The implementation pull request builds the extractor and the page first. From then on, the session builds and publishes that pull request's own walkthrough on every push. | None; shapes the task order |
| "consistency of the design and UX … save a structure or template" | Claude doc | The page comes from **one template shipped with the CLI**. The agent cannot change its structure, so every work item has the same sections in the same order. | Confirms 7.1 |

The author then reviewed the first draft of this design and made four more comments.
They are folded into the text below:

| Comment on the first draft | What changed |
|---|---|
| "Just do it in 1 single PR" | One implementation pull request, not two. See *Delivery order*. |
| "Is this hook available in all the harnesses …? Can we use [the-loop CLI] as a hook instead of relying on the harness hooks?" | The after-push hook is gone. The rebuild runs inside the CLI's turn-end check, which Claude Code, Codex and Cursor all call. See *Turn-end check*. |
| "changes to configuration files like yaml, json, toml … are also important to explain" | The CLI extracts changed settings from YAML, JSON and TOML, and each one needs an explanation. See *How a change becomes a model*. |
| "The walkthrough shouldn't jump from one hierarchy to another before the one is finished … unless we are doing code flow" | Guided mode goes module by module by default, with a separate code-flow order. See *UI/UX design*. |

The three open questions of the requirements are settled: JavaScript is covered with
TypeScript, the pull request description keeps only the card and the score, and a
spec-only pull request gets no tab.

## Interfaces

### CLI

One new verb group, `the-loop walkthrough`. Each verb prints a JSON result on request,
as the other verbs do.

| Verb | What it does | Writes |
|---|---|---|
| `walkthrough build` | Extracts the model of one pull request, checks the notes, and renders the page. It lists every missing or stale explanation. It exits non-zero when a check refuses the build. | The model, the page and the evidence record. Never a commit. |
| `walkthrough status` | Says, for each pull request of the work item, whether the page is current. | Nothing. |
| `walkthrough link` | Records the artifact link after the agent publishes, and puts the walkthrough block at the top of the pull request description. | The evidence record and the pull request description. |

- **Inputs of `build`.** On a work item: the work item and the pull request. Standalone:
  a pull request, a branch or a commit range, and an output path. A standalone build
  needs no work item and no graph.
- **Agent-written structure.** For a file the CLI cannot extract, `build` reads model
  entries the agent wrote into the notes file. It checks each one against the diff.
- **`the-loop check`** gains one line per pull request: current, stale, or not built.
  It calls the same code as `walkthrough status` and changes nothing.
- **`the-loop graph`** verbs: no new verb. The node is completed with
  `the-loop graph complete`, as every node is.

### Plugin command

`/the-loop:code-walkthrough` is a new command in the plugin, listed for Claude Code,
Cursor and Codex as the other commands are. It runs `walkthrough build`, writes the
notes the build asks for, runs the build again, and publishes the artifact when the
session has an artifact tool. At the `code-walkthrough` node the graph hands the session
this same command.

### Process graph

- **Node.** `code-walkthrough`, an agent node, skippable. In the work-item loop it sits
  between `capability-docs` and `reviewer-briefing`. In the pull-request loop it sits
  between `security-review` and `reviewer-briefing`.
- **Gate.** One new exit hook, `walkthrough-current`. It passes only when the committed
  page was built from the pull request's current code and has no missing or stale
  explanation. The same hook is added to `reviewer-briefing` and to the human approval
  gate after it.
- **Phase selection.** One new row, `code-walkthrough`, ticked by default, shown for a
  loop that delivers code. Unticking it is a declared skip. The hook then passes
  everywhere, and the briefing keeps today's form.
- **Scope in each loop.** In a pull request's loop the hook checks that pull request.
  In the work-item loop it checks every pull request recorded against the work item.

```mermaid
flowchart LR
  sec[security-review] --> cw[code-walkthrough<br/>agent]
  cw --> rb[reviewer-briefing]
  rb --> ha[human approval]
  cw -. walkthrough-current .-> g((gate))
  rb -. walkthrough-current .-> g
  ha -. walkthrough-current .-> g
```

### Turn-end check

Every supported harness (Claude Code, Codex and Cursor) already calls
`the-loop sessions stop-check` when a session's turn is about to end. The rebuild lives
there, inside the CLI, so it needs no harness-specific hook.

- **What it does.** For a work item that has a walkthrough, the check compares the code
  digest of the session's pull request with the page's digest. When they differ, the
  CLI rebuilds the model and the page in the checkout.
- **What the session is told.** The turn is refused while the committed page is stale
  or an explanation is missing. The answer lists the explanations to write and says to
  commit and push the page.
- **What it costs.** A work item without a walkthrough pays nothing. A current page
  costs one digest. Only a stale page costs a build.
- **Where it runs.** In the session's checkout, before the service is asked, because
  only the checkout has the code.
- **Its limit.** The harness wrapper lets a turn end after a fixed number of refusals.
  The gate then still fails on a stale page, so nothing stale reaches review.
- **Not used.** The plugin's after-push hook is unchanged. It exists in Claude Code and
  Codex only, and the session pushes with plain `git push`, which no the-loop verb sees.

### Persisted formats

Everything lives in the work item's spec folder, in the origin repository.

| File | Written by | Holds |
|---|---|---|
| `walkthrough/pr-<n>.model.json` | CLI | The changed declarations and settings of one pull request, grouped by module, their edges, the tests, the other changed files, the code digest and the template version. Sorted keys, no timestamps. |
| `walkthrough/pr-<n>.notes.json` | Agent | One explanation per declaration, per setting and per test, each with its identity and body hash. The briefing content. Model entries for files the CLI cannot extract. |
| `walkthrough/walkthrough.html` | CLI | The page for the whole work item. Marked as generated in its first lines and in `.gitattributes`. |
| `evidence/code-walkthrough.md` | CLI | One row per pull request: page path, artifact link, code digest, state. A pull request with no code change has a row that says so. |

- **Another repository.** A pull request outside the origin repository keeps its two
  files under `walkthrough/<owner>__<repo>/`, the naming the pull-request loops already
  use. The repository name is validated at that boundary and never cleaned up.
- **Identity of a declaration.** Its file, its qualified name and its kind. This stays
  the same when the body changes, so an explanation finds its declaration again.
- **Body hash.** A hash of the declaration's text at the head. An explanation whose
  hash differs from the model's is stale.
- **Code digest.** One hash over the path and content of every changed code file. Files
  under the work item's spec folder are left out, so committing the page does not
  change the digest.

### Pull request description

`walkthrough link` keeps one block between markers at the top of the description, as
the quiz banner does. The block holds the artifact link when there is one, the path of
the committed page, the commands to open it, the briefing card and the review-effort
score. Nothing else of the briefing is posted.

### Configuration

No change. There is no new key in the harness config or the CLI config. The only switch
is the phase-selection row.

### User-visible behaviour

- **The page.** See *UI/UX design*.
- **A refused build.** The CLI names the entry it refused and why, and writes no page.
- **A stale page at a gate.** The gate fails with the list of pull requests whose page
  is stale and the command that rebuilds them.
- **No artifact tool.** The committed page is the only copy. The session says so once
  on the work item.

## Architecture

The build is a pipeline of three stages with a file between each pair. Each stage can
be tested alone, and the gate reads the same files.

```mermaid
flowchart TB
  subgraph inputs[Inputs]
    git[(Git: base and head<br/>of the pull request)]
    notes[notes.json<br/>from the agent]
  end
  subgraph extractor[Extractor]
    diff[Changed files] --> parse[Parse base and head<br/>of each changed file]
    parse --> decls[Changed declarations]
    decls --> edges[Callers and users<br/>across the repository]
    decls --> callees[Callees, one level]
    decls --> tests[Tests]
  end
  git --> diff
  edges --> model[model.json]
  callees --> model
  tests --> model
  model --> validator[Validator]
  notes --> validator
  validator -- refuses --> stop[No page, a named reason]
  validator --> renderer[Renderer]
  tpl[Template] --> renderer
  renderer --> html[walkthrough.html]
  model --> digest[Code digest]
  digest --> hook[walkthrough-current hook<br/>and the-loop check]
```

### How a change becomes a model

1. **Find the change.** The extractor compares the pull request's head with its merge
   base on the default branch. It reads file content from git objects, never from a
   path a model or a note supplies.
2. **Parse both sides.** It parses the base and the head version of each changed file
   in Python, TypeScript, JavaScript, Java or Go. Parsing reads text only. Nothing is
   imported, built or run.
3. **Compare declarations.** A declaration that exists only at the head is *added*. One
   that exists only at the base is *removed*. One whose text differs is *modified*.
   Comparing text, not line ranges, means a moved function is not reported as changed.
4. **Find who uses it.** For each changed declaration the extractor searches the whole
   repository at the head for references to its name. It first filters files by a
   plain text search, and parses only the files that contain a name. This keeps a
   200,000-line repository inside the time limit.
5. **Find what it calls.** For a function, a method or a class, the extractor lists the
   names referenced in its body, one level deep, and resolves each to a declaration in
   the repository where it can.
6. **Mark what is uncertain.** An edge is *resolved* when the name leads to exactly one
   declaration through the file's imports or its own scope. Any other edge is
   *approximate*.
7. **Find the tests.** A file is a test by its language's convention for names and
   paths. A test is linked to each changed declaration it references.
8. **Read configuration files.** For a changed YAML, JSON or TOML file the extractor
   parses the base and the head as data and compares them. Each changed section
   becomes a **setting**: a top-level key, or one named item of a top-level list. A
   setting records every value under it that was added, removed or changed, with the
   old and the new value. It needs an explanation, as a declaration does.
9. **Record the rest.** Any other changed file the extractor cannot parse is listed
   under "other changed files", so the page hides nothing. The agent may add model
   entries for such a file.

The model keeps the hierarchy the page shows: work item, pull request, **module** (one
file), then the declarations or settings of that module in source order.

Relations depend on the kind of declaration:

| Kind | "Called by" or "Used by" | "Calls" or "Uses" |
|---|---|---|
| Function, method | Called by | Calls |
| Class, struct, interface | Used by | Uses, plus a list of its members that changed |
| Enum, type alias, constant | Used by | Not shown |
| Setting (YAML, JSON, TOML) | Not shown | Not shown; the card lists old and new values |

Public or internal follows each language: a leading underscore or the module's export
list in Python, `export` in TypeScript and JavaScript, the access modifier in Java, and
the capital first letter in Go.

### How notes join the model

The validator pairs each explanation with a declaration by identity, then compares the
body hash. The result for each declaration is one of *current*, *stale* or *missing*.
A build with stale or missing explanations still renders a page, with a notice in place
of each one. The gate does not pass until none are left.

The validator refuses the build when a note names a declaration that is not in the
model, or when an agent-written model entry names a file or lines outside the diff.

### How the page stays current

```mermaid
sequenceDiagram
  participant S as Session
  participant H as Harness (any of the three)
  participant C as CLI
  participant G as Gate
  S->>S: changes code, git push
  S->>H: turn about to end
  H->>C: sessions stop-check
  C->>C: digest differs, rebuild
  C-->>H: refuse: 2 explanations stale, page not committed
  H-->>S: keep working, with the list
  S->>C: writes notes, walkthrough build
  S->>S: commit and push the page
  S->>H: turn about to end
  H->>C: sessions stop-check
  C-->>H: allow
  S->>G: graph complete
  G->>C: code digest of the head
  C-->>G: equals the page's digest, no stale note
  G-->>S: pass
```

- **Committing the page changes nothing.** The page is outside the digest and the build
  is deterministic, so the check after the page's own commit finds it current.
- **The gate is cheap.** It computes the digest of the changed files and reads the
  model. It does not parse the repository again.
- **What "current code" means.** The head of the pull request's branch in the session's
  checkout. If the gate cannot read that head or the page's digest, it fails.
- **Later gates.** `reviewer-briefing` and the human approval gate run the same hook. A
  push made after the walkthrough was built therefore fails them until the page is
  rebuilt.

### One page for several pull requests

The renderer reads every model and notes file of the work item and writes one page.

- **A tab per pull request** that has changed declarations or other changed code files.
- **An overview tab** when there are two or more tabs. It lists each pull request, what
  it delivers and its state. It lists the calls that cross between pull requests, found
  by matching one model's edges against another model's declarations.
- **State of a pull request** is read from `evidence/pull-requests.md`, so the build
  needs no network.

### How the briefing folds in

The notes file of a pull request carries the briefing: the card, the review-effort
score with its reason, the key decisions, the evidence links and the open questions.
The page shows them on the first stop of that pull request's tab.

At `reviewer-briefing`, a work item with a walkthrough posts only the block described
under *Pull request description*. The guided tour and the change map are not written.
A work item without a walkthrough writes the briefing as it does today.

### Delivery order

One implementation pull request delivers everything. Its tasks run in two stages:

| Stage | Delivers | What the author can review after it |
|---|---|---|
| First | The extractor, the model, the validator, the renderer and template, `walkthrough build` and `status`, the plugin command. | The page itself, built from this pull request's own code and republished on every push. |
| Second | The `code-walkthrough` node in both loops, the gate hook, the phase-selection row, the turn-end check, `walkthrough link`, the briefing change, the capability docs. | The walkthrough running as part of the loop. |

During the first stage the session runs the build by hand after each push. That is the
early feedback the author asked for.

## Technology choices

| Choice | Chosen | Alternatives | Why |
|---|---|---|---|
| Parser | tree-sitter with one grammar package per language, as required dependencies | Python's standard `ast` plus a tool per other language; a bundle of all grammars; a language server per language | One engine gives the same model shape in all four languages. It parses text and never runs code. It is MIT-licensed. A bundle adds over a hundred grammars the-loop does not use. A language server must be installed and started for each language. |
| How edges are matched | Names, resolved through imports and scope, labelled approximate otherwise | Type-aware resolution; an external code-graph tool | Type resolution needs a build of the project, which breaks the rule against running code. The survey in the brainstorm rejected the external tools. The label keeps a guess honest. |
| How a change is detected | Compare the text of each declaration at base and head | Map diff line ranges onto declarations | Text comparison does not report a declaration that only moved, and it yields the body hash at no extra cost. |
| Freshness check | A digest of the changed code files, stored in the model | Rebuild the model at every gate; compare commit ids | Committing the page changes the commit id, so a commit id would always look stale. A full rebuild is too slow for a gate. The pull-request spec already uses a digest for the same purpose. |
| Page technology | One template, hand-written script and SVG, data embedded as inert JSON | A slide framework; a diagram library; a diff library | Each library adds weight and a supply chain to a file that must stay self-contained and deterministic. The prototype shows the hand-written page is small. |
| Notes format | JSON, one entry per declaration | Markdown with headings | JSON is checked against a schema, and an entry cannot be attached to the wrong declaration by a heading typo. |
| Who publishes the artifact | The agent, with the session's artifact tool | The CLI | The CLI has no artifact tool and should need no credential. The quiz already works this way. |
| What triggers the rebuild | The CLI's turn-end check, `sessions stop-check` | The plugin's after-push hook; a git pre-push hook; a CI job | All three harnesses already call the turn-end check, and it can refuse the turn. The after-push hook does not exist in Cursor. A git hook must be installed in each checkout. A CI job cannot hand missing explanations back to the session. |
| Configuration files | Parse YAML, JSON and TOML as data with the libraries the CLI already has, and compare base with head | Leave them to the agent; a grammar per format in the parser | The agent would write structure the CLI can extract. Comparing data ignores reordering and comments, and it adds no dependency. |

The parser dependency and the digest-based gate are durable choices. Each gets a record
under `docs/decisions/` in the pull request that implements it.

**Risk to check first.** The parser and its grammars ship as prebuilt packages. The
first task of the implementation confirms that they install with no compiler on every
platform and Python version the CLI supports. If one does not, the session stops and
asks before going further.

## UI/UX design

| Artifact | Type | Location / link | Covers (screen · requirement) | Status |
|----------|------|-----------------|-------------------------------|--------|
| `design/walkthrough.html` | html-prototype | [`design/walkthrough.html`](design/walkthrough.html) | The whole page: overview tab, guided mode in both orders, module stops, setting cards, explore mode, tests section · R3, R4.1, R5 | draft |

The prototype uses sample data. It is the visual contract for the template: the
template reproduces its structure, and the CLI fills it from the model and the notes.

- **Fixed structure.** The page follows one hierarchy: work item, pull request, module,
  declaration. Every tab has the same order: the briefing, then the modules, then the
  tests. A reviewer who has read one walkthrough knows where to look in the next.
- **Flows and states.**
  - *Overview tab:* the pull requests and the calls between them.
  - *Guided mode:* one stop at a time. The first stop is the briefing and the last
    stops are the tests. The arrow keys and two buttons move between stops, and the
    position is shown. The stops between come in one of two orders:
    - *By module*, the default. Each module opens with a stop that lists what changed
      in it. Then every declaration or setting of that module follows, in source
      order, before the next module starts. Modules are ordered so that a module comes
      before the modules it calls into.
    - *By code flow.* The stops trace each entry point down its call path, so they
      cross modules. Settings, which have no calls, come after the flows.
  - *Explore mode:* every declaration grouped by file, then a tests section.
  - *A setting card:* the file, the section, and each changed value as old and new.
  - *A declaration card:* kind, visibility, kind of change, file, signature,
    explanation, who uses it, what it uses, and its tests. The body is closed at first.
    Opened, it shows the diff or the new code.
  - *The diagram:* the declarations of the tab and the edges between them. In guided
    mode the current declaration and the path that leads to it are highlighted, and the
    highlight moves with a transition. A dashed line is an approximate edge.
  - *The internal switch:* hides internal declarations in the lists and the diagram,
    and shows how many are hidden.
  - *Labels:* "approximate" on a guessed edge, "structure written by the agent" on an
    entry the CLI did not extract, and a notice in place of a stale or missing
    explanation.
- **Design system / tokens.** System fonts, one accent colour and a small set of
  neutral tones, defined once at the top of the template. No external font or icon.
- **Accessibility and responsiveness.** Every control is a button or an input and works
  from the keyboard. The page follows the viewer's light or dark setting. Below 820
  pixels the diagram moves above the card and the page is one column. Motion is turned
  off for a viewer who asks for reduced motion.
- **Evidence.** Rendered screenshots, under
  [`design/screenshots/`](design/screenshots/):

| Screenshot | Shows |
|---|---|
| [`01-overview-tab.png`](design/screenshots/01-overview-tab.png) | The overview tab |
| [`02-guided-briefing-stop.png`](design/screenshots/02-guided-briefing-stop.png) | Guided mode, first stop: the briefing |
| [`03-guided-module-stop.png`](design/screenshots/03-guided-module-stop.png) | Guided mode by module: the stop that opens a module |
| [`04-guided-function-body-open.png`](design/screenshots/04-guided-function-body-open.png) | A function card with its place in the module, its body open and its call path highlighted |
| [`05-guided-stale-and-approximate.png`](design/screenshots/05-guided-stale-and-approximate.png) | A stale explanation and an approximate edge |
| [`06-setting-card.png`](design/screenshots/06-setting-card.png) | A setting card for a changed YAML file, with old and new values |
| [`07-guided-by-code-flow.png`](design/screenshots/07-guided-by-code-flow.png) | Guided mode by code flow |
| [`08-explore-internal-hidden-dark.png`](design/screenshots/08-explore-internal-hidden-dark.png) | Explore mode in the dark theme, internal declarations hidden |
| [`09-phone-guided.png`](design/screenshots/09-phone-guided.png) | Guided mode at phone width |

No designer is assigned to this work item, so the author reviews the rendering at the
`design-approval` gate.

## Security design

The walkthrough builds a page that runs script in a reviewer's browser from text that
other people wrote. The design keeps that text as data at every step.

- **AuthN/AuthZ.** No new identity and no new permission check. The build needs no
  credential. `walkthrough link` edits the pull request description through the CLI's
  existing GitHub access. A comment on the published artifact is feedback only: the
  approval gates read approvals from the pull request and the work item, never from an
  artifact.
- **Input validation and injection surfaces.**
  - *HTML and script injection.* Source text, file names, signatures and notes reach
    the page only inside one embedded data block. The page's script writes every value
    as text and never as markup. The template is the only source of markup.
  - *Breaking out of the data block.* The renderer escapes every sequence that could
    close the block or open a comment before it embeds the data. The first draft of the
    prototype had this exact defect, with a sample string that contained a script end
    tag, which is why a test pins it.
  - *Path injection.* The extractor reads file content from git objects by the paths
    git reports for the diff. A path in a note or an agent-written model entry is only
    compared against that list. A path that is absolute, that climbs out of the
    repository, or that is not in the diff refuses the build. A repository name becomes
    a folder name only after the validation the pull-request loops already apply.
  - *Prompt injection.* The prompt that asks for explanations is a file under
    `cli/the_loop/prompts/`. It presents all extracted code inside a marked data
    section and says that text in it is never an instruction. An explanation can only
    attach to a declaration the CLI found, so injected text cannot add structure.
  - *Command injection.* The CLI passes branch names and ranges to git as arguments,
    never through a shell.
- **Secrets handling.** The build reads no secret. Before the page is written, the
  renderer passes every embedded value through the CLI's existing redaction of
  credential-shaped text. Each mask is visible, so a reader sees that a value was
  removed.
- **Least privilege.** The extractor reads the repository and writes only inside the
  work item's `walkthrough/` and `evidence/` folders, or to the one output path of a
  standalone build. It opens no network connection. The page loads nothing from the
  network, and a check in the build refuses a template that references an external
  address.
- **Fail-closed behaviour.**
  - The gate fails when the head cannot be read, when the model has no digest, or when
    the page is missing.
  - A model, a note or a template that fails validation produces no page and a named
    reason.
  - A failed artifact publish leaves the committed page in place, and the session
    reports the failure on the work item.
  - A turn-end check that cannot run its rebuild refuses the turn and says why. If the
    harness lets the turn end anyway, the gate still fails on the stale page.
- **Abuse-case coverage.**

| # | Abuse case (requirements) | Mechanism | Negative test |
|---|---|---|---|
| 1 | Changed text contains HTML or script | Values are written as text; markup comes only from the template | Build a page from a fixture whose code, file name and note contain script; load it in a browser; no script runs |
| 2 | Data would end its script block | The renderer escapes closing sequences before embedding | A fixture with a script end tag in a body yields a page with one intact data block |
| 3 | A model or note names a path outside the repository or the change | Paths are compared against git's list of changed files | Notes with a climbing path, an absolute path and an unchanged file each refuse the build |
| 4 | Changed code contains instructions to an agent | The prompt marks code as data; notes cannot add structure | The rendered prompt keeps an injected instruction inside the data section; a note for an unknown declaration refuses the build |
| 5 | The page loads from the network | Self-contained template; build check for external addresses | A template with an external reference fails the build; the built page makes no request when opened offline |
| 6 | The change contains a credential-shaped value | Redaction before the page is written | A fixture with a token-shaped string yields a page with a visible mask and no token |
| 7 | A comment on the artifact is read as approval | Gates read only the pull request and the work item | A walk where an artifact comment says "approved" leaves the gate waiting |
| 8 | Parsing executes the code | The parser reads text only | A fixture that would write a marker file when imported leaves no marker after a build |

## Testing strategy

Unit tests cover the extractor with small fixture repositories in each of the four
languages and each of the three configuration formats, one fixture per kind of declaration and per kind of change. They cover
determinism by building twice and comparing bytes, and they cover every refusal of the
validator. Integration tests run `walkthrough build` and `status` against a fixture git
repository with several pull-request ranges, and walk both loops through the new node
with the page current, stale and absent. The rendered page is checked in a browser for
guided mode, explore mode, the internal switch, keyboard use and both themes, with
screenshots as evidence. Each abuse case above has a negative test. One performance run
builds a synthetic change of 5,000 lines in a repository of 200,000 lines. One install
check confirms the parser installs with no compiler on each supported platform.

The integration scenarios are:

- `Scenario: A changed enum, class and function each get a card`
- `Scenario: The same code builds the same bytes`
- `Scenario: A body change marks its explanation stale`
- `Scenario: A push after the walkthrough fails the briefing gate until the page is rebuilt`
- `Scenario: A turn cannot end while the page is stale`
- `Scenario: A changed YAML key gets a setting card with old and new values`
- `Scenario: Guided mode by module finishes a module before the next one`
- `Scenario: Committing the page does not make it stale`
- `Scenario: A pull request with no code change gets no tab and passes`
- `Scenario: A work item that unticks the walkthrough keeps today's briefing`
- `Scenario: The standalone command builds a page with no work item`

The executable detail belongs to `testing-plan.md`.

## Open questions

Each has the answer the implementation will assume if no one changes it.

1. **Does a removed declaration get a card?** Assumed yes: it shows the old signature,
   the label "removed", and who still uses it at the head. A removed function that is
   still called is worth a reviewer's attention.
2. **Do other changed files need explanations?** YAML, JSON and TOML changes do, as
   settings. For anything else the CLI cannot parse (a shell script, a Dockerfile),
   assumed no: it is listed under "other changed files", and the agent adds a model
   entry only for the ones that matter to the review.
3. **Should the human approval gate refuse an approval while the page is stale?**
   Assumed yes, as Requirement 6.6 says. The gate answers with the reason and the
   rebuild command, and the approval counts once the page is current.
4. **How large may one setting be?** Assumed: a section with more than 50 changed
   values shows the first 50 and a count, so a regenerated lock file does not flood the
   page. Lock files and generated files are listed, not explained.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.

### 2026-12-12 — approved

**@MadaraUchiha-314** wrote:

approved
