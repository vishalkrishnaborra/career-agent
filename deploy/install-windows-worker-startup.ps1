param([string]$Distribution = "Debian")

$ErrorActionPreference = "Stop"
if ($Distribution -notmatch '^[A-Za-z0-9_-]+$') { throw "Use a valid WSL distribution name." }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskName = "FRIDAY Debian worker"
# The live WSL command keeps Debian alive while Windows is signed in.
$arguments = '-NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -Command "& wsl.exe --distribution {0} --exec /bin/sleep infinity; exit 1"' -f $Distribution
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument $arguments
$logon = New-ScheduledTaskTrigger -AtLogOn -User $identity
# An external stop can bypass the standard failure-restart policy.
$watchdog = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($logon, $watchdog) -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
