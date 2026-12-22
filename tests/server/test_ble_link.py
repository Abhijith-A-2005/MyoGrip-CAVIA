import argparse
import asyncio
import json
from types import SimpleNamespace

import pytest

from cavia.server.ble_link import BleDeviceLink, CAVIA_UUID, LineAssembler
from cavia.server.device_link import DeviceLink, add_device_options, create_link
from cavia.server.device_runtime import DeviceDashboardRuntime
from cavia.server.hub import Hub
from cavia.server.session import Session
from test_device_link import frame
from test_device_runtime import Clock, home


def fragments(raw, size=18, ident=255):
    for index, offset in enumerate(range(0, len(raw), size)):
        last = offset + size >= len(raw)
        yield bytes([ident, index | (128 if last else 0)]) + raw[offset:offset + size]


@pytest.mark.parametrize("size", [18, 180, 251])
def test_reassemble_and_recover_at_next_line(size):
    assembler = LineAssembler()
    raw = frame(samples=25).encode()
    packets = list(fragments(raw, size))
    assert assembler.feed(packets[0]) is None
    with pytest.raises(ValueError):
        assembler.feed(packets[2])
    with pytest.raises(ValueError):
        assembler.feed(packets[1])
    for packet in fragments(raw, size, ident=0):
        output = assembler.feed(packet)
    assert output == raw
    with pytest.raises(ValueError):
        assembler.feed(b"\x01\x80")
    with pytest.raises(ValueError):
        for packet in fragments(b"a" * 768):
            assembler.feed(packet)


def test_dashboard_selects_one_transport():
    parser = argparse.ArgumentParser()
    add_device_options(parser, dashboard=True)
    assert create_link(parser, parser.parse_args([])) is None
    assert type(create_link(parser, parser.parse_args(["--device-port", "COM4"]))) is DeviceLink
    assert create_link(parser, parser.parse_args(["--device-ble"])).address == "auto"
    assert create_link(parser, parser.parse_args(["--device-ble", "id"])).address == "id"
    with pytest.raises(SystemExit):
        parser.parse_args(["--device-ble", "--device-port", "COM4"])


def test_discovery_refuses_ambiguity_and_pins_address():
    boards = {}
    class Scanner:
        @staticmethod
        async def discover(**kwargs):
            return boards

        @staticmethod
        async def find_device_by_address(address, **kwargs):
            return boards[address][0]

    link = BleDeviceLink()
    for address in ("a", "b"):
        boards[address] = (SimpleNamespace(address=address), SimpleNamespace(local_name="NPG-LITE"))
    with pytest.raises(OSError, match="Multiple"):
        asyncio.run(link._discover(Scanner))
    other = boards.pop("b")
    assert asyncio.run(link._discover(Scanner)).address == "a"
    boards["b"] = other
    assert asyncio.run(link._discover(Scanner)).address == "a"


def test_ble_session_uses_common_state_and_drops_old_commands_and_callbacks():
    link = BleDeviceLink()
    writes = []

    class Client:
        is_connected = True

        async def read_gatt_char(self, uuid):
            assert uuid == CAVIA_UUID
            return b"CAVIA/1"

        async def start_notify(self, uuid, callback):
            assert uuid == CAVIA_UUID
            self.callback = callback
            for packet in fragments(frame().encode()):
                callback(None, packet)
            with pytest.raises(ValueError, match="fresh"):
                link.send("r")
            for packet in fragments(frame(samples=25).encode()):
                callback(None, packet)
            for packet in fragments(b"MYOGRIP_CAL: REST DONE"):
                callback(None, packet)
            assert link.status()["calibration"] == "REST DONE"
            assert link.status()["detail"] == "BLE firmware FSM"
            assert len(link.drain()) == 2
            link.send("K 7 1 1 0")
            link.send("r")

        async def write_gatt_char(self, uuid, data, *, response):
            assert uuid == CAVIA_UUID and response is True
            writes.append(data)
            self.is_connected = False

    client = Client()
    with pytest.raises(OSError, match="disconnected"):
        asyncio.run(link._session(client))
    assert writes == [b"K 7 1 1 0\n"]
    assert link.commands.empty() and link.status()["status"] == "disconnected"
    link._opened()
    for packet in fragments(frame(samples=50).encode()):
        client.callback(None, packet)
    assert not link.drain()


def test_slow_write_coalesces_heartbeats_but_preserves_press_and_release():
    clock = Clock()
    link = BleDeviceLink(clock=clock)
    link._opened()
    link._accept(home())
    link._accept(home(samples=125))
    for sequence, mask in enumerate([0, 0, 2, 2, 0, 0], start=1):
        link.send(f"K 7 1 {sequence} {mask}")
        clock.now += 0.01
    assert [link._next_command() for _ in range(4)] == [
        b"K 7 1 1 0\n", b"K 7 1 3 2\n", b"K 7 1 5 0\n", None]
    link.send("K 7 1 7 0")
    link.send("K 7 2 1 0")
    assert link._next_command() == b"K 7 1 7 0\n"
    assert link._next_command() == b"K 7 2 1 0\n"


def test_dashboard_round_trip_with_fragmented_notifications():
    clock, hub = Clock(), Hub()
    link = BleDeviceLink(clock=clock)
    runtime = DeviceDashboardRuntime(hub, Session(hub.publish), device=link,
                                     db=":memory:", clock=clock)
    state = home()

    class Board:
        is_connected = True

        def publish(self, **changes):
            clock.now += 0.06
            state.update(samples=state["samples"] + 25, **changes)
            for packet in fragments(b"MYOGRIP_FSM: MGSTATE " + json.dumps(state).encode()):
                self.notify(None, packet)
            runtime.tick(0.06)

        async def read_gatt_char(self, uuid):
            return b"CAVIA/1"

        async def start_notify(self, uuid, notify):
            self.notify = notify
            self.publish()
            self.publish()

        async def write_gatt_char(self, uuid, data, *, response):
            assert response and data.endswith(b"\n")
            code, *args = data.decode().split()
            if code == "K":
                boot, session, sequence, mask = map(int, args)
                assert (boot, session, mask) == (state["boot"], 1, 0)
                self.publish(keyboard_connected=1, keyboard_session=session, keyboard_sequence=sequence)
                if sequence == 1:
                    assert runtime.keyboard_ready()
                    runtime.receive_vision(dict(ts=clock(), state="LOCKED", stable=True,
                                                object="cup", region="handle", region_confidence=0.9))
                    runtime.tick(0)
                return
            assert code == "@"
            words = list(map(int, args))
            assert words[:2] == [state["boot"], state["revision"]]
            self.publish(menu_id=words[2], revision=2, loaded=1, state="ADAPTIVE",
                         adaptive_count=words[4], adaptive=words[5:9],
                         full_count=words[9], full=words[10:14])
            assert words[2] in runtime.accepted_menus
            self.publish(state="CLOSING", gesture="LF", gesture_seq=1, activity="FLEX_ACTIVE",
                         active=words[5], progress=0.125, menu_ready=0, revision=3)
            assert hub.latest("fsm")["grip_progress"] == 0.125
            self.publish(state="HOLDING", activity="REST", progress=0.173, revision=4)
            assert hub.latest("fsm")["grip_progress"] == 0.173
            link.stop_event.set()

    runtime.open()
    try:
        async def run():
            await asyncio.wait_for(link._session(Board()), timeout=2)
        asyncio.run(run())
    finally:
        runtime.close()
