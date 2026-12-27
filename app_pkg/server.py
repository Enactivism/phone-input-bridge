"""HTTP + SSE server for Phone Input Bridge."""

from __future__ import annotations

import collections
import json
import mimetypes
import queue
import re
import threading
import time
import urllib.parse
import uuid
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .config import DEFAULT_HOST, DEFAULT_PORT, MAX_BODY_BYTES, detect_lan_interfaces
from .events import EventBroker
from .qr import render_qr_svg
from .typer import ALLOWED_KEYS, CursorTyper

BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

MOBILE_UA_RE = re.compile(
    r"Android|webOS|iPhone|iPad|iPod|BlackBerry|IEMobile|Opera Mini|Mobile", re.I
)


def safe_append_against_recent(recent_text: str, candidate: str) -> str:
    """When a stale client sends a rewrite (delete_count > 0), strip the already-typed overlap."""
    if not candidate:
        return ""
    if not recent_text:
        return candidate
    if candidate.startswith(recent_text):
        return candidate[len(recent_text) :]
    # Check longest suffix of recent_text appearing in candidate (len >= 2)
    max_check = min(len(recent_text), len(candidate))
    for length in range(max_check, 1, -1):
        tail = recent_text[-length:]
        pos = candidate.rfind(tail)
        if pos >= 0:
            return candidate[pos + length :]
    # Fallback: if candidate is shorter or identical-length rewrite of an already-pushed segment, skip
    if len(candidate) <= len(recent_text):
        return ""
    return candidate


class AppState:
    def __init__(self, port: int) -> None:
        self.port = port
        self.typer = CursorTyper()
        self.broker = EventBroker()
        self._lock = threading.Lock()
        self.history: collections.deque[dict[str, Any]] = collections.deque(maxlen=120)
        self._recent_buffer = ""
        self._recent_ts = 0.0
        self.ptt_active = False
        self.settings: dict[str, Any] = {
            # Default True: Ctrl+Shift+V pastes natively into xfce4-terminal/other terminals
            # AND pastes plain text into Chrome, Electron, Antigravity, Firefox, GTK/Qt apps.
            "terminal_mode": True,
            "append_enter": False,
            "append_space": False,
            "restore_clipboard": False,
            "clipboard_only": False,
            "allow_delete": False,
            "smart_correction": True,
        }

    def record_synced_text(self, text: str) -> None:
        now = time.monotonic()
        with self._lock:
            if now - self._recent_ts > 8.0:
                self._recent_buffer = ""
            self._recent_buffer = (self._recent_buffer + text)[-200:]
            self._recent_ts = now

    def get_recent_text(self) -> str:
        now = time.monotonic()
        with self._lock:
            if now - self._recent_ts > 8.0:
                self._recent_buffer = ""
            return self._recent_buffer

    def get_history(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.history)

    def add_history(self, item: dict[str, Any]) -> None:
        with self._lock:
            self.history.appendleft(item)

    def clear_history(self) -> None:
        with self._lock:
            self.history.clear()

    def get_ptt_active(self) -> bool:
        with self._lock:
            return self.ptt_active

    def set_ptt_active(self, active: bool) -> bool:
        with self._lock:
            self.ptt_active = bool(active)
            return self.ptt_active

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            return dict(self.settings)

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            for k in (
                "terminal_mode",
                "append_enter",
                "append_space",
                "restore_clipboard",
                "clipboard_only",
                "allow_delete",
                "smart_correction",
            ):
                if k in patch:
                    self.settings[k] = bool(patch[k])
            return dict(self.settings)


def _content_type(path: Path) -> str:
    if path.suffix == ".js":
        return "application/javascript; charset=utf-8"
    if path.suffix == ".css":
        return "text/css; charset=utf-8"
    if path.suffix == ".svg":
        return "image/svg+xml"
    ctype, _ = mimetypes.guess_type(str(path))
    return ctype or "application/octet-stream"


