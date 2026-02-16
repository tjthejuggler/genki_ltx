"""Custom callback that stores the latest IMU data for real-time display."""

import threading
from dataclasses import dataclass, field
from typing import Optional

from genki_wave.callbacks import WaveCallback
from genki_wave.data import ButtonEvent, DataPackage, DeviceInfo, Package


@dataclass
class IMUState:
    """Thread-safe container for the latest IMU readings."""

    gyro: dict = field(default_factory=lambda: {"x": 0.0, "y": 0.0, "z": 0.0})
    acc: dict = field(default_factory=lambda: {"x": 0.0, "y": 0.0, "z": 0.0})
    mag: dict = field(default_factory=lambda: {"x": 0.0, "y": 0.0, "z": 0.0})
    euler: dict = field(default_factory=lambda: {"roll": 0.0, "pitch": 0.0, "yaw": 0.0})
    linacc: dict = field(default_factory=lambda: {"x": 0.0, "y": 0.0, "z": 0.0})
    quaternion: dict = field(default_factory=lambda: {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0})
    peak: bool = False
    peak_norm_velocity: float = 0.0
    timestamp_us: int = 0
    packet_count: int = 0
    last_button: Optional[str] = None
    device_info: Optional[str] = None


class IMUCallback(WaveCallback):
    """Callback that updates a shared IMUState with each data packet."""

    def __init__(self):
        self.state = IMUState()
        self._lock = threading.Lock()

    def _button_handler(self, data: ButtonEvent) -> None:
        with self._lock:
            self.state.last_button = f"{data.button_id.name} - {data.action.name}"

    def _data_handler(self, data: Package) -> None:
        if not isinstance(data, DataPackage):
            return

        with self._lock:
            self.state.gyro = {"x": data.gyro.x, "y": data.gyro.y, "z": data.gyro.z}
            self.state.acc = {"x": data.acc.x, "y": data.acc.y, "z": data.acc.z}
            self.state.mag = {"x": data.mag.x, "y": data.mag.y, "z": data.mag.z}
            self.state.euler = {
                "roll": data.euler.roll,
                "pitch": data.euler.pitch,
                "yaw": data.euler.yaw,
            }
            self.state.linacc = {"x": data.linacc.x, "y": data.linacc.y, "z": data.linacc.z}
            self.state.quaternion = {
                "w": data.current_pose.w,
                "x": data.current_pose.x,
                "y": data.current_pose.y,
                "z": data.current_pose.z,
            }
            self.state.peak = data.peak
            self.state.peak_norm_velocity = data.peak_norm_velocity
            self.state.timestamp_us = data.timestamp_us
            self.state.packet_count += 1

    def get_snapshot(self) -> IMUState:
        """Return a copy of the current state (thread-safe)."""
        with self._lock:
            return IMUState(
                gyro=dict(self.state.gyro),
                acc=dict(self.state.acc),
                mag=dict(self.state.mag),
                euler=dict(self.state.euler),
                linacc=dict(self.state.linacc),
                quaternion=dict(self.state.quaternion),
                peak=self.state.peak,
                peak_norm_velocity=self.state.peak_norm_velocity,
                timestamp_us=self.state.timestamp_us,
                packet_count=self.state.packet_count,
                last_button=self.state.last_button,
                device_info=self.state.device_info,
            )
