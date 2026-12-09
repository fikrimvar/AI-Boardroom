# AI-Boardroom

**İnsan denetimli çoklu model müzakeresi ve karar desteği**

AI-Boardroom, farklı yapay zekâ modellerini aynı tartışma panelinde bir araya getiren Python ve PyQt6 masaüstü uygulamasıdır. Konuyu, uzmanlık rollerini ve tur sayısını siz belirlersiniz. Katılımcılar gerekçeli görüşler sunar, birbirinin sorularını ele alır ve önerilere destek veya itiraz bildirir. Sonuçta konuşmaları ve dayanaklarını inceleyebileceğiniz bir rapor oluşur.

İlk açılışta **Tartışma**, **Uygulama Planı** ve **Geçmiş Kayıtlar** görünür. Model, kota ve API ayarları **Ayrıntıları Aç** düğmesinin altında bulunur. **Uygulama Görevini Kopyala** ile işi üstlenecek kişiye veya yapay zekâya verilecek görev metnini alın. **Tam Raporu Göster** ile konuşma dökümünü, uzlaşı durumunu ve API günlüğünü inceleyebilirsiniz.

**API Ayarları** bölümünden kullanım katmanını ve anahtarları düzenleyebilirsiniz. Bekleme ve yedek model seçenekleri **Gelişmiş Yönlendirme Ayarları** altında bulunur. Bir oturum yarıda kalırsa **Uygulama Planı** sekmesinde mevcut kayıt, **Geçmiş Kayıtlar** bölümünde de oturumun durumu ve varsa son hata görünür.

## Ekran görüntüleri

### Tartışma ekranı
![Tartışma başlangıç ekranı](tools/docs/giris.png)

### Geçmiş kayıtlar · Özet ve uygulama planı
![Geçmiş kayıtlar, özet ve uygulama planı görünümü](tools/docs/gecmis.png)

### Kurul ve rol ayarları
![Başkan ve katılımcı rol ayarları](tools/docs/ayarlar_2.png)

### Model kütüphanesi
![Model kütüphanesi ve fiyat tablosu](tools/docs/ayarlar_1.png)

## Tartışma nasıl ilerler?

1. **Kurulu oluşturun.** Mimar, Eleştirmen veya Ürün Tasarımcısı gibi roller seçin. Her role bir model ve görev verin.
2. **İlk turu başlatın.** Katılımcılar sırayla konuşur. İlk başarılı yanıtı veren model ilgili role sabitlenir.
3. **Turlar arasında yön verin.** Program sonraki tur için bekler. Bir not ekleyebilir, **Soru Sor** ile yanıtı takip edilen bir soru yöneltebilir veya **İtiraz Gönder** ile bir itiraz bırakabilirsiniz. Kullanıcı soruları açıkken plan isterseniz program uyarır.
4. **Görüşleri karşılaştırın.** Her katılımcı bir önceki turun aynı konuşma kaydını alır. Bu turda gelen yeni yanıtlar ayrıca eklenir. Açık sorular, itirazlar ve görüş değişiklikleri **Müzakere Takibi** bölümünde görülebilir.
5. **Planı isteyin veya ek tur açın.** Seçilen turlar tamamlanınca uygulama bekler. **Planı Hazırla**, kullanılacak araçları, uygulama adımlarını, kapsam dışı işleri ve kabul kontrollerini içeren bir görev metni çıkarır. Varsayılan düzen **Kullan**, **Yap**, **Yapma** ve **Doğrula**. İsterseniz “tek paragraf” gibi bir biçim notu yazabilirsiniz.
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
| `Baslat.bat` | Uygulamayı açar. Gerçek kullanımda sağlayıcı anahtarınızı **Ayarlar** bölümüne girin. |
| `.\Baslat.bat --kisayol` | PowerShell’den simgeli **AI-Boardroom** masaüstü kısayolunu oluşturur veya günceller. Kısayol uygulamayı konsol penceresi açmadan başlatır. |
| `Test.bat` | Çevrimdışı otomatik testleri çalıştırır. |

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

