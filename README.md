# Genki LTX — Real-Time Sensor Data Viewer

A Python tool that streams real-time sensor data from a [Genki Wave](https://genkiinstruments.com/products/wave) ring (IMU) and a [Polar H10](https://www.polar.com/en/sensors/h10-heart-rate-sensor) chest strap (heart rate) over Bluetooth, displaying it in the terminal.

**Last updated:** 2026-02-16T14:10Z

## Supported Devices

| Device | Data | Script |
|--------|------|--------|
| Genki Wave ring | Gyroscope, accelerometer, magnetometer, euler angles, quaternion, button events | `stream.py`, `dashboard.py` |
| Polar H10 strap | Heart rate (BPM), RR intervals (ms), accelerometer | `polar_live.py`, `dashboard.py` |

## What It Shows

### Genki Wave (IMU)
- **Gyroscope** (rad/s) — angular velocity on X, Y, Z
- **Accelerometer** (m/s²) — acceleration on X, Y, Z
- **Linear Acceleration** (m/s²) — acceleration minus gravity
- **Magnetometer** (µT) — magnetic field on X, Y, Z
- **Euler Angles** (degrees) — roll, pitch, yaw
- **Quaternion** — current pose as w, x, y, z
- **Peak detection** — whether a peak motion was detected
- **Button events** — last button press on the Wave

### Polar H10 (Heart Rate)
- **Heart Rate** (BPM) — beats per minute
- **RR Intervals** (ms) — time between heartbeats

## Setup

```bash
# 1. Create and activate a virtual environment
python3 -m venv venv
source venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt
```

### Linux Bluetooth Permissions

On Linux, you may need to add your user to the `bluetooth` group:

```bash
sudo usermod -aG bluetooth $USER
# Then log out and back in
```

Ensure Bluetooth is running:

```bash
sudo rfkill unblock bluetooth
sudo systemctl start bluetooth
sudo systemctl enable bluetooth
```

## Discovering Devices

```bash
source venv/bin/activate
python discover.py
```

This scans for both Wave and Polar H10 devices (paired and advertising).

## Connecting Your Genki Wave

### Step 1: Pair the Wave (one-time setup)

Power on your Genki Wave ring and pair it via your system's Bluetooth settings (e.g. KDE Bluetooth panel).

### Step 2: Disconnect from system Bluetooth

**Important:** Before running the streaming script, **disconnect** the Wave from your system's Bluetooth manager (but keep it paired). The `genki-wave` library uses `bleak` to establish its own direct GATT connection, which conflicts with an existing system-level connection.

In KDE: Open Bluetooth settings → click on "Wave" → click "Disconnect" (do NOT remove/unpair).

### Step 3: Find the BLE address

```bash
python discover.py
```

### Step 4: Stream IMU data

```bash
python stream.py --ble-address D5:73:DB:85:B4:A1
```

Replace `D5:73:DB:85:B4:A1` with your actual device address.

The terminal will show a live dashboard with all sensor data updating in real-time. Press **Ctrl+C** to stop.

### Serial Connection (alternative)

If using a USB serial cable instead of Bluetooth:

```bash
python stream.py --serial
```

## Connecting Your Polar H10

### Step 1: Wear the strap

The Polar H10 **must be worn** (skin contact with the electrodes) for it to advertise via Bluetooth. Wet the electrode area slightly for better contact.

### Step 2: Prevent system Bluetooth interference

**Critical on Linux:** When the Polar H10 connects, your system Bluetooth manager (e.g. KDE) may pop up a "Trust and Authorize" dialog. **Click "Deny"** — if the system grabs the connection, it will block the Python script from subscribing to heart rate notifications (`NotPermitted: Notify acquired` error).

If you accidentally trusted the device, fix it with:

```bash
bluetoothctl untrust XX:XX:XX:XX:XX:XX
bluetoothctl disconnect XX:XX:XX:XX:XX:XX
```

### Step 3: Find the BLE address

```bash
python discover.py
```

Or manually:

```bash
bluetoothctl devices
```

### Step 4: Stream heart rate data

```bash
python polar_live.py --address 24:AC:AC:14:94:29
```

Replace with your actual Polar H10 address. You should see:

```
Connecting to Polar H10 at 24:AC:AC:14:94:29...
Found device: Polar H10 1494293E
Connected: True
[18:37:54.861] HR: 66 BPM | RR: [934.6]
[18:37:55.849] HR: 65 BPM | RR: [923.8, 918.0]
```

Press **Ctrl+C** to stop.

## Dashboard (GUI)

The dashboard provides a graphical interface that displays live data from both devices simultaneously using PyQt6 and pyqtgraph.

The Wave connection uses `BleakScanner` + `BleakClient` + `ProtocolThread` (sync, thread-safe queue) on a dedicated BLE thread. A `QTimer` polls the thread-safe queue from the Qt main thread at ~50 Hz. This bypasses the library's `ReaderThreadBluetooth` which doesn't work with `bleak>=0.20` on Linux (it passes a raw address string to `BleakClient` without scanning first, causing the D-Bus connection to hang).

```bash
source venv/bin/activate
python dashboard.py
```

- Enter the Genki Wave BLE address and click **Connect Wave**
- Leave the Polar H10 address empty for auto-scan, or enter it manually, then click **Connect Polar**
- Real-time plots show gyroscope, accelerometer, magnetometer (Wave) and accelerometer + heart rate (Polar H10)

## Options

### stream.py (Genki Wave)

| Flag | Description |
|------|-------------|
| `--ble-address ADDR` | Bluetooth address of the Wave |
| `--serial` | Use serial connection instead of BLE |
| `--refresh-rate HZ` | Display refresh rate, default 30 Hz |

### polar_live.py (Polar H10)

| Flag | Description |
|------|-------------|
| `--address ADDR` | Bluetooth address of the Polar H10 |

## Project Structure

| File | Purpose |
|------|---------|
| `dashboard.py` | PyQt6 GUI dashboard — live plots for both Wave and Polar H10 |
| `discover.py` | Scan for Wave and Polar H10 devices via BLE |
| `stream.py` | CLI entry point — connects to Wave and starts terminal IMU display |
| `polar_live.py` | CLI entry point — stream heart rate data from Polar H10 |
| `polar_h10.py` | Polar H10 BLE connection and HR/ACC data parsing module |
| `imu_callback.py` | Custom callback that captures IMU data from Wave |
| `display.py` | Rich-based terminal UI for real-time IMU data |
| `test_wave.py` | Standalone test — connect to Wave and print packets for 10 s |
| `debug_stream.py` | Debug script for raw Wave data output |
| `requirements.txt` | Python dependencies |

## Dependencies

- [genki-wave](https://pypi.org/project/genki-wave/) — official Python API for the Genki Wave
- [bleak](https://pypi.org/project/bleak/) — Bluetooth Low Energy library (used by genki-wave and Polar H10)
- [rich](https://pypi.org/project/rich/) — terminal UI library
- [PyQt6](https://pypi.org/project/PyQt6/) — Qt6 GUI framework (dashboard)
- [pyqtgraph](https://pypi.org/project/pyqtgraph/) — real-time plotting (dashboard)
- Python 3.10+

## Troubleshooting

### General
- **Permission errors on Linux** — Add your user to the `bluetooth` group (see Setup above)

### Genki Wave
- **"No Wave devices found"** — Make sure the Wave is powered on and not connected to another app (Softwave, etc.)
- **"Scanner didn't find device"** — The Wave uses a random BLE address that can change. Run `python discover.py` or `bluetoothctl devices` to find the current address.
- **Connection drops** — Keep the Wave within ~5m of your computer

### Polar H10
- **"Polar H10 not found"** — The strap must be worn (skin contact). Wet the electrodes slightly.
- **`NotPermitted: Notify acquired`** — The system Bluetooth manager grabbed the notification channel. Run:
  ```bash
  bluetoothctl untrust <ADDRESS>
  bluetoothctl disconnect <ADDRESS>
  ```
  Then try again, and **deny** any system authorization dialogs.
- **`failed to discover services, device disconnected`** — The strap briefly connected but dropped. Remove cached data and retry:
  ```bash
  bluetoothctl remove <ADDRESS>
  sudo systemctl restart bluetooth
  # Wait 3 seconds, then run polar_live.py again
  ```
- **Device connected to phone** — BLE devices usually allow only one connection. Disconnect from Polar Beat/Flow or turn off phone Bluetooth.

## Changelog

### 2026-02-16T14:13Z — Smooth Polar H10 accelerometer data
- **Problem:** Polar H10 ACC data appeared in large chunks (~1 s intervals) on the dashboard plot. The Polar PMD protocol batches ~25 samples per BLE notification (~1 packet/second), but the dashboard was (a) only using the last sample from each batch and (b) updating the plot via a Qt signal that fired once per BLE notification — so the graph jumped forward ~1 second at a time.
- **Fix:** Switched Polar ACC to the same **polling model** used by the Wave: the BLE `on_acc` callback pushes all individual samples (with interpolated 40 ms timestamps at 25 Hz) into a thread-safe `queue.Queue`. A `QTimer` (`_polar_timer`) polls this queue at ~50 Hz (every 20 ms) from the Qt thread, draining available samples and updating the plot. This produces smooth, continuous accelerometer traces instead of jerky 1-second jumps.
