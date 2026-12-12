# CV Orkestra (v0.1.0)

Öğrencilerin ve yeni mezunların iş ve staj başvurularını yöneten çok ajanlı Claude Code eklentisi: profil çıkarma, GitHub analizi, ilan araştırması, ilana özel CV ve ön yazı, kullanıcının izin penceresinde onayladığı e-posta gönderimi.

> **Durum:** 42 aracın tamamı uygulandı ve otomatik testlerle sınandı. Gerçek bir Gmail hesabı bağlandı; kullanıcının kendi adresine PDF ekli ilk gerçek gönderim, izin penceresi onayıyla başarılı oldu (bkz. `../tasarim/03-teknik-secimler.md` §6 C22). E-posta yalnızca kullanıcının Claude Code izin penceresinde onayladığı paket için, `paket_olustur` → `onay_kaydet` → `eposta_gonder` yoluyla gönderilir. Gmail bağlı değilse gönderilmez; e-posta ve ekler elle gönderim için bir klasöre hazırlanır, o onay bir daha kullanılamaz.

## Nasıl çalışır

Her adımın sonunda sıradaki adım seçenek olarak sorulur ("İlan ara", "Şimdilik dur" gibi); komut hatırlamanız gerekmez. Özet noktalarında (profil onayı, arama kriterleri, hazırlanan belgeler) bir şeyi değiştirmek isterseniz yalnızca o soru yeniden sorulur. Gönderim hiçbir zaman seçenek olmaz: göndermek istediğinizi siz yazarsınız, onayı izin penceresi verir.

