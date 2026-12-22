from .negotiation import META_BLOCK_MARKER
from .plan_options import DETAIL_PROFILES, PLAN_REVIEW_MARKER, plan_rules

FLOW_REVIEW = (
    "Kritik akışı baştan sona yürüt. Her adımda eylemi, sistemin veya sorumlunun tepkisini, "
    "değişen veriyi ve sonraki durumu belirle. Uygunsa tekrar veya eşzamanlı girişleri, "
    "kilitlemeyi, yeniden başlatmayı ve hata veya erişim sorunu sonrası devamı ele al. "
    "Geri alınabilir eksik ayrıntı için tek makul seçim yap ve 'Varsayım:' diye belirt. "
    "Kapsamı, maliyeti veya veri kullanımını değiştiren kararı kullanıcıya bırak. "
)


def build_turn_prompts(
    *,
    project,
    persona,
    discussion_options,
    plan_detail,
    current_round,
    total_rounds,
    extension,
    user_context,
    open_issues_str,
    decisions_str,
    decision_updates,
    decision_reviews,
    common_record,
    round_str,
    negotiation,
    unanswered_questions,
    handoff_previous_model=None,
    meta_only_retry=False,
):
    name = persona["name"]
    role = persona["role"]
    focused = bool(extension and extension["kind"] == "focused")
    contribution = ("Ek turun sorusuna odaklan ve yanıt için gerekli ayrıntıyı ver."
                    if focused else DETAIL_PROFILES[plan_detail]["contribution"])

    sys_prompt = (
        "Uygulama planını tartışan bir uzmansın.\n"
        f"Adın: {name}\n"
        f"Rolün ve Bakış Açın: {role}\n"
        f"Konu/Proje: {project}\n"
        f"Oturum çerçevesi: {plan_rules(discussion_options)}\n"
        f"{contribution} Kullanıcı madde sınırı koymadıysa gerekli sayıda madde kullan. "
        "Gerekiyorsa kısa başlıklarla düzenle. Selamlama ve kapanış yazma. "
        "Önce kullanıcının açık sorusuna doğrudan yanıt ver ve son notundaki isteği ele al. "
        "Soruyu gerçekten yanıtladıysan aynı Q kimliğiyle YANIT kaydı yaz. "
        "Her maddede yeni öneri, gerekçe, yanıt veya riskten birini kısa yaz. "
        "Teslim edilecek çıktı, gerekli girdi, adım sırası veya sonucun nasıl doğrulanacağı konusunda en önemli boşluğu kapat. "
        "Teslimatı belirleyen somut araç, teknoloji, veri, materyal veya kabul kuralını kısa bir KARAR kaydına da yaz. "
        f"{FLOW_REVIEW} Kendi rolün açısından bulduğun boşluğu ve çözümünü yaz. "
        "Açık soruları yanıtla ve görüşlere isimle karşılık ver. "
        "Önceki görüşleri ve özet tablolarını tekrarlama. Teknik katkıyı yeni karar, somut risk veya değişiklikle sınırla. "
        "Görüşünü değiştirdiysen eski görüşü ve değişikliğin nedenini belirt. Çözülmüş konuları yeniden açma; "
        "iptal edilen önerileri tekrar sunma. Kullanıcının kapsam ve uzunluk sınırlarına uy.\n"
        f"Önce görüşünü eksiksiz yaz, sonra tek başına bir satıra {META_BLOCK_MARKER} koy. "
        f"KARAR, GÖRÜŞ, DESTEK, YANIT ve diğer kayıt etiketlerini yalnızca {META_BLOCK_MARKER} altına yaz. "
        "Takip satırlarından sonra görüş metni veya kod ekleme. "
        "En az bir GÖRÜŞ kaydı yaz. İlgili her kaydı ayrı ve kısa bir satıra koy. "
        "Referans verirken yalnızca bağlamdaki gerçek D, I, Q, O ve U kimliklerini kullan. Kimlik uydurma. "
        "SORU kaydını başka bir katılımcıya yönelt ve adını bağlamdaki gibi yaz.\n"
        "AÇIK: çözülmemiş konu\nÇÖZÜLDÜ: I1\nKARAR: somut öneri (uzlaşı anlamına gelmez)\nİPTAL: D1 | önerini geri çekme gerekçen\n"
        "GÜNCELLE: D1 | kendi önerinin yerine geçecek somut öneri | değişiklik gerekçesi\n"
        "YENİDEN_AÇ: D1 | M8 | sonraki kullanıcı isteğinin öneriyle nerede çeliştiği\n"
        "SORU: Katılımcı adı | soru\nYANIT: Q1 | somut cevap\n"
        "Her soru için ayrı bir YANIT satırı yaz.\n"
        "Kurula yöneltilen soruda başka rolün yanıtına ekleyebileceğin yeni bir görüş varsa aynı Q kimliğine yanıt ver. "
        "Kendi kayıtlı yanıtını tekrarlama.\n"
        "GÖRÜŞ: varsa aynı I veya D kimliği, yoksa sabit konu başlığı | şu anki görüşün | gerekçe\n"
        "İTİRAZ: D1 | gerekçe\nİTİRAZ_ÇÖZÜLDÜ: O1 | kendi itirazının çözülme gerekçesi\n"
        "DESTEK: D1 | gerekçe\nKARŞI: D1 | gerekçe\n"
        "MÜDAHALE_YANITI: U1 | kullanıcının itirazına somut yanıt\n"
        "Yalnızca kendi önerini güncelle veya iptal et. Başka bir rolün önerisine karşıysan KARŞI veya İTİRAZ yaz. "
        "Daha yeni bir kullanıcı isteği önceki bir öneriyle çelişirse YENİDEN_AÇ kaydında gerçek kullanıcı kaydının "
        "M, Q, U veya E kimliğini kullan. Birleştirilmiş öneride hangi kısmın etkilendiğini belirt; bağımsız kararları ayrı yaz. "
        "Aynı öneri için tek bir tutum yaz. Karşı görüşün yoksa KARŞI satırı ekleme. "
        "Kullanıcı itirazını ele aldığında görünür yanıtta neyi değiştirdiğini veya koruduğunu açıkla. "
        "Sana veya kurula yöneltilen soruları yanıtla ve kendi itirazlarını kapat. "
        + ("" if focused else "Son tam kurul turunda önerilere, kendininkiler de dahil, açık destek veya karşı görüş bildir.")
    )

    user_priority = ""
    if unanswered_questions:
        user_priority = ("Önce yanıtlanacak kullanıcı soruları: "
                         + ", ".join(sorted(unanswered_questions)) + ".\n")

    phase = ("Odaklı ek değerlendirme; yalnızca seçilen göreve yanıt ver" if focused else
             "İlk ve son değerlendirme" if total_rounds == 1 else
             "Son değerlendirme; önerilere açık destek/karşı görüş bildir" if current_round == total_rounds else
             "İlk görüşleri sun ve sorular yönelt" if current_round == 1 else
             "Diğer görüşleri sorgula, soruları yanıtla ve itirazları değerlendir")
    user_section = f"\n{user_context}\n\n" if user_context else ""
    update_section = f"Yerini başka öneriye bırakanlar:\n{decision_updates}\n\n" if decision_updates else ""
    review_section = f"Yeniden incelenecek öneriler:\n{decision_reviews}\n\n" if decision_reviews else ""
    prompt = (
        f"Tur {current_round}/{total_rounds}; görev: {phase}.\n"
        f"{user_priority}"
        f"{user_section}"
        f"Açık konular:\n{open_issues_str}\n\n"
        f"Şu ana kadar kaydedilen öneriler (ortak karar değildir):\n{decisions_str}\n\n"
        f"{update_section}{review_section}"
        f"Önceki turun ortak kaydı:\n{common_record}\n\n"
        f"Bu turda ({current_round}. tur) şu ana kadar konuşulanlar:\n{round_str}\n\n"
        f"Müzakere belleği:\n{negotiation}\n\n"
        f"Lütfen {current_round}. tur için görüşünü belirt."
    )
    if extension:
        if extension["instruction"]:
            prompt += f"\nKullanıcının ek tur isteği: {extension['instruction']}"
        if focused:
            prompt += "\nBu görüş yalnızca senin rolüne aittir. Değişen öneriyi veya açtığın itirazı kayda geçir."

    if handoff_previous_model is not None:
        prompt += (f"\nKullanıcı bu turda {name} rolünü önceki model {handoff_previous_model} yerine sana devretmeyi seçti. "
                   "Ortak kayıttaki bu rolün önceki önerisini ve bu turdaki yeni yanıtları değerlendir. "
                   "Önceki öneriyi koruduğunu, değiştirdiğini veya reddettiğini ve nedenini açıkça belirt. "
                   "Önceki modelin cevabını kendi eski görüşün gibi anlatma.")
    if meta_only_retry:
        prompt += ("\nÖnce görüşünü ve gerekçeni en az iki doğal cümleyle yaz. "
                   "Kullanıcının sorusu varsa açıkça yanıtla. Takip satırlarını bu düz metinden sonra ekle.")
    return sys_prompt, prompt


