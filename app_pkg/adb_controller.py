"""ADB device discovery, screenshot capture, and persistent long-press control."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_ADB_CANDIDATES = (
    shutil.which("adb"),
    str(Path.home() / "Android" / "Sdk" / "platform-tools" / "adb"),
    "/usr/bin/adb",
)

CONFIG_PATH = Path.home() / ".config" / "phone-input-bridge" / "adb_config.json"


def find_adb_binary() -> str | None:
    for cand in DEFAULT_ADB_CANDIDATES:
        if cand and Path(cand).is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


@dataclass(frozen=True)
class AdbDevice:
    serial: str
    state: str
    model: str
    product: str
    manufacturer: str = ""
    market_name: str = ""
    android_version: str = ""
    width: int = 0
    height: int = 0

    @property
    def connection_type(self) -> str:
        return "Wi-Fi" if ":" in self.serial else "USB"

    @property
    def friendly_name(self) -> str:
        if self.market_name:
            return self.market_name
        if self.manufacturer and self.model:
            if self.model.lower().startswith(self.manufacturer.lower()):
                return self.model
            return f"{self.manufacturer} {self.model}"
        return self.model or self.product or self.serial

    @property
    def display_name(self) -> str:
        extra = f"Android {self.android_version}" if self.android_version else self.state
        res = f" · {self.width}×{self.height}" if self.width and self.height else ""
        return f"{self.friendly_name} ({self.connection_type}) · {extra}{res}"


class AdbConfigStore:
    """Persist per-device (x, y) coordinates and preferences in ~/.config."""

    def __init__(self, path: Path = CONFIG_PATH) -> None:
        self.path = path
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"last_serial": "", "mode": "motionevent", "devices": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("last_serial", "")
                data.setdefault("mode", "motionevent")
                data.setdefault("devices", {})
                return data
        except Exception:
            pass
        return {"last_serial": "", "mode": "motionevent", "devices": {}}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @property
    def last_serial(self) -> str:
        return str(self._data.get("last_serial") or "")

    @last_serial.setter
    def last_serial(self, val: str) -> None:
        self._data["last_serial"] = val

    @property
    def mode(self) -> str:
        m = str(self._data.get("mode") or "motionevent")
        return m if m in ("motionevent", "swipe") else "motionevent"

    @mode.setter
    def mode(self, val: str) -> None:
        self._data["mode"] = val if val in ("motionevent", "swipe") else "motionevent"

    @property
    def swipe_duration_ms(self) -> int:
        val = int(self._data.get("swipe_duration_ms") or 60000)
        return max(1000, min(val, 180000))

    @swipe_duration_ms.setter
    def swipe_duration_ms(self, val: int) -> None:
        self._data["swipe_duration_ms"] = max(1000, min(int(val), 180000))

    @property
    def bridge_port(self) -> int:
        return int(self._data.get("bridge_port") or 8899)

    def get_mini_pos(self) -> tuple[int, int] | None:
        pos = self._data.get("mini_pos")
        if isinstance(pos, dict) and "x" in pos and "y" in pos:
            return int(pos["x"]), int(pos["y"])
        return None

    def set_mini_pos(self, x: int, y: int) -> None:
        self._data["mini_pos"] = {"x": int(x), "y": int(y)}
        self.save()

    @property
    def hotkey_enabled(self) -> bool:
        return bool(self._data.get("hotkey_enabled", True))

    @hotkey_enabled.setter
    def hotkey_enabled(self, val: bool) -> None:
        self._data["hotkey_enabled"] = bool(val)
        self.save()

    def get_coords(self, serial: str, width: int = 0, height: int = 0) -> tuple[int, int]:
        devs = self._data.get("devices") or {}
        entry = devs.get(serial)
        if isinstance(entry, dict) and "x" in entry and "y" in entry:
            return int(entry["x"]), int(entry["y"])
        # Sensible default: bottom-center Sogou spacebar location
        if width > 0 and height > 0:
            return width // 2, int(round(height * 0.90))
        return 540, 2160

    def set_coords(self, serial: str, x: int, y: int) -> None:
        devs = self._data.setdefault("devices", {})
        devs[serial] = {"x": int(x), "y": int(y)}
        self.save()


class AdbController:
    """Thread-safe ADB helper supporting persistent DOWN/UP long-press."""

    def __init__(self, adb_path: str | None = None) -> None:
        self.adb_path = adb_path or find_adb_binary()
        self._lock = threading.Lock()
        self._meta_cache: dict[str, tuple[str, str, str, int, int]] = {}
        self._holding = False
        self._hold_serial = ""
        self._hold_xy = (0, 0)
        self._hold_started_at = 0.0
        self._hold_mode = "motionevent"
        self._swipe_proc: subprocess.Popen[bytes] | None = None

    def available(self) -> bool:
        return bool(self.adb_path and Path(self.adb_path).is_file())

    def _run(
        self, args: list[str], timeout: float = 8.0, binary: bool = False
    ) -> subprocess.CompletedProcess[Any]:
        if not self.adb_path:
            raise RuntimeError("未找到 adb 可执行文件，请检查 Android platform-tools 是否已安装。")
        return subprocess.run(
            [self.adb_path, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            text=not binary,
            check=False,
        )

    def _probe_device_meta(self, serial: str, force: bool = False) -> tuple[str, str, str, int, int]:
        """Return (manufacturer, market_name, android_version, width, height) in one shell call."""
        if not force and serial in self._meta_cache:
            return self._meta_cache[serial]
        cmd = (
            "echo mfg=$(getprop ro.product.manufacturer); "
            "echo m1=$(getprop ro.vivo.market.name); "
            "echo m2=$(getprop ro.config.marketing_name); "
            "echo m3=$(getprop ro.product.marketname); "
            "echo m4=$(getprop ro.product.vendor.marketname); "
            "echo ver=$(getprop ro.build.version.release); "
            "wm size"
        )
        proc = self._run(["-s", serial, "shell", cmd], timeout=4.0)
        if proc.returncode != 0:
            return "", "", "", 0, 0
        out = str(proc.stdout)
        kv: dict[str, str] = {}
        for line in out.splitlines():
            m = re.match(r"^(mfg|m1|m2|m3|m4|ver)=(.*)$", line.strip())
            if m:
                kv[m.group(1)] = m.group(2).strip()
        mfg = kv.get("mfg", "")
        market = kv.get("m1") or kv.get("m2") or kv.get("m3") or kv.get("m4") or ""
        ver = kv.get("ver", "")
        w = h = 0
        ov = re.search(r"Override size:\s*(\d+)x(\d+)", out)
        ph = re.search(r"Physical size:\s*(\d+)x(\d+)", out)
        match = ov or ph
        if match:
            w, h = int(match.group(1)), int(match.group(2))
        meta = (mfg, market, ver, w, h)
        self._meta_cache[serial] = meta
        return meta

    def list_devices(self, force_refresh_meta: bool = False) -> list[AdbDevice]:
        proc = self._run(["devices", "-l"], timeout=5.0)
        if proc.returncode != 0:
            raise RuntimeError(str(proc.stderr).strip() or "adb devices 执行失败")
        devices: list[AdbDevice] = []
        active_serials: set[str] = set()
        for line in str(proc.stdout).splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            serial, state = parts[0], parts[1]
            active_serials.add(serial)
            info: dict[str, str] = {}
            for tok in parts[2:]:
                if ":" in tok:
                    k, v = tok.split(":", 1)
                    info[k] = v
            mfg = market = ver = ""
            w = h = 0
            if state == "device":
                mfg, market, ver, w, h = self._probe_device_meta(serial, force=force_refresh_meta)
            else:
                self._meta_cache.pop(serial, None)
            devices.append(
                AdbDevice(
                    serial=serial,
                    state=state,
                    model=info.get("model", ""),
                    product=info.get("product", ""),
                    manufacturer=mfg,
                    market_name=market,
                    android_version=ver,
                    width=w,
                    height=h,
                )
            )
        # Drop stale cache entries for unplugged devices
        for stale in list(self._meta_cache.keys()):
            if stale not in active_serials:
                self._meta_cache.pop(stale, None)
        return devices

    def disconnect_tcp(self, serial: str) -> str:
        proc = self._run(["disconnect", serial.strip()], timeout=5.0)
        out = (str(proc.stdout) + "\n" + str(proc.stderr)).strip()
        if proc.returncode != 0:
            raise RuntimeError(out or "断开无线 ADB 失败")
        self._meta_cache.pop(serial.strip(), None)
        return out or f"已断开 {serial}"

    def connect_tcp(self, host_port: str) -> str:
        addr = host_port.strip()
        if not addr:
            raise ValueError("请输入 IP:端口，例如 192.168.1.100:5555")
        if ":" not in addr:
            addr = f"{addr}:5555"
        proc = self._run(["connect", addr], timeout=8.0)
        out = (str(proc.stdout) + "\n" + str(proc.stderr)).strip()
        if proc.returncode != 0 or "failed" in out.lower() or "unable" in out.lower():
            raise RuntimeError(out or "无线 ADB 连接失败")
        return out

    def screenshot_png(self, serial: str) -> bytes:
        proc = self._run(["-s", serial, "exec-out", "screencap", "-p"], timeout=10.0, binary=True)
        if proc.returncode != 0 or not proc.stdout:
            err = proc.stderr.decode("utf-8", errors="ignore").strip()
            raise RuntimeError(err or "截屏失败（请确认手机已解锁并允许 USB 调试）")
        data = bytes(proc.stdout)
        # Validate PNG signature
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("截图数据异常，请重试或检查手机画面状态")
        return data

    def tap(self, serial: str, x: int, y: int) -> None:
        proc = self._run(["-s", serial, "shell", "input", "tap", str(int(x)), str(int(y))], timeout=5.0)
        if proc.returncode != 0:
            err = (str(proc.stderr) + " " + str(proc.stdout)).strip()
            raise RuntimeError(err or "模拟轻点失败（请开启 USB 调试-模拟点击权限）")

    def setup_reverse_and_open(self, serial: str, port: int = 8899, path: str = "/mobile") -> str:
        rev = self._run(["-s", serial, "reverse", f"tcp:{port}", f"tcp:{port}"], timeout=5.0)
        if rev.returncode != 0:
            raise RuntimeError(str(rev.stderr).strip() or "adb reverse 失败")
        url = f"http://127.0.0.1:{port}{path}"
        op = self._run(
            ["-s", serial, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url],
            timeout=6.0,
        )
        if op.returncode != 0:
            raise RuntimeError(str(op.stderr).strip() or "在手机打开网页失败")
        return url

    @property
    def is_holding(self) -> bool:
        with self._lock:
            return self._holding

    @property
    def hold_elapsed_sec(self) -> float:
        with self._lock:
            if not self._holding:
                return 0.0
            return max(0.0, time.monotonic() - self._hold_started_at)

    def start_hold(
        self,
        serial: str,
        x: int,
        y: int,
        *,
        mode: str = "motionevent",
        swipe_duration_ms: int = 60000,
    ) -> dict[str, Any]:
        with self._lock:
            if self._holding:
                self._release_locked()

            ix, iy = int(x), int(y)
            use_mode = mode if mode in ("motionevent", "swipe") else "motionevent"

            if use_mode == "motionevent":
                proc = self._run(
                    ["-s", serial, "shell", "input", "motionevent", "DOWN", str(ix), str(iy)],
                    timeout=6.0,
                )
                if proc.returncode != 0:
                    err = (str(proc.stderr) + " " + str(proc.stdout)).strip()
                    raise RuntimeError(
                        err or "发送长按 DOWN 失败（请检查手机 USB 调试模拟点击权限，或切换为 swipe 模式）"
                    )
                self._swipe_proc = None
            else:
                if not self.adb_path:
                    raise RuntimeError("未找到 adb")
                dur = max(1000, min(int(swipe_duration_ms), 180000))
                self._swipe_proc = subprocess.Popen(
                    [
                        self.adb_path,
                        "-s",
                        serial,
                        "shell",
                        "input",
                        "swipe",
                        str(ix),
                        str(iy),
                        str(ix),
                        str(iy),
                        str(dur),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
                # Brief check for immediate failure
                time.sleep(0.08)
                rc = self._swipe_proc.poll()
                if rc is not None and rc != 0:
                    err = (self._swipe_proc.stderr.read() if self._swipe_proc.stderr else b"").decode(
                        "utf-8", errors="ignore"
                    ).strip()
                    self._swipe_proc = None
                    raise RuntimeError(err or "swipe 长按指令启动失败")

            self._holding = True
            self._hold_serial = serial
            self._hold_xy = (ix, iy)
            self._hold_mode = use_mode
            self._hold_started_at = time.monotonic()
            return {"ok": True, "serial": serial, "x": ix, "y": iy, "mode": use_mode}

    def _release_locked(self) -> dict[str, Any]:
        if not self._holding and self._swipe_proc is None:
            return {"ok": True, "released": False}

        serial = self._hold_serial
        ix, iy = self._hold_xy
        mode = self._hold_mode
        errors: list[str] = []

        if self._swipe_proc is not None:
            try:
                if self._swipe_proc.poll() is None:
                    self._swipe_proc.terminate()
                    try:
                        self._swipe_proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        self._swipe_proc.kill()
            except Exception as exc:
                errors.append(str(exc))
            finally:
                self._swipe_proc = None

        if serial:
            # Always pair with UP so touchscreen never gets stuck in pressed state
            try:
                proc = self._run(
                    ["-s", serial, "shell", "input", "motionevent", "UP", str(ix), str(iy)],
                    timeout=5.0,
                )
                if proc.returncode != 0 and mode == "motionevent":
                    msg = (str(proc.stderr) + " " + str(proc.stdout)).strip()
                    if msg:
                        errors.append(msg)
            except Exception as exc:
                if mode == "motionevent":
                    errors.append(str(exc))

        elapsed = max(0.0, time.monotonic() - self._hold_started_at) if self._hold_started_at else 0.0
        self._holding = False
        self._hold_serial = ""
        self._hold_started_at = 0.0
        return {"ok": len(errors) == 0, "released": True, "elapsed": round(elapsed, 2), "error": "; ".join(errors)}

    def stop_hold(self) -> dict[str, Any]:
        with self._lock:
            return self._release_locked()
