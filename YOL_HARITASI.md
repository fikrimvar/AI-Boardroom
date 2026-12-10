# AI-Boardroom — Yol Haritası ve Teknik Borçlar

Bu belge, çalışan `2.0` sürümünden sonraki öncelikli hedefleri, bilinen teknik borçları ve araştırma konularını sıralar. Mevcut sistemin mimarisi için [MIMARI.md](MIMARI.md) dosyasına bakın.

> **Son güncellemede tamamlananlar (`v2.0`):** 13 plan modeli (4 sağlayıcı ailesi: Google, Anthropic, OpenAI, Meta) ve 3 kademeli ekip önayarı, `reasoning_effort` ve dinamik token tavanı koruması, başa/sona yazılan `META` ayırma, `GÜNCELLE` karar takibi, çoklu `Kurul` soru yanıtları, otomatik plan kapsam kontrolü (`plan_review`) ve plan-önce Markdown rapor sırası.

## Kısa vade (`v2.1` — Öncelikli Ürün ve Güvenlik Hedefleri)

1. **Resmî abonelik tabanlı sağlayıcı girişi (`Sign in with ChatGPT` / OAuth PKCE) ve işletim sistemi anahtar kasası** ([`config.py`](ai_boardroom/config.py#L172), [`api_transport.py`](ai_boardroom/api_transport.py#L124))
   - **Neden 1. öncelik?** Projeye başlarken tüketici aboneliklerini yerel uygulamalara resmî olarak bağlamak mümkün değildi; ayrı API anahtarı oluşturup bakiye yüklemek yeni kullanıcılar ve değerlendiriciler için en büyük başlangıç engeliydi. OpenAI’ın yerel ve açık kaynak uygulamalar için açtığı *Sign in with ChatGPT* (`OAuth/PKCE`) altyapısıyla bu engel artık resmî yoldan aşılabiliyor.
   - **Plan:** İlk adım olarak API anahtarlarını ve OAuth yenileme tokenlarını düz metin `config.json` / `backups/` yerine işletim sistemi anahtar kasasına (`keyring` / Windows Credential Manager / macOS Keychain) taşımak ve mevcut düz metin yedekleri için tek seferlik temizlik/geçiş adımı eklemek. Ardından destekleyen sağlayıcılarda abonelik kullanım hakkını (sohbet geçmişini ve hafızayı çekmeden) yerel AI-Boardroom’a bağlayıp diğer sağlayıcılarda mevcut OpenRouter / API hattıyla hibrit çalışmak.

2. **MCP ve kodlama ajanı entegrasyonu (Claude Code, Codex, OpenCode vb.)** ([`orchestrator.py`](ai_boardroom/orchestrator.py#L112))
   - **Hedef:** AI-Boardroom’u yalnızca tek başına kullanılan bir masaüstü uygulaması olarak değil, geliştiricilerin mevcut kodlama ajanlarından doğrudan çağırabildiği bir çoklu-model planlama ve karar katmanı olarak konumlandırmak.
   - **Plan:** `DiscussionWorker` içindeki Qt (`QThread` / `pyqtSignal`) bağımlılığını olay geri çağırımlarına (callback) ayırıp çekirdek müzakere motorunu **MCP (Model Context Protocol)** sunucusu olarak dışarı açmak; böylece kodlama ajanları doğrudan kurul tartışmasını başlatıp doğrulanmış uygulama planını kopyala-yapıştır gerekmeden kendi akışlarına alabilecek.

3. **`main.py` arayüz modülerleştirmesi** ([`main.py`](ai_boardroom/main.py#L156))
   - **Durum:** Çekirdek motor (`orchestrator.py`, `routing.py`, `api_transport.py`, `session_log.py`) ayrı modüllerdedir; ancak tüm PyQt6 sekmeleri ve ekran geçişleri hâlâ tek `MainWindow` sınıfında toplanmıştır.
   - **Plan:** Önce **Geçmiş Kayıtlar** görünümünü (`history_ui.py`), ardından **Ayarlar** sekmesini (`settings_ui.py`) ayrı panellere ayırmak; arayüz görünürlüğünü düğme durumlarından okumak yerine doğrudan oturum durumundan yönetmek.

4. **Yeni nesil ultra-ekonomik modeller ve gerçek oturum takip sınamaları** ([`config.py`](ai_boardroom/config.py#L48), [`orchestrator.py`](ai_boardroom/orchestrator.py#L637))
   - OpenRouter’da `meta/muse-ember` (`$0,10/$0,50`) ücretli kütüphaneye, `meta/muse-ember-1.1:free` ücretsiz katmana eklendi ve sıfır `META` uyarısıyla doğrulandı. Promosyon sonrası ücretli `meta/muse-ember-1.1` (`$0,07/$0,35`) ve `openai/gpt-6-luna` gibi yeni küçük modelleri sınayıp uygunsa ekonomik kadroya eklemek.
   - Gerçek oturum kayıtlarını çevrimdışı test örneklerine dönüştürerek nadir kimlik referansı uyuşmazlıklarını ve ortak destek doğruluğunu düzenli sınamak.

5. **Küçük dayanıklılık ve arayüz cilaları**
   - **`config.json` şema doğrulaması** ([`config.py`](ai_boardroom/config.py#L135)): Elle bozulmuş ayar değerleri (`rounds` tipi vb.) için güvenli varsayılan dönüşü eklemek.
   - **Hesap sorgu aralığı** ([`account_ui.py`](ai_boardroom/account_ui.py#L97)): `API Kullanımı / Bakiye` sekmesi açık kaldığında her 60 saniyede bir yapılan sorguyu seyrekleştirmek (ör. 5 dakika veya yalnızca sekme geçişi + elle yenileme).
   - **Zaman aşımı etiketi** ([`main.py`](ai_boardroom/main.py#L887)): Geniş token tavanlarında sürenin otomatik uzadığını yansıtacak şekilde *"Taban yanıt süresi"* açıklaması eklemek.
   - **Windows süreç kapanışı ve pipe doğrulaması** ([`api_transport.py`](ai_boardroom/api_transport.py#L110)): Windows’ta ani çocuk süreç kapanışı ve pipe hata durumlarını tekrarlı testlerle doğrulayıp gerekirse ek koruma koymak.

## Orta vade ve Ar-Ge seçenekleri (`v3.0+`)

6. **Çalışma alanı (disiplin) profilleri ve alana özgü şablonlar** ([`plan_options.py`](ai_boardroom/plan_options.py#L1), [`orchestrator.py`](ai_boardroom/orchestrator.py#L1526))
   - **Hedef:** Çekirdek müzakere motorunu değiştirmeden uygulamanın yazılım dışı alanlarda da (ör. *Yazılım ve Teknik Tasarım*, *Yaratıcı Yapım — Sinema / Senaryo / Görsel & Müzik*, *Eğitim ve Ders Planı*, *İş Süreci ve Strateji*) doğal biçimde çalışmasını sağlamak.
   - **Plan:** Oturum başında seçilebilecek **Alan Profili** ile varsayılan uzman rollerini, yazılım jargonundan arındırılmış tartışma yönergelerini ve o alana uygun çıktı şablonunu (yazılımda `Kullan / Yap / Yapma / Doğrula`, çekimde `Sahne / Süre / Görsel / Ses / Geçiş`) tek tıkla yüklemek.

7. **Büyük kaynaklar için katmanlı bağlam yönetimi (Ar-Ge · A/B/C karşılaştırması)** ([`orchestrator.py`](ai_boardroom/orchestrator.py#L1043))
   - **Hedef:** Uzun metinler (kitap/senaryo, çoklu doküman veya büyük kod depoları) tartışılırken hem maliyeti hem de modellerin odak kaybını (*lost in the middle*) kontrollü yönetmek.
   - **Plan:** Küçük/orta projelerde mevcut sade yapıyı koruyup büyük kaynaklarda üç yaklaşımı aynı ölçütlerle (token, maliyet, önbellek/cache etkisi, bağlam kaybı, plan kalitesi) kıyaslamak: **(A)** tam bağlam, **(B)** sabit kurallar + aktif bölümle algoritmik seçim, **(C)** metni yeniden özetlemeden yalnızca kaynak/mesaj kimliklerini seçen hafif yönlendirici.

8. **Yerel oturum arşivinde tam metin araması (`SQLite FTS5`)**
   - Oturum sayısı büyüdüğünde `Geçmiş Kayıtlar` ekranında konu, karar ve soru bazlı hızlı arama eklemek. *(Aktif oturum belleği kesin kimliklerle taşınmaya devam edecektir.)*

9. **macOS ve Linux canlı doğrulaması**
   - Kod yolları (`~/.yz_panel`) ve `spawn` süreç yapısı çoklu platformla uyumludur; macOS (Apple Silicon / Intel) ve Linux üzerinde canlı arayüz, ölçekleme ve PDF yazdırma doğrulaması yapılacaktır.

10. **İsteğe bağlı web / çoklu kullanıcı sürümü** ([`orchestrator.py`](ai_boardroom/orchestrator.py#L112))
    - MCP entegrasyonu için Qt’den ayrılmış olan aynı müzakere motorunu, ekiplere veya jüriye kurulumsuz bağlantı gerektiğinde bir web arayüzüyle sunmak.
