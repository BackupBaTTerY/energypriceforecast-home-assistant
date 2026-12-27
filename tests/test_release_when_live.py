"""The timed release publishes only when the API is really there."""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_PATH = Path(__file__).parents[1] / ".github/scripts/release_when_live.py"
_SPEC = importlib.util.spec_from_file_location("release_when_live", _PATH)
timer = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(timer)

NOW = datetime(2026, 12, 31, 23, 15, tzinfo=timezone.utc)
SHA = "a" * 40


def _prices(hours: int = 48) -> dict:
    stamp = lambda h: (NOW + timedelta(hours=h)).isoformat()  # noqa: E731
    return {"entries": [
        {"start": stamp(h), "end": stamp(h + 1), "value": 0.1, "source": "forecast"}
        for h in range(hours)
    ]}


def test_the_window() -> None:
    assert timer.phase(NOW - timedelta(days=1)) == "closed"
    assert timer.phase(NOW) == "open"
    assert timer.phase(timer.DEADLINE) == "late"
    assert timer.phase(NOW.replace(year=2027)) == "closed"


def test_a_missing_zone_is_named() -> None:
    answer = {"markets": [{"market": "DE"}, {"market": "EE"}]}
    assert timer.markets_missing(("DE", "EE", "IE"), answer) == ["IE"]
    assert timer.markets_missing(("DE",), {}) == ["DE"]


def test_prices_have_to_be_usable() -> None:
    assert timer.price_problem(_prices(), NOW) is None
    assert timer.price_problem({}, NOW) == "no prices"
    assert timer.price_problem(_prices(12), NOW) == "ends too early"
    gap = _prices()
    del gap["entries"][5]
    assert timer.price_problem(gap, NOW) == "a gap"
    empty = _prices()
    empty["entries"][3]["value"] = None
    assert timer.price_problem(empty, NOW) == "an hour without a price"


@pytest.mark.parametrize(
    ("phase", "problems", "commit", "code", "published"),
    [
        ("open", [], None, 0, True),
        ("open", ["not live yet: IE"], None, 0, False),
        ("late", ["not live yet: IE"], None, 1, False),
        ("late", [], None, 0, True),
        ("open", [], "checks not green: HACS", 1, False),
        ("closed", [], None, 0, False),
    ],
)
def test_it_publishes_only_when_all_is_well(
    monkeypatch, phase, problems, commit, code, published
) -> None:
    calls = []
    monkeypatch.setenv("RELEASE_SHA", SHA)
    monkeypatch.setenv("GH_REPO", "owner/repo")
    monkeypatch.setattr(timer.sys, "argv", ["release_when_live.py"])
    monkeypatch.setattr(timer, "phase", lambda now: phase)
    monkeypatch.setattr(timer, "released", lambda version: False)
    monkeypatch.setattr(timer, "commit_problem", lambda repo, sha: commit)
    monkeypatch.setattr(timer, "api_problems", lambda expected: problems)
    monkeypatch.setattr(timer, "gh", lambda *args: calls.append(args) or "")

    assert timer.main() == code
    assert bool(calls) is published
    if published:
        assert [c[0] for c in calls] == ["api", "release"]
        assert f"sha={SHA}" in calls[0] and "force=false" in calls[0]


def test_a_dry_run_never_publishes(monkeypatch) -> None:
    calls = []
    monkeypatch.setenv("RELEASE_SHA", SHA)
    monkeypatch.setenv("GH_REPO", "owner/repo")
    monkeypatch.setattr(timer.sys, "argv", ["release_when_live.py", "--dry-run"])
    monkeypatch.setattr(timer, "released", lambda version: False)
    monkeypatch.setattr(timer, "commit_problem", lambda repo, sha: None)
    monkeypatch.setattr(timer, "api_problems", lambda expected: [])
    monkeypatch.setattr(timer, "gh", lambda *args: calls.append(args) or "")
    assert timer.main() == 0
    assert calls == []
