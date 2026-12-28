param([Parameter(Mandatory)][string]$RequestPath)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '.codex/hooks/PetState.ps1')
. (Join-Path $PSScriptRoot 'PetAppServer.ps1')

$jobDirectory = Split-Path -Parent $RequestPath
$receipt = Join-Path $jobDirectory 'receipt.json'
$controlPath = Join-Path $jobDirectory 'control.json'
$controlResult = Join-Path $jobDirectory 'control-result.json'
$targetPath = Join-Path $jobDirectory 'target.json'

$stateDirectory = Get-PetStateDirectory $PSScriptRoot
$sessionDirectory = Join-Path (Get-PetCodexHome) 'sessions'

function Get-PetItemActivity($Item) {
    switch ($Item.type) {
        'reasoning' { 'thinking' }
        'agentMessage' { 'replying' }
        'webSearch' { 'searching' }
        'fileChange' { 'editing' }
        'commandExecution' {
            $actions = @($Item.commandActions.type | Select-Object -Unique)
            if ($actions.Count -eq 1 -and $actions[0] -eq 'search') { 'searching' }
            elseif ($actions.Count -eq 1 -and $actions[0] -in 'read', 'listFiles') { 'reading' }
            else { Get-PetToolActivity 'Bash' $Item.command }
        }
        'mcpToolCall' { Get-PetToolActivity "mcp__$($Item.server)__$($Item.tool)" }
        'dynamicToolCall' { Get-PetToolActivity $Item.tool $Item.arguments.command }
        'imageView' { 'reading' }
    }
}

