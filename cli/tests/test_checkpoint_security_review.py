"""The security review of checkpoint save / resume (issue-566): its findings.

Feature: A ticket comment cannot move a work item to another instance by itself
Requirement: docs/specs/issue-566/requirements.md#security-considerations

One group of tests per finding:

* S1 — the operator's token goes only to a ticket host this instance is
  configured for, whichever surface names the work item;
* S2 — a checkpoint commit leaves out the acting instance's own files, where
  ever its configuration puts them;
* S3 — an untracked file that was pushed is always listed;
* S4 — the wait for a running turn has one upper limit on every surface.
"""

from __future__ import annotations

import os
import subprocess

import pytest
from checkpoint_instances import isolate_git, make_instance, make_remote
from fastapi.testclient import TestClient
from test_mcp_integration import BASE_URL, McpClient

from the_loop import checkpoint_git, cli, jiraapi
from the_loop.api.app import create_app
from the_loop.commands import checkpoint as checkpoint_command
from the_loop.core import checkpoint, lease, ownership_guard
from the_loop.core import sessions as core_sessions
from the_loop.ghapi import GitHubApiError, GitHubClient
from the_loop.sessions import WorkItemRef

TRUSTED = "github:octo/repo#15"
EVIL_HOST = "evil.example.com"
EVIL = f"github:{EVIL_HOST}/octo/repo#15"
JIRA_SITE = "acme.atlassian.net"
JIRA_OTHER = "jira:evil.atlassian.net/PROJ-7"


# -- S1: the token goes only to a configured host ---------------------------------------


