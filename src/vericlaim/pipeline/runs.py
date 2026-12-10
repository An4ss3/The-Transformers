"""Bounded, thread-safe in-memory run storage (local prototype; no database)."""

from __future__ import annotations

import re
import threading
from collections import OrderedDict

from vericlaim.pipeline.models import RUN_ID_PATTERN, AnalysisRun

_RUN_ID = re.compile(RUN_ID_PATTERN)


def valid_run_id(run_id: str) -> bool:
    return bool(_RUN_ID.fullmatch(run_id))


class RunStore:
    """Keeps the most recent ``capacity`` runs; older runs are evicted first."""

    def __init__(self, capacity: int = 32) -> None:
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        self.capacity = capacity
        self._runs: OrderedDict[str, AnalysisRun] = OrderedDict()
        self._lock = threading.Lock()

    def add(self, run: AnalysisRun) -> AnalysisRun:
        with self._lock:
            self._runs[run.run_id] = run
            self._runs.move_to_end(run.run_id)
            while len(self._runs) > self.capacity:
                self._runs.popitem(last=False)
        return run

    def get(self, run_id: str) -> AnalysisRun | None:
        if not valid_run_id(run_id):
            return None
        with self._lock:
            return self._runs.get(run_id)

    def list(self) -> list[AnalysisRun]:
        with self._lock:
            return list(reversed(self._runs.values()))

    def __len__(self) -> int:
        with self._lock:
            return len(self._runs)
