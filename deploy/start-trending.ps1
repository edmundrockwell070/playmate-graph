param(
    [ValidateRange(0,720)][int]$Batches = 0,
    [ValidateRange(60,86400)][int]$IntervalSeconds = 300,
    [ValidateRange(1,50)][int]$GamesLimit = 30,
    [string]$AppIds = '',
    [string]$Proxy = $env:PLAYMATE_STEAM_PLAYERS_PROXY
)

$ErrorActionPreference = 'Stop'
$utf8 = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
& (Join-Path $PSScriptRoot 'sync-wsl.ps1')

function ConvertTo-WslPath([string]$Path) {
    $converted = (& wsl.exe -d PlayMate-Ubuntu -u lab --exec wslpath -a -u $Path).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $converted) { throw "Could not translate path: $Path" }
    return $converted
}

$python = @('.venv-local/Scripts/python.exe', '.venv/Scripts/python.exe') |
    ForEach-Object { Join-Path $project $_ } |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
    Select-Object -First 1
if (-not $python) { $python = (Get-Command python.exe).Source }
$linuxProject = ConvertTo-WslPath $project
$linuxPython = ConvertTo-WslPath $python
$jobEnv = @(
    "PLAYMATE_STEAM_PLAYERS_WINDOWS_PYTHON=$linuxPython",
    "TRENDING_STEAM_PUBLISH_TO=$linuxProject/data/out/steam_trending/latest.json"
)
if (-not $Proxy) { $Proxy = $env:PLAYMATE_REVIEW_PROXY }
if ($Proxy) { $jobEnv += "PLAYMATE_STEAM_PLAYERS_PROXY=$Proxy" }
$jobArgs = @('--batches', $Batches, '--interval', $IntervalSeconds, '--games-limit', $GamesLimit)
if ($AppIds) { $jobArgs += @('--appids', $AppIds) }
& wsl.exe -d PlayMate-Ubuntu -u lab --exec env @jobEnv bash /home/lab/playmate/spark/run_trending.sh @jobArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
