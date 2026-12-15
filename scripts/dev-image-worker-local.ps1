param(
    [string]$RedisUrl = ""
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$env:IMAGE_WORKER_ENABLED = 'true'
if ($RedisUrl) { $env:REDIS_URL = $RedisUrl }
Set-Location (Join-Path $Root 'backend')
& .\.venv\Scripts\python.exe -m app.image_worker
