---
name: "AI-Boardroom Design System"
description: "Olgun, sakin, okuma ve müzakere odaklı çoklu-model masaüstü/web çalışma alanı tasarım sistemi."
---

## Overview

AI-Boardroom, birden fazla yapay zekâ ajanının (OpenRouter API modelleri, Codex CLI ve Antigravity CLI) insan denetiminde turlar hâlinde tartıştığı ve nihai uygulama planı ürettiği bir müzakere çalışma alanıdır. Tasarım dili; Linear, Notion ve Raycast sadeliğinde, uzun okuma akışlarını yormayan, düşük görsel gürültülü ve yüksek kontrastlı bir belge/çalışma alanı estetiğine dayanır.

- **Kişilik:** Olgun, sakin, net, güven veren ve belge odaklı.
- **Hedef Kitle:** Yazılım mimarları, teknik liderler, ürün yöneticileri ve mühendisler.
- **Stil:** Açık tema minimalizmi — sıcak kırık beyaz zeminler, ince 1 px sınırlar, ölçülü kobalt vurgusu ve tutarlı 8 px ritmi.

## Colors

Renk paleti okuma konforunu ve hiyerarşiyi ön planda tutar. Ana çalışma yüzeyi sıcak kırık beyaz (`#F8FAFC`), kartlar ve sabit paneller saf beyaz (`#FFFFFF`), sınırlar ise ince nötr gri (`#E2E8F0`) olarak belirlenmiştir. Ölçülü kobalt/lacivert (`#1D4ED8`) yalnızca birincil eylemleri, aktif gezinme öğesini ve kullanıcı müdahalesini vurgulamak için kullanılır. Anlamsal renkler (zümrüt, kehribar, mercan) yalnızca sistem durumu ve rol ayrımı taşır; dekoratif amaçla kullanılmaz.

```yaml
colors:
  primary: "#1D4ED8"
  on-primary: "#FFFFFF"
  primary-container: "#EFF6FF"
  on-primary-container: "#1E3A8A"
  surface: "#F8FAFC"
  on-surface: "#0F172A"
  on-surface-variant: "#475569"
  surface-container-lowest: "#FFFFFF"
  surface-container-low: "#F1F5F9"
  surface-container: "#E2E8F0"
  outline: "#64748B"
  outline-variant: "#E2E8F0"
  success: "#047857"
  on-success: "#FFFFFF"
  success-container: "#ECFDF5"
  on-success-container: "#065F46"
  warning: "#B45309"
  on-warning: "#FFFFFF"
  warning-container: "#FFFBEB"
  on-warning-container: "#92400E"
  error: "#BE123C"
  on-error: "#FFFFFF"
  error-container: "#FFF1F2"
  on-error-container: "#9F1239"
  role-architect: "#1D4ED8"
  role-critic: "#B45309"
  role-security: "#047857"
  role-user: "#0F172A"
```

## Typography

Okuma odaklı tartışma akışı için **Inter** ana yazı tipi olarak, model kimlikleri, tur etiketleri ve teknik rozetler için **Fragment Mono** eş aralıklı (monospace) yazı tipi olarak kullanılır. Uzun görüş metinlerinde rahat satır aralığı (~1.55) ve dengeli satır uzunluğu korunur; sayısal değerler `tabular-nums` ile hizalanır.

```yaml
typography:
  display-lg:
    fontFamily: "Inter"
    fontSize: 28px
    fontWeight: 600
    lineHeight: 36px
    letterSpacing: -0.5px
  headline-lg:
    fontFamily: "Inter"
    fontSize: 20px
    fontWeight: 600
    lineHeight: 28px
    letterSpacing: -0.3px
  headline-md:
    fontFamily: "Inter"
    fontSize: 16px
    fontWeight: 600
    lineHeight: 24px
    letterSpacing: -0.2px
  title-sm:
    fontFamily: "Inter"
    fontSize: 14px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: -0.1px
  body-lg:
    fontFamily: "Inter"
    fontSize: 15px
    fontWeight: 400
    lineHeight: 24px
    letterSpacing: 0px
  body-md:
    fontFamily: "Inter"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 22px
    letterSpacing: 0px
  body-sm:
    fontFamily: "Inter"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  label-lg:
    fontFamily: "Inter"
    fontSize: 13px
    fontWeight: 500
    lineHeight: 18px
    letterSpacing: 0px
  label-md:
    fontFamily: "Inter"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0px
  label-sm:
    fontFamily: "Inter"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 14px
    letterSpacing: 0.1px
  mono-md:
    fontFamily: "Fragment Mono"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0px
  mono-sm:
    fontFamily: "Fragment Mono"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 16px
    letterSpacing: 0px
```

