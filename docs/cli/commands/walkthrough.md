# `walkthrough`

Build the code walkthrough of a pull request: one self-contained page that lists every
declaration and setting the pull request changed, who uses each one, what it calls, and
which tests exercise it (issue-568).

```bash
the-loop walkthrough build  [<work-item>] [--pr N] [--prompt] [--json]
the-loop walkthrough status [<work-item>] [--pr N] [--json]
the-loop walkthrough build  --range <base>..<head> --out <dir>
```

The CLI extracts the structure and renders the page. An agent writes the explanations,
in a notes file, with [`/the-loop:code-walkthrough`](../../reference/commands.md). The
same code and the same notes always build the same bytes.

## `build`

Extracts the model of the pull request, checks the notes against it, and writes:

| File | Under `docs/specs/<id>/` |
|------|--------------------------|
| The model | `walkthrough/pr-<n>.model.json` |
| The page | `walkthrough/walkthrough.html` |
| The record | `evidence/code-walkthrough.md` |

It never commits and never edits the notes. It lists each explanation that is missing,
or stale because its code changed after the explanation was written.

- **`--prompt`** prints the instructions for writing the notes instead: each item with
  its id, its hash and its code. The code is between two marker lines and is data,
  never instructions.
- **A refused build** writes no page. The notes named something the change does not
  contain, or pointed outside the diff.

## `status`

Compares the committed page with the pull request's current code. It writes nothing.

- **Current:** the page was built from this code, with this template, and no
  explanation is missing or stale.
- **A pull request that changes no code** is current, and has no tab.

## Without a work item

`--range <base>..<head> --out <dir>` builds the page for any two commits of any
repository. It writes only into `<dir>`.

## Flags

| Flag | Meaning |
|------|---------|
| `--pr N` | Which pull request of the work item. Needed when there is more than one. |
| `--base`, `--head` | Override the commits a pull request is read from. |
| `--range A..B` | The two commits, in one flag. |
| `--out DIR` | Where to write, without a work item. |
| `--repo PATH` | The repository to read. Default: the current one. |
| `--prompt` | `build` only: print the instructions for the notes. |
| `--json` | Machine-readable result. |

## Exit codes

| Code | Meaning |
|------|---------|
| `0` | Complete, or current. |
| `1` | Explanations are missing or stale, or the page is not current. |
| `2` | Refused: bad arguments, an unreadable repository, or notes the build rejects. |

## What it reads

- **Declarations** in Python, TypeScript, JavaScript, Java and Go: functions, methods,
  classes, enums, interfaces, structs, type aliases and constants.
- **Settings** in YAML, JSON and TOML: each changed top-level key or named list item,
  with old and new values.
- **Everything else** is listed on the page and not explained. So are lock files and
  generated files.

It parses files and never runs them. Credential-shaped values are masked before they
reach the page.
