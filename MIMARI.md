# AI-Boardroom 2.0 — Mimari ve Kod Bağlam Haritası

AI-Boardroom, kullanıcının seçtiği yapay zekâ modellerini uzmanlık rolleriyle aynı tartışmada bir araya getiren bir Python ve PyQt6 masaüstü uygulamasıdır. Kullanıcı turlar arasında soru, itiraz veya öneri güncellemesi (`GÜNCELLE`) ekleyebilir. Uygulama, ortak desteği kayıtlar üzerinden değerlendirir. Kullanıcı planı istediğinde başkan modeli tartışmadan `Kullan / Yap / Yapma / Doğrula` biçiminde bir uygulama görevi çıkarır ve kod bunu otomatik kapsam kontrolünden (`plan_review`) geçirir.

## Sistem mimarisi

```mermaid
flowchart TB
    subgraph APP["Ana Süreç · PyQt6 Uygulaması"]
        UI["Arayüz · MainWindow (main.py, activity_ui.py, model_ui.py)"]
        ACC["Hesap İşçisi · AccountWorker QThread (account_ui.py)"]
        ORCH["Müzakere Motoru · DiscussionWorker QThread (orchestrator.py, plan_options.py)"]
        ROUTE["Yönlendirme ve Katalog (routing.py, model_catalog.py)"]
    end

    subgraph CHILD["İzole Çocuk Süreç (multiprocessing.spawn)"]
        TRANSPORT["Model Taşıma Katmanı (api_transport.py)"]
    end

    DISK[("Yerel Profil · ~/.yz_panel (config.py, session_log.py, readable_report.py)")]
    API(("OpenRouter / Seçili Sağlayıcı API"))

    UI -->|Oturum başlat, müdahale, onay| ORCH
    ORCH -->|Mesaj, durum ve plan sinyalleri| UI
    UI -->|Bakiye ve kota sorgusu| ACC
    ACC -->|Hesap sonucu| UI
    UI <-->|Katalog yenileme ve model listesi| ROUTE
    UI <-->|Ayarlar ve Geçmiş Kayıtlar| DISK

    ORCH <-->|Model politikası, kota ve bekleme| ROUTE
    ORCH -->|Checkpoint ve Markdown raporlar| DISK
    ORCH <-->|İstek, süre sınırı, iptal / yanıt| TRANSPORT

    ROUTE <-->|Katalog yenileme| API
    ROUTE <-->|Katalog önbelleği| DISK
    ACC <-->|Hesap bilgisi sorgusu| API
    TRANSPORT <-->|Model üretim isteği ve yanıtı| API
```

