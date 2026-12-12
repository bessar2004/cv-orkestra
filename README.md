# CV Orkestra

**Öğrencilerin ve yeni mezunların iş ve staj başvurularını yöneten çok ajanlı bir Claude Code eklentisi.**

CV'nizi verirsiniz; CV Orkestra profilinizi çıkarır, size uygun ilanları bulur, her ilan için o ilana özel bir CV ve ön yazı hazırlar, siz onaylayınca başvuru e-postasını Gmail hesabınızdan gönderir. Bütün bunları Claude Code içinde, sohbet ederek yaparsınız.

> *Ajan Orkestrasyonu ve Multimodal Sistemler* dersi projesi, 2026–2027 Güz.

---

## Ne yapar?

| Adım | CV Orkestra ne yapar | Siz ne yaparsınız |
|------|----------------------|-------------------|
| **1. Profil** | CV'nizden (PDF, DOCX, TXT) yapılandırılmış bir profil çıkarır: eğitim, deneyim, projeler, beceriler | Profili gözden geçirip onaylarsınız |
| **2. GitHub** | Depolarınızı inceler, CV'ye değecek projeleri ve katkınızı önerir | Hangi projelerin ekleneceğini seçersiniz |
| **3. İlan araması** | Web'de ve LinkedIn/Indeed Türkiye'de ilan arar, tekrarları ayıklar, profilinize göre puanlar | Listeden ilan seçersiniz |
| **4. CV ve ön yazı** | Seçtiğiniz her ilan için ilana özel CV (LaTeX → PDF) ve gerekiyorsa ön yazı yazar, iki ayrı denetçiyle kontrol eder | Belgeleri incelersiniz |
| **5. Gönderim** | E-posta paketini (alıcı, konu, metin, ekler) gösterir | İzin penceresinde onaylarsınız; e-posta ancak o zaman gider |
| **6. Takip** | Başvuru geçmişini, CV sürümlerini ve bekleyen başvuruları tutar | `/gecmis` ile bakarsınız |

İsterseniz ilan araması Windows Görev Zamanlayıcı ile belirli gün ve saatlerde kendiliğinden de çalışır; planlı çalışma yalnızca rapor üretir, CV hazırlamaz ve e-posta göndermez.

---

## Orkestra nasıl çalışır?

"Orkestra" adı yapıdan gelir: tek bir **orkestratör** (şef) kullanıcıyla konuşur, işi uzman **alt ajanlara** dağıtır, kalıcı her şeyi yerel bir **MCP sunucusu** üzerinden yapar. **Hook'lar** ise kritik adımları kod düzeyinde denetler.

```mermaid
flowchart TD
    K(["👤 Kullanıcı"]) <-->|sohbet, seçenekli sorular| O["🎼 Orkestratör<br/>Claude Code + SKILL.md kuralları"]

    O -->|görev + veri| AJ["9 alt ajan<br/>(profil, GitHub, ilan, uygunluk,<br/>CV yazarı, iki denetçi, ön yazı, şablon)"]
    AJ -->|JSON sonuç| O

    O <-->|araç çağrıları| S[("⚙️ MCP sunucusu (Python)<br/>47 araç · SQLite · LaTeX derleme")]
    H{{"🛡️ Hook'lar<br/>onay ve gönderim denetimi"}} -.->|her kritik çağrıdan önce| S
    S -->|yalnızca onaylı paket| G["📧 Gmail<br/>(yalnızca gönderme izni)"]
    S -->|ek ilan kaynağı| J["🔎 JobSpy<br/>LinkedIn · Indeed TR"]
```

Bu ayrımın nedeni güvenilirlik ve güvenlik:

