---
description: GitHub projelerini CV için incele (K2)
argument-hint: "[github-kullanici-adi]"
---

CV Orkestra skill'indeki kurallara uy.

Kullanıcı GitHub analizi istiyor: $ARGUMENTS

**Profil akışının içinden (C61):** `/cv-orkestra:profil` bir CV taslağı onay beklerken bu akışı başlattıysa "zaten profilde" listesini ve GitHub bağlantısını onaylı profilden değil o taslaktan al; 4. adımda eklemeleri o taslağın kopyasına işle ve `profil_taslak_kaydet` ile kaydet; ayrı onay sorma ve `github_analiz_kaydet`'i çağırma: ikisini de profil akışı tek K1'de yapar. Eklemeleri göstermeyi atlama: profil akışının K1 adımı onları `gosterilecek_degisiklikler`'den onay sorusundan önce gösterir (C66). Kullanıcı `/cv-orkestra:github`'ı kendisi çalıştırdıysa aşağıdaki adımlar olduğu gibi geçerlidir (kendi onayıyla).

1. Önce `profil_oku`: onaylı projelerden `github` bağlantısı olanları (depo adı + proje kimliği) çıkar. Sonra `github_depolari_listele` ile depoları al ve `github-analizci` (Mod 1) ile önerileri hazırla; ajana bu "zaten profilde" listesini de ver. Numaralı listeyi göster; profilde olan depoları "zaten profilde" etiketiyle ayrı göster, yeniden önerme.
   - Kullanıcı profilde olan bir depoyu yeniden incelemek isterse (açıkça "yeniden incele" derse) Mod 2'yi çalıştır; katkı sorularından yalnızca profildeki proje kaydında yanıtı olmayanları sor (maddelerde yazan katkıyı yeniden sorma). İstemezse katkı soruları sorulmaz.
2. Kullanıcının seçtiği her depo için `depo_klonla` + `git_katki_ozeti`, sonra `github-analizci` (Mod 2). Bağımsız depoları paralel incele.
3. **Katkı soruları koşulludur (C61):** her depo için önce proje türünü (kisisel | ekip | ders | staj) seçenekli sor (4. adımdaki `tur` sorusu budur; ikinci kez sorma). Yalnızca kod başkalarıyla birlikte yazıldıysa (ekip, ya da ekiple yapılan ders/staj projesi) `kullaniciya_sorulacaklar`daki katkı sorularını (hangi modüller senin, payın) sor. Kişisel projede "sen mi yazdın?" diye sorma; yalnızca "Hazır bir iskelet, şablon ya da örnek kod kullandın mı?" diye sor ("Hayır" / "Evet"; hangi kısımlar olduğunu "Diğer"e yazar). Evet/hayır ya da seçenekli soruları en fazla 4'er soruluk pencerelerle sor (skill §7). Profile yalnızca kullanıcının doğruladığı katkı ve koddan kanıtlanan teknolojiler girer.
4. **Analizi profile işle (K2):** `profil_oku` ile güncel onaylı profili al ve bir kopyasında şunları yap:
   - **Proje kaydı:** depo profilde yoksa yeni kayıt; varsa aynı kimlikli kaydı güncelle (yalnızca yeni maddeleri ekle, mevcut maddeleri silme).
     `{"id": "prj-<depo adı>", "ad", "tur", "aciklama", "teknolojiler": [beceri kimlikleri], "tamamlanma", "github": "github.com/<sahip>/<depo>", "maddeler": [{"id": "prj-<depo adı>-m1", "metin", "beceri_idleri"}], "kaynak": "github"}`
     `tur` (kisisel | ekip | ders | staj) koddan anlaşılmaz: 3. adımda kullanıcıya seçenekli sorduğun yanıtı kullan (skill §7). `tamamlanma` ajanın çıktısından gelir. Maddeleri kullanıcının doğruladığı katkıdan yaz ("…ı geliştirdim"); ekip projesinde başkasının işini kullanıcıya yazma.
   - **Beceriler:** `teknolojiler`deki her adı profildeki becerilerle eşle (büyük/küçük harf ve yazım farkını yok say: "C#" = "C Sharp", "Node" = "Node.js"). Profilde varsa o kimliği kullan ve kaydın `kanit` listesine proje kimliğini ekle. Yoksa yeni beceri ekle: `{"id": "bcr-<ad>", "ad", "kategori": "programlama_dili | cerceve | veritabani | arac | diger", "kanit": ["prj-…"], "kaynak": "github"}`.
   - **Kimlikler** yalnızca küçük harf, rakam ve `-` içerir (`bcr-csharp`, `bcr-cpp`, `bcr-nodejs`, `bcr-dotnet`, `prj-todo-list`); `#`, `+`, `.`, `_` ve Türkçe harf kullanma.
   - **GitHub bağlantısı:** `kisisel.baglantilar.github` boşsa `github.com/<kullanıcı adı>` olarak ekle; kullanıcı adını kullanıcı verdi (C42).
   - Güncellenmiş profili `profil_taslak_kaydet(profil)` ile kaydet (`onceki_profilden_tamamla` verme). Yanıt `degisiklik_yok` ise profilde yeni bir şey yoktur; söyle ve geç.
   - Kullanıcıya yalnızca eklenen ve değişen kayıtları göster (proje, açıklama, maddeler, teknolojiler, yeni beceriler; `gosterilecek_degisiklikler`); bu mesajı onay sorusundan önce ayrı yaz, soru penceresi yerine geçmez (C66). Sonra onayı seçenekli sor ("Onaylıyorum" / "Düzeltmem var") (skill §7), açıkça onaylarsa `profil_onayla`. Bu seçenekli soru K1 onayının kendisidir; `profil_onayla` için ayrıca izin penceresi açılmaz (C60). Kullanıcı "Onaylıyorum"u seçmediyse (pencereyi kapattıysa, "Düzeltmem var" dediyse ya da başka bir şey yazdıysa) `profil_onayla` çağırma. Düzeltme isterse taslağı düzeltip yeniden kaydet.
   - Onaydan sonra `github_analiz_kaydet(depo_adi='<sahip>/<depo>', analiz)` ile analizi geçmişe kaydet.
5. Her depodan sonra `depo_temizle`.
6. Kullanıcı bu komutu kendisi çalıştırdıysa (profil akışının içinden değilse) bitince sıradaki adımı seçenekli sor (skill §7, §8; C62): ör. "İlan ara" / "Şimdilik dur".
