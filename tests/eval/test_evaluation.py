from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from cavia.eval.aggregate import aggregate_trials
from cavia.eval.__main__ import run as run_pipeline
from cavia.eval.loader import load_sessions, session_metadata
from cavia.eval.questionnaires import score_questionnaire_row
from cavia.eval.stats import run_statistics
from cavia.eval.trials import segment_trials


def rec(ts, kind, data=None, *, trial=1, condition="C3_ADAPTIVE", session="s1", user="P01", rest=None):
    return {
        "wall": 1000 + ts, "ts": ts, "session": session, "user": user,
        "condition": condition, "trial": trial, "rest": rest, "type": kind, "data": data or {},
        "_source_file": f"{session}.jsonl", "_line": int(ts * 100) + 1,
    }


def menu(ts, menu_id, items, policy="TOP_TWO", **extra):
    return rec(ts, "menu", {
        "menu_id": menu_id, "policy": policy, "items": items, "scores": [1 / len(items)] * len(items),
        "confidence": {"vision": 0.8, "evidence_n": 3}, "context": {"object": "cup", "region": "handle"},
        "compatible": ["POWER", "PINCH", "TRIPOD"], "ranking_source": "region", "region_evidence_n": 3, **extra,
    })


def basic_trial():
    return [
        rec(0.0, "session_start", {"participant": "P01", "condition": "C3_ADAPTIVE"}, trial=None),
        rec(1.0, "trial_start", {"trial": 1, "task_id": "T1", "object": "cup", "region": "handle", "target_grip": "TRIPOD", "practice": False}),
        rec(1.5, "vision", {"state": "LOCKED", "object": "cup", "region": "handle"}),
        menu(2.0, 1, ["POWER", "TRIPOD"]),
        rec(2.5, "key_down", {"key": "s", "menu_id": 1}),
        rec(3.0, "key_down", {"key": "a", "menu_id": 1}),
        rec(3.0, "confirmed", {"menu_id": 1, "interaction_id": "i1", "grip": "TRIPOD"}),
        rec(3.2, "preference_update", {"selection": {"grip": "TRIPOD", "from_full_menu": False, "compatible": True, "status": "accepted"}}),
        rec(4.0, "trial_end", {"trial": 1, "grasp_success": True, "notes": ""}, trial=None),
    ]


def process(records):
    metadata = session_metadata(records)
    trials, rests = segment_trials(records, metadata)
    return trials, rests


def test_trial_metrics_commands_time_menu_target_grasp_and_selection_status():
    trials, _ = process(basic_trial())
    row = trials[0]
    assert row["status"] == "valid"
    assert row["commands"] == 2
    assert row["nav_commands"] == 1
    assert row["confirm_commands"] == 1
    assert row["selection_time_s"] == pytest.approx(1.0)
    assert row["task_time_s"] == pytest.approx(3.0)
    assert row["t_lock_s"] == pytest.approx(0.5)
    assert row["incorrect"] is False
    assert row["corrected"] is False
    assert row["target_in_menu"] is True
    assert row["target_rank"] == 2
    assert row["first_option_accepted"] is False
    assert row["from_full_menu"] is False
    assert row["override"] is False
    assert row["compatible"] is True
    assert row["selection_status"] == "accepted"
    assert row["grasp_success"] is True
    assert row["policy"] == "TOP_TWO"
    assert row["menu_len"] == 2
    assert row["confidence_vision"] == pytest.approx(0.8)
    assert row["region_evidence_n"] == 3


def test_menu_replacement_uses_confirmed_menu_id_not_latest_guess():
    records = [
        rec(0, "trial_start", {"trial": 1, "target_grip": "TRIPOD", "practice": False}),
        rec(0.5, "vision", {"state": "LOCKED"}),
        menu(1.0, 10, ["POWER"]),
        menu(1.5, 11, ["POWER", "PINCH", "TRIPOD"]),
        rec(2.0, "key_down", {"key": "a", "menu_id": 11}),
        rec(2.0, "confirmed", {"menu_id": 11, "grip": "TRIPOD"}),
        rec(3.0, "trial_end", {"trial": 1, "grasp_success": True}, trial=None),
    ]
    row = process(records)[0][0]
    assert row["menu_len"] == 3
    assert row["target_rank"] == 3
    assert row["target_in_menu"] is True
    assert row["first_option_accepted"] is False


def test_first_option_acceptance_requires_no_navigation():
    records = [
        rec(0, "trial_start", {"trial": 1, "target_grip": "POWER", "practice": False}),
        menu(1, 1, ["POWER", "PINCH"]),
        rec(2, "key_down", {"key": "a", "menu_id": 1}),
        rec(2, "confirmed", {"menu_id": 1, "grip": "POWER"}),
        rec(3, "trial_end", {"trial": 1}, trial=None),
    ]
    row = process(records)[0][0]
    assert row["commands"] == 1
    assert row["first_option_accepted"] is True
    assert row["target_rank"] == 1

