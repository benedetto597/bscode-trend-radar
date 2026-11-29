# Registers the per-user daily scheduled task for the trend radar (no admin needed).
# Re-running is safe: -Force re-registers the task.
$ErrorActionPreference = 'Stop'

$TaskName = 'bscode-trend-radar-daily'
$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Radar = Join-Path $Repo '.venv\Scripts\radar.exe'
if (-not (Test-Path $Radar)) { throw "radar.exe not found at $Radar (run: pip install -e .)" }

$DataDir = $env:RADAR_DATA_DIR
if (-not $DataDir) { $DataDir = Join-Path $HOME 'Documents\Repositorios\bscode-data\radar' }
$LogDir = Join-Path $DataDir 'logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir 'daily.log'

# cmd.exe wrapper so stdout/stderr are appended to daily.log
$Argument = '/c "set PYTHONUTF8=1&&"{0}" run >> "{1}" 2>&1"' -f $Radar, $LogFile
$Action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument $Argument -WorkingDirectory $Repo
$Trigger = New-ScheduledTaskTrigger -Daily -At 08:00
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger `
    -Settings $Settings -Description 'BSCode trend radar daily run' -Force | Out-Null
Write-Host "Registered scheduled task '$TaskName' (daily 08:00). Log: $LogFile"
