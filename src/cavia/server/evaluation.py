"""Results for the dashboard's Evaluation page, computed from every log in the session folder."""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path
from typing import Callable

# Typed in by the team from docs/questionnaires_template.csv, next to the session logs.
QUESTIONNAIRES = "questionnaires.csv"


class EvaluationResults:
    """`current` is this run's log and `session` returns the latest session state.

    The current log grows with every vision change, but results move only when a trial or rest ends or
    a choice is settled (which can be after the trial), so that (or a change in another log or the
    questionnaires) is what triggers a new computation.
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
        settled = self.current.read_bytes().count(b'"preference_update"') if self.current.is_file() else 0
        folder = self.current.parent
        others = tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                       for p in sorted([*folder.glob("*.jsonl"), *folder.glob(QUESTIONNAIRES)]) if p != self.current)
        return finished, settled, others

    def _questionnaires(self) -> tuple[Path | None, list[str]]:
        """The answers if they can be used, else what is wrong: a typing mistake must not hide the trials."""
        from cavia.eval.questionnaires import KEYS, load_and_score_questionnaires

        path = self.current.parent / QUESTIONNAIRES
        if not path.is_file():
            return None, []
        try:
            scored, issues = load_and_score_questionnaires(path)
        except (OSError, ValueError) as exc:
            return None, [f"{QUESTIONNAIRES} could not be read: {exc}"]
        return (None, issues[-1:]) if scored.duplicated(KEYS).any() else (path, [])

    def __call__(self) -> dict:
        # Imported on demand: the dashboard must run without the optional `eval` packages.
        from cavia.eval.__main__ import run

        with self._lock:
            key = self._state()
            if self._results is None or key != self._key:
                answers, problems = self._questionnaires()
                with tempfile.TemporaryDirectory() as out:
                    self._results = run(self.current.parent, out, answers, figures=False)["results"]
                self._results["quality"]["questionnaire_issues"] += problems
                self._key = key
            return self._results
