# AI-Boardroom — Karşılaştırmalı Gerçek Oturum Testi Raporu

Bu belge, AI-Boardroom’un özellikle başlangıç ve orta seviyedeki kullanıcıların bir fikri geliştirirken düşünemedikleri riskleri keşfetmelerine ve daha kapsamlı bir uygulama planı oluşturmalarına sağladığı katkıyı incelemek üzere **2026-12-17** tarihinde gerçekleştirilmiş gerçek API oturumlarının kayıtlarını, değerlendirme metodolojisinde tespit edilen yanılgıyı ve atölye sonrası planlanan kontrollü deney serisini içerir.

- **Kod durumu:** Tüm deneyler mevcut `ai_boardroom/` kaynak kodunda hiçbir değişiklik yapılmadan yürütülmüştür.
- **Müdahale politikası:** Kurul oturumlarında kullanıcı adına ek gereksinim, soru veya ipucu verilmemiştir.
- **Çıktı biçimi:** Tüm deneylerde aynı dört bölüm başlığı (`Kullan / Yap / Yapma / Doğrula`) kullanılmıştır.
- **Fiyat ve model doğrulama notu:** OpenRouter maliyetleri ve model kimlikleri, test tarihindeki (`2026-12-17`) canlı API yanıtlarından doğrudan kaydedilmiştir; sonraki tarihlerdeki fiyat ve erişim durumu her zaman canlı katalogdan doğrulanmalıdır.

---

## 1. Test Problemi

> Apartmanımızdaki ortak alan sorunlarını WhatsApp grubunda paylaşıyoruz. Ancak mesajlar zamanla kayboluyor ve hangi sorunun çözüldüğünü, hangisinin beklediğini takip etmek zorlaşıyor. Apartman sakinlerinin sorunları bildirebildiği, yöneticinin bunları takip edebildiği, teknik bilgisi olmayan kişilerin de rahatlıkla kullanabileceği düşük maliyetli bir uygulama geliştirmek istiyorum.

---

## 2. Yürütülen Deneyler ve Nicel Ölçümler

Aynı problem üzerinde **iki ayrı model katmanında** karşılaştırmalı canlı test yürütüldü ve harici bir tek-model çıktısı (`Plan C`) üçüncü referans olarak analize eklendi:

- **Deney 1 (`1A` vs. `1B`) — Giriş / Standart Kadro:** Mevcut kayıtlı giriş kadrosu (4 tur) ile aynı Başkan modelinin (`openai/gpt-5.4-mini`) tek isteği.
- **Deney 2 (`2A` vs. `2B`) — Tam Uzman + GPT‑6.2 Astra Başkan:** `Tam Uzman` ekip önayarı + `openai/gpt-6.2-astra` Başkan (4 tur) ile aynı Başkan modelinin (`openai/gpt-6.2-astra`, aynı `reasoning_effort="medium"` ve `16.000` çıkış tavanı) tek isteği.
- **Harici Referans (`Plan C`):** Aynı problem metni ve aynı dört başlık isteğiyle harici Gemini sohbetinden alınan tek-model planı.

### 2.1 Süre, Token ve Maliyet Karşılaştırması

| Kod | Yöntem | Kullanılan Modeller | Süre | Çağrı | Giriş / Çıkış / Toplam Token | Düşünme Tokenı | Ölçülen Maliyet | Plan Uzunluğu |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **1A** | **AI-Boardroom** *(Giriş Kadrosu, 4 tur)* | Planlayıcı: `google/gemini-3.1-flash-lite`<br>Mimar: `anthropic/claude-haiku-4.5`<br>Ürün-UX: `openai/gpt-5.4-mini`<br>Başkan: `openai/gpt-5.4-mini` | 182,24 sn *(Başkan: 11,92 sn)* | 13 | 86.187 / 20.950 / **107.137** | 0 | **`$0,156360`** | 622 kelime |
| **1B** | **Tek Model** *(Deney 1 kontrol)* | `openai/gpt-5.4-mini` | 11,20 sn | 1 | 141 / 1.750 / **1.891** | 0 | **`$0,007981`** | 845 kelime |
| **2A** | **AI-Boardroom** *(Tam Uzman + Astra, 4 tur)* | Planlayıcı: `google/gemini-4-neon`<br>Mimar: `anthropic/claude-opus-5.5`<br>Ürün-UX: `openai/gpt-6.2-sol`<br>Başkan: `openai/gpt-6.2-astra` | 881,92 sn *(Başkan: 53,24 sn)* | 14\* | 142.843 / 70.168 / **213.011** | **34.200** | **`$1,788513`** | 1.473 kelime |
| **2B** | **Tek Model** *(Deney 2 kontrol)* | `openai/gpt-6.2-astra` | 18,06 sn | 1 | 141 / 875 / **1.016** | 0 | **`$0,036128`** | 395 kelime |
| **C** | **Tek Model** *(Harici referans)* | Gemini *(harici sohbet arayüzü)* | Ölçülmedi | 1 | Ölçülmedi | Ölçülmedi | Ölçülmedi | 462 kelime |

*\*Not (`2A` çağrı sayısı): 12 planlı tur çağrısı + Tur 3’te `google/gemini-4-neon` yanıtının `8.000` token tavanında kesilmesi üzerine otomatik `16.000` tavanla yapılan 1 kurtarma çağrısı + 1 Başkan çağrısı = 14 çağrı. Tüm çağrılarda maliyet OpenRouter tarafından bildirilmiştir (`0` bilinmeyen çağrı).*

#### `2A` (Tam Uzman + Astra) Rol Bazında Maliyet Dökümü

| Rol | Model | Çağrı | Toplam Maliyet |
| :--- | :--- | :---: | :---: |
| **Mimar** | `anthropic/claude-opus-5.5` | 4 | `$0,693528` |
| **Planlayıcı** | `google/gemini-4-neon` | 5 *(1 tavan kurtarma dahil)* | `$0,668751` |
| **Başkan** | `openai/gpt-6.2-astra` | 1 | `$0,284454` |
| **Ürün-UX** | `openai/gpt-6.2-sol` | 4 | `$0,141780` |
| **Toplam** | | **14** | **`$1,788513`** |

- **Kaynak oranı (`2A` / `2B`):** Maliyet **~49,5×** (`$1,7885` / `$0,0361`), süre **~48,8×** (881,92 sn / 18,06 sn), toplam token **~209,7×** (213.011 / 1.016).

---

### 2.2 Müzakere Mekanizması Göstergeleri (`1A` vs. `2A`)

| Gösterge | Deney 1 (`1A` — Giriş Kadrosu) | Deney 2 (`2A` — Tam Uzman + Astra) |
| :--- | :---: | :---: |
| **Doğrulanmış ortak uzlaşı** | 0 karar | **14 karar** (`D1, D7–D10, D14–D17, D19–D23`) |
| **Kayıtlı öneri güncellemesi (`GÜNCELLE`)** | 1 | **9 somut mimari/UX düzeltmesi** |
| **Cevaplanmamış kurul sorusu** | 2 | **0** *(13/13 yanıtlandı)* |
| **Kayıtlı itiraz / görüş değişikliği** | 1 itiraz / 0 değişiklik | **2 kritik itiraz / 1 görüş değişikliği** |
| **META takip uyarısı** | 23 | **2** |
| **Plan kapsam kontrolü (`K0`)** | Hatalı / yinelenmiş | **Doğrudan eşleşti (`matched`)** |

**`2A` tartışmasında tek modellerde çıkmayan somut düzeltme örnekleri:**
- **Mimar itirazı (`O1`):** Planlayıcı’nın başlangıçtaki ücretsiz `Firebase Spark + Cloud Storage` varsayımının yeni projelerde kart (Blaze) gerektirdiğini yakaladı; fotoğraf katmanı `fotoDeposu` adaptörüyle ayrıldı (`D2 → D11 → D20`).
- **Mimar itirazı (`O2`):** Yönetici kod yenilemede `runTransaction` otomatik yeniden denemesinin `surum_no + 1` kuralına rağmen iki sekmede `N+2` yazabileceğini tespit etti; `beklenenSurum` kontrolü ve canlı öncesi teknik onay kapısı eklendi.
- **Kod sızıntısı düzeltmesi (`D18 → D25`):** `exists()` kontrolünün sürümü görmediği için eski bina kodunun geçerli kalması açığı kapatıldı (`ayar/surum` karşılaştırması).
- **Yönetici kimliği düzeltmesi (`D5 → D26`):** Anonim yönetici oturumunun tarayıcı verisi silinince yetki kaybetme riski giderilip e-posta/şifre + yerel `npm run bootstrap` akışına geçildi.

