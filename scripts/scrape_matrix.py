#!/usr/bin/env python3
"""Live scraping test matrix across public sites and document types.

Covers static HTML, JS-rendered pages, browser SPAs, tables, e-commerce
listings and a JSON API. Runs through the real Wraith stack (anonymity egress,
worker engines, API, persistence) and can either verify and clean up temporary
sources, or install persistent demo sources + jobs.

Usage:
    .venv/bin/python scripts/scrape_matrix.py            # test + cleanup
    .venv/bin/python scripts/scrape_matrix.py --install  # keep as Demo: ... sources/jobs
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time
from typing import Any, Dict, List

import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE = os.getenv("WRAITH_BASE_URL", "http://127.0.0.1:3000").rstrip("/")

CONFIG_PATH = pathlib.Path(__file__).with_name("scrape_targets.json")
_CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
WORKFLOW = _CONFIG["workflow"]
TARGETS: List[Dict[str, Any]] = _CONFIG["targets"]


def admin_password() -> str:
    value = os.getenv("ADMIN_PASSWORD")
    if value:
        return value
    env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            if line.startswith("ADMIN_PASSWORD="):
                return line.split("=", 1)[1].strip()
    raise SystemExit("ADMIN_PASSWORD not set and .env not found")


def login() -> tuple[requests.Session, str]:
    session = requests.Session()
    response = session.post(
        f"{BASE}/api/v1/auth/login",
        json={"username": os.getenv("ADMIN_USERNAME", "admin"), "password": admin_password()},
        timeout=30,
    )
    response.raise_for_status()
    return session, response.json()["csrf"]


def api_request(session: requests.Session, csrf: str, method: str, path: str, **kwargs):
    headers = kwargs.pop("headers", {}) or {}
    if method.upper() not in ("GET", "HEAD"):
        headers["X-CSRF-Token"] = csrf
    return session.request(method, f"{BASE}{path}", headers=headers, timeout=kwargs.pop("timeout", 180), **kwargs)


def find_by_name(items: List[Dict[str, Any]], name: str):
    return next((item for item in items if item.get("name") == name), None)


def validate_target(session: requests.Session, csrf: str, target: Dict[str, Any]) -> None:
    response = api_request(
        session, csrf, "POST", "/api/v1/recipes/validate",
        json={"recipe": json.dumps(target["recipe"])},
    )
    if response.status_code != 200 or not response.json().get("ok"):
        raise RuntimeError(f"recipe invalid: {response.text[:300]}")


def run_job_and_wait(session: requests.Session, csrf: str, job_id: int, timeout: float = 150.0) -> Dict[str, Any]:
    before = {run["id"] for run in api_request(session, csrf, "GET", f"/api/v1/runs?job_id={job_id}&limit=20").json().get("runs", [])}
    response = api_request(session, csrf, "POST", f"/api/v1/jobs/{job_id}/run")
    if response.status_code != 202:
        raise RuntimeError(f"run trigger failed: {response.status_code} {response.text[:200]}")
    deadline = time.time() + timeout
    while time.time() < deadline:
        runs = api_request(session, csrf, "GET", f"/api/v1/runs?job_id={job_id}&limit=20").json().get("runs", [])
        fresh = [run for run in runs if run["id"] not in before]
        if fresh:
            run = fresh[0]
            if run["status"] in ("success", "error", "partial"):
                return run
        time.sleep(2)
    raise RuntimeError("timed out waiting for job run")


def verify_sample(session: requests.Session, csrf: str, source_id: int, target: Dict[str, Any]) -> None:
    response = api_request(session, csrf, "POST", f"/api/v1/sources/{source_id}/sample/refresh", timeout=240)
    if response.status_code != 200:
        raise RuntimeError(f"sample refresh failed: {response.status_code} {response.text[:300]}")
    body = response.json()
    count = int(body.get("count", 0))
    if count < target["min_items"]:
        raise RuntimeError(f"expected >= {target['min_items']} items, got {count}")
    items = body.get("items") or []
    expect_fields = target.get("expect_fields") or []
    if expect_fields:
        sample = next((item for item in items if item.get("title")), items[0] if items else {})
        if not sample:
            raise RuntimeError("no sample item returned")
        fields = sample.get("fields") or {}
        missing = [name for name in expect_fields if not fields.get(name)]
        if missing:
            raise RuntimeError(f"missing expected fields {missing}; got {list(fields)}")
    preview = api_request(
        session, csrf, "POST", "/api/v1/workflows/preview",
        json={"workflow": WORKFLOW, "source_ids": [source_id], "inputs": {}},
    )
    if preview.status_code != 200:
        raise RuntimeError(f"workflow preview failed: {preview.status_code} {preview.text[:200]}")
    if int(preview.json().get("count", 0)) < 1:
        raise RuntimeError("workflow preview returned 0 items")


def test_mode(session: requests.Session, csrf: str, only: List[str]) -> int:
    failures = 0
    for target in TARGETS:
        if only and target["slug"] not in only:
            continue
        name = f"matrix-{target['slug']}-{int(time.time())}"
        source_id = None
        print(f"[..] {target['slug']} ({target['kind']}) ...", flush=True)
        started = time.time()
        try:
            validate_target(session, csrf, target)
            created = api_request(
                session, csrf, "POST", "/api/v1/sources",
                json={
                    "name": name,
                    "base_url": target["base_url"],
                    "recipe": json.dumps(target["recipe"]),
                    "engine": target["engine"],
                    "enabled": True,
                },
            )
            if created.status_code != 201:
                raise RuntimeError(f"create source failed: {created.status_code} {created.text[:200]}")
            source_id = created.json()["source"]["id"]
            verify_sample(session, csrf, source_id, target)
            print(f"[ok] {target['slug']} — {target['kind']} in {time.time() - started:.1f}s", flush=True)
        except Exception as exc:
            failures += 1
            print(f"[FAIL] {target['slug']}: {exc}", flush=True)
        finally:
            if source_id is not None:
                api_request(session, csrf, "DELETE", f"/api/v1/sources/{source_id}")
    return failures


def install_mode(session: requests.Session, csrf: str, only: List[str]) -> int:
    failures = 0
    for target in TARGETS:
        if only and target["slug"] not in only:
            continue
        source_name = f"Demo: {target['name']}"
        job_name = f"Demo: {target['name']}"
        print(f"[..] installing {source_name} ({target['kind']}) ...", flush=True)
        try:
            validate_target(session, csrf, target)
            sources = api_request(session, csrf, "GET", "/api/v1/sources").json().get("sources", [])
            source = find_by_name(sources, source_name)
            payload = {
                "name": source_name,
                "base_url": target["base_url"],
                "recipe": json.dumps(target["recipe"]),
                "engine": target["engine"],
                "enabled": True,
            }
            if source:
                response = api_request(session, csrf, "PATCH", f"/api/v1/sources/{source['id']}", json=payload)
                if response.status_code != 200:
                    raise RuntimeError(f"update source failed: {response.status_code} {response.text[:200]}")
                source_id = source["id"]
            else:
                response = api_request(session, csrf, "POST", "/api/v1/sources", json=payload)
                if response.status_code != 201:
                    raise RuntimeError(f"create source failed: {response.status_code} {response.text[:200]}")
                source_id = response.json()["source"]["id"]
            verify_sample(session, csrf, source_id, target)

            jobs = api_request(session, csrf, "GET", "/api/v1/jobs").json().get("jobs", [])
            job = find_by_name(jobs, job_name)
            if job:
                response = api_request(
                    session, csrf, "PATCH", f"/api/v1/jobs/{job['id']}",
                    json={"workflow": WORKFLOW, "source_ids": [source_id]},
                )
                if response.status_code != 200:
                    raise RuntimeError(f"update job failed: {response.status_code} {response.text[:200]}")
                job_id = job["id"]
            else:
                response = api_request(
                    session, csrf, "POST", "/api/v1/jobs",
                    json={
                        "name": job_name,
                        "description": f"{target['kind']} demo source",
                        "source_ids": [source_id],
                        "workflow": WORKFLOW,
                    },
                )
                if response.status_code != 201:
                    raise RuntimeError(f"create job failed: {response.status_code} {response.text[:200]}")
                job_id = response.json()["job"]["id"]
            run = run_job_and_wait(session, csrf, job_id)
            if run["status"] not in ("success", "partial") or int(run.get("items_found", 0)) < target["min_items"]:
                raise RuntimeError(f"job run {run['id']} status={run['status']} found={run.get('items_found')}")
            print(
                f"[ok] {source_name} -> job {job_id}, run {run['id']}: "
                f"{run['items_found']} found, {run['items_selected']} selected",
                flush=True,
            )
        except Exception as exc:
            failures += 1
            print(f"[FAIL] {source_name}: {exc}", flush=True)
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="keep Demo sources/jobs and run their jobs")
    parser.add_argument("--only", default="", help="comma-separated slugs to run")
    args = parser.parse_args()
    session, csrf = login()
    only = [part.strip() for part in args.only.split(",") if part.strip()]
    failures = install_mode(session, csrf, only) if args.install else test_mode(session, csrf, only)
    if failures:
        print(f"{failures} target(s) failed")
        return 1
    print("scrape matrix complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
