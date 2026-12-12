---
description: Verileri dışa aktar ya da sil
argument-hint: "[disa-aktar | basvuru-sil <no> | tumunu-sil]"
---

CV Orkestra skill'indeki kurallara uy.

Kullanıcı veri işlemi istiyor: $ARGUMENTS

- İşlem türü (C65): `$ARGUMENTS` işlemi belirtmiyorsa "Ne yapmak istiyorsun?" sorusunu seçenekli sor (skill §7): "Verilerimi dışa aktar" / "Bir başvuruyu sil" / "Tüm verilerimi sil". Seçenekleri numaralı liste olarak yazma. "Bir başvuruyu sil" seçilirse başvuruları `gecmis` ile numaralı göster ve hangisinin silineceğini yazıyla sor.
- Dışa aktarma: `disa_aktar`. Arşivin tam yolunu söyle; arşiv veri klasörünün dışındaki `CV Orkestra Dışa Aktarım` klasörüne yazılır ve tümünü silmede silinmez (C44).
- Silme: neyin silineceğini ve geri alınamayacağını açıkça söyle, onayı **yazılı** al (seçenekli sorma, skill §7), sonra `basvuru_sil` ya da `tumunu_sil`. Tümünü silmeden önce, kendi şablonlarını ve geçmişini saklamak isteyebileceği için dışa aktarmayı öner; dışa aktarma arşivlerinin silinmeyeceğini söyle. Tümünü silmede ikinci kez onay iste ve Gmail bağlantısını kaldırmayı (`cv-orkestra-kurulum gmail --kaldir`) öner.
