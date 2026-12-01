# Finished work items are not rewritten

Work item issue-557, testing-plan activity T10 (Requirement 10.6). Run on 2026-11-30 in the work item's checkout.

## Command

```sh
git diff --stat origin/main...HEAD -- docs/specs ':!docs/specs/issue-557'
```

## Output

```text
(no output: no file under docs/specs/ outside issue-557 is changed)
```

The committed `work-item-state.json` files of earlier work items still name `spec-explainer`, `code-explainer` and `explainerExperiments`. They load: old names are translated when state is read (see the T10 run in [`unit.md`](unit.md)).
