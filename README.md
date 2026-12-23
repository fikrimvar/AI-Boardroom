# AI-Boardroom

**İnsan denetimli çoklu model müzakeresi, hibrit CLI/Yerel LLM kurulu ve resmî MCP karar platformu (`v2.5.1`)**

> **Canlı Kullanım Demosu (YouTube · 3 dk):** https://youtu.be/zcrIvIhk6gw

AI-Boardroom, yerel abonelikli kodlama ajanlarını (**Codex CLI**, **Antigravity CLI** ve kod yazmadan eklenebilen **Ek Abonelik CLI Ajanları**), yerel/özel OpenAI-uyumlu modelleri (**Ollama, LM Studio, vLLM, Groq, OpenAI, özel `base_url`**) ve **OpenRouter / doğrudan API modellerini** aynı tartışma masasında bir araya getiren masaüstü/web uygulaması ve resmî **MCP (`stdio`)** sunucusudur. Konuyu, uzmanlık rollerini, başkan seçimini ve tur sayısını siz belirlersiniz. Katılımcılar salt okunur sınır içinde gerekçeli görüşler sunar, birbirinin sorularını yanıtlar ve önerilere destek veya itiraz bildirir. Otomatik model/sağlayıcı geçişi varsayılan olarak kapalıdır; nihai plan yalnızca açık onayınızla üretilir ve sonrasında **Planı Kaydet**, **Planı Revize Et** veya açık onaylı **Kodlama Ajanına Devret** seçeneklerinden birini seçersiniz.

**v2.5.1 Öne Çıkan Özellikler:**
- **3 Sekmeli Sade Kurul ve Ayarlar Deneyimi:**
  - **Sekme 1 — Kurul Kadrosu:** Tek tıkla uygulanabilen **Hazır Kadro Şablonları** (*Ücretsiz Kadro*, *Ekonomik · Uzman Başkan*, *Dengeli · Teknik Proje*, *Tam Uzman*), 1 tık **Hazır Rol Şablonları** (`+ Planlayıcı`, `+ Mimar`, `+ Eleştirmen`, `+ Ürün-UX`, `+ Güvenlik`, `+ Özel Rol`), Başkan seçimi ve oturum ayarları.
  - **Sekme 2 — Abonelik CLI Ajanları:** Yerleşik **Codex CLI** ve **Antigravity CLI (`agy`)** kurulum rehberi ile kod yazmadan eklenebilen **Ek Abonelik CLI Ajanları** (`+ Claude Code CLI (Şablon)` ve `+ Diğer / Özel CLI Ajanı`). Sistem önce komut varlığını kontrol eder, eksikse kopyalanabilir resmî kurulum/oturum rehberi gösterir (sıfır sessiz kurulum), ardından açık onayınızla **3 aşamalı doğrulama** (`--help` salt okunur bayrak kanıtı + izole bağlantı testi + aktif olumsuz yazma kanarya testi) ve dosya `SHA-256` özeti kilidi uygulayarak kurula açar.
  - **Sekme 3 — API ve Yerel Modeller:** **OpenRouter API & Model Kütüphanesi**, **OpenRouter Benzeri ve Yerel Sağlayıcılar** (`+ Ollama`, `+ LM Studio`, `+ Groq API`, `+ OpenRouter Benzeri / Özel` — Together AI, DeepSeek, Fireworks, 2. OpenRouter, vLLM) ve **Doğrudan API Anahtarları** (`Anthropic Claude · OpenAI · Google Gemini · Groq`) + açık `paid_plan_only` seçimi.
- **Tek Adımda Sıfırdan Kurulum (`Kurulum.bat` / `install.sh`) & Yerel LLM (`Ollama` / `LM Studio`):** Python 3.12+, `.venv`, bağımlılıklar ve sağlık kontrolü tek betikle hazırlanır; yerel loopback modeller OpenRouter kotasından bağımsız olarak hibrit kurulda çalışır.
- **Modern Masaüstü / Web Arayüzü (`FastAPI + SSE + React/Tailwind + pywebview`):** Sessiz başlatma, yerel masaüstü ikonu, **Açık / Koyu / Sistem** tema desteği, taşınabilir/boyutlandırılabilir pencereler ve maskeli salt okunur **Süreç Konsolu**. *(Eski PyQt6 arayüzü `--qt` parametresiyle yedek olarak korunur.)*
- **Resmî MCP `stdio` Sunucusu:** Codex, Antigravity, Claude Desktop, Cursor ve Windsurf gibi MCP uyumlu istemcilerden aynı tartışma motorunu yönetmek için 17 araç, 3 gizlilik filtreli kaynak ve 2 istem sunar ([MCP_KURULUM.md](MCP_KURULUM.md)).

