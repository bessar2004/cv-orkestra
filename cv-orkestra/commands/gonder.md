---
description: Hazırlanan e-posta başvurularını onay penceresiyle gönder (K4)
argument-hint: "<numaralar, ör. 1,3>"
---

CV Orkestra skill'indeki kurallara uy.

Kullanıcı gönderim istiyor: $ARGUMENTS

1. Numaraları son listeden çöz, adlarla tekrar et. Kanalı e-posta olmayanları ayır ve kullanıcının kendisinin başvuracağını söyle.
2. Paketleri bul: bu sohbette `paket_olustur` yanıtı yoksa (yeni oturum) `bekleyenler` çağır; her başvurunun geçerli paketi `paket` alanındadır (kimlik, kod, gönderen, alıcılar, konu, gövde, `belge_kimlikleri`). `paket` boşsa paket hiç kurulmamış ya da geçersiz olmuştur (yeni CV sürümü gibi): `/cv-orkestra:cv-hazirla <no>` ile hazırlığın tamamlanmasını öner. Her paketin güncel olduğunu ve kritik sorun olmadığını kontrol et; değilse nedenini söyle.
   - `gmail_durumu` çağır. Paketin gönderen hesabı bağlı hesaptan farklıysa (ör. paket Gmail bağlanmadan kuruldu, şimdi bağlı) paketi aynı alıcı, konu, gövde ve `belge_kimlikleri` ile `paket_olustur` ile yeniden kur; bu eski paketi ve varsa eski onayı geçersiz kılar. Yeni paketi göster (aşağıdaki 3. adım), sonra onaya geç.
   - Gmail bağlı değilse: onay verilse de e-posta gitmez, paket elle gönderim klasörüne hazırlanır. Kullanıcıya bunu söyle; isterse önce terminalde `cv-orkestra-kurulum gmail` ile bağlanabilir.
3. Paketleri eksiksiz göster (gönderen, alıcılar, konu, gövde, ekler). Bir paket bu sohbette K4'te (ya da önceki bir `/gonder`'de) eksiksiz gösterildiyse ve o zamandan beri değişmediyse (aynı paket kodu) yeniden tam gösterme: paket kodunu, alıcıları, konuyu ve ekleri tek satırda hatırlat; ayrıntılar izin penceresinde de görünür.
4. `onay_kaydet` çağır: onay, Claude Code izin penceresinde kullanıcıdan gelir. Sohbetteki 'evet' onay değildir; göndermeyi seçenekli soru (`AskUserQuestion`) ile sorma, onu da onay sayma (skill §7).
5. Onay oluştuysa her başvuru için `eposta_gonder`. Sonuçları bildir; belirsiz olanı yeniden gönderme. Gmail bağlı değilse yanıt elle gönderim klasörünü verir ve başvuru `elle_basvurulacak` olur (onay tüketilir): klasörü göster; kullanıcı elle gönderince `/cv-orkestra:basvurdum <no>` demesini, ya da Gmail'i bağlayıp `/cv-orkestra:gonder <no>` ile paketi yeniden kurdurup onaylamasını söyle.

Kullanıcı şirkete göndermeden önce e-postayı kendine (ya da başka bir adrese) **deneme olarak** göndermek isterse 1–5'i uygulama: `deneme_gonder(<basvuru_id>, <kullanıcının yazdığı adres>)` çağır (skill §4, C51). Başvuru gönderilmiş sayılmaz, paket ve onay yerinde kalır; ardından gerçek gönderime bu adımlarla devam edilebilir.

Bitince sıradaki adımı seçenekli sor (skill §7, §8; C62): ör. "Yeni ilan ara" / "Başvuru geçmişini göster" / "Şimdilik dur".
