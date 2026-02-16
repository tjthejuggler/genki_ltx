"""Polar H10 heart rate strap — BLE connection and data parsing.

Connects to a Polar H10 chest strap via Bluetooth Low Energy and streams
real-time heart rate (HR) and RR interval data using the standard BLE
Heart Rate Service (UUID 0x180D).

Requires: bleak
"""

import asyncio
import datetime
import logging
import struct
import threading
from dataclasses import dataclass, field
from typing import Callable, Optional

from bleak import BleakClient, BleakScanner

logger = logging.getLogger(__name__)

# Standard BLE Heart Rate Measurement Characteristic UUID
HR_MEASUREMENT_UUID = "00002a37-0000-1000-8000-00805f9b34fb"

# Polar Measurement Data (PMD) Service UUIDs
PMD_SERVICE_UUID = "fb005c80-02e7-f387-1cad-8acd2d8df0c8"
PMD_CONTROL_POINT_UUID = "fb005c81-02e7-f387-1cad-8acd2d8df0c8"
PMD_DATA_UUID = "fb005c82-02e7-f387-1cad-8acd2d8df0c8"


@dataclass
class HRState:
    """Thread-safe container for the latest heart rate readings."""

    hr_bpm: int = 0
    rr_intervals_ms: list = field(default_factory=list)
    timestamp: str = ""
    packet_count: int = 0
    connected: bool = False
    device_name: str = ""
    device_address: str = ""


@dataclass
class AccState:
    """Thread-safe container for the latest accelerometer readings."""
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    timestamp: float = 0.0  # Device timestamp in microseconds
    packet_count: int = 0


def parse_heart_rate_data(data: bytearray) -> tuple[int, list[float]]:
    """Parse a BLE Heart Rate Measurement characteristic value.

    Based on Bluetooth SIG GATT Heart Rate Service specification.

    Args:
        data: Raw bytes from the HR Measurement characteristic.

    Returns:
        Tuple of (heart_rate_bpm, list_of_rr_intervals_in_ms).
    """
    flags = data[0]
    hr_format = flags & 0x01
    rr_present = (flags & 0x10) >> 4
    current_offset = 1

    # Heart rate value
    if hr_format == 0:
        hr = data[current_offset]
        current_offset += 1
    else:
        hr = int.from_bytes(data[current_offset:current_offset + 2], byteorder='little')
        current_offset += 2

    # Skip Energy Expended if present (Bit 3)
    if (flags & 0x08) >> 3:
        current_offset += 2

    # RR intervals (1/1024 second units → milliseconds)
    rr_intervals = []
    if rr_present:
        while current_offset < len(data):
            rr_raw = int.from_bytes(data[current_offset:current_offset + 2], byteorder='little')
            rr_ms = (rr_raw / 1024.0) * 1000.0
            rr_intervals.append(round(rr_ms, 1))
            current_offset += 2

    return hr, rr_intervals


def parse_pmd_acc_data(data: bytearray) -> list[tuple[float, float, float]]:
    """Parse Polar Measurement Data (PMD) Accelerometer packet.

    Packet format:
    [0] = 0x02 (Measurement Type: ACC)
    [1..8] = Timestamp (uint64, little-endian, nanoseconds)
    [9] = Frame Type
    [10..] = Data samples as signed 16-bit little-endian (X, Y, Z triplets)
    """
    if len(data) < 10 or data[0] != 0x02:
        return []

    # Skip header: type(1) + timestamp(8) + frame_type(1) = 10 bytes
    offset = 10
    samples = []

    while offset + 6 <= len(data):
        x = struct.unpack_from('<h', data, offset)[0]
        y = struct.unpack_from('<h', data, offset + 2)[0]
        z = struct.unpack_from('<h', data, offset + 4)[0]
        samples.append((x, y, z))
        offset += 6

    return samples


class PolarH10Callback:
    """Callback that stores the latest HR and ACC data from a Polar H10 strap."""

    def __init__(
        self,
        on_hr_data: Optional[Callable[[int, list[float]], None]] = None,
        on_acc_data: Optional[Callable[[list[tuple[float, float, float]]], None]] = None
    ):
        """
        Args:
            on_hr_data: Callback for (hr_bpm, rr_intervals_ms)
            on_acc_data: Callback for list of (x, y, z) tuples
        """
        self.hr_state = HRState()
        self.acc_state = AccState()
        self._lock = threading.Lock()
        self._on_hr_data = on_hr_data
        self._on_acc_data = on_acc_data

    def handle_hr_notification(self, sender, data: bytearray) -> None:
        """BLE notification handler for heart rate data."""
        hr, rr = parse_heart_rate_data(data)
        now = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]

        with self._lock:
            self.hr_state.hr_bpm = hr
            self.hr_state.rr_intervals_ms = rr
            self.hr_state.timestamp = now
            self.hr_state.packet_count += 1

        if self._on_hr_data:
            self._on_hr_data(hr, rr)

    def handle_pmd_notification(self, sender, data: bytearray) -> None:
        """BLE notification handler for PMD (Acc) data."""
        samples = parse_pmd_acc_data(data)
        if not samples:
            return

        with self._lock:
            # Store the latest sample
            last_sample = samples[-1]
            self.acc_state.x = last_sample[0]
            self.acc_state.y = last_sample[1]
            self.acc_state.z = last_sample[2]
            self.acc_state.packet_count += len(samples)
            
        if self._on_acc_data:
            self._on_acc_data(samples)

    def get_hr_snapshot(self) -> HRState:
        """Return a copy of the current HR state (thread-safe)."""
        with self._lock:
            return HRState(
                hr_bpm=self.hr_state.hr_bpm,
                rr_intervals_ms=list(self.hr_state.rr_intervals_ms),
                timestamp=self.hr_state.timestamp,
                packet_count=self.hr_state.packet_count,
                connected=self.hr_state.connected,
                device_name=self.hr_state.device_name,
                device_address=self.hr_state.device_address,
            )

    def get_acc_snapshot(self) -> AccState:
        """Return a copy of the current ACC state (thread-safe)."""
        with self._lock:
            return AccState(
                x=self.acc_state.x,
                y=self.acc_state.y,
                z=self.acc_state.z,
                packet_count=self.acc_state.packet_count
            )