`DiscussionWorker`, müzakereyi Qt arayüzünden ayrı bir iş parçacığında yürütür. Model üretim isteği ise `multiprocessing` kütüphanesinin `spawn` yöntemiyle ayrı bir çocuk süreçte çalışır. Süre dolduğunda, kullanıcı durdurduğunda veya sıradaki modeli seçtiğinde uygulama bu yerel süreci sonlandırır, bitmesini bekler ve gerekirse zorla kapatır. Hesap bilgisi sorguları `AccountWorker` adlı ayrı bir Qt iş parçacığında yapılır. [Tartışma işçisi](ai_boardroom/orchestrator.py#L112) · [Model çağrısı](ai_boardroom/api_transport.py#L124) · [Hesap sorgusu](ai_boardroom/account_ui.py#L51)

## Bir oturumun akışı

```mermaid
sequenceDiagram
    actor User as Kullanıcı
    participant UI as MainWindow
    participant Worker as DiscussionWorker
    participant Route as RoutePolicy
    participant Child as Çocuk Süreç (api_transport)
    participant API as OpenRouter / Sağlayıcı
    participant Disk as Yerel Disk (~/.yz_panel)

    User->>UI: Konuyu, rolleri, kadroyu ve tur sayısını belirler
    UI->>Worker: Tartışmayı başlatır
    loop Planlanan turlar ve isteğe bağlı Ek Turlar
        loop Turdaki seçili roller
            Worker->>Route: Model politikası, tavan ve bekleme kontrolü
            Route-->>Worker: Uygun aday veya bekleme süresi
            Worker->>Child: İzole süreçte rol talimatı ve bağlamla çağrı
            Child->>API: Üretim isteği (max_tokens, reasoning_effort)
            API-->>Child: Model yanıtı ve token/maliyet bilgisi
            Child-->>Worker: Temiz yanıt ve kullanım veya güvenli hata özeti
            Worker->>Worker: META ayrıştır (karar, güncelleme, soru, itiraz)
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

1. [**Tartışmayı Başlat**](ai_boardroom/main.py#L1744), konu ve ayarları kontrol edip tartışma işçisini başlatır. İşçi, ilgili role başlangıç şartlarını, kronolojik kullanıcı müdahalelerini, önceki turun kısaltılmış konuşma kaydını, o ana kadarki tur bağlamını ve yapılandırılmış müzakere belleğini verir. [Önceki tur bağlamı](ai_boardroom/orchestrator.py#L1043)
2. [**Soru, itiraz ve güncellemeler**](ai_boardroom/orchestrator.py#L261) kayda kimlikleriyle eklenir. Kurula sorulan kullanıcı soruları birden fazla rolün yanıtını saklayabilir. Model yanıtındaki `META` alanı baştan veya sondan güvenle ayrılır; asıl görüş korunur. Ortak destek değerlendirmesi, son tam kurul turundaki geçerli destekleri, sonraki karşı oyları, açık itirazları ve yeniden inceleme işaretlerini esas alır. [Yanıt ayrıştırma](ai_boardroom/orchestrator.py#L637) · [Ortak destek hesabı](ai_boardroom/orchestrator.py#L951)
3. **Eksik yanıtlar** oturum kaydında korunur. Kalan roller değerlendirildikten sonra kullanıcı eksik rolü yeniden deneyebilir veya uygun bir model varsa devri seçebilir. Ücretli plan profilinde token sınırına takılan yanıt için sistem sonraki denemenin tavanını hesaplar. İstek, kullanıcı **Tavanı Artır ve Dene** seçtiğinde gönderilir. [Yeniden deneme hesabı](ai_boardroom/orchestrator.py#L1202)
4. [**Planı Hazırla**](ai_boardroom/main.py#L1982) seçilince başkan modeli tartışmanın temizlenmiş dayanaklarından bir uygulama görevi üretir. [`plan_review`](ai_boardroom/plan_options.py#L101) başlangıç şartlarının ve kullanıcı müdahalelerinin plandaki karşılıklarını bölüm ve adım bazında denetler. Rapor diske yazılırken uygulama planı en üste, kanıtlar ve konuşmalar altına yerleştirilir. [Dayanak raporu](ai_boardroom/orchestrator.py#L987) · [Başkanın çağrısı](ai_boardroom/orchestrator.py#L1639)

## Dosya haritası

| Dosya | Sorumluluğu |
| --- | --- |
| [`Baslat.bat`](Baslat.bat) ve [`__main__.py`](ai_boardroom/__main__.py) | Windows başlatıcısı proje sanal ortamını kullanır. Python giriş noktası ana pencereyi açan `main()` işlevini çağırır. |
| [`main.py`](ai_boardroom/main.py) | Ana pencere, sekmeler, rol ve ekip önayarı düzenleme, kullanıcı eylemleri, oturum kurtarma ve rapor görünümü. |
| [`orchestrator.py`](ai_boardroom/orchestrator.py) | Turlar, rolün model kimliği, kullanıcı müdahaleleri, bağlam, takip kayıtları, karar güncellemeleri, ortak destek hesabı ve başkan çağrısı. |
| [`api_transport.py`](ai_boardroom/api_transport.py) | Sağlayıcı istemcileri, ayrı süreçte model çağrısı, `reasoning_effort` aktarımı, toplam süre sınırı ve yerel süreç temizliği. |
| [`routing.py`](ai_boardroom/routing.py) | Ücretsiz ve ücretli kullanım politikası, model adayları, hata sınıflandırması ve istek aralıkları. |
| [`plan_options.py`](ai_boardroom/plan_options.py) | Proje ölçeği, kod örneği kuralı, plan ayrıntısı, yanıt tavanı seçenekleri ve otomatik kapsam kontrolü (`plan_review`). |
| [`model_catalog.py`](ai_boardroom/model_catalog.py) | OpenRouter kataloğunu okuma, yerelde önbelleğe alma ve fiyatları biçimlendirme. |
| [`model_ui.py`](ai_boardroom/model_ui.py) | Model Kütüphanesi, model seçimi ve katalog işlemlerinin arayüzü. |
| [`activity_ui.py`](ai_boardroom/activity_ui.py) | Canlı tur ve model durumu, süre, bekleme, hata ve deneme günlüğü. |
| [`account_ui.py`](ai_boardroom/account_ui.py) | OpenRouter ücretsiz hak ve bakiye sorguları ile bunların arayüzü. |
| [`classroom_style.py`](ai_boardroom/classroom_style.py) | Ortak Qt stilleri, renkler, tablolar ve klavye odak göstergeleri. |
| [`config.py`](ai_boardroom/config.py) | Yerel ayarlar, ayar yedekleri, 12 plan modeli ve 3 kademeli ekip önayarı. |
| [`session_log.py`](ai_boardroom/session_log.py) | Oturum dosyalarını güvenli biçimde yazma, plan-önce Markdown rapor üretimi, görev metnini ayırma ve Geçmiş Kayıtlar görünümleri. |
| [`readable_report.py`](ai_boardroom/readable_report.py) | Oturum kayıtlarını (`transcript.json`) içeriği değiştirmeden tek dosyalık okunabilir HTML (`okunabilir_rapor.html`) ve sade Markdown görünümüne dönüştürme. |
| [`tools/create_windows_shortcut.ps1`](tools/create_windows_shortcut.ps1) | Uygulama simgesini kullanan Windows masaüstü kısayolunu oluşturma. |

## Yerel kayıt ve sağlayıcıya giden veriler

| Veri | Nerede ve nasıl kullanılır? |
| --- | --- |
| API anahtarları | Yerel profilin `config.json` dosyasında ve ayar yedeklerinde düz metin olarak saklanır. Sağlayıcı çağrılarında kimlik doğrulamak için kullanılır. |
| Müzakere bağlamı | Model çağrısında konu, rol talimatı ve ilgili tartışma kayıtları seçilen sağlayıcıya iletilir. |
| Oturum kayıtları | Yerel `sessions/` klasöründe `transcript.json`, tamamlanan oturum için `ozet.md`, eksik oturum için `oturum_raporu.md` ve kullanıcı istediğinde `okunabilir_rapor.html` tutulur. Geçmiş Kayıtlar bu dosyalardan okunur. |
| Teknik hata bilgileri | Model taşıma süreci ham SDK hata içeriği yerine hata sınıfı, HTTP durumu ve yeniden deneme bilgisi gibi alanları üst sürece iletir. |

Varsayılan profil Windows’ta `%USERPROFILE%\.yz_panel`, macOS ve Linux’ta `~/.yz_panel` altında bulunur. Ayar ve kayıt dosyaları proje deposunun dışındadır. [Yerel ayarlar](ai_boardroom/config.py#L172) · [Dosya yazımı](ai_boardroom/session_log.py#L58)

## Testler

- [`Test.bat`](Test.bat) Windows’ta çevrimdışı birim testlerini çalıştırır. [`test_boardroom.py`](tests/test_boardroom.py) müzakere ve kurtarmayı, [`test_routing.py`](tests/test_routing.py) ve [`test_paid_plan.py`](tests/test_paid_plan.py) model politikasını ve plan kontrolünü, [`test_transport.py`](tests/test_transport.py) süre sınırı ve süreç temizliğini, [`test_readable_report.py`](tests/test_readable_report.py) ise okunabilir HTML/Markdown rapor dönüşümünü sınar.
- [`gui_smoke.py`](tests/gui_smoke.py) geçici kayıtlar ve test yanıtlarıyla Qt arayüzündeki oturum, rapor ve PDF akışlarını çalıştırır.
- [`tools/`](tools/) altındaki canlı model kontrol betikleri, gerçek API çağrıları için açıkça `--run` seçeneği ister.
