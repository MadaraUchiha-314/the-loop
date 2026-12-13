---
type: design
phase: design
workItem: "issue-570"
status: draft                # draft | in-review | approved
approvedBy: []
overrides: {}
---

# Design: the trust step also trusts the repository root of the spawn directory

> Phase 2 of 3 (bugfix → design → tasks). Derives from [`bugfix.md`](bugfix.md), and is
> reviewed with [`testing-plan.md`](testing-plan.md).

## The short version

The Claude Code trust store gets one new step: **repository-root lookup**. Before it
writes, it asks git which main worktree the spawn directory belongs to. When the answer
is a different directory from the spawn directory, and is not `/` or the home directory,
the store adds `hasTrustDialogAccepted` on that directory's key to the same single write.

The lookup lives in the trust store, not in the dispatcher. Every caller of the trust
step (first spawn, respawn, pull-request session, checkpoint resume, standing session)
gets the fix with no change of its own. No config key, flag or event is added.

When git gives no answer, nothing extra is written and the spawn goes on as today.

Start at *Technology choices* (why git is asked, and why in the store), then *Security
design*.

```mermaid
flowchart TD
    C["a caller runs the trust step<br/>for a spawn directory"] --> L["repository-root lookup<br/>(ask git for the main worktree)"]
    L -->|"no answer: not a repository,<br/>git missing, error, timeout, bare"| W
    L -->|"same as the spawn directory"| W
    L -->|"/ or the home directory"| G["warn, drop it"] --> W
    L -->|"another directory"| A["add its key to the trust keys"] --> W
    W["one atomic write of ~/.claude.json<br/>(skipped when nothing changes)"] --> E["workspace.trusted<br/>names every directory trusted"]
```

## Interfaces

| Interface | Change |
|---|---|
| CLI | No change. |
| Configuration | No change. `routing.harnessTrust.scope` keeps its two values. Its meaning is restated: `scope` decides whether the **workspace root** is also trusted. The repository root of the spawn directory is trusted under both values. |
| Persisted format: Claude Code's user config (`~/.claude.json`, or the file `CLAUDE_CONFIG_DIR` selects) | One more key may be written: `projects["<repository root>"].hasTrustDialogAccepted = true`, plus the same flag on its realpath alias when that differs. Nothing else is written on that key; `hasCompletedProjectOnboarding` stays on the spawn directory only. |
| Event `workspace.trusted` | Same fields. Its `applied` note now also names the repository root when that key was written: "trusted `<spawn dir>` and its repository `<repository root>` in `<file>`". The text is in `strings/en.json`. |
| Event `workspace.trust_failed` | No change. A failed lookup is not a failure of the trust step. |
| Log | One warning when the repository root is refused as too broad. It names the directory. |
| User-visible behaviour | A Claude Code session in a worktree, or in a subdirectory of a repository, starts at the prompt instead of the trust dialog. |

## Architecture

The trust step has three layers today, and the change is in the lowest one only.

```mermaid
flowchart LR
    subgraph callers["Callers (unchanged)"]
        D["dispatcher:<br/>spawn, respawn,<br/>PR session"]
        K["checkpoint resume"]
        S["standing session"]
    end
    AD["Claude Code adapter<br/>(unchanged)"]
    subgraph store["Claude Code trust store"]
        L["repository-root lookup (new)"]
        T["trust write (extended)"]
    end
    D --> AD
    K --> AD
    S --> AD
    AD --> T
    T --> L
    L -->|"read-only git query"| GIT["git, in the spawn directory"]
    T -->|"atomic merge"| CFG["~/.claude.json"]
```

- **The lookup** answers one question: the main worktree of the repository that holds a
  directory, or nothing. It is read-only, has a short timeout, and never raises.
- **The trust write** builds its key list as today (the spawn directory, then the
  workspace root when the caller passes one), then appends the repository root's keys.
  Keys already in the list are not repeated, so a clone-strategy spawn, where the
  repository root is the spawn directory, writes exactly what it writes today.
- **Order of the guards.** The repository root is checked against the too-broad rule
  that already guards the workspace root. A refused root is logged and dropped; the rest
  of the write goes ahead.
- **One write.** All keys go through the existing atomic writer in one mutation, which
  is skipped when every value already holds. A second spawn into the same repository
  therefore writes only its own spawn-directory keys.

The Codex adapter does not use this store for its trust entry and is unchanged.

## Technology choices

