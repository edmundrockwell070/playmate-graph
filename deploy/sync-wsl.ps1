$ErrorActionPreference = 'Stop'
$utf8 = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$linuxProject = (& wsl.exe -d PlayMate-Ubuntu -u lab --exec wslpath -a -u $project).Trim()
if ($LASTEXITCODE -ne 0 -or -not $linuxProject) { throw 'Could not resolve the project path in WSL.' }

& wsl.exe -d PlayMate-Ubuntu -u lab --exec /home/lab/pmgvenv/bin/python -B "$linuxProject/deploy/sync_wsl.py" $linuxProject
if ($LASTEXITCODE -ne 0) { throw 'Could not synchronize the project to PlayMate-Ubuntu.' }
