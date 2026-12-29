import json
import subprocess
import sys

import pytest

pytest.importorskip("pandas")
from cavia.eval.questionnaires import load_and_score_questionnaires  # noqa: E402
from cavia.server import questionnaire_store  # noqa: E402
from cavia.server.evaluation import QUESTIONNAIRES, EvaluationResults  # noqa: E402
from cavia.server.questionnaire_store import COLUMNS, ITEMS, QuestionnaireError, QuestionnaireStore  # noqa: E402


def answers(participant="P01", condition="C3_ADAPTIVE", **override):
    base = {"participant": participant, "condition": condition}
    for key in ITEMS:
        base[key] = 20 if key.startswith("tlx_") else 4 if key.startswith("sus_") else 5
    base.update(override)
    return base


def rejected(store, payload, status):
    with pytest.raises(QuestionnaireError) as error:
        store.add(payload)
    assert error.value.status == status
    return error.value.issues


def test_first_answer_creates_the_csv_and_is_scored_by_the_pipeline(tmp_path):
    store = QuestionnaireStore(tmp_path / "q" / "questionnaires.csv")
    saved = store.add(answers())
    assert saved["scores"]["raw_tlx"] == 20
    assert saved["scores"]["sus_score"] == 50          # odd items 4 -> 3 each, even items 4 -> 1 each: 20 * 2.5
    assert saved["scores"]["control_score"] == 5 and saved["scores"]["confidence_score"] == 5

    scored, issues = load_and_score_questionnaires(store.path)
    assert issues == []
    assert scored.loc[0, "participant"] == "P01" and scored.loc[0, "sus_score"] == 50
    assert store.path.read_text(encoding="utf-8").splitlines()[0] == ",".join(COLUMNS)


def test_second_condition_for_the_same_participant_is_appended(tmp_path):
    store = QuestionnaireStore(tmp_path / "questionnaires.csv")
    store.add(answers())
    store.add(answers(condition="C2_STATIC"))
    assert store.entries() == [{"participant": "P01", "condition": "C3_ADAPTIVE"},
                               {"participant": "P01", "condition": "C2_STATIC"}]
    scored, issues = load_and_score_questionnaires(store.path)
    assert len(scored) == 2 and issues == []


def test_same_participant_and_condition_twice_is_refused(tmp_path):
    store = QuestionnaireStore(tmp_path / "questionnaires.csv")
    store.add(answers())
    assert "already has a saved questionnaire" in rejected(store, answers(), 409)[0]
    assert len(store.entries()) == 1


@pytest.mark.parametrize("override", [
    {"tlx_mental": 101}, {"tlx_effort": 22}, {"sus_3": 6}, {"sus_4": 2.5}, {"control_1": 0}, {"confidence_3": 8},
    {"sus_1": None}, {"sus_2": "4"}, {"sus_5": True},
])
def test_out_of_range_or_missing_answers_are_refused_and_nothing_is_saved(tmp_path, override):
    store = QuestionnaireStore(tmp_path / "questionnaires.csv")
    rejected(store, answers(**override), 422)
    assert not store.path.exists()


def test_every_question_must_be_answered(tmp_path):
    store = QuestionnaireStore(tmp_path / "questionnaires.csv")
    payload = answers()
    del payload["confidence_2"]
    assert any("confidence_2" in issue for issue in rejected(store, payload, 422))


@pytest.mark.parametrize("participant", ["", "   ", None, "NA", "none", "=SUM(A1)", "-1", "x" * 65, "line\nbreak"])
def test_unusable_participant_ids_are_refused(tmp_path, participant):
    rejected(QuestionnaireStore(tmp_path / "questionnaires.csv"), answers(participant=participant), 422)


def test_unknown_condition_is_refused(tmp_path):
    rejected(QuestionnaireStore(tmp_path / "questionnaires.csv"), answers(condition="C9"), 422)


def test_a_non_object_body_is_refused(tmp_path):
    rejected(QuestionnaireStore(tmp_path / "questionnaires.csv"), ["not", "an", "object"], 422)


def test_appends_to_the_documented_template_with_bom_and_no_final_newline(tmp_path):
    path = tmp_path / "questionnaires.csv"
    path.write_bytes(("\ufeff" + ",".join(COLUMNS)).encode("utf-8"))       # header only, like the template
    store = QuestionnaireStore(path)
    store.add(answers())
    scored, issues = load_and_score_questionnaires(path)
    assert issues == [] and scored["participant"].tolist() == ["P01"]