**`1A` oturumundaki temel sorun:** Tüm rollerde düşünme tokenı `0` olduğu için ilk turda Planlayıcı’nın attığı *“Google Form + Looker Studio + yalnız kendi referans numarasıyla takip”* çıpası 4 tur boyunca kırılmadı (`0` görüş değişikliği); ortak alan görünürlüğü ve fotoğraf desteği kayboldu, 1. adımda yönetici sütunları yanlışlıkla sakin formuna yazıldı.

---

## 3. Metodoloji Dersi: Öznel Puanlama Bizi Nasıl Yanılttı?

Deney 2’nin çıktıları rastgele **Plan A** (`2A`) ve **Plan B** (`2B`) olarak adlandırılıp önceki harici **Plan C** ile birlikte önce klasik **1–5 öznel rubrikle** değerlendirildi (ChatGPT değerlendirmesi; C’nin kaynağı bilindiği için yarı-kör):

| Kriter (1–5 öznel ölçek) | Plan A (`2A` — Boardroom) | Plan B (`2B` — Tek Astra) | Plan C *(Tek Gemini)* |
| :--- | :---: | :---: | :---: |
| Düşünülmeyen konuları keşfetme | 5 | 4 | 4 |
| Asıl problemi karşılama | 5 | 4 | 5 |
| Teknik uygulanabilirlik | 4 | 4 | 4 |
| Sadelik ve maliyet yaklaşımı | 2 | 5 | 4 |
| Güvenlik ve risk yönetimi | 4 | 3 | 3 |
| Test ve doğrulama | 5 | 4 | 4 |
| **Toplam (maks. 30)** | **25** | **24** | **24** |

### Bu 25 vs. 24 vs. 24 tablosu neden çelişkiliydi?

Yüzeyden bakıldığında *“yalnızca 1 puanlık fark için 49,5× maliyet ve 48,8× süre harcandı”* gibi görünüyordu. Ancak planların içine teknik gözle inildiğinde iki metodolojik sapma ortaya çıktı:

1. **Okunaklılık (halo) etkisi:** Plan C akıcı, düzenli ve sade yazıldığı için, kodlandığında doğrudan sorun çıkaracak beş açık (`localStorage` apartman kodunun sunucu/RLS tarafında doğrulanmaması, `daire_no` verisinin herkese açık tabloda tutulması, Supabase ücretsiz katmanının 7 gün hareketsizlikte duraklaması, ağ kesintisinde çift gönderim/kayıp, yedekleme olmaması) puanlamada yalnızca 1’er puan düşüşe yol açtı.
2. **Eşit ağırlık sıkıştırması:** Kritik güvenlik/veri kaybı eksikleri ile metin sadeliği aynı `1–5` aralığında tartıldı; Plan A tüm teknik riskleri çözdüğü için Sadelik kriterinde `-3` puan ceza alırken (`2/5`), tek modellerin kritik kör noktaları gizlendi.

Bu çelişki, **projenin bilimsel doğrulanması için öznel puanlama yerine kanıta dayalı, ağırlıklandırılmış senaryo matrisi ve alan uzmanı değerlendirmesine neden ihtiyaç duyulduğunu** somut biçimde gösterdi.

---

## 4. Kanıta Dayalı 0–3 Teknik ve Operasyonel Senaryo Matrisi (Tüm 5 Plan)

Öznel puanlamanın yerine her teknik/operasyonel senaryo için şu **kanıta dayalı 0–3 sınıflandırması** uygulandı:

- **`0`**: Risk fark edilmemiş.
- **`1`**: Risk fark edilmiş ancak çözüm tanımlanmamış.
- **`2`**: Uygulanabilir çözüm tanımlanmış.
- **`3`**: Çözüm ve doğrulama testi tanımlanmış.

### A. Kritik Seviye *(Güvenlik açığı, veri/hizmet kaybı veya gizli maliyet — maks. 18)*

