---
type: evidence
workItem: "issue-570"
---

# Security and abuse-case tests (T8)

Run on 2026-12-13 at commit `85e588a2`, from `cli/`.

```
$ python -m pytest -v tests/test_trust_repository_root.py -k guard
16 passed, 10 deselected in 3.99s
```

Test names are shortened: each starts with `test_guard_`.

| Abuse case or guard (`design.md` §Security design) | Test | Result |
|---|---|---|
| A repository rooted at the home directory blanket-trusts the machine (3.1) | `the_home_directory_as_repository_root_is_refused` | passed: only the spawn directory's key; the warning names the home directory |
| The filesystem root as repository root (3.1) | `the_filesystem_root_as_repository_root_is_refused` | passed (lookup stubbed; `/` cannot be made a repository in a test) |
| The lookup widens trust beyond the repository (3.3) | `a_worktree_write_holds_exactly_the_allowed_keys` | passed: exactly the worktree, the workspace root and the clone |
| A directory outside any repository (3.2) | `a_directory_outside_any_repository_is_unchanged` | passed |
| A `.git` file that is not a `gitdir:` line (3.2) | `broken_git_metadata_is_unchanged[malformed]` | passed |
| A stale entry: the main worktree is gone | `…[main-worktree-gone]` | passed |
| A stale entry under a directory that exists | `…[metadata-gone]` | passed: the existing parent gets no key |
| A stale entry inside a real repository | `…[metadata-gone-in-a-real-repository]` | passed: that repository gets no key |
| A relative `gitdir` through a symlink loop | `…[symlink-loop]` | passed: no exception, spawn goes on |
| A `.git` file that is not text | `…[undecodable]` | passed |
| A `.git` file that cannot be read | `an_unreadable_git_file_is_unchanged` | passed |
| A `.git` file above a subdirectory that names a missing or empty git directory | `a_stale_git_file_above_a_subdirectory_is_unchanged[missing]`, `[empty]` | passed |
| A worktree of a bare repository (3.2) | `a_bare_repository_worktree_gets_no_extra_key` | passed |
| A submodule inside a linked worktree is read as the superproject | `a_submodule_inside_a_worktree_is_its_own_root` | passed |
| A hostile checkout makes the lookup hang | `no_binary_is_run_to_find_the_root` | passed: the lookup answers with `subprocess.run` and `Popen` made to fail |

Eight of these rows were added after the critic review (see `critic-review.md`).

"Committed repository content steers the key" has no test, as planned: a `.git` entry
cannot be committed.
