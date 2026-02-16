"""Real-time dashboard for Genki Wave and Polar H10 sensor data.

Displays live IMU data from the Genki Wave ring and heart rate + accelerometer
data from the Polar H10 chest strap using PyQt6 and pyqtgraph.

BLE connections run in a dedicated background thread with its own asyncio
event loop so that bleak's D-Bus integration works reliably on Linux.

The Wave uses ProtocolThread (synchronous, thread-safe queue) with bleak's
async BLE connection — matching the data flow pattern from the genkijuggle
reference project.  A QTimer polls the thread-safe queue from the Qt thread.

Usage:
    source venv/bin/activate
    python dashboard.py
"""

import logging
import queue
import sys
import asyncio
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QGroupBox, QGridLayout,
)
from PyQt6.QtCore import pyqtSignal, QObject, QTimer
import pyqtgraph as pg
from bleak import BleakClient, BleakScanner

from genki_wave.data import DataPackage
from genki_wave.protocols import ProtocolThread, CommunicateCancel
from genki_wave.constants import API_CHAR_UUID
from genki_wave.data.writing import (
    get_device_info_request,
    get_start_api_package,
    get_default_api_config_package,
)
from genki_wave.asyncio_runner import prepare_protocol_as_bleak_callback

from polar_h10 import PolarH10Callback, connect_and_stream as polar_connect_and_stream

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)


# --- Data Structures ---


@dataclass
class WaveData:
    timestamp: float
    gyro: tuple[float, float, float]
    acc: tuple[float, float, float]
    mag: tuple[float, float, float]


@dataclass
class PolarData:
    timestamp: float
    acc: tuple[float, float, float]
    hr: int


# --- Worker Signals ---


class WorkerSignals(QObject):
    polar_hr = pyqtSignal(int)
    wave_status = pyqtSignal(bool, str)
    polar_status = pyqtSignal(bool, str)
    polar_finished = pyqtSignal()


# --- BLE Thread ---


class BLEThread(threading.Thread):
    """Background thread with its own asyncio event loop for BLE operations.

    bleak on Linux uses D-Bus which requires a standard asyncio event loop.
    Qt's event loop doesn't provide proper D-Bus integration, so we run all
    BLE work in this dedicated thread.
    """

    def __init__(self):
        super().__init__(daemon=True)
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self._ready = threading.Event()

    def run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self._ready.set()
        self.loop.run_forever()

    def wait_ready(self):
        self._ready.wait()

    def submit(self, coro) -> asyncio.Task:
        """Schedule a coroutine on the BLE thread's event loop."""
        return asyncio.run_coroutine_threadsafe(coro, self.loop)


# --- Dashboard ---


