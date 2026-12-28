param([object]$ExistingWindow, [object]$PointerDirection, [switch]$VerifyController)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '.codex/hooks/PetState.ps1')
. (Join-Path $PSScriptRoot 'PetUtilities.ps1')
. (Join-Path $PSScriptRoot 'PetPlacement.ps1')
. (Join-Path $PSScriptRoot 'PetDesktopActivity.ps1')
Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase

$stateDirectory = Get-PetStateDirectory $PSScriptRoot
if (!$VerifyController) {
    $firstInstance = $false
    $instance = [Threading.Mutex]::new($true, ('Local\CodexDesktopPet-Window-' + (Split-Path -Leaf $stateDirectory)), [ref]$firstInstance)
    if (!$firstInstance) { $instance.Dispose(); return }
}

Add-Type -Path (Join-Path $PSScriptRoot 'PetScreen.cs')

$hoverRadius = 200
$hoverFrameMs = 140
if ($env:LEIMI_ANIMATION_PYTHON) {
    try {
        $settingsPath = Join-Path $PSScriptRoot 'python_pet/animation_settings.py'
        $motionSettings = & $env:LEIMI_ANIMATION_PYTHON $settingsPath 2>$null | ConvertFrom-Json
        if ($LASTEXITCODE -eq 0 -and $motionSettings.hoverRadius -gt 0 -and $motionSettings.hoverFrameMs -gt 0) {
            $hoverRadius = [int]$motionSettings.hoverRadius
            $hoverFrameMs = [int]$motionSettings.hoverFrameMs
        }
    } catch {
        # Use the built-in motion settings if Python is unavailable.
    }
}

$titles = @{ working = '工作中'; approval = '等待审批'; completed = '已完成'; stopped = '已停止'; failed = '任务失败' }
$petToolbarHeight = 40
$details = @{ working = '正在思考…'; approval = '打开会话查看审批请求'; completed = '已完成'; stopped = '已停止'; failed = '任务失败，打开会话查看详情' }
$activities = @{
    thinking = '正在思考…'
    searching = '正在搜索…'
    reading = '正在读取文件…'
    editing = '正在修改文件…'
    command = '正在运行命令…'
    tool = '正在调用工具…'
    replying = '正在撰写回复…'
}
$lifetime = @{
    working = [TimeSpan]::FromDays(1)
    approval = [TimeSpan]::FromDays(1)
    completed = [TimeSpan]::FromMinutes(5)
    stopped = [TimeSpan]::FromMinutes(5)
    failed = [TimeSpan]::FromMinutes(5)
    interrupted = [TimeSpan]::FromMinutes(5)
}

function Find-PetLocalSession($State, $Now, $Refresh = $false) {
    $threadId = Get-PetThreadId $State.threadId
    if (!$threadId) { return }

    $path = Get-PetLocalTranscript $sessionDirectory $threadId $State.transcriptPath
    if ($path -and [IO.File]::Exists($path)) { return $path }

    # Older desktop-pet records don't include a transcript path.
    $cached = $view.sessions[$threadId]
    if ($cached.path -and [IO.File]::Exists($cached.path)) { return $cached.path }
    if (!$Refresh -and $cached -and !$cached.path -and $cached.retryAt -gt $Now) { return }

    $file = Get-ChildItem -LiteralPath $sessionDirectory -Filter "*-$threadId.jsonl" -File -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1
    $view.sessions[$threadId] = @{ path = $file.FullName; retryAt = $Now + 5000 }
    $file.FullName
}

function Read-PetAnimations($Path) {
    if (!(Test-Path -LiteralPath $Path -PathType Leaf)) { return @{} }
    try {
        $atlas = [Windows.Media.Imaging.BitmapDecoder]::Create(
            [Uri]::new($Path), [Windows.Media.Imaging.BitmapCreateOptions]::None,
            [Windows.Media.Imaging.BitmapCacheOption]::OnLoad).Frames[0]
        if ($atlas.PixelWidth -ne 1536 -or $atlas.PixelHeight -notin 1872, 2288) { return @{} }

        $rows = @{ idle = 0; right = 1; left = 2; wave = 3; completed = 4; failed = 5; approval = 6; working = 7 }
        $counts = @{ idle = 6; right = 8; left = 8; wave = 4; completed = 5; failed = 8; approval = 6; working = 6 }
        $result = @{}
        foreach ($state in $rows.Keys) {
            $count = $counts[$state]
            $result[$state] = @(for ($column = 0; $column -lt $count; $column++) {
                $cell = [Windows.Int32Rect]::new(($column * 192), ($rows[$state] * 208), 192, 208)
                $frame = [Windows.Media.Imaging.CroppedBitmap]::new($atlas, $cell)
                $frame.Freeze()
                $frame
            })
        }
        $result.hover = $result.completed
        if ($atlas.PixelHeight -eq 2288) {
            $result.look = @(for ($direction = 0; $direction -lt 16; $direction++) {
                $row = 9 + [Math]::Floor($direction / 8)
                $cell = [Windows.Int32Rect]::new((($direction % 8) * 192), ($row * 208), 192, 208)
                $frame = [Windows.Media.Imaging.CroppedBitmap]::new($atlas, $cell)
                $frame.Freeze()
                $frame
            })
        }
        $result
    } catch {
        # An unavailable sprite decoder or asset still leaves a usable desktop pet.
        @{}
    }
}

function Set-PetAnimation($Status) {
    if ($animations.Count -eq 0 -or $view.animation -eq $Status) { return }
    $view.animation = $Status
    $view.looking = $false
    $view.frame = 0
    $view.blinkAt = [DateTime]::UtcNow.AddSeconds(14)
    $sprite.Source = $animations[$Status][0]
}

function Update-PetHover {
    if (!$animations.hover -or ![Windows.PresentationSource]::FromVisual($pet)) { return }
    $cursor = [PetScreen]::Cursor()
    $pointer = $pet.PointFromScreen([Windows.Point]::new($cursor.X, $cursor.Y))
    $x = $pointer.X - $pet.ActualWidth / 2
    $y = $pointer.Y - $pet.ActualHeight * .43
    $distanceSquared = $x * $x + $y * $y
    $nearby = $distanceSquared -le ($hoverRadius * $hoverRadius)
    $entered = $nearby -and !$view.pointerNearby
    $view.pointerNearby = $nearby
    if ($nearby -and !$view.dragOrigin -and [Windows.SystemParameters]::ClientAreaAnimation) {
        if ($entered -and $view.animation -notin 'hover','wave','completed') {
            Set-PetAnimation 'hover'
            return
        }
        if ($view.animation -eq 'idle' -and $animations.look -and $distanceSquared -ge 64) {
            if ($PointerDirection) {
                $index = $PointerDirection.Invoke([double]$x, [double]$y)
            } else {
                $angle = [Math]::Atan2($x, -$y) * 180 / [Math]::PI
                $index = [int][Math]::Floor(($angle + 360 + 11.25) / 22.5) % 16
            }
            $sprite.Source = $animations.look[$index]
            $view.looking = $true
            return
        }
    }
    if ($view.looking) {
        $sprite.Source = $animations.idle[$view.frame]
        $view.looking = $false
    }
}

function Invoke-PetWave($Event, $CooldownMs) {
    $now = [DateTime]::UtcNow
    if ($view.dragOrigin -or $view.animation -in 'wave','completed' -or
        ($view.lastWave[$Event] -and ($now - $view.lastWave[$Event]).TotalMilliseconds -lt $CooldownMs)) { return }
    $view.lastWave[$Event] = $now
    Set-PetAnimation 'wave'
}

