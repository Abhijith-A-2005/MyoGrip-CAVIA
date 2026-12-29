# Interface Contracts

Every message crossing a module boundary uses these shapes. Python implementations live in
`src/cavia/core/contracts.py`. Change this doc and the code in the same commit.

All timestamps are `ts`: float seconds from `time.monotonic()` on the laptop, plus `wall`: Unix time,
on logged records only.

## 1. Enumerations

```text
Grip         OPEN=0  POWER=1  PINCH=2  TRIPOD=3  LATERAL=4        (ids are wire values; never renumber)
VisionState  NO_OBJECT | SEARCHING | LOCKED | LOST
EmgEvent     SF | SE | LF | LE | HE | REST | INVALID               (discrete, menu mode)
Activity     REST | FLEX_ACTIVE | EXT_ACTIVE | INVALID              (continuous, actuation mode)
FsmState     HOME | ADAPTIVE | FULL | CLOSING | HOLDING | OPENING
MenuPolicy   FULL_COMPATIBLE | TOP_TWO | ONE_CONFIRM | FULL_MENU
Condition    C1_MANUAL | C2_STATIC | C3_ADAPTIVE
```

## 2. VisionResult (vision → bus)

Published once per processed frame.

```json
{
  "ts": 1234.567, "frame_seq": 812,
  "state": "LOCKED",
  "object": "cup", "region": "handle",
  "region_confidence": 0.87,
  "det_conf": 0.91, "reticle_score": 0.64, "stability": 0.88,
  "stable": true
}
```

`object`/`region` are `null` when `state == NO_OBJECT`.

## 3. MenuProposal (CAVIA → bus → bridge → NPG)

In live keyboard simulation, a fresh stable LOCKED result creates a menu.
Before LF confirmation, valid new object/region locks and confidence policy-band
changes can update it.

Tracking loss retains the last menu, context and selection. An unknown region
of the same object retains its previous known-region menu.

LF confirmation freezes the displayed context and pauses detection until HOME,
including time spent in Full Menu after HE. HOME clears the menu and starts
a fresh detection cycle.

The reference FSM still loads menus only at HOME. The live simulator adapter
reloads only unconfirmed, zero-progress menus. Firmware integration is separate.

MenuProposal construction rejects an empty full_menu, mismatched scores/items,
OPEN in the selectable grips, or duplicated grips. items may be empty for the
FULL_MENU policy.

```json
{
  "ts": 1235.010, "menu_id": 17,
  "condition": "C3_ADAPTIVE",
  "context": {"object": "cup", "region": "handle", "region_confidence": 0.87},
  "policy": "TOP_TWO",
  "items": ["LATERAL", "PINCH"],
  "scores": [0.71, 0.29],
  "confidence": {"vision": 0.87, "evidence_n": 6, "top_share": 0.71, "margin": 0.42},
  "full_menu": ["POWER", "PINCH", "TRIPOD", "LATERAL"]
}
```

`full_menu` = all calibrated grips except OPEN, in fixed order.

## 4. EMG input (source → FSM)

```json
{"ts": 1236.2, "source": "keyboard", "event": "SF"}
{"ts": 1240.9, "source": "device",   "activity": "FLEX_ACTIVE"}
```

`source ∈ {device, keyboard, replay}`. Exactly one of `event` / `activity`.

## 5. FsmStatus (NPG or Python FSM → bus)

Published on every state change and at ≥10 Hz during actuation.

```json
{
  "ts": 1241.0, "menu_id": 17,
  "state": "CLOSING",
  "menu_kind": "ADAPTIVE",
  "selected_index": 0, "selected_grip": "LATERAL",
  "active_grip": "LATERAL", "grip_progress": 0.43,
  "wait_release": false,
  "last_event": "LF"
}
```

## 6. Log record (everything → JSONL)

One file per session: `data/arbitration/sessions/<session_id>.jsonl`. One record per line:

```json
{"wall": 1760864400.12, "ts": 1235.010, "session": "20261020-141500-ab12cd34", "user": "P01",
 "condition": "C3_ADAPTIVE", "trial": 12, "rest": null, "type": "menu", "data": { ...MenuProposal... }}
```

