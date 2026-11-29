$ErrorActionPreference = 'Stop'
$hash = [Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($PSScriptRoot.ToUpperInvariant()))
$created = $false
$mutex = [Threading.Mutex]::new($true, ('Local\DiscordAtelierTray-' + [BitConverter]::ToString($hash)), [ref]$created)
if (!$created) { $mutex.Dispose(); return }
try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    [Windows.Forms.Application]::EnableVisualStyles()
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    $pythonw = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
    $manage = Join-Path $PSScriptRoot 'install-startup.ps1'
    $tray = [Windows.Forms.NotifyIcon]::new()
    $icon = [Drawing.Icon]::new((Join-Path $PSScriptRoot 'assets\atelier.ico'), [Drawing.Size]::new(32,32))
    $tray.Icon = $icon
    $tray.Text = 'Discord Atelier'
    $menu = [Windows.Forms.ContextMenuStrip]::new()
    $version = $menu.Items.Add('バージョンを確認中…')
    $version.Enabled = $false
    $summary = $menu.Items.Add('月間API予算')
    $summary.Enabled = $false
    $detail = $menu.Items.Add('使用額を確認中…')
    $detail.Enabled = $false
    $null = $menu.Items.Add([Windows.Forms.ToolStripSeparator]::new())
    function Invoke-TrayAction([scriptblock]$task) {
        try { & $task } catch { [void][Windows.Forms.MessageBox]::Show($_.Exception.Message,'Discord Atelier') }
    }
    $restart = $menu.Items.Add('Botを再起動')
    $restart.add_Click({ Invoke-TrayAction { & $manage -Action Restart } })
    $stop = $menu.Items.Add('Botを停止')
    $stop.add_Click({ Invoke-TrayAction { & $manage -Action Stop } })
    $settings = $menu.Items.Add('設定アプリを開く')
    $settings.add_Click({ Invoke-TrayAction {
        Start-Process -FilePath $pythonw -ArgumentList ('"' + (Join-Path $PSScriptRoot 'atelier_gui.pyw') + '"') -WorkingDirectory $PSScriptRoot
    } })
    $portal = $menu.Items.Add('Discord Developer Portal を開く')
    $portal.add_Click({ Invoke-TrayAction { Start-Process 'https://discord.com/developers/applications' } })
    $apiKeys = $menu.Items.Add('OpenAI API Keys を開く')
    $apiKeys.add_Click({ Invoke-TrayAction { Start-Process 'https://platform.openai.com/api-keys' } })
    $null = $menu.Items.Add([Windows.Forms.ToolStripSeparator]::new())
    $exitItem = $menu.Items.Add('トレイを閉じる')
    $exitItem.add_Click({ [Windows.Forms.Application]::ExitThread() })
    $menu.add_Opening({
        try {
            $raw = & $python (Join-Path $PSScriptRoot 'tray.py') 2>$null
            if ($LASTEXITCODE -ne 0) { throw 'budget' }
            $b = $raw | ConvertFrom-Json
            $version.Text = 'アプリ {0}　／　稼働版 {1}' -f $b.installed,$b.running
            $summary.Text = '月間API予算 ${0}（毎月{1}日更新）' -f $b.budget,$b.renewal
            $detail.Text = if ($b.key_notice) { $b.key_notice } elseif ($b.supported) { '推定使用 ${0:F4}　残り {1:F1}%' -f $b.spent,$b.percent } else { '現在のモデルは使用額の推定対象外です' }
        } catch {
            $version.Text = 'バージョンを取得できません'
            $summary.Text = '月間API予算'
            $detail.Text = '使用額を取得できません。設定を確認してください。'
        }
    })
    $tray.ContextMenuStrip = $menu
    $tray.add_MouseClick({ param($sender,$eventArgs)
        if ($eventArgs.Button -eq [Windows.Forms.MouseButtons]::Left) {
            $menu.Show([Windows.Forms.Cursor]::Position)
        }
    })
    $tray.Visible = $true
    [Windows.Forms.Application]::Run()
} finally {
    if ($tray) { $tray.Visible = $false; $tray.Dispose() }
    if ($menu) { $menu.Dispose() }
    if ($icon) { $icon.Dispose() }
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
