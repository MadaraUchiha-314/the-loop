---
type: bugfix
phase: requirements-definition
workItem: "issue-576"
status: draft                # draft | in-review | approved
approvedBy: []
severity: high               # a multi-repository work item on GitHub Enterprise cannot leave implementation
collaborators: [engineer]
overrides: {}
---

# Bugfix spec: one repository, three names, on GitHub Enterprise

> Phase 1 of 3 for a bug (bugfix → design → tasks). Ticket:
> [#576](https://github.com/MadaraUchiha-314/the-loop/issues/576).

## The short version

On a GitHub Enterprise Server host, a work item delivered by pull requests in several
repositories cannot leave `implementation`. The parts of the-loop that touch a pull
request's inner-loop folder name the repository differently: some with the host
(`ghe.example.com/acme/api`), some without it (`acme/api`). Each spelling becomes a
different folder under `pr-loops/`, so a record written by one part is not found by the
next.

The fix: every part resolves a repository name to **one** folder, whichever spelling it
is given, and still finds state that an earlier version wrote under the other spelling.

Check first: Requirement 1 (one name, one folder) and abuse case A1 (a host that is not
this deployment's is refused, never dropped).

## Summary

Seen on the-loop 21.2.1 with GitHub issues on a GitHub Enterprise Server host. On
github.com the two spellings are the same string, so nothing breaks there.

Three things fail for the same work item:

| # | Part | It uses | Result |
|---|---|---|---|
| 1 | `the-loop graph pr-spec` | the `--pr-repo` text as given | The host form fails with `could not read  (GitHubApiError)`. The short form works and writes `pr-loops/acme__api/pr-20/`. |
| 2 | the `pr-spec-current` gate | the pull request ref's path, which carries the host | It looks in `pr-loops/ghe.example.com__acme__api/pr-20/` and blocks: `no PR spec is recorded`. Its own message names the command form that fails in row 1. |
| 3 | `the-loop graph repos` and `await-inner-loops` | the declaration with the host removed | `graph repos` stores `acme/api`. The loop the daemon started is in `pr-loops/ghe.example.com__acme__api/`. `graph complete` reports the same repository as both "waiting for an inner loop" and "has no inner loop yet". |

Rows 1 and 2 have a workaround (declare `pr-spec` skipped per pull request). Row 3 has
none, so the outer loop is stuck.

Four smaller defects were seen on the same path. They are in scope (Requirement 4).

## Steps to reproduce

Work item `issue-1` in `ghe.example.com/acme/hub`. Pull requests: `acme/hub#10` (the
origin) and `acme/api#20`. Names are placeholders.

1. Run `the-loop graph pr-spec issue-1 --pr 20 --pr-repo ghe.example.com/acme/api --checkout <dir>`.
   It fails: `could not read  (GitHubApiError)`.
2. Run the same command with `--pr-repo acme/api`. It records
   `pr-loops/acme__api/pr-20/pr-spec.json`.
3. Run `the-loop graph complete issue-1 --pr 20 --pr-repo ghe.example.com/acme/api`.
   The `pr-spec-current` gate blocks: `no PR spec is recorded`.
4. Run `the-loop graph repos issue-1 --repository ghe.example.com/acme/api`. It prints
   `declared: acme/api`.
5. Run `the-loop graph complete issue-1`. It names `ghe.example.com__acme__api/pr-20` as
   an unfinished loop and `acme/api` as a declared repository with no loop.

## Expected vs actual

- **Expected:** a PR spec that was recorded is found by its gate. A declared repository
  is matched to its inner loop. A command that a gate message prints works when it is
  pasted.
- **Actual:** as in the table above.

## Root cause (confirmed by reading the code; to be reproduced in a test)

A repository name becomes a folder through `repo_state_key`
(`cli/the_loop/graph/hooks/loops.py`). It joins every `/`-separated segment with `__`,
so `ghe.example.com/acme/api` and `acme/api` give two folders. Nothing brings a name to
one spelling before that call, and the callers disagree:

```mermaid
flowchart LR
  A["daemon: pull request ref path<br/>ghe.example.com/acme/api"] --> K
  B["gate pr-spec-current: pull request ref path<br/>ghe.example.com/acme/api"] --> K
  C["graph pr-spec --pr-repo<br/>text as typed"] --> K
  D["graph repos: host removed<br/>acme/api"] --> K
  K["repo_state_key"] --> F1["pr-loops/ghe.example.com__acme__api/"]
  K --> F2["pr-loops/acme__api/"]
```

- **Row 1.** `graph pr-spec` splits `--pr-repo` at the first `/` to call the GitHub
  API, so the host form asks for owner `ghe.example.com`, repository `acme/api`.
  `ref_for` refuses a host-qualified name and returns an empty ref, which is the blank
  in `could not read  (…)`.
- **Row 2.** The gate takes the repository from `WorkItemRef.path`, which writes the
  host whenever it is not github.com. The comparison with the origin repository
  (`acme/hub`, read from the `origin` remote without its host) then also fails, so the
  origin's own pull request is treated as one in another repository.
- **Row 3.** `declare_repos` validates the name, then stores `owner/repo` only.
  `await-inner-loops` builds the folder key from that stored value.

## Requirements

### Requirement 1 — one repository name resolves to one inner-loop folder

**User story:** As an operator on GitHub Enterprise, I want the-loop to treat
`ghe.example.com/acme/api` and `acme/api` as the same repository, so that a record
written by one command is found by every other part.

#### Acceptance criteria (EARS)

1. WHEN a repository on this deployment's GitHub host is named with the host or without
   it THEN the system SHALL resolve both spellings to the same inner-loop state folder.
2. The rule in 1.1 SHALL hold for every part that reads or writes under `pr-loops/`:
   the `graph` verbs that take `--pr-repo` (`advance`, `complete`, `skip`, `force`,
   `pr-spec`, `show`, `status`), `the-loop check`, the daemon when it starts or advances an inner loop, the
   `pr-spec-current` gate, `await-inner-loops`, and `graph repos`.
3. WHEN `the-loop graph pr-spec` is run with `--pr-repo` in the host-qualified spelling
   THEN the system SHALL read the pull request and record its PR spec, as it does for
   the short spelling.
4. WHEN a PR spec is recorded for a pull request, with either spelling THEN the
   `pr-spec-current` gate SHALL find that record.
5. WHEN a pull request is in the work item's origin repository THEN the system SHALL
   treat it as an origin pull request, whether the repository is named with the host,
   without it, or not at all.
6. WHEN a repository is declared with `graph repos`, with either spelling, and an inner
   loop exists for a pull request in that repository THEN `await-inner-loops` SHALL
   match the two, and SHALL NOT report the repository as having no inner loop.
7. WHEN a message from the-loop prints a command THEN that command SHALL succeed as
   printed, for the same pull request.
8. On github.com the folder names and the command output SHALL stay as they are today.

### Requirement 2 — state written by an earlier version is still found

**User story:** As an operator with a work item already in flight, I want the fix not to
lose the inner-loop state that 21.2.1 wrote, so that I do not have to move folders by
hand.

#### Acceptance criteria (EARS)

1. WHEN inner-loop state or a PR-spec record exists under the folder of either spelling
   THEN the system SHALL read it after the upgrade.
2. WHEN state for the same pull request exists under both spellings THEN the system
   SHALL count it as one inner loop, not two.
3. WHEN the two folders of 2.2 disagree THEN the system SHALL NOT report the loop as
   finished unless the state it resolves to says so, and SHALL name both folders in its
   message.
4. The system SHALL NOT delete or move an existing state folder without leaving the
   state readable at the place it resolves to.

### Requirement 3 — the fix stays fixed

#### Acceptance criteria (EARS)

1. The fix SHALL include regression tests that fail before it and pass after it, one
   for each row of the Summary table, run with a GitHub Enterprise host configured.
2. The tests SHALL cover the origin repository's pull request and a contributing
   repository's pull request.
3. The existing github.com tests for the multi-repository layout SHALL pass unchanged.

### Requirement 4 — the four smaller defects

**User story:** As an agent following the-loop's own instructions, I want each command
it tells me to run to do what the instruction says.

#### Acceptance criteria (EARS)

1. WHEN `graph complete <id> --pr <n>` is run for an inner loop that has no state yet
   THEN the system SHALL say that `graph advance` starts the loop, and SHALL NOT leave a
   `work-item-state.lock` or any other file in a folder it otherwise did not create.
2. The `derive-pr-spec` command's last step SHALL name a command that works for a loop
   in the state that step leaves it in.
3. WHEN a `graph` verb is run with `--pr-repo` naming the origin repository THEN the
   system SHALL use the origin pull request's existing state, and SHALL NOT create a
   second state file for the same pull request (a case of 1.5).
4. WHEN `graph skip` is run with `--pr` and without `--ref` from the work item's
   checkout THEN the system SHALL derive the pull request's ref and post the audit
   comment there, as the other `graph` verbs do.
5. WHEN a PR-spec file still holds the template's guidance comment THEN
   `graph pr-spec` SHALL NOT report the comment's example citation
   (`[wi:design#<slug>]`) as an unresolved citation.

## Security considerations

**The fix touches one trust boundary: a repository name becomes a directory name.** No
new input, privilege or secret is added.

- **Actors and trust.** A repository name arrives from an operator's `--pr-repo` or
  `--repository` argument, from an agent running those verbs, and from a webhook or
  poller payload through a pull request ref. The payload and the agent's argument are
  untrusted.
- **Trust boundary.** `repo_state_key` validates each segment and rejects, never
  rewrites. Bringing two spellings to one folder adds a rewrite step in front of it, and
  that step is the risk: a rewrite that drops a host it does not know would file one
  repository's state under another's name.
- **Sensitive data.** None. State folders hold node names and timestamps.

### Abuse cases (EARS)

- **A1.** WHEN a repository name carries a host that is not this deployment's GitHub
  host THEN the system SHALL refuse the name, and SHALL NOT treat it as the same
  repository on this deployment's host.
- **A2.** WHEN a repository name has a segment that is `.`, `..`, empty, or outside
  `[A-Za-z0-9._-]` THEN the system SHALL refuse it before any path is built, as it does
  today.
- **A3.** WHEN a name has more segments than `host/owner/repo` THEN the system SHALL
  refuse it.
- **A4.** WHEN this deployment's GitHub host cannot be determined and a name carries a
  host THEN the system SHALL refuse the name. It SHALL NOT guess that the host is this
  deployment's.
- **A5.** WHEN two folders exist for one pull request (Requirement 2.2) THEN an
  unfinished or unreadable state in either SHALL hold the outer gate. A folder that an
  attacker cannot write is not made writable by this change.

**Fail closed.** A name that does not resolve is an error naming the value. It is never
a silent fallback to the origin repository or to the unqualified layout.

## Out of scope

- A work item whose pull requests are on two different GitHub hosts. One deployment has
  one GitHub host today.
- The PR spec's own folder in a contributing repository
  (`docs/specs/<owner>__<repo>__<id>/pr-<n>/`). It is built from the origin's short
  name and is not reported as broken. The design confirms this and changes it only if
  the same defect is found there.
- Jira-ticketed work items, beyond keeping their tests green.
- A tool that moves old state folders. Requirement 2 is met by reading both.

## Open questions

None that block. The design chooses which spelling is the one written to disk; the
recommendation is the short `owner/repo`, because it leaves every github.com folder and
every stored `repos` declaration as it is.
