# AI-Boardroom 2.0 — Mimari ve Kod Bağlam Haritası

AI-Boardroom, kullanıcının seçtiği yapay zekâ modellerini uzmanlık rolleriyle aynı tartışmada bir araya getiren bir Python ve PyQt6 masaüstü uygulamasıdır. Çekirdek müzakere motoru, oturum servisi, yönlendirme, katalog ve kayıt katmanı **PyQt6 bağımsızdır**; masaüstü arayüzü `ai_boardroom/ui/` paketi altında ince bir sunum ve adaptör katmanı olarak çalışır. Kullanıcı turlar arasında soru, itiraz veya öneri güncellemesi (`GÜNCELLE`) ekleyebilir. Uygulama, ortak desteği kayıtlar üzerinden değerlendirir. Kullanıcı planı istediğinde başkan modeli tartışmadan `Kullan / Yap / Yapma / Doğrula` biçiminde bir uygulama görevi çıkarır ve kod bunu otomatik kapsam kontrolünden (`plan_review`) geçirir.

## Sistem mimarisi

```mermaid
flowchart TB
    subgraph APP["Ana Süreç · PyQt6 Masaüstü Katmanı (ai_boardroom/ui/)"]
        BOOT["Başlatıcı (main.py)"]
        UI["Ana Pencere ve Sekme Panelleri (ui/main_window.py, ui/*_ui.py)"]
        WORKERS["Qt İşçi Adaptörleri · DiscussionWorker / SummaryWorker (ui/workers.py)"]
        ACCUI["Hesap İşçisi · AccountWorker QThread (ui/account_ui.py)"]
    end

    subgraph CORE["Çekirdek Katman · PyQt6 Bağımsız (ai_boardroom/)"]
        SVC["Oturum Servisi (session_service.py)"]
        ORCH["Müzakere Motoru · DiscussionEngine (orchestrator.py, negotiation.py, prompts.py, plan_options.py)"]
        ROUTE["Yönlendirme, Katalog ve Hesap (routing.py, model_catalog.py, account.py)"]
    end

    subgraph CHILD["İzole Çocuk Süreç (multiprocessing.spawn)"]
        TRANSPORT["Model Taşıma Katmanı (api_transport.py)"]
    end

    DISK[("Yerel Profil · ~/.yz_panel (storage.py, config.py, session_log.py, readable_report.py)")]
    API(("OpenRouter / Seçili Sağlayıcı API"))

    BOOT --> UI
    UI -->|Doğrulama, kurtarma, dışa aktarım| SVC
    UI -->|Oturum başlat, müdahale, onay| WORKERS
    WORKERS <-->|Saf Python geri çağrıları (DiscussionCallbacks)| ORCH
    WORKERS -->|Qt sinyalleri| UI
    UI -->|Bakiye ve kota sorgusu| ACCUI
    ACCUI -->|Saf Python sorgu| ROUTE
    UI <-->|Katalog yenileme ve model listesi| ROUTE
    UI <-->|Ayarlar ve Geçmiş Kayıtlar| DISK

    SVC --> ORCH
    SVC --> DISK
    ORCH <-->|Model politikası, kota ve bekleme| ROUTE
    ORCH -->|Checkpoint ve Markdown raporlar| DISK
    ORCH <-->|İstek, süre sınırı, iptal / yanıt| TRANSPORT

    ROUTE <-->|Katalog ve hesap sorgusu| API
    ROUTE <-->|Katalog önbelleği| DISK
    TRANSPORT <-->|Model üretim isteği ve yanıtı| API
```

