[CmdletBinding()]
param(
    [switch]$Staged,
    [string]$BaseRef = "",
    [string]$HeadRef = ""
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Push-Location $repoRoot
try {
    function Test-ForbiddenPath {
        param([string]$Path)
        if ($Path -match '^(data/|\.venv/|node_modules/|\.pytest_tmp/|\.next[^/]*/)') {
            return $true
        }
        if ($Path -match '(?:^|/)__pycache__/') {
            return $true
        }
        $leaf = Split-Path -Leaf $Path
        return $leaf -eq ".env" -or ($leaf.StartsWith(".env.") -and $leaf -ne ".env.example")
    }

    $rangeMode = ($BaseRef -ne "" -and $HeadRef -ne "")
    if (($BaseRef -ne "") -xor ($HeadRef -ne "")) {
        throw "BaseRef and HeadRef must be provided together."
    }
    $changed = @(git diff --name-only --diff-filter=ACMR)
    $untracked = @(git ls-files --others --exclude-standard)
    $selected = if ($rangeMode) {
        @(git diff --name-only --diff-filter=ACMR $BaseRef $HeadRef)
    } elseif ($Staged) {
        @(git diff --cached --name-only --diff-filter=ACMR)
    } else {
        @($changed + $untracked | Sort-Object -Unique)
    }

    $forbiddenPaths = @($selected | Where-Object { Test-ForbiddenPath $_ })
    if ($forbiddenPaths.Count -gt 0) {
        Write-Host "Forbidden paths selected for commit:"
        $forbiddenPaths | ForEach-Object { Write-Host "  $_" }
    }

    $secretPatterns = @(
        'sk-[A-Za-z0-9_-]{20,}',
        'AKIA[0-9A-Z]{16}',
        '-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----',
        'Authorization:[[:space:]]*Bearer[[:space:]]+[A-Za-z0-9._-]{20,}'
    )
    $pattern = $secretPatterns -join '|'
    $secretPaths = @()
    if ($rangeMode) {
        # Scan the blobs that the phase actually changed at HeadRef, not merely
        # the last unstaged proof file. Chunk to stay below command-line limits.
        $textPaths = @(
            $selected | Where-Object {
                $_ -notmatch '\.(png|jpg|jpeg|webp|gif|pdf|zip|woff2?|ttf|ico)$'
            }
        )
        $hits = @()
        for ($i = 0; $i -lt $textPaths.Count; $i += 100) {
            $chunk = $textPaths[$i..([Math]::Min($i + 99, $textPaths.Count - 1))]
            $chunkHits = @(git grep -I -l -E $pattern $HeadRef -- $chunk 2>$null)
            $hits += $chunkHits
        }
        $secretPaths = @($hits | ForEach-Object {
            $p = $_
            if ($p.StartsWith("$HeadRef`:")) { $p.Substring($HeadRef.Length + 1) } else { $p }
        })
    } elseif ($Staged) {
        $contentHits = @(git grep --cached -I -l -E $pattern -- 2>$null)
        $secretPaths = @($contentHits | Where-Object { $selected -contains $_ })
    } else {
        $textPaths = @(
            $selected | Where-Object {
                $_ -notmatch '\.(png|jpg|jpeg|webp|gif|pdf|zip|woff2?|ttf|ico)$'
            }
        )
        # The working tree can exceed the Windows command-line length limit.
        # Keep every path in scope and fail closed on an unreadable chunk.
        for ($i = 0; $i -lt $textPaths.Count; $i += 64) {
            $chunk = $textPaths[$i..([Math]::Min($i + 63, $textPaths.Count - 1))]
            $chunkHits = @(rg --no-messages -l -e $pattern -- $chunk 2>$null)
            if ($LASTEXITCODE -notin @(0, 1)) {
                throw "Working tree scan failed at path index $i (rg exit $LASTEXITCODE)."
            }
            $secretPaths += $chunkHits
        }
    }

    if ($secretPaths.Count -gt 0) {
        Write-Host "Potential secrets detected (contents intentionally redacted):"
        $secretPaths | Sort-Object -Unique | ForEach-Object { Write-Host "  $_" }
    }

    $privateDataPath = Join-Path $repoRoot "data\user\chat_history.db"
    $privateDataIgnored = $true
    if (Test-Path -LiteralPath $privateDataPath) {
        git check-ignore -q -- $privateDataPath
        $privateDataIgnored = $LASTEXITCODE -eq 0
    }

    [ordered]@{
        scanned = if ($rangeMode) { "commit-range" } elseif ($Staged) { "staged" } else { "working-tree-changes" }
        base_ref = if ($rangeMode) { $BaseRef } else { "" }
        head_ref = if ($rangeMode) { $HeadRef } else { "" }
        selected_path_count = $selected.Count
        forbidden_path_count = $forbiddenPaths.Count
        forbidden_paths = $forbiddenPaths
        potential_secret_path_count = @($secretPaths | Sort-Object -Unique).Count
        potential_secret_paths = @($secretPaths | Sort-Object -Unique)
        private_data_ignored = $privateDataIgnored
        passed = (
            $forbiddenPaths.Count -eq 0 -and
            @($secretPaths | Sort-Object -Unique).Count -eq 0 -and
            $privateDataIgnored
        )
    } | ConvertTo-Json -Depth 4

    if (
        $forbiddenPaths.Count -gt 0 -or
        @($secretPaths | Sort-Object -Unique).Count -gt 0 -or
        -not $privateDataIgnored
    ) {
        exit 1
    }
    exit 0
}
finally {
    Pop-Location
}
