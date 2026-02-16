"""Simple test: connect to Genki Wave and print data.

Uses BleakScanner + BleakClient (required for bleak>=0.20 on Linux) with
ProtocolThread (sync, thread-safe queue) — the same data flow as genkijuggle
but compatible with modern bleak.

Usage:
    source venv/bin/activate
    python test_wave.py --ble-address D5:68:93:24:19:4B
"""

import argparse
import asyncio
import time

from bleak import BleakClient, BleakScanner

from genki_wave.data import DataPackage
from genki_wave.protocols import ProtocolThread
from genki_wave.constants import API_CHAR_UUID
from genki_wave.data.writing import (
    get_device_info_request,
    get_start_api_package,
    get_default_api_config_package,
)
from genki_wave.asyncio_runner import prepare_protocol_as_bleak_callback


async def run(ble_address: str):
    protocol = ProtocolThread()
    bleak_cb = prepare_protocol_as_bleak_callback(protocol)

    print(f"Scanning for {ble_address}...")
    device = await BleakScanner.find_device_by_address(ble_address, timeout=10.0)
    if device:
        print(f"Found: {device.name} ({device.address})")
    else:
        print(f"Scanner didn't find {ble_address}, trying direct connect...")

    target = device if device else ble_address

    print(f"Connecting...")
    async with BleakClient(target, timeout=20.0) as client:
        print(f"Connected! Setting up notifications...")
        await client.start_notify(API_CHAR_UUID, bleak_cb)
        await client.write_gatt_char(API_CHAR_UUID, get_device_info_request(), False)
        await client.write_gatt_char(API_CHAR_UUID, get_start_api_package(), False)
        await client.write_gatt_char(API_CHAR_UUID, get_default_api_config_package(), False)
        print("Streaming data (10 seconds)...")

        start = time.time()
        packet_count = 0
        while time.time() - start < 10:
            all_data = protocol.queue.pop_all()
            for pkg in all_data:
                if isinstance(pkg, DataPackage):
                    packet_count += 1
                    if packet_count <= 5 or packet_count % 100 == 0:
                        print(
                            f"  [{packet_count}] gyro=({pkg.gyro.x:.2f}, {pkg.gyro.y:.2f}, {pkg.gyro.z:.2f}) "
                            f"acc=({pkg.acc.x:.2f}, {pkg.acc.y:.2f}, {pkg.acc.z:.2f})"
                        )
                else:
                    print(f"  Non-DataPackage: {type(pkg).__name__}: {pkg}")
            await asyncio.sleep(0.05)

        await client.stop_notify(API_CHAR_UUID)

    print(f"\nDone. Received {packet_count} DataPackage packets in 10 seconds.")


def main():
    parser = argparse.ArgumentParser(description="Test Genki Wave connection")
    parser.add_argument("--ble-address", type=str, required=True)
    args = parser.parse_args()
    asyncio.run(run(args.ble_address))


if __name__ == "__main__":
    main()