---

## Ekran Görüntüleri (`v2.3.0` Modern Arayüz)

### Tartışma ve oturum başlangıcı (Açık tema)
![Modern tartışma ekranı](tools/docs/giris.png)

### Kurul ve ayarlar — Hibrit CLI ajan bağlantısı ve canlı model seçimi
![Hibrit katılımcı ve CLI ajan ayarları](tools/docs/ayarlar_2.png)

### Başkan seçimi ve OpenRouter model kütüphanesi
![Başkan seçimi ve OpenRouter model kütüphanesi](tools/docs/ayarlar_1.png)

### Uygulama planı, Plan Kontrolü ve 3 nihai karar (Koyu tema)
![Koyu tema uygulama planı ve plan kontrolü](tools/docs/plan_koyu.png)

### Oturum geçmişi ve kaldığı yerden devam
![Oturum geçmişi ve önizleme](tools/docs/gecmis.png)

### Kullanım ve günlük · Salt okunur Süreç Konsolu
![Salt okunur Süreç Konsolu](tools/docs/konsol.png)

### Okunabilir oturum raporu (HTML dışa aktarım)
![Okunabilir oturum raporu üst özet kartları ve hızlı gezinme](tools/docs/okuma_1.png)
![Okunabilir oturum raporu kararlar, görüş ayrılıkları ve açık itirazlar görünümü](tools/docs/okuma_2.png)

---

## Sıfırdan Kurulum (Tek Adımda)

### Windows (Doğrulandı · Python 3.12+)

Depoyu indirdikten sonra **`Kurulum.bat`** dosyasına çift tıklayın veya PowerShell’de çalıştırın:

```powershell
git clone https://github.com/fikrimvar/AI-Boardroom.git
cd AI-Boardroom
.\Kurulum.bat
```

`Kurulum.bat` ([tools/install.ps1](tools/install.ps1)) sırasıyla Python 3.12+ kontrolü yapar, `.venv` oluşturur, `requirements-lock.txt` bağımlılıklarını yükler, modül sağlık kontrolünü çalıştırır, yerel `codex` / `agy` / `ollama` durumunu salt okunur raporlar ve isteğe bağlı masaüstü kısayolu ekler. *(Etkileşimsiz kullanım: `powershell -ExecutionPolicy Bypass -File tools\install.ps1 -NonInteractive -SkipShortcut`.)*

> **Not:** Derlenmiş React/Tailwind arayüzü `ai_boardroom/web/static/` altında hazır gelir; uygulamayı çalıştırmak için Node.js kurmanız gerekmez. (Yalnızca ön yüz kodunda geliştirme yaparken `frontend/` altında `npm install && npm run build` gerekir.)

### macOS ve Linux

macOS (Apple Silicon / Intel) veya Linux’ta Python 3.12+ ile:

```bash
git clone https://github.com/fikrimvar/AI-Boardroom.git
cd AI-Boardroom
chmod +x install.sh
./install.sh
./.venv/bin/python -m ai_boardroom
```

> `install.sh`, `.venv` + `requirements.txt` kurulumunu ve sağlık denetimini yapar. Dosya yolları (`~/.yz_panel`) ve alt süreç yapısı macOS/Linux uyumludur; ancak `install.sh` ve canlı masaüstü arayüzü şu ana kadar yalnızca Windows üzerinde fiilen test edilmiştir.

### Başlatıcılar

| Başlatıcı | Kullanım |
| --- | --- |
| `Kurulum.bat` / `install.sh` | Sıfırdan tek adımda `.venv`, bağımlılık kurulumu, sağlık testi ve ortam kontrolü yapar. |
| `Baslat.bat` | Modern Web/pywebview masaüstü arayüzünü sessiz başlatır (siyah konsol açılmaz). |
| `.\Baslat.bat --browser` | Modern arayüzü varsayılan tarayıcınızda (`127.0.0.1`) açar. |
| `.\Baslat.bat --qt` | Eski PyQt6 masaüstü arayüzünü yedek olarak açar. |
| `.\Baslat.bat --kisayol` | Simgeli **AI-Boardroom** Windows masaüstü kısayolunu oluşturur veya günceller. |
| `Test.bat` | Çevrimdışı otomatik testleri (`unittest`) çalıştırır. |
| `.\.venv\Scripts\python.exe -m ai_boardroom.mcp_server` | Codex ve Antigravity için resmî MCP `stdio` sunucusunu başlatır ([MCP_KURULUM.md](MCP_KURULUM.md)). |

