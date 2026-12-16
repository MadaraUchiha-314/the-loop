---
type: design
phase: design
workItem: "issue-576"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Design: one repository, three names, on GitHub Enterprise

> Phase 2 of 3 (bugfix → design → tasks). Derives from [`bugfix.md`](bugfix.md), whose
> approval gate was declared skipped at phase selection. Reviewed with
> `testing-plan.md`.

## The short version

One new step, the **repository resolver**, stands in front of every place that turns a
repository name into a `pr-loops/` folder. It accepts `owner/repo` or
`host/owner/repo`, refuses a host that is not this deployment's, and returns the short
`owner/repo`. Every caller uses its answer, so every caller reaches the same folder.

The short spelling is the one written to disk. That leaves every github.com folder and
every stored `repos` declaration as it is.

State that 21.2.1 wrote under a host-qualified folder is not moved. A second step, the
**folder lookup**, returns the folder that already holds a pull request's state, and
the short folder when none does.

Start at [Interfaces](#interfaces), then the two decisions a reviewer may disagree
with: no migration, and "two folders with state hold the gate" (Technology choices,
rows 3 and 4).

## Interfaces

### CLI

- **`--pr-repo` and `--repository`** accept `owner/repo` and `host/owner/repo` on every
  `graph` verb. Both give the same result. `host` must be this deployment's GitHub
  host.
- **A name with another host** is refused with an error that names the value and this
  deployment's host. Nothing is written.
- **`--pr-repo` naming the origin repository** is the same as leaving `--pr-repo` out.
- **`graph repos`** output: no change. It already prints `owner/repo`.
- **`graph complete --pr <n>` for a loop with no state** says the loop has not started
  and names `graph advance` with the same flags. It writes nothing.
- **`graph skip --pr <n>`** posts its audit comment on the pull request when `--ref` is
  left out, as the other verbs do.
- **`graph pr-spec`** reads no citation from inside an HTML comment.
- **Commands printed in gate messages** use the short spelling.

### Configuration

No change. The deployment's GitHub host is the one the-loop already resolves
(`integrations.github.host`, the API base URL, `GH_HOST`, the `origin` remote).

### API and schema

No change. Refs keep their form (`github:[host/]owner/repo#n`). The control-plane API's
`prRepo` fields accept both spellings, as the CLI does.

### Persisted formats

- **New inner-loop state** is written under `pr-loops/pr-<n>/` for the origin
  repository and `pr-loops/<owner>__<repo>/pr-<n>/` for any other. This is the
  github.com layout, now also used on GitHub Enterprise.
- **Existing state** under `pr-loops/<host>__<owner>__<repo>/pr-<n>/`, or under
  `pr-loops/<owner>__<repo>/pr-<n>/` for the origin repository, is read and updated
  where it is. No file is moved or deleted.
- **`repos` in `work-item-state.json`**: no change (`owner/repo`).
- **`pr-spec.json`**: no change to its content. It is written into the folder the
  lookup returns.

### User-visible behaviour

- A PR spec recorded with either spelling is found by `pr-spec-current`.
- `await-inner-loops` reports one repository once. When two folders hold state for the
  same pull request and one is unfinished, its message names both folders and says they
  are the same pull request.
- The work-item review's pull-request suggestions name the right repository for a
  host-qualified folder.
- The `derive-pr-spec` command's last step says: `graph complete`, or `graph advance`
  when the pull request's loop has not started.

## Architecture

**Two steps, in one place, used by every reader and writer.** Today each caller builds
the folder itself from whatever spelling it holds. After the change each caller hands
the name to the resolver, and asks the lookup for the folder.

```mermaid
flowchart LR
  subgraph callers [Callers]
    V["graph verbs<br/>--pr-repo, --repository"]
    D["daemon<br/>pull request ref"]
    G["gates<br/>pr-spec-current, await-inner-loops"]
    R["review scope<br/>folder names"]
  end
  V --> RES
  D --> RES
  G --> RES
  R --> RES
  RES{"Repository resolver<br/>host is this deployment's?"}
  RES -- no --> ERR["refuse, name the value"]
  RES -- yes --> SHORT["owner/repo"]
  SHORT --> ORI{"origin repository?"}
  ORI -- yes --> LK
  ORI -- no --> LK
  LK["Folder lookup<br/>existing state wins"] --> F1["pr-loops/pr-n/<br/>origin"]
  LK --> F2["pr-loops/owner__repo/pr-n/<br/>new state, other repository"]
  LK --> F3["pr-loops/host__owner__repo/pr-n/<br/>state from 21.2.1, read in place"]
```

**The repository resolver.** Input: a name and this deployment's host. It splits the
name into an optional host, an owner and a repository, validates each part with the
grammar the-loop already uses for the `repositories` config, and compares the host,
ignoring case. Its answer is `owner/repo`. The origin repository's name goes through
the same step, so the "is this the origin?" comparison is between two short names. It
sits where a runtime is built, which every `graph` verb and the daemon already pass
through, and in the two gates and the review hook that read folders without a runtime
of that pull request.

**The folder lookup.** Input: the spec folder, a short name, a pull request number, the
origin's short name and the host. It lists the folders a pull request's state may be
in, in this order:

| Pull request in | Candidates, in order |
|---|---|
| the origin repository | `pr-<n>/`, `<owner>__<repo>/pr-<n>/`, `<host>__<owner>__<repo>/pr-<n>/` |
| another repository | `<owner>__<repo>/pr-<n>/`, `<host>__<owner>__<repo>/pr-<n>/` |

The host-qualified candidate exists only on a host other than github.com. The lookup
returns the first candidate that holds a state file, and the first candidate when none
does. A PR-spec record and a declared skip are searched for in all candidates, as the
`pr-spec-current` gate does today for its two.

**`await-inner-loops`** groups the folders under `pr-loops/` by pull request: it
removes this deployment's host prefix from a folder name, and treats the origin's
qualified folder as the origin's. A group is one inner loop. It is finished only when
every state file in it is finished. A declared repository has a loop when a group
exists for it.

**Why here and not inside the folder-name function.** The function that makes a folder
name from a repository name is the filesystem trust boundary. It rejects and never
rewrites, and it does not know the deployment's host. The resolver is a separate step
in front of it, so that boundary stays as strict as it is.

### Requirement to component

| Requirement | Component |
|---|---|
| 1.1, 1.2, 1.3 | Repository resolver where a runtime is built; `graph pr-spec` uses its answer for the API call and the ref |
| 1.4 | `pr-spec-current` resolves the ref's repository, then uses the folder lookup |
| 1.5, 4.3 | Resolver on both names; an origin match selects the unqualified layout |
| 1.6 | `await-inner-loops` grouping |
| 1.7 | Gate messages print the short spelling |
| 1.8 | The host-qualified candidate exists only off github.com; all else is today's layout |
| 2.1, 2.4 | Folder lookup: existing state wins, nothing is moved |
| 2.2, 2.3 | `await-inner-loops` grouping and its message |
| 4.1 | A verb that finds no inner-loop state returns before it takes the state lock |
| 4.2 | `commands/derive-pr-spec.md` |
| 4.4 | The pull request's ref is built from the short name, so it is no longer empty; `graph skip` uses it |
| 4.5 | The citation reader skips HTML comments, as it skips fenced blocks |

## Technology choices

| # | Choice | Chosen | Alternatives | Why |
|---|---|---|---|---|
| 1 | Spelling written to disk | Short `owner/repo` | Host-qualified everywhere | Short is what github.com deployments and every stored `repos` declaration already use, so only GitHub Enterprise state changes. One deployment has one host, so the host adds no information. |
| 2 | Where names are unified | One resolver in front of the folder-name function | Make every reader try both folders; make the folder-name function drop hosts | One step is one place to test and one place to refuse a foreign host. Dropping hosts inside the trust boundary would turn a rejecting function into a rewriting one. |
| 3 | State from 21.2.1 | Read in place through the lookup | Move folders on first use; a migration verb | A move changes committed files in the operator's repository without a commit they asked for. Reading in place needs no action from them. |
| 4 | Two folders with state for one pull request | One loop; the gate holds until every state file is finished; the message names both | Prefer the newer file; prefer the short folder | Choosing a winner can pass the gate on the wrong file. Holding is the safe direction, and the operator removes the stray folder. The fix stops new stray folders from being created. |
| 5 | Parser for `[host/]owner/repo` | The existing one used for the `repositories` config | A new regular expression | One grammar for a host and a GitHub name already exists. |

Row 1 is a durable choice. It is logged under `docs/decisions/` with the implementation.

## UI/UX design

N/A. A CLI and daemon change with no visual surface.

## Security design

**One boundary, enforced in two layers: the resolver refuses, then the folder-name
function validates.**

- **AuthN/AuthZ.** No change. No verb gains a privilege, and no check moves.
- **Input validation and injection surfaces.** The untrusted inputs are `--pr-repo`,
  `--repository`, and the repository part of a pull request ref from a payload. Each
  goes through the resolver before it reaches a path, a ref or an API call. The
  resolver accepts two or three `/`-separated parts only. Each part is validated
  against the existing host and GitHub-name grammar. The answer then goes through the
  existing folder-name function, which again rejects `.`, `..`, empty parts and
  anything outside `[A-Za-z0-9._-]`. Path injection is the surface; there is no shell,
  SQL or prompt surface here.
- **Secrets handling.** No change. No secret is read or written.
- **Least privilege.** The change reads and writes only under the work item's own
  `pr-loops/` folder, as today.
- **Fail-closed behaviour.** A name the resolver refuses raises an error that names the
  value. The verb exits non-zero and writes nothing. In the daemon the event is logged
  as a graph fault and no state is created. In a gate the pull request is reported as
  not addressable and the gate blocks. There is no fallback to the origin repository
  or to the unqualified layout.
- **Abuse-case coverage.**

| Abuse case | Mechanism | Negative test |
|---|---|---|
| A1 foreign host | Resolver compares the host with the deployment's and refuses a mismatch | A name with another host is refused by the resolver, by a `graph` verb and by the gate; no folder is created |
| A2 bad segment | Resolver grammar, then the folder-name function | `..`, `.`, an empty part and a part with `%` or a space are each refused |
| A3 too many parts | Resolver accepts two or three parts only | A four-part name is refused |
| A4 host unknown | The host resolution always answers, with github.com when nothing is configured; a name with any other host then fails A1 | With no host configured, a name with an enterprise host is refused |
| A5 two folders | `await-inner-loops` grouping: every state file in a group must be finished; an unreadable file counts as unfinished | A finished short folder with an unfinished or corrupt host-qualified folder for the same pull request holds the gate |

## Testing strategy

Unit tests cover the resolver (both spellings, case, each abuse case) and the folder
lookup (each row of the candidates table, with state in the first, the second, both
and neither). Integration tests run the real `graph` verbs and gates against a
temporary spec folder with a GitHub Enterprise host configured and a stub GitHub
client, one scenario per row of the bugfix's Summary table and one per smaller defect:
`Scenario: a PR spec recorded with the host spelling is found by its gate`,
`Scenario: a PR spec recorded with the short spelling is found by its gate`,
`Scenario: the origin's pull request named with --pr-repo uses the origin's state`,
`Scenario: a declared repository is matched to a loop the daemon started`,
`Scenario: state written by 21.2.1 under a host-qualified folder is still used`,
`Scenario: two folders for one pull request hold the gate and are both named`,
`Scenario: a repository on another host is refused and nothing is written`,
`Scenario: graph complete on a loop that has not started writes nothing`. Each fails
before the fix. The existing github.com multi-repository tests run unchanged and prove
1.8. The executable detail is in `testing-plan.md`.

## Open questions

None.

## Review comments