`trial` is the running trial's number and `rest` the running rest window's number, otherwise `null`.

`type ∈ {session_start, trial_start, vision, menu, emg, fsm, preference_update, trial_end, rest_start,
rest_end, note}` (the live runtime adds more, e.g. `key_down`, `confirmed`, `state`).
`trial_start.data` holds `{"trial", "task_id", "object", "region", "target_grip", "practice"}` (the
instructed task; the four task fields are `null` for a free trial without a task);
`trial_end.data` holds `{"trial", "grasp_success": bool, "notes": str}` (experimenter-marked).
`rest_start.data` holds `{"rest"}` and `rest_end.data` `{"rest", "duration_s"}`: an instructed rest with
the hand relaxed, for counting false activations. A rest never overlaps a trial. With the board, both also
hold `emg_armed`: whether it could detect gestures at that moment. A quiet rest counts as zero false
activations only when it is true at both ends.
`confirmed.data.interaction_id` identifies the selection (`null` when the board selection is not learned), and
`preference_update.data.selection` is the stored selection, from the keyboard and the board alike. The last
update for an `interaction_id` wins, since an accepted selection can still be cancelled. It can be logged after
`trial_end`, so match it by `interaction_id`; a cancellation after `trial_end` is not the user backing out.
Gestures are logged as `key_down` from the keyboard and as `emg` from the board. Both controllers write to one
file and number menus separately, so match `menu_id` together with `data.controller`.

Vision records may be decimated to state changes only to keep logs small.

## 7. Laptop ↔ NPG BLE protocol (DRAFT, firmware owner to finalize)

Existing service `4fafc201-1fb5-459e-8fcc-c5c9c331914b`:
- Data characteristic (notify): raw 3-channel EMG, 25 samples × 7 bytes. Unchanged.
- Control characteristic (read/write/notify): ASCII commands, **< 20 bytes**.

Proposed additions on the control characteristic:

| Direction | Command | Meaning |
|---|---|---|
| laptop → NPG | `MENU <id> <g0>[,<g1>...]` | load adaptive menu, grip ids from §1, e.g. `MENU 17 4,2` |
| laptop → NPG | `FULL <g0>,<g1>,...` | set full-menu contents (sent once at session start) |
| laptop → NPG | `HOME` | experimenter abort: if a grip is active, controlled opening to 0.0 first, then HOME (D17) |
| NPG → laptop | `EV <event>` | discrete event detected, e.g. `EV SF` |
| NPG → laptop | `ST <state> <sel> <grip> <prog%>` | FSM status, e.g. `ST CLOSING 0 4 43` |

`ST` notifications on state change and every 100 ms during actuation.

## 8. Live keyboard integration transport

`python -m cavia --user 1` starts vision in a child process and the arbitration
keyboard simulator in the parent. SQLite and FSM operations remain on the
simulator thread.

### Vision results

The launcher supplies CAVIA_RESULT_PORT. Vision sends tracker output through
a nonblocking localhost UDP socket, adding:

- ts: monotonic emission timestamp.
- generation: non-negative integer identifying the detection generation.

Existing fields remain state, object, region, region_confidence and stable.
region_confidence maps to ArbitrationInput.vision_confidence.

For the dashboard (§9) each result also carries: `det_conf`, `reticle_score`, `stability` (the parts
of region_confidence), `source` (`XIAO`/`LAPTOP`), `frame_seq`, and `box` / `region_box`
(`[x1, y1, x2, y2]` normalised 0..1, or null). The boxes are sent only when the frame's detection
matches the reported object/region; `region_box` comes from `regions.region_rect`, which mirrors the
class-specific zone rules. The arbitration runtime ignores these fields.
A null region maps to unknown.

The receiver rejects malformed, out-of-order, pre-HOME and wrong-generation
results. No vision result is accepted while paused.

Before the first lock, no actionable menu is shown. After a lock, LOST,
SEARCHING, NO_OBJECT, timeout and process exit retain the last menu and selection.
The status identifies it as LAST LOCK; deliberate confirmation remains available.