def build_summary_prompt(
    *,
    discussion_options,
    plan_detail,
    plan_format_note,
    user_context,
    working_evidence,
    requirements,
    has_warnings,
    records_json,
):
    detail = DETAIL_PROFILES[plan_detail]
    plan_format = (
        "İşi devralacak kişi veya yapay zekâya doğrudan verilecek, kendi başına anlaşılır bir görev yaz. "
        "Emir kipi kullan ve fiili cümlenin sonunda yaz. Örnek cümle: 'Tek dosyalı bir yapı kullanın.' "
        "Uygulanacak seçimi açıkça belirt. Genel gerekçe, sohbet veya seçenek dökümü yazma. "
        "Teslim edilecek somut çıktıyı, hedefini ve mutlaka uyulacak kısıtları başta belirt. "
        "Yalnızca gerekli başlangıç girdilerini ve önkoşulları yaz. "
        "Kullanılacak teknoloji, araç, malzeme veya çalışma yöntemini konuya göre adlandır. "
        "Bir yazılım işi için gereken teknoloji yığınını, temel dosya veya modülleri ve gerekiyorsa veri yapısını belirt. "
        "Kullanıcının seçtiği teknolojilere ve varsa mevcut projeye uyumlu tek bir yapı seç. "
        "İlk sürüme dahil edilmeyecek özellikleri ve bağımlılıkları açıkça kapsam dışı bırak. "
        "Adımları bağımlılık sırasına koy. Her adımda yapılacak eylemi, gerekli girdiyi ve ortaya çıkacak çıktıyı belirt. "
        "Sorumlu kişi veya rolü yalnızca iş devrini etkilediğinde belirt. "
        "Konu etkileşimli bir yazılımsa ekrandaki öğeleri, örnek veriyi, işlem sırasını, başarılı ve başarısız işlem tepkilerini ve bitişi tarif et. "
        f"{FLOW_REVIEW} Tartışmada kalan boşlukları da teslimden önce gider. "
        "Karmaşık teknik işlerde gerekli mimariyi, bileşenlerin veri akışını, hata ve yeniden deneme davranışını "
        "ve kritik bağımlılıkları adımların içinde tanımla. "
        "Çevrimdışı çalışma isteniyorsa bağlantı kapalıyken temel akışın tamamlanmasını doğrulat. "
        "Konu ders, etkinlik, belge veya iş süreciyse teslim edilecek materyali, işlemin sırasını ve işin bitiş koşulunu konuya göre tarif et. "
        "Kabul kontrolünü belirli bir girdi veya durum, uygulanacak kontrol ve gözlemlenebilir beklenen sonuçla yaz. "
        "Kritik kısıtın uygulamada hangi adımda ve nasıl denetleneceğini, kısıt ihlalinde ne olacağını ve "
        "bunu sınayan olumsuz kabul senaryosunu belirt. Yapay zekâ kullanılıyorsa rolünü, girdisini ve "
        "çıktının hangi kurallarla kabul veya reddedileceğini açıkça yaz. "
        "Zorunlu veri veya izin eksikse gereken hazırlık adımını yaz ve hangi işin buna bağlı olduğunu açıkla. "
        "Özel biçim istenmediyse bölüm başlıklarını ayrı satırlarda aynen şu adlarla yaz:\n"
        "## Kullan\n## Yap\n## Yapma\n## Doğrula\n"
        "Yalnızca Yap bölümünde gerçek uygulama adımlarını numaralandır. Doğrulamaya ayrı adım numarası verme. "
        f"Ayrıntı düzeyi: {detail['plan']} "
        "Kullanıcı adım sayısı belirtmediyse işi tamamlamak için gerekli sayıda adım ve alt adım kullan. "
        "Kullanıcının adım ve risk sınırlarına öncelik ver. Kullanıcı risk istediyse istenen sayıda somut risk yaz. "
        "Her zorunlu şartı bir adım veya kabul kontrolüyle karşıla. İlk hedefi, kullanım ortamını veya kapsamı değiştiren "
        "bir seçim onaylanmadıysa görevde Kullanıcı kararı bekliyor diye belirt.\n"
    )
    if plan_format_note:
        plan_format += ("Kullanıcının biçim ve uzunluk isteğini varsayılan sunuma göre önceliklendir. "
                        "Seçilen biçimde araç, uygulama, kapsam dışı işler ve kabul ölçütlerini koru. "
                        f"Biçim notu: {plan_format_note}\n")
    return (
        "Görünür çıktıya doğrudan uygulama göreviyle başla. "
        "Başına 'Kullanıcıya gösterilecek uygulama görevi:' gibi bir giriş etiketi yazma. "
        "Planı orijinal kullanıcı isteğindeki kapsam ve kısıtlara göre yaz. "
        "Son kurul ve odaklı ek değerlendirme kayıtlarından teslimi etkileyen tercihleri kullan. "
        "Açık kullanıcı kararlarında en güncel talimatı esas al. Soruyu veya olasılık olarak söylenen seçeneği "
        "kesin kullanıcı kararı sayma. Yeniden incelenecek öneriyi kesinleşmiş gibi kullanma; yalnızca etkilenen kısmı "
        "yeniden ele al ve çözülemeyen önemli tercihi kullanıcı kararına bırak. "
        "Üzerinde uzlaşılmamış bir tercih kullanıyorsan varsayım olduğunu belirt. "
        "İptal gerekçesini ve ilişkili aktif önerileri birlikte değerlendir. İptal yalnızca ilgili öneri kimliğini kapsar. "
        "İptal edilen öneriyi uygulama adımı yapma. Bir teknoloji başka aktif öneride yer alıyorsa o teknolojiyi iptal edilmiş sayma. "
        "Temel teknoloji seçimini kullanıcı isteğine ve aktif önerilere dayandır. Bunlar temel bir seçimi belirlemiyorsa kullanıcı kararı olarak belirt. "
        "Açık bir itiraz işi engelliyorsa insan kararını kısaca belirt. "
        "Açık kullanıcı sorusu uygulamayı etkiliyorsa onu gereken önkoşul ya da açık karar olarak belirt. "
        "Yapılacak işi tamamlanmış veya kabul kontrolünü başarıyla geçmiş gibi anlatma. "
        "Raporun başlığını, sistem doğrulamasını, karar kimliklerini, tartışma özetini ve genel kapanışı görev metnine ekleme.\n\n"
        f"{plan_format}"
        f"Oturum çerçevesi: {plan_rules(discussion_options)}\n"
        f"{user_context}\n\nGüncel çalışma durumu ve doğrulama:\n{working_evidence}"
        + ("\n\nTeknik takip uyarıları var. Yalnızca kayıtla doğrulanan desteği ortak karar say." if has_warnings else "")
        + (f"\n\nGörünür görevin sonuna ayrı bir satırda {PLAN_REVIEW_MARKER} yaz. Ardından şu kimliklerin her biri için "
           f"tek KAPSAM satırı ekle: {', '.join(requirements)}. "
           "KAPSAM: K0 | KARSILANDI | Yap #3 | ilgili adımın içinden aynen alınmış kısa ve somut alıntı biçimini kullan. "
           "Konum olarak Giriş, Kullan, Yap, Yap #N, Yapma veya Doğrula yaz. Özel biçimde uygun bölüm yoksa Metin yaz. "
           "Kullanıcı kararı gerekiyorsa KAPSAM: K0 | ACIK | kullanıcının vermesi gereken kararı yaz. "
           "Planda gerçekleştirilmemiş istek için KAPSAM: K0 | EKSIK | eksik kalan somut karşılığı yaz. "
           "Yalnızca yeni şart getirmeyen bir Not veya örnek niteliğindeki Madde için BILGI ve nedenini yaz. "
           "Biçim isteği yalnızca görünür görevi değiştirir. KAPSAM satırlarına sohbet metni ekleme.")
        + (f"\n\nEk müzakere kayıtları: {records_json}" if records_json != "{}" else "")
    )
