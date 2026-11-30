---
type: evidence
phase: needs-review
workItem: issue-557
---

# Security review: quiz only

> The `security-review` node's proof.

## Security review (gate)

- **Mechanism:** the harness's built-in security-review skill, run over the whole branch
  diff after the self-review and critic rounds. Its vulnerability pass was done by a
  separate reviewer that read the diff against the threat model in `requirements.md`.
- **Outcome:** pass. No high-confidence vulnerability was found, so the skill's
  false-positive filtering had nothing to filter. Two hardening notes were applied.
- **Risk tier:** 4. The change touches `.the-loop/manifest.yaml` and the CLI config
  schema, both fixed sensitive paths, and it widens who can make the daemon act.
- **Human sign-off:** **pending** — asked of @MadaraUchiha-314 on the pull request (see
  the link under *Sign-off* below). The work item does not complete without it.

### What was traced and found closed

| Attack path | Why it is closed |
|---|---|
| The open keyword reaching a control command, a session or a prompt | Its parser returns a constant and refuses a comment that also opens a line with another keyword; a clash with a control keyword is refused at config load; both ingresses pass on a signal with no body; the dispatcher handles it before control parsing |
| A forged login or comment id in a webhook | The id must be an integer and the thread one the router itself extracted; the dispatcher reads the comment back from GitHub and requires the same author, thread and keyword |
| Commenter text in the description, a comment or the event log | Only a login that fits GitHub's grammar is written; the rest is catalog text, a re-validated URL and the operator's keyword |
| An edit outside the marker pair, or of a comment the-loop does not own | One well-formed pair or no write; the fallback comment is found by its stored id and edited only while it carries the-loop's stamp |
| A commit, or an act on an unrelated pull request | The record is the daemon's portable file; only a recorded delivering pull request with a started round is touched |
| The reviewer bell and the banner-edit filter | The bell passes only a ref the router derived; the filter can only drop an event, never deliver one |
| The rename table | The loop name must be a plain name, resolves only to a shipped file, and is read with a safe loader |
| The open commands and the quiz page | Built from four parts in a conservative character set; the page sets every string as text |

### Findings

| # | Finding | Disposition |
|---|---|---|
| S1 | Hardening: a record's `Location` could carry a `..` path segment | fixed: no command is built from one (`1351d1f8`) |
| S2 | Hardening: a record's `Location` could name another repository. The record is written by an agent that has read untrusted spec and diff text, and its `Location` becomes a command people run to open a page | fixed: the writing node blocks unless the page is in the work item's own repository (`1351d1f8`) |

The review rounds before this one also closed security-relevant issues, listed in
[`self-review.md`](self-review.md) and [`critic-review.md`](critic-review.md): a comment
that could keep a work item from starting (2.1), a reply recordable where no quiz comment
was (C1), and a lost escape instruction (2.3).

### Residual risks, accepted in the spec and restated for the sign-off

1. Any account that can comment on a delivering pull request can add its login to that
   pull request's description, once. The table is bounded at 20 such rows.
2. *Taken* is self-attested, for reviewers as for the author. Nothing depends on it.
3. The taken record's lock is per process. A reply could be lost in a race between the
   daemon and a gate hook in another process, and is restored by replying again.
4. No live GitHub call was made in verification. The five new GitHub operations ran
   against in-memory fakes.

### Sign-off

Pending. Asked on the pull request on 2026-11-30:
<https://github.com/MadaraUchiha-314/the-loop/pull/558#issuecomment-7294902270>. This line is replaced by the answer and who gave it.
