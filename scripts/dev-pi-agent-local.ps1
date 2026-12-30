param(
    [int]$Port = 8090,
    [int]$BackendPort = 8089,
    [switch]$Background
)

# 本地启动 Pi Agent sidecar，令牌和工具桥接配置从项目根目录 .env 读取。
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $Root '.env'

if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            [Environment]::SetEnvironmentVariable($matches[1], $matches[2].Trim('"', "'"), 'Process')
        }
    }
}

if ([string]::IsNullOrWhiteSpace($env:PI_AGENT_TOKEN)) {
    throw '缺少 PI_AGENT_TOKEN，请先在项目根目录 .env 中配置。'
}

$agentDir = Join-Path $Root 'pi-agent'
if (-not (Test-Path (Join-Path $agentDir 'node_modules'))) {
    throw '缺少 pi-agent/node_modules，请先在 pi-agent 目录执行 npm install。'
}

$env:PI_AGENT_PORT = "$Port"
$env:PI_AGENT_HOST = '127.0.0.1'
$env:PI_TOOL_BRIDGE_URL = if ($env:PI_TOOL_BRIDGE_URL) { $env:PI_TOOL_BRIDGE_URL } else { "http://127.0.0.1:$BackendPort" }
$env:PI_TOOL_BRIDGE_TOKEN = $env:PI_AGENT_TOKEN
$env:PI_TELEMETRY = '0'
$env:PI_SKIP_VERSION_CHECK = '1'
$env:PI_OFFLINE = '1'

$healthUrl = "http://127.0.0.1:$Port/health"
$headers = @{ 'X-Pi-Agent-Token' = $env:PI_AGENT_TOKEN }

if ($Background) {
    $existing = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($existing) {
        try {
            $health = Invoke-RestMethod -Uri $healthUrl -Headers $headers -TimeoutSec 2
            if ($health.ok -and $health.configured) {
                Write-Host "Pi Agent 已在运行：$healthUrl"
                exit 0
            }
        } catch {
            # 端口被占用但不是当前令牌对应的 Pi Agent，继续向后报错。
        }
        throw "端口 $Port 已被其他进程占用。"
    }

    $logDir = Join-Path $Root 'data\logs'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $stdout = Join-Path $logDir 'dev-pi-agent.log'
    $stderr = Join-Path $logDir 'dev-pi-agent.err.log'
    $shellCommand = Get-Command pwsh.exe -ErrorAction SilentlyContinue
    if (-not $shellCommand) {
        $shellCommand = Get-Command powershell.exe -ErrorAction Stop
    }
    $childArgs = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Port $Port -BackendPort $BackendPort"
    Start-Process -FilePath $shellCommand.Source -ArgumentList $childArgs -WorkingDirectory $Root `
        -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr | Out-Null

    $ready = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 300
        try {
            $health = Invoke-RestMethod -Uri $healthUrl -Headers $headers -TimeoutSec 2
            if ($health.ok -and $health.configured) {
                $ready = $true
                break
            }
        } catch {
            # 启动过程中的连接拒绝属于正常重试范围。
        }
    }
    if (-not $ready) {
        Write-Host "Pi Agent 启动失败，请查看日志：$stdout / $stderr" -ForegroundColor Red
        if (Test-Path $stdout) { Get-Content -LiteralPath $stdout -Tail 30 }
        if (Test-Path $stderr) { Get-Content -LiteralPath $stderr -Tail 30 }
        exit 1
    }
    Write-Host "Pi Agent 已在后台启动：$healthUrl"
    Write-Host "日志：$stdout"
    exit 0
}

Set-Location $agentDir
& node .\src\server.mjs