---

## İlk Kullanım — 4 Kurulum Senaryosu

İhtiyacınıza göre aşağıdaki dört yoldan birini seçerek hemen başlayabilirsiniz:

### Senaryo A — API Anahtarsız (Yalnızca CLI Abonelikleri: Codex ve/veya Antigravity)

OpenRouter hesabınız yoksa veya hiç API anahtarı kullanmak istemiyorsanız yalnızca mevcut CLI aboneliklerinizle tam kurul çalıştırabilirsiniz:

1. Makinenizde **Codex CLI** (`codex`) ve/veya **Antigravity CLI** (`agy`) kurulu olduğundan ve kendi abonelik hesabınızla oturum açtığınızdan emin olun (`codex login status` / `agy models`).
2. `Baslat.bat` ile uygulamayı açın.
3. Sol menüden **Kurul ve Ayarlar** ekranına geçip **CLI Kataloglarını Yenile** düğmesine tıklayın. Eksik kurulum veya oturum varsa **CLI Kurulum Yardımcısı** 4 durumlu rehberde kopyalanabilir resmî komutları gösterir.
4. Tüm tartışma katılımcılarının ve **Başkan (Plan Yazarı)** bölümünün kaynağını **Codex CLI** veya **Antigravity CLI** olarak seçin; canlı keşfedilen listeden istediğiniz modeli ve **Düşünme Seviyesi**ni belirleyip **Ayarları Kaydet**’e basın.
5. **+ Yeni Oturum** ile konunuzu yazıp tartışmayı başlatın. **OpenRouter anahtarı, API kredisi veya ücretli API izni gerekmez.** *(CLI aboneliklerinizin kendi kullanım kotaları geçerlidir.)*

### Senaryo B — Yerel LLM veya 3./4. OpenAI-Uyumlu Sağlayıcı (Ollama · LM Studio · vLLM · Özel Sunucu)

Güçlü yerel bilgisayarınızda internet/API maliyeti olmadan çalışmak veya başka bir OpenAI-uyumlu API hesabını kurula katmak için:

1. **Kurul ve Ayarlar → Yerel ve Özel Sağlayıcılar** bölümünde **+ Ollama (Yerel)** (`http://127.0.0.1:11434/v1`), **+ LM Studio (Yerel)** (`http://127.0.0.1:1234/v1`) veya **+ Özel OpenAI-Uyumlu** şablonuna tıklayın.
2. **Modelleri Tara** düğmesiyle sunucunuzdaki mevcut modelleri çekin (veya model kimliğini elle yazın) ve **Ayarları Kaydet**’e basın.
3. Dilediğiniz katılımcının veya Başkanın **Kaynak** menüsünden eklediğiniz sağlayıcıyı seçin; isterseniz aynı kurulda **Ollama + Codex CLI + OpenRouter** modellerini bir arada çalıştırın.
4. Yerel loopback (`127.0.0.1` / `localhost` / `::1`) sağlayıcıları OpenRouter kotasından bağımsızdır; uzak (`non-loopback`) özel sağlayıcılar için oturum başlatırken açık kullanıcı onayı istenir.

### Senaryo C — OpenRouter ve Hibrit Kurul (Ücretsiz veya Ücretli API + CLI)

1. `Baslat.bat` ile uygulamayı açıp **Kurul ve Ayarlar** ekranına geçin.
2. Sayfanın altındaki **OpenRouter API Anahtarı ve Model Kütüphanesi** bölümünde ücretsiz ve/veya ücretli OpenRouter anahtarınızı girin. Ücretli modelleri kullanacaksanız **Ücretli Katman** ve **Ücretli model çağrılarına açık izin ver** seçeneklerini işaretleyin.
3. **Kataloğu Yenile** ile güncel OpenRouter model listesini yerelde önbelleğe alın.
4. Katılımcılarda dilediğiniz rolleri **OpenRouter API**, **Yerel/Özel Sağlayıcı**, **Codex CLI** veya **Antigravity CLI** olarak karma (hibrit) biçimde atayıp **Ayarları Kaydet**’e basın.
5. Otomatik model/sağlayıcı geçişi varsayılan olarak kapalıdır; hiçbir model onayınız olmadan değiştirilmez.

### Senaryo D — Claude, Groq, OpenAI, Gemini ve Diğer Hesapları Ekleme (Somut Örnekler)

| Kullanmak İstediğiniz Hesap | Hangi Bölüm? | Somut Ayarlar |
| --- | --- | --- |
| **Claude Pro / Max (Claude Code CLI)** | **Abonelik CLI Ajanları** → `+ Claude Code CLI (Şablon)` | Komut `claude` → makinenizde kurulum/oturum sonrası onay kutusunu işaretleyip **Test Et ve Doğrula**’ya basın *(şablon makinenizde canlı doğrulanana kadar kurula alınmaz)*. |
| **Diğer abonelikli CLI araçları** | **Abonelik CLI Ajanları** → `+ Diğer / Özel CLI Ajanı` | Komut + salt okunur bayrakları girin → **Ayarları Kaydet** → **Test Et ve Doğrula**. *(Google Pro aboneliği yerleşik **Antigravity CLI (`agy`)** ile doğrudan desteklenir.)* |
| **Claude Desktop / Cursor / Windsurf (IDE)** | **MCP Sunucusu** | [MCP_KURULUM.md](MCP_KURULUM.md) içindeki `mcpServers` JSON bloğunu istemcinize ekleyerek oturumları standart MCP `stdio` araçlarıyla yönetebilirsiniz *(harici `kind="external"` ajan kimliği şu an yerleşik `codex`/`antigravity` ile sınırlıdır)*. |
| **Anthropic (Claude API · `sk-ant-...`)** | **API ve Yerel Modeller → Doğrudan API Anahtarları** | Ücretli katmanı ve açık ücretli çağrı iznini açın (`paid_plan_only` kapalı), Anthropic anahtarınızı girip Kaynak = `OpenRouter / Yerleşik API` → Sağlayıcı = `anthropic` seçin. |
| **OpenRouter Benzeri Servisler (Together, DeepSeek, Fireworks, Groq, 2. OpenRouter)** | **API ve Yerel Modeller → OpenRouter Benzeri ve Yerel Sağlayıcılar** | `+ Groq API` veya `+ OpenRouter Benzeri / Özel` → Base URL (ör. `https://api.together.xyz/v1` veya `https://api.groq.com/openai/v1`) + API anahtarı → **Modelleri Tara** → Kaydet. |
| **OpenAI API (`sk-...`)** | **API ve Yerel Modeller → OpenRouter Benzeri** *(veya Doğrudan API)* | Base URL: `https://api.openai.com/v1`, API anahtarı: `sk-...` → **Modelleri Tara** → Kaydet. |
| **Ollama / LM Studio (Yerel)** | **API ve Yerel Modeller → 1 tık şablon** | Ollama: `http://127.0.0.1:11434/v1` · LM Studio: `http://127.0.0.1:1234/v1` (API anahtarı gerekmez). |

> **Anahtar Saklama ve Temizleme Notu:** API anahtarları yerel `~/.yz_panel/config.json` dosyasında saklanır ve ayar kaydedilirken `~/.yz_panel/backups/` altında otomatik yedek alınır. Arayüzden bir anahtarı **Temizle** ile kaldırdığınızda etkin `config.json` güncellenir; eski yedek dosyalarını da temizlemek isterseniz `~/.yz_panel/backups/` klasörünü el ile silebilirsiniz.

### Senaryo E — Codex, Antigravity, Claude Desktop veya Cursor İçinden MCP Olarak Kullanma

AI-Boardroom’u masaüstü penceresi açmadan doğrudan IDE/ajan sohbetinizin içinden yönetmek için MCP sunucusunu ekleyin. Adım adım komutlar, `config.toml` / `mcp_config.json` / `mcpServers` örnekleri ve sorun giderme için [MCP_KURULUM.md](MCP_KURULUM.md) kılavuzuna bakın.

---

## Sağlayıcı ve Ajan Destek Matrisi

| Sağlayıcı / Platform | v2.5.0 Durumu | Notlar |
| --- | --- | --- |
| **Codex CLI** | Tam destek (doğrulandı) | Canlı model/düşünme keşfi, `--sandbox read-only`, 4 durumlu kurulum rehberi, açık onaylı kodlama devri |
| **Antigravity CLI (`agy`)** | Tam destek (doğrulandı) | Canlı model/düşünme keşfi, `--mode plan --sandbox`, 4 durumlu kurulum rehberi, açık onaylı kodlama devri |
| **Ek Abonelik CLI Ajanları (`Claude Code`, Özel CLI)** | Deklaratif Ekleme & Doğrulama (`v2.5.1`) | Kod yazmadan arayüzden eklenir; `--help` salt okunur kanıtı + aktif yazma kanarya testi + `SHA-256` dosya özeti kilidi geçmeden kurula alınmaz *(şablonlar kullanıcı makinesinde canlı doğrulanır; kodlama devri yerleşik Codex/Antigravity ile sınırlıdır)* |
| **Yerel LLM (`Ollama`, `LM Studio`, `vLLM`)** | Tam destek | `custom:<id>` ile sıfır API anahtarlı loopback çalışma, `/v1/models` tarama, hibrit kurulda tam uyum |
| **Özel OpenAI-Uyumlu Uç Noktalar (`Groq`, `OpenAI`, vb.)** | Tam destek | Özel `base_url` + maskeli anahtar, yönlendirmesiz HTTP güvenliği, uzak çağrı açık onayı, `SHA-256` uç nokta özeti |
| **Doğrudan API (`Anthropic Claude`, `OpenAI`, `Gemini`, `Groq`)** | Tam destek (`v2.5.0`) | Modern Web arayüzünde maskeli anahtar yönetimi, açık ücretli çağrı izni ve `paid_plan_only` seçimi |
| **OpenRouter API** | Tam destek | Ücretsiz ve ücretli katman, canlı katalog, bakiye/kota takibi, token tavanı yönetimi |
| **IDE İçi MCP (`Claude Desktop`, `Cursor`, `Windsurf`, `Codex`, `Antigravity`)** | Resmî MCP `stdio` | 17 araç, 3 kaynak, 2 istem ([MCP_KURULUM.md](MCP_KURULUM.md)) |

---

## Tartışma Nasıl İlerler?

1. **Kurulu oluşturun:** Mimar, Eleştirmen, Güvenlik veya Ürün-UX gibi rollere kendi kaynak, model ve düşünme seviyesini atayın.
2. **İlk turu başlatın:** Katılımcılar sırayla salt okunur sınır içinde görüş sunar; süreç sağdaki **Canlı Aktivite** panelinden izlenir.
3. **Turlar arasında yön verin:** *Sessizlik onay sayılmaz.* Her tur sonunda motor duraklar; **Mesaj**, **Soru** veya **İtiraz** gönderebilir, **Sonraki Tura Geç** veya **Ek Tur Aç** diyebilirsiniz.
4. **Planı isteyin ve denetleyin:** **Planı Hazırla** onayınızla Başkan **Kullan / Yap / Yapma / Doğrula** yapısında nihai planı üretir; **Plan Kontrolü** başlangıç şartlarının karşılıklarını ve açık kararları denetler.
5. **Nihai kararı seçin:** **Planı Kaydet** (`.md` / `.html` / `.json`), **Planı Revize Et** veya **Kodlama Ajanına Devret** (hedef klasör + dosya yazma yetkisi açık onayı olmadan kodlama başlamaz).

> **Örnek ilk konu:** Çevrimdışı çalışan kişisel kitap takip uygulamasının mimarisini ve ilk sürüm kapsamını belirleyelim.

### Gerçek Hayat Örnek Çıktıları ve Deney Raporları

| Rapor | Kadro (Tartışma → Başkan) | Öne Çıkan Bulgu |
| --- | --- | --- |
| [ORNEK_RAPOR_GIRIS.md](ORNEK_RAPOR_GIRIS.md) | Giriş/standart kadro (`Flash Lite` · `Haiku 4.5` · `GPT‑5.4 mini` → `GPT‑5.4 mini`) | Sade MVP planı; 9/14 plan kontrol eşleşmesi |
| [ORNEK_RAPOR_UZMAN_BASKAN.md](ORNEK_RAPOR_UZMAN_BASKAN.md) | **Ekonomik · Uzman Başkan** (`Flash Lite` · `Haiku 5.5` · `GPT‑5.4 mini` → `GPT‑6.2 Sol`) | Üretim düzeyinde plan; **15/15 sıfır uyarılı plan kontrolü** |
| [ORNEK_PLAN_ANLAMA_TESTI.md](ORNEK_PLAN_ANLAMA_TESTI.md) | Plan devir testi (`meta/muse-ember-1.1:free`) | Yalnızca **Uygulama Görevi** ile harici modelin kapsam dışı ihlali olmadan uygulama ağacı ürettiğini doğrular |
| [KARSILASTIRMALI_TEST_RAPORU.md](KARSILASTIRMALI_TEST_RAPORU.md) | İki senaryolu karşılaştırma (Tek model vs. AI-Boardroom) | Çelişkili kısıtlı problemde tek modelin mimari hatasına karşılık kurul farkı (`23/24` vs. `7/24`) |

