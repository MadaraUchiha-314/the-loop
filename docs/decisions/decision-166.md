<!-- Written per the `the-loop:writing` skill. -->

# Decision 166: The short `owner/repo` names a repository under `pr-loops/`, on every host

- **Status:** accepted
- **Date:** 2026-12-15
- **Deciders:** the-loop (the design); MadaraUchiha-314 (reported the defect and asked
  for one spelling)
- **Work item:** [issue-576](https://github.com/MadaraUchiha-314/the-loop/issues/576)
  (PR #577)
- **Spec:** [`docs/specs/issue-576/`](../specs/issue-576/)
- **Related:** refines [decision-069](decision-069.md) (issue-183, the multi-repository
  layout)

## The short version

A repository may be named `acme/api` or `ghe.example.com/acme/api`. One resolver brings
both to `acme/api` before the name becomes a folder under `pr-loops/`, and refuses a
host that is not this deployment's. Folders that 21.2.1 wrote with the host in their
name are read where they are.

## Context

Decision-069 keyed a contributing repository's inner-loop state by
`<owner>__<repo>`. On github.com a repository has one spelling, so nothing else was
needed. On GitHub Enterprise a pull request's ref carries the host, an operator's
`--pr-repo` may or may not, and `graph repos` stored the name without it. Each caller
built the folder from the spelling it held, so the daemon, the `pr-spec-current` gate,
`graph pr-spec` and `await-inner-loops` read and wrote different folders, and a
multi-repository work item could not leave `implementation`.

## Decision

- **One resolver, in front of the folder-name function.** It accepts two or three
  `/`-separated parts, validates each with the existing host and GitHub-name grammar,
  compares the host with the deployment's (case ignored) and answers `owner/repo`. The
  folder-name function stays as it is: it validates and never rewrites.
- **The short spelling is written to disk.** It is what github.com deployments and every
  stored `repos` declaration already use. One deployment has one GitHub host, so the
  host adds no information to a folder name.
- **A foreign host is refused, never dropped.** `graph repos` dropped it before this
  change, which filed `evil.example/acme/api` as `acme/api`.
- **No migration.** A lookup lists the folders a pull request's state may be in and
  uses the first that holds state.
- **Two folders with state for one pull request are one loop**, finished only when both
  are. The gate names both and the operator removes the stray one.

## Alternatives

| Alternative | Why not |
|---|---|
| Host-qualified folders everywhere | Changes every github.com layout and every stored declaration to add a value that is the same for the whole deployment |
| Each reader tries both folders, no resolver | Five places to keep in step, and no single place that refuses a foreign host |
| Drop the host inside the folder-name function | Turns the filesystem trust boundary from a rejecting function into a rewriting one |
| Move old folders on first use | Changes committed files in the operator's repository in a commit nobody asked for |
| Prefer the newer of two state files | Can pass the outer gate on the wrong file; holding is the safe direction |

## Consequences

- A deployment that serves two GitHub hosts cannot tell `acme/api` on one from
  `acme/api` on the other. That is out of scope today: one deployment has one host.
- A host-qualified folder name is told from an owner name by the host prefix. An
  enterprise host whose name has no dot and equals an owner's name could be read as that
  prefix. Two repositories' folders would then be grouped as one loop. Host names in use
  have a dot, and an owner name cannot.
- A work item that 21.2.1 left with a stray second state folder waits at
  `implementation` until that folder is removed. The message names it.
