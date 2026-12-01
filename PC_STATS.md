# PMN-Manager

English PC dashboard for the original non-touch Waveshare ESP32-S3-LCD-4.3.

## Build the firmware

Follow the [Debian build instructions](README.md#build-on-debian). PlatformIO builds the `pc_stats` environment by default. Save a full flash backup before uploading a new firmware to a previously configured board.

The display reads the Wi-Fi profile from Keryx Display if one exists. On a new board, join the `PMN-MANAGER-xxxxxx` network using the address and password shown on the display. Once connected to your LAN, open the settings address in the footer and go to **PCs** to choose a source. The selection survives restarts. PC `0` is selected by default. If it stops reporting for ten seconds, the display shows `OFFLINE` until that PC returns or you select another one.

## Administration

Open the address in the display's footer. On the setup access point, open `http://192.168.4.1/`. The initial web username and password are both `root`. The access point password is displayed separately on the screen.

- **Overview** shows the network, display status and selected PC, and lets you restart the display.
- **PCs** lists agents as they send valid telemetry. It shows each PC's status, source IP and time since its last packet. Select **Show on display** to change the active PC. **Waiting for first packet** means the display has not received telemetry from that ID since boot. Give every agent a unique ID.
- **Wi-Fi** scans for nearby 2.4 GHz networks. Select a result or enter a hidden network name manually, then enter its password. The display restarts to test the connection and only replaces its saved network if the test succeeds. If the test fails, it tries the previous network and falls back to the setup access point when it cannot connect.
- **Account** changes the web password and ends the current session. Sign out from the navigation bar when finished.

## Flash the existing Waveshare board

For a board running from `app0` with the [matching partition table](partitions_16mb.csv), the application starts at `0x10000`. Flashing only that partition preserves the existing bootloader, partition table and Wi-Fi settings. Run these commands from the repository root after building the firmware. Adjust the serial port if needed.

```bash
esp="$PWD/.pio-core/penv/bin/esptool"
firmware="$PWD/.pio/build/pc_stats/firmware.bin"
port=/dev/ttyACM0
umask 077
backup_dir="$PWD/../pmn-manager-backups"
backup="$backup_dir/esp32-original-$(date +%Y%m%d-%H%M%S).bin"

test -s "$firmware" &&
install -d -m 700 "$backup_dir" &&
"$esp" --chip esp32s3 --port "$port" --before usb-reset --after watchdog-reset --baud 230400 \
  read-flash 0x0 0x1000000 "$backup" &&
test "$(stat -c %s "$backup")" -eq 16777216 &&
sha256sum "$backup" > "$backup.sha256"
```

A large USB transfer can stall during backup. A complete dump assembled from verified 256 KiB blocks can be used in the same way. Set `backup` to the verified 16 MiB image if you already have one. Run the application write separately.

```bash
test "$(stat -c %s "$backup")" -eq 16777216 &&
sha256sum --check "$backup.sha256" &&
"$esp" --chip esp32s3 --port "$port" --before usb-reset --after watchdog-reset --baud 115200 \
  write-flash 0x10000 "$firmware"
```

Keep the backup private because it contains the stored Wi-Fi profile. If the board stays in the bootloader, press RESET or power-cycle it after the command finishes. If it fails to connect for flashing, hold BOOT while power-cycling to enter download mode and check the port name again. [Waveshare flashing guide](https://docs.waveshare.com/ESP32-S3-Touch-LCD-4.3/Firmware-Flashing)

## RGB stability

PMN-Manager uses a 14 MHz pixel clock for the Waveshare 800 × 480 RGB panel. Two panel frame buffers run in LVGL direct mode, and the refresh worker waits for the driver to release the previous frame buffer before LVGL can reuse it. The first draw goes to the inactive buffer. Ordinary telemetry redraws changed regions at most once per second. The firmware requests two 20-line bounce buffers and falls back to 10 lines if DMA-capable internal memory is limited. ESP-IDF uses 64-byte data cache lines for RGB bounce buffer transfers and can resynchronize DMA during VSYNC. Look for `Display: ESP32-S3 data cache line size is 64 bytes` on the serial console at 115200 baud after boot. Long-running stability must be verified on the physical display. [Waveshare hardware documentation](https://docs.waveshare.com/ESP32-S3-Touch-LCD-4.3) · [Espressif RGB drift guidance](https://docs.espressif.com/projects/esp-faq/en/latest/software-framework/peripherals/lcd.html#why-do-i-get-drift-overall-drift-of-the-display-when-esp32-s3-is-driving-an-rgb-lcd-screen)

## Run the Debian agent

Install `python3-psutil` on each Debian machine. The optional `intel-gpu-tools` package supplies extra Intel i915 measurements when your account has access to its performance counters. Unavailable measurements are shown as dashes. A PC can report ordinary system metrics with an unprivileged account.

```sh
python3 agent/pc_stats_agent.py --sample
python3 agent/pc_stats_agent.py 192.0.2.10 --id 0
```

Replace the example address with the IP shown on your display. On additional PCs, choose a different ID from `1` to `15`. `--name` overrides the hostname, `--storage` accepts `all` or a filesystem mount point, and `--interface` selects a network interface.

## Start the Debian agent at boot

Install the agent and its service definition from this directory. Set `PC_STATS_DISPLAY` in `/etc/pc-stats-agent.conf` to the address shown on your display, then enable the service when your display is running PMN-Manager.

```sh
sudo install -Dm 0644 agent/pc_stats_agent.py /usr/local/lib/pmn-manager/pc_stats_agent.py
sudo install -m 0644 agent/pc-stats-agent.service /etc/systemd/system/pc-stats-agent.service
sudo test -e /etc/pc-stats-agent.conf || sudo install -m 0644 agent/pc-stats-agent.conf.example /etc/pc-stats-agent.conf
sudoedit /etc/pc-stats-agent.conf
sudo systemctl daemon-reload
sudo systemctl enable --now pc-stats-agent.service
```

The system service starts before login and restarts after failures. It runs with a dynamic, unprivileged user, which needs read access to the agent script and its parent directories. Power and GPU performance counters that require additional privileges appear as unavailable. Check the service with `systemctl status pc-stats-agent.service` or `journalctl -u pc-stats-agent.service`.

The dashboard's `STORAGE` panel adds used space and usable capacity across mounted local disk filesystems by default. It counts each filesystem once and skips swap, unmounted partitions, RAM disks, loop images, and network filesystems. To monitor only `/home`, `/var`, or another mount point, set `PC_STATS_STORAGE` in `/etc/pc-stats-agent.conf` and run `sudo systemctl restart pc-stats-agent.service`.

## Run the Windows agent

Download the [Windows 11 x64 installer](https://github.com/MaarekXL/PMN-Manager/releases/tag/windows-agent-v1.2.0) and enter your display's address in PMN Manager. Use the notification-area icon to open settings, manage automatically detected GPUs and change their PC IDs. The agent uses the same UDP protocol and supports NVIDIA, Intel and AMD adapters. See the [Windows build and setup guide](agent/README-Windows.md).

## UDP format

The agent sends one compact JSON object per datagram to the display on UDP port `42100`. The minimum envelope is `{"v":1,"id":0,"name":"debian13"}`. Metrics can be omitted or set to `null` when unavailable. The agent's `--sample` output shows the complete schema and the values available on that PC. Temperatures use Celsius, power uses watts, frequencies use MHz, capacities use GiB, and network rates use MB/s. The firmware accepts datagrams below 1024 bytes.
