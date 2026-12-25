"""Global read-only evdev Push-to-Talk listener for Alt+Shift on Linux (Wayland & X11)."""

from __future__ import annotations

import os
import select
import threading
from typing import Callable

IGNORE_DEVICE_NAMES = ("phone-input-bridge-kbd",)


class ModifierComboState:
    """Pure state machine tracking two key groups (e.g. Alt + Shift) across keyboards."""

    def __init__(self, group_a: tuple[int, ...], group_b: tuple[int, ...]) -> None:
        self._group_a = set(group_a)
        self._group_b = set(group_b)
        self._tracked = self._group_a | self._group_b
        self._pressed_by_dev: dict[int, set[int]] = {}
        self.combo_active = False

    def handle_event(self, dev_id: int, code: int, value: int) -> bool | None:
        """
        Process a key event (value: 0=up, 1=down, 2=repeat).
        Returns True on combo activation, False on combo release, or None if unchanged.
        """
        if code not in self._tracked or value == 2:
            return None
        pressed = self._pressed_by_dev.setdefault(dev_id, set())
        if value == 1:
            pressed.add(code)
        elif value == 0:
            pressed.discard(code)
        return self._evaluate()

    def remove_device(self, dev_id: int) -> bool | None:
        if dev_id in self._pressed_by_dev:
            del self._pressed_by_dev[dev_id]
            return self._evaluate()
        return None

    def reset(self) -> bool | None:
        self._pressed_by_dev.clear()
        return self._evaluate()

    def _evaluate(self) -> bool | None:
        a_down = any(bool(s & self._group_a) for s in self._pressed_by_dev.values())
        b_down = any(bool(s & self._group_b) for s in self._pressed_by_dev.values())
        nxt = a_down and b_down
        if nxt != self.combo_active:
            self.combo_active = nxt
            return nxt
        return None


class GlobalHotkeyListener:
    """Monitors readable keyboards via evdev for Alt+Shift press/release (never grabs devices)."""

    def __init__(
        self,
        on_change: Callable[[bool], None],
        on_status: Callable[[bool, str], None] | None = None,
    ) -> None:
        self._on_change = on_change
        self._on_status = on_status
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._wake_r, self._wake_w = os.pipe()
        os.set_blocking(self._wake_r, False)
        os.set_blocking(self._wake_w, False)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _notify_status(self, ok: bool, msg: str) -> None:
        if self._on_status:
            try:
                self._on_status(ok, msg)
            except Exception:
                pass

    def _wake(self) -> None:
        try:
            os.write(self._wake_w, b"\x01")
        except OSError:
            pass

    def start(self) -> None:
        if self.running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="alt-shift-hotkey")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def close(self) -> None:
        self.stop()
        for fd in (self._wake_r, self._wake_w):
            try:
                os.close(fd)
            except OSError:
                pass

    def _open_keyboards(self):
        import evdev
        from evdev import ecodes

        devices = {}
        alt_or_shift = {
            ecodes.KEY_LEFTALT,
            ecodes.KEY_RIGHTALT,
            ecodes.KEY_LEFTSHIFT,
            ecodes.KEY_RIGHTSHIFT,
        }
        for path in evdev.list_devices():
            try:
                dev = evdev.InputDevice(path)
                if dev.name in IGNORE_DEVICE_NAMES:
                    dev.close()
                    continue
                caps = set(dev.capabilities().get(ecodes.EV_KEY, []))
                if caps & alt_or_shift:
                    devices[dev.fd] = dev
                else:
                    dev.close()
            except Exception:
                continue
        return devices

    def _loop(self) -> None:
        try:
            from evdev import ecodes
        except Exception as exc:
            self._notify_status(False, f"evdev 不可用：{exc}")
            return

        state = ModifierComboState(
            (ecodes.KEY_LEFTALT, ecodes.KEY_RIGHTALT),
            (ecodes.KEY_LEFTSHIFT, ecodes.KEY_RIGHTSHIFT),
        )
        devices = self._open_keyboards()
        if not devices:
            self._notify_status(False, "未找到可读键盘（需将用户加入 input 组）")
        else:
            self._notify_status(True, f"Alt+Shift 按住说话监听中（{len(devices)} 个键盘）")

        rescan_counter = 0
        try:
            while not self._stop_event.is_set():
                read_fds = [self._wake_r, *devices.keys()]
                try:
                    ready, _, _ = select.select(read_fds, [], [], 2.0)
                except (OSError, ValueError):
                    ready = []

                if self._stop_event.is_set():
                    break

                if self._wake_r in ready:
                    try:
                        os.read(self._wake_r, 64)
                    except OSError:
                        pass

                dead_fds: list[int] = []
                for fd in ready:
                    if fd == self._wake_r:
                        continue
                    dev = devices.get(fd)
                    if dev is None:
                        continue
                    try:
                        for ev in dev.read():
                            if ev.type == ecodes.EV_KEY:
                                transition = state.handle_event(fd, ev.code, ev.value)
                                if transition is not None:
                                    self._on_change(transition)
                    except OSError:
                        dead_fds.append(fd)

                if dead_fds:
                    for fd in dead_fds:
                        dev = devices.pop(fd, None)
                        if dev is not None:
                            try:
                                dev.close()
                            except Exception:
                                pass
                        transition = state.remove_device(fd)
                        if transition is not None:
                            self._on_change(transition)

                rescan_counter += 1
                if rescan_counter >= 5 or not devices:
                    rescan_counter = 0
                    known_paths = {d.path for d in devices.values()}
                    fresh = self._open_keyboards()
                    added = False
                    for fd, dev in fresh.items():
                        if dev.path in known_paths:
                            dev.close()
                        else:
                            devices[fd] = dev
                            added = True
                    if added or dead_fds:
                        if devices:
                            self._notify_status(True, f"Alt+Shift 按住说话监听中（{len(devices)} 个键盘）")
                        else:
                            self._notify_status(False, "未找到可读键盘")
        finally:
            if state.reset() is False:
                self._on_change(False)
            for dev in devices.values():
                try:
                    dev.close()
                except Exception:
                    pass
