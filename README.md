# AI-Boardroom

**İnsan denetimli çoklu model müzakeresi, hibrit CLI ajan kurulu ve MCP karar platformu (`v2.3.0`)**

AI-Boardroom, **OpenRouter API modellerini** ve yerel abonelikli kodlama ajanlarını (**Codex CLI** ve **Antigravity CLI**) aynı tartışma masasında bir araya getiren yerel masaüstü/web uygulaması ve resmî **MCP (`stdio`)** sunucusudur. Konuyu, uzmanlık rollerini, başkan seçimini ve tur sayısını siz belirlersiniz. Katılımcılar salt okunur sınır içinde gerekçeli görüşler sunar, birbirinin sorularını ele alır ve önerilere destek veya itiraz bildirir. Otomatik model/sağlayıcı geçişi varsayılan olarak kapalıdır; nihai plan yalnızca açık onayınızla üretilir ve sonrasında **Planı Kaydet**, **Planı Revize Et** veya açık onaylı **Kodlama Ajanına Devret** seçeneklerinden birini seçersiniz.

**v2.3.0 Yenilikleri:**
- **Modern Masaüstü / Web Arayüzü (`FastAPI + SSE + React/Tailwind + pywebview`):** Siyah konsol penceresi açmadan sessiz başlatma, **Açık / Koyu / Sistem** tema desteği, taşınabilir/boyutlandırılabilir modallar, sürüklenebilir Canlı Aktivite çekmecesi ve kalıcı pencere konumu. *(Eski PyQt6 arayüzü `--qt` parametresiyle yedek olarak korunur.)*
- **Hibrit Kurul (`OpenRouter API + Codex CLI + Antigravity CLI`):** Aynı oturumda hem API modelleri hem de yerel CLI abonelik ajanları bağımsız model, düşünme seviyesi (`reasoning_effort`) ve izole oturum kimliğiyle görev alabilir; salt okunur çalışma doğrulanamayan CLI ajanı çalıştırılmaz.
- **Salt Okunur Süreç Konsolu:** `Kullanım ve Günlük → Süreç Konsolu` sekmesinde arka planda çalışan CLI komutları, çıkış kodları ve gizlilik filtresinden geçirilmiş hata özetleri canlı izlenir.
- **Resmî MCP `stdio` Sunucusu:** Codex ve Antigravity içinden aynı tartışma motorunu yönetmek için 17 araç, 3 gizlilik filtreli kaynak ve 2 istem sunar. Kurulum ayrıntıları için [MCP_KURULUM.md](MCP_KURULUM.md) dosyasına bakın.

## Ekran görüntüleri (`v2.3.0` Modern Arayüz)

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

## Tartışma nasıl ilerler?

1. **Kurulu oluşturun.** Mimar, Eleştirmen veya Ürün Tasarımcısı gibi roller seçin. Her role bir model ve görev verin.
2. **İlk turu başlatın.** Katılımcılar sırayla konuşur. İlk başarılı yanıtı veren model ilgili role sabitlenir.
3. **Turlar arasında yön verin.** Program sonraki tur için bekler. Bir not ekleyebilir, **Soru Sor** ile tüm kurulun yanıtlayabildiği takip edilen bir soru yöneltebilir, **İtiraz Gönder** ile itiraz bırakabilir veya `GÜNCELLE: D1 | yeni öneri | gerekçe` biçimiyle mevcut bir öneriyi güncelleyebilirsiniz. Kullanıcı soruları açıkken plan isterseniz program uyarır.
4. **Görüşleri karşılaştırın.** Her katılımcı bir önceki turun aynı konuşma kaydını alır. Bu turda gelen yeni yanıtlar ayrıca eklenir. Açık sorular, itirazlar, öneri güncellemeleri ve görüş değişiklikleri **Müzakere Takibi** bölümünde görülebilir.
5. **Planı isteyin veya ek tur açın.** Seçilen turlar tamamlanınca uygulama bekler. **Planı Hazırla**, kullanılacak araçları, uygulama adımlarını, kapsam dışı işleri ve kabul kontrollerini içeren bir görev metni çıkarır. Varsayılan düzen **Kullan**, **Yap**, **Yapma** ve **Doğrula**. İsterseniz “tek paragraf” gibi bir biçim notu yazabilirsiniz. Uygulama planı teslim etmeden önce başlangıç şartlarının ve kullanıcı müdahalelerinin plandaki karşılıklarını otomatik denetler; eksik veya kullanıcı kararı bekleyen noktalar varsa inceleme notu gösterir.
6. **Ek turu yönlendirin.** **Ek Tur Aç** ile kısa bir soru yazabilir ve yanıt verecek rolleri seçebilirsiniz. Tüm roller katılırsa tam kurul turu, bir kısmı katılırsa odaklı ek değerlendirme kaydedilir. Uzlaşı son tam kurul turundaki desteğe göre hesaplanır. Sonradan gelen karşı görüşler ve açık itirazlar da hesaba katılır.

