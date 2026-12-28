"""Per-user startup. Only remove the entry owned by this copy."""
import os
from pathlib import Path
import subprocess
import sys
import winreg

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "XiaoLeimi"


def command(project):
    exe = project / "XiaoLeimi.exe"
    if exe.is_file():
        return f'"{exe}" --startup'
    python = Path(sys.executable).with_name("pythonw.exe")
    return subprocess.list2cmdline([str(python), "-E", "-s", "-c",
        f"import sys;sys.path.insert(0,{str(project)!r});from python_pet.wpf import run;run(startup=True)"])


def enabled(project):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            return winreg.QueryValueEx(key, NAME)[0] == command(project)
    except OSError:
        return False


def set_enabled(project, active):
    value = command(project)
    if len(value) > 260 and active:
        raise ValueError("安装路径过长，请将程序放到较短的路径。")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as key:
        if active:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, value)
        elif enabled(project):
            winreg.DeleteValue(key, NAME)