## Layout & Spacing

Arayüz, 1440×900 masaüstü ve 1280 px dizüstü ekranlara tam uyumlu üç bölgeli bir çalışma alanı düzenine sahiptir: solda 220 px sabit gezinme paneli, ortada üst bağlam çubuğu ve alt müdahale çubuğu arasında esnek okuma akışı, sağda ise açılıp kapanabilen 320 px "Canlı Aktivite ve Takip" çekmecesi. Tüm boşluklar 8 px temel ızgarasına (mikro hizalamalar için 4 px yarım adım) oturur.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 16px
  gutter-lg: 24px
  gutter-xl: 32px
  section: 48px
```

## Elevation & Depth

Yükselti ağır gölgeler veya cam bulanıklığı (`backdrop-blur`) ile değil, yüzey tonu farkı (`#F8FAFC` zemin üzerinde `#FFFFFF` kartlar) ve ince 1 px `outline-variant` (`#E2E8F0`) sınırlarla sağlanır. Katılımcı kartları sol kenarda 3 px'lik ince rol rengi çizgisiyle ayrışır.

## Shapes

Köşeler 8–12 px aralığında tutularak sakin ve modern bir geometrik bütünlük sağlanır. Düğmeler, giriş alanları ve rozetler 8 px (`DEFAULT`), ana mesaj ve özet kartları 12 px (`lg`) köşe yuvarlaklığı kullanır; durum etiketleri için tam yuvarlak (`full`) veya 6 px hap biçimi tercih edilir.

```yaml
rounded:
  sm: 4px
  DEFAULT: 8px
  md: 10px
  lg: 12px
  full: 9999px
```

## Motion & Micro-interaction

Hareketler hızlı, ölçülü ve işlevseldir. Düğme ve sekme durum geçişleri 100 ms içinde yanıt verir; sağ aktivite çekmecesinin açılıp kapanması 200 ms yavaşlayan eğriyle gerçekleşir. Dekoratif döngüler veya dikkat dağıtan animasyonlar kullanılmaz; `prefers-reduced-motion` her zaman dikkate alınır.

```yaml
motion:
  state-change:
    duration: 100ms
    delay: 0ms
    timingFunction: ease-out
  drawer-toggle:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
```

## Voice & Content Strategy

- **Dil ve Ton:** Tüm arayüz metinleri doğal, açık ve profesyonel Türkçe ile yazılır. Pazarlama jargonu veya abartılı ifadeler kullanılmaz.
- **Büyük/Küçük Harf:** Başlıklar, menü öğeleri ve düğme etiketleri cümle düzeni veya başlık düzeninde tutarlı yazılır ("Yeni Oturum", "Sonraki Tura Geç", "Planı Hazırla").
- **Eylem Etiketleri:** Her düğme net bir eylem fiili taşır; belirsiz "Tamam" veya "Devam" etiketleri yerine "Gönder", "Durdur", "Modeli Atla" gibi sonuç odaklı ifadeler kullanılır.
- **Şeffaflık Notları:** Kurul durumu ("Hibrit Kurul Hazır · Otomatik geçiş kapalı") ve müzakere kuralı ("Sessizlik onay sayılmaz") sade ve görünür biçimde sunulur.

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Input Field** → `@components/input-field.html` — `input-field-text`, `input-field-icon`
- **Tabs** → `@components/tabs.html` — `tabs-horizontal`, `tabs-with-icon`
