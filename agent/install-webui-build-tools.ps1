[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ToolDirectory,
    [string]$Python = 'python'
)

$ErrorActionPreference = 'Stop'
$directory = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ToolDirectory)
$null = New-Item -ItemType Directory -Force -Path $directory
$base = 'https://github.com/microsoft/webui/releases/download/v3.3.0/'
$assets = @{
    'webui-win32-x64.exe' = '386c9a03ee02ec3d7e137894aa637536ca4333486eabce17046257feee872042'
    'microsoft_webui-3.3.0-cp311-abi3-win_amd64.whl' = '3b7e0a07266cff4a50d477ea9561a6085fa3257fd15544c62d1c705f7df80278'
}
foreach ($name in $assets.Keys) {
    $file = Join-Path $directory $name
    if (-not (Test-Path -LiteralPath $file) -or
        (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $assets[$name]) {
        Invoke-WebRequest ($base + $name) -OutFile $file
    }
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $assets[$name]) {
        throw "Unexpected WebUI 3 checksum for $name."
    }
}
& $Python -m pip install (Join-Path $directory 'microsoft_webui-3.3.0-cp311-abi3-win_amd64.whl')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the verified Microsoft WebUI 3 runtime.' }
