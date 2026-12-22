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


if __name__ == "__main__":
    unittest.main()
