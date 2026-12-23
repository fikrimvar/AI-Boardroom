# AI-Boardroom v2.5.0 — Mimari ve Kod Bağlam Haritası

AI-Boardroom, yerel abonelikli CLI ajanlarını (**Codex CLI**, **Antigravity CLI** ve deklaratif **Ek Abonelik CLI Ajanları**), yerel/özel OpenAI-uyumlu sağlayıcıları (**Ollama**, **LM Studio**, **vLLM**, `custom:<id>`) ve HTTP API modellerini (**OpenRouter** + doğrudan **Anthropic / OpenAI / Gemini / Groq**) aynı insan denetimli müzakere motorunda birleştiren çoklu arayüzlü yerel uygulamadır.

Çekirdek motor (`ai_boardroom/`) tamamen arayüzden bağımsızdır; dört ayrı istemci katmanı (**Modern Web/pywebview**, **MCP `stdio`**, **Terminal/JSONL** ve yedek **PyQt6 `--qt`**) aynı oturum ve güvenlik kurallarını paylaşır.

---

## Sistem Mimarisi (`v2.3.0`)

```mermaid
flowchart TB
    subgraph CLIENTS["İstemci ve Arayüz Katmanları"]
        WEBUI["Modern Arayüz · React + Tailwind (frontend/ -> web/static/) · pywebview / Tarayıcı"]
        MCP["Resmî MCP stdio Sunucusu (mcp_server.py · 17 araç, 3 kaynak, 2 istem)"]
        CLI["Terminal / JSON Lines (cli.py)"]
        QT["PyQt6 Yedek Masaüstü Arayüzü (ui/ · --qt)"]
    end

    subgraph API_LAYER["Yerel Sunucu ve Oturum Köprüsü"]
        FASTAPI["FastAPI + SSE Sunucusu (web/app.py, web/security.py · 127.0.0.1)"]
        CLISESS["Ortak Oturum Kontrolcüsü · CliSession (cli_session.py)"]
        HANDOFF["Kodlama Devri & Maskeli Süreç Konsolu (coding_handoff.py, process_console.py)"]
    end

    subgraph CORE["Çekirdek Motor · Arayüz Bağımsız (ai_boardroom/)"]
        SVC["Oturum Servisi (session_service.py)"]
        ORCH["Müzakere Motoru · DiscussionEngine (orchestrator.py, negotiation.py, prompts.py, plan_options.py)"]
        ROUTE["Politika, Katalog ve Hesap (routing.py, model_catalog.py, account.py)"]
    end

    subgraph EXEC["İzole Model & Ajan Yürütme Katmanı"]
        BRIDGE["AgentBridge (agent_bridge.py, agent_catalog.py, agent_transport.py)"]
        APITR["İzole HTTP Süreci · multiprocessing.spawn (api_transport.py)"]
    end

    DISK[("Yerel Profil · ~/.yz_panel (storage.py, config.py, session_log.py, readable_report.py, web_prefs.json)")]
    CLIAGENTS(("Yerel CLI Ajanları · Codex CLI & Antigravity CLI"))
    REMOTEAPI(("OpenRouter / HTTP API"))

    WEBUI <-->|REST + SSE · X-Boardroom-Token| FASTAPI
    FASTAPI --> CLISESS
    FASTAPI --> HANDOFF
    MCP --> CLISESS
    MCP --> HANDOFF
    CLI --> CLISESS
    CLISESS --> ORCH
    CLISESS --> SVC
    QT --> SVC
    QT --> ORCH
    QT --> HANDOFF

    ORCH <--> ROUTE
    ORCH <-->|kind=cli_agent| BRIDGE
    ORCH <-->|kind=api| APITR
    ORCH -->|Checkpoint & Raporlar| DISK
    SVC <--> DISK
    ROUTE <--> DISK

    BRIDGE <-->|Fail-closed salt okunur alt süreç| CLIAGENTS
    BRIDGE -->|Maskeli komut & çıkış kodu| HANDOFF
    APITR <--> REMOTEAPI
    ROUTE <--> REMOTEAPI
```

---

## Oturum ve Karar Yaşam Döngüsü

