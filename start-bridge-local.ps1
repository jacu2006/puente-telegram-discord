<#
.SYNOPSIS
    Lanza bridge.py en segundo plano en Windows 11 con logs rotativos en ./logs.
.EXAMPLE
    .\start-bridge-local.ps1
    .\start-bridge-local.ps1 -MaxLogMB 5 -KeepFiles 7
#>
param(
    [int]$MaxLogMB = 5,
    [int]$KeepFiles = 7
)

$ErrorActionPreference = "Stop"

$ProjectDir = $PSScriptRoot
$ScriptPath = Join-Path $ProjectDir "bridge.py"
$LogDir     = Join-Path $ProjectDir "logs"
$PidFile    = Join-Path $LogDir "bridge.pid"
$VenvPython = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$PythonExe  = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

if (-not (Test-Path $ScriptPath)) {
    Write-Error "No se encontro bridge.py en $ProjectDir"
    exit 1
}

New-Item -ItemType Directory -Path $LogDir -Force | Out-Null

# Evitar instancias duplicadas (previene conflicto de polling en Telegram)
$existing = Get-CimInstance Win32_Process -Filter "Name like 'python%.exe'" |
    Where-Object { $_.CommandLine -like "*bridge.py*" }
if ($existing) {
    Write-Host "[INFO] bridge.py ya esta en ejecucion (PID: $($existing.ProcessId -join ', '))." -ForegroundColor Yellow
    exit 0
}

# Rotacion de logs: rotar si supera MaxLogMB y conservar solo los ultimos KeepFiles
$OutLog = Join-Path $LogDir "bridge.log"
$ErrLog = Join-Path $LogDir "bridge.err.log"
$MaxBytes = $MaxLogMB * 1MB
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"

foreach ($file in @($OutLog, $ErrLog)) {
    if ((Test-Path $file) -and ((Get-Item $file).Length -ge $MaxBytes)) {
        $base = [IO.Path]::GetFileNameWithoutExtension($file)
        $ext  = [IO.Path]::GetExtension($file)
        Move-Item -Path $file -Destination (Join-Path $LogDir "${base}_${Stamp}${ext}") -Force
    }
}

Get-ChildItem -Path $LogDir -Filter "bridge*_*.log" -File |
    Sort-Object LastWriteTime -Descending |
    Select-Object -Skip $KeepFiles |
    Remove-Item -Force -ErrorAction SilentlyContinue

# Iniciar bridge.py en segundo plano sin ventana
$proc = Start-Process -FilePath $PythonExe `
    -ArgumentList @("-u", $ScriptPath) `
    -WorkingDirectory $ProjectDir `
    -WindowStyle Hidden `
    -RedirectStandardOutput $OutLog `
    -RedirectStandardError $ErrLog `
    -PassThru

Set-Content -Path $PidFile -Value $proc.Id -Encoding ASCII

Write-Host "[OK] bridge.py iniciado en segundo plano (PID: $($proc.Id))." -ForegroundColor Green
Write-Host "     Logs: $OutLog | Errores: $ErrLog"
Write-Host "     Para detenerlo: Stop-Process -Id (Get-Content '$PidFile')"
