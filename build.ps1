#Requires -Version 5.1
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

$SpecFile = Join-Path $ProjectRoot 'NitgenServiceGateway.spec'
$IssFile  = Join-Path $ProjectRoot 'installer\nitgen-service-gateway.iss'
$IsccPath = Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'
$SetupExe = Join-Path $ProjectRoot 'dist\NitgenServiceGateway-Setup.exe'
$AppExe   = Join-Path $ProjectRoot 'dist\NitgenServiceGateway.exe'

if (-not (Test-Path -LiteralPath $SpecFile)) {
    throw "File spec tidak ditemukan: $SpecFile"
}
if (-not (Test-Path -LiteralPath $IssFile)) {
    throw "File ISS tidak ditemukan: $IssFile"
}
if (-not (Test-Path -LiteralPath $IsccPath)) {
    throw "ISCC.exe tidak ditemukan di: $IsccPath"
}

Write-Host '[1/3] Membersihkan folder build/ dan dist/ lama...' -ForegroundColor Cyan
foreach ($dir in @('build', 'dist')) {
    $target = Join-Path $ProjectRoot $dir
    if (Test-Path -LiteralPath $target) {
        Remove-Item -LiteralPath $target -Recurse -Force
    }
}

Write-Host '[2/3] Membangun executable dengan PyInstaller...' -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean $SpecFile
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller gagal dengan exit code $LASTEXITCODE"
}

Write-Host '[3/3] Mengompilasi installer dengan Inno Setup 6...' -ForegroundColor Cyan
& $IsccPath $IssFile
if ($LASTEXITCODE -ne 0) {
    throw "ISCC.exe gagal dengan exit code $LASTEXITCODE"
}

Write-Host 'Selesai! Artefak hasil build:' -ForegroundColor Green
Get-Item -LiteralPath $AppExe, $SetupExe | Select-Object Name, Length, LastWriteTime | Format-Table -AutoSize
