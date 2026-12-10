$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'sync-wsl.ps1')
& wsl.exe -d PlayMate-Ubuntu -u root -- bash /home/lab/playmate/hadoop/wsl/71_ensure_hbase.sh
if ($LASTEXITCODE -ne 0) { throw 'HBase startup failed.' }

$launchEnv = @()
if ($env:PLAYMATE_REVIEW_PROXY) {
    $hostPython = @('../.venv-local/Scripts/python.exe', '../.venv/Scripts/python.exe') |
        ForEach-Object { Join-Path $PSScriptRoot $_ } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
        Select-Object -First 1
    if ($hostPython) {
        $hostPython = (Resolve-Path -LiteralPath $hostPython).Path
    } else {
        $hostPython = (Get-Command python.exe).Source
    }
    $bridgePython = (& wsl.exe -d PlayMate-Ubuntu -u lab --exec wslpath -a -u $hostPython).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $bridgePython) { throw 'Could not resolve Windows Python for Steam access.' }
    $launchEnv = @("PLAYMATE_REVIEW_WINDOWS_PYTHON=$bridgePython", "PLAYMATE_REVIEW_PROXY=$env:PLAYMATE_REVIEW_PROXY")
}
$steamEnv = $env:PLAYMATE_STEAM_ENV_FILE
if (-not $steamEnv) {
    $steamEnv = @('../.env', '../../.env') | ForEach-Object { Join-Path $PSScriptRoot $_ } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if ($steamEnv) {
    $steamPath = (Resolve-Path -LiteralPath $steamEnv).Path
    $linuxEnv = (& wsl.exe -d PlayMate-Ubuntu -u lab --exec wslpath -a -u $steamPath).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $linuxEnv) { throw 'Could not resolve the Steam settings file in WSL.' }
    $launchEnv += "PLAYMATE_STEAM_ENV_FILE=$linuxEnv"
}
if ($env:STEAM_API_KEY) {
    $env:WSLENV = (@($env:WSLENV, 'STEAM_API_KEY/u') | Where-Object { $_ }) -join ':'
}
& wsl.exe -d PlayMate-Ubuntu -u lab --exec env @launchEnv bash /home/lab/playmate/start-full.sh
if ($LASTEXITCODE -ne 0) { throw "PlayMate Graph exited with code $LASTEXITCODE" }
