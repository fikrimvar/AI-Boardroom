"""End-to-end headless DiscussionEngine tests (PyQt6 blocked) and Qt worker bridge tests."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


HEADLESS_SCRIPT = r"""
import json
import pathlib
import sys
import tempfile
import threading

# Block PyQt6 completely to prove core engine has zero Qt dependency.
for name in ("PyQt6", "PyQt6.QtCore", "PyQt6.QtGui", "PyQt6.QtWidgets", "PyQt6.QtPrintSupport"):
    sys.modules[name] = None

import ai_boardroom
from ai_boardroom.api_transport import ResponseDeadlineExceeded
from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
from ai_boardroom.routing import RequestPacer

assert "PyQt6" not in ai_boardroom.__dict__

with tempfile.TemporaryDirectory(prefix="boardroom-headless-") as tmp:
    session_dir = pathlib.Path(tmp) / "session"
    session_dir.mkdir()

    catalog = {
        "models": [
            {"provider": "openrouter", "id": "demo/m1:free", "name": "M1", "tier": "free",
             "pricing": {"prompt": "0", "completion": "0"}},
            {"provider": "openrouter", "id": "demo/m2:free", "name": "M2", "tier": "free",
             "pricing": {"prompt": "0", "completion": "0"}},
            {"provider": "openrouter", "id": "demo/m3:free", "name": "M3", "tier": "free",
             "pricing": {"prompt": "0", "completion": "0"}},
        ]
    }
    personas = [
        {"name": "Mimar", "role": "Mimari", "provider": "openrouter", "model": "demo/m1:free"},
        {"name": "Eleştirmen", "role": "Risk", "provider": "openrouter", "model": "demo/m2:free"},
    ]
    routing_cfg = {
        "mode": "free", "free_interval_seconds": 0, "max_retries": 0,
        "free_fallbacks": ["demo/m1:free", "demo/m2:free", "demo/m3:free"],
        "free_catalog_fallback": False, "backoff_seconds": 0,
    }
    failed_once = []
    events = {"messages": [], "statuses": [], "ended": [], "finished": [], "pauses": []}

    def runner(**req):
        model = req["model"]
        sys_prompt = req.get("system_prompt")
        prompt = req["prompt"]
        if sys_prompt is None:
            return {
                "text": (
                    "## Kullan\nYerel SQLite kullanın.\n"
                    "## Yap\n1. Tek dosyada kayıt tutun.\n"
                    "## Yapma\nSunucu eklemeyin.\n"
                    "## Doğrula\nKaydı kapatıp açarak doğrulayın.\n"
                    "---PLAN-KONTROL---\n"
                    "KAPSAM: K0 | KARŞILANDI | Kullan | Yerel SQLite kullanın.\n"
                    "KAPSAM: M3 | BİLGİ | Kullanıcı notu dikkate alındı.\n"
                    "KAPSAM: Q1 | KARŞILANDI | Yap #1 | Tek dosyada kayıt tutun.\n"
                    "KAPSAM: E3 | BİLGİ | Ek tur değerlendirmesi eklendi."
                ),
                "actual_model": model, "cost": 0, "finish_reason": "stop",
            }
        if "Tur 2/" in prompt and "Adın: Mimar" in sys_prompt and model == "demo/m1:free" and not failed_once:
            failed_once.append(True)
            raise ResponseDeadlineExceeded("timeout")
        if "Tur 3/" in prompt:
            return {
                "text": "Ek tur yanıtı.\n---META---\nYANIT: Q1 | Tek dosyada saklayın.\nGÖRÜŞ: Depolama | SQLite | Sade",
                "actual_model": model, "cost": 0, "finish_reason": "stop",
            }
        if "Tur 2/" in prompt:
            return {
                "text": "İkinci tur görüşü.\n---META---\nDESTEK: D1 | Çevrimdışı uygun\nGÖRÜŞ: Depolama | SQLite | Güvenilir",
                "actual_model": model, "cost": 0, "finish_reason": "stop",
            }
        if "Adın: Mimar" in sys_prompt:
            return {
                "text": "SQLite kullanalım.\n---META---\nKARAR: Yerel SQLite kullanımı\nGÖRÜŞ: Depolama | SQLite | Yerel",
                "actual_model": model, "cost": 0, "finish_reason": "stop",
            }
        return {
            "text": "Katılıyorum.\n---META---\nGÖRÜŞ: Depolama | SQLite | Basit",
            "actual_model": model, "cost": 0, "finish_reason": "stop",
        }

    clock = [1000.0]
    engine = DiscussionEngine(
        "Çevrimdışı not uygulaması",
        personas,
        2,
        {"openrouter": "test-key"},
        summary_provider="openrouter",
        summary_model="demo/m2:free",
        session_path=session_dir,
        routing_config=routing_cfg,
        catalog_loader=lambda: catalog,
        pacer=RequestPacer(clock=lambda: clock[0]),
        request_runner=runner,
        quota_loader=lambda key: None,
        require_plan_approval=True,
    )
    def advance_wait(seconds, reason=""):
        engine._check_stop()
        clock[0] += seconds
    engine._routing_wait = advance_wait

    pause_signal = threading.Event()
    controller_errors = []

    def on_pause(rnd):
        events["pauses"].append((rnd, engine.session_status))
        pause_signal.set()

    engine.set_callbacks(DiscussionCallbacks(
        on_message=events["messages"].append,
        on_status=events["statuses"].append,
        on_round_paused=on_pause,
        on_finished=lambda summary, transcript, source: events["finished"].append((summary, len(transcript), source)),
        on_session_ended=events["ended"].append,
    ))

    # Drive engine from a separate Python thread (exactly like CLI/MCP/worker clients).
    worker_thread = threading.Thread(target=engine.run)
    worker_thread.start()

    try:
        extra_done = False
        while worker_thread.is_alive():
            if not pause_signal.wait(0.05):
                continue
            pause_signal.clear()
            status = engine.session_status
            if status == "paused":
                engine.submit_user_message("Basit tutalım.")
                engine.submit_user_message("Kayıt nasıl saklanacak?", question=True)
                engine.resume()
            elif status == "round_incomplete":
                assert engine.request_handoff("Mimar", {"provider": "openrouter", "id": "demo/m3:free", "tier": "free"})
            elif status == "awaiting_plan":
                if not extra_done:
                    extra_done = True
                    assert engine.request_extra_round(["Eleştirmen"], "Kayıt sorusunu kapat.")
                else:
                    assert engine.request_plan("Kısa tut", allow_unanswered_questions=False)
    except Exception as exc:
        controller_errors.append(repr(exc))
        engine.stop()
    finally:
        worker_thread.join(timeout=10)

    assert not controller_errors, controller_errors
    assert not worker_thread.is_alive(), "Engine thread did not finish"
    assert engine.session_status == "completed", (engine.session_status, engine.last_error)
    assert events["ended"] == ["completed"], events["ended"]
    assert len(events["finished"]) == 1
    assert engine.model_handoffs[0]["to"]["actual_model"] == "demo/m3:free"
    assert (session_dir / "transcript.json").is_file()
    assert (session_dir / "ozet.md").is_file()
    saved = json.loads((session_dir / "transcript.json").read_text(encoding="utf-8"))
    assert saved["status"] == "completed"
    assert saved["last_full_round"] == 2
    assert saved["round_extensions"][0]["participants"] == ["Eleştirmen"]
    assert saved["questions"][0]["status"] == "answered"
    print("HEADLESS_OK")
