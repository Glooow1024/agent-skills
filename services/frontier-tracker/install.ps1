param(
    [Parameter(Mandatory)][string]$Config,
    [Parameter(Mandatory)][string]$Id,
    [string]$Name = '每日研究前沿文献追踪',
    [string]$Project = 'Research',
    [string]$At = '08:00',
    [switch]$Replace,
    [switch]$Check
)
$ErrorActionPreference = 'Stop'
if ($Id -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]*$') { throw 'Invalid instance id.' }
if ($At -notmatch '^([01][0-9]|2[0-3]):[0-5][0-9]$') { throw 'At must be HH:mm local time.' }
$configPath = (Resolve-Path -LiteralPath $Config).Path
$cfg = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($key in @('runtime','report_dir')) {
    if (-not $cfg.$key -or -not [IO.Path]::IsPathRooted($cfg.$key) -or $cfg.$key.Contains('{')) {
        throw "Fill the absolute $key in the instance configuration."
    }
}
if (-not (Test-Path -LiteralPath $cfg.report_dir -PathType Container)) { throw 'The report directory must exist.' }
$indexName = if ($cfg.index_name) { $cfg.index_name } else { '新发论文.md' }
if (-not (Test-Path -LiteralPath (Join-Path $cfg.report_dir $indexName) -PathType Leaf)) { throw 'Create the report navigation Markdown file first.' }
if ($cfg.notification_config -and -not (Test-Path -LiteralPath $cfg.notification_config -PathType Leaf)) { throw 'Notification configuration does not exist.' }
$orbitHome = Join-Path $env:USERPROFILE '.orbit'
$installation = Get-Content -LiteralPath (Join-Path $orbitHome 'installation.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
if ((Resolve-Path -LiteralPath $installation.root).Path -ne $repo) { throw 'Install Orbit from this repository before registering.' }
$python = $installation.python
$pythonw = Join-Path (Split-Path $python -Parent) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) { throw 'Orbit Python interpreter is unavailable.' }
$taskName = "Orbit-Frontier-$Id"
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($task -and -not $Replace) { throw 'Task already exists. Use -Replace for an intentional update.' }
if ($task -and $task.State -eq 'Running') { throw 'The task is running. Wait until it exits before replacing.' }
$entry = Join-Path $PSScriptRoot 'daily.py'
$manifest = @{
    id=$Id; name=$Name; project=$Project; kind='frontier-tracker'; group='研究辅助'
    description="Windows 本地任务每日 $At，采集、智能筛选、知识库归档。"
    entry=$entry; scripts=@($entry,(Join-Path $PSScriptRoot 'collect.py'))
    args=@('--config',$configPath); config=$configPath; match_config=$configPath
    cwd=$PSScriptRoot; health=(Join-Path $cfg.runtime 'health.json'); folder=$cfg.runtime
    stale=172800; scheduled_task=$taskName
}
$orbit = Join-Path $repo 'task-center/orbit.py'
$temporary = [IO.Path]::GetTempFileName()
try {
    $manifest | ConvertTo-Json -Depth 6 | Set-Content -Encoding UTF8 -LiteralPath $temporary
    $arguments = @('register','--file',$temporary)
    if ($Replace) { $arguments += '--replace' }
    & $python $orbit @arguments --check
    if ($LASTEXITCODE -ne 0) { throw 'Orbit registration verification failed.' }
    if ($Check) { return }
    New-Item -ItemType Directory -Force -Path $cfg.runtime | Out-Null
    $manifestPath = Join-Path $orbitHome "instances/$Id.service.json"
    $manifest | ConvertTo-Json -Depth 6 | Set-Content -Encoding UTF8 -LiteralPath $manifestPath
    $arguments = @('register','--file',$manifestPath)
    if ($Replace) { $arguments += '--replace' }
    & $python $orbit @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Orbit registration failed.' }
    $action = New-ScheduledTaskAction -Execute $pythonw -Argument ('"{0}" --config "{1}"' -f $entry,$configPath) -WorkingDirectory $PSScriptRoot
    $trigger = New-ScheduledTaskTrigger -Daily -At ([datetime]::ParseExact($At,'HH:mm',[Globalization.CultureInfo]::InvariantCulture))
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 45) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 10)
    $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().User.Value) -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'Orbit local literature frontier tracker' -Force:$Replace | Out-Null
    Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State
    Get-ScheduledTaskInfo -TaskName $taskName | Select-Object NextRunTime
}
finally { Remove-Item -LiteralPath $temporary -ErrorAction SilentlyContinue }
