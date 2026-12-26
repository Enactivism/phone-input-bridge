"""Linux desktop clipboard + virtual keyboard (evdev UInput / XTest fallback)."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from typing import Any

from .config import MAX_TEXT_LEN

ALLOWED_KEYS = ("enter", "space", "backspace", "tab", "undo")


MAX_AUTO_BACKSPACES = 40
PRE_PASTE_SETTLE_SEC = 0.08
KEY_HOLD_SEC = 0.03
POST_PASTE_COOLDOWN_SEC = 0.18
ALT_POLL_INTERVAL_SEC = 0.025
POST_ALT_RELEASE_SETTLE_SEC = 0.65
POST_ALT_RELEASE_EXTEND_SEC = 0.30
POST_ALT_RELEASE_MAX_SEC = 1.25
CORRECTION_WINDOW_SEC = 8.0
WL_COPY_TIMEOUT_SEC = 0.6
XCLIP_TIMEOUT_SEC = 1.5
WL_COPY_BACKOFF_SEC = 30.0


def compute_delta(prev_str: str, cur_str: str) -> tuple[int, str]:
    """Return (delete_codepoints, insert_text) transforming prev_str into cur_str."""
    if prev_str == cur_str:
        return 0, ""
    if cur_str.startswith(prev_str):
        return 0, cur_str[len(prev_str) :]
    prev = list(prev_str)
    cur = list(cur_str)
    lcp = 0
    min_len = min(len(prev), len(cur))
    while lcp < min_len and prev[lcp] == cur[lcp]:
        lcp += 1
    return len(prev) - lcp, "".join(cur[lcp:])


class _AltKeyWatcher:
    """Fast read-only check for physically held Alt keys via cached evdev keyboard fds."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._devs: list[Any] = []
        self._alt_codes: set[int] = set()
        self._last_scan = 0.0
        self._available = False
        self._init()

    def _init(self) -> None:
        try:
            from evdev import ecodes

            self._alt_codes = {ecodes.KEY_LEFTALT, ecodes.KEY_RIGHTALT}
            self._shift_codes = {ecodes.KEY_LEFTSHIFT, ecodes.KEY_RIGHTSHIFT}
            self._rescan_locked()
            self._available = True
        except Exception:
            self._available = False

    def _close_all_locked(self) -> None:
        for dev in self._devs:
            try:
                dev.close()
            except Exception:
                pass
        self._devs.clear()

    def _rescan_locked(self) -> None:
        import evdev
        from evdev import ecodes

        self._close_all_locked()
        for path in evdev.list_devices():
            try:
                dev = evdev.InputDevice(path)
                if dev.name == "phone-input-bridge-kbd":
                    dev.close()
                    continue
                caps = dev.capabilities().get(ecodes.EV_KEY, [])
                if ecodes.KEY_LEFTALT in caps or ecodes.KEY_RIGHTALT in caps:
                    self._devs.append(dev)
                else:
                    dev.close()
            except Exception:
                continue
        self._last_scan = time.monotonic()

    def is_alt_down(self) -> bool:
        if not self._available:
            return False
        with self._lock:
            now = time.monotonic()
            if not self._devs or (now - self._last_scan > 15.0):
                self._rescan_locked()
            dead = False
            for dev in self._devs:
                try:
                    if set(dev.active_keys()) & self._alt_codes:
                        return True
                except OSError:
                    dead = True
            if dead:
                self._rescan_locked()
            return False

    def is_shift_down(self) -> bool:
        if not self._available:
            return False
        with self._lock:
            for dev in self._devs:
                try:
                    if set(dev.active_keys()) & self._shift_codes:
                        return True
                except OSError:
                    continue
            return False

    def close(self) -> None:
        with self._lock:
            self._close_all_locked()


