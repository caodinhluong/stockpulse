from __future__ import annotations

import threading
import time
from typing import Callable, Dict, List, Tuple


class LoginLimiter:
    """
    Slows down password guessing: a few failures per account and address.

    There is no limit for an address as a whole. Everyone behind one router or proxy shares it, so
    a stranger inventing emails could keep all of them out, while it hardly slows down guessing.

    ponytail: kept in memory, so it is per process and forgotten on restart, like the event
    broadcaster. Move both to the database before running more than one worker.
    """

    MAX_KEYS = 10_000

    def __init__(
        self,
        failures: int = 5,
        window_seconds: float = 900.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = failures
        self._window = window_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._attempts: Dict[Tuple[str, str], List[float]] = {}

    def start(self, address: str, email: str) -> int:
        """
        Count an attempt before the password is checked, so that parallel guesses cannot all slip through.
        Returns 0 when it may go ahead, otherwise the seconds to wait.
        """
        now = self._clock()
        oldest = now - self._window
        key = (address, email)
        with self._lock:
            if len(self._attempts) > self.MAX_KEYS:
                self._attempts = {k: v for k, v in self._attempts.items() if v[-1] > oldest}
            recent = [t for t in self._attempts.get(key, []) if t > oldest]
            if len(recent) >= self._limit:
                return int(recent[-self._limit] - oldest) + 1
            self._attempts[key] = [*recent, now]
            return 0

    def succeeded(self, address: str, email: str) -> None:
        with self._lock:
            self._attempts.pop((address, email), None)

    def reset(self) -> None:
        with self._lock:
            self._attempts.clear()
