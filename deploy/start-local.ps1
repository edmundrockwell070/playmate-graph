param([ValidateRange(1,65535)][int]$Port = 8010)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = @('.venv-local/Scripts/python.exe', '.venv/Scripts/python.exe') |
    ForEach-Object { Join-Path $project $_ } |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
    Select-Object -First 1
if (-not $python) { $python = (Get-Command python.exe).Source }

Push-Location -LiteralPath $project
try {
    $env:DATA_MODE = 'local'
    & $python -m uvicorn app:app --app-dir backend --host 127.0.0.1 --port $Port
    if ($LASTEXITCODE -ne 0) { throw "PlayMate Graph exited with code $LASTEXITCODE" }
} finally {
    Pop-Location
}
