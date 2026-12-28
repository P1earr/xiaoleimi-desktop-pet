function Initialize-PetTray {
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    $script:trayMenu = [Windows.Forms.ContextMenuStrip]::new()
    $script:trayToggle = $trayMenu.Items.Add('隐藏桌宠')
    $trayToggle.Add_Click({ Set-PetManuallyHidden (!$view.manuallyHidden) })
    $trayMenu.Items.Add('查看 Codex 额度').Add_Click({ Show-PetQuota })
    [void]$trayMenu.Items.Add([Windows.Forms.ToolStripSeparator]::new())
    $trayMenu.Items.Add('退出桌宠').Add_Click({ $window.Close() })

    $script:petTray = [Windows.Forms.NotifyIcon]::new()
    $petTray.Icon = [Drawing.SystemIcons]::Application
    $petTray.Text = 'Codex 桌宠'
    $petTray.ContextMenuStrip = $trayMenu
    $petTray.Add_DoubleClick({ Set-PetManuallyHidden $false })
    $petTray.Visible = $true
}

function Set-PetManuallyHidden($Hidden) {
    $view.manuallyHidden = $Hidden
    $trayToggle.Text = if ($Hidden) { '显示桌宠' } else { '隐藏桌宠' }
    Update-PetFullscreen
}

function Show-PetQuota {
    if (!$quota.window) {
        $layout = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'PetQuotaWindow.xaml') -Raw -Encoding UTF8
        $quota.window = [Windows.Markup.XamlReader]::Parse($layout)
        $quota.rows = $quota.window.FindName('QuotaRows')
        $quota.status = $quota.window.FindName('QuotaStatus')
        $quota.refresh = $quota.window.FindName('RefreshQuota')
        $quota.refresh.Add_Click({ Start-PetQuotaRefresh })
        $quota.window.FindName('CloseQuota').Add_Click({ $quota.window.Hide() })
        $quota.window.Add_KeyDown({ param($sender, $event) if ($event.Key -eq 'Escape') { $quota.window.Hide() } })
        $quota.window.Add_Closing({
            param($sender, $event)
            if (!$view.closing) { $event.Cancel = $true; $sender.Hide() }
        })
        $quota.window.Add_Closed({ $quota.window = $null })
        $quota.window.Add_SizeChanged({ Move-PetQuotaNearCharacter })
    }
    if (!$quota.window.IsVisible) { $quota.window.Show() }
    Move-PetQuotaNearCharacter
    [void]$quota.window.Activate()
    Start-PetQuotaRefresh
}

function Start-PetQuotaRefresh {
    if ($quota.process) { return }
    $quota.rows.ItemsSource = $null
    $quota.status.Text = '正在查询…'
    $quota.status.FontStyle = 'Normal'
    $quota.refresh.IsEnabled = $false
    $quota.result = Join-Path $stateDirectory ("quota-result-$([Guid]::NewGuid().ToString('N')).json")
    $cache = Join-Path $stateDirectory 'quota-cache.json'
    $workerFile = Join-Path $PSScriptRoot 'Read-PetQuota.ps1'
    try {
        $quota.process = Start-Process -FilePath powershell.exe -ArgumentList @(
            '-NoProfile', '-NonInteractive', '-File', ('"' + $workerFile + '"'),
            '-CachePath', ('"' + $cache + '"'), '-ResultPath', ('"' + $quota.result + '"')
        ) -WindowStyle Hidden -PassThru -ErrorAction Stop
    } catch {
        Set-PetQuotaResult @{ status = 'unavailable' }
    }
}

function Set-PetQuotaResult($Result) {
    $quota.refresh.IsEnabled = $true
    $quota.rows.ItemsSource = @(foreach ($row in $Result.windows) {
        $minutes = [int]$row.minutes
        $duration = if ($minutes -gt 0 -and $minutes % 1440 -eq 0) { "$($minutes / 1440) 天" }
            elseif ($minutes -gt 0 -and $minutes % 60 -eq 0) { "$($minutes / 60) 小时" }
            elseif ($minutes -gt 0) { "$minutes 分钟" }
            elseif ($row.period -eq 'primary') { '主窗口' }
            else { '次窗口' }
        $title = if ($row.bucket) { "$($row.bucket) · $duration" } else { $duration }
        $reset = if ($row.resetAt -gt 0) {
            '重置时间 ' + [DateTimeOffset]::FromUnixTimeSeconds($row.resetAt).ToLocalTime().ToString('MM-dd HH:mm')
        } else { '暂无重置时间' }
        [pscustomobject]@{
            Title = $title
            Remaining = '{0:0.#}%' -f $row.remaining
            Reset = $reset
        }
    })
    $quota.status.FontStyle = if ($Result.status -eq 'stale') { 'Italic' } else { 'Normal' }
    $quota.status.Text = switch ($Result.status) {
        { $_ -in 'live', 'stale' } {
            $timestamp = [DateTimeOffset]::FromUnixTimeSeconds($Result.updatedAt).ToLocalTime().ToString('MM-dd HH:mm')
            if ($_ -eq 'stale') { "非实时 · 上次更新 $timestamp" }
            else { "更新于 $timestamp" }
        }
        'login' { '请在 Codex 登录 ChatGPT 账号后刷新。' }
        'empty' { '当前账号暂无额度窗口。' }
        default { '暂时无法查询额度。' }
    }
}

function Update-PetQuota {
    if (!$quota.process -or !$quota.process.HasExited) { return }
    $result = Read-PetState $quota.result
    [IO.File]::Delete($quota.result)
    $quota.process.Dispose()
    $quota.process = $null
    if (!$result) { $result = @{ status = 'unavailable' } }
    Set-PetQuotaResult $result
}

function Close-PetUtilities {
    if ($quota.window) { $quota.window.Close() }
    if ($quota.process) { $quota.process.Dispose() }
    if ($petTray) { $petTray.Dispose() }
    if ($trayMenu) { $trayMenu.Dispose() }
}