function Update-PetExpression($State) {
    $view.restAnimation = if ($State.status -in 'working','approval','failed') { $State.status } else { 'idle' }
    if ($view.dragging) { return }
    if ($State.status -eq 'completed' -and $view.playedCompletion -ne "$($State.threadId):$($State.turnId)") {
        $view.playedCompletion = "$($State.threadId):$($State.turnId)"
        Set-PetAnimation 'completed'
    } elseif ($view.animation -notin 'wave','completed','hover') { Set-PetAnimation $view.restAnimation }
}

# Work on the project-local state files the hook already publishes.
function Get-PetReminderSnapshot($Now) {
    $prune = $Now -ge $view.pruneAt
    if ($prune) { $view.pruneAt = $Now + 60000 }

    foreach ($file in Get-ChildItem -LiteralPath $stateDirectory -Filter '*.json' -File -ErrorAction SilentlyContinue) {
        $threadId = Get-PetThreadId $file.BaseName
        if (!$threadId) { continue }
        $state = Read-PetState $file.FullName
        if (!$state -or $threadId -ne (Get-PetThreadId $state.threadId) -or !$state.status -or !$lifetime.ContainsKey($state.status)) { continue }

        $cutoff = $Now - $lifetime[$state.status].TotalMilliseconds
        if ($state.updatedAt -lt $cutoff) {
            if ($prune) { Remove-PetStateIfExpired $file.FullName $threadId $state.status $cutoff }
            continue
        }
        if ($state.status -eq 'interrupted' -or $view.dismissed[$threadId] -eq $state.updatedAt) { continue }
        if (!(Find-PetLocalSession $state $Now)) { continue }
        $state
    }
}

