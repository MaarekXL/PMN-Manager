[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$OutputDirectory,
    [Parameter(Mandatory)][string]$BuildDirectory,
    [string]$Python = 'python',
    [string]$Icon,
    [string]$WebUICli,
    [switch]$IncludeBackground
)

$ErrorActionPreference = 'Stop'
$package = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
$build = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($BuildDirectory)
$null = New-Item -ItemType Directory -Force -Path $package, $build

& $Python -c 'import sysconfig; assert sysconfig.get_platform().lower() == "win-amd64"'
if ($LASTEXITCODE -ne 0) { throw 'Use an x64 Windows Python installation.' }

function Build-Agent([string]$Name, [string]$Mode) {
    $argsPyInstaller = @('--noconfirm', $Mode, '--onefile', '--noupx', '--name', $Name,
        '--specpath', $build, '--workpath', (Join-Path $build 'pyinstaller'), '--distpath', $package,
        '--hidden-import', 'pystray._win32',
        '--add-data', ((Join-Path $PSScriptRoot 'installer/p-mark.webp') + ':installer'))
    if ($Icon) { $argsPyInstaller += @('--icon', $Icon) }
    & $Python -m PyInstaller @argsPyInstaller (Join-Path $PSScriptRoot 'pc_stats_agent.py')
    if ($LASTEXITCODE -ne 0) { throw "$Name compilation failed." }
}

Build-Agent 'PMN-Agent' '--console'
if ($IncludeBackground) {
    if (-not $WebUICli) { throw 'Specify -WebUICli when building the desktop app.' }
    Build-Agent 'PMN-Agent-Background' '--windowed'
    $webui = Join-Path $package 'webui'
    $source = Join-Path $PSScriptRoot 'webui'
    $null = New-Item -ItemType Directory -Force -Path $webui
    & $WebUICli build $source --out $webui
    if ($LASTEXITCODE -ne 0) { throw 'Microsoft WebUI 3 compilation failed.' }
    foreach ($asset in @('settings.css', 'settings.js', 'hanken.woff2', 'unbounded.woff2')) {
        Copy-Item -LiteralPath (Join-Path $source $asset) -Destination $webui
    }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'installer/p-mark.webp') -Destination $webui

    $webviewArgs = @('publish', (Join-Path $PSScriptRoot 'windows-webview/PMN-WebView.csproj'),
        '-c', 'Release', '-r', 'win-x64', '--self-contained', 'true', '-p:PublishSingleFile=true',
        '-p:DebugType=None', '--artifacts-path', (Join-Path $build 'dotnet'), '-o', (Join-Path $package 'ui-host'))
    if ($Icon) { $webviewArgs += "-p:PmnIcon=$Icon" }
    dotnet @webviewArgs
    if ($LASTEXITCODE -ne 0) { throw 'PMN WebView2 host compilation failed.' }
}

dotnet publish (Join-Path $PSScriptRoot 'windows-sensors/PMN-Sensors.csproj') -c Release -r win-x64 `
    --self-contained true -p:PublishSingleFile=true -p:DebugType=None `
    --artifacts-path (Join-Path $build 'dotnet') -o (Join-Path $package 'sensors')
if ($LASTEXITCODE -ne 0) { throw 'PMN-Sensors compilation failed.' }

Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README-Windows.md') -Destination $package