1. `/cv-orkestra:profil` — CV'den (docx/pdf/txt) profil taslağı çıkarılır; kullanıcı onaylayınca profil sürümü oluşur. CV'deki her iddia onaylı profildeki bir kayda dayanmak zorundadır. CV'de GitHub hesabınız varsa (ya da kullanıcı adınızı verirseniz) depolarınız aynı akışta incelenir; seçtiğiniz projeler taslağa eklenir ve profil tek seferde onaylanır. Beceri kategorileri, ülke (şehirden) ve adınızın yazımı ayrıca sorulmaz; önerilir, onayda düzeltebilirsiniz. CV'nizi yeniden yüklerseniz daha önce verdiğiniz yanıtlar (proje türü, İngilizce karşılıklar, GitHub'dan eklenen projeler) korunur, yeniden sorulmaz; yalnızca yeni CV'de olmayan kayıtların profilde kalıp kalmayacağı sorulur. Aynı CV'yi yeniden yüklerseniz "Profilde değişiklik yok" denir; onay istenmez, profil sürümü değişmez.
2. `/cv-orkestra:ilan-ara` — ilk aramada arama tercihleriniz tek pencerede sorulur ve kaydedilir: staj mı iş mi, hangi pozisyonlar, hangi şehirler, hangi çalışma biçimi. Sonraki aramalarda kullanılacak kriterler (iş türü dahil) gösterilir ve onayınız istenir. İş türünü ve pozisyonu komutta açıkça yazdıysanız (`/cv-orkestra:ilan-ara İzmir backend stajı`) onay sorulmaz, kriterler gösterilip arama başlar. Sonra ilanlar iki kaynaktan aynı anda aranır: ilan araştırma ajanları web'de (Kariyer.net, Youthall, techcareer, şirket kariyer sayfaları) ve ek kaynak olarak [JobSpy](https://github.com/speedyapply/JobSpy) ile LinkedIn ve Indeed Türkiye'de (`jobspy_ara`, C68). JobSpy vekil sunucu kullanmaz ve bir site erişimi engellerse o aramada yeniden denemez; LinkedIn ve Indeed'in kullanım koşulları otomatik veri çekmeyi yasaklar, sık aramada IP geçici olarak engellenebilir. Açılamayan ilanı bağlantısı ya da metniyle `/cv-orkestra:ilan-ekle` ile ekleyebilirsiniz. Tekrarlar ve süresi dolanlar kodla ayıklanır, uygunluk puanlanır ve numaralı rapor gösterilir. CV hazırlanacak ilanları listeden seçersiniz: en yüksek puanlı dört ilan seçenek olarak gelir, diğerlerinin numarasını yazabilirsiniz. İsteğe bağlı olarak Windows Görev Zamanlayıcı ile planlı arama kurulur (planlı çalışma yalnızca rapor üretir).
3. `/cv-orkestra:cv-hazirla 1, 3` — son gösterilen listedeki ilanlar için CV hazırlanır: içerik JSON → LaTeX → PDF, ardından kod denetimi ve iki denetçi ajan. Başvuru kanalı e-postaysa gönderim paketi bu adımda oluşturulur; kritik sorunu kalan CV için paket oluşturulmaz. CV'ler tek sayfa hedefiyle yazılır; iki sayfaya taşarsa yazar, son sayfadaki satır sayısı kadar kısaltır. E-posta imzanız kayıtlı değilse profildeki ad soyad ve telefondan oluşturulur ve incelemede gösterilir.
4. `/cv-orkestra:gonder` — hazırlanan e-posta paketi gösterilir ve onaya sunulur; izin penceresinde alıcı, konu, ekler ve paket kodu gösterilir. Paket aynı sohbette `/cv-hazirla` sonunda gösterildiyse ve değişmediyse tek satırla hatırlatılır. Onay tek kullanımlıktır; onaydan sonra PDF, alıcı ya da Gmail hesabı değişirse gönderim durur. Sonucu bilinmeyen gönderim otomatik yeniden denenmez.

**Kendi CV tasarımı:** `/profil` profili CV'nin içeriğinden çıkarır; tasarımı kendiliğinden kopyalamaz, size sorar. CV'niz PDF ya da DOCX ise profil onaylandıktan sonra "Bu CV'nin tasarımını şablon olarak da ekleyeyim mi?" sorusu gelir. Evet derseniz aynı dosya şablon ekleme akışına girer: tasarım PDF'ten benzer biçimde yeniden çizilir (birebir değil; DOCX önce PDF olarak kaydedilir), önizlemeyle birlikte tek soruda kaydetmek ve varsayılan yapmak isteyip istemediğiniz sorulur. Beğendiğiniz başka bir tasarım varsa "Başka bir tasarım ekleyeceğim"i seçip o dosyayı verebilirsiniz. Hayır derseniz CV'ler varsayılan şablonla hazırlanır. Şablon eklemeyi istediğiniz zaman `/cv-orkestra:sablon-ekle` ile de başlatabilirsiniz: `.tex`/`.zip` birebir uyarlanır, PDF ya da görüntü yeniden çizilir. `/cv-hazirla`'ya şablon adı vermezseniz ilk CV'den önce hangi şablonun kullanılacağı söylenir ve başka birini isteyip istemediğiniz sorulur. Bu soru bir kez sorulur: yanıtınız kaydedilir ve sonraki hazırlıklarda yalnızca kullanılan şablon söylenir (tasarım sorusu ve şablon kaydetme yanıtı da kararı kaydeder). Varsayılan yapmadığınız kendi şablonunuz varsa ilk hazırlıkta onu mu varsayılanı mı kullanacağınız bir kez sorulur; yanıtınız hatırlanır, aynı şablon için yeniden sorulmaz. Bu karar yeni yüklediğiniz CV'nin tasarım sorusunu susturmaz; varsayılan şablon sizin kendi şablonunuz değilse her PDF/DOCX CV yüklemesinde sorulur; komutta da seçebilirsiniz: `/cv-orkestra:cv-hazirla <numara> <şablon>`.

Tasarım belgeleri: `../tasarim/01-ajan-mimarisi-ve-akis.md`, `02-veri-modeli.md`, `03-teknik-secimler.md`, `04-gmail-mcp-gecis-raporu.md`.

## Yapı

| Yol | İçerik |
|-----|--------|
| `.claude-plugin/plugin.json` | Eklenti bildirimi |
| `.mcp.json` | Yerel `cv-orkestra` MCP sunucusu (`uv run`) |
| `hooks/hooks.json` | Onay, gönderim, deneme gönderimi (C51) ve Gmail koruma hook'ları (`onFailure: block`); ilan araştırıcısının web araması ve ilan sayfası okumasına izin veren `web-okuma` hook'u (C40); güvenli eklenti araçlarına izin veren `eklenti-araclari` hook'u (C41: silme, Görev Zamanlayıcı ve gönderim yine sorulur; profil onayı C60'tan beri yalnızca seçenekli soruyla alınır) |
| `agents/` | 9 alt ajan; yalnızca okuma araçları, MCP aracı yok |
| `skills/cv-orkestra/SKILL.md` | Orkestratör kuralları |
| `commands/` | 13 komut (`/profil`, `/ilan-ara`, `/cv-hazirla`, `/gonder` …) |
| `sunucu/` | Python paketi: `cv-orkestra-sunucu`, `cvo-hook`, `cv-orkestra-kurulum` |
| `sunucu/src/cv_orkestra/sablonlar/` | Hazır şablonlar: `sade` (özgün, tek sütun, ATS dostu) ve `moderncv` |