```mermaid
sequenceDiagram
    actor User as Kullanıcı
    participant Host as Masaüstü UI / MCP / CLI
    participant Engine as CliSession -> DiscussionEngine
    participant Exec as AgentBridge (CLI) veya api_transport (API)
    participant Disk as ~/.yz_panel/sessions/

    User->>Host: Konu, hibrit kadro (CLI + API), Başkan ve tur sayısını belirler
    Host->>Engine: Doğrulama sonrası oturumu başlatır (allow_fallback=False)
    loop Planlanan turlar ve isteğe bağlı Ek Turlar
        loop Seçili roller
            Engine->>Exec: Rol yönergesi + bağlam + salt okunur sınırla çağrı
            Exec-->>Engine: Yanıt, kullanım ve ajan oturum kimliği
            Engine->>Engine: negotiation.py ile META ayrıştır (karar, güncelleme, soru, itiraz)
            Engine->>Disk: transcript.json checkpoint ve ajan oturum eşlemesi yazar
            Engine-->>Host: Canlı olaylar (SSE / callback)
        end
        Engine-->>Host: Tur sonunda duraklar (paused / round_incomplete / awaiting_plan)
        User->>Host: Mesaj, Soru, İtiraz, Sonraki Tur, Ek Tur veya Planı Hazırla seçer
    end
    opt Kullanıcı "Planı Hazırla" onayını verirse
        Engine->>Exec: Başkan çağrısı (Kullan / Yap / Yapma / Doğrula + PLAN-KONTROL)
        Exec-->>Engine: Nihai uygulama planı
        Engine->>Engine: plan_review kapsam denetimi yapar
        Engine->>Disk: transcript.json + ozet.md kaydeder
        Engine-->>Host: 3 karar sunar: Kaydet · Revize Et · Kodlama Ajanına Devret
    end
    opt Açık kullanıcı onayıyla "Kodlama Ajanına Devret" seçilirse
        User->>Host: Ajan, model, hedef klasör ve dosya yazma yetkisini onaylar
        Host->>Disk: SHA-256 doğrulamalı coding_handoff_vN.md paketi yazar
        Host-->>User: Seçilen kodlama ajanını hedef klasörde başlatır (MCP'de yalnız paket döner)
    end
```

---

## Güvenlik ve İzolasyon Sınırları

| Katman | Uygulanan Koruma |
| --- | --- |
| **Loopback Web Güvenliği** (`web/security.py`, `web/app.py`) | Sunucu yalnızca `127.0.0.1` üzerinde rastgele boş porta bağlanır. Tüm `/api/*` uçları rastgele oturum belirteci (`X-Boardroom-Token`), sıkı `Host` / `Origin` doğrulaması ve `Cache-Control: no-store` ile korunur. |
| **Salt Okunur CLI Sınırı (Fail-Closed)** (`agent_catalog.py`, `agent_transport.py`) | Codex CLI (`--sandbox read-only`) ve Antigravity CLI (`--mode plan --sandbox` + `permissions.deny` ayar dosyası) salt okunur yetenek doğrulaması geçmeden tartışmaya alınmaz. Alt süreç ortamından harici API anahtarları temizlenir ve `AI_BOARDROOM_NO_NESTED_MCP=1` ile iç içe MCP çağrısı engellenir. |
| **Süreç Ağacı ve Düşünme Seviyesine Duyarlı Süre** (`agent_transport.py`) | Windows’ta Win32 Job Object + `taskkill /T /F` (`CREATE_NO_WINDOW`), POSIX’te `killpg` ile alt süreç ağaçları eksiksiz sonlandırılır; temizlik doğrulanamazsa `AgentCleanupError` yeni çağrıları kilitler. Varsayılan süreler düşünme seviyesine göre ölçeklenir (`low: 240s`, `medium: 300s`, `high: 420s`, `xhigh/max: 600s`) ve canlı çıktı akışı varken `+120s` ek süre tanınır. |
| **Açık Onaylı Kodlama Devri** (`coding_handoff.py`) | Masaüstü uygulamasında `confirmed_by_user=True` ve geçerli hedef çalışma klasörü olmadan kodlama başlatılmaz; plan bütünlüğü `sha256` özetiyle doğrulanır. MCP tarafında `boardroom_plan_decision(action="handoff")` kendiliğinden süreç başlatmaz, yalnızca doğrulanmış devir paketini aktif ajana döndürür. |
| **Deklaratif Özel CLI Ajanları (`custom_cli.py`)** | `cli:<slug>` profilleri yalnızca `kind="cli_agent"` için geçerlidir (`shell=False`, kabuk/yorumlayıcı engeli). Pasif keşifte komut çalıştırılmaz; açık kullanıcı onayıyla 3 aşamalı doğrulama (`--help` salt okunur bayrak kanıtı + izole bağlantı testi + aktif olumsuz yazma kanarya testi) ve kanonik JSON `verified_digest` (çözümlenmiş yol + yürütülebilir dosya `SHA-256`) geçmeden kurula alınmaz. Oturum kaydında yalnız `custom_cli_digests` saklanır; `resume`/`revise` sırasında değişim engellenir ve kodlama devri yalnız yerleşik `codex`/`antigravity` ile sınırlıdır. |
| **Özel / Yerel OpenAI-Uyumlu Sağlayıcı Güvenliği** (`config.py`, `api_transport.py`, `session_service.py`) | `custom:<id>` uç noktalarında yalnızca `http://`/`https://` kabul edilir, URL içi kimlik bilgisi ve boşluk reddedilir; `httpx.Client(follow_redirects=False)` ile yönlendirme üzerinden anahtar sızıntısı önlenir. Uzak (`non-loopback`) sağlayıcılar için açık `allow_custom_remote=True` onayı gerekir; `transcript.json` içine ham `base_url` yazılmaz, yalnızca 16 karakterlik `SHA-256` uç nokta özeti (`custom_provider_digests`) saklanır ve `resume`/`revise` sırasında değişim kontrol edilir. |
| **Gizlilik Maskelemesi** (`process_console.py`, `session_log.py`) | API anahtarları, Bearer token’lar, ajan oturum UUID’leri ve kişisel yerel kullanıcı yolları Süreç Konsolu’ndan, hata özetlerinden ve dışa aktarılan raporlardan temizlenir. |

