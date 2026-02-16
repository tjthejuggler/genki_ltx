"""Rich-based terminal display for real-time IMU data."""

import math
import time

from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from imu_callback import IMUState


def _fmt(val: float, width: int = 10) -> str:
    """Format a float for display."""
    return f"{val:>{width}.4f}"


def _bar(val: float, max_val: float, width: int = 20) -> str:
    """Create a simple ASCII bar."""
    clamped = max(-max_val, min(max_val, val))
    mid = width // 2
    filled = int(abs(clamped) / max_val * mid)
    bar = [" "] * width
    bar[mid] = "|"
    if clamped >= 0:
        for i in range(mid + 1, mid + 1 + filled):
            if i < width:
                bar[i] = "█"
    else:
        for i in range(mid - filled, mid):
            if i >= 0:
                bar[i] = "█"
    return "".join(bar)


def make_xyz_table(title: str, data: dict, unit: str, bar_max: float) -> Table:
    """Create a table for 3-axis data (x, y, z)."""
    table = Table(title=title, expand=True, show_header=True, header_style="bold cyan")
    table.add_column("Axis", style="bold", width=5)
    table.add_column("Value", justify="right", width=12)
    table.add_column("Unit", width=8)
    table.add_column("Bar", width=22)

    for axis in ("x", "y", "z"):
        val = data.get(axis, 0.0)
        table.add_row(axis.upper(), _fmt(val), unit, _bar(val, bar_max))

    return table


def make_euler_table(data: dict) -> Table:
    """Create a table for euler angles."""
    table = Table(title="Euler Angles", expand=True, show_header=True, header_style="bold cyan")
    table.add_column("Angle", style="bold", width=7)
    table.add_column("Value", justify="right", width=12)
    table.add_column("Unit", width=8)
    table.add_column("Bar", width=22)

    for name in ("roll", "pitch", "yaw"):
        val = data.get(name, 0.0)
        deg = math.degrees(val)
        table.add_row(name.capitalize(), f"{deg:>10.2f}", "deg", _bar(deg, 180))

    return table


def make_quat_table(data: dict) -> Table:
    """Create a table for quaternion data."""
    table = Table(title="Quaternion (Pose)", expand=True, show_header=True, header_style="bold cyan")
    table.add_column("Comp", style="bold", width=5)
    table.add_column("Value", justify="right", width=12)

    for comp in ("w", "x", "y", "z"):
        val = data.get(comp, 0.0)
        table.add_row(comp.upper(), _fmt(val))

    return table


def make_status_table(state: IMUState, fps: float) -> Table:
    """Create a status info table."""
    table = Table(title="Status", expand=True, show_header=False)
    table.add_column("Key", style="bold", width=18)
    table.add_column("Value", width=30)

    table.add_row("Packets received", str(state.packet_count))
    table.add_row("Update rate", f"{fps:.1f} Hz")
    table.add_row("Timestamp (µs)", str(state.timestamp_us))
    table.add_row("Peak detected", "🟢 YES" if state.peak else "⚫ no")
    table.add_row("Peak velocity", _fmt(state.peak_norm_velocity))
    table.add_row("Last button", state.last_button or "—")

    return table


def build_display(state: IMUState, fps: float) -> Layout:
    """Build the full terminal layout."""
    layout = Layout()

    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="body"),
        Layout(name="footer", size=3),
    )

    layout["header"].update(
        Panel(Text("Genki Wave — IMU Data Stream", style="bold white on blue", justify="center"))
    )

    layout["body"].split_row(
        Layout(name="left"),
        Layout(name="right"),
    )

    layout["left"].split_column(
        Layout(make_xyz_table("Gyroscope", state.gyro, "rad/s", 20.0), name="gyro"),
        Layout(make_xyz_table("Accelerometer", state.acc, "m/s²", 20.0), name="acc"),
        Layout(make_xyz_table("Linear Accel", state.linacc, "m/s²", 10.0), name="linacc"),
    )

    layout["right"].split_column(
        Layout(make_euler_table(state.euler), name="euler"),
        Layout(make_xyz_table("Magnetometer", state.mag, "µT", 100.0), name="mag"),
        Layout(name="bottom_right"),
    )

    layout["bottom_right"].split_row(
        Layout(make_quat_table(state.quaternion), name="quat"),
        Layout(make_status_table(state, fps), name="status"),
    )

    layout["footer"].update(
        Panel(Text("Press Ctrl+C to stop", style="dim", justify="center"))
    )

    return layout


def run_display_loop(callback, refresh_rate: float = 30.0):
    """Run the live terminal display, reading from the callback's state.

    Args:
        callback: An IMUCallback instance with a get_snapshot() method.
        refresh_rate: Target display refresh rate in Hz.
    """
    console = Console()
    interval = 1.0 / refresh_rate

    prev_count = 0
    prev_time = time.time()
    fps = 0.0

    with Live(console=console, refresh_per_second=refresh_rate, screen=True) as live:
        while True:
            state = callback.get_snapshot()

            now = time.time()
            dt = now - prev_time
            if dt >= 1.0:
                fps = (state.packet_count - prev_count) / dt
                prev_count = state.packet_count
                prev_time = now

            live.update(build_display(state, fps))
            time.sleep(interval)
