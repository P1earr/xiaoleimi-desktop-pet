"""Windows desktop pet driven by Python, with the existing WPF layout."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from time import time


PROJECT = Path(__file__).resolve().parent.parent
MICROSOFT_KEY = "31bf3856ad364e35"


def load_wpf():
    from pythonnet import load

    load("netfx")
    import clr

    for name, key in (
        ("WindowsBase", MICROSOFT_KEY), ("PresentationCore", MICROSOFT_KEY),
        ("PresentationFramework", MICROSOFT_KEY), ("System.Xaml", "b77a5c561934e089"),
        ("System.Windows.Forms", "b77a5c561934e089"), ("System.Drawing", "b03f5f7f11d50a3a"),
    ):
        clr.AddReference(f"{name}, Version=4.0.0.0, Culture=neutral, PublicKeyToken={key}")


def sta(action):
    from System.Threading import ApartmentState, Thread, ThreadStart

    failures = []

    def invoke():
        try:
            action()
        except Exception as exc:
            failures.append(exc)

    thread = Thread(ThreadStart(invoke))
    thread.SetApartmentState(ApartmentState.STA)
    thread.Start()
    thread.Join()
    if failures:
        raise failures[0]


def run(project=PROJECT, verify=False, restart=False, startup=False):
    load_wpf()
    from System.Windows import MessageBox
    from System.Windows.Markup import XamlReader

    from .codex import Codex, read_json, write_json
    from .windows import single_instance
    from .wpf_controller import DesktopPet

    def open_windows():
        if verify:
            from .wpf_checks import verify_controller

            verify_controller(project)
            return
        codex = Codex(project)
        owner_path = codex.state / "python-window.json"
        with single_instance(codex.key) as acquired:
            if not acquired:
                if startup:
                    return
                if restart and (pid := read_json(owner_path).get("pid")):
                    write_json(codex.state / "python-restart.json", {"pid": pid, "at": time()})
                    return
                MessageBox.Show("这个项目已有桌宠运行。请先保存草稿并退出当前桌宠。", "小蕾米")
                return
            window = XamlReader.Parse((project / "ui" / "PetWindow.xaml").read_text(encoding="utf-8-sig"))
            pet = DesktopPet(project, window)
            codex.state.mkdir(parents=True, exist_ok=True)
            write_json(owner_path, {"pid": os.getpid()})
            try:
                pet.run()
            finally:
                owner_path.unlink(missing_ok=True)
        if pet.restart_requested:
            subprocess.Popen([sys.executable, "-m", "python_pet.wpf"], cwd=project, creationflags=subprocess.CREATE_NO_WINDOW)

    sta(open_windows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Run Windows controls and rendering checks")
    parser.add_argument("--restart", action="store_true", help="Ask the existing Python desktop pet to restart")
    parser.add_argument("--startup", action="store_true")
    options = parser.parse_args()
    try:
        run(verify=options.verify, restart=options.restart, startup=options.startup)
    except Exception as error:
        if sys.stderr is not None or options.verify:
            raise
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, f"小蕾米启动失败，请检查安装文件。\n{error}", "小蕾米", 16)


if __name__ == "__main__":
    main()
