<!-- Written per the `the-loop:writing` skill. -->

# Decision 164: The walkthrough has one stop per source file, with its whole diff

- **Status:** accepted
- **Date:** 2026-12-13
- **Deciders:** MadaraUchiha-314 (asked for the change on PR #571), the-loop (the design)
- **Work item:** [issue-568](https://github.com/MadaraUchiha-314/the-loop/issues/568)
  (PR #571)
- **Spec:** [`docs/specs/issue-568/`](../specs/issue-568/)
- **Related:** [decision-161](decision-161.md), [decision-162](decision-162.md)

## The short version

A stop of the walkthrough is one source file. It shows the whole diff of that file,
open and syntax highlighted. The explanation of each changed declaration sits above
the line the declaration starts on.

All settings files share one stop, and all test files share one stop.

## Context

The approved design gave every changed declaration its own stop, with the code behind
a "Show body" button. On PR #571 that made 380 stops for 20 new source files. The
author wrote: "It should be much simpler. For example, instead of going function by
function, can we show all the diffs of a module in a single page. Also I am not seeing
diffs, diffs are important. Syntax highlighting is also important."

The approved `design.md` is locked, so this record and the capability doc carry the
change.

## Decision

- **One stop per source file.** The stop shows the file's diff as hunks with three
  lines of context and both line numbers. Code outside any declaration is in it.
- **Explanations stay per declaration.** A note goes above the line its declaration
  starts on. A removed declaration is placed by its lines in the old file. Callers,
  callees and tests fold under the note.
- **Settings share one stop; tests share one stop.** A test file's diff is drawn when
  the reader opens it.
- **The CLI computes the colours.** For each diff line the model holds which parts are
  a comment, a string, a keyword, a number, a call or a type. Code is marked from the
  syntax tree the extractor already builds; YAML, JSON and TOML are marked line by
  line. The page applies the marks and tokenizes nothing.
- **The diff is deterministic.** Git is asked with every option it would otherwise
  read from the reader's settings.
- **Removed:** the stop per declaration, the "Diff / New code" switch, and the call
  diagram of single declarations. The map of source files stays on the briefing stop.

On PR #571 the page went from 380 stops to 33: the briefing, 29 source files, settings,
tests and other files.

## Added after the author read the new page

The author then asked for interfaces only on new code: reading the whole body of a new
function, class or module does not make sense, and reading lines added to existing
code does. So a function or method that the pull request adds shows its header (and,
in Python, its docstring) and folds its body. One click opens one body, and one switch
on the page opens or folds all of them. The page starts on "interfaces". Changed lines
of a declaration that existed before are never folded. A class or enum that is new
keeps its own lines open, because its fields and values are its interface; its new
methods fold. The model records the last line of each callable's interface
(`headLine`); the explanations do not change.

The author also asked for an animated view of who calls a function and what it calls,
whenever a module or a function is in view, and for a modern, minimal look. So each
note and each file stop draws a call diagram from the callers and callees the model
already holds, as inline SVG with CSS transitions and one SVG motion element per line.
The page still loads nothing. The folded lists of callers, callees and tests stay
under the diagram, because the diagram shows at most five entries a side. The look is
a new style sheet in the same template; the structure of the page does not change.

## Consequences

- The model is about twice as large, because it holds each file's diff and marks as
  well as each declaration's body. The body is still what the agent explains from.
- A build asks git for one diff per changed file. On PR #571 a build takes about 12 s,
  of which git takes 8 s.
- A page over its size limit leaves out diffs, test files first. The explanations stay.
- The number of explanations per build does not change.

## Alternatives considered

- **Highlight in the page with a tokenizer written in JavaScript.** Rejected: a hunk
  that starts inside a docstring or a block comment cannot be coloured correctly
  without the rest of the file. The CLI has the syntax tree and knows.
- **Load a highlighting library in the page.** Rejected: the page loads nothing from
  the network, and that is a security rule of the design.
- **Keep one stop per declaration and open the body by default.** Rejected: it keeps
  380 stops.
- **One explanation per file.** Not chosen now. It would cut the output tokens of a
  build by a large factor, and it is offered to the author on PR #571.