**Ayarlar** içinde başkanı **Başkan Modelini Seç**, her katılımcıyı ise kendi **Model Seç** düğmesiyle belirleyin. Model Kütüphanesi'ndeki beş plan modeli her iki görev için de seçilebilir. Aynı modele farklı roller verebilirsiniz. Başlangıçta Gemini Flash Lite ve Claude Haiku tartışır, GPT‑5.4 mini planı hazırlar.

**Tartışma** ekranında konuyu, **Proje ölçeği**, **Kod örneği** ve **Plan ayrıntısı** seçeneklerini belirleyin. Varsayılanlar **Bireysel**, **Yalnızca plan** ve **Otomatik**. Otomatik ayrıntı, bireysel projede kısa, küçük ekipte dengeli, kurumsal projede ayrıntılı yanıt ister. Seçimler oturum kaydına eklenir.

Plan ayrıntısı anlatımın derinliğini belirler. Varsayılan madde veya kelime sayısı yoktur. Konuda belirttiğiniz adım ve risk sınırları önceliklidir.

Ücretli plan kadrosunda **Yanıt tavanı** seçeneğiyle başlangıç tavanını **8.000**, **16.000**, **32.000** veya **64.000** token olarak belirleyebilirsiniz. **Otomatik**, ayrıntı düzeyini ve görevi kullanır. Yanıt kesilirse **Tavanı Artır ve Dene** yalnızca eksik rolleri yeniden çağırır. Plan kesilirse **Tavanı Artır ve Planı Dene** kayıtlı tartışmadan yeni plan ister. Tekrarlanan kesilmelerde tavan 64.000 tokene kadar yükselir. Geniş tavanlarda modelin yanıt süresi de artırılır. Gerçekleşen kullanım ve her isteğin tavanı **API Kullanımı / Bakiye** bölümünde görünür.

> **Örnek konu:** İlk sürümde küçük bir yapılacaklar listesi uygulaması için kullanıcı hesabı zorunlu olmalı mı? Kullanım kolaylığı, veri güvenliği ve geliştirme maliyeti açısından değerlendirin.

> **Gerçek hayat örnek çıktısı:** Uygulamanın 3 model ve insan müdahaleleriyle 5 turda ürettiği gerçek bir oturum raporunu — nihai **Kullan / Yap / Yapma / Doğrula** uygulama planı, plan kontrol notları, gerçekleşen API/maliyet dökümü ve tur tur tüm konuşmalarla birlikte — [ORNEK_RAPOR.md](ORNEK_RAPOR.md) dosyasında inceleyebilirsiniz.

## Modeller ve kullanım

| Önerilen görev | OpenRouter model kimliği |
| --- | --- |
| Planlayıcı | `google/gemini-3.1-flash-lite` |
| Eleştirmen | `anthropic/claude-haiku-4.5` |
| Moderatör | `openai/gpt-5.4-mini` |
| Ayrıntılı teknik değerlendirme · Mimar / Eleştirmen | `anthropic/claude-sonnet-5.5` |
| Çok bileşenli proje · Moderatör / Planlayıcı | `openai/gpt-5.6-terra` |

Model Kütüphanesi plan kadrosundaki metin modellerini ve katalog fiyatlarını gösterir. Sonnet 5.5 ve GPT‑5.6 Terra, seçtiğiniz role atadığınızda devreye girer. İki katılımcı ve iki turla normal akış beş model çağrısı yapar. Moderatör, turlar tamamlandığında bir kez çağrılır. Model hatasında otomatik tekrar ve otomatik yedek model çağrısı kapalıdır.

**Ayarlar → Teknik Proje Kadrosunu Yükle** düğmesi Gemini Flash Lite’ı Planlayıcıya, Sonnet 5.5’i Mimara, GPT‑5.4 mini’yi Ürün‑UX’e ve GPT‑5.6 Terra’yı Başkana atar. İki tur, küçük ekip, dengeli ayrıntı, otomatik yanıt tavanı ve gerekirse kısa kod örneği seçilir. Üç katılımcı ve iki turla, plan dahil normal akış yedi çağrıdır. Kadroyu sonraki açılışlar için saklamak üzere **Ayarları Kaydet**’e basın.

