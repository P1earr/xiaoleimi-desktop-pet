import json
import os
import shutil
import subprocess
import time
import winreg
from collections import deque
from pathlib import Path
from queue import Empty, Queue
from threading import Thread


def codex_executable():
    custom = os.environ.get("LEIMI_CODEX_EXE")
    if custom:
        path = Path(custom.strip('"'))
        if not path.is_absolute() or path.name.lower() != "codex.exe" or not path.is_file():
            raise FileNotFoundError("请检查 LEIMI_CODEX_EXE 指定的 codex.exe 路径。")
        return str(path)
    repository = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
    candidates = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, repository) as packages:
            for i in range(winreg.QueryInfoKey(packages)[0]):
                name = winreg.EnumKey(packages, i)
                if not name.startswith("OpenAI.Codex_"):
                    continue
                try:
                    with winreg.OpenKey(packages, name) as package:
                        location = winreg.QueryValueEx(package, "PackageRootFolder")[0]
                    version = tuple(int(part) for part in name.split("_")[1].split("."))
                    candidates.append((version, Path(location) / "app" / "resources" / "codex.exe"))
                except (OSError, ValueError):
                    continue
    except (OSError, ValueError):
        pass
    for _, executable in sorted(candidates, reverse=True):
        if executable.is_file():
            return str(executable)
    if found := shutil.which("codex.exe"):
        return found
    npm = Path(os.environ.get("APPDATA", Path.home())) / "npm/node_modules/@openai/codex"
    for root in (npm, npm / "node_modules/@openai/codex-win32-x64"):
        vendor = root / "vendor/x86_64-pc-windows-msvc"
        for folder in ("bin", "codex"):
            exe = vendor / folder / "codex.exe"
            if exe.is_file():
                return str(exe)
    raise FileNotFoundError("找不到 Codex，请先安装并打开 Codex 桌面应用。")


class AppServer:
    def __init__(self, project):
        self.project = project
        self.messages = Queue()
        self.events = deque()
        self.process = None

    def __enter__(self):
        self.process = subprocess.Popen(
            [codex_executable(), "app-server", "--listen", "stdio://"], cwd=self.project,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.reader = Thread(target=self.read_messages, daemon=True)
        self.reader.start()
        return self

    def __exit__(self, *_):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.reader.join(timeout=1)
        self.process.stdout.close()

    def read_messages(self):
        try:
            for line in self.process.stdout:
                self.messages.put(json.loads(line))
        except (OSError, ValueError):
            pass
        finally:
            self.messages.put(None)

    def send(self, method, params=None, request_id=None):
        message = {"method": method}
        if params is not None:
            message["params"] = params
        if request_id is not None:
            message["id"] = request_id
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def receive(self, timeout=0.08, buffered=True):
        if buffered and self.events:
            return self.events.popleft()
        try:
            message = self.messages.get(timeout=max(0, timeout))
        except Empty:
            return {}
        if message is None:
            raise RuntimeError("Codex App Server closed its event stream.")
        if "method" in message and "id" in message:
            # We have no approval UI. Never grant access on behalf of the user.
            self.process.stdin.write(json.dumps({"id": message["id"], "error": {
                "code": -32601, "message": "Interactive request unsupported by desktop pet"}}) + "\n")
            self.process.stdin.flush()
            return {}
        return message

    def request(self, request_id, method, params=None, timeout=30, preserve=False):
        self.send(method, params or {}, request_id)
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            message = self.receive(remaining, buffered=False)
            if message.get("id") == request_id:
                if error := message.get("error"):
                    raise RuntimeError(error.get("message", method))
                return message.get("result", {})
            if preserve and message.get("method"):
                self.events.append(message)
        raise TimeoutError(f"Codex did not answer {method}.")

    def initialize(self, name):
        self.request(1, "initialize", {"clientInfo": {"name": name, "version": "0.2.0"}}, timeout=10)
        self.send("initialized")
