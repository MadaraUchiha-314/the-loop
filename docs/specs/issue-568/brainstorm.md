---
type: brainstorm
phase: brainstorming
workItem: issue-568
status: approved
approvedBy: ["MadaraUchiha-314"]
collaborators: [product-manager, architect]
overrides: {}
---

# Brainstorm: a code walkthrough for every pull request of a work item

## The short version

A large pull request is hard to review as a flat diff. The reviewer briefing helps, but
it is prose with a short list of stops, and nothing rebuilds it when the code changes.

I lean towards **building** a code walkthrough: one interactive page per work item, with
a tab per pull request and an overview tab that joins them. The page shows interfaces
first, how the changed functions call each other, and what each one does. A function's
body opens only when you ask for it. Tests get their own section.

The page is built in two parts. the-loop's CLI extracts the structure from the code, so
the same commit always gives the same structure. The agent writes only the short
explanations, and a gate rejects any explanation whose function has changed since.

No surveyed tool covers more than about a third of this, so buying is not an option.

Seven questions need your answer before requirements. They are listed under
[Open questions](#open-questions), each with the answer I will assume.

```mermaid
flowchart LR
  code[PR head commit] --> extract[CLI: extract structure]
  extract --> model[model.json<br/>functions, signatures, calls, tests]
  model --> notes[Agent: notes.json<br/>one explanation per function]
  model --> render[CLI: render fixed template]
  notes --> render
  render --> page[walkthrough.html<br/>committed]
  page --> artifact[Claude artifact<br/>one per work item]
  model --> gate{gate: built from<br/>this head?}
  gate -- no --> extract
```

## Problem / opportunity

Reviewing is now slower than writing. An agent writes a 2,000-line pull request in an
hour, and the author still has to understand it before approving. The reviewer briefing
(`templates/pr-briefing.md`) carries a guided tour and one mermaid change map. That is
enough for a small change and too thin for a large one, for three reasons:

- It lists a few `file:line` stops. It does not show which functions changed, what
  their signatures are, or what calls what.
- It is a markdown comment. You cannot hide detail, step through it, or filter it.
- No code rebuilds it. The skill says "post/update", and nothing checks that it was
  done. Today nothing in the-loop re-runs when a pull request gets new commits; the
  only staleness checks compare against the spec chain, never against the code.

The ticket asks for a visual, slide-like page that fixes all three, kept current by a
fixed mechanism instead of by the agent remembering.

## Context & constraints

**What exists and should be reused.**

- **The quiz is the closest precedent.** The agent fills a fixed, self-contained HTML
  template (`templates/quiz.html`), commits it under `docs/specs/<id>/quiz/`, and also
  publishes it as a Claude artifact when the artifact tool exists. A gate
  (`quiz-published`) checks the committed page, and a banner in each delivering pull
  request's description links it. The walkthrough can follow the same path.
- **The phase-selection comment** already offers `claude-artifact`, `claude-doc` and
  `quiz` as boxes. A new box is a known change across about ten files.
- **Each pull request already walks its own inner loop** (`pdlc-pr-loop`), with state
  under `pr-loops/pr-<n>/` in the origin repository. A per-pull-request node fits there.
- **Standalone commands exist** (`do-task`, `review-pr`), so a command that works
  without the full process has a pattern to follow.

**What does not exist.**

- the-loop has no code that parses source structure: no `ast`, no tree-sitter, no call
  graph. The CLI's runtime dependencies are pyyaml, fastapi, uvicorn, mcp and slack-sdk.
- There is no handling of a push to a pull request. A push reaches the session as a
  generic event prompt.

**Constraints.**

- the-loop is a plugin for any project, so the walkthrough cannot assume Python.
- An artifact page loads scripts only from a short CDN allow-list, and the standalone
  fallback must work offline. So the page is one self-contained file.
- The page shows source code, and code in a pull request is untrusted text. The page
  must escape it, as the quiz page does, and follow the same redaction rule before it is
  committed or published.
- Prompts and strings go in `cli/the_loop/prompts/` and `strings/en.json` (issue-540).

### Build or buy: the survey

**Verdict: build.** No surveyed tool has callers and callees for each function, a
public/internal toggle, bodies on demand, a tests section, or tabs per pull request.
Every open-source skill has the agent write the page, so none rebuilds
deterministically. The hosted products cannot be embedded in an artifact.

Licence and activity facts are from the GitHub API on 2026-12-10. Feature descriptions
come from READMEs and vendor pages, not from running the tools.

| Tool | Licence, status | What it does | Fit |
|---|---|---|---|
| [trailofbits/skills `review-walkthrough`](https://trailofbits.com/skills/review-walkthrough/) | CC-BY-SA-4.0, active | The agent writes a JSON step file; a script checks each patch against the diff and fills an HTML template | Closest architecture. No call graph, tests view or multi-PR view |
| [malav2110/explain-diff-html](https://github.com/malav2110/explain-diff-html) | MIT, active | Fixed HTML template plus agent prose; a validator re-reads each cited `file:line` | Good checking ideas. Output differs per run |
| [tirth8205/code-review-graph](https://github.com/tirth8205/code-review-graph) | MIT, active | Tree-sitter graph in SQLite: callers, callees, tests, blast radius; MCP server | Best ready-made call-graph source. Its HTML is a force graph, not a walkthrough |
| [dashed `code-walkthrough`](https://www.claudepluginhub.com/plugins/dashed-code-walkthrough-plugins-code-walkthrough) | Listed as MIT, no licence file | Self-contained HTML explainer with step-through code | Agent-written page, no call graph |
| [CodeRabbit Review](https://coderabbit.ai/blog/coderabbit-review-reads-a-pr-how-author-would-explain-it), [Devin Review](https://docs.devin.ai/work-with-devin/devin-review) | Proprietary, hosted | Regroup a PR into ordered groups with explanations | Same idea, cannot be embedded |
| [PR-Agent](https://github.com/The-PR-Agent/pr-agent) | MIT, active | PR descriptions and reviews as comments | Markdown comments, not a page |
| [CodeTour](https://github.com/microsoft/codetour) | MIT, near-dormant | `.tour` files played in VS Code | Editor-bound |

Not verified: Graphite "Code Tours" (the launch post returned 404), and whether GitHub
Copilot, Greptile, DeepWiki or Sourcegraph have a guided walkthrough.

**Building blocks worth adopting.**

| Part | Choice | Why |
|---|---|---|
| Python structure | stdlib `ast` | No new dependency |
| Other languages | tree-sitter (MIT, active) | One parser API for many languages |
| Diff rendering | hand-written, or diff2html (MIT) inlined | One JS file and one CSS file |
| Slide shell and call diagram | hand-written JS and SVG | Small; reveal.js and Mermaid add megabytes |

Rejected: stack-graphs (archived), pyan and universal-ctags (GPL), Code Hike (needs a
React build), CodeSurfer (dead since 2023).

**The pattern to copy** is the Trail of Bits split: a script owns the facts, the agent
owns only prose keyed to stable ids, and a renderer validates before it fills a fixed
template.

## Ideas & options

- **Option A — the agent writes the whole page, as it does the quiz.** Works for any
  language and is the least code. Rejected: two runs on the same commit give two
  different pages, a wrong caller list looks as confident as a right one, and the ticket
  asks for a deterministic result.

- **Option B — the CLI extracts and renders; the agent writes only explanations.** The
  CLI builds a model of the change: each changed function, its signature, its callers,
  what it calls, whether it is public, and which tests touch it. The agent adds one
  short explanation per function, keyed to the function and a hash of its body. The CLI
  renders both into a fixed template. Same commit, same structure. Cost: an extractor
  for each language, and a new dependency for languages other than Python.

- **Option C — adopt code-review-graph as the extractor.** It already resolves callers,
  callees and tests across languages. Rejected for now: it brings a SQLite store and an
  MCP server the-loop does not need, and it ties a gate to a third party's output
  format. Worth a second look if writing extractors proves expensive.

- **Option D — Option B with a declared fallback (the lean).** Where the CLI has an
  extractor, it builds the model. Where it has none, the agent writes the same model
  file by hand, the CLI validates every entry against the diff, and the page labels that
  part "structure written by the agent". The page and the gate are the same either way.

**How it stays current.** Three fixed mechanisms, none of which depends on the agent
remembering:

1. **A graph node, `code-walkthrough`**, in both the work-item loop and the
   pull-request loop, after the review chain and before `reviewer-briefing`. Its gate
   passes only when the committed page was built from the pull request's current code.
2. **A digest, not a commit id.** The model records a digest of the changed code files.
   Committing the page changes the head commit, so a commit id would never match.
3. **A rebuild after every push.** The plugin's existing post-push hook runs the CLI's
   build. The structure rebuilds with no agent involved. An explanation whose function
   body changed is marked stale on the page, and the gate blocks until the agent
   rewrites it.

**What the page looks like.**

- **Tabs:** one per pull request, plus an overview tab that shows the pull requests of
  the work item, what each delivers, and the calls that cross between them.
- **Two modes in each tab.** *Guided* is the slide show: one stop per slide, in call
  order from the entry point down, with arrow-key navigation. *Explore* is the map: all
  changed functions grouped by file, with the call diagram.
- **A function card** shows the signature, the explanation, "called by" and "calls".
  Each name in those lists is a link to that function's card. The body is collapsed.
- **Toggles:** show or hide internal functions; show the body as a diff or as the new
  code.
- **A tests section** per tab: each changed test, what it proves, and the functions it
  exercises, linked both ways.

**How it is offered.**

- A `code-walkthrough` box in the phase-selection comment, ticked by default.
- The page is always committed. When the session has the artifact tool, it is also
  published as one Claude artifact for the work item and republished to the same URL.
  Without the tool, the committed HTML is the only copy and the node still passes. This
  is the quiz's rule.
- A banner in each pull request's description links the page.
- A standalone command, `/the-loop:code-walkthrough <pull request or branch>`, builds
  the same page for any change, with no work item and no graph.

## Sketches & notes

One function card, in Explore mode:

```text
┌──────────────────────────────────────────────────────────────┐
│ quiz_published(ctx) -> HookResult          public · changed  │
│ graph/hooks/quiz.py                                          │
│                                                              │
│ Checks that the quiz page is committed and that its recorded │
│ location is a blob URL in this repository.                   │
│                                                              │
│ Called by   advance() · run_exit_chain()                     │
│ Calls       _read_record() · _is_blob_url()  (+2 internal)   │
│ Tested by   test_quiz_published_rejects_foreign_url  (+3)    │
│                                                              │
│ ▸ Show implementation          [ diff | new code ]           │
└──────────────────────────────────────────────────────────────┘
```

Files for one work item, all in the origin repository:

```text
docs/specs/<id>/walkthrough/
  pr-<n>.model.json     extracted by the CLI, one per pull request
  pr-<n>.notes.json     written by the agent, keyed by function and body hash
  walkthrough.html      rendered by the CLI from every model and notes file
docs/specs/<id>/evidence/code-walkthrough.md   location, artifact URL, digest per PR
```

Call edges found by name are approximate in a dynamic language. The page should say so
where an edge is a name match and not a resolved reference.

## Open questions

Each has the answer I will carry into requirements if you do not change it.

1. **Which languages get a CLI extractor first?** I assume Python through the standard
   library, and TypeScript/JavaScript through tree-sitter as an optional install. Every
   other language uses the agent-written fallback of Option D.
2. **How far do "called by" and "calls" reach?** The ticket lists "Who calls this
   function" and "This function is called by", which are the same direction. I assume
   you want both directions: callers and callees. I also assume callers are searched
   across the whole repository, and callees are listed one level deep.
3. **Is the generated HTML committed to the pull request?** I assume yes, as the quiz
   page is, marked as generated so GitHub collapses it in the diff. The alternative is
   to commit only the two JSON files and publish the page.
4. **Does the walkthrough replace the briefing's guided tour?** I assume no. The
   briefing stays as the short text summary and gains a link to the walkthrough.
5. **Is `code-walkthrough` a phase or a setting?** I assume one selectable phase, ticked
   by default, in both loops. Unticked, it is declared skipped like any phase.
6. **What happens on a pull request with no code change**, such as the spec-only pull
   request? I assume its tab says "no code changed" and its gate passes.
7. **How animated is "animated"?** I assume slide transitions and a call diagram that
   highlights the path as you step. I assume no generated video or GIF.

## Leaning / working hypothesis

Build Option D. The CLI gains a `walkthrough` verb that extracts, validates and renders.
The plugin gains a `code-walkthrough` command, a fixed HTML template, a graph node in
both loops with a freshness gate, a phase-selection box, and a banner on each pull
request. The agent's part shrinks to one explanation per changed function.

The cost is real: this is the first code in the-loop that parses source code, and it
adds a parser dependency for languages other than Python. I expect a risk tier of 3 or
above, delivered in more than one pull request: extractor and renderer first, then the
graph node and the hook.

## Hand-off → requirements

Carries forward:

- The two-part build: deterministic structure from the CLI, explanations from the agent,
  each explanation tied to a hash of its function's body.
- One page per work item: a tab per pull request and an overview tab.
- Guided and Explore modes; function cards with callers, callees and a collapsed body;
  the public/internal toggle; a tests section.
- Always a committed self-contained HTML file; a Claude artifact when the tool exists.
- A selectable `code-walkthrough` node in both loops, a digest-based freshness gate, and
  a rebuild after each push.
- A standalone command that needs no work item.
- Security: escape all code, apply the redaction rule, treat the model and notes files
  as untrusted input to the renderer.

Stays here as the record: Options A and C, the rejected libraries, and the survey table.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109). Append-only and attributed: an approval never silently
> discards a reviewer's suggestions, and the feedback travels with the document
> it concerns rather than living in a side-channel tracker.

### 2026-12-12 — approved

**@MadaraUchiha-314** wrote:

approved

address the comments i have added and let's move to requirements
