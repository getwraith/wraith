#!/usr/bin/env python3
"""Fetch live, licensed format fixtures through Wraith egress and validate parsing.

Requires network access through the configured anonymity egress.  Run with
``--direct`` only when the operator explicitly accepts direct egress.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "packages" / "core"))
sys.path.insert(0, str(ROOT / "services" / "worker"))

from anonymity.config import TorConfig
from anonymity.egress import EgressClient, EgressConfig
from wraith_worker.archive import ArchiveLimits, read_archive
from wraith_worker.safe_fetch import safe_get


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", default=str(ROOT / "examples" / "live-format-sources.yaml"))
    parser.add_argument("--egress-mode", choices=("tor", "direct"), default="tor")
    parser.add_argument("--only", default="", help="comma-separated formats")
    args = parser.parse_args()

    manifest = yaml.safe_load(Path(args.manifest).read_text())
    sources = manifest.get("sources") or []
    wanted = {item.strip() for item in args.only.split(",") if item.strip()}
    selected = [item for item in sources if not wanted or item.get("format") in wanted]
    if not selected:
        raise SystemExit("No matching manifest entries.")
    config = EgressConfig(
        mode=args.egress_mode,
        tor=TorConfig(enabled=True, socks_url="socks5h://127.0.0.1:9050", control_host="127.0.0.1", control_port=9051, stream_isolation=False),
        timeout=70.0,
        retries=2,
        min_delay=0.0,
        max_delay=0.0,
        allow_proxy_fallback=False,
        allow_direct_fallback=False,
    )
    egress = EgressClient(config)
    # Avoid unnecessary NEWNYM calls for a short fixture check.
    egress.tor._last_renew = time.monotonic()

    failures = []
    for entry in selected:
        fmt = entry["format"]
        url = entry["url"]
        started = time.monotonic()
        try:
            response = safe_get(egress, url, timeout=60)
            response.raise_for_status()
            data = response.content or b""
            limits_cfg = entry.get("limits") or {}
            limits = ArchiveLimits(
                max_archive_bytes=int(limits_cfg.get("max_archive_bytes", 20_000_000)),
                max_file_bytes=int(limits_cfg.get("max_file_bytes", 5_000_000)),
                max_total_bytes=int(limits_cfg.get("max_total_bytes", 25_000_000)),
                max_members=int(limits_cfg.get("max_members", 500)),
                max_files=int(limits_cfg.get("max_files", 25)),
                max_output_chars=int(limits_cfg.get("max_output_chars", 200_000)),
                scan=True,
            )
            result = read_archive(
                data,
                include=entry.get("include") or ["**/*"],
                limits=limits,
                filename_hint=entry["filename"],
            )
            if entry.get("expected_kind") and result.kind != entry["expected_kind"]:
                raise AssertionError(f"kind={result.kind!r}, expected {entry['expected_kind']!r}")
            if not result.files:
                raise AssertionError(f"no files extracted; warnings={result.warnings}")
            if entry.get("expected_file_kind"):
                kinds = {f.kind for f in result.files}
                if entry["expected_file_kind"] not in kinds:
                    raise AssertionError(f"file kinds={sorted(kinds)}, expected {entry['expected_file_kind']!r}")
            combined = "\n".join(f.data.decode("utf-8", "replace") for f in result.files)
            if entry.get("expect") and entry["expect"] not in combined:
                raise AssertionError(f"expected text {entry['expect']!r} not found")
            elapsed = time.monotonic() - started
            print(f"[ok] {fmt:8} {result.kind}/{','.join(sorted({f.kind for f in result.files}))} "
                  f"{len(data)} bytes in {elapsed:.2f}s ({len(result.files)} file(s))", flush=True)
        except Exception as exc:
            failures.append(fmt)
            print(f"[FAIL] {fmt:8} {type(exc).__name__}: {exc}", flush=True)
    if failures:
        print("failed formats:", ", ".join(failures))
        return 1
    print(f"live format check passed: {len(selected)}/{len(selected)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
