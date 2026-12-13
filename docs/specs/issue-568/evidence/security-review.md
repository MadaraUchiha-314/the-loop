---
type: evidence
phase: needs-review
workItem: "issue-568"
---

# Security review: the code walkthrough

## Security review (gate)

- **Mechanism:** Claude Code's built-in security-review skill, run twice by reviewers
  that had not written the code, plus the-loop's eight-point checklist. The first read
  covered the whole diff up to `446d9648`. The second read covered only the commits made
  after it: the fixes of both self-review rounds and of the critic round.
- **Outcome:** one finding at the skill's reporting threshold, fixed. Four lower notes
  fixed, and the critic's one security finding fixed. Three risks are left as designed
  for the sign-off to accept. **The human sign-off is requested and not yet given.**
- **Findings:**

| # | Severity | Source | Finding | Disposition |
|---|----------|--------|---------|-------------|
| 1 | medium | second read | An agent-written entry could take the id of a declaration the CLI extracted. On the page it replaced the real card and its diff, and the explanation was checked against the entry's hash. A pull request could hide a changed function behind a harmless line. Introduced by self-review round 2's fix 1. | Fixed in `3670de22`: an entry is refused when its id is a card's id or its lines overlap a declaration that has its own card. |
| 2 | high | critic round | A credential in a setting value was shown unmasked in the setting's table. | Fixed in `0dd8e163`: a row is checked with its key beside its value. |
| 3 | low | second read | The diff of a data file still showed a secret that YAML wrote without quotes, and a key one level above the value did not count. | Fixed in `98522532`: the data file's diff masks what the table masks, and every key of a row's path counts. |
| 4 | low | first read | Marker removal in the description card was single-pass, so crafted text rebuilt a marker. The verb then refused the block; nothing was written. | Fixed in `fc2915e1`. |
| 5 | low | first read | A file name with a line break made git's answers land on the wrong file. | Fixed in `00e6f658`: such a file is listed and never read. |
| 6 | low | self-review round 2 | A file name with pattern characters was given to git as a pattern. | Fixed in `06beb6b5`: names are passed literally. |

- **A guard that was removed, on purpose.** The first read counted the masking of the
  build machine's environment values as a guard on the page. Self-review round 1 removed
  it from the page (`f65b5cfc`): a page built with such a variable set and checked without
  it never matched, so the gate could not pass on another machine. The second read was
  asked whether this opens a leak and answered no: the page's content comes only from
  git objects, file names, the notes file and the pull request's label, and nothing in
  the package reads the environment into the model. Masking by form stays: private keys,
  known token formats and named secrets.

- **Checklist:**

| # | Item | Result |
|---|------|--------|
| 1 | Every trust boundary of `design.md` § Security design is enforced where it says | Pass. Boundary 3 (paths) and boundary 6 (credentials) pass after findings 1 to 3. |
| 2 | Untrusted inputs are validated at their ingress | Pass: git gets an argument list, a revision that starts with `-` is refused, file names are literal, notes paths must be changed files of the pull request. |
| 3 | Untrusted content cannot steer privileged behaviour | Pass after finding 1: notes can add explanations and entries for listed code only; the prompt frames code as data; an artifact comment is never a gate answer. |
| 4 | No secrets in code, config, logs or fixtures | Pass: the fixtures hold made-up token shapes only. |
| 5 | Authorization fails closed | Pass: the gate blocks on every input it cannot read; the description block is written only for a registered work item's pull request, and only between one well-formed marker pair. |
| 6 | Least privilege | Pass: the build reads git objects and writes one folder; the page makes no network request; a daemon-spawned session holds no credential, so the description write goes through the service. |
| 7 | Every abuse case has a passing negative test | Pass: `pytest -k "walkthrough and abuse"`, 31 passed, plus the tests added with findings 1 to 6. |
| 8 | New dependencies are justified | Pass: `tree-sitter` and five grammar packages, justified in decision-161, installed from wheels only; CI proves the binary-only install on four platforms. |

- **Left as designed, for the sign-off to accept:**
  1. **The gate trusts the committed model.** It compares the code digest, the notes and
     the page, and does not extract again (decision-162, so the gate stays under two
     seconds). A model edited by hand and then rendered passes the gate. The turn-end
     check and `build` extract again whenever the code changes.
  2. **Masking of named secrets has a floor.** A value under 16 characters, or without
     both a letter and a digit, is not masked. This is the-loop's existing rule. The
     value is in the pull request's own diff in any case.
  3. **The service does not tie the caller to the pull request** when it writes the
     description block. Any local caller of the service can write the block of any
     registered work item's pull request. The same holds for `pr ready` today.
  The diff also changes `.github/workflows/ci.yml` (a new `install` job that installs
  from wheels and runs tests; no secret, no new permission) and two JSON schema files
  for the model and the notes.

- **Human sign-off:** requested from `MadaraUchiha-314` on
  [pull request #571](https://github.com/MadaraUchiha-314/the-loop/pull/571) on
  2026-12-13. `MadaraUchiha-314` approved the pull request and wrote "good to merge" on
  2026-12-13, in
  [this comment](https://github.com/MadaraUchiha-314/the-loop/pull/571#issuecomment-7678533691),
  after every status comment since the request said the sign-off was open. The
  approval does not name the three accepted limits one by one.