| Choice | Chosen | Alternatives | Why |
|---|---|---|---|
| Where the repository root comes from | Ask git, from the spawn directory | The dispatcher passes the workspace's shared-clone path | The workspace path covers only dispatcher spawns under the worktree strategy. Standing sessions and subdirectory spawns have no such path. Git answers every case with one rule, and it is the same fact Claude Code reads. |
| Where the lookup lives | In the Claude Code trust store | In the dispatcher's pre-spawn step; in each adapter | Five call paths reach the store. A lookup in the store needs no new parameter on any of them, and the Codex adapter is not touched. |
| Which git query | The first entry of git's worktree list | The parent of git's common directory; parsing the `.git` file by hand | The first entry is the main worktree by definition, for a linked worktree, a subdirectory and a repository with a separate git directory alike. The common directory's parent is wrong for a separate git directory, and its absolute form needs git 2.31. Parsing `.git` re-implements git. |
| A bare repository's worktree | No extra key | Trust the bare directory | It is not known which key Claude Code reads there, and the-loop's workspace never makes one. Nothing is trusted on a guess. |
| Onboarding flag on the repository root | Not written | Write it, as the ticket's manual workaround does | The reporter's reproduction shows the trust flag alone removes the dialog. The onboarding screen is read from the spawn directory's key, which is still written. |
| A setting to turn the new key off | None | A third `scope` value | `enabled: false` already turns the whole step off. With the step on, a worktree spawn without this key cannot start unattended, so a setting would only select the broken state. |

The restated meaning of `scope` is recorded as a decision under `docs/decisions/`, which
revises decision-052 (issue-136).

## UI/UX design

N/A. The change has no user-facing surface of its own.

## Security design

The trust boundary named in `bugfix.md` is the operator's own Claude Code configuration:
what the-loop marks as trusted there without a person answering the dialog. It is
enforced as follows.

- **AuthN/AuthZ:** no change. The trust step runs only for a spawn the dispatcher or the
  standing-session command already authorized.
- **Input validation and injection surfaces:**
  - *The spawn directory* is passed to git as its working directory, never through a
    shell. Git's answer is used only as a path: it is normalised like every other key,
    then compared and written as a JSON key. It is never executed or interpolated into a
    command.
  - *Git's output* is parsed for exactly one line shape. Anything else is "no answer".
  - *Running git in a checkout* reads that checkout's git configuration. The-loop's
    workspace step already runs git there before the trust step, so this adds no new
    exposure.
- **Secrets handling:** none involved. The audit note holds paths only, as today.
- **Least privilege:** exactly one extra directory is trusted, the one Claude Code names
  in its dialog. No other ancestor or sibling is derived (criterion 3.3). The lookup is
  read-only.
- **Fail-closed behaviour:** no answer, an error, a timeout, a bare repository or a
  too-broad root all end in "write nothing extra" (criteria 3.1 and 3.2). The spawn is
  not failed, and the session then shows the dialog, which is the state before this
  change.
- **Abuse-case coverage:**

  | Abuse case | Mechanism | Negative test |
  |---|---|---|
  | A repository whose main worktree is `/` or the home directory makes the-loop blanket-trust the machine | The too-broad rule refuses that root before the write | The home directory as repository root, spawn in a subdirectory: no key for the home directory |
  | The lookup widens trust beyond the repository (a parent of the clone, a sibling) | Only git's main-worktree answer is used; no path arithmetic on it | A worktree spawn writes exactly the spawn keys, the workspace root (when in scope) and the repository root |
  | A broken or hostile checkout makes the lookup hang or crash and blocks every spawn | Timeout, and every lookup error is "no answer" | Git missing, git failing, and a non-repository directory each leave today's keys and a successful result |
  | Committed repository content steers the key | The repository root comes from git metadata outside the tracked tree; a `.git` entry cannot be committed | Covered by the mechanism; no test |

## Testing strategy

Unit tests on the trust store carry the requirements, against real git repositories
made in a temporary directory with a fake home, so no test touches the real
`~/.claude.json`: a linked worktree, a subdirectory, a plain clone, both scopes, each
guard, the realpath alias, the unchanged-file case and the audit note. One integration
scenario drives the dispatcher with the worktree strategy and reads the written config:
**"Scenario: a worktree spawn trusts the shared clone"**. The existing trust tests must
pass unchanged, which proves Requirement 4. A manual check with the real Claude Code
binary in a tmux pane proves the dialog is gone (criterion 5.5). The detail is in
[`testing-plan.md`](testing-plan.md).

## Open questions

None.

## Review comments

> Appended by the-loop's `record-feedback` hook when a human gate approves with
> comments (issue-109).
