# AI-Boardroom 2.0 — Mimari ve Kod Bağlam Haritası

AI-Boardroom, kullanıcının seçtiği yapay zekâ modellerini uzmanlık rolleriyle aynı tartışmada bir araya getiren bir Python ve PyQt6 masaüstü uygulamasıdır. Kullanıcı turlar arasında soru veya itiraz ekleyebilir. Uygulama, ortak desteği kayıtlar üzerinden değerlendirir. Kullanıcı planı istediğinde başkan modeli tartışmadan `Kullan / Yap / Yapma / Doğrula` biçiminde bir uygulama görevi çıkarır.

## Sistem mimarisi

```mermaid
flowchart TD
    UI["Arayüz<br/>main.py · activity_ui.py · model_ui.py<br/>account_ui.py · classroom_style.py"]
    ORCH["Müzakere<br/>orchestrator.py · plan_options.py"]
    ROUTE["Yönlendirme ve model politikası<br/>routing.py · model_catalog.py"]
    TRANSPORT["Model çağrısı<br/>api_transport.py · ayrı süreç"]
    DISK["Yerel ayarlar ve oturum kayıtları<br/>config.py · session_log.py"]
    API["OpenRouter veya seçili sağlayıcı"]

    UI -->|Oturum ve kullanıcı müdahalesi| ORCH
    ORCH -->|Qt sinyalleri| UI
    ORCH -->|Model uygunluğu, kota ve istek aralığı| ROUTE
    ORCH -->|Bağlam ve model çağrısı| TRANSPORT
    TRANSPORT -->|Üretim isteği| API
    UI -->|Hesap bilgisi sorgusu| API
    ROUTE -->|Model kataloğu| API
    UI -->|Ayarlar ve Geçmiş Kayıtlar| DISK
    ORCH -->|Oturum durumu ve rapor| DISK
```

