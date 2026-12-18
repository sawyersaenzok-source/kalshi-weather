# Register (or replace) the hourly scheduled task that copies data\live to OneDrive.
#
#   powershell -ExecutionPolicy Bypass -File scripts\install_backup_task.ps1
#
# Remove it with:  Unregister-ScheduledTask -TaskName KalshiWeatherBackup -Confirm:$false
#
# Runs at 7 minutes past each hour, between logger runs. conhost --headless
# keeps a console window from flashing up every hour.

$ErrorActionPreference = "Stop"
$TaskName = "KalshiWeatherBackup"
$Repo = Split-Path -Parent $PSScriptRoot
$Script = Join-Path $Repo "scripts\backup_data.ps1"

$now = Get-Date
$start = $now.Date.AddHours($now.Hour).AddMinutes(7)
if ($start -le $now) { $start = $start.AddHours(1) }

$action = New-ScheduledTaskAction -Execute "conhost.exe" -WorkingDirectory $Repo `
    -Argument "--headless powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$Script`""
$trigger = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Hours 1)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Kalshi weather: hourly one-way copy of data\live to OneDrive" -Force | Out-Null

Write-Output "Registered $TaskName; first run $start, then hourly."