---

## Dosya ve Modül Haritası

### Çekirdek Katman (`ai_boardroom/` — Arayüz Bağımsız)

| Dosya | Sorumluluğu |
| --- | --- |
| [`orchestrator.py`](ai_boardroom/orchestrator.py) | `DiscussionEngine` ve `DiscussionCallbacks`; tur yaşam döngüsü, durum makinesi, müdahaleler, harici/CLI/API rol yürütme ve Başkan sentezi. |
| [`cli_session.py`](ai_boardroom/cli_session.py) | Web, MCP ve Terminal istemcilerinin ortak kullandığı eşzamanlı-güvenli oturum ve olay akışı denetleyicisi (`CliSession`). |
| [`agent_bridge.py`](ai_boardroom/agent_bridge.py) | Motorun `kind="cli_agent"` isteklerini seri kuyruk üzerinden yerel CLI ajanlarına köprüler; başarısızlıkta sessiz model/sağlayıcı geçişi yapmaz. |
| [`agent_catalog.py`](ai_boardroom/agent_catalog.py) | Codex CLI (`codex app-server`) ve Antigravity CLI (`agy models`) için canlı kimlik, model, `reasoning_effort` ve salt okunur yetenek keşfi. |
| [`agent_transport.py`](ai_boardroom/agent_transport.py) | İzole CLI alt süreç yürütme, `CREATE_NO_WINDOW` sessiz çalışma, Win32 Job Object süreç ağacı temizliği ve düşünme seviyesine duyarlı zaman aşımı. |
| [`api_transport.py`](ai_boardroom/api_transport.py) | `multiprocessing.spawn` çocuk sürecinde izole HTTP API çağrıları (`openrouter`, `openai`, `anthropic`, `gemini`, `groq`), süre sınırı ve iptal. |
| [`mcp_server.py`](ai_boardroom/mcp_server.py) | Resmî `mcp` SDK (`stdio`) sunucusu: 17 araç, 3 gizlilik filtreli kaynak ve 2 istem. |
| [`coding_handoff.py`](ai_boardroom/coding_handoff.py) | SHA-256 plan özeti, `coding_handoff_vN.md` oluşturma ve onaylı Codex/Antigravity kodlama süreci başlatma (Qt bağımsız). |
| [`process_console.py`](ai_boardroom/process_console.py) | Gizlilik filtreli, salt okunur ve sınırlı bellekli alt süreç komut/çıkış kodu günlüğü (`ProcessConsole`). |
| [`session_service.py`](ai_boardroom/session_service.py) | Oturum doğrulama, yarım oturum kurtarma, plan revizyon zinciri, devir adayları ve dışa aktarım servisleri. |
| [`negotiation.py`](ai_boardroom/negotiation.py) | Saf `META` ayrıştırma, karar/soru/itiraz eşleme, ortak destek hesabı ve dayanak raporu biçimlendirme. |
| [`prompts.py`](ai_boardroom/prompts.py) | Katılımcı tur prompt’ları ve Başkan sentez prompt’u derleyici. |
| [`plan_options.py`](ai_boardroom/plan_options.py) | Proje ölçeği, kod politikası, plan ayrıntısı, token tavanları ve otomatik `plan_review` kapsam kontrolü. |
| [`routing.py`](ai_boardroom/routing.py) | Ücretsiz/ücretli politika, hız sınırlama (`RequestPacer`) ve hata sınıflandırması. |
| [`model_catalog.py`](ai_boardroom/model_catalog.py) | OpenRouter model kataloğu çekme, yerel önbellek, kimlik doğrulama ve fiyat biçimlendirme. |
| [`account.py`](ai_boardroom/account.py) | OpenRouter kredi bakiyesi ve ücretsiz günlük hak sorguları. |
| [`session_log.py`](ai_boardroom/session_log.py) & [`readable_report.py`](ai_boardroom/readable_report.py) | `transcript.json`, plan-önce `ozet.md` ve tek dosyalık yazdırılabilir HTML rapor (`okunabilir_rapor.html`) üretimi. |
| [`config.py`](ai_boardroom/config.py) & [`storage.py`](ai_boardroom/storage.py) | Yerel `~/.yz_panel` profil yönetimi, atomik yazım (`atomic_write`) ve ekip önayarları. |
| [`cli.py`](ai_boardroom/cli.py) | Etkileşimli terminal ve `--jsonl` otomasyon protokolü. |