function Remove-PetStateIfExpired($Path, $ThreadId, $Status, $Cutoff) {
    # Recheck under the publisher's per-thread lock before discarding cache state.
    $mutex = [Threading.Mutex]::new($false, "Local\CodexDesktopPet-$ThreadId")
    $locked = $false
    try {
        try { $locked = $mutex.WaitOne(0) }
        catch [Threading.AbandonedMutexException] { $locked = $true }
        if (!$locked) { return }
        $latest = Read-PetState $Path
        if ($latest -and $latest.threadId -eq $ThreadId -and $latest.status -eq $Status -and $latest.updatedAt -lt $Cutoff) {
            [IO.File]::Delete($Path)
        }
    } catch [IO.IOException] {
        # Retry on the next cleanup pass if another process holds the cache file.
    } finally {
        if ($locked) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

function Get-PetThreadTitle($State) {
    # The local title index also picks up renames made in the desktop app.
    $stamp = [IO.File]::GetLastWriteTimeUtc($titleIndex)
    if ($stamp -ne $view.titleStamp) {
        $view.titleStamp = $stamp
        $view.threadTitles = @{}
        try {
            foreach ($line in [IO.File]::ReadLines($titleIndex, [Text.Encoding]::UTF8)) {
                try { $entry = $line | ConvertFrom-Json -ErrorAction Stop } catch { continue }
                if ($entry.id -and $entry.thread_name) { $view.threadTitles[$entry.id] = $entry.thread_name }
            }
        } catch [IO.IOException] { $view.titleStamp = $null }
    }
    if ($view.threadTitles[$State.threadId]) { return Format-PetLine $view.threadTitles[$State.threadId] 80 }
    if ($State.title) { return Format-PetLine $State.title 80 }
    $projectName
}

function Get-PetActiveJob($State) {
    if (!$State -or $State.status -ne 'working') { return }
    $view.jobs | Where-Object { $_.threadId -eq $State.threadId -and $_.turnId -eq $State.turnId -and !$_.process.HasExited } | Select-Object -First 1
}

function Get-PetReminderKey($State) {
    "$($State.turnId):$($State.status)"
}

function Get-PetReminderDetail($State) {
    if ($view.busyThread -eq $State.threadId -and $State.threadId) {
        if ($view.jobs | Where-Object { $_.threadId -eq $State.threadId -and !$_.process.HasExited } | Select-Object -First 1) {
            return '正在后台处理，结束后可打开会话'
        }
        $view.busyThread = $null
    }
    $activity = [string]$State.activity
    $summary = Format-PetLine $State.summary 160
    if ($State.status -eq 'working' -and $State.activityDetail) { return Format-PetLine $State.activityDetail 120 }
    if ($State.status -eq 'working' -and $activities.ContainsKey($activity) -and
        ($activity -ne 'replying' -or !$summary)) {
        return $activities[$activity]
    }
    if ($summary -and $State.status -in 'failed', 'stopped') {
        return "$($details[$State.status]) · $summary"
    }
    if ($summary) { return $summary }
    $details[$State.status]
}

function Set-PetReminderRead($State) {
    $key = Get-PetReminderKey $State
    if ($view.read[$State.threadId].key -eq $key) { return }
    $now = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $view.read[$State.threadId] = @{ key = $key; at = $now }
    foreach ($id in @($view.read.Keys)) {
        if ($view.read[$id].at -lt ($now - [TimeSpan]::FromDays(2).TotalMilliseconds)) { $view.read.Remove($id) }
    }
    try { Write-PetJson $readPath @{ entries = $view.read } }
    catch [IO.IOException] { }
}

function Set-PetStackLayer($Element, $Scale, $Visible) {
    $opacity = if ($Visible) { 1 } else { 0 }
    $factor = if ($Visible) { 1 } else { .82 }
    Invoke-PetTween $Element ([Windows.UIElement]::OpacityProperty) $opacity 170
    Invoke-PetTween $Scale ([Windows.Media.ScaleTransform]::ScaleXProperty) $factor 195
    Invoke-PetTween $Scale ([Windows.Media.ScaleTransform]::ScaleYProperty) $factor 195
}

function Test-PetReminderVisible($State) {
    $State.status -in 'working', 'approval' -or $view.read[$State.threadId].key -ne (Get-PetReminderKey $State)
}

function Update-PetReminderList {
    $view.reminders = @($view.rows | Where-Object { Test-PetReminderVisible $_ } |
        Sort-Object @{ Expression = {
            switch ($_.status) { 'approval' { 0 }; 'working' { 1 }; 'completed' { 2 }; default { 3 } }
        } }, @{ Expression = { $_.updatedAt }; Descending = $true })
    $count = $view.reminders.Count
    $activeStyle = if ([Windows.SystemParameters]::ClientAreaAnimation) { 'animated' } else { 'working' }
    Update-PetReminderToggle $count
    if (!$reminderPopup.IsOpen) { return }

    $stackCount = if ($view.followInPopup) { 1 } else { $count }
    if ($stackCount -ne $view.stackCount) {
        $stackView.MinHeight = if ($stackCount -gt 1) { 68 } else { 56 }
        Set-PetStackLayer $stackRearOne $stackRearOneScale ($stackCount -gt 1)
        Set-PetStackLayer $stackRearTwo $stackRearTwoScale ($stackCount -gt 2)
        $view.stackCount = $stackCount
    }
    $entries = @(foreach ($row in $view.reminders) {
        [pscustomobject]@{
            State = $row
            Title = Get-PetThreadTitle $row
            Preview = Get-PetReminderDetail $row
            Completed = $row.status -eq 'completed'
            ActivityStyle = if ($row.status -eq 'working') { $activeStyle } else { '' }
        }
    })
    $stackTop.IsEnabled = $count -gt 0
    $stackTop.Content = if ($count) { $entries[0] } else { [pscustomobject]@{ Title = '暂无进行中的任务或新提醒'; Preview = ''; Completed = $false } }
    $stackFollow.Visibility = if ($count -and !$view.followInPopup) { 'Visible' } else { 'Collapsed' }
    $stackTop.ToolTip = if ($view.followInPopup) { '打开 Codex 会话' } else { '展开所有提醒' }
    [Windows.Automation.AutomationProperties]::SetName($stackTop, $stackTop.ToolTip)
    if ($view.followInPopup) {
        $follow = $view.rows | Where-Object threadId -eq $view.followState.threadId | Select-Object -First 1
        if ($follow) { $view.followState = $follow } else { $follow = $view.followState }
        $job = Get-PetActiveJob $follow
        $stackStop.Visibility = if ($job) { 'Visible' } else { 'Collapsed' }
        $stackStop.IsEnabled = $job -and !$job.control
        $stackTop.IsEnabled = $true
        $stackTop.Content = [pscustomobject]@{
            State = $follow
            Title = Get-PetThreadTitle $follow
            Preview = if ($view.sending) { '正在提交续聊…' } elseif ($view.followError) { $view.followError } elseif ($job.controlError) { $job.controlError } elseif ($view.branchThread -eq $follow.threadId) { '续聊分支 · ' + (Get-PetReminderDetail $follow) } else { Get-PetReminderDetail $follow }
            Completed = $follow.status -eq 'completed'
            ActivityStyle = if ($follow.status -eq 'working') { $activeStyle } else { '' }
        }
    }
    if ($view.reminderMode -eq 'list' -and !$count) { Show-PetReminderPopup 'stack'; return }
    if (!$view.reminderOpening -and $view.reminderMode -eq 'list') {
        $signature = (@($entries | ForEach-Object { "$($_.State.threadId)|$(Get-PetReminderKey $_.State)|$($_.Title)|$($_.Preview)" }) -join "`n")
        if ($signature -ne $view.listSignature) {
            $view.listSignature = $signature
            $reminderList.ItemsSource = $entries
        }
    }
}

function Update-PetReminderToggle($Count) {
    $expanded = $reminderPopup.IsOpen
    $reminderBell.Visibility = if ($expanded) { 'Collapsed' } else { 'Visible' }
    $reminderChevron.Visibility = if ($expanded) { 'Visible' } else { 'Collapsed' }
    $bellCount.Text = [string]$Count
    $bellBadge.Visibility = if ($Count -gt 0 -and !$expanded) { 'Visible' } else { 'Collapsed' }
    $more.ToolTip = if ($expanded) { '收起提醒' } else { '任务提醒' }
    $name = if ($expanded) { '收起提醒' } else { "任务提醒，$Count 条" }
    [Windows.Automation.AutomationProperties]::SetName($more, $name)
}

function Show-PetReminderPopup($Mode) {
    $popupCloseTimer.Stop()
    Update-PetEdgeLayout
    $view.reminderMode = $Mode
    $stackView.Visibility = if ($Mode -eq 'stack') { 'Visible' } else { 'Collapsed' }
    $reminderListView.Visibility = if ($Mode -eq 'list') { 'Visible' } else { 'Collapsed' }
    $opacity = [Windows.UIElement]::OpacityProperty
    $reminderSelector.BeginAnimation($opacity, $null)
    $reminderSelector.Opacity = .25
    $reminderPopup.IsOpen = $true
    Update-PetReminderList
    Invoke-PetTween $reminderSelector $opacity 1 175
    Invoke-PetTween $reminderSelectorScale ([Windows.Media.ScaleTransform]::ScaleXProperty) 1 215
    Invoke-PetTween $reminderSelectorScale ([Windows.Media.ScaleTransform]::ScaleYProperty) 1 215
}

function Hide-PetReminderPopup {
    if (!$reminderPopup.IsOpen -or $view.sending -or $view.followJob.control) { return }
    if ($view.followInPopup) { Set-PetFollow $null }
    Invoke-PetTween $reminderSelector ([Windows.UIElement]::OpacityProperty) 0 150
    Invoke-PetTween $reminderSelectorScale ([Windows.Media.ScaleTransform]::ScaleXProperty) .87 185
    Invoke-PetTween $reminderSelectorScale ([Windows.Media.ScaleTransform]::ScaleYProperty) .88 185
    $popupCloseTimer.Start()
}

function Update-PetWindow {
    $now = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $stored = @(Get-PetReminderSnapshot $now)
    $view.rows = @(Merge-PetDesktopActivity $stored $now | Sort-Object @{ Expression = { $_.status -eq 'approval' }; Descending = $true }, @{ Expression = { $_.updatedAt }; Descending = $true })
    foreach ($key in @($view.dismissed.Keys)) {
        if ($view.dismissed[$key] -lt ($now - $lifetime.completed.TotalMilliseconds)) { $view.dismissed.Remove($key) }
    }
    foreach ($key in @($view.sessions.Keys)) {
        if ($view.sessions[$key].retryAt -lt ($now - 60000)) { $view.sessions.Remove($key) }
    }
    Update-PetReminderList

    $view.current = if ($view.pinnedThread) {
        $view.rows | Where-Object threadId -eq $view.pinnedThread | Select-Object -First 1
    } else { $view.rows | Select-Object -First 1 }
    if ($view.pinnedThread) {
        if (!$view.current -and $view.followState.threadId -eq $view.pinnedThread) { $view.current = $view.followState }
        if ($view.current) {
            $view.pinnedLocated = $true
            if ($view.followState.threadId -eq $view.current.threadId) { $view.followState = $view.current }
        }
        elseif ($view.pinnedLocated) { Set-PetPanel ''; return }
    }
    Update-PetDock
    if ($view.mode) {
        $emptyNotice.Visibility = if ($view.mode -eq 'reminders' -and !$view.current) { 'Visible' } else { 'Hidden' }
        $notice.Visibility = if ($view.mode -eq 'reminders' -and $view.current) { 'Visible' } else { 'Hidden' }
    }
    $job = Get-PetActiveJob $view.current
    $panelSheen.Tag = if ($view.mode -eq 'reminders' -and $view.current.status -eq 'working') {
        if ([Windows.SystemParameters]::ClientAreaAnimation) { 'animated' } else { 'working' }
    } else { $null }
    $showActions = $view.mode -eq 'reminders' -and $view.current
    $turnActions.Visibility = if ($showActions) { 'Visible' } else { 'Collapsed' }
    $stopTurn.Visibility = if ($job) { 'Visible' } else { 'Collapsed' }
    $showFollowArrow = $showActions -and !$view.followState
    $followTurn.Visibility = if ($showFollowArrow) { 'Visible' } else { 'Collapsed' }
    $actionWidth = 0
    if ($showFollowArrow) { $actionWidth += 29 }
    if ($job) { $actionWidth += 33 }
    $noticeCopy.Margin = [Windows.Thickness]::new(0, 0, $actionWidth, 0)
    $followTurn.IsEnabled = $showActions -and !$view.sending -and !$job.control
    $stopTurn.IsEnabled = $showActions -and $job -and !$job.control
    if (!$view.current) {
        $emptyNotice.Text = if ($view.pinnedThread) { '正在打开新会话…' } else { '暂无任务提醒' }
        Update-PetExpression $null
        return
    }
    $state = $view.current
    $completionMark.Visibility = if ($state.status -eq 'completed') { 'Visible' } else { 'Collapsed' }
    $statusText.Text = Get-PetThreadTitle $state
    $noticeText.Text = if ($view.launchError -eq $state.threadId) { '打开失败，点击重试' }
        elseif ($view.followState.threadId -eq $state.threadId -and $view.followError) { $view.followError }
        elseif ($job.controlError) { $job.controlError }
        elseif ($job.control -and $job.control.action -eq 'stop') { '正在停止…' }
        elseif ($view.branchThread -eq $state.threadId) { '续聊分支 · ' + (Get-PetReminderDetail $state) }
        else { Get-PetReminderDetail $state }
    Update-PetExpression $state
    [Windows.Automation.AutomationProperties]::SetName($notice, "$($statusText.Text)，打开 Codex 会话")
}

function Open-CodexUri($Uri) {
    $link = [Diagnostics.ProcessStartInfo]::new($Uri)
    $link.UseShellExecute = $true
    [void][Diagnostics.Process]::Start($link)
}

function Open-PetThread($State) {
    $threadId = Get-PetThreadId $State.threadId
    if (!$threadId) { return }
    $backgroundJob = $view.jobs | Where-Object {
        $_.threadId -eq $threadId -and !$_.process.HasExited
    } | Select-Object -First 1
    if ($backgroundJob) {
        $view.busyThread = $threadId
        Update-PetWindow
        return
    }
    if ($view.busyThread -eq $threadId) { $view.busyThread = $null }
    if (!(Find-PetLocalSession $State ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()))) {
        Update-PetWindow
        return
    }
    try {
        Open-CodexUri "codex://threads/$threadId"
        $view.launchError = $null
        Set-PetReminderRead $State
        if ($State.status -eq 'completed') { $view.dismissed[$threadId] = $State.updatedAt }
        Set-PetPanel ''
    } catch {
        $view.launchError = $threadId
    }
    Update-PetWindow
}

function Invoke-PetTween($Target, $Property, $To, $Duration, $Delay = 0, $Elastic = $false) {
    $animation = [Windows.Media.Animation.DoubleAnimation]::new()
    $animation.From = [double]$Target.GetValue($Property)
    $animation.To = $To
    $animation.Duration = [Windows.Duration]::new([TimeSpan]::FromMilliseconds($Duration))
    $animation.BeginTime = [TimeSpan]::FromMilliseconds($Delay)
    $ease = if ($Elastic) {
        $back = [Windows.Media.Animation.BackEase]::new()
        $back.Amplitude = .18
        $back
    } else { [Windows.Media.Animation.CubicEase]::new() }
    $ease.EasingMode = 'EaseOut'
    $animation.EasingFunction = $ease
    $Target.BeginAnimation($Property, $animation)
}

function Set-PetScale($Size, $Duration) {
    Invoke-PetTween $petScale ([Windows.Media.ScaleTransform]::ScaleXProperty) $Size $Duration
    Invoke-PetTween $petScale ([Windows.Media.ScaleTransform]::ScaleYProperty) $Size $Duration
}

function Test-PetDockProximity {
    if (!$window.IsVisible -or ![Windows.PresentationSource]::FromVisual($pet)) { return $false }
    $cursor = [PetScreen]::Cursor()
    $screenPoint = [Windows.Point]::new($cursor.X, $cursor.Y)
    foreach ($element in $pet, $dock) {
        $bounds = [Windows.Rect]::new(0, 0, $element.ActualWidth, $element.ActualHeight)
        $bounds.Inflate(6, 5)
        if ($bounds.Contains($element.PointFromScreen($screenPoint))) { return $true }
    }
    return $false
}

function Update-PetDock {
    $show = [bool]($view.mode -or $pet.IsMouseOver -or $dock.IsMouseOver -or $menu.IsOpen -or $reminderPopup.IsOpen -or [DateTime]::UtcNow -lt $view.dockUntil -or (Test-PetDockProximity))
    $shape = if ($view.mode -eq 'draft') { 'draft' } elseif ($show) { 'icons' } else { 'idle' }
    if ($shape -eq $view.dockShape) { return }
    $view.dockShape = $shape
    $dock.IsHitTestVisible = $shape -ne 'idle'
    $dockIcons.IsHitTestVisible = $shape -eq 'icons'
    $composer.IsHitTestVisible = $shape -eq 'draft' -or [bool]$view.followState

    $width = @{ idle = 24; icons = 92; draft = 352 }[$shape]
    $height = if ($shape -eq 'idle') { 6 } else { $petToolbarHeight }
    $radius = if ($shape -eq 'idle') { 3 } else { 20 }
    $duration = if ($shape -eq 'draft') { 260 } else { 215 }
    Invoke-PetTween $dock ([Windows.FrameworkElement]::WidthProperty) $width $duration
    Invoke-PetTween $dock ([Windows.FrameworkElement]::HeightProperty) $height $duration
    Invoke-PetTween $dockSurface ([Windows.Shapes.Rectangle]::RadiusXProperty) $radius $duration
    Invoke-PetTween $dockSurface ([Windows.Shapes.Rectangle]::RadiusYProperty) $radius $duration
    $opacity = [Windows.UIElement]::OpacityProperty
    if ($shape -eq 'icons') { Invoke-PetTween $dockIcons $opacity 1 105 100 }
    else { Invoke-PetTween $dockIcons $opacity 0 85 }
    if ($view.followState) { $composer.BeginAnimation($opacity, $null); $composer.Opacity = 1 }
    elseif ($shape -eq 'draft') { Invoke-PetTween $composer $opacity 1 115 135 }
    else { Invoke-PetTween $composer $opacity 0 85 }
    Update-PetEdgeLayout
}

function Set-PetPanel($Mode) {
    if ($Mode -eq $view.mode) { return }
    if ($view.sending -or $view.followJob.control) { return }
    $wasOpen = $view.mode -eq 'reminders'
    if ($Mode -ne 'reminders') {
        Set-PetFollow $null
        $view.pinnedThread = $null
        $view.pinnedLocated = $false
    }
    $view.mode = $Mode
    $panel.IsHitTestVisible = $Mode -eq 'reminders'
    $opacity = [Windows.UIElement]::OpacityProperty
    if ($Mode -eq 'reminders') {
        Update-PetWindow
        if (!$wasOpen) {
            Invoke-PetTween $panelFrame $opacity 1 125
            Invoke-PetTween $panelScale ([Windows.Media.ScaleTransform]::ScaleXProperty) 1 240 0 $true
            Invoke-PetTween $panelScale ([Windows.Media.ScaleTransform]::ScaleYProperty) 1 240 0 $true
            Invoke-PetTween $panelContent $opacity 1 115 120
        } else {
            $panelContent.BeginAnimation($opacity, $null)
            $panelContent.Opacity = 0
            Invoke-PetTween $panelContent $opacity 1 135
        }
    } elseif ($wasOpen) {
        Invoke-PetTween $panelContent $opacity 0 85
        Invoke-PetTween $panelFrame $opacity 0 165 40
        Invoke-PetTween $panelScale ([Windows.Media.ScaleTransform]::ScaleXProperty) .28 170 45
        Invoke-PetTween $panelScale ([Windows.Media.ScaleTransform]::ScaleYProperty) .32 170 45
    }
    Update-PetDock
    if ($Mode -eq 'draft') {
        [void]$window.Activate()
        [void]$draft.Focus()
    }
}

function Set-PetFollow($State, [switch]$InPopup) {
    if ($State.threadId -eq $view.followState.threadId) { return }
    if ($view.followState) {
        if ($draft.Text) { $view.followDrafts[$view.followState.threadId] = $draft.Text }
        else { $view.followDrafts.Remove($view.followState.threadId) }
    } elseif ($State) {
        $view.newDraft = $draft.Text
    }
    $view.followState = $State
    $view.followJob = $null
    $view.followError = $null
    $draft.Text = if ($State) { [string]$view.followDrafts[$State.threadId] } else { [string]$view.newDraft }
    $draftHint.Text = if ($State) { '继续跟进' } else { '开始新聊天' }
    $sendDraft.ToolTip = if ($State) { '发送跟进，必要时在新分支继续' } else { '发送到 Codex' }
    $opacity = [Windows.UIElement]::OpacityProperty
    $height = [Windows.FrameworkElement]::HeightProperty
    $wasInPopup = $view.followInPopup
    $view.followInPopup = [bool]($State -and $InPopup)
    $dockComposerHost.Child = $null
    $followComposerHost.Child = $null
    $stackComposerHost.Child = $null
    $followComposerHost.Visibility = 'Collapsed'
    $stackComposerHost.Visibility = 'Collapsed'
    $stackClose.Visibility = 'Collapsed'
    $stackStop.Visibility = 'Collapsed'
    $composer.BeginAnimation($opacity, $null)
    $composer.Opacity = 0
    $composer.IsHitTestVisible = [bool]$State
    if ($view.followInPopup) {
        $stackComposerHost.Child = $composer
        $stackComposerHost.Visibility = 'Visible'
        $stackClose.Visibility = 'Visible'
        Invoke-PetTween $stackFront $height 102 225
    } elseif ($State) {
        $followComposerHost.Child = $composer
        $followComposerHost.Visibility = 'Visible'
        Invoke-PetTween $panel $height 108 225
    } else {
        $dockComposerHost.Child = $composer
    }
    if ($wasInPopup -and !$view.followInPopup) { Invoke-PetTween $stackFront $height 56 210 }
    if (!$State -and !$wasInPopup) { Invoke-PetTween $panel $height 68 210 }
    Update-PetDock
    Update-PetEdgeLayout
    if ($State) { Invoke-PetTween $composer $opacity 1 115 80 }
}

function Open-PetFollow($State, [switch]$InPopup) {
    if (!$State -or $view.sending -or $view.followJob.control) { return }
    if (!(Find-PetLocalSession $State ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()))) { return }
    $popupCloseTimer.Stop()
    if ($InPopup) {
        Set-PetPanel ''
        $view.reminderMode = 'stack'
        $stackView.Visibility = 'Visible'
        $reminderListView.Visibility = 'Collapsed'
        Set-PetFollow $State -InPopup
    } else {
        $view.pinnedThread = $State.threadId
        $view.pinnedLocated = $false
        Set-PetPanel 'reminders'
        Set-PetFollow $State
    }
    Update-PetWindow
    [void]$window.Activate()
    [void]$draft.Focus()
}

