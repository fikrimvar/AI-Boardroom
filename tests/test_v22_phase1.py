"""Offline contracts for the shared v2.2 session engine and controller."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from ai_boardroom.cli_session import CliSession, CommandError
from ai_boardroom.config import DEFAULT_CONFIG, DEFAULT_ROUTING
from ai_boardroom.orchestrator import (
    DiscussionEngine, is_external_participant, is_cli_agent_participant, is_managed_agent,
)
from ai_boardroom.readable_report import build_readable_markdown, build_readable_html
from ai_boardroom.session_log import build_api_html, read_session_state
from ai_boardroom.session_service import (
    SessionLock, SessionLockError, build_coding_handoff, can_resume_session,
    load_local_agent_sessions, save_local_agent_session, sanitize_state_for_export,
    prepare_resumed_engine,
)


CHAIR = {"kind": "cli_agent", "agent": "antigravity", "model": "test-chair", "reasoning_effort": "high"}
PERSON = {"kind": "cli_agent", "agent": "codex", "model": "test-member", "reasoning_effort": "medium",
          "name": "Mimar", "role": "Uygulama"}
EXTERNAL = {"kind": "external", "agent": "codex", "name": "İnceleyen", "role": "Risk"}
PLAN = "## Kullan\nYerel dosya kullanın.\n## Yap\n1. Kaydı oluşturun.\n## Yapma\nSunucu eklemeyin.\n## Doğrula\nKaydı okuyun."
RESPONSE = "Yerel dosya uygun.\n---META---\nKARAR: Yerel dosya\nGÖRÜŞ: Depolama | Yerel dosya | Sade"
RAW_CALL = DiscussionEngine._raw_call


class PhaseOneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg = deepcopy(DEFAULT_CONFIG)
        self.cfg["routing"] = {**DEFAULT_ROUTING, "automatic_fallback": True, "free_catalog_fallback": True}
        self.published = []
        self.cli = CliSession(self.published.append, config_loader=lambda: self.cfg, sessions_dir=self.root)
        self.addCleanup(self.cli.close)
        guard = patch.object(DiscussionEngine, "_raw_call", side_effect=AssertionError("Network forbidden"))
        guard.start()
        self.addCleanup(guard.stop)

    def wait_status(self, status):
        deadline = time.monotonic() + 5
        paused_states = {"paused", "round_incomplete", "awaiting_plan"}
        while time.monotonic() < deadline:
            snapshot = self.cli.status()
            if snapshot["state"] and snapshot["state"]["status"] == status:
                if status not in paused_states or snapshot["is_paused"]:
                    return snapshot
            time.sleep(0.01)
        self.fail(f"Beklenen durum alınamadı: {status}")

    def wait_finished(self):
        self.cli.worker.join(5)
        self.assertFalse(self.cli.worker.is_alive())
        return self.cli.status()["state"]

    def start(self, participants=None):
        return self.cli.start(project="Yerel kayıt tasarımı", participants=participants or [PERSON],
                              chair=CHAIR, rounds=1, mode="paid")

    def participant(self, request, text=RESPONSE):
        return self.cli.submit_participant_response(
            self.cli.session_id, request["participant_request_id"], text,
            prompt_digest=request["prompt_digest"], model=request["declared_model"],
            reasoning_effort=request["declared_reasoning_effort"])

    def chair(self, request, text=PLAN):
        return self.cli.submit_chair_plan(
            self.cli.session_id, request["chair_request_id"], text, prompt_digest=request["prompt_digest"],
            model=request["declared_model"], reasoning_effort=request["declared_reasoning_effort"])

    def test_definitions_and_no_api_routes(self):
        self.assertTrue(is_external_participant(EXTERNAL))
        self.assertFalse(is_external_participant(PERSON))
        self.assertTrue(is_cli_agent_participant(PERSON))
        self.assertTrue(is_managed_agent(EXTERNAL))
        for invalid in ({**PERSON, "model": ""}, {**PERSON, "reasoning_effort": None},
                        {**PERSON, "provider": None}, {**PERSON, "model": "x" * 161}):
            with self.assertRaises(CommandError):
                self.cli.participants(participants=[invalid])
        external_chair = {**CHAIR, "kind": "external"}
        self.assertEqual(self.cli.participants(chair=external_chair)["chair"], external_chair)
        self.start()
        self.assertFalse(self.cli.engine.routing_config["automatic_fallback"])
        self.assertFalse(self.cli.engine.routing_config["free_catalog_fallback"])
        self.assertFalse(DEFAULT_ROUTING["automatic_fallback"])
        self.assertFalse(DEFAULT_ROUTING["free_catalog_fallback"])
        request = self.wait_status("awaiting_external_participant")["pending_participant_request"]
        self.assertEqual(request["kind"], "cli_agent")
        self.assertEqual(request["role_session_ref"], "participant-1")
        with self.assertRaises(CommandError) as error:
            self.cli.submit_participant_response(self.cli.session_id, request["participant_request_id"],
                                                 RESPONSE, model="different")
        self.assertEqual(error.exception.code, "identity_mismatch")
        first = self.participant(request)
        self.assertEqual(self.participant(request), first)
        self.wait_status("awaiting_plan")
        self.cli.approve()
        chair = self.wait_status("awaiting_external_chair")["pending_chair_request"]
        self.assertEqual(chair["role_session_ref"], "chair")
        self.assertEqual(chair["declared_reasoning_effort"], "high")
        with self.assertRaises(CommandError) as error:
            self.cli.submit_chair_plan(self.cli.session_id, chair["chair_request_id"], PLAN, model="different")
        self.assertEqual(error.exception.code, "identity_mismatch")
        receipt = self.chair(chair)
        state = self.wait_finished()
        self.assertEqual(self.chair(chair), receipt)
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["api_calls"], [])
        self.assertEqual(len(state["agent_calls"]), 2)
        self.assertTrue(all(call["status"] == "completed" for call in state["agent_calls"]))
        saved = read_session_state(self.cli.engine.session_path)
        self.assertEqual(len(saved["transcript"]), 1)
        self.assertEqual(saved["agent_calls"], state["agent_calls"])
        for report in (build_api_html(saved), build_readable_markdown(saved), build_readable_html(saved)):
            self.assertIn("CLI ajan", report)
        self.assertIn("API maliyetine dahil değildir", build_api_html(saved))

    def test_failure_retry_and_resume_preserve_completed_responses(self):
        self.start([PERSON, EXTERNAL])
        first = self.wait_status("awaiting_external_participant")["pending_participant_request"]
        self.participant(first)
        deadline = time.monotonic() + 5
        second = None
        while time.monotonic() < deadline:
            second = self.cli.status()["pending_participant_request"]
            if second and second["speaker"] == EXTERNAL["name"]:
                break
            time.sleep(0.01)
        self.assertIsNotNone(second)
        self.assertEqual(second["speaker"], EXTERNAL["name"])
        self.cli.fail_participant_request(second["participant_request_id"], "timeout", "Yanıt süresi doldu.",
                                          prompt_digest=second["prompt_digest"], retryable=True)
        state = self.wait_status("round_incomplete")["state"]
        self.assertEqual(state["round_failures"][0]["model"], EXTERNAL["agent"])
        self.assertEqual(state["round_failures"][0]["error_code"], "timeout")
        self.assertEqual(len(self.cli.engine.transcript), 1)
        with self.assertRaises(SessionLockError):
            prepare_resumed_engine(self.cli.session_id, self.cfg, sessions_dir=self.root,
                                   allow_cli_agents=True, allow_external_participants=True)
        self.cli.continue_round()
        retry = self.wait_status("awaiting_external_participant")["pending_participant_request"]
        self.assertEqual(retry["role_session_ref"], second["role_session_ref"])
        self.assertNotEqual(retry["participant_request_id"], second["participant_request_id"])
        self.participant(retry, "Riskler gözden geçirildi.")
        self.wait_status("awaiting_plan")
        self.cli.approve()
        chair = self.wait_status("awaiting_external_chair")["pending_chair_request"]
        self.cli.fail_chair_request(chair["chair_request_id"], "unavailable", "Başkan yanıtlayamadı.")
        self.assertEqual(self.wait_finished()["status"], "summary_failed")
        old_id = self.cli.session_id
        source = self.cli.engine.session_path
        previous = (source / "transcript.json").read_bytes()
        self.assertFalse(can_resume_session(read_session_state(source), allow_external_participants=True))
        result = self.cli.resume(old_id)
        self.assertEqual(result["resumed_from"], old_id)
        self.assertNotEqual(result["session_id"], old_id)
        self.wait_status("awaiting_plan")
        self.assertEqual(self.cli.status()["state"]["chair"], CHAIR)
        self.cli.approve()
        self.chair(self.wait_status("awaiting_external_chair")["pending_chair_request"])
        self.assertEqual(self.wait_finished()["status"], "completed")
        self.assertEqual((source / "transcript.json").read_bytes(), previous)
        self.assertEqual(len(self.cli.engine.transcript), 2)

    def test_mixed_api_and_cli_agents_account_separately(self):
        calls = []

        def runner(**request):
            calls.append(request["model"])
            return {"text": "API görüşü.", "actual_model": request["model"], "cost": 0.01,
                    "prompt_tokens": 3, "completion_tokens": 2, "finish_reason": "stop"}

        self.cfg["paid_api_keys"] = {"openai": "dummy-api-key"}
        self.cfg["routing"].update(paid_interval_seconds=0, paid_plan_only=False)
        self.cli.engine_kwargs["request_runner"] = runner
        api = {"name": "API üyesi", "role": "Değerlendirme", "provider": "openai", "model": "dummy-api-model"}
        with patch.object(DiscussionEngine, "_raw_call", RAW_CALL):
            self.cli.start(project="Karma kurul", participants=[api, PERSON], chair=CHAIR,
                           rounds=1, mode="paid", allow_paid=True, allow_fallback=False)
            request = self.wait_status("awaiting_external_participant")["pending_participant_request"]
            self.participant(request)
            self.wait_status("awaiting_plan")
            self.cli.approve()
            self.chair(self.wait_status("awaiting_external_chair")["pending_chair_request"])
            state = self.wait_finished()
        self.assertEqual(calls, ["dummy-api-model"])
        self.assertEqual(len(state["api_calls"]), 1)
        self.assertEqual(len(state["agent_calls"]), 2)
        self.assertEqual(state["api_calls"][0]["cost"], 0.01)
        self.assertIn("0.01000000", build_api_html(state))

    def test_revision_handoff_local_storage_and_privacy(self):
        self.start()
        self.participant(self.wait_status("awaiting_external_participant")["pending_participant_request"])
        self.wait_status("awaiting_plan")
        self.cli.approve()
        self.chair(self.wait_status("awaiting_external_chair")["pending_chair_request"])
        state = self.wait_finished()
        source = self.cli.engine.session_path
        old_id = source.name
        original = (source / "transcript.json").read_bytes()
        local = {"thread_id": "dummy-private-thread", "conversation_id": "dummy-private-conversation"}
        save_local_agent_session(source, "participant-1", local)
        self.assertEqual(load_local_agent_sessions(source)["participant-1"], local)
        handoff = self.cli.plan_decision("handoff", target_agent="codex", workspace_path="C:/Users/example/private")
        self.assertEqual(handoff["plan_digest"], hashlib.sha256(handoff["application_task"].encode()).hexdigest())
        self.assertNotIn("example/private", json.dumps(handoff))
        result = self.cli.plan_decision("revise", revision_note="Kayıt doğrulamasını genişletin.")
        self.assertEqual(result["revised_from"], old_id)
        self.assertEqual(result["plan_version"], 2)
        self.assertEqual(self.cli.engine.previous_summary, state["summary"])
        request = self.wait_status("awaiting_external_participant")["pending_participant_request"]
        self.assertIn("Önceki plan", request["prompt"])
        self.assertEqual(load_local_agent_sessions(self.cli.engine.session_path)["participant-1"], local)
        self.assertEqual((source / "transcript.json").read_bytes(), original)
        exported = self.cli.export()["content"]
        self.assertNotIn("dummy-private", json.dumps(exported))
        redacted = sanitize_state_for_export({"nested": local, "text": "dummy-private-thread C:/Users/example/private"})
        self.assertNotIn("dummy-private", json.dumps(redacted))
        self.assertNotIn("example/private", json.dumps(redacted))

    def test_event_buffer_and_lock(self):
        publish = self.cli._publisher("test")
        for index in range(1100):
            publish("sample", {"index": index})
        result = self.cli.events_since(0)
        self.assertGreater(result["dropped_before_seq"], 0)
        self.assertEqual([event["seq"] for event in result["events"]],
                         list(range(result["dropped_before_seq"] + 1, result["latest_seq"] + 1)))
        self.assertEqual(self.cli.wait_events(result["latest_seq"], timeout=0)["events"], [])
        with SessionLock(self.root):
            with self.assertRaises(SessionLockError):
                with SessionLock(self.root):
                    self.fail("Concurrent lock acquired")
        with SessionLock(self.root):
            pass


if __name__ == "__main__":
    unittest.main()
