from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import threading
from typing import Dict, Tuple


class EventBroadcaster:
    """Thread-safe SSE fan-out hub delivering events from sync or async FastAPI routes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: Dict[int, Tuple[asyncio.AbstractEventLoop, asyncio.Queue[str]]] = {}
        self._next_id = 0

    def subscribe(self) -> Tuple[int, asyncio.Queue[str]]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=64)
        with self._lock:
            self._next_id += 1
            sub_id = self._next_id
            self._subs[sub_id] = (loop, q)
        return sub_id, q

    def unsubscribe(self, sub_id: int) -> None:
        with self._lock:
            self._subs.pop(sub_id, None)

    def publish(self, event_type: str, message: str, actor: str, entity_id: str = "") -> None:
        payload = json.dumps(
            {
                "eventType": event_type,
                "message": message,
                "actor": actor,
                "entityId": entity_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        )
        with self._lock:
            targets = list(self._subs.values())

        def _enqueue(queue: asyncio.Queue[str], data: str) -> None:
            try:
                queue.put_nowait(data)
            except asyncio.QueueFull:
                pass

        for loop, q in targets:
            if not loop.is_closed():
                loop.call_soon_threadsafe(_enqueue, q, payload)
