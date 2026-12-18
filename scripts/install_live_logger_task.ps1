# Register (or replace) the Windows scheduled task that runs the live logger
# every 15 minutes, on the quarter hour. Read-only: the logger never places orders.
#
#   powershell -ExecutionPolicy Bypass -File scripts\install_live_logger_task.ps1
#
# Remove it with:  Unregister-ScheduledTask -TaskName KalshiWeatherLiveLogger -Confirm:$false
# Check it with:   Get-ScheduledTaskInfo -TaskName KalshiWeatherLiveLogger
#
# Runs as the current user, only while that user is logged on (a locked screen
# is fine). WakeToRun needs "Allow wake timers" enabled in the power plan.

$ErrorActionPreference = "Stop"
$TaskName = "KalshiWeatherLiveLogger"
$Repo = Split-Path -Parent $PSScriptRoot
$Pythonw = Join-Path $Repo ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $Pythonw)) { throw "Not found: $Pythonw (create the .venv first)" }

# First run at the next quarter hour.
$now = Get-Date
$start = $now.Date.AddHours($now.Hour).AddMinutes(15 * ([math]::Floor($now.Minute / 15) + 1))

$action = New-ScheduledTaskAction -Execute $Pythonw -Argument "-m kalshi_weather.live_logger" `
    -WorkingDirectory $Repo
$trigger = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Minutes 15)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Kalshi weather: read-only order book + NBM snapshot every 15 min (data\live)" `
    -Force | Out-Null

Write-Output "Registered $TaskName; first run $start, then every 15 minutes."
