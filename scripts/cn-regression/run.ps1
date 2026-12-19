[CmdletBinding()]
param(
    [ValidateSet("QUICK", "CORE", "FULL")]
    [string]$Mode = "QUICK",
    [ValidateRange(1, 86400)]
    [int]$StepTimeoutSeconds = 1800
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
& $python (Join-Path $PSScriptRoot "run_modes.py") $Mode --timeout $StepTimeoutSeconds
exit $LASTEXITCODE