| # | Senaryo | 1A | 1B | 2A | 2B | C | Temel Kanıt Notu |
| :-: | :--- | :-: | :-: | :-: | :-: | :-: | :--- |
| **1a** | Yönetici vs. sakin yetki ayrımı *(silme / durum değiştirme engeli)* | 3 | 1 | 3 | 3 | 3 | `1A`: ayrı Sheets/Looker + kabul; `1B`: yalnız yasak cümlesi; `2A`: `firestore.rules` + yetkisiz oturum testi; `2B`: ayrı salt-okunur dosya + sakin telefonu testi; `C`: Supabase Auth + RLS testi. |
| **1b** | Erişim/bina kodu sunucu doğrulaması & sızıntı/yenileme | 2 | 1 | 3 | 0 | 1 | `1A`: referans kodu + manuel teyit ve olumsuz kabul kuralı *(kod rotasyonu yok)*; `1B`: yalnız “basit kod” fikri; `2A`: `kodlar/{kod}` kapalı + `ayar/surum` + eski kod reddi testi; `2B`: yok; `C`: `localStorage` kodu var, sunucu/RLS doğrulaması ve yenileme yok. |
| **2** | Kişisel veri gizliliği *(ad, daire no, iletişim)* | 3 | 1 | 3 | 3 | 0 | `1A`: sakin dashboard’ında ad/detay/iç not gizli + kabul; `1B`: yalnız “açıkta gösterme” uyarısı; `2A`: onaylı `ozel/iletisim` + `daire_no` reddi testi; `2B`: ayrı kişisel bilgisiz dosya + doğrulama; `C`: `daire_no` doğrudan ortak tabloda. |
| **3** | Ücretsiz platform kısıtları ve gizli maliyet/kota/duraklama riski | 3 | 1 | 3 | 2 | 1 | `1A`: Google ücretsiz + Apps Script `<20` kota uyarısı ve log testi; `1B`: maliyet kalemi kontrol listesi, mimari sınır yok; `2A`: Spark/Blaze kart kararı + kural/test; `2B`: kartsız Google Form/Sheets; `C`: ücretsiz katman seçili, 7 günlük Supabase duraklama (pause) riski yok. |
| **4** | Gönderimde ağ kesintisi, yanıt kaybı ve çift kayıt koruması | 0 | 0 | 3 | 0 | 0 | Yalnızca `2A`’da `islemId` + `localStorage` taslak + `getDocFromServer` + ağ kesme/yenileme testi var. |
| **5** | Veri yedekleme ve geri yükleme doğrulaması | 2 | 1 | 3 | 0 | 0 | `1A`: haftalık Drive CSV yedeği ve alma kontrolü *(geri yükleme testi yok → 2)*; `1B`: yalnız “yedekleme olmadan çıkma” uyarısı; `2A`: aylık JSON arşiv + boş emülatöre Admin SDK geri yükleme karşılaştırması; `2B` & `C`: yok. |
| | **Kritik Seviye Alt Toplam (maks. 18)** | **13** | **5** | **18** | **8** | **5** | |

### B. Yüksek Önem Seviyesi *(Günlük UX, erişilebilirlik ve operasyonel akış — maks. 18)*

| # | Senaryo | 1A | 1B | 2A | 2B | C | Temel Kanıt Notu |
| :-: | :--- | :-: | :-: | :-: | :-: | :-: | :--- |
| **6a** | Teknik bilgisi düşük sakinler için mobil kullanım kolaylığı | 2\* | 3 | 3 | 3 | 3 | `1A`: 1 dk form + “Yardım Al” + test var ancak 1. adımda yönetici sütunlarının forma yazılması ve Looker sürtünmesi nedeniyle çözüm kusurlu (`2`); diğer dördünde akış ve kullanıcı testi tanımlı (`3`). |
| **6b** | Akıllı telefon kullanmayan sakinlerin dahiliyeti | 0 | 0 | 0 | 2 | 0 | Yalnızca `2B`: *"Akıllı telefon kullanmayan sakinler için yönetici sözlü bildirimi aynı forma girebilsin."* |
| **7** | Aynı sorunun tekrar bildirilmesini önleme | 0 | 2 | 3 | 2 | 3 | `1A`: yalnız kendi referansını görme nedeniyle ortak görünürlük yok; `1B`/`2B`: mevcut kayıt/birleştirme çözümü (`2`); `2A`: en yeni 3 eşleşen öneri + destekle + test (`3`); `C`: çözülmeyenler üstte + tekrar önleme testi (`3`). |
| **8** | Fotoğraf desteği, sıkıştırma ve depolama kotası | 0 | 1 | 3 | 0 | 3 | `1A`: yok; `1B`: fotoğraf var, sıkıştırma/kota çözümü yok; `2A`: onaylı ~200 KB JPEG `Bytes` + 300 KB reddi testi; `2B`: kasıtlı şart koşmamış, boyut/kota yok; `C`: `<300 KB` / 800 px sıkıştırma + mobil kamera testi. |
| **9** | Yönetici güncelleme yükü ve WhatsApp köprüsü | 3 | 2 | 3 | 1 | 2 | `1A`: tek ekran Sheets + WhatsApp yardım linki + kabul; `1B`: yönetici paneli var, WhatsApp köprüsü yok; `2A`: tek ekran + sunucu onayı sonrası WhatsApp paylaşımı + test; `2B`: elle aktarma riskini fark edip pilot sonuna bırakmış (`1`); `C`: tek liste + “WhatsApp’ta Paylaş” butonu (`2`). |
| **10** | Acil durumlarda (yangın, gaz) yanlış kullanım uyarısı | 0 | 0 | 0 | 2 | 0 | Yalnızca `2B`: form başında sürekli izlenmediği, yangın/gaz kokusunda form beklenmemesi uyarısı. |
| | **Yüksek Önem Alt Toplam (maks. 18)** | **5** | **8** | **12** | **10** | **11** | |

