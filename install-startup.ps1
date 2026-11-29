param([ValidateSet('Enable','Disable','Check','Status','Stop','Restart','Start','Launcher')][string]$Action = 'Enable')
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
$entry = Join-Path $PSScriptRoot 'bot.py'
if ($Action -eq 'Launcher') {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $PSScriptRoot 'Discord Atelier.lnk'))
    $link.TargetPath = $python
    $link.Arguments = '"' + (Join-Path $PSScriptRoot 'atelier_gui.pyw') + '"'
    $link.IconLocation = (Join-Path $PSScriptRoot 'assets\atelier.ico') + ',0'
    $link.WorkingDirectory = $PSScriptRoot
    $link.Save()
    & (Join-Path $PSScriptRoot '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'atelier\windows_icon.py')
    if ($LASTEXITCODE) { throw 'Could not set the launcher application ID.' }
    return
}
if ($Action -in 'Status','Stop','Restart','Start') {
    $processes = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" | Where-Object {
        $_.ExecutablePath -in $python, (Join-Path $PSScriptRoot '.venv\Scripts\python.exe') -and
        $_.CommandLine -match ('(?i)\s(?:"' + [regex]::Escape($entry) + '"|' + [regex]::Escape($entry) + '|bot\.py)\s*$')
    })
    if ($Action -eq 'Status') { if ($processes) { 'running' } else { 'stopped' }; return }
    if ($Action -in 'Stop','Restart') {
        foreach ($p in $processes) { Stop-Process -Id $p.ProcessId; Wait-Process -Id $p.ProcessId -ErrorAction SilentlyContinue }
    }
    if ($Action -eq 'Restart' -or ($Action -eq 'Start' -and !$processes)) {
        Start-Process -FilePath $python -ArgumentList ('"' + $entry + '"') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
    }
    return
}
$path = Join-Path ([Environment]::GetFolderPath('Startup')) 'Discord Atelier.lnk'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
$exists = Test-Path -LiteralPath $path -PathType Leaf
$ours = $exists -and $link.TargetPath -eq $python -and $link.Arguments.Trim('"') -eq $entry
if ($Action -eq 'Check') { if ($ours) { 'enabled' } else { 'disabled' }; return }
if ($exists -and !$ours) { throw 'The startup shortcut belongs to another installation.' }
if ($Action -eq 'Disable') { if ($ours) { Remove-Item -LiteralPath $path }; return }
if (!(Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Create the virtual environment first.' }
$link.TargetPath = $python
$link.Arguments = '"' + $entry + '"'
$link.WorkingDirectory = $PSScriptRoot
$link.IconLocation = (Join-Path $PSScriptRoot 'assets\atelier.ico') + ',0'
$link.Save()
