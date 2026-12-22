# NPG Lite device link

CAVIA can use USB or Bluetooth Low Energy (BLE). Both use the board's EMG
processing, calibration, menu selection, keyboard lease and grip progress.
Choose one connection per dashboard. The default without either option is
keyboard simulation.

## First BLE setup on Windows

1. Keep servo power disconnected for the initial bench check. Connect the
   NPG Lite by USB and close any app using its serial port. In an ESP-IDF 5.5.1
   shell, run the commands below from the repository root. Substitute the
   actual USB port. Keep the tracked ESP32-C6 `sdkconfig` when building.

   ```powershell
   cd src/firmware/npg-lite-controller
   idf.py build
   idf.py -p COM14 flash monitor
   ```

2. Leave the monitor open. In Windows **Settings > Bluetooth & devices > Add device >
   Bluetooth**, select **NPG-LITE**. Enter the six digits printed on USB after
   `CAVIA pairing passkey`. Use the Windows pairing dialog. If an old pairing is
   still present from earlier firmware, remove that device in Windows before
   starting. The board stores the bond in NVS. Do not erase NVS between runs.
3. Exit the monitor with Ctrl+] and power the board from its battery. Disconnect
   USB. Close other BLE viewers and the raw EMG recorder so the board can
   advertise. Use the project Python environment in a second terminal at the
   repository root.

   ```powershell
   python -m pip install -e ".[dashboard,ble]"
   python -m cavia.server.device_link --ble --seconds 20
   ```

4. Expect `PASS: dashboard BLE link receives advancing firmware state`.
   This check reads telemetry only. Then build the web UI if needed and
   launch the dashboard with the usual vision dependencies installed.

   ```powershell
   npm --prefix src/dashboard/web run build
   python -m cavia --device-ble --user 1
   ```

Discovery requires exactly one advertising NPG Lite. When several are nearby,
choose the paired address printed by the diagnostic, for example
`--device-ble AA:BB:CC:DD:EE:FF` or `--ble AA:BB:CC:DD:EE:FF` for the check.
The worker remembers the chosen address until exit. Windows Bluetooth COM
ports are unrelated to this GATT connection.

## Verify the wireless connection

- With the dashboard stopped, `python -m cavia.server.device_runtime --ble --seconds 20`
  tests both directions. It sends a released keyboard handshake and a real
  cup/handle menu and checks the board's acknowledgement. Keep servo power off.
- Follow the [dashboard calibration procedure](dashboard-shared-input.md).
  Check the capture messages, arming, selected grip, confirmation, closing,
  holding, opening and return to Home. Progress must come from the board.
- Turn the board off. Check for keyboard simulation, then restore board power.
  Wait for the firmware controller to reconnect. Held keys must be released
  and pressed again. Calibration is in RAM and may need to be repeated.
- Reconnect by USB and run the read-only USB check below. A live keyboard
  session ignores commands from the other transport until the lease ends.
  The original raw EMG recording service still uses its own START/STOP commands.

## USB check

```powershell
python -m pip install -e ".[device]" pytest
python -m pytest tests/server/test_device_link.py -q
python -m cavia.server.device_link --port COM14
```

Close the firmware monitor and other serial viewers before opening the same port.
A successful hardware check prints:

```text
PASS: dashboard serial link receives advancing firmware state
```

## Consumer API

- Construct `DeviceLink(port, baud=115200)` or `BleDeviceLink(address="auto")`
  from `cavia.server.ble_link` and call `start()` once.
- `status()` reports `connected`, `stale` or `disconnected`, plus calibration status.
- `drain()` returns validated board snapshots in arrival order. Treat these as read-only.
- `menu_line(snapshot, proposal, preserve=False)` encodes a bounded menu packet.
- `next_keyboard_session(snapshot)` chooses a newer session within the current boot.
- `keyboard_line(snapshot, session, sequence, mask)` encodes a held-key packet.
- `send(line)` queues a command only while the link has fresh telemetry.
- Call `close()` when shutting down.

The keyboard session must begin with sequence 1 and mask 0. Refresh a held mask
at 100 ms intervals; the board expires it after 400 ms. A timeout requires a new
release packet before another press. The transport does not generate heartbeats
or replay user input itself.

## Freshness and recovery

The accepted schema is `MGSTATE` version 1, wire version 3, keyboard wire version 2.
The parser checks finite progress, grip lists, state consistency, keyboard state and
integer bounds. Incomplete or incompatible frames are discarded without changing
the reported FSM state.

After connection or board reset, at least two valid snapshots with an advancing
sample counter are required. Both arrival and counter advancement must remain
less than 1.5 seconds old. Duplicate snapshots cannot keep a frozen board fresh.
Backward counters are discarded; normal uint32 counter wrap is accepted.

The worker retries failed connections every 0.5 seconds. Disconnect and board-boot
changes clear queued commands. Every queued command also carries the connection
epoch and board boot ID and expires after 250 ms. Old commands are dropped rather
than retransmitted. Writes time out after 300 ms. For a released keyboard
mask only, BLE allows up to 750 ms for the write response. Repeated queued
heartbeats with the same mask and session are coalesced for up to 150 ms.
The board's 400 ms lease and requirement for a fresh release still apply.
BLE uses acknowledged writes and [fragmented notifications](interfaces.md#npg-lite-dashboard-transport).
The board drops stale telemetry on congestion so acquisition can continue.
The laptop reconnects after three seconds without advancing samples.
