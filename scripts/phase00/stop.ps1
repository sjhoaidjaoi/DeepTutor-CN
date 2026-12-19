[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$deeptutor = Join-Path $repoRoot ".venv\Scripts\deeptutor.exe"

if (-not (Test-Path -LiteralPath $deeptutor)) {
    throw "DeepTutor CLI not found at $deeptutor"
}

$env:DEEPTUTOR_HOME = $repoRoot
& $deeptutor stop --home $repoRoot
exit $LASTEXITCODE