Sabit model sonraki bir turda yanıt veremezse diğer katılımcılar sırayla denenir. Eksik turda **Eksik Yanıtları Dene** ile aynı modeli yeniden çağırabilir veya **Modeli Devret** ile uygun bir aday seçebilirsiniz. Başarılı devir, eski ve yeni model kimlikleriyle kayda girer. Her modelin görüşü kendi adına izlenir.

## Kurulum

Windows ve Python 3.12 ile doğrulandı. PowerShell’de:

```powershell
git clone https://github.com/fikrimvar/AI-Boardroom.git
cd AI-Boardroom
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
```

| Başlatıcı | Kullanım |
| --- | --- |
| `Baslat.bat` | Modern Web/pywebview masaüstü arayüzünü sessiz başlatır (siyah konsol açılmaz). |
| `.\Baslat.bat --browser` | Modern arayüzü varsayılan tarayıcınızda (`127.0.0.1`) açar. |
| `.\Baslat.bat --qt` | Eski PyQt6 masaüstü arayüzünü yedek olarak açar. |
| `.\Baslat.bat --kisayol` | PowerShell’den simgeli **AI-Boardroom** masaüstü kısayolunu oluşturur veya günceller. |
| `Test.bat` | Çevrimdışı otomatik testleri çalıştırır. |
| `python -m ai_boardroom.mcp_server` | Codex ve Antigravity için resmî MCP `stdio` sunucusunu başlatır ([MCP_KURULUM.md](MCP_KURULUM.md)). |

Komut satırından çalıştırmak için `.\.venv\Scripts\python.exe -m ai_boardroom` kullanabilirsiniz.

### macOS ve Linux

`Baslat.bat` ve `Test.bat` yalnızca Windows içindir. macOS (Apple Silicon / Intel) veya Linux’ta Python 3.12+ ile:

```bash
git clone https://github.com/fikrimvar/AI-Boardroom.git
cd AI-Boardroom
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m ai_boardroom
```

> **Not:** Dosya yolları (`~/.yz_panel`) ve alt süreç yapısı (`spawn`) macOS ve Linux ile uyumludur; ancak canlı arayüz ve yazdırma testleri şu ana kadar yalnızca Windows üzerinde doğrulandı.

## İlk deneme

**Baslat.bat** ile açın. Yeni kurulumda ücretli plan kadrosu hazır gelir ve çağrı izni kapalıdır. Eski bir profil için **API Ayarları → Ücretli Plan Kadrosunu Kur** düğmesini kullanın. Gerçek kullanım için **Ücretli API Anahtarları** bölümünde OpenRouter anahtarını girin, **Ücretli API çağrılarına izin ver** seçeneğini açın ve ayarları kaydedin.

**Ayarlar** içinde başkanı **Başkan Modelini Seç**, her katılımcıyı ise kendi **Model Seç** düğmesiyle belirleyin. Model Kütüphanesi'ndeki plan modelleri her iki görev için de seçilebilir. Aynı modele farklı roller verebilirsiniz. Yeni kurulumda Gemini Flash Lite ve Claude Haiku 4.5 tartışır, GPT‑5.4 mini planı hazırlar.