"""


class HeadlessEngineAndWorkerTests(unittest.TestCase):
    def test_headless_engine_runs_end_to_end_with_pyqt6_blocked(self):
        completed = subprocess.run([sys.executable, "-c", HEADLESS_SCRIPT], capture_output=True, text=True, timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stdout + "\n" + completed.stderr)
        self.assertIn("HEADLESS_OK", completed.stdout)

    def test_qt_discussion_and_summary_workers_bridge_same_engine_across_threads(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        from ai_boardroom.orchestrator import DiscussionEngine
        from ai_boardroom.routing import RequestPacer
        from ai_boardroom.ui.workers import DiscussionWorker, SummaryWorker

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="boardroom-qt-worker-") as tmp:
            session_dir = Path(tmp)
            catalog = {"models": [
                {"provider": "openrouter", "id": "demo/a:free", "name": "A", "tier": "free",
                 "pricing": {"prompt": "0", "completion": "0"}},
            ]}
            calls = []

            def runner(**req):
                calls.append(req["model"])
                if req.get("system_prompt") is None:
                    return {"text": "Uygulama planı.", "actual_model": "demo/a:free", "cost": 0, "finish_reason": "stop"}
                return {"text": "Görüş.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe",
                        "actual_model": "demo/a:free", "cost": 0, "finish_reason": "stop"}

            clock = [1000.0]
            engine = DiscussionEngine(
                "Qt adaptör testi",
                [{"name": "Mimar", "role": "Test", "provider": "openrouter", "model": "demo/a:free"}],
                1, {"openrouter": "test-key"},
                summary_provider="openrouter", summary_model="demo/a:free",
                session_path=session_dir,
                routing_config={"mode": "free", "free_interval_seconds": 0, "max_retries": 0,
                                "free_fallbacks": [], "free_catalog_fallback": False},
                catalog_loader=lambda: catalog,
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                quota_loader=lambda key: None,
            )
            def advance_wait(seconds, reason=""):
                engine._check_stop()
                clock[0] += seconds
            engine._routing_wait = advance_wait
            worker = DiscussionWorker(engine=engine)
            seen = {"messages": [], "routing": [], "finished": [], "ended": [], "rebuilt": []}
            worker.message_ready.connect(seen["messages"].append)
            worker.routing_event.connect(seen["routing"].append)
            worker.finished_all.connect(lambda s, t, src: seen["finished"].append(src))
            worker.session_ended.connect(seen["ended"].append)

            worker.start()
            for _ in range(400):
                app.processEvents()
                if not worker.isRunning() and seen["ended"]:
                    break
                time.sleep(0.01)
            worker.wait(2000)
            app.processEvents()

            self.assertEqual(seen["ended"], ["completed"])
            self.assertEqual(len(seen["messages"]), 1)
            self.assertEqual(len(seen["finished"]), 1)
            events_before_retry = len(seen["routing"])

            # SummaryWorker runs on the same engine via prepare_summary_retry and still bridges routing_event.
            from unittest.mock import patch
            from ai_boardroom import routing
            worker.prepare_summary_retry(
                {"openrouter": "test-key"},
                {"mode": "free", "free_interval_seconds": 0, "max_retries": 0,
                 "free_fallbacks": [], "free_catalog_fallback": False},
            )
            with patch.object(routing, "fetch_catalog", side_effect=AssertionError("default fetch_catalog must not run")):
                summary_worker = SummaryWorker(worker, "openrouter", "demo/a:free")
                summary_worker.result.connect(lambda text, source: seen["rebuilt"].append((text, source)))
                summary_worker.start()
                for _ in range(400):
                    app.processEvents()
                    if not summary_worker.isRunning() and seen["rebuilt"]:
                        break
                    time.sleep(0.01)
                summary_worker.wait(2000)
                app.processEvents()

            self.assertEqual(len(seen["rebuilt"]), 1)
            self.assertGreater(len(seen["routing"]), events_before_retry)

    def test_callback_error_on_routing_event_does_not_trigger_fallback_or_extra_cost(self):
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-k2-") as tmp:
            session_dir = Path(tmp)
            calls = []
            callback_failures = []

            def runner(**req):
                calls.append((req["provider"], req["model"]))
                if req.get("system_prompt") is None:
                    return {"text": "## Kullan\nSQLite\n## Yap\n1. Kur\n## Yapma\nYok\n## Doğrula\nTest",
                            "actual_model": req["model"], "cost": 0.01, "finish_reason": "stop"}
                return {"text": "İlk model yanıtı.\n---META---\nGÖRÜŞ: Depolama | SQLite | Sade",
                        "actual_model": req["model"], "cost": 0.01, "finish_reason": "stop"}

            def faulty_routing_event(event):
                if event.get("event") == "success" and event.get("model") == "fake-a":
                    raise RuntimeError("observer failure on success")

            clock = [1000.0]
            engine = DiscussionEngine(
                "K2 callback testi",
                [{"name": "Mimar", "role": "Mimari", "provider": "openai", "model": "fake-a"}],
                1,
                {"openai": "fake-openai", "anthropic": "fake-anthropic"},
                summary_provider="openai",
                summary_model="fake-a",
                session_path=session_dir,
                routing_config={
                    "mode": "paid", "paid_enabled": True, "automatic_fallback": True,
                    "paid_fallbacks": [{"provider": "anthropic", "model": "fake-b"}],
                    "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0,
                },
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                callbacks=DiscussionCallbacks(
                    on_routing_event=faulty_routing_event,
                    on_callback_error=lambda name, exc: callback_failures.append((name, type(exc).__name__, str(exc))),
                ),
            )
            text, prov, actual = engine._request_with_fallback(
                "openai", "fake-a", "prompt", system_prompt="sys", purpose="Tur 1 / Mimar", role_name="Mimar"
            )
            self.assertIn("İlk model yanıtı.", text)
            self.assertEqual((prov, actual), ("openai", "fake-a"))
            self.assertEqual(calls, [("openai", "fake-a")])
            self.assertEqual(engine.api_errors, [])
            self.assertEqual(engine.role_models["Mimar"]["actual_model"], "fake-a")
            total_cost = sum(float(call.get("cost") or 0) for call in engine.api_calls)
            self.assertAlmostEqual(total_cost, 0.01)
            self.assertTrue(any(item["callback"] == "on_routing_event" for item in engine.callback_errors))
            self.assertTrue(any(item[0] == "on_routing_event" and item[1] == "RuntimeError" for item in callback_failures))

    def test_save_summary_result_separates_callback_error_from_disk_rollback(self):
        from unittest.mock import patch
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine

        with tempfile.TemporaryDirectory(prefix="boardroom-o1-") as tmp:
            session_dir = Path(tmp)
            callback_failures = []
            engine = DiscussionEngine(
                "Ö1 özet kayıt testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                1, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
            )
            engine.completed_rounds = 1
            engine.save_summary_result("Eski özet", "Eski kaynak")

            # Part A: callback error after successful disk write must NOT roll back memory or skip ozet.md.
            def fail_state(state):
                raise RuntimeError("observer state error")

            engine.set_callbacks(DiscussionCallbacks(
                on_state_changed=fail_state,
                on_callback_error=lambda name, exc: callback_failures.append((name, type(exc).__name__)),
            ))
            engine.save_summary_result("Yeni özet", "Yeni kaynak")
            self.assertEqual(engine.summary_text, "Yeni özet")
            self.assertEqual(engine.summary_source, "Yeni kaynak")
            self.assertEqual(engine.session_status, "completed")
            saved_json = json.loads((session_dir / "transcript.json").read_text(encoding="utf-8"))
            self.assertEqual(saved_json["summary"], "Yeni özet")
            self.assertIn("Yeni özet", (session_dir / "ozet.md").read_text(encoding="utf-8"))
            self.assertTrue(any(item["callback"] == "on_state_changed" for item in engine.callback_errors))
            self.assertTrue(any(item == ("on_state_changed", "RuntimeError") for item in callback_failures))

            # Part B: actual disk write error must still roll back memory and preserve previous files.
            with patch("ai_boardroom.orchestrator.save_transcript_json", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    engine.save_summary_result("Bozuk özet", "Bozuk kaynak")
            self.assertEqual(engine.summary_text, "Yeni özet")
            self.assertEqual(engine.summary_source, "Yeni kaynak")
            saved_json_after = json.loads((session_dir / "transcript.json").read_text(encoding="utf-8"))
            self.assertEqual(saved_json_after["summary"], "Yeni özet")
            self.assertIn("Yeni özet", (session_dir / "ozet.md").read_text(encoding="utf-8"))

    def test_concurrent_run_and_lifecycle_is_running_single_ownership(self):
        import threading
        from ai_boardroom.orchestrator import DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-o2-") as tmp:
            session_dir = Path(tmp)
            entered = threading.Event()
            release = threading.Event()
            calls = []

            def runner(**req):
                purpose = "summary" if req.get("system_prompt") is None else "role"
                calls.append(purpose)
                if purpose == "role":
                    entered.set()
                    release.wait(5)
                    return {"text": "Tek rol yanıtı.\n---META---\nGÖRÜŞ: Test | Tamam | Tek",
                            "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}
                return {"text": "## Kullan\nSQLite\n## Yap\n1. Kur\n## Yapma\nYok\n## Doğrula\nTest",
                        "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            clock = [1000.0]
            engine = DiscussionEngine(
                "Ö2 eşzamanlılık testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                1, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
            )
            self.assertFalse(engine.is_running)

            errors = []

            def run_second():
                try:
                    engine.run()
                except Exception as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=engine.run)
            t1.start()
            self.assertTrue(entered.wait(5), "First run did not enter provider call")
            self.assertTrue(engine.is_running)

            t2 = threading.Thread(target=run_second)
            t2.start()
            t2.join(5)
            self.assertFalse(t2.is_alive())
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], RuntimeError)

            with self.assertRaises(RuntimeError):
                engine.generate_summary_only()
            with self.assertRaises(RuntimeError):
                engine.prepare_summary_retry({"openai": "fake-key"}, engine.routing_config)

            release.set()
            t1.join(5)
            self.assertFalse(t1.is_alive())
            self.assertEqual(engine.session_status, "completed")
            self.assertFalse(engine.is_running)
            self.assertEqual(calls, ["role", "summary"])
            self.assertEqual(len(engine.transcript), 1)

            # Re-running an already executed engine instance must be rejected without model calls.
            with self.assertRaises(RuntimeError):
                engine.run()
            self.assertEqual(calls, ["role", "summary"])

    def test_prepare_summary_retry_preserves_injected_catalog_loader(self):
        from unittest.mock import patch
        from ai_boardroom import routing
        from ai_boardroom.orchestrator import DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-o3-") as tmp:
            session_dir = Path(tmp)
            loader_calls = []
            catalog = {"models": [
                {"provider": "openrouter", "id": "demo/free-a:free", "name": "Free A", "tier": "free",
                 "pricing": {"prompt": "0", "completion": "0"}},
            ]}

            def custom_loader():
                loader_calls.append(True)
                return catalog

            def runner(**req):
                if req.get("system_prompt") is None:
                    return {"text": "## Kullan\nSQLite\n## Yap\n1. Kur\n## Yapma\nYok\n## Doğrula\nTest",
                            "actual_model": "demo/free-a:free", "cost": 0, "finish_reason": "stop"}
                return {"text": "Görüş.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe",
                        "actual_model": "demo/free-a:free", "cost": 0, "finish_reason": "stop"}

            clock = [1000.0]
            cfg = {"mode": "free", "free_interval_seconds": 0, "max_retries": 0,
                   "free_fallbacks": [], "free_catalog_fallback": False}
            engine = DiscussionEngine(
                "Ö3 katalog sağlayıcı testi",
                [{"name": "Mimar", "role": "Test", "provider": "openrouter", "model": "demo/free-a:free"}],
                1, {"openrouter": "fake-key"},
                summary_provider="openrouter", summary_model="demo/free-a:free",
                session_path=session_dir,
                routing_config=cfg,
                catalog_loader=custom_loader,
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                quota_loader=lambda key: None,
            )
            def advance_wait(seconds, reason=""):
                engine._check_stop()
                clock[0] += seconds
            engine._routing_wait = advance_wait

            with patch.object(routing, "fetch_catalog", side_effect=AssertionError("default fetch_catalog must not run")):
                engine.run()
                self.assertEqual(engine.session_status, "completed")
                engine.prepare_summary_retry({"openrouter": "fake-key"}, cfg)
                self.assertIs(engine.route_policy.catalog_loader, custom_loader)
                summary, source = engine.generate_summary_only("openrouter", "demo/free-a:free")
                self.assertIn("SQLite", summary)
                self.assertIn("demo/free-a:free", source)
            self.assertGreaterEqual(len(loader_calls), 2)

    def test_stop_request_keeps_is_running_true_until_active_operation_exits(self):
        import threading
        from ai_boardroom.orchestrator import DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-o2-stop-") as tmp:
            session_dir = Path(tmp)
            entered = threading.Event()
            release = threading.Event()

            def runner(**req):
                entered.set()
                release.wait(5)
                return {"text": "Geç yanıt.\n---META---\nGÖRÜŞ: Test | Geç | Gerekçe",
                        "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            clock = [1000.0]
            engine = DiscussionEngine(
                "Ö2 durdurma çalışma durumu testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                1, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
            )
            self.assertFalse(engine.is_running)
            self.assertFalse(engine.is_stopping())

            thread = threading.Thread(target=engine.run)
            thread.start()
            self.assertTrue(entered.wait(5))
            self.assertTrue(engine.is_running)
            self.assertFalse(engine.is_stopping())

            # Request stop while the provider call has NOT returned yet.
            engine.stop()
            self.assertTrue(engine.is_stopping())
            self.assertTrue(thread.is_alive())
            self.assertTrue(engine.is_running, "is_running must remain True until the active operation actually exits")
            with self.assertRaises(RuntimeError):
                engine.run()

            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertFalse(engine.is_running)
            self.assertTrue(engine.is_stopping())
            self.assertEqual(engine.session_status, "stopped")

    def test_callback_errors_do_not_leak_raw_exception_text_to_logs_or_reports(self):
        import logging
        from ai_boardroom import orchestrator
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        synthetic_secret = "SYNTHETIC_TOKEN_DO_NOT_LEAK_7741"
        synthetic_secondary = "SYNTHETIC_SECONDARY_SECRET_8852"
        captured_logs = []

        class MemoryHandler(logging.Handler):
            def emit(self, record):
                captured_logs.append(self.format(record))

        handler = MemoryHandler()
        orch_logger = logging.getLogger(orchestrator.__name__)
        orch_logger.addHandler(handler)
        self.addCleanup(orch_logger.removeHandler, handler)

        with tempfile.TemporaryDirectory(prefix="boardroom-y1-") as tmp:
            session_dir = Path(tmp)

            def runner(**req):
                return {"text": "İlk tur görüşü.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe",
                        "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            def failing_pause(_rnd):
                raise RuntimeError(f"sensitive detail: {synthetic_secret}")

            def failing_error_handler(_name, _exc):
                raise ValueError(f"secondary detail: {synthetic_secondary}")

            clock = [1000.0]
            engine = DiscussionEngine(
                "Y1 gizlilik testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                2, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                callbacks=DiscussionCallbacks(
                    on_round_paused=failing_pause,
                    on_callback_error=failing_error_handler,
                ),
            )
            engine.run()

            self.assertEqual(engine.session_status, "failed")
            self.assertIn("on_round_paused", engine.last_error)
            self.assertIn("RuntimeError", engine.last_error)
            self.assertTrue(any(
                item["callback"] == "on_round_paused" and item["error_type"] == "RuntimeError"
                for item in engine.callback_errors
            ))

            surfaces = {
                "logs": "\n".join(captured_logs),
                "callback_errors": json.dumps(engine.callback_errors, ensure_ascii=False),
                "last_error": engine.last_error,
                "transcript.json": (session_dir / "transcript.json").read_text(encoding="utf-8"),
                "oturum_raporu.md": (session_dir / "oturum_raporu.md").read_text(encoding="utf-8"),
            }
            for surface_name, text in surfaces.items():
                self.assertNotIn(synthetic_secret, text, f"Primary secret leaked to {surface_name}")
                self.assertNotIn(synthetic_secondary, text, f"Secondary secret leaked to {surface_name}")

    def test_state_changed_notifications_preserve_checkpoint_order_across_threads(self):
        import threading
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine

        with tempfile.TemporaryDirectory(prefix="boardroom-y2-") as tmp:
            session_dir = Path(tmp)
            first_entered = threading.Event()
            second_started = threading.Event()
            delivered = []

            def on_state(state):
                if not first_entered.is_set():
                    first_entered.set()
                    second_started.wait(2)
                    # Give the concurrent submit_user_message thread a window to overtake if unlocked.
                    time.sleep(0.1)
                delivered.append(list(state.get("pending_user_message_ids", [])))

            engine = DiscussionEngine(
                "Y2 durum sırası testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                1, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                callbacks=DiscussionCallbacks(on_state_changed=on_state),
            )

            t1 = threading.Thread(target=lambda: engine._route_event("wait", seconds=1, reason="Test"))

            def submit_msg():
                self.assertTrue(first_entered.wait(5))
                second_started.set()
                engine.submit_user_message("Kullanıcı sorusu?", question=True)

            t2 = threading.Thread(target=submit_msg)
            t1.start()
            t2.start()
            t1.join(5)
            t2.join(5)
            self.assertFalse(t1.is_alive())
            self.assertFalse(t2.is_alive())
            self.assertEqual(delivered, [[], ["M1"]])
            self.assertEqual(engine.snapshot()["pending_user_message_ids"], ["M1"])

    def test_state_callback_waiting_on_controller_export_and_stop_does_not_deadlock(self):
        import threading
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-n1-") as tmp:
            session_dir = Path(tmp)
            callback_started = threading.Event()
            export_done = threading.Event()
            exported = []
            calls = []

            def runner(**req):
                calls.append(req["model"])
                return {"text": "Yanıt.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe",
                        "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            def on_state(state):
                if not callback_started.is_set():
                    callback_started.set()
                    # Wait for the controller thread to finish export_snapshot() + stop().
                    export_done.wait(2.0)

            clock = [1000.0]
            engine = DiscussionEngine(
                "N1 kilit döngüsü testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                1, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                callbacks=DiscussionCallbacks(on_state_changed=on_state),
            )

            def controller():
                self.assertTrue(callback_started.wait(5))
                snap = engine.export_snapshot()
                exported.append(snap)
                engine.stop()
                export_done.set()

            t_engine = threading.Thread(target=engine.run)
            t_ctrl = threading.Thread(target=controller)
            t_engine.start()
            t_ctrl.start()
            self.assertTrue(export_done.wait(1.0), "Controller blocked on export_snapshot() while callback ran (deadlock)")
            t_ctrl.join(3)
            t_engine.join(3)
            self.assertFalse(t_ctrl.is_alive())
            self.assertFalse(t_engine.is_alive())
            self.assertEqual(len(exported), 1)
            self.assertEqual(exported[0]["project"], "N1 kilit döngüsü testi")
            self.assertEqual(engine.session_status, "stopped")
            self.assertFalse(engine.is_running)
            self.assertEqual(calls, [])

    def test_reentrant_submit_user_message_from_state_callback_preserves_order(self):
        import threading
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-y2-reentrant-") as tmp:
            session_dir = Path(tmp)
            paused_deliveries = []
            submitted = []
            calls = []
            paused_done = threading.Event()

            def runner(**req):
                calls.append(req["model"])
                return {"text": "Tur 1 görüşü.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe",
                        "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            def on_state(state):
                if state.get("status") == "paused":
                    if not submitted:
                        submitted.append(True)
                        ok = engine.submit_user_message("Kullanıcı sorusu?", question=True)
                        submitted[0] = ok
                    # Publish at the end of the callback handler (mirrors observer commit order).
                    paused_deliveries.append(list(state.get("pending_user_message_ids", [])))
                    if len(paused_deliveries) >= 2:
                        paused_done.set()

            clock = [1000.0]
            engine = DiscussionEngine(
                "Y2 reentrant sıralama testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                2, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                callbacks=DiscussionCallbacks(on_state_changed=on_state),
            )

            thread = threading.Thread(target=engine.run)
            thread.start()
            try:
                self.assertTrue(paused_done.wait(5), f"Expected 2 paused state deliveries, got {paused_deliveries}")
                self.assertEqual(submitted, [True])
                self.assertEqual(paused_deliveries, [[], ["M2"]])
                self.assertEqual(engine.snapshot()["pending_user_message_ids"], ["M2"])
                saved = json.loads((session_dir / "transcript.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["pending_user_message_ids"], ["M2"])
                self.assertEqual(engine.session_status, "paused")
                self.assertEqual(engine.callback_errors, [])
                self.assertEqual(len(calls), 1)
            finally:
                engine.stop()
                thread.join(5)
            self.assertFalse(thread.is_alive())

    def test_concurrent_event_producer_does_not_block_on_slow_callback(self):
        import threading
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine

        with tempfile.TemporaryDirectory(prefix="boardroom-nonblock-") as tmp:
            session_dir = Path(tmp)
            callback_entered = threading.Event()
            release_callback = threading.Event()
            delivered = []

            def on_state(state):
                if not callback_entered.is_set():
                    callback_entered.set()
                    release_callback.wait(5)
                delivered.append(list(state.get("pending_user_message_ids", [])))

            engine = DiscussionEngine(
                "Y2 bloklamayan üretici testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                1, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                callbacks=DiscussionCallbacks(on_state_changed=on_state),
            )

            t1 = threading.Thread(target=lambda: engine._route_event("wait", seconds=1, reason="Test"))
            t1.start()
            self.assertTrue(callback_entered.wait(5))

            producer_finished = threading.Event()
            t2 = threading.Thread(target=lambda: (engine.submit_user_message("Hızlı soru?", question=True), producer_finished.set()))
            t2.start()
            # Producer MUST return promptly without waiting for the slow callback in t1!
            returned_while_callback_blocked = producer_finished.wait(1.0)
            release_callback.set()
            t2.join(5)
            t1.join(5)
            self.assertTrue(returned_while_callback_blocked, "submit_user_message blocked waiting for ongoing callback")
            self.assertEqual(delivered, [[], ["M1"]])
            self.assertEqual(engine.snapshot()["pending_user_message_ids"], ["M1"])


if __name__ == "__main__":
    unittest.main()
