"""Trial segmentation and all per-trial metrics defined in the CAVIA evaluation brief."""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

CONDITIONS = ["C1_MANUAL", "C2_STATIC", "C3_ADAPTIVE"]
GESTURE_KEYS = {"w", "s", "a", "d", "e"}
EVENT_KEYS = {"SE": "w", "SF": "s", "LF": "a", "LE": "d", "HE": "e"}   # same gestures, logged by the board
MENU_REMOVED = {"menu_cleared", "vision_resumed"}
ABORTED = re.compile(r"\babort(?:ed)?\b", re.I)
TECHNICAL_FAULT = re.compile(r"\b(technical fault|camera dropout|camera failure|crash|system failure|runtime failure|device fault)\b", re.I)


def _data(record: dict[str, Any]) -> dict[str, Any]:
    value = record.get("data", {})
    return value if isinstance(value, dict) else {}


def _menu_payload(record: dict[str, Any]) -> dict[str, Any]:
    """Accept the documented flat menu event and current runtime's nested decision event."""
    data = _data(record)
    decision = data.get("decision")
    if isinstance(decision, dict):
        proposal = decision.get("proposal")
        if isinstance(proposal, dict):
            merged = dict(proposal)
            for key in ("compatible", "ranking_source", "region_evidence_n", "reason", "requested_region", "user"):
                if key in decision and key not in merged:
                    merged[key] = decision[key]
            return merged
        return decision
    return data


def _menu_id(payload: dict[str, Any]) -> Any:
    return payload.get("menu_id", payload.get("id"))


def _selection_payload(record: dict[str, Any]) -> dict[str, Any]:
    data = _data(record)
    selection = data.get("selection")
    return selection if isinstance(selection, dict) else data


def _gesture_key(record: dict[str, Any]) -> str | None:
    """Gesture as its key, from the keyboard (`key_down`) or the board (`emg`); None for anything else."""
    data = _data(record)
    if record.get("type") == "key_down":
        key = str(data.get("key", "")).lower()
        return key if key in GESTURE_KEYS else None
    if record.get("type") == "emg":
        return EVENT_KEYS.get(str(data.get("event", "")).upper())
    return None


def _had_menu(menus: list[tuple], ts: float, controller: Any) -> bool:
    return any(menu_ts <= ts and menu_controller == controller for menu_ts, _, menu_controller in menus)


def _identity(record: dict[str, Any], started: dict[str, Any], meta: dict[str, Any]) -> tuple[str, str]:
    """Participant and condition in force at `record`: the last session_start, else the record itself."""
    participant = started.get("participant") or record.get("user") or meta.get("participant") or "unknown"
    condition = started.get("condition") or record.get("condition") or meta.get("condition") or "UNKNOWN"
    participant = str(participant).strip()
    return participant if participant == "unknown" else participant.upper(), str(condition).strip()


def _is_aborted(records: list[dict[str, Any]]) -> bool:
    for record in records:
        data = _data(record)
        if record.get("type") == "note":
            message = str(data.get("message", ""))
            if re.search(r"\b(abort(?:ed)?|technical fault|camera dropout|crash|system failure)\b", message, re.I):
                return True
        if record.get("type") in {"trial_abort", "aborted"}:
            return True
        if record.get("type") == "trial_end" and (data.get("aborted") is True or ABORTED.search(str(data.get("notes") or ""))):
            return True
    return False


def _has_technical_fault(records: list[dict[str, Any]]) -> tuple[bool, str]:
    reasons = []
    for record in records:
        if record.get("type") == "note":
            message = str(_data(record).get("message", ""))
            if TECHNICAL_FAULT.search(message):
                reasons.append(message.strip()[:200])
        end_notes = _data(record).get("notes")
        if end_notes and TECHNICAL_FAULT.search(str(end_notes)):
            reasons.append(str(end_notes).strip()[:200])
    return bool(reasons), "; ".join(dict.fromkeys(reasons))


def _wall(record: dict[str, Any]) -> float:
    wall = record.get("wall")
    return float(wall) if isinstance(wall, (int, float)) else record["ts"]


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "yes", "1"}:
            return True
        if normalized in {"false", "no", "0"}:
            return False
    return None


