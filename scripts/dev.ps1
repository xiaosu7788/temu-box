$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot

$EnvFile = Join-Path $ProjectRoot '.env'
if (Test-Path $EnvFile) {
    foreach ($line in Get-Content $EnvFile) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            [Environment]::SetEnvironmentVariable($matches[1], $matches[2].Trim('"', "'"), 'Process')
        }
    }
}

# 后端默认不带 --reload：Windows 下 WatchFiles reloader 在文件变化后可能直接退出。
# 改完代码后重新执行本脚本即可显式重启后端。
& (Join-Path $PSScriptRoot 'dev-backend-local.ps1') -Background
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

& (Join-Path $PSScriptRoot 'dev-pi-agent-local.ps1') -Background
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

$frontendRunning = netstat -ano | Select-String ':5173\s.*LISTENING'
if ($frontendRunning) {
    Write-Host "前端已在运行：http://127.0.0.1:5173"
    exit 0
}

New-Item -ItemType Directory -Force -Path (Join-Path $ProjectRoot 'data\logs') | Out-Null
$shellCommand = Get-Command pwsh.exe -ErrorAction SilentlyContinue
if (-not $shellCommand) {
    $shellCommand = Get-Command powershell.exe -ErrorAction Stop
}
$frontendScript = Join-Path $PSScriptRoot 'dev-frontend-local.ps1'
$frontendArgs = "-NoProfile -ExecutionPolicy Bypass -File `"$frontendScript`""
Start-Process -FilePath $shellCommand.Source -ArgumentList $frontendArgs -WindowStyle Hidden | Out-Null
Write-Host "前端已在后台启动：http://127.0.0.1:5173"
Write-Host "前端日志：$(Join-Path $ProjectRoot 'data\logs\dev-frontend.log')"
