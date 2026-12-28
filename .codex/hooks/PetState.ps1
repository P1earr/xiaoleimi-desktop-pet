function Get-PetStateDirectory($ProjectDirectory) {
    $project = [IO.Path]::GetFullPath($ProjectDirectory).TrimEnd('\').ToUpperInvariant()
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        $key = [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($project))).Replace('-', '')
    } finally {
        $hash.Dispose()
    }
    Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) "CodexDesktopPet\$key"
}

function Get-PetThreadId($Value) {
    $id = [Guid]::Empty
    if ([Guid]::TryParseExact([string]$Value, 'D', [ref]$id) -and $id -ne [Guid]::Empty) {
        $id.ToString('D')
    }
}

function Get-PetCodexHome {
    if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.codex' }
}

function Get-PetToolActivity($ToolName, $Command) {
    switch -Regex ([string]$ToolName) {
        '^(apply_patch|Edit|Write)$|__(write_file|edit_file)$' { return 'editing' }
        '^WebSearch$|^mcp__web__run$|__search.*$' { return 'searching' }
        '__(read|read_file|get_file)$' { return 'reading' }
        '(^|[._])(?:Bash|exec_command|exec|shell_command|shell)$' {
            $commandLine = ([string]$Command).Trim()
            if ($commandLine -match '[;&|<>\r\n]') { return 'command' }
            if ($commandLine -match '^(rg|grep|findstr|Select-String)(\.exe)?(\s|$)') { return 'searching' }
            if ($commandLine -match '^(Get-Content|Get-ChildItem|cat|head|tail|ls|type)(\.exe)?(\s|$)') { return 'reading' }
            return 'command'
        }
    }
    'tool'
}

function Get-PetLocalTranscript($Sessions, $ThreadId, $TranscriptPath) {
    if (!$TranscriptPath) { return }
    if ($TranscriptPath.StartsWith('\\?\')) { $TranscriptPath = $TranscriptPath.Substring(4) }
    try { $normalized = [IO.Path]::GetFullPath($TranscriptPath) }
    catch { return }

    $root = [IO.Path]::GetFullPath($Sessions).TrimEnd('\') + '\'
    $comparison = [StringComparison]::OrdinalIgnoreCase
    if ($normalized.StartsWith($root, $comparison) -and $normalized.EndsWith("-$ThreadId.jsonl", $comparison)) {
        $normalized
    }
}

function Read-PetState($Path) {
    # Allow the publisher to atomically replace the file while the window reads it.
    $sharing = [IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete
    try {
        $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, $sharing)
        try {
            $reader = New-Object IO.StreamReader($stream, [Text.Encoding]::UTF8)
            $reader.ReadToEnd() | ConvertFrom-Json -ErrorAction Stop
        } finally {
            $stream.Dispose()
        }
    } catch {
        # Missing or malformed state is recovered on the next hook event.
    }
}

function Write-PetJson($Path, $Value) {
    $directory = Split-Path -Parent $Path
    [void][IO.Directory]::CreateDirectory($directory)
    $temporary = Join-Path $directory ([Guid]::NewGuid().ToString('N') + '.tmp')
    try {
        $json = $Value | ConvertTo-Json -Compress -Depth 12
        [IO.File]::WriteAllText($temporary, $json, [Text.Encoding]::UTF8)
        if ([IO.File]::Exists($Path)) { [IO.File]::Replace($temporary, $Path, [NullString]::Value) }
        else { [IO.File]::Move($temporary, $Path) }
    } finally {
        [IO.File]::Delete($temporary)
    }
}

function Format-PetLine($Value, $Limit) {
    $line = ([string]$Value).Replace("`r`n", "`n")
    $line = $line -replace '(?m)^[ \t]*(?:\x60{3,}|~{3,})[^\n]*$', ''
    $line = $line -replace '(?m)^[ \t]*(?:[-*_][ \t]*){3,}$', ''
    $line = $line -replace '(?m)^[ \t]*\|?(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*:?-{3,}:?[ \t]*\|?[ \t]*$', ''
    $line = $line -replace '(?m)^\|([^\n]+)\|[ \t]*$', '$1' -replace '[ \t]+\|[ \t]+', ' '
    $line = $line -replace '(?m)^[ \t]*(?:>[ \t]*)*(?:#{1,6}[ \t]+|(?:[-+*]|\d+[.)])[ \t]+)?(?:\[[ xX]\][ \t]+)?', ''
    $line = $line -replace '(?m)^[ \t]*\[[^\]\n]+\]:[^\n]*$', ''
    $line = $line -replace '!?\[([^\]\n]*)\]\((?:[^()\n]|\([^()\n]*\))*\)', '$1'
    $line = $line -replace '!?\[([^\]\n]+)\]\[[^\]\n]*\]', '$1'
    $line = $line -replace '(?<=\s)[-+*]\s+(?=(?:\*{1,3}|_{1,3}|~~)\S)', ''
    $line = $line -replace '([\u3002\uFF01\uFF1F.!?])\s+(?:[-+*]|\d+[.)])\s+', '$1 '
    $line = $line -replace '(?<!\\)(?:\*{2,}|~{2,}|\x60+)', ''
    $line = $line -replace '(?<![\\\p{L}\p{N}])_{2,}|_{2,}(?![\p{L}\p{N}])', ''
    $line = $line -replace '(?<![\\\p{L}\p{N}])([*_])(?=\S)(.+?)(?<=\S)\1(?![\p{L}\p{N}])', '$2'
    $line = $line -replace '(?i)</?(?:strong|b|em|i|s|del|code|mark)\s*>', '' -replace '(?i)<br\s*/?>', ' '
    $line = ([Net.WebUtility]::HtmlDecode($line) -replace '\\([*_~#\x60\[\]])', '$1' -replace '\s+', ' ').Trim()
    $text = [Globalization.StringInfo]::new($line)
    if ($text.LengthInTextElements -gt $Limit) { return $text.SubstringByTextElements(0, $Limit - 1) + [char]0x2026 }
    $line
}
