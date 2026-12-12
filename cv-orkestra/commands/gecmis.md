---
description: Başvuru geçmişini, CV sürümlerini ve sonucu belirsiz gönderimleri göster
---

CV Orkestra skill'indeki kurallara uy.

`gecmis` aracıyla başvuru geçmişini **Markdown tablosu** olarak göster (skill §3; C67): No · Şirket · Pozisyon · Kanal · Durum · Tarih · CV sürümü · Not.
- **Durum:** okunur Türkçe (`basvuruldu` → başvuruldu, `sonuc_belirsiz` → sonucu belirsiz).
- **Tarih:** başvuru ya da gönderim tarihi (`basvuru_tarihi`), yoksa seçilme tarihi; gün, Türkçe ay adı ve yıl.
- **CV sürümü:** güncel CV'nin sürümü ve şablonu (ör. v4, `sade`).
- **Not:** gönderim sonucu, geçerli paket kodu, deneme e-postası (`deneme_gonderimleri`: "Deneme e-postası gitti; başvuru gönderilmiş sayılmadı") ve kayıttaki notlar. Yalnızca araç yanıtındakini yaz; yanıtta olmayan bir gönderim ya da tarih ekleme.

Tabloyu `gosterim_kaydet(tur='gecmis', …)`'e verdiğin sırayla numarala ve kaydet. Başvuru yoksa tablo kurma ve kaydetme; "Henüz başvuru yok" de. **Önce göster, sonra sor (skill §7, C67):** tabloyu yazmadan soru penceresi açma; bu komut başka bir akışın içinden açıldıysa (ör. `/cv-orkestra:basvurdum` sonrası "Başvuru geçmişini göster") o akışın sıradaki adım penceresi tablodan sonra gelir.

Sonucu belirsiz gönderim varsa kullanıcıdan Gmail Gönderilenler klasörünü kontrol etmesini iste ve yanıtını `belirsiz_sonucu_coz` ile kaydet.