An unknown region on the same object does not erase a known region. A valid
new region or different object lock may replace it before confirmation.
Confidence policy-band changes may also update an unconfirmed menu.

The current interface identifies object classes, not physical object instances.
Distinguishing two cups by identity requires a future vision tracking ID.

### Camera frames (dashboard only)

When launched by the dashboard server, vision also gets `CAVIA_FRAME_PORT` and sends the raw camera
frame (no drawings) over a localhost TCP connection: `[uint32 length][float64 capture time,
time.monotonic][JPEG]`, at most about 20 fps and at most 2 MB per frame. A single-slot sender keeps
only the newest frame, so a slow server can never delay detection. Frames keep flowing while detection
is paused. Without `CAVIA_FRAME_PORT` nothing is encoded or sent. The server serves them at `/video`.

### Detection control

The launcher sets CAVIA_CONTROL_STDIN=1 and opens the child's stdin as a pipe.
Each command is one JSON line containing paused and generation.

Examples:
{"paused": true, "generation": 1}
{"paused": false, "generation": 2}

A background reader updates the detector's control snapshot.
Actual LF confirmation sends PAUSE immediately.

While paused, vision skips YOLO, contour/region processing and tracker updates.
Camera capture, preview and the loaded model remain available.
An inference already running may finish, but its obsolete output is rejected.

HE from actuation opens to Full Menu. Detection remains paused there.
Reconfirming a grip or fully opening the hand does not resume detection.

HOME clears the menu, sends RESUME and advances the generation.
Vision resets tracking, and the simulator requires fresh matching-generation
results with released keys before loading the next menu.

Without the launcher control environment, standalone vision runs continuously.

### History

Retaining or redisplaying a menu creates no new selection record.
Confirmation refers to the displayed menu snapshot.

Existing simulator preference-acceptance rules remain unchanged:
2 seconds and maximum simulated progress >= 0.2.
grasp_success remains unknown.

## 9. Dashboard protocol (backend ↔ browser)

Server: `src/cavia/server/` (`python -m cavia.server`). Client: `src/dashboard/`. TypeScript mirror:
`src/dashboard/web/src/types/messages.ts`.

