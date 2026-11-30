param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8000,
    [switch]$Reload,
    [switch]$Setup
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONUTF8 = '1'
$pythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $pythonExe)) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment.' }
    $Setup = $true
}
if ($Setup) {
    & $pythonExe -m pip install -r (Join-Path $PSScriptRoot 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the Python dependencies.' }
}

# Discover native tools installed after this terminal was opened, and support
# project-local tools without permanently changing the Windows PATH.
$toolDirs = @(
    (Join-Path $PSScriptRoot '.tools\tesseract'),
    (Join-Path $PSScriptRoot '.tools\ffmpeg\bin'),
    (Join-Path $env:ProgramFiles 'Tesseract-OCR'),
    (Join-Path $env:LOCALAPPDATA 'Programs\Tesseract-OCR')
)
$existingToolDirs = $toolDirs | Where-Object { Test-Path -LiteralPath $_ }
$env:PATH = (@($existingToolDirs) + @(
    $env:PATH,
    [Environment]::GetEnvironmentVariable('Path', 'User'),
    [Environment]::GetEnvironmentVariable('Path', 'Machine')
)) -join ';'
$localTessdata = Join-Path $PSScriptRoot '.tools\tessdata'
if (Test-Path -LiteralPath $localTessdata) {
    $env:TESSDATA_PREFIX = $localTessdata
}

$serverArgs = @(
    '-m', 'uvicorn', 'backend.main:app',
    '--host', '127.0.0.1', '--port', "$Port", '--app-dir', $PSScriptRoot
)
if (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.env')) {
    $serverArgs += @('--env-file', (Join-Path $PSScriptRoot '.env'))
}
if ($Reload) { $serverArgs += '--reload' }

Write-Host "Starting AjanDB at http://127.0.0.1:$Port/ (Ctrl+C stops it)."
& $pythonExe @serverArgs
exit $LASTEXITCODE
