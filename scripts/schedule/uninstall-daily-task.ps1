# Removes the daily scheduled task; no error if it does not exist.
$ErrorActionPreference = 'Stop'

$TaskName = 'bscode-trend-radar-daily'
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed scheduled task '$TaskName'."
} else {
    Write-Host "Scheduled task '$TaskName' not found; nothing to do."
}
