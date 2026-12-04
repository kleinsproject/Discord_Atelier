# Build from a fixed allowlist so local settings, tokens, logs, and conversations stay on this PC.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$root = Split-Path -Parent $PSScriptRoot
$files = @('Atelier.cmd','atelier_gui.pyw','bot.py','atelier/__init__.py','atelier/core.py','atelier/history.py','atelier/sessions.py','atelier/shared_files.py',
    'cogs/__init__.py','cogs/chat.py','atelier/creative.py','atelier/servers.py','atelier/webpage.py','atelier/key_status.py','atelier/reactions.py','atelier/version.py','atelier/windows_icon.py','atelier/windows_instance.py','assets/atelier.ico','tray.py',
    'atelier/xpost.py','atelier/shared_urls.py','prompts/server.md','prompts/ambient.md','prompts/workshop.md','prompts/dm.md','prompts/legacy.md',
    '.env.example','share.example.md','file_access.example.json','requirements.txt','README.md','install-startup.ps1')
$build = Join-Path $root 'build'
$files += @('Atelier-template/README.md','Atelier-template/websites.md',
    'Atelier-template/glossary/server.md','Atelier-template/glossary/people.md','Atelier-template/glossary/game.md')
[void][IO.Directory]::CreateDirectory($build)
$version = (Get-Content -LiteralPath (Join-Path $root 'VERSION') -Raw).Trim()
if ($version -notmatch '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$') { throw 'Invalid VERSION.' }
$manifest = @{ version = $version }
$dest = Join-Path $build 'Discord-Atelier.zip'
$temp = Join-Path $build ([guid]::NewGuid().ToString() + '.zip')
try {
    $zip = [IO.Compression.ZipFile]::Open($temp, 'Create')
    try {
        foreach ($name in $files) {
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip,(Join-Path $root $name),$name)
        }
        $writer = [IO.StreamWriter]::new($zip.CreateEntry('atelier-build.json').Open())
        try { $writer.Write(($manifest | ConvertTo-Json -Depth 3)) } finally { $writer.Dispose() }
    } finally { $zip.Dispose() }
    Move-Item -LiteralPath $temp -Destination $dest -Force
} finally { if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp } }
