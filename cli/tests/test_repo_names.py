"""One repository name, one inner-loop folder (issue-576).

The resolver brings ``[host/]owner/repo`` to ``owner/repo`` for this
deployment's host; the lookup lists the folders one pull request's state may be
in. Requirement ids are docs/specs/issue-576/bugfix.md's.
"""

from __future__ import annotations

import pytest

from the_loop.graph.hooks.loops import (
    first_with_state,
    inner_loop_candidates,
    short_repo,
)

from the_loop.graph.state import STATE_FILENAME

GHE = "ghe.example.com"


def inner_loop_dir(spec_dir, number, repo, origin, host):
    """The lookup as the runtime runs it: the candidates, then the one with state."""
    return first_with_state(inner_loop_candidates(spec_dir, number, repo, origin, host))


# -- the resolver (R1.1, R1.8) ------------------------------------------------


@pytest.mark.parametrize(
    "name,host",
    [
        ("acme/api", GHE),
        (f"{GHE}/acme/api", GHE),
        ("GHE.Example.com/acme/api", GHE),  # a host is case-insensitive
        ("acme/api", "github.com"),
        ("github.com/acme/api", "github.com"),
        ("github.com/acme/api", ""),  # no host configured means github.com
    ],
)
def test_both_spellings_resolve_to_the_short_name(name, host):
    assert short_repo(name, host) == "acme/api"


def test_an_empty_name_stays_empty():
    """``--pr-repo`` left out is "the origin repository", not an error."""
    assert short_repo("", GHE) == ""


# -- abuse cases (bugfix.md § Security considerations) ------------------------


@pytest.mark.parametrize("host", [GHE, "github.com", ""])
def test_abuse_a1_a4_a_name_on_another_host_is_refused(host):
    """A1, and A4 when no host is configured: never the same repository here."""
    with pytest.raises(ValueError, match="evil.example"):
        short_repo("evil.example/acme/api", host)


def test_abuse_a4_an_enterprise_name_is_refused_when_no_host_is_configured():
    with pytest.raises(ValueError):
        short_repo(f"{GHE}/acme/api", "")


@pytest.mark.parametrize(
    "name",
    [
        "acme/..",
        "../api",
        "acme/.",
        "acme/",
        "/api",
        "acme/a%2Fpi",
        "acme/a pi",
        f"{GHE}/acme/..",
        f"{GHE}//api",
        "acme",
    ],
)
def test_abuse_a2_a_bad_segment_is_refused(name):
    with pytest.raises(ValueError):
        short_repo(name, GHE)


def test_abuse_a3_more_than_three_parts_is_refused():
    with pytest.raises(ValueError):
        short_repo(f"{GHE}/acme/api/extra", GHE)


# -- the lookup (R1.5, R2.1, R2.4) --------------------------------------------


def _rel(spec, paths):
    return [p.relative_to(spec / "pr-loops").as_posix() for p in paths]


def test_candidates_for_a_contributing_repository(tmp_path):
    got = inner_loop_candidates(tmp_path, 20, "acme/api", "acme/hub", GHE)
    assert _rel(tmp_path, got) == ["acme__api/pr-20", f"{GHE}__acme__api/pr-20"]


@pytest.mark.parametrize("repo", ["", "acme/hub", "Acme/Hub"])
def test_candidates_for_the_origin_repository(tmp_path, repo):
    """R1.5: named or not, the origin's pull request owns the unqualified folder."""
    got = inner_loop_candidates(tmp_path, 10, repo, "acme/hub", GHE)
    assert _rel(tmp_path, got) == [
        "pr-10",
        "acme__hub/pr-10",
        f"{GHE}__acme__hub/pr-10",
    ]


@pytest.mark.parametrize("host", ["github.com", ""])
def test_github_com_has_no_host_qualified_candidate(tmp_path, host):
    """R1.8: the shipped layout, and nothing else, on github.com."""
    got = inner_loop_candidates(tmp_path, 7, "octo/infra", "octo/app", host)
    assert _rel(tmp_path, got) == ["octo__infra/pr-7"]
    got = inner_loop_candidates(tmp_path, 7, "", "octo/app", host)
    assert _rel(tmp_path, got) == ["pr-7", "octo__app/pr-7"]


def test_an_unknown_origin_qualifies_every_named_repository(tmp_path):
    got = inner_loop_candidates(tmp_path, 7, "octo/infra", "", "")
    assert _rel(tmp_path, got) == ["octo__infra/pr-7"]
    assert _rel(tmp_path, inner_loop_candidates(tmp_path, 7, "", "", "")) == ["pr-7"]


def test_the_lookup_returns_the_folder_that_holds_state(tmp_path):
    """R2.1: state 21.2.1 wrote under the host-qualified folder is used in place."""
    legacy = tmp_path / "pr-loops" / f"{GHE}__acme__api" / "pr-20"
    legacy.mkdir(parents=True)
    (legacy / STATE_FILENAME).write_text("{}", encoding="utf-8")
    assert inner_loop_dir(tmp_path, 20, "acme/api", "acme/hub", GHE) == legacy


def test_the_lookup_prefers_the_first_candidate_with_state(tmp_path):
    for name in ("acme__api", f"{GHE}__acme__api"):
        folder = tmp_path / "pr-loops" / name / "pr-20"
        folder.mkdir(parents=True)
        (folder / STATE_FILENAME).write_text("{}", encoding="utf-8")
    got = inner_loop_dir(tmp_path, 20, "acme/api", "acme/hub", GHE)
    assert got == tmp_path / "pr-loops" / "acme__api" / "pr-20"


def test_the_lookup_creates_nothing_and_defaults_to_the_short_folder(tmp_path):
    """R2.4: a lookup is a read."""
    got = inner_loop_dir(tmp_path, 20, "acme/api", "acme/hub", GHE)
    assert got == tmp_path / "pr-loops" / "acme__api" / "pr-20"
    assert not (tmp_path / "pr-loops").exists()


# -- the recorded pull-request row ---------------------------------------------


def test_a_recorded_row_names_the_short_folder_on_an_enterprise_host():
    """The row's `stateDir` is the folder new state goes to, whatever its
    `repository` spells; a host-qualified one already stored is kept."""
    from the_loop.graph.state import PullRequest

    row = {
        "ref": f"github:{GHE}/acme/api#20",
        "repository": f"{GHE}/acme/api",
        "number": 20,
    }
    fresh = PullRequest.from_dict(row, origin="acme/hub")
    assert fresh and fresh.state_dir == "pr-loops/acme__api/pr-20"
    own = PullRequest.from_dict(
        {
            "ref": f"github:{GHE}/acme/hub#10",
            "repository": f"{GHE}/acme/hub",
            "number": 10,
        },
        origin=f"{GHE}/acme/hub",  # as the work item's own ref spells it
    )
    assert own and own.state_dir == "pr-loops/pr-10"
    stored = f"pr-loops/{GHE}__acme__api/pr-20"
    kept = PullRequest.from_dict({**row, "stateDir": stored}, origin="acme/hub")
    assert kept and kept.state_dir == stored
