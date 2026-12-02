# PMN-Manager

PMN-Manager displays PC hardware metrics and local weather over Wi-Fi on the non-touch Waveshare ESP32-S3-LCD-4.3 (800 × 480). Telemetry agents are available for Debian and Windows 11.

[Setup and flashing](PC_STATS.md) · [Windows agent guide](agent/README-Windows.md) · [Windows installer](https://github.com/MaarekXL/PMN-Manager/releases/tag/windows-agent-v1.3.3)

![PMN dashboard showing PC performance and local weather](docs/images/pmn-dashboard.png)

## Build on Debian

Install Python 3 and its `venv` module, then run these commands from the repository root.

```sh
python3 -m venv .pio/venv
.pio/venv/bin/pip install platformio==6.1.19
.pio/venv/bin/pio run
```

The build produces `.pio/build/pc_stats/firmware.bin`. The ESP-IDF configuration uses 64-byte data cache lines for the RGB bounce buffers.