@pytest.fixture
def instance(tmp_path, monkeypatch):
    """An instance called ``alpha`` with a GitHub token and the real lease
    store. ``instance.hosts`` lists every host a GitHub client was asked for;
    the client is never built, so nothing reaches a network."""
    isolate_git(monkeypatch, tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_PROBE_SECRET")
    monkeypatch.setenv("GH_TOKEN", "ghp_PROBE_SECRET")
    monkeypatch.delenv("GH_HOST", raising=False)
    # The suite's permissive fake stands in for this name; these tests are
    # about the real one.
    monkeypatch.setattr(ownership_guard, "store_for", lease.store_for)
    made = make_instance(tmp_path, "alpha", make_remote(tmp_path), None)  # type: ignore[arg-type]
    made.config["service"] = {"hostIngresses": False}
    hosts: list = []

    def spy(self, host=""):
        hosts.append(host or "github.com")
        raise GitHubApiError("no network in a test")

    monkeypatch.setattr(GitHubClient, "github", spy)
    made.hosts = hosts  # type: ignore[attr-defined]
    return made


def test_s1_the_spy_sees_a_read_of_a_trusted_host(instance):
    """The control: a ref on github.com does reach the client, so an empty
    list in the tests below means "refused", not "the spy is not on the path"."""
    document = checkpoint.show_item(TRUSTED, config=instance.config)

    assert document["lease"]["status"] == "unreadable"
    assert set(instance.hosts) == {"github.com"}


def test_s1_the_lease_provider_is_not_built_for_an_untrusted_host(instance):
    """
    Scenario: S1 — a lease store is asked for on a host the instance does not trust
      Given an instance configured for github.com only
      When a lease provider is asked for a work item on another host
      Then the provider error names the host, with the code `untrusted-host`
      And no GitHub client is built and no request is made
    """
    with pytest.raises(lease.LeaseProviderError) as refused:
        lease.store_for(EVIL, instance.config)

    assert refused.value.code == lease.UNTRUSTED_HOST
    assert not refused.value.transient
    assert EVIL_HOST in str(refused.value)
    assert instance.hosts == []


def test_s1_a_store_built_for_a_trusted_item_reads_nothing_on_another_host(instance):
    """
    Scenario: S1 — one store, kept for a ticket system, is handed another host
      Given a lease store built for a work item on github.com
      When it is asked to read, create and write a work item on another host
      Then each answer is unreadable or failed, with the code `untrusted-host`
      And the client is never asked for that host
    """
    store = lease.store_for(TRUSTED, instance.config)
    read = store.read(EVIL, full=True)

    assert read.unreadable and read.code == lease.UNTRUSTED_HOST
    assert not read.transient and EVIL_HOST in read.reason
    owned = lease.Lease("alpha", "working", "2026-12-07T18:02:11Z", ())
    assert not store.create(EVIL, owned).ok
    assert not store.write(EVIL, owned, expect_owner="alpha").ok
    with pytest.raises(lease.LeaseProviderError):
        store.provider.own_account(WorkItemRef.parse(EVIL))  # type: ignore[attr-defined]
    assert instance.hosts == []


def test_s1_the_enterprise_host_of_the_instance_is_trusted(instance):
    """The operator's own host is not refused: the refusal is about hosts a
    caller names, not about every host but github.com."""
    instance.config["integrations"] = {"github": {"host": "ghe.corp.example"}}

    document = checkpoint.show_item(
        "github:ghe.corp.example/octo/repo#15", config=instance.config
    )

    assert document["lease"]["status"] == "unreadable"
    assert instance.hosts and set(instance.hosts) == {"ghe.corp.example"}


def test_s1_the_three_verbs_refuse_an_untrusted_host_before_any_read(instance):
    """
    Scenario: S1 — a `checkpoint` verb is given a work item on an untrusted host
      Given an instance configured for github.com only
      When `show`, `save` and `resume` are run for a work item on another host
      Then `show` refuses the ref and names the host
      And `save` and `resume` report the item refused, with the reason `untrusted-host`
      And no GitHub client is built, and nothing is written on this machine
    """
    with pytest.raises(ValueError) as refused:
        checkpoint.show_item(EVIL, config=instance.config)
    assert EVIL_HOST in str(refused.value)

    saved = checkpoint.save_items(EVIL, config=instance.config)["items"][0]
    resumed = checkpoint.resume_items(EVIL, take_over=True, config=instance.config)[
        "items"
    ][0]

    for item in (saved, resumed):
        assert item["outcome"] == "refused" and not item["ok"]
        assert item["reason"] == "untrusted-host"
        assert EVIL_HOST in item["detail"]
    assert instance.hosts == []
    assert not instance.state_file(EVIL).exists()


def test_s1_a_recorded_item_on_an_untrusted_host_is_refused_by_save(instance):
    """``save --all`` takes its refs from this machine's records, not from a
    caller: a record on a host the instance no longer trusts is refused too."""
    instance.start(EVIL, instance.root / "nowhere")

    document = checkpoint.save_items(all_items=True, config=instance.config)

    assert [item["reason"] for item in document["items"]] == ["untrusted-host"]
    assert instance.hosts == []
    assert not instance.registry.find_by_work_item(EVIL).is_paused


def test_s1_the_http_routes_refuse_an_untrusted_host(instance):
    """
    Scenario: S1 — the HTTP API is given a work item on an untrusted host
      When `checkpointShow`, `checkpointSave` and `checkpointResume` are called with it
      Then `checkpointShow` answers 400 and names the host
      And the other two answer 409 with the item refused as `untrusted-host`
      And no GitHub client is built
    """
    with TestClient(create_app(instance.config)) as client:
        shown = client.get("/api/v1/checkpoint", params={"workItem": EVIL})
        saved = client.post("/api/v1/checkpoint/save", json={"workItem": EVIL})
        resumed = client.post(
            "/api/v1/checkpoint/resume", json={"workItem": EVIL, "takeOver": True}
        )

    assert shown.status_code == 400 and EVIL_HOST in shown.json()["detail"]
    for answer in (saved, resumed):
        assert answer.status_code == 409
        [item] = answer.json()["items"]
        assert item["reason"] == "untrusted-host" and EVIL_HOST in item["detail"]
    assert instance.hosts == []


def _call(mcp, name, **arguments):
    result = mcp.request("tools/call", {"name": name, "arguments": arguments})["result"]
    text = "".join(part.get("text", "") for part in result.get("content") or [])
    return bool(result.get("isError")), text


@pytest.mark.parametrize(
    "tool", ["checkpoint_show", "checkpoint_save", "checkpoint_resume"]
)
def test_s1_the_mcp_tools_refuse_an_untrusted_host(instance, tool):
    """
    Scenario: S1 — an MCP caller names a work item on an untrusted host
      When a `checkpoint` tool is called with it
      Then the call is an error that names the host
      And no GitHub client is built
    """
    with TestClient(create_app(instance.config), base_url=BASE_URL) as client:
        failed, text = _call(McpClient(client), tool, work_item=EVIL)

    assert failed and EVIL_HOST in text
    assert instance.hosts == []


@pytest.mark.parametrize(
    "argv,code",
    [(["show", EVIL], 2), (["save", EVIL], 1), (["resume", EVIL, "--take-over"], 1)],
)
def test_s1_the_cli_verbs_refuse_an_untrusted_host(
    instance, monkeypatch, capsys, argv, code
):
    """
    Scenario: S1 — the CLI is given a work item on an untrusted host
      When `the-loop checkpoint show|save|resume` is run with it
      Then the verb prints a refusal that names the host and exits non-zero
      And no GitHub client is built
    """
    monkeypatch.setattr(checkpoint_command, "_cli_config", lambda: instance.config)
    capsys.readouterr()

    exit_code = cli.main(["checkpoint", *argv])

    printed = capsys.readouterr()
    assert exit_code == code
    assert EVIL_HOST in printed.out + printed.err
    assert "Traceback" not in printed.err
    assert instance.hosts == []


def test_s1_the_ownership_guard_reads_nothing_on_an_untrusted_host(instance):
    """
    Scenario: S1 — the ownership guard checks an item on an untrusted host
      Given a guard that already read an item on github.com
      When it checks an item on another host, with the store it keeps
      Then the answer is "do not act", and names the host
      And the client is never asked for that host
    """
    guard = ownership_guard.guard_for(instance.config, registry=instance.registry)
    assert guard.check(TRUSTED, full=True).outcome == ownership_guard.UNREADABLE
    assert set(instance.hosts) == {"github.com"}
    instance.hosts.clear()

    decision = guard.check(EVIL, full=True)
    alone = ownership_guard.check_item(
        EVIL, instance.config, registry=instance.registry
    )

    for one in (decision, alone):
        assert one.outcome == ownership_guard.UNREADABLE and not one.act
        assert EVIL_HOST in one.detail
    assert instance.hosts == []


def test_s1_an_operator_session_verb_reads_nothing_on_an_untrusted_host(instance):
    """
    Scenario: S1 — an operator's reply to a session of an item on an untrusted host
      Given a session record of a work item on a host the instance does not trust
      When `reply` is run for it
      Then the verb refuses, and the session is sent nothing
      And no GitHub client is built
    """
    instance.start(EVIL, instance.root / "nowhere")

    with pytest.raises(ValueError) as refused:
        core_sessions.reply_session(
            EVIL,
            "go on",
            comment=False,
            config=instance.config,
            registry_dir=str(instance.registry.root),
        )

    assert EVIL_HOST in str(refused.value)
    assert instance.hosts == []


# -- S1, Jira: only the configured site is ever asked ------------------------------------


@pytest.fixture
def jira_instance(instance, monkeypatch):
    """``instance`` with Jira configured for one site. ``instance.jira`` lists
    every time the Jira SDK was asked for."""
    instance.config["integrations"] = {
        "jira": {
            "site": JIRA_SITE,
            "deployment": "cloud",
            "projects": {"PROJ": {}},
        }
    }
    asked: list = []

    def sdk(self):
        asked.append(self.config.site)
        raise jiraapi.JiraApiError("no network in a test")

    monkeypatch.setattr(jiraapi.JiraClient, "sdk", sdk)
    instance.jira = asked  # type: ignore[attr-defined]
    return instance


def test_s1_jira_the_spy_sees_a_read_of_the_configured_site(jira_instance):
    document = checkpoint.show_item(
        f"jira:{JIRA_SITE}/PROJ-7", config=jira_instance.config
    )

    assert document["lease"]["status"] == "unreadable"
    assert set(jira_instance.jira) == {JIRA_SITE}


def test_s1_jira_a_ref_on_another_site_is_refused_and_nothing_is_sent(jira_instance):
    """
    Scenario: S1 — a Jira work item on a site the instance is not configured for
      Given an instance configured for one Jira site
      When the lease of an item on another site is asked for, and the three verbs run
      Then the store is refused with the code `untrusted-host`, naming the site
      And `show` refuses the ref; `save` and `resume` report `untrusted-host`
      And the Jira client is never asked for anything
    """
    config = jira_instance.config
    with pytest.raises(lease.LeaseProviderError) as refused:
        lease.store_for(JIRA_OTHER, config)
    assert refused.value.code == lease.UNTRUSTED_HOST
    assert "evil.atlassian.net" in str(refused.value)

    kept = lease.store_for(f"jira:{JIRA_SITE}/PROJ-7", config)
    read = kept.read(JIRA_OTHER, full=True)
    assert read.unreadable and read.code == lease.UNTRUSTED_HOST

    with pytest.raises(ValueError):
        checkpoint.show_item(JIRA_OTHER, config=config)
    saved = checkpoint.save_items(JIRA_OTHER, config=config)["items"][0]
    resumed = checkpoint.resume_items(JIRA_OTHER, config=config)["items"][0]
    assert saved["reason"] == resumed["reason"] == "untrusted-host"
    assert jira_instance.jira == []


# -- S2: what a checkpoint commit leaves out ---------------------------------------------


def _git(cwd, *args):
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=30
    )
    assert proc.returncode == 0, f"git {args}: {proc.stderr}"
    return proc.stdout.strip()


