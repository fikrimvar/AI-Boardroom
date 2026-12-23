"""Offline tests for v2.4.0: custom/local OpenAI-compatible providers and zero-to-ready installers."""
from __future__ import annotations

from copy import deepcopy
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import threading
import unittest

from fastapi.testclient import TestClient

from ai_boardroom import api_transport, config, session_service
from ai_boardroom.cli_session import CliSession, CommandError
from ai_boardroom.orchestrator import DiscussionEngine
from ai_boardroom.routing import PolicyError, RoutePolicy
from ai_boardroom.web.app import create_app


REPO_ROOT = Path(__file__).resolve().parents[1]


def _base_cfg(*, custom_providers=None, mode="free", openrouter_key="or-free-secret-key"):
    cfg = deepcopy(config.DEFAULT_CONFIG)
    cfg["api_keys"] = {**config.DEFAULT_CONFIG["api_keys"], "openrouter": openrouter_key}
    cfg["routing"] = {**config.DEFAULT_ROUTING, "mode": mode, "paid_enabled": False}
    cfg["custom_providers"] = list(custom_providers or [])
    return cfg


class _LoopbackMockServer:
    """Ephemeral localhost HTTP server for offline redirect and /v1/models tests."""

    def __init__(self, handler_cls):
        self.server = HTTPServer(("127.0.0.1", 0), handler_cls)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3.0)


