"""NPG Lite GATT transport. Bleak runs on a dedicated asyncio thread."""
from __future__ import annotations

import asyncio
import logging

from .device_link import DeviceLink, FRESH_SECONDS

log = logging.getLogger(__name__)
CAVIA_UUID = "4fafc202-1fb5-459e-8fcc-c5c9c331914b"
DEVICE_NAME = "NPG-LITE"


class LineAssembler:
    """One notification carries a line ID, a final/index byte and some ASCII."""

    def __init__(self):
        self.expected = None
        self.pending = bytearray()

    def feed(self, packet: bytes) -> bytes | None:
        if len(packet) < 3:
            self.expected = None
            raise ValueError("Short BLE fragment")
        line_id, flags = packet[:2]
        index = flags & 0x7f
        if index == 0:
            self.pending.clear()
        elif self.expected != (line_id, index):
            self.expected = None
            raise ValueError("Missing BLE fragment")
        self.expected = None
        if len(self.pending) + len(packet) - 2 > 767:
            raise ValueError("Oversized BLE line")
        self.pending.extend(packet[2:])
        if flags & 0x80:
            return bytes(self.pending)
        self.expected = (line_id, index + 1)
        return None


class BleDeviceLink(DeviceLink):
    transport = "BLE"

    def __init__(self, address="auto", **kwargs):
        super().__init__(address, **kwargs)
        self.address = address
        self._last_queued = None

    def _enqueue(self, item):
        # Producers hold the link lock. If the FIFO still contains anything,
        # its tail is the last enqueued command. Preserve every key transition.
        epoch, boot, created, line = item
        words = line.split()
        if words[0] == "K" and self._last_queued and not self.commands.empty():
            old_epoch, old_boot, old_time, old_line = self._last_queued
            old = old_line.split()
            if (old[0] == "K" and (epoch, boot) == (old_epoch, old_boot)
                    and words[2] == old[2] and words[4] == old[4]
                    and 0 <= created - old_time < 0.15):
                return
        super()._enqueue(item)
        self._last_queued = item

    async def _discover(self, scanner):
        if self.address != "auto":
            board = await scanner.find_device_by_address(self.address, timeout=5)
            if board is None:
                raise OSError(f"NPG Lite at {self.address} unavailable")
            return board
        boards = [board for board, adv in
                  (await scanner.discover(timeout=4, return_adv=True)).values()
                  if adv.local_name == DEVICE_NAME or board.name == DEVICE_NAME]
        if not boards:
            raise OSError("No NPG-LITE found")
        if len(boards) != 1:
            raise OSError("Multiple NPG-LITEs found, specify a BLE address: " +
                          ", ".join(board.address for board in boards))
        # Never switch to another nearby board during recovery.
        self.address = boards[0].address
        return boards[0]

    async def _session(self, client):
        version = await asyncio.wait_for(client.read_gatt_char(CAVIA_UUID), timeout=8)
        if version != b"CAVIA/1":
            raise OSError("Incompatible CAVIA BLE firmware")
        assembler = LineAssembler()
        self._opened()
        epoch = self.connections
        failure = None

        def notify(_, packet):
            nonlocal failure
            if not self.connected or self.connections != epoch or failure:
                return
            with self.lock:
                self.bytes_received += len(packet)
            try:
                raw = assembler.feed(packet)
            except ValueError:
                with self.lock:
                    self.discarded_frames += 1
                return
            if raw is not None:
                try:
                    self._receive_line(raw)
                except Exception as exc:
                    failure = exc

        try:
            await asyncio.wait_for(client.start_notify(CAVIA_UUID, notify), timeout=8)
            started = self.clock()
            while client.is_connected and not self.stop_event.is_set():
                if failure:
                    raise failure
                last_progress = self.advanced if self.advanced is not None else started
                if self.clock() - last_progress > 2 * FRESH_SECONDS:
                    raise OSError("BLE telemetry stopped advancing")
                command = self._next_command()
                if command:
                    # A late acknowledgement of a released mask cannot start
                    # motion. Allow a transient Windows GATT stall to recover.
                    released = command.startswith(b"K ") and command.endswith(b" 0\n")
                    try:
                        await asyncio.wait_for(
                            client.write_gatt_char(CAVIA_UUID, command, response=True),
                            timeout=0.75 if released else 0.3)
                    except TimeoutError:
                        raise OSError("BLE command acknowledgement timed out") from None
                else:
                    await asyncio.sleep(0.01)
            if not self.stop_event.is_set():
                raise OSError("BLE disconnected")
        finally:
            self._disconnected()

    async def _connect_loop(self, scanner, client_factory):
        previous = None
        while not self.stop_event.is_set():
            try:
                board = await self._discover(scanner)
                async with client_factory(board, timeout=12) as client:
                    await self._session(client)
            except Exception as exc:
                detail = str(exc) or type(exc).__name__
                with self.lock:
                    self.error = f"BLE: {detail}"
                if previous != detail:
                    log.warning("NPG BLE link: %s", detail)
                    previous = detail
                await asyncio.sleep(0.5)

    async def _worker(self, scanner, client_factory):
        task = asyncio.create_task(self._connect_loop(scanner, client_factory))
        try:
            while not self.stop_event.is_set() and not task.done():
                await asyncio.sleep(0.05)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _run(self):
        try:
            from bleak import BleakClient, BleakScanner
        except ImportError:
            with self.lock:
                self.error = 'Install: python -m pip install -e ".[ble]"'
            return
        asyncio.run(self._worker(BleakScanner, BleakClient))
