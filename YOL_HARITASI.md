# AI-Boardroom — Teknik Borçlar ve Yol Haritası

Bu belge, mevcut çalışan sürümde (`2.0`) **bilinçli olarak sonraya bırakılmış** iyileştirmeleri, gözlenen teknik borçları ve ihtiyaç doğduğunda değerlendirilecek seçenekleri ayırır. Mevcut sistemin nasıl çalıştığı için [MIMARI.md](MIMARI.md) dosyasına bakın.

## Kısa vade (`v2.1` — Güvenlik, Doğruluk ve Bakım)

1. **API anahtarlarının işletim sistemi kasasına taşınması** ([`config.py`](ai_boardroom/config.py#L126))
   - **Durum:** API anahtarları loglara, raporlara ve Git deposuna yazılmaz; ancak yerel profildeki `config.json` ve `backups/` yedeklerinde düz metin olarak saklanır.
   - **Plan:** Anahtar saklamayı işletim sistemi anahtar kasasına (`keyring` / Windows Credential Manager / macOS Keychain) taşımak, yeni ayar yedeklerinden anahtar alanlarını hariç tutmak ve mevcut düz metin yedeklerinin güvenli biçimde temizlenmesi veya anonimleştirilmesi için tek seferlik geçiş adımı eklemek.

2. **Müzakere takip doğruluğunu gerçek oturum örnekleriyle sınama** ([`orchestrator.py`](ai_boardroom/orchestrator.py#L623))
   - **Durum:** Model çağrıları hatasız tamamlansa bile yanlış veya eksik kimlik referansları yüzünden yanıtlanmış sorular açık görünebiliyor ya da destek kayıtları ayrıştırma uyarısına düşebiliyor.
   - **Plan:** Gerçek oturum kayıtlarını çevrimdışı test örneklerine dönüştürüp yanlış/eksik referansların davranışını düzenli olarak sınamak ve gerçek uzlaşı ile eksik kayıt ayrımını daha güvenilir hâle getirmek.

3. **`main.py` arayüz modülerleştirmesi** ([`main.py`](ai_boardroom/main.py#L156))
   - **Durum:** Çekirdek motor (`orchestrator.py`, `routing.py`, `api_transport.py`, `session_log.py`) ayrı modüllerdedir; ancak tüm PyQt6 sekmeleri ve ekran geçişleri hâlâ tek `MainWindow` sınıfında toplanmıştır.
   - **Plan:** Önce **Geçmiş Kayıtlar** görünümünü (`history_ui.py`), ardından **Ayarlar** sekmesini (`settings_ui.py`) ayrı panellere ayırmak; arayüz görünürlüğünü düğme durumlarından okumak yerine doğrudan oturum durumundan yönetmek.

4. **Küçük dayanıklılık ve arayüz cilaları**
   - **`config.json` şema doğrulaması** ([`config.py`](ai_boardroom/config.py#L89)): Elle bozulmuş ayar değerleri (`rounds` tipi vb.) için güvenli varsayılan dönüşü eklemek.
   - **Hesap sorgu aralığı** ([`account_ui.py`](ai_boardroom/account_ui.py#L97)): `API Kullanımı / Bakiye` sekmesi açık kaldığında her 60 saniyede bir yapılan sorguyu seyrekleştirmek (ör. 5 dakika veya yalnızca sekme geçişi + elle yenileme).
   - **Zaman aşımı etiketi** ([`main.py`](ai_boardroom/main.py#L887)): Geniş token tavanlarında sürenin otomatik uzadığını yansıtacak şekilde *"Taban yanıt süresi"* açıklaması eklemek.
   - **Windows süreç kapanışı ve pipe doğrulaması** ([`api_transport.py`](ai_boardroom/api_transport.py#L152)): Windows’ta ani çocuk süreç kapanışı ve pipe hata durumlarını tekrarlı testlerle doğrulayıp gerekirse ek koruma koymak.

## İhtiyaç doğduğunda değerlendirilecek seçenekler (`v3.0+`)

5. **Yerel oturum arşivinde tam metin araması (`SQLite FTS5`)**
   - Oturum sayısı büyüdüğünde `Geçmiş Kayıtlar` ekranında konu, karar ve soru bazlı hızlı arama eklemek. *(Aktif oturum belleği kesin kimliklerle taşınmaya devam edecektir.)*

6. **macOS ve Linux canlı doğrulaması**
   - Kod yolları (`~/.yz_panel`) ve `spawn` süreç yapısı çoklu platformla uyumludur; macOS (Apple Silicon / Intel) ve Linux üzerinde canlı arayüz, ölçekleme ve PDF yazdırma doğrulaması yapılacaktır.

7. **İsteğe bağlı web / çoklu kullanıcı sürümü hazırlığı** ([`orchestrator.py`](ai_boardroom/orchestrator.py#L102))
   - Jüriye veya ekiplere kurulumsuz bağlantı sunulması gerekirse `DiscussionWorker` içindeki Qt (`QThread` / `pyqtSignal`) bağımlılığını olay geri çağırımlarına (callback) ayırıp aynı müzakere motorunu bir web arayüzüyle kullanmak.
