# PMN-Manager

PMN-Manager displays PC hardware statistics over Wi-Fi on the non-touch Waveshare ESP32-S3-LCD-4.3 (800 × 480). It includes English display and administration interfaces and a lightweight Debian agent that can start with systemd.

- View CPU, GPU, memory, storage, network and power status when the host exposes those measurements.
- Use the web portal to configure Wi-Fi, select a reporting PC and change the administrator password.
- Assign a unique ID to each PC. The display selects PC 0 by default and shows `OFFLINE` when its data stops arriving.

## Build on Debian

Install Python 3 and its `venv` module, then run these commands from the repository root.

```sh
python3 -m venv .pio/venv
.pio/venv/bin/pip install platformio==6.1.19
.pio/venv/bin/pio run
```

The application image is `.pio/build/pc_stats/firmware.bin`. ESP-IDF is rebuilt with 64-byte data-cache lines for the RGB bounce buffers.

See the [setup guide](PC_STATS.md) for flashing, adding PCs and installing the Debian or Windows agent. The guide also documents the UDP telemetry format. Download the [Windows installer](https://github.com/MaarekXL/PMN-Manager/releases/tag/windows-agent-v1.1.0) or see the [Debian and firmware backlog](agent/TODO-DEBIAN-FIRMWARE.md).

The firmware is based on the Waveshare display code from the KControl project. The `waveshare_esp32_s3_lcd_4_3` build environment still builds the original Keryx display firmware. [KControl](https://github.com/MaarekXL/KControl)
