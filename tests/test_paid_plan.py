from copy import deepcopy
import json
import queue
import unittest

from ai_boardroom.config import (DEFAULT_CONFIG, PAID_PLAN_CRITIC, PAID_PLAN_MODELS, PAID_PLAN_MODERATOR,
                                PAID_PLAN_SONNET, PAID_PLAN_TERRA, apply_paid_plan_preset, apply_technical_plan_preset)
from ai_boardroom.orchestrator import DiscussionWorker, SummaryFailed
from ai_boardroom.plan_options import filter_code_blocks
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

        return DiscussionWorker(project, self.cfg["personas"], self.cfg["rounds"],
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
        for participant_model, moderator_model in ((PAID_PLAN_SONNET, PAID_PLAN_TERRA),
                                                   (PAID_PLAN_TERRA, PAID_PLAN_SONNET)):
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

        worker.round_paused.connect(review)
        worker.run()
        self.assertEqual(worker.session_status, "completed", worker.last_error)
        self.assertEqual(pauses, [(1, 3, "paused"), (2, 6, "awaiting_plan")])
        expected_roles = ["google/gemini-3.1-flash-lite", PAID_PLAN_SONNET, PAID_PLAN_MODERATOR]
        self.assertEqual([call["model"] for call in self.calls], expected_roles * 2 + [PAID_PLAN_TERRA])

    def test_two_rounds_share_the_framework_and_call_moderator_once(self):
        self.cfg["routing"]["paid_enabled"] = True
        worker = self.worker()
        worker.round_paused.connect(lambda _round: worker.resume())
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
                         "teknoloji yığınını", "açıkça kapsam dışı bırak", "Kullan, Yap, Yapma ve Doğrula"):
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

    def test_truncated_summary_preserves_usage_without_automatic_retry(self):
        self.cfg["routing"].update(paid_enabled=True, max_retries=2, automatic_fallback=True)

        def truncated(**request):
            self.calls.append(request)
            return {"text": "Eksik plan", "finish_reason": "length", "completion_tokens": 1600}

        worker = self.worker(request_runner=truncated, discussion_options={"detail": "short"})
        worker.completed_rounds = self.cfg["rounds"]
        with self.assertRaisesRegex(SummaryFailed, "token sınırında"):
            worker.synthesize()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(worker.api_errors[0]["reason"], "output_limit")
        self.assertEqual(worker.api_calls[0]["completion_tokens"], 1600)

    def test_detailed_summary_manual_retry_grows_from_last_cutoff(self):
        self.cfg["routing"]["paid_enabled"] = True

        def answer(**request):
            self.calls.append(request)
            if len(self.calls) < 4:
                return {"text": "Kesik plan", "finish_reason": "length"}
            return {"text": "Detaylı plan.", "finish_reason": "stop"}

        worker = self.worker(request_runner=answer, discussion_options={"scale": "organization"})
        worker.completed_rounds = self.cfg["rounds"]
        for attempt in range(1, 4):
            with self.assertRaises(SummaryFailed):
                worker.synthesize()
            self.assertEqual(len(self.calls), attempt)
        worker.synthesize()
        self.assertEqual([call["max_output_tokens"] for call in self.calls], [10000, 20000, 40000, 64000])
        self.assertEqual([call["output_token_limit"] for call in worker.api_calls], [10000, 20000, 40000, 64000])
        self.assertIn("gerekli sayıda adım ve alt adım", self.calls[0]["prompt"])
        self.assertNotIn("en fazla 8 öncelikli adım", self.calls[0]["prompt"])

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

        worker.round_paused.connect(review)
        worker.run()
        self.assertEqual(worker.session_status, "completed", worker.last_error)
        self.assertEqual(events, [(1, ["Q1"], 2), (2, [], 3)])
        for call in self.calls[:3]:
            self.assertIn("Önce yanıtlanacak kullanıcı soruları: Q1", call["prompt"])
        question = worker.questions[0]
        self.assertEqual(question["answered_by"], self.cfg["personas"][1]["name"])
        self.assertIn(question["answer"], self.calls[-1]["prompt"])

    def test_first_round_truncation_can_retry_only_the_missing_role(self):
        self.cfg["rounds"] = 1
        self.cfg["routing"]["paid_enabled"] = True
        pauses = []

        def answer(**request):
            self.calls.append(request)
            if len(self.calls) == 2:
                return {"text": "Kesilmiş yanıt", "finish_reason": "length",
                        "completion_tokens": 1800, "reasoning_tokens": 1350}
            if request["system_prompt"] is None:
                return {"text": "Kısa uygulama planı."}
            return {"text": "Kısa görüş.\n---META---\nGÖRÜŞ: İlk sürüm | Kartlar | Basit"}

        worker = self.worker(request_runner=answer, require_plan_approval=True, discussion_options={"scale": "individual"})
        planner, critic = self.cfg["personas"]

        def review(_round):
            pauses.append((worker.session_status, len(self.calls), len(worker.transcript),
                           worker.missing_round_roles(), worker.handoff_targets()))
            if worker.session_status == "round_incomplete":
                worker.resume()
            elif not worker.request_plan():
                worker.stop()

        worker.round_paused.connect(review)
        worker.run()
        self.assertEqual(worker.session_status, "completed", worker.last_error)
        self.assertEqual(pauses, [("round_incomplete", 2, 1, [critic["name"]], []),
                                  ("awaiting_plan", 3, 2, [], [])])
        self.assertEqual([call["model"] for call in self.calls],
                         [planner["model"], critic["model"], critic["model"], self.cfg["summary_model"]])
        self.assertEqual([call["max_output_tokens"] for call in self.calls], [1200, 1800, 8000, 1600])
        self.assertEqual(worker.api_calls[1]["reasoning_tokens"], 1350)
        self.assertEqual(worker.api_calls[1]["finish_reason"], "length")
        self.assertEqual(worker.round_failures[0]["recovered_by"], worker.transcript[1]["message_id"])
        self.assertEqual(worker.role_models[critic["name"]]["actual_model"], critic["model"])
        self.assertNotIn("Kesilmiş yanıt", worker.summary_text)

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
        old.round_paused.connect(lambda _number: old.stop() if old.session_status == "round_incomplete" else old.resume())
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

        worker.round_paused.connect(review)
        worker.run()
        self.assertEqual(seen, [(0, ["Planlayıcı"], {second, third, PAID_PLAN_SONNET, PAID_PLAN_TERRA})])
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

                worker.round_paused.connect(review)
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

        worker.round_paused.connect(review)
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
