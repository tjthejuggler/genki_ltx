"""Discover Genki Wave and Polar H10 devices via Bluetooth.

Run this script to find the BLE address of your devices.
You'll need the address to run the streaming scripts.
"""

import asyncio
import subprocess


async def scan_for_devices():
    """Scan for advertising BLE devices using bleak."""
    from bleak import BleakScanner

    print("Scanning for advertising BLE devices (5 seconds)...")
    devices = await BleakScanner.discover(timeout=5.0)
    wave_devices = [d for d in devices if d.name and "Wave" in d.name]
    polar_devices = [d for d in devices if d.name and "Polar" in d.name]
    return wave_devices, polar_devices


def get_paired_devices():
    """Check already-paired devices via bluetoothctl (Linux)."""
    try:
        result = subprocess.run(
            ["bluetoothctl", "devices"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        lines = result.stdout.strip().splitlines()
        wave_devices = []
        polar_devices = []
        for line in lines:
            # Format: "Device XX:XX:XX:XX:XX:XX Name"
            parts = line.split(" ", 2)
            if len(parts) < 3:
                continue
            dev = {"address": parts[1], "name": parts[2]}
            if "Wave" in line:
                wave_devices.append(dev)
            elif "Polar" in line:
                polar_devices.append(dev)
        return wave_devices, polar_devices
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return [], []


async def discover():
    # Check paired devices (works even when already connected)
    paired_wave, paired_polar = get_paired_devices()

    if paired_wave:
        print(f"Found {len(paired_wave)} paired Wave device(s):\n")
        for dev in paired_wave:
            print(f"  Name:    {dev['name']}")
            print(f"  Address: {dev['address']}")
            print(f"  Status:  Paired (use with stream.py --ble-address)")
            print()

    if paired_polar:
        print(f"Found {len(paired_polar)} paired Polar device(s):\n")
        for dev in paired_polar:
            print(f"  Name:    {dev['name']}")
            print(f"  Address: {dev['address']}")
            print(f"  Status:  Paired (use with polar_live.py --address)")
            print()

    # Also scan for advertising devices
    scanned_wave, scanned_polar = await scan_for_devices()

    if scanned_wave:
        print(f"Found {len(scanned_wave)} advertising Wave device(s):\n")
        for device in scanned_wave:
            print(f"  Name:    {device.name}")
            print(f"  Address: {device.address}")
            print()

    if scanned_polar:
        print(f"Found {len(scanned_polar)} advertising Polar device(s):\n")
        for device in scanned_polar:
            print(f"  Name:    {device.name}")
            print(f"  Address: {device.address}")
            print()

    if not any([paired_wave, paired_polar, scanned_wave, scanned_polar]):
        print("No Wave or Polar devices found.")
        print("Make sure your device is powered on and in range.")
        print("  - Genki Wave: power on the ring")
        print("  - Polar H10: wear the strap (needs skin contact)")
        print("Try pairing first via your system's Bluetooth settings.")


if __name__ == "__main__":
    asyncio.run(discover())