`DiscussionEngine`, PyQt6 gerektirmeden saf Python geri çağrıları (`DiscussionCallbacks`) ile çalışır. Masaüstü uygulamasında `ui/workers.py` içindeki `DiscussionWorker` ve `SummaryWorker` (`QThread`), bu motoru Qt arayüzünden ayrı iş parçacıklarında yürütür ve olayları Qt sinyallerine köprüler. Model üretim isteği ise `multiprocessing` kütüphanesinin `spawn` yöntemiyle ayrı bir çocuk süreçte çalışır (`ai_boardroom` paketi ve 13 işlevsel çekirdek modülü içe aktarılırken `PyQt6` yüklenmez; yalnızca masaüstü GUI giriş noktaları olan `main.py` ve `__main__.py` PyQt6 yükler). Süre dolduğunda, kullanıcı durdurduğunda veya sıradaki modeli seçtiğinde uygulama bu yerel süreci sonlandırır, bitmesini bekler ve gerekirse zorla kapatır. Hesap bilgisi sorguları `account.py` üzerinden `ui/account_ui.py` içindeki `AccountWorker` iş parçacığında yapılır. [Müzakere motoru](ai_boardroom/orchestrator.py#L96) · [Qt işçi adaptörleri](ai_boardroom/ui/workers.py#L7) · [Model çağrısı](ai_boardroom/api_transport.py#L124) · [Hesap sorgusu](ai_boardroom/account.py#L11)

## Bir oturumun akışı

```mermaid
sequenceDiagram
    actor User as Kullanıcı
    participant UI as MainWindow (ui/)
    participant Worker as DiscussionWorker -> DiscussionEngine
    participant Route as RoutePolicy
    participant Child as Çocuk Süreç (api_transport)
    participant API as OpenRouter / Sağlayıcı
    participant Disk as Yerel Disk (~/.yz_panel)

    User->>UI: Konuyu, rolleri, kadroyu ve tur sayısını belirler
    UI->>Worker: session_service doğrulaması sonrası tartışmayı başlatır
    loop Planlanan turlar ve isteğe bağlı Ek Turlar
        loop Turdaki seçili roller
            Worker->>Route: Model politikası, tavan ve bekleme kontrolü
            Route-->>Worker: Uygun aday veya bekleme süresi
            Worker->>Child: İzole süreçte rol talimatı ve bağlamla çağrı
            Child->>API: Üretim isteği (max_tokens, reasoning_effort)
            API-->>Child: Model yanıtı ve token/maliyet bilgisi
            Child-->>Worker: Temiz yanıt ve kullanım veya güvenli hata özeti
            Worker->>Worker: negotiation.py ile META ayrıştır (karar, güncelleme, soru, itiraz)
            Worker->>Disk: transcript.json checkpoint yazar
            Worker-->>UI: Mesajı ve canlı durumu gösterir
        end
        Note over Worker,UI: Rol yanıtsız kalır veya token sınırında kesilirse round_incomplete durumunda bekler
        Worker-->>UI: Tur sonunda bekler (paused / awaiting_plan)
        User->>UI: Not, Soru, İtiraz, GÜNCELLE, Sonraki Tur veya Ek Tur seçer
        UI->>Worker: Seçilen eylemi iletir
    end
    opt Kullanıcı "Planı Hazırla" ile onaylarsa
        User->>UI: Planı Hazırla seçer
        UI->>Worker: Plan onayını ve varsa biçim notunu iletir
        Worker->>Worker: Ortak desteği kayıtlardan hesaplar
        Worker->>Route: Başkan modeli politikası, tavan ve bekleme kontrolü
        Route-->>Worker: Uygun model ve tavan onayı
        Worker->>Child: Başkan modeli için tek sentez çağrısı başlatır
        Child->>API: Plan üretim isteği (max_tokens, reasoning_effort)
        API-->>Child: Görev metni ve PLAN-KONTROL bloğu
        Child-->>Worker: Yanıt ve kullanım bilgisi
        Worker->>Worker: plan_review ile kapsam ve bölüm kontrolü yapar
        Worker->>Disk: transcript.json ve plan-önce ozet.md kaydeder
        Worker-->>UI: Uygulama görevi, kontrol notları ve tam rapor hazır
    end
```

1. [**Tartışmayı Başlat**](ai_boardroom/ui/main_window.py#L447), `session_service.py` üzerinden konu, katılımcı ve katman kurallarını doğrulayıp `DiscussionEngine` + `DiscussionWorker` ikilisini başlatır. Motor, `prompts.py` aracılığıyla ilgili role başlangıç şartlarını, kronolojik kullanıcı müdahalelerini, önceki turun kısaltılmış konuşma kaydını, o ana kadarki tur bağlamını ve yapılandırılmış müzakere belleğini verir. [Önceki tur bağlamı](ai_boardroom/orchestrator.py#L953) · [Tur prompt derleyici](ai_boardroom/prompts.py#L13)
2. [**Soru, itiraz ve güncellemeler**](ai_boardroom/orchestrator.py#L306) kayda kimlikleriyle eklenir. Kurula sorulan kullanıcı soruları birden fazla rolün yanıtını saklayabilir. Model yanıtındaki `META` alanı `negotiation.py` ile baştan veya sondan güvenle ayrılır; asıl görüş korunur. Ortak destek değerlendirmesi, son tam kurul turundaki geçerli destekleri, sonraki karşı oyları, açık itirazları ve yeniden inceleme işaretlerini esas alır. [Yanıt ayrıştırma](ai_boardroom/negotiation.py#L81) · [Ortak destek hesabı](ai_boardroom/negotiation.py#L181)
3. **Eksik yanıtlar** oturum kaydında korunur. Kalan roller değerlendirildikten sonra kullanıcı eksik rolü yeniden deneyebilir veya uygun bir model varsa devri seçebilir. Ücretli plan profilinde token sınırına takılan yanıt için sistem sonraki denemenin tavanını hesaplar. İstek, kullanıcı **Tavanı Artır ve Dene** seçtiğinde gönderilir. [Yeniden deneme hesabı](ai_boardroom/orchestrator.py#L1089)
4. [**Planı Hazırla**](ai_boardroom/ui/main_window.py#L608) seçilince başkan modeli tartışmanın temizlenmiş dayanaklarından bir uygulama görevi üretir. [`plan_review`](ai_boardroom/plan_options.py#L101) başlangıç şartlarının ve kullanıcı müdahalelerinin plandaki karşılıklarını bölüm ve adım bazında denetler. Rapor diske yazılırken uygulama planı en üste, kanıtlar ve konuşmalar altına yerleştirilir. [Dayanak raporu](ai_boardroom/negotiation.py#L246) · [Başkanın çağrısı](ai_boardroom/orchestrator.py#L1500)

## Dosya haritası

### Çekirdek katman (PyQt6 bağımsız — 13 işlevsel modül)

| Dosya | Sorumluluğu |
| --- | --- |
| [`storage.py`](ai_boardroom/storage.py) | Atomik dosya yazımı (`atomic_write`). |
| [`config.py`](ai_boardroom/config.py) | Yerel ayarlar, ayar yedekleri, `DEFAULT_ROUTING`, plan modelleri ve 3 kademeli ekip önayarı. |
| [`account.py`](ai_boardroom/account.py) | OpenRouter ücretsiz hak ve bakiye sorguları (Qt bağımsız). |
| [`model_catalog.py`](ai_boardroom/model_catalog.py) | OpenRouter kataloğunu okuma, yerelde önbelleğe alma, model kimliği doğrulama, kapsam filtresi ve fiyat biçimlendirme. |
| [`routing.py`](ai_boardroom/routing.py) | Ücretsiz ve ücretli kullanım politikası, model adayları, hata sınıflandırması ve istek aralıkları. |
| [`api_transport.py`](ai_boardroom/api_transport.py) | Sağlayıcı istemcileri, ayrı süreçte model çağrısı, `reasoning_effort` aktarımı, toplam süre sınırı ve yerel süreç temizliği. |
| [`plan_options.py`](ai_boardroom/plan_options.py) | Proje ölçeği, kod örneği kuralı, plan ayrıntısı, yanıt tavanı seçenekleri ve otomatik kapsam kontrolü (`plan_review`). |
| [`session_log.py`](ai_boardroom/session_log.py) | Oturum kayıtları (`transcript.json`), plan-önce Markdown rapor üretimi, görev metnini ayırma ve Geçmiş Kayıtlar görünümleri. |
| [`readable_report.py`](ai_boardroom/readable_report.py) | Oturum kayıtlarını (`transcript.json`) içeriği değiştirmeden tek dosyalık okunabilir HTML (`okunabilir_rapor.html`) ve sade Markdown görünümüne dönüştürme. |
| [`negotiation.py`](ai_boardroom/negotiation.py) | Saf `META` ayrıştırma, referans eşleme, ortak destek değerlendirmesi ve dayanak raporu biçimlendirme. |
| [`prompts.py`](ai_boardroom/prompts.py) | Saf katılımcı tur prompt'u ve başkan sentez prompt'u derleme. |
| [`orchestrator.py`](ai_boardroom/orchestrator.py) | PyQt6 bağımsız `DiscussionEngine` ve `DiscussionCallbacks`; tur yaşam döngüsü, durum yönetimi, müdahaleler, model devri ve başkan çağrısı. |
| [`session_service.py`](ai_boardroom/session_service.py) | Oturum başlatma/devam/özet-tekrar doğrulaması, yarım oturum kurtarma, devir adayları ve dışa aktarım servisleri. |

### Masaüstü giriş noktaları ve arayüz katmanı (PyQt6)

| Dosya | Sorumluluğu |
| --- | --- |
| [`Baslat.bat`](Baslat.bat), [`__main__.py`](ai_boardroom/__main__.py) ve [`main.py`](ai_boardroom/main.py) | Windows başlatıcısı ve PyQt6 masaüstü GUI giriş noktaları (`QApplication` + `MainWindow` bağlama; import anında PyQt6 gerektirir). |
| [`ui/main_window.py`](ai_boardroom/ui/main_window.py) | Ana pencere (`MainWindow`), sekmelerin bağlanması, oturum akışı koordinasyonu ve kurtarma/uyarı şeritleri. |
| [`ui/workers.py`](ai_boardroom/ui/workers.py) | `DiscussionWorker` ve `SummaryWorker` (`QThread` adaptörleri ve Qt sinyal köprüsü). |
| [`ui/boardroom_ui.py`](ai_boardroom/ui/boardroom_ui.py) | Tartışma sekmesi (`BoardroomPanel`), konu/seçenek alanı, konuşma akışı, müdahale çubuğu, ek tur ve devir diyalogları. |
| [`ui/summary_ui.py`](ai_boardroom/ui/summary_ui.py) | Uygulama Planı sekmesi (`SummaryPanel`), plan/tam rapor geçişi, kopyalama ve okunabilir rapor dışa aktarımı. |
| [`ui/history_ui.py`](ai_boardroom/ui/history_ui.py) | Geçmiş Kayıtlar sekmesi (`HistoryPanel`), PDF yazdırma, kurtarma ve okunabilir rapor yardımcıları. |
| [`ui/settings_ui.py`](ai_boardroom/ui/settings_ui.py) | Ayarlar sekmesi (`SettingsPanel`, `PersonaRow`), API anahtarları, ekip önayarları ve başkan kısayolları. |
| [`ui/model_ui.py`](ai_boardroom/ui/model_ui.py) | Model Kütüphanesi (`ModelLibrary`), model seçici (`ModelPicker`), özel model düzenleyici ve katalog işçisi (`CatalogWorker`). |
| [`ui/activity_ui.py`](ai_boardroom/ui/activity_ui.py) | Canlı tur ve model durumu (`ActivityPanel`), süre, bekleme, hata ve deneme günlüğü. |
| [`ui/account_ui.py`](ai_boardroom/ui/account_ui.py) | Hesap bakiye/kota paneli (`AccountPanel`) ve arka plan sorgu işçisi (`AccountWorker`). |
| [`ui/classroom_style.py`](ai_boardroom/ui/classroom_style.py) | Ortak Qt stilleri, renkler, tablolar ve klavye odak göstergeleri. |
| [`tools/create_windows_shortcut.ps1`](tools/create_windows_shortcut.ps1) | Uygulama simgesini kullanan Windows masaüstü kısayolunu oluşturma. |

## Yerel kayıt ve sağlayıcıya giden veriler

| Veri | Nerede ve nasıl kullanılır? |
| --- | --- |
| API anahtarları | Yerel profilin `config.json` dosyasında ve ayar yedeklerinde düz metin olarak saklanır. Sağlayıcı çağrılarında kimlik doğrulamak için kullanılır. |
| Müzakere bağlamı | Model çağrısında konu, rol talimatı ve ilgili tartışma kayıtları seçilen sağlayıcıya iletilir. |
| Oturum kayıtları | Yerel `sessions/` klasöründe `transcript.json`, tamamlanan oturum için `ozet.md`, eksik oturum için `oturum_raporu.md` ve kullanıcı istediğinde `okunabilir_rapor.html` tutulur. Geçmiş Kayıtlar bu dosyalardan okunur. |
| Teknik hata bilgileri | Model taşıma süreci ham SDK hata içeriği yerine hata sınıfı, HTTP durumu ve yeniden deneme bilgisi gibi alanları üst sürece iletir. |

Varsayılan profil Windows’ta `%USERPROFILE%\.yz_panel`, macOS ve Linux’ta `~/.yz_panel` altında bulunur. Ayar ve kayıt dosyaları proje deposunun dışındadır. [Yerel ayarlar](ai_boardroom/config.py#L147) · [Atomik yazım](ai_boardroom/storage.py#L6)

## Testler

- [`Test.bat`](Test.bat) Windows’ta çevrimdışı birim testlerini çalıştırır. [`test_boardroom.py`](tests/test_boardroom.py) müzakere ve kurtarmayı, [`test_routing.py`](tests/test_routing.py) ve [`test_paid_plan.py`](tests/test_paid_plan.py) model politikasını ve plan kontrolünü, [`test_transport.py`](tests/test_transport.py) süre sınırı ve süreç temizliğini, [`test_readable_report.py`](tests/test_readable_report.py) okunabilir HTML/Markdown rapor dönüşümünü, [`test_account.py`](tests/test_account.py) ve [`test_session_service.py`](tests/test_session_service.py) Qt bağımsız hesap ve oturum servislerini, [`test_headless_engine.py`](tests/test_headless_engine.py) PyQt6 olmadan uçtan uca tartışma oturumunu, [`test_baseline_behaviors.py`](tests/test_baseline_behaviors.py) temel arayüz/kurtarma davranışlarını, [`test_architecture.py`](tests/test_architecture.py) ise çekirdek modüllerin PyQt6 bağımsızlığını ve döngüsüzlüğünü sınar.
- [`gui_smoke.py`](tests/gui_smoke.py) geçici kayıtlar ve test yanıtlarıyla Qt arayüzündeki oturum, rapor ve PDF akışlarını (normal, `--dark-settings` ve `--scaled`) çalıştırır.
- [`tools/`](tools/) altındaki canlı model kontrol betikleri, gerçek API çağrıları için açıkça `--run` seçeneği ister.
