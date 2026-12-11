# Örnek Plan Anlama Testi (Üretim Öncesi Devir Doğrulaması)

Bu belge, AI-Boardroom’un ürettiği uygulama planının harici bir modele/kodlama ajanına devredildiğinde **gerçekten anlaşılıp anlaşılmadığını** ölçmek için yapılmış gerçek bir deneme kaydıdır.

- **Test tarihi:** 2026-12-11
- **Kaynak plan:** [ORNEK_RAPOR_UZMAN_BASKAN.md](ORNEK_RAPOR_UZMAN_BASKAN.md) içindeki **Uygulama Görevi** (`Kullan / Yap / Yapma / Doğrula`)
- **Test edilen alıcı model:** OpenRouter · `meta/muse-ember-1.1:free` *(test anında canlı OpenRouter kataloğunda `$0` olarak doğrulandı; kampanya/ücretsiz erişim durumu her zaman canlı katalogdan kontrol edilmelidir)*
- **Amaç:** Kod yazdırmadan yalnızca **proje dizin ağacı**, **dosya görevleri**, **kapsam dışı yasakları** ve **insan kararı bekleyen noktaları** çıkararak planın üretim için yeterince net olup olmadığını doğrulamak.

---

## İki Girdi Biçimi Karşılaştırması

| Deneme | Modele Verilen Girdi | Giriş / Çıkış Token | Bitiş | Maliyet | Sonuç |
| --- | --- | --- | --- | --- | --- |
| **1. Ham tam rapor** | Tüm 639 satırlık rapor (API günlüğü ve tur dökümü dahil, `max_tokens: 1800`) | `23.000` / `1.860` | `length` | `$0` | Model düşünme bütçesini bağlamda tüketti; görünür çıktı kesildi. |
| **2. Yalnızca Uygulama Görevi** | **Uygulama Görevini Kopyala** çıktısı (`Kullan / Yap / Yapma / Doğrula`, `reasoning: low`) | `2.871` / `1.417` | `stop` | `$0` | ~8 saniyede kapsam dışı ihlali olmadan eksiksiz dizin ağacı ve kontrol listesi üretti. |

> **Temel çıkarım:** Harici bir kodlama ajanına veya modele yüzlerce satırlık ham tartışma ve API günlüğünü vermek yerine, AI-Boardroom’un **Uygulama Görevini Kopyala** çıktısını vermek hem bağlamı 8 kat küçültür hem de plan sadakatini belirgin biçimde artırır.

---

## Modelin Ürettiği Çıktı (Kod Yazmadan)

### Proje Dizin Ağacı

```text
.
├── data/
│   ├── recipes.json
│   └── ingredients.json
├── public/
│   ├── index.html
│   ├── style.css
│   └── app.js
├── test/
│   └── app.test.js
├── server.js
└── package.json
```

### Dosya Görevleri

- `data/recipes.json`: 150 onaylı tarifin kimlik, öğün, malzeme, ölçü, adım, süre, kaynak ve onay bilgilerini tutar.
- `data/ingredients.json`: Kanonik malzeme adlarını, doğrulanmış eş anlamlıları ve ayrıştırılması gereken girdileri tutar.
- `public/index.html`: Malzeme girişi, öğün seçimi, temel malzeme “Yok” kutuları ve sonuç alanlarını içeren tek sayfalı arayüzü sunar.
- `public/style.css`: Arayüzün görsel düzenini ve sonuç kartlarının görünümünü tanımlar.
- `public/app.js`: Form gönderimini, kullanıcı düzeltme seçimlerini, sonuç gösterimini ve metin paylaşım akışını yönetir.
- `test/app.test.js`: Havuz doğrulama, malzeme çözümleme, filtreleme, model sınırı ve paylaşım akışlarını sınar.
- `server.js`: JSON havuzunu doğrulayıp belleğe yükler, malzeme çözümleme ve tarif filtreleme ile koşullu model desteğini sunar.
- `package.json`: Node.js, Express ve OpenAI SDK bağımlılıkları ile çalıştırma ve test komutlarını tanımlar.

### Kapsam Dışı / Eklenmeyenler

- Veritabanı, fotoğraf, kullanıcı hesabı ve kişisel tarif geçmişi eklenmez.
- İnternetten tarif çekme, havuz eşleşmelerinde API çağrısı yapma ve ham girdiyi modele gönderme yapılmaz.
- Tarif bağlantısı, Base64 paylaşımı ve yerel model eklenmez.
- Gelişmiş öneri motoru ve opsiyonel malzeme alanı eklenmez.
- İlk teslim 150 tarifle sınırlı tutulur; 200 tarife genişleme sonraya bırakılır.

### İnsan Kararı Bekleyen Noktalar

- Havuzda sonuç bulunmadığında kanonik malzeme adlarının ve öğün seçiminin OpenAI API’ye gönderilmesi için kullanıcı onayı gerekir.
- Model kullanımına ayrılacak harcama tavanının kullanıcı tarafından belirlenmesi ve onaylanması gerekir.
- Sunucu tarafı API anahtarının sağlanması gerekir; bu sağlanana kadar model desteği kapalı tutulur.
- `et` gibi birden fazla adaya sahip girdilerde kullanıcının doğru karşılığı seçmesi gerekir.
- Sözlük dışı girdilerde kullanıcının girdiyi düzenlemesi, doğru karşılığı seçmesi veya açıkça dışarıda bırakması gerekir.

---

## Plan Sadakati Değerlendirmesi

| Ölçüt | Beklenen (Kaynak Plan) | Test Sonucu |
| --- | --- | --- |
| **Mimari ve dosya adları** | `server.js`, `data/recipes.json`, `data/ingredients.json`, `public/`, `test/`, Node.js + Express + `node:test` | **Tam uyum** — ek framework veya gereksiz katman eklenmedi. |
| **Kapsam dışı (“Yapma”) uyumu** | Veritabanı, fotoğraf, hesap, kişisel geçmiş, yerel model, Base64 linki, 200 tarif yok | **Tam uyum** — yasaklı hiçbir dosya veya klasör üretilmedi. |
| **İnsan onayı sınırları** | API gönderimi, bütçe tavanı ve anahtar onayı olmadan model kapalı; belirsiz girdide kullanıcı seçimi | **Tam uyum** — hem bütçe/API kilidi hem çalışma zamanı belirsizlikleri yakalandı. |