`DiscussionWorker`, müzakereyi Qt arayüzünden ayrı bir iş parçacığında yürütür. Model üretim isteği ise `multiprocessing` kütüphanesinin `spawn` yöntemiyle ayrı bir süreçte çalışır. Süre dolduğunda, kullanıcı durdurduğunda veya sıradaki modeli seçtiğinde uygulama bu yerel süreci sonlandırır, bitmesini bekler ve gerekirse zorla kapatır. Hesap bilgisi sorguları `AccountWorker` adlı ayrı bir Qt iş parçacığında yapılır. [Tartışma işçisi](ai_boardroom/orchestrator.py#L102) · [Model çağrısı](ai_boardroom/api_transport.py#L119) · [Hesap sorgusu](ai_boardroom/account_ui.py#L51)

## Bir oturumun akışı

```mermaid
sequenceDiagram
    actor User as Kullanıcı
    participant UI as MainWindow
    participant Worker as DiscussionWorker
    participant Route as RoutePolicy
    participant Child as Model çağrısı süreci
    participant Disk as Yerel oturum kaydı

    User->>UI: Konuyu, rolleri ve tur sayısını belirler
    UI->>Worker: Tartışmayı başlatır
    loop Her tur
        loop Seçili roller
            Worker->>Route: Model ve kullanım katmanını doğrular
            Worker->>Child: Rol talimatı ve tartışma bağlamıyla çağrı yapar
            Child-->>Worker: Yanıt ve kullanım bilgisi veya yapılandırılmış hata
            Worker->>Disk: Mesajı ve oturum durumunu kaydeder
            Worker-->>UI: Mesajı ve model durumunu gösterir
        end
        Worker-->>UI: Tur sonunda kullanıcı kararını bekler
        User->>UI: Soru ekler, sonraki tura geçer veya planı ister
        UI->>Worker: Seçilen eylemi iletir
    end
    opt Kullanıcı plan üretimini onaylarsa
        Worker->>Worker: Ortak desteği müzakere kayıtlarından hesaplar
        Worker->>Child: Başkan modelinden uygulama görevini ister
        Worker->>Disk: Planı, dayanakları ve konuşma kaydını kaydeder
        Worker-->>UI: Uygulama planı ve tam rapor hazır
    end
```

1. [**Tartışmayı Başlat**](ai_boardroom/main.py#L1616), konu ve ayarları kontrol edip tartışma işçisini başlatır. İşçi, ilgili role önceki turun kısaltılmış konuşma kaydını, o ana kadarki tur bağlamını ve yapılandırılmış müzakere kayıtlarını verir. [Önceki tur bağlamı](ai_boardroom/orchestrator.py#L908)
2. [**Soru ve itirazlar**](ai_boardroom/orchestrator.py#L249) kayda kimlikleriyle eklenir. Model yanıtındaki `META` alanı, görünür metinden ayrılır. Ortak destek değerlendirmesi, son tam kurul turundaki geçerli destekleri, sonraki karşı oyları ve açık itirazları esas alır. [Yanıt ayrıştırma](ai_boardroom/orchestrator.py#L623) · [Ortak destek hesabı](ai_boardroom/orchestrator.py#L822)
3. **Eksik yanıtlar** oturum kaydında korunur. Kalan roller değerlendirildikten sonra kullanıcı eksik rolü yeniden deneyebilir veya uygun bir model varsa devri seçebilir. Ücretli plan profilinde token sınırına takılan yanıt için sistem sonraki denemenin tavanını hesaplar. İstek, kullanıcı **Tavanı Artır ve Dene** seçtiğinde gönderilir. [Yeniden deneme hesabı](ai_boardroom/orchestrator.py#L995)
4. [**Planı Hazırla**](ai_boardroom/main.py#L1852) seçilince başkan modeli tartışmanın dayanaklarından bir uygulama görevi üretir. Rapor, kodun doğruladığı ortak destek ile başkanın önerilerini ayrı gösterir. [Dayanak raporu](ai_boardroom/orchestrator.py#L856) · [Başkanın çağrısı](ai_boardroom/orchestrator.py#L1413)

## Dosya haritası

| Dosya | Sorumluluğu |
| --- | --- |
| [`Baslat.bat`](Baslat.bat) ve [`__main__.py`](ai_boardroom/__main__.py) | Windows başlatıcısı proje sanal ortamını kullanır. Python giriş noktası ana pencereyi açan `main()` işlevini çağırır. |
| [`main.py`](ai_boardroom/main.py) | Ana pencere, sekmeler, rol düzenleme, kullanıcı eylemleri, oturum kurtarma ve rapor görünümü. |
| [`orchestrator.py`](ai_boardroom/orchestrator.py) | Turlar, rolün model kimliği, kullanıcı müdahaleleri, bağlam, takip kayıtları, ortak destek hesabı ve başkan çağrısı. |
| [`api_transport.py`](ai_boardroom/api_transport.py) | Sağlayıcı istemcileri, ayrı süreçte model çağrısı, toplam süre sınırı ve yerel süreç temizliği. |
| [`routing.py`](ai_boardroom/routing.py) | Ücretsiz ve ücretli kullanım politikası, model adayları, hata sınıflandırması ve istek aralıkları. |
| [`plan_options.py`](ai_boardroom/plan_options.py) | Proje ölçeği, kod örneği kuralı, plan ayrıntısı ve yanıt tavanı seçenekleri. |
| [`model_catalog.py`](ai_boardroom/model_catalog.py) | OpenRouter kataloğunu okuma, yerelde önbelleğe alma ve fiyatları biçimlendirme. |
| [`model_ui.py`](ai_boardroom/model_ui.py) | Model Kütüphanesi, model seçimi ve katalog işlemlerinin arayüzü. |
| [`activity_ui.py`](ai_boardroom/activity_ui.py) | Canlı tur ve model durumu, süre, bekleme, hata ve deneme günlüğü. |
| [`account_ui.py`](ai_boardroom/account_ui.py) | OpenRouter ücretsiz hak ve bakiye sorguları ile bunların arayüzü. |
| [`classroom_style.py`](ai_boardroom/classroom_style.py) | Ortak Qt stilleri, renkler, tablolar ve klavye odak göstergeleri. |
| [`config.py`](ai_boardroom/config.py) | Yerel ayarlar, ayar yedekleri ve hazır model kadroları. |
| [`session_log.py`](ai_boardroom/session_log.py) | Oturum dosyalarını güvenli biçimde yazma, görev metnini ayırma ve Geçmiş Kayıtlar görünümlerini hazırlama. |
| [`tools/create_windows_shortcut.ps1`](tools/create_windows_shortcut.ps1) | Uygulama simgesini kullanan Windows masaüstü kısayolunu oluşturma. |

## Yerel kayıt ve sağlayıcıya giden veriler

| Veri | Nerede ve nasıl kullanılır? |
| --- | --- |
| API anahtarları | Yerel profilin `config.json` dosyasında ve ayar yedeklerinde düz metin olarak saklanır. Sağlayıcı çağrılarında kimlik doğrulamak için kullanılır. |
| Müzakere bağlamı | Model çağrısında konu, rol talimatı ve ilgili tartışma kayıtları seçilen sağlayıcıya iletilir. |
| Oturum kayıtları | Yerel `sessions/` klasöründe `transcript.json`, tamamlanan oturum için `ozet.md`, eksik oturum için `oturum_raporu.md` tutulur. Geçmiş Kayıtlar bu dosyalardan okunur. |
| Teknik hata bilgileri | Model taşıma süreci ham SDK hata içeriği yerine hata sınıfı, HTTP durumu ve yeniden deneme bilgisi gibi alanları üst sürece iletir. |

Varsayılan profil Windows’ta `%USERPROFILE%\.yz_panel`, macOS ve Linux’ta `~/.yz_panel` altında bulunur. Ayar ve kayıt dosyaları proje deposunun dışındadır. [Yerel ayarlar](ai_boardroom/config.py#L126) · [Dosya yazımı](ai_boardroom/session_log.py#L52)

## Testler

- [`Test.bat`](Test.bat) Windows’ta çevrimdışı birim testlerini çalıştırır. [`test_boardroom.py`](tests/test_boardroom.py) müzakere ve kurtarmayı, [`test_routing.py`](tests/test_routing.py) ve [`test_paid_plan.py`](tests/test_paid_plan.py) model politikasını, [`test_transport.py`](tests/test_transport.py) süre sınırı ve süreç temizliğini sınar.
- [`gui_smoke.py`](tests/gui_smoke.py) geçici kayıtlar ve test yanıtlarıyla Qt arayüzündeki oturum, rapor ve PDF akışlarını çalıştırır.
- [`tools/`](tools/) altındaki canlı model kontrol betikleri, gerçek API çağrıları için açıkça `--run` seçeneği ister.