function Send-PetControl($Job, $Action, $Text) {
    if (!$Job -or $Job.process.HasExited -or $Job.control) { return }
    $request = @{ id = [Guid]::NewGuid().ToString('N'); action = $Action; text = $Text }
    try {
        Write-PetJson (Join-Path $Job.directory 'control.json') $request
        $Job.control = $request
        $Job.controlError = $null
        if ($Action -eq 'follow') { $view.followJob = $Job; $sendDraft.IsEnabled = $false }
    } catch {
        $Job.controlError = '操作提交失败，请重试'
    }
    Update-PetWindow
}

function Open-PetDraft {
    $text = $draft.Text.Trim()
    if (!$text -or $view.sending) { return }
    $target = $null
    if ($view.followState) {
        $view.followError = $null
        $state = Read-PetState (Join-Path $stateDirectory "$($view.followState.threadId).json")
        if (!$state) { $state = $view.followState }
        $job = Get-PetActiveJob $state
        if ($job) { Send-PetControl $job 'follow' $text; return }
        $path = Find-PetLocalSession $state ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()) $true
        if (!$path) {
            $view.followError = '找不到本机会话，草稿已保留。'
            Update-PetWindow
            return
        }
        $target = @{ threadId = $state.threadId; turnId = $state.turnId; transcriptPath = $path; title = Get-PetThreadTitle $state }
    }
    $resumeState = $null
    if ($target) { $resumeState = $state }

    $dir = Join-Path $env:TEMP ('codex-pet-turn-' + [Guid]::NewGuid().ToString('N'))
    $request = Join-Path $dir 'request.txt'
    try {
        [void][IO.Directory]::CreateDirectory($dir)
        [IO.File]::WriteAllText($request, $text, [Text.UTF8Encoding]::new($false))
        if ($target) { Write-PetJson (Join-Path $dir 'target.json') $target }
        $worker = Join-Path $PSScriptRoot 'Start-PetTurn.ps1'
        $process = Start-Process -FilePath powershell.exe -ArgumentList @('-NoProfile', '-NonInteractive', '-File', ('"' + $worker + '"'), ('"' + $request + '"')) -WindowStyle Hidden -PassThru -ErrorAction Stop
        $view.jobs.Add(@{ process = $process; directory = $dir; delivered = $false; resumeState = $resumeState })
        $view.sending = $true
        $sendDraft.IsEnabled = $false
        $draft.IsReadOnly = $true
        $sendDraft.ToolTip = '正在提交给 Codex'
    } catch {
        [IO.File]::Delete($request)
        [IO.File]::Delete((Join-Path $dir 'target.json'))
        if ([IO.Directory]::Exists($dir)) { [IO.Directory]::Delete($dir) }
        $sendDraft.ToolTip = '无法启动 Codex，点击重试'
    }
}

