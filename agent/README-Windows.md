# PMN Manager Agent for Windows 11

Run the [Windows installer](https://github.com/MaarekXL/PMN-Manager/releases/tag/windows-agent-v1.3.3) and open **PMN Manager**. Installation is per user. The English settings UI uses [Microsoft WebUI 3](https://microsoft.github.io/webui/) and the system [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/). Upgrades preserve the destination and current GPU assignments. IDs saved before 1.3.0 are treated as **Fixed**.

Open **Settings** to enter the display’s IPv4 address or host name and UDP port (**42100** by default). Open **Overview** to review the detected GPUs and click **Apply settings**. One enabled GPU occupies one PC ID. Reserve distinct IDs across all computers connected to the same display.

| PC | Detected GPU to enable | Example fixed ID |
|---|---|---:|
| Local workstation | NVIDIA GeForce RTX 4070 | 8 |
| Local workstation | Intel UHD Graphics 770 | 9 |
| Techmaster | Intel Arc A750 | 10 |
| Techmaster | AMD Radeon RX 7600 | 11 |

In **Fixed** mode, use **PC ID** on a GPU card to set its ID or swap two local assignments after reviewing the proposed change. Select the dash to release an ID. Check the display’s **PCs** page before changing IDs shared with other computers. Temporarily unavailable GPUs keep their settings. GPUs first detected after initial setup remain disabled until enabled.

## Automatic PC IDs

1. Sign in to the updated Waveshare portal and generate a key under **PCs → Automatic PC IDs**.
2. In Windows **Settings**, enter the display address and paste the 32-character **Display pairing key**. In **Overview**, select **Automatic** and enable telemetry on each GPU you want to send. Click **Apply settings**.
3. Check each card for **Confirmed** and its assigned ID. The display selects an available slot in PC1–PC7. PC0 is normally reserved for the main Debian PC, and PC8–PC15 are fixed IDs. Use the **PCs** portal to select which PC to display on the LCD.

Windows protects the saved key for the current Windows user with DPAPI. Replace it in **Settings** after rotating the display key. A change to the destination address or port requires a key for that destination. **Unconfirmed** means a signed acknowledgement is missing. **Automatic pool full** means all seven automatic slots are occupied, even if a fixed ID is free. A previous ID may be shown as **Last confirmed**. Automatic mode keeps retrying discovery without sending unsigned telemetry. Select **Fixed** explicitly for displays that lack reservations.

See the [Windows protocol notes](WINDOWS-AUTOMATIC-IDS.md) and [UDP reservation specification](TELEMETRY-LEASES.md).

## Notification area

Click the PARMETON icon to open settings, or right-click for **Start telemetry**, **Pause telemetry**, **Diagnostics**, **Open logs** and **Exit**. Check the taskbar’s hidden-icons area if needed. Closing the window keeps the agent running in the notification area. Enable **Start PMN Manager when I sign in to Windows** in settings to launch it at sign-in.

**Sending** reports a local UDP send in Fixed mode. **Confirmed** reports a signed acknowledgement in Automatic mode. Diagnostics lists occupied IDs when the display returns a signed snapshot and provides a shortcut to its **PCs** page. Diagnostics also reports GPU identity conflicts and why CPU temperature or VRAM is unavailable. Unavailable measurements appear as dashes on the display. The agent supports NVIDIA, Intel and AMD drivers. Windows 11 x64 is the tested target.

## Dedicated GPU memory

Each GPU sample includes dedicated memory usage from Windows WDDM and the dedicated capacity reported by DXGI, in GiB. This uses adapter-wide counters and works independently of **Additional hardware sensors**. An integrated GPU may report only a small dedicated reservation. Its shared system memory is excluded. `--hardware-check` reports the VRAM readings or the reason they are unavailable for each adapter.

See the [Windows GPU memory telemetry notes](WINDOWS-GPU-MEMORY.md) for the firmware contract and an optional shared-memory extension.

## CPU temperature and PawnIO

Some processors, including the Ryzen 5 5500X3D, need access to [PawnIO](https://github.com/namazso/PawnIO.Setup/releases) for CPU temperature. Enable **Additional hardware sensors** in Settings. If Diagnostics reports `PawnIO access denied`, select **Run PMN Manager as administrator (Windows asks for approval)** in the installer. This optional setting is off on a new installation. The app asks for UAC approval when starting, including at sign-in if you enable that option. Open the app with your usual administrator-capable account so its existing settings and pairing remain accessible. If Windows does not grant elevation, telemetry starts with standard rights. **Diagnostics** shows the current Windows privilege level.

To start one elevated session manually, exit PMN Manager from the tray and run this command from an elevated PowerShell on the same account. If an older elevated PMN Manager is still running, close it from its tray menu before upgrading.

```powershell
& "$env:LOCALAPPDATA\Programs\PMN Manager Agent\PMN-Agent-Background.exe" --tray
```

## Command-line diagnostics

Open PowerShell in `%LOCALAPPDATA%\Programs\PMN Manager Agent` or your chosen installation folder.

```powershell
.\PMN-Agent.exe --list-gpus
.\PMN-Agent.exe --hardware-check
.\PMN-Agent.exe --installed --sample
.\PMN-Agent.exe --stop-installed
```

`--hardware-check` reports detected GPUs, slot reconciliation, sensor readings and PawnIO availability. It does not send telemetry or include the display pairing key. The standalone command-line agent also accepts a target and GPU options directly. See `PMN-Agent.exe --help`.

## Unattended installation

```powershell
.\PMN-Manager-Agent-Setup-1.3.3-x64.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DISPLAY=192.0.2.10 /PCID=10 /PCNAME=Techmaster /GPU=A750 '/GPU2=RX 7600' /GPUID2=11 /TASKS=autostart
```

The address is an example. Use `/TASKS=!autostart` to turn off Windows sign-in startup. `/UDPPORT=42100` selects a custom port. Use `/TASKS=autostart,administrator` to enable both options, or `/MERGETASKS=!administrator` to clear the elevation option while keeping other choices. An unattended upgrade keeps the saved choices unless task options are supplied. Standard sign-in mode starts the tray after unattended installation. With elevation selected, the agent waits for the next manual launch or sign-in so the user can approve UAC interactively. Omitted connection options retain their existing values on upgrade.

## Build from source

Use Windows x64 Python, the .NET 10 SDK and Inno Setup 6.7.4.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install psutil==7.2.2 pyinstaller==6.22.3 Pillow==12.2.0 pystray==0.19.5
.\agent\install-webui-build-tools.ps1 -Python .\.venv\Scripts\python.exe -ToolDirectory .\build\webui-tools
.\agent\build-windows-installer.ps1 -Python .\.venv\Scripts\python.exe -ISCC 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' -WebUICli .\build\webui-tools\webui-win32-x64.exe -OutputDirectory .\dist -BuildDirectory .\build
```
