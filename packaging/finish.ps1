Copy-Item "$PSScriptRoot/使用说明.txt" .build/app
$base=(Resolve-Path .build/app).Path
$manifest = @(Get-ChildItem $base -File -Recurse | Where-Object Extension -ne '.pyc' | ForEach-Object { 'Delete "$INSTDIR\'+$_.FullName.Substring($base.Length+1)+'"' })
$manifest += @(Get-ChildItem $base -Directory -Recurse | Sort-Object FullName -Descending | ForEach-Object { 'RMDir "$INSTDIR\'+$_.FullName.Substring($base.Length+1)+'"' })
$manifest | Set-Content .build/remove.nsh -Encoding utf8BOM
& .build/makensis.exe /V2 packaging\setup.nsi
if($LASTEXITCODE){throw 'Installer'}
& .pet-venv/Scripts/python.exe packaging/portable.py
if($LASTEXITCODE){throw 'ZIP'}
Get-FileHash release/XiaoLeimi-1.0.1-Setup.exe,release/XiaoLeimi-1.0.1-Portable.zip | ForEach-Object { $_.Hash+'  '+(Split-Path $_.Path -Leaf) } | Set-Content release/SHA256SUMS.txt -Encoding ascii