class CursorTyper:
    """Writes UTF-8 text to clipboard and pastes at the active PC cursor."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._uinput: Any = None
        self._uinput_error: str | None = None
        self._ecodes: Any = None
        self._clipboard_cmd: str | None = None
        self._paste_cmd: list[str] | None = None
        self._clip_writers: list[tuple[str, list[str], float]] = []
        self._clip_readers: list[tuple[str, list[str]]] = []
        self._wl_copy_backoff_until = 0.0
        self._restore_timer: threading.Timer | None = None
        self._restore_gen = 0
        self._alt_watcher = _AltKeyWatcher()
        self._pending_lock = threading.Lock()
        self._pending_items: list[list[str | None]] = []
        self._pending_opts: dict[str, Any] = {}
        self._last_pending_update = 0.0
        self._active_uid: str | None = None
        self._active_text = ""
        self._active_ts = 0.0
        self._flush_thread: threading.Thread | None = None
        self._closing = False

        self._detect_clipboard()
        self._init_uinput()

    def _detect_clipboard(self) -> None:
        writers: list[tuple[str, list[str], float]] = []
        readers: list[tuple[str, list[str]]] = []
        has_wl_copy = bool(shutil.which("wl-copy"))
        has_wl_paste = bool(shutil.which("wl-paste"))
        has_xclip = bool(shutil.which("xclip"))
        has_wayland = bool(os.environ.get("WAYLAND_DISPLAY"))
        has_display = bool(os.environ.get("DISPLAY"))

        if has_wayland and has_wl_copy:
            writers.append(("wl-copy", ["wl-copy", "--type", "text/plain;charset=utf-8"], WL_COPY_TIMEOUT_SEC))
            if has_wl_paste:
                readers.append(("wl-paste", ["wl-paste", "-n"]))
        if has_xclip and (has_display or not writers):
            writers.append(("xclip", ["xclip", "-selection", "clipboard", "-in"], XCLIP_TIMEOUT_SEC))
            readers.append(("xclip", ["xclip", "-selection", "clipboard", "-o"]))
        if has_wl_copy and not any(name == "wl-copy" for name, _, _ in writers):
            writers.append(("wl-copy", ["wl-copy", "--type", "text/plain;charset=utf-8"], WL_COPY_TIMEOUT_SEC))
            if has_wl_paste:
                readers.append(("wl-paste", ["wl-paste", "-n"]))

        self._clip_writers = writers
        self._clip_readers = readers
        self._clipboard_cmd = writers[0][0] if writers else None
        self._paste_cmd = readers[0][1] if readers else None

    def _init_uinput(self) -> None:
        try:
            from evdev import UInput, ecodes

            keys = [
                ecodes.KEY_LEFTCTRL,
                ecodes.KEY_LEFTSHIFT,
                ecodes.KEY_RIGHTSHIFT,
                ecodes.KEY_V,
                ecodes.KEY_Z,
                ecodes.KEY_ENTER,
                ecodes.KEY_SPACE,
                ecodes.KEY_BACKSPACE,
                ecodes.KEY_TAB,
            ]
            self._uinput = UInput({ecodes.EV_KEY: keys}, name="phone-input-bridge-kbd")
            self._ecodes = ecodes
            time.sleep(0.15)  # Give libinput/compositor a moment to register device
        except Exception as exc:
            self._uinput = None
            self._uinput_error = f"{type(exc).__name__}: {exc}"

    def status(self) -> dict[str, Any]:
        backend = "none"
        ready = False
        if self._uinput is not None and self._clipboard_cmd is not None:
            backend = f"uinput+{self._clipboard_cmd}"
            ready = True
        elif self._clipboard_cmd is not None and os.environ.get("DISPLAY"):
            backend = f"xtest+{self._clipboard_cmd}"
            ready = True
        elif self._clipboard_cmd is not None:
            backend = f"clipboard-only ({self._clipboard_cmd})"
            ready = False
        return {
            "ready": ready,
            "backend": backend,
            "clipboard": self._clipboard_cmd,
            "uinput": self._uinput is not None,
            "uinput_error": self._uinput_error,
            "wayland": bool(os.environ.get("WAYLAND_DISPLAY")),
            "display": os.environ.get("DISPLAY", ""),
            "desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""),
        }

    def _read_clipboard(self) -> bytes | None:
        now = time.monotonic()
        for name, cmd in self._clip_readers:
            if name == "wl-paste" and now < self._wl_copy_backoff_until and len(self._clip_readers) > 1:
                continue
            try:
                proc = subprocess.run(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=WL_COPY_TIMEOUT_SEC if name == "wl-paste" else 1.0,
                    check=False,
                )
                if proc.returncode == 0:
                    return proc.stdout
            except Exception:
                continue
        return None

    @staticmethod
    def _run_clip_writer(cmd: list[str], data: bytes, timeout: float) -> bool:
        proc: subprocess.Popen[bytes] | None = None
        try:
            # Important: wl-copy/xclip fork a daemon holding the selection; do NOT capture stdout/stderr
            # or wait() may block forever waiting for inherited pipes to close.
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            assert proc.stdin is not None
            proc.stdin.write(data)
            proc.stdin.close()
            proc.wait(timeout=timeout)
            return proc.returncode == 0
        except Exception:
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=0.5)
                except Exception:
                    pass
            return False

    def _write_clipboard(self, data: bytes) -> bool:
        if not self._clip_writers:
            return False
        now = time.monotonic()
        # Try preferred backend first; skip wl-copy briefly if it recently stalled on Mutter focus.
        ordered = [
            entry
            for entry in self._clip_writers
            if not (entry[0] == "wl-copy" and now < self._wl_copy_backoff_until and len(self._clip_writers) > 1)
        ]
        if not ordered:
            ordered = list(self._clip_writers)

        wl_failed = False
        for name, cmd, timeout in ordered:
            if self._run_clip_writer(cmd, data, timeout):
                if name == "wl-copy":
                    self._wl_copy_backoff_until = 0.0
                elif wl_failed:
                    # GNOME Mutter can temporarily withhold wl_keyboard.enter from wl-copy's
                    # invisible surface; back off briefly so consecutive chunks stay fast via xclip.
                    self._wl_copy_backoff_until = time.monotonic() + WL_COPY_BACKOFF_SEC
                return True
            if name == "wl-copy":
                wl_failed = True
        return False

    def _tap_combo_uinput(self, keycodes: list[int]) -> None:
        e = self._ecodes
        ui = self._uinput
        assert ui is not None and e is not None
        for code in keycodes:
            ui.write(e.EV_KEY, code, 1)
            ui.syn()
            time.sleep(KEY_HOLD_SEC)
        for code in reversed(keycodes):
            ui.write(e.EV_KEY, code, 0)
            ui.syn()
            time.sleep(KEY_HOLD_SEC)

    def _tap_combo_xtest(self, keysym_names: list[str]) -> None:
        from Xlib import XK, X, display
        from Xlib.ext import xtest

        d = display.Display()
        codes = [d.keysym_to_keycode(XK.string_to_keysym(name)) for name in keysym_names]
        for code in codes:
            xtest.fake_input(d, X.KeyPress, code)
            d.sync()
            time.sleep(KEY_HOLD_SEC)
        for code in reversed(codes):
            xtest.fake_input(d, X.KeyRelease, code)
            d.sync()
            time.sleep(KEY_HOLD_SEC)
        d.close()

    def _send_paste_keystroke(self, terminal_mode: bool) -> str:
        if self._uinput is not None:
            e = self._ecodes
            # Use KEY_RIGHTSHIFT for Ctrl+Shift+V so fcitx5's default Shift_L trigger
            # cannot swallow the Shift modifier and turn the chord into bare Ctrl+V (^V).
            combo = (
                [e.KEY_LEFTCTRL, e.KEY_RIGHTSHIFT, e.KEY_V]
                if terminal_mode
                else [e.KEY_LEFTCTRL, e.KEY_V]
            )
            self._tap_combo_uinput(combo)
            return "uinput(C+S+V)" if terminal_mode else "uinput(C+V)"
        names = ["Control_L", "Shift_R", "v"] if terminal_mode else ["Control_L", "v"]
        self._tap_combo_xtest(names)
        return "xtest(C+S+V)" if terminal_mode else "xtest(C+V)"

    def type_text(
        self,
        text: str,
        *,
        terminal_mode: bool = False,
        append_enter: bool = False,
        append_space: bool = False,
        restore_clipboard: bool = False,
        clipboard_only: bool = False,
    ) -> dict[str, Any]:
        if not text:
            return {"ok": False, "error": "内容为空"}
        if len(text) > MAX_TEXT_LEN:
            text = text[:MAX_TEXT_LEN]

        payload = text + (" " if append_space and not text.endswith((" ", "\n")) else "")

        with self._lock:
            self._reset_active_utterance_locked()
            self._restore_gen += 1
            my_gen = self._restore_gen
            if self._restore_timer is not None:
                self._restore_timer.cancel()
                self._restore_timer = None

            saved_clip = self._read_clipboard() if restore_clipboard else None
            if not self._write_clipboard(payload.encode("utf-8")):
                return {"ok": False, "error": "写入电脑剪贴板失败（请确认 wl-copy 或 xclip 可用）"}

            method = "clipboard"
            if not clipboard_only:
                # Let Wayland/X11 selection propagation settle before Ctrl+V
                time.sleep(PRE_PASTE_SETTLE_SEC)
                try:
                    method = self._send_paste_keystroke(terminal_mode=terminal_mode)
                    if append_enter:
                        time.sleep(0.04)
                        if self._uinput is not None:
                            self._tap_combo_uinput([self._ecodes.KEY_ENTER])
                        else:
                            self._tap_combo_xtest(["Return"])
                    time.sleep(POST_PASTE_COOLDOWN_SEC)
                except Exception as exc:
                    return {
                        "ok": False,
                        "copied": True,
                        "error": f"已复制到剪贴板，但模拟粘贴按键失败：{exc}",
                    }

            if restore_clipboard and saved_clip is not None and not clipboard_only:
                def _restore() -> None:
                    with self._lock:
                        if self._restore_gen == my_gen:
                            self._write_clipboard(saved_clip)

                self._restore_timer = threading.Timer(0.85, _restore)
                self._restore_timer.daemon = True
                self._restore_timer.start()

        return {"ok": True, "method": method, "length": len(payload)}

    def _reset_active_utterance_locked(self) -> None:
        with self._pending_lock:
            self._active_uid = None
            self._active_text = ""
            self._active_ts = 0.0

    def reset_active_utterance(self) -> None:
        """Clear post-flush correction anchor (e.g. after manual send or remote key press)."""
        with self._lock:
            self._reset_active_utterance_locked()

    def _apply_delta_locked(
        self,
        *,
        delete_count: int = 0,
        insert_text: str = "",
        terminal_mode: bool = False,
        restore_clipboard: bool = False,
        clipboard_only: bool = False,
    ) -> dict[str, Any]:
        """Caller MUST hold self._lock."""
        del_n = max(0, min(int(delete_count or 0), MAX_AUTO_BACKSPACES))
        text = insert_text or ""
        if len(text) > MAX_TEXT_LEN:
            text = text[:MAX_TEXT_LEN]
        if del_n == 0 and not text:
            return {"ok": True, "method": "noop", "deleted": 0, "inserted": 0}

        self._restore_gen += 1
        my_gen = self._restore_gen
        if self._restore_timer is not None:
            self._restore_timer.cancel()
            self._restore_timer = None

        saved_clip = self._read_clipboard() if (restore_clipboard and text) else None
        method = "clipboard"

        if clipboard_only:
            if text and not self._write_clipboard(text.encode("utf-8")):
                return {"ok": False, "error": "写入电脑剪贴板失败"}
            return {"ok": True, "method": "clipboard", "deleted": 0, "inserted": len(text)}

        try:
            if del_n > 0:
                if self._uinput is not None:
                    e = self._ecodes
                    ui = self._uinput
                    for _ in range(del_n):
                        ui.write(e.EV_KEY, e.KEY_BACKSPACE, 1)
                        ui.syn()
                        time.sleep(0.010)
                        ui.write(e.EV_KEY, e.KEY_BACKSPACE, 0)
                        ui.syn()
                        time.sleep(0.010)
                    method = "uinput"
                else:
                    from Xlib import XK, X, display
                    from Xlib.ext import xtest

                    d = display.Display()
                    code = d.keysym_to_keycode(XK.string_to_keysym("BackSpace"))
                    for _ in range(del_n):
                        xtest.fake_input(d, X.KeyPress, code)
                        d.sync()
                        time.sleep(0.010)
                        xtest.fake_input(d, X.KeyRelease, code)
                        d.sync()
                        time.sleep(0.010)
                    d.close()
                    method = "xtest"
                if text:
                    time.sleep(0.030)

            if text:
                if not self._write_clipboard(text.encode("utf-8")):
                    return {"ok": False, "error": "写入电脑剪贴板失败"}
                time.sleep(PRE_PASTE_SETTLE_SEC)
                method = self._send_paste_keystroke(terminal_mode=terminal_mode)
                # Hold lock briefly so Wayland/XWayland target finishes reading clipboard
                # before the next wl-copy overwrites the selection owner.
                time.sleep(POST_PASTE_COOLDOWN_SEC)
        except Exception as exc:
            return {"ok": False, "error": f"实时同步失败：{exc}"}

        if restore_clipboard and saved_clip is not None and text:
            def _restore() -> None:
                with self._lock:
                    if self._restore_gen == my_gen:
                        self._write_clipboard(saved_clip)

            self._restore_timer = threading.Timer(0.85, _restore)
            self._restore_timer.daemon = True
            self._restore_timer.start()

        return {"ok": True, "method": method, "deleted": del_n, "inserted": len(text)}

    def apply_delta(
        self,
        *,
        delete_count: int = 0,
        insert_text: str = "",
        terminal_mode: bool = False,
        restore_clipboard: bool = False,
        clipboard_only: bool = False,
    ) -> dict[str, Any]:
        """Atomically delete `delete_count` code points and paste `insert_text` at PC cursor."""
        with self._lock:
            self._reset_active_utterance_locked()
            return self._apply_delta_locked(
                delete_count=delete_count,
                insert_text=insert_text,
                terminal_mode=terminal_mode,
                restore_clipboard=restore_clipboard,
                clipboard_only=clipboard_only,
            )

    def _ensure_flush_thread_locked(self) -> None:
        if self._flush_thread is None or not self._flush_thread.is_alive():
            self._flush_thread = threading.Thread(
                target=self._wait_alt_and_flush, daemon=True, name="alt-flush"
            )
            self._flush_thread.start()

    def _flush_pending_locked(self) -> dict[str, Any] | None:
        """Pop and paste all buffered items. Caller MUST hold self._lock."""
        with self._pending_lock:
            if not self._pending_items:
                return None
            items = list(self._pending_items)
            opts = dict(self._pending_opts)
            self._pending_items.clear()

        combined = "".join(t or "" for _, t in items)
        if not combined:
            return None
        res = self._apply_delta_locked(
            delete_count=0,
            insert_text=combined,
            terminal_mode=bool(opts.get("terminal_mode", False)),
            restore_clipboard=bool(opts.get("restore_clipboard", False)),
            clipboard_only=False,
        )
        if res.get("ok"):
            last_uid, last_text = items[-1]
            with self._pending_lock:
                self._active_uid = last_uid
                self._active_text = last_text or ""
                self._active_ts = time.monotonic()
        return res

    def sync_utterance(
        self,
        *,
        utterance_id: str,
        full_text: str,
        fallback_insert: str = "",
        terminal_mode: bool = False,
        restore_clipboard: bool = False,
        clipboard_only: bool = False,
    ) -> dict[str, Any]:
        """
        Sync an utterance safely with full IME correction support (e.g. Chinese -> English):
        1. While Alt is held or during the brief post-Alt settle window, replace the buffered
           utterance text in place so zero Backspaces are needed.
        2. After the utterance has already been pasted to PC, allow scoped Backspace+paste
           correction ONLY within this utterance's own flushed length (never touching
           pre-existing PC text or responding to empty clears).
        """
        text = (full_text or "")[:MAX_TEXT_LEN]
        if not text:
            return {"ok": True, "method": "safe-skip", "deleted": 0, "inserted": 0}

        if clipboard_only:
            with self._lock:
                return self._apply_delta_locked(
                    delete_count=0,
                    insert_text=text,
                    terminal_mode=terminal_mode,
                    restore_clipboard=restore_clipboard,
                    clipboard_only=True,
                )

        # Queue / replace in place while Alt is held OR while the post-Alt settle buffer is active.
        alt_down = self._alt_watcher.is_alt_down()
        with self._pending_lock:
            if alt_down or self._pending_items:
                revised = False
                if self._pending_items and self._pending_items[-1][0] == utterance_id:
                    revised = self._pending_items[-1][1] != text
                    self._pending_items[-1][1] = text
                else:
                    self._pending_items.append([utterance_id, text])
                self._pending_opts = {
                    "terminal_mode": terminal_mode,
                    "restore_clipboard": restore_clipboard,
                }
                self._last_pending_update = time.monotonic()
                self._ensure_flush_thread_locked()
                return {
                    "ok": True,
                    "method": "queued-alt-rev" if revised else "queued-alt",
                    "deleted": 0,
                    "inserted": len(text),
                    "queued": True,
                    "revised": revised,
                }

        with self._lock:
            # Flush any items queued concurrently while waiting for self._lock
            self._flush_pending_locked()

            with self._pending_lock:
                active_uid = self._active_uid
                active_text = self._active_text
                active_ts = self._active_ts

            now = time.monotonic()
            if active_uid == utterance_id:
                del_n, ins_text = compute_delta(active_text, text)
                if del_n == 0 and not ins_text:
                    return {"ok": True, "method": "noop", "deleted": 0, "inserted": 0}

                if del_n > 0:
                    within_window = (now - active_ts) <= CORRECTION_WINDOW_SEC
                    if within_window and del_n <= len(active_text) and del_n <= MAX_AUTO_BACKSPACES:
                        res = self._apply_delta_locked(
                            delete_count=del_n,
                            insert_text=ins_text,
                            terminal_mode=terminal_mode,
                            restore_clipboard=restore_clipboard,
                            clipboard_only=False,
                        )
                        if res.get("ok"):
                            with self._pending_lock:
                                self._active_uid = utterance_id
                                self._active_text = text
                                self._active_ts = time.monotonic()
                            res["corrected"] = True
                        return res

                    # Outside correction window or exceeds safety cap: safe append-only fallback
                    safe_ins = fallback_insert or ""
                    if not safe_ins:
                        return {"ok": True, "method": "safe-skip", "deleted": 0, "inserted": 0}
                    res = self._apply_delta_locked(
                        delete_count=0,
                        insert_text=safe_ins,
                        terminal_mode=terminal_mode,
                        restore_clipboard=restore_clipboard,
                        clipboard_only=False,
                    )
                    if res.get("ok"):
                        with self._pending_lock:
                            self._active_uid = utterance_id
                            self._active_text = text
                            self._active_ts = time.monotonic()
                    return res

                res = self._apply_delta_locked(
                    delete_count=0,
                    insert_text=ins_text,
                    terminal_mode=terminal_mode,
                    restore_clipboard=restore_clipboard,
                    clipboard_only=False,
                )
                if res.get("ok"):
                    with self._pending_lock:
                        self._active_uid = utterance_id
                        self._active_text = text
                        self._active_ts = time.monotonic()
                return res

            # Brand-new utterance: append directly and anchor correction scope strictly to it
            res = self._apply_delta_locked(
                delete_count=0,
                insert_text=text,
                terminal_mode=terminal_mode,
                restore_clipboard=restore_clipboard,
                clipboard_only=False,
            )
            if res.get("ok"):
                with self._pending_lock:
                    self._active_uid = utterance_id
                    self._active_text = text
                    self._active_ts = time.monotonic()
            return res

    def apply_delta_safe(
        self,
        *,
        delete_count: int = 0,
        insert_text: str = "",
        terminal_mode: bool = False,
        restore_clipboard: bool = False,
        clipboard_only: bool = False,
    ) -> dict[str, Any]:
        """
        Legacy delta path for clients that do not send utterance_id/full_text:
        if physical Alt is currently held, queue text until Alt+Shift release.
        """
        if clipboard_only or delete_count > 0 or not insert_text:
            return self.apply_delta(
                delete_count=delete_count,
                insert_text=insert_text,
                terminal_mode=terminal_mode,
                restore_clipboard=restore_clipboard,
                clipboard_only=clipboard_only,
            )

        if not self._alt_watcher.is_alt_down():
            with self._lock:
                self._flush_pending_locked()
                self._reset_active_utterance_locked()
                return self._apply_delta_locked(
                    delete_count=0,
                    insert_text=insert_text,
                    terminal_mode=terminal_mode,
                    restore_clipboard=restore_clipboard,
                    clipboard_only=False,
                )

        # Alt is held: buffer text and flush cleanly once Alt is released
        with self._pending_lock:
            if self._pending_items and self._pending_items[-1][0] is None:
                self._pending_items[-1][1] = (self._pending_items[-1][1] or "") + insert_text
            else:
                self._pending_items.append([None, insert_text])
            self._pending_opts = {
                "terminal_mode": terminal_mode,
                "restore_clipboard": restore_clipboard,
            }
            self._last_pending_update = time.monotonic()
            self._ensure_flush_thread_locked()
        return {
            "ok": True,
            "method": "queued-alt",
            "deleted": 0,
            "inserted": len(insert_text),
            "queued": True,
        }

    def _wait_alt_and_flush(self) -> None:
        while not self._closing:
            while not self._closing:
                if not self._alt_watcher.is_alt_down():
                    # Brief settle so compositor clears Alt modifier before Ctrl+V
                    time.sleep(0.05)
                    if not self._alt_watcher.is_alt_down():
                        break
                time.sleep(ALT_POLL_INTERVAL_SEC)

            # Also wait briefly (up to 0.8s) if Shift is still lifting after Alt+Shift release
            shift_deadline = time.monotonic() + 0.8
            while (
                not self._closing
                and self._alt_watcher.is_shift_down()
                and time.monotonic() < shift_deadline
            ):
                time.sleep(ALT_POLL_INTERVAL_SEC)

            # Wait briefly after release so Sogou's final pass (e.g. Chinese -> English
            # auto-correction) replaces the buffered utterance before anything hits the PC.
            release_ts = time.monotonic()
            settle_until = release_ts + POST_ALT_RELEASE_SETTLE_SEC
            max_deadline = release_ts + POST_ALT_RELEASE_MAX_SEC
            reheld = False
            while not self._closing:
                if self._alt_watcher.is_alt_down():
                    reheld = True
                    break
                with self._pending_lock:
                    if not self._pending_items:
                        return
                    last_upd = self._last_pending_update
                if last_upd > release_ts:
                    settle_until = min(max_deadline, max(settle_until, last_upd + POST_ALT_RELEASE_EXTEND_SEC))
                now = time.monotonic()
                if now >= settle_until:
                    break
                time.sleep(min(ALT_POLL_INTERVAL_SEC, settle_until - now))

            if reheld:
                continue
            break

        if self._closing:
            return
        with self._lock:
            self._flush_pending_locked()

    def pending_chars(self) -> int:
        with self._pending_lock:
            return sum(len(t or "") for _, t in self._pending_items)

    def press_key(self, key_name: str) -> dict[str, Any]:
        key = (key_name or "").strip().lower()
        if key not in ALLOWED_KEYS:
            return {"ok": False, "error": f"不支持的按键：{key_name}"}
        with self._lock:
            self._reset_active_utterance_locked()
            try:
                if self._uinput is not None:
                    e = self._ecodes
                    mapping = {
                        "enter": [e.KEY_ENTER],
                        "space": [e.KEY_SPACE],
                        "backspace": [e.KEY_BACKSPACE],
                        "tab": [e.KEY_TAB],
                        "undo": [e.KEY_LEFTCTRL, e.KEY_Z],
                    }
                    self._tap_combo_uinput(mapping[key])
                    return {"ok": True, "key": key, "method": "uinput"}
                x_mapping = {
                    "enter": ["Return"],
                    "space": ["space"],
                    "backspace": ["BackSpace"],
                    "tab": ["Tab"],
                    "undo": ["Control_L", "z"],
                }
                self._tap_combo_xtest(x_mapping[key])
                return {"ok": True, "key": key, "method": "xtest"}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

    def close(self) -> None:
        self._closing = True
        with self._lock:
            if self._restore_timer is not None:
                self._restore_timer.cancel()
                self._restore_timer = None
            if self._uinput is not None:
                try:
                    self._uinput.close()
                except Exception:
                    pass
                self._uinput = None
        self._alt_watcher.close()
