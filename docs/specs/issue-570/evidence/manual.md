---
type: evidence
workItem: "issue-570"
---

# Manual check with the real Claude Code binary (T11)

Run on 2026-12-13, macOS, `claude --version`: `2.1.346 (Claude Code)`, fix at commit
`85e588a2`. `CLAUDE_CONFIG_DIR` pointed at an empty temporary directory, so the
operator's own configuration was not read or written. Temporary paths are shown as
`<tmp>`.

## Setup

```
git init main
# main/.claude/settings.json: {"permissions":{"allow":["Write","Edit","Bash(npm:*)"]}}
git commit
git worktree add ../wt -b wt
```

Both directories sit under `<tmp>/ws`.

## Before: today's keys only

`<tmp>/cfg/.claude.json` held the worktree's own key with both flags, and the parent
directory `<tmp>/ws` as a trusted root. No key for `<tmp>/ws/main`.

`claude` started in `<tmp>/ws/wt` in a detached tmux session. Pane capture:

```
 Accessing workspace:

 <tmp>/ws/wt

 Quick safety check: Is this a project you created or one you trust? (Like your own code, a well-known open source
 project, or work from your team). If not, take a moment to review what's in this folder first.

 Claude Code'll be able to read, edit, and execute files here.

 ⚠ This folder pre-approves 3 tool permissions in .claude/settings.json:
   Write, Edit, and Bash(npm:*)
 These will apply without asking. Only proceed if you trust this configuration.

 Security guide

 This folder is part of the repository at:
 │ <tmp>/ws/main
 Saying yes trusts that whole repository, including anything added there later, and its settings can run commands.

 ❯ No, continue without these permissions
   Yes, I trust this folder and its repository

 enter to confirm · esc to cancel
```

The dialog appears. This reproduces the ticket on 2.1.346.

## After: the fixed trust step alone

The Claude Code adapter's environment preparation was run for `<tmp>/ws/wt` with
`scope: directory` (the narrower scope) and the same `CLAUDE_CONFIG_DIR`. Its result:

```
ok=True
applied: trusted <tmp>/ws/wt and its repository <tmp>/ws/main in <tmp>/cfg/.claude.json
```

Keys in the config after it:

```json
{
 "<tmp>/ws/wt": {"hasTrustDialogAccepted": true, "hasCompletedProjectOnboarding": true},
 "<tmp>/ws": {"hasTrustDialogAccepted": true},
 "<tmp>/ws/main": {"hasTrustDialogAccepted": true}
}
```

(`<tmp>/ws` is left from the "before" step; `scope: directory` did not write it.)

`claude` started in `<tmp>/ws/wt` again. Pane capture:

```
 ▐▛███▛█   Claude Code v2.1.346
▝▜██████▀  Opus 5.5 · API Usage Billing
 ▝▝   ▝▝   <tmp>/ws/wt

▎ Auto mode is now Claude Code's default permission mode.
▎ Auto mode lets Claude handle permission prompts automatically. Claude checks each tool call for risky actions and
▎ prompt injection before executing, runs the ones it assesses as lower-risk, and blocks the rest.
▎ https://code.claude.com/docs/en/permission-modes

────────────────────────────────────────────────────────────────────────────────
❯
────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle) · ← for agents          Not logged in · run /login
```

No trust dialog. The session is at the prompt.

## Run three times

The check was run on the first draft of the fix (`db78b3ea`, which asked git for the
root), on the rework (`23c5c257`, which reads the `.git` entry) and on the final code
(`85e588a2`, after the critic's findings). All three runs gave the same result: the dialog
before, no dialog after.

## Not covered

The check did not go through a running daemon and a real work item. The first real
worktree spawn after release is the end-to-end proof.