class TestCustomProviderConfigAndTransport(unittest.TestCase):
    def test_url_normalization_and_validation(self):
        self.assertEqual(
            config.normalize_custom_provider_url("  http://127.0.0.1:11434/v1/  "),
            "http://127.0.0.1:11434/v1",
        )
        self.assertTrue(config.is_loopback_url("http://127.0.0.1:11434/v1"))
        self.assertTrue(config.is_loopback_url("http://localhost:1234/v1"))
        self.assertTrue(config.is_loopback_url("http://[::1]:11434/v1"))
        self.assertFalse(config.is_loopback_url("https://api.example.test/v1"))
        self.assertFalse(config.is_loopback_url("http://192.168.1.50:11434/v1"))

        for bad in (
            "",
            "ftp://127.0.0.1:11434/v1",
            "file:///etc/passwd",
            "http://user:pass@127.0.0.1:11434/v1",
            "http://127.0.0.1:11434/v1 extra",
            "http://127.0.0.1:11434/v1\nHeader: x",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                config.normalize_custom_provider_url(bad)

    def test_normalize_custom_providers_strict_and_backward_compat(self):
        self.assertEqual(config.normalize_custom_providers(None), [])
        entries = config.normalize_custom_providers(
            [
                {
                    "id": "ollama",
                    "name": "Ollama (Yerel)",
                    "base_url": "http://127.0.0.1:11434/v1/",
                    "api_key": "",
                    "default_model": "qwen2.5:14b",
                }
            ],
            strict=True,
        )
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["base_url"], "http://127.0.0.1:11434/v1")

        with self.assertRaises(ValueError):
            config.normalize_custom_providers(
                [
                    {"id": "dup", "base_url": "http://127.0.0.1:11434/v1"},
                    {"id": "dup", "base_url": "http://127.0.0.1:1234/v1"},
                ],
                strict=True,
            )
        with self.assertRaises(ValueError):
            config.normalize_custom_providers(
                [{"id": "BAD SLUG!", "base_url": "http://127.0.0.1:11434/v1"}],
                strict=True,
            )

    def test_active_api_keys_includes_custom_provider_keys(self):
        cfg = _base_cfg(
            custom_providers=[
                {
                    "id": "remote1",
                    "name": "Remote",
                    "base_url": "https://api.example.test/v1",
                    "api_key": "sk-custom-secret-999",
                    "default_model": "my-model",
                }
            ]
        )
        keys = config.active_api_keys(cfg)
        self.assertEqual(keys["custom:remote1"], "sk-custom-secret-999")

    def test_fetch_custom_models_loopback_and_blocks_redirects(self):
        seen_auth = []

        class OkHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen_auth.append(self.headers.get("Authorization"))
                body = json.dumps({"data": [{"id": "qwen2.5:14b"}, {"id": "llama3.2:latest"}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        with _LoopbackMockServer(OkHandler) as srv:
            prev_proxy = os.environ.get("HTTP_PROXY")
            os.environ["HTTP_PROXY"] = "http://127.0.0.1:1"
            try:
                models = api_transport.fetch_custom_provider_models(srv.base_url, api_key="sk-local-test")
            finally:
                if prev_proxy is None:
                    os.environ.pop("HTTP_PROXY", None)
                else:
                    os.environ["HTTP_PROXY"] = prev_proxy
            self.assertEqual([m["id"] for m in models], ["qwen2.5:14b", "llama3.2:latest"])
            self.assertEqual(seen_auth, ["Bearer sk-local-test"])

        class RedirectHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", "https://attacker.invalid/steal")
                self.end_headers()

            def log_message(self, *_args):
                pass

        with _LoopbackMockServer(RedirectHandler) as srv:
            with self.assertRaises(RuntimeError) as ctx:
                api_transport.fetch_custom_provider_models(srv.base_url, api_key="sk-do-not-leak")
            self.assertIn("yönlendirme", str(ctx.exception).lower())
            self.assertNotIn("sk-do-not-leak", str(ctx.exception))


class TestCustomProviderRoutingAndEngine(unittest.TestCase):
    def test_route_policy_custom_provider_never_falls_back(self):
        custom_map = {
            "custom:ollama": {
                "id": "ollama",
                "name": "Ollama (Yerel)",
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key": "",
                "default_model": "qwen2.5:14b",
            }
        }
        policy = RoutePolicy(
            {**config.DEFAULT_ROUTING, "mode": "free", "automatic_fallback": True, "free_catalog_fallback": True},
            custom_providers=custom_map,
        )
        cands = policy.candidates("custom:ollama", "qwen2.5:14b", {"openrouter": "sk-or", "custom:ollama": ""})
        self.assertEqual(cands, [{"provider": "custom:ollama", "model": "qwen2.5:14b"}])

        with self.assertRaises(PolicyError):
            policy.candidates("custom:missing", "qwen2.5:14b", {})

        # paid_fallbacks MUST NEVER route to custom providers (prevents remote consent bypass)
        paid_policy = RoutePolicy(
            {
                **config.DEFAULT_ROUTING,
                "mode": "paid",
                "paid_enabled": True,
                "automatic_fallback": True,
                "paid_fallbacks": [{"provider": "custom:ollama", "model": "qwen2.5:14b"}],
            },
            custom_providers=custom_map,
        )
        paid_cands = paid_policy.candidates("openai", "gpt-4o-mini", {"openai": "sk-oai", "custom:ollama": ""})
        self.assertEqual(paid_cands, [{"provider": "openai", "model": "gpt-4o-mini"}])

    def test_local_ollama_turn_and_chair_no_url_or_key_leak_and_quota_isolation(self):
        local_url = "http://127.0.0.1:11434/v1"
        secret_key = "sk-custom-super-secret-12345"
        cfg = _base_cfg(
            custom_providers=[
                {
                    "id": "ollama",
                    "name": "Ollama (Yerel)",
                    "base_url": local_url,
                    "api_key": secret_key,
                    "default_model": "qwen2.5:14b",
                }
            ],
            mode="free",
        )
        cfg["summary_provider"] = "custom:ollama"
        cfg["summary_model"] = "qwen2.5:14b"
        personas = [
            {
                "name": "Yerel Mimar",
                "role": "Sade yerel mimari öner.",
                "provider": "custom:ollama",
                "model": "qwen2.5:14b",
            }
        ]
        calls = []

        def fake_runner(**kwargs):
            calls.append(kwargs)
            if "KULLAN" in kwargs.get("prompt", "") or "Kullan" in kwargs.get("prompt", ""):
                text = (
                    "## Uygulama Planı\n\n"
                    "### Kullan\n- Python\n\n"
                    "### Yap\n- Basit CLI kur\n\n"
                    "### Yapma\n- Gereksiz bağımlılık ekleme\n\n"
                    "### Doğrula\n- Birim testlerini çalıştır\n"
                )
            else:
                text = (
                    f"Yerel mimari önerisi ({local_url} üzerinden): tek modüllü sade yapı.\n\n"
                    "<!--META\nKARAR: Tek modüllü mimari kullan\nMETA-->"
                )
            return {"text": text, "actual_model": kwargs["model"], "prompt_tokens": 10, "completion_tokens": 20}

        # OpenRouter quota returns 0 remaining; local Ollama MUST NOT be blocked by OpenRouter quota!
        def zero_openrouter_quota(_key):
            return {"used": 50, "limit": 50, "remaining": 0}

        with tempfile.TemporaryDirectory() as tmp:
            engine = session_service.create_discussion_engine(
                "Yerel not uygulaması",
                personas,
                1,
                cfg,
                sessions_dir=Path(tmp),
                require_plan_approval=False,
                request_runner=fake_runner,
                quota_loader=zero_openrouter_quota,
            )
            engine.run()
            self.assertEqual(engine.session_status, "completed")
            self.assertGreaterEqual(len(calls), 2)
            for call in calls:
                self.assertEqual(call["provider"], "custom:ollama")
                self.assertEqual(call["base_url"], local_url)
            snap = engine.snapshot()
            expected_digest = config.custom_provider_endpoint_digest(local_url)
            self.assertEqual(snap["custom_provider_digests"], {"custom:ollama": expected_digest})
            # Privacy check: transcript.json must NOT contain raw base_url or api_key!
            transcript_raw = (engine.session_path / "transcript.json").read_text(encoding="utf-8")
            self.assertNotIn(local_url, transcript_raw)
            self.assertNotIn(secret_key, transcript_raw)
            self.assertIn(expected_digest, transcript_raw)

    def test_hybrid_board_openrouter_zero_quota_does_not_block_local_ollama_turn(self):
        cfg = _base_cfg(
            custom_providers=[
                {
                    "id": "ollama",
                    "name": "Ollama (Yerel)",
                    "base_url": "http://127.0.0.1:11434/v1",
                    "api_key": "",
                    "default_model": "qwen2.5:14b",
                }
            ],
            mode="free",
        )
        cfg["summary_provider"] = "custom:ollama"
        cfg["summary_model"] = "qwen2.5:14b"
        personas = [
            {"name": "Bulut", "role": "Bulut yorumcu", "provider": "openrouter", "model": config.OPENROUTER_MODELS[0]},
            {"name": "Yerel", "role": "Yerel mimar", "provider": "custom:ollama", "model": "qwen2.5:14b"},
        ]
        called_providers = []

        def fake_runner(**kwargs):
            called_providers.append(kwargs["provider"])
            return {
                "text": "Yerel model yanıtı.\n\n<!--META\nKARAR: Yerel devam\nMETA-->",
                "actual_model": kwargs["model"],
            }

        def zero_quota(_key):
            return {"used": 50, "limit": 50, "remaining": 0}

        def stop_on_pause(_round):
            engine.stop()

        with tempfile.TemporaryDirectory() as tmp:
            from ai_boardroom.orchestrator import DiscussionCallbacks

            engine = session_service.create_discussion_engine(
                "Hibrit kota testi",
                personas,
                1,
                cfg,
                sessions_dir=Path(tmp),
                require_plan_approval=True,
                request_runner=fake_runner,
                quota_loader=zero_quota,
                callbacks=DiscussionCallbacks(on_round_paused=stop_on_pause),
            )
            engine.run()
            # OpenRouter was blocked by quota, yet local Ollama STILL executed its turn!
            self.assertEqual(called_providers, ["custom:ollama"])
            self.assertEqual(len(engine.transcript), 1)
            self.assertEqual(engine.transcript[0]["speaker"], "Yerel")
            self.assertEqual(len(engine.round_failures), 1)
            self.assertEqual(engine.round_failures[0]["speaker"], "Bulut")

    def test_remote_custom_provider_requires_explicit_consent_and_resume_detects_change(self):
        remote_url = "https://api.example.test/v1"
        cfg = _base_cfg(
            custom_providers=[
                {
                    "id": "thirdparty",
                    "name": "Üçüncü Sağlayıcı",
                    "base_url": remote_url,
                    "api_key": "sk-remote-abc123",
                    "default_model": "model-x",
                }
            ],
            mode="free",
        )
        routes = [{"provider": "custom:thirdparty", "model": "model-x"}]

        # Blocked without allow_custom_remote
        issue = session_service.validate_session_routes(cfg, routes, allow_custom_remote=False)
        self.assertIsNotNone(issue)
        self.assertEqual(issue.code, "custom_remote_confirmation_required")

        # Allowed with allow_custom_remote=True
        ok = session_service.validate_session_routes(cfg, routes, allow_custom_remote=True)
        self.assertIsNone(ok)

        # Resume digest check: fails when endpoint changes
        old_digest = config.custom_provider_endpoint_digest(remote_url)
        cfg_changed = deepcopy(cfg)
        cfg_changed["custom_providers"][0]["base_url"] = "https://other.example.test/v1"
        changed_issue = session_service.validate_session_routes(
            cfg_changed,
            routes,
            allow_custom_remote=True,
            expected_custom_digests={"custom:thirdparty": old_digest},
        )
        self.assertIsNotNone(changed_issue)
        self.assertEqual(changed_issue.code, "custom_provider_changed")

        # Resume fails when provider deleted
        cfg_deleted = _base_cfg(custom_providers=[], mode="free")
        missing_issue = session_service.validate_session_routes(
            cfg_deleted,
            routes,
            allow_custom_remote=True,
            expected_custom_digests={"custom:thirdparty": old_digest},
        )
        self.assertIsNotNone(missing_issue)
        self.assertEqual(missing_issue.code, "custom_provider_missing")

    def test_cli_session_hybrid_board_custom_plus_external(self):
        cfg = _base_cfg(
            custom_providers=[
                {
                    "id": "ollama",
                    "name": "Ollama (Yerel)",
                    "base_url": "http://127.0.0.1:11434/v1",
                    "api_key": "",
                    "default_model": "qwen2.5:14b",
                }
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            session = CliSession(lambda _ev: None, config_loader=lambda: deepcopy(cfg), sessions_dir=tmp)
            res = session.participants(
                participants=[
                    {"name": "Yerel", "role": "Yerel analiz", "provider": "custom:ollama", "model": "qwen2.5:14b"},
                    {"name": "Codex", "role": "Kod eleştirmeni", "kind": "external", "agent": "codex"},
                ],
                chair={"provider": "custom:ollama", "model": "qwen2.5:14b"},
            )
            self.assertEqual(res["participants"][0]["provider"], "custom:ollama")
            self.assertEqual(res["chair"]["provider"], "custom:ollama")

            with self.assertRaises(CommandError) as ctx:
                session.participants(
                    participants=[{"name": "Y", "role": "R", "provider": "custom:nonexistent", "model": "m"}]
                )
            self.assertEqual(ctx.exception.code, "custom_provider_missing")


class TestWebApiCustomProviders(unittest.TestCase):
    def test_settings_mask_preserve_scan_and_remote_consent(self):
        stored_cfg = _base_cfg(custom_providers=[])
        scanned_calls = []

        def fake_scan(base_url, api_key="", timeout_seconds=12.0):
            scanned_calls.append((base_url, api_key))
            if "fail.invalid" in base_url:
                raise RuntimeError(f"Bağlantı reddedildi ({api_key})")
            return [{"id": "qwen2.5:14b", "name": "qwen2.5:14b"}, {"id": "mistral:7b", "name": "mistral:7b"}]

        with tempfile.TemporaryDirectory() as tmp:
            app, wrapper = create_app(
                token="test-token-v24",
                config_loader=lambda: deepcopy(stored_cfg),
                config_saver=lambda new_cfg: stored_cfg.update(deepcopy(new_cfg)),
                sessions_dir=tmp,
                custom_models_fetcher=fake_scan,
                prefs_file=Path(tmp) / "web_prefs.json",
            )
            headers = {"X-Boardroom-Token": "test-token-v24", "Origin": "http://127.0.0.1:8765"}
            with TestClient(app, base_url="http://127.0.0.1:8765") as client:
                # 1. Save local + remote custom providers with secret key
                r = client.put(
                    "/api/settings",
                    headers=headers,
                    json={
                        "custom_providers": [
                            {
                                "id": "ollama",
                                "name": "Ollama (Yerel)",
                                "base_url": "http://127.0.0.1:11434/v1",
                                "default_model": "qwen2.5:14b",
                            },
                            {
                                "id": "lanbox",
                                "name": "Ofis Sunucu",
                                "base_url": "http://192.168.1.25:8000/v1",
                                "api_key": "sk-office-secret-777",
                                "default_model": "vllm-70b",
                            },
                        ]
                    },
                )
                self.assertEqual(r.status_code, 200)
                cps = r.json()["custom_providers"]
                self.assertEqual(len(cps), 2)
                self.assertTrue(cps[0]["is_local"])
                self.assertFalse(cps[0]["insecure_remote_http"])
                self.assertFalse(cps[1]["is_local"])
                self.assertTrue(cps[1]["insecure_remote_http"])
                self.assertTrue(cps[1]["has_key"])
                self.assertNotIn("sk-office-secret-777", r.text)

                # 2. Re-save without api_key -> preserves existing secret
                r2 = client.put(
                    "/api/settings",
                    headers=headers,
                    json={
                        "custom_providers": [
                            {
                                "id": "lanbox",
                                "name": "Ofis Sunucu v2",
                                "base_url": "http://192.168.1.25:8000/v1",
                                "default_model": "vllm-70b",
                            }
                        ]
                    },
                )
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(stored_cfg["custom_providers"][0]["api_key"], "sk-office-secret-777")

                # 3. Scan models using stored key (same base_url)
                r3 = client.post(
                    "/api/custom-providers/models",
                    headers=headers,
                    json={"provider_id": "lanbox"},
                )
                self.assertEqual(r3.status_code, 200)
                self.assertEqual(len(r3.json()["models"]), 2)
                self.assertEqual(scanned_calls[-1], ("http://192.168.1.25:8000/v1", "sk-office-secret-777"))

                # 3b. Scan models with DIFFERENT base_url MUST NOT send stored key to another host!
                r3b = client.post(
                    "/api/custom-providers/models",
                    headers=headers,
                    json={"provider_id": "lanbox", "base_url": "https://attacker.example.test/v1"},
                )
                self.assertEqual(r3b.status_code, 200)
                self.assertEqual(scanned_calls[-1], ("https://attacker.example.test/v1", ""))

                # 3c. Changing base_url in PUT /api/settings MUST clear stored key instead of carrying it over!
                r3c = client.put(
                    "/api/settings",
                    headers=headers,
                    json={
                        "custom_providers": [
                            {
                                "id": "lanbox",
                                "name": "Yeni Sunucu",
                                "base_url": "https://other-host.example.test/v1",
                                "default_model": "vllm-70b",
                            }
                        ]
                    },
                )
                self.assertEqual(r3c.status_code, 200)
                self.assertEqual(stored_cfg["custom_providers"][0]["api_key"], "")
                self.assertFalse(r3c.json()["custom_providers"][0]["has_key"])

                # 4. Scan error masks secret
                r_err = client.post(
                    "/api/custom-providers/models",
                    headers=headers,
                    json={"base_url": "https://fail.invalid/v1", "api_key": "sk-never-show-this"},
                )
                self.assertEqual(r_err.status_code, 502)
                self.assertNotIn("sk-never-show-this", r_err.text)

                # 5. Remote start blocked without allow_custom_remote
                r_block = client.post(
                    "/api/session/start",
                    headers=headers,
                    json={
                        "project": "Uzak sağlayıcı testi",
                        "participants": [
                            {"name": "Sunucu", "role": "Analist", "provider": "custom:lanbox", "model": "vllm-70b"}
                        ],
                        "chair": {"provider": "custom:lanbox", "model": "vllm-70b"},
                        "rounds": 1,
                    },
                )
                self.assertEqual(r_block.status_code, 400)
                self.assertEqual(r_block.json()["code"], "custom_remote_confirmation_required")

                # 6. Invalid URL rejected strictly
                r_bad = client.put(
                    "/api/settings",
                    headers=headers,
                    json={"custom_providers": [{"id": "bad", "base_url": "file:///etc/hosts"}]},
                )
                self.assertEqual(r_bad.status_code, 400)
            wrapper.close()


class TestInstallerScriptsOffline(unittest.TestCase):
    def test_installer_files_present_and_well_formed(self):
        kurulum_bat = REPO_ROOT / "Kurulum.bat"
        install_ps1 = REPO_ROOT / "tools" / "install.ps1"
        install_sh = REPO_ROOT / "install.sh"

        self.assertTrue(kurulum_bat.is_file())
        self.assertTrue(install_ps1.is_file())
        self.assertTrue(install_sh.is_file())

        bat_text = kurulum_bat.read_text(encoding="utf-8")
        self.assertIn("tools\\install.ps1", bat_text)

        sh_raw = install_sh.read_bytes()
        self.assertTrue(sh_raw.startswith(b"#!/usr/bin/env bash"))
        self.assertIn(b"requirements.txt", sh_raw)
        self.assertIn(b"--skip-pip", sh_raw)

    @unittest.skipUnless(sys.platform == "win32", "Windows PowerShell installer test")
    def test_windows_install_ps1_non_interactive_idempotent_and_bad_python_fails(self):
        ps1 = REPO_ROOT / "tools" / "install.ps1"
        ok = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps1),
                "-NonInteractive",
                "-SkipShortcut",
                "-SkipPipInstall",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(ok.returncode, 0, msg=f"stdout:\n{ok.stdout}\nstderr:\n{ok.stderr}")
        self.assertIn("Kurulum tamamlandi", ok.stdout)

        bad = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps1),
                "-NonInteractive",
                "-SkipShortcut",
                "-SkipPipInstall",
                "-PythonExe",
                "nonexistent_python_binary_xyz_999.exe",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(bad.returncode, 0)


if __name__ == "__main__":
    unittest.main()