### Modern Masaüstü / Web Katmanı (`ai_boardroom/web/` ve `frontend/`)

| Dosya | Sorumluluğu |
| --- | --- |
| [`Baslat.bat`](Baslat.bat) & [`__main__.py`](ai_boardroom/__main__.py) | Varsayılan sessiz başlatıcı (`pythonw.exe` + modern Web/pywebview); `--browser`, `--qt`, `--kisayol` yönlendirmeleri. |
| [`web/app.py`](ai_boardroom/web/app.py) & [`web/security.py`](ai_boardroom/web/security.py) | FastAPI REST + SSE uçları, `web_prefs.json` tema/pencere kalıcılığı, `/favicon.ico`, token ve `Host`/`Origin` doğrulaması. |
| [`web/__main__.py`](ai_boardroom/web/__main__.py) | `pythonw` stdio koruması, Windows AppUserModelID (`FikrimVar.AIBoardroom`), simgeli `pywebview` penceresi ve kalıcı geometri. |
| [`frontend/src/`](frontend/src/) | React 19 + Tailwind arayüzü: `Sidebar`, `ModalShell` (sürüklenebilir/boyutlandırılabilir), `DiscussionPage`, `PlanPage`, `SettingsPage`, `HistoryPage`, `UsagePage` (Süreç Konsolu dahil) ve `CodingHandoffModal`. |
| [`ai_boardroom/web/static/`](ai_boardroom/web/static/) | Üretim için derlenmiş statik arayüz paketi. |

### Yedek PyQt6 Arayüzü (`ai_boardroom/ui/`)

| Dosya | Sorumluluğu |
| --- | --- |
| [`main.py`](ai_boardroom/main.py), [`ui/main_window.py`](ai_boardroom/ui/main_window.py) & `ui/*_ui.py` | `--qt` parametresiyle erişilen yedek PyQt6 masaüstü uygulaması, QThread işçi adaptörleri (`ui/workers.py`) ve PDF yazdırma desteği. |

---

## Yerel Veriler ve Dışa Giden Bilgiler

| Veri | Saklama ve Kullanım |
| --- | --- |
| API anahtarları | Şu an yerel `~/.yz_panel/config.json` dosyasında saklanır *(işletim sistemi anahtar kasasına taşıma `v2.4.0` önceliğidir)*. Yalnızca ilgili sağlayıcı çağrısında kullanılır; günlüklere ve CLI alt süreçlerine aktarılmaz. |
| Müzakere bağlamı | Seçili katılımcı/Başkan modeline (OpenRouter veya yerel CLI ajanına) yalnızca ilgili konu, rol yönergesi ve tartışma bağlamı gönderilir. |
| Oturum kayıtları ve tercihler | `~/.yz_panel/sessions/` (oturum dosyaları) ve `~/.yz_panel/web_prefs.json` (tema/pencere konumu). Proje Git deposunun dışındadır. |

---

## Doğrulama ve Test Altyapısı

- **Otomatik birim ve entegrasyon testleri (281 test):** `.\.venv\Scripts\python.exe -m unittest discover -s tests -q` — motor, yönlendirme, taşıma, CLI, MCP `stdio` ([test_v22_phase3_mcp.py](tests/test_v22_phase3_mcp.py)), `AgentBridge` ve süreç ağacı temizliği ([test_v22_phase2.py](tests/test_v22_phase2.py)), FastAPI/SSE Web API ve Süreç Konsolu ([test_v23_web_api.py](tests/test_v23_web_api.py)), özel/yerel sağlayıcılar ve kurulum betikleri ([test_v24_custom_providers_and_install.py](tests/test_v24_custom_providers_and_install.py)), deklaratif özel CLI ajanları ve doğrudan API anahtarları ([test_v25_custom_cli_and_direct_keys.py](tests/test_v25_custom_cli_and_direct_keys.py)) ve PyQt6 bağımsızlık denetimi ([test_architecture.py](tests/test_architecture.py)).
- **Yedek Qt duman testi:** `.\.venv\Scripts\python.exe tests\gui_smoke.py` (ağsız, geçici profille).
- **Canlı sağlayıcı doğrulama betikleri:** `tools/live_*.py` yalnızca açıkça `--run` verildiğinde ağa çıkar.