def test_no_lock_no_confirm_and_aborted_trials_are_classified_not_dropped():
    records = [
        rec(0, "trial_start", {"trial": 1, "practice": False}),
        rec(2, "trial_end", {"trial": 1}, trial=None),
        rec(3, "trial_start", {"trial": 2, "practice": False}, trial=2),
        rec(3.5, "vision", {"state": "LOCKED"}, trial=2),
        menu(4, 2, ["POWER"], trial=2),
        rec(5, "trial_end", {"trial": 2}, trial=None),
        rec(6, "trial_start", {"trial": 3, "practice": False}, trial=3),
        rec(6.5, "note", {"message": "Trial aborted by experimenter"}, trial=3),
        rec(7, "trial_end", {"trial": 3}, trial=None),
    ]
    rows, _ = process(records)
    assert [r["status"] for r in rows] == ["no_lock", "no_confirm", "aborted"]


def test_multiple_confirmations_detect_corrected_error_and_keep_final_grip():
    records = [
        rec(0, "trial_start", {"trial": 1, "target_grip": "TRIPOD", "practice": False}),
        menu(1, 1, ["POWER", "TRIPOD"]),
        rec(2, "key_down", {"key": "a", "menu_id": 1}),
        rec(2, "confirmed", {"menu_id": 1, "interaction_id": "i1", "grip": "POWER"}),
        rec(2.5, "key_down", {"key": "e", "menu_id": 1}),
        menu(3, 2, ["TRIPOD", "POWER"]),
        rec(4, "key_down", {"key": "a", "menu_id": 2}),
        rec(4, "confirmed", {"menu_id": 2, "interaction_id": "i2", "grip": "TRIPOD"}),
        rec(5, "trial_end", {"trial": 1}, trial=None),
    ]
    row = process(records)[0][0]
    assert row["confirmed_grip"] == "POWER"
    assert row["final_grip"] == "TRIPOD"
    assert row["incorrect"] is True
    assert row["corrected"] is True
    assert row["commands"] == 1  # exact brief definition stops at first confirmation


def test_free_trial_incorrect_is_na_and_missing_optional_fields_do_not_crash():
    records = [
        rec(0, "trial_start", {"trial": 1, "task_id": None, "target_grip": None, "practice": False}),
        menu(1, 1, ["POWER"]),
        rec(2, "confirmed", {"menu_id": 1, "grip": "POWER"}),
        rec(3, "trial_end", {"trial": 1}, trial=None),
    ]
    row = process(records)[0][0]
    assert row["status"] == "valid"
    assert row["incorrect"] is None
    assert row["target_in_menu"] is None


def test_full_menu_override_incompatible_and_cancelled_metrics():
    records = [
        rec(0, "trial_start", {"trial": 1, "target_grip": "TRIPOD", "practice": False}),
        menu(1, 1, ["POWER", "PINCH"]),
        rec(2, "key_down", {"key": "d", "menu_id": 1}),
        rec(3, "key_down", {"key": "a", "menu_id": 1}),
        rec(3, "confirmed", {"menu_id": 1, "grip": "TRIPOD"}),
        rec(3.5, "preference_update", {"selection": {"grip": "TRIPOD", "from_full_menu": True, "compatible": False, "status": "cancelled"}}),
        rec(4, "trial_end", {"trial": 1, "grasp_success": False}, trial=None),
    ]
    row = process(records)[0][0]
    assert row["full_opens"] == 1
    assert row["from_full_menu"] is True
    assert row["override"] is True
    assert row["compatible"] is False
    assert row["selection_status"] == "cancelled"
    assert row["grasp_success"] is False


def test_practice_and_technical_fault_are_excluded_but_time_cap_is_only_flagged():
    records = [
        rec(0, "trial_start", {"trial": 1, "target_grip": "POWER", "practice": True}),
        menu(1, 1, ["POWER"]),
        rec(62, "confirmed", {"menu_id": 1, "grip": "POWER"}),
        rec(63, "trial_end", {"trial": 1, "notes": "camera dropout"}, trial=None),
    ]
    row = process(records)[0][0]
    assert row["practice"] is True
    assert row["technical_fault"] is True
    assert row["analysis_eligible"] is False
    assert row["selection_time_flag"] == "over_60s"


def test_rest_window_keyboard_events_are_not_reported_as_real_false_emg():
    records = [
        rec(0, "rest_start", {"rest": 1}, trial=None, rest=1),
        rec(2, "key_down", {"key": "a", "source": "keyboard"}, trial=None, rest=1),
        rec(60, "rest_end", {"rest": 1, "duration_s": 60}, trial=None),
    ]
    _, rests = process(records)
    assert len(rests) == 1
    assert rests[0]["false_activations_per_min"] is None
    assert rests[0]["source_verified_device"] is False


def test_real_device_rest_event_can_be_counted_when_explicitly_identified():
    records = [
        rec(0, "rest_start", {"rest": 1}, trial=None, rest=1),
        rec(30, "emg", {"source": "device", "event": "SF"}, trial=None, rest=1),
        rec(60, "rest_end", {"rest": 1, "duration_s": 60}, trial=None),
    ]
    _, rests = process(records)
    assert rests[0]["false_activations_per_min"] == pytest.approx(1.0)
    assert rests[0]["source_verified_device"] is True


def test_loader_counts_malformed_lines_and_preserves_records(tmp_path):
    log = tmp_path / "session.jsonl"
    log.write_text(
        json.dumps({"ts": 1, "session": "s", "user": "P01", "condition": "C3_ADAPTIVE", "type": "note", "data": {}}) +
        "\n{bad json\n" +
        json.dumps({"ts": 2, "type": "note", "data": []}) + "\n",
        encoding="utf-8",
    )
    records, report = load_sessions(tmp_path)
    assert len(records) == 1
    assert report["malformed_json_lines"] == 1
    assert report["invalid_records"] == 1
    assert report["records_loaded"] == 1