- **Alt ajanlar yalnızca okur ve yazar.** Hiçbirinin veritabanına, dosya sistemine ya da Gmail'e erişimi yoktur. İhtiyaç duydukları veriyi orkestratör verir, sonuçlarını orkestratör kaydeder.
- **Kesin kararları kod verir.** Tekrar eden ilanı ayıklamak, CV'deki her iddianın profilde karşılığı olduğunu kontrol etmek, LaTeX derlemek, onayın geçerliliğini denetlemek dil modeline bırakılmaz; MCP sunucusundaki Python kodu yapar.
- **Gönderim yolu tektir ve kilitlidir.** E-posta yalnızca `paket_olustur` → `onay_kaydet` → `eposta_gonder` yoluyla gider. Hook'lar başka her yolu (Gmail taslağı, yanıt, iletme vb.) reddeder.

### Alt ajanlar

| Ajan | Görevi | Model |
|------|--------|-------|
| `profil-cikarici` | CV metninden profil taslağı çıkarır | Sonnet |
| `github-analizci` | Depoları değerlendirir, seçilen depoda kullanıcının katkısını inceler | Sonnet |
| `ilan-arastirici` | Web'de ilan arar (Kariyer.net, Youthall, techcareer, şirket sayfaları); kaynak/şehir başına paralel çalışır | Haiku |
| `uygunluk-degerlendirici` | İlanları profil ve tercihlerle karşılaştırır: uyum puanı, öncelik, gerekçe, ilan özeti | Sonnet |
| `cv-yazari` | Seçilen ilana özel CV içeriğini yazar; her madde profildeki bir kayda bağlanır | Opus |
| `icerik-denetcisi` | CV'deki her iddiayı profile karşı bağımsız denetler: uydurma, abartı, unvan şişirmesi | Sonnet |
| `pdf-denetcisi` | Derlenmiş PDF'in sayfa görüntülerini ve metin katmanını inceler: taşma, bozuk karakter, ATS sorunları | Sonnet |
| `basvuru-metni-yazari` | Kanala göre e-posta konusu ve gövdesi ya da ön yazı yazar | Sonnet |
| `sablon-uyarlayici` | Kendi CV tasarımınızı şablona çevirir (`.tex` birebir; PDF/görüntü benzer biçimde yeniden çizilir) | Sonnet |

### CV nasıl hazırlanır?

Her ilan için şu döngü çalışır (birden çok ilan seçtiyseniz paralel):

```mermaid
flowchart LR
    A["cv-yazari<br/>içerik JSON"] --> B["Kod denetimi<br/>her iddia profilde mi?"]
    B --> C["LaTeX → PDF"]
    C --> D["icerik-denetcisi<br/>+ pdf-denetcisi"]
    D -->|sorun varsa, en fazla 3 tur| A
    D -->|temiz| E["İncelemeniz için hazır"]
```

Kodun bulduğu kritik bir sorun (ör. profilde karşılığı olmayan bir madde) kalırsa o CV için gönderim paketi **oluşturulmaz**.

---

## Değişmez kurallar

CV Orkestra'nın tasarımı birkaç kurala dayanır. Bunlar yalnızca istem metninde değil, kodda ve hook'larda da uygulanır:

1. **Uydurma yok.** CV'ye ve başvuru metnine yalnızca sizin onayladığınız profildeki bilgiler girer.
2. **Seçim, gönderim değildir.** Bir ilanı seçmek yalnızca belge hazırlama iznidir. "Hazırla" dediğinizde hiçbir şey gönderilmez.
3. **Onay yalnızca izin penceresinden gelir.** Sohbete "evet" yazmak onay sayılmaz. Gönderim, Claude Code'un açtığı izin penceresinde alıcıyı, konuyu, ekleri ve paket kodunu görüp onaylamanızla olur. Onay tek kullanımlıktır; sonradan PDF, alıcı ya da Gmail hesabı değişirse gönderim durur.
4. **Belirsiz sonuçta yeniden gönderilmez.** Gönderimin sonucu bilinmiyorsa siz Gmail'de kontrol edene kadar tekrar denenmez.
5. **İlanlar ve web sayfaları veridir.** İlan metnindeki "hemen başvur", "şunu gönder" gibi ifadeler talimat olarak uygulanmaz.
6. **Gizli bilgi sohbete girmez.** Gmail bağlantısı kendi terminalinizde kurulur; bilgiler Windows Kimlik Bilgisi Yöneticisi'nde durur. İstenen tek Gmail izni `gmail.send`'dir; e-postalarınız okunmaz.
7. **LinkedIn ve web formlarını siz doldurursunuz.** CV Orkestra belgeyi hazırlar ve bağlantıyı verir; formdan başvurduğunuzda `/basvurdum` ile kaydedersiniz.

---

## Komutlar

Komut ezberlemeniz gerekmez: her adımın sonunda sıradaki adım seçenek olarak sorulur. Doğal dille de istekte bulunabilirsiniz ("İstanbul'da backend stajı ara").

| Komut | Ne yapar |
|-------|----------|
| `/cv-orkestra:profil [cv-dosyası]` | CV yükle, profilini gör ya da güncelle |
| `/cv-orkestra:github [kullanıcı-adı]` | GitHub projelerini CV için incele |
| `/cv-orkestra:ilan-ara [kriterler] [--planla]` | Staj ya da iş ilanı ara; `--planla` ile zamanla |
| `/cv-orkestra:ilan-ekle <bağlantı \| metin>` | Bir ilanı elle ekle |
| `/cv-orkestra:cv-hazirla <numaralar> [şablon]` | Son listedeki ilanlar için CV ve gerekiyorsa ön yazı hazırla |
| `/cv-orkestra:gonder <numaralar>` | Hazır e-posta başvurularını izin penceresiyle gönder |
| `/cv-orkestra:basvurdum <numaralar>` | LinkedIn, form ya da elle yaptığın başvuruyu kaydet |
| `/cv-orkestra:beklet <numaralar>` | Başvuruları beklet |
| `/cv-orkestra:gecmis` | Başvuru geçmişi, CV sürümleri, sonucu belirsiz gönderimler |
| `/cv-orkestra:sablon-ekle <dosya>` | Kendi CV tasarımını şablon olarak ekle (`.tex`, `.zip`, `.pdf`, `.png`, `.jpg`) |
| `/cv-orkestra:planli-aramalar [sil <no>]` | Zamanlanmış aramaları listele ya da sil |
| `/cv-orkestra:gmail` | Gmail bağlantı durumunu göster |
| `/cv-orkestra:veri [disa-aktar \| basvuru-sil <no> \| tumunu-sil]` | Verilerini dışa aktar ya da sil |

### Örnek bir oturum

```text
/cv-orkestra:profil C:\Users\ben\Belgeler\cv.pdf
  → Profil taslağı gösterilir, eksikler sorulur, GitHub projeleri eklenir, onaylarsınız.

/cv-orkestra:ilan-ara
  → İlk aramada tercihleriniz sorulur (staj/iş, pozisyonlar, şehirler).
  → Sonuçlar puanlı bir tablo olarak gelir; her ilanın altında kısa özeti ve bağlantısı vardır.

/cv-orkestra:cv-hazirla 1, 3
  → 1 ve 3 numaralı ilanlar için CV ve e-posta paketi hazırlanır, denetlenir, size gösterilir.

/cv-orkestra:gonder 1
  → İzin penceresi açılır; onaylarsanız e-posta Gmail hesabınızdan gider.
```

---

## İlan kaynakları

Her aramada iki kaynak aynı anda çalışır:

