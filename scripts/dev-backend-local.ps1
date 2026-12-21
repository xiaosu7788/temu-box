param(
    # 后端端口；8089 被本机其它进程占用时可传 -Port 8091
    [int]$Port = 8089,
    # 后台常驻启动；脚本验证健康检查后退出，后端进程继续运行
    [switch]$Background,
    # Windows 下 uvicorn 的 WatchFiles reloader 在文件变化后可能直接退出；
    # 默认关闭，改完代码后重新执行本脚本即可
    [switch]$Reload
)

# 本地启动后端（开发用）
#
# 三件事，缺一不可：
#   1. 读 .env 注入环境变量 —— 注意必须用 PowerShell 的正则解析，
#      不能用 cmd 的 `for /f delims==`：CREDENTIAL_KEY 是 base64，
#      结尾常带 `=` 填充，用 `=` 做分隔符会把它截断，导致
#      credential_cipher 判定「未配置」，记住密码功能失效。
#   2. 清理占用端口的旧实例 —— uvicorn --reload 的父进程被杀后，
#      multiprocessing worker 会继续占端口，新实例静默启动失败。
#   3. 启动 uvicorn。

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot

# 1. 读 .env（正则是贪婪匹配，保留值里的 `=`）
$envFile = Join-Path $Root '.env'
if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            [Environment]::SetEnvironmentVariable($matches[1], $matches[2].Trim('"', "'"), 'Process')
        }
    }
}
$keyLen = ($env:CREDENTIAL_KEY | Measure-Object -Character).Characters
Write-Host "配置：CREDENTIAL_KEY 长度=$keyLen（44 表示正常）, bridge=$($env:STORE_BRIDGE_URL)"
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$OutputEncoding = [System.Text.Encoding]::UTF8

# 2. 清理占用端口的旧实例
for ($i = 0; $i -lt 5; $i++) {
    $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $conn) { break }
    $oldPid = $conn.OwningProcess
    & taskkill /F /T /PID $oldPid 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) {
        Write-Host "已停止占用 ${Port} 的旧进程 PID=$oldPid"
    } else {
        Write-Host "无法结束 PID=$oldPid（可能是提权会话），请用管理员权限跑 scripts/kill-backend-port.ps1" -ForegroundColor Yellow
    }
    Start-Sleep -Milliseconds 800
}

# 3. 启动
New-Item -ItemType Directory -Force -Path (Join-Path $Root 'data\logs') | Out-Null
# 日志按天分文件：固定文件名会被上一个实例占住，导致新实例启动即失败
$logFile = Join-Path $Root ("data\logs\dev-backend-" + (Get-Date -Format 'yyyyMMdd') + ".log")
# Windows 上 uvicorn 的 --reload 在代码变化后可能直接退出 reloader，
# 导致后端停止并让前端回落到登录页；这里默认关闭，显式重启更稳定。
$uvicornArgs = @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', "$Port")
if ($Reload) {
    $uvicornArgs += @('--reload', '--reload-dir', 'app')
}

if ($Background) {
    if ($Reload) {
        Write-Host "警告：Windows 下启用 --reload 可能在代码变化后退出后端，建议保持默认关闭。" -ForegroundColor Yellow
    }
    $shellCommand = Get-Command pwsh.exe -ErrorAction SilentlyContinue
    if (-not $shellCommand) {
        $shellCommand = Get-Command powershell.exe -ErrorAction Stop
    }
    $childArgs = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Port $Port"
    if ($Reload) {
        $childArgs += ' -Reload'
    }
    Start-Process -FilePath $shellCommand.Source -ArgumentList $childArgs -WorkingDirectory $Root -WindowStyle Hidden | Out-Null

    $healthUrl = "http://127.0.0.1:$Port/api/health"
    $ready = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            $response = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -eq 200) {
                $ready = $true
                break
            }
        } catch {
            # 启动中的连接拒绝属于正常重试范围
        }
    }
    if (-not $ready) {
        Write-Host "后端后台启动失败，请查看日志：$logFile" -ForegroundColor Red
        if (Test-Path $logFile) {
            Get-Content -LiteralPath $logFile -Tail 40
        }
        exit 1
    }
    Write-Host "后端已在后台启动：http://127.0.0.1:$Port"
    Write-Host "日志：$logFile"
    exit 0
}

Set-Location (Join-Path $Root 'backend')
& .\.venv\Scripts\python.exe @uvicornArgs *>> $logFile
