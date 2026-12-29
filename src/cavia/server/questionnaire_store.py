"""Questionnaire answers typed into the dashboard, saved to the `questionnaires.csv` the evaluation reads.

The file uses the columns of docs/questionnaires_template.csv. Answers are checked with the evaluation
package's own scoring, so a row that is saved is a row the evaluation can score. Importing this module
needs no optional package; saving does (pip install -e ".[eval]"), like the Evaluation page itself.
"""

from __future__ import annotations

import csv
import json
import threading
from pathlib import Path
from typing import Any

CONDITIONS = ("C1_MANUAL", "C2_STATIC", "C3_ADAPTIVE")
TLX_ITEMS = ("tlx_mental", "tlx_physical", "tlx_temporal", "tlx_performance", "tlx_effort", "tlx_frustration")
SUS_ITEMS = tuple(f"sus_{i}" for i in range(1, 11))
CONTROL_ITEMS = tuple(f"control_{i}" for i in range(1, 5))
CONFIDENCE_ITEMS = tuple(f"confidence_{i}" for i in range(1, 4))
ITEMS = (*TLX_ITEMS, *SUS_ITEMS, *CONTROL_ITEMS, *CONFIDENCE_ITEMS)
COLUMNS = ("participant", "condition", *ITEMS)
SCORES = ("raw_tlx", "sus_score", "control_score", "confidence_score")
RESERVED_IDS = frozenset({"", "na", "n/a", "nan", "null", "none"})   # read back as missing by pandas


class QuestionnaireError(Exception):
    """A request that cannot be saved; `status` is the HTTP status and `issues` say what to fix."""

    def __init__(self, status: int, issues: list[str]) -> None:
        super().__init__("; ".join(issues))
        self.status = status
        self.issues = issues


def score_row(row: dict[str, Any]) -> dict[str, Any]:
    """The evaluation package's scoring. Imported here, not at the top, so the server starts without it."""
    try:
        from cavia.eval.questionnaires import score_questionnaire_row
    except ImportError as error:
        raise QuestionnaireError(503, ['Saving needs the evaluation packages: pip install -e ".[eval]"']) from error
    return score_questionnaire_row(row)