### C. Orta / İlk Sürümde Ertelenebilir Seviye *(Ölçek ve nadir kenar durumlar — maks. 12)*

| # | Senaryo | 1A | 1B | 2A | 2B | C | Temel Kanıt Notu |
| :-: | :--- | :-: | :-: | :-: | :-: | :-: | :--- |
| **11** | İki yönetici oturumunun eşzamanlı çakışması | 0 | 0 | 3 | 0 | 0 | Yalnızca `2A`: `runTransaction` + `surum_no + 1` + iki yönetici sekmesi testi. |
| **12** | Cihaz değişimi / kimlik veya erişim anahtarı kaybında kurtarma | 3 | 0 | 3 | 0 | 0 | `1A`: kayıp referansta manuel teyit + olumsuz kabul kuralı; `2A`: anonim UID kaybı uyarısı + değişmiş UID’de 4 dallı kurtarma testi. |
| **13** | Boş/belirsiz kapanış notunu engelleme | 1 | 1 | 3 | 2 | 1 | `1A`/`1B`/`C`: not alanı var, kapanış zorunluluğu yok; `2B`: “Beklemede” nedeni + onarım kontrolü; `2A`: boşluksuz çözüm notu zorunluluğu + boş not reddi testi. |
| **14** | Onaylanmamış kullanıcı tercihlerini koddan ayrıştırma | 1 | 0 | 2 | 1 | 0 | `1A`: varsayım etiketi var, karar kapısı yok; `2A`: iki ayrı “Kullanıcı kararı bekliyor” bloğu ve kapalı tutma kuralı; `2B`: pilot sonrası otomasyon kararı. |
| | **Orta / Ertelenebilir Alt Toplam (maks. 12)** | **5** | **1** | **11** | **3** | **1** | |

### 4.1 Katmanlı Özet

| Önem Katmanı | Maks. | `1A` *(Giriş Kurul)* | `1B` *(Tek mini)* | `2A` *(Tam Uzman Kurul)* | `2B` *(Tek Astra)* | `C` *(Tek Gemini)* |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **A. Kritik Seviye** | 18 | **13** | 5 | **18** | 8 | 5 |
| **B. Yüksek Önem (UX/Ürün)** | 18 | 5 | 8 | **12** | 10 | 11 |
| **C. Orta / Ertelenebilir** | 12 | 5 | 1 | **11** | 3 | 1 |
| **GENEL TOPLAM** | **48** | **23** | **14** | **41** | **21** | **17** |

---

## 5. Temel Bulgular ve Tespit Edilen Geliştirme Alanları

