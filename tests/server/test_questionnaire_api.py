"""The questionnaire endpoints used by the Evaluation page's form."""
import subprocess
import sys

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("pandas")
from fastapi.testclient import TestClient  # noqa: E402

from cavia.server.app import create_app  # noqa: E402
from cavia.server.evaluation import QUESTIONNAIRES  # noqa: E402
from cavia.server.hub import Hub  # noqa: E402
from cavia.server.questionnaire_store import ITEMS, QuestionnaireStore  # noqa: E402


def answers(participant="P01", condition="C3_ADAPTIVE"):
    body = {"participant": participant, "condition": condition}
    body.update({key: 20 if key.startswith("tlx_") else 4 if key.startswith("sus_") else 5 for key in ITEMS})
    return body


@pytest.fixture
def client(tmp_path):
    store = QuestionnaireStore(tmp_path / QUESTIONNAIRES, tmp_path)
    return TestClient(create_app(Hub(), questionnaires=store))


def test_save_then_list(client):
    saved = client.post("/api/questionnaires", json=answers())
    assert saved.status_code == 200
    assert saved.json()["scores"]["raw_tlx"] == 20
    listed = client.get("/api/questionnaires").json()
    assert listed["entries"] == [{"participant": "P01", "condition": "C3_ADAPTIVE"}]
    assert "P01" in listed["participants"]


def test_the_same_participant_and_condition_twice_is_a_conflict(client):
    assert client.post("/api/questionnaires", json=answers()).status_code == 200
    again = client.post("/api/questionnaires", json=answers())
    assert again.status_code == 409
    assert "already has a saved questionnaire" in again.json()["detail"][0]


def test_bad_answers_say_what_to_fix(client):
    bad = answers()
    bad["tlx_mental"] = 101
    response = client.post("/api/questionnaires", json=bad)
    assert response.status_code == 422
    assert response.json()["detail"]
    assert client.get("/api/questionnaires").json()["entries"] == []


def test_without_a_store_the_endpoints_are_a_404():
    plain = TestClient(create_app(Hub()))
    assert plain.get("/api/questionnaires").status_code == 404
    assert plain.post("/api/questionnaires", json=answers()).status_code == 404


def test_the_server_starts_without_the_evaluation_packages():
    code = ("import sys\n"
            "for name in ('pandas', 'scipy', 'statsmodels', 'matplotlib'): sys.modules[name] = None\n"
            "from cavia.server.app import create_app\nfrom cavia.server.hub import Hub\ncreate_app(Hub())")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