function Update-PetSubmissions {
    foreach ($job in $view.jobs.ToArray()) {
        $receipt = Read-PetState (Join-Path $job.directory 'receipt.json')
        if (!$job.delivered -and ($receipt -or $job.process.HasExited)) {
            $job.delivered = $true
            $view.sending = $false
            $draft.IsReadOnly = $false
            if ($receipt.status -eq 'started') {
                $job.threadId = Get-PetThreadId $receipt.threadId
                $job.turnId = $receipt.turnId
                $draft.Clear()
                if ($job.resumeState) {
                    Set-PetReminderRead $job.resumeState
                    $view.followDrafts.Remove($job.resumeState.threadId)
                    $view.followState = [pscustomobject]@{
                        threadId = $job.threadId
                        turnId = $job.turnId
                        status = 'working'
                        title = Get-PetThreadTitle $job.resumeState
                        transcriptPath = if (!$receipt.forked) { $job.resumeState.transcriptPath }
                    }
                    if (!$view.followInPopup) {
                        $view.pinnedThread = $job.threadId
                        $view.pinnedLocated = $false
                    }
                    if ($receipt.forked) { $view.branchThread = $job.threadId }
                    Update-PetWindow
                } else {
                    Set-PetPanel ''
                }
                $sendDraft.ToolTip = '发送到 Codex'
            } else {
                $sendDraft.IsEnabled = ![string]::IsNullOrWhiteSpace($draft.Text)
                $sendDraft.ToolTip = if ($receipt.detail) { "发送失败，草稿已保留。$($receipt.detail)" } else { '发送失败，草稿已保留' }
                if ($job.resumeState) {
                    if ($receipt.reason -eq 'desktopOwnsThread') {
                        $view.followError = '暂时无法继续这条会话，草稿已保留。'
                    } else { $view.followError = '续聊未发送，草稿已保留。' }
                }
            }
        }
        if ($job.control) {
            $response = Read-PetState (Join-Path $job.directory 'control-result.json')
            if ($response.id -eq $job.control.id -or $job.process.HasExited) {
                $ok = $response.id -eq $job.control.id -and $response.status -eq 'ok'
                $action = $job.control.action
                $job.control = $null
                if (!$ok) { $job.controlError = '这一轮已结束，或操作未生效' }
                if ($view.followJob -eq $job) {
                    $view.followJob = $null
                    if ($ok -and $action -eq 'follow') { $draft.Clear(); $view.followError = $null }
                    else {
                        $view.followError = '跟进未发送，草稿已保留。'
                        $sendDraft.IsEnabled = ![string]::IsNullOrWhiteSpace($draft.Text)
                    }
                }
            }
        }
        if ($job.process.HasExited) {
            foreach ($name in 'request.txt', 'target.json', 'receipt.json', 'control.json', 'control-result.json') { [IO.File]::Delete((Join-Path $job.directory $name)) }
            [IO.Directory]::Delete($job.directory)
            $job.process.Dispose()
            [void]$view.jobs.Remove($job)
        }
    }
}

