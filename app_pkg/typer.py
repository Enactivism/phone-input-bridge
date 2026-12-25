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
        self._restore_timer: threading.Timer | None = None
        self._restore_gen = 0
        self._alt_watcher = _AltKeyWatcher()
        self._pending_lock = threading.Lock()
        self._pending_text: list[str] = []
        self._pending_opts: dict[str, Any] = {}
        self._flush_thread: threading.Thread | None = None
        self._closing = False

        self._detect_clipboard()
        self._init_uinput()

    def _detect_clipboard(self) -> None:
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
            self._clipboard_cmd = "wl-copy"
            self._paste_cmd = ["wl-paste", "-n"] if shutil.which("wl-paste") else None
        elif shutil.which("xclip"):
            self._clipboard_cmd = "xclip"
            self._paste_cmd = ["xclip", "-selection", "clipboard", "-o"]
        elif shutil.which("wl-copy"):
            self._clipboard_cmd = "wl-copy"
            self._paste_cmd = ["wl-paste", "-n"] if shutil.which("wl-paste") else None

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
        if not self._paste_cmd:
            return None
        try:
            proc = subprocess.run(
                self._paste_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=1.0,
                check=False,
            )
            if proc.returncode == 0:
                return proc.stdout
        except Exception:
            pass
        return None

    def _write_clipboard(self, data: bytes) -> bool:
        if self._clipboard_cmd == "wl-copy":
            try:
                # Important: wl-copy forks a daemon holding the selection; do NOT capture stdout/stderr
                # or subprocess.run may block forever waiting for the pipe to close!
                proc = subprocess.Popen(
                    ["wl-copy", "--type", "text/plain;charset=utf-8"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
                assert proc.stdin is not None
                proc.stdin.write(data)
                proc.stdin.close()
                proc.wait(timeout=1.5)
                return proc.returncode == 0
            except Exception:
                return False
        if self._clipboard_cmd == "xclip":
            try:
                proc = subprocess.Popen(
                    ["xclip", "-selection", "clipboard", "-in"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
                assert proc.stdin is not None
                proc.stdin.write(data)
                proc.stdin.close()
                proc.wait(timeout=1.5)
                return proc.returncode == 0
            except Exception:
                return False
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
        del_n = max(0, min(int(delete_count or 0), MAX_AUTO_BACKSPACES))
        text = insert_text or ""
        if len(text) > MAX_TEXT_LEN:
            text = text[:MAX_TEXT_LEN]
        if del_n == 0 and not text:
            return {"ok": True, "method": "noop", "deleted": 0, "inserted": 0}

        with self._lock:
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
                            time.sleep(0.008)
                            ui.write(e.EV_KEY, e.KEY_BACKSPACE, 0)
                            ui.syn()
                            time.sleep(0.008)
                        method = "uinput"
                    else:
                        from Xlib import XK, X, display
                        from Xlib.ext import xtest

                        d = display.Display()
                        code = d.keysym_to_keycode(XK.string_to_keysym("BackSpace"))
                        for _ in range(del_n):
                            xtest.fake_input(d, X.KeyPress, code)
                            d.sync()
                            time.sleep(0.008)
                            xtest.fake_input(d, X.KeyRelease, code)
                            d.sync()
                            time.sleep(0.008)
                        d.close()
                        method = "xtest"
                    if text:
                        time.sleep(0.025)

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
        Apply delta safely: if physical Alt is currently held (e.g. during Alt+W push-to-talk),
        queue the text and flush it atomically the moment Alt is released so Ctrl+V never turns
        into Ctrl+Alt+V and drops chunks.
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
            with self._pending_lock:
                if self._pending_text:
                    self._pending_text.append(insert_text)
                    combined = "".join(self._pending_text)
                    self._pending_text.clear()
                else:
                    combined = insert_text
            return self.apply_delta(
                delete_count=0,
                insert_text=combined,
                terminal_mode=terminal_mode,
                restore_clipboard=restore_clipboard,
                clipboard_only=False,
            )

        # Alt is held: buffer text and flush cleanly once Alt is released
        with self._pending_lock:
            self._pending_text.append(insert_text)
            self._pending_opts = {
                "terminal_mode": terminal_mode,
                "restore_clipboard": restore_clipboard,
            }
            if self._flush_thread is None or not self._flush_thread.is_alive():
                self._flush_thread = threading.Thread(
                    target=self._wait_alt_and_flush, daemon=True, name="alt-flush"
                )
                self._flush_thread.start()
        return {
            "ok": True,
            "method": "queued-alt",
            "deleted": 0,
            "inserted": len(insert_text),
            "queued": True,
        }

    def _wait_alt_and_flush(self) -> None:
        while not self._closing:
            if not self._alt_watcher.is_alt_down():
                # Brief settle so compositor clears Alt modifier before Ctrl+V
                time.sleep(0.05)
                if not self._alt_watcher.is_alt_down():
                    break
            time.sleep(ALT_POLL_INTERVAL_SEC)

        # Also wait briefly (up to 0.8s) if Shift is still lifting after Alt+Shift release
        shift_deadline = time.monotonic() + 0.8
        while not self._closing and self._alt_watcher.is_shift_down() and time.monotonic() < shift_deadline:
            time.sleep(ALT_POLL_INTERVAL_SEC)

        with self._pending_lock:
            if not self._pending_text:
                return
            combined = "".join(self._pending_text)
            opts = dict(self._pending_opts)
            self._pending_text.clear()
        self.apply_delta(
            delete_count=0,
            insert_text=combined,
            terminal_mode=bool(opts.get("terminal_mode", False)),
            restore_clipboard=bool(opts.get("restore_clipboard", False)),
            clipboard_only=False,
        )

    def pending_chars(self) -> int:
        with self._pending_lock:
            return sum(len(s) for s in self._pending_text)

    def press_key(self, key_name: str) -> dict[str, Any]:
        key = (key_name or "").strip().lower()
        if key not in ALLOWED_KEYS:
            return {"ok": False, "error": f"不支持的按键：{key_name}"}
        with self._lock:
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
