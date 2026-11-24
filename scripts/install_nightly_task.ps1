# Installs (does not run) the nightly retraining job on Windows.
# Run from PowerShell as the same user who owns the project:
#   powershell -ExecutionPolicy Bypass -File scripts\install_nightly_task.ps1

$Project = "C:\Users\DEll\OneDrive\Desktop\kitchen"
$Python = (Get-Command python).Source
$Script = Join-Path $Project "scripts\nightly_retrain.py"

if (-not (Test-Path $Script)) {
    throw "Nightly script not found: $Script"
}

$Action = New-ScheduledTaskAction `
    -Execute $Python `
    -Argument "`"$Script`"" `
    -WorkingDirectory $Project

$Trigger = New-ScheduledTaskTrigger -Daily -At 02:00
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask `
    -TaskName "KitchenDispatch-NightlyRetrain" `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Nightly retrain of Bangalore kitchen prep/rider ETA quantile models and drift monitoring" `
    -Force

Write-Host "Installed task KitchenDispatch-NightlyRetrain (daily 02:00)."
Write-Host "Preview: python `"$Script`" --dry-run"
