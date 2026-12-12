---
description: LinkedIn, form ya da elle gönderilen başvuruları geçmişe kaydet
argument-hint: "<numaralar>"
---

CV Orkestra skill'indeki kurallara uy.

Kullanıcı elle başvurduğunu bildiriyor: $ARGUMENTS

1. Numaraları son listeden çöz ve adlarla tekrar et.
2. Her ilanın başvuru kaydını al: `basvuru_olustur(son gösterim, sıra)`. Kayıt varsa aynısını döndürür (`yeni: false`); yoksa (ör. listeden doğrudan LinkedIn'e başvurulan ilan) açar. Kanal bilinmiyorsa kullanıcıya seçenekli sor (LinkedIn / Form / E-posta) (skill §7) ve `kanal` olarak ver.
3. `durum_degistir(basvuru_id, 'basvuruldu')`. Hata gelirse (ör. başvuru zaten gönderildi ya da sonucu belirsiz) nedenini kullanıcıya söyle.

Bağlantıyı açmış olmak başvuru sayılmaz; yalnızca kullanıcının bildirdiklerini kaydet.

Bitince sıradaki adımı seçenekli sor (skill §7, §8; C62): ör. "Yeni ilan ara" / "Başvuru geçmişini göster" / "Şimdilik dur".