class Dashboard(QMainWindow):
    def __init__(self, ble_thread: BLEThread):
        super().__init__()
        self.setWindowTitle("Genki Wave & Polar H10 Dashboard")
        self.resize(1200, 800)

        self.ble = ble_thread
        self.signals = WorkerSignals()
        self.signals.polar_hr.connect(self._on_polar_hr)
        self.signals.wave_status.connect(self._on_wave_status)
        self.signals.polar_status.connect(self._on_polar_status)
        self.signals.polar_finished.connect(self._on_polar_finished)

        # Data buffers (~20 s at 100 Hz)
        self.buffer_size = 2000
        self.wave_ts = deque(maxlen=self.buffer_size)
        self.wave_gyro = [deque(maxlen=self.buffer_size) for _ in range(3)]
        self.wave_acc = [deque(maxlen=self.buffer_size) for _ in range(3)]
        self.wave_mag = [deque(maxlen=self.buffer_size) for _ in range(3)]

        self.polar_ts = deque(maxlen=self.buffer_size)
        self.polar_acc = [deque(maxlen=self.buffer_size) for _ in range(3)]
        self.polar_hr_buf = deque(maxlen=self.buffer_size)
        self._latest_hr = 0

        self._init_ui()

        # Wave: ProtocolThread (sync, thread-safe queue) + polling timer
        self._wave_protocol: Optional[ProtocolThread] = None
        self._wave_comm: Optional[CommunicateCancel] = None
        self._wave_future = None
        self._wave_timer = QTimer()
        self._wave_timer.setInterval(20)  # poll at ~50 Hz
        self._wave_timer.timeout.connect(self._poll_wave_queue)

        # Polar: thread-safe queue + polling timer (same pattern as Wave)
        self._polar_acc_queue: queue.Queue = queue.Queue()
        self._polar_future = None
        self._polar_stop = None
        self._polar_timer = QTimer()
        self._polar_timer.setInterval(20)  # poll at ~50 Hz
        self._polar_timer.timeout.connect(self._poll_polar_queue)

    # ------------------------------------------------------------------ UI --

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        # --- Controls ---
        controls = QHBoxLayout()

        # Wave controls
        wave_grp = QGroupBox("Genki Wave")
        wave_lay = QVBoxLayout()
        self.wave_addr_input = QLineEdit()
        self.wave_addr_input.setPlaceholderText("Wave BLE Address (e.g. D5:68:93:24:19:4B)")
        self.wave_addr_input.setText("EF:AA:3B:81:E7:D7")
        self.wave_btn = QPushButton("Connect Wave")
        self.wave_btn.clicked.connect(self._toggle_wave)
        self.wave_status_lbl = QLabel("Status: Disconnected")
        wave_lay.addWidget(self.wave_addr_input)
        wave_lay.addWidget(self.wave_btn)
        wave_lay.addWidget(self.wave_status_lbl)
        wave_grp.setLayout(wave_lay)

        # Polar controls
        polar_grp = QGroupBox("Polar H10")
        polar_lay = QVBoxLayout()
        self.polar_addr_input = QLineEdit()
        self.polar_addr_input.setPlaceholderText("Polar Address (leave empty to auto-scan)")
        self.polar_btn = QPushButton("Connect Polar")
        self.polar_btn.clicked.connect(self._toggle_polar)
        self.polar_status_lbl = QLabel("Status: Disconnected")
        polar_lay.addWidget(self.polar_addr_input)
        polar_lay.addWidget(self.polar_btn)
        polar_lay.addWidget(self.polar_status_lbl)
        polar_grp.setLayout(polar_lay)

        controls.addWidget(wave_grp)
        controls.addWidget(polar_grp)
        main_layout.addLayout(controls)

        # --- Plots ---
        plots = QGridLayout()

        self.wave_gyro_plot = self._make_plot("Wave Gyro", "deg/s")
        self.wave_acc_plot = self._make_plot("Wave Acc", "g")
        self.wave_mag_plot = self._make_plot("Wave Mag", "µT")
        self.polar_acc_plot = self._make_plot("Polar Acc", "mg")
        self.polar_hr_plot = self._make_plot("Polar HR", "bpm")

        plots.addWidget(self.wave_gyro_plot, 0, 0)
        plots.addWidget(self.wave_acc_plot, 0, 1)
        plots.addWidget(self.wave_mag_plot, 1, 0)
        plots.addWidget(self.polar_acc_plot, 1, 1)
        plots.addWidget(self.polar_hr_plot, 2, 0, 1, 2)
        main_layout.addLayout(plots)

        # Curves
        colors = ("r", "g", "b")
        labels = ("X", "Y", "Z")
        self.wave_gyro_curves = [
            self.wave_gyro_plot.plot(pen=c, name=l) for c, l in zip(colors, labels)
        ]
        self.wave_acc_curves = [
            self.wave_acc_plot.plot(pen=c, name=l) for c, l in zip(colors, labels)
        ]
        self.wave_mag_curves = [
            self.wave_mag_plot.plot(pen=c, name=l) for c, l in zip(colors, labels)
        ]
        self.polar_acc_curves = [
            self.polar_acc_plot.plot(pen=c, name=l) for c, l in zip(colors, labels)
        ]
        self.polar_hr_curve = self.polar_hr_plot.plot(pen="r", name="HR")

    @staticmethod
    def _make_plot(title: str, units: str) -> pg.PlotWidget:
        pw = pg.PlotWidget()
        pw.setTitle(title)
        pw.setLabel("left", units)
        pw.setLabel("bottom", "Time (s)")
        pw.showGrid(x=True, y=True)
        pw.addLegend()
        return pw

    # --------------------------------------------------------- Wave logic --

    def _toggle_wave(self):
        if self._wave_future and not self._wave_future.done():
            # Request stop via CommunicateCancel (same as genkijuggle)
            if self._wave_comm:
                self._wave_comm.cancel = True
            self._wave_timer.stop()
            self.wave_btn.setText("Connect Wave")
            self.wave_btn.setEnabled(False)
        else:
            addr = self.wave_addr_input.text().strip()
            if not addr:
                self.wave_status_lbl.setText("Status: Address required")
                return
            self._start_wave(addr)

    def _start_wave(self, address: str):
        """Start the Wave connection on the BLE thread.

        Uses ProtocolThread (synchronous, thread-safe QueueWithPop) with
        bleak's async BLE — same data flow as genkijuggle's
        ReaderThreadBluetooth.  The BLE thread runs the async connection;
        a QTimer polls the sync queue from the Qt thread.
        """
        self.signals.wave_status.emit(True, "Connecting…")
        self.wave_btn.setText("Disconnect Wave")
        logger.info(f"Wave: connecting to {address}")

        # Create protocol and comm on the main thread (they're thread-safe)
        self._wave_protocol = ProtocolThread()
        self._wave_comm = CommunicateCancel()

        # Start the BLE task on the BLE thread's event loop
        self._wave_future = self.ble.submit(
            self._wave_ble_task(address, self._wave_protocol, self._wave_comm)
        )
        self._wave_future.add_done_callback(self._wave_done)

        # Start polling the thread-safe queue
        self._wave_timer.start()

    async def _wave_ble_task(
        self, address: str, protocol: ProtocolThread, comm: CommunicateCancel
    ):
        """Runs on the BLE thread — mirrors producer_bluetooth from genki_wave.

        Uses the sync ProtocolThread callback (same as ReaderThreadBluetooth)
        so data lands in a thread-safe queue.Queue that the Qt timer can poll.
        """
        self.signals.wave_status.emit(True, "Scanning…")
        logger.info(f"Wave: scanning for {address}")

        # The sync callback — bleak will call this from its internal thread
        bleak_cb = prepare_protocol_as_bleak_callback(protocol)

        def on_disconnect(client):
            logger.warning("Wave disconnected unexpectedly!")
            comm.cancel = True

        try:
            # bleak>=0.20 on Linux requires scanning first so the D-Bus
            # object path is resolved before connecting.
            device = await BleakScanner.find_device_by_address(address, timeout=10.0)
            if device:
                logger.info(f"Wave: found {device.name} ({device.address})")
                target = device
            else:
                logger.warning(f"Wave: scanner didn't find {address}, trying direct")
                target = address

            self.signals.wave_status.emit(True, "Connecting…")
            async with BleakClient(
                target, disconnected_callback=on_disconnect, timeout=20.0
            ) as client:
                logger.info("Wave: connected, setting up notifications")
                await client.start_notify(API_CHAR_UUID, bleak_cb)
                await client.write_gatt_char(
                    API_CHAR_UUID, get_device_info_request(), False
                )
                await client.write_gatt_char(
                    API_CHAR_UUID, get_start_api_package(), False
                )
                await client.write_gatt_char(
                    API_CHAR_UUID, get_default_api_config_package(), False
                )

                self.signals.wave_status.emit(True, "Connected — streaming")
                logger.info("Wave: streaming data")
                comm.is_connected = True

                # Keep connection alive until cancelled (same as producer_bluetooth)
                while not comm.cancel:
                    await asyncio.sleep(0.1)

                await client.stop_notify(API_CHAR_UUID)

        except Exception as exc:
            self.signals.wave_status.emit(False, f"Error: {exc}")
            logger.error(f"Wave error: {exc}", exc_info=True)
        finally:
            self.signals.wave_status.emit(False, "Disconnected")

    def _wave_done(self, future):
        """Called on BLE thread when wave task finishes."""
        # Use call_soon_threadsafe to update Qt from BLE thread
        try:
            exc = future.exception()
            if exc:
                logger.error(f"Wave task exception: {exc}", exc_info=exc)
        except Exception:
            pass
        # Emit via signal (thread-safe)
        self.signals.wave_status.emit(False, "Disconnected")

    def _poll_wave_queue(self):
        """Called by QTimer — drain the thread-safe queue (same as genkijuggle)."""
        if self._wave_protocol is None:
            return

        all_data = self._wave_protocol.queue.pop_all()
        if not all_data:
            return

        now = time.time()
        for package in all_data:
            if not isinstance(package, DataPackage):
                continue

            self.wave_ts.append(now)
            self.wave_gyro[0].append(package.gyro.x)
            self.wave_gyro[1].append(package.gyro.y)
            self.wave_gyro[2].append(package.gyro.z)
            self.wave_acc[0].append(package.acc.x)
            self.wave_acc[1].append(package.acc.y)
            self.wave_acc[2].append(package.acc.z)
            self.wave_mag[0].append(package.mag.x)
            self.wave_mag[1].append(package.mag.y)
            self.wave_mag[2].append(package.mag.z)

        # Update plots once per timer tick (not per packet)
        if self.wave_ts:
            t = [x - self.wave_ts[0] for x in self.wave_ts]
            for i in range(3):
                self.wave_gyro_curves[i].setData(t, list(self.wave_gyro[i]))
                self.wave_acc_curves[i].setData(t, list(self.wave_acc[i]))
                self.wave_mag_curves[i].setData(t, list(self.wave_mag[i]))

    def _on_wave_status(self, connected: bool, message: str):
        self.wave_status_lbl.setText(f"Status: {message}")
        self.wave_status_lbl.setStyleSheet(
            "color: green" if connected else "color: red"
        )
        if not connected and self._wave_future and self._wave_future.done():
            self._wave_timer.stop()
            self.wave_btn.setEnabled(True)
            self.wave_btn.setText("Connect Wave")

    # -------------------------------------------------------- Polar logic --

    def _toggle_polar(self):
        if self._polar_future and not self._polar_future.done():
            if self._polar_stop:
                self.ble.loop.call_soon_threadsafe(self._polar_stop.set)
            self._polar_timer.stop()
            self.polar_btn.setText("Connect Polar")
            self.polar_btn.setEnabled(False)
        else:
            addr = self.polar_addr_input.text().strip()
            self._polar_future = self.ble.submit(self._run_polar(addr))
            self._polar_future.add_done_callback(self._polar_done)
            self.polar_btn.setText("Disconnect Polar")
            self._polar_timer.start()

    async def _run_polar(self, address: str):
        """Wrapper that creates the stop event on the BLE loop."""
        self._polar_stop = asyncio.Event()
        await self._polar_ble_task(address, self._polar_stop)

    async def _polar_ble_task(self, address: str, stop: asyncio.Event):
        """Runs on the BLE thread's event loop."""
        # Auto-scan if no address
        if not address:
            self.signals.polar_status.emit(True, "Scanning…")
            logger.info("Polar: scanning for device")
            devices = await BleakScanner.discover(timeout=5.0)
            found = next(
                (d for d in devices if d.name and "Polar" in d.name), None
            )
            if found:
                address = found.address
                self.signals.polar_status.emit(True, f"Found {found.name}")
                logger.info(f"Polar: found {found.name} ({found.address})")
            else:
                self.signals.polar_status.emit(False, "Polar not found")
                logger.warning("Polar: device not found during scan")
                return

        self.signals.polar_status.emit(True, "Connecting…")
        logger.info(f"Polar: connecting to {address}")

        def on_hr(hr: int, rr: list[float]):
            self._latest_hr = hr
            self.signals.polar_hr.emit(hr)

        def on_acc(samples: list[tuple[float, float, float]]):
            """Push individual samples into the thread-safe queue."""
            now = time.time()
            if not samples:
                return
            n = len(samples)
            interval = 1.0 / 25.0  # 40 ms between samples at 25 Hz
            for i, (x, y, z) in enumerate(samples):
                t = now - (n - 1 - i) * interval
                self._polar_acc_queue.put(
                    PolarData(timestamp=t, acc=(x, y, z), hr=self._latest_hr)
                )

        callback = PolarH10Callback(on_hr_data=on_hr, on_acc_data=on_acc)

        try:
            self.signals.polar_status.emit(True, "Connected — streaming")
            await polar_connect_and_stream(address, callback, stop)
        except Exception as exc:
            self.signals.polar_status.emit(False, f"Error: {exc}")
            logger.error(f"Polar error: {exc}", exc_info=True)
        finally:
            self.signals.polar_status.emit(False, "Disconnected")

    def _polar_done(self, future):
        """Called on BLE thread when polar task finishes — emit signal for Qt thread."""
        self.signals.polar_finished.emit()

    def _on_polar_finished(self):
        """Called on Qt thread when polar BLE task completes."""
        self._polar_timer.stop()
        self.polar_btn.setEnabled(True)
        self.polar_btn.setText("Connect Polar")

    # ------------------------------------------------------- Plot updates --

    def _on_polar_status(self, connected: bool, message: str):
        self.polar_status_lbl.setText(f"Status: {message}")
        self.polar_status_lbl.setStyleSheet(
            "color: green" if connected else "color: red"
        )

    def _poll_polar_queue(self):
        """Called by QTimer at ~50 Hz — drain the thread-safe queue and update plots."""
        items = []
        while True:
            try:
                items.append(self._polar_acc_queue.get_nowait())
            except queue.Empty:
                break

        if not items:
            return

        for data in items:
            self.polar_ts.append(data.timestamp)
            for i, val in enumerate(data.acc):
                self.polar_acc[i].append(val)
            self.polar_hr_buf.append(data.hr)

        t = [x - self.polar_ts[0] for x in self.polar_ts]
        for i in range(3):
            self.polar_acc_curves[i].setData(t, list(self.polar_acc[i]))
        self.polar_hr_curve.setData(t, list(self.polar_hr_buf))

    def _on_polar_hr(self, hr: int):
        self._latest_hr = hr

    # ----------------------------------------------------------- Cleanup --

    def closeEvent(self, event):
        """Clean up BLE connections on window close."""
        if self._wave_comm:
            self._wave_comm.cancel = True
        self._wave_timer.stop()
        self._polar_timer.stop()
        if self._polar_stop:
            self.ble.loop.call_soon_threadsafe(self._polar_stop.set)
        super().closeEvent(event)


# --- Entry Point ---


def main():
    app = QApplication(sys.argv)

    # Start BLE thread with its own asyncio event loop
    ble_thread = BLEThread()
    ble_thread.start()
    ble_thread.wait_ready()

    dashboard = Dashboard(ble_thread)
    dashboard.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
