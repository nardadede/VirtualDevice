param([ValidateRange(1,65535)][int]$Port = 8010)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot '.venv/Scripts/python.exe'
$frontend = Join-Path $projectRoot 'frontend/dist'
if (!(Test-Path -LiteralPath $python) -or !(Test-Path -LiteralPath (Join-Path $frontend 'index.html'))) {
    throw 'Önce scripts/setup.ps1 ile VirtualDevice kurulumunu tamamlayın.'
}

$panelDirectory = Join-Path $projectRoot '.local/sunum-panel'
$null = New-Item -ItemType Directory -Path $panelDirectory -Force
$panelDatabase = Join-Path $panelDirectory 'panel.sqlite3'
$localPanel = "http://127.0.0.1:$Port"
$panelAdmin = 'sunum@example.test'

$env:VD_DATABASE = $panelDatabase
$env:VD_ADMIN_EMAIL = $panelAdmin
$env:VD_ADMIN_PASSWORD = ''
$env:VD_DEMO = 'false'
$env:VD_SECURE_COOKIES = 'false'
$env:VD_ALLOWED_ORIGINS = $localPanel
$env:VD_FRONTEND_DIR = $frontend
$env:VD_AGENT_KEYS = '{}'

try {
    Write-Host "Panel  $localPanel"
    Write-Host 'İlk kurulum için tarayıcıda Şirket oluştur seçeneğini kullanın.'
    Write-Host "Veritabanı  $panelDatabase"
    Push-Location -LiteralPath $projectRoot
    try {
        & $python -m uvicorn virtualdevice.server.app:app --host 127.0.0.1 --port $Port --ws-max-size 8388608
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } finally {
        Pop-Location
    }
} finally {
    Remove-Item Env:VD_ADMIN_PASSWORD -ErrorAction SilentlyContinue
}
