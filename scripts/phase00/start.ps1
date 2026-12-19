[CmdletBinding()]
param(
    [switch]$Detach,
    [switch]$OpenBrowser
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
$deeptutor = Join-Path $repoRoot ".venv\Scripts\deeptutor.exe"
$webModules = Join-Path $repoRoot "web\node_modules"
$toolRoot = Join-Path ([Environment]::GetFolderPath("LocalApplicationData")) "DeepTutor\tools"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Python virtual environment not found. Run: python -m venv .venv"
}
if (-not (Test-Path -LiteralPath $deeptutor)) {
    throw "DeepTutor CLI not found. Install requirements and the editable package first."
}
if (-not (Test-Path -LiteralPath $webModules)) {
    throw "Web dependencies not found. Run npm ci --legacy-peer-deps in web\."
}

$nodeRoot = Get-ChildItem -LiteralPath $toolRoot -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like "node-v22.*-win-x64" -and (Test-Path (Join-Path $_.FullName "node.exe")) } |
    Sort-Object Name -Descending |
    Select-Object -First 1
if (-not $nodeRoot) {
    throw "DeepTutor Node.js 22 LTS was not found under $toolRoot."
}

$nodeVersion = & (Join-Path $nodeRoot.FullName "node.exe") --version
if ($nodeVersion -notmatch "^v22\.") {
    throw "Expected Node.js 22 LTS, found $nodeVersion at $($nodeRoot.FullName)."
}

$env:DEEPTUTOR_HOME = $repoRoot
$env:Path = "$($nodeRoot.FullName);$env:Path"
Set-Location $repoRoot

$launcherArgs = @("start")
if ($Detach) {
    $launcherArgs += "--detach"
}
if (-not $OpenBrowser) {
    $launcherArgs += "--no-browser"
}

Write-Host "Repository: $repoRoot"
Write-Host "Runtime home: $env:DEEPTUTOR_HOME"
Write-Host "Node.js: $nodeVersion"
Write-Host "Running: deeptutor $($launcherArgs -join ' ')"

& $deeptutor @launcherArgs
exit $LASTEXITCODE
