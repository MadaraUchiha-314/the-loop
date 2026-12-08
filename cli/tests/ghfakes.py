"""An in-memory double for :class:`the_loop.ghapi.GitHubClient` (issue-442).

The callers of the client — the comment writers, the existence check, the
reactor, the announcer, the poller's provider, the graph's provider — are
tested against this, the way they were tested against a fake ``gh`` runner:
the same method surface, canned answers, per-method failure knobs, and a log
of every call. The real client is tested separately against PyGithub's own
connection-injection hook (``ghreplay.py``), so nothing here is a claim about
what PyGithub sends — only about what the caller asked for.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from the_loop.ghapi import (
    MERGE_METHODS,
    REACTION_CONTENTS,
    GhComment,
    GhCommentEdits,
    GhIssueComment,
    GhItem,
    GhItemState,
    GitHubApiConfig,
    GitHubApiError,
    GitHubClient,
)

__all__ = ["FakeGitHubClient", "missing_token", "not_found", "http_error"]


#: When a comment planted without times was written (issue-566).
_COMMENT_EPOCH = "2026-12-07T18:00:00Z"


def missing_token(config: Optional[GitHubApiConfig] = None) -> GitHubApiError:
    config = config or GitHubApiConfig()
    return GitHubApiError(config.missing_token_reason, missing_token=True)


def not_found(message: str = "Not Found") -> GitHubApiError:
    return GitHubApiError(message, status=404)


def http_error(status: int, message: str = "boom") -> GitHubApiError:
    return GitHubApiError(message, status=status)


@dataclass
class FakeGitHubClient(GitHubClient):
    """Every operation of the client, answered from memory.

    A subclass of the real client for the type checker's sake — every method
    the callers use is overridden here, and the real client's HTTP machinery
    (``_build``, the per-host cache) is never reached.

    ``fail`` raises the given error from **every** call; ``fail_on`` raises it
    from the named methods only. ``missing`` is the set of ``(owner, repo,
    number)`` that answer 404. Reads answer from the ``issues``/``prs``/
    ``comments``/``reviews``/``review_comments``/``states`` tables; writes
    append to ``posted``/``created``/``reactions``/``label_calls``.
    """

    config: GitHubApiConfig = field(default_factory=GitHubApiConfig)
    timeout: float = 30.0
    token: bool = True
    fail: Optional[GitHubApiError] = None
    fail_on: Dict[str, GitHubApiError] = field(default_factory=dict)
    missing: set = field(default_factory=set)
    viewer: str = "the-loop-bot"
    comment_url: str = "https://github.com/octo/repo/issues/15#issuecomment-9"
    next_issue_number: int = 42

    # reads
    issues: Dict[Tuple[str, str], List[GhItem]] = field(default_factory=dict)
    prs: Dict[Tuple[str, str], List[GhItem]] = field(default_factory=dict)
    comments: Dict[Tuple[str, str, int], List[GhComment]] = field(default_factory=dict)
    reviews: Dict[Tuple[str, str, int], List[GhComment]] = field(default_factory=dict)
    review_comments: Dict[Tuple[str, str, int], List[GhComment]] = field(
        default_factory=dict
    )
    states: Dict[Tuple[str, str, int], Dict[str, Any]] = field(default_factory=dict)
    labels: Dict[Tuple[str, str, int], List[str]] = field(default_factory=dict)
    issues_disabled: set = field(default_factory=set)  # (owner, repo)
    # issue-488: a comment's body and edit history, by comment node id
    edits: Dict[str, GhCommentEdits] = field(default_factory=dict)
    # the pull-request verbs (issue-447)
    default_branch: str = "main"
    pulls: Dict[Tuple[str, str, int], Dict[str, Any]] = field(default_factory=dict)
    check_runs: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)  # sha
    statuses: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)  # sha
    job_logs: Dict[int, List[str]] = field(default_factory=dict)  # job id (issue-462)
    threads: Dict[Tuple[str, str, int], List[Dict[str, Any]]] = field(
        default_factory=dict
    )
    heads: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = field(
        default_factory=dict
    )  # (owner, repo, branch) -> open pulls
    next_pull_number: int = 12
    # issue-557: comments the quiz banner created, by REST id
    banner_comments: Dict[str, Dict[str, str]] = field(default_factory=dict)
    # issue-566: (created, updated) of those comments, on a clock that moves one
    # second per write; a comment planted without times reads as the oldest
    comment_times: Dict[str, Tuple[str, str]] = field(default_factory=dict)
    comment_clock: int = 0
    # issue-566: (login, edited at) of each of those comments' last edit, by
    # REST id; `edit_comment` records the viewer, a test plants anyone else
    comment_editors: Dict[str, Tuple[str, str]] = field(default_factory=dict)

    # writes and the log
    posted: List[Tuple[str, str, int, str, str]] = field(default_factory=list)
    created: List[Tuple[str, str, str, str, List[str], str]] = field(
        default_factory=list
    )
    reactions: List[Tuple[str, Any, str, str]] = field(default_factory=list)
    opened: List[Dict[str, Any]] = field(default_factory=list)  # create_pull
    merged: List[Tuple[str, str, int, str]] = field(default_factory=list)
    closed: List[Tuple[str, str, int, str]] = field(default_factory=list)
    resolved: List[str] = field(default_factory=list)
    readied: List[str] = field(default_factory=list)  # mark_pull_ready node ids
    stays_draft: bool = False  # mark_pull_ready answers isDraft: true
    label_calls: List[Tuple[str, ...]] = field(default_factory=list)
    calls: List[Tuple[str, Dict[str, Any]]] = field(default_factory=list)

    # -- plumbing -------------------------------------------------------------

    @staticmethod
    def _host(host: str) -> str:
        """github.com stays unwritten, as the real client normalises it."""
        return "" if host in ("", "github.com") else host

    def _enter(self, method: str, **kwargs: Any) -> None:
        if "host" in kwargs:
            kwargs["host"] = self._host(kwargs["host"])
        self.calls.append((method, kwargs))
        if not self.token:
            raise missing_token(self.config)
        if self.fail is not None:
            raise self.fail
        if method in self.fail_on:
            raise self.fail_on[method]

    def has_token(self) -> bool:
        return self.token

    def github(self, host: str = "") -> Any:
        self._enter("github", host=host)
        return object()

    @property
    def calls_to(self) -> List[str]:
        return [name for name, _ in self.calls]

    # -- writes ---------------------------------------------------------------

    def post_comment(self, owner, repo, number, body, host="") -> str:
        self._enter("post_comment", owner=owner, repo=repo, number=number, host=host)
        if (owner, repo, int(number)) in self.missing:
            raise not_found()
        self.posted.append((owner, repo, int(number), body, self._host(host)))
        return self.comment_url

    def create_issue(
        self, owner, repo, title, body, labels=(), host=""
    ) -> Tuple[int, str]:
        self._enter("create_issue", owner=owner, repo=repo, host=host)
        number = self.next_issue_number
        self.next_issue_number += 1
        self.created.append((owner, repo, title, body, list(labels), self._host(host)))
        return number, f"https://github.com/{owner}/{repo}/issues/{number}"

    def add_reaction(self, owner, repo, kind, id, content, host="") -> None:
        self._enter("add_reaction", owner=owner, repo=repo, kind=kind, id=id, host=host)
        if content not in REACTION_CONTENTS:
            raise GitHubApiError(f"unknown reaction {content!r}")
        self.reactions.append((kind, id, content, self._host(host)))

    def add_reaction_by_node(self, node_id, content, host="") -> None:
        self._enter("add_reaction_by_node", node_id=node_id, host=host)
        if content not in REACTION_CONTENTS:
            raise GitHubApiError(f"unknown reaction {content!r}")
        self.reactions.append(("node", node_id, content, self._host(host)))

    def add_labels(self, owner, repo, number, labels, host="") -> None:
        self._enter("add_labels", owner=owner, repo=repo, number=number, host=host)
        current = self.labels.setdefault((owner, repo, int(number)), [])
        for label in labels:
            if label not in current:
                current.append(label)
        self.label_calls.append(("add", owner, repo, str(number), *list(labels)))

    def ensure_label(self, owner, repo, name, color="ededed", host="") -> bool:
        self._enter("ensure_label", owner=owner, repo=repo, name=name, host=host)
        self.label_calls.append(("ensure", owner, repo, name, color))
        return True

    def remove_label(self, owner, repo, number, label, host="") -> bool:
        self._enter("remove_label", owner=owner, repo=repo, number=number, host=host)
        current = self.labels.setdefault((owner, repo, int(number)), [])
        self.label_calls.append(("remove", owner, repo, str(number), label))
        if label in current:
            current.remove(label)
            return True
        return False

    # -- reads ----------------------------------------------------------------

    def comment_edits(self, node_id, host="") -> GhCommentEdits:
        self._enter("comment_edits", node_id=node_id, host=host)
        found = self.edits.get(str(node_id))
        if found is None:
            raise not_found(f"comment {node_id} not found")
        return found

    def get_issue(self, owner, repo, number, host="") -> Dict[str, Any]:
        self._enter("get_issue", owner=owner, repo=repo, number=number, host=host)
        key = (owner, repo, int(number))
        if key in self.missing:
            raise not_found()
        state = self.states.get(key)
        if state is None:
            return {"number": int(number), "state": "open"}
        return dict(state)

    def item_state(self, owner, repo, number, host="") -> GhItemState:
        data = self.get_issue(owner, repo, number, host)
        pull_request = data.get("pull_request")
        return GhItemState(
            number=int(data.get("number") or number),
            state=str(data.get("state") or ""),
            is_pr=isinstance(pull_request, dict),
            merged=bool((pull_request or {}).get("merged_at")),
            title=str(data.get("title") or ""),
            url=str(data.get("html_url") or ""),
            closed_by=str(((data.get("closed_by") or {}).get("login")) or ""),
            state_reason=str(data.get("state_reason") or ""),
        )

    def labels_of(self, owner, repo, number, host="") -> List[str]:
        self._enter("labels_of", owner=owner, repo=repo, number=number, host=host)
        return list(self.labels.get((owner, repo, int(number)), []))

    def viewer_login(self, host="") -> str:
        try:
            self._enter("viewer_login", host=host)
        except GitHubApiError:
            return ""
        return self.viewer

    def list_labeled_issues(
        self, owner, repo, labels: Sequence[str], host=""
    ) -> List[GhItem]:
        self._enter(
            "list_labeled_issues",
            owner=owner,
            repo=repo,
            labels=list(labels),
            host=host,
        )
        if (owner, repo) in self.issues_disabled:
            raise GitHubApiError("Issues are disabled for this repo", status=410)
        return list(self.issues.get((owner, repo), []))

    def list_labeled_prs(
        self, owner, repo, labels: Sequence[str], host=""
    ) -> List[GhItem]:
        self._enter(
            "list_labeled_prs", owner=owner, repo=repo, labels=list(labels), host=host
        )
        return list(self.prs.get((owner, repo), []))

    def list_issue_comments(self, owner, repo, number, host="") -> List[GhComment]:
        self._enter(
            "list_issue_comments", owner=owner, repo=repo, number=number, host=host
        )
        key = (owner, repo, int(number))
        if key in self.missing:
            raise not_found()
        return list(self.comments.get(key, []))

    def list_reviews(self, owner, repo, number, host="") -> List[GhComment]:
        self._enter("list_reviews", owner=owner, repo=repo, number=number, host=host)
        return list(self.reviews.get((owner, repo, int(number)), []))

    def list_review_comments(self, owner, repo, number, host="") -> List[GhComment]:
        self._enter(
            "list_review_comments", owner=owner, repo=repo, number=number, host=host
        )
        return list(self.review_comments.get((owner, repo, int(number)), []))

    def list_comments(self, owner, repo, number, is_pr, host="") -> List[GhComment]:
        comments = self.list_issue_comments(owner, repo, number, host)
        if not is_pr:
            return comments
        comments += self.list_reviews(owner, repo, number, host)
        comments += self.list_review_comments(owner, repo, number, host)
        return sorted(comments, key=lambda c: c.created_at)

    # -- the pull-request verbs (issue-447) -----------------------------------

    def repository(self, owner, repo, host="") -> Dict[str, Any]:
        self._enter("repository", owner=owner, repo=repo, host=host)
        return {"full_name": f"{owner}/{repo}", "default_branch": self.default_branch}

    def create_pull(
        self, owner, repo, title, body, head, base, draft=False, host=""
    ) -> Tuple[int, str]:
        self._enter("create_pull", owner=owner, repo=repo, host=host)
        number = self.next_pull_number
        self.next_pull_number += 1
        self.opened.append(
            {
                "owner": owner,
                "repo": repo,
                "title": title,
                "body": body,
                "head": head,
                "base": base,
                "draft": draft,
                "host": self._host(host),
            }
        )
        return number, f"https://github.com/{owner}/{repo}/pull/{number}"

    def get_pull(self, owner, repo, number, host="") -> Dict[str, Any]:
        self._enter("get_pull", owner=owner, repo=repo, number=number, host=host)
        key = (owner, repo, int(number))
        if key in self.missing or key not in self.pulls:
            raise not_found()
        return dict(self.pulls[key])

    # -- the quiz banner (issue-557) -------------------------------------------
    # A pull request is `pulls[(owner, repo, n)]`, the same table `get_pull`
    # reads: `user`, `body`, `state`, `requested_reviewers`. Reviews come from
    # `reviews`; comments made here live in `banner_comments`, by REST id.

    def pull_people(self, owner, repo, number, host="") -> Dict[str, Any]:
        self._enter("pull_people", owner=owner, repo=repo, number=number, host=host)
        key = (owner, repo, int(number))
        if key in self.missing or key not in self.pulls:
            raise not_found()
        pull = self.pulls[key]
        return {
            "author": str((pull.get("user") or {}).get("login") or ""),
            "body": str(pull.get("body") or ""),
            "state": str(pull.get("state") or "open"),
            "requested": [
                str(row.get("login") or "")
                for row in pull.get("requested_reviewers") or []
            ],
            "reviewed": list(
                dict.fromkeys(c.author for c in self.reviews.get(key, []) if c.author)
            ),
        }

    def update_pull_body(self, owner, repo, number, body, host="") -> None:
        self._enter(
            "update_pull_body", owner=owner, repo=repo, number=number, host=host
        )
        key = (owner, repo, int(number))
        if key in self.missing or key not in self.pulls:
            raise not_found()
        self.pulls[key]["body"] = str(body)

    def create_comment(self, owner, repo, number, body, host="") -> Dict[str, str]:
        self._enter("create_comment", owner=owner, repo=repo, number=number, host=host)
        comment_id = str(9000 + len(self.banner_comments) + 1)
        self.banner_comments[comment_id] = {
            "author": self.viewer,
            "body": str(body),
            "number": str(number),
        }
        now = self._comment_tick()
        self.comment_times[comment_id] = (now, now)
        return {
            "id": comment_id,
            "url": f"https://github.com/{owner}/{repo}/pull/{number}#issuecomment-{comment_id}",
        }

    def get_comment(self, owner, repo, comment_id, host="") -> Dict[str, str]:
        self._enter("get_comment", owner=owner, repo=repo, id=comment_id, host=host)
        found = self.banner_comments.get(str(comment_id))
        if found is None:
            raise not_found(f"comment {comment_id} not found")
        return dict(found)

    def edit_comment(self, owner, repo, comment_id, body, host="") -> None:
        self._enter("edit_comment", owner=owner, repo=repo, id=comment_id, host=host)
        if str(comment_id) not in self.banner_comments:
            raise not_found(f"comment {comment_id} not found")
        self.banner_comments[str(comment_id)]["body"] = str(body)
        created = self.comment_times.get(str(comment_id), (_COMMENT_EPOCH, ""))[0]
        now = self._comment_tick()
        self.comment_times[str(comment_id)] = (created, now)
        self.comment_editors[str(comment_id)] = (self.viewer, now)

    def comment_last_editor(self, node_id, host="") -> Tuple[str, str]:
        self._enter("comment_last_editor", node_id=node_id, host=host)
        return self.comment_editors.get(str(node_id).removeprefix("IC_"), ("", ""))

    def _comment_tick(self) -> str:
        self.comment_clock += 1
        return f"2026-12-07T18:{self.comment_clock // 60:02d}:{self.comment_clock % 60:02d}Z"

    def _rest_comment(self, owner, repo, comment_id: str) -> GhIssueComment:
        row = self.banner_comments[comment_id]
        created, updated = self.comment_times.get(
            comment_id, (_COMMENT_EPOCH, _COMMENT_EPOCH)
        )
        return GhIssueComment(
            id=comment_id,
            author=row["author"],
            body=row["body"],
            created_at=created,
            updated_at=updated,
            url=f"https://github.com/{owner}/{repo}/issues/{row['number']}#issuecomment-{comment_id}",
            number=row["number"],
            node_id=f"IC_{comment_id}",
        )

    def list_issue_comments_rest(
        self, owner, repo, number, since="", host=""
    ) -> List[GhIssueComment]:
        self._enter(
            "list_issue_comments_rest",
            owner=owner,
            repo=repo,
            number=number,
            since=since,
            host=host,
        )
        found = [
            self._rest_comment(owner, repo, comment_id)
            for comment_id, row in self.banner_comments.items()
            if row["number"] == str(number)
        ]
        return [c for c in found if not since or c.updated_at >= since]

    def get_issue_comment(
        self, owner, repo, comment_id, host=""
    ) -> Optional[GhIssueComment]:
        self._enter(
            "get_issue_comment", owner=owner, repo=repo, id=comment_id, host=host
        )
        if str(comment_id) not in self.banner_comments:
            return None
        return self._rest_comment(owner, repo, str(comment_id))

    def commit_checks(self, owner, repo, sha, host=""):
        self._enter("commit_checks", owner=owner, repo=repo, sha=sha, host=host)
        return list(self.check_runs.get(sha, [])), list(self.statuses.get(sha, []))

    def job_log_tail(self, owner, repo, job_id, lines=80, host="") -> List[str]:
        self._enter("job_log_tail", owner=owner, repo=repo, job_id=job_id, host=host)
        if job_id not in self.job_logs:
            raise not_found()
        return list(self.job_logs[job_id])[-lines:] if lines else []

    def merge_pull(
        self, owner, repo, number, method, host="", sha=""
    ) -> Dict[str, Any]:
        self._enter(
            "merge_pull", owner=owner, repo=repo, number=number, host=host, sha=sha
        )
        if method not in MERGE_METHODS:
            raise GitHubApiError(f"unusable merge method {method!r}")
        self.merged.append((owner, repo, int(number), method))
        return {
            "merged": True,
            "sha": "f" * 40,
            "message": "Pull Request successfully merged",
        }

    def review_threads(self, owner, repo, number, host="") -> List[Dict[str, Any]]:
        self._enter("review_threads", owner=owner, repo=repo, number=number, host=host)
        return [dict(t) for t in self.threads.get((owner, repo, int(number)), [])]

    def open_pulls_for_head(
        self, owner, repo, branch, host="", head_owner=""
    ) -> List[Dict[str, Any]]:
        self._enter(
            "open_pulls_for_head",
            owner=owner,
            repo=repo,
            branch=branch,
            host=host,
            head_owner=head_owner or owner,
        )
        key = (owner, repo, branch)
        if head_owner and head_owner != owner:
            key = (owner, repo, f"{head_owner}:{branch}")
        return [dict(p) for p in self.heads.get(key, [])]

    def close_issue(
        self, owner, repo, number, reason="completed", host=""
    ) -> Dict[str, Any]:
        self._enter("close_issue", owner=owner, repo=repo, number=number, host=host)
        if (owner, repo, int(number)) in self.missing:
            raise not_found()
        self.closed.append((owner, repo, int(number), reason))
        return {"number": int(number), "state": "closed", "state_reason": reason}

    def resolve_review_thread(self, thread_id, host="") -> bool:
        self._enter("resolve_review_thread", thread_id=thread_id, host=host)
        self.resolved.append(thread_id)
        return True

    def mark_pull_ready(self, pull_id, host="") -> bool:
        self._enter("mark_pull_ready", pull_id=pull_id, host=host)
        if self.stays_draft:
            return False
        self.readied.append(pull_id)
        for doc in self.pulls.values():
            if doc.get("node_id") == pull_id:
                doc["draft"] = False
        return True
