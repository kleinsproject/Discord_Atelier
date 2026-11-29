# Build from a fixed allowlist so local settings, tokens, logs, and conversations stay on this PC.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$root = Split-Path -Parent $PSScriptRoot
$files = @('Atelier.cmd','atelier_gui.pyw','bot.py','atelier/__init__.py','atelier/core.py','atelier/history.py','atelier/sessions.py','atelier/shared_files.py',
    'cogs/__init__.py','cogs/chat.py','atelier/reactions.py','assets/atelier.ico','tray.py','tray.ps1',
    '.env.example','share.example.md','file_access.example.json','requirements.txt','README.md','install-startup.ps1')
$build = Join-Path $root 'build'
[void][IO.Directory]::CreateDirectory($build)
$dest = Join-Path $build 'Discord-Atelier.zip'
$temp = Join-Path $build ([guid]::NewGuid().ToString() + '.zip')
try {
    $zip = [IO.Compression.ZipFile]::Open($temp, 'Create')
    try {
        foreach ($name in $files) {
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip,(Join-Path $root $name),$name)
        }
    } finally { $zip.Dispose() }
    Move-Item -LiteralPath $temp -Destination $dest -Force
} finally { if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp } }
