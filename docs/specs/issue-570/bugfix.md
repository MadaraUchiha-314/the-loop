---
type: bugfix
phase: requirements-definition
workItem: "issue-570"
status: draft                # draft | in-review | approved
approvedBy: []
severity: high               # every worktree spawn into a repository that ships grants is blocked
collaborators: [engineer]
overrides: {}
---

# Bugfix spec: a worktree spawn still stops at Claude Code's trust dialog

> Phase 1 of 3 for a bug (bugfix → design → tasks). Ticket:
> [#570](https://github.com/MadaraUchiha-314/the-loop/issues/570). Successor to
> [#136](https://github.com/MadaraUchiha-314/the-loop/issues/136).

## The short version

A session spawned into a git worktree stops at Claude Code's workspace-trust dialog when
the repository ships `.claude/settings.json` with `permissions.allow`. Nobody is there to
answer it, so the work item never moves.

`routing.harnessTrust` still writes its trust entries. Claude Code (seen on 2.1.345) now
reads the entry of the **repository root** for a worktree, and the-loop never writes that
one.

The fix: the trust step also writes `hasTrustDialogAccepted` on the repository root of
the spawn directory, for every `scope`. It keeps every entry it writes today.

Check first: Requirement 2 (under `scope: directory` this trusts the shared clone, which
is wider than the spawn directory) and the guards in Requirement 3.

```mermaid
flowchart LR
    S["spawn directory<br/>(a worktree)"] -->|"written today"| K1["projects[worktree]"]
    W["workspace root"] -->|"written today<br/>(scope: workspace-root)"| K2["projects[workspace root]"]
    R["repository root<br/>(the shared clone)"] -.->|"missing today,<br/>added by the fix"| K3["projects[repository root]"]
    K3 --> D{"Claude Code 2.1.345:<br/>show the trust dialog?"}
    K1 -.->|"no longer read<br/>for a worktree"| D
```

## Summary

Three sessions spawned in one cycle all stopped at the dialog. `~/.claude.json` held
`hasTrustDialogAccepted: true` for each worktree spawn directory and for the workspace
root. It held no entry for `<workspace-root>/<host>/<owner>/<repo>`, the shared clone
that the worktrees belong to.

The worktree strategy is the default (`workspace.strategy: worktree`), so this blocks
every auto-executed work item in a repository that ships permission grants. the-loop's
own repository is one.

Seen with the-loop 21.0.0 (the same logic is on `main`), Claude Code 2.1.345, macOS,
`routing.harnessTrust: { enabled: true, scope: workspace-root }`, `runner: tmux`.

## Steps to reproduce

Under a workspace root that is already trusted:

1. `git init main`. Add `.claude/settings.json` with
   `{"permissions":{"allow":["Write","Edit","Bash(npm:*)"]}}`. Commit.
2. `git worktree add ../wt -b wt`.
3. Start `claude` interactively in `wt`.
4. Add `projects["<abs path>/main"].hasTrustDialogAccepted = true` to `~/.claude.json`,
   with no entry for `wt`. Start `claude` in `wt` again.

## Expected vs actual

- **Expected:** after the-loop's trust step, a session in a worktree starts at the
  prompt.
- **Actual:** step 3 shows the dialog, although the parent root is trusted and (in
  the-loop's case) the worktree's own key is written:

  ```
  Accessing workspace:
  <workspace-root>/.worktrees/<host>/<owner>/<repo>/<slug>
  ⚠ This folder pre-approves 72 tool permissions in .claude/settings.json: ...
  This folder is part of the repository at:
  <workspace-root>/<host>/<owner>/<repo>
  Saying yes trusts that whole repository, including anything added there later, and its settings can run commands.
  ❯ No, continue without these permissions
    Yes, I trust this folder and its repository
  ```

  Step 4 shows no dialog. The repository root's key is the one that counts, and the
  worktree's own key does not suppress the dialog.

## Root cause (confirmed by the reporter's reproduction and by reading the code)

`ClaudeTrustStore.trust(cwd, root)` in `cli/the_loop/trust.py` writes
`hasTrustDialogAccepted` on two sets of keys only:

| Key | Written | Read by Claude Code 2.1.345 for the dialog, in a worktree |
|---|---|---|
| the spawn directory (`cwd`) | always (issue-136) | no |
| the workspace root (`root`) | under `scope: workspace-root` | no (an ancestor entry never suppressed this dialog) |
| the repository root of `cwd` | **never** | **yes** |

Issue-136 put the exact key on the spawn directory. That was correct for the Claude Code
builds of its time. Claude Code now treats a worktree as part of its repository and reads
the main worktree's key instead.

For the clone strategy the spawn directory is the repository root, so those spawns are
not affected.

## Requirements

"The repository root" of a directory means the root of the main worktree of the git
repository that the directory belongs to. For a directory in a plain clone, it is the
clone's top level. "The trust step" means the write that `routing.harnessTrust` makes
before a Claude Code session starts.

### Requirement 1 — the trust step also trusts the repository root of the spawn directory

#### Acceptance criteria (EARS)

1.1 WHEN the trust step runs for a spawn directory that is a linked git worktree THEN the
system SHALL write `hasTrustDialogAccepted: true` on the repository root's project key.

1.2 WHEN the trust step runs for a spawn directory that is a subdirectory of a
repository THEN the system SHALL write `hasTrustDialogAccepted: true` on the repository
root's project key.

1.3 The repository root's key SHALL be normalised like every other key the trust step
writes, its realpath alias included.

1.4 WHEN the spawn directory is itself the repository root (the clone strategy) THEN the
system SHALL write no key beyond the ones it writes today.

1.5 Criteria 1.1 to 1.4 SHALL hold on every path that runs the trust step for Claude
Code: a first spawn, a respawn, a pull request's own session, a checkpoint resume and a
standing session.

1.6 WHEN the repository root's key already holds the value THEN the system SHALL NOT
rewrite the config file for it.

### Requirement 2 — the repository root is trusted for every scope

#### Acceptance criteria (EARS)

2.1 WHEN `routing.harnessTrust.scope` is `directory` THEN the system SHALL still write
the repository root's key, AND SHALL NOT write the workspace root's key.

2.2 WHEN `routing.harnessTrust.scope` is `workspace-root` THEN the system SHALL write the
repository root's key in addition to the workspace root's key.

2.3 WHEN `routing.harnessTrust.enabled` is `false` THEN the system SHALL write no key,
as today.

### Requirement 3 — the new key is guarded and fails open

#### Acceptance criteria (EARS)

3.1 IF the repository root is the filesystem root or the home directory itself THEN the
system SHALL NOT write its key AND SHALL log a warning that names it.

3.2 IF the repository root cannot be resolved (the spawn directory is not in a git
repository, or its git metadata is unreadable, malformed or names a directory that does
not exist) THEN the system SHALL write the keys it writes
today AND SHALL NOT fail the spawn.

3.3 The system SHALL write `hasTrustDialogAccepted` on the repository root only. It SHALL
NOT write it on any other ancestor or sibling of the spawn directory because of this
change.

### Requirement 4 — what is written today is still written

#### Acceptance criteria (EARS)

4.1 The system SHALL keep writing `hasTrustDialogAccepted` and
`hasCompletedProjectOnboarding` on the exact spawn directory, so older Claude Code builds
still start unattended.

4.2 WHEN the trust step writes the repository root's key THEN the `workspace.trusted`
audit record SHALL name the repository root as well as the spawn directory.

### Requirement 5 — the fix stays fixed

5.1 A test SHALL show that a worktree spawn's trust write includes the main clone's path.
It SHALL fail before the fix and pass after.

5.2 A test SHALL show that a clone-strategy spawn writes no key beyond the spawn
directory (and the workspace root under `scope: workspace-root`).

5.3 A test SHALL show that `scope: directory` writes the repository root's key and not
the workspace root's.

5.4 A test SHALL cover each guard of Requirement 3.

5.5 Verification SHALL start Claude Code interactively in a worktree of a repository that
ships `permissions.allow`, after the trust step alone, and SHALL record that no trust
dialog appears.

## Security considerations

This change touches a trust boundary: it widens what the-loop pre-trusts in the
operator's own Claude Code configuration.

- **What widens.** Under `scope: directory`, trust was one entry per work item. It now
  also covers the shared clone, and through it every worktree of that repository. This
  is the directory Claude Code itself names in the dialog ("Yes, I trust this folder and
  its repository"), and no narrower key suppresses the dialog. Under
  `scope: workspace-root` the shared clone is already under a trusted root. A reviewer
  should confirm this widening is accepted (Requirement 2).
- **Untrusted actors.** The content of a repository is untrusted: anyone who can push to
  it controls its `.claude/settings.json`. That is unchanged. `harnessTrust` already
  accepts the dialog for the checkout, and this change accepts the same dialog on the
  key that Claude Code now reads.
- **Abuse case: steering the key.** The repository root is read from the checkout's git
  metadata. Committed repository content cannot set it: a `.git` entry cannot be
  committed. A process that can rewrite the checkout's `.git` file runs as the operator
  and can already edit `~/.claude.json` directly. So the lookup gives an attacker no new
  capability. Criterion 3.1 still refuses the two keys that would blanket-trust the
  machine.
- **Fail closed.** When the repository root cannot be resolved or is refused, nothing
  extra is trusted (criteria 3.1 to 3.3). The cost is the dialog, which is today's
  behaviour. The config file is still written only through the existing atomic,
  non-destructive writer.

## Out of scope

- The Codex adapter's trust write. The dialog and the key are Claude Code's.
- Answering a dialog that is already on screen. A session that is showing it still needs
  an answer or a restart.
- Removing trust entries that earlier versions wrote.
- A repository whose root is the home directory. Criterion 3.1 leaves its dialog in
  place.

## Open questions

None that block. The widening under `scope: directory` (Requirement 2) is the reporter's
own proposal in the ticket, and is called out for review on the pull request.