def test_session_start_participant_overrides_runtime_user_alias():
    records = [
        rec(0, "note", {}, user="1"),
        rec(1, "session_start", {"participant": "P03", "condition": "C3_ADAPTIVE"}, user="1"),
    ]
    assert session_metadata(records)["s1"]["participant"] == "P03"


def test_questionnaire_scores_tlx_sus_control_confidence():
    row = {key: 50 for key in ["tlx_mental", "tlx_physical", "tlx_temporal", "tlx_performance", "tlx_effort", "tlx_frustration"]}
    row.update({f"sus_{i}": (5 if i % 2 else 1) for i in range(1, 11)})
    row.update({f"control_{i}": 7 for i in range(1, 5)})
    row.update({f"confidence_{i}": 6 for i in range(1, 4)})
    scored = score_questionnaire_row(row)
    assert scored["raw_tlx"] == 50
    assert scored["sus_score"] == 100
    assert scored["control_score"] == 7
    assert scored["confidence_score"] == 6
    assert scored["questionnaire_issues"] == ""


def test_incomplete_questionnaires_remain_unscored_not_imputed():
    scored = score_questionnaire_row({"participant": "P01", "condition": "C3_ADAPTIVE"})
    assert scored["raw_tlx"] is None
    assert scored["sus_score"] is None
    assert scored["control_score"] is None
    assert "missing" in scored["questionnaire_issues"]


def test_aggregate_rates_and_practice_exclusion():
    rows = [
        {"participant": "P01", "condition": "C3_ADAPTIVE", "order_position": 1, "practice": False, "status": "valid",
         "analysis_eligible": True, "commands": 2, "selection_time_s": 1.5, "incorrect": False, "corrected": False,
         "first_option_accepted": True, "target_rank": 1, "from_full_menu": False, "override": False,
         "compatible": True, "grasp_success": True, "selection_status": "accepted", "menu_len": 1, "policy": "ONE_CONFIRM",
         "target_in_menu": True, "technical_fault": False},
        {"participant": "P01", "condition": "C3_ADAPTIVE", "order_position": 1, "practice": True, "status": "valid",
         "analysis_eligible": False, "commands": 1, "selection_time_s": 1.0, "incorrect": False},
    ]
    frame = aggregate_trials(rows)
    assert frame.iloc[0]["trials_total"] == 1
    assert frame.iloc[0]["commands_mean"] == 2
    assert frame.iloc[0]["incorrect_rate"] == 0
    assert frame.iloc[0]["first_option_acceptance_rate"] == 1
    assert frame.iloc[0]["policy_one_confirm_count"] == 1
    assert frame.iloc[0]["target_suggestion_hit_rate"] == 1


def test_statistics_do_not_invent_comparisons_when_conditions_missing():
    frame = pd.DataFrame([{"participant": "P01", "condition": "C3_ADAPTIVE", "commands_mean": 2}])
    result = run_statistics(frame)
    assert result["primary_metrics"]["commands_mean"]["status"] == "insufficient_complete_participants_for_friedman"



def test_statistics_runs_friedman_and_planned_posthoc_on_complete_synthetic_panel():
    rows = []
    for i in range(6):
        rows.extend([
            {"participant": f"P{i+1:02d}", "condition": "C1_MANUAL", "commands_mean": 6 + i, "selection_time_s_mean": 8 + i, "incorrect_rate": 0.2, "control_score": 4.5},
            {"participant": f"P{i+1:02d}", "condition": "C2_STATIC", "commands_mean": 4 + i, "selection_time_s_mean": 5 + i, "incorrect_rate": 0.15, "control_score": 5.0},
            {"participant": f"P{i+1:02d}", "condition": "C3_ADAPTIVE", "commands_mean": 1 + i, "selection_time_s_mean": 2 + i, "incorrect_rate": 0.1, "control_score": 5.5},
        ])
    result = run_statistics(pd.DataFrame(rows))
    metric = result["primary_metrics"]["commands_mean"]
    assert metric["n_complete"] == 6
    assert metric["friedman"] is not None
    assert "kendalls_w" in metric
    if metric["friedman"]["p_value"] < 0.05:
        assert len(metric["posthoc"]) == 2
        assert all("p_holm" in pair for pair in metric["posthoc"])


def test_end_to_end_pipeline_writes_required_outputs_without_touching_input(tmp_path):
    source = tmp_path / "sessions"
    source.mkdir()
    log = source / "session.jsonl"
    rows = basic_trial()
    # Remove test-only loader annotations before writing a realistic JSONL source.
    serializable = [{k: v for k, v in row.items() if not k.startswith("_")} for row in rows]
    log.write_text("".join(json.dumps(row) + "\n" for row in serializable), encoding="utf-8")
    before = log.read_bytes()
    out = tmp_path / "results"
    result = run_pipeline(source, out)
    assert result["trials"] == 1
    assert len(result["figures"]) == 8
    for name in [
        "trials.csv", "participant_condition.csv", "questionnaires_scored.csv", "rest_windows.csv",
        "exclusions.csv", "descriptive_stats.csv", "descriptive_stats.md", "stats.json", "stats.md",
        "quality_report.json", "results.json",
    ]:
        assert (out / name).is_file(), name
    for figure in result["figures"]:
        assert (out / "figures" / f"{figure}.png").is_file()
        assert (out / "figures" / f"{figure}.svg").is_file()
    assert log.read_bytes() == before