Endpoints: `ws://<host>:8000/ws` (state), `http://<host>:8000/video` (MJPEG of the raw camera frame;
the dashboard draws its own overlays; 503 until the first frame, and the stream ends after 5 s without
a new frame), `http://<host>:8000/api/history?user=<id>` (one user's selection history, below),
`http://<host>:8000/api/evaluation` (study results, below), and the
built UI from `src/dashboard/web/dist/`. `system.camera.fps` and `latency_ms`
(capture to server) come from the frame stream when it is flowing; `latency_ms` 0 means not measured.

Every server message is `{"type": "<kind>", "data": {...}}`. On connect the server sends one `snapshot`,
then incremental messages.

| `type` | `data` | When |
|---|---|---|
| `snapshot` | `{vision, menu, fsm, system, session, users, emg_recent: []}` | once per connection |
| `vision` | `VisionResult` (§2) **plus** `source` (`XIAO`/`LAPTOP`), `box`, `region_box`, optional `targeting` | every processed frame |
| `menu` | `MenuProposal` (§3), or `null` to clear both menus | on lock, and on return to HOME |
| `fsm` | `FsmStatus` (§5) **plus** `returning: bool` (HE controlled opening in progress) | every change, ≥10 Hz in actuation |
| `emg` | `EmgInput` (§4) | each discrete event and each activity change |
| `system` | `{camera: {status, mode, source, fps, latency_ms}, vision: {status, model}, hand_link: {status, battery_pct}, emg_source}` | about 1 Hz; camera `mode` is the configured AUTO/XIAO/LAPTOP mode, while `source` is the active camera |
| `session` | `{participant, condition, trial, trial_active, task, practice, rest, rest_active}` | on change |
| `tasks` | `{tasks: [{id, object, region, target_grip}]}` | on connect |
| `users` | `{current, users: [{user, created_at, selections, accepted, last_used}]}` | on connect, add, switch, and after each learned selection |
| `notice` | `{action, ok: false, message}` | a control was rejected (not kept in the snapshot) |

`box` and `region_box` are `[x1, y1, x2, y2]` normalised 0..1 in frame coordinates, or `null`.
Live dashboard results include `targeting` with source-pixel geometry:

```json
{"stage": "object", "frame_size": [640, 480], "center": [320, 240],
 "radius": 221, "cross_half_size": 20}
```

`stage` is `object` (red circle), `settling` (green circle for `STAGE2_DELAY_S`, currently 2 s),
or `region` (red cross). The backend owns the stage and timer; the browser never guesses them from
the committed `LOCKED` result. Object lock publishes region `unknown`, then stable regions can replace
one another within the selected object class before confirmation. Target loss retains the last committed
context, but overlay boxes are drawn only for matching current detections. HOME, camera session change
and stale source frames reset targeting to object selection. This selects classes, not object instances.

The browser fits the complete source frame in the 16:9 panel (side bars for a 4:3 camera), so the circle
is not cropped and source pixels scale equally on both axes. Cross arms use `CROSS_HALF_SIZE`, shared
with the standalone OpenCV window. Inference pauses after LF while preview continues; the reticle is
hidden while paused. Legacy replay/mock messages without `targeting` keep a simple centre cross.
`targeting: null` means no current geometry; malformed geometry is discarded by the feed.

`status` values: `live` / `ok` / `connected`, `degraded`, `stale` / `down` / `disconnected`.

**Ordering rule:** send the `emg` message for a gesture **before** the `fsm` update it causes. The
dashboard tags each gesture with the FSM state it arrived in (menu or actuation).

Browser → server:

```json
{"type": "key", "data": {"key": "a", "down": true}}
{"type": "control", "data": {"action": "start_trial", "task_id": "T1", "practice": false}}
{"type": "control", "data": {"action": "end_trial", "grasp_success": true, "notes": ""}}
{"type": "control", "data": {"action": "start_rest"}}
{"type": "control", "data": {"action": "end_rest"}}
{"type": "control", "data": {"action": "set_session", "participant": "P02", "condition": "C2_STATIC"}}
{"type": "control", "data": {"action": "add_user", "user": "P07"}}
```

`key` messages carry real key-down/up for `w a s d e` only (keyboard EMG mode); the backend applies the
same rules as `keyboard_sim.emg.keyboard.KeyboardEmg`. Control actions become `trial_start` / `trial_end` /
`session_start` records in the session log (§6).

The server drives `LiveSimApp` (§8) on one runtime thread: `menu` is the controller's current
`decision.proposal`, `fsm` is its FSM status, and `emg` events are the gestures that reached the FSM from a
real key press (the controller's own internal calls are not reported). `set_session` is accepted only before a
grip is confirmed (CAVIA Home or an unconfirmed menu, which it clears) with all keys released; the participant
ID selects the preference profile. In `C1_MANUAL` detection is paused and a `FULL_MENU` proposal with no `items`
is loaded at every Home; its context object is `unknown`. `C2_STATIC` always proposes `FULL_COMPATIBLE` in the
default order. Only `C3_ADAPTIVE` selections teach the ranking. With the board, a new condition takes effect
after the board has been Home (HE); until then `start_trial` is rejected. Both
`start_trial` and `set_session` are rejected while the hand is in a grip (closing, holding or opening) and, except
in `C1_MANUAL`, in the Full Menu that follows it, until HE returns to CAVIA Home.
`start_trial` also needs an untouched menu: not an open Full Menu (except in `C1_MANUAL`) or a moved selection. Rejected controls are logged as `control_rejected` and sent to the browser as a `notice`.

Users are preference profiles. A participant ID is upper case: letters, digits, `-` and `_`, up to 24
characters. `users` lists registered profiles (`add_user`, the startup user, and any user switched to with
`set_session`) plus every user found in the selection history, oldest first.
`add_user` registers a profile without switching to it and is rejected for an existing ID.

Tasks come from `config/tasks.json` (or `--tasks PATH`): `{"tasks": [{"id", "object", "region",
"target_grip"}]}`. Each task must name a known object region (`cavia.arbitration.candidates`) and a
calibrated grip. `start_trial` takes an optional `task_id` (omitted or null: a free trial) and `practice`;
`session.task` is the running trial's task. `start_rest` / `end_rest` open and close a rest window; a trial
cannot start during a rest, a rest cannot start during a trial, and the session cannot change during either.

`GET /api/history?user=<id>` reads the preference database through its own read-only connection:

```json
{"user": "P01",
 "summary": {"total": 4, "accepted": 3, "cancelled": 1, "adaptive": 3, "full": 1, "first_option": 2},
 "preferences": [{"object": "cup", "region": "handle", "grip": "LATERAL", "n": 2}],
 "selections": [{"id": "...", "condition": "C3_ADAPTIVE", "time": 1761120000.1, "object": "cup", "region": "handle", "grip": "LATERAL",
                 "menu": "adaptive", "rank": 1, "policy": "TOP_TWO", "items": ["LATERAL", "PINCH"],
                 "ranking_source": "region", "region_confidence": 0.9, "compatible": true,
                 "instructed": false, "status": "accepted", "grasp_success": null}]}
```

`GET /api/evaluation` returns the `results.json` of `python -m cavia.eval`, computed from every log in the
`--log-dir` folder: `conditions` (mean and SD across participants, per metric), `participants` (each one's means
per condition) and `adaptation` (means per Adaptive trial index). It is recomputed when a trial or rest ends, and
writes no files. Questionnaire scores come from `questionnaires.csv` in the same folder (columns as in
`docs/questionnaires_template.csv`), read again when it changes. Problems in it are listed in
`quality.questionnaire_issues`; an unreadable file or duplicate rows leave out the scores, never the trials. It needs the `eval` packages; without them it answers 503 and the rest of the dashboard still runs.

`GET /api/questionnaires` returns `{entries: [{participant, condition}], participants, default_participant}`: who
has a saved questionnaire and the participant IDs seen in the session logs. `POST /api/questionnaires` takes
`participant`, `condition` and the 23 answers (`tlx_*`, `sus_*`, `control_*`, `confidence_*`), checks them with
the evaluation package's scoring and appends one row to `questionnaires.csv` in the `--log-dir` folder, which
is the file `/api/evaluation` reads. It answers 422 with a list of what to fix, 409 when that participant and
condition are already saved, and 503 without the `eval` packages.

In `/api/history`, `selections` are newest first; `time` is Unix seconds. `menu` is `adaptive` or `full`; `rank` is the grip's
1-based position in the Adaptive Menu (null when chosen from the Full Menu). `preferences` counts
accepted, compatible, non-instructed selections per object and region: the counts that rank the menu.

### Dashboard camera delivery

The default dashboard launcher uses an in-process camera service.
Preview JPEGs and inference results occupy separate latest-value slots.

The existing `/video` endpoint serves the preview. Vision results continue
through the existing VisionFeed and DashboardRuntime.

The vision health status may be `paused`. This means inference was
intentionally paused after grip confirmation. Camera preview continues
until shutdown. Returning to HOME starts a fresh detection generation.

### NPG Lite dashboard transport

The existing NPG service `4fafc201-1fb5-459e-8fcc-c5c9c331914b` gains characteristic
`4fafc202-1fb5-459e-8fcc-c5c9c331914b`. After authenticated pairing, read
`CAVIA/1` and subscribe to notifications. Each GATT write with response contains
one ASCII command and LF (maximum 192 bytes including LF). The board accepts
`r f e h v x ? m`, keyboard wire 2 (`K`) and menu wire 3 (`@`). Write success means
queued. Use the resulting MGSTATE to confirm a change.

Each notification begins with a wrapping 8-bit line ID and a zero-based 7-bit
fragment index with bit 7 set on the last fragment. The rest is line text, up to
767 bytes per complete line, without LF. Abandon a partial line on a gap, a new
index zero or a disconnect. The payload includes MGSTATE, MGACK, MGKEYACK,
MYOGRIP_CAL and EMG diagnostics. The existing raw EMG and START/STOP
characteristics are independent. See [device link](device-link.md).
