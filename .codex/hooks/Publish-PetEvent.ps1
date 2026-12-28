# Preserve the project's existing Codex hook command. Python handles the event and state updates.
try {
    [Console]::InputEncoding = [Text.Encoding]::UTF8
    $OutputEncoding = [Text.UTF8Encoding]::new($false)
    $payload = [Console]::In.ReadToEnd()
    $project = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    $python = Join-Path $project '.pet-venv/Scripts/python.exe'
    if (!(Test-Path -LiteralPath $python -PathType Leaf)) { $python = 'python.exe' }
    Push-Location -LiteralPath $project
    try { $payload | & $python -m python_pet.worker hook $project 2>$null | Out-Null }
    finally { Pop-Location }
} catch {
    # An unavailable desktop pet never blocks a Codex turn or changes its approval decision.
}
