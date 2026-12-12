---
description: Kendi CV tasarımını şablon olarak ekle (LaTeX .tex/.zip ya da PDF/görüntü)
argument-hint: "<sablon .tex | .zip | .pdf | .png | .jpg>"
---

CV Orkestra skill'indeki kurallara uy.

Kullanıcı şablon ekliyor: $ARGUMENTS

Dosya türüne göre:

- **`.tex` / `.zip` (LaTeX kaynağı):** `sablon-uyarlayici` ajanını kip A ile çalıştır. Tasarım birebir korunur.
- **`.pdf`, `.png`, `.jpg` (yalnızca görünüm):** Önce kullanıcıya bir kez söyle: PDF'ten tasarım **yeniden çizilir**; sonuç benzer olur ama birebir aynı olmaz (yazı tipi yakın bir karşılıkla). LaTeX kaynağı varsa onu vermek birebir sonuç verir. Sonra `sablon_kaynagi_incele` çağır ve çıktısını (sayfa görüntüsü yolları dahil) `sablon-uyarlayici`'ya kip B ile ver.
- **`.docx` / `.doc` / `.odt`:** Tasarım Word dosyasından okunamaz. Kullanıcıdan dosyayı PDF olarak kaydetmesini iste (Word: Dosya → Farklı Kaydet → PDF), sonra PDF ile devam et.

Ajanın sonucunu `sablon_onizle` ile örnek profille derle. Kip B'de önizlemenin sayfa görüntüsünü özgün görüntüyle birlikte `sablon-uyarlayici`'ya bir düzeltme turu için geri ver (en fazla 2 tur; derleme hatasında hata metnini ver). `sablon_onizle` yanıtında `uyarilar` (ör. etiketinden kopabilecek bağlantı) varsa kullanıcıya göstermeden önce ajana düzelttir ve yeniden önizle; bu düzeltme tur sınırına sayılmaz (C57). **Önce göster, sonra sor (C67):** Sonra soru penceresinden önce kullanıcıya ayrı bir mesajla yaz: önizleme PDF'inin tam yolu, özgün dosya, varsa ATS uyarısı, kip B'de ajanın `farklar` listesi, fotoğraf cümlesi (aşağıda) ve önizlemenin örnek profille (kurgusal içerikle) derlendiği, karşılaştırmada tasarıma bakılması gerektiği. Önizleme görüntüsünü kendin okumuş olman kullanıcının görmesi demek değildir; bu mesajı yazmadan karar sorusunu açma, soru ya da seçenek açıklaması mesajın yerine geçmez. Düzeltilmiş bir önizlemeden sonra da aynı mesajı (değişeni belirterek) yeniden yaz. Kullanıcı düzeltme isterse notlarını ajana ver ve yeniden önizle. Önizleme, kaydetme ve varsayılan kararını **tek soruda** seçenekli sor (C61; skill §7): "Kaydet ve varsayılan yap" / "Kaydet, varsayılan yapma" / "Düzeltme istiyorum". Kaydetme yanıtlarından biri gelirse aynı `cv_tex_j2` ve `sablon` ile `sablon_kaydet` çağır, sonra kararı kaydet (aşağıda).

**Fotoğraf ayrı sorulmaz (C61):** Özgün tasarımda fotoğraf varsa (`sablon_kaynagi_incele` uyarısı) ve kullanıcının kayıtlı fotoğrafı yoksa önizlemeden önce `fotograf_kaydet(<özgün PDF>)` çağır; önizleme fotoğraflı derlenir. Önizlemeyi gösterirken bir cümleyle söyle: "Fotoğrafını bu PDF'ten aldım; istemezsen ya da başka bir fotoğraf istersen söyle." Kullanıcı "fotoğrafı kaldır" derse `fotograf_sil`, başka dosya verirse `fotograf_kaydet(<dosya>)`. Özgün tasarımda fotoğraf yoksa fotoğraftan hiç söz etme.

Kaydettikten sonra kararı kaydet (ayrıca sorma; karar yukarıdaki tek soruda alındı): "Kaydet ve varsayılan yap" ise `tercihler_kaydet({"belge": {"varsayilan_sablon": <sablon_kaydet'in döndürdüğü ad>, "sablon_karari_verildi": true}})`. "Kaydet, varsayılan yapma" ise `tercihler_kaydet({"belge": {"sablon_karari_verildi": true}})` ve ilk CV hazırlığında bu şablonu mu varsayılanı mı kullanacağını bir kez soracağını (yanıtı hatırlanır), tek seferlik kullanım için `/cv-orkestra:cv-hazirla <numaralar> <ad>` yazabileceğini söyle (C62). Bu bilgi satırlarını (kaydedilen şablon, varsayılan oldu mu, ne zaman sorulacak) sıradaki adım penceresinden önce yaz (skill §8, C67). Her iki yanıtta da şablon kararı verilmiş sayılır. Önceden hazırlanmış CV'ler kendiliğinden değişmez; isterse yeniden hazırlanabilir.