def segment_trials(records: list[dict[str, Any]], metadata: dict[str, dict[str, Any]], time_cap_s: float = 60.0) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return all trial rows and rest-window rows. Source records are never changed."""
    by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        session = str(record.get("session") or record.get("_source_file") or "unknown")
        by_session[session].append(record)
    trials: list[dict[str, Any]] = []
    started_at: list[float] = []   # wall time of each trial, for the condition order
    rests: list[dict[str, Any]] = []

    for session, session_records in by_session.items():
        session_records.sort(key=lambda r: (r["ts"], r.get("_line", 0)))
        settled = [_selection_payload(r) for r in session_records if r.get("type") == "preference_update"]
        meta = metadata.get(session, {})
        started: dict[str, Any] = {}               # data of the latest session_start
        on_screen: dict[Any, dict[str, Any]] = {}  # controller -> its menu that is still showing, and whether it was confirmed
        vision_locked = False
        active: dict[str, Any] | None = None

        def finish_trial(end_record: dict[str, Any] | None, forced_aborted: bool = False) -> None:
            nonlocal active
            if active is None:
                return
            tr_records = active["records"]
            start_record = active["start"]
            start_data = _data(start_record)
            participant, condition = active["identity"]
            end_data = _data(end_record) if end_record else {}
            t_start = start_record["ts"]
            t_end = end_record["ts"] if end_record else None
            end_ts = float(t_end) if t_end is not None else None
            in_trial = [r for r in tr_records if r["ts"] >= t_start and (end_ts is None or r["ts"] <= end_ts)]
            menus = []
            confirmations = []
            for r in in_trial:
                if r.get("type") == "menu":
                    menus.append((r["ts"], _menu_payload(r), _data(r).get("controller")))
                elif r.get("type") == "confirmed":
                    confirmations.append(r)
            # A menu already showing at Start trial counts from the start of the trial. One the
            # previous trial used up counts only if this trial chooses from it again. In C1 it always counts:
            # there is no new camera menu to wait for, so the user starts from it even after going Back.
            chosen = _data(confirmations[0]) if confirmations else {}
            showing = [(_menu_payload(m["record"]), _data(m["record"]).get("controller"), m["used"]) for m in active["on_screen"]]
            menus = [(t_start, payload, controller) for payload, controller, used in showing
                     if not used or condition == "C1_MANUAL" or (_menu_id(payload), controller) == (chosen.get("menu_id"), chosen.get("controller"))] + menus
            confirmations = [r for r in confirmations
                             if _had_menu(menus, r["ts"], _data(r).get("controller"))]
            first_confirm = confirmations[0] if confirmations else None
            if first_confirm is not None:
                # Both controllers log menus, with separate numbering; keep the one that confirmed.
                controller = _data(first_confirm).get("controller")
                menus = [m for m in menus if m[2] == controller]
            first_menu = menus[0] if menus else None
            locked = next((r for r in in_trial if r.get("type") == "vision" and str(_data(r).get("state", "")).upper() == "LOCKED" and r["ts"] >= t_start), None)

            if forced_aborted or _is_aborted(in_trial) or end_record is None:
                status = "aborted"
            elif first_confirm is not None and first_menu is not None:
                status = "valid"
            elif locked is None and first_menu is None and condition != "C1_MANUAL":
                status = "no_lock"
            else:
                status = "no_confirm"

            t_menu = first_menu[0] if first_menu else None
            t_confirm = first_confirm["ts"] if first_confirm else None
            selection_time = max(0.0, t_confirm - t_menu) if t_menu is not None and t_confirm is not None else None
            task_time = max(0.0, end_ts - t_start) if end_ts is not None else None
            # Manual cycling has no camera step, so there is no lock to time.
            lock_time = None if condition == "C1_MANUAL" else 0.0 if active["locked"] else max(0.0, locked["ts"] - t_start) if locked else None

            confirm_data = _data(first_confirm) if first_confirm else {}
            first_menu_id = confirm_data.get("menu_id")
            confirmed_menu = None
            if first_confirm:
                confirmed_menu = next((payload for _, payload, _ in menus if _menu_id(payload) == first_menu_id), None)
            menu_payload = confirmed_menu or {}
            items = menu_payload.get("items") if isinstance(menu_payload.get("items"), list) else []
            items = [str(x).upper() for x in items]
            policy = menu_payload.get("policy")
            confidence = menu_payload.get("confidence") if isinstance(menu_payload.get("confidence"), dict) else {}
            context = menu_payload.get("context") if isinstance(menu_payload.get("context"), dict) else {}

            keys = []
            if t_menu is not None and t_confirm is not None:
                keys = [key for r in in_trial if t_menu < r["ts"] <= t_confirm and (key := _gesture_key(r))]
            commands = len(keys) if status == "valid" else None
            nav_commands = sum(k in {"w", "s"} for k in keys) if status == "valid" else None
            full_opens = sum(k == "d" for k in keys) if status == "valid" else None
            backs = sum(k == "e" for k in keys) if status == "valid" else None
            confirms = sum(k == "a" for k in keys) if status == "valid" else None

            target = start_data.get("target_grip")
            target = str(target).upper() if target not in (None, "") else None
            first_grip = str(confirm_data.get("grip")).upper() if confirm_data.get("grip") not in (None, "") else None
            all_confirms = confirmations
            final_data = _data(all_confirms[-1]) if all_confirms else {}
            final_grip = str(final_data.get("grip")).upper() if final_data.get("grip") not in (None, "") else first_grip
            used_back_to_reselect = False
            if len(all_confirms) > 1:
                first_confirmation_ts = all_confirms[0]["ts"]
                next_confirmation_ts = all_confirms[1]["ts"]
                used_back_to_reselect = any(
                    _gesture_key(r) == "e"
                    and first_confirmation_ts < r["ts"] < next_confirmation_ts
                    for r in in_trial
                )
            corrected = (len(all_confirms) > 1 and used_back_to_reselect and target is not None
                         and first_grip != target and final_grip == target)
            incorrect = (first_grip != target) if target is not None and status == "valid" else None

            navigation_before_confirm = any(k in {"w", "s", "d"} for k in keys)
            first_option_accepted = (
                first_grip == items[0] and not navigation_before_confirm
                if status == "valid" and first_grip is not None and items else None
            )
            target_in_menu = target in items if target is not None and items else None
            target_first = items[0] == target if target_in_menu is not None and items else None
            target_rank = items.index(target) + 1 if target is not None and target in items and confirmed_menu else None

            # A choice is settled about 2 s after confirming, or when the grip is left, which can be after
            # the trial has ended: match by interaction ID. The last update wins, as an accepted one can
            # still be cancelled. Updates without an ID are matched by grip, within the trial only.
            interaction_id = confirm_data.get("interaction_id")
            in_time = [_selection_payload(r) for r in in_trial if r.get("type") == "preference_update"]
            own = [u for u in in_time if interaction_id and u.get("interaction_id") == interaction_id]
            unnamed = [u for u in in_time if not u.get("interaction_id")]
            unnamed = [u for u in unnamed if str(u.get("grip", "")).upper() == (first_grip or "")] or unnamed
            late = [u for u in settled if interaction_id and u.get("interaction_id") == interaction_id]
            matching_update = own[-1] if own else late[-1] if late else unnamed[0] if unnamed else None
            from_full_menu = _as_bool(matching_update.get("from_full_menu")) if matching_update else None
            compatible = _as_bool(matching_update.get("compatible")) if matching_update else None
            selection_status = matching_update.get("status") if matching_update else None
            if late and not own and selection_status == "cancelled":
                selection_status = None   # the trial was already over: the user did not back out
            # Without suggestions (always so in C1) there is nothing to fit or to override.
            compatible = compatible if items else None
            override = (first_grip not in items) if first_grip is not None and items else None
            grasp_success = _as_bool(end_data.get("grasp_success")) if end_record else None
            technical_fault, fault_reason = _has_technical_fault(in_trial)
            practice = bool(start_data.get("practice", False))
            analysis_eligible = status == "valid" and not practice and not technical_fault
            if selection_time is not None and selection_time > time_cap_s:
                time_flag = f"over_{time_cap_s:g}s"
            else:
                time_flag = None

            row = {
                "session": session, "participant": participant, "condition": condition,
                "order_position": None, "trial": start_data.get("trial", start_record.get("trial")),
                "task_id": start_data.get("task_id"), "object": start_data.get("object") or context.get("object"),
                "region": start_data.get("region") or context.get("region"), "target_grip": target,
                "practice": practice, "status": status,
                "t_lock_s": lock_time, "selection_time_s": selection_time, "task_time_s": task_time,
                "commands": commands, "nav_commands": nav_commands, "full_opens": full_opens, "backs": backs,
                "confirm_commands": confirms, "policy": policy, "menu_len": len(items or menu_payload.get("full_menu") or []) if confirmed_menu else None,
                "confidence_vision": confidence.get("vision"), "region_evidence_n": menu_payload.get("region_evidence_n", confidence.get("evidence_n")),
                "target_in_menu": target_in_menu, "target_rank": target_rank, "target_first": target_first,
                "confirmed_grip": first_grip, "final_grip": final_grip,
                "incorrect": incorrect, "corrected": bool(corrected),
                "first_option_accepted": first_option_accepted, "from_full_menu": from_full_menu,
                "override": override, "compatible": compatible, "selection_status": selection_status,
                "grasp_success": grasp_success, "technical_fault": technical_fault, "technical_fault_reason": fault_reason,
                "analysis_eligible": analysis_eligible, "selection_time_flag": time_flag,
                "emg_source": None,
            }
            trials.append(row)
            started_at.append(_wall(start_record))
            active = None

        for record in session_records:
            kind = record.get("type")
            data = _data(record)
            if kind == "session_start":
                started = data
            if kind == "trial_start":
                if active is not None:
                    finish_trial(None, forced_aborted=True)
                active = {"start": record, "records": [record], "identity": _identity(record, started, meta),
                          "on_screen": [dict(m) for m in on_screen.values()], "locked": vision_locked}
            elif active is not None:
                active["records"].append(record)
                if kind == "trial_end":
                    finish_trial(record)
            if kind == "menu":
                on_screen[data.get("controller")] = {"record": record, "used": False}
            elif kind == "confirmed" and data.get("controller") in on_screen:
                on_screen[data.get("controller")]["used"] = True
            elif kind in MENU_REMOVED:
                on_screen.pop(data.get("controller"), None)
                if kind == "vision_resumed":
                    vision_locked = False   # detection starts over at HOME
            elif kind == "vision":
                vision_locked = str(data.get("state", "")).upper() == "LOCKED"
        if active is not None:
            finish_trial(None, forced_aborted=True)

        # Rest-window parsing: source logs remain untouched.
        active_rests: dict[str, dict[str, Any]] = {}
        started = {}
        for record in session_records:
            kind = record.get("type")
            data = _data(record)
            rest_id = data.get("rest", record.get("rest"))
            if kind == "session_start":
                started = data
            if kind == "rest_start":
                key = str(rest_id if rest_id is not None else f"start-{record['ts']}")
                active_rests[key] = {"start": record, "records": [record], "identity": _identity(record, started, meta)}
            elif active_rests:
                for item in active_rests.values():
                    if record["ts"] >= item["start"]["ts"]:
                        item["records"].append(record)
            if kind == "rest_end":
                key = str(rest_id if rest_id is not None else f"start-{record['ts']}")
                item = active_rests.pop(key, None)
                if item is None and active_rests:
                    key, item = next(iter(active_rests.items()))
                    active_rests.pop(key, None)
                if item:
                    start = item["start"]
                    duration = data.get("duration_s")
                    if not isinstance(duration, (int, float)) or duration <= 0:
                        duration = record["ts"] - start["ts"]
                    participant, condition = item["identity"]
                    rest_records = item["records"]
                    device_gestures = [
                        r for r in rest_records
                        if _gesture_key(r) is not None
                        and (_data(r).get("source") in {"device", "both"} or r.get("emg_source") == "device")
                    ]
                    # Zero gestures is a result only if the board could have detected one throughout.
                    armed = _data(start).get("emg_armed") is True and data.get("emg_armed") is True
                    dropped_out = any(r.get("type") == "controller_changed" for r in rest_records)
                    source_verified = not dropped_out and (armed or bool(device_gestures))
                    rests.append({
                        "session": session, "participant": participant, "condition": condition,
                        "rest": rest_id, "duration_s": float(duration),
                        "device_gestures": len(device_gestures) if source_verified else None,
                        "false_activations_per_min": len(device_gestures) / float(duration) * 60 if duration and source_verified else None,
                        "source_verified_device": source_verified,
                    })
        # Unclosed rest windows are quality-report entries, not false activation measurements.
        for key, item in active_rests.items():
            participant, condition = item["identity"]
            rests.append({"session": session, "participant": participant, "condition": condition,
                          "rest": key, "duration_s": None, "device_gestures": None,
                          "false_activations_per_min": None, "source_verified_device": False, "incomplete": True})

    # Condition order per participant by first trial. `ts` restarts with the laptop, so use `wall`.
    order_keys = {}
    for row, wall in zip(trials, started_at):
        key = (row["participant"], row["condition"])
        order_keys[key] = min(wall, order_keys.get(key, wall))
    for participant in sorted({r["participant"] for r in trials}):
        ordered = sorted(((ts, cond) for (p, cond), ts in order_keys.items() if p == participant), key=lambda x: x[0])
        positions = {cond: i + 1 for i, (_, cond) in enumerate(ordered)}
        for row in trials:
            if row["participant"] == participant:
                row["order_position"] = positions.get(row["condition"])
    return trials, rests