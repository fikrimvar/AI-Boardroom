import json
import tempfile
import unittest
from pathlib import Path

from ai_boardroom.readable_report import (
    build_readable_bundle,
    build_readable_html,
    build_readable_markdown,
    format_plan_for_reading,
    label_code,
    label_inline_codes,
    load_session_state,
    split_sentences,
    write_readable_html,
)


class ReadableReportTests(unittest.TestCase):
    def _sample_state(self):
        return {
            "project": "Örnek teknik proje kapsamı ve mimari değerlendirmesi.",
            "timestamp": "2026-12-11T14:30:00",
            "status": "completed",
            "participants": [
                {"name": "Planlayıcı", "model": "provider/model-a"},
                {"name": "Mimar", "model": "provider/model-b"},
            ],
            "summary_source": "Başkan Modeli",
            "completed_rounds": 2,
            "summary": (
                "## Nihai öneri ve uygulanabilir sonraki adımlar\n\n"
                "### Modelin önerisi — insan incelemesi gerekli\n\n"
                "## Yap\n"
                "1. **Veri yapısını hazırlayın.** Önce `config.json` dosyasını doğrulayın. "
                "Eşik 0,8 ve üstü olsun (ör. tek aday). Geçersiz dosyayı reddedin.\n\n"
                "## Yapma\n"
                "- Kapsam dışı ekleme yapmayın."
            ),
            "decisions": [
                {
                    "id": "D1",
                    "ozet": "Sade veri modeli kullanılsın.",
                    "tur": 1,
                    "durum": "AKTİF",
                    "proposer": "Planlayıcı",
                },
                {
                    "id": "D2",
                    "ozet": "Önbellek katmanı eklensin.",
                    "tur": 1,
                    "durum": "AKTİF",
                    "proposer": "Mimar",
                },
                {
                    "id": "D3",
                    "ozet": "Eski ayar önerisi.",
                    "tur": 1,
                    "durum": "GÜNCELLENDİ",
                    "proposer": "Mimar",
                    "replaced_by": "D1",
                    "replacement_reason": "Daha sade yapı seçildi",
                },
                {
                    "id": "D4",
                    "ozet": "Tek dosya depolama kullan.",
                    "tur": 2,
                    "durum": "AKTİF",
                    "proposer": "Planlayıcı",
                },
            ],
            "assessments": [
                {
                    "id": "D1",
                    "consensus": True,
                    "supporters": ["Planlayıcı", "Mimar"],
                    "opponents": [],
                    "objections": [],
                    "missing_final_support": [],
                },
                {
                    "id": "D2",
                    "consensus": False,
                    "supporters": [],
                    "opponents": [
                        {
                            "speaker": "Planlayıcı",
                            "round": 2,
                            "reason": "İlk sürümde gereksiz karmaşıklık.",
                        }
                    ],
                    "objections": [
                        {
                            "id": "O1",
                            "decision_id": "D2",
                            "speaker": "Planlayıcı",
                            "reason": "D1 ile sade kalmak daha uygun.",
                            "round": 2,
                            "status": "open",
                        }
                    ],
                    "missing_final_support": ["Planlayıcı"],
                },
                {
                    "id": "D4",
                    "consensus": False,
                    "supporters": ["Planlayıcı"],
                    "opponents": [],
                    "objections": [],
                    "missing_final_support": ["Mimar"],
                },
            ],
            "questions": [
                {
                    "id": "Q1",
                    "from": "Planlayıcı",
                    "to": "Mimar",
                    "text": "Hangi depolama seçilmeli?",
                    "round": 1,
                    "status": "answered",
                    "answer": "Yerel tek dosya yeterli.",
                    "answered_by": "Mimar",
                    "answered_round": 1,
                }
            ],
            "opinions": [
                {
                    "speaker": "Mimar",
                    "topic": "Depolama",
                    "previous": "Harici sunucu",
                    "stance": "Yerel dosya",
                    "reason": "Kurulum yükünü azaltır",
                    "round": 2,
                    "changed": True,
                }
            ],
            "user_objections": [
                {
                    "id": "U1",
                    "round": 2,
                    "text": "Gereksiz servis eklenmesin.",
                    "replies": [{"speaker": "Mimar", "round": 2, "text": "Kabul edildi."}],
                }
            ],
            "api_calls": [
                {"cost": 0.015, "finish_reason": "stop"},
                {"cost": 0.025, "finish_reason": "length"},
            ],
            "api_errors": [{"reason": "output_limit"}],
            "meta_warnings": ["Örnek takip uyarısı"],
        }

    def test_code_labels_and_sentence_splitting(self):
        self.assertEqual(label_code("D10"), "Öneri 10 (D10)")
        self.assertEqual(label_code("Q2"), "Soru 2 (Q2)")
        self.assertEqual(label_code("O1"), "İtiraz 1 (O1)")
        self.assertEqual(label_inline_codes("D1 ile Q2 çelişiyor"), "Öneri 1 (D1) ile Soru 2 (Q2) çelişiyor")
        # Already parenthesized codes are not double-labeled
        self.assertEqual(label_inline_codes("Öneri 1 (D1) tamam"), "Öneri 1 (D1) tamam")

        sentences = split_sentences(
            "Önce `config.json` dosyasını açın. Eşik 0,8 olsun (ör. tek aday). Son adımı doğrulayın."
        )
        self.assertEqual(len(sentences), 3)
        self.assertIn("`config.json`", sentences[0])
        self.assertIn("ör. tek aday", sentences[1])

    def test_plan_formatting_preserves_content(self):
        formatted = format_plan_for_reading(self._sample_state()["summary"])
        self.assertIn("#### 1. Veri yapısını hazırlayın", formatted)
        self.assertIn("- Önce `config.json` dosyasını doğrulayın.", formatted)
        self.assertIn("- Geçersiz dosyayı reddedin.", formatted)

    def test_markdown_and_html_outputs_clean_production_copy(self):
        state = self._sample_state()
        bundle = build_readable_bundle(state)
        self.assertEqual(bundle["counts"]["agreed"], 1)
        self.assertEqual(bundle["counts"]["disputed"], 1)
        self.assertEqual(bundle["counts"]["missing_support"], 1)
        self.assertEqual(bundle["counts"]["evolved"], 1)
        self.assertAlmostEqual(bundle["tech"]["known_cost_usd"], 0.04)

        md = build_readable_markdown(state)
        html = build_readable_html(state)

        for doc in (md, html):
            self.assertIn("Okunabilir Oturum Raporu", doc)
            self.assertIn("Öneri 1 (D1)", doc)
            self.assertIn("İtiraz 1 (O1)", doc)
            self.assertIn("Soru 1 (Q1)", doc)
            self.assertIn("Kullanıcı İtirazı 1 (U1)", doc)
            self.assertIn("Öneri 3 (D3) → Öneri 1 (D1)", doc)
            # Ensure no temporary benchmark/test wording leaks into production UI output
            self.assertNotIn("Sıfır Model", doc)
            self.assertNotIn("Salt Kod", doc)
            self.assertNotIn("transcript.json", doc)

        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("window.print()", html)

    def test_load_and_write_readable_html(self):
        state = self._sample_state()
        with tempfile.TemporaryDirectory() as tmp:
            session_dir = Path(tmp)
            self.assertIsNone(load_session_state(session_dir))
            (session_dir / "transcript.json").write_text(
                json.dumps(state, ensure_ascii=False), encoding="utf-8"
            )
            loaded = load_session_state(session_dir)
            self.assertIsNotNone(loaded)
            out_path = write_readable_html(session_dir, loaded)
            self.assertEqual(out_path.name, "okunabilir_rapor.html")
            self.assertTrue(out_path.is_file())
            self.assertIn("Okunabilir Oturum Raporu", out_path.read_text(encoding="utf-8"))

    def test_update_reason_on_new_decision_and_review_required_bucket(self):
        state = {
            "project": "Güncelleme ve yeniden inceleme regresyon testi.",
            "timestamp": "2026-12-11T16:00:00",
            "status": "completed",
            "participants": [{"name": "Planlayıcı"}, {"name": "Mimar"}],
            "summary": "## Yap\n1. **Tek adım.** Test metni.",
            "decisions": [
                {
                    "id": "D1",
                    "ozet": "İlk eşik 5 harf olsun.",
                    "tur": 1,
                    "durum": "YERİNİ BIRAKTI",
                    "proposer": "Mimar",
                    "replaced_by": "D2",
                },
                {
                    "id": "D2",
                    "ozet": "Yeni eşik 4 harf olsun.",
                    "tur": 3,
                    "durum": "AKTİF",
                    "proposer": "Mimar",
                    "message_id": "M8",
                    "replaces": "D1",
                    "update_reason": "5 harf kısa girdileri dışarıda bırakıyordu",
                },
                {
                    "id": "D3",
                    "ozet": "Varsayılan yapılandırma kullanılsın.",
                    "tur": 2,
                    "durum": "AKTİF",
                    "proposer": "Planlayıcı",
                    "pending_updates": [
                        {"speaker": "Planlayıcı", "text": "Dosya adı değişsin", "round": 3}
                    ],
                    "user_conflicts": [
                        {"reference": "N1", "speaker": "Mimar", "text": "Kullanıcı notuyla çelişiyor", "round": 3}
                    ],
                },
            ],
            "assessments": [
                {
                    "id": "D2",
                    "consensus": True,
                    "supporters": ["Planlayıcı", "Mimar"],
                    "opponents": [],
                    "objections": [],
                    "missing_final_support": [],
                    "review_required": False,
                },
                {
                    "id": "D3",
                    "consensus": False,
                    "supporters": ["Planlayıcı"],
                    "opponents": [],
                    "objections": [],
                    "missing_final_support": ["Mimar"],
                    "review_required": True,
                },
            ],
        }
        bundle = build_readable_bundle(state)
        self.assertEqual(bundle["counts"]["review_required"], 1)
        self.assertEqual(bundle["counts"]["missing_support"], 0)
        self.assertEqual(bundle["evolved"][0]["reason"], "5 harf kısa girdileri dışarıda bırakıyordu")
        self.assertEqual(bundle["evolved"][0]["round"], 3)

        md = build_readable_markdown(state)
        html = build_readable_html(state)
        for doc in (md, html):
            self.assertIn("5 harf kısa girdileri dışarıda bırakıyordu", doc)
            self.assertIn("Yeniden İnceleme Bekleyen Öneriler", doc)
            self.assertIn("Dosya adı değişsin", doc)
            self.assertIn("Kullanıcı notuyla çelişiyor", doc)


if __name__ == "__main__":
    unittest.main()