def make_handler(state: AppState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_bytes(
            self,
            data: bytes,
            content_type: str,
            status: int = 200,
            cache: str = "no-store",
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, payload: Any, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(raw, "application/json; charset=utf-8", status=status)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > MAX_BODY_BYTES:
                raise ValueError("请求体过大")
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def _serve_template(self, name: str) -> None:
            p = TEMPLATES_DIR / name
            if not p.is_file():
                self._send_json({"error": "Template not found"}, 404)
                return
            html = p.read_text(encoding="utf-8")
            # Auto cache-bust local static assets so phones always get the latest JS/CSS
            for asset in ("styles.css", "mobile.js", "desktop.js"):
                ap = STATIC_DIR / asset
                if ap.is_file():
                    ver = int(ap.stat().st_mtime)
                    html = html.replace(f"/static/{asset}", f"/static/{asset}?v={ver}")
            self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8")

        def _serve_static(self, rel: str) -> None:
            target = (STATIC_DIR / rel).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                self._send_json({"error": "Not found"}, 404)
                return
            self._send_bytes(
                target.read_bytes(),
                _content_type(target),
                cache="no-store, no-cache, must-revalidate, max-age=0",
            )

        def _handle_sse(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            q = state.broker.subscribe()
            try:
                hello = json.dumps({"clients": state.broker.client_count()})
                self.wfile.write(f"event: connected\ndata: {hello}\n\n".encode("utf-8"))
                ptt = json.dumps({"active": state.get_ptt_active()})
                self.wfile.write(f"event: ptt_state\ndata: {ptt}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        frame = q.get(timeout=18)
                    except queue.Empty:
                        frame = state.broker.heartbeat()
                    self.wfile.write(frame.encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                state.broker.unsubscribe(q)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/":
                ua = self.headers.get("User-Agent", "")
                view = (qs.get("view") or [""])[0]
                if view == "mobile" or (view != "desktop" and MOBILE_UA_RE.search(ua)):
                    self._serve_template("mobile.html")
                else:
                    self._serve_template("desktop.html")
                return

            if path in ("/mobile", "/m", "/input"):
                self._serve_template("mobile.html")
                return

            if path in ("/desktop", "/pc"):
                self._serve_template("desktop.html")
                return

            if path.startswith("/static/"):
                self._serve_static(path[len("/static/") :])
                return

            if path == "/api/events":
                self._handle_sse()
                return

            if path == "/api/info":
                interfaces = detect_lan_interfaces()
                default_ip = interfaces[0].ip if interfaces else "127.0.0.1"
                self._send_json(
                    {
                        "interfaces": [
                            {
                                "name": i.name,
                                "ip": i.ip,
                                "label": i.label,
                                "mobile_url": f"http://{i.ip}:{state.port}/mobile",
                            }
                            for i in interfaces
                        ],
                        "default_ip": default_ip,
                        "port": state.port,
                        "typer": state.typer.status(),
                        "settings": state.get_settings(),
                        "allowed_keys": list(ALLOWED_KEYS),
                        "clients": state.broker.client_count(),
                        "ptt_active": state.get_ptt_active(),
                    }
                )
                return

            if path == "/api/qr":
                url = (qs.get("url") or [""])[0].strip()
                if not url:
                    interfaces = detect_lan_interfaces()
                    ip = interfaces[0].ip if interfaces else "127.0.0.1"
                    url = f"http://{ip}:{state.port}/mobile"
                try:
                    svg = render_qr_svg(url, border=3)
                    self._send_bytes(svg.encode("utf-8"), "image/svg+xml; charset=utf-8")
                except Exception as exc:
                    self._send_json({"error": str(exc)}, 400)
                return

            if path == "/api/history":
                self._send_json({"history": state.get_history()})
                return

            self._send_json({"error": "Not found"}, 404)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                if path == "/api/send":
                    body = self._read_json()
                    text = str(body.get("text") or "")
                    if not text.strip():
                        self._send_json({"ok": False, "error": "没有要发送的文字"}, 400)
                        return

                    cfg = state.get_settings()
                    # Authoritative server setting: never let stale cached phone tabs
                    # downgrade terminal_mode (Ctrl+Shift+V) back to Ctrl+V (^V).
                    terminal_mode = bool(cfg["terminal_mode"])
                    append_enter = bool(body.get("append_enter", cfg["append_enter"]))
                    append_space = bool(body.get("append_space", cfg["append_space"]))
                    restore_clip = bool(body.get("restore_clipboard", cfg["restore_clipboard"]))
                    clipboard_only = bool(body.get("clipboard_only", cfg["clipboard_only"]))
                    delay_sec = float(body.get("delay_sec") or 0)
                    source = str(body.get("source") or "mobile")

                    if delay_sec > 0:
                        delay_sec = min(delay_sec, 10.0)
                        time.sleep(delay_sec)

                    res = state.typer.type_text(
                        text,
                        terminal_mode=terminal_mode,
                        append_enter=append_enter,
                        append_space=append_space,
                        restore_clipboard=restore_clip,
                        clipboard_only=clipboard_only,
                    )

                    entry = {
                        "id": uuid.uuid4().hex[:10],
                        "text": text,
                        "length": len(text),
                        "ok": bool(res.get("ok")),
                        "method": res.get("method", ""),
                        "error": res.get("error", ""),
                        "source": source,
                        "time": datetime.now().strftime("%H:%M:%S"),
                    }
                    state.add_history(entry)
                    state.broker.publish("text_sent", {"entry": entry})
                    self._send_json({**res, "entry": entry}, status=200 if res.get("ok") else 500)
                    return

                if path == "/api/sync":
                    body = self._read_json()
                    raw_delete = max(0, int(body.get("delete_count") or 0))
                    raw_insert = str(body.get("insert_text") or "")
                    utterance_id = str(body.get("utterance_id") or "").strip()
                    has_full_text = "full_text" in body and body.get("full_text") is not None
                    full_text = str(body.get("full_text") or "") if has_full_text else ""
                    cfg = state.get_settings()
                    allow_delete = bool(cfg.get("allow_delete", False))
                    smart_correction = bool(cfg.get("smart_correction", True))
                    # Authoritative server setting: stale cached phone tabs must not downgrade
                    # Ctrl+Shift+V back to bare Ctrl+V (which prints literal ^V in terminals).
                    terminal_mode = bool(cfg["terminal_mode"])
                    restore_clip = bool(body.get("restore_clipboard", cfg["restore_clipboard"]))
                    clipboard_only = bool(body.get("clipboard_only", cfg["clipboard_only"]))

                    if smart_correction and not allow_delete and utterance_id and has_full_text:
                        if not full_text:
                            self._send_json(
                                {"ok": True, "method": "safe-skip", "deleted": 0, "inserted": 0}
                            )
                            return
                        fallback_insert = (
                            safe_append_against_recent(state.get_recent_text(), raw_insert)
                            if raw_delete > 0
                            else raw_insert
                        )
                        res = state.typer.sync_utterance(
                            utterance_id=utterance_id,
                            full_text=full_text,
                            fallback_insert=fallback_insert,
                            terminal_mode=terminal_mode,
                            restore_clipboard=restore_clip,
                            clipboard_only=clipboard_only,
                        )
                        if res.get("method") in ("noop", "safe-skip"):
                            self._send_json(res, status=200)
                            return
                        if res.get("ok"):
                            state.record_synced_text(full_text)
                        preview = (
                            f"[纠正] {full_text}"
                            if res.get("corrected") or res.get("revised")
                            else (raw_insert if (raw_insert and not res.get("queued")) else full_text)
                        )
                        entry = {
                            "id": uuid.uuid4().hex[:10],
                            "text": preview,
                            "length": len(full_text),
                            "deleted": int(res.get("deleted", 0)),
                            "ok": bool(res.get("ok")),
                            "method": f"live/{res.get('method', '')}",
                            "error": res.get("error", ""),
                            "source": "mobile-live",
                            "time": datetime.now().strftime("%H:%M:%S"),
                        }
                        state.add_history(entry)
                        state.broker.publish("text_sent", {"entry": entry})
                        self._send_json({**res, "entry": entry}, status=200 if res.get("ok") else 500)
                        return

                    if allow_delete:
                        delete_count = min(raw_delete, 6)
                        insert_text = raw_insert
                    else:
                        # Hard server-side safety: even if a phone tab has stale cached JS,
                        # never send Backspaces or re-paste already-sent overlapping phrases!
                        delete_count = 0
                        if raw_delete > 0:
                            insert_text = safe_append_against_recent(
                                state.get_recent_text(), raw_insert
                            )
                        else:
                            insert_text = raw_insert

                    if delete_count == 0 and not insert_text:
                        self._send_json(
                            {"ok": True, "method": "safe-skip", "deleted": 0, "inserted": 0}
                        )
                        return

                    res = state.typer.apply_delta_safe(
                        delete_count=delete_count,
                        insert_text=insert_text,
                        terminal_mode=terminal_mode,
                        restore_clipboard=restore_clip,
                        clipboard_only=clipboard_only,
                    )

                    if res.get("ok") and insert_text:
                        state.record_synced_text(insert_text)

                    if delete_count > 0 or insert_text:
                        preview = insert_text if insert_text else f"[退格 {delete_count} 字]"
                        entry = {
                            "id": uuid.uuid4().hex[:10],
                            "text": preview,
                            "length": len(insert_text),
                            "deleted": int(res.get("deleted", 0)),
                            "ok": bool(res.get("ok")),
                            "method": f"live/{res.get('method', '')}",
                            "error": res.get("error", ""),
                            "source": "mobile-live",
                            "time": datetime.now().strftime("%H:%M:%S"),
                        }
                        state.add_history(entry)
                        state.broker.publish("text_sent", {"entry": entry})
                        self._send_json({**res, "entry": entry}, status=200 if res.get("ok") else 500)
                        return

                    self._send_json(res, status=200 if res.get("ok") else 500)
                    return

                if path == "/api/key":
                    body = self._read_json()
                    key = str(body.get("key") or "")
                    res = state.typer.press_key(key)
                    if res.get("ok"):
                        state.broker.publish(
                            "key_pressed",
                            {"key": key, "time": datetime.now().strftime("%H:%M:%S")},
                        )
                    self._send_json(res, status=200 if res.get("ok") else 400)
                    return

                if path == "/api/settings":
                    body = self._read_json()
                    updated = state.update_settings(body)
                    state.broker.publish("settings_updated", {"settings": updated})
                    self._send_json({"ok": True, "settings": updated})
                    return

                if path == "/api/ptt":
                    client_ip = self.client_address[0] if self.client_address else ""
                    if client_ip not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                        self._send_json({"ok": False, "error": "仅允许本机控制器更新按住说话状态"}, 403)
                        return
                    body = self._read_json()
                    active = state.set_ptt_active(bool(body.get("active", False)))
                    state.broker.publish("ptt_state", {"active": active})
                    self._send_json({"ok": True, "active": active})
                    return

                if path == "/api/history/clear":
                    state.clear_history()
                    state.broker.publish("history_cleared", {})
                    self._send_json({"ok": True})
                    return

                self._send_json({"error": "Not found"}, 404)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)

    return Handler


def run_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    state = AppState(port=port)
    handler = make_handler(state)
    server = ThreadingHTTPServer((host, port), handler)
    interfaces = detect_lan_interfaces()
    st = state.typer.status()

    print("=" * 60)
    print("  隔空输字 · 手机输入法 → 电脑光标桥接已启动")
    print("=" * 60)
    print(f"  电脑监控与二维码 : http://127.0.0.1:{port}/")
    for iface in interfaces:
        print(f"  手机打开 [{iface.label}]: http://{iface.ip}:{port}/mobile")
    print(f"  光标输入后端     : {st['backend']} (ready={st['ready']})")
    print("=" * 60, flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭...")
    finally:
        server.server_close()
        state.typer.close()
