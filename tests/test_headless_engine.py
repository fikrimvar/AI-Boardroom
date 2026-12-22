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

    def test_delayed_round_pause_callback_error_does_not_fail_next_round_or_approved_plan(self):
        import threading
        import time
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-n2-") as tmp:
            session_dir = Path(tmp)
            round1_call_started = threading.Event()
            release_round1_call = threading.Event()
            note_state_blocked = threading.Event()
            release_note_state = threading.Event()
            pause1_entered = threading.Event()
            fail_pause1 = threading.Event()
            calls = []
            plan_accepted = []
            pause_events = []
            cb_error_names = []
            secret = "SECRET-N2-DELAYED-TOKEN"

            def runner(**req):
                calls.append(req["model"])
                if len(calls) == 1:
                    round1_call_started.set()
                    release_round1_call.wait(5)
                    return {"text": "Tur 1 görüşü.\n---META---\nGÖRÜŞ: Test | Tur1 | Gerekçe",
                            "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}
                if len(calls) == 2:
                    return {"text": "Tur 2 görüşü.\n---META---\nGÖRÜŞ: Test | Tur2 | Gerekçe",
                            "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}
                return {"text": "# Nihai Plan\nOnaylı özet.", "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            def on_state(state):
                if state.get("pending_user_message_ids") and not note_state_blocked.is_set():
                    note_state_blocked.set()
                    release_note_state.wait(5)

            def on_pause(rnd):
                pause_events.append(rnd)
                if rnd == 1:
                    pause1_entered.set()
                    fail_pause1.wait(5)
                    raise RuntimeError(f"delayed pause failure: {secret}")
                if rnd == 2:
                    plan_accepted.append(engine.request_plan("reviewed"))

            clock = [1000.0]
            engine = DiscussionEngine(
                "N2 gecikmiş duraklatma hatası testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                2, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                require_plan_approval=True,
                callbacks=DiscussionCallbacks(
                    on_state_changed=on_state,
                    on_round_paused=on_pause,
                    on_callback_error=lambda name, exc: cb_error_names.append((name, type(exc).__name__)),
                ),
            )

            t_engine = threading.Thread(target=engine.run)
            t_user = threading.Thread(target=lambda: engine.submit_user_message("Kontrol notu"))
            t_engine.start()
            try:
                self.assertTrue(round1_call_started.wait(5))
                t_user.start()
                self.assertTrue(note_state_blocked.wait(5))
                release_round1_call.set()

                # Wait until engine reaches round 1 pause and has queued on_round_paused(1) behind t_user's callback.
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (
                    engine.is_paused and engine.session_status == "paused"
                    and any(item[0] == "on_round_paused" for item in list(engine._event_queue))
                ):
                    time.sleep(0.01)
                self.assertEqual(engine.session_status, "paused")
                time.sleep(0.05)  # ensure t_engine has passed _flush_events() and entered the pause wait loop

                # Release t_user so t_user starts executing on_round_paused(1) and blocks inside it.
                release_note_state.set()
                self.assertTrue(pause1_entered.wait(5))

                # Controller resumes round 1 while on_round_paused(1) is still delayed on t_user.
                engine.resume()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (engine.is_paused and engine.session_status == "awaiting_plan"):
                    time.sleep(0.01)
                self.assertEqual(engine.session_status, "awaiting_plan")

                # Now round 1's stale on_round_paused(1) fails while round 2 is awaiting plan approval.
                fail_pause1.set()
                t_user.join(5)
                t_engine.join(5)
                self.assertFalse(t_user.is_alive())
                self.assertFalse(t_engine.is_alive())
            finally:
                release_round1_call.set()
                release_note_state.set()
                fail_pause1.set()
                engine.stop()
                if t_user.is_alive():
                    t_user.join(3)
                if t_engine.is_alive():
                    t_engine.join(3)

            self.assertEqual(pause_events, [1, 2])
            self.assertEqual(plan_accepted, [True])
            self.assertEqual(len(calls), 3)
            self.assertEqual(engine.session_status, "completed")
            self.assertEqual(engine.last_error, "")
            self.assertIn({"callback": "on_round_paused", "error_type": "RuntimeError"}, engine.callback_errors)
            self.assertIn(("on_round_paused", "RuntimeError"), cb_error_names)
            saved = json.loads((session_dir / "transcript.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "completed")
            self.assertNotIn(secret, json.dumps(saved, ensure_ascii=False))

    def test_active_round_pause_callback_error_still_fails_safely_with_privacy(self):
        import threading
        import time
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-n2-active-") as tmp:
            session_dir = Path(tmp)
            round1_call_started = threading.Event()
            release_round1_call = threading.Event()
            note_state_blocked = threading.Event()
            release_note_state = threading.Event()
            ended = []
            secret = "SECRET-ACTIVE-PAUSE-TOKEN"

            def runner(**req):
                round1_call_started.set()
                release_round1_call.wait(5)
                return {"text": "Tur 1.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe",
                        "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            def on_state(state):
                if state.get("pending_user_message_ids") and not note_state_blocked.is_set():
                    note_state_blocked.set()
                    release_note_state.wait(5)

            def on_pause(_rnd):
                raise RuntimeError(f"active pause boom: {secret}")

            clock = [1000.0]
            engine = DiscussionEngine(
                "N2 etkin duraklatma hatası testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                2, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                callbacks=DiscussionCallbacks(
                    on_state_changed=on_state,
                    on_round_paused=on_pause,
                    on_session_ended=ended.append,
                ),
            )

            t_engine = threading.Thread(target=engine.run)
            t_user = threading.Thread(target=lambda: engine.submit_user_message("Not"))
            t_engine.start()
            try:
                self.assertTrue(round1_call_started.wait(5))
                t_user.start()
                self.assertTrue(note_state_blocked.wait(5))
                release_round1_call.set()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (engine.is_paused and engine.session_status == "paused"):
                    time.sleep(0.01)
                self.assertEqual(engine.session_status, "paused")
                release_note_state.set()
                t_user.join(5)
                t_engine.join(5)
            finally:
                release_round1_call.set()
                release_note_state.set()
                engine.stop()
                if t_user.is_alive():
                    t_user.join(3)
                if t_engine.is_alive():
                    t_engine.join(3)

            self.assertEqual(engine.session_status, "failed")
            self.assertFalse(engine.is_running)
            self.assertEqual(ended, ["failed"])
            self.assertIn("on_round_paused", engine.last_error)
            self.assertNotIn(secret, engine.last_error)

    def test_run_completion_and_receiver_change_deliver_old_events_only_to_old_receiver(self):
        import threading
        import time
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-n3-") as tmp:
            session_dir = Path(tmp)
            round1_call_started = threading.Event()
            release_round1_call = threading.Event()
            note_state_blocked = threading.Event()
            release_note_state = threading.Event()
            calls = []
            old_events = {"finished": [], "ended": [], "routing": [], "states": []}
            new_events = {"finished": [], "ended": [], "routing": [], "states": []}

            def runner(**req):
                calls.append(req["model"])
                if len(calls) == 1:
                    round1_call_started.set()
                    release_round1_call.wait(5)
                    return {"text": "Tur 1.\n---META---\nGÖRÜŞ: Test | T1 | Gerekçe",
                            "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}
                if len(calls) == 2:
                    return {"text": "Tur 2.\n---META---\nGÖRÜŞ: Test | T2 | Gerekçe",
                            "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}
                if len(calls) == 3:
                    return {"text": "# İlk Özet", "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}
                return {"text": "# Yenilenen Özet", "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            def old_on_state(state):
                old_events["states"].append(state.get("status"))
                if state.get("pending_user_message_ids") and not note_state_blocked.is_set():
                    note_state_blocked.set()
                    release_note_state.wait(5)

            old_cb = DiscussionCallbacks(
                on_state_changed=old_on_state,
                on_finished=lambda summary, transcript, source: old_events["finished"].append(summary),
                on_session_ended=old_events["ended"].append,
                on_routing_event=old_events["routing"].append,
            )
            new_cb = DiscussionCallbacks(
                on_state_changed=lambda state: new_events["states"].append(state.get("status")),
                on_finished=lambda summary, transcript, source: new_events["finished"].append(summary),
                on_session_ended=new_events["ended"].append,
                on_routing_event=new_events["routing"].append,
            )

            clock = [1000.0]
            engine = DiscussionEngine(
                "N3 alıcı sahipliği ve bitiş teslimi testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                2, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                require_plan_approval=True,
                callbacks=old_cb,
            )

            t_engine = threading.Thread(target=engine.run)
            t_user = threading.Thread(target=lambda: engine.submit_user_message("Önemli not"))
            t_engine.start()
            try:
                self.assertTrue(round1_call_started.wait(5))
                t_user.start()
                self.assertTrue(note_state_blocked.wait(5))
                release_round1_call.set()

                # Drive round 1 -> round 2 -> plan approval while t_user holds the drain loop.
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (engine.is_paused and engine.session_status == "paused"):
                    time.sleep(0.01)
                self.assertEqual(engine.session_status, "paused")
                engine.resume()

                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (engine.is_paused and engine.session_status == "awaiting_plan"):
                    time.sleep(0.01)
                self.assertEqual(engine.session_status, "awaiting_plan")
                self.assertTrue(engine.request_plan("reviewed"))

                # Wait until synthesis & save_summary_result complete while old_cb is still blocked.
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and engine.session_status != "completed":
                    time.sleep(0.01)
                self.assertEqual(engine.session_status, "completed")
                self.assertEqual(len(calls), 3)

                # run() MUST finish and release engine execution without waiting indefinitely on old_cb (N4),
                # while pending op 1 events remain tracked (has_pending_events=True) and safely block new
                # operations (prepare_summary_retry / generate_summary_only) without deadlock (N3, N5).
                t_engine.join(5)
                self.assertFalse(t_engine.is_alive(), "run() blocked on slow callback instead of returning cleanly")
                self.assertFalse(engine.is_running)
                self.assertTrue(engine.has_pending_events())
                self.assertTrue(engine.has_pending_events(operation_id=1))
                self.assertEqual(engine.export_snapshot()["session_status"], "completed")
                with self.assertRaises(RuntimeError):
                    engine.prepare_summary_retry({"openai": "fake-key"}, engine.routing_config)
                with self.assertRaises(RuntimeError):
                    engine.generate_summary_only()
                engine.set_callbacks(new_cb)

                # Release old_cb: old_cb must receive op 1's on_finished & on_session_ended, never new_cb.
                release_note_state.set()
                t_user.join(5)
                self.assertFalse(t_user.is_alive())
            finally:
                release_round1_call.set()
                release_note_state.set()
                engine.stop()
                if t_user.is_alive():
                    t_user.join(3)
                if t_engine.is_alive():
                    t_engine.join(3)

            # Once pending events finish draining, op 1's completion events belong exclusively to old_cb.
            self.assertFalse(engine.is_running)
            self.assertFalse(engine.has_pending_events())
            self.assertFalse(engine.has_pending_events(operation_id=1))
            self.assertEqual(len(old_events["finished"]), 1)
            self.assertIn("# İlk Özet", old_events["finished"][0])
            self.assertEqual(old_events["ended"], ["completed"])
            self.assertEqual(new_events["finished"], [])
            self.assertEqual(new_events["ended"], [])
            self.assertEqual(new_events["states"], [])

            # Subsequent summary retry must now be accepted and deliver events ONLY to new_cb.
            old_routing_count = len(old_events["routing"])
            old_state_count = len(old_events["states"])
            engine.prepare_summary_retry({"openai": "fake-key"}, engine.routing_config)
            summary, source = engine.generate_summary_only()
            engine.save_summary_result(summary, source)
            self.assertIn("# Yenilenen Özet", summary)
            self.assertEqual(len(old_events["routing"]), old_routing_count)
            self.assertEqual(len(old_events["states"]), old_state_count)
            self.assertGreater(len(new_events["routing"]), 0)
            self.assertIn("completed", new_events["states"])

    def test_receiver_change_and_concurrent_stop_keep_event_ownership_and_no_deadlock(self):
        import threading
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-n3-interact-") as tmp:
            session_dir = Path(tmp)
            cb1_entered = threading.Event()
            release_cb1 = threading.Event()
            cb1_seen = []
            cb2_seen = []

            def cb1_state(state):
                if not cb1_entered.is_set():
                    cb1_entered.set()
                    release_cb1.wait(5)
                cb1_seen.append(list(state.get("pending_user_message_ids", [])))

            cb1 = DiscussionCallbacks(on_state_changed=cb1_state)
            cb2 = DiscussionCallbacks(on_state_changed=lambda s: cb2_seen.append(list(s.get("pending_user_message_ids", []))))

            engine = DiscussionEngine(
                "Bağımsız alıcı değişimi testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                1, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                callbacks=cb1,
            )

            t1 = threading.Thread(target=engine.checkpoint)
            t1.start()
            self.assertTrue(cb1_entered.wait(5))

            # Queue M1 BEFORE set_callbacks(cb2), then switch to cb2 and queue M2:
            # producers must NOT block, M1 stays on cb1, M2 goes to cb2.
            t2_done = threading.Event()
            t2 = threading.Thread(target=lambda: (engine.submit_user_message("Eski alıcı mesajı"), t2_done.set()))
            t2.start()
            self.assertTrue(t2_done.wait(1.0), "Producer blocked on slow callback before set_callbacks")
            engine.set_callbacks(cb2)
            t3_done = threading.Event()
            t3 = threading.Thread(target=lambda: (engine.submit_user_message("Yeni alıcı mesajı"), t3_done.set()))
            t3.start()
            self.assertTrue(t3_done.wait(1.0), "Producer blocked on slow callback after set_callbacks")
            release_cb1.set()
            t2.join(5)
            t3.join(5)
            t1.join(5)
            self.assertEqual(cb1_seen, [[], ["M1"]])
            self.assertEqual(cb2_seen, [["M1", "M2"]])

            # Also verify concurrent stop() triggered from inside a user-thread callback during run().
            call_started = threading.Event()
            release_call = threading.Event()
            stop_triggered = threading.Event()
            ended = []

            def runner(**req):
                call_started.set()
                release_call.wait(5)
                return {"text": "Yanıt.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe",
                        "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            def on_stop_state(state):
                if state.get("pending_user_message_ids") and not stop_triggered.is_set():
                    stop_triggered.set()
                    engine2.stop()
                    release_call.set()

            clock = [1000.0]
            s2_dir = session_dir / "s2"
            s2_dir.mkdir()
            engine2 = DiscussionEngine(
                "Callback içi eşzamanlı durdurma testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                2, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=s2_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                callbacks=DiscussionCallbacks(on_state_changed=on_stop_state, on_session_ended=ended.append),
            )
            t_run = threading.Thread(target=engine2.run)
            t_sub = threading.Thread(target=lambda: engine2.submit_user_message("Durdurma tetikleyici"))
            t_run.start()
            self.assertTrue(call_started.wait(5))
            t_sub.start()
            t_sub.join(5)
            t_run.join(5)
            self.assertFalse(t_sub.is_alive())
            self.assertFalse(t_run.is_alive())
            self.assertEqual(engine2.session_status, "stopped")
            self.assertFalse(engine2.is_running)
            self.assertEqual(ended, ["stopped"])

    def test_callback_waiting_on_engine_return_does_not_deadlock_across_outcomes(self):
        import threading
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-n4-") as tmp:
            base = Path(tmp)
            for outcome in ("completed", "stopped", "failed"):
                session_dir = base / outcome
                session_dir.mkdir()
                call_started = threading.Event()
                release_call = threading.Event()
                cb_waiting = threading.Event()
                op_returned = threading.Event()
                ended = []
                finished = []

                def runner(**req):
                    if not call_started.is_set():
                        call_started.set()
                        release_call.wait(5)
                    if outcome == "failed":
                        raise RuntimeError("sahte saglayici hatasi")
                    if req.get("purpose") == "summary":
                        return {"text": "# Özet", "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}
                    return {"text": "Yanıt.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe",
                            "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

                def on_state(_state):
                    if call_started.is_set() and not cb_waiting.is_set():
                        cb_waiting.set()
                        # Wait strictly until the engine operation returns (would deadlock if run() waited on us).
                        op_returned.wait(5)

                clock = [1000.0]
                engine = DiscussionEngine(
                    f"N4 {outcome} testi",
                    [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                    1, {"openai": "fake-key"},
                    summary_provider="openai", summary_model="fake-a",
                    session_path=session_dir,
                    routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                    "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                    pacer=RequestPacer(clock=lambda: clock[0]),
                    request_runner=runner,
                    callbacks=DiscussionCallbacks(
                        on_state_changed=on_state,
                        on_finished=lambda s, t, src: finished.append(s),
                        on_session_ended=ended.append,
                    ),
                )

                t_engine = threading.Thread(target=engine.run)
                t_obs = threading.Thread(target=engine.checkpoint)
                t_engine.start()
                try:
                    self.assertTrue(call_started.wait(5))
                    t_obs.start()
                    self.assertTrue(cb_waiting.wait(5))
                    if outcome == "stopped":
                        engine.stop()
                    release_call.set()
                    t_engine.join(2.0)
                    self.assertFalse(t_engine.is_alive(), f"run() deadlocked on {outcome} waiting for callback")
                    self.assertFalse(engine.is_running)
                    self.assertEqual(engine.session_status, outcome)
                    self.assertTrue(engine.has_pending_events())
                    with self.assertRaises(RuntimeError):
                        engine.prepare_summary_retry({"openai": "fake-key"}, engine.routing_config)
                    op_returned.set()
                    t_obs.join(5)
                    self.assertFalse(t_obs.is_alive())
                finally:
                    release_call.set()
                    op_returned.set()
                    engine.stop()
                    if t_obs.is_alive():
                        t_obs.join(3)
                    if t_engine.is_alive():
                        t_engine.join(3)

                self.assertFalse(engine.has_pending_events())
                self.assertEqual(ended, [outcome])
                if outcome == "completed":
                    self.assertEqual(len(finished), 1)

            # Also verify generate_summary_only() does not deadlock when a callback waits for it to return.
            sum_dir = base / "summary_retry"
            sum_dir.mkdir()
            sum_started = threading.Event()
            release_sum = threading.Event()
            cb_waiting = threading.Event()
            sum_returned = threading.Event()
            sum_out = []
            call_count = [0]

            def sum_runner(**req):
                call_count[0] += 1
                if call_count[0] == 3:
                    sum_started.set()
                    release_sum.wait(5)
                    return {"text": "# Yeni Özet", "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}
                if call_count[0] == 2:
                    return {"text": "# İlk Özet", "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}
                return {"text": "Yanıt.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe",
                        "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            def on_sum_state(_state):
                if sum_started.is_set() and not cb_waiting.is_set():
                    cb_waiting.set()
                    sum_returned.wait(5)

            clock = [1000.0]
            engine = DiscussionEngine(
                "N4 özet yenileme testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                1, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=sum_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=sum_runner,
                callbacks=DiscussionCallbacks(on_state_changed=on_sum_state),
            )
            engine.run()
            engine.prepare_summary_retry({"openai": "fake-key"}, engine.routing_config)
            t_sum = threading.Thread(target=lambda: sum_out.append(engine.generate_summary_only()))
            t_obs = threading.Thread(target=engine.checkpoint)
            t_sum.start()
            try:
                self.assertTrue(sum_started.wait(5))
                t_obs.start()
                self.assertTrue(cb_waiting.wait(5))
                release_sum.set()
                t_sum.join(2.0)
                self.assertFalse(t_sum.is_alive(), "generate_summary_only() deadlocked waiting for callback")
                self.assertFalse(engine.is_running)
                self.assertTrue(engine.has_pending_events())
                sum_returned.set()
                t_obs.join(5)
                self.assertFalse(t_obs.is_alive())
            finally:
                release_sum.set()
                sum_returned.set()
                if t_obs.is_alive():
                    t_obs.join(3)
                if t_sum.is_alive():
                    t_sum.join(3)

            self.assertFalse(engine.has_pending_events())
            self.assertEqual(len(sum_out), 1)
            self.assertIn("# Yeni Özet", sum_out[0][0])

    def test_nested_run_from_callback_and_pending_events_reject_new_operations(self):
        import threading
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-n5-") as tmp:
            session_dir = Path(tmp)
            nested_errors = []
            ended = []

            def runner(**req):
                if req.get("purpose") == "summary":
                    return {"text": "# Özet", "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}
                return {"text": "Yanıt.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe",
                        "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            def on_state(_state):
                if not nested_errors:
                    try:
                        engine.run()
                    except RuntimeError as exc:
                        nested_errors.append(str(exc))

            clock = [1000.0]
            engine = DiscussionEngine(
                "N5 iç içe işlem reddi testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                1, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                callbacks=DiscussionCallbacks(on_state_changed=on_state, on_session_ended=ended.append),
            )

            # N5-B: Calling engine.run() from inside an active checkpoint callback must be safely rejected
            # without permanently marking the session as started.
            engine.checkpoint()
            self.assertEqual(len(nested_errors), 1)
            self.assertFalse(engine.is_running)
            self.assertFalse(engine.has_pending_events())
            self.assertEqual(ended, [])

            # Once the callback finishes, a normal engine.run() must still succeed cleanly.
            engine.run()
            self.assertEqual(engine.session_status, "completed")
            self.assertEqual(ended, ["completed"])
            self.assertFalse(engine.has_pending_events())

            # N5-A: A late standalone checkpoint after run() must NOT bind to operation_id=1,
            # and while it drains, prepare_summary_retry() must still be safely rejected.
            late_entered = threading.Event()
            release_late = threading.Event()
            engine.set_callbacks(DiscussionCallbacks(
                on_state_changed=lambda _s: (late_entered.set(), release_late.wait(5))
            ))
            t_late = threading.Thread(target=engine.checkpoint)
            t_late.start()
            try:
                self.assertTrue(late_entered.wait(5))
                self.assertTrue(engine.has_pending_events())
                self.assertFalse(engine.has_pending_events(operation_id=1))
                with self.assertRaises(RuntimeError):
                    engine.prepare_summary_retry({"openai": "fake-key"}, engine.routing_config)
                with self.assertRaises(RuntimeError):
                    engine.generate_summary_only()
                release_late.set()
                t_late.join(5)
                self.assertFalse(t_late.is_alive())
            finally:
                release_late.set()
                if t_late.is_alive():
                    t_late.join(3)

            self.assertFalse(engine.has_pending_events())
            engine.prepare_summary_retry({"openai": "fake-key"}, engine.routing_config)

    def test_base_exception_in_session_ended_callback_still_clears_operation_ownership(self):
        from ai_boardroom.orchestrator import DiscussionCallbacks, DiscussionEngine
        from ai_boardroom.routing import RequestPacer

        with tempfile.TemporaryDirectory(prefix="boardroom-n6-") as tmp:
            session_dir = Path(tmp)
            call_count = [0]

            def runner(**req):
                call_count[0] += 1
                if call_count[0] == 1:
                    return {"text": "Yanıt.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe",
                            "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}
                return {"text": "# Özet", "actual_model": req["model"], "cost": 0, "finish_reason": "stop"}

            def abort_on_end(_status):
                raise SystemExit(99)

            clock = [1000.0]
            engine = DiscussionEngine(
                "N6 BaseException temizlik testi",
                [{"name": "Mimar", "role": "Test", "provider": "openai", "model": "fake-a"}],
                1, {"openai": "fake-key"},
                summary_provider="openai", summary_model="fake-a",
                session_path=session_dir,
                routing_config={"mode": "paid", "paid_enabled": True, "automatic_fallback": False,
                                "max_retries": 0, "paid_interval_seconds": 0, "backoff_seconds": 0},
                pacer=RequestPacer(clock=lambda: clock[0]),
                request_runner=runner,
                callbacks=DiscussionCallbacks(on_session_ended=abort_on_end),
            )

            # N7: wait_for_events() was removed as unnecessary blocking surface.
            self.assertFalse(hasattr(engine, "wait_for_events"))

            with self.assertRaises(SystemExit):
                engine.run()

            # Ownership and drainer state must be completely clean despite SystemExit in on_session_ended.
            self.assertEqual(engine.session_status, "completed")
            self.assertFalse(engine.is_running)
            self.assertIsNone(engine._active_operation)
            self.assertFalse(engine.has_pending_events())

            # Next summary retry must be accepted immediately; also test BaseException during summary retry.
            engine.set_callbacks(DiscussionCallbacks(on_status=lambda _msg: (_ for _ in ()).throw(SystemExit(98))))
            engine.prepare_summary_retry({"openai": "fake-key"}, engine.routing_config)
            with self.assertRaises(SystemExit):
                engine.generate_summary_only()
            self.assertFalse(engine.is_running)
            self.assertIsNone(engine._active_operation)
            self.assertFalse(engine.has_pending_events())
            engine.set_callbacks(DiscussionCallbacks())
            engine.prepare_summary_retry({"openai": "fake-key"}, engine.routing_config)


if __name__ == "__main__":
    unittest.main()