**Tartışma** ekranında konuyu, **Proje ölçeği**, **Kod örneği** ve **Plan ayrıntısı** seçeneklerini belirleyin. Varsayılanlar **Bireysel**, **Yalnızca plan** ve **Otomatik**. Otomatik ayrıntı, bireysel projede kısa, küçük ekipte dengeli, kurumsal projede ayrıntılı yanıt ister. Seçimler oturum kaydına eklenir.

Plan ayrıntısı anlatımın derinliğini belirler. Varsayılan madde veya kelime sayısı yoktur. Konuda belirttiğiniz adım ve risk sınırları önceliklidir.

Ücretli plan kadrosunda **Yanıt tavanı** seçeneğiyle başlangıç tavanını **8.000**, **16.000**, **32.000** veya **64.000** token olarak belirleyebilirsiniz. **Otomatik**, modeli, ayrıntı düzeyini ve görevi kullanır. Yanıt kesilirse **Tavanı Artır ve Dene** yalnızca eksik rolleri yeniden çağırır. Plan kesilirse **Tavanı Artır ve Planı Dene** kayıtlı tartışmadan yeni plan ister. Tekrarlanan kesilmelerde tavan 64.000 tokene kadar yükselir. Geniş tavanlarda modelin yanıt süresi de artırılır. Gerçekleşen kullanım ve her isteğin tavanı **API Kullanımı / Bakiye** bölümünde görünür.

> **Örnek konu:** İlk sürümde küçük bir yapılacaklar listesi uygulaması için kullanıcı hesabı zorunlu olmalı mı? Kullanım kolaylığı, veri güvenliği ve geliştirme maliyeti açısından değerlendirin.

### Gerçek hayat örnek çıktıları (Model kadrosu karşılaştırması)

Aynı konu, aynı 5 tur ve aynı 4 insan müdahalesiyle çalıştırılmış iki gerçek oturum raporunu — nihai **Kullan / Yap / Yapma / Doğrula** planı, plan kontrolü, API/maliyet dökümü ve tur tur tüm konuşmalarla birlikte — yan yana karşılaştırabilirsiniz:

| Rapor | Kadro (Tartışma → Başkan) | Öne çıkan fark |
| --- | --- | --- |
| [ORNEK_RAPOR_GIRIS.md](ORNEK_RAPOR_GIRIS.md) | Giriş/standart kadro (`Flash Lite` · `Haiku 4.5` · `GPT‑5.4 mini` → **`GPT‑5.4 mini`**) | Sade MVP planı; 40 takip uyarısı, 9/14 plan kontrol eşleşmesi |
| [ORNEK_RAPOR_UZMAN_BASKAN.md](ORNEK_RAPOR_UZMAN_BASKAN.md) | **Ekonomik · Uzman Başkan** (`Flash Lite` · `Haiku 5.5` · `GPT‑5.4 mini` → **`GPT‑6.2 Sol`**) | Üretim düzeyinde ayrıntılı plan; 28 takip uyarısı, 2 karar güncellemesi, 5 görüş değişikliği ve **15/15 sıfır uyarılı plan kontrolü** *(tekrarsız normal 5 tur maliyeti ~`$0,15`)* |
| [ORNEK_PLAN_ANLAMA_TESTI.md](ORNEK_PLAN_ANLAMA_TESTI.md) | Üretim öncesi devir testi (`meta/muse-ember-1.1:free` — `$0`) | Uzman Başkan planının yalnızca **Uygulama Görevi** bölümüyle harici bir ücretsiz modele devredildiğinde kapsam dışı ihlali olmadan birebir dizin ağacı ve onay listesi çıkardığını doğrular |
| [KARSILASTIRMALI_TEST_RAPORU.md](KARSILASTIRMALI_TEST_RAPORU.md) | İki senaryolu karşılaştırmalı testler (`Apartman` + `Ekipman Rezervasyonu` · `Giriş` & `Tam Uzman + GPT‑6.2 Astra`) | Basit problemdeki kör değerlendirme yanılgısı ve aşırı mühendislik ödünleşimini; çelişkili kısıtlı zor problemde ise tek modelin doğrulanabilir mimari hatasına karşılık AI-Boardroom farkını (`23/24` vs. `7/24`) belgeler |

