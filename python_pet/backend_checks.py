"""Isolated checks for the migrated Codex integration."""

import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from .codex import Codex, read_json, write_json
from .events import accept_hook, format_line
from .quota import account_key, read_quota
from .worker import Turn


class BackendChecks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="pet-backend-check-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.codex = Codex(self.root)
        self.codex.home = self.root
        self.codex.sessions = self.root / "sessions"
        self.codex.sessions.mkdir()
        self.codex.state = self.root / "state"
        self.codex.state.mkdir()
        self.codex.read_path = self.codex.state / "read-reminders.json"
        self.session, self.new_session = str(uuid4()), str(uuid4())
        self.transcript = self.codex.sessions / f"rollout-{self.session}.jsonl"
        self.transcript.touch()
        self.state_file = self.codex.state / f"{self.session}.json"
        self.now = int(time.time())

    def payload(self, event, session=None, turn="turn-1", **extra):
        return {"session_id": session or self.session, "turn_id": turn, "hook_event_name": event,
                "transcript_path": str(self.transcript), **extra}

    def test_hook_state_and_isolation(self):
        for event, expected in (("UserPromptSubmit", "working"), ("PermissionRequest", "approval"),
                                ("PreToolUse", "approval"), ("PreModelRequest", "working")):
            accept_hook(self.codex, self.payload(event))
            self.assertEqual(read_json(self.state_file)["status"], expected)
        accept_hook(self.codex, self.payload("PreToolUse", tool_name="functions.exec_command", tool_input={"command": "rg desk"}))
        self.assertEqual(read_json(self.state_file)["activity"], "searching")
        accept_hook(self.codex, self.payload("Stop", last_assistant_message="**完成** [链接](https://example.invalid)"))
        self.assertEqual(read_json(self.state_file)["summary"], "完成 链接")
        accept_hook(self.codex, self.payload("UserPromptSubmit", turn="turn-2"))
        accept_hook(self.codex, self.payload("Stop", turn="turn-1"))
        self.assertEqual(read_json(self.state_file)["turnId"], "turn-2")
        accept_hook(self.codex, self.payload("Interrupt", turn="turn-2"))
        accept_hook(self.codex, self.payload("Stop", turn="turn-2"))
        self.assertEqual(read_json(self.state_file)["status"], "interrupted")
        self.assertEqual(self.codex.snapshots(), [])
        outside = self.root / f"not-local-{self.session}.jsonl"
        self.assertIsNone(self.codex.verified_path(self.session, str(outside)))

    def test_sql_activity_and_read_format(self):
        with closing(sqlite3.connect(self.root / "state_5.sqlite")) as db, db:
            db.execute("CREATE TABLE threads(id, rollout_path, name, title, archived, agent_role, recency_at_ms, updated_at_ms, source)")
            db.execute("INSERT INTO threads VALUES(?, ?, 'Example', 'Old', 0, '', ?, ?, 'vscode')",
                       (self.session, str(self.transcript), self.now * 1000, self.now * 1000))
            db.executemany("INSERT INTO threads VALUES(?, '', '', '', 0, '', ?, ?, 'vscode')",
                           [(str(uuid4()), self.now * 1000 + i, self.now * 1000 + i) for i in range(1, 82)])
        with closing(sqlite3.connect(self.root / "thread_history_1.sqlite")) as db, db:
            db.execute("CREATE TABLE thread_turns(thread_id, turn_id, client_turn_id, status, started_at, completed_at, rollout_ordinal, final_agent_item_id)")
            db.execute("CREATE TABLE thread_items(thread_id, turn_id, item_id, item_type, item_json, created_at_ms, completed_at_ms, rollout_ordinal)")
            db.execute("INSERT INTO thread_turns VALUES(?, 'turn-1', '', 'completed', ?, ?, 0, 'item')", (self.session, self.now, self.now))
            db.execute("INSERT INTO thread_items VALUES(?, 'turn-1', 'item', 'agentMessage', ?, ?, ?, 0)",
                       (self.session, '{"text":"A result","phase":"final_answer"}', self.now * 1000, self.now * 1000))
        row, = self.codex.snapshots()
        self.assertEqual((row.title, row.detail, row.status), ("Example", "A result", "completed"))
        self.codex.mark_read(row)
        self.assertEqual(self.codex.snapshots(), [])
        self.assertEqual(read_json(self.codex.read_path)["entries"][row.id]["key"], "turn-1:completed")
        accept_hook(self.codex, self.payload("PermissionRequest"))
        row, = self.codex.snapshots()
        self.assertEqual(row.status, "approval")

    def test_versions_and_missing_data(self):
        self.assertEqual(self.codex.desktop_rows(), [])
        self.assertEqual(self.codex.db_status, "missing")
        self.assertFalse((self.root / "state_5.sqlite").exists())
        for version in (7, 11, 2):
            (self.root / f"state_{version}.sqlite").touch()
        self.assertEqual(self.codex.database("state").name, "state_11.sqlite")
        (self.root / "thread_history_3.sqlite").touch()
        self.assertEqual(self.codex.desktop_rows(), [])
        self.assertEqual(self.codex.db_status, "incompatible")
        (self.root / "XiaoLeimi.exe").touch()
        self.assertEqual(self.codex.workspace, self.codex.state / "workspace")

    def new_turn(self, target=False):
        folder = self.root / uuid4().hex
        folder.mkdir()
        request = folder / "request.txt"
        request.write_text("fixture\n", encoding="utf-8")
        if target:
            write_json(folder / "target.json", {"threadId": self.session, "turnId": "turn-1",
                      "title": "Existing", "transcriptPath": str(self.transcript)})
        return Turn(self.codex, request)

    def test_start_resume_and_branch(self):
        for mode in ("start", "resume", "fork"):
            with self.subTest(mode=mode):
                self.state_file.unlink(missing_ok=True)
                if mode == "fork":
                    accept_hook(self.codex, self.payload("UserPromptSubmit", turn="other-turn"))
                turn = self.new_turn(mode != "start")
                selected = self.new_session if mode == "fork" else self.session
                transcript = self.codex.sessions / f"rollout-{selected}.jsonl"
                transcript.touch()
                server = Mock()
                server.__enter__ = Mock(return_value=server)
                server.__exit__ = Mock(return_value=False)
                server.request.side_effect = [
                    {"thread": {"id": selected, "path": str(transcript), "status": {"type": "idle"}}},
                    {"turn": {"id": "test-turn"}},
                ]
                server.receive.side_effect = [
                    {"method": "item/agentMessage/delta", "params": {"threadId": selected, "turnId": "test-turn", "itemId": "x", "delta": "OK"}},
                    {"method": "turn/completed", "params": {"threadId": selected, "turn": {"id": "test-turn", "status": "completed"}}},
                ]
                with patch("python_pet.worker.AppServer", return_value=server):
                    turn.run()
                self.assertEqual(server.request.call_args_list[0].args[1], f"thread/{mode}")
                self.assertNotIn("approvalPolicy", server.request.call_args_list[0].args[2])
                receipt = turn.folder / "receipt.json"
                self.assertEqual(read_json(receipt)["forked"], mode == "fork")
                final = read_json(self.codex.state / f"{selected}.json")
                self.assertEqual((final["status"], final["summary"]), ("completed", "OK"))

    def test_follow_and_stop(self):
        worker = self.new_turn()
        worker.session, worker.turn = self.session, "turn-1"
        app = Mock()
        write_json(worker.control_path, {"id": "follow", "action": "follow", "text": "keep going"})
        worker.send_control(app)
        self.assertEqual(app.send.call_args.args[0], "turn/steer")
        self.assertEqual(app.send.call_args.args[1]["expectedTurnId"], "turn-1")
        worker.on_message({"id": app.send.call_args.args[2], "result": {}})
        self.assertEqual(worker.folder.joinpath("control-result.json").read_text(encoding="utf-8"), '{"id": "follow", "status": "ok"}')
        write_json(worker.control_path, {"id": "stop", "action": "stop"})
        worker.send_control(app)
        self.assertEqual(app.send.call_args.args[0], "turn/interrupt")
        self.assertEqual(worker.on_message({"method": "turn/completed", "params": {"threadId": self.session,
                         "turn": {"id": "turn-1", "status": "interrupted"}}}), "stopped")
        self.assertEqual(read_json(worker.folder / "control-result.json"), {"id": "stop", "status": "ok"})

    def test_quota_crossings(self):
        from .quota import crossings
        state = {}
        def poll(a, b, now=1, reset=100, status="live"):
            rows = [dict(minutes=m, remaining=r, resetAt=reset)
                    for m, r in [(300, a), (10080, b)]]
            return [row["minutes"] for row in crossings(
                dict(status=status, windows=rows, updatedAt=now), state)]
        self.assertEqual(poll(30, 50), [])
        self.assertEqual(poll(0, 0, status="stale"), [])
        self.assertEqual(poll(29, 49), [300, 10080])
        self.assertEqual(poll(10, 25), [])
        self.assertEqual(poll(10, 24), [10080])
        self.assertEqual(poll(9, 9), [300, 10080])
        self.assertEqual(poll(0, 0), [300, 10080])
        import json
        state = json.loads(json.dumps(state))
        self.assertEqual(poll(0, 0), [])
        self.assertEqual(poll(95, 99, 101, 200), [])
        self.assertEqual(poll(2, 0, 102, 200), [300, 10080])

    def test_quota_uses_only_matching_account_cache(self):
        cache = self.root / "quota.json"
        first = {"type": "chatgpt", "email": "first@example.invalid", "planType": "example"}
        second = {"type": "chatgpt", "email": "second@example.invalid", "planType": "example"}
        server = Mock()
        server.__enter__ = Mock(return_value=server)
        server.__exit__ = Mock(return_value=False)
        with patch("python_pet.quota.AppServer", return_value=server):
            server.request.side_effect = [{"account": first}, {"rateLimits": {"primary": {"usedPercent": 25, "windowDurationMins": 300}}}]
            result = read_quota(self.root, cache)
            self.assertEqual(result["windows"][0]["remaining"], 75)
            self.assertEqual(read_json(cache)["key"], account_key(first))
            server.request.side_effect = [{"account": first}, RuntimeError("offline")]
            self.assertEqual(read_quota(self.root, cache)["status"], "stale")
            server.request.side_effect = [{"account": second}, RuntimeError("offline")]
            self.assertEqual(read_quota(self.root, cache)["status"], "unavailable")
            self.assertFalse(cache.exists())


if __name__ == "__main__":
    unittest.main()
