# Register (or replace) the Windows scheduled task that checks once a day whether
# Kalshi's Ornn-settled markets (GPU compute, DDR5, tokens) have reopened.
# Read-only: never places orders, never calls Ornn.
#
#   powershell -ExecutionPolicy Bypass -File scripts\install_gpu_watch_task.ps1
#
# Remove it with:  Unregister-ScheduledTask -TaskName KalshiWeatherGpuWatch -Confirm:$false
# Check it with:   Get-ScheduledTaskInfo -TaskName KalshiWeatherGpuWatch
#
# Runs daily at 09:25 local time (off the quarter hours the other loggers use), as
# the current user, only while logged on. If the laptop was asleep at 09:25 it runs
# as soon as it can. Output: data\live\gpu_watch (runs.csv, and ALERT.txt if found).

$ErrorActionPreference = "Stop"
$TaskName = "KalshiWeatherGpuWatch"
$Repo = Split-Path -Parent $PSScriptRoot
$Pythonw = Join-Path $Repo ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $Pythonw)) { throw "Not found: $Pythonw (create the .venv first)" }

$action = New-ScheduledTaskAction -Execute $Pythonw -Argument "-m kalshi_weather.gpu_watch" `
    -WorkingDirectory $Repo
$trigger = New-ScheduledTaskTrigger -Daily -At "09:25"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Kalshi: read-only daily check for reopened Ornn-settled markets (data\live\gpu_watch)" `
    -Force | Out-Null

Write-Output "Registered $TaskName; runs daily at 09:25."
