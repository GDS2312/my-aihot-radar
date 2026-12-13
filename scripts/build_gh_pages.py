#!/usr/bin/env python3
"""Build 100% self-contained pure-static GitHub Pages bundle under dist-gh-pages/."""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "static"
DATA_SNAPSHOT = PROJECT_ROOT / "data" / "snapshot.json"
DIST_DIR = PROJECT_ROOT / "dist-gh-pages"

EXTERNAL_URL_RE = re.compile(r"https?://", re.IGNORECASE)


def audit_static_zero_cdn(static_dir: Path) -> list[str]:
    """Return any external http(s):// occurrences found in static assets."""
    violations: list[str] = []
    for path in sorted(static_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".html", ".css", ".js", ".svg"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line_no, line in enumerate(text.splitlines(), 1):
            if EXTERNAL_URL_RE.search(line):
                violations.append(f"{path.name}:{line_no}: {line.strip()[:120]}")
    return violations


def build_dist(
    static_dir: Path = STATIC_DIR,
    snapshot_path: Path = DATA_SNAPSHOT,
    dist_dir: Path = DIST_DIR,
) -> Path:
    if not snapshot_path.is_file():
        raise FileNotFoundError(
            f"Snapshot not found at {snapshot_path}. Run collector.py first."
        )

    # Validate snapshot JSON
    snap = json.loads(snapshot_path.read_text(encoding="utf-8"))
    if not isinstance(snap, dict) or not snap.get("items"):
        raise ValueError("Snapshot JSON has no items; refusing to build empty static site.")

    violations = audit_static_zero_cdn(static_dir)
    if violations:
        raise ValueError(
            "External URL found in static assets (violates zero-CDN rule):\n"
            + "\n".join(violations)
        )

    if dist_dir.exists():
        shutil.rmtree(dist_dir)
    dist_dir.mkdir(parents=True, exist_ok=True)

    # Copy all static files
    for src in static_dir.iterdir():
        dst = dist_dir / src.name
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

    # Copy snapshot JSON into dist-gh-pages/data/snapshot.json
    data_out = dist_dir / "data"
    data_out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(snapshot_path, data_out / "snapshot.json")

    # Disable Jekyll so GitHub Pages serves everything verbatim
    (dist_dir / ".nojekyll").write_text("", encoding="utf-8")

    return dist_dir


if __name__ == "__main__":
    try:
        out = build_dist()
        snap = json.loads((out / "data" / "snapshot.json").read_text(encoding="utf-8"))
        print(
            f"[build_gh_pages] Built {out} successfully "
            f"(items={len(snap.get('items', []))}, generated_at={snap.get('generated_at', '')})"
        )
    except Exception as exc:
        print(f"[build_gh_pages] ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
