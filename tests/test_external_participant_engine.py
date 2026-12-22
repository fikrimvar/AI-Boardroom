"""Offline engine, session_service, and reporting regression tests for external participants."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from ai_boardroom import api_transport, orchestrator, routing
from ai_boardroom.config import DEFAULT_CONFIG, DEFAULT_ROUTING
from ai_boardroom.orchestrator import (
    CallbackError,
    DiscussionCallbacks,
    DiscussionEngine,
    ParticipantSubmissionError,
)
from ai_boardroom.readable_report import build_readable_html, build_readable_markdown
from ai_boardroom.routing import RequestPacer
from ai_boardroom.session_log import (
    build_api_html,
    build_discussion_report,
    build_routing_report,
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
    validate_participants,
    validate_session_routes,
)


VALID_CHAIR_PLAN = (
    "## Kullan\n"
    "Yerel SQLite veritabani kullanin.\n"
    "## Yap\n"
    "1. Tek dosyada kayit tutun.\n"
    "## Yapma\n"
    "Uzak sunucu eklemeyin.\n"
    "## Doğrula\n"
    "Kaydi kapatip acarak dogrulayin.\n"
    "---PLAN-KONTROL---\n"
    "KAPSAM: K0 | KARŞILANDI | Kullan | Yerel SQLite veritabani kullanin.\n"
)


class ExternalParticipantEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="boardroom-ext-part-")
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
                    "system_prompt": req.get("system_prompt") or "",
                    "prompt": req["prompt"],
                }
            )
            if req.get("system_prompt") is None:
                text = VALID_CHAIR_PLAN
            elif "Adın: Mimar" in req["system_prompt"]:
                text = (
                    "Yerel SQLite kullanalim.\n"
                    "---META---\n"
                    "KARAR: Yerel SQLite kullanimi\n"
                    "DESTEK: D1 | Cevrimdisi uygun\n"
                    "GÖRÜŞ: Depolama | SQLite | Sade"
                )
            else:
                text = (
                    "Harici elestiriyi gordum ve onayliyorum.\n"
                    "---META---\n"
                    "DESTEK: D1 | Tum riskler kapsandi\n"
                    "GÖRÜŞ: Depolama | SQLite | Guvenli"
                )
            return {
                "text": text,
                "actual_model": req["model"],
                "prompt_tokens": 80,
                "completion_tokens": 35,
                "cost": 0.0,
                "finish_reason": "stop",
            }

        return runner

    def _make_engine(
        self,
        personas,
        *,
        project="Cevrimdisi not uygulamasi",
        rounds=1,
        cfg=None,
        external_chair=None,
        require_plan_approval=True,
        calls=None,
        callbacks=None,
    ):
        calls = [] if calls is None else calls
        engine = create_discussion_engine(
            project,
            deepcopy(personas),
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

    def test_validation_guards_and_unattached_controller_block_before_api_calls(self):
        for bad in (
            [{"name": "E", "role": "R", "kind": "external", "agent": "other"}],
            [{"name": "E", "role": "R", "kind": "external", "agent": "codex", "provider": "openrouter"}],
            [{"name": "E", "role": "R", "kind": "custom", "provider": "openrouter", "model": "demo/a:free"}],
            [{"name": "E", "role": "R", "kind": "external", "agent": "codex", "model": "   "}],
            [{"name": "E", "role": "R", "kind": "external", "agent": "codex", "reasoning_effort": ""}],
        ):
            self.assertIsNotNone(validate_participants(bad))
            with self.assertRaises(ValueError):
                DiscussionEngine("Test", bad, 1, {"openrouter": "k"})

        mixed = [
            {"name": "Mimar", "role": "Mimari", "provider": "openrouter", "model": "demo/a:free"},
            {"name": "Eleştirmen", "role": "Risk", "kind": "external", "agent": "codex", "model": "gpt-6.2-astra"},
        ]
        engine, calls = self._make_engine(mixed, callbacks=DiscussionCallbacks())
        with self.assertRaises(RuntimeError):
            engine.run()
        self.assertEqual(calls, [])

        # status_snapshot keeps exact 2-tuple; controller_snapshot returns atomic 3-field dict.
        state, pending_chair = engine.status_snapshot()
        self.assertIsInstance(state, dict)
        self.assertIsNone(pending_chair)
        ctrl = engine.controller_snapshot()
        self.assertEqual(set(ctrl), {"state", "pending_chair_request", "pending_participant_request"})
        self.assertIsNone(ctrl["pending_participant_request"])

    def test_mixed_api_external_api_order_context_meta_accounting_and_reports(self):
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
            {"name": "Güvenlik", "role": "Güvenlik", "provider": "openrouter", "model": "demo/b:free"},
        ]
        part_ready = threading.Event()
        paused = threading.Event()
        part_reqs = []
        messages = []

        def on_part(payload):
            part_reqs.append(payload)
            part_ready.set()

        engine, calls = self._make_engine(
            mixed,
            rounds=1,
            callbacks=DiscussionCallbacks(
                on_participant_requested=on_part,
                on_round_paused=lambda _rnd: paused.set(),
                on_message=messages.append,
            ),
        )
        worker = threading.Thread(target=engine.run)
        worker.start()
        try:
            self.assertTrue(part_ready.wait(5), "External participant was not requested")
            req = part_reqs[0]
            self.assertTrue(req["participant_request_id"].startswith("part-"))
            self.assertEqual(req["round"], 1)
            self.assertEqual(req["speaker"], "Eleştirmen")
            self.assertEqual(req["agent"], "codex")
            self.assertEqual(req["declared_model"], "gpt-6.2-astra")
            self.assertEqual(req["declared_reasoning_effort"], "high")
            expected_digest = hashlib.sha256(
                json.dumps([req["system_prompt"], req["prompt"]], ensure_ascii=False).encode("utf-8")
            ).hexdigest()
            self.assertEqual(req["prompt_digest"], expected_digest)
            self.assertIn("Yerel SQLite kullanalim.", req["prompt"])
            self.assertEqual(len(calls), 1)

            # Checkpoint on disk must omit raw prompts.
            saved_waiting = json.loads((engine.session_path / "transcript.json").read_text(encoding="utf-8"))
            self.assertEqual(saved_waiting["status"], "awaiting_external_participant")
            self.assertNotIn("prompt", saved_waiting["external_participant"])
            self.assertNotIn("system_prompt", saved_waiting["external_participant"])

            ctrl = engine.controller_snapshot()
            self.assertEqual(ctrl["pending_participant_request"], req)

            ext_reply = (
                "Sifreleme anahtari yerel kasada saklanmali.\n"
                "---META---\n"
                "KARAR: Yerel anahtar kasasi kullanimi\n"
                "DESTEK: D1 | SQLite uygun\n"
                "GÖRÜŞ: Guvenlik | Yerel kasa | Cevrimdisi koruma"
            )
            self.assertTrue(
                engine.submit_participant_response(
                    req["participant_request_id"],
                    ext_reply,
                    prompt_digest=req["prompt_digest"],
                    model="gpt-6.2-astra",
                    reasoning_effort="high",
                )
            )
            self.assertTrue(paused.wait(5), "Round did not finish after external submission")
            # 3rd speaker (API Güvenlik) must see the external participant's committed text!
            self.assertEqual(len(calls), 2)
            self.assertIn("Sifreleme anahtari yerel kasada saklanmali.", calls[1]["prompt"])

            self.assertTrue(engine.request_plan())
            worker.join(5)
        finally:
            if worker.is_alive():
                engine.stop()
                worker.join(5)

        self.assertEqual(engine.session_status, "completed")
        # 2 API participants + 1 API chair = 3 API calls total; zero for external participant.
        self.assertEqual(len(engine.api_calls), 3)
        self.assertNotIn("Eleştirmen", engine.role_models)
        self.assertEqual(available_handoff_options(engine, [], ("openrouter",)), {})
        self.assertEqual(output_retry_increases(engine, 8000, "openrouter", "demo/chair:free"), ([], None))

        saved = json.loads((engine.session_path / "transcript.json").read_text(encoding="utf-8"))
        ext_entry = next(e for e in saved["transcript"] if e["speaker"] == "Eleştirmen")
        self.assertEqual(ext_entry["participant_kind"], "external")
        self.assertEqual(ext_entry["agent"], "codex")
        self.assertEqual(ext_entry["model"], "gpt-6.2-astra")
        self.assertEqual(ext_entry["reasoning_effort"], "high")
        self.assertEqual(ext_entry["model_source"], "reported")
        self.assertEqual(ext_entry["reasoning_effort_source"], "reported")
        self.assertNotIn("provider", ext_entry)

        # Opinions and votes carry the external participant's resolved model.
        ext_opinions = [o for o in saved["opinions"] if o["speaker"] == "Eleştirmen"]
        self.assertEqual(len(ext_opinions), 1)
        self.assertEqual(ext_opinions[0]["model"], "gpt-6.2-astra")
        ext_votes = [v for v in saved["votes"] if v["speaker"] == "Eleştirmen"]
        self.assertEqual(len(ext_votes), 1)
        self.assertEqual(ext_votes[0]["model"], "gpt-6.2-astra")

        # Reporting and HTML views render cleanly with external participant notice and trace.
        disc_md = build_discussion_report(saved["transcript"], saved)
        self.assertIn("Harici ajan: codex | Model: gpt-6.2-astra (bildirilen) | Düşünme seviyesi: high (bildirilen)", disc_md)
        self.assertIn("Harici katılımcılar", build_routing_report(saved))
        self.assertIn("Harici katılımcılar", build_api_html(saved))
        readable_md = build_readable_markdown(saved)
        self.assertIn("Eleştirmen (Harici: codex · gpt-6.2-astra · high)", readable_md)
        self.assertIn("Harici katılımcılar", readable_md)
        self.assertIn("Harici katılımcılar", build_readable_html(saved))
        views, _ = load_history_views(engine.session_path)
        self.assertIn("Harici katılımcılar", views.overview)

    def test_consecutive_external_requests_identity_mismatch_declared_vs_reported_and_validation_order(self):
        personas = [
            {
                "name": "CodexÜye",
                "role": "Eleştirmen",
                "kind": "external",
                "agent": "codex",
                "model": "gpt-6.2-astra",
                "reasoning_effort": "high",
            },
            {
                "name": "AgyÜye",
                "role": "Mimar",
                "kind": "external",
                "agent": "antigravity",
            },
        ]
        req_events = []
        req_signal = threading.Event()
        paused = threading.Event()

        def on_part(payload):
            req_events.append(payload)
            req_signal.set()

        cfg = deepcopy(self.cfg)
        cfg["api_keys"] = {p: "" for p in cfg["api_keys"]}
        self.assertIsNone(validate_session_routes(cfg, []))

        engine, calls = self._make_engine(
            personas,
            rounds=1,
            cfg=cfg,
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_participant_requested=on_part,
                on_round_paused=lambda _rnd: paused.set(),
                on_chair_requested=lambda _p: None,
            ),
        )
        # Closed/not-started state + empty text must raise invalid_state (NOT empty_response).
        with self.assertRaises(ParticipantSubmissionError) as ctx:
            engine.submit_participant_response("part-none", "")
        self.assertEqual(ctx.exception.code, "invalid_state")

        worker = threading.Thread(target=engine.run)
        worker.start()
        try:
            self.assertTrue(req_signal.wait(5))
            req1 = req_events[0]
            req_signal.clear()

            # Wrong request_id / wrong digest checked BEFORE empty text!
            with self.assertRaises(ParticipantSubmissionError) as ctx:
                engine.submit_participant_response("part-wrong", "")
            self.assertEqual(ctx.exception.code, "invalid_participant_request")
            with self.assertRaises(ParticipantSubmissionError) as ctx:
                engine.submit_participant_response(req1["participant_request_id"], "", prompt_digest="bad-digest")
            self.assertEqual(ctx.exception.code, "invalid_participant_request")

            # empty_response vs meta_only vs fenced code block containing ---META--- under plan_only!
            for bad_text, expected_code in (
                ("", "empty_response"),
                ("   \n  ", "empty_response"),
                ("---META---\nKARAR: X\nGÖRÜŞ: K | A | B", "meta_only"),
                ("```python\n---META---\nKARAR: X\n```", "empty_response"),
                ("```python\nprint(1)\n```\n---META---\nKARAR: X", "empty_response"),
            ):
                with self.subTest(bad_text=bad_text):
                    with self.assertRaises(ParticipantSubmissionError) as ctx:
                        engine.submit_participant_response(req1["participant_request_id"], bad_text)
                    self.assertEqual(ctx.exception.code, expected_code)
                    self.assertEqual(engine.decisions, [])
                    self.assertEqual(engine.transcript, [])
                    self.assertEqual(engine.controller_snapshot()["pending_participant_request"], req1)

            # Conflicting model/effort -> identity_mismatch, request stays open.
            with self.assertRaises(ParticipantSubmissionError) as ctx:
                engine.submit_participant_response(
                    req1["participant_request_id"],
                    "Gorusum.\n---META---\nGÖRÜŞ: Konu | Y | Z",
                    model="wrong-model",
                )
            self.assertEqual(ctx.exception.code, "identity_mismatch")
            with self.assertRaises(ParticipantSubmissionError) as ctx:
                engine.submit_participant_response(
                    req1["participant_request_id"],
                    "Gorusum.\n---META---\nGÖRÜŞ: Konu | Y | Z",
                    reasoning_effort="low",
                )
            self.assertEqual(ctx.exception.code, "identity_mismatch")
            self.assertEqual(engine.controller_snapshot()["pending_participant_request"], req1)

            # Submit req1 omitting model & effort -> inherits declared values labeled as "declared"!
            self.assertTrue(
                engine.submit_participant_response(
                    req1["participant_request_id"],
                    "Ilk harici gorus.\n---META---\nKARAR: Tek kaynak\nGÖRÜŞ: Mimari | Yalın | Test",
                )
            )
            self.assertTrue(req_signal.wait(5))
            req2 = req_events[1]
            self.assertNotEqual(req1["participant_request_id"], req2["participant_request_id"])

            # Stale first request_id must be rejected on second request!
            with self.assertRaises(ParticipantSubmissionError) as ctx:
                engine.submit_participant_response(req1["participant_request_id"], "Eski kimlikle yanit")
            self.assertEqual(ctx.exception.code, "invalid_participant_request")

            # Submit req2 with reported model/effort (not pre-declared).
            self.assertTrue(
                engine.submit_participant_response(
                    req2["participant_request_id"],
                    "Ikinci harici gorus.\n---META---\nDESTEK: D1 | Katiliyorum\nGÖRÜŞ: Mimari | Yalın | Uyumlu",
                    model="gemini-3-pro",
                    reasoning_effort="medium",
                )
            )
            self.assertTrue(paused.wait(5))
            self.assertEqual(calls, [])
        finally:
            engine.stop()
            worker.join(5)

        e1, e2 = engine.transcript[0], engine.transcript[1]
        self.assertEqual((e1["model"], e1["model_source"]), ("gpt-6.2-astra", "declared"))
        self.assertEqual((e1["reasoning_effort"], e1["reasoning_effort_source"]), ("high", "declared"))
        self.assertEqual((e2["model"], e2["model_source"]), ("gemini-3-pro", "reported"))
        self.assertEqual((e2["reasoning_effort"], e2["reasoning_effort_source"]), ("medium", "reported"))

    def test_disk_failure_rolls_back_completely_and_retry_with_same_request_creates_single_entry(self):
        personas = [{"name": "CodexÜye", "role": "Eleştirmen", "kind": "external", "agent": "codex"}]
        req_ready = threading.Event()
        paused = threading.Event()
        reqs = []
        messages = []

        engine, _ = self._make_engine(
            personas,
            rounds=1,
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_participant_requested=lambda p: (reqs.append(p), req_ready.set()),
                on_round_paused=lambda _rnd: paused.set(),
                on_message=messages.append,
                on_chair_requested=lambda _p: None,
            ),
        )
        worker = threading.Thread(target=engine.run)
        worker.start()
        try:
            self.assertTrue(req_ready.wait(5))
            req = reqs[0]
            orig_checkpoint = engine._write_checkpoint
            with patch.object(engine, "_write_checkpoint", side_effect=OSError("disk full")):
                with self.assertRaises(ParticipantSubmissionError) as ctx:
                    engine.submit_participant_response(
                        req["participant_request_id"],
                        "Disk hatasi testi.\n---META---\nKARAR: Atomik kayit\nGÖRÜŞ: Kayit | Atomik | Guvenli",
                    )
                self.assertEqual(ctx.exception.code, "save_failed")

            # Request must STILL be open in status, ZERO messages emitted, ZERO decisions/transcript added!
            ctrl = engine.controller_snapshot()
            self.assertEqual(ctrl["pending_participant_request"], req)
            self.assertEqual(engine.session_status, "awaiting_external_participant")
            self.assertEqual(engine.transcript, [])
            self.assertEqual(engine.decisions, [])
            self.assertEqual(engine.opinions, [])
            self.assertEqual(messages, [])
            self.assertFalse(paused.is_set())

            # Retry with the SAME request_id after disk recovers -> single record on disk!
            engine._write_checkpoint = orig_checkpoint
            self.assertTrue(
                engine.submit_participant_response(
                    req["participant_request_id"],
                    "Disk hatasi testi.\n---META---\nKARAR: Atomik kayit\nGÖRÜŞ: Kayit | Atomik | Guvenli",
                )
            )
            self.assertTrue(paused.wait(5))
            saved = json.loads((engine.session_path / "transcript.json").read_text(encoding="utf-8"))
            self.assertEqual(len(saved["transcript"]), 1)
            self.assertEqual(len(saved["decisions"]), 1)
            self.assertEqual(len(saved["opinions"]), 1)
            self.assertEqual(len(messages), 1)
        finally:
            engine.stop()
            worker.join(5)

    def test_concurrency_races_double_submit_stop_vs_submit_and_callback_error(self):
        personas = [{"name": "CodexÜye", "role": "Eleştirmen", "kind": "external", "agent": "codex"}]

        # Race 1: Double concurrent submit -> exactly one wins, second gets invalid_state.
        req_ready = threading.Event()
        paused = threading.Event()
        reqs = []
        engine1, _ = self._make_engine(
            personas,
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_participant_requested=lambda p: (reqs.append(p), req_ready.set()),
                on_round_paused=lambda _rnd: paused.set(),
                on_chair_requested=lambda _p: None,
            ),
        )
        w1 = threading.Thread(target=engine1.run)
        w1.start()
        try:
            self.assertTrue(req_ready.wait(5))
            req_id = reqs[0]["participant_request_id"]
            barrier = threading.Barrier(2)
            outcomes = []

            def racer(idx):
                barrier.wait(5)
                try:
                    engine1.submit_participant_response(req_id, f"Yaris {idx}\n---META---\nGÖRÜŞ: T | A | B")
                    outcomes.append("ok")
                except ParticipantSubmissionError as exc:
                    outcomes.append(exc.code)

            t1 = threading.Thread(target=racer, args=(1,))
            t2 = threading.Thread(target=racer, args=(2,))
            t1.start()
            t2.start()
            t1.join(5)
            t2.join(5)
            self.assertEqual(sorted(outcomes), ["invalid_state", "ok"])
            self.assertTrue(paused.wait(5))
            self.assertEqual(len(engine1.transcript), 1)
        finally:
            engine1.stop()
            w1.join(5)

        # Race 2: stop() wins while submit is parsing outside self._lock -> submit rejected with invalid_state.
        req_ready2 = threading.Event()
        reqs2 = []
        in_parse = threading.Event()
        release_parse = threading.Event()
        engine2, _ = self._make_engine(
            personas,
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_participant_requested=lambda p: (reqs2.append(p), req_ready2.set()),
                on_chair_requested=lambda _p: None,
            ),
        )
        orig_parse = orchestrator.parse_meta_block_details

        def gated_parse(text, code_policy="plan_only"):
            in_parse.set()
            release_parse.wait(5)
            return orig_parse(text, code_policy)

        w2 = threading.Thread(target=engine2.run)
        w2.start()
        submit_exc = []
        try:
            self.assertTrue(req_ready2.wait(5))
            req_id2 = reqs2[0]["participant_request_id"]
            with patch.object(orchestrator, "parse_meta_block_details", side_effect=gated_parse):
                def submit_worker():
                    try:
                        engine2.submit_participant_response(req_id2, "Gec yanit\n---META---\nGÖRÜŞ: T | A | B")
                    except ParticipantSubmissionError as exc:
                        submit_exc.append(exc)

                ts = threading.Thread(target=submit_worker)
                ts.start()
                self.assertTrue(in_parse.wait(5))
                self.assertTrue(engine2.stop())
                w2.join(5)
                release_parse.set()
                ts.join(5)
        finally:
            release_parse.set()
            if w2.is_alive():
                engine2.stop()
                w2.join(5)
        self.assertEqual(len(submit_exc), 1)
        self.assertEqual(submit_exc[0].code, "invalid_state")
        self.assertEqual(engine2.session_status, "stopped")
        self.assertEqual(engine2.transcript, [])

        # Race 3: on_participant_requested commits response AND THEN raises -> committed turn is NOT failed!
        paused3 = threading.Event()
        engine3_holder = []

        def submit_then_fail(payload):
            engine3_holder[0].submit_participant_response(
                payload["participant_request_id"],
                "Once teslim sonra callback hatasi.\n---META---\nGÖRÜŞ: T | OK | B",
            )
            raise RuntimeError("late callback crash")

        engine3, _ = self._make_engine(
            personas,
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_participant_requested=submit_then_fail,
                on_round_paused=lambda _rnd: paused3.set(),
                on_chair_requested=lambda _p: None,
            ),
        )
        engine3_holder.append(engine3)
        w3 = threading.Thread(target=engine3.run)
        w3.start()
        try:
            self.assertTrue(paused3.wait(5), "Already-committed request must not fail on late callback error")
            self.assertEqual(len(engine3.transcript), 1)
            self.assertEqual(engine3.session_status, "awaiting_plan")
        finally:
            engine3.stop()
            w3.join(5)

        # Race 4: on_participant_requested fails without submitting -> wakes immediately with CallbackError.
        errors4 = []
        ended4 = threading.Event()
        engine4, _ = self._make_engine(
            personas,
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_participant_requested=lambda _p: (_ for _ in ()).throw(RuntimeError("boom")),
                on_error=errors4.append,
                on_session_ended=lambda _s: ended4.set(),
                on_chair_requested=lambda _p: None,
            ),
        )
        w4 = threading.Thread(target=engine4.run)
        w4.start()
        self.assertTrue(ended4.wait(5))
        w4.join(5)
        self.assertEqual(engine4.session_status, "failed")
        self.assertTrue(any("on_participant_requested" in err for err in errors4))

    def test_frozen_user_context_and_late_intervention_blocks_plan_until_extra_round(self):
        personas = [{"name": "CodexÜye", "role": "Eleştirmen", "kind": "external", "agent": "codex"}]
        req_signal = threading.Event()
        paused = threading.Event()
        reqs = []

        def on_part(payload):
            reqs.append(payload)
            req_signal.set()

        engine, _ = self._make_engine(
            personas,
            rounds=1,
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_participant_requested=on_part,
                on_round_paused=lambda _rnd: paused.set(),
                on_chair_requested=lambda _p: None,
            ),
        )
        worker = threading.Thread(target=engine.run)
        worker.start()
        try:
            self.assertTrue(req_signal.wait(5))
            req1 = reqs[0]
            req_signal.clear()

            # Late user question arrives AFTER req1 prompt was sent!
            self.assertTrue(engine.submit_user_message("Yedekleme sifrelenecek mi?", question=True))
            # Attempting to close Q1 in req1's answer MUST NOT close Q1 (not offered in req1's frozen context).
            self.assertTrue(
                engine.submit_participant_response(
                    req1["participant_request_id"],
                    "Ilk tur cevabi.\n---META---\nYANIT: Q1 | Sifrelenir\nGÖRÜŞ: Yedek | Yerel | Hizli",
                )
            )
            self.assertTrue(paused.wait(5))
            paused.clear()
            self.assertEqual(engine.questions[0]["status"], "open")
            self.assertFalse(engine.request_plan())

            # Opening an extra_round for CodexÜye delivers Q1 in a new request and allows answering it.
            self.assertTrue(engine.request_extra_round(["CodexÜye"], "Q1 sorusunu yanitla"))
            self.assertTrue(req_signal.wait(5))
            req2 = reqs[1]
            self.assertNotEqual(req1["participant_request_id"], req2["participant_request_id"])
            self.assertEqual(req2["round"], 2)
            self.assertIn("Yedekleme sifrelenecek mi?", req2["prompt"])
            self.assertTrue(
                engine.submit_participant_response(
                    req2["participant_request_id"],
                    "Yedekler AES-GCM ile sifrelenir.\n---META---\nYANIT: Q1 | AES-GCM ile sifrelenir\nGÖRÜŞ: Yedek | Sifreli | Guvenli",
                )
            )
            self.assertTrue(paused.wait(5))
            self.assertEqual(engine.questions[0]["status"], "answered")
            self.assertTrue(engine.request_plan())
        finally:
            engine.stop()
            worker.join(5)

    def test_all_external_resume_ignores_layer_mismatch_and_mixed_resume_enforces_guards(self):
        # 1) All-external session interrupted during 2nd participant -> resumable with new request_id even if mode changed.
        all_ext = [
            {"name": "CodexÜye", "role": "Eleştirmen", "kind": "external", "agent": "codex"},
            {"name": "AgyÜye", "role": "Mimar", "kind": "external", "agent": "antigravity"},
        ]
        free_no_key = deepcopy(self.cfg)
        free_no_key["api_keys"] = {p: "" for p in free_no_key["api_keys"]}
        req_signal = threading.Event()
        reqs = []

        engine, _ = self._make_engine(
            all_ext,
            rounds=1,
            cfg=free_no_key,
            external_chair="codex",
            callbacks=DiscussionCallbacks(
                on_participant_requested=lambda p: (reqs.append(p), req_signal.set()),
                on_chair_requested=lambda _p: None,
            ),
        )
        w = threading.Thread(target=engine.run)
        w.start()
        try:
            self.assertTrue(req_signal.wait(5))
            req1 = reqs[0]
            req_signal.clear()
            engine.submit_participant_response(req1["participant_request_id"], "Codex yaniti.\n---META---\nGÖRÜŞ: A | B | C")
            self.assertTrue(req_signal.wait(5))
            req2_old = reqs[1]
            self.assertTrue(engine.stop())
            w.join(5)
        finally:
            if w.is_alive():
                engine.stop()
                w.join(5)

        source_name = engine.session_path.name
        saved = json.loads((engine.session_path / "transcript.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "stopped")
        self.assertEqual(saved["interrupted_stage"], "awaiting_external_participant")
        self.assertFalse(can_resume_session(saved))
        self.assertFalse(can_resume_session(saved, allow_external_chair=True, allow_external_participants=False))
        self.assertTrue(can_resume_session(saved, allow_external_chair=True, allow_external_participants=True))
        sessions = list_sessions(self.sessions_dir)
        self.assertIsNone(find_recoverable_session(sessions))
        self.assertIsNotNone(
            find_recoverable_session(sessions, allow_external_chair=True, allow_external_participants=True)
        )

        # GUI default (allow_external_participants=False) rejected cleanly.
        _, _, issue = prepare_resumed_engine(
            source_name, free_no_key, sessions_dir=self.sessions_dir, allow_external_chair=True, allow_external_participants=False
        )
        self.assertEqual(issue.code, "external_participants")

        # Switch app mode to paid (with paid_enabled=False and no keys) -> all-external resume STILL succeeds!
        paid_no_key = deepcopy(free_no_key)
        paid_no_key["routing"]["mode"] = "paid"
        paid_no_key["routing"]["paid_enabled"] = False
        resumed, _, issue = prepare_resumed_engine(
            source_name,
            paid_no_key,
            sessions_dir=self.sessions_dir,
            allow_external_chair=True,
            allow_external_participants=True,
        )
        self.assertIsNone(issue)
        resumed_reqs = []
        resumed_req_ready = threading.Event()
        resumed_paused = threading.Event()
        resumed.set_callbacks(
            DiscussionCallbacks(
                on_participant_requested=lambda p: (resumed_reqs.append(p), resumed_req_ready.set()),
                on_round_paused=lambda _rnd: resumed_paused.set(),
                on_chair_requested=lambda _p: None,
            )
        )
        rw = threading.Thread(target=resumed.run)
        rw.start()
        try:
            self.assertTrue(resumed_paused.wait(5))
            self.assertEqual(resumed.session_status, "round_incomplete")
            self.assertEqual(resumed.missing_round_roles(), ["AgyÜye"])
            resumed_paused.clear()
            resumed.resume()
            self.assertTrue(resumed_req_ready.wait(5))
            req2_new = resumed_reqs[0]
            self.assertEqual(req2_new["speaker"], "AgyÜye")
            self.assertNotEqual(req2_new["participant_request_id"], req2_old["participant_request_id"])
            resumed.submit_participant_response(
                req2_new["participant_request_id"], "Agy kurtarma yaniti.\n---META---\nGÖRÜŞ: A | B | C"
            )
            self.assertTrue(resumed_paused.wait(5))
            self.assertEqual(resumed.session_status, "awaiting_plan")
        finally:
            resumed.stop()
            rw.join(5)

        # 2) Mixed session with API chair + external participant MUST enforce allow_external_participants AND layer/key rules!
        mixed_api_chair = [
            {"name": "CodexÜye", "role": "Eleştirmen", "kind": "external", "agent": "codex"},
        ]
        m_ready = threading.Event()
        eng_m, _ = self._make_engine(
            mixed_api_chair,
            rounds=1,
            external_chair=None,
            callbacks=DiscussionCallbacks(on_participant_requested=lambda _p: m_ready.set()),
        )
        mw = threading.Thread(target=eng_m.run)
        mw.start()
        self.assertTrue(m_ready.wait(5))
        eng_m.stop()
        mw.join(5)

        mixed_src = eng_m.session_path.name
        _, _, issue_gui = prepare_resumed_engine(mixed_src, self.cfg, sessions_dir=self.sessions_dir)
        self.assertEqual(issue_gui.code, "external_participants")

        paid_cfg = deepcopy(self.cfg)
        paid_cfg["routing"]["mode"] = "paid"
        paid_cfg["routing"]["paid_enabled"] = True
        _, _, issue_layer = prepare_resumed_engine(
            mixed_src, paid_cfg, sessions_dir=self.sessions_dir, allow_external_participants=True
        )
        self.assertEqual(issue_layer.code, "layer_mismatch")

        no_key_free = deepcopy(self.cfg)
        no_key_free["api_keys"]["openrouter"] = ""
        _, _, issue_key = prepare_resumed_engine(
            mixed_src, no_key_free, sessions_dir=self.sessions_dir, allow_external_participants=True
        )
        self.assertEqual(issue_key.code, "missing_api_key")

    def test_audit_regressions_stop_vs_api_chair_save_mutated_callback_and_longer_closing_fence(self):
        # 1) Mixed API-chair + external participant: stop() accepted right before save_summary_result must not become completed.
        personas = [{"name": "CodexÜye", "role": "Eleştirmen", "kind": "external", "agent": "codex"}]
        req_ready = threading.Event()
        paused = threading.Event()
        synth_done = threading.Event()
        release_save = threading.Event()
        ended = threading.Event()
        reqs = []

        engine, _ = self._make_engine(
            personas,
            rounds=1,
            external_chair=None,
            callbacks=DiscussionCallbacks(
                on_participant_requested=lambda p: (reqs.append(p), req_ready.set()),
                on_round_paused=lambda _rnd: paused.set(),
                on_session_ended=lambda _s: ended.set(),
            ),
        )
        orig_save = engine.save_summary_result

        def gated_save_summary_result(summary, source, *, check_stop=False):
            synth_done.set()
            self.assertTrue(release_save.wait(5))
            return orig_save(summary, source, check_stop=check_stop)

        engine.save_summary_result = gated_save_summary_result
        w = threading.Thread(target=engine.run)
        w.start()
        try:
            self.assertTrue(req_ready.wait(5))
            self.assertTrue(
                engine.submit_participant_response(
                    reqs[0]["participant_request_id"],
                    "Gorus.\n---META---\nKARAR: K1\nGÖRÜŞ: T | A | B",
                )
            )
            self.assertTrue(paused.wait(5))
            self.assertTrue(engine.request_plan())
            self.assertTrue(synth_done.wait(5))
            # stop() wins before save_summary_result acquires self._lock.
            self.assertTrue(engine.stop())
            release_save.set()
            self.assertTrue(ended.wait(5))
            w.join(5)
        finally:
            release_save.set()
            if w.is_alive():
                engine.stop()
                w.join(5)
        self.assertEqual(engine.session_status, "stopped")
        self.assertFalse((engine.session_path / "ozet.md").exists())

        # 2) Callback mutating payload via pop() before raising must still wake both participant and chair waits.
        ended_p = threading.Event()
        errors_p = []

        def pop_and_crash_participant(payload):
            payload.pop("participant_request_id", None)
            raise RuntimeError("mutated participant payload")

        eng_p, _ = self._make_engine(
            personas,
            rounds=1,
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_participant_requested=pop_and_crash_participant,
                on_error=errors_p.append,
                on_session_ended=lambda _s: ended_p.set(),
                on_chair_requested=lambda _p: None,
            ),
        )
        wp = threading.Thread(target=eng_p.run)
        wp.start()
        self.assertTrue(ended_p.wait(5), "Engine hung after mutated on_participant_requested crash")
        wp.join(5)
        self.assertEqual(eng_p.session_status, "failed")
        self.assertTrue(any("on_participant_requested" in e for e in errors_p))

        ended_c = threading.Event()
        paused_c = threading.Event()
        req_c = threading.Event()
        reqs_c = []
        errors_c = []

        def pop_and_crash_chair(payload):
            payload.pop("chair_request_id", None)
            raise RuntimeError("mutated chair payload")

        eng_c, _ = self._make_engine(
            personas,
            rounds=1,
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_participant_requested=lambda p: (reqs_c.append(p), req_c.set()),
                on_round_paused=lambda _rnd: paused_c.set(),
                on_chair_requested=pop_and_crash_chair,
                on_error=errors_c.append,
                on_session_ended=lambda _s: ended_c.set(),
            ),
        )
        wc = threading.Thread(target=eng_c.run)
        wc.start()
        try:
            self.assertTrue(req_c.wait(5))
            eng_c.submit_participant_response(reqs_c[0]["participant_request_id"], "Gorus.\n---META---\nGÖRÜŞ: T | A | B")
            self.assertTrue(paused_c.wait(5))
            self.assertTrue(eng_c.request_plan())
            self.assertTrue(ended_c.wait(5), "Engine hung after mutated on_chair_requested crash")
            wc.join(5)
        finally:
            if wc.is_alive():
                eng_c.stop()
                wc.join(5)
        self.assertEqual(eng_c.session_status, "failed")
        self.assertTrue(any("on_chair_requested" in e for e in errors_c))

        # 3) Longer closing Markdown fences (~~~ -> ~~~~ and ``` -> ````) must NOT swallow trailing ---META---.
        req_f = threading.Event()
        paused_f = threading.Event()
        reqs_f = []
        eng_f, _ = self._make_engine(
            personas,
            rounds=1,
            external_chair="antigravity",
            callbacks=DiscussionCallbacks(
                on_participant_requested=lambda p: (reqs_f.append(p), req_f.set()),
                on_round_paused=lambda _rnd: paused_f.set(),
                on_chair_requested=lambda _p: None,
            ),
        )
        wf = threading.Thread(target=eng_f.run)
        wf.start()
        try:
            self.assertTrue(req_f.wait(5))
            # Shorter fence inside a 4-tilde block keeps ---META--- inside code -> empty_response under plan_only.
            with self.assertRaises(ParticipantSubmissionError) as ctx:
                eng_f.submit_participant_response(
                    reqs_f[0]["participant_request_id"],
                    "~~~~python\n~~~\n---META---\nKARAR: Ic\n~~~~",
                )
            self.assertEqual(ctx.exception.code, "empty_response")

            # 3-tilde block closed by 4 tildes leaves real ---META--- outside the code block!
            self.assertTrue(
                eng_f.submit_participant_response(
                    reqs_f[0]["participant_request_id"],
                    "Gorunur oneri.\n~~~python\nprint(1)\n~~~~\n---META---\nKARAR: Uzun kapanis citi\nGÖRÜŞ: Cit | OK | Dogru",
                )
            )
            self.assertTrue(paused_f.wait(5))
            self.assertEqual([d["ozet"] for d in eng_f.decisions], ["Uzun kapanis citi"])
        finally:
            eng_f.stop()
            wf.join(5)


if __name__ == "__main__":
    unittest.main()
