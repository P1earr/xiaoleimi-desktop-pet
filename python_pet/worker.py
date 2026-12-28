import argparse
import json
import sys
import time
from pathlib import Path

from .app_server import AppServer
from .codex import Codex, read_json, thread_id, write_json
from .events import accept_hook, format_line, tool_activity
from .quota import read_quota
from .windows import session_lock


def item_activity(item):
    kind = item.get("type")
    if kind == "commandExecution":
        actions = {action.get("type") for action in item.get("commandActions") or []}
        if actions == {"search"}:
            return "searching"
        if actions and actions <= {"read", "listFiles"}:
            return "reading"
        return tool_activity("Bash", item.get("command"))
    if kind in {"mcpToolCall", "dynamicToolCall"}:
        name = f"mcp__{item.get('server')}__{item.get('tool')}" if kind == "mcpToolCall" else item.get("tool")
        arguments = item.get("arguments")
        return tool_activity(name, arguments.get("command") if isinstance(arguments, dict) else None)
    return {"reasoning": "thinking", "agentMessage": "replying", "webSearch": "searching",
            "fileChange": "editing", "imageView": "reading"}.get(kind)


class Turn:
    def __init__(self, codex, request_path):
        self.codex = codex
        self.request_path = request_path
        self.folder = request_path.parent
        self.target_path = self.folder / "target.json"
        self.control_path = self.folder / "control.json"
        self.target = read_json(self.target_path)
        self.session = self.turn = self.path = None
        self.title = "新会话"
        self.reply = self.reasoning = ""
        self.section = self.item = None
        self.activity = "thinking"
        self.items = {}
        self.accepted_at = 0
        self.pending = None
        self.dirty = False
        self.forked = False
        self.next_id = 10

    def publish(self, status):
        path = self.codex.state / f"{self.session}.json"
        with session_lock(self.session) as locked:
            if not locked:
                return
            before = read_json(path)
            if before.get("turnId") not in (None, self.turn) and before.get("updatedAt", 0) > self.accepted_at:
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json(path, {
                "threadId": self.session, "turnId": self.turn, "status": status,
                "activity": self.activity if status == "working" else None,
                "activityDetail": format_line(self.reasoning, 120) if status == "working" and self.activity == "thinking" else None,
                "updatedAt": time.time_ns() // 1_000_000, "transcriptPath": str(self.path) if self.path else before.get("transcriptPath"),
                "title": self.title, "summary": format_line(self.reply, 160), "worker": True,
            })

    def may_resume(self):
        row = read_json(self.codex.state / f"{self.session}.json")
        return not row or (row.get("turnId") == self.target["turnId"] and row.get("status") not in {"working", "approval"})

    def open_thread(self, server):
        if not self.target:
            workspace = self.codex.workspace
            workspace.mkdir(parents=True, exist_ok=True)
            return server.request(2, "thread/start", {"cwd": str(workspace), "ephemeral": False})["thread"]
        parameters = {"threadId": self.session, "excludeTurns": True}
        self.forked = not self.may_resume()
        if not self.forked:
            try:
                thread = server.request(2, "thread/resume", parameters)["thread"]
                if thread_id(thread.get("id")) != self.session or thread.get("ephemeral"):
                    raise RuntimeError("Invalid resumed conversation.")
                self.forked = (thread.get("status") or {}).get("type") == "active" or not self.may_resume()
            except RuntimeError as error:
                if "active writer" not in str(error).lower():
                    raise
                self.forked = True
        if self.forked:
            thread = server.request(6, "thread/fork", parameters)["thread"]
            if not thread_id(thread.get("id")) or thread.get("id") == self.session or thread.get("ephemeral"):
                raise RuntimeError("Invalid continuation branch.")
            self.path = None
        self.title = format_line(thread.get("name") or self.target.get("title"), 48)
        return thread

    def resolve_control(self, ok):
        if self.pending:
            control, _ = self.pending
            write_json(self.folder / "control-result.json", {"id": control.get("id"), "status": "ok" if ok else "failed"})
            self.pending = None

    def send_control(self, server):
        if self.pending or not (request := read_json(self.control_path)):
            return
        self.control_path.unlink(missing_ok=True)
        self.next_id += 1
        self.pending = request, self.next_id
        action = request.get("action")
        if action == "stop":
            server.send("turn/interrupt", {"threadId": self.session, "turnId": self.turn}, self.next_id)
        elif action == "follow" and request.get("text"):
            server.send("turn/steer", {"threadId": self.session, "expectedTurnId": self.turn,
                                      "input": [{"type": "text", "text": request["text"]}]}, self.next_id)
        else:
            self.resolve_control(False)

    def on_message(self, message):
        if self.pending and message.get("id") == self.pending[1]:
            self.resolve_control(not message.get("error"))
        if message.get("id") == 5:
            path = (message.get("result", {}).get("thread") or {}).get("path")
            self.path = self.codex.verified_path(self.session, path) or self.path
            self.dirty = True
        params = message.get("params") or {}
        if params.get("threadId") != self.session:
            return None
        method = message.get("method")
        if method == "thread/name/updated" and params.get("threadName"):
            self.title, self.dirty = params["threadName"], True
        if method == "turn/completed" and (turn := params.get("turn", {})).get("id") == self.turn:
            status = {"completed": "completed", "interrupted": "stopped"}.get(turn.get("status"), "failed")
            if status == "stopped" and self.pending and self.pending[0].get("action") == "stop":
                self.resolve_control(True)
            return status
        if params.get("turnId") != self.turn:
            return None
        item = params.get("item") or {}
        item_id = item.get("id") or params.get("itemId")
        if method == "item/started" and item_id and (activity := item_activity(item)):
            self.items[item_id] = self.activity = activity
            self.reasoning, self.section = "", None
            if activity == "replying" and self.item != item_id:
                self.item, self.reply = item_id, ""
        elif method == "item/reasoning/summaryTextDelta" and item_id:
            section = item_id, params.get("summaryIndex")
            if self.section != section:
                self.section, self.reasoning = section, ""
            self.reasoning = (self.reasoning + str(params.get("delta") or ""))[:360]
        elif method == "item/agentMessage/delta":
            if self.item != item_id:
                self.item, self.reply = item_id, ""
            self.activity = "replying"
            self.reply = (self.reply + str(params.get("delta") or ""))[:700]
        elif method == "item/completed":
            if self.items.pop(item_id, None):
                self.activity = next(reversed(self.items.values())) if self.items else ("replying" if item.get("type") == "agentMessage" else "thinking")
            if item.get("type") == "agentMessage":
                self.item, self.reply = item_id, str(item.get("text") or "")
            elif item.get("type") == "reasoning" and self.activity == "thinking" and item.get("summary"):
                last = item["summary"][-1]
                self.reasoning = last.get("text", "") if isinstance(last, dict) else str(last)
        else:
            return None
        self.dirty = True
        return None

    def run(self):
        receipt = self.folder / "receipt.json"
        try:
            prompt = self.request_path.read_text(encoding="utf-8-sig")
            self.request_path.unlink()
            if self.target:
                self.session = thread_id(self.target.get("threadId"))
                self.path = self.codex.verified_path(self.session, self.target.get("transcriptPath")) if self.session else None
                if not self.target.get("turnId") or not self.path or not self.path.is_file():
                    raise RuntimeError("找不到本机会话。")
            self.title = format_line(prompt, 48) or "新会话"
            with AppServer(self.codex.project) as server:
                server.initialize("windows_desktop_pet")
                thread = self.open_thread(server)
                self.session = thread_id(thread.get("id"))
                if not self.session:
                    raise RuntimeError("Codex did not create a valid thread.")
                self.path = self.codex.verified_path(self.session, thread.get("path")) or self.path
                self.accepted_at = time.time_ns() // 1_000_000
                turn = server.request(4, "turn/start", {"threadId": self.session, "input": [{"type": "text", "text": prompt}]}, preserve=True)["turn"]
                self.turn = turn["id"]
                write_json(receipt, {"status": "started", "threadId": self.session, "turnId": self.turn, "forked": self.forked})
                self.publish("working")
                if not self.target:
                    server.send("thread/name/set", {"threadId": self.session, "name": self.title}, 3)
                server.send("thread/read", {"threadId": self.session, "includeTurns": False}, 5)
                previous = 0
                while True:
                    self.send_control(server)
                    if status := self.on_message(server.receive()):
                        self.publish(status)
                        break
                    now = time.monotonic()
                    if self.dirty and now - previous >= 0.16:
                        self.publish("working")
                        self.dirty, previous = False, now
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            if self.turn:
                self.publish("failed")
            else:
                write_json(receipt, {"status": "failed", "threadId": self.session,
                                     "detail": format_line(error, 140)})
        finally:
            self.request_path.unlink(missing_ok=True)
            self.target_path.unlink(missing_ok=True)
            self.resolve_control(False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("turn", "quota", "hook"))
    parser.add_argument("project", type=Path)
    parser.add_argument("paths", nargs="*", type=Path)
    args = parser.parse_args()
    if args.action == "turn":
        Turn(Codex(args.project), args.paths[0]).run()
    elif args.action == "quota":
        write_json(args.paths[1], read_quota(args.project, args.paths[0]))
    else:
        try:
            accept_hook(Codex(args.project), json.loads(sys.stdin.buffer.read().decode("utf-8-sig")))
        except (OSError, ValueError, AttributeError, TypeError):
            pass
