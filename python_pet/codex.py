import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import UUID, uuid4


STATUS_LABELS = {"approval": "等待审批", "working": "工作中", "failed": "任务失败", "completed": "已完成", "stopped": "已停止"}
ACTIVITY_LABELS = {
    "thinking": "正在思考…", "searching": "正在搜索…", "reading": "正在读取文件…",
    "editing": "正在修改文件…", "command": "正在运行命令…", "tool": "正在调用工具…", "replying": "正在撰写回复…",
    "reasoning": "正在思考…", "fileChange": "正在修改文件…", "webSearch": "正在搜索…",
    "commandExecution": "正在运行命令…", "agentMessage": "正在撰写回复…", "plan": "正在更新计划…",
}


def read_json(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path, value):
    temporary = path.with_name(f"{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        for attempt in range(3):
            try:
                temporary.replace(path)
                break
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(.012)
    finally:
        temporary.unlink(missing_ok=True)


def thread_id(value):
    try:
        parsed = UUID(value)
        return str(parsed) if parsed.int and str(parsed) == value.lower() else None
    except (ValueError, AttributeError, TypeError):
        return None


def start_worker(project, action, *arguments):
    return subprocess.Popen(
        [sys.executable, "-m", "python_pet.worker", action, str(project), *map(str, arguments)],
        cwd=project,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


@dataclass(frozen=True)
class Session:
    id: str
    turn: str
    status: str
    updated: int
    path: Path | None
    title: str
    detail: str
    worker: bool = False
    desktop_read: bool = False

    @property
    def key(self):
        return self.id, self.turn

    @property
    def label(self):
        return STATUS_LABELS[self.status]

    def target(self):
        return {"threadId": self.id, "turnId": self.turn, "transcriptPath": str(self.path), "title": self.title}


class Codex:
    def __init__(self, project):
        self.project = project
        self.home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        self.key = hashlib.sha256(str(project).rstrip("\\").upper().encode()).hexdigest().upper()
        self.state = Path(os.environ["LOCALAPPDATA"]) / "CodexDesktopPet" / self.key
        self.sessions = (self.home / "sessions").absolute()
        self.transcripts = {}
        self.next_lookup = {}
        self.next_prune = 0
        self.read_path = self.state / "read-reminders.json"
        self.sql = Path(__file__).with_name("desktop_activity.sql").read_text(encoding="utf-8")
        self.db_status = "checking"

    @property
    def workspace(self):
        return self.state / "workspace" if (self.project / "XiaoLeimi.exe").is_file() else self.project

    def database(self, stem):
        candidates = []
        for path in self.home.glob(f"{stem}_*.sqlite"):
            version = path.stem[len(stem)+1:]
            if version.isdecimal() and path.is_file():
                candidates.append((int(version), path))
        return max(candidates)[1] if candidates else None

    def verified_path(self, session_id, value):
        if isinstance(value, str) and value:
            path = Path(os.path.abspath(value.removeprefix("\\\\?\\")))
            if path.is_relative_to(self.sessions) and path.name.lower().endswith(f"-{session_id}.jsonl"):
                return path
        return None

    def transcript(self, session_id, value):
        direct = self.verified_path(session_id, value)
        if direct and direct.is_file():
            self.transcripts[session_id] = direct
            return direct
        cached = self.transcripts.get(session_id)
        if cached and cached.is_file():
            return cached
        now = time.monotonic()
        if now < self.next_lookup.get(session_id, 0):
            return None
        self.next_lookup[session_id] = now + 5
        cached = next(self.sessions.rglob(f"*-{session_id}.jsonl"), None)
        if cached:
            self.transcripts[session_id] = cached
        return cached

    def desktop_rows(self):
        try:
            history = self.database("thread_history")
            index = self.database("state")
            if not history or not index:
                self.db_status = "missing"
                return []
            with closing(sqlite3.connect(history.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.05)) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("ATTACH DATABASE ? AS desktop", (index.absolute().as_uri() + "?mode=ro",))
                connection.execute("PRAGMA query_only = ON")
                receipts = {}
                receipt_cols = {r["name"] for r in connection.execute("PRAGMA desktop.table_info(thread_read_receipts)")}
                if {"thread_id", "last_published_turn", "first_unread_turn"} <= receipt_cols:
                    receipts = {r[0]: (r[1], r[2]) for r in connection.execute(
                        "SELECT thread_id, last_published_turn, first_unread_turn FROM desktop.thread_read_receipts")}
                sql = self.sql
                cols = {col["name"] for col in connection.execute("PRAGMA desktop.table_info(threads)")}
                if "source" not in cols:
                    sql = sql.replace("coalesce(source, '')", "''")
                if "name" not in cols:
                    sql = sql.replace("coalesce(nullif(name, ''), title)", "title")
                if "agent_role" not in cols:
                    sql = sql.replace("coalesce(agent_role, '')", "''")
                rows = [dict(row, receipt=receipts.get(row["id"])) for row in connection.execute(sql)]
                self.db_status = "ready"
                return rows
        except (sqlite3.Error, OSError) as error:
            self.db_status = "incompatible" if "no such" in str(error) else "unavailable"
            return []

    def remove_expired(self, path, session, status, updated):
        from .windows import session_lock

        try:
            with session_lock(session, timeout=0) as acquired:
                if acquired:
                    latest = read_json(path)
                    if thread_id(latest.get("threadId")) == session and latest.get("status") == status and latest.get("updatedAt") == updated:
                        path.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def desktop_detail(row):
        from .events import tool_activity

        item, complete = row["item"], row["item_complete"]
        if row["detail"]:
            return row["detail"]
        if item == "commandExecution":
            if row["command_action"] == "search":
                return "正在搜索文件…"
            if row["command_action"] in {"read", "listFiles"}:
                return "正在查看文件…"
            return "已运行命令" if complete else ACTIVITY_LABELS[item]
        if item == "fileChange":
            return "已修改文件" if complete else ACTIVITY_LABELS[item]
        if item == "webSearch":
            return "已搜索网页" if complete else "正在搜索网页…"
        if item in {"mcpToolCall", "dynamicToolCall"}:
            return ACTIVITY_LABELS.get(tool_activity(row["tool_name"], ""), "")
        return {"imageView": "正在查看图片…", "imageGeneration": "正在生成图片…",
                "collabToolCall": "正在协同处理任务…", "contextCompaction": "正在整理上下文…"}.get(item, ACTIVITY_LABELS.get(item, ""))

    def snapshots(self, unread_only=True):
        from .events import format_line

        now = time.time_ns() // 1_000_000
        sessions = {}
        read = read_json(self.read_path).get("entries", {})
        prune = now >= self.next_prune
        if prune:
            self.next_prune = now + 60_000
        for path in self.state.glob("*.json"):
            session_id = thread_id(path.stem)
            if not session_id:
                continue
            row = read_json(path)
            status, updated, turn = row.get("status"), row.get("updatedAt"), row.get("turnId")
            if thread_id(row.get("threadId")) != session_id or not isinstance(updated, int) or not isinstance(turn, str):
                continue
            if status not in STATUS_LABELS and status != "interrupted":
                continue
            if now - updated > (86_400_000 if status in {"approval", "working"} else 300_000):
                if prune:
                    self.remove_expired(path, session_id, status, updated)
                continue
            if status == "interrupted":
                continue
            transcript = self.transcript(session_id, row.get("transcriptPath"))
            if transcript:
                activity = row.get("activity")
                summary = row.get("summary")
                detail = row.get("activityDetail") or (ACTIVITY_LABELS.get(activity) if status == "working" and activity != "replying" else None) or summary or ACTIVITY_LABELS.get(activity, "")
                sessions[session_id] = Session(session_id, turn, status, updated, transcript, row.get("title") or self.project.name, detail, bool(row.get("worker")))

        for row in self.desktop_rows():
            session_id = thread_id(row["id"])
            if not session_id:
                continue
            current = sessions.get(session_id)
            same_turn = current and current.turn in {row["turn"], row["client_turn"]}
            receipt = row.get("receipt")
            published = bool(receipt and receipt[0] == row["turn"])
            desktop_read = published and receipt[1] is None
            if same_turn and current.status == "completed":
                current = sessions[session_id] = replace(current, desktop_read=desktop_read)
            if same_turn and current.status == "completed" and row["detail"]:
                sessions[session_id] = replace(current, detail=row["detail"])
            if current and ((same_turn and (current.worker or current.status != "working")) or
                            (not same_turn and current.updated >= row["activity_at"])):
                continue
            if row["status"] == "inProgress" and now - row["activity_at"] <= 900_000:
                status, stamp = "working", row["activity_at"]
            elif row["status"] == "completed" and (now - row["completed_at"] <= 300_000 or
                                                   (published and not desktop_read)):
                status, stamp = "completed", row["completed_at"]
            else:
                if same_turn and current.status == "working":
                    sessions.pop(session_id)
                continue
            transcript = self.transcript(session_id, row["path"])
            # A new desktop turn can start before its rollout file is written.
            if transcript or status == "working":
                detail = self.desktop_detail(row) or (current.detail if same_turn else "")
                sessions[session_id] = Session(session_id, row["turn"], status, stamp, transcript, row["title"] or self.project.name, detail,
                                               desktop_read=status == "completed" and desktop_read)

        titles = self.session_titles()
        rows = (replace(s, title=format_line(titles.get(s.id) or s.title, 80), detail=format_line(s.detail, 160)) for s in sessions.values())
        if unread_only:
            rows = (s for s in rows if not s.desktop_read and (s.status in {"approval", "working"} or
                    read.get(s.id, {}).get("key") != f"{s.turn}:{s.status}"))
        priority = {status: rank for rank, status in enumerate(("approval", "working", "completed", "failed", "stopped"))}
        return sorted(rows, key=lambda session: (priority[session.status], -session.updated))

    def session_titles(self):
        path = self.home / "session_index.jsonl"
        try:
            stamp = path.stat().st_mtime_ns
            if getattr(self, "title_stamp", None) == stamp:
                return self.titles
            titles = {}
            with path.open(encoding="utf-8-sig") as lines:
                for line in lines:
                    try:
                        record = json.loads(line)
                        if isinstance(record, dict) and record.get("id") and record.get("thread_name"):
                            titles[record["id"]] = record["thread_name"]
                    except ValueError:
                        continue
            self.title_stamp, self.titles = stamp, titles
            return titles
        except OSError:
            return {}

    def mark_read(self, session):
        state = read_json(self.read_path)
        now = time.time_ns() // 1_000_000
        entries = {key: entry for key, entry in state.get("entries", {}).items()
                   if now - entry.get("at", 0) <= 172_800_000}
        entries[session.id] = {"key": f"{session.turn}:{session.status}", "at": now}
        self.state.mkdir(parents=True, exist_ok=True)
        write_json(self.read_path, {"entries": entries})

    def start_turn(self, text, target=None):
        directory = tempfile.TemporaryDirectory(prefix="codex-pet-turn-")
        path = Path(directory.name)
        try:
            (path / "request.txt").write_text(text, encoding="utf-8")
            if target:
                write_json(path / "target.json", target.target())
            process = start_worker(self.project, "turn", path / "request.txt")
        except OSError:
            directory.cleanup()
            raise
        return Job(directory, process, target=target)

    def start_quota(self):
        self.state.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(prefix="codex-pet-quota-")
        try:
            process = start_worker(self.project, "quota", self.state / "quota-cache.json", Path(directory.name) / "result.json")
        except OSError:
            directory.cleanup()
            raise
        return Job(directory, process)


@dataclass
class Job:
    directory: tempfile.TemporaryDirectory
    process: subprocess.Popen
    key: tuple[str, str] | None = None
    received: bool = False
    control: tuple[str, str] | None = None
    target: Session | None = None
    error: str | None = None

    def read(self, name):
        return read_json(Path(self.directory.name) / name)

    def send_control(self, action, text=""):
        request = uuid4().hex
        write_json(Path(self.directory.name) / "control.json", {"id": request, "action": action, "text": text})
        self.control = request, action
