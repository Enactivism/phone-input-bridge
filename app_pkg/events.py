"""Thread-safe Server-Sent Events (SSE) broadcaster."""

from __future__ import annotations

import json
import queue
import threading
import time
from typing import Any


class EventBroker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: list[queue.Queue[str]] = []

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=64)
        with self._lock:
            self._clients.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._lock:
            try:
                self._clients.remove(q)
            except ValueError:
                pass

    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        frame = f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        with self._lock:
            targets = list(self._clients)
        dead: list[queue.Queue[str]] = []
        for q in targets:
            try:
                q.put_nowait(frame)
            except queue.Full:
                dead.append(q)
        if dead:
            with self._lock:
                for q in dead:
                    try:
                        self._clients.remove(q)
                    except ValueError:
                        pass

    def heartbeat(self) -> str:
        return f": ping {int(time.time())}\n\n"
