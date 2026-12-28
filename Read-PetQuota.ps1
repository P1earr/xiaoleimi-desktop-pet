param(
    [Parameter(Mandatory)][string]$CachePath,
    [Parameter(Mandatory)][string]$ResultPath
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '.codex/hooks/PetState.ps1')
. (Join-Path $PSScriptRoot 'PetAppServer.ps1')

function Get-PetQuotaAccountKey($Account) {
    if ($Account.type -ne 'chatgpt' -or [string]::IsNullOrWhiteSpace($Account.email)) { return }
    $identity = @($Account.email.Trim().ToLowerInvariant(), $Account.planType, $Account.accountId) -join '|'
    $hash = [Security.Cryptography.SHA256]::Create()
    try { [Convert]::ToBase64String($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($identity))) }
    finally { $hash.Dispose() }
}

function Convert-PetQuotaWindows($Response) {
    $buckets = @($Response.rateLimitsByLimitId.PSObject.Properties |
        Sort-Object @{ Expression = { $_.Name -ne 'codex' } }, Name |
        ForEach-Object { $_.Value })
    if (!$buckets.Count -and $Response.rateLimits) { $buckets = @($Response.rateLimits) }
    foreach ($bucket in $buckets) {
        $label = $null
        if ($buckets.Count -gt 1) {
            $label = if ($bucket.limitName) { $bucket.limitName } else { $bucket.limitId }
        }
        foreach ($period in 'primary', 'secondary') {
            $entry = $bucket.$period
            $used = 0.0
            if ($null -eq $entry.usedPercent -or ![double]::TryParse([string]$entry.usedPercent,
                [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$used) -or
                [double]::IsNaN($used) -or [double]::IsInfinity($used)) { continue }
            @{
                bucket = $label
                period = $period
                remaining = [Math]::Round([Math]::Max(0.0, [Math]::Min(100.0, 100.0 - $used)), 1)
                minutes = $entry.windowDurationMins
                resetAt = $entry.resetsAt
            }
        }
    }
}

$process = $null
$key = $null
$result = @{ status = 'unavailable' }
try {
    $process = Start-PetAppServer $PSScriptRoot
    [void](Invoke-CodexRequest 1 'initialize' @{ clientInfo = @{ name = 'windows_desktop_pet_quota'; version = '0.1.0' } } -TimeoutSeconds 8)
    Send-Codex @{ method = 'initialized' }
    $account = (Invoke-CodexRequest 2 'account/read' @{ refreshToken = $false } -TimeoutSeconds 8).account
    $key = Get-PetQuotaAccountKey $account
    $saved = Read-PetState $CachePath
    if ($saved -and (!$key -or $saved.key -cne $key)) { [IO.File]::Delete($CachePath) }
    if ($account.type -ne 'chatgpt') {
        $result = @{ status = 'login' }
    } else {
        $limits = Invoke-CodexRequest 3 'account/rateLimits/read' @{} -TimeoutSeconds 12
        $windows = @(Convert-PetQuotaWindows $limits)
        if ($windows.Count) {
            $result = @{ status = 'live'; windows = $windows; updatedAt = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
            if ($key) {
                try { Write-PetJson $CachePath ($result + @{ key = $key }) }
                catch [IO.IOException] { }
            }
        } else {
            [IO.File]::Delete($CachePath)
            $result = @{ status = 'empty' }
        }
    }
} catch {
    $saved = if ($key) { Read-PetState $CachePath }
    if ($saved.key -ceq $key -and $saved.windows -and $saved.updatedAt) {
        $result = @{ status = 'stale'; windows = $saved.windows; updatedAt = $saved.updatedAt }
    }
} finally {
    try { Write-PetJson $ResultPath $result }
    finally { Stop-PetAppServer $process }
}
