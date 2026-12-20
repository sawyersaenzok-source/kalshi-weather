# Register (or replace) the two scheduled tasks for Zillow's January 2027 release. Read-only:
# neither places orders.
#
#   powershell -ExecutionPolicy Bypass -File scripts\install_zillow_burst_task.ps1
#
#   KalshiWeatherZillowBurst    zillow_burst: Zillow markets every minute, press release every 2 minutes
#                               default 2027-01-05 18:00 to 2027-01-06 12:00 Eastern
#   KalshiWeatherZillowSources  zillow_sources: Zillow data files and news every 5 minutes
#                               default 2027-01-05 18:00 to 2027-01-18 12:00 Eastern
#
# The PC clock must be on Eastern time. Remove them with:
#   Unregister-ScheduledTask -TaskName KalshiWeatherZillowBurst -Confirm:$false
#   Unregister-ScheduledTask -TaskName KalshiWeatherZillowSources -Confirm:$false
#
# Each task is re-triggered every 5 minutes through its window, so a crash, a reboot or a sleep
# costs minutes, not the night; while one copy is running the extra starts are ignored. Runs only
# while the user is logged on (a locked screen is fine). Keep the laptop plugged in, lid open.

param([datetime]$From = "2027-01-05T18:00", [datetime]$Until = "2027-01-06T12:00",
      [datetime]$SourcesUntil = "2027-01-18T12:00")

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$Pythonw = Join-Path $Repo ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $Pythonw)) { throw "Not found: $Pythonw (create the .venv first)" }
if ((Get-TimeZone).Id -ne "Eastern Standard Time") { throw "PC time zone is not Eastern; the windows would be wrong" }

function Register-Window($TaskName, $Module, $Start, $End, $Description) {
    if ($End -le (Get-Date)) { throw "$TaskName window is already over" }
    $arguments = "-m kalshi_weather.$Module --from {0:yyyy-MM-ddTHH:mm} --until {1:yyyy-MM-ddTHH:mm}" -f $Start, $End
    $action = New-ScheduledTaskAction -Execute $Pythonw -Argument $arguments -WorkingDirectory $Repo
    $trigger = New-ScheduledTaskTrigger -Once -At $Start -RepetitionInterval (New-TimeSpan -Minutes 5) `
        -RepetitionDuration ($End - $Start - (New-TimeSpan -Minutes 1))
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ($End - $Start + (New-TimeSpan -Minutes 10)) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
        -Description $Description -Force | Out-Null
    Write-Output "Registered ${TaskName}: $Start to $End Eastern."
}

Register-Window "KalshiWeatherZillowBurst" "zillow_burst" $From $Until `
    "Kalshi: read-only Zillow quotes and books every minute, plus press-release watch (data\live\zillow_burst)"
Register-Window "KalshiWeatherZillowSources" "zillow_sources" $From $SourcesUntil `
    "Kalshi: read-only watch of Zillow data files and news for new numbers (data\live\zillow_sources)"
