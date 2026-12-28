function Start-PetAppServer($ProjectDirectory) {
    $codexPath = Get-Command codex.exe -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty Source
    if (!$codexPath) {
        $codexPath = Get-Process Codex -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty Path |
            Where-Object { $_ -like '*\OpenAI.Codex_*\app\resources\codex.exe' } |
            Select-Object -First 1
    }
    if (!$codexPath) {
        $package = Get-AppxPackage -Name OpenAI.Codex -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($package.InstallLocation) { $codexPath = Join-Path $package.InstallLocation 'app\resources\codex.exe' }
    }
    if (!$codexPath) { throw '找不到 Codex，请先打开 Codex 桌面应用。' }
    $info = [Diagnostics.ProcessStartInfo]::new($codexPath, 'app-server --listen stdio://')
    $info.WorkingDirectory = $ProjectDirectory
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardInput = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.StandardOutputEncoding = [Text.Encoding]::UTF8
    $server = [Diagnostics.Process]::Start($info)
    $server.BeginErrorReadLine()
    $server
}

function Stop-PetAppServer($Server) {
    if (!$Server) { return }
    try {
        $Server.StandardInput.Close()
        if (!$Server.WaitForExit(3000)) { $Server.Kill() }
    } finally { $Server.Dispose() }
}

function Send-Codex($Message) {
    $line = ($Message | ConvertTo-Json -Depth 12 -Compress) + [char]10
    $bytes = [Text.Encoding]::UTF8.GetBytes($line)
    $process.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
    $process.StandardInput.BaseStream.Flush()
}

function Receive-Codex($Timeout) {
    if (!$script:lineRead) { $script:lineRead = $process.StandardOutput.ReadLineAsync() }
    if (!$script:lineRead.Wait($Timeout)) { return }
    $line = $script:lineRead.GetAwaiter().GetResult()
    $script:lineRead = $null
    if ($null -eq $line) { throw 'Codex App Server closed its event stream.' }
    $line | ConvertFrom-Json
}

function Invoke-CodexRequest($Id, $Method, $Params, $PendingEvents, $TimeoutSeconds = 30) {
    Send-Codex @{ id = $Id; method = $Method; params = $Params }
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    do {
        $message = Receive-Codex 200
        if ($message.id -eq $Id) {
            if ($message.error) { throw $message.error.message }
            return $message.result
        }
        if ($null -ne $PendingEvents -and $message.method) { $PendingEvents.Enqueue($message) }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Codex did not answer $Method."
}
