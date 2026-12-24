#!/usr/bin/env python3
"""Automatic semantic versioning from Conventional Commits.

Release tags are the version source of truth: ``app-vX.Y.Z`` for the app and
``cli-vX.Y.Z`` for the CLI. On every push to main this script inspects commits
since each component's latest tag, computes the next semantic version
(pre-1.0: breaking and ``feat`` bump minor, ``fix``/``perf`` bump patch; other
types do not bump), creates the new tags on the merged commit and outputs them
so the workflow can dispatch the release builds. Release builds derive their
package version from the tag; no manual bump commit or push to main is needed.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONVENTIONAL = re.compile(r"^(?P<type>[A-Za-z]+)(?:\((?P<scope>[^)]+)\))?(?P<breaking>!)?:\s+\S")
RANK = {"patch": 1, "minor": 2, "major": 3}
BUMPS = {"fix": "patch", "perf": "patch", "feat": "minor"}


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, text=True, capture_output=True, check=check)


def latest_tag(prefix: str) -> str | None:
    result = git("describe", "--tags", "--match", f"{prefix}-v*", "--abbrev=0", "HEAD", check=False)
    return result.stdout.strip() or None


def version_from_tag(tag: str | None, prefix: str) -> str:
    if not tag:
        return "0.0.0"
    match = re.match(rf"^{re.escape(prefix)}-v(\d+\.\d+\.\d+)$", tag)
    if not match:
        raise SystemExit(f"Unexpected tag format: {tag}")
    return match.group(1)


def pending_commits(base: str | None):
    rev = f"{base}..HEAD" if base else "HEAD"
    raw = git("log", "--no-merges", "--format=%H%x1f%s%x1f%b%x1e", rev).stdout
    for record in raw.split("\x1e"):
        record = record.strip("\n")
        if not record.strip():
            continue
        sha, subject, body = (record.split("\x1f") + ["", ""])[:3]
        sha = sha.strip()
        subject = subject.strip()
        files = [
            line.strip()
            for line in git("diff-tree", "--no-commit-id", "--name-only", "-r", sha).stdout.splitlines()
            if line.strip()
        ]
        if not files:
            continue
        applies_app = any(not path.startswith("services/cli/") for path in files)
        applies_cli = any(path.startswith("services/cli/") for path in files)
        match = CONVENTIONAL.match(subject)
        if not match:
            continue
        breaking = bool(match.group("breaking")) or "BREAKING CHANGE:" in body or "BREAKING-CHANGE:" in body
        bump = "major" if breaking else BUMPS.get(match.group("type").lower())
        if not bump:
            continue
        if applies_app:
            yield "app", bump, subject
        if applies_cli:
            yield "cli", bump, subject


def choose_bump(commits) -> str | None:
    chosen = None
    for _, bump, _ in commits:
        if chosen is None or RANK[bump] > RANK[chosen]:
            chosen = bump
    return chosen


def next_version(current: str, bump: str) -> str:
    major, minor, patch = (int(part) for part in current.split(".")[:3])
    if major == 0:
        if bump in ("major", "minor"):
            return f"0.{minor + 1}.0"
        return f"0.{minor}.{patch + 1}"
    if bump == "major":
        return f"{major + 1}.0.0"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="create and push release tags")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    app_prev_tag = latest_tag("app")
    cli_prev_tag = latest_tag("cli")
    app_current = version_from_tag(app_prev_tag, "app")
    cli_current = version_from_tag(cli_prev_tag, "cli")

    all_for_app = list(pending_commits(app_prev_tag))
    all_for_cli = list(pending_commits(cli_prev_tag))
    app_commits = [item for item in all_for_app if item[0] == "app"]
    cli_commits = [item for item in all_for_cli if item[0] == "cli"]
    app_bump = choose_bump(app_commits)
    cli_bump = choose_bump(cli_commits)
    app_next = next_version(app_current, app_bump) if app_bump else app_current
    cli_next = next_version(cli_current, cli_bump) if cli_bump else cli_current

    app_tag = f"app-v{app_next}" if app_bump else ""
    cli_tag = f"cli-v{cli_next}" if cli_bump else ""
    print(f"app: {app_current} -> {app_next} ({app_bump or 'no bump'}; since {app_prev_tag or 'root'})")
    print(f"cli: {cli_current} -> {cli_next} ({cli_bump or 'no bump'}; since {cli_prev_tag or 'root'})")
    for component, bump, subject in app_commits + cli_commits:
        print(f"  {component} {bump}: {subject}")

    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as fh:
            fh.write(f"app_tag={app_tag}\ncli_tag={cli_tag}\napp_version={app_next}\ncli_version={cli_next}\n")

    if not app_bump and not cli_bump:
        print("No conventional version bump needed.")
        return 0
    if args.dry_run or not args.apply:
        print("Dry run; no tags created.")
        return 0

    head = git("rev-parse", "HEAD").stdout.strip()
    tags = [tag for tag in (app_tag, cli_tag) if tag]
    for tag in tags:
        if git("rev-parse", "--verify", "--quiet", f"refs/tags/{tag}", check=False).returncode == 0:
            raise SystemExit(f"Tag already exists: {tag}")
        git("tag", tag, head)
    git("push", "origin", *tags)
    print(f"Created and pushed tags at {head[:12]}: {', '.join(tags)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
