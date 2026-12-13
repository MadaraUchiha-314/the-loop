<!-- Authored per the the-loop:writing skill. -->

# Capability: code walkthrough

> One page per work item walks a reviewer through the code its pull requests change:
> every changed declaration and setting, who uses it, what it calls and which tests
> exercise it. The CLI extracts the structure and renders the page. An agent writes
> only the explanations.

## What it is

A reviewer of a large pull request reads a diff, which is ordered by file name. The
walkthrough orders the same change by structure, and it stays in step with the code.

| Piece | Path | Written by |
|---|---|---|
| the model | `docs/specs/<id>/walkthrough/pr-<n>.model.json` | `the-loop walkthrough build` |
| the notes | `docs/specs/<id>/walkthrough/pr-<n>.notes.json` | the agent |
| the page | `docs/specs/<id>/walkthrough/walkthrough.html` | `the-loop walkthrough build` |
| the record | `docs/specs/<id>/evidence/code-walkthrough.md` | `build` and `link` |

```mermaid
flowchart LR
  G["git: base..head"] --> X["extract<br/>(tree-sitter)"] --> M["model<br/>pr-N.model.json"]
  A["agent"] --> N["notes<br/>pr-N.notes.json"]
  M --> C{"notes match<br/>the model?"}
  N --> C
  C -- yes --> R["render<br/>one fixed template"] --> P["walkthrough.html"]
  C -- "missing or stale" --> A
  P --> K["gate: walkthrough-current"]
  P --> L["walkthrough link<br/>description block"]
```

## Current behaviour

### What the CLI extracts

- The CLI SHALL list every declaration a pull request added, changed or removed in
  Python, TypeScript, JavaScript, Java and Go: functions, methods, classes, enums,
  interfaces, structs, type aliases and constants, each with its signature, its
  visibility (public or internal) and its body as a diff.
- The CLI SHALL keep the diff of each module and each changed test file as a whole:
  hunks with three lines of context and their line numbers, so code outside any
  declaration is shown too. The diff does not follow the reader's git settings. More
  than 4,000 diff lines of one file are counted, not kept.
- The CLI SHALL mark, for each diff line, which parts are a comment, a string, a
  keyword, a number, a call or a type. Code is marked from its syntax tree; YAML, JSON
  and TOML are marked line by line. The page tokenizes nothing
  ([decision-164](../decisions/decision-164.md)).
- The CLI SHALL list every changed setting of a YAML, JSON or TOML file as a card with
  old and new values. A reordering or a comment is not a change. A value that changes
  only its type (`1` to `'1'`) is a change. A new or removed file
  is one card. A key that holds a dot is written in brackets (`x["a.b"]`), so it cannot
  share a path with a nested key. A setting with more than 50 changed values shows 50
  and a count. A data
  file of more than 500,000 values, aliases expanded, is listed and not compared.
- For each changed declaration the CLI SHALL list its users across the whole repository
  and what it calls, one level deep, and the test files that exercise it. An edge that
  rests on a name alone is marked approximate. In Go and Java a call to a name of the
  same package is resolved in the directory's other files, with no import.
- Lock files, generated files, test fixtures and data files kept with the tests SHALL be
  listed and need no explanation. A changed file in a language without an extractor is
  listed with its changed line ranges.
- No changed file SHALL be left out of the page. A data file with no changed setting, a
  file whose name is not valid UTF-8 or holds a line break, and the changed lines of a
  code file that are in a top-level statement outside every declaration are listed.
  Imports, comments, docstrings and Python's export list do not count as such lines.
- Declarations that share a name (a getter and its setter, an overload) SHALL be paired
  between the two versions by unchanged text first, then by order.
- The parser (tree-sitter and one grammar per language) is a required dependency
  ([decision-161](../decisions/decision-161.md)).
- The same code and the same notes SHALL build the same bytes on every platform. The
  model has sorted keys, no timestamp and no absolute path.

### What the agent writes

- One explanation per changed declaration, setting and test file, each tied to a hash
  of the text it explains. An internal constant needs none.
- The hash of a class covers the class's own lines and not its members. A change to one
  method does not ask for the words about the whole class again.
- IF a note explains something the change does not contain THEN the build SHALL refuse
  the whole notes file and name every such entry.
- An agent-written entry SHALL cover only code the CLI gave no card: a file it cannot
  extract, or the listed lines of a file that are outside every declaration. An entry
  with the id of a card, or over the lines of a declaration that has a card, is refused.
- The notes carry the reviewer briefing: the card, the review-effort score, key
  decisions, evidence links and open questions. The card and the score are required.
- `the-loop walkthrough build <id> --prompt` prints exactly what is still owed, with the
  code. An explanation that is not stale is never asked for again.

### The page

- One self-contained HTML file from one template shipped with the CLI. It loads nothing
  from the network. A template that could is refused at build time.
- One tab per pull request that changes code, and an overview with the calls between
  them. A pull request that changes no code gets no tab.
