$ErrorActionPreference="Stop"
Set-Location (Split-Path $PSScriptRoot)
if(Test-Path .build/app){
 $stage=Get-Item -LiteralPath .build/app
 if($stage.LinkType -or $stage.Parent.FullName -ne (Resolve-Path .build).Path){throw 'Unexpected staging directory'}
 Rename-Item -LiteralPath $stage.FullName -NewName ("app-old-"+[guid]::NewGuid())
}
New-Item -ItemType Directory -Force .build/app/runtime,.build/app/python_pet,release | Out-Null
function Get-VerifiedTool($url,$file,$hash,$algorithm){
 if(!(Test-Path $file)){curl.exe -fLsS $url -o $file}
 if((Get-FileHash $file -Algorithm $algorithm).Hash -ne $hash){throw "Checksum failed: $file"}
}
Get-VerifiedTool 'https://www.python.org/ftp/python/3.13.5/python-3.13.5-embed-amd64.zip' .build/python.zip '7D2650FD9D1B9D002D4A315D5F354247FD6A44F30517C7EF577B08F57A0FB6D9' SHA256
Get-VerifiedTool 'https://npmmirror.com/mirrors/electron-builder-binaries/nsis-3.0.4.1/nsis-3.0.4.1.7z' .build/alt.7z '54A3228B361D98D749396A511B3E2DAE5E250FEF81BD83F68AB017A4C8A585E50FD2973DDE22A5580A0FF38DD596B6A3F181B5F42567D23F9D0A8FE1511CFDF9' SHA512
tar.exe -xf .build/alt.7z -C .build
if($LASTEXITCODE){throw 'NSIS'}
tar.exe -xf .build/python.zip -C .build/app/runtime
if($LASTEXITCODE){throw 'Python'}
"python313.zip`n.`n..`npackages`nimport site" | Set-Content .build/app/runtime/python313._pth -Encoding ascii
$packages='.build/app/runtime/packages'
New-Item -ItemType Directory -Force $packages|Out-Null
Get-ChildItem .pet-venv/Lib/site-packages | Where-Object Name -Match '^(cffi|_cffi_backend|clr_loader|clr\.py|comtypes|psutil|pycaw|pycparser|pythonnet)([.-]|$)' | ForEach-Object {
 Copy-Item -LiteralPath $_.FullName -Destination $packages -Recurse -Force -Exclude '__pycache__','*.pyc'
}
Copy-Item assets -Destination .build/app -Recurse -Force
Copy-Item packaging/remielle -Destination .build/app -Recurse -Force
Copy-Item ASSET-USAGE.md -Destination .build/app -Force
Copy-Item Pet*.xaml -Destination .build/app -Force
Copy-Item python_pet/*.py,python_pet/*.sql -Destination .build/app/python_pet -Exclude qt_prototype.py
& .pet-venv/Scripts/python.exe -m packaging.convert
if($LASTEXITCODE){throw 'Sprite conversion'}
& "$env:windir/Microsoft.NET/Framework64/v4.0.30319/csc.exe" /nologo /target:winexe /platform:x64 /codepage:65001 /win32icon:.build\app\assets\leimi.ico /out:.build\app\XiaoLeimi.exe packaging\Launcher.cs
if($LASTEXITCODE){throw 'Launcher'}

& "$PSScriptRoot/finish.ps1"
