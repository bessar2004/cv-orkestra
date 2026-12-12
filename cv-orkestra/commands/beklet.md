---
description: Başvuruları beklet
argument-hint: "<numaralar>"
---

CV Orkestra skill'indeki kurallara uy.

Kullanıcı bekletmek istiyor: $ARGUMENTS

1. Numaraları son listeden çöz ve adlarla tekrar et.
2. Her ilanın başvuru kaydını al: `basvuru_olustur(son gösterim, sıra)`. Kayıt varsa aynısını döndürür; yoksa açar (kanal bilinmiyorsa kullanıcıya seçenekli sor: LinkedIn / Form / E-posta (skill §7)). Kayıt yeni açıldıysa bunu söyle: ilan artık bekleyen başvurular arasında görünür.
3. `durum_degistir(basvuru_id, 'bekletiliyor')`. Devam etmek için `durum_degistir(basvuru_id, 'devam')` kullanılır.
