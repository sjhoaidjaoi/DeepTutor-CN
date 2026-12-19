[CmdletBinding()]
param(
    [int]$TimeoutSeconds = 600
)

$ErrorActionPreference = "Stop"
$utf8 = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = Join-Path $repo ".venv\Scripts\python.exe"
$preflight = Join-Path $PSScriptRoot "r3_preflight.py"
$suite = Join-Path $PSScriptRoot "r3_security_suite.py"
$output = Join-Path $repo "docs-cn\phase-01-r3"
$runRoot = Join-Path $repo (".pytest_tmp\r3-final-" + [Guid]::NewGuid().ToString("N"))

if (-not (Test-Path -LiteralPath $python)) {
    throw "Existing project interpreter not found: $python"
}
if (-not (Test-Path -LiteralPath $preflight) -or -not (Test-Path -LiteralPath $suite)) {
    throw "R3 security scripts are missing"
}

New-Item -ItemType Directory -Force -Path $output, $runRoot | Out-Null
& $python $preflight --scratch $runRoot --json (Join-Path $output "environment-preflight.json") --require-offline
if ($LASTEXITCODE -ne 0) {
    Write-Host "R3 preflight is BLOCKED. No security tests were started." -ForegroundColor Yellow
    $preflightPath = Join-Path $output "environment-preflight.json"
    try {
        $preflightText = Get-Content -LiteralPath $preflightPath -Raw -Encoding UTF8
        $preflightData = $preflightText | ConvertFrom-Json
    }
    catch {
        Write-Host "Unable to parse the UTF-8 environment preflight JSON; keeping BLOCKED." -ForegroundColor Yellow
        Write-Host "Preflight file: $preflightPath" -ForegroundColor Yellow
        exit 3
    }
    if ($preflightData.symlink_preflight_status -ne "PASS") {
        Write-Host "Required: enable Developer Mode so the real file, directory, and long-path symlink checks pass." -ForegroundColor Yellow
    }
    if ($preflightData.offline_preflight_status -ne "PASS") {
        Write-Host "Required: disconnect Wi-Fi, Ethernet, hotspot, and VPN adapters; keep local loopback available." -ForegroundColor Yellow
    }
    exit 3
}

& $python $suite --timeout $TimeoutSeconds
exit $LASTEXITCODE
