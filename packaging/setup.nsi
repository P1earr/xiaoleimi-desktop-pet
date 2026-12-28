Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!define ROOT "Software\Microsoft\Windows\CurrentVersion\Uninstall\XiaoLeimi"
!define RUN "Software\Microsoft\Windows\CurrentVersion\Run"
!define MUI_ICON "..\.build\app\assets\leimi.ico"
!define MUI_UNICON "..\.build\app\assets\leimi.ico"
Name "小蕾米"
OutFile "..\release\XiaoLeimi-1.0.1-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\XiaoLeimi"
RequestExecutionLevel user
SetCompressor /SOLID lzma
VIProductVersion "1.0.1.0"
VIAddVersionKey "ProductName" "小蕾米"
VIAddVersionKey "FileDescription" "小蕾米桌宠安装程序"
VIAddVersionKey "FileVersion" "1.0.1"
VIAddVersionKey "LegalCopyright" "Personal edition"
!define MUI_WELCOMEPAGE_TITLE "安装小蕾米桌宠"
!define MUI_WELCOMEPAGE_TEXT "将为当前 Windows 用户安装小蕾米和内置运行环境。$\r$\n$\r$\n请先退出正在运行的旧版桌宠。安装后，右键小蕾米可设置开机自启、查看动画图鉴。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\XiaoLeimi.exe"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
!macro CheckRunning
 IfFileExists "$INSTDIR\runtime\python313.dll" 0 done
 ClearErrors
 FileOpen $0 "$INSTDIR\runtime\python313.dll" a
 IfErrors busy
 FileClose $0
 Goto done
 busy:
 MessageBox MB_OK|MB_ICONEXCLAMATION "请先从托盘退出小蕾米，再重试。" /SD IDOK
 SetErrorLevel 2
 Abort
 done:
!macroend
Section
 SetShellVarContext current
 !insertmacro CheckRunning
 SetOutPath "$INSTDIR"
 File /r /x __pycache__ /x *.pyc "..\.build\app\*.*"
 WriteUninstaller "$INSTDIR\Uninstall.exe"
 CreateShortCut "$SMPROGRAMS\小蕾米.lnk" "$INSTDIR\XiaoLeimi.exe"
 CreateShortCut "$DESKTOP\小蕾米.lnk" "$INSTDIR\XiaoLeimi.exe"
 WriteRegStr HKCU "${ROOT}" "DisplayName" "小蕾米桌宠"
 WriteRegStr HKCU "${ROOT}" "DisplayVersion" "1.0.1"
 WriteRegStr HKCU "${ROOT}" "DisplayIcon" "$INSTDIR\XiaoLeimi.exe"
 WriteRegStr HKCU "${ROOT}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
 WriteRegDWORD HKCU "${ROOT}" "NoModify" 1
 WriteRegDWORD HKCU "${ROOT}" "NoRepair" 1
SectionEnd
Section "Uninstall"
 SetShellVarContext current
 !insertmacro CheckRunning
 ReadRegStr $0 HKCU "${RUN}" "XiaoLeimi"
 ${If} $0 == '"$INSTDIR\XiaoLeimi.exe" --startup'
   DeleteRegValue HKCU "${RUN}" "XiaoLeimi"
 ${EndIf}
 Delete "$SMPROGRAMS\小蕾米.lnk"
 Delete "$DESKTOP\小蕾米.lnk"
 DeleteRegKey HKCU "${ROOT}"
 !include "..\.build\remove.nsh"
 Delete "$INSTDIR\Uninstall.exe"
 RMDir "$INSTDIR"
SectionEnd
