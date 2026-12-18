param([string]$Distribution = "Debian")

$ErrorActionPreference = "Stop"
if ($Distribution -notmatch '^[A-Za-z0-9_-]+$') { throw "Use a valid WSL distribution name." }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskName = "FRIDAY Debian worker"
# The live WSL command keeps Debian alive while Windows is signed in.
$python = & python.exe -c "import sys; print(sys.executable)"
if ($LASTEXITCODE -ne 0) { throw "The existing Windows Python installation could not be located." }
$pythonw = Join-Path (Split-Path -Parent $python) "pythonw.exe"
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) { throw "The existing Windows Python installation must include pythonw.exe." }
$keeper = Join-Path $PSScriptRoot "keep-debian-worker-silent.py"
$arguments = '"{0}" {1}' -f $keeper, $Distribution
$action = New-ScheduledTaskAction -Execute $pythonw -Argument $arguments
$logon = New-ScheduledTaskTrigger -AtLogOn -User $identity
# An external stop can bypass the standard failure-restart policy.
$watchdog = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($logon, $watchdog) -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