class QuestionnaireStore:
    def __init__(self, path: str | Path, sessions_dir: str | Path | None = None) -> None:
        self.path = Path(path)
        self.sessions_dir = Path(sessions_dir) if sessions_dir is not None else None
        self._lock = threading.Lock()
        self._users: dict[Path, tuple[tuple[int, int], list[str]]] = {}

    # ---- reading ----
    def _read(self) -> tuple[list[str], list[dict[str, str]]]:
        if not self.path.is_file() or self.path.stat().st_size == 0:
            return [], []
        with self.path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            return list(reader.fieldnames or []), list(reader)

    def entries(self) -> list[dict[str, str]]:
        """Who has a saved questionnaire. The answers themselves are not returned."""
        with self._lock:
            _, rows = self._read()
        return [{"participant": (r.get("participant") or "").strip(), "condition": (r.get("condition") or "").strip()}
                for r in rows]

    def _log_users(self, log: Path) -> list[str]:
        """Participant IDs in one session log: the starting user and every trial's user."""
        stat = log.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        cached = self._users.get(log)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        users: list[str] = []
        try:
            with log.open("r", encoding="utf-8") as stream:
                for number, line in enumerate(stream):
                    if number > 0 and '"trial_start"' not in line:
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    user = record.get("user") if isinstance(record, dict) else None
                    if user not in (None, ""):
                        users.append(str(user))
        except OSError:
            return []
        users = list(dict.fromkeys(users))
        self._users[log] = (stamp, users)
        return users

    def logged_participants(self) -> list[str]:
        """Participant IDs seen in the session logs, newest session first."""
        names: list[str] = []
        if self.sessions_dir is not None and self.sessions_dir.is_dir():
            logs = [p for p in self.sessions_dir.glob("*.jsonl") if p.is_file()]
            for log in sorted(logs, key=lambda p: p.stat().st_mtime, reverse=True):
                names.extend(self._log_users(log))
        return list(dict.fromkeys(names))

    def known_participants(self) -> list[str]:
        """The session logs' participant IDs, then any that only appear in saved questionnaires."""
        names = [*self.logged_participants(), *(entry["participant"] for entry in self.entries())]
        return [name for name in dict.fromkeys(names) if name]

    def default_participant(self) -> str | None:
        """The participant the newest session started with, which is the one being recorded now."""
        if self.sessions_dir is None or not self.sessions_dir.is_dir():
            return None
        logs = [p for p in self.sessions_dir.glob("*.jsonl") if p.is_file()]
        if not logs:
            return None
        newest = max(logs, key=lambda p: p.stat().st_mtime)
        users = self._log_users(newest)
        return users[0] if users else None

    # ---- writing ----
    @staticmethod
    def _validate(payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise QuestionnaireError(422, ["Send the answers as a JSON object."])
        issues: list[str] = []

        participant = payload.get("participant")
        if not isinstance(participant, str) or not participant.strip():
            issues.append("Enter a participant ID.")
            participant = ""
        else:
            participant = participant.strip()
            if len(participant) > 64 or any(ord(ch) < 32 for ch in participant):
                issues.append("The participant ID must be one line of at most 64 characters.")
            elif participant.lower() in RESERVED_IDS or participant[0] in "=+-@":
                issues.append("Choose a different participant ID: this one is read as empty or as a formula.")

        condition = payload.get("condition")
        if condition not in CONDITIONS:
            issues.append("Choose a condition.")

        row: dict[str, Any] = {"participant": participant, "condition": condition}
        for key in ITEMS:
            value = payload.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
                issues.append(f"Answer every question. Missing: {key}")
                continue
            row[key] = int(value) if float(value).is_integer() else value
        if issues:
            raise QuestionnaireError(422, issues)

        scored = score_row(row)
        if scored["questionnaire_issues"] or any(scored[name] is None for name in SCORES):
            raise QuestionnaireError(422, (scored["questionnaire_issues"] or "Incomplete answers").split("; "))
        return row

    def add(self, payload: Any) -> dict[str, Any]:
        row = self._validate(payload)
        with self._lock:
            fieldnames, rows = self._read()
            for existing in rows:
                if ((existing.get("participant") or "").strip() == row["participant"]
                        and (existing.get("condition") or "").strip() == row["condition"]):
                    raise QuestionnaireError(409, [
                        f"{row['participant']} already has a saved questionnaire for {row['condition']}. "
                        f"To correct it, edit {self.path}."
                    ])
            self._append(row, fieldnames)
        scored = score_row(row)
        warnings = []
        if self.sessions_dir is not None and row["participant"] not in self.logged_participants():
            warnings.append(f"No session log has participant {row['participant']}. "
                            "The scores appear only for an ID that matches the trials exactly.")
        return {"participant": row["participant"], "condition": row["condition"],
                "scores": {name: scored[name] for name in SCORES}, "warnings": warnings}

    def _append(self, row: dict[str, Any], fieldnames: list[str]) -> None:
        exists = bool(fieldnames)
        if exists:
            missing = [column for column in COLUMNS if column not in fieldnames]
            if missing:
                raise QuestionnaireError(500, [f"{self.path} has unexpected columns (missing {', '.join(missing)}). "
                                               "Fix or move the file."])
        else:
            fieldnames = list(COLUMNS)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        needs_newline = False
        if exists:
            with self.path.open("rb") as stream:
                stream.seek(-1, 2)
                needs_newline = stream.read(1) not in (b"\n", b"\r")
        with self.path.open("a", encoding="utf-8", newline="") as stream:
            if needs_newline:
                stream.write("\n")
            writer = csv.DictWriter(stream, fieldnames=fieldnames, extrasaction="ignore", restval="",
                                    lineterminator="\n")
            if not exists:
                writer.writeheader()
            writer.writerow(row)
