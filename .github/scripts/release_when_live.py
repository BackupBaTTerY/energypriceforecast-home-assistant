"""Publish one prepared version, but only once the API it needs is live.

Run by .github/workflows/release-when-live.yml. The commit to publish is named
in the repository variable TIMED_RELEASE_SHA; without it nothing happens.

Order: inside the time window? already released? commit tested and ahead of
main? every zone live? Only then main moves to the commit and the release is
created. Each step can be repeated, so a run that stopped halfway is finished
by the next one.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = "https://api.energypriceforecast.eu/api/v2"
OPENS = datetime(2026, 12, 31, 23, 10, tzinfo=timezone.utc)
# The last zones can go live until 15:30 in Berlin. After that a person decides.
DEADLINE = datetime(2027, 1, 1, 14, 50, tzinfo=timezone.utc)
CLOSES = datetime(2027, 1, 2, 0, 0, tzinfo=timezone.utc)
REQUIRED_CHECKS = ("Hassfest", "HACS", "Tests (HA 2025.6", "Tests (current HA")
MIN_AHEAD = timedelta(hours=24)


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def phase(now: datetime) -> str:
    """"closed" (do nothing), "open" (try) or "late" (try, then complain)."""
    if not OPENS <= now < CLOSES:
        return "closed"
    return "late" if now >= DEADLINE else "open"


def markets_missing(expected: tuple[str, ...], answer: dict) -> list[str]:
    live = {zone.get("market") for zone in answer.get("markets") or []}
    return [market for market in expected if market not in live]


def price_problem(answer: dict, now: datetime) -> str | None:
    """Why this price answer is not good enough to send users to, if so."""
    entries = answer.get("entries") or []
    if not entries:
        return "no prices"
    if any(not isinstance(e.get("value"), (int, float)) for e in entries):
        return "an hour without a price"
    if any(a["end"] != b["start"] for a, b in zip(entries, entries[1:])):
        return "a gap"
    if not any(e.get("source") == "forecast" for e in entries):
        return "no forecast"
    if moment(entries[-1]["end"]) < now + MIN_AHEAD:
        return "ends too early"
    return None


def fetch(path: str) -> dict:
    request = urllib.request.Request(
        f"{API}/{path}", headers={"User-Agent": "energypriceforecast-release-check"}
    )
    with urllib.request.urlopen(request, timeout=40) as response:
        return json.load(response)


def api_problems(expected: tuple[str, ...]) -> list[str]:
    try:
        missing = markets_missing(expected, fetch("markets"))
    except Exception as err:  # noqa: BLE001 - any failure means "not live"
        return [f"markets: {err}"]
    if missing:
        return [f"not live yet: {', '.join(missing)}"]
    problems = []
    for market in expected:
        try:
            answer = fetch(f"home-assistant/prices?country={market}&hours=48")
            problem = price_problem(answer, datetime.now(timezone.utc))
        except Exception as err:  # noqa: BLE001
            problem = str(err)
        if problem:
            problems.append(f"{market}: {problem}")
        time.sleep(0.3)
    return problems


def zones() -> tuple[str, ...]:
    path = ROOT / "custom_components/energypriceforecast/const.py"
    spec = importlib.util.spec_from_file_location("epf_const", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(module.MARKETS)


def gh(*args: str) -> str:
    return subprocess.run(
        ["gh", *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def released(version: str) -> bool:
    return (
        subprocess.run(
            ["gh", "release", "view", version], capture_output=True, check=False
        ).returncode
        == 0
    )


def commit_problem(repo: str, sha: str) -> str | None:
    state = gh("api", f"repos/{repo}/compare/main...{sha}", "--jq", ".status")
    if state not in ("ahead", "identical"):
        return f"main has moved on ({state}); merge it first and test again"
    runs = json.loads(gh("api", f"repos/{repo}/commits/{sha}/check-runs?per_page=100"))
    good = [r["name"] for r in runs["check_runs"] if r["conclusion"] == "success"]
    absent = [n for n in REQUIRED_CHECKS if not any(g.startswith(n) for g in good)]
    return f"checks not green: {', '.join(absent)}" if absent else None


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    now = datetime.now(timezone.utc)
    current = phase(now)
    if current == "closed" and not dry_run:
        print("Outside the release window; nothing to do.")
        return 0

    sha = os.environ["RELEASE_SHA"]
    repo = os.environ["GH_REPO"]
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        print("TIMED_RELEASE_SHA must be a full commit id.")
        return 1
    manifest = ROOT / "custom_components/energypriceforecast/manifest.json"
    version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    notes = ROOT / f".github/release-notes/{version}.md"
    if released(version):
        print(f"{version} is already published.")
        return 0
    if not notes.is_file() or not notes.read_text(encoding="utf-8").strip():
        print(f"No release notes for {version}.")
        return 1
    if problem := commit_problem(repo, sha):
        print(problem)
        return 1

    problems = api_problems(zones())
    if problems:
        print("\n".join(problems))
        if current == "late":
            print(f"Deadline passed: {version} was NOT published. A person decides.")
            return 1
        return 0
    if dry_run:
        print(f"Everything is ready; {version} would be published now.")
        return 0

    gh("api", "-X", "PATCH", f"repos/{repo}/git/refs/heads/main",
       "-f", f"sha={sha}", "-F", "force=false")
    gh("release", "create", version, "--target", sha, "--latest",
       "--title", version, "--notes-file", str(notes))
    print(f"Published {version}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
