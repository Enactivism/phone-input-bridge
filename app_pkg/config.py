"""Configuration and LAN interface detection."""

from __future__ import annotations

import re
import socket
import subprocess
from dataclasses import dataclass

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8899
MAX_BODY_BYTES = 256 * 1024  # 256 KB
MAX_TEXT_LEN = 20000


@dataclass(frozen=True)
class NetworkInterface:
    name: str
    ip: str
    label: str
    priority: int


def _classify_interface(name: str, ip: str) -> tuple[str, int]:
    low = name.lower()
    if low.startswith(("docker", "br-", "veth", "virbr", "tun", "tap", "wg", "lo")):
        return (f"{name} (虚拟/容器)", 90)
    if low.startswith(("wl", "wlan", "wifi")):
        return (f"{name} (Wi-Fi)", 10)
    if low.startswith(("enx", "usb", "rndis")):
        return (f"{name} (USB/热点)", 30)
    if low.startswith(("en", "eth")):
        if ip.startswith("192.168."):
            return (f"{name} (有线局域网)", 15)
        return (f"{name} (有线网络)", 25)
    return (name, 50)


def detect_lan_interfaces() -> list[NetworkInterface]:
    found: dict[str, NetworkInterface] = {}
    try:
        out = subprocess.check_output(
            ["ip", "-4", "-o", "addr", "show", "scope", "global"],
            text=True,
            timeout=2,
            stderr=subprocess.DEVNULL,
        )
        for line in out.splitlines():
            m = re.match(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)/", line.strip())
            if not m:
                continue
            name, ip = m.group(1), m.group(2)
            label, prio = _classify_interface(name, ip)
            if prio >= 90:
                continue
            found[ip] = NetworkInterface(name=name, ip=ip, label=label, priority=prio)
    except Exception:
        pass

    if not found:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127."):
                    found[ip] = NetworkInterface(name="lan", ip=ip, label="局域网", priority=20)
        except Exception:
            pass

    if not found:
        found["127.0.0.1"] = NetworkInterface(
            name="lo", ip="127.0.0.1", label="本机回环", priority=100
        )

    return sorted(found.values(), key=lambda i: (i.priority, i.ip))
