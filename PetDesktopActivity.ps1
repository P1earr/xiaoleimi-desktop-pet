function Get-PetDesktopActivity($Now) {
    if ($Now -lt $view.nextDesktopRead) { return $view.desktopSnapshots }
    $view.nextDesktopRead = $Now + 500
    $history = Join-Path $codexHome 'thread_history_1.sqlite'
    $index = Join-Path $codexHome 'state_5.sqlite'
    if (![IO.File]::Exists($history) -or ![IO.File]::Exists($index)) {
        $view.nextDesktopRead = $Now + 5000
        return @{}
    }
    try {
        if (!$view.desktopActivity) {
            if (!('PetDesktopActivity' -as [type])) { Add-Type -Path (Join-Path $PSScriptRoot 'PetDesktopActivity.cs') }
            $view.desktopActivity = [PetDesktopActivity]::new($history, $index)
        }
        $snapshots = @{}
        foreach ($entry in $view.desktopActivity.Read()) { $snapshots[$entry.ThreadId] = $entry }
        $view.desktopSnapshots = $snapshots
    } catch {
        if ($view.desktopActivity) { $view.desktopActivity.Dispose(); $view.desktopActivity = $null }
        $view.desktopSnapshots = @{}
        $view.nextDesktopRead = $Now + 5000
    }
    $view.desktopSnapshots
}

function Get-PetDesktopDetail($Entry) {
    switch ($Entry.ItemType) {
        'reasoning' { Format-PetLine $Entry.PublicSummary 120 }
        'commandExecution' {
            if ($Entry.CommandAction -eq 'search') { '正在搜索文件…' }
            elseif ($Entry.CommandAction -in 'read', 'listFiles') { '正在查看文件…' }
            elseif ($Entry.ItemCompleted) { '已运行命令' }
            else { '正在运行命令…' }
        }
        'fileChange' { if ($Entry.ItemCompleted) { '已修改文件' } else { '正在修改文件…' } }
        'webSearch' { if ($Entry.ItemCompleted) { '已搜索网页' } else { '正在搜索网页…' } }
        'agentMessage' { '正在撰写回复…' }
        'plan' { '正在更新计划…' }
        'imageView' { '正在查看图片…' }
        'imageGeneration' { '正在生成图片…' }
        'collabToolCall' { '正在协同处理任务…' }
        'contextCompaction' { '正在整理上下文…' }
        { $_ -in 'mcpToolCall', 'dynamicToolCall' } {
            $activities[(Get-PetToolActivity $Entry.ToolName)]
        }
    }
}

function Merge-PetDesktopActivity($Rows, $Now) {
    $desktop = Get-PetDesktopActivity $Now
    if (!$desktop -or !$desktop.Count) { return $Rows }
    $known = @{}
    foreach ($row in $Rows) {
        $entry = $desktop[$row.threadId]
        $sameTurn = $entry -and ($row.turnId -eq $entry.TurnId -or $row.turnId -eq $entry.ClientTurnId)
        if ($sameTurn -and $row.status -eq 'completed' -and $entry.FinalReply) {
            $row | Add-Member -NotePropertyName summary -NotePropertyValue $entry.FinalReply -Force
        }
        if (($row.worker -and $sameTurn) -or ($row.status -eq 'approval' -and (!$entry -or $sameTurn)) -or ($sameTurn -and $row.status -ne 'working') -or
            ($entry -and !$sameTurn -and $row.updatedAt -ge $entry.ActivityAt)) {
            $known[$row.threadId] = $true
        } elseif ($row.status -eq 'working' -and $sameTurn) {
            if ($entry.Status -ne 'inProgress') { continue }
            $known[$row.threadId] = $true
            $detail = Get-PetDesktopDetail $entry
            if ($detail -and ($entry.ActivityAt -ge $row.updatedAt -or $row.activity -eq 'thinking')) {
                $row | Add-Member -NotePropertyName activityDetail -NotePropertyValue $detail -Force
            }
        } elseif (!$entry -or $entry.Status -ne 'inProgress') {
            $known[$row.threadId] = $true
        } else { continue }
        $row
    }
    foreach ($entry in $desktop.Values) {
        if ($known[$entry.ThreadId]) { continue }
        $status = $null
        $updatedAt = $entry.ActivityAt
        if ($entry.Status -eq 'inProgress' -and $Now - $entry.ActivityAt -le 900000) {
            $status = 'working'
        } elseif ($entry.Status -eq 'completed' -and $entry.CompletedAt -gt 0 -and
                  $Now - $entry.CompletedAt -le $lifetime.completed.TotalMilliseconds) {
            $status = 'completed'
            $updatedAt = $entry.CompletedAt
        }
        if (!$status) { continue }
        $threadId = Get-PetThreadId $entry.ThreadId
        if (!$threadId) { continue }
        $path = Get-PetLocalTranscript $sessionDirectory $threadId $entry.TranscriptPath
        if (!$path -or ![IO.File]::Exists($path)) { continue }
        [pscustomobject]@{
            threadId = $threadId; turnId = $entry.TurnId; status = $status
            transcriptPath = $path; title = $entry.Title; updatedAt = $updatedAt
            summary = $entry.FinalReply
            activityDetail = Get-PetDesktopDetail $entry
        }
    }
}
