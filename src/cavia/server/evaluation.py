"""Results for the dashboard's Evaluation page, computed from every log in the session folder."""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path
from typing import Callable


class EvaluationResults:
    """`current` is this run's log and `session` returns the latest session state.

    The current log grows with every vision change, but results move only when a trial or rest
    ends, so that (or a change in another log) is what triggers a new computation.
    """

    def __init__(self, current: Path, session: Callable[[], dict | None]):
        self.current = current
        self.session = session
        self._lock = threading.Lock()
        self._key: tuple | None = None
        self._results: dict | None = None

    def _state(self) -> tuple:
        s = self.session() or {}
        finished = (s.get("trial", 0) - bool(s.get("trial_active")), s.get("rest", 0) - bool(s.get("rest_active")))
        others = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                       for p in sorted(self.current.parent.glob("*.jsonl")) if p != self.current)
        return finished, others

    def __call__(self) -> dict:
        # Imported on demand: the dashboard must run without the optional `eval` packages.
        from cavia.eval.__main__ import run

        with self._lock:
            key = self._state()
            if self._results is None or key != self._key:
                with tempfile.TemporaryDirectory() as out:
                    self._results = run(self.current.parent, out, figures=False)["results"]
                self._key = key
            return self._results