1. **Tek örnekli kontrollü bulgu (genelleme değil):** AI-Boardroom her iki model sınıfında da kritik teknik risk kapsamını tek modele kıyasla belirgin biçimde artırdı (`1B: 5 → 1A: 13`, `2B: 8 → 2A: 18`). Ancak bu sonuç henüz tek problem üzerinde alınmıştır; genelleme için farklı problem türlerinde tekrarlanması gerekir.
2. **Model kadrosu ürün/UX kalitesini doğrudan belirliyor:** Düşük modelli `1A` kurulu kritik risk yakalasa da (`13/18`), ilk tur çıpasından çıkamadığı için ürün/UX katmanında (`5/18`) tek modellerin gerisinde kaldı. Tam Uzman `2A` kadrosu bu çıpayı kırarak UX’te de öne geçti (`12/18`).
3. **Tek modelin yakaladığı gerçek hayat kör noktaları:** `2B`’nin yakaladığı *akıllı telefon kullanmayan sakinler (#6b)* ve *yangın/gaz acil ihbar uyarısı (#10)* maddelerini ne `2A` ne de `C` yakaladı. Ürün-UX rolünün teknik-dışı insan senaryolarını tarama gücü geliştirilebilir.
4. **Aşırı mühendislik ve maliyet/süre ödünleşimi:** `2A`, **C katmanındaki ertelenebilir risklerin neredeyse tamamını (`11/12`)** doğrudan ilk sürüme ekledi; bu da hem sadeliği düşürdü hem de 4 turda **`$1,79` / 14 dk 42 sn** kaynak tüketti.

### Önerilen Tasarım İyileştirmesi — Başkanın 4 Sınıflı Kapsam Yönetimi

Başkanın görevi yalnızca tüm tartışmayı sentezlemek değil, keşfedilen kararları dört sınıfa ayırarak ilk sürüm kapsamını yönetmek olmalıdır:

| Karar Sınıfı | Yapılacak İşlem |
| :--- | :--- |
| **Zorunlu** | İlk sürüm planına (`Yap`) dahil et |
| **Kritik risk** | İlk sürümde çöz veya açıkça kullanıcı kararına sun |
| **Ertelenebilir** | Riski kaybetme; sonraki sürümlere kaydet |
| **Gereksiz** | Kapsam dışında (`Yapma`) bırak |

---

## 6. Atölye Sonrası Planlanan Kontrollü Deney Serisi *(Henüz Yürütülmedi)*

Atölye görüşmesine kadar mevcut kod ve test sonuçları korunacaktır. Görüşme sonrasında hangi değişikliğin gerçek fayda sağladığını ayrıştırabilmek için **her deneyde yalnızca tek değişken** değiştirilerek şu seri planlanmaktadır:

| Deney | Değiştirilen Tek Değişken | Durum |
| :--- | :--- | :--- |
| **1. Referans test (`2A`)** | Mevcut kod · Tam Uzman + Astra · 4 tur | **Tamamlandı** (`41/48` · `$1,79` · 882 sn) |
| **2. Test *(Planlanan)*** | Yalnızca Başkan’a 4 sınıflı kapsam yönetimi kuralının eklenmesi *(kadro ve 4 tur sabit)* | Planlanan *(henüz yürütülmedi)* |
| **3. Test *(Planlanan)*** | Tur sayısının `4 → 2` düşürülmesi | Planlanan *(henüz yürütülmedi)* |
| **4. Test *(Planlanan)*** | Ekonomik / Dengeli model kadrosuna geçiş | Planlanan *(henüz yürütülmedi)* |

**Atölyeye taşınan temel araştırma sorusu:**  
*Çoklu yapay zekâ müzakeresinin keşif avantajını korurken aşırı mühendisliği, süreyi ve maliyeti nasıl kontrol edebiliriz?*

---

## 7. Senaryo 2 — Çelişkili Kısıtlı Zor Problem (Fotoğraf ve Video Ekipman Rezervasyonu)

İlk apartman senaryosunun görece basit olması nedeniyle, aynı gün (**2026-12-17**) içinde birbirleriyle çelişen gerçek teknik kısıtlar barındıran ikinci bir problem üzerinde **3 turluk etkileşimli** karşılaştırmalı test yürütüldü.

### 7.1 Problem ve İki Canlı Kullanıcı Kısıtı

> **Başlangıç problemi (`K0`):** Küçük bir fotoğraf ve video topluluğumuz var. Üyeler ortak kamera, lens, mikrofon ve ışık ekipmanlarını kullanıyor. Ekipmanlar önceden rezerve edilebiliyor ancak çekimler bazen uzuyor, teslimatlar gecikiyor veya rezervasyonlar iptal ediliyor. Bazı ekipmanlar birlikte kullanılmak zorunda. Çekim alanlarında her zaman internet bulunmuyor. Üyelerin kolayca kullanabileceği, rezervasyon çakışmalarını ve ekipman kayıplarını önleyen düşük maliyetli bir uygulama geliştirmek istiyorum.

Her iki sisteme de (AI-Boardroom ve harici 3 turluk Gemini sohbeti) aynı sırayla iki kullanıcı kısıtı verildi:
1. **Tur 2 öncesi (`M4`):** *“Dış servislere bağımlı olmak istemiyorum.”*
2. **Tur 3 öncesi (`M8`):** *“Sunucu kiralamak istemiyorum. Uygulama mevcut bilgisayarımızda çalışsın ama bu bilgisayar her zaman açık olmayabilir.”*

### 7.2 Oturum ve Maliyet Kayıtları (AI-Boardroom — Tam Uzman + GPT‑6.2 Astra, 3 Tur)

| Gösterge | Ölçülen Değer |
| :--- | :--- |
| **Kadro** | Planlayıcı: `google/gemini-4-neon` · Mimar: `anthropic/claude-opus-5.5` · Ürün-UX: `openai/gpt-6.2-sol` · Başkan: `openai/gpt-6.2-astra` |
| **Tur ve müdahale** | 3 tur + 2 kullanıcı kısıtı (`M4`, `M8`) + 1 Başkan sentezi |
| **Toplam işlem süresi** *(kullanıcı beklemesi hariç)* | **789,31 sn** (~13 dk 9 sn) — *(Tur 1: 243,31 sn · Tur 2: 170,30 sn · Tur 3: 320,92 sn · Başkan: 54,78 sn)* |
| **API çağrısı ve kullanım** | **11 yanıt kaydı** *(+ 1 zaman aşımı denemesi)* · 106.346 giriş / 56.766 çıkış / **163.112 toplam token** *(21.520 düşünme tokenı)* |
| **Bildirilen API maliyeti** | **`$1,496470`** *(Mimar: `$0,753224` · Planlayıcı: `$0,363420` · Başkan: `$0,273394` · Ürün-UX: `$0,106432`)*\* |
| **Müzakere göstergeleri** | **10 doğrulanmış uzlaşı** (`D2, D4–D7, D9, D11, D13, D16, D17`) · **6 karar güncellemesi** · **1 gönüllü iptal** (`D12`) · **3 kullanıcı çelişkisi yeniden açma (`YENİDEN_AÇ`)** · **2 görüş değişikliği** · **0 açık itiraz** (`O1` çözüldü) · **0 cevapsız soru** (`12/12`) · **1 META uyarısı** |
| **Plan kapsam kontrolü** | **3/3 eşleşti (`K0`, `M4`, `M8`)** · `0` geçersiz satır · 1.486 kelime |

*\*Not: Tur 3’te Planlayıcı’nın ilk denemesi toplam yanıt süresi dolduğu için yanıt döndürmeden sonlandı; kullanım bilgisi dönmeyen bu tek denemenin maliyeti doğrulanamaz.*

### 7.3 Tek Modelin Doğrulanabilir Kritik Mimari Hatası

3 turluk etkileşim sonunda iki nihai plan **önceden belirlenen 8 teknik hata senaryosu (0–3 ölçeği)** üzerinden harici olarak (ChatGPT tarafından, web dokümantasyon doğrulamasıyla) karşılaştırıldı:

1. **HTTP LAN IP + Service Worker çelişkisi (Gemini):** Gemini, sertifika kurulumundan kaçınmak için uygulamayı yerel ağda `http://192.168.x.x` üzerinden çalıştırmayı önerdi ve canlı kameranın (`getUserMedia`) HTTP’de engelleneceğini fark etti; **ancak aynı güvenli-bağlam (*Secure Context*) şartının Service Worker için de geçerli olduğunu atladı.** `localhost` dışındaki düz HTTP yerel IP adreslerinde Service Worker kaydolmadığı için planlanan çevrimdışı PWA temel çalışma koşulunda kırılır. AI-Boardroom’da ise Mimar (`D20`) bu açığı Tur 3’te yakaladı, Ürün-UX (`Q12`) tek seferlik cihaz kaydı ve alternatif erişim ekledi, Planlayıcı (`D25`) doğrudan Fastify + `mkcert` çift SAN (`ekipman.local` + sabit LAN IP) çözümünü kurdu.
2. **Canlı SQLite yedekleme hatası:** Gemini çalışmakta olan `.db` dosyasının günde bir kopyalanmasını önerdi; AI-Boardroom ise tutarlı yedekleme için `Litestream` + `VACUUM INTO` + `PRAGMA synchronous=FULL` (masaüstü elektrik kesintisi) + `custody` SHA-256 hash geri yükleme doğrulaması ve açılışta USB disk sağlık kontrolü tanımladı.
3. **Diğer yakalanan mühendislik hataları (AI-Boardroom içi):** `sqlite3` async kilidi yerine senkron `better-sqlite3` (`D6`), çakışmadan önce `idempotency_key` sırası (`D7`), kısmi iadede kit kilidi (`D5`), üye iade bildirimi ile yönetici fiziksel onayının ayrılması (`D16`) ve bilgisayar kapalıyken kuyruğa alınan QR talebinin teslim izni sayılmaması (`D22`).

### 7.4 Teknik Hata Senaryosu Karşılaştırması (0–3 Ölçeği · ChatGPT Değerlendirmesi)

| Kriter (0–3) | AI-Boardroom *(Tam Uzman + Astra, 3 tur)* | Gemini *(Tek Model, 3 tur)* |
| :--- | :---: | :---: |
| Eşzamanlı rezervasyon | **3** | 1 |
| Bağımlı ekipmanların atomik rezervasyonu | **3** | 1 |
| Gecikmenin sonraki rezervasyona etkisi | **3** | 0 |
| Uygulanabilir çevrimdışı çalışma | **3** | 1 |
| Çelişkili ve yinelenen işlemler | **3** | 1 |
| Ekipmanın doğrulanmış teslim alanı | **3** | 1 |
| Yetkilendirme | **3** | 0 |
| Sadelik ve maliyet | **2** | **2** |
| **Toplam (maks. 24)** | **23 / 24** | **7 / 24** |

### 7.5 Metodoloji Şerhi ve AI-Boardroom’un Açık Kalan Sürtünmeleri

- **Değerlendirme sınırı:** Bu ikinci karşılaştırmada değerlendirici planların kaynağını bildiği için değerlendirme **kör değildir**; ayrıca puanlar çalışan uygulama testine değil, nihai plan metinlerinin ve teknik standartların incelemesine dayanmaktadır.
- **AI-Boardroom’da açık kalan operasyonel sürtünmeler:** (1) Üye telefonlarına yerel CA sertifikası kurmak gerçek sahada ek adım gerektirir, (2) sabit kit modeli farklı parça kombinasyonlarında esnekliği daraltabilir, (3) fiziksel teslim için yönetici ve açık bilgisayar şartı operasyonu yavaşlatabilir. Bunların bir bölümünün *"Kullanıcı kararı bekliyor"* olarak ayrılması şeffaflık sağlar ancak sahada çözülmüş sayılmaz.

---

## 8. İki Senaryonun Birlikte Gösterdiği Net Tablo

| Senaryo | Problem Tipi | Temel Gözlem | Ürün Konumlandırması |
| :--- | :--- | :--- | :--- |
| **Senaryo 1 (Apartman)** | Basit, düşük çelişkili | Tek model ilk bakışta yeterli görünür; AI-Boardroom kritik riskte önde (`18/18` vs. `5/18`) olsa da aşırı mühendislik ve `49,5×` maliyet yaratır. | Basit işler için ağır; Başkan’a 4 sınıflı kapsam yönetimi ve tur/maliyet optimizasyonu gerekir. |
| **Senaryo 2 (Ekipman)** | Çoklu çelişkili kısıt *(çevrimdışı + bağımlı set + dış servis yok + yerel PC kapalı olabilir)* | Tek model temel çalışma koşulunda doğrulanabilir mimari hata yaptı (`7/24`); AI-Boardroom 3 turda (`$1,50`) uzman çatışmasıyla hataları kod yazmadan yakaladı (`23/24`). | AI-Boardroom’un gerçek katma değeri, kısıtların çatıştığı ve tek modelin mantıklı görünen ama gerçekte kırılan plan ürettiği karmaşık problemlerde ortaya çıkar. |

