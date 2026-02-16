"""Main entry point: stream IMU data from a Genki Wave and display it in real-time.

Usage:
    # First, discover your device:
    python discover.py

    # Then stream with the BLE address:
    python stream.py --ble-address XX:XX:XX:XX:XX:XX

    # Or use serial connection:
    python stream.py --serial
"""

import argparse
import asyncio
import signal
import sys
from functools import partial

from bleak import BleakClient, BleakScanner

from genki_wave.constants import API_CHAR_UUID
from genki_wave.data.writing import (
    get_device_info_request,
    get_start_api_package,
    get_default_api_config_package,
)
from genki_wave.protocols import ProtocolAsyncio

from imu_callback import IMUCallback
from display import run_display_loop


async def producer(protocol: ProtocolAsyncio, ble_address: str, stop_event: asyncio.Event):
    """Connect to Wave and feed data into the protocol."""

    async def on_data(sender, data: bytearray):
        await protocol.data_received(data)

    def on_disconnect(client):
        print(f"\nWave disconnected unexpectedly!")
        stop_event.set()

    print(f"Connecting to Wave at {ble_address}...")

    # Use scanner for reliable Linux/BlueZ connection
    device = await BleakScanner.find_device_by_address(ble_address, timeout=10.0)
    target = device if device else ble_address

    async with BleakClient(target, disconnected_callback=on_disconnect, timeout=20.0) as client:
        await client.start_notify(API_CHAR_UUID, on_data)
        await client.write_gatt_char(API_CHAR_UUID, get_device_info_request(), False)
        await client.write_gatt_char(API_CHAR_UUID, get_start_api_package(), False)
        await client.write_gatt_char(API_CHAR_UUID, get_default_api_config_package(), False)
        print("Connected to Wave — streaming data")

        # Wait until stop is requested
        await stop_event.wait()
        await client.stop_notify(API_CHAR_UUID)


async def consumer(protocol: ProtocolAsyncio, imu_cb: IMUCallback, stop_event: asyncio.Event):
    """Read parsed packets from the protocol queue and pass to callback."""
    while not stop_event.is_set():
        try:
            package = await asyncio.wait_for(protocol.queue.get(), timeout=0.5)
            imu_cb(package)
        except asyncio.TimeoutError:
            continue


async def display_updater(imu_cb: IMUCallback, stop_event: asyncio.Event, refresh_rate: float):
    """Run the Rich display in the asyncio loop."""
    import time
    from rich.console import Console
    from rich.live import Live
    from display import build_display

    console = Console()
    interval = 1.0 / refresh_rate
    prev_count = 0
    prev_time = time.time()
    fps = 0.0

    with Live(console=console, refresh_per_second=refresh_rate, screen=True) as live:
        while not stop_event.is_set():
            state = imu_cb.get_snapshot()

            now = time.time()
            dt = now - prev_time
            if dt >= 1.0:
                fps = (state.packet_count - prev_count) / dt
                prev_count = state.packet_count
                prev_time = now

            live.update(build_display(state, fps))
            await asyncio.sleep(interval)


async def run(ble_address: str, refresh_rate: float):
    """Main async entry point."""
    protocol = ProtocolAsyncio()
    imu_cb = IMUCallback()
    stop_event = asyncio.Event()

    # Handle Ctrl+C
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGINT, stop_event.set)

    tasks = [
        asyncio.create_task(producer(protocol, ble_address, stop_event)),
        asyncio.create_task(consumer(protocol, imu_cb, stop_event)),
        asyncio.create_task(display_updater(imu_cb, stop_event, refresh_rate)),
    ]

    try:
        await asyncio.gather(*tasks)
    except Exception as e:
        stop_event.set()
        print(f"\nError: {e}")


def main():
    parser = argparse.ArgumentParser(description="Stream IMU data from Genki Wave")
    parser.add_argument(
        "--ble-address",
        type=str,
        default=None,
        help="Bluetooth address of the Wave device (e.g. EF:AA:3B:81:E7:D7)",
    )
    parser.add_argument(
        "--serial",
        action="store_true",
        help="Use serial connection instead of Bluetooth",
    )
    parser.add_argument(
        "--refresh-rate",
        type=float,
        default=30.0,
        help="Display refresh rate in Hz (default: 30)",
    )
    args = parser.parse_args()

    if not args.ble_address and not args.serial:
        print("Error: Provide --ble-address or --serial")
        print("Run 'python discover.py' first to find your device address.")
        sys.exit(1)

    if args.serial:
        # For serial, fall back to the genki-wave built-in runner
        from genki_wave.asyncio_runner import run_asyncio_serial
        run_asyncio_serial([IMUCallback()])
    else:
        asyncio.run(run(args.ble_address, args.refresh_rate))


if __name__ == "__main__":
    main()