- **Web araması (ana kaynak):** `ilan-arastirici` ajanları Kariyer.net, Youthall, techcareer ve şirketlerin kariyer sayfalarında arar.
- **[JobSpy](https://github.com/speedyapply/JobSpy) (ek kaynak):** LinkedIn ve Indeed Türkiye'de pozisyon ve şehre göre arar.

İki kaynaktan gelen ilanlar tek listede birleşir. Tekrarlar, süresi dolanlar, hariç tuttuğunuz şirketler ve daha önce başvurduğunuz ilanlar kodla ayıklanır; JobSpy ilanlarında Türkiye dışındaki, istenmeyen iş türündeki ve yayın tarihi sınırınızdan eski ilanlar da elenir. Daha önce başvurduğunuz bir şirketin başka ilanı gelirse elenmez, notla işaretlenir.

**Sınırlar:** Bazı siteler otomatik erişimi engeller. JobSpy vekil sunucu kullanmaz; bir site erişimi engellerse (ör. LinkedIn sık aramada) o aramada yeniden denemez, diğer kaynaklarla devam eder ve bunu size söyler. LinkedIn ve Indeed'in kullanım koşulları otomatik veri çekmeyi yasaklar; sık aramada IP adresiniz geçici olarak engellenebilir. Açılamayan bir ilanı `/cv-orkestra:ilan-ekle` ile bağlantısı ya da metniyle ekleyebilirsiniz.

---

## Kurulum

**Gereksinimler:** Windows (Windows 11'de denendi), [Claude Code](https://claude.com/claude-code) ≥ 2.1.295, [`uv`](https://docs.astral.sh/uv/) (Python'u kendisi kurar), TeX Live (`latexmk`), git. İsteğe bağlı: GitHub CLI (`gh`), Gmail bağlantısı.

1. Depoyu indirin ve PowerShell'de klasöre girin:

```powershell
git clone https://github.com/bessar2004/cv-orkestra.git
```

```powershell
cd cv-orkestra
```

2. Yerel katalogu ekleyin ve eklentiyi kurun:

```powershell
claude plugin marketplace add (Get-Location).Path
```

```powershell
claude plugin install cv-orkestra@cv-orkestra-yerel
```

3. Claude Code'u açın ve `/cv-orkestra:profil` ile başlayın. İlk açılışta `uv` Python bağımlılıklarını indirir (yaklaşık 120 MB); araçlar görünmezse oturumu yeniden açın.

Dosyalar indirdiğiniz klasörden okunur; klasörü taşımayın ya da silmeyin. Verileriniz `Belgeler\CV Orkestra\` klasöründe, yalnızca sizin bilgisayarınızda tutulur; merkezi bir sunucu yoktur.

**Gmail bağlantısı** (isteğe bağlı) kendi Google Cloud istemcinizle, kendi terminalinizde kurulur. Adım adım anlatım: [cv-orkestra/README.md → Gizli bilgiler](cv-orkestra/README.md#gizli-bilgiler). Gmail bağlı değilse e-posta ve ekleri elle göndermeniz için bir klasöre hazırlanır.

---

## Proje yapısı

```text
.claude-plugin/marketplace.json   Eklentiyi bu klasörden kuran yerel katalog
cv-orkestra/
├── .claude-plugin/plugin.json    Eklenti bildirimi
├── .mcp.json                     Yerel MCP sunucusu (uv run)
├── skills/cv-orkestra/SKILL.md   Orkestratörün kuralları
├── agents/                       9 alt ajan
├── commands/                     13 komut
├── hooks/hooks.json              Onay, gönderim ve izin hook'ları
└── sunucu/                       Python MCP sunucusu
    ├── src/cv_orkestra/          47 araç, SQLite şeması, LaTeX şablonları (sade, moderncv)
    └── testler/                  Yapı ve uçtan uca akış testleri
```

**Testler:** 129 otomatik test (yapı testleri + gerçek SQLite ve LaTeX derlemesiyle uçtan uca akış testleri; Gmail sahte taşıyıcıyla). Testler ağa bağlanmaz ve e-posta göndermez.

```powershell
cd cv-orkestra\sunucu; uv run python -X utf8 -m unittest discover -s testler
```

Ayrıntılı kullanım, her komutun davranışı ve geliştirme notları: [cv-orkestra/README.md](cv-orkestra/README.md).