- Guided mode has **one stop per source file**
  ([decision-164](../decisions/decision-164.md)). A stop shows the whole diff of the
  file, open, with line numbers and syntax colours. The explanation of a changed
  declaration sits above the line the declaration starts on; its callers, callees and
  tests fold under it.
- A function or method that the pull request adds shows its interface only: its
  header and, in Python, its docstring. Its body is folded under a line that counts
  the hidden lines, and one click opens it. One switch, "New code: interfaces / Full",
  opens or folds every such body. Lines added to code that existed before stay open.
- Each note of a declaration that has callers or callees shows a call diagram: who
  calls it on the left, the declaration in the middle, what it calls on the right. A
  file stop shows the same one level up: the files that call into the file and the
  files it calls. The lines draw in when the diagram comes into view and a dot travels
  each line in the direction of the call. A node is a link when its target is in the
  change. A reader who asks the system to reduce motion gets the drawn diagram with no
  motion. At most five entries show on each side, then a count.
- All settings and data files share one stop, and all changed test files share one
  stop. A test file's diff is drawn when the reader opens it.
- The files come **by module** (default) or **by code flow**, which starts at the file
  of each entry point. Explore mode lists the same parts on one page, each opened where
  it stands. The notes of internal declarations are hidden on request; the diff stays.
- A page over its size limit SHALL leave out diffs, test files first, and say so. The
  explanations stay.
- Source text, names and notes reach the page as escaped data, never as markup.
  Credential-shaped values are masked by their form, and a setting value is masked
  when its key names a secret (`password`, `api_key`). The values of the machine's
  environment variables are not looked at, so the same input gives the same page on
  every machine.

### Staying current

- A page is **current** when the digest of the pull request's changed code files equals
  the digest in its model, the template version matches, no explanation is missing or
  stale, and the page equals a fresh render of its model and notes
  ([decision-162](../decisions/decision-162.md)). The spec folder is outside the digest,
  so committing the page does not make the page stale.
- The `code-walkthrough` node sits before `reviewer-briefing` in the work-item loop and
  in each pull request's loop. Its exit check, `walkthrough-current`, also runs on
  `reviewer-briefing` and on the human approval gate.
- The check SHALL fail closed: no page, no digest, an unreadable head, a page built but
  not committed, or a hand-edited page each block. A request for changes is never held.
- `the-loop sessions stop-check` SHALL rebuild a stale page in the session's checkout
  when a turn ends, and refuse the turn until the explanations are written and the
  folder is committed ([decision-163](../decisions/decision-163.md)).
- The phase is a row at phase-selection, ticked by default. A work item whose selection
  was frozen before the phase existed skips it as not offered. A pull request's loop
  follows its work item for this node.

### The briefing and the description

- A work item with a walkthrough SHALL post no separate reviewer briefing. The page's
  first stop is the briefing, with a map of the changed source files. The stops replace
  the guided tour, and the map replaces the change map.
- `the-loop walkthrough link <id> [--url <address>]` SHALL record the artifact link in
  the evidence record and keep one block at the top of the pull request description,
  between `<!-- the-loop:code-walkthrough -->` markers: the link, the committed page's
  path, how to open it, the card and the score.
- The link SHALL be a plain `https` address. The card is one line, cut to 600
  characters, and can neither mention a person nor close the block.
- The block is written only for a pull request of a registered work item, and only
  between one well-formed marker pair. The router drops the resulting description edit
  as the-loop's own.
- A work item that does not run the walkthrough writes the briefing as before.

### Outside a work item

- `the-loop walkthrough build --range <base>..<head> --out <dir>` builds the page for
  any two commits of any repository. It writes only into `<dir>`.

## Design

- Package: `cli/the_loop/walkthrough/` — `parser`, `declarations`, `settings`, `edges`,
  `extract`, `order`, `notes`, `render`, `build`, `verbs`, `turnend`, `prblock`, `gitio`,
  `workitem`.
- Command: [`the-loop walkthrough`](../cli/commands/walkthrough.md). Plugin command:
  `/the-loop:code-walkthrough`. Agent reference:
  `skills/the-loop/reference/walkthrough.md`.
- Gate: `cli/the_loop/graph/hooks/walkthrough.py`. Schemas:
  `cli/the_loop/schemas/walkthrough-model.schema.json` and
  `walkthrough-notes.schema.json`.
- Spec: [`docs/specs/issue-568/`](../specs/issue-568/).

## History

| Work item | What changed | Links |
|---|---|---|
| issue-568 | The code walkthrough (2026-12-12): the extractor for five languages and three data formats, the notes check, the page, `the-loop walkthrough build`, `status` and `link`, the `code-walkthrough` node in both loops, the `walkthrough-current` gate, the turn-end rebuild, and the briefing folded into the page. | [spec](../specs/issue-568/), [decision-161](../decisions/decision-161.md), [decision-162](../decisions/decision-162.md), [decision-163](../decisions/decision-163.md), [decision-164](../decisions/decision-164.md), [`walkthrough`](../cli/commands/walkthrough.md), [issue](https://github.com/MadaraUchiha-314/the-loop/issues/568) |