Kullanıcı verisi `Belgeler\CV Orkestra\` altında tutulur (SQLite veritabanı, profil, başvuru klasörleri, raporlar). Testlerde ve denemelerde `CV_ORKESTRA_VERI` ortam değişkeniyle başka bir klasör seçilebilir.

## Kurulum

Eklentide sabit bir dosya yolu yoktur: proje istenen klasöre indirilebilir. Veri her kullanıcının kendi `Belgeler\CV Orkestra\` klasörüne yazılır.

1. Aşağıdaki gereksinimleri kurun.
2. Depoyu indirin (`git clone` ya da GitHub'dan ZIP) ve PowerShell'de indirdiğiniz klasöre girin. Bu klasördeki `.claude-plugin/marketplace.json`, eklentiyi o klasörden kuran yerel bir katalogdur.
3. Katalogu ekleyin ve eklentiyi kurun:

```powershell
claude plugin marketplace add (Get-Location).Path
```

```powershell
claude plugin install cv-orkestra@cv-orkestra-yerel
```

Eklenti kullanıcı kapsamında kurulur ve her Claude Code oturumunda `/cv-orkestra:profil`, `/cv-orkestra:ilan-ara` gibi komutlarla kullanılır. Dosyalar indirdiğiniz klasörden okunduğu için klasörü taşımayın ya da silmeyin; koddaki değişiklikler yeni oturumda geçerli olur. İlk oturumda `uv` bağımlılıkları indirir (JobSpy ve pandas dahil yaklaşık 120 MB); araçlar görünmezse oturumu yeniden açın. Kaldırmak için:

```powershell
claude plugin uninstall cv-orkestra@cv-orkestra-yerel
```

## Gereksinimler

- Windows (Windows 11'de denendi; planlı arama Windows Görev Zamanlayıcı'yı, Gmail bilgileri Windows Kimlik Bilgisi Yöneticisi'ni kullanır)
- Claude Code ≥ 2.1.295
- `uv`: Python 3.12'yi ve Python bağımlılıklarını kendisi kurar (eklentinin veri klasöründeki sanal ortama, `${CLAUDE_PLUGIN_DATA}/venv`)
- TeX Live (`latexmk`); kullanıcı şablonları ek paketler isteyebildiği için tam kurulum önerilir. MiKTeX denenmedi.
- git (`/github` ile depo incelemek için)
- İsteğe bağlı: GitHub CLI (`gh`); yoksa GitHub'ın açık API'si kullanılır
- İsteğe bağlı: Gmail bağlantısı (aşağıda). Bağlı değilse e-posta ve ekleri elle gönderim için bir klasöre hazırlanır.

## Geliştirme

```powershell
claude plugin validate --strict .\cv-orkestra
```

```powershell
cd cv-orkestra\sunucu; uv run python -X utf8 -m unittest discover -s testler -v
```

- `testler/test_iskelet.py`: yapı testleri (şema ↔ tasarım belgesi, araç kaydı ↔ tasarım tablosu, hook eşleştiricileri ve kararları, komut ve skill metinlerindeki araç adları, tasarım/şablon ve arama kriteri soruları, yanıtlanan soruların yeniden sorulmaması). Yalnızca standart kütüphane gerekir.
- `testler/test_akis.py`: uçtan uca akış. Geçici veri klasörü, gerçek SQLite ve LaTeX derlemesi, **sahte** Gmail taşıyıcısı kullanır. Profil onayı, CV yeniden yüklenince önceki yanıtların taşınması, ilan ayıklama, numaralı seçim, CV ve kritik sorun engeli, onay nonce'u, PDF ya da hesap değişince gönderimin durması, belirsiz sonuç, açılış kurtarması (başka pencerede süren gönderime dokunmadan), eşzamanlı gönderimde tek dış çağrı, Gmail sonradan bağlanınca paketin yeniden kurulması, açılamayan ilanın atlanması, ilan ve paketin yeni oturumda araçla bulunması, eşzamanlı denetim kaydında kritik bulgunun korunması, imzanın bir kez eklenmesi, uyum puanının doğrulanması, şablon güvenliği, planlama (yarıda kalan planlı aramanın silinmesi dahil) ve veri silmeyi sınar. TeX Live ve Python bağımlılıkları yoksa atlanır.

Testler ağa bağlanmaz, e-posta göndermez, Görev Zamanlayıcı'ya dokunmaz ve kullanıcının Belgeler klasörüne yazmaz. Tek istisna, varsayılan olarak atlanan gerçek Görev Zamanlayıcı testidir. Bu test `CVO_GERCEK_ZAMANLAYICI=1` tanımlıyken çalışır, `\CVO Test\` klasörüne görev kurar ve hemen siler.

## Gizli bilgiler

Gmail OAuth istemci sırrı ve belirteçler sohbete, veri klasörüne ya da eklenti klasörüne yazılmaz. Kurulum kullanıcının kendi terminalinde yapılır; bilgiler Windows Kimlik Bilgisi Yöneticisi'nde tutulur. Her kullanıcı kendi Google Cloud istemcisini kurar; e-postalar kendi Gmail hesabından gider. Kişisel Gmail hesabıyla denendi; okul ya da kurum (Google Workspace) hesaplarında yönetici bu kurulumu engelleyebilir.

1. Google hesabında 2 adımlı doğrulama açık olmalı (Google Cloud konsolu 22 Aralık 2025'ten beri bunu zorunlu tutuyor). "Free Trial" teklifine gerek yok.
2. Kişisel kurulum sayfasını açın: <https://console.cloud.google.com/auth/overview/personal?apis=ws,wsmcp,tasksmcp&clientType=desktop&isAgent=true>. Application type **Desktop app** olsun ve **Use this client for an AI-powered agent** kutusu işaretli olsun.
3. İstemci sırrı yalnızca oluşturma penceresinde bir kez gösterilir. Pencereyi kapatmadan komutu çalıştırın. Sırrı sohbete yazmayın ve sırrın göründüğü ekran görüntüsünü paylaşmayın.

İndirdiğiniz proje klasöründe:

```powershell
cd cv-orkestra\sunucu; uv run cv-orkestra-kurulum gmail
```

Client ID ve sırrı yalnızca terminal ilgili satırda (`…(Client ID):`, `…(Client secret):`) beklerken yapıştırın. Sır alanında Ctrl+V çalışmayabilir; sağ tık ya da Ctrl+Shift+V kullanın. Komut hatalı yapıştırmayı Google'a göndermeden yakalar. Tarayıcıdaki izin ekranında **e-posta gönderme** kutusunu işaretleyin. Uç nokta `https://gmailmcp.googleapis.com/mcp/v1`'dir; `/mcp/v1self` gönderme aracını sunmuyor.

İstenen tek Gmail izni `gmail.send`'dir (okuma izni yok). Bağlantıyı kaldırmak için `cv-orkestra-kurulum gmail --kaldir`, durumu görmek için `cv-orkestra-kurulum durum` kullanılır.
