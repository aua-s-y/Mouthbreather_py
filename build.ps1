$ErrorActionPreference = "Stop"
$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()

$Python = "D:\Python311\python.exe"
if (-not (Test-Path $Python)) {
    $Python = (Get-Command python).Source
}

Write-Host "Using Python: $Python"
& $Python -m pip install --upgrade pip
& $Python -m pip install -r requirements.txt
$DistExe = Join-Path $PWD.Path "dist\MouthbreatherDetector.exe"
& $Python -m PyInstaller --clean --noconfirm MouthbreatherDetector.spec

Write-Host ""
Write-Host "Build complete: $DistExe"
