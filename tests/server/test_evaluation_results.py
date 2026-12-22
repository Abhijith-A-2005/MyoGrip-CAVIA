"""Evaluation page data: every session log, recomputed only when a trial or rest ends."""
import json
import subprocess
import sys

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from cavia.server.app import create_app  # noqa: E402
from cavia.server.evaluation import EvaluationResults  # noqa: E402
from cavia.server.hub import Hub  # noqa: E402


def trial(number, user, *, t0=0.0, seconds=2.0):
    """One confirmed C3 trial whose selection takes `seconds`."""
    def rec(ts, kind, data):
        return {"wall": 1000 + t0 + ts, "ts": t0 + ts, "session": user, "user": user, "condition": "C3_ADAPTIVE",
                "trial": number, "rest": None, "type": kind, "data": data}
    menu = {"menu_id": number, "policy": "TOP_TWO", "items": ["POWER", "PINCH"]}
    return [
        rec(0, "trial_start", {"trial": number, "target_grip": "POWER", "practice": False}),
        rec(1, "menu", {"decision": menu}),
        rec(1 + seconds, "key_down", {"key": "a"}),
        rec(1 + seconds, "confirmed", {"menu_id": number, "grip": "POWER"}),
        rec(9, "trial_end", {"trial": number, "grasp_success": True}),
    ]


def append(path, records):
    with path.open("a", encoding="utf-8") as file:
        file.writelines(json.dumps(record) + "\n" for record in records)


def adaptive(results):
    return results["conditions"]["C3_ADAPTIVE"]


def test_server_starts_without_the_evaluation_packages():
    code = ("import sys\n"
            "for name in ('pandas', 'scipy', 'statsmodels', 'matplotlib'): sys.modules[name] = None\n"
            "from cavia.server.app import create_app\nfrom cavia.server.hub import Hub\ncreate_app(Hub())")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def test_missing_packages_are_explained(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "cavia.eval.__main__", None)
    log = tmp_path / "now.jsonl"
    append(log, trial(1, "P01"))
    app = create_app(Hub(), evaluation=EvaluationResults(log, lambda: None))
    response = TestClient(app).get("/api/evaluation")
    assert response.status_code == 503
    assert '".[eval]"' in response.json()["detail"]


def test_no_evaluation_source_is_a_404():
    assert TestClient(create_app(Hub())).get("/api/evaluation").status_code == 404


def test_results_cover_every_session_in_the_log_folder(tmp_path):
    pytest.importorskip("pandas")
    append(tmp_path / "earlier.jsonl", trial(1, "P01", seconds=2.0))
    append(tmp_path / "now.jsonl", trial(1, "P02", seconds=4.0))
    app = create_app(Hub(), evaluation=EvaluationResults(tmp_path / "now.jsonl", lambda: None))
    results = TestClient(app).get("/api/evaluation").json()
    assert adaptive(results)["participants_n"] == 2
    assert adaptive(results)["metrics"]["selection_time_s"]["mean"] == pytest.approx(3.0)


def test_results_are_recomputed_only_when_a_trial_or_rest_ends(tmp_path):
    pytest.importorskip("pandas")
    log, session = tmp_path / "now.jsonl", {"trial": 1, "trial_active": False, "rest": 0, "rest_active": False}
    append(log, trial(1, "P01", seconds=2.0))
    results = EvaluationResults(log, lambda: session)
    first = results()
    append(log, trial(2, "P01", t0=20, seconds=4.0))
    session.update(trial=2, trial_active=True)
    assert results() is first
    session.update(trial_active=False)
    assert adaptive(results())["metrics"]["selection_time_s"]["mean"] == pytest.approx(3.0)


def test_live_results_leave_no_files_behind(tmp_path, monkeypatch):
    pytest.importorskip("pandas")
    monkeypatch.chdir(tmp_path)
    logs = tmp_path / "logs"
    logs.mkdir()
    append(logs / "now.jsonl", trial(1, "P01"))
    EvaluationResults(logs / "now.jsonl", lambda: None)()
    assert [p.name for p in tmp_path.iterdir()] == ["logs"]
