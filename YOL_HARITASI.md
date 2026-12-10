# AI-Boardroom — Teknik Borçlar ve Yol Haritası

Bu belge, mevcut çalışan sürümde (`2.0`) **bilinçli olarak sonraya bırakılmış** iyileştirmeleri, gözlenen teknik borçları ve ihtiyaç doğduğunda değerlendirilecek seçenekleri ayırır. Mevcut sistemin nasıl çalıştığı için [MIMARI.md](MIMARI.md) dosyasına bakın.

## Kısa vade (`v2.1` — Güvenlik, Doğruluk ve Bakım)

1. **API anahtarlarının işletim sistemi kasasına taşınması** ([`config.py`](ai_boardroom/config.py#L172))
   - **Durum:** API anahtarları loglara, raporlara ve Git deposuna yazılmaz; ancak yerel profildeki `config.json` ve `backups/` yedeklerinde düz metin olarak saklanır.
   - **Plan:** Anahtar saklamayı işletim sistemi anahtar kasasına (`keyring` / Windows Credential Manager / macOS Keychain) taşımak, yeni ayar yedeklerinden anahtar alanlarını hariç tutmak ve mevcut düz metin yedeklerinin güvenli biçimde temizlenmesi veya anonimleştirilmesi için tek seferlik geçiş adımı eklemek.

2. **Müzakere takip doğruluğunu gerçek oturum örnekleriyle sınama** ([`orchestrator.py`](ai_boardroom/orchestrator.py#L637))
   - **Durum:** Model çağrıları hatasız tamamlansa bile yanlış veya eksik kimlik referansları yüzünden bazı destek kayıtları ayrıştırma uyarısına düşebiliyor.
   - **Plan:** Gerçek oturum kayıtlarını çevrimdışı test örneklerine dönüştürüp yanlış/eksik referansların davranışını düzenli olarak sınamak ve gerçek uzlaşı ile eksik kayıt ayrımını daha güvenilir hâle getirmek.

3. **`main.py` arayüz modülerleştirmesi** ([`main.py`](ai_boardroom/main.py#L156))
   - **Durum:** Çekirdek motor (`orchestrator.py`, `routing.py`, `api_transport.py`, `session_log.py`) ayrı modüllerdedir; ancak tüm PyQt6 sekmeleri ve ekran geçişleri hâlâ tek `MainWindow` sınıfında toplanmıştır.
   - **Plan:** Önce **Geçmiş Kayıtlar** görünümünü (`history_ui.py`), ardından **Ayarlar** sekmesini (`settings_ui.py`) ayrı panellere ayırmak; arayüz görünürlüğünü düğme durumlarından okumak yerine doğrudan oturum durumundan yönetmek.

4. **Yeni nesil ultra-ekonomik modellerin değerlendirilmesi** ([`config.py`](ai_boardroom/config.py#L47))
   - **Durum:** 12 plan modeli, 3 kademeli ekip önayarı (*Ekonomik · Uzman Başkan*, *Dengeli · Teknik Proje*, *Tam Uzman*) ve `reasoning_effort` tavan koruması eklendi.
   - **Plan:** OpenRouter’daki `openai/gpt-6-luna`, `meta/muse-ember` gibi daha düşük maliyetli yeni nesil küçük modelleri Türkçe müzakere ve takip formatı uyumu açısından sınayıp uygunsa ekonomik kadroya eklemek.

5. **Küçük dayanıklılık ve arayüz cilaları**
   - **`config.json` şema doğrulaması** ([`config.py`](ai_boardroom/config.py#L135)): Elle bozulmuş ayar değerleri (`rounds` tipi vb.) için güvenli varsayılan dönüşü eklemek.
   - **Hesap sorgu aralığı** ([`account_ui.py`](ai_boardroom/account_ui.py#L97)): `API Kullanımı / Bakiye` sekmesi açık kaldığında her 60 saniyede bir yapılan sorguyu seyrekleştirmek (ör. 5 dakika veya yalnızca sekme geçişi + elle yenileme).
   - **Zaman aşımı etiketi** ([`main.py`](ai_boardroom/main.py#L887)): Geniş token tavanlarında sürenin otomatik uzadığını yansıtacak şekilde *"Taban yanıt süresi"* açıklaması eklemek.
   - **Windows süreç kapanışı ve pipe doğrulaması** ([`api_transport.py`](ai_boardroom/api_transport.py#L110)): Windows’ta ani çocuk süreç kapanışı ve pipe hata durumlarını tekrarlı testlerle doğrulayıp gerekirse ek koruma koymak.

## Orta vade ve ihtiyaç doğduğunda değerlendirilecek seçenekler (`v3.0+`)

6. **Resmî abonelik tabanlı sağlayıcı girişi (`Sign in with ChatGPT` / OAuth PKCE)** ([`config.py`](ai_boardroom/config.py#L172), [`api_transport.py`](ai_boardroom/api_transport.py#L124))
   - **Hedef:** Aylık abonelik ödeyen kullanıcıların ve projeyi deneyecek değerlendiricilerin, resmî olarak izin veren sağlayıcılarda ayrı API anahtarı oluşturup bakiye yüklemeden kendi abonelik kullanım hakkını yerel AI-Boardroom’a bağlayabilmesi (diğer sağlayıcılarda mevcut API / OpenRouter hattıyla hibrit çalışma).
   - **Plan:** OpenAI’ın yerel ve açık kaynak uygulamalar için sunduğu *Sign in with ChatGPT* (`OAuth/PKCE`) akışını işletim sistemi anahtar kasası (`v2.1` Madde 1) üzerine kurmak. Bu akış özel sohbet geçmişini veya hafızayı çekmez; yalnızca kullanıcının belirlediği sınırlar içinde abonelik kullanım hakkını güvenli biçimde aktarır.

7. **MCP ve kodlama ajanı entegrasyonu (Claude Code, Codex, OpenCode vb.)** ([`orchestrator.py`](ai_boardroom/orchestrator.py#L112))
   - **Hedef:** AI-Boardroom’u yalnızca tek başına kullanılan bir masaüstü uygulaması olarak değil, mevcut kodlama ajanlarından doğrudan çağrılabilen bir çoklu-model planlama ve karar katmanı olarak konumlandırmak.
   - **Plan:** `DiscussionWorker` içindeki Qt (`QThread` / `pyqtSignal`) bağımlılığını olay geri çağırımlarına (callback) ayırıp aynı müzakere motorunu **MCP (Model Context Protocol)** sunucusu olarak dışarı açmak; böylece kodlama ajanları doğrudan kurul tartışmasını tetikleyip doğrulanmış uygulama görevini kendi akışlarına çekebilecek.

8. **Çalışma alanı (disiplin) profilleri ve alana özgü şablonlar** ([`plan_options.py`](ai_boardroom/plan_options.py#L1), [`orchestrator.py`](ai_boardroom/orchestrator.py#L1526))
   - **Hedef:** Çekirdek müzakere motorunu değiştirmeden uygulamanın yazılım dışı alanlarda da (ör. *Yazılım ve Teknik Tasarım*, *Yaratıcı Yapım — Sinema / Senaryo / Görsel & Müzik*, *Eğitim ve Ders Planı*, *İş Süreci ve Strateji*) doğal biçimde çalışmasını sağlamak.
   - **Plan:** Kullanıcının oturum başında seçebileceği **Alan Profili** eklemek. Seçilen kategori; varsayılan uzman rollerini (ör. *Senarist / Yönetmen / Sanat Yönetmeni*), yazılım jargonundan arındırılmış tartışma yönergelerini ve o alana uygun varsayılan çıktı şablonunu (ör. yazılımda `Kullan / Yap / Yapma / Doğrula`, senaryo/çekimde `Sahne / Süre / Görsel / Ses / Geçiş`) otomatik yükleyecek.

9. **Büyük kaynaklar için katmanlı bağlam yönetimi (Ar-Ge · A/B/C karşılaştırması)** ([`orchestrator.py`](ai_boardroom/orchestrator.py#L1043))
   - **Hedef:** Uzun metinler (kitap/senaryo, çoklu doküman veya büyük kod depoları) tartışılırken hem maliyeti hem de modellerin odak kaybını (*lost in the middle*) kontrollü yönetmek.
   - **Plan:** Küçük/orta projelerde mevcut sade yapıyı koruyup büyük kaynaklarda üç yaklaşımı aynı ölçütlerle (token, maliyet, önbellek/cache etkisi, bağlam kaybı, plan kalitesi) kıyaslamak: **(A)** tam bağlam, **(B)** sabit kurallar + aktif bölümle algoritmik seçim, **(C)** metni yeniden özetlemeden yalnızca kaynak/mesaj kimliklerini seçen hafif yönlendirici.

10. **Yerel oturum arşivinde tam metin araması (`SQLite FTS5`)**
    - Oturum sayısı büyüdüğünde `Geçmiş Kayıtlar` ekranında konu, karar ve soru bazlı hızlı arama eklemek. *(Aktif oturum belleği kesin kimliklerle taşınmaya devam edecektir.)*

11. **macOS ve Linux canlı doğrulaması**
    - Kod yolları (`~/.yz_panel`) ve `spawn` süreç yapısı çoklu platformla uyumludur; macOS (Apple Silicon / Intel) ve Linux üzerinde canlı arayüz, ölçekleme ve PDF yazdırma doğrulaması yapılacaktır.

12. **İsteğe bağlı web / çoklu kullanıcı sürümü** ([`orchestrator.py`](ai_boardroom/orchestrator.py#L112))
    - MCP entegrasyonu için Qt’den ayrılmış olan aynı müzakere motorunu, ekiplere veya jüriye kurulumsuz bağlantı gerektiğinde bir web arayüzüyle sunmak.
