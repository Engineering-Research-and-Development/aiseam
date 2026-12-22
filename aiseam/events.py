"""Event log (for the GUI) and background jobs (backfills, recomputations).

Jobs follow the idea of MCP Tasks: a persistent handle with status and progress that clients
poll instead of waiting.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import deque


def now_ms() -> int:
    return int(time.time() * 1000)


class EventLog:
    def __init__(self, size: int = 300):
        self._items: deque = deque(maxlen=size)
        self._lock = threading.Lock()

    def add(self, kind: str, message: str, **data):
        with self._lock:
            self._items.appendleft({"at": now_ms(), "kind": kind, "message": message, **data})

    def list(self, limit: int = 100) -> list[dict]:
        with self._lock:
            return list(self._items)[:limit]


class Jobs:
    def __init__(self):
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def create(self, kind: str, title: str, **meta) -> str:
        jid = uuid.uuid4().hex[:12]
        with self._lock:
            self._jobs[jid] = {"id": jid, "kind": kind, "title": title, "status": "working",
                               "progress": 0.0, "message": "", "created_at": now_ms(),
                               "updated_at": now_ms(), **meta}
        return jid

    def update(self, jid: str, **fields):
        with self._lock:
            if jid in self._jobs:
                self._jobs[jid].update(fields, updated_at=now_ms())

    def get(self, jid: str) -> dict | None:
        with self._lock:
            j = self._jobs.get(jid)
            return dict(j) if j else None

    def list(self, limit: int = 100) -> list[dict]:
        with self._lock:
            items = sorted(self._jobs.values(), key=lambda j: j["created_at"], reverse=True)
            return [dict(j) for j in items[:limit]]


events = EventLog()
jobs = Jobs()
