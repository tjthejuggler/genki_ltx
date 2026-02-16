"""Stream real-time heart rate data from a Polar H10 chest strap.

Usage:
    # Auto-scan for Polar H10:
    python polar_live.py

    # Connect directly to known address:
    python polar_live.py --address 24:AC:AC:14:94:29
"""

import argparse
import asyncio
import signal

from polar_h10 import PolarH10Callback, connect_and_stream, find_polar_h10


def print_hr(hr: int, rr: list[float]) -> None:
    """Print heart rate data to stdout."""
    import datetime
    now = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
    output = f"[{now}] HR: {hr} BPM"
    if rr:
        output += f" | RR: {rr}"
    print(output, flush=True)


async def run(address: str = None):
    """Main async entry point."""
    if not address:
        print("Scanning for Polar H10...", flush=True)
        addr, name = await find_polar_h10()
        if not addr:
            print("Polar H10 not found. Make sure the strap is worn.", flush=True)
            print("Or specify address: python polar_live.py --address XX:XX:XX:XX:XX:XX")
            return
        print(f"Found {name} ({addr})", flush=True)
        address = addr

    callback = PolarH10Callback(on_hr_data=print_hr)
    stop_event = asyncio.Event()

    # Handle Ctrl+C
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGINT, stop_event.set)

    print(f"Connecting to Polar H10 at {address}...", flush=True)
    await connect_and_stream(address, callback, stop_event)
    print("\nDisconnected.", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Stream heart rate from Polar H10")
    parser.add_argument(
        "--address",
        type=str,
        default=None,
        help="BLE address of the Polar H10 (e.g. 24:AC:AC:14:94:29)",
    )
    args = parser.parse_args()

    try:
        asyncio.run(run(args.address))
    except KeyboardInterrupt:
        print("\nDisconnected.", flush=True)


if __name__ == "__main__":
    main()