---

## Oturum Kayıtları ve Gizlilik

Uygulama harici veritabanı kurulumu gerektirmez; ilk açılışta profil dizinini otomatik oluşturur (Windows’ta `%USERPROFILE%\.yz_panel`, macOS/Linux’ta `~/.yz_panel`).

| Dosya | İçerik |
| --- | --- |
| `transcript.json` | Konuşmalar, tur durumu, kararlar, sorular, itirazlar, plan kontrolü, API ve CLI çağrı günlüğü |
| `ozet.md` | Tamamlanan oturumun plan-önce Markdown raporu ve konuşma dökümü |
| `oturum_raporu.md` | Durdurulan veya yarım kalan oturumun kurtarılabilir kaydı |
| `okunabilir_rapor.html` | Tarayıcıda açılabilen, yazdırılabilir tek dosyalık insan okuma raporu |
| `web_prefs.json` | Modern arayüz tema (`light`/`dark`/`system`) ve pencere konumu tercihleri |

API anahtarları ve oturum kayıtları yalnızca yerel cihazda saklanır; **Süreç Konsolu** ve dışa aktarılan raporlarda gizli anahtarlar, oturum kimlikleri ve kullanıcı dosya yolları otomatik maskelenir.

---

## Terminal (CLI) ve JSON Lines

Masaüstü arayüzü olmadan aynı müzakere motorunu terminalden veya otomasyon betiklerinden kullanabilirsiniz:

```powershell
# Etkileşimli CLI
.\.venv\Scripts\python.exe -m ai_boardroom.cli

# Otomasyon için JSON Lines protokolü
.\.venv\Scripts\python.exe -m ai_boardroom.cli --jsonl
```

Başlıca komutlar: `participants`, `start`, `status`, `message`, `question`, `objection`, `continue`, `extra_round`, `approve`, `submit_participant_response`, `submit_chair_plan`, `stop`, `export`, `history`, `shutdown`.

---

## Proje Yapısı ve Belgeler

- [MIMARI.md](MIMARI.md) — `v2.3.0` sistem mimarisi, veri akışı, güvenlik sınırları ve tam modül haritası.
- [YOL_HARITASI.md](YOL_HARITASI.md) — Tamamlanan sürümler (`v2.0`–`v2.3.0`) ve `v2.4.0` / `v3.0+` hedefleri.
- [MCP_KURULUM.md](MCP_KURULUM.md) — Codex ve Antigravity için resmî MCP `stdio` kurulum ve doğrulama kılavuzu.

```text
ai_boardroom/          Çekirdek müzakere motoru (orchestrator, negotiation, prompts, routing,
                       session_service, session_log, readable_report, coding_handoff,
                       process_console, agent_bridge, agent_catalog, agent_transport,
                       api_transport, cli, cli_session, mcp_server)
ai_boardroom/web/      FastAPI + SSE yerel web sunucusu, loopback güvenlik ve pywebview kabuğu
ai_boardroom/web/static/  Derlenmiş React/Tailwind arayüzü (Node.js gerektirmeden çalışır)
ai_boardroom/ui/       PyQt6 yedek masaüstü arayüzü (--qt)
frontend/              React 19 + Vite + Tailwind arayüz kaynak kodu
design/stitch/         Modern arayüz tasarım sistemi rehberi (DESIGN.md)
tests/                 282 çevrimdışı birim/entegrasyon testi ve gui_smoke.py
tools/                 Windows kısayol betiği, doküman görselleri ve açık --run canlı testleri
```

### Çevrimdışı Doğrulama

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
.\.venv\Scripts\python.exe tests\gui_smoke.py
```
