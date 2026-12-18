# Copy data\live into OneDrive (one-way: adds and updates, never deletes).
#
#   powershell -ExecutionPolicy Bypass -File scripts\backup_data.ps1          # data\live only
#   powershell -ExecutionPolicy Bypass -File scripts\backup_data.ps1 -All     # all of data\
#
# Backup location: %OneDrive%\kalshi-weather-backup\data. Log: logs\backup.log.
# Robocopy exit codes 0-7 mean success (files copied or nothing to do); 8 and
# up mean some copies failed. This script exits 0 or 1 accordingly, so Task
# Scheduler's "Last Run Result" is meaningful.

param([switch]$All)

$Repo = Split-Path -Parent $PSScriptRoot
$Dest = Join-Path $env:OneDrive "kalshi-weather-backup\data"
$Log = Join-Path $Repo "logs\backup.log"
New-Item -ItemType Directory -Force (Split-Path $Log) | Out-Null

if ($All) {
    $src = Join-Path $Repo "data"; $dst = $Dest
} else {
    $src = Join-Path $Repo "data\live"; $dst = Join-Path $Dest "live"
}

# /E subfolders, /XO skip files older than the backup copy, /R /W short retries,
# /NP /NFL /NDL keep the log to a summary per run.
robocopy $src $dst /E /XO /R:2 /W:5 /NP /NFL /NDL "/LOG+:$Log" | Out-Null
$code = $LASTEXITCODE
if ($code -ge 8) { exit 1 } else { exit 0 }