def test_empty_questionnaire_csv_is_valid_and_produces_no_fake_scores(tmp_path):
    from cavia.eval.questionnaires import load_and_score_questionnaires

    csv_path = tmp_path / "questionnaires.csv"
    headers = ["participant", "condition"] + [f"tlx_{x}" for x in ["mental", "physical", "temporal", "performance", "effort", "frustration"]]
    csv_path.write_text(",".join(headers) + "\n", encoding="utf-8")
    scored, issues = load_and_score_questionnaires(csv_path)
    assert scored.empty
    assert "raw_tlx" in scored.columns
    assert issues == []



def test_statistics_handles_all_tied_repeated_measures_without_nan():
    rows = []
    for i in range(4):
        for condition in ["C1_MANUAL", "C2_STATIC", "C3_ADAPTIVE"]:
            rows.append({"participant": f"P{i+1:02d}", "condition": condition, "commands_mean": 2})
    result = run_statistics(pd.DataFrame(rows))
    entry = result["primary_metrics"]["commands_mean"]
    assert entry["status"] == "not_testable_no_within_subject_variation"
    assert entry["friedman"] is None

# ---- metric fixes: each case has a hand-checked answer ----------------------

def run_trial(t0, number, *, items=("LATERAL", "POWER"), grip="LATERAL", target="LATERAL", notes="", **who):
    """Menu at t0 + 2 s, one confirming gesture at t0 + 4 s."""
    menu_record = menu(t0 + 2, number, list(items))
    menu_record.update(who, trial=number)
    return [
        rec(t0, "trial_start", {"trial": number, "target_grip": target, "practice": False}, trial=number, **who),
        rec(t0 + 1, "vision", {"state": "LOCKED"}, trial=number, **who),
        menu_record,
        rec(t0 + 4, "key_down", {"key": "a"}, trial=number, **who),
        rec(t0 + 4, "confirmed", {"menu_id": number, "grip": grip}, trial=number, **who),
        rec(t0 + 8, "trial_end", {"trial": number, "grasp_success": True, "notes": notes}, trial=None, **who),
    ]