Dengeli ayrıntıda Sonnet 5.5’in otomatik başlangıç tavanı 8.000 tokendir. **Yanıt tavanı** seçeneğiyle başka bir değer belirleyebilirsiniz.

**API Kullanımı / Bakiye** sekmesinde erişilebilen kredi bakiyesi ve oturum çağrıları görünür. Hesap sorgusu ile model kataloğu yenileme, model yanıtı üretmez.

## Oturum kayıtları

Her oturum bir yerel klasöre kaydedilir. **Geçmiş Kayıtlar** sekmesinde seçili oturumu **Özet ve Plan**, **Tartışma** ve **Teknik Kayıtlar** görünümleri arasında geçiş yaparak inceleyebilir; **?** ile rapor terimlerini görebilir, **Yazdır / PDF** ile aktif görünümü yazdırıp PDF olarak kaydedebilir, **Uygulama Görevini Kopyala** ile yalnızca görev metnini alabilir veya **Tam Kaydı Dışa Aktar (.md)** ile Markdown dosyası oluşturabilirsiniz.

Uygulama açılırken yarım kalmış bir oturum bulunursa **Kaldığı Yerden Devam Et** ve **Yeni Oturum** seçenekleri görünür. Devam seçeneği son kaydı açar ve model çağrısı için seçiminizi bekler. Kaydedilmiş yanıtlar yeniden istenmez. Turlar tamamlanmışsa **Planı Hazırla** adımına dönülür. **Yeni Oturum** seçildiğinde önceki kayıt Geçmiş Kayıtlar'da kalır.

| Dosya | İçerik |
| --- | --- |
| `transcript.json` | Konuşmalar, tur durumu, görüşler, sorular, itirazlar, model devirleri ve API günlüğü |
| `ozet.md` | Tamamlanan oturumun kanıtları, nihai önerisi ve tam konuşma dökümü |
| `oturum_raporu.md` | Durdurulan veya eksik kalan oturumun mevcut kayıtları |

Uygulama ayrı bir veritabanı dosyası veya kurulu ayar dosyası gerektirmez; ilk açılışta kendi profil klasörünü, varsayılan `config.json` dosyasını ve `sessions/` dizinini otomatik oluşturur. Varsayılan kayıt yolu Windows’ta `%USERPROFILE%\.yz_panel`, macOS ve Linux’ta `~/.yz_panel` klasörüdür. API anahtarları ve oturum kayıtları yalnızca yerel cihazda saklanır; gerçek API çağrısı yapıldığında ilgili konu ve tartışma bağlamı seçilen sağlayıcıya (OpenRouter vb.) gönderilir. Sonuçları uygulamadan önce rapordaki gerekçeleri ve alıntılanan görüşleri inceleyin.

## Proje yapısı

Bir oturumun arayüzden model çağrısına ve yerel rapora nasıl ulaştığını [Mimari ve Kod Bağlam Haritası](MIMARI.md), bilinen teknik borçları ve sonraki adımları [Yol Haritası](YOL_HARITASI.md), uygulamanın gerçek bir senaryoda ürettiği uçtan uca çıktıyı ise [Örnek Oturum Raporu](ORNEK_RAPOR.md) gösterir.

```text
ai_boardroom/  Masaüstü arayüzü, müzakere motoru, model yönlendirme ve kayıt
tests/         Otomatik testler ve çevrimdışı Qt denemesi
tools/         Windows kısayolu ve gerçek API kontrol araçları
```

Geliştirme sırasında Qt arayüz testi için:

```powershell
.\.venv\Scripts\python.exe tests\gui_smoke.py
```

Bu çevrimdışı test geçici kayıtlarla tur beklemeyi, kota sonrası yedek modeli ve kullanıcı onaylı model devrini sınar. `tools/` içindeki canlı kontroller API’ye erişir ve açıkça `--run` verilmesini gerektirir.
