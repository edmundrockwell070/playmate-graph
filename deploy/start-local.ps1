param(
    [ValidateRange(1,65535)][int]$Port = 8010,
    [ValidateSet('127.0.0.1','0.0.0.0')][string]$BindAddress = '127.0.0.1',
    [switch]$Reload
)

$ErrorActionPreference = 'Stop'
$siteUrl = "http://127.0.0.1:$Port"

function Test-LocalPlayMate {
    try {
        $health = Invoke-RestMethod -Uri "$siteUrl/api/health" -TimeoutSec 2 -MaximumRedirection 0 -ErrorAction Stop
        return ($health.ok -eq $true -and $health.data.service -eq 'playmate-graph' -and
                $health.data.status -eq 'up' -and $health.meta.data_mode -eq 'local')
    } catch {
        return $false
    }
}

if (Test-LocalPlayMate) {
    Write-Host "本地网站已在运行，请打开 $siteUrl/。要停止服务，请关闭原来启动它的终端。"
    return
}

$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = @('.venv-local/Scripts/python.exe', '.venv/Scripts/python.exe') |
    ForEach-Object { Join-Path $project $_ } |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
    Select-Object -First 1
if (-not $python) { $python = (Get-Command python.exe).Source }

Push-Location -LiteralPath $project
try {
    $env:DATA_MODE = 'local'
    $workspaceEnv = Join-Path (Split-Path $project) '.env'
    if (Test-Path -LiteralPath $workspaceEnv -PathType Leaf) {
        if (-not $env:PLAYMATE_STEAM_ENV_FILE) {
            $env:PLAYMATE_STEAM_ENV_FILE = $workspaceEnv
        }
        if (-not $env:PLAYMATE_LLM_ENV_FILE) {
            $env:PLAYMATE_LLM_ENV_FILE = $workspaceEnv
        }
    }
    $ragDb = Join-Path $project 'data\rag_index.db'
    if (-not (Test-Path -LiteralPath $ragDb -PathType Leaf)) {
        Write-Host '首次启动：正在构建本地 RAG 检索索引 (data/rag_index.db)...'
        & $python (Join-Path $project 'backend\rag\build_index.py')
        if ($LASTEXITCODE -ne 0) {
            throw "RAG 索引构建失败 (exit=$LASTEXITCODE)"
        }
    }
    Write-Host "本地网站：$siteUrl/"
    if ($BindAddress -eq '0.0.0.0') { Write-Host "手机访问：请用本机局域网 IP 加端口访问，例如 http://192.168.x.x:$Port/" }
    Write-Host "接口文档(Swagger)：$siteUrl/docs"
    Write-Host "演示账号：demo_coop / demo_builder / demo_action / demo_chill（密码均为 playmate123）"
    Write-Host "按 Ctrl+C 或关闭此终端即可停止服务。"
    $uvicornArgs = @('app:app', '--app-dir', 'backend', '--host', $BindAddress, '--port', $Port)
    if ($Reload) {
        $uvicornArgs += '--reload'
    }
    if ($env:OS -eq 'Windows_NT') {
        & $python (Join-Path $PSScriptRoot 'run_local.py') $PID @uvicornArgs
    } else {
        & $python -m uvicorn @uvicornArgs
    }
    if ($LASTEXITCODE -ne 0) {
        # Two launchers may both reach Uvicorn before either one is ready.
        if (Test-LocalPlayMate) {
            Write-Host "本地网站已在运行，请打开 $siteUrl/"
            return
        }
        throw "PlayMate Graph exited with code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}