## Modeller ve kullanım

**Ayarlar → Hazır Ekip Önayarı → Ekibi Yükle** yoluyla üç kadrodan birini seçin.

| Önayar | Planlayıcı | Mimar | Ürün-UX | Başkan |
| --- | --- | --- | --- | --- |
| Ekonomik · Uzman Başkan | `google/gemini-3.1-flash-lite` | `anthropic/claude-haiku-5.5` | `openai/gpt-5.4-mini` | `openai/gpt-6.2-sol` |
| Dengeli · Teknik Proje | `openai/gpt-6.1-terra` | `anthropic/claude-sonnet-5.5` | `openai/gpt-6.2-sol` | `google/gemini-4-neon` |
| Tam Uzman | `google/gemini-4-neon` | `anthropic/claude-opus-5.5` | `openai/gpt-6.2-sol` | `anthropic/claude-opus-5.5` |

Önayarlar iki tur ve dengeli plan ayrıntısıyla açılır. Ekonomik önayar bireysel, Dengeli önayar küçük ekip ölçeğini seçer. Tam Uzman seçili proje ölçeğini korur. **Ayarlar** içindeki kısayollardan Başkan modelini **`openai/gpt-6.2-astra`** veya **`anthropic/claude-fable-5.2`** olarak seçebilirsiniz. Kadroyu sonraki açılışlar için saklamak üzere **Ayarları Kaydet**’e basın. Model Kütüphanesi Google, Anthropic, OpenAI ve Meta’dan 13 plan modelini ve kayıtlı katalog fiyatlarını gösterir.