@pytest.fixture
def work(tmp_path, monkeypatch):
    """A clone with one pushed commit, on a work branch, and no ignore rule."""
    isolate_git(monkeypatch, tmp_path)
    remote, checkout = tmp_path / "remote.git", tmp_path / "work"
    for argv in (
        ["git", "init", "-q", "--bare", "-b", "main", str(remote)],
        ["git", "clone", "-q", str(remote), str(checkout)],
    ):
        subprocess.run(argv, check=True, capture_output=True, timeout=30)
    _git(checkout, "config", "user.name", "Test Operator")
    _git(checkout, "config", "user.email", "operator@example.invalid")
    _git(checkout, "config", "commit.gpgsign", "false")
    _git(checkout, "checkout", "-q", "-B", "main")
    _write(checkout, "tracked.txt", "one\n")
    _write(checkout, ".the-loop/harness-config.yaml", "version: 1\n")
    _write(checkout, ".the-loop/tracked-by-the-project.yaml", "a: 1\n")
    _git(checkout, "add", "--all")
    _git(checkout, "commit", "-q", "-m", "initial")
    _git(checkout, "push", "-q", "origin", "main")
    _git(checkout, "checkout", "-q", "-b", "the-loop/issue-15")
    return checkout


def _write(root, name, text="TOKEN=secret\n"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _commit(checkout, exclude):
    result = checkpoint_git.checkpoint_commit(
        checkout,
        work_item_ref="github:octo/repo#15",
        instance="alpha",
        message_subject="checkpoint",
        exclude=exclude,
    )
    assert result is not None
    names = _git(
        checkout, "-c", "core.quotePath=false", "ls-tree", "-r", "--name-only", "HEAD"
    )
    return result, set(names.splitlines())


def test_s2_the_daemons_env_file_and_config_are_not_in_the_checkpoint_commit(work):
    """
    Scenario: S2 — the daemon's config lives in the worked checkout
      Given a checkout whose repository ignores nothing
      And the acting instance's CLI config and env file are in its `.the-loop/`
      When a checkpoint commit is made
      Then neither file is in it, nor any other file of the-loop's directory
      And the project's own files there, and the portable state, are in it
    """
    config_path = _write(work, ".the-loop/cli-config.yaml", "env:\n  file: .env\n")
    _write(work, ".the-loop/.env", "SLACK_BOT_TOKEN=xoxb-secret\n")
    _write(work, ".the-loop/gateway-config.yaml")
    _write(work, ".the-loop/some-new-machine-file.json")
    _write(work, ".the-loop/harness-config.yaml", "version: 2\n")
    _write(work, ".the-loop/collaborators.yaml", "users: []\n")
    _write(work, ".the-loop/tracked-by-the-project.yaml", "a: 2\n")
    _write(work, ".the-loop/portable/github-octo-repo-15.json", "{}\n")
    _write(work, "new.txt", "unfinished\n")
    config = {"env": {"file": ".env"}}

    exclude = checkpoint_git.exclusions(work, config, config_path=config_path)
    result, tree = _commit(work, exclude)

    assert result.untracked_added == (
        ".the-loop/collaborators.yaml",
        ".the-loop/portable/github-octo-repo-15.json",
        "new.txt",
    )
    assert not tree & {
        ".the-loop/.env",
        ".the-loop/cli-config.yaml",
        ".the-loop/gateway-config.yaml",
        ".the-loop/some-new-machine-file.json",
    }
    changed = _git(work, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert ".the-loop/harness-config.yaml" in changed
    assert ".the-loop/tracked-by-the-project.yaml" in changed
    # Left out, not removed, and no longer counted as unfinished work.
    assert (work / ".the-loop/.env").exists()
    status = checkpoint_git.status(work, exclude=exclude)
    assert not status.dirty and status.untracked == ()


def test_s2_the_fixed_list_alone_leaves_out_the_loops_directory(work):
    """With no configuration at hand the commit still leaves out a `.env` and
    every unknown file under `.the-loop/`."""
    _write(work, ".the-loop/.env")
    _write(work, ".the-loop/cli-config.yaml", "service: {}\n")
    _write(work, ".the-loop/portable/index.json", "{}\n")
    _write(work, "new.txt", "unfinished\n")

    result, _tree = _commit(work, checkpoint_git.MACHINE_LOCAL_PATHS)

    assert result.untracked_added == (".the-loop/portable/index.json", "new.txt")


def test_s2_a_tracked_env_file_at_the_state_root_is_still_left_out(work):
    """A `.env` there holds the daemon's secrets whoever added it to git: a
    change to it is never published by a checkpoint."""
    env = _write(work, ".the-loop/.env", "A=1\n")
    _git(work, "add", "--", ".the-loop/.env")
    _git(work, "commit", "-q", "-m", "an env file, tracked by mistake")
    env.write_text("A=1\nTOKEN=secret\n", encoding="utf-8")
    _write(work, "new.txt", "unfinished\n")

    result, _tree = _commit(work, checkpoint_git.exclusions(work, {}))

    assert result.untracked_added == ("new.txt",)
    assert "TOKEN" not in _git(work, "show", "HEAD:.the-loop/.env")


def test_s2_a_state_root_elsewhere_in_the_checkout_is_left_out(work, tmp_path):
    """
    Scenario: S2 — `state.root` is not `.the-loop`
      Given an instance whose state root, registry, event log and env file are in
        the checkout under other names, some with characters git globs on
      When a checkpoint commit is made
      Then the session records, the logs, the pid files and the env file are left out
      And the portable half of the state root is in the commit, without its temporaries
      And a file outside the checkout that the configuration names changes nothing
    """
    root = "state [1]*"
    config = {
        "state": {"root": str(work / root)},
        "routing": {"registryDir": str(work / "registry ?")},
        "eventLog": {"path": str(work / "logs here" / "events.jsonl")},
        "env": {"file": str(work / "secrets" / "daemon.env")},
    }
    for name in (
        f"{root}/local/github-octo-repo-15.json",
        f"{root}/local/session-credentials/item.env",
        f"{root}/logs/events.jsonl",
        f"{root}/gh-webhook.pid",
        f"{root}/poll.pid",
        f"{root}/poll-status.json",
        f"{root}/channels/slack.json",
        f"{root}/anything-else.json",
        f"{root}/portable/half-written.tmp",
        "registry ?/github-octo-repo-15.json",
        "logs here/events.jsonl",
        "secrets/daemon.env",
    ):
        _write(work, name)
    _write(work, f"{root}/portable/github-octo-repo-15.json", "{}\n")
    # Names a glob would also match: they are the project's, and are committed.
    _write(work, "state 1x/local/notes.txt", "unfinished\n")
    _write(work, "registry x/notes.txt", "unfinished\n")
    _write(work, "secrets/readme.txt", "unfinished\n")
    outside = _write(tmp_path, "outside/cli-config.yaml", "{}\n")

    exclude = checkpoint_git.exclusions(work, config, config_path=outside)
    result, _tree = _commit(work, exclude)

    assert set(result.untracked_added) == {
        "registry x/notes.txt",
        "secrets/readme.txt",
        f"{root}/portable/github-octo-repo-15.json",
        "state 1x/local/notes.txt",
    }
    assert not checkpoint_git.status(work, exclude=exclude).dirty


def test_s2_a_path_reached_through_a_link_is_compared_by_its_real_path(work, tmp_path):
    """The configuration names the state root through a symbolic link to the
    checkout: it is the same directory, and it is left out."""
    link = tmp_path / "link-to-work"
    os.symlink(work, link)
    config = {"state": {"root": str(link / "var")}}
    _write(work, "var/local/github-octo-repo-15.json")
    _write(work, "new.txt", "unfinished\n")

    result, _tree = _commit(work, checkpoint_git.exclusions(work, config))

    assert result.untracked_added == ("new.txt",)


def test_s2_save_leaves_out_the_acting_instances_files(tmp_path, monkeypatch):
    """
    Scenario: S2 — `checkpoint save` on an instance whose state is in the checkout
      Given instance "alpha" keeps its state root and its env file in the checkout it works
      When `checkpoint save` runs for the item
      Then the pushed branch holds the work, and none of the instance's files
      And the untracked files it lists are the project's only
    """
    from checkpoint_fakes import FakeLeaseProvider

    isolate_git(monkeypatch, tmp_path)
    made = make_instance(tmp_path, "alpha", make_remote(tmp_path), FakeLeaseProvider())
    checkout = made.checkout("the-loop/issue-15")
    made.config["state"]["root"] = str(checkout / "var")
    made.config["env"] = {"file": str(checkout / "daemon.env")}
    _write(checkout, "var/local/other-item.json")
    _write(checkout, "var/logs/events.jsonl")
    _write(checkout, "daemon.env")
    _write(checkout, ".the-loop/.env")
    _write(checkout, "new.txt", "unfinished\n")
    made.start(TRUSTED, checkout)

    report = checkpoint.save(
        TRUSTED,
        config=made.config,
        store=made.store,
        registry=made.registry,
        runner=made.runner,
        turn_running=lambda _ref: False,
    )

    assert report.ok, report.detail
    assert report.checkouts[0].untracked_added == ("new.txt",)
    pushed = _git(
        made.remote, "ls-tree", "-r", "--name-only", "the-loop/issue-15"
    ).splitlines()
    assert "new.txt" in pushed
    assert not [name for name in pushed if name.startswith(("var/", ".the-loop/"))]
    assert "daemon.env" not in pushed


# -- S3: a pushed untracked file is always listed ----------------------------------------


def test_s3_a_failed_row_that_was_pushed_still_lists_its_untracked_files():
    """
    Scenario: S3 — the push succeeded and the checkout then failed
      Given a save whose checkout was pushed and was then still being written
      When the result is printed
      Then the untracked files the checkpoint commit added are listed
      And a row that failed before any push lists none
    """
    row = {
        "label": "work item",
        "path": "/w/item",
        "repository": "octo/repo",
        "branch": "the-loop/issue-15",
        "pushedHead": "a" * 40,
        "checkpointCommit": True,
        "headIsCheckpoint": True,
        "untrackedAdded": ["notes/secret plan.txt"],
        "ok": False,
        "reason": "still-being-written",
        "error": "the checkout changed after the push",
    }
    document = {
        "workItem": TRUSTED,
        "instance": "alpha",
        "outcome": "failed",
        "ok": False,
        "reason": "checkout-failed",
        "detail": "one checkout failed",
        "checkouts": [row, {**row, "pushedHead": "", "untrackedAdded": ["never.txt"]}],
    }

    printed = checkpoint.render_save(document)

    assert "notes/secret plan.txt" in printed
    assert "never.txt" not in printed


# -- S4: the wait has an upper limit -----------------------------------------------------


def test_s4_save_refuses_a_wait_above_the_limit(instance):
    """
    Scenario: S4 — a wait longer than the limit
      When `save` is asked to wait longer than the limit for a running turn
      Then it is refused as a bad argument that names the limit
      And nothing is read and nothing is locked
    """
    limit = checkpoint.MAX_WAIT_SECONDS
    assert checkpoint.DEFAULT_WAIT_SECONDS < limit <= 3600

    for call in (
        lambda: checkpoint.save(
            TRUSTED, config=instance.config, wait_seconds=limit + 1
        ),
        lambda: checkpoint.save_items(
            TRUSTED, config=instance.config, wait_seconds=limit + 1
        ),
        lambda: checkpoint.save_items(
            all_items=True, config=instance.config, wait_seconds=float("inf")
        ),
        lambda: checkpoint.save_items(
            TRUSTED, config=instance.config, wait_seconds=float("nan")
        ),
    ):
        with pytest.raises(ValueError) as refused:
            call()
        assert f"{limit:g}" in str(refused.value)
    assert instance.hosts == []
    assert not instance.state_file(TRUSTED).exists()


def test_s4_the_limit_itself_is_accepted(instance):
    document = checkpoint.save_items(
        TRUSTED, config=instance.config, wait_seconds=checkpoint.MAX_WAIT_SECONDS
    )

    assert document["items"][0]["reason"] == "unreadable"


def test_s4_every_surface_refuses_a_wait_above_the_limit(instance, monkeypatch, capsys):
    """
    Scenario: S4 — the limit on the HTTP route, the MCP tool and the CLI
      When each is asked for a wait above the limit
      Then the route answers with a validation error status
      And the tool call is an error, and the CLI exits with a usage error
      And each names the limit, and no ticket is read
    """
    limit = checkpoint.MAX_WAIT_SECONDS
    with TestClient(create_app(instance.config), base_url=BASE_URL) as client:
        over_http = client.post(
            "/api/v1/checkpoint/save",
            json={"workItem": TRUSTED, "waitSeconds": limit + 1},
        )
        failed, text = _call(
            McpClient(client),
            "checkpoint_save",
            work_item=TRUSTED,
            wait_seconds=limit + 1,
        )
    monkeypatch.setattr(checkpoint_command, "_cli_config", lambda: instance.config)
    capsys.readouterr()
    exit_code = cli.main(["checkpoint", "save", TRUSTED, "--wait", "2h"])
    printed = capsys.readouterr()

    assert over_http.status_code in (400, 422)
    assert f"{limit:g}" in over_http.text
    assert failed and f"{limit:g}" in text
    assert exit_code == 2 and f"{limit:g}" in printed.err
    assert "Traceback" not in printed.err
    assert instance.hosts == []
