"""The Jira provider — the process graph's hooks over the daemon's Jira client (issue-475).

It implements the :class:`~the_loop.graph.integrations.base.Integration`
contract over :class:`~the_loop.jiraapi.JiraClient` (decision-142), answering
every operation the GitHub provider answers with the same result shapes, plus
``transition``. Every failure is an :class:`IntegrationError`.

A ref is placed before anything is sent: it must be a ``jira:`` ref on the one
configured site, for a project listed under ``integrations.jira.projects``.
Anything else is refused with the client untouched, so a ref naming another
site never carries this deployment's credential there (abuse case 8).

Every comment it writes carries the visible Jira self-marker
(:func:`~the_loop.authz.mark_self_authored_on_jira`), and a comment the
service account wrote reads back marked even if its text lost the marker.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Tuple, TypeVar

from ...authz import (
    JIRA_GATE_PREFIX,
    JIRA_RELAY_GATE_AUTHOR,
    JIRA_RELAY_MARKER,
    ORIGIN_RELAY,
    is_self_authored,
    jira_comment_origin,
    mark_self_authored,
    mark_self_authored_on_jira,
)
from ...jiraapi import (
    JiraApiConfig,
    JiraApiError,
    JiraClient,
    JiraComment,
    JiraTransition,
    issue_key_for,
)
from ...jiralabels import JiraLabelError, jira_label
from .base import IntegrationError, OperationUnsupported
from .github import OPERATIONS as GITHUB_OPERATIONS

logger = logging.getLogger("the-loop.graph.integrations")

__all__ = ["JiraProvider", "OPERATIONS"]

#: GitHub's operations (R3.1) plus `transition`, which closes a ticket (R3.7).
OPERATIONS: FrozenSet[str] = GITHUB_OPERATIONS | frozenset({"transition"})

#: The pull-request operations of the quiz banner (issue-557). Listed, because
#: the provider's vocabulary is GitHub's — and refused, because nothing here is
#: a pull request.
_PULL_REQUEST_OPERATIONS = frozenset(
    {"pull-people", "set-pull-body", "create-comment", "get-comment", "edit-comment"}
)

#: The status category a closing transition lands in.
_DONE = "done"

_T = TypeVar("_T")


class JiraProvider:
    """The one Jira provider: the pycontribs SDK through :class:`JiraClient`."""

    name = "jira"
    transport = "api"
    operations = OPERATIONS

    def __init__(
        self,
        config: Optional[JiraApiConfig] = None,
        client: Optional[JiraClient] = None,
    ):
        if client is None:
            self.config = config or JiraApiConfig()
            self.client = JiraClient.shared(self.config)
        else:
            self.config = config or client.config
            self.client = client

    def _run(self, fn: Callable[[], _T]) -> _T:
        try:
            return fn()
        except JiraApiError as exc:
            raise IntegrationError(f"jira: {exc}") from None

    def _key(self, ref: str) -> str:
        """``jira:<site>/<KEY>-<n>`` → ``KEY-n``, or refuse before any request."""
        try:
            return issue_key_for(ref, self.config)
        except JiraApiError as exc:
            raise IntegrationError(f"jira: {exc}") from None

    def call(self, op: str, **params: Any) -> Dict[str, Any]:
        if op not in self.operations:
            raise OperationUnsupported(f"jira does not implement {op!r}")
        if op == "comment-edits":
            # issue-488: Jira's comment `updateAuthor` is not wired in; a quiz
            # gate on a Jira ticket falls back to an authorized typed reply.
            raise OperationUnsupported("jira does not report who edited a comment")
        if op in _PULL_REQUEST_OPERATIONS:
            # issue-557: the quiz banner lives on a pull request, and a pull
            # request is a GitHub thread even when the ticket is a Jira one.
            raise OperationUnsupported(f"jira has no pull request to {op!r}")
        if op == "create-label":
            # R3.1: Jira creates a label the first time an issue carries it.
            return {"result": "exists", "note": "jira creates labels on use"}
        key = self._key(str(params.get("ref", "")))
        jira = self.client
        if op == "add-comment":
            # R4.6: the visible Jira self-marker replaces GitHub's hidden one.
            body = mark_self_authored_on_jira(str(params["body"]))
            comment = self._run(lambda: jira.add_comment(key, body))
            return {"result": {"html_url": comment.url}}
        if op == "set-labels":
            # Adds, leaving every other label in place — GitHub's semantics —
            # in the Jira-safe form (design §C5).
            labels = [_label(str(label)) for label in params["labels"]]
            self._run(lambda: jira.add_labels(key, labels))
            return {"result": "ok"}
        if op == "remove-label":
            label = _label(str(params["label"]))
            removed = self._run(lambda: jira.remove_label(key, label))
            return {"result": "ok" if removed else "absent"}
        if op == "get-labels":
            return {"labels": self._run(lambda: jira.labels(key))}
        if op == "get-thread":
            return {"kind": "issue"}
        if op == "transition":
            return self._transition(key, str(params.get("to", "")))
        comments = self._run(lambda: jira.comments(key))
        listed = []
        for c in comments:
            author, body = self._as_read(c)
            listed.append(
                {
                    "id": c.id,
                    "body": body,
                    "author": {"login": author},
                    "user": {"login": author},
                    "created_at": c.created,
                    "createdAt": c.created,
                    "html_url": c.url,
                    "url": c.url,
                    # The service account wrote it: the-loop's own, judged by
                    # who posted it rather than by a body anyone can copy.
                    "isSelf": bool(c.is_self),
                }
            )
        return {"comments": listed}

    def _as_read(self, comment: JiraComment) -> Tuple[str, str]:
        """``(author, body)`` as a gate reads a comment — PR 4's ingress rule.

        The author is in the gate's Jira namespace, ``jira:<accountId>``, which
        no GitHub login can spell (a Data Center user key such as ``ada`` must
        never pass a gate as the GitHub login ``ada``). A **relay** — the service
        account's comment carrying the relay marker
        (:func:`~the_loop.authz.jira_comment_origin`) — is the operator's words:
        :data:`~the_loop.authz.JIRA_RELAY_GATE_AUTHOR`, body unmarked. Every
        other comment the service account wrote is the-loop's own (:func:`_as_read`).
        """
        if (
            comment.is_self
            and JIRA_RELAY_MARKER in comment.body_md
            and not is_self_authored(comment.body_md, "jira")
        ):
            try:
                me = self.client.myself()
            except JiraApiError:
                me = ""  # unreadable: nothing is a relay (fail closed)
            origin = jira_comment_origin(comment.body_md, comment.author_id, me)
            if origin == ORIGIN_RELAY:
                return JIRA_RELAY_GATE_AUTHOR, comment.body_md
        return f"{JIRA_GATE_PREFIX}{comment.author_id}", _as_read(comment)

    def _transition(self, key: str, to: str) -> Dict[str, Any]:
        """Close ``key``: the configured transition, else the one into *Done*.

        Zero or several candidates is an error listing what is available, and no
        transition is made (R3.7) — a guess here closes a ticket the wrong way.
        """
        if to != _DONE:
            raise IntegrationError(
                f"jira: transition supports to={_DONE!r} only, got {to!r}"
            )
        available = self._run(lambda: self.client.transitions(key))
        wanted = self.config.close_transition
        if wanted:
            candidates = [t for t in available if t.name.lower() == wanted.lower()]
            why = f"the configured closeTransition {wanted!r} is not available"
        else:
            candidates = [t for t in available if t.to_category == _DONE]
            why = (
                "no transition into the Done status category is available"
                if not candidates
                else "several transitions lead into the Done status category"
            )
        if len(candidates) != 1:
            raise IntegrationError(
                f"jira: cannot close {key}: {why}; available: {_listing(available)}. "
                "Set integrations.jira.closeTransition to choose one."
            )
        [chosen] = candidates
        self._run(lambda: self.client.transition(key, chosen.id))
        logger.info(
            "jira transition",
            extra={"work_item": key, "provider": "jira", "transition": chosen.name},
        )
        return {"result": "ok", "transition": chosen.name}


def _label(name: str) -> str:
    try:
        return jira_label(name)
    except JiraLabelError as exc:
        raise IntegrationError(f"jira: {exc}") from None


def _as_read(comment: JiraComment) -> str:
    """A comment's body as every gate reads it.

    A comment the service account wrote is the-loop's own even when its text
    lost the marker (an edit in Jira, abuse case 4) or carries only Jira's
    visible one, so it is handed on carrying both markers: every reader that drops a self-authored comment by its body —
    the feedback gates, the goal and review hooks — then drops this one too.
    """
    if comment.is_self and not is_self_authored(comment.body_md):
        # Jira's visible marker, and the GitHub one too: the gate readers judge
        # a body by `is_self_authored`'s default, where Jira's is only text.
        return mark_self_authored(mark_self_authored_on_jira(comment.body_md))
    return comment.body_md


def _listing(transitions: List[JiraTransition]) -> str:
    if not transitions:
        return "none"
    return ", ".join(
        f"{t.name!r} (→ {t.to_status or '?'}, {t.to_category or '?'})"
        for t in transitions
    )