def build_pmd_start_command(
    meas_type: int, sample_rate: int, resolution: int, range_g: int = 0
) -> bytearray:
    """Build a PMD START command with correct Polar format.

    Format: 0x02 <type> [<setting_type:1> <array_len:1> <value:LE16>]...

    Matches the proven format from the hrvm reference project.
    """
    cmd = bytearray([0x02, meas_type])
    # Sample rate (type=0x00, array_len=0x01, value LE16)
    cmd.append(0x00)
    cmd.append(0x01)
    cmd.extend(struct.pack('<H', sample_rate))
    # Resolution (type=0x01, array_len=0x01, value LE16)
    cmd.append(0x01)
    cmd.append(0x01)
    cmd.extend(struct.pack('<H', resolution))
    # Range (type=0x02) — only for ACC, not ECG
    if range_g > 0:
        cmd.append(0x02)
        cmd.append(0x01)
        cmd.extend(struct.pack('<H', range_g))
    return cmd


async def find_polar_h10(timeout: float = 10.0) -> tuple[Optional[str], Optional[str]]:
    """Scan for a Polar H10 device via BLE advertisement.

    Args:
        timeout: Scan duration in seconds.

    Returns:
        Tuple of (address, name) or (None, None) if not found.
    """
    devices = await BleakScanner.discover(timeout=timeout)
    for d in devices:
        if d.name and "Polar" in d.name:
            return d.address, d.name
    return None, None


async def connect_and_stream(
    address: str,
    callback: PolarH10Callback,
    stop_event: asyncio.Event,
):
    """Connect to a Polar H10 and stream HR + ACC data until stop_event is set.

    Applies key learnings from the hrvm reference project:
    - MTU negotiation for PMD data frames (>200 bytes)
    - Device pairing for PMD service access
    - PMD Control Point subscription before sending start commands
    - Correct PMD command format: type(1) + array_len(1) + value(LE16) per setting

    Args:
        address: BLE MAC address of the Polar H10.
        callback: PolarH10Callback instance to receive data.
        stop_event: asyncio.Event — set it to stop streaming.
    """
    # Find device via scanner for reliable connection on Linux
    device = await BleakScanner.find_device_by_address(address, timeout=10.0)
    target = device if device else address

    if device:
        callback.hr_state.device_name = device.name or "Polar H10"
    callback.hr_state.device_address = address

    async with BleakClient(target, timeout=30.0) as client:
        callback.hr_state.connected = True

        # MTU negotiation (critical for PMD data — frames are >200 bytes)
        try:
            await client._backend._acquire_mtu()
            logger.info(f"MTU after negotiation: {client.mtu_size}")
        except Exception as e:
            logger.warning(f"MTU negotiation failed (non-fatal): {e}")

        # Pair device (required for PMD service access on Linux/BlueZ)
        try:
            await client.pair()
            logger.info("Device paired successfully")
        except Exception as e:
            logger.warning(f"Pairing result (may already be paired): {e}")

        # Start HR notifications
        await client.start_notify(HR_MEASUREMENT_UUID, callback.handle_hr_notification)
        logger.info("HR notifications started")

        # Subscribe to PMD Control Point (for command responses)
        await client.start_notify(PMD_CONTROL_POINT_UUID, _pmd_control_handler)
        await asyncio.sleep(0.3)

        # Subscribe to PMD Data notifications
        await client.start_notify(PMD_DATA_UUID, callback.handle_pmd_notification)
        await asyncio.sleep(0.3)

        # Start ACC stream with correct command format (25 Hz, 16-bit, 8G)
        start_acc_cmd = build_pmd_start_command(
            meas_type=0x02, sample_rate=25, resolution=16, range_g=8
        )
        logger.info(f"Sending ACC start command: {start_acc_cmd.hex()}")
        await client.write_gatt_char(
            PMD_CONTROL_POINT_UUID, start_acc_cmd, response=True
        )

        try:
            while client.is_connected and not stop_event.is_set():
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            pass
        finally:
            if client.is_connected:
                try:
                    # Stop ACC stream: 0x03 (Stop) 0x02 (ACC)
                    await client.write_gatt_char(
                        PMD_CONTROL_POINT_UUID, bytearray([0x03, 0x02]),
                        response=True,
                    )
                except Exception:
                    pass
                try:
                    await client.stop_notify(PMD_DATA_UUID)
                except Exception:
                    pass
                try:
                    await client.stop_notify(PMD_CONTROL_POINT_UUID)
                except Exception:
                    pass
                try:
                    await client.stop_notify(HR_MEASUREMENT_UUID)
                except Exception:
                    pass
            callback.hr_state.connected = False


def _pmd_control_handler(sender, data: bytearray) -> None:
    """Log PMD Control Point responses (command acknowledgements)."""
    if len(data) < 4:
        logger.debug(f"PMD Control response (short): {data.hex()}")
        return
    status = data[3]
    status_str = "SUCCESS" if status == 0 else f"ERROR({status})"
    logger.info(f"PMD Control: op=0x{data[1]:02x}, type=0x{data[2]:02x}, "
                f"status={status_str}")
