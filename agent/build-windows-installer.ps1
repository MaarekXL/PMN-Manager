[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$OutputDirectory,
    [Parameter(Mandatory)][string]$BuildDirectory,
    [Parameter(Mandatory)][string]$ISCC,
    [Parameter(Mandatory)][string]$WebUICli,
    [string]$Python = 'python',
    [ValidatePattern('^\d+\.\d+\.\d+$')][string]$AgentVersion = '1.3.3'
)

$ErrorActionPreference = 'Stop'
$out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
$build = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($BuildDirectory)
$payload = Join-Path $build 'payload'
$branding = Join-Path $build 'branding'
$null = New-Item -ItemType Directory -Force -Path $out, $build

& $Python (Join-Path $PSScriptRoot 'installer/branding.py') $branding
if ($LASTEXITCODE -ne 0) { throw 'PMN installer artwork generation failed.' }
& (Join-Path $PSScriptRoot 'build-windows.ps1') -Python $Python -OutputDirectory $payload `
    -BuildDirectory $build -Icon (Join-Path $branding 'PMN.ico') -IncludeBackground -WebUICli $WebUICli

dotnet nuget locals global-packages --list --force-english-output | ForEach-Object {
    if ($_ -match '^global-packages:\s*(.+)$') { $packageFolder = $Matches[1] }
}
if ($LASTEXITCODE -ne 0 -or -not $packageFolder) { throw 'The NuGet package folder could not be located.' }
& $Python (Join-Path $PSScriptRoot 'installer/notices.py') (Join-Path $payload 'licenses') $packageFolder `
    (Join-Path $build 'dotnet/obj/PMN-Sensors/project.assets.json') `
    (Join-Path $build 'dotnet/obj/PMN-WebView/project.assets.json')
if ($LASTEXITCODE -ne 0) { throw 'Third-party notice collection failed.' }

& $ISCC "/DAgentVersion=$AgentVersion" "/DPayloadDir=$payload" "/DBrandDir=$branding" "/DSetupOutput=$out" `
    (Join-Path $PSScriptRoot 'installer/PMN-Agent.iss')
if ($LASTEXITCODE -ne 0) { throw 'PMN installer compilation failed.' }
