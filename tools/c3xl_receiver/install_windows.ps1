# snjvirtual/sunnypilot: install the C3XL drive receiver on this PC (Windows 10/11, PowerShell).
#   powershell -ExecutionPolicy Bypass -File install_windows.ps1            # install + start at login
#   powershell -ExecutionPolicy Bypass -File install_windows.ps1 -Remove    # undo (keeps the received drives)
# Needs Python 3.9+ (py launcher) and Tailscale signed in. Installs pystray + pillow for the tray icon (into the user's
# Python, no admin rights). The program listens ONLY on this PC's Tailscale address, port 8765.
param([switch]$Remove, [string]$Root = "$env:USERPROFILE\c3xl_drives\from_device")
$ErrorActionPreference = "Stop"
$task = "C3XL Drive Receiver"
$dir = Join-Path $env:LOCALAPPDATA "c3xl_receiver"

if ($Remove) {
  Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
  Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
  Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue
  Write-Host "Removed the receiver and its start-up task. Received drives in $Root are untouched."
  exit 0
}

$py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (& py -3 -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))") }
if (-not (Test-Path $py)) { throw "Python 3 (pythonw.exe) not found. Install Python from python.org first." }
& $py -m pip --version | Out-Null
& (Join-Path (Split-Path $py) "python.exe") -m pip install --user --quiet pystray pillow

New-Item -ItemType Directory -Force -Path $dir | Out-Null
foreach ($f in "receiver.py", "receiver_core.py", "folder_dialog.py", "limit_dialog.py") { Copy-Item (Join-Path $PSScriptRoot $f) $dir -Force }
New-Item -ItemType Directory -Force -Path $Root | Out-Null

$action = New-ScheduledTaskAction -Execute $py -Argument "`"$dir\receiver.py`" --root `"$Root`"" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
  -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $task
Write-Host "Installed. The tray icon (green dot) appears in a few seconds; right-click: Pause / Resume, Open drives folder."
Write-Host "Drives are saved to $Root. Pause state is remembered across reboots (%APPDATA%\c3xl_receiver\state.json)."
Write-Host "Windows Firewall: if the device can't connect, allow inbound TCP 8765 from 100.64.0.0/10 (the Tailscale range) only."
