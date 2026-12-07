param([int]$Port = 8000, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe') -or -not (Test-Path -LiteralPath 'frontend/dist/index.html')) {
    & (Join-Path $PSScriptRoot 'setup.ps1')
}
$demoArguments = @('scripts/demo.py', '--port', "$Port")
if ($NoBrowser) { $demoArguments += '--no-browser' }
& '.venv/Scripts/python.exe' @demoArguments
exit $LASTEXITCODE
