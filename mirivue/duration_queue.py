"""Thread-safe, bounded-concurrency scheduling for quick media properties."""

from collections import deque
from threading import Lock


class DurationQueue:
    def __init__(self):
        self._lock = Lock()
        self._visible = deque()
        self._remaining = deque()
        self._seen = set()
        self._deferred = set()

    def defer(self, paths):
        with self._lock:
            self._deferred.update(paths)

    def needs_cache(self, path):
        with self._lock:
            return path in self._deferred

    def add(self, paths, visible=(), deferred=()):
        visible = set(visible)
        with self._lock:
            for path in paths:
                if path in self._seen:
                    continue
                self._seen.add(path)
                if path in deferred:
                    self._deferred.add(path)
                (self._visible if path in visible else self._remaining).append(path)

    def take(self):
        with self._lock:
            pending = self._visible or self._remaining
            if not pending:
                return None
            return pending.popleft()

    def drain(self):
        with self._lock:
            paths = list(self._visible) + list(self._remaining)
            self._visible.clear()
            self._remaining.clear()
            return paths
