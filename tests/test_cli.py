"""Exercise both CLI front ends through actual isolated subprocesses."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest


FAKE_CLI = r"""
from copy import deepcopy
from itertools import count
import os
from pathlib import Path
import subprocess
import sys

for name in ('PyQt6', 'PyQt6.QtCore', 'PyQt6.QtGui', 'PyQt6.QtWidgets'):
    sys.modules[name] = None

def audit(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.gethostbyname',
                 'socket.gethostbyname_ex', 'socket.gethostbyaddr', 'socket.getnameinfo', 'socket.sendto'):
        raise AssertionError('Network forbidden in CLI test')

sys.addaudithook(audit)
from ai_boardroom.api_transport import RequestCancelled, run_request
from ai_boardroom.cli import main
from ai_boardroom.config import DEFAULT_CONFIG, DEFAULT_ROUTING
from ai_boardroom.routing import RequestPacer

def settings():
    cfg = deepcopy(DEFAULT_CONFIG)
    cfg['personas'] = [{'name': 'Mimar', 'role': 'Mimari', 'provider': 'openrouter', 'model': 'demo/a:free'}]
    cfg['summary_provider'], cfg['summary_model'] = 'openrouter', 'demo/chair:free'
    cfg['api_keys']['openrouter'] = 'offline-free-key'
    cfg['paid_api_keys'] = {'openai': 'offline-paid-key'}
    cfg['routing'] = {**DEFAULT_ROUTING, 'free_fallbacks': [], 'free_catalog_fallback': False,
                      'paid_interval_seconds': 0, 'automatic_fallback': False, 'max_retries': 0}
    return cfg

catalog = {'models': [{'id': model, 'name': model, 'provider': 'openrouter', 'tier': 'free',
                       'pricing': {'prompt': '0', 'completion': '0'}}
                      for model in ('demo/a:free', 'demo/chair:free', 'demo/slow:free')]}
printed = []

def runner(**request):
    if not printed:
        printed.append(True)
        print('fake provider diagnostic')
        # A child process also inherits the redirected diagnostic output.
        subprocess.run([sys.executable, '-B', '-c', "print('fake child diagnostic')"],
                       stdin=subprocess.DEVNULL, timeout=3, check=True)
    if request['mode'] == 'paid':
        assert request['key'] == 'offline-paid-key'
    else:
        assert request['key'] == 'offline-free-key'
    if os.environ.get('CLI_TEST_SPAWN') == '1':
        sys.path.insert(0, 'tests')
        from test_cli import fake_transport_child
        return run_request(_target=fake_transport_child, **request)
    if request['model'] == 'demo/slow:free':
        if request['cancel_event'].wait(10):
            raise RequestCancelled()
        raise AssertionError('Stop request not received')
    if request.get('system_prompt') is None:
        answer = '## Kullan\nSQLite kullanın.\n## Yap\n1. Kaydı yazın.\n## Yapma\nSunucu eklemeyin.\n## Doğrula\nKaydı okuyun.'
    elif 'Tur 2/' in request['prompt']:
        answer = 'İkinci görüş.\n---META---\nYANIT: Q1 | SQLite kullanın.\nGÖRÜŞ: Kayıt | SQLite | Yerel'
    else:
        answer = 'İlk görüş.\n---META---\nKARAR: Yerel kayıt\nGÖRÜŞ: Kayıt | SQLite | Sade'
    return {'text': answer, 'actual_model': request['model'], 'cost': 0, 'finish_reason': 'stop'}

clock = count(1000, 100)
sys.exit(main(sys.argv[1:], config_loader=settings, sessions_dir=Path(os.environ['CLI_TEST_SESSIONS']),
              engine_kwargs={'request_runner': runner, 'catalog_loader': lambda: catalog,
                             'quota_loader': lambda key: None, 'pacer': RequestPacer(clock=lambda: next(clock))}))
