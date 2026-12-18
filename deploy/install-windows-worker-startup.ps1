param([string]$Distribution = "Debian")

$ErrorActionPreference = "Stop"
if ($Distribution -notmatch '^[A-Za-z0-9_-]+$') { throw "Use a valid WSL distribution name." }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskName = "FRIDAY Debian worker"
# The foreground WSL process keeps Debian alive. An exit triggers Task Scheduler recovery.
$arguments = '-NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -Command "& wsl.exe --distribution {0} --exec /bin/sleep infinity; exit 1"' -f $Distribution
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument $arguments
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
