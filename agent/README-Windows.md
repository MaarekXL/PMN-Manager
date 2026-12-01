# PMN Manager Agent for Windows 11

Run the [Windows installer](https://github.com/MaarekXL/PMN-Manager/releases/tag/windows-agent-v1.2.0) and open **PMN Manager**. Installation is per user. The English settings UI uses [Microsoft WebUI 3](https://microsoft.github.io/webui/) and the system [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/). On an upgrade from 1.0.0, the agent imports the existing destination and GPU IDs. Version 1.1.0 settings carry over directly.

Open **Settings** to enter the display’s IPv4 address or host name and UDP port (**42100** by default). Open **Overview** to review the detected GPUs and click **Apply settings**. One enabled GPU occupies one PC ID. Reserve distinct IDs across all computers connected to the same display.

| PC | Detected GPU to enable | Suggested PC ID |
|---|---|---:|
| Local workstation | NVIDIA GeForce RTX 4070 | 0 |
| Local workstation | Intel UHD Graphics 770 | 1 |
| Techmaster | Intel Arc A750 | 2 |
| Techmaster | AMD Radeon RX 7600 | 3 |

Use **PC ID** on a GPU card to set its ID or swap two local assignments after reviewing the proposed change. Select the dash to release an ID. Check the display’s **PCs** page before changing IDs shared with other computers. Temporarily unavailable GPUs keep their IDs. GPUs first detected after initial setup remain disabled until enabled. A single PC can use up to 16 IDs if they are available on the display.

## Notification area

Click the PARMETON icon to open settings, or right-click for **Start telemetry**, **Pause telemetry**, **Diagnostics**, **Open logs** and **Exit**. Check the taskbar’s hidden-icons area if needed. Closing the window keeps the agent running in the notification area. Enable **Start PMN Manager when I sign in to Windows** in settings to launch it at sign-in.

The **Sending** status means that Windows accepted the UDP send. Verify reception in **PCs** on the display. Diagnostics records the last send and provides a shortcut to that page. Unavailable sensor measurements appear as dashes on the display. The agent monitors NVIDIA, Intel and AMD drivers; readings depend on the active driver and hardware. Windows 11 x64 is the tested target. Windows on Arm can use x64 emulation, subject to driver compatibility.

## Command-line diagnostics

Open PowerShell in `%LOCALAPPDATA%\Programs\PMN Manager Agent` or your chosen installation folder.

```powershell
.\PMN-Agent.exe --list-gpus
.\PMN-Agent.exe --installed --sample
.\PMN-Agent.exe --stop-installed
```

The standalone command-line agent also accepts a target and GPU options directly. See `PMN-Agent.exe --help`.

## Unattended installation

```powershell
.\PMN-Manager-Agent-Setup-1.2.0-x64.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DISPLAY=192.0.2.10 /PCID=2 /PCNAME=Techmaster /GPU=A750 '/GPU2=RX 7600' /GPUID2=3 /TASKS=autostart
```

The address is an example. Use `/TASKS=!autostart` to turn off Windows sign-in startup. `/UDPPORT=42100` selects a custom port. An unattended install with startup enabled launches the agent in the notification area. When startup is disabled, open **PMN Manager** to apply the provisioned settings. Omitted connection options retain their existing values on upgrade.

## Build from source

Use Windows x64 Python, the .NET 10 SDK and Inno Setup 6.7.4.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install psutil==7.2.2 pyinstaller==6.22.3 Pillow==12.2.0 pystray==0.19.5
.\agent\install-webui-build-tools.ps1 -Python .\.venv\Scripts\python.exe -ToolDirectory .\build\webui-tools
.\agent\build-windows-installer.ps1 -Python .\.venv\Scripts\python.exe -ISCC 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' -WebUICli .\build\webui-tools\webui-win32-x64.exe -OutputDirectory .\dist -BuildDirectory .\build
```