function Publish-PetTurn($Status) {
    $mutex = [Threading.Mutex]::new($false, "Local\CodexDesktopPet-$threadId")
    $locked = $false
    try {
        try { $locked = $mutex.WaitOne(650) }
        catch [Threading.AbandonedMutexException] { $locked = $true }
        if (!$locked) { return }
        $previous = Read-PetState $statePath
        if ($previous.turnId -and $previous.turnId -ne $turnId -and $previous.updatedAt -gt $acceptedAt) { return }
        $path = if ($transcriptPath) { $transcriptPath } else { $previous.transcriptPath }
        $publishedActivity = $null
        if ($Status -eq 'working') { $publishedActivity = $activity }
        $publishedDetail = $null
        if ($publishedActivity -eq 'thinking' -and $reasoningSummary) { $publishedDetail = Format-PetLine $reasoningSummary 120 }
        Write-PetJson $statePath @{
            threadId = $threadId
            turnId = $turnId
            status = $Status
            activity = $publishedActivity
            activityDetail = $publishedDetail
            updatedAt = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
            transcriptPath = $path
            title = $title
            summary = Format-PetLine $reply 160
            worker = $true
        }
    } finally {
        if ($locked) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

function Test-PetResumeAvailable($Target, $StatePath) {
    $record = Read-PetState $StatePath
    if ($record -and ($record.turnId -ne $Target.turnId -or $record.status -in 'working', 'approval')) {
        return $false
    }
    $true
}

$process = $null
$threadId = $null
$turnId = $null
$transcriptPath = $null
$started = $false
$forked = $false
$pendingControl = $null
$events = [Collections.Generic.Queue[object]]::new()
try {
    $prompt = [IO.File]::ReadAllText($RequestPath)
    [IO.File]::Delete($RequestPath)
    $target = $null
    if ([IO.File]::Exists($targetPath)) {
        $target = Read-PetState $targetPath
        $threadId = Get-PetThreadId $target.threadId
        if (!$threadId -or !$target.turnId) { throw 'Invalid conversation selection.' }
        $statePath = Join-Path $stateDirectory "$threadId.json"
        $transcriptPath = Get-PetLocalTranscript $sessionDirectory $threadId $target.transcriptPath
        if (!$transcriptPath -or ![IO.File]::Exists($transcriptPath)) { throw 'The conversation is not saved locally.' }
    }
    $verifiedTranscript = $transcriptPath
    $title = Format-PetLine $prompt 48
    if (!$title) { $title = '新会话' }
    $reply = ''
    $itemId = $null
    $activity = 'thinking'
    $reasoningSummary = ''
    $activeItems = [Collections.Specialized.OrderedDictionary]::new()
    $process = Start-PetAppServer $PSScriptRoot

    [void](Invoke-CodexRequest 1 'initialize' @{ clientInfo = @{ name = 'windows_desktop_pet'; title = 'Windows desktop pet'; version = '0.1.0' } })
    Send-Codex @{ method = 'initialized' }
    if ($target) {
        $forked = !(Test-PetResumeAvailable $target $statePath)
        if (!$forked) {
            try {
                $thread = (Invoke-CodexRequest 2 'thread/resume' @{ threadId = $threadId; excludeTurns = $true; approvalPolicy = 'never' }).thread
                if ((Get-PetThreadId $thread.id) -ne $threadId -or $thread.ephemeral) { throw 'Invalid resumed conversation.' }
                $forked = $thread.status.type -eq 'active' -or !(Test-PetResumeAvailable $target $statePath)
            } catch {
                if ($_.Exception.Message -notmatch 'active writer') { throw }
                $forked = $true
            }
        }
        if ($forked) {
            $thread = (Invoke-CodexRequest 6 'thread/fork' @{ threadId = $threadId; excludeTurns = $true; approvalPolicy = 'never' }).thread
            if (!(Get-PetThreadId $thread.id) -or $thread.id -eq $threadId -or $thread.ephemeral) { throw 'Invalid continuation branch.' }
            $verifiedTranscript = $null
        }
        $title = if ($thread.name) { Format-PetLine $thread.name 48 } else { Format-PetLine $target.title 48 }
    } else {
        $thread = (Invoke-CodexRequest 2 'thread/start' @{ cwd = $PSScriptRoot; ephemeral = $false; approvalPolicy = 'never' }).thread
    }
    $threadId = Get-PetThreadId $thread.id
    if (!$threadId) { throw 'Codex did not create a valid thread.' }
    $statePath = Join-Path $stateDirectory "$threadId.json"
    $transcriptPath = Get-PetLocalTranscript $sessionDirectory $threadId $thread.path
    if (!$transcriptPath) { $transcriptPath = $verifiedTranscript }
    $acceptedAt = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $turn = (Invoke-CodexRequest 4 'turn/start' @{ threadId = $threadId; input = @(@{ type = 'text'; text = $prompt }) } $events).turn
    $turnId = $turn.id
    if (!$turnId) { throw 'Codex did not start the new turn.' }

    $started = $true
    Write-PetJson $receipt @{ status = 'started'; threadId = $threadId; turnId = $turnId; forked = $forked }
    Publish-PetTurn 'working'
    if (!$target) { Send-Codex @{ id = 3; method = 'thread/name/set'; params = @{ threadId = $threadId; name = $title } } }
    Send-Codex @{ id = 5; method = 'thread/read'; params = @{ threadId = $threadId; includeTurns = $false } }

    $nextId = 10
    $lastPublish = [DateTime]::MinValue
    $dirty = $false
    $finished = $false
    while (!$finished) {
        if (!$pendingControl) {
            $request = Read-PetState $controlPath
            if ($request) {
                [IO.File]::Delete($controlPath)
                $nextId++
                $pendingControl = @{ id = $request.id; rpcId = $nextId; action = $request.action }
                if ($request.action -eq 'stop') {
                    Send-Codex @{ id = $nextId; method = 'turn/interrupt'; params = @{ threadId = $threadId; turnId = $turnId } }
                } elseif ($request.action -eq 'follow' -and $request.text) {
                    Send-Codex @{ id = $nextId; method = 'turn/steer'; params = @{ threadId = $threadId; expectedTurnId = $turnId; input = @(@{ type = 'text'; text = $request.text }) } }
                } else {
                    Write-PetJson $controlResult @{ id = $request.id; status = 'failed' }
                    $pendingControl = $null
                }
            }
        }
        $message = if ($events.Count) { $events.Dequeue() } else { Receive-Codex 80 }
        if ($pendingControl -and $message.id -eq $pendingControl.rpcId) {
            Write-PetJson $controlResult @{ id = $pendingControl.id; status = if ($message.error) { 'failed' } else { 'ok' } }
            $pendingControl = $null
        }
        if ($message.id -eq 5) {
            $transcriptPath = Get-PetLocalTranscript $sessionDirectory $threadId $message.result.thread.path
            $dirty = $true
        }
        $params = $message.params
        if ($params.threadId -eq $threadId) {
            switch ($message.method) {
                'thread/name/updated' {
                    if ($params.threadName) { $title = $params.threadName; $dirty = $true }
                }
                'item/started' {
                    if ($params.turnId -ne $turnId -or !$params.item.id) { break }
                    $startedActivity = Get-PetItemActivity $params.item
                    if (!$startedActivity) { break }
                    $activeItems[[string]$params.item.id] = $startedActivity
                    $activity = $startedActivity
                    $reasoningSummary = ''
                    if ($activity -eq 'replying' -and $itemId -ne $params.item.id) {
                        $itemId = $params.item.id
                        $reply = ''
                    }
                    $dirty = $true
                }
                'item/reasoning/summaryTextDelta' {
                    if ($params.turnId -ne $turnId -or !$params.itemId) { break }
                    $section = "$($params.itemId):$($params.summaryIndex)"
                    if ($reasoningSection -ne $section) { $reasoningSection = $section; $reasoningSummary = '' }
                    if ($reasoningSummary.Length -lt 360) { $reasoningSummary += [string]$params.delta; $dirty = $true }
                }
                'item/agentMessage/delta' {
                    if ($params.turnId -ne $turnId) { break }
                    if ($itemId -ne $params.itemId) { $itemId = $params.itemId; $reply = '' }
                    if ($activity -ne 'replying') { $activity = 'replying'; $dirty = $true }
                    if ($reply.Length -lt 700) { $reply += $params.delta; $dirty = $true }
                }
                'item/completed' {
                    if ($params.turnId -ne $turnId) { break }
                    $completedId = [string]$params.item.id
                    if ($completedId -and $activeItems.Contains($completedId)) {
                        $activeItems.Remove($completedId)
                        $activity = if ($activeItems.Count) { $activeItems[$activeItems.Count - 1] }
                            elseif ($params.item.type -eq 'agentMessage') { 'replying' }
                            else { 'thinking' }
                        $dirty = $true
                    }
                    if ($params.item.type -eq 'agentMessage') {
                        $itemId = $params.item.id
                        $reply = [string]$params.item.text
                        $dirty = $true
                    } elseif ($params.item.type -eq 'reasoning' -and $activity -eq 'thinking' -and $params.item.summary) {
                        $reasoningSummary = [string]($params.item.summary | Select-Object -Last 1)
                        $dirty = $true
                    }
                }
                'turn/completed' {
                    if ($params.turn.id -ne $turnId) { break }
                    $status = switch ($params.turn.status) {
                        'completed' { 'completed' }
                        'interrupted' { 'stopped' }
                        default { 'failed' }
                    }
                    Publish-PetTurn $status
                    if ($status -eq 'stopped' -and $pendingControl.action -eq 'stop') {
                        Write-PetJson $controlResult @{ id = $pendingControl.id; status = 'ok' }
                        $pendingControl = $null
                    }
                    $finished = $true
                }
            }
        }
        if (!$finished -and $dirty -and ([DateTime]::UtcNow - $lastPublish).TotalMilliseconds -ge 160) {
            Publish-PetTurn 'working'
            $lastPublish = [DateTime]::UtcNow
            $dirty = $false
        }
    }
} catch {
    if ($started) { Publish-PetTurn 'failed' }
    else {
        $reason = $null
        if ($target -and $_.Exception.Message -match 'active writer|selected conversation changed or is active|selected inactive local conversation') {
            $reason = 'desktopOwnsThread'
        }
        Write-PetJson $receipt @{ status = 'failed'; threadId = $threadId; reason = $reason; detail = Format-PetLine $_.Exception.Message 140 }
    }
} finally {
    [IO.File]::Delete($RequestPath)
    [IO.File]::Delete($targetPath)
    if ($pendingControl) { Write-PetJson $controlResult @{ id = $pendingControl.id; status = 'failed' } }
    Stop-PetAppServer $process
}
