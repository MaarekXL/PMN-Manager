# PMN-Manager

English PC dashboard for the original non-touch Waveshare ESP32-S3-LCD-4.3.

## Build the firmware

Follow the [Debian build instructions](README.md#build-on-debian). PlatformIO builds the `pc_stats` environment by default. Save a full flash backup before uploading a new firmware to a previously configured board.

On a new board, join the `PMN-MANAGER-xxxxxx` network using the information shown on the display. Open the IP address at the top of the screen and go to **PCs** to choose a source. The selection survives restarts. PC `0` is selected by default. If it stops reporting for ten seconds, the display shows `OFFLINE` until that PC returns or you select another one. The 24-hour `HH:MM` clock takes its time from the selected PC and keeps ticking between reports.

## Administration

Open the display's LAN address. On the setup access point, open `http://192.168.4.1/`. The initial web username and password are both `root`. The access point password is displayed on the screen.

- **Overview** shows the network, display status and selected PC, and lets you restart the display.
- **PCs** lists live telemetry sources, PC0, and the selected PC. **Refresh list** hides other entries after ten seconds without telemetry. Select **Show on display** to change the active PC. Give every reporting source a unique ID.
- **Wi-Fi** scans for nearby 2.4 GHz networks. Select a result or enter a hidden network name manually, then enter its password. The display restarts to test the connection and only replaces its saved network if the test succeeds. If the test fails, it tries the previous network and falls back to the setup access point when it cannot connect.
- **Account** changes the web password and ends the current session. Sign out from the navigation bar when finished.

## Weather

Sign in to the display portal and open **Weather**. Search for a city or postal code, then choose the result with the correct region and country. The display saves the city and refreshes the conditions every 30 minutes over the internet, including while the selected PC is offline. The screen shows the weather icon, outside temperature in °C and city name. When an update fails, it keeps the last reading and marks it as such.

The display uses HTTPS and network time for certificate validation. **Remove city** disables weather updates. Conditions use Météo-France AROME and ARPEGE models via the Open-Meteo public API for non-commercial use. [Open-Meteo](https://open-meteo.com/en/docs/meteofrance-api)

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
python3 agent/pc_stats_agent.py --list-gpus
python3 agent/pc_stats_agent.py 192.0.2.10 --id 0
```

Replace the example address with the IP shown on your display. On additional PCs, choose a different ID from `1` to `15`. `--name` overrides the hostname, `--storage` accepts `all` or a filesystem mount point, and `--interface` selects a network interface.

For multiple GPUs, use `--gpu-map 0000:00:02.0=0,0000:01:00.0=2` with the addresses reported by `--list-gpus`. An explicit map takes precedence over `--id`. Each mapped GPU gets its own PC ID. Use `off` to disable a mapping and `system=ID` for a slot without GPU statistics. GPU assignments follow PCI addresses when Linux changes its enumeration order, and absent GPUs keep their configured IDs. Try `--check` with your map to validate the configuration and list the local plan without sending packets. A single `--id` still uses the first Intel GPU if one is present and defaults to PC0.

AMD and Intel sensors use readable kernel interfaces. NVIDIA data uses `nvidia-smi` if the driver provides it. Install `pciutils` for readable PCI device names. Unavailable readings appear as dashes on the display.

The Debian agent reports VRAM used and total in GiB for each selected GPU when AMDGPU or `nvidia-smi` exposes both counters. On an AMD APU, the AMDGPU VRAM counters describe the BIOS-reserved RAM region. The separate GTT counters cover GPU-accessible system RAM. [Linux AMDGPU memory domains](https://github.com/torvalds/linux/blob/v6.12/include/uapi/drm/amdgpu_drm.h)

Intel integrated GPUs using `i915` can report reclaimable GPU buffers when the driver's debug counter is readable. The **VRAM** tile shows a single value with the **Shared · reclaimable** label. [Linux i915 debug counters](https://github.com/torvalds/linux/blob/v6.12/drivers/gpu/drm/i915/i915_debugfs.c)

## Start the Debian agent at boot

Install the agent and its service definition from this directory. Set `PC_STATS_DISPLAY` in `/etc/pc-stats-agent.conf` to the address shown on your display, then enable the service when your display is running PMN-Manager.

```sh
sudo install -Dm 0644 agent/pc_stats_agent.py /usr/local/lib/pmn-manager/pc_stats_agent.py
sudo install -Dm 0644 agent/pmn_lease.py /usr/local/lib/pmn-manager/pmn_lease.py
sudo install -m 0644 agent/pc-stats-agent.service /etc/systemd/system/pc-stats-agent.service
sudo test -e /etc/pc-stats-agent.conf || sudo install -m 0644 agent/pc-stats-agent.conf.example /etc/pc-stats-agent.conf
sudoedit /etc/pc-stats-agent.conf
sudo systemctl daemon-reload
sudo systemctl enable --now pc-stats-agent.service
```

The system service starts before login and restarts after failures. It runs with a dynamic, unprivileged user, which needs read access to the agent script and its parent directories. Power and GPU performance counters that require additional privileges appear as unavailable. Check the service with `systemctl status pc-stats-agent.service` or `journalctl -u pc-stats-agent.service`.

Set `PC_STATS_GPU_SLOTS` in `/etc/pc-stats-agent.conf` to persist a GPU map. Updating an existing installation preserves its `PC_STATS_ID` when the map is empty.

### Intel integrated GPU buffers

For an integrated `i915` adapter, expose its counter to the unprivileged agent with a read-only systemd drop-in. Find the card number under `/sys/class/drm` and check its `device` link against the PCI address from `--list-gpus`. The following example is for `card0`. Use the same card number in both paths and add a separate binding for each adapter you monitor.

```ini
[Service]
BindReadOnlyPaths=-/sys/kernel/debug/dri/0/i915_gem_objects:/run/pmn-i915/card0
```

Add it with `sudo systemctl edit pc-stats-agent.service`, then run `sudo systemctl restart pc-stats-agent.service`. The metric appears when the kernel exposes the counter in a supported format.

### Automatic IDs and delivery confirmation

Sign in to the Waveshare portal and generate a telemetry key under **PCs → Automatic PC IDs**. Copy the key over a trusted connection and store it in a protected file. The administration portal uses HTTP on the local network.

Pass the key with `--key-file /path/to/telemetry.key` for an interactive run. For systemd, save the key as `/etc/pmn-manager/telemetry.key` with mode `0600` and add this drop-in with `sudo systemctl edit pc-stats-agent.service`.

```ini
[Service]
LoadCredential=pmn-telemetry.key:/etc/pmn-manager/telemetry.key
```

Set `PC_STATS_GPU_SLOTS=0000:00:02.0=0,0000:01:00.0=auto` with your PCI addresses, then restart the service. Keeping PC0 explicit preserves the existing dashboard selection when that ID is available. Automatic requests use PC1–PC7. The firmware prefers each returning GPU's last saved slot when free. PC8–PC15 remain available for fixed IDs. A fixed assignment inside PC1–PC7 reduces the number of automatic slots available. The agent reports confirmed IDs, occupied IDs and failed acknowledgements in the journal. Configuring a key also confirms fixed IDs. Agents streaming to the previous firmware can keep using fixed IDs without a key.

The dashboard's `STORAGE` panel adds used space and usable capacity across mounted local disk filesystems by default. It counts each filesystem once and skips swap, unmounted partitions, RAM disks, loop images, and network filesystems. To monitor only `/home`, `/var`, or another mount point, set `PC_STATS_STORAGE` in `/etc/pc-stats-agent.conf` and run `sudo systemctl restart pc-stats-agent.service`.

## Run the Windows agent

Download the [Windows 11 x64 installer](https://github.com/MaarekXL/PMN-Manager/releases/tag/windows-agent-v1.3.3) and enter your display's address in PMN Manager. Choose **Fixed** or **Automatic** for each detected GPU. Pair an updated display to use automatic IDs in PC1–PC7. Fixed IDs remain available on previous firmware. See the [Windows build and setup guide](agent/README-Windows.md).

## UDP format

The agent sends one compact JSON object per datagram to the display on UDP port `42100`. The minimum envelope is `{"v":1,"id":0,"name":"debian13"}`. Metrics can be omitted or set to `null` when unavailable. The agent's `--sample` output shows the complete schema and the values available on that PC. Temperatures use Celsius, power uses watts, frequencies use MHz, capacities use GiB, and network rates use MB/s. The firmware accepts datagrams below 1024 bytes.

Agents can report dedicated GPU memory as `"vram":{"used":7.2,"total":12}` in GiB. Windows 1.3.3 already reports these values per GPU when available. The Debian agent can send `"gpu":{"reclaimable_mib":593.8}` for the integrated Intel buffer counter. The VRAM panel shows dashes when neither measurement is available. The clock field accepts `HH:MM` or `HH:MM:SS` in 24-hour format.

The first active sender retains its ID for ten seconds after its most recent accepted packet. The **PCs** page reports competing senders. Windows 1.x and Debian agents with fixed IDs can continue sending UDP v1. The [reservation protocol](agent/TELEMETRY-LEASES.md) adds signed discovery and acknowledgements on the same port.
