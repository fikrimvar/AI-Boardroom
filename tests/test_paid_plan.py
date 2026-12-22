from copy import deepcopy
import json
import queue
import unittest

from ai_boardroom.config import (DEFAULT_CONFIG, PAID_PLAN_CRITIC, PAID_PLAN_MODELS, PAID_PLAN_MODERATOR,
                                PAID_PLAN_SONNET, PAID_PLAN_TERRA, apply_paid_plan_preset, apply_plan_team_preset,
                                apply_technical_plan_preset)
from ai_boardroom.orchestrator import DiscussionEngine, SummaryFailed
from ai_boardroom.plan_options import filter_code_blocks, plan_review
from ai_boardroom.routing import PolicyError, RequestPacer


class PaidPlanTests(unittest.TestCase):
    def setUp(self):
        self.cfg = deepcopy(DEFAULT_CONFIG)
        apply_paid_plan_preset(self.cfg)
        self.cfg["routing"]["paid_interval_seconds"] = 0
        self.catalog = {"models": [
            {"id": identifier, "provider": "openrouter",
             "pricing": {"prompt": "0.000001", "completion": "0.000005"}}
            for identifier in sorted(PAID_PLAN_MODELS | {"another/paid"})
        ]}
        self.calls = []

    def worker(self, project="Sınıfta kitap ödünç alma", **overrides):
        def answer(**request):
            self.calls.append(request)
            if request["system_prompt"]:
                text = ("Önce sınıfta kâğıt kayıtla başlayalım.\n```python\nprint('gereksiz kod')\n```\n---META---\n"
                        "GÖRÜŞ: İlk sürüm | Kâğıt kayıt | Telefon gerektirmez")
            else:
                text = ("İlk hafta sınıfta kâğıt kayıtla başlayın, kayıtları haftalık kontrol edin "
                        "ve kayıp kitap durumunu öğretmenin onayına bırakın.")
            return {"text": text, "actual_model": request["model"], "finish_reason": "stop"}

        return DiscussionEngine(project, self.cfg["personas"], self.cfg["rounds"],
                                {"openrouter": "local-test"}, queue.Queue(),
                                summary_provider=self.cfg["summary_provider"], summary_model=self.cfg["summary_model"],
                                routing_config=self.cfg["routing"], catalog_loader=lambda: self.catalog,
                                pacer=RequestPacer(), request_runner=overrides.get("request_runner", answer),
                                discussion_options=overrides.get("discussion_options",
                                                                 {"scale": "small_team", "code": "plan_only"}),
                                require_plan_approval=overrides.get("require_plan_approval", False))

    def test_paid_permission_and_model_scope_block_before_transport(self):
        worker = self.worker()
        with self.assertRaisesRegex(PolicyError, "etkinleştirilmedi"):
            worker.call_llm(self.cfg["personas"][0], [], 1)
        worker.routing_config.update(paid_enabled=True, automatic_fallback=True,
                                     paid_fallbacks=[{"provider": "openrouter", "model": "another/paid"}])
        with self.assertRaises(PolicyError):
            worker.call_llm({**self.cfg["personas"][0], "model": "another/paid"}, [], 1)
        with self.assertRaises(PolicyError):
            worker.call_llm({**self.cfg["personas"][0], "model": "another:free"}, [], 1)
        worker.completed_rounds = self.cfg["rounds"]
        with self.assertRaises(SummaryFailed):
            worker.synthesize("openrouter", "another/paid")
        self.assertEqual(self.calls, [])

    def test_paid_roles_can_share_a_model_and_choose_the_moderator_independently(self):
        self.cfg["rounds"] = 1
        self.cfg["routing"]["paid_enabled"] = True
        first, second = self.cfg["personas"]
        first["role"], second["role"] = "Erişilebilirlik uzmanı", "Maliyet uzmanı"
        first["model"] = second["model"] = PAID_PLAN_MODERATOR

        for moderator in sorted(PAID_PLAN_MODELS):
            with self.subTest(moderator=moderator):
                self.cfg["summary_model"] = moderator
                self.calls.clear()
                worker = self.worker()
                worker.run()
                self.assertEqual(worker.session_status, "completed", worker.last_error)
                self.assertEqual([call["model"] for call in self.calls],
                                 [PAID_PLAN_MODERATOR, PAID_PLAN_MODERATOR, moderator])
                for call, persona in zip(self.calls, (first, second)):
                    self.assertIn(persona["role"], call["system_prompt"])
                self.assertIsNone(self.calls[-1]["system_prompt"])

    def test_optional_paid_models_follow_explicit_role_assignments(self):
        self.cfg["rounds"] = 1
        self.cfg["routing"]["paid_enabled"] = True
        planner, architect = self.cfg["personas"]
        self.assertNotIn(PAID_PLAN_SONNET, {planner["model"], architect["model"], self.cfg["summary_model"]})
        self.assertNotIn(PAID_PLAN_TERRA, {planner["model"], architect["model"], self.cfg["summary_model"]})
        choices = [(PAID_PLAN_SONNET, PAID_PLAN_TERRA), (PAID_PLAN_TERRA, PAID_PLAN_SONNET)]
        choices.extend((model, model) for model in sorted(PAID_PLAN_MODELS - {planner["model"], architect["model"],
                                                                           PAID_PLAN_MODERATOR, PAID_PLAN_SONNET,
                                                                           PAID_PLAN_TERRA}))
        for participant_model, moderator_model in choices:
            with self.subTest(participant=participant_model, moderator=moderator_model):
                self.calls.clear()
                architect["model"] = participant_model
                self.cfg["summary_model"] = moderator_model
                worker = self.worker()
                worker.run()
                self.assertEqual(worker.session_status, "completed", worker.last_error)
                self.assertEqual([call["model"] for call in self.calls], [planner["model"], participant_model, moderator_model])
                self.assertEqual(worker.role_models[architect["name"]]["actual_model"], participant_model)
                self.assertIn(moderator_model, worker.summary_source)
                self.assertFalse(any(call.get("reasoning_enabled") is False for call in self.calls))

    def test_team_presets_apply_explicit_rosters_without_changing_billing_or_token_controls(self):
        cases = (
            ("economy", ("google/gemini-3.1-flash-lite", "anthropic/claude-haiku-5.5", "openai/gpt-5.4-mini",
                         "openai/gpt-6.2-sol"), "individual"),
            ("technical", ("openai/gpt-6.1-terra", "anthropic/claude-sonnet-5.5", "openai/gpt-6.2-sol",
                           "google/gemini-4-neon"), "small_team"),
            ("expert", ("google/gemini-4-neon", "anthropic/claude-opus-5.5", "openai/gpt-6.2-sol",
                        "anthropic/claude-opus-5.5"), "organization"),
        )
        for paid_enabled in (False, True):
            for key, models, scale in cases:
                with self.subTest(preset=key, paid_enabled=paid_enabled):
                    cfg = deepcopy(self.cfg)
                    cfg["routing"]["paid_enabled"] = paid_enabled
                    routing_before = deepcopy(cfg["routing"])
                    cfg["discussion_options"] = {"scale": "organization", "code": "plan_only",
                                                 "detail": "detailed", "output_limit": 16000}
                    apply_plan_team_preset(cfg, key)
                    self.assertEqual(cfg["routing"], routing_before)
                    self.assertEqual(cfg["rounds"], 2)
                    self.assertEqual(cfg["summary_provider"], "openrouter")
                    self.assertEqual([p["name"] for p in cfg["personas"]], ["Planlayıcı", "Mimar", "Ürün-UX"])
                    self.assertEqual(tuple([p["model"] for p in cfg["personas"]] + [cfg["summary_model"]]), models)
                    self.assertTrue(set(models) <= PAID_PLAN_MODELS)
                    self.assertEqual(cfg["discussion_options"], {"scale": scale, "code": "plan_only",
                                                                 "detail": "balanced", "output_limit": 16000})

    def test_technical_preset_keeps_billing_policy_and_calls_the_chair_after_approval(self):
        routing_before = deepcopy(self.cfg["routing"])
        apply_technical_plan_preset(self.cfg)
        self.assertEqual(self.cfg["routing"], routing_before)
        self.assertEqual(self.cfg["rounds"], 2)
        self.assertEqual(self.cfg["discussion_options"], {"scale": "small_team", "detail": "balanced",
                                                           "output_limit": 0, "code": "short_example"})
        self.assertEqual([p["name"] for p in self.cfg["personas"]], ["Planlayıcı", "Mimar", "Ürün-UX"])
        self.assertEqual(self.cfg["summary_model"], PAID_PLAN_TERRA)
        locked_worker = self.worker()
        with self.assertRaises(PolicyError):
            locked_worker.call_llm(self.cfg["personas"][0], [], 1)
        self.assertEqual(self.calls, [])

        self.cfg["routing"]["paid_enabled"] = True
        options = self.cfg["discussion_options"]
        worker = self.worker(discussion_options=options, require_plan_approval=True)
        pauses = []

        def review(number):
            pauses.append((number, len(self.calls), worker.session_status))
            if worker.session_status == "awaiting_plan":
                worker.request_plan()
            else:
                worker.resume()

        worker.callbacks.on_round_paused = review
        worker.run()
        self.assertEqual(worker.session_status, "completed", worker.last_error)
        self.assertEqual(pauses, [(1, 3, "paused"), (2, 6, "awaiting_plan")])
        expected_roles = ["google/gemini-3.1-flash-lite", PAID_PLAN_SONNET, PAID_PLAN_MODERATOR]
        self.assertEqual([call["model"] for call in self.calls], expected_roles * 2 + [PAID_PLAN_TERRA])

    def test_two_rounds_share_the_framework_and_call_moderator_once(self):
        self.cfg["routing"]["paid_enabled"] = True
        worker = self.worker()
        worker.callbacks.on_round_paused = lambda _round: worker.resume()
        worker.run()
        self.assertEqual(worker.session_status, "completed", worker.last_error)
        planner, critic = (p["model"] for p in self.cfg["personas"])
        self.assertEqual([call["model"] for call in self.calls],
                         [planner, critic, planner, critic, self.cfg["summary_model"]])
        for call in self.calls[:4]:
            self.assertIn("2–5 kişinin", call["system_prompt"])
            self.assertIn("Kaynak kod", call["system_prompt"])
            self.assertIn("gerekli uygulama ayrıntısını", call["system_prompt"])
            self.assertIn("Kullanıcı madde sınırı koymadıysa gerekli sayıda madde kullan", call["system_prompt"])
            self.assertEqual(call["max_output_tokens"], 6000 if call["model"] == PAID_PLAN_CRITIC else 4000)
            if call["model"] == PAID_PLAN_CRITIC:
                self.assertIs(call["reasoning_enabled"], False)
            else:
                self.assertNotIn("reasoning_enabled", call)
        self.assertIn("Önce sınıfta kâğıt kayıtla başlayalım.", self.calls[2]["prompt"])
        for call in self.calls:
            self.assertNotIn("gereksiz kod", call["prompt"])
        for message in worker.transcript:
            self.assertNotIn("gereksiz kod", message["text"])
        self.assertEqual(len(worker.opinions), 4)
        self.assertIn("2–5 kişinin", self.calls[4]["prompt"])
        self.assertIn("Kaynak kod", self.calls[4]["prompt"])
        for required in ("somut çıktıyı", "Adımları bağımlılık sırasına koy", "gözlemlenebilir beklenen sonuçla",
                         "bağlantı kapalıyken", "ayrı adım numarası verme", "Emir kipi kullan",
                         "teknoloji yığınını", "açıkça kapsam dışı bırak", "\n## Kullan\n## Yap\n## Yapma\n## Doğrula\n"):
            self.assertIn(required, self.calls[4]["prompt"])
        self.assertIn("Kullanıcının adım ve risk sınırlarına öncelik ver.", self.calls[4]["prompt"])
        records = json.loads(self.calls[4]["prompt"].split("Ek müzakere kayıtları: ", 1)[1])
        self.assertEqual([entry["mesaj"] for entry in records["son_tam_kurul_yanitlari"]], ["M3", "M4"])
        self.assertEqual(self.calls[4]["max_output_tokens"], 8000)
        self.assertEqual(worker.snapshot()["discussion_options"],
                         {"scale": "small_team", "code": "plan_only", "detail": "auto", "output_limit": 0})
        self.assertEqual(worker.snapshot()["resolved_plan_detail"], "balanced")
        self.assertIn("İlk hafta sınıfta kâğıt kayıtla başlayın", worker.summary_text)

    def test_implementation_requirements_apply_to_software_and_classroom_topics(self):
        self.cfg["rounds"] = 1
        self.cfg["routing"]["paid_enabled"] = True
        cases = (
            ("Çevrimdışı kelime eşleştirme oyunu. En fazla üç adım ve bir risk yazın.",
             "Teslim edin: çevrimdışı açılan index.html."),
            ("On dakikalık sınıf içi kelime etkinliği", "Teslim edin: üç kelime kartı ve öğretmen yönergesi."),
            ("Bir okulun cihaz ödünç verme sistemini planlayın. İki görevli bağlantı kesildiğinde de teslim ve iade kaydı girebilsin. "
             "Bağlantı dönünce kayıtlar birleştirilsin. Yönetici stok durumunu ve geciken iadeleri görebilsin. "
             "İlk sürümü iki kişi geliştirecek ve ücretli servis kullanılmayacak. Kod vermeden bir uygulama planı hazırlayın.",
             "Ödünç alma, iade ve eşitleme akışlarını içeren bir plan teslim edin."),
        )
        for topic, task in cases:
            with self.subTest(topic=topic):
                self.calls.clear()

                def answer(**request):
                    self.calls.append(request)
                    text = ("Kısa görüş.\n---META---\nGÖRÜŞ: Başlangıç | Üç kelime | Süreye uyar"
                            if request["system_prompt"] else task)
                    return {"text": text}

                worker = self.worker(topic, request_runner=answer)
                worker.run()
                self.assertEqual(worker.session_status, "completed", worker.last_error)
                self.assertEqual(len(self.calls), 3)
                for call in self.calls[:2]:
                    self.assertIn(topic, call["system_prompt"])
                    self.assertIn("gerekli girdi, adım sırası", call["system_prompt"])
                    self.assertIn("Karşı görüşün yoksa KARŞI satırı ekleme", call["system_prompt"])
                    self.assertIn("yalnızca ---META--- altına yaz", call["system_prompt"])
                    self.assertIn("özet tablolarını tekrarlama", call["system_prompt"])
                summary_prompt = self.calls[-1]["prompt"]
                self.assertIn(topic, summary_prompt)
                self.assertIn("Konu etkileşimli bir yazılımsa", summary_prompt)
                self.assertIn("Konu ders, etkinlik, belge veya iş süreciyse", summary_prompt)
                self.assertIn("Zorunlu veri veya izin eksikse", summary_prompt)
                self.assertIn("fiili cümlenin sonunda yaz", summary_prompt)
                for prompt in (self.calls[0]["system_prompt"], summary_prompt):
                    for rule in ("Kritik akışı baştan sona yürüt", "değişen veriyi ve sonraki durumu",
                                 "yeniden başlatmayı ve hata veya erişim sorunu sonrası devamı", "Varsayım:"):
                        self.assertIn(rule, prompt)
                self.assertIn(task, worker.summary_text)

    def test_truncated_summary_auto_retries_once_with_doubled_limit_and_preserves_usage(self):
        self.cfg["routing"].update(paid_enabled=True, max_retries=2, automatic_fallback=True)

        def truncated(**request):
            self.calls.append(request)
            return {"text": "Eksik plan", "finish_reason": "length",
                    "completion_tokens": request["max_output_tokens"]}

        worker = self.worker(request_runner=truncated, discussion_options={"detail": "short"})
        worker.completed_rounds = self.cfg["rounds"]
        with self.assertRaisesRegex(SummaryFailed, "token sınırında"):
            worker.synthesize()
        self.assertEqual([call["max_output_tokens"] for call in self.calls], [1600, 8000])
        self.assertEqual([call["model"] for call in self.calls], [self.cfg["summary_model"]] * 2)
        self.assertEqual([err["reason"] for err in worker.api_errors], ["output_limit", "output_limit"])
        self.assertEqual([call["completion_tokens"] for call in worker.api_calls], [1600, 8000])
        retries = [e for e in worker.routing_events if e["event"] == "retry"]
        self.assertEqual(len(retries), 1)
        self.assertEqual((retries[0]["reason"], retries[0]["output_token_limit"]), ("output_limit", 8000))

    def test_detailed_summary_manual_retry_grows_from_last_cutoff_and_stops_at_ceiling(self):
        self.cfg["routing"]["paid_enabled"] = True

        def answer(**request):
            self.calls.append(request)
            if len(self.calls) < 4:
                return {"text": "Kesik plan", "finish_reason": "length"}
            return {"text": "Detaylı plan.", "finish_reason": "stop"}

        worker = self.worker(request_runner=answer, discussion_options={"scale": "organization"})
        worker.completed_rounds = self.cfg["rounds"]
        with self.assertRaises(SummaryFailed):
            worker.synthesize()
        self.assertEqual(len(self.calls), 2)
        worker.synthesize()
        self.assertEqual([call["max_output_tokens"] for call in self.calls], [10000, 20000, 40000, 64000])
        self.assertEqual([call["output_token_limit"] for call in worker.api_calls], [10000, 20000, 40000, 64000])
        self.assertIn("gerekli sayıda adım ve alt adım", self.calls[0]["prompt"])
        self.assertNotIn("en fazla 8 öncelikli adım", self.calls[0]["prompt"])

        # Already at 64.000 ceiling: do not waste a duplicate call at the exact same limit.
        self.calls.clear()
        capped = self.worker(request_runner=lambda **req: (self.calls.append(req) or {"text": "Kesik", "finish_reason": "length"}),
                             discussion_options={"detail": "detailed", "output_limit": 64000})
        capped.completed_rounds = self.cfg["rounds"]
        with self.assertRaises(SummaryFailed):
            capped.synthesize()
        self.assertEqual([call["max_output_tokens"] for call in self.calls], [64000])

    def test_explicit_detail_can_expand_an_individual_project(self):
        self.cfg["routing"]["paid_enabled"] = True
        worker = self.worker(discussion_options={"scale": "individual", "detail": "detailed"})
        worker.call_llm(self.cfg["personas"][0], [], 1)
        self.assertEqual(self.calls[0]["max_output_tokens"], 6500)
        self.assertIn("uygulanabilecek ayrıntıda", self.calls[0]["system_prompt"])
        worker.completed_rounds = worker.last_full_round = worker.rounds
        worker.transcript.append({"round": worker.rounds, "speaker": "Planlayıcı", "message_id": "M1",
                                  "text": "İlk teknik karar. " + "Gerekçeli metin. " * 200 + "Son kabul koşulu."})
        worker.synthesize()
        prompt = self.calls[-1]["prompt"]
        records = json.loads(prompt.split("Ek müzakere kayıtları: ", 1)[1])
        excerpt = records["son_tam_kurul_yanitlari"][0]["gorus"]
        self.assertTrue(excerpt.startswith("İlk teknik karar.") and excerpt.endswith("Son kabul koşulu."))
        self.assertEqual(len(excerpt), 2400)
        self.assertIn("Kullanıcı risk istediyse istenen sayıda somut risk yaz.", prompt)

    def test_plan_review_preserves_coverage_across_default_and_custom_formats(self):
        cases = (
            (True, "## Kullan\nYerel SQLite kullanın.\n## Yap\nOturumu çevrimdışı başlatın.\n"
                   "## Yapma\nHarici servis eklemeyin.\n## Doğrula\nOturumu çevrimdışı açın.",
             "Kullan | Yerel SQLite kullanın.", "Doğrula | Oturumu çevrimdışı açın."),
            (False, "Masa başında beş dakika kâğıt üzerinde çalışın. Sonucu üç doğru eşleştirmeyle doğrulayın.",
             "Metin | beş dakika kâğıt üzerinde çalışın", "Metin | üç doğru eşleştirmeyle doğrulayın"),
        )
        for default_format, task, goal, acceptance in cases:
            with self.subTest(default_format=default_format):
                answer = (task + "\n### **---PLAN-KONTROL---**\n"
                          f"**KAPSAM:** K0 | KARSILANDI | {goal}\n"
                          f"KAPSAM: K1 | KARSILANDI | {acceptance}")
                result = plan_review(answer, {"K0": "Hedef", "K1": "Madde"}, default_format)
                self.assertEqual(result, (task, []))

    def test_plan_review_accepts_turkish_statuses_and_text_casing(self):
        task = ("## KULLANIM\nYerel bir dosya kullanın.\n## YAP\nİnternet kapalıyken açın.\n"
                "## YAPMA\nSunucu eklemeyin.\n## DOĞRULA\nÖrnek kaydı açın.\n"
                "KULLANICI KARARI BEKLİYOR. İLK SÜRÜM ORTAMI SEÇİLMELİ.")
        cases = (
            (("KARŞILANDI", "AÇIK", "BİLGİ"), "internet kapalıyken açın."),
            (("KARSILANDI", "ACIK", "BILGI"), "i\u0307nternet kapalıyken açın."),
        )
        for statuses, quote in cases:
            with self.subTest(statuses=statuses):
                covered, pending, info = statuses
                answer = (task + "\n---PLAN-KONTROL---\n"
                          f"KAPSAM: K0 | {covered} | Yap | {quote}\n"
                          f"KAPSAM: K1 | {pending} | ilk sürüm ortamı seçilmeli.\n"
                          f"KAPSAM: M1 | {info} | Bu mesaj yalnızca örnek içeriyor.")
                result = plan_review(answer, {"K0": "Hedef", "K1": "Madde", "M1": "Not"}, True)
                self.assertEqual(result, (task, ["Kullanıcı kararı bekliyor (K1): ilk sürüm ortamı seçilmeli."]))

    def test_plan_review_accepts_polite_headings_and_quoted_evidence(self):
        task = ("Kullanın:\nYerel bir dosya kullanın.\n## Yapın:\n1. Oturumu çevrimdışı başlatın.\n"
                "## Yapmayın:\nHarici servis eklemeyin.\n## Doğrulayın:\nOturumu çevrimdışı açın.")
        answer = (task + "\n---PLAN-KONTROL---\n"
                  'KAPSAM: K0 | KARŞILANDI | Kullanın: | "Yerel bir dosya kullanın."\n'
                  "KAPSAM: K1 | KARŞILANDI | Yap #1 | 'Oturumu çevrimdışı başlatın.'\n"
                  "KAPSAM: K2 | KARŞILANDI | Yapmayın | “Harici servis eklemeyin.”\n"
                  'KAPSAM: K3 | KARŞILANDI | Doğrulayın | "Oturumu çevrimdışı açın."\n'
                  'KAPSAM: K4 | KARŞILANDI | Yapmayın | "Harici servis ekleyin."')
        diagnostics = {}
        clean, notes = plan_review(answer, dict.fromkeys((f"K{i}" for i in range(5)), "Madde"), True,
                                   diagnostics=diagnostics)
        self.assertEqual(clean, task)
        self.assertEqual(notes, ["Plan bölümü, adımı veya alıntısı eşleşmedi: K4"])
        self.assertEqual([check["result"] for check in diagnostics["checks"].values()],
                         ["matched", "matched", "matched", "matched", "quote_not_at_location"])

    def test_plan_review_separates_missing_block_records_sections_and_declared_gaps(self):
        task = ("## Kullan\nYerel dosya kullanın.\n## Yap\n1. Fotoğraf ekleyin.\n2. Metni kopyalayın.\n"
                "## Yapma\nFotoğraf eklemeyin.\n## Doğrula\nKopyayı kontrol edin.")
        requirements = dict.fromkeys(("K0", "K1", "K2", "K3", "K4", "K5"), "Madde")
        clean, notes = plan_review(task, requirements, True)
        self.assertEqual(clean, task)
        self.assertEqual(len(notes), 1)
        self.assertIn("Plan kontrol bloğu bulunamadı", notes[0])
        answer = (task + "\n---PLAN-KONTROL---\n"
                  "KAPSAM: K0 | KARŞILANDI | Yap #2 | Metni kopyalayın.\n"
                  "KAPSAM: K1 | KARŞILANDI | Yap #1 | Fotoğraf eklemeyin.\n"
                  "KAPSAM: K2 | KARŞILANDI | Yap #6 | Yerel dosya kullanın.\n"
                  "KAPSAM: K3 | EKSİK | Çevrimdışı davranış tarif edilmedi.\n"
                  "KAPSAM: K4 | KARŞILANDI | Yap\n"
                  "KAPSAM: K4 | KARŞILANDI | Yap #2 | Metni kopyalayın.")
        clean, notes = plan_review(answer, requirements, True)
        self.assertEqual(clean, task)
        self.assertEqual(notes, [
            "Başkanın eksik bildirdiği istek (K3): Çevrimdışı davranış tarif edilmedi.",
            "Kapsam kaydı eksik: K5",
            "Kapsam kaydı hatalı veya yinelenmiş: K4",
            "Plan bölümü, adımı veya alıntısı eşleşmedi: K1, K2",
        ])
        custom = "Katılımcılara basılı bir kontrol listesi verin."
        answer = custom + "\n---PLAN-KONTROL---\nKAPSAM: K0 | KARŞILANDI | Metin | basılı bir kontrol listesi verin."
        self.assertEqual(plan_review(answer, {"K0": "Hedef"}, False), (custom, []))

    def test_plan_review_accepts_list_prefixes_delimiters_and_wrapped_ids(self):
        task = "## Yap\n1. İstekleri kaydedin."
        records = (
            "KAPSAM: [K0] | KARŞILANDI | Yap 1 | İstekleri kaydedin.",
            "* KAPSAM: #K1 | KARŞILANDI | Yap 1 | İstekleri kaydedin.",
            "1. KAPSAM: K2 | KARŞILANDI | Yap 1 | İstekleri kaydedin.",
            "KAPSAM | K3 | KARŞILANDI | Yap 1 | İstekleri kaydedin.",
            "• **KAPSAM:** [#K4] | KARŞILANDI | Yap 1 | İstekleri kaydedin.",
            "- KAPSAM | K5 | KARŞILANDI | Yap 1 | İstekleri kaydedin.",
        )
        diagnostics = {}
        result = plan_review(task + "\n---PLAN-KONTROL---\n" + "\n".join(records),
                             dict.fromkeys((f"K{i}" for i in range(len(records))), "Madde"), False,
                             diagnostics=diagnostics)
        self.assertEqual(result, (task, []))
        self.assertEqual(diagnostics["invalid_line_count"], 0)
        self.assertEqual(diagnostics["invalid_lines"], [])
        self.assertTrue(all(record["result"] == "matched" for record in diagnostics["checks"].values()))

    def test_plan_review_records_only_first_five_rejected_lines(self):
        task = "İstekleri kaydedin."
        rejected = ["  * KAPSAM: [K99] | BİLGİ | Bilinmeyen kimlik.",
                    "KAPSAM K0 | BİLGİ | Ayırıcı eksik.",
                    "KAPSAM2: K0 | BİLGİ | Etiket yanlış.",
                    "KAPSAM | K#0 | BİLGİ | Kimlik yanlış.",
                    "- Başka bir satır.", "Altıncı satır.", "Yedinci satır."]
        diagnostics = {}
        clean, notes = plan_review(task + "\n---PLAN-KONTROL---\n" + "\n".join(rejected) + "\n\n"
                                   "KAPSAM: K0 | KARŞILANDI | Metin | İstekleri kaydedin.",
                                   {"K0": "Hedef"}, False, diagnostics=diagnostics)
        self.assertEqual(clean, task)
        self.assertEqual(diagnostics["checks"]["K0"]["result"], "matched")
        self.assertEqual(diagnostics["invalid_line_count"], 7)
        self.assertEqual(diagnostics["invalid_lines"], rejected[:5])
        self.assertEqual(len(notes), 1)

    def test_plan_review_normalizes_step_locations_and_records_precise_failure_reasons(self):
        task = ("Kullan:\nYerel bir dosya.\nYap:\n1. İstekleri kaydedin.\n2. Kararları yazın.\n"
                "Yapma:\nVerileri dışarı göndermeyin.\nDoğrula:\nDosyayı açın.")
        answer = (task + "\n---PLAN-KONTROL---\n"
                  "KAPSAM: K0 | KARŞILANDI | Yap 1 | İstekleri kaydedin.\n"
                  "KAPSAM: K1 | KARŞILANDI | Yap #1 | İstekleri kaydedin.\n"
                  "KAPSAM: K2 | KARŞILANDI | Adım 1 | İstekleri kaydedin.\n"
                  "KAPSAM: K3 | KARŞILANDI | Yap 3 | İstekleri kaydedin.\n"
                  "KAPSAM: K4 | KARŞILANDI | Adım 1 | Kararları yazın.")
        diagnostics = {}
        clean, notes = plan_review(answer, dict.fromkeys((f"K{i}" for i in range(5)), "Madde"), True,
                                   diagnostics=diagnostics)
        self.assertEqual(clean, task)
        self.assertEqual(notes, ["Plan bölümü, adımı veya alıntısı eşleşmedi: K3, K4"])
        checks = diagnostics["checks"]
        self.assertEqual([checks[f"K{i}"]["normalized_location"] for i in range(3)], ["yap #1"] * 3)
        self.assertEqual([check["result"] for check in checks.values()],
                         ["matched", "matched", "matched", "location_not_found", "quote_not_at_location"])

    def test_selected_output_limit_is_independent_of_plan_detail_and_extends_deadline(self):
        self.cfg["rounds"] = 1
        self.cfg["routing"]["paid_enabled"] = True
        worker = self.worker(discussion_options={"detail": "short", "output_limit": 16000})
        worker.run()
        self.assertEqual(worker.session_status, "completed", worker.last_error)
        self.assertEqual([call["max_output_tokens"] for call in self.calls], [16000] * 3)
        self.assertEqual([call["timeout_seconds"] for call in self.calls], [240] * 3)
        for attempt in (e for e in worker.routing_events if e["event"] == "attempt"):
            self.assertEqual((attempt["output_token_limit"], attempt["timeout_seconds"]), (16000, 240))
        self.assertEqual(worker.snapshot()["discussion_options"]["output_limit"], 16000)

    def test_balanced_sonnet_budget_leaves_haiku_and_manual_choice_independent(self):
        self.cfg["routing"]["paid_enabled"] = True
        apply_technical_plan_preset(self.cfg)
        worker = self.worker(discussion_options=self.cfg["discussion_options"])
        architect = self.cfg["personas"][1]
        worker.call_llm(architect, [], 1)
        worker.call_llm({**architect, "name": "Eleştirmen", "model": PAID_PLAN_CRITIC}, [], 1)
        worker.discussion_options["output_limit"] = 16000
        worker.call_llm(architect, [], 2)
        self.assertEqual([call["max_output_tokens"] for call in self.calls], [8000, 6000, 16000])

    def test_reasoning_models_use_profile_budgets_and_chair_effort_on_paid_requests(self):
        self.cfg["routing"]["paid_enabled"] = True
        low_tier = ("anthropic/claude-haiku-5.5", "meta/muse-ember")
        higher_tier = ("google/gemini-4-neon", "anthropic/claude-opus-5.5", "openai/gpt-6.2-astra",
                       "anthropic/claude-fable-5.2", "openai/gpt-6.2-sol")
        for detail in ("balanced", "detailed"):
            for model in (*low_tier, *higher_tier):
                with self.subTest(detail=detail, model=model):
                    self.calls.clear()
                    worker = self.worker(discussion_options={"detail": detail})
                    worker.call_llm({**self.cfg["personas"][0], "model": model}, [], 1)
                    worker.completed_rounds = worker.rounds
                    worker.synthesize(model=model)
                    is_low = model in low_tier
                    participant_limit = 8000 if detail == "balanced" else 12000 if is_low else 16000
                    self.assertEqual([call["max_output_tokens"] for call in self.calls],
                                     [participant_limit, participant_limit if is_low else 16000])
                    self.assertEqual([call.get("reasoning_effort") for call in self.calls],
                                     ["low", "low"] if is_low else [None, "medium"])
                    self.assertTrue(all(call.get("reasoning_enabled") is None for call in self.calls))
                    self.assertEqual(worker.api_calls[-1]["output_token_limit"], self.calls[-1]["max_output_tokens"])

    def test_explicit_tavan_is_applied_to_a_high_reasoning_chair(self):
        self.cfg["routing"]["paid_enabled"] = True
        worker = self.worker(discussion_options={"detail": "detailed", "output_limit": 8000})
        worker.completed_rounds = worker.rounds
        worker.synthesize(model="google/gemini-4-neon")
        self.assertEqual(self.calls[0]["max_output_tokens"], 8000)
        self.assertEqual(self.calls[0]["reasoning_effort"], "medium")

    def test_unanswered_user_question_stays_open_until_a_role_replies(self):
        self.cfg["routing"]["paid_enabled"] = True
        self.cfg["rounds"] = 1
        events = []

        def answer(**request):
            self.calls.append(request)
            if request["system_prompt"] is None:
                return {"text": "Doğrulanabilir uygulama görevi."}
            text = "Bir uygulama görüşü.\n---META---\nGÖRÜŞ: Kayıt | Tek sıra | İzlenebilirlik"
            if request["prompt"].startswith("Tur 2/"):
                text += "\nYANIT: Q1 | Veri güncellemesini sıra kuyruğundan tek işlemle yapın."
            return {"text": text}

        worker = self.worker("Dağıtık veri işleme süreci", request_runner=answer, require_plan_approval=True)
        worker.submit_user_message("İki işçi aynı kaydı nasıl güncelleyecek?")
        self.assertEqual(worker.transcript[0]["user_question_id"], "Q1")

        def review(round_number):
            events.append((round_number, worker.unanswered_user_question_ids(), len(self.calls)))
            if round_number == 1 and not worker.request_plan():
                worker.request_extra_round([self.cfg["personas"][1]["name"]])
            elif round_number == 2:
                worker.request_plan()
            if worker.is_paused:
                worker.stop()

        worker.callbacks.on_round_paused = review
        worker.run()
        self.assertEqual(worker.session_status, "completed", worker.last_error)
        self.assertEqual(events, [(1, ["Q1"], 2), (2, [], 3)])
        for call in self.calls[:3]:
            self.assertIn("Önce yanıtlanacak kullanıcı soruları: Q1", call["prompt"])
        question = worker.questions[0]
        self.assertEqual(question["answered_by"], self.cfg["personas"][1]["name"])
        self.assertIn(question["answer"], self.calls[-1]["prompt"])

    def test_board_question_records_two_role_answers_in_one_round_and_sends_both_to_moderator(self):
        self.cfg["routing"]["paid_enabled"] = True
        self.cfg["rounds"] = 1

        def answer(**request):
            self.calls.append(request)
            if request["system_prompt"] is None:
                return {"text": "Uygulama görevi."}
            if len(self.calls) == 1:
                records = "YANIT: Q1 | Yerel arşiv oluşturun."
            else:
                records = ("YANIT: Q1 | Geri yüklemeyi test edin.\n"
                           "YANIT: Q1 | Yinelenen metin.\nYANIT: Q99 | Kimlik geçersiz.")
            return {"text": "Uygulama görüşü.\n---META---\nGÖRÜŞ: Arşiv | Yerel kayıt | Kurulum kolay\n" + records}

        worker = self.worker(request_runner=answer)
        worker.submit_user_message("Arşiv nasıl korunur?", question=True)
        worker.run()
        saved = worker.snapshot()
        self.assertEqual(worker.session_status, "completed", worker.last_error)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(worker.unanswered_user_question_ids(), [])
        question = saved["questions"][0]
        self.assertEqual(question["answer"], "Yerel arşiv oluşturun.")
        self.assertEqual([reply["speaker"] for reply in question["answers"]],
                         [persona["name"] for persona in self.cfg["personas"]])
        self.assertEqual([reply["text"] for reply in question["answers"]],
                         ["Yerel arşiv oluşturun.", "Geri yüklemeyi test edin."])
        self.assertIn("Yerel arşiv oluşturun.", self.calls[-1]["prompt"])
        self.assertIn("Geri yüklemeyi test edin.", self.calls[-1]["prompt"])
        self.assertEqual(len(saved["meta_warnings"]), 2)
        self.assertIn("yinelenen soru yanıtı (Q1)", saved["meta_warnings"][0])
        self.assertIn("yanıt eşleştirilemedi (Q99)", saved["meta_warnings"][1])

    def test_first_round_truncation_auto_recovers_once_and_pauses_only_on_repeated_cutoff(self):
        self.cfg["rounds"] = 1
        self.cfg["routing"]["paid_enabled"] = True
        planner, critic = self.cfg["personas"]

        # Single cutoff recovers automatically on the same model without pausing the round.
        pauses = []

        def single_cutoff(**request):
            self.calls.append(request)
            if len(self.calls) == 2:
                return {"text": "Kesilmiş yanıt", "finish_reason": "length",
                        "completion_tokens": 1800, "reasoning_tokens": 1350}
            if request["system_prompt"] is None:
                return {"text": "Kısa uygulama planı."}
            return {"text": "Kısa görüş.\n---META---\nGÖRÜŞ: İlk sürüm | Kartlar | Basit"}

        worker = self.worker(request_runner=single_cutoff, require_plan_approval=True,
                             discussion_options={"scale": "individual"})
        worker.callbacks.on_round_paused = lambda _r: (pauses.append((worker.session_status, len(self.calls))),
                                                       worker.request_plan() or worker.stop())
        worker.run()
        self.assertEqual(worker.session_status, "completed", worker.last_error)
        self.assertEqual(pauses, [("awaiting_plan", 3)])
        self.assertEqual([call["model"] for call in self.calls],
                         [planner["model"], critic["model"], critic["model"], self.cfg["summary_model"]])
        self.assertEqual([call["max_output_tokens"] for call in self.calls], [1200, 1800, 8000, 1600])
        self.assertEqual(worker.api_calls[1]["reasoning_tokens"], 1350)
        self.assertEqual(worker.round_failures, [])
        self.assertNotIn("Kesilmiş yanıt", worker.summary_text)

        # Two consecutive cutoffs pause as round_incomplete; manual resume retries only the missing role.
        self.calls.clear()
        pauses.clear()

        def repeated_cutoff(**request):
            self.calls.append(request)
            if len(self.calls) in (2, 3):
                return {"text": "Kesilmiş yanıt", "finish_reason": "length",
                        "completion_tokens": request["max_output_tokens"], "reasoning_tokens": 1350}
            if request["system_prompt"] is None:
                return {"text": "Kısa uygulama planı."}
            return {"text": "Kısa görüş.\n---META---\nGÖRÜŞ: İlk sürüm | Kartlar | Basit"}

        worker = self.worker(request_runner=repeated_cutoff, require_plan_approval=True,
                             discussion_options={"scale": "individual"})

        def review(_round):
            pauses.append((worker.session_status, len(self.calls), len(worker.transcript),
                           worker.missing_round_roles(), worker.handoff_targets()))
            if worker.session_status == "round_incomplete":
                worker.resume()
            elif not worker.request_plan():
                worker.stop()

        worker.callbacks.on_round_paused = review
        worker.run()
        self.assertEqual(worker.session_status, "completed", worker.last_error)
        self.assertEqual(pauses, [("round_incomplete", 3, 1, [critic["name"]], []),
                                  ("awaiting_plan", 4, 2, [], [])])
        self.assertEqual([call["model"] for call in self.calls],
                         [planner["model"], critic["model"], critic["model"], critic["model"], self.cfg["summary_model"]])
        self.assertEqual([call["max_output_tokens"] for call in self.calls], [1200, 1800, 8000, 16000, 1600])
        self.assertEqual(worker.round_failures[0]["recovered_by"], worker.transcript[1]["message_id"])
        self.assertEqual(worker.role_models[critic["name"]]["actual_model"], critic["model"])
        self.assertNotIn("Kesilmiş yanıt", worker.summary_text)

    def test_paid_plan_timeout_and_temporary_errors_auto_retry_once_with_extended_deadline(self):
        from ai_boardroom.api_transport import RemoteCallError, ResponseDeadlineExceeded

        self.cfg["rounds"] = 1
        self.cfg["routing"]["paid_enabled"] = True
        self.cfg["personas"][0]["model"] = "google/gemini-4-neon"

        # 1) response_timeout extends 120 -> 180s on same model and succeeds on 2nd attempt.
        def timeout_once(**request):
            self.calls.append(request)
            if len(self.calls) == 1:
                raise ResponseDeadlineExceeded("Modelin toplam yanıt süresi doldu")
            return {"text": "Görüş.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe", "finish_reason": "stop"}

        worker = self.worker(request_runner=timeout_once, discussion_options={"detail": "balanced"})
        worker.call_llm(self.cfg["personas"][0], [], 1)
        self.assertEqual([(c["model"], c["timeout_seconds"]) for c in self.calls],
                         [("google/gemini-4-neon", 120), ("google/gemini-4-neon", 180)])
        retry_events = [e for e in worker.routing_events if e["event"] == "retry"]
        self.assertEqual(len(retry_events), 1)
        self.assertEqual((retry_events[0]["reason"], retry_events[0]["timeout_seconds"]), ("response_timeout", 180))

        # 2) temporary (5xx) extends 120 -> 180s on same model and succeeds on 2nd attempt.
        self.calls.clear()

        def temp_once(**request):
            self.calls.append(request)
            if len(self.calls) == 1:
                raise RemoteCallError({"kind": "temporary", "http_status": 503, "type": "InternalServerError"})
            return {"text": "Görüş.\n---META---\nGÖRÜŞ: Test | Tamam | Gerekçe", "finish_reason": "stop"}

        worker = self.worker(request_runner=temp_once, discussion_options={"detail": "balanced"})
        worker.call_llm(self.cfg["personas"][0], [], 1)
        self.assertEqual([(c["model"], c["timeout_seconds"]) for c in self.calls],
                         [("google/gemini-4-neon", 120), ("google/gemini-4-neon", 180)])

        # 3) configuration (401/402/403) NEVER auto-retries.
        self.calls.clear()

        def auth_fail(**request):
            self.calls.append(request)
            raise RemoteCallError({"kind": "configuration", "http_status": 402, "type": "PaymentRequired"})

        worker = self.worker(request_runner=auth_fail, discussion_options={"detail": "balanced"})
        with self.assertRaises(Exception):
            worker.call_llm(self.cfg["personas"][0], [], 1)
        self.assertEqual(len(self.calls), 1)

    def test_reopened_round_retries_only_missing_role_and_recovers_tracked_reply(self):
        self.cfg["routing"]["paid_enabled"] = True
        self.cfg["personas"].append({"name": "Ürün-UX", "role": "Kullanıcı akışı", "provider": "openrouter",
                                     "model": PAID_PLAN_MODERATOR})
        first, second, third = [p["model"] for p in self.cfg["personas"]]

        def interrupted_reply(**request):
            self.calls.append(request)
            if old._request_context["purpose"] == "Tur 2 / Planlayıcı":
                return {"text": "---META---\nDESTEK: D99 | tek başına destek", "finish_reason": "stop"}
            return {"text": "Kurula yönelik açık görüş.\n---META---\nGÖRÜŞ: Veri | Yerel kayıt | İşletim yükü"}

        old = self.worker(request_runner=interrupted_reply, require_plan_approval=True)
        old.callbacks.on_round_paused = lambda _number: old.stop() if old.session_status == "round_incomplete" else old.resume()
        old.run()
        self.assertEqual(old.session_status, "stopped")
        self.assertEqual([call["model"] for call in self.calls], [first, second, third] * 2)
        state = {**old.snapshot(), "transcript": old.transcript}
        self.calls.clear()

        def retry_reply(**request):
            self.calls.append(request)
            if request["system_prompt"]:
                return {"text": "---META---\nGÖRÜŞ: Eşzamanlılık | Sürüm numarasını kontrol edin | Eski kayıt yeni kaydı ezmez"}
            return {"text": "Uygulama planı."}

        worker = self.worker(request_runner=retry_reply, require_plan_approval=True)
        worker.restore_round(state, "önceki-oturum")
        seen = []

        def review(_number):
            if worker.session_status == "round_incomplete":
                entries = [{**entry, "tier": "paid"} for entry in self.catalog["models"]]
                seen.append((len(self.calls), worker.missing_round_roles(),
                             {entry["id"] for entry in worker.handoff_options("Planlayıcı", entries)}))
                worker.resume()
            elif not worker.request_plan():
                worker.stop()

        worker.callbacks.on_round_paused = review
        worker.run()
        self.assertEqual(seen, [(0, ["Planlayıcı"], PAID_PLAN_MODELS - {first})])
        self.assertEqual(worker.session_status, "completed", worker.last_error)
        self.assertEqual([call["model"] for call in self.calls], [first, third])
        self.assertIn("iki doğal cümle", self.calls[0]["prompt"])
        self.assertIn("[M5] Ürün-UX:", self.calls[0]["prompt"])
        self.assertEqual(len(worker.transcript), 6)
        self.assertIn("Eski kayıt yeni kaydı ezmez", worker.transcript[-1]["text"])
        self.assertEqual(worker.role_models["Planlayıcı"]["actual_model"], first)
        self.assertTrue(any(e.get("response_detail") == "tracked_reply" for e in worker.routing_events))
        self.assertEqual(worker.round_failures[-1]["recovered_by"], "M6")
        self.assertEqual(len(state["transcript"]), 5)

    def test_plan_approval_after_focused_round_preserves_full_round_evidence(self):
        self.cfg["rounds"] = 1
        self.cfg["routing"]["paid_enabled"] = True
        planner, critic = self.cfg["personas"]
        for verdict in ("DESTEK", "KARŞI", "İTİRAZ"):
            with self.subTest(verdict=verdict):
                self.calls.clear()
                pauses = []
                actions = []

                def answer(**request):
                    self.calls.append(request)
                    if request["system_prompt"] is None:
                        return {"text": "Tek paragraf plan."}
                    meta = "GÖRÜŞ: Kayıt | Kâğıt | Telefon gerektirmez\n"
                    if request["prompt"].startswith("Tur 1/"):
                        if request["model"] == planner["model"]:
                            meta += "KARAR: Kâğıt kayıt\n"
                        meta += "DESTEK: D1 | Uygun\n"
                    else:
                        meta += "KARAR: İade hatırlatıcısı\n" + f"{verdict}: D1 | Ek değerlendirme"
                    return {"text": "Kısa uzman görüşü.\n---META---\n" + meta}

                worker = self.worker(request_runner=answer, require_plan_approval=True)

                def review(round_number):
                    pauses.append((round_number, worker.session_status, len(self.calls)))
                    if round_number == 1:
                        worker.resume()
                        actions.append(worker.is_paused)
                        worker.submit_user_message("Telefonu olmayan öğrencileri düşün.")
                        actions.append(worker.request_plan())
                        actions.append(worker.request_extra_round([critic["name"]], "İade nasıl izlenir?"))
                    else:
                        actions.append(worker.request_plan("Tek paragraf yaz."))
                    if worker.is_paused:
                        worker.stop()

                worker.callbacks.on_round_paused = review
                worker.run()
                self.assertEqual(worker.session_status, "completed", worker.last_error)
                self.assertEqual(pauses, [(1, "awaiting_plan", 2), (2, "awaiting_plan", 3)])
                self.assertEqual(actions, [True, False, True, True])
                self.assertEqual([call["model"] for call in self.calls],
                                 [planner["model"], critic["model"], critic["model"], self.cfg["summary_model"]])
                self.assertEqual(worker.last_full_round, 1)
                self.assertEqual([a["consensus"] for a in worker.decision_assessments()], [verdict == "DESTEK", False])
                self.assertIn("İade nasıl izlenir?", self.calls[2]["prompt"])
                self.assertIn("Telefonu olmayan öğrencileri düşün.", self.calls[2]["prompt"])
                self.assertIn("Tek paragraf yaz.", self.calls[3]["prompt"])
                self.assertIn("Odaklı ek değerlendirme", worker.summary_text)

    def test_full_extra_round_updates_last_full_round_and_can_stop_before_plan(self):
        self.cfg["rounds"] = 1
        self.cfg["routing"]["paid_enabled"] = True
        worker = self.worker(require_plan_approval=True)
        names = [p["name"] for p in self.cfg["personas"]]
        actions = []

        def review(round_number):
            if round_number == 1:
                actions.append(worker.request_extra_round(names))
            else:
                worker.stop()

        worker.callbacks.on_round_paused = review
        worker.run()
        self.assertEqual(actions, [True])
        self.assertEqual(worker.last_full_round, 2)
        self.assertEqual(worker.round_extensions[0]["kind"], "full")
        self.assertEqual(worker.session_status, "stopped")
        self.assertEqual(len(self.calls), 4)
        self.assertTrue(all(call["system_prompt"] for call in self.calls))

    def test_code_block_filter_keeps_surrounding_text_and_limits_examples(self):
        code = "```python\nprint(1)\n```\n"
        text = "Başlangıç\n" + code * 2 + "Son"
        self.assertEqual(filter_code_blocks(text, "plan_only"), "Başlangıç\nSon")
        self.assertEqual(filter_code_blocks(text, "short_example"), "Başlangıç\n" + code + "Son")
