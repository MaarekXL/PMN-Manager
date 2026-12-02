# PMN-Manager

PMN-Manager displays PC hardware metrics over Wi-Fi on the non-touch Waveshare ESP32-S3-LCD-4.3 (800 × 480). Agents are available for Debian and Windows 11. Use the web interface to configure Wi-Fi and select a PC.

[Setup guide](PC_STATS.md) · [Windows installer](https://github.com/MaarekXL/PMN-Manager/releases/tag/windows-agent-v1.3.2) · [Debian and firmware backlog](agent/TODO-DEBIAN-FIRMWARE.md)

![PMN firmware preview showing PC performance and local weather](docs/images/pmn-dashboard.png)

*Firmware preview*

## Build on Debian

Install Python 3 and its `venv` module, then run these commands from the repository root.

```sh
python3 -m venv .pio/venv
.pio/venv/bin/pip install platformio==6.1.19
.pio/venv/bin/pio run
```

The application image is `.pio/build/pc_stats/firmware.bin`. ESP-IDF is rebuilt with 64-byte data-cache lines for the RGB bounce buffers.

The display code comes from KControl. Build the original Keryx firmware with the `waveshare_esp32_s3_lcd_4_3` environment. [KControl](https://github.com/MaarekXL/KControl)
