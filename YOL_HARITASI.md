# AI-Boardroom — Yol Haritası (`v2.3.0` → `v2.4.0` → `v3.0+`)

Bu belge, `v2.3.0` sürümüne kadar tamamlanan kilometre taşlarını ve bundan sonraki öncelikli geliştirme hedeflerini özetler. Mevcut sistemin mimarisi için [MIMARI.md](MIMARI.md), kurulum adımları için [README.md](README.md) ve [MCP_KURULUM.md](MCP_KURULUM.md) dosyalarına bakın.

---

## Tamamlanan Sürümler (`v2.0` → `v2.3.0`)

| Sürüm | Tamamlanan Ana Başlıklar |
| --- | --- |
| **`v2.0.0`** | PyQt6 bağımsız çekirdek motor (`DiscussionEngine`), `META` karar/soru/itiraz takibi, otomatik `plan_review` kapsam kontrolü, dinamik token tavanı, plan-önce Markdown ve okunabilir HTML rapor. |
| **`v2.1.0`** | Etkileşimli terminal (`cli.py`), otomasyon için `--jsonl` protokolü, harici katılımcı ve harici Başkan desteği (`CliSession`). |
| **`v2.2.0`** | Resmî **MCP `stdio` sunucusu** (`mcp_server.py`: 17 araç, 3 kaynak, 2 istem), **`AgentBridge`** ile fail-closed salt okunur **Codex CLI** ve **Antigravity CLI** entegrasyonu, canlı model ve `reasoning_effort` keşfi, hibrit kurul ve açık onaylı kodlama ajanı devri (`coding_handoff.py`). |
| **`v2.3.0`** | **FastAPI + SSE + React/Tailwind + pywebview** modern masaüstü arayüzü (varsayılan başlatıcı; `--qt` PyQt6 yedeği), sessiz başlatma (`pythonw.exe` + `CREATE_NO_WINDOW`), yerel masaüstü ikonu, kalıcı **Açık / Koyu / Sistem** teması, taşınabilir/boyutlandırılabilir pencereler, maskeli salt okunur **Süreç Konsolu** (`process_console.py`) ve düşünme seviyesine duyarlı CLI zaman aşımı + canlı akış uzatması. |

---

## Kısa Vade (`v2.4.0` — Sağlayıcı, Yerel LLM ve Çoklu Ajan Genişletmesi)

`v2.4.0` odağı, OpenRouter dışındaki sağlayıcıları ve güçlü bilgisayarlardaki yerel modelleri aynı hibrit kurula ilk sınıf vatandaş olarak eklemek ve gizli anahtar güvenliğini güçlendirmektir:

1. **İşletim sistemi anahtar kasası (`OS Keychain`) ve güvenli geçiş**
   - Yerel `config.json` içindeki API anahtarlarını işletim sistemi kasasına (Windows Credential Manager / macOS Keychain / Linux Secret Service) taşımak; mevcut profiller için sorunsuz geçiş adımı eklemek.
2. **Yerel LLM desteği (`Ollama`, `LM Studio`, `vLLM` ve özel OpenAI-uyumlu `base_url`)**
   - Güçlü bilgisayarı olan kullanıcıların yerel açık ağırlıklı modelleri (`http://localhost:11434/v1`, `http://localhost:1234/v1` vb.) **sıfır API maliyeti ve tam çevrimdışı** olarak aynı kurulda çalıştırabilmesi.
   - Canlı yerel model listesi keşfi (`/v1/models`) ve yerel sunucu sağlık/süre kontrolü.
3. **Doğrudan API sağlayıcılarının modern Web arayüzünde açılması (`OpenAI`, `Anthropic`, `Gemini`, `Groq`)**
   - Çekirdek [api_transport.py](ai_boardroom/api_transport.py) içinde zaten bulunan doğrudan sağlayıcı adaptörlerini `Kurul ve Ayarlar` ekranına anahtar yönetimi ve model seçimiyle entegre etmek; OpenRouter kullanmak istemeyen kullanıcılar için tam alternatif sunmak.
4. **3. ve 4. CLI ajan adaptörleri (`Claude Code`, `Gemini CLI`)**
   - Mevcut `AgentBridge` + `agent_catalog` + `agent_transport` adaptör sözleşmesini genişleterek yeni abonelik tabanlı CLI ajanlarını **fail-closed salt okunur doğrulama** ve izole oturum kimliğiyle desteklemek.
5. **Çoklu CLI hesabı ve profil seçimi**
   - Aynı platformda birden fazla hesabı olan kullanıcılar için profil/ortam ayrımı (ör. iş/kişisel CLI profili veya hesap etiketi) ve katılımcı bazında hesap seçimi.
6. **Uzun süren CLI çağrılarında kullanıcı onaylı hızlandırma rehberi**
   - Sessiz/otomatik geçiş yapmadan, zaman aşımına düşen veya uzun süren bir CLI çağrısında kullanıcıya tek tıkla *"Aynı modelle süreyi uzat"*, *"Düşünme seviyesini düşür (ör. high → medium)"* veya *"Başka bir modele devret"* seçeneklerini sunmak.
7. **Küçük dayanıklılık ve yapılandırma cilaları**
   - Elle bozulmuş `config.json` alanları için katı şema doğrulaması ve güvenli varsayılan dönüşü.
   - `Kullanım ve Günlük` bakiye sorgusu için isteğe bağlı sıklık kontrolü ve sağlayıcı bazlı maliyet/kota özetleri.

---

## Orta ve Uzun Vade (`v3.0+`)

1. **Çalışma alanı (disiplin) profilleri ve alana özgü plan şablonları**
   - Yazılım dışındaki alanlarda (*Yaratıcı Yapım / Video & Senaryo*, *Eğitim ve Müfredat*, *İş Süreci ve Strateji*) tek tıkla uygun rol setleri ve çıktı şablonları yüklemek.
2. **Büyük kaynaklar için katmanlı bağlam yönetimi (Ar-Ge)**
   - Çoklu doküman veya büyük kod depolarında token maliyeti ile odak kaybını (*lost in the middle*) kontrollü yöneten kaynak referanslama ve seçici bağlam aktarımı.
3. **Yerel oturum arşivinde tam metin araması (`SQLite FTS5`)**
   - Yüzlerce oturum biriktiğinde konu, karar, soru ve itiraz metinleri içinde anlık arama.
4. **macOS ve Linux canlı masaüstü doğrulaması**
   - `pywebview`, klavye kısayolları, pencere geometrisi, yüksek DPI ölçekleme ve rapor dışa aktarımının macOS (Apple Silicon / Intel) ve Linux üzerinde canlı test edilmesi.
5. **İsteğe bağlı ekip / çok kullanıcılı web sunucusu modu**
   - Aynı `FastAPI + SSE` çekirdeğini kimlik doğrulama ve oturum izolasyonu ekleyerek ekip içi paylaşımlı karar masasına dönüştürme seçeneği.
6. **Sistematik kurul ve model kıyaslama paketi**
   - Farklı hibrit kadroların (CLI + API + Yerel LLM) aynı referans senaryolardaki plan kontrolü, süre ve maliyet sonuçlarını tekrarlanabilir biçimde ölçme.
