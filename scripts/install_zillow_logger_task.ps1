# Register (or replace) the Windows scheduled task that runs the Zillow
# market logger every 15 minutes, 10 minutes past each quarter hour so it does not
# overlap KalshiWeatherLiveLogger or the backup. Read-only: never places orders.
#
#   powershell -ExecutionPolicy Bypass -File scripts\install_zillow_logger_task.ps1
#
# Remove it with:  Unregister-ScheduledTask -TaskName KalshiWeatherZillowLogger -Confirm:$false
# Check it with:   Get-ScheduledTaskInfo -TaskName KalshiWeatherZillowLogger
#
# Runs as the current user, only while that user is logged on (a locked screen
# is fine). WakeToRun needs "Allow wake timers" enabled in the power plan.

$ErrorActionPreference = "Stop"
$TaskName = "KalshiWeatherZillowLogger"
$Repo = Split-Path -Parent $PSScriptRoot
$Pythonw = Join-Path $Repo ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $Pythonw)) { throw "Not found: $Pythonw (create the .venv first)" }

# First run 10 minutes past a quarter hour.
$now = Get-Date
$start = $now.Date.AddHours($now.Hour).AddMinutes(15 * [math]::Floor($now.Minute / 15) + 10)
if ($start -le $now) { $start = $start.AddMinutes(15) }

$action = New-ScheduledTaskAction -Execute $Pythonw -Argument "-m kalshi_weather.zillow_logger" `
    -WorkingDirectory $Repo
$trigger = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Minutes 15)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Kalshi: read-only Zillow home-value quotes and order books every 15 min (data\live\zillow)" `
    -Force | Out-Null

Write-Output "Registered $TaskName; first run $start, then every 15 minutes."
