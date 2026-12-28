import html
import re
import time
from pathlib import Path

from .codex import read_json, thread_id, write_json
from .windows import session_lock


def format_line(value, limit):
    line = str(value or "")
    line = re.sub(r"(?m)^\s*(?:`{3,}|~{3,})[^\n]*$", "", line)
    line = re.sub(r"(?m)^\s*(?:[-*_][ \t]*){3,}$", "", line)
    line = re.sub(r"(?m)^\s*\|?(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*:?-{3,}:?[ \t]*\|?$", "", line)
    line = re.sub(r"(?m)^\s*(?:>\s*)?(?:#{1,6}\s+|(?:[-+*]|\d+[.)])\s+(?:\[[ xX]\]\s*)?)", "", line)
    line = re.sub(r"!?\[([^\]\n]*)\]\((?:[^()\n]|\([^()\n]*\))*\)", r"\1", line)
    line = re.sub(r"(?m)^\s*\[[^\]\n]+\]:[^\n]*$", "", line)
    line = re.sub(r"!?(?:\[([^\]\n]+)\])\[[^\]\n]*\]", r"\1", line)
    line = re.sub(r"(?<!\\)(?:\*{2,}|~{2,}|`+)|(?i:</?(?:strong|b|em|i|s|del|code|mark)\s*>)", "", line)
    line = re.sub(r"(?i:<br\s*/?>)|\|", " ", line)
    line = " ".join(html.unescape(line).split())
    return line if len(line) <= limit else line[:limit - 1] + "…"


def tool_activity(name, command):
    name = str(name or "").lower()
    if name in {"apply_patch", "edit", "write"} or name.endswith(("__write_file", "__edit_file")):
        return "editing"
    if name in {"websearch", "mcp__web__run"} or "__search" in name:
        return "searching"
    if name.endswith(("__read", "__read_file", "__get_file")):
        return "reading"
    if re.search(r"(?:^|[._])(?:bash|exec_command|exec|shell_command|shell)$", name):
        command = str(command or "").strip()
        if re.search(r"[;&|<>\r\n]", command):
            return "command"
        if re.match(r"(?:rg|grep|findstr|Select-String)(?:\.exe)?(?:\s|$)", command, re.I):
            return "searching"
        if re.match(r"(?:Get-Content|Get-ChildItem|cat|head|tail|ls|type)(?:\.exe)?(?:\s|$)", command, re.I):
            return "reading"
        return "command"
    return "tool"


def accept_hook(codex, payload):
    session = thread_id(payload.get("session_id"))
    turn = payload.get("turn_id")
    event = payload.get("hook_event_name")
    if not session or not isinstance(turn, str) or not turn or payload.get("agent_id") not in (None, "", session):
        return
    when = time.time_ns() // 1_000_000
    target = codex.state / f"{session}.json"
    with session_lock(session) as locked:
        if not locked:
            return
        old = read_json(target)
        same = old.get("turnId") == turn
        if old.get("updatedAt", 0) > when or (same and old.get("worker")):
            return
        status = old.get("status") if same else None
        activity = summary = None
        if event == "UserPromptSubmit" or (event == "PreModelRequest" and status != "interrupted"):
            status, activity = "working", "thinking"
        elif event == "PermissionRequest" and status not in {"completed", "interrupted"}:
            status = "approval"
        elif event == "PreToolUse" and status not in {"approval", "completed", "interrupted", "stopped", "failed"}:
            status = "working"
            activity = tool_activity(payload.get("tool_name"), (payload.get("tool_input") or {}).get("command"))
        elif event == "Stop" and status != "interrupted" and (same or not old):
            status = "completed"
            summary = format_line(payload.get("last_assistant_message"), 120) or None
        elif event == "Interrupt" and (same or not old):
            status = "interrupted"
        else:
            return
        transcript = codex.verified_path(session, payload.get("transcript_path"))
        path = str(transcript) if transcript else old.get("transcriptPath")
        state = {"threadId": session, "turnId": turn, "status": status, "activity": activity,
                 "transcriptPath": path, "summary": summary, "title": old.get("title")}
        if same and all(old.get(key) == value for key, value in state.items()):
            return
        codex.state.mkdir(parents=True, exist_ok=True)
        write_json(target, {**state, "updatedAt": when})
