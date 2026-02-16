"""Debug script to test Wave connection without the display.
Prints raw data packets to stdout.
"""

import sys

from genki_wave.callbacks import ButtonAndDataPrint
from genki_wave.asyncio_runner import run_asyncio_bluetooth


def main():
    if len(sys.argv) < 2:
        print("Usage: python debug_stream.py <BLE_ADDRESS>")
        print("Example: python debug_stream.py EF:AA:3B:81:E7:D7")
        sys.exit(1)

    ble_address = sys.argv[1]
    print(f"Connecting to Wave at {ble_address}...")
    print("(Data will print every 2 seconds once connected)")

    callback = ButtonAndDataPrint(print_data_every_n_seconds=2)
    run_asyncio_bluetooth([callback], ble_address)


if __name__ == "__main__":
    main()
