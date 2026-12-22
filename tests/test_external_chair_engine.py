"""Offline engine and session_service regression tests for the V2 external chair flow."""
from copy import deepcopy
import hashlib
import json
import logging
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import patch

from ai_boardroom import api_transport, orchestrator, routing
from ai_boardroom.config import DEFAULT_CONFIG, DEFAULT_ROUTING
from ai_boardroom.orchestrator import ChairSubmissionError, DiscussionCallbacks, DiscussionEngine
from ai_boardroom.routing import RequestPacer
from ai_boardroom.session_log import (
    build_api_html,
    build_routing_report,
    extract_application_task,
    extract_plan_review,
    load_history_views,
)
from ai_boardroom.session_service import (
    available_handoff_options,
    can_resume_session,
    create_discussion_engine,
    find_recoverable_session,
    list_sessions,
    output_retry_increases,
    prepare_resumed_engine,
    render_session_export,
    validate_summary_retry,
)


VALID_PLAN = (
    "## Kullan\n"
    "Yerel SQLite veritabani kullanin.\n"
    "## Yap\n"
    "1. Tek dosyada kayit tutun.\n"
    "## Yapma\n"
    "Uzak sunucu eklemeyin.\n"
    "## Doğrula\n"
    "Uygulamayi kapatip acarak kaydi dogrulayin.\n"
    "---PLAN-KONTROL---\n"
    "KAPSAM: K0 | KARŞILANDI | Kullan | Yerel SQLite veritabani kullanin.\n"
)


class ExternalChairEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="boardroom-ext-chair-")
        self.addCleanup(self.temp.cleanup)
        self.sessions_dir = Path(self.temp.name) / "sessions"
        self.sessions_dir.mkdir()
        self.clock = [1000.0]
        self.cfg = deepcopy(DEFAULT_CONFIG)
        self.cfg["routing"] = {
            **deepcopy(DEFAULT_ROUTING),
            "mode": "free",
            "free_interval_seconds": 0,
            "paid_interval_seconds": 0,
            "max_retries": 0,
            "free_fallbacks": [],
            "free_catalog_fallback": False,
            "automatic_fallback": False,
            "backoff_seconds": 0,
        }
        self.cfg["api_keys"]["openrouter"] = "offline-free-key"
        self.cfg["paid_api_keys"] = {p: "" for p in self.cfg["api_keys"]}
        self.cfg["summary_provider"] = "openrouter"
        self.cfg["summary_model"] = "demo/chair:free"
        self.personas = [
            {"name": "Mimar", "role": "Mimari", "provider": "openrouter", "model": "demo/a:free"},
            {"name": "Eleştirmen", "role": "Risk", "provider": "openrouter", "model": "demo/b:free"},
        ]
        self.catalog = {
            "models": [
                {
                    "provider": "openrouter",
                    "id": mid,
                    "name": mid,
                    "tier": "free",
                    "pricing": {"prompt": "0", "completion": "0"},
                }
                for mid in ("demo/a:free", "demo/b:free", "demo/chair:free")
            ]
        }

        # Fail closed if any code path tries to reach real transport, catalog, or quota network endpoints.
        for patcher in (
            patch.object(api_transport, "run_request", side_effect=AssertionError("Network transport forbidden")),
            patch.object(routing, "fetch_catalog", side_effect=AssertionError("Network catalog forbidden")),
            patch.object(routing, "fetch_free_quota", side_effect=AssertionError("Network quota forbidden")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _make_runner(self, calls):
        def runner(**req):
            calls.append(
                {
                    "provider": req["provider"],
                    "model": req["model"],
                    "has_system": req.get("system_prompt") is not None,
                    "prompt": req["prompt"],
                }
            )
            if req.get("system_prompt") is None:
                raise AssertionError("External chair session must never invoke API summary provider")
            if "Adın: Mimar" in req["system_prompt"]:
                text = (
                    "Yerel SQLite kullanalim.\n"
                    "---META---\n"
                    "KARAR: Yerel SQLite kullanimi\n"
                    "DESTEK: D1 | Cevrimdisi uygun\n"
                    "GÖRÜŞ: Depolama | SQLite | Sade"
                )
            else:
                text = (
                    "Katiliyorum.\n"
                    "---META---\n"
                    "DESTEK: D1 | Tek dosya yeterli\n"
                    "GÖRÜŞ: Depolama | SQLite | Guvenilir"
                )
            return {
                "text": text,
                "actual_model": req["model"],
                "prompt_tokens": 100,
                "completion_tokens": 40,
                "cost": 0.0,
                "finish_reason": "stop",
            }

        return runner

    def _make_engine(
        self,
        *,
        project="Cevrimdisi not uygulamasi",
        personas=None,
        rounds=1,
        cfg=None,
        external_chair="codex",
        require_plan_approval=True,
        calls=None,
        callbacks=None,
    ):
        calls = [] if calls is None else calls
        engine = create_discussion_engine(
            project,
            deepcopy(self.personas if personas is None else personas),
            rounds,
            deepcopy(self.cfg if cfg is None else cfg),
            sessions_dir=self.sessions_dir,
            require_plan_approval=require_plan_approval,
            external_chair=external_chair,
            catalog_loader=lambda: self.catalog,
            pacer=RequestPacer(clock=lambda: self.clock[0]),
            request_runner=self._make_runner(calls),
            quota_loader=lambda key: None,
            callbacks=callbacks,
        )

        def advance_wait(seconds, reason=""):
            engine._check_stop()
            self.clock[0] += seconds

        engine._routing_wait = advance_wait
        return engine, calls

    def test_external_chair_validation_and_approval_gate_blocks_chair_before_user_approval(self):
        with self.assertRaises(ValueError):
            DiscussionEngine("Test", self.personas, 1, {"openrouter": "k"}, require_plan_approval=False, external_chair="codex")
        with self.assertRaises(ValueError):
            DiscussionEngine("Test", self.personas, 1, {"openrouter": "k"}, require_plan_approval=True, external_chair="other")
        with self.assertRaises(ValueError):
            create_discussion_engine("Test", self.personas, 1, self.cfg, sessions_dir=self.sessions_dir,
                                     require_plan_approval=False, external_chair="codex")

        # Running external chair without a connected controller callback must fail before any provider call.
        unattached, unattached_calls = self._make_engine(external_chair="codex", callbacks=DiscussionCallbacks())
        with self.assertRaises(RuntimeError):
            unattached.run()
        self.assertEqual(unattached_calls, [])

        paused = threading.Event()
        chair_requests = []
        engine, calls = self._make_engine(
            external_chair="codex",
            callbacks=DiscussionCallbacks(
                on_round_paused=lambda _rnd: paused.set(),
                on_chair_requested=chair_requests.append,
            ),
        )
        worker = threading.Thread(target=engine.run)
        worker.start()
        try:
            self.assertTrue(paused.wait(5), "Engine did not pause at awaiting_plan")
            self.assertEqual(engine.session_status, "awaiting_plan")
            self.assertEqual(chair_requests, [])
            self.assertIsNone(engine.pending_chair_request())
            self.assertEqual(len(calls), 2)
            self.assertTrue(all(call["has_system"] for call in calls))

            # Submitting before approval must fail cleanly.
            with self.assertRaises(ChairSubmissionError) as ctx:
                engine.submit_chair_plan("chair-missing", VALID_PLAN)
            self.assertEqual(ctx.exception.code, "invalid_state")

            # Pending user question blocks approval and prevents external chair request.
            self.assertTrue(engine.submit_user_message("Yedekleme nasil olacak?", question=True))
            self.assertFalse(engine.request_plan())
            self.assertEqual(chair_requests, [])
            self.assertEqual(engine.session_status, "awaiting_plan")
        finally:
            engine.stop()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(engine.session_status, "stopped")
        self.assertEqual(len(calls), 2)

    def test_external_chair_end_to_end_review_filter_checkpoint_and_accounting(self):
        paused = threading.Event()
        chair_ready = threading.Event()
        chair_requests = []
        state_events = []
        finished = []
        ended = []

        def on_chair(payload):
            chair_requests.append(payload)
            chair_ready.set()

        engine, calls = self._make_engine(
            project="Cevrimdisi not uygulamasi\n- Tek kullanici odakli olsun.",
            external_chair="codex",
            callbacks=DiscussionCallbacks(
                on_round_paused=lambda _rnd: paused.set(),
                on_chair_requested=on_chair,
                on_state_changed=state_events.append,
                on_finished=lambda summary, transcript, source: finished.append((summary, len(transcript), source)),
                on_session_ended=ended.append,
            ),
        )
        worker = threading.Thread(target=engine.run)
        worker.start()
        try:
            self.assertTrue(paused.wait(5))
            self.assertTrue(engine.request_plan())
            self.assertTrue(chair_ready.wait(5), "on_chair_requested was not emitted after approval")

            req = chair_requests[0]
            self.assertTrue(req["chair_request_id"].startswith("chair-"))
            self.assertEqual(req["agent"], "codex")
            self.assertEqual(req["prompt_digest"], hashlib.sha256(req["prompt"].encode("utf-8")).hexdigest())
            self.assertIn("Harici başkan olarak mevcut konuşma bağlamını", req["prompt"])

            pending = engine.pending_chair_request()
            self.assertEqual(pending, req)
            pending["prompt"] = "mutated"
            self.assertEqual(engine.pending_chair_request()["prompt"], req["prompt"])

            status_state, status_pending = engine.status_snapshot()
            self.assertEqual(status_state["status"], "awaiting_external_chair")
            self.assertEqual(status_state["chair"], {"kind": "external", "agent": "codex"})
            self.assertIsNone(status_state["summary_provider"])
            self.assertIsNone(status_state["summary_model"])
            self.assertEqual(status_pending["chair_request_id"], req["chair_request_id"])

            # Checkpoint and state_changed must never persist the large prompt text.
            waiting_checkpoint_raw = (engine.session_path / "transcript.json").read_text(encoding="utf-8")
            waiting_checkpoint = json.loads(waiting_checkpoint_raw)
            self.assertEqual(waiting_checkpoint["status"], "awaiting_external_chair")
            self.assertEqual(waiting_checkpoint["external_chair"]["status"], "waiting")
            self.assertNotIn("prompt", waiting_checkpoint["external_chair"])
            self.assertNotIn(req["prompt"], waiting_checkpoint_raw)
            for state in state_events:
                self.assertNotIn("prompt", state.get("external_chair") or {})

            # Raw external plan with fenced code block (plan_only strips it) + K1 mismatch to verify plan_review.
            submitted_text = (
                "## Kullan\n"
                "Yerel SQLite veritabani kullanin.\n"
                "```python\n"
                "SECRET_STRIPPED_CODE = True\n"
                "```\n"
                "## Yap\n"
                "1. Tek dosyada kayit tutun.\n"
                "## Yapma\n"
                "Uzak sunucu eklemeyin.\n"
                "## Doğrula\n"
                "Uygulamayi kapatip acarak kaydi dogrulayin.\n"
                "---PLAN-KONTROL---\n"
                "KAPSAM: K0 | KARŞILANDI | Kullan | Yerel SQLite veritabani kullanin.\n"
                "KAPSAM: K1 | ACIK | Ilk surumde tek kullanici kilidi onaylanmali.\n"
            )
            self.assertTrue(
                engine.submit_chair_plan(req["chair_request_id"], submitted_text, prompt_digest=req["prompt_digest"])
            )
        finally:
            worker.join(5)

        self.assertFalse(worker.is_alive())
        self.assertEqual(engine.session_status, "completed")
        self.assertIsNone(engine.pending_chair_request())
        self.assertEqual(ended, ["completed"])
        self.assertEqual(len(finished), 1)

        summary, transcript_len, source = finished[0]
        self.assertEqual(transcript_len, 2)
        self.assertEqual(source, "Harici başkan · codex (bildirilen kaynak)")
        self.assertNotIn("SECRET_STRIPPED_CODE", summary)
        self.assertIn("Kayıtlardan doğrulanmış uzlaşı: D1.", summary)
        self.assertIn("Kullanıcı kararı bekliyor (K1)", extract_plan_review(summary))
        self.assertIn("Yerel SQLite veritabani kullanin.", extract_application_task(summary))

        # API accounting must cover ONLY participant calls; zero API summary/chair calls.
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(engine.api_calls), 2)
        self.assertFalse(any(call["purpose"] == "summary" for call in engine.api_calls))
        self.assertFalse(any(event.get("purpose") == "summary" for event in engine.routing_events))

        saved_raw = (engine.session_path / "transcript.json").read_text(encoding="utf-8")
        saved = json.loads(saved_raw)
        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["chair"], {"kind": "external", "agent": "codex"})
        self.assertEqual(saved["external_chair"]["status"], "completed")
        self.assertIn("submitted_at", saved["external_chair"])
        self.assertIn("finished_at", saved["external_chair"])
        self.assertNotIn("prompt", saved["external_chair"])
        self.assertNotIn(req["prompt"], saved_raw)
        self.assertTrue(saved["plan_review_diagnostics"]["block_found"])
        self.assertEqual(saved["plan_review_diagnostics"]["checks"]["K0"]["result"], "matched")
        self.assertEqual(saved["plan_review_diagnostics"]["checks"]["K1"]["result"], "decision_pending")

        ozet_md = (engine.session_path / "ozet.md").read_text(encoding="utf-8")
        self.assertIn("Harici başkan · codex (bildirilen kaynak)", ozet_md)
        self.assertIn("Harici abonelik tüketimi ve maliyeti API sayaçlarına dahil değildir.", ozet_md)
        self.assertNotIn("SECRET_STRIPPED_CODE", ozet_md)
        self.assertIn("Harici başkan (bildirilen kaynak: Codex)", build_routing_report(saved))
        self.assertIn("Harici başkan (bildirilen kaynak: Codex)", build_api_html(saved))
        self.assertIn("Harici başkan (bildirilen kaynak: Codex)", render_session_export(engine, fmt="md"))

        views, _ = load_history_views(engine.session_path)
        self.assertIn("Harici başkan (bildirilen kaynak: Codex)", views.overview)
        self.assertIn("Yerel SQLite veritabani kullanin.", views.task)

    def test_invalid_submissions_are_rejected_without_consuming_request_and_duplicate_fails(self):
        paused = threading.Event()
        chair_ready = threading.Event()
        chair_requests = []

        def on_chair(payload):
            chair_requests.append(payload)
            chair_ready.set()

        cfg = deepcopy(self.cfg)
        cfg["discussion_options"] = {"scale": "individual", "code": "short_example", "detail": "auto", "output_limit": 0}
        engine, _ = self._make_engine(
            cfg=cfg,
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_round_paused=lambda _rnd: paused.set(),
                on_chair_requested=on_chair,
            ),
        )
        worker = threading.Thread(target=engine.run)
        worker.start()
        try:
            self.assertTrue(paused.wait(5))
            self.assertTrue(engine.request_plan())
            self.assertTrue(chair_ready.wait(5))
            req = chair_requests[0]
            req_id = req["chair_request_id"]
            digest = req["prompt_digest"]

            # Wrong request id and wrong digest must fail without consuming the open request.
            with self.assertRaises(ChairSubmissionError) as wrong_id:
                engine.submit_chair_plan("chair-wrong", VALID_PLAN, prompt_digest=digest)
            self.assertEqual(wrong_id.exception.code, "invalid_chair_request")

            with self.assertRaises(ChairSubmissionError) as wrong_digest:
                engine.submit_chair_plan(req_id, VALID_PLAN, prompt_digest="0" * 64)
            self.assertEqual(wrong_digest.exception.code, "invalid_chair_request")

            # Empty, non-string, code-only (even under short_example), control-only, and meta-only must fail
            # synchronously while keeping the same chair_request_id active for correction.
            bad_payloads = [
                "",
                "   \n\t  ",
                None,
                "```python\nprint('only code')\n```",
                "---PLAN-KONTROL---\nKAPSAM: K0 | KARŞILANDI | Kullan | x",
                "---META---\nKARAR: Yalnizca meta",
            ]
            for bad in bad_payloads:
                with self.subTest(bad=bad):
                    with self.assertRaises(ChairSubmissionError) as exc:
                        engine.submit_chair_plan(req_id, bad, prompt_digest=digest)
                    self.assertEqual(exc.exception.code, "invalid_plan")
                    self.assertEqual(engine.pending_chair_request()["chair_request_id"], req_id)
                    self.assertEqual(engine.session_status, "awaiting_external_chair")

            # Transient checkpoint failure during submission rolls back to awaiting_external_chair.
            with patch("ai_boardroom.orchestrator.save_transcript_json", side_effect=OSError("disk full")):
                with self.assertRaises(ChairSubmissionError) as save_err:
                    engine.submit_chair_plan(req_id, VALID_PLAN, prompt_digest=digest)
                self.assertEqual(save_err.exception.code, "save_failed")
            self.assertEqual(engine.session_status, "awaiting_external_chair")
            self.assertEqual(engine.pending_chair_request()["chair_request_id"], req_id)

            # Same request_id succeeds once a valid plan is submitted.
            self.assertTrue(engine.submit_chair_plan(req_id, VALID_PLAN, prompt_digest=digest))

            # Duplicate submission with the same id must be rejected.
            with self.assertRaises(ChairSubmissionError) as dup:
                engine.submit_chair_plan(req_id, VALID_PLAN, prompt_digest=digest)
            self.assertEqual(dup.exception.code, "invalid_state")
        finally:
            worker.join(5)

        self.assertFalse(worker.is_alive())
        self.assertEqual(engine.session_status, "completed")
        # Late submission after completion is also rejected.
        with self.assertRaises(ChairSubmissionError) as late:
            engine.submit_chair_plan(req_id, VALID_PLAN, prompt_digest=digest)
        self.assertEqual(late.exception.code, "invalid_state")

    def test_chair_callback_error_and_stop_terminate_waiter_without_leaking_secrets(self):
        primary_secret = "SYNTHETIC_CHAIR_SECRET_9911"
        secondary_secret = "SYNTHETIC_CHAIR_SECONDARY_9922"
        captured_logs = []

        class MemoryHandler(logging.Handler):
            def emit(self, record):
                captured_logs.append(self.format(record))

        handler = MemoryHandler()
        orch_logger = logging.getLogger(orchestrator.__name__)
        orch_logger.addHandler(handler)
        self.addCleanup(orch_logger.removeHandler, handler)

        # Part A: callback failure in on_chair_requested wakes worker, marks failed, leaks no secret.
        paused_a = threading.Event()
        seen_id = []

        def failing_chair_cb(payload):
            seen_id.append(payload["chair_request_id"])
            raise RuntimeError(f"chair callback secret={primary_secret}")

        def failing_err_cb(_name, _exc):
            raise ValueError(f"secondary secret={secondary_secret}")

        engine_a, _ = self._make_engine(
            external_chair="codex",
            callbacks=DiscussionCallbacks(
                on_round_paused=lambda _rnd: paused_a.set(),
                on_chair_requested=failing_chair_cb,
                on_callback_error=failing_err_cb,
            ),
        )
        worker_a = threading.Thread(target=engine_a.run)
        worker_a.start()
        try:
            self.assertTrue(paused_a.wait(5))
            self.assertTrue(engine_a.request_plan())
            worker_a.join(5)
        finally:
            if worker_a.is_alive():
                engine_a.stop()
                worker_a.join(5)

        self.assertFalse(worker_a.is_alive(), "Worker deadlocked after on_chair_requested callback error")
        self.assertEqual(engine_a.session_status, "failed")
        self.assertFalse(engine_a.is_running)
        self.assertIsNone(engine_a.pending_chair_request())
        self.assertIn("on_chair_requested", engine_a.last_error)
        self.assertIn("RuntimeError", engine_a.last_error)
        self.assertFalse((engine_a.session_path / "ozet.md").exists())
        self.assertTrue((engine_a.session_path / "oturum_raporu.md").is_file())

        with self.assertRaises(ChairSubmissionError) as late_a:
            engine_a.submit_chair_plan(seen_id[0], VALID_PLAN)
        self.assertEqual(late_a.exception.code, "invalid_state")

        surfaces = {
            "logs": "\n".join(captured_logs),
            "last_error": engine_a.last_error,
            "callback_errors": json.dumps(engine_a.callback_errors, ensure_ascii=False),
            "transcript.json": (engine_a.session_path / "transcript.json").read_text(encoding="utf-8"),
            "oturum_raporu.md": (engine_a.session_path / "oturum_raporu.md").read_text(encoding="utf-8"),
        }
        for name, content in surfaces.items():
            self.assertNotIn(primary_secret, content, f"Primary secret leaked to {name}")
            self.assertNotIn(secondary_secret, content, f"Secondary secret leaked to {name}")

        # Part B: stop() while awaiting external chair wakes worker cleanly and rejects late submission.
        paused_b = threading.Event()
        chair_ready_b = threading.Event()
        reqs_b = []

        def on_chair_b(payload):
            reqs_b.append(payload)
            chair_ready_b.set()

        engine_b, _ = self._make_engine(
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_round_paused=lambda _rnd: paused_b.set(),
                on_chair_requested=on_chair_b,
            ),
        )
        worker_b = threading.Thread(target=engine_b.run)
        worker_b.start()
        try:
            self.assertTrue(paused_b.wait(5))
            self.assertTrue(engine_b.request_plan())
            self.assertTrue(chair_ready_b.wait(5))
            self.assertTrue(engine_b.stop())
            worker_b.join(5)
        finally:
            if worker_b.is_alive():
                engine_b.stop()
                worker_b.join(5)

        self.assertFalse(worker_b.is_alive())
        self.assertEqual(engine_b.session_status, "stopped")
        self.assertEqual(engine_b.interrupted_stage, "awaiting_external_chair")
        self.assertIsNone(engine_b.pending_chair_request())
        self.assertFalse((engine_b.session_path / "ozet.md").exists())
        self.assertTrue((engine_b.session_path / "oturum_raporu.md").is_file())
        saved_b = json.loads((engine_b.session_path / "transcript.json").read_text(encoding="utf-8"))
        self.assertEqual(saved_b["external_chair"]["status"], "stopped")
        self.assertNotIn("prompt", saved_b["external_chair"])

        with self.assertRaises(ChairSubmissionError) as late_b:
            engine_b.submit_chair_plan(reqs_b[0]["chair_request_id"], VALID_PLAN)
        self.assertEqual(late_b.exception.code, "invalid_state")

    def test_recovery_preserves_external_chair_blocks_gui_default_and_issues_fresh_request(self):
        paused = threading.Event()
        chair_ready = threading.Event()
        old_reqs = []

        def on_chair(payload):
            old_reqs.append(payload)
            chair_ready.set()

        engine, first_calls = self._make_engine(
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_round_paused=lambda _rnd: paused.set(),
                on_chair_requested=on_chair,
            ),
        )
        worker = threading.Thread(target=engine.run)
        worker.start()
        try:
            self.assertTrue(paused.wait(5))
            self.assertTrue(engine.request_plan("Kisa tut"))
            self.assertTrue(chair_ready.wait(5))
            old_req_id = old_reqs[0]["chair_request_id"]
            engine.stop()
            worker.join(5)
        finally:
            if worker.is_alive():
                engine.stop()
                worker.join(5)

        source_name = engine.session_path.name
        saved_state = json.loads((engine.session_path / "transcript.json").read_text(encoding="utf-8"))
        self.assertTrue(DiscussionEngine.can_resume_round(saved_state))
        self.assertTrue(DiscussionEngine.can_resume_round({**saved_state, "status": "awaiting_external_chair"}))
        self.assertFalse(DiscussionEngine.can_resume_round({**saved_state, "status": "awaiting_external_chair", "chair": {"provider": "openrouter", "model": "demo/chair:free"}}))
        self.assertFalse(can_resume_session(saved_state))
        self.assertTrue(can_resume_session(saved_state, allow_external_chair=True))

        sessions = list_sessions(self.sessions_dir)
        self.assertEqual(len(sessions), 1)
        self.assertTrue(sessions[0]["resumable"])
        # GUI default (allow_external_chair=False) must skip external sessions and refuse resume without creating a dir.
        self.assertIsNone(find_recoverable_session(sessions))
        self.assertEqual(find_recoverable_session(sessions, allow_external_chair=True)["name"], source_name)

        dirs_before = {p.name for p in self.sessions_dir.iterdir()}
        resumed_gui, _, gui_issue = prepare_resumed_engine(source_name, self.cfg, sessions_dir=self.sessions_dir)
        self.assertIsNone(resumed_gui)
        self.assertEqual(gui_issue.code, "external_chair")
        self.assertEqual({p.name for p in self.sessions_dir.iterdir()}, dirs_before)

        # Restoring an external-chair checkpoint directly into an API engine must fail.
        api_engine = DiscussionEngine(
            saved_state["project"], saved_state["participants"], saved_state["rounds"],
            {"openrouter": "offline-free-key"}, queue.Queue(),
            summary_provider="openrouter", summary_model="demo/chair:free",
            routing_config=self.cfg["routing"], require_plan_approval=True,
        )
        with self.assertRaises(ValueError):
            api_engine.restore_round(saved_state, source_name)

        # Controller supporting external chair can resume even if cfg has an unrelated API summary_provider.
        resume_cfg = deepcopy(self.cfg)
        resume_cfg["summary_provider"] = "openai"
        resume_cfg["summary_model"] = "not-needed-for-external"
        resumed_calls = []
        resumed_paused = threading.Event()
        resumed_chair_ready = threading.Event()
        new_reqs = []

        def on_resumed_chair(payload):
            new_reqs.append(payload)
            resumed_chair_ready.set()

        resumed, _options, issue = prepare_resumed_engine(
            source_name,
            resume_cfg,
            sessions_dir=self.sessions_dir,
            allow_external_chair=True,
            catalog_loader=lambda: self.catalog,
            pacer=RequestPacer(clock=lambda: self.clock[0]),
            request_runner=self._make_runner(resumed_calls),
            quota_loader=lambda key: None,
            callbacks=DiscussionCallbacks(
                on_round_paused=lambda _rnd: resumed_paused.set(),
                on_chair_requested=on_resumed_chair,
            ),
        )
        self.assertIsNone(issue)
        self.assertEqual(resumed.external_chair, "antigravity")
        self.assertIsNone(resumed.summary_provider)
        self.assertIsNone(resumed.summary_model)
        self.assertNotEqual(resumed.session_path, engine.session_path)
        self.assertEqual(resumed.resumed_from, source_name)
        self.assertFalse(resumed.plan_approved)
        self.assertIsNone(resumed.pending_chair_request())
        self.assertEqual(resumed.session_status, "awaiting_plan")

        worker2 = threading.Thread(target=resumed.run)
        worker2.start()
        try:
            self.assertTrue(resumed_paused.wait(5))
            self.assertEqual(resumed.session_status, "awaiting_plan")
            self.assertEqual(new_reqs, [])
            self.assertTrue(resumed.request_plan(resumed.plan_format_note))
            self.assertTrue(resumed_chair_ready.wait(5))
            new_req_id = new_reqs[0]["chair_request_id"]
            self.assertNotEqual(new_req_id, old_req_id)

            # Old request_id from the stopped session is rejected on the resumed engine.
            with self.assertRaises(ChairSubmissionError) as stale:
                resumed.submit_chair_plan(old_req_id, VALID_PLAN)
            self.assertEqual(stale.exception.code, "invalid_chair_request")

            self.assertTrue(resumed.submit_chair_plan(new_req_id, VALID_PLAN, prompt_digest=new_reqs[0]["prompt_digest"]))
        finally:
            worker2.join(5)

        self.assertFalse(worker2.is_alive())
        self.assertEqual(resumed.session_status, "completed")
        self.assertEqual(resumed_calls, [], "Completed rounds must not re-run on resume")
        self.assertEqual(len(first_calls), 2)
        self.assertEqual(resumed.summary_source, "Harici başkan · antigravity (bildirilen kaynak)")
        self.assertTrue((resumed.session_path / "ozet.md").is_file())

    def test_external_chair_blocks_direct_api_synthesize_and_summary_retry_paths(self):
        engine, calls = self._make_engine(external_chair="codex")
        engine.completed_rounds = engine.rounds
        engine.plan_approved = True
        engine.session_status = "completed"

        with self.assertRaises(RuntimeError):
            engine.synthesize()
        with self.assertRaises(RuntimeError):
            engine.synthesize("openrouter", "demo/chair:free")
        with self.assertRaises(RuntimeError):
            engine.generate_summary_only()
        with self.assertRaises(RuntimeError):
            engine.generate_summary_only("openrouter", "demo/chair:free")
        with self.assertRaises(RuntimeError):
            engine.prepare_summary_retry({"openrouter": "offline-free-key"}, self.cfg["routing"])
        with self.assertRaises(RuntimeError):
            engine.save_summary_result("Sahte rapor", "Sahte kaynak")

        retry_issue = validate_summary_retry(engine, self.cfg)
        self.assertIsNotNone(retry_issue)
        self.assertEqual(retry_issue.code, "external_chair")
        self.assertEqual(calls, [])

        # Session service helpers must also safely ignore external chair routes.
        role_inc, summary_inc = output_retry_increases(engine, 8000, None, None)
        self.assertEqual((role_inc, summary_inc), ([], None))
        self.assertEqual(available_handoff_options(engine, [], ("openai", "openrouter")), {})

    def test_stop_and_submit_race_conditions_are_serialized_deterministically(self):
        # Race A: stop() wins while submit_chair_plan() is finalizing outside self._lock.
        paused_a = threading.Event()
        chair_ready_a = threading.Event()
        reqs_a = []
        in_finalize = threading.Event()
        release_finalize = threading.Event()

        engine_a, _ = self._make_engine(
            external_chair="codex",
            callbacks=DiscussionCallbacks(
                on_round_paused=lambda _rnd: paused_a.set(),
                on_chair_requested=lambda p: (reqs_a.append(p), chair_ready_a.set()),
            ),
        )
        orig_finalize = engine_a._finalize_summary_text

        def gated_finalize(text, context, *, external=False):
            in_finalize.set()
            self.assertTrue(release_finalize.wait(5))
            return orig_finalize(text, context, external=external)

        engine_a._finalize_summary_text = gated_finalize
        worker_a = threading.Thread(target=engine_a.run)
        worker_a.start()
        submit_errors = []
        try:
            self.assertTrue(paused_a.wait(5))
            self.assertTrue(engine_a.request_plan())
            self.assertTrue(chair_ready_a.wait(5))
            req_id_a = reqs_a[0]["chair_request_id"]

            def submit_worker():
                try:
                    engine_a.submit_chair_plan(req_id_a, VALID_PLAN)
                except ChairSubmissionError as exc:
                    submit_errors.append(exc)

            t_submit = threading.Thread(target=submit_worker)
            t_submit.start()
            self.assertTrue(in_finalize.wait(5), "submit_chair_plan did not reach finalize barrier")
            self.assertTrue(engine_a.stop())
            worker_a.join(5)
            release_finalize.set()
            t_submit.join(5)
        finally:
            release_finalize.set()
            if worker_a.is_alive():
                engine_a.stop()
                worker_a.join(5)

        self.assertFalse(worker_a.is_alive())
        self.assertEqual(len(submit_errors), 1)
        self.assertEqual(submit_errors[0].code, "invalid_state")
        self.assertEqual(engine_a.session_status, "stopped")
        self.assertFalse((engine_a.session_path / "ozet.md").exists())
        self.assertEqual(json.loads((engine_a.session_path / "transcript.json").read_text(encoding="utf-8"))["status"], "stopped")

        # Race B: stop() arrives after submit_chair_plan() commits summarizing, before _save_external_summary commits completed.
        paused_b = threading.Event()
        chair_ready_b = threading.Event()
        reqs_b = []
        at_save = threading.Event()
        release_save = threading.Event()

        engine_b, _ = self._make_engine(
            external_chair="codex",
            callbacks=DiscussionCallbacks(
                on_round_paused=lambda _rnd: paused_b.set(),
                on_chair_requested=lambda p: (reqs_b.append(p), chair_ready_b.set()),
            ),
        )
        orig_save = engine_b._save_external_summary

        def gated_save(summary, source, diagnostics):
            at_save.set()
            self.assertTrue(release_save.wait(5))
            return orig_save(summary, source, diagnostics)

        engine_b._save_external_summary = gated_save
        worker_b = threading.Thread(target=engine_b.run)
        worker_b.start()
        try:
            self.assertTrue(paused_b.wait(5))
            self.assertTrue(engine_b.request_plan())
            self.assertTrue(chair_ready_b.wait(5))
            self.assertTrue(engine_b.submit_chair_plan(reqs_b[0]["chair_request_id"], VALID_PLAN))
            self.assertTrue(at_save.wait(5), "Worker did not reach _save_external_summary barrier")
            self.assertTrue(engine_b.stop())
            release_save.set()
            worker_b.join(5)
        finally:
            release_save.set()
            if worker_b.is_alive():
                engine_b.stop()
                worker_b.join(5)

        self.assertFalse(worker_b.is_alive())
        self.assertEqual(engine_b.session_status, "stopped")
        self.assertEqual(engine_b.interrupted_stage, "summarizing")
        self.assertFalse((engine_b.session_path / "ozet.md").exists())
        self.assertEqual(json.loads((engine_b.session_path / "transcript.json").read_text(encoding="utf-8"))["status"], "stopped")

        # Race C: commit wins before stop() — once completed, stop() returns False and completed state stays intact.
        paused_c = threading.Event()
        chair_ready_c = threading.Event()
        reqs_c = []
        stop_results = []
        ended_c = []

        def on_state_c(state):
            if state.get("status") == "completed" and not stop_results:
                stop_results.append(engine_c.stop())

        engine_c, _ = self._make_engine(
            external_chair="codex",
            callbacks=DiscussionCallbacks(
                on_round_paused=lambda _rnd: paused_c.set(),
                on_chair_requested=lambda p: (reqs_c.append(p), chair_ready_c.set()),
                on_state_changed=on_state_c,
                on_session_ended=ended_c.append,
            ),
        )
        worker_c = threading.Thread(target=engine_c.run)
        worker_c.start()
        try:
            self.assertTrue(paused_c.wait(5))
            self.assertTrue(engine_c.request_plan())
            self.assertTrue(chair_ready_c.wait(5))
            self.assertTrue(engine_c.submit_chair_plan(reqs_c[0]["chair_request_id"], VALID_PLAN))
            worker_c.join(5)
        finally:
            if worker_c.is_alive():
                engine_c.stop()
                worker_c.join(5)

        self.assertFalse(worker_c.is_alive())
        self.assertEqual(stop_results, [False])
        self.assertEqual(engine_c.session_status, "completed")
        self.assertEqual(ended_c, ["completed"])
        self.assertTrue((engine_c.session_path / "ozet.md").is_file())


if __name__ == "__main__":
    unittest.main()
