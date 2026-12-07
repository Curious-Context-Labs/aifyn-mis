# Starts the AiFyn MIS at boot, hidden, restarting on failure (WORKPLAN P2-8). Run by the installer:
#   powershell -ExecutionPolicy Bypass -File register-task.ps1 -AppDir "C:\Program Files\AiFyn\MIS" [-Remove]
#   -Stop: stop it (before an upgrade); -Remove: stop it and remove the start-up entry (uninstall)
param([Parameter(Mandatory=$true)][string]$AppDir, [switch]$Remove, [switch]$Stop)
$ErrorActionPreference = "Stop"
$name = "AiFyn MIS"
if ($Remove -or $Stop) {
  Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
  # only Python processes started from this install folder
  Get-Process python, pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($AppDir, "OrdinalIgnoreCase") } |
    Stop-Process -Force -ErrorAction SilentlyContinue
  if ($Remove) { Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue }
  exit 0
}
$action = New-ScheduledTaskAction -Execute (Join-Path $AppDir "python\pythonw.exe") `
  -Argument ('"' + (Join-Path $AppDir "launcher.py") + '"') -WorkingDirectory $AppDir
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -Hidden -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
  -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $name
