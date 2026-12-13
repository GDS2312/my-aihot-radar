#!/usr/bin/env python3
"""Lightweight local HTTP server for my-aihot-radar (127.0.0.1:8798).

Uses Python stdlib only for ultra-low memory footprint (< 45 MB RSS) and instant
< 10 ms cached snapshot responses with zero LLM calls on page load.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import collector

PROJECT_ROOT = Path(__file__).resolve().parent
STATIC_DIR = PROJECT_ROOT / "static"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8798


class RadarAppState:
    """Thread-safe snapshot cache and refresh coordinator."""

    def __init__(
        self,
        snapshot_path: Path = collector.SNAPSHOT_PATH,
        refresh_fn: Optional[Callable[[], Dict[str, Any]]] = None,
    ) -> None:
        self.snapshot_path = snapshot_path
        self.refresh_fn = refresh_fn or (lambda: collector.refresh_snapshot(path=snapshot_path))
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._cache: Optional[Dict[str, Any]] = None
        self._cache_mtime: float = -1.0

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            if self.snapshot_path.exists():
                mtime = self.snapshot_path.stat().st_mtime
                if self._cache is not None and mtime == self._cache_mtime:
                    return self._cache
                loaded = collector.load_snapshot(self.snapshot_path)
                if loaded is not None:
                    self._cache = loaded
                    self._cache_mtime = mtime
                    return loaded
            if self._cache is not None:
                return self._cache
            return {
                "schema_version": 1,
                "generated_at": "",
                "date_label": "",
                "headline": "尚未抓取快照，请点击右上角「立即刷新抓取」获取最新 AI 情报。",
                "default_watch_tags": list(collector.DEFAULT_WATCH_TAGS),
                "meta": {
                    "app_name": "我的个人 AI 热点雷达站",
                    "aihot_home_url": collector.AIHOT_HOME_URL,
                    "raw_total": 0,
                    "deduped_total": 0,
                    "merged_duplicates": 0,
                    "noise_count": 0,
                    "radar_hit_count": 0,
                    "sources_ok": 0,
                    "sources_total": 4,
                },
                "sources": {},
                "items": [],
                "wall": {"aihot_daily": [], "aihot_hot": [], "hn_github": []},
            }

    def refresh(self) -> Dict[str, Any]:
        with self._refresh_lock:
            snap = self.refresh_fn()
            with self._lock:
                self._cache = snap
                if self.snapshot_path.exists():
                    self._cache_mtime = self.snapshot_path.stat().st_mtime
            return snap


def make_handler(state: RadarAppState, static_dir: Path = STATIC_DIR, port: int = DEFAULT_PORT):
    """Build a request handler bound to RadarAppState."""

    class RadarHTTPRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            if os.environ.get("RADAR_QUIET") == "1":
                return
            super().log_message(format, *args)

        def _send_bytes(
            self,
            body: bytes,
            content_type: str,
            status: int = HTTPStatus.OK,
            cache_control: str = "no-store",
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(body, "application/json; charset=utf-8", status=status)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0 or length > 2_000_000:
                return {}
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def _serve_static_file(self, rel_path: str) -> None:
            clean_rel = rel_path.lstrip("/") or "index.html"
            if ".." in Path(clean_rel).parts:
                self._send_json({"error": "Forbidden"}, status=HTTPStatus.FORBIDDEN)
                return

            if clean_rel == "data/snapshot.json":
                snap = state.get_snapshot()
                self._send_json(snap)
                return

            target = (static_dir / clean_rel).resolve()
            root_resolved = static_dir.resolve()
            if not str(target).startswith(str(root_resolved)) or not target.is_file():
                self._send_json({"error": "Not Found"}, status=HTTPStatus.NOT_FOUND)
                return

            mime, _ = mimetypes.guess_type(str(target))
            ctype = mime or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
                ctype = f"{ctype}; charset=utf-8"
            self._send_bytes(target.read_bytes(), ctype, status=HTTPStatus.OK)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                snap = state.get_snapshot()
                self._send_json(
                    {
                        "ok": True,
                        "mode": "local",
                        "port": port,
                        "snapshot_generated_at": snap.get("generated_at", ""),
                        "item_count": len(snap.get("items", [])),
                    }
                )
                return

            if path == "/api/snapshot":
                snap = state.get_snapshot()
                payload = dict(snap)
                payload["runtime_mode"] = "local"
                self._send_json(payload)
                return

            self._serve_static_file(path)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/refresh":
                try:
                    snap = state.refresh()
                    payload = dict(snap)
                    payload["runtime_mode"] = "local"
                    self._send_json(payload)
                except Exception as exc:
                    self._send_json(
                        {"ok": False, "error": f"刷新失败：{exc}"},
                        status=HTTPStatus.INTERNAL_SERVER_ERROR,
                    )
                return

            if path == "/api/export/markdown":
                body = self._read_json_body()
                snap = state.get_snapshot()
                item_ids = body.get("item_ids") or []
                watch_tags = body.get("watch_tags") or snap.get("default_watch_tags") or collector.DEFAULT_WATCH_TAGS
                title = body.get("title") or None

                all_items = snap.get("items", [])
                if item_ids:
                    id_set = set(item_ids)
                    selected = [it for it in all_items if it.get("id") in id_set]
                else:
                    selected = [it for it in all_items if not it.get("is_noise")][:12]

                md = collector.export_obsidian_markdown(
                    selected,
                    date_label=snap.get("date_label") or None,
                    watch_tags=watch_tags,
                    title=title,
                )
                date_str = snap.get("date_label") or "today"
                self._send_json(
                    {
                        "ok": True,
                        "count": len(selected),
                        "filename": f"{date_str}-AI热点简报.md",
                        "markdown": md,
                    }
                )
                return

            self._send_json({"error": "Not Found"}, status=HTTPStatus.NOT_FOUND)

    return RadarHTTPRequestHandler


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    state: Optional[RadarAppState] = None,
    static_dir: Path = STATIC_DIR,
) -> ThreadingHTTPServer:
    app_state = state or RadarAppState()
    handler = make_handler(app_state, static_dir=static_dir, port=port)
    ThreadingHTTPServer.allow_reuse_address = True
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="my-aihot-radar local server")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()

    srv = create_server(host=args.host, port=args.port)
    print(f"[my-aihot-radar] Listening on http://{args.host}:{args.port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