"""


def fake_transport_child(connection, payload):
    print("fake transport child diagnostic", flush=True)
    text = "Görüş.\n---META---\nGÖRÜŞ: Kayıt | SQLite | Yerel" if payload.get("system_prompt") else "Sahte plan."
    connection.send({"ok": True, "result": {"text": text, "actual_model": payload["model"],
                                            "cost": 0, "finish_reason": "stop"}})
    connection.close()


class CliProcess:
    def __init__(self, root, jsonl=True, spawn=False):
        self.jsonl = jsonl
        self.sessions = root / "sessions"
        self.lines = queue.Queue()
        self.messages = []
        self.diagnostics = []
        self.number = 0
        env = dict(os.environ, USERPROFILE=str(root), HOME=str(root), PYTHONUTF8="1",
                   PYTHONDONTWRITEBYTECODE="1", CLI_TEST_SESSIONS=str(self.sessions),
                   CLI_TEST_SPAWN="1" if spawn else "0")
        self.process = subprocess.Popen(
            [sys.executable, "-B", "-c", FAKE_CLI, *(["--jsonl"] if jsonl else [])],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
        )
        self.out_reader = threading.Thread(target=self._read_output, daemon=True)
        self.err_reader = threading.Thread(target=self._read_errors, daemon=True)
        self.out_reader.start()
        self.err_reader.start()

    def _read_output(self):
        for line in self.process.stdout:
            self.lines.put(line.rstrip("\n"))
        self.lines.put(None)

    def _read_errors(self):
        for line in self.process.stderr:
            self.diagnostics.append(line)

    def send(self, line):
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()

    def _decode(self, line):
        if not self.jsonl:
            return line
        try:
            message = json.loads(line, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        except ValueError:
            raise AssertionError("Non-JSON text appeared on protocol stdout") from None
        if not isinstance(message, dict) or message.get("type") not in ("event", "response"):
            raise AssertionError("Invalid protocol message envelope")
        return message

    def wait(self, predicate, start=0, timeout=10):
        deadline = time.monotonic() + timeout
        index = start
        while True:
            while index < len(self.messages):
                message = self.messages[index]
                index += 1
                if predicate(message):
                    return message
            try:
                line = self.lines.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                raise AssertionError("CLI response/event did not arrive") from None
            if line is None:
                raise AssertionError("CLI exited before the expected message")
            self.messages.append(self._decode(line))

    def request(self, command, params=None, request_id=None):
        self.number += 1
        request_id = request_id or f"test-{self.number}"
        start = len(self.messages)
        self.send(json.dumps({"id": request_id, "command": command, "params": params or {}}, ensure_ascii=False))
        return self.wait(lambda item: item.get("type") == "response" and item.get("id") == request_id, start)

    def event(self, name, session_id, predicate=lambda data: True):
        return self.wait(lambda item: item.get("type") == "event" and item.get("event") == name
                         and item.get("session_id") == session_id and predicate(item["data"]))

    def finish(self):
        if self.process.stdin and not self.process.stdin.closed:
            self.process.stdin.close()
        try:
            code = self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=3)
            raise AssertionError("CLI did not shut down safely") from None
        self.out_reader.join(2)
        self.err_reader.join(2)
        self.process.stdout.close()
        self.process.stderr.close()
        while True:
            try:
                line = self.lines.get_nowait()
            except queue.Empty:
                break
            if line is not None:
                self.messages.append(self._decode(line))
        return code

    def cleanup(self):
        if self.process.poll() is None:
            try:
                self.finish()
            except (OSError, AssertionError, ValueError):
                if self.process.poll() is None:
                    self.process.kill()
                    self.process.wait(timeout=3)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream is not None and not stream.closed:
                stream.close()


class CliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="boardroom-cli-test-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def launch(self, jsonl=True, spawn=False):
        client = CliProcess(self.root, jsonl=jsonl, spawn=spawn)
        self.addCleanup(client.cleanup)
        return client

    def result(self, response):
        self.assertTrue(response["ok"], response.get("error"))
        return response["result"]

    def error(self, response, code):
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], code)

    def test_jsonl_discussion_commands_and_persisted_results(self):
        cli = self.launch()
        cli.send("not-json")
        self.error(cli.wait(lambda item: item.get("type") == "response" and item.get("id") is None), "invalid_json")
        start = len(cli.messages)
        cli.send('{"command":"status"}')
        self.error(cli.wait(lambda item: item.get("type") == "response" and item.get("id") is None, start), "invalid_id")
        self.assertFalse(self.result(cli.request("status", request_id="unique"))["active"])
        self.error(cli.request("status", request_id="unique"), "duplicate_id")
        self.error(cli.request("unknown"), "unknown_command")
        self.error(cli.request("start", {"project": "Test", "unrecognized": True}), "invalid_params")
        self.error(cli.request("message", {"text": "Not"}), "no_session")
        self.error(cli.request("participants", {"participants": [
            {"name": "Sen", "role": "Test", "provider": "openrouter", "model": "demo/a:free"}
        ]}), "invalid_participants")
        self.error(cli.request("start", {"project": "Test", "mode": "paid"}), "paid_disabled")
        self.error(cli.request("start", {"project": "Test", "rounds": 0}), "invalid_params")
        selection = self.result(cli.request("participants", {
            "participants": [{"name": "Mimar", "role": "Mimari", "provider": "openrouter", "model": "demo/a:free"}],
            "chair": {"provider": "openrouter", "model": "demo/chair:free"},
        }))
        self.assertEqual(selection["chair"]["model"], "demo/chair:free")
        session_id = self.result(cli.request("start", {"project": "Türkçe kayıt", "rounds": 2}))["session_id"]
        cli.event("round_paused", session_id, lambda data: data["round"] == 1)
        self.error(cli.request("start", {"project": "Çakışan oturum"}), "session_busy")
        self.error(cli.request("approve"), "invalid_state")
        self.assertTrue(self.result(cli.request("status"))["is_paused"])
        self.assertTrue(self.result(cli.request("message", {"text": "Kayıt nasıl saklanacak?", "kind": "question"}))["accepted"])
        cli.event("message", session_id, lambda data: data.get("user_question_id") == "Q1")
        self.result(cli.request("continue"))
        cli.event("round_paused", session_id, lambda data: data["round"] == 2)
        self.error(cli.request("continue"), "invalid_state")
        self.assertEqual(self.result(cli.request("status"))["state"]["questions"][0]["status"], "answered")
        self.result(cli.request("approve", {"format_note": "Kısa tut"}))
        cli.event("finished", session_id)
        cli.event("session_ended", session_id, lambda data: data["status"] == "completed")
        cli.event("worker_finished", session_id)
        self.error(cli.request("stop"), "invalid_state")
        exported = self.result(cli.request("export"))["content"]
        self.assertEqual(exported["status"], "completed")
        self.assertTrue(exported["plan_approved"])
        self.assertEqual(exported["plan_format_note"], "Kısa tut")
        self.assertEqual(len(exported["api_calls"]), 3)
        saved = json.loads((cli.sessions / session_id / "transcript.json").read_text(encoding="utf-8"))
        self.assertEqual(exported["transcript"], saved["transcript"])
        self.assertEqual(exported["summary"], saved["summary"])
        self.assertTrue((cli.sessions / session_id / "ozet.md").is_file())
        self.assertIn("SQLite", self.result(cli.request("export", {"format": "md"}))["content"])
        self.assertEqual(self.result(cli.request("history"))["sessions"][0]["session_id"], session_id)
        self.result(cli.request("shutdown"))
        self.assertEqual(cli.finish(), 0)
        events = [item for item in cli.messages if item["type"] == "event"]
        self.assertEqual([item["sequence"] for item in events], list(range(1, len(events) + 1)))
        self.assertIn("fake provider diagnostic", "".join(cli.diagnostics))
        self.assertIn("fake child diagnostic", "".join(cli.diagnostics))
        self.assertNotIn("offline-free-key", json.dumps(cli.messages, ensure_ascii=False))

    def test_stop_and_shutdown_stop_active_worker(self):
        cli = self.launch()
        params = {"project": "Durdurma", "participants": [
            {"name": "Mimar", "role": "Test", "provider": "openrouter", "model": "demo/slow:free"}
        ]}
        session_id = self.result(cli.request("start", params))["session_id"]
        cli.event("routing", session_id, lambda data: data["event"] == "attempt")
        self.result(cli.request("stop"))
        cli.event("session_ended", session_id, lambda data: data["status"] == "stopped")
        cli.event("worker_finished", session_id)
        self.assertEqual(self.result(cli.request("export"))["content"]["status"], "stopped")
        session_id2 = self.result(cli.request("start", params))["session_id"]
        self.assertNotEqual(session_id, session_id2)
        cli.event("routing", session_id2, lambda data: data["event"] == "attempt")
        self.result(cli.request("shutdown"))
        cli.event("session_ended", session_id2, lambda data: data["status"] == "stopped")
        self.assertEqual(cli.finish(), 0)
        saved = json.loads((cli.sessions / session_id2 / "transcript.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "stopped")

    def test_input_eof_stops_active_worker(self):
        cli = self.launch()
        session_id = self.result(cli.request("start", {"project": "EOF", "participants": [
            {"name": "Mimar", "role": "Test", "provider": "openrouter", "model": "demo/slow:free"}
        ]}))["session_id"]
        cli.event("routing", session_id, lambda data: data["event"] == "attempt")
        cli.process.stdin.close()
        cli.event("session_ended", session_id, lambda data: data["status"] == "stopped")
        self.assertEqual(cli.finish(), 0)
        self.assertEqual(json.loads((cli.sessions / session_id / "transcript.json").read_text(encoding="utf-8"))["status"], "stopped")

    def test_paid_permission_and_extra_round(self):
        cli = self.launch()
        params = {"project": "Ücretli sahte oturum", "rounds": 1, "mode": "paid",
                  "participants": [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-role"}],
                  "chair": {"provider": "openai", "model": "fake-chair"}}
        self.error(cli.request("start", params), "paid_disabled")
        self.error(cli.request("start", {**params, "allow_paid": "yes"}), "invalid_params")
        session_id = self.result(cli.request("start", {**params, "allow_paid": True}))["session_id"]
        cli.event("round_paused", session_id, lambda data: data["round"] == 1)
        self.result(cli.request("message", {"kind": "question", "text": "Kayıt nasıl saklanacak?"}))
        self.result(cli.request("message", {"kind": "question", "text": "Arşiv nasıl korunacak?"}))
        self.error(cli.request("approve", {"allow_unanswered_questions": True}), "pending_messages")
        self.result(cli.request("extra_round", {"participants": ["Mimar"], "instruction": "Soruyu yanıtla."}))
        cli.event("round_paused", session_id, lambda data: data["round"] == 2)
        self.error(cli.request("approve"), "unanswered_questions")
        self.result(cli.request("approve", {"allow_unanswered_questions": True}))
        cli.event("session_ended", session_id, lambda data: data["status"] == "completed")
        result = self.result(cli.request("export"))["content"]
        self.assertEqual(result["usage_mode"], "paid")
        self.assertTrue(result["plan_approved"])
        self.assertEqual(len(result["round_extensions"]), 1)
        self.assertNotIn("offline-paid-key", json.dumps(cli.messages, ensure_ascii=False))
        self.result(cli.request("shutdown"))
        self.assertEqual(cli.finish(), 0)

    def test_spawn_transport_keeps_protocol_stdout_clean(self):
        cli = self.launch(spawn=True)
        session_id = self.result(cli.request("start", {"project": "Alt süreç", "rounds": 1}))["session_id"]
        cli.event("round_paused", session_id, lambda data: data["round"] == 1)
        self.result(cli.request("approve"))
        cli.event("session_ended", session_id, lambda data: data["status"] == "completed")
        self.assertEqual(len(self.result(cli.request("export"))["content"]["api_calls"]), 2)
        self.result(cli.request("shutdown"))
        self.assertEqual(cli.finish(), 0)
        self.assertIn("fake transport child diagnostic", "".join(cli.diagnostics))

    def test_interactive_terminal_uses_same_handlers(self):
        cli = self.launch(jsonl=False)
        cli.send('start {"project":"Terminal oturumu","rounds":1}')
        cli.wait(lambda line: "[Olay round_paused]" in line)
        cli.send("approve Kısa tut")
        cli.wait(lambda line: "[Olay session_ended]" in line and "completed" in line)
        cli.send("export md")
        cli.wait(lambda line: "SQLite" in line and "Kullan" not in line, start=len(cli.messages))
        cli.send("shutdown")
        cli.wait(lambda line: "[Yanıt terminal-4]" in line)
        self.assertEqual(cli.finish(), 0)
        saved = json.loads(next(cli.sessions.glob("*/transcript.json")).read_text(encoding="utf-8"))
        self.assertTrue(saved["plan_approved"])
        self.assertEqual(saved["project"], "Terminal oturumu")

    def test_external_chair_uses_existing_jsonl_session_and_preserves_plan_controls(self):
        cli = self.launch()
        chair = {"kind": "external", "agent": "codex"}
        for invalid in ({"kind": "external"}, {"kind": "external", "agent": "unknown"},
                        {**chair, "provider": "openrouter"}):
            self.error(cli.request("participants", {"chair": invalid}), "invalid_params")
        self.assertEqual(self.result(cli.request("participants", {"chair": chair}))["chair"], chair)
        session = self.result(cli.request("start", {"project": "Yerel kayıt", "rounds": 2}))
        session_id = session["session_id"]
        self.assertEqual(session["chair"], chair)
        cli.event("round_paused", session_id, lambda data: data["round"] == 1)
        self.assertEqual(self.result(cli.request("participants"))["chair"], chair)
        self.error(cli.request("approve"), "invalid_state")
        self.error(cli.request("submit_chair_plan", {"session_id": session_id,
                                                    "chair_request_id": "early", "text": "Plan"}), "invalid_state")
        question = "Kayıt nasıl saklanacak?"
        self.result(cli.request("message", {"text": question, "kind": "question"}))
        self.result(cli.request("continue"))
        cli.event("round_paused", session_id, lambda data: data["round"] == 2)
        status = self.result(cli.request("status"))
        self.assertEqual(status["state"]["questions"][0]["status"], "answered")
        self.assertIsNone(status["pending_chair_request"])
        self.assertFalse(any(item.get("event") == "chair_requested" for item in cli.messages))
        self.result(cli.request("approve"))
        request = cli.event("chair_requested", session_id)["data"]
        self.assertEqual(request["agent"], "codex")
        self.assertIn(question, request["prompt"])
        self.assertTrue(request["prompt_digest"])
        status = self.result(cli.request("status"))
        self.assertEqual(status["state"]["status"], "awaiting_external_chair")
        self.assertEqual(status["pending_chair_request"], request)
        self.assertTrue(status["state"]["plan_approved"])
        self.assertEqual(len(status["state"]["api_calls"]), 2)
        recorded = json.loads((cli.sessions / session_id / "transcript.json").read_text(encoding="utf-8"))
        self.assertNotIn("prompt", recorded["external_chair"])
        self.assertEqual(recorded["external_chair"]["chair_request_id"], request["chair_request_id"])
        self.assertNotIn("pending_chair_request", recorded)
        self.error(cli.request("message", {"text": "Plan sırasında yeni talimat"}), "invalid_state")
        self.error(cli.request("start", {"project": "Başka oturum"}), "session_busy")
        params = {"session_id": session_id, "chair_request_id": request["chair_request_id"],
                  "prompt_digest": request["prompt_digest"], "text": "## Kullan\nYerel SQLite kullanın."}
        self.error(cli.request("submit_chair_plan", {**params, "session_id": "foreign"}), "session_mismatch")
        self.error(cli.request("submit_chair_plan", {**params, "chair_request_id": "old"}), "invalid_chair_request")
        self.error(cli.request("submit_chair_plan", {**params, "prompt_digest": "wrong"}), "invalid_chair_request")
        for invalid in ("", "   ", "```python\nprint(42)\n```",
                        "---PLAN-KONTROL---\nKAPSAM: K0 | TAMAM", "---META---\nKARAR: Özet"):
            with self.subTest(invalid=invalid):
                self.error(cli.request("submit_chair_plan", {**params, "text": invalid}), "invalid_plan")
                self.assertEqual(self.result(cli.request("status"))["pending_chair_request"], request)
        plan = ("## Kullan\nYerel SQLite kullanın.\n## Yap\n1. Kaydı yazın.\n"
                "## Yapma\nSunucu eklemeyin.\n## Doğrula\nKaydı okuyun.\n"
                "```python\nprint('SILINECEK')\n```\n---PLAN-KONTROL---\nGEÇERSİZ SATIR")
        self.result(cli.request("submit_chair_plan", {**params, "text": plan}))
        cli.event("finished", session_id)
        cli.event("session_ended", session_id, lambda data: data["status"] == "completed")
        cli.event("worker_finished", session_id)
        self.error(cli.request("submit_chair_plan", params), "invalid_state")
        exported = self.result(cli.request("export"))["content"]
        self.assertEqual(exported["chair"], chair)
        self.assertEqual(exported["external_chair"]["status"], "completed")
        self.assertEqual(len(exported["api_calls"]), 2)
        self.assertNotIn("demo/chair:free", [call["actual_model"] for call in exported["api_calls"]])
        self.assertEqual(len([e for e in exported["routing_events"] if e["purpose"] == "summary"]), 0)
        self.assertIn("Yerel SQLite kullanın.", exported["summary"])
        self.assertNotIn("SILINECEK", exported["summary"])
        self.assertNotIn("---PLAN-KONTROL---", exported["summary"])
        self.assertTrue(exported["plan_review_diagnostics"]["block_found"])
        self.assertIn("Harici başkan", exported["summary_source"])
        self.assertIn("Harici abonelik", self.result(cli.request("export", {"format": "md"}))["content"])
        saved = json.loads((cli.sessions / session_id / "transcript.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["summary"], exported["summary"])
        self.assertEqual(saved["external_chair"], exported["external_chair"])
        self.assertIsNone(self.result(cli.request("status"))["pending_chair_request"])
        self.assertTrue((cli.sessions / session_id / "ozet.md").is_file())
        self.result(cli.request("shutdown"))
        self.assertEqual(cli.finish(), 0)
        events = [item for item in cli.messages if item.get("type") == "event"]
        self.assertEqual([item["sequence"] for item in events], list(range(1, len(events) + 1)))
        self.assertEqual(sum(item.get("event") == "chair_requested" for item in events), 1)
        self.assertNotIn("offline-free-key", json.dumps(cli.messages, ensure_ascii=False))

    def test_external_chair_stop_shutdown_and_eof_do_not_wait_for_agent(self):
        for closing in ("stop", "shutdown", "eof"):
            with self.subTest(closing=closing):
                cli = self.launch()
                session_id = self.result(cli.request("start", {
                    "project": "Bekleyen dış başkan", "rounds": 1,
                    "chair": {"kind": "external", "agent": "antigravity"},
                }))["session_id"]
                cli.event("round_paused", session_id)
                self.result(cli.request("approve"))
                request = cli.event("chair_requested", session_id)["data"]
                if closing == "eof":
                    cli.process.stdin.close()
                else:
                    self.result(cli.request(closing))
                cli.event("session_ended", session_id, lambda data: data["status"] == "stopped")
                cli.event("worker_finished", session_id)
                if closing == "stop":
                    self.assertIsNone(cli.process.poll())
                    self.error(cli.request("submit_chair_plan", {
                        "session_id": session_id, "chair_request_id": request["chair_request_id"], "text": "Geç yanıt",
                    }), "invalid_state")
                    self.assertEqual(self.result(cli.request("export"))["content"]["status"], "stopped")
                    self.assertIsNone(self.result(cli.request("status"))["pending_chair_request"])
                    self.result(cli.request("shutdown"))
                self.assertEqual(cli.finish(), 0)
                saved = json.loads((cli.sessions / session_id / "transcript.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["status"], "stopped")
                self.assertEqual(saved["external_chair"]["status"], "stopped")
                self.assertFalse(saved["summary"])
                self.assertEqual(len(saved["api_calls"]), 1)
                self.assertFalse((cli.sessions / session_id / "ozet.md").exists())
                self.assertTrue((cli.sessions / session_id / "oturum_raporu.md").is_file())

    def test_external_chair_preserves_paid_validation_and_old_api_chair(self):
        cli = self.launch()
        external = {"kind": "external", "agent": "antigravity"}
        params = {"project": "Ücretli katılımcı", "rounds": 1, "mode": "paid",
                  "participants": [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-role"}],
                  "chair": external}
        self.error(cli.request("start", params), "paid_disabled")
        # The configured API chair uses OpenRouter, for which the fake paid profile has no key.
        # An external chair must not force that unused API route to be validated.
        session_id = self.result(cli.request("start", {**params, "allow_paid": True}))["session_id"]
        cli.event("round_paused", session_id)
        self.result(cli.request("approve"))
        request = cli.event("chair_requested", session_id)["data"]
        self.result(cli.request("submit_chair_plan", {"session_id": session_id,
                    "chair_request_id": request["chair_request_id"], "text": "Yerel kayıt kullanın."}))
        cli.event("worker_finished", session_id)
        state = self.result(cli.request("export"))["content"]
        self.assertEqual(state["status"], "completed")
        self.assertEqual(len(state["api_calls"]), 1)
        self.assertEqual(state["api_calls"][0]["provider"], "openai")
        api = {"provider": "openrouter", "model": "demo/chair:free"}
        self.assertEqual(self.result(cli.request("participants", {"chair": api}))["chair"], api)
        api_id = self.result(cli.request("start", {"project": "Normal API başkanı", "rounds": 1}))["session_id"]
        cli.event("round_paused", api_id)
        self.result(cli.request("approve"))
        cli.event("worker_finished", api_id)
        state = self.result(cli.request("export"))["content"]
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["chair"], api)
        self.assertEqual(len(state["api_calls"]), 2)
        self.assertEqual(state["api_calls"][-1]["actual_model"], "demo/chair:free")
        self.result(cli.request("shutdown"))
        self.assertEqual(cli.finish(), 0)

    def test_external_chair_interactive_terminal_uses_same_submit_handler(self):
        cli = self.launch(jsonl=False)
        cli.send('start {"project":"Terminal dış başkan","rounds":1,"chair":{"kind":"external","agent":"codex"}}')
        session_line = cli.wait(lambda line: '"session_id":' in line)
        session_id = json.loads("{" + session_line.strip().rstrip(",") + "}")["session_id"]
        cli.wait(lambda line: "[Olay round_paused]" in line)
        cli.send("approve")
        event_line = cli.wait(lambda line: "[Olay chair_requested]" in line)
        request_id = event_line.split("chair_request_id=", 1)[1].split(")", 1)[0]
        self.assertNotIn("PLAN-KONTROL", event_line)
        cli.send("submit_chair_plan " + json.dumps({
            "session_id": session_id, "chair_request_id": request_id, "text": "Yerel SQLite kaydı kullanın.",
        }, ensure_ascii=False))
        cli.wait(lambda line: "[Olay session_ended]" in line and "completed" in line)
        cli.send("shutdown")
        cli.wait(lambda line: "[Yanıt terminal-4]" in line)
        self.assertEqual(cli.finish(), 0)
        state = json.loads((cli.sessions / session_id / "transcript.json").read_text(encoding="utf-8"))
        self.assertIn("Yerel SQLite kaydı kullanın.", state["summary"])
        self.assertEqual(len(state["api_calls"]), 1)

    def test_external_participant_jsonl_mixed_and_all_external_sessions(self):
        cli = self.launch()
        initial_status = self.result(cli.request("status"))
        self.assertIsNone(initial_status["pending_chair_request"])
        self.assertIsNone(initial_status["pending_participant_request"])

        for invalid in (
            [{"name": "E", "role": "R", "kind": "external"}],
            [{"name": "E", "role": "R", "kind": "external", "agent": "unknown"}],
            [{"name": "E", "role": "R", "kind": "external", "agent": "codex", "provider": "openrouter"}],
        ):
            self.error(cli.request("participants", {"participants": invalid}), "invalid_params")

        mixed = [
            {"name": "Mimar", "role": "Mimari", "provider": "openrouter", "model": "demo/a:free"},
            {
                "name": "Eleştirmen",
                "role": "Risk",
                "kind": "external",
                "agent": "codex",
                "model": "gpt-6.2-astra",
                "reasoning_effort": "high",
            },
        ]
        session = self.result(cli.request("start", {
            "project": "Hibrit kurul testi",
            "participants": mixed,
            "chair": {"kind": "external", "agent": "antigravity"},
            "rounds": 1,
        }))
        session_id = session["session_id"]
        req = cli.event("participant_requested", session_id)["data"]
        self.assertEqual(req["speaker"], "Eleştirmen")
        self.assertEqual(req["agent"], "codex")
        self.assertEqual(req["round"], 1)
        self.assertIn("İlk görüş.", req["prompt"])

        status = self.result(cli.request("status"))
        self.assertEqual(status["state"]["status"], "awaiting_external_participant")
        self.assertEqual(status["pending_participant_request"], req)

        base = {
            "session_id": session_id,
            "participant_request_id": req["participant_request_id"],
            "prompt_digest": req["prompt_digest"],
            "text": "Harici elestiri metni.\n---META---\nGÖRÜŞ: Depolama | SQLite | Uygun",
            "model": "gpt-6.2-astra",
            "reasoning_effort": "high",
        }
        self.error(cli.request("submit_participant_response", {**base, "session_id": "foreign"}), "session_mismatch")
        self.error(cli.request("submit_participant_response", {**base, "participant_request_id": "stale", "text": ""}),
                   "invalid_participant_request")
        self.error(cli.request("submit_participant_response", {**base, "participant_request_id": "stale", "text": None}),
                   "invalid_participant_request")
        self.error(cli.request("submit_participant_response", {**base, "text": None}), "invalid_params")
        self.error(cli.request("submit_participant_response", {**base, "prompt_digest": "wrong", "text": ""}),
                   "invalid_participant_request")
        for bad_text, code in (
            ("", "empty_response"),
            ("---META---\nKARAR: X", "meta_only"),
            ("```python\n---META---\nKARAR: X\n```", "empty_response"),
        ):
            self.error(cli.request("submit_participant_response", {**base, "text": bad_text}), code)
        self.error(cli.request("submit_participant_response", {**base, "model": "other-model"}), "identity_mismatch")

        # Retrying with SAME participant_request_id (and new JSONL command id) succeeds!
        self.result(cli.request("submit_participant_response", base))
        cli.event("round_paused", session_id, lambda data: data["round"] == 1)
        self.error(cli.request("submit_participant_response", base), "invalid_state")

        self.result(cli.request("approve"))
        chair_req = cli.event("chair_requested", session_id)["data"]
        self.assertIn("Harici elestiri metni.", chair_req["prompt"])
        self.result(cli.request("submit_chair_plan", {
            "session_id": session_id,
            "chair_request_id": chair_req["chair_request_id"],
            "text": "Yerel SQLite kullanın.",
        }))
        cli.event("session_ended", session_id, lambda data: data["status"] == "completed")
        cli.event("worker_finished", session_id)
        exported = self.result(cli.request("export"))["content"]
        self.assertEqual(len(exported["api_calls"]), 1)
        self.assertIn("Harici katılımcılar", self.result(cli.request("export", {"format": "md"}))["content"])

        # All-external session with paid mode & paid_enabled=False (0 API routes!) completes with 0 API calls.
        all_ext = [
            {"name": "CodexÜye", "role": "Eleştirmen", "kind": "external", "agent": "codex"},
            {"name": "AgyÜye", "role": "Mimar", "kind": "external", "agent": "antigravity"},
        ]
        s2 = self.result(cli.request("start", {
            "project": "Tam harici oturum",
            "participants": all_ext,
            "chair": {"kind": "external", "agent": "codex"},
            "rounds": 1,
            "mode": "paid",
            "allow_paid": False,
        }))["session_id"]
        r1 = cli.event("participant_requested", s2)["data"]
        self.result(cli.request("submit_participant_response", {
            "session_id": s2, "participant_request_id": r1["participant_request_id"],
            "text": "Ilk harici gorus.\n---META---\nGÖRÜŞ: Mimari | Sade | Net",
            "model": "gpt-6.2-astra", "reasoning_effort": "high",
        }))
        r2 = cli.event("participant_requested", s2, lambda d: d["speaker"] == "AgyÜye")["data"]
        self.error(cli.request("submit_participant_response", {
            "session_id": s2, "participant_request_id": r1["participant_request_id"],
            "text": "Eski istek kimligi",
        }), "invalid_participant_request")
        self.result(cli.request("submit_participant_response", {
            "session_id": s2, "participant_request_id": r2["participant_request_id"],
            "text": "Ikinci harici gorus.\n---META---\nGÖRÜŞ: Mimari | Sade | Hizli",
        }))
        cli.event("round_paused", s2)
        self.result(cli.request("approve"))
        c2 = cli.event("chair_requested", s2)["data"]
        self.result(cli.request("submit_chair_plan", {
            "session_id": s2, "chair_request_id": c2["chair_request_id"], "text": "Sade tasarım uygulayın.",
        }))
        cli.event("session_ended", s2, lambda data: data["status"] == "completed")
        cli.event("worker_finished", s2)
        exp2 = self.result(cli.request("export"))["content"]
        self.assertEqual(exp2["api_calls"], [])
        self.assertEqual(len(exp2["transcript"]), 2)
        self.result(cli.request("shutdown"))
        self.assertEqual(cli.finish(), 0)
        self.assertNotIn("offline-free-key", json.dumps(cli.messages, ensure_ascii=False))

    def test_external_participant_with_api_chair_stop_shutdown_and_eof(self):
        for closing in ("stop", "shutdown", "eof"):
            with self.subTest(closing=closing):
                cli = self.launch()
                session_id = self.result(cli.request("start", {
                    "project": "API baskan + harici katilimci kapanis",
                    "rounds": 1,
                    "participants": [{"name": "Eleştirmen", "role": "Risk", "kind": "external", "agent": "codex"}],
                    "chair": {"provider": "openrouter", "model": "demo/chair:free"},
                }))["session_id"]
                req = cli.event("participant_requested", session_id)["data"]
                if closing == "eof":
                    cli.process.stdin.close()
                else:
                    self.result(cli.request(closing))
                cli.event("session_ended", session_id, lambda data: data["status"] == "stopped")
                cli.event("worker_finished", session_id)
                if closing == "stop":
                    self.assertIsNone(cli.process.poll())
                    self.error(cli.request("submit_participant_response", {
                        "session_id": "foreign-session",
                        "participant_request_id": req["participant_request_id"],
                        "text": "Yabanci oturum",
                    }), "session_mismatch")
                    self.error(cli.request("submit_participant_response", {
                        "session_id": session_id,
                        "participant_request_id": req["participant_request_id"],
                        "text": "Gec yanit",
                    }), "invalid_state")
                    self.assertIsNone(self.result(cli.request("status"))["pending_participant_request"])
                    self.result(cli.request("shutdown"))
                self.assertEqual(cli.finish(), 0)
                saved = json.loads((cli.sessions / session_id / "transcript.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["status"], "stopped")
                self.assertEqual(saved["external_participant"]["status"], "stopped")
                self.assertEqual(saved["api_calls"], [])
                self.assertTrue((cli.sessions / session_id / "oturum_raporu.md").is_file())

    def test_external_participant_interactive_terminal_output_and_submit(self):
        cli = self.launch(jsonl=False)
        cli.send("start " + json.dumps({
            "project": "Terminal harici katilimci",
            "rounds": 1,
            "participants": [{"name": "Eleştirmen", "role": "Risk", "kind": "external", "agent": "codex"}],
            "chair": {"kind": "external", "agent": "antigravity"},
        }, ensure_ascii=False))
        session_line = cli.wait(lambda line: '"session_id":' in line)
        session_id = json.loads("{" + session_line.strip().rstrip(",") + "}")["session_id"]
        event_line = cli.wait(lambda line: "[Olay participant_requested]" in line)
        request_id = event_line.split("participant_request_id=", 1)[1].split(")", 1)[0]
        cli.send("submit_participant_response " + json.dumps({
            "session_id": session_id,
            "participant_request_id": request_id,
            "text": "Terminalden harici gorus.\n---META---\nGÖRÜŞ: Test | OK | Net",
            "model": "gpt-6.2-astra",
        }, ensure_ascii=False))
        cli.wait(lambda line: "[Olay round_paused]" in line)
        cli.send("shutdown")
        cli.wait(lambda line: "[Yanıt terminal-3]" in line)
        self.assertEqual(cli.finish(), 0)
        saved = json.loads((cli.sessions / session_id / "transcript.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["transcript"][0]["speaker"], "Eleştirmen")
        self.assertEqual(saved["transcript"][0]["model"], "gpt-6.2-astra")


if __name__ == "__main__":
    unittest.main()