- **Ekonomik Planlayıcı alternatifi.** Ekonomik · Uzman Başkan önayarını yükleyin. Planlayıcının **Model Seç** düğmesinden ücretli `meta/muse-ember` modelini seçin. Bu sürümün OpenRouter liste fiyatı 1 milyon token başına $0,10 giriş ve $0,50 çıkıştır. [OpenRouter · Muse Ember](https://openrouter.ai/meta/muse-ember)
- **Ücretsiz 1.1 denemesi.** Ücretsiz katmanda **Model Kütüphanesi → Kataloğu Yenile** ile `meta/muse-ember-1.1:free` kaydını yerel kataloğa alın. Model, OpenRouter kataloğunda sıfır fiyatla doğrulandığı sürece kullanılabilir. Meta bu kampanyanın bitişini Türkiye saatiyle **16 Aralık 2026, 10.59** olarak duyurdu. Kampanya sonrası OpenRouter kimliğini ve fiyatını kendi kataloğundan kontrol edin. [OpenRouter · Ücretsiz 1.1](https://openrouter.ai/meta/muse-ember-1.1:free) · [Meta duyurusu](https://dev.meta.ai/resources/blog/build-with-muse-ember-1-1)

İki tur ve üç katılımcıyla plan dahil normal akış yedi model çağrısı yapar. Başkan, **Planı Hazırla** seçildiğinde bir kez çağrılır. Ücretli plan kadrosunda otomatik tekrar ve otomatik yedek model çağrısı kapalıdır.

Otomatik tavanda Haiku 5.5 ve Muse Ember (`meta/muse-ember`) dengeli profilde 8.000, ayrıntılı profilde 12.000 tokenla ve düşük düşünme düzeyiyle başlar. Gemini 4 Neon, Opus 5.5, GPT‑6.2 Sol, GPT‑6.2 Astra ve Fable 5.2 dengeli tartışmada 8.000, ayrıntılı tartışmada ve Başkan çağrısında 16.000 tokenla başlar. Bu modeller Başkan olarak orta düşünme düzeyini kullanır. Tavan, düşünme ve görünür çıktı tokenlarını birlikte kapsar.

**API Kullanımı / Bakiye** sekmesinde erişilebilen kredi bakiyesi ve oturum çağrıları görünür. Hesap sorgusu ile model kataloğu yenileme, model yanıtı üretmez.

## Oturum kayıtları

Her oturum bir yerel klasöre kaydedilir. **Geçmiş Kayıtlar** sekmesinde seçili oturumu **Özet ve Plan**, **Tartışma** ve **Teknik Kayıtlar** görünümleri arasında geçiş yaparak inceleyebilir; **?** ile rapor terimlerini görebilir, **Yazdır / PDF** ile aktif görünümü yazdırıp PDF olarak kaydedebilir, **Uygulama Görevini Kopyala** ile yalnızca görev metnini alabilir, **Okunabilir Rapor** menüsünden insan okumasına uygun HTML/Markdown çıktısını tarayıcıda açıp kaydedebilir veya **Tam Kaydı Dışa Aktar (.md)** ile yapay zekâ ajanlarına ve teknik denetime uygun tam Markdown kaydını oluşturabilirsiniz.

Uygulama açılırken yarım kalmış bir oturum bulunursa **Kaldığı Yerden Devam Et** ve **Yeni Oturum** seçenekleri görünür. Devam seçeneği son kaydı açar ve model çağrısı için seçiminizi bekler. Kaydedilmiş yanıtlar yeniden istenmez. Turlar tamamlanmışsa **Planı Hazırla** adımına dönülür. **Yeni Oturum** seçildiğinde önceki kayıt Geçmiş Kayıtlar'da kalır.

| Dosya | İçerik |
| --- | --- |
| `transcript.json` | Konuşmalar, tur durumu, görüşler, karar güncellemeleri, sorular, itirazlar, plan kontrol teşhisi, model devirleri ve API günlüğü |
| `ozet.md` | Tamamlanan oturumun kanıtları, nihai önerisi ve tam konuşma dökümü |
| `oturum_raporu.md` | Durdurulan veya eksik kalan oturumun mevcut kayıtları |
| `okunabilir_rapor.html` | **Okunabilir Rapor → Tarayıcıda Aç** seçildiğinde oluşturulan, tek dosyalık ve yazdırılabilir insan okuma görünümü |

Uygulama ayrı bir veritabanı dosyası veya kurulu ayar dosyası gerektirmez; ilk açılışta kendi profil klasörünü, varsayılan `config.json` dosyasını ve `sessions/` dizinini otomatik oluşturur. Varsayılan kayıt yolu Windows’ta `%USERPROFILE%\.yz_panel`, macOS ve Linux’ta `~/.yz_panel` klasörüdür. API anahtarları ve oturum kayıtları yalnızca yerel cihazda saklanır; gerçek API çağrısı yapıldığında ilgili konu ve tartışma bağlamı seçilen sağlayıcıya (OpenRouter vb.) gönderilir. Sonuçları uygulamadan önce rapordaki gerekçeleri ve alıntılanan görüşleri inceleyin.

## Terminal (CLI)

CLI, masaüstü uygulamasının mevcut yerel ayarlarını ve oturum kayıtlarını kullanır. Terminalde yapılan kadro seçimleri yalnız CLI sürecinde saklanır. Uygulamanın kök dizininden başlatın.

```powershell
.\.venv\Scripts\python.exe -m ai_boardroom.cli
```

Komutları aynı terminal oturumunda, tartışma sürerken verebilirsiniz.

| Komut | İşlem |
| --- | --- |
| `help` / `participants` | Komutları veya mevcut kadro seçimini gösterir. |
| `participants {"participants":[...],"chair":{...}}` | Sonraki tartışma için katılımcı ve başkan seçer. API katılımcısında `name`, `role`, `provider`, `model`; harici katılımcıda `name`, `role`, `kind: "external"`, `agent` (`"codex"` veya `"antigravity"`) ve isteğe bağlı `model`, `reasoning_effort` bulunur. Harici başkan için `{"kind":"external","agent":"codex"}` veya `antigravity` seçilebilir. |
| `start Proje açıklaması` | Yerel ayarlardaki kadro ve tur sayısıyla başlar. JSON parametreleriyle `project`, `participants`, `chair`, `rounds`, `mode` ve `allow_paid` de verilebilir. |
| `status` | Tur, oturum durumu, bekleyen harici istekler, soru ve kullanım kayıtlarını gösterir. |
| `message Bir not` / `question Bir soru?` / `objection Bir itiraz` | Kullanıcı müdahalesi ekler. |
| `continue` | Duraklatılmış tartışmada sonraki tura geçer veya eksik turu sürdürür. |
| `extra_round {"participants":["Mimar"],"instruction":"Soruyu yanıtla"}` | Plan bekleme aşamasında ek tur açar. |
| `approve Kısa tut` | Planın hazırlanmasına açıkça izin verir. Yanıtsız sorulara ayrıca izin vermek için `approve {"allow_unanswered_questions":true}` kullanılabilir. |
| `submit_participant_response {"session_id":"...","participant_request_id":"...","text":"..."}` | Bekleyen harici katılımcı isteğine görüş teslim eder (`prompt_digest`, `model`, `reasoning_effort` isteğe bağlıdır). |
| `submit_chair_plan {"session_id":"...","chair_request_id":"...","text":"..."}` | Bekleyen harici başkan isteğine uygulama planını teslim eder. |
| `stop` | Aktif tartışmayı durdurur. |
| `export json` / `export md` | Oturum sonucunu JSON veya Markdown verir. JSON parametrelerinde `session_id` ile eski kayıt seçilebilir. |
| `history` | Kayıtlı oturumları listeler. |
| `shutdown` | Aktif motoru güvenli biçimde durdurup CLI'ı kapatır. |

Ücretli bir oturumda `start` komutuna açıkça `"mode":"paid","allow_paid":true` verilmesi gerekir. Model, katalog ve anahtar doğrulamaları mevcut motor kurallarıyla yapılır. Nihai plan kendiliğinden onaylanmaz. Terminal kapanışında (girişin sona ermesi veya Ctrl+C) aktif oturum durdurulur ve motorun çıkışı beklenir.

### JSON Lines (otomatik kullanım)

```powershell
.\.venv\Scripts\python.exe -m ai_boardroom.cli --jsonl
```

Her UTF-8 giriş satırı, benzersiz bir metin `id` değeri, `command` adı ve isteğe bağlı `params` nesnesi içermelidir. Örnek istekler:

```jsonl
{"id":"1","command":"status"}
{"id":"2","command":"start","params":{"project":"Proje açıklaması","rounds":2}}
{"id":"3","command":"message","params":{"text":"Veri nerede saklanacak?","kind":"question"}}
{"id":"4","command":"continue"}
{"id":"5","command":"approve","params":{"format_note":"Kısa ve uygulanabilir"}}
{"id":"6","command":"export","params":{"format":"json"}}
{"id":"7","command":"shutdown"}
```

İstekleri süreç açıkken, alınan durum ve olaylara göre gönderin. Komut yanıtı `type: "response"`, aynı `id` ve `ok` alanını taşır. Başarılı yanıt `result`, başarısız yanıt `error` (`code`, `message`) içerir. Asenkron olaylar ise `type: "event"`, `session_id`, artan `sequence`, `event` ve `data` alanlarıyla iletilir. Olaylar komut yanıtlarından önce veya sonra gelebilir. `status` sonucundaki `active=false` yeni oturumun açılabileceğini gösterir. JSON Lines modunda stdout protokol mesajlarına ayrılmıştır, tanı çıktıları stderr'e gönderilir.

### Harici katılımcı ve harici başkan (aktif ajanlar)

Mevcut CLI sürecinde `start` veya `participants` komutunda:
- **Harici katılımcı** için katılımcı nesnesine `{"name":"Eleştirmen","role":"...","kind":"external","agent":"codex","model":"...","reasoning_effort":"..."}` (`agent`: `"codex"` veya `"antigravity"`; `model` ve `reasoning_effort` isteğe bağlı) verebilirsiniz. Sırası geldiğinde motor `awaiting_external_participant` durumunda `participant_requested` olayı üretir (`participant_request_id`, `round`, `speaker`, `role`, `agent`, `system_prompt`, `prompt`, `prompt_digest`). Bekleyen istek `status` yanıtındaki `pending_participant_request` alanından da alınır. Görüş aynı bağlantıdan `submit_participant_response` ile teslim edilir:

```jsonl
{"id":"part-answer-1","command":"submit_participant_response","params":{"session_id":"olaydan-alinan-oturum","participant_request_id":"olaydan-alinan-istek","text":"Görüş metni ve ---META--- bloğu","model":"gpt-6.2-astra","reasoning_effort":"high"}}
```

- **Harici başkan** için `chair` alanına `{"kind":"external","agent":"codex"}` (veya `"antigravity"`) verin. Son tur ve kullanıcının `approve` komutundan sonra motor `awaiting_external_chair` durumunda `chair_requested` olayı gönderir. Olayın `data` alanı `chair_request_id`, `agent`, `prompt` ve `prompt_digest` içerir. Bekleyen istek `status` yanıtındaki `pending_chair_request` alanından da alınabilir.

Aktif ajan kendi oturum bağlamında planı hazırlayıp aynı bağlantıdan `submit_chair_plan` ile gönderir. Örnek:

```jsonl
{"id":"chair-answer-1","command":"submit_chair_plan","params":{"session_id":"olaydan-alinan-oturum","chair_request_id":"olaydan-alinan-baskan-istegi","text":"Hazırlanan uygulama planı"}}
```

`prompt_digest` isteğe bağlı doğrulama alanıdır. Harici katılımcı ve harici başkan için AI-Boardroom yeni ajan süreci veya harici API çağrısı başlatmaz; tüm katılımcılar ve başkan hariciyse API anahtarı gerekmez. Karma oturumlarda API katılımcılarının ve API başkanının rota/ücret izinleri geçerlidir. Harici abonelik tüketimi API maliyet sayacına dahil değildir. `stop` ile bekleyen istek iptal edilebilir. Bu oturumlar masaüstü geçmişinde okunabilir.

## Proje yapısı

Bir oturumun arayüzden model çağrısına ve yerel rapora nasıl ulaştığını [Mimari ve Kod Bağlam Haritası](MIMARI.md), bilinen teknik borçları ve sonraki adımları [Yol Haritası](YOL_HARITASI.md), uygulamanın aynı senaryoda farklı model kadrolarıyla ürettiği gerçek çıktıları [Giriş Kadrosu Raporu](ORNEK_RAPOR_GIRIS.md) ile [Ekonomik · Uzman Başkan Raporu](ORNEK_RAPOR_UZMAN_BASKAN.md), çıkan planın harici bir ücretsiz modele devredilerek doğrulandığı testi ise [Örnek Plan Anlama Testi](ORNEK_PLAN_ANLAMA_TESTI.md) gösterir.

```text
ai_boardroom/      PyQt6 bağımsız 13 çekirdek modül (motor, servis, yönlendirme, katalog, kayıt) ve GUI başlatıcıları (main.py, __main__.py)
ai_boardroom/ui/   PyQt6 masaüstü arayüz panelleri, ana pencere ve QThread işçi adaptörleri
ai_boardroom/cli.py ve cli_session.py  Terminal, JSON Lines ve ortak CLI oturum komutları
tests/             Otomatik birim/mimari testleri ve çevrimdışı Qt arayüz testi
tools/             Windows kısayolu ve gerçek API kontrol araçları
```

Geliştirme sırasında Qt arayüz testi için:

```powershell
.\.venv\Scripts\python.exe tests\gui_smoke.py
```

Bu çevrimdışı test geçici kayıtlarla tur beklemeyi, kota sonrası yedek modeli ve kullanıcı onaylı model devrini sınar. `tools/` içindeki canlı kontroller API’ye erişir ve açıkça `--run` verilmesini gerektirir.