function Open-PetDesktop {
    if ($view.current) { Open-PetThread $view.current; return }
    try {
        $app = Get-StartApps | Where-Object AppID -Like 'OpenAI.Codex_*' | Select-Object -First 1
        if ($app) { Start-Process explorer.exe -ArgumentList ('shell:AppsFolder\' + $app.AppID) }
        else { Open-CodexUri 'codex://threads/new' }
    } catch {
        $pet.ToolTip = '无法打开 Codex'
    }
}

if ($ExistingWindow) {
    $window = $ExistingWindow
} else {
    $xaml = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'PetWindow.xaml') -Raw -Encoding utf8
    $reader = [Xml.XmlNodeReader]::new([xml]$xaml)
    try { $window = [Windows.Markup.XamlReader]::Load($reader) }
    finally { $reader.Dispose() }
}

$notice = $window.FindName('Notice')
$completionMark = $window.FindName('CompletionMark')
$closeNotice = $window.FindName('CloseNotice')
$statusText = $window.FindName('StatusText')
$noticeText = $window.FindName('NoticeText')
$noticeCopy = $window.FindName('NoticeCopy')
$turnActions = $window.FindName('TurnActions')
$followTurn = $window.FindName('FollowTurn')
$stopTurn = $window.FindName('StopTurn')
$dock = $window.FindName('Dock')
$dockPlacement = $window.FindName('DockPlacement')
$dockSurface = $window.FindName('DockSurface')
$compose = $window.FindName('Compose')
$more = $window.FindName('More')
$bellBadge = $window.FindName('BellBadge')
$bellCount = $window.FindName('BellCount')
$reminderBell = $window.FindName('ReminderBell')
$reminderChevron = $window.FindName('ReminderChevron')
$reminderPopup = $window.FindName('ReminderPopup')
$reminderRoot = $window.FindName('ReminderRoot')
$reminderPopup.CustomPopupPlacementCallback = [Windows.Controls.Primitives.CustomPopupPlacementCallback]{
    param($popupSize, $targetSize, $offset)
    @(Get-PetPopupPlacement $popupSize $targetSize)
}
$reminderSelector = $window.FindName('ReminderSelector')
$reminderSelectorScale = $window.FindName('ReminderSelectorScale')
$stackView = $window.FindName('StackView')
$stackFront = $window.FindName('StackFront')
$stackTop = $window.FindName('StackTop')
$stackStop = $window.FindName('StackStop')
$stackClose = $window.FindName('StackClose')
$stackComposerHost = $window.FindName('StackComposerHost')
$stackFollow = $window.FindName('StackFollow')
$stackRearOne = $window.FindName('StackRearOne')
$stackRearOneScale = $window.FindName('StackRearOneScale')
$stackRearTwo = $window.FindName('StackRearTwo')
$stackRearTwoScale = $window.FindName('StackRearTwoScale')
$reminderList = $window.FindName('ReminderList')
$reminderListView = $window.FindName('ReminderListView')
$composer = $window.FindName('Composer')
$dockComposerHost = $window.FindName('DockComposerHost')
$followComposerHost = $window.FindName('FollowComposerHost')
$draft = $window.FindName('Draft')
$draftHint = $window.FindName('DraftHint')
$sendDraft = $window.FindName('SendDraft')
$pet = $window.FindName('Pet')
$sprite = $window.FindName('Sprite')
$petScale = $window.FindName('PetScale')
$dockIcons = $window.FindName('DockIcons')
$panel = $window.FindName('Panel')
$panelPlacement = $window.FindName('PanelPlacement')
$panelFrame = $window.FindName('PanelFrame')
$panelSheen = $window.FindName('PanelSheen')
$panelScale = $window.FindName('PanelScale')
$panelContent = $window.FindName('PanelContent')
$emptyNotice = $window.FindName('EmptyNotice')
$view = @{ current = $null; rows = @(); dismissed = @{}; sessions = @{}; launchError = $null; pruneAt = 0; mode = ''; dockShape = 'idle'; dockUntil = [DateTime]::MinValue; dragOrigin = $null }
$view.jobs = [Collections.Generic.List[hashtable]]::new()
$view.dragging = $false
$view.sending = $false
$view.threadTitles = @{}
$view.read = @{}
$view.followDrafts = @{}
$view.lastWave = @{}
$view.verticalTargets = @{}
$view.stackCount = -1
$quota = @{}
$readPath = Join-Path $stateDirectory 'read-reminders.json'
$savedRead = Read-PetState $readPath
foreach ($entry in $savedRead.entries.PSObject.Properties) { $view.read[$entry.Name] = $entry.Value }
$grabCursor = [Windows.Input.Cursor]::new((Join-Path $PSScriptRoot 'assets/grab.cur'))
$projectName = Split-Path -Leaf $PSScriptRoot
$codexHome = Get-PetCodexHome
$titleIndex = Join-Path $codexHome 'session_index.jsonl'
$sessionDirectory = Join-Path $codexHome 'sessions'
$atlasPath = Join-Path $codexHome 'pets/xiaolemi/spritesheet.webp'
$animations = Read-PetAnimations $atlasPath
if ($animations.Count) {
    $window.FindName('Fallback').Visibility = 'Collapsed'
    $sprite.Visibility = 'Visible'
}

$area = [Windows.SystemParameters]::WorkArea
$window.Left = $area.Right - $window.Width / 2 - 82
$window.Top = $area.Bottom - 290
$window.Add_Loaded({ Update-PetEdgeLayout })
$dock.Add_SizeChanged({ Update-PetEdgeLayout })
$panel.Add_SizeChanged({
    param($sender, $event)
    if ($event.HeightChanged) { Update-PetEdgeLayout -ResizingNotice }
})

$notice.Add_Click({ Open-PetThread $view.current })
$closeNotice.Add_Click({
    $state = $view.current
    if ($state -and $state.status -in 'completed', 'stopped', 'failed') {
        $view.dismissed[$state.threadId] = $state.updatedAt
        Set-PetReminderRead $state
    }
    Set-PetPanel ''
})
$compose.Add_Click({
    if ($view.sending -or $view.followJob.control) { return }
    if ($view.mode -eq 'draft') { Set-PetPanel ''; return }
    Hide-PetReminderPopup
    Set-PetPanel 'draft'
})
$sendDraft.Add_Click({ Open-PetDraft })
$followTurn.Add_Click({
    Open-PetFollow $view.current
})
$stopTurn.Add_Click({ Send-PetControl (Get-PetActiveJob $view.current) 'stop' $null })
$draft.Add_TextChanged({
    $draftHint.Visibility = if ($draft.Text.Length -gt 0) { 'Hidden' } else { 'Visible' }
    $sendDraft.IsEnabled = !$view.sending -and !$view.followJob.control -and ![string]::IsNullOrWhiteSpace($draft.Text)
})
$draft.Add_KeyDown({
    param($sender, $event)
    if ($event.Key -eq [Windows.Input.Key]::Return) {
        $event.Handled = $true
        Open-PetDraft
    }
})
$window.Add_PreviewKeyDown({
    param($sender, $event)
    if ($event.Key -eq 'Escape' -and $reminderPopup.IsOpen) {
        $event.Handled = $true
        Hide-PetReminderPopup
    } elseif ($event.Key -eq 'Escape' -and $view.mode -and !$view.sending -and !$view.followJob.control) {
        $event.Handled = $true
        if ($view.followState) { Set-PetFollow $null } else { Set-PetPanel '' }
    }
})
$window.Add_Deactivated({
    if (!$reminderPopup.IsOpen -and !$view.pinnedThread) { Set-PetPanel '' }
})
$pet.Add_MouseEnter({
    if (!$view.dragOrigin) { Set-PetScale 1.055 155 }
    Update-PetDock
})
$pet.Add_MouseLeave({
    if (!$view.dragOrigin) { Set-PetScale 1 145 }
    $view.dockUntil = [DateTime]::UtcNow.AddMilliseconds(430)
})
$dock.Add_MouseLeave({ $view.dockUntil = [DateTime]::UtcNow.AddMilliseconds(430) })
$pet.Add_MouseLeftButtonDown({
    $geometry = Get-PetGeometry
    if (!$geometry) { return }
    $view.dragOrigin = [PetScreen]::Cursor()
    $view.dragLastX = $view.dragOrigin.X
    $view.dragOffset = [Windows.Point]::new(
        ($view.dragOrigin.X - $geometry.X) / $geometry.ScaleX,
        ($view.dragOrigin.Y - $geometry.Y) / $geometry.ScaleY)
    $pet.Cursor = $grabCursor
    [void]$pet.CaptureMouse()
    Set-PetScale .98 80
})
$pet.Add_MouseMove({
    param($sender, $event)
    if (!$view.dragOrigin -or $event.LeftButton -ne 'Pressed') { return }
    $geometry = Get-PetGeometry
    if (!$geometry) { return }
    $position = [PetScreen]::Cursor()
    if (!$view.dragging -and [Math]::Abs($position.X - $view.dragOrigin.X) / $geometry.ScaleX -lt [Windows.SystemParameters]::MinimumHorizontalDragDistance -and
        [Math]::Abs($position.Y - $view.dragOrigin.Y) / $geometry.ScaleY -lt [Windows.SystemParameters]::MinimumVerticalDragDistance) { return }
    $view.dragging = $true
    $horizontal = $position.X - $view.dragLastX
    if ([Math]::Abs($horizontal) -gt 1) {
        Set-PetAnimation $(if ($horizontal -lt 0) { 'left' } else { 'right' })
        $view.dragLastX = $position.X
    }
    $area = [PetScreen]::WorkArea($position.X, $position.Y)
    Move-PetAnchor $geometry ($position.X - $view.dragOffset.X * $geometry.ScaleX) ($position.Y - $view.dragOffset.Y * $geometry.ScaleY) $area
})
$pet.Add_MouseLeftButtonUp({
    $clicked = $null -ne $view.dragOrigin -and !$view.dragging
    $pet.ReleaseMouseCapture()
    if ($clicked) { Invoke-PetWave 'click' 2500; Open-PetDesktop }
})
$pet.Add_LostMouseCapture({
    $view.dragOrigin = $null
    $view.dragging = $false
    $pet.Cursor = [Windows.Input.Cursors]::Arrow
    Set-PetScale $(if ($pet.IsMouseOver) { 1.055 } else { 1 }) 140
    Update-PetWindow
})
$menu = [Windows.Controls.ContextMenu]::new()
$menu.Style = $window.FindResource('PetMenu')
$menuRowStyle = $window.FindResource('PetMenuRow')
$pet.ContextMenu = $menu
function Update-PetMenu {
    Update-PetWindow
    $menu.Items.Clear()
    foreach ($row in $view.rows) {
        $entry = [Windows.Controls.MenuItem]::new()
        $entry.Style = $menuRowStyle
        $time = [DateTimeOffset]::FromUnixTimeMilliseconds($row.updatedAt).ToLocalTime().ToString('HH:mm:ss')
        $entry.Header = "$(Get-PetThreadTitle $row)  ·  $($titles[$row.status])  $time"
        $entry.Tag = $row
        $entry.Add_Click({ param($sender, $event) Open-PetThread $sender.Tag })
        [void]$menu.Items.Add($entry)
    }
    if (!$view.rows.Count) {
        $empty = [Windows.Controls.MenuItem]::new()
        $empty.Style = $menuRowStyle
        $empty.Header = '暂无任务提醒'
        $empty.IsEnabled = $false
        [void]$menu.Items.Add($empty)
    }
    [void]$menu.Items.Add([Windows.Controls.Separator]::new())
    $quotaItem = [Windows.Controls.MenuItem]::new()
    $quotaItem.Style = $menuRowStyle
    $quotaItem.Header = '查看 Codex 额度'
    $quotaItem.Add_Click({ Show-PetQuota })
    [void]$menu.Items.Add($quotaItem)
    $hideItem = [Windows.Controls.MenuItem]::new()
    $hideItem.Style = $menuRowStyle
    $hideItem.Header = '隐藏到托盘'
    $hideItem.Add_Click({ Set-PetManuallyHidden $true })
    [void]$menu.Items.Add($hideItem)
    $close = [Windows.Controls.MenuItem]::new()
    $close.Style = $menuRowStyle
    $close.Header = '关闭桌宠'
    $close.Add_Click({ $window.Close() })
    [void]$menu.Items.Add($close)
}
$pet.Add_ContextMenuOpening({
    Update-PetMenu
    $menu.PlacementTarget = $pet
    $menu.Placement = 'MousePoint'
})
$more.Add_Click({
    if ($reminderPopup.IsOpen) { Hide-PetReminderPopup } else { Show-PetReminderPopup 'stack' }
})
$stackTop.Add_Click({
    if ($view.followInPopup) {
        if ($view.sending -or $view.followJob.control) { return }
        Open-PetThread $stackTop.Content.State
        if (!$view.launchError -and !$view.busyThread) { Hide-PetReminderPopup }
    } else { Show-PetReminderPopup 'list' }
})
$stackFollow.Add_Click({ Open-PetFollow $stackTop.Content.State -InPopup })
$stackStop.Add_Click({ Send-PetControl (Get-PetActiveJob $stackTop.Content.State) 'stop' $null })
$stackClose.Add_Click({
    if ($view.sending -or $view.followJob.control) { return }
    Set-PetFollow $null
    Update-PetReminderList
})
$reminderRoot.Add_PreviewKeyDown({
    param($sender, $event)
    if ($event.Key -ne 'Escape' -or $view.sending -or $view.followJob.control) { return }
    $event.Handled = $true
    if ($view.followInPopup) { Set-PetFollow $null; Update-PetReminderList }
    else { Hide-PetReminderPopup }
})
$reminderPopup.Add_Closed({
    if ($view.followInPopup -and !$view.sending -and !$view.followJob.control) { Set-PetFollow $null }
    $view.reminderMode = ''
    Update-PetReminderToggle $view.reminders.Count
    $view.dockUntil = [DateTime]::UtcNow.AddMilliseconds(250)
    Update-PetDock
})
$popupCloseTimer = [Windows.Threading.DispatcherTimer]::new()
$popupCloseTimer.Interval = [TimeSpan]::FromMilliseconds(190)
$popupCloseTimer.Add_Tick({ $popupCloseTimer.Stop(); $reminderPopup.IsOpen = $false })
$reminderSelectTimer = [Windows.Threading.DispatcherTimer]::new()
$reminderSelectTimer.Interval = [TimeSpan]::FromMilliseconds(165)
$reminderSelectTimer.Add_Tick({
    $reminderSelectTimer.Stop()
    $selection = $view.reminderOpening
    $view.reminderOpening = $null
    if (![PetScreen]::IsFullscreenActive($PID)) { Open-PetThread $selection.state }
    if (Test-PetReminderVisible $selection.state) {
        $selection.card.IsEnabled = $true
        Invoke-PetTween $selection.card ([Windows.UIElement]::OpacityProperty) 1 155
        Invoke-PetTween $selection.card.RenderTransform ([Windows.Media.ScaleTransform]::ScaleXProperty) 1 165
        Invoke-PetTween $selection.card.RenderTransform ([Windows.Media.ScaleTransform]::ScaleYProperty) 1 165
    }
})
$reminderList.AddHandler([Windows.Controls.Primitives.ButtonBase]::ClickEvent, [Windows.RoutedEventHandler]{
    param($sender, $event)
    $button = $event.OriginalSource
    if ($view.reminderOpening) { return }
    if ($button.Tag -eq 'FollowReminder') {
        $event.Handled = $true
        Open-PetFollow $button.DataContext.State -InPopup
        return
    }
    if (!$button.Content.State) { return }
    $event.Handled = $true
    $card = $button.Parent
    $view.reminderOpening = @{ state = $button.Content.State; card = $card }
    $card.IsEnabled = $false
    $card.RenderTransform = [Windows.Media.ScaleTransform]::new(1, 1)
    Invoke-PetTween $card ([Windows.UIElement]::OpacityProperty) 0 145
    Invoke-PetTween $card.RenderTransform ([Windows.Media.ScaleTransform]::ScaleXProperty) .83 165
    Invoke-PetTween $card.RenderTransform ([Windows.Media.ScaleTransform]::ScaleYProperty) .77 165
    $reminderSelectTimer.Start()
})

function Update-PetFullscreen {
    $view.fullscreen = [PetScreen]::IsFullscreenActive($PID)
    if ($view.fullscreen -and $quota.window -and $quota.window.IsVisible) { $quota.window.Hide() }
    if (!$view.fullscreen -and !$view.manuallyHidden) {
        if (!$window.IsVisible) { $window.Show() }
        return
    }
    if (!$window.IsVisible) { return }

    $popupCloseTimer.Stop()
    $reminderSelectTimer.Stop()
    $view.reminderOpening = $null
    $view.listSignature = $null
    $reminderPopup.IsOpen = $false
    $menu.IsOpen = $false
    if ($pet.IsMouseCaptured) { $pet.ReleaseMouseCapture() }
    $window.Hide()
}

$application = [Windows.Application]::new()
$application.ShutdownMode = 'OnMainWindowClose'
$application.MainWindow = $window
$window.Add_Closing({ $view.closing = $true })
$application.Add_Startup({ Initialize-PetTray; Update-PetFullscreen })

$timer = [Windows.Threading.DispatcherTimer]::new()
$timer.Interval = [TimeSpan]::FromMilliseconds(500)
$timer.Add_Tick({
    Update-PetFullscreen
    if (!$view.dragging) {
        $geometry = Get-PetGeometry
        if ($geometry) { Move-PetAnchor $geometry $geometry.X $geometry.Y $geometry.Work }
    }
    Update-PetWindow
    Update-PetSubmissions
    Update-PetQuota
})
$dockTimer = [Windows.Threading.DispatcherTimer]::new()
$dockTimer.Interval = [TimeSpan]::FromMilliseconds(50)
$dockTimer.Add_Tick({
    if ($window.IsVisible) {
        Update-PetDock
        Update-PetHover
    }
})
$animationTimer = [Windows.Threading.DispatcherTimer]::new()
$animationTimer.Interval = [TimeSpan]::FromMilliseconds(125)
$animationTimer.Add_Tick({
    if (!$window.IsVisible -or $view.looking) { return }
    if ($view.animation -eq 'idle' -and $view.frame -eq 0 -and [DateTime]::UtcNow -lt $view.blinkAt) { return }
    $interval = switch ($view.animation) { 'wave' { 175 }; 'completed' { 168 }; 'hover' { $hoverFrameMs }; default { 125 } }
    if ($animationTimer.Interval.TotalMilliseconds -ne $interval) { $animationTimer.Interval = [TimeSpan]::FromMilliseconds($interval) }
    $frames = $animations[$view.animation]
    if ($view.animation -in 'wave','completed','hover' -and $view.frame -eq $frames.Count - 1) {
        Set-PetAnimation $view.restAnimation
        return
    }
    $view.frame = ($view.frame + 1) % $frames.Count
    $sprite.Source = $frames[$view.frame]
    if ($view.animation -eq 'idle' -and $view.frame -eq 0) { $view.blinkAt = [DateTime]::UtcNow.AddSeconds(14) }
})
try {
    if ($VerifyController) {
        if (!$animations.Count -or !$notice -or !$draft -or !$reminderPopup -or !$dock) {
            throw 'Desktop pet controls or animation frames did not initialize.'
        }
        if ($PointerDirection -and $PointerDirection.Invoke(100.0, 0.0) -ne 4) {
            throw 'Python direction callback returned an incorrect frame.'
        }
        $window.Close()
        return
    }
    Update-PetWindow
    $timer.Start()
    $dockTimer.Start()
    if ($animations.Count) { $animationTimer.Start() }
    [void]$application.Run()
} finally {
    $timer.Stop()
    $dockTimer.Stop()
    $animationTimer.Stop()
    $popupCloseTimer.Stop()
    $reminderSelectTimer.Stop()
    if ($view.desktopActivity) { $view.desktopActivity.Dispose() }
    try { Close-PetUtilities }
    finally {
        if ($instance) {
            $instance.ReleaseMutex()
            $instance.Dispose()
        }
    }
}