def test_a_file_with_other_columns_is_not_touched(tmp_path):
    path = tmp_path / "questionnaires.csv"
    path.write_text("participant,condition,notes\nP01,C1_MANUAL,hello\n", encoding="utf-8")
    store = QuestionnaireStore(path)
    assert "unexpected columns" in rejected(store, answers(), 500)[0]
    assert path.read_text(encoding="utf-8") == "participant,condition,notes\nP01,C1_MANUAL,hello\n"


def write_log(path, *users):
    lines = [{"type": "session_started", "user": users[0], "ts": 1.0, "data": {}}]
    lines += [{"type": "trial_start", "user": user, "ts": 2.0, "data": {}} for user in users[1:]]
    lines.append({"type": "key_down", "user": "ignored", "ts": 3.0, "data": {}})
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")


def test_known_participants_come_from_logs_newest_first_and_default_is_the_newest_start(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    write_log(sessions / "a.jsonl", "old")
    newest = sessions / "b.jsonl"
    write_log(newest, "P01", "P02")
    import os
    os.utime(sessions / "a.jsonl", (1000, 1000))
    os.utime(newest, (2000, 2000))
    store = QuestionnaireStore(tmp_path / "questionnaires.csv", sessions)
    assert store.known_participants() == ["P01", "P02", "old"]
    assert store.default_participant() == "P01"


def test_an_id_that_matches_no_session_gets_a_warning_but_is_saved(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    write_log(sessions / "a.jsonl", "P01")
    store = QuestionnaireStore(tmp_path / "questionnaires.csv", sessions)
    assert store.add(answers(participant="P01"))["warnings"] == []
    saved = store.add(answers(participant="p01"))
    assert saved["warnings"] and "p01" in saved["warnings"][0]
    assert len(store.entries()) == 2


def test_no_sessions_folder_means_no_default(tmp_path):
    store = QuestionnaireStore(tmp_path / "questionnaires.csv", tmp_path / "missing")
    assert store.default_participant() is None and store.known_participants() == []


def test_the_store_imports_without_the_optional_packages():
    code = ("import sys\n"
            "for name in ('pandas', 'scipy', 'statsmodels', 'matplotlib'): sys.modules[name] = None\n"
            "import cavia.server.questionnaire_store")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def test_item_names_match_the_evaluation_package():
    from cavia.eval import questionnaires as evaluation

    assert list(questionnaire_store.TLX_ITEMS) == evaluation.TLX_ITEMS
    assert list(questionnaire_store.SUS_ITEMS) == evaluation.SUS_ITEMS
    assert list(questionnaire_store.CONTROL_ITEMS) == evaluation.CONTROL_ITEMS
    assert list(questionnaire_store.CONFIDENCE_ITEMS) == evaluation.CONFIDENCE_ITEMS


def test_a_saved_questionnaire_reaches_the_evaluation_results(tmp_path):
    """The form writes questionnaires.csv where the Evaluation page reads it."""
    def rec(ts, kind, data, trial=None):
        return {"wall": 1000 + ts, "ts": ts, "session": "s", "user": "P01", "condition": "C3_ADAPTIVE",
                "trial": trial, "rest": None, "type": kind, "data": data}
    menu = {"menu_id": 1, "policy": "TOP_TWO", "items": ["POWER", "PINCH"]}
    records = [
        rec(0, "trial_start", {"trial": 1, "target_grip": "POWER", "practice": False}, 1),
        rec(1, "menu", {"decision": menu}, 1),
        rec(3, "key_down", {"key": "a"}, 1),
        rec(3, "confirmed", {"menu_id": 1, "grip": "POWER"}, 1),
        rec(9, "trial_end", {"trial": 1, "grasp_success": True}),
    ]
    log = tmp_path / "now.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    results = EvaluationResults(log, lambda: None)
    assert results()["conditions"]["C3_ADAPTIVE"]["metrics"]["raw_tlx"]["n"] == 0

    QuestionnaireStore(tmp_path / QUESTIONNAIRES, tmp_path).add(answers())
    metrics = results()["conditions"]["C3_ADAPTIVE"]["metrics"]
    assert metrics["raw_tlx"]["mean"] == 20 and metrics["sus_score"]["mean"] == 50
    assert metrics["control_score"]["mean"] == 5 and metrics["confidence_score"]["mean"] == 5
    assert results()["quality"]["questionnaire_issues"] == []