def write_log(folder, records, name="session"):
    folder.mkdir(exist_ok=True)
    rows = [{k: v for k, v in row.items() if not k.startswith("_")} for row in records]
    (folder / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return folder


def test_each_trial_keeps_its_own_participant_and_condition_within_one_log():
    records = [
        *run_trial(0, 1, user="P01", condition="C2_STATIC"),
        *run_trial(20, 2, user="P01", condition="C3_ADAPTIVE"),
        rec(30, "session_start", {"participant": "P02", "condition": "C2_STATIC"}, trial=None, user="P02", condition="C2_STATIC"),
        *run_trial(40, 3, user="P02", condition="C2_STATIC"),
    ]
    trials, _ = process(records)
    assert [(r["participant"], r["condition"]) for r in trials] == [
        ("P01", "C2_STATIC"), ("P01", "C3_ADAPTIVE"), ("P02", "C2_STATIC")]


def test_each_rest_window_keeps_its_own_participant_and_condition():
    records = [
        rec(0, "rest_start", {"rest": 1}, trial=None, user="P01", condition="C1_MANUAL"),
        rec(60, "rest_end", {"rest": 1, "duration_s": 60}, trial=None, user="P01", condition="C1_MANUAL"),
        rec(70, "session_start", {"participant": "P02", "condition": "C2_STATIC"}, trial=None, user="P02", condition="C2_STATIC"),
    ]
    _, rests = process(records)
    assert (rests[0]["participant"], rests[0]["condition"]) == ("P01", "C1_MANUAL")


def device_trial(gestures, *, grip, items=("LATERAL", "PINCH", "POWER")):
    return [
        rec(0, "trial_start", {"trial": 1, "target_grip": "POWER", "practice": False}),
        menu(2, 1, list(items)),
        *[rec(3 + i, "emg", {"event": g, "source": "device"}) for i, g in enumerate(gestures)],
        rec(3 + len(gestures), "confirmed", {"menu_id": 1, "grip": grip}),
        rec(20, "trial_end", {"trial": 1, "grasp_success": True}, trial=None),
    ]


def test_board_gestures_count_as_commands():
    row = process(device_trial(["SF", "SF", "LF"], grip="POWER"))[0][0]
    assert (row["commands"], row["nav_commands"], row["confirm_commands"]) == (3, 2, 1)


def test_rejected_board_gestures_are_not_commands():
    row = process(device_trial(["INVALID", "LF"], grip="LATERAL"))[0][0]
    assert row["commands"] == 1


def test_board_navigation_back_to_the_top_is_not_first_option_acceptance():
    row = process(device_trial(["SF", "SE", "LF"], grip="LATERAL"))[0][0]
    assert row["first_option_accepted"] is False


def test_confirmed_menu_comes_from_the_controller_that_confirmed_it():
    # The idle keyboard controller logs its own menus, numbered from another database.
    records = [
        rec(0, "trial_start", {"trial": 1, "target_grip": "PINCH", "practice": False, "controller": "firmware"}),
        menu(2, 5, ["POWER"], controller="keyboard"),
        menu(3, 5, ["PINCH", "LATERAL"], controller="firmware"),
        rec(4, "emg", {"event": "LF", "source": "device", "controller": "firmware"}),
        rec(4, "confirmed", {"menu_id": 5, "grip": "PINCH", "controller": "firmware"}),
        rec(9, "trial_end", {"trial": 1, "controller": "firmware"}, trial=None),
    ]
    row = process(records)[0][0]
    assert row["menu_len"] == 2
    assert row["selection_time_s"] == pytest.approx(1.0)
    assert row["first_option_accepted"] is True


def test_revoked_selection_reports_its_last_status():
    records = device_trial(["LF"], grip="LATERAL")
    records[-2]["data"]["interaction_id"] = "i1"
    for ts, status in ((6, "accepted"), (7, "cancelled")):
        records.insert(-1, rec(ts, "preference_update", {"selection": {
            "interaction_id": "i1", "grip": "LATERAL", "from_full_menu": 0, "compatible": 1, "status": status}}))
    assert process(records)[0][0]["selection_status"] == "cancelled"


def test_menu_already_on_screen_starts_the_clock_at_trial_start():
    records = [
        rec(0, "vision", {"state": "LOCKED"}, trial=None),
        menu(1, 1, ["LATERAL", "POWER"]),
        rec(5, "trial_start", {"trial": 1, "target_grip": "LATERAL", "practice": False}),
        rec(8, "key_down", {"key": "a"}),
        rec(8, "confirmed", {"menu_id": 1, "grip": "LATERAL"}),
        rec(9, "trial_end", {"trial": 1}, trial=None),
    ]
    row = process(records)[0][0]
    assert row["status"] == "valid"
    assert row["commands"] == 1
    assert row["selection_time_s"] == pytest.approx(3.0)
    assert row["t_lock_s"] == 0.0


@pytest.mark.parametrize("cleared_by", ["menu_cleared", "vision_resumed"])
def test_menu_cleared_before_the_trial_does_not_carry_over(cleared_by):
    records = [
        menu(1, 1, ["LATERAL"]),
        rec(2, cleared_by, {}, trial=None),
        rec(5, "trial_start", {"trial": 1, "practice": False}),
        rec(9, "trial_end", {"trial": 1}, trial=None),
    ]
    assert process(records)[0][0]["status"] == "no_lock"


def test_target_missing_from_the_menu_counts_as_not_first():
    records = run_trial(0, 1)
    for number in (2, 3, 4):
        records += run_trial(20 * number, number, items=("POWER", "PINCH"), grip="POWER")
    frame = aggregate_trials(process(records)[0])
    assert frame.iloc[0]["target_in_first_option_rate"] == pytest.approx(0.25)


def test_free_trials_do_not_count_towards_target_first_rate():
    records = run_trial(0, 1) + run_trial(20, 2, target=None)
    frame = aggregate_trials(process(records)[0])
    assert frame.iloc[0]["target_in_first_option_rate"] == 1.0


def rest_window(t0, number, gestures, *, armed=True, controller="firmware"):
    flags = {"rest": number, "controller": controller, "emg_armed": armed}
    return [
        rec(t0, "rest_start", flags, trial=None, rest=number),
        *[rec(t0 + 5 + i, "emg", {"event": "SF", "source": "device", "controller": controller}, trial=None, rest=number)
          for i in range(gestures)],
        rec(t0 + 60, "rest_end", {**flags, "duration_s": 60.0}, trial=None, rest=None),
    ]


def test_quiet_rest_on_an_armed_board_is_zero_false_activations():
    _, rests = process(rest_window(0, 1, 0))
    assert rests[0]["false_activations_per_min"] == 0.0


def test_quiet_rest_on_an_unarmed_board_is_not_a_measurement():
    _, rests = process(rest_window(0, 1, 0, armed=False))
    assert rests[0]["false_activations_per_min"] is None


def test_rest_window_is_not_measured_when_the_board_drops_out():
    records = rest_window(0, 1, 2)
    records.insert(3, rec(20, "controller_changed", {"selected": "keyboard", "controller": "keyboard"}, trial=None, rest=1))
    _, rests = process(records)
    assert rests[0]["false_activations_per_min"] is None


def test_false_activation_rate_reaches_the_summary_and_dashboard_results(tmp_path):
    records = run_trial(0, 1) + rest_window(100, 1, 0) + rest_window(200, 2, 3)
    out = tmp_path / "out"
    run_pipeline(write_log(tmp_path / "in", records), out)
    summary = pd.read_csv(out / "participant_condition.csv")
    assert summary.iloc[0]["false_activations_per_min"] == pytest.approx(1.5)
    results = json.loads((out / "results.json").read_text(encoding="utf-8"))
    metric = results["conditions"]["C3_ADAPTIVE"]["metrics"]["false_activations_per_min"]
    assert metric["mean"] == pytest.approx(1.5)


def test_condition_order_uses_real_time_because_ts_resets_on_reboot():
    first = run_trial(90000, 1, condition="C1_MANUAL", session="day1")
    second = run_trial(100, 1, condition="C2_STATIC", session="day2")
    for record in first:
        record["wall"] = 1_000_000 + record["ts"]
    for record in second:
        record["wall"] = 2_000_000 + record["ts"]
    trials, _ = process(first + second)
    assert {r["condition"]: r["order_position"] for r in trials} == {"C1_MANUAL": 1, "C2_STATIC": 2}


def test_abort_written_in_the_trial_notes_excludes_the_trial():
    row = process(run_trial(0, 1, notes="Aborted, participant dropped the mug"))[0][0]
    assert row["status"] == "aborted"
    assert row["analysis_eligible"] is False


def write_questionnaire(path, participant):
    from cavia.eval.questionnaires import CONFIDENCE_ITEMS, CONTROL_ITEMS, SUS_ITEMS, TLX_ITEMS
    row = {"participant": participant, "condition": "c3_adaptive"}
    row |= dict.fromkeys(TLX_ITEMS, 50) | dict.fromkeys(SUS_ITEMS, 4) | dict.fromkeys(CONTROL_ITEMS + CONFIDENCE_ITEMS, 6)
    pd.DataFrame([row]).to_csv(path, index=False)
    return path


def test_questionnaire_ids_match_logs_regardless_of_case(tmp_path):
    answers = write_questionnaire(tmp_path / "q.csv", "p01")
    run_pipeline(write_log(tmp_path / "in", run_trial(0, 1)), tmp_path / "out", answers)
    summary = pd.read_csv(tmp_path / "out" / "participant_condition.csv")
    assert summary.iloc[0]["control_score"] == 6


def test_questionnaire_without_matching_trials_is_reported(tmp_path):
    answers = write_questionnaire(tmp_path / "q.csv", "P09")
    result = run_pipeline(write_log(tmp_path / "in", run_trial(0, 1)), tmp_path / "out", answers)
    assert any("P09/C3_ADAPTIVE" in issue for issue in result["quality"]["questionnaire_issues"])


def test_lock_from_before_home_does_not_give_the_next_trial_a_zero_lock_time():
    records = run_trial(0, 1) + [rec(9, "vision_resumed", {}, trial=None)] + run_trial(20, 2)
    assert process(records)[0][1]["t_lock_s"] == pytest.approx(1.0)


def test_results_hold_the_per_participant_and_adaptation_series(tmp_path):
    records = [*run_trial(0, 1, condition="C2_STATIC"), *run_trial(20, 2), *run_trial(40, 3)]
    records[-2]["ts"] += 2          # the second adaptive trial takes 4 s instead of 2 s
    result = run_pipeline(write_log(tmp_path / "in", records), tmp_path / "out", figures=False)
    assert result["figures"] == [] and not (tmp_path / "out" / "figures").exists()
    assert result["results"]["participants"] == [
        {"participant": "P01", "condition": "C2_STATIC", "commands": 1.0, "selection_time_s": 2.0},
        {"participant": "P01", "condition": "C3_ADAPTIVE", "commands": 1.0, "selection_time_s": 3.0}]
    assert result["results"]["adaptation"] == [
        {"trial_index": 1, "n": 1, "commands": 1.0, "selection_time_s": 2.0},
        {"trial_index": 2, "n": 1, "commands": 1.0, "selection_time_s": 4.0}]


def test_menu_used_up_by_the_previous_trial_does_not_start_the_clock():
    # Still in the old Full Menu at Start trial: going home and locking again is not selection time.
    records = [
        *run_trial(0, 1),
        rec(10, "trial_start", {"trial": 2, "target_grip": "POWER", "practice": False}, trial=2),
        rec(11, "key_down", {"key": "e"}, trial=2),
        rec(11, "vision_resumed", {}, trial=2),
        rec(14, "vision", {"state": "LOCKED"}, trial=2),
        menu(15, 2, ["POWER"]),
        rec(16, "key_down", {"key": "a"}, trial=2),
        rec(16, "confirmed", {"menu_id": 2, "grip": "POWER"}, trial=2),
        rec(18, "trial_end", {"trial": 2}, trial=None),
    ]
    row = process(records)[0][1]
    assert row["selection_time_s"] == pytest.approx(1.0)
    assert row["commands"] == 1


def test_choosing_again_from_the_previous_trials_menu_is_a_valid_trial():
    records = [
        *run_trial(0, 1),
        rec(10, "trial_start", {"trial": 2, "target_grip": "POWER", "practice": False}, trial=2),
        rec(12, "key_down", {"key": "s"}, trial=2),
        rec(13, "key_down", {"key": "a"}, trial=2),
        rec(13, "confirmed", {"menu_id": 1, "grip": "POWER"}, trial=2),
        rec(18, "trial_end", {"trial": 2}, trial=None),
    ]
    row = process(records)[0][1]
    assert (row["status"], row["commands"]) == ("valid", 2)
    assert row["selection_time_s"] == pytest.approx(3.0)


def quick_trial(t0, number, *, from_full_menu, settled, status="cancelled"):
    """A trial ended 1 s after confirming; its selection is settled (and logged) at `settled`."""
    choice = {"interaction_id": f"i{number}", "grip": "POWER", "from_full_menu": int(from_full_menu),
              "compatible": int(not from_full_menu), "status": status}
    return [
        rec(t0, "trial_start", {"trial": number, "target_grip": "POWER", "practice": False}, trial=number),
        menu(t0 + 1, number, ["PINCH"] if from_full_menu else ["POWER"]),
        rec(t0 + 2, "key_down", {"key": "a"}, trial=number),
        rec(t0 + 2, "confirmed", {"menu_id": number, "interaction_id": f"i{number}", "grip": "POWER"}, trial=number),
        rec(t0 + 3, "trial_end", {"trial": number, "grasp_success": True}, trial=None),
        rec(settled, "preference_update", {"selection": choice}, trial=None),
    ]


def test_choice_settled_after_the_trial_still_belongs_to_it():
    records = [*quick_trial(0, 1, from_full_menu=True, settled=3.5), *quick_trial(10, 2, from_full_menu=False, settled=14, status="accepted")]
    first, second = process(records)[0]
    assert (first["from_full_menu"], first["compatible"]) == (True, False)
    assert (second["from_full_menu"], second["compatible"], second["selection_status"]) == (False, True, "accepted")


def test_leaving_the_grip_after_the_trial_is_not_a_user_cancellation():
    trials, _ = process(quick_trial(0, 1, from_full_menu=False, settled=3.5))
    assert trials[0]["selection_status"] is None
    assert aggregate_trials(trials).iloc[0]["cancellations"] == 0


def test_a_late_update_is_never_credited_to_the_next_trial():
    # Trial 1's choice is settled during trial 2, whose own choice is never settled in the log.
    records = [*quick_trial(0, 1, from_full_menu=True, settled=11.5), *quick_trial(10, 2, from_full_menu=False, settled=14)[:-1]]
    first, second = process(records)[0]
    assert first["from_full_menu"] is True
    assert (second["from_full_menu"], second["compatible"], second["selection_status"]) == (None, None, None)


def manual_trial(t0=0, number=1):
    def r(ts, kind, data):
        return rec(t0 + ts, kind, data, trial=number, condition="C1_MANUAL")
    shown = r(0.5, "menu", {"decision": {"menu_id": number, "policy": "FULL_MENU", "items": [], "compatible": [],
                                         "full_menu": ["POWER", "PINCH", "TRIPOD", "LATERAL"]}})
    return [
        r(0, "vision", {"state": "LOCKED"}), shown,
        r(1, "trial_start", {"trial": number, "target_grip": "PINCH", "practice": False}),
        r(2, "key_down", {"key": "s"}), r(3, "key_down", {"key": "a"}),
        r(3, "confirmed", {"menu_id": number, "interaction_id": f"m{number}", "grip": "PINCH"}),
        r(4, "preference_update", {"selection": {"interaction_id": f"m{number}", "grip": "PINCH", "from_full_menu": 1,
                                                 "compatible": 0, "status": "accepted"}}),
        r(5, "trial_end", {"trial": number, "grasp_success": True}),
    ]


def test_manual_trials_have_no_suggestion_metrics():
    row = process(manual_trial())[0][0]
    assert (row["status"], row["commands"], row["selection_time_s"], row["incorrect"]) == ("valid", 2, 2.0, False)
    for metric in ("override", "compatible", "first_option_accepted", "target_in_menu", "target_first", "t_lock_s"):
        assert row[metric] is None, metric
    assert row["menu_len"] == 4 and row["from_full_menu"] is True


def test_pipeline_compares_manual_with_adaptive(tmp_path):
    records = [*manual_trial(0, 1), *manual_trial(20, 2), *run_trial(40, 3), *run_trial(60, 4)]
    results = run_pipeline(write_log(tmp_path / "in", records), tmp_path / "out", figures=False)["results"]
    manual = results["conditions"]["C1_MANUAL"]["metrics"]
    assert manual["commands"]["mean"] == 2.0
    assert manual["override_rate"]["mean"] is None and manual["first_option_acceptance_rate"]["mean"] is None
    assert [p["condition"] for p in results["participants"]] == ["C1_MANUAL", "C3_ADAPTIVE"]


@pytest.fixture(scope="module")
def drawn(tmp_path_factory):
    """The finished figures of a small study with Manual and Adaptive trials."""
    from cavia.eval import figures

    folder = tmp_path_factory.mktemp("figures")
    kept, save = {}, figures._save

    def keep(fig, out, name):
        save(fig, out, name)
        kept[name] = fig

    records = [*manual_trial(0, 1), *manual_trial(20, 2), *run_trial(40, 3), *run_trial(60, 4)]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(figures, "_save", keep)
        run_pipeline(write_log(folder / "in", records), folder / "out")
    return kept


@pytest.mark.parametrize("name", ["F3_error_acceptance", "F6_policy_share", "F8_menu_overrides"])
def test_figure_text_never_covers_the_bars(drawn, name):
    ax = drawn[name].axes[0]
    boxes = [ax.get_legend().get_window_extent(), *(text.get_window_extent() for text in ax.texts)]
    assert ax.patches and not any(box.overlaps(bar.get_window_extent())
                                  for box in boxes for bar in ax.patches if bar.get_height() > 0)
    assert not any(box.overlaps(ax.get_window_extent()) for box in boxes)


def test_full_menu_figure_leaves_manual_out(drawn):
    # Manual has only the Full Menu, so its 100% would read as rejected suggestions.
    ax = drawn["F8_menu_overrides"].axes[0]
    assert [label.get_text().split("\n")[0] for label in ax.get_xticklabels()] == ["Static", "Adaptive"]
    assert "Manual" in ax.get_xlabel()


def test_blank_spreadsheet_rows_are_not_participants(tmp_path):
    from cavia.eval.questionnaires import load_and_score_questionnaires

    path = write_questionnaire(tmp_path / "q.csv", "P01")
    columns = path.read_text().splitlines()[0].count(",")
    path.write_text(path.read_text().rstrip("\n") + "\n" + "," * columns + "\n")
    scored, issues = load_and_score_questionnaires(path)
    assert list(scored["participant"]) == ["P01"] and issues == []


def test_manual_trial_without_a_grip_is_not_blamed_on_the_camera():
    # The hand was still in the last grip, so no new menu came up during the trial.
    def r(ts, kind, data):
        return rec(ts, kind, data, trial=1, condition="C1_MANUAL")
    row = process([r(0, "trial_start", {"trial": 1, "target_grip": "POWER", "practice": False}),
                   r(1, "key_down", {"key": "a"}),
                   r(5, "trial_end", {"trial": 1, "grasp_success": True})])[0][0]
    assert row["status"] == "no_confirm"


def test_manual_trial_counts_everything_before_a_back():
    # In C1 the leftover Full Menu is the menu: going Back in a later trial must not restart the count.
    def r(ts, kind, data, trial):
        return rec(ts, kind, data, trial=trial, condition="C1_MANUAL")

    def one(t, number, shown, after_back):
        full = {"policy": "FULL_MENU", "items": []}
        opened = [r(t - 1, "menu", {"menu_id": shown, **full}, None)] if number == 1 else []
        return opened + [
            r(t, "trial_start", {"trial": number, "target_grip": "LATERAL", "practice": False}, number),
            r(t + 1, "key_down", {"key": "s"}, number), r(t + 2, "key_down", {"key": "e"}, number),
            r(t + 2, "menu", {"menu_id": after_back, **full}, number),
            r(t + 3, "key_down", {"key": "w"}, number), r(t + 4, "key_down", {"key": "a"}, number),
            r(t + 4, "confirmed", {"menu_id": after_back, "grip": "LATERAL"}, number),
            r(t + 6, "trial_end", {"trial": number, "grasp_success": True}, None)]

    rows, _ = process(one(1, 1, 1, 2) + one(11, 2, 2, 3))
    assert [(row["commands"], row["selection_time_s"]) for row in rows] == [(4, 4.0), (4, 4.0)]


def test_copied_log_is_not_counted_twice(tmp_path):
    log = "".join(json.dumps(r) + "\n" for r in basic_trial())
    (tmp_path / "s1.jsonl").write_text(log, encoding="utf-8")
    (tmp_path / "backup").mkdir()
    (tmp_path / "backup" / "copy of s1.jsonl").write_text(log, encoding="utf-8")
    records, report = load_sessions(tmp_path)
    rows, _ = process(records)
    assert [(row["status"], row["commands"]) for row in rows] == [("valid", 2)]
    assert report["duplicate_records"] == len(basic_trial())
    assert any("copy" in warning for warning in report["warnings"])


def test_results_do_not_claim_that_only_adaptive_is_supported(tmp_path):
    (tmp_path / "s1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in basic_trial()), encoding="utf-8")
    results = run_pipeline(tmp_path, tmp_path / "out", figures=False)["results"]
    assert not any("C3_ADAPTIVE only" in caveat for caveat in results["caveats"])


def test_effect_size_sign_follows_the_ranks_not_one_outlier():
    # Adaptive is faster for 9 of 10 participants; one very slow trial set must not flip the sign.
    rows = []
    for i in range(10):
        c3 = 30.0 if i == 9 else 2.0 + i * 0.01
        for condition, value in (("C1_MANUAL", 5.0 + i * 0.1), ("C2_STATIC", 4.0 + i * 0.05), ("C3_ADAPTIVE", c3)):
            rows.append({"participant": f"P{i}", "condition": condition, "commands_mean": value,
                         "selection_time_s_mean": value, "incorrect_rate": 0.0})
    pairs = run_statistics(pd.DataFrame(rows))["primary_metrics"]["selection_time_s_mean"]["posthoc"]
    pair = next(p for p in pairs if p["comparison"] == "C3_ADAPTIVE vs C2_STATIC")
    assert pair["median_difference_a_minus_b"] < 0 and pair["effect_r"] < 0


def test_changing_one_wrong_grip_for_another_is_not_a_correction():
    records = basic_trial()[:4] + [
        rec(3.0, "key_down", {"key": "a"}), rec(3.0, "confirmed", {"menu_id": 1, "grip": "POWER"}),
        rec(3.5, "key_down", {"key": "e"}),
        rec(4.0, "key_down", {"key": "a"}), rec(4.0, "confirmed", {"menu_id": 1, "grip": "PINCH"}),
        rec(5.0, "trial_end", {"trial": 1, "grasp_success": False}, trial=None)]
    row = process(records)[0][0]
    assert (row["target_grip"], row["corrected"]) == ("TRIPOD", False)
