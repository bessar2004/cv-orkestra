"""Başvuru kaydı, kullanıcının bildirdiği durum değişiklikleri, bekleyenler ve geçmiş."""

from __future__ import annotations

import json
from typing import Any

from . import ilanlar as ilan_mod
from . import profil as profil_mod
from .depo import Depo, durum_degistir_db, yarim_kalan_gonderimleri_kurtar
from .ortak import KullaniciHatasi, sadelestir, satir_sozluk, simdi
from .paket_ozeti import paket_kodu, paketi_oku

# Kullanıcının sohbette isteyebileceği durumlar. Onay ve gönderimle ilgili durumları
# (onaylandi, gonderiliyor, gonderildi, sonuc_belirsiz, gonderim_hatasi) yalnızca kod değiştirir.
KULLANICI_DURUMLARI = ("bekletiliyor", "devam", "iptal", "elle_basvurulacak", "basvuruldu")
DOKUNULMAZ = ("gonderiliyor", "gonderildi", "sonuc_belirsiz")
SONLANMIS = ("gonderildi", "basvuruldu", "iptal")


def basvuru_getir(d: Depo, basvuru_id: int) -> dict[str, Any]:
    s = d.db.execute("SELECT * FROM basvuru WHERE id=?", (basvuru_id,)).fetchone()
    if s is None:
        raise KullaniciHatasi(f"Başvuru yok: {basvuru_id}")
    return satir_sozluk(s)


def basvuru_olustur(d: Depo, gosterim_id: int, sira: int, kanal: str | None = None,
                    basvuru_adresi: str | None = None) -> dict[str, Any]:
    son = ilan_mod.son_gosterim_id(d)
    if son != gosterim_id:
        raise KullaniciHatasi(
            f"Numaralar en son gösterilen listeye göre çözülür (son liste: {son}, verilen: {gosterim_id}). "
            "Kullanıcıya hangi listeyi kastettiğini sor ya da listeyi yeniden göster."
        )
    kalem = d.db.execute(
        "SELECT k.ilan_id, i.sirket, i.pozisyon, i.basvuru_kanali, i.basvuru_adresi, i.durum "
        "FROM gosterim_kalemi k JOIN ilan i ON i.id=k.ilan_id WHERE k.gosterim_id=? AND k.sira=?",
        (gosterim_id, sira),
    ).fetchone()
    if kalem is None:
        raise KullaniciHatasi(f"Son listede {sira} numaralı ilan yok")
    mevcut = d.db.execute("SELECT * FROM basvuru WHERE ilan_id=?", (kalem["ilan_id"],)).fetchone()
    if mevcut is not None:
        return {"basvuru_id": mevcut["id"], "yeni": False, "durum": mevcut["durum"], "klasor": str(d.kok / mevcut["klasor"]),
                "not": "Bu ilan için zaten başvuru kaydı var."}
    kanal = kanal or (kalem["basvuru_kanali"] if kalem["basvuru_kanali"] != "bilinmiyor" else None)
    if kanal not in ("eposta", "linkedin", "form"):
        raise KullaniciHatasi("Başvuru kanalı bilinmiyor; kullanıcıya sor (eposta | linkedin | form)")
    profil = profil_mod.guncel_profil(d)
    uyarilar = []
    if kalem["durum"] in ("suresi_doldu", "haric"):
        uyarilar.append(f"İlan durumu '{kalem['durum']}'")
    with d.islem() as db:
        if basvuru_adresi and not kalem["basvuru_adresi"]:
            db.execute("UPDATE ilan SET basvuru_adresi=? WHERE id=?", (basvuru_adresi, kalem["ilan_id"]))
        imlec = db.execute(
            "INSERT INTO basvuru(ilan_id, gosterim_id, secim_sirasi, kanal, klasor, profil_surumu, secilme) "
            "VALUES (?,?,?,?,?,?,?)",
            (kalem["ilan_id"], gosterim_id, sira, kanal, "-", profil["profil_surumu"], simdi()),
        )
        bid = imlec.lastrowid
        klasor = f"basvurular/{bid:04d}-{sadelestir(kalem['sirket'])[:30]}-{sadelestir(kalem['pozisyon'])[:40]}"
        db.execute("UPDATE basvuru SET klasor=? WHERE id=?", (klasor, bid))
        db.execute(
            "INSERT INTO durum_gecmisi(basvuru_id, eski, yeni, zaman, neden) VALUES (?,?,?,?,?)",
            (bid, None, "secildi", simdi(), f"liste {gosterim_id}, numara {sira}"),
        )
    (d.kok / klasor).mkdir(parents=True, exist_ok=True)
    return {"basvuru_id": bid, "yeni": True, "sirket": kalem["sirket"], "pozisyon": kalem["pozisyon"], "kanal": kanal,
            "klasor": str(d.kok / klasor), "uyarilar": uyarilar,
            "not": "Bu yalnızca belge hazırlama iznidir (K3); e-posta gönderilmez."}


KANALLAR = ("eposta", "linkedin", "form")
# C44: kanal değişince e-postaya özgü ilerleme (paket, onay, elle gönderim kararı) geçersizdir; CV'ler korunur.
KANAL_SONRASI_GERI = ("incelemede", "onaylandi", "gonderim_hatasi", "elle_basvurulacak")


def kanal_degistir(d: Depo, basvuru_id: int, kanal: str, basvuru_adresi: str | None = None) -> dict[str, Any]:
    """C44: gönderilmemiş başvurunun kanalını kaydı silmeden değiştirir (ör. form → e-posta).

    Hazırlanan CV sürümleri ve metinler kalır; geçerli e-posta paketi (ve dolayısıyla onayı) geçersiz olur,
    çünkü paket eski kanala göre kurulmuştu. E-postaya geçişte alıcı adresi verilirse ilana yazılır."""
    if kanal not in KANALLAR:
        raise KullaniciHatasi(f"Kanal şunlardan biri olmalı: {', '.join(KANALLAR)}")
    b = basvuru_getir(d, basvuru_id)
    if b["durum"] in DOKUNULMAZ or b["durum"] in SONLANMIS:
        raise KullaniciHatasi(f"Başvuru '{b['durum']}' durumunda; gönderilmiş ya da sonuçlanmış başvurunun kanalı değiştirilemez")
    adres = (basvuru_adresi or "").strip() or None
    if adres and (kanal != "eposta" or "@" not in adres or any(c.isspace() for c in adres)):
        raise KullaniciHatasi("Alıcı adresi yalnızca e-posta kanalında ve geçerli bir e-posta adresi olarak verilir")
    if kanal == b["kanal"] and not adres:
        return {"basvuru_id": basvuru_id, "kanal": kanal, "degisiklik_yok": True}
    with d.islem() as db:
        if adres:
            db.execute("UPDATE ilan SET basvuru_adresi=? WHERE id=?", (adres, b["ilan_id"]))
        db.execute("UPDATE basvuru SET kanal=? WHERE id=?", (kanal, basvuru_id))
        if kanal != b["kanal"]:
            db.execute("UPDATE gonderim_paketi SET gecerli=0 WHERE basvuru_id=? AND gecerli=1", (basvuru_id,))
            neden = f"kanal: {b['kanal']} → {kanal}"
            if b["durum"] in KANAL_SONRASI_GERI:
                durum_degistir_db(db, basvuru_id, "hazirlaniyor", neden)
            else:
                db.execute("INSERT INTO durum_gecmisi(basvuru_id, eski, yeni, zaman, neden) VALUES (?,?,?,?,?)",
                           (basvuru_id, b["durum"], b["durum"], simdi(), neden))
    ilan = d.db.execute("SELECT basvuru_adresi FROM ilan WHERE id=?", (b["ilan_id"],)).fetchone()
    return {"basvuru_id": basvuru_id, "eski_kanal": b["kanal"], "kanal": kanal,
            "durum": basvuru_getir(d, basvuru_id)["durum"], "basvuru_adresi": ilan["basvuru_adresi"],
            "not": "CV sürümleri korundu. E-posta kanalında paket yeniden kurulur (adres yoksa kullanıcıya sor); "
                   "LinkedIn/form'da başvuruyu kullanıcı yapar."}


def durum_degistir(d: Depo, basvuru_id: int, yeni_durum: str, aciklama: str | None = None) -> dict[str, Any]:
    if yeni_durum not in KULLANICI_DURUMLARI:
        raise KullaniciHatasi(f"Bu araçla yalnızca şu durumlara geçilebilir: {', '.join(KULLANICI_DURUMLARI)}")
    b = basvuru_getir(d, basvuru_id)
    eski = b["durum"]
    if eski in DOKUNULMAZ:
        raise KullaniciHatasi(
            f"Durum '{eski}' iken değiştirilemez" + (" (belirsiz_sonucu_coz kullan)" if eski == "sonuc_belirsiz" else "")
        )
    if eski in SONLANMIS and yeni_durum != "iptal" or eski == "iptal":
        raise KullaniciHatasi(f"Sonuçlanmış başvuru ({eski}) değiştirilemez")
    hedef = yeni_durum
    if yeni_durum == "devam":
        if eski != "bekletiliyor":
            raise KullaniciHatasi("'devam' yalnızca bekletilen başvurular için")
        onceki = d.db.execute(
            "SELECT eski FROM durum_gecmisi WHERE basvuru_id=? AND yeni='bekletiliyor' ORDER BY id DESC LIMIT 1",
            (basvuru_id,),
        ).fetchone()
        hedef = onceki["eski"] if onceki and onceki["eski"] else "secildi"
        if hedef in ("onaylandi",):
            hedef = "incelemede"  # bekletilen onay yeniden onay ister
    if yeni_durum == "elle_basvurulacak" and b["kanal"] != "eposta":
        raise KullaniciHatasi("elle_basvurulacak yalnızca e-posta kanalı için; LinkedIn/form için 'basvuruldu' kullan")
    # Not: 'onaylandi' durumundan çıkan başvurunun eski onayı bir daha kullanılamaz, çünkü
    # eposta_gonder yalnızca 'onaylandi' durumunda çalışır ve geri dönüş 'incelemede'ye olur.
    with d.islem() as db:
        durum_degistir_db(db, basvuru_id, hedef, aciklama or "kullanıcı isteği")
    return {"basvuru_id": basvuru_id, "eski": eski, "yeni": hedef}


def gecerli_paket(db: Any, basvuru_id: int) -> dict[str, Any] | None:
    """C33: yeni oturumda /gonder paketi bulabilsin. Başvurunun geçerli paketi (yoksa None)."""
    s = db.execute("SELECT id FROM gonderim_paketi WHERE basvuru_id=? AND gecerli=1", (basvuru_id,)).fetchone()
    if s is None:
        return None
    paket, ekler = paketi_oku(db, s["id"])
    return {"paket_id": paket["id"], "paket_kodu": paket_kodu(paket["paket_sha256"]),
            "gonderen_hesap": paket["gonderen_hesap"], "kime": json.loads(paket["alicilar_to"]),
            "cc": json.loads(paket["alicilar_cc"]), "bcc": json.loads(paket["alicilar_bcc"]), "konu": paket["konu"],
            "govde": paket["govde"], "belge_kimlikleri": [e["belge_id"] for e in ekler],
            "ekler": [e["dosya_adi"] for e in ekler], "olusturulma": paket["olusturulma"]}


def bekleyenler(d: Depo) -> dict[str, Any]:
    from . import ayarlar
    if ayarlar.mod() == ayarlar.ETKILESIMLI:
        # C34 (B6): açılışta eşikten genç olduğu için atlanan, çökmüş bir sürecin gönderimi burada yakalanır
        yarim_kalan_gonderimleri_kurtar(d.db)
    satirlar = d.db.execute(
        "SELECT b.id AS basvuru_id, b.durum, b.kanal, b.secilme, i.id AS ilan_id, i.sirket, i.pozisyon, "
        "i.son_basvuru_tarihi, i.url FROM basvuru b JOIN ilan i ON i.id=b.ilan_id "
        "WHERE b.durum NOT IN ('gonderildi','basvuruldu','iptal') "
        "ORDER BY i.son_basvuru_tarihi IS NULL, i.son_basvuru_tarihi, b.id"
    ).fetchall()
    guncel_surum = (profil_mod.profil_oku(d)["profil_surumu"]) or 0
    eski_profil = {r["id"] for r in d.db.execute("SELECT id FROM basvuru WHERE profil_surumu < ?", (guncel_surum,))}
    sonuc = []
    for s in satirlar:
        k = satir_sozluk(s)
        k["eski_profile_gore"] = s["basvuru_id"] in eski_profil
        if k["kanal"] == "eposta":
            k["paket"] = gecerli_paket(d.db, s["basvuru_id"])
        sonuc.append(k)
    belirsiz = [satir_sozluk(s) for s in d.db.execute(
        "SELECT g.id AS gonderim_id, g.basvuru_id, g.baslangic, i.sirket, i.pozisyon FROM gonderim g "
        "JOIN basvuru b ON b.id=g.basvuru_id JOIN ilan i ON i.id=b.ilan_id WHERE g.sonuc='belirsiz'")]
    return {"bekleyenler": sonuc, "sonucu_belirsiz_gonderimler": belirsiz}


def gecmis(d: Depo) -> dict[str, Any]:
    kayitlar = []
    for b in d.db.execute(
        "SELECT b.*, i.sirket, i.pozisyon, i.url FROM basvuru b JOIN ilan i ON i.id=b.ilan_id ORDER BY b.id DESC"
    ):
        k = satir_sozluk(b)
        k["klasor"] = str(d.kok / b["klasor"])
        k["belgeler"] = [satir_sozluk(x) for x in d.db.execute(
            "SELECT id, tur, surum, dil, sablon, pdf_dosya, guncel, kritik_sorun, olusturulma FROM belge "
            "WHERE basvuru_id=? ORDER BY tur, surum", (b["id"],))]
        paket = gecerli_paket(d.db, b["id"]) if b["kanal"] == "eposta" else None
        k["gecerli_paket"] = {"paket_id": paket["paket_id"], "paket_kodu": paket["paket_kodu"]} if paket else None
        k["gonderimler"] = [satir_sozluk(x) for x in d.db.execute(
            "SELECT id, sonuc, baslangic, bitis, view_url, hata FROM gonderim WHERE basvuru_id=? ORDER BY id", (b["id"],))]
        # C67 (C64 canlı deneme #14): geçmiş tablosunun "Not" sütunu deneme e-postasını da göstersin; deneme yalnızca
        # durum geçmişine not olarak düşüyor (C51). Alıcı adresi verilmez: tabloya kişisel adres yazılmasın.
        k["deneme_gonderimleri"] = [
            {"zaman": x["zaman"], "sonuc": x["neden"].rsplit(": ", 1)[-1]} for x in d.db.execute(
                "SELECT zaman, neden FROM durum_gecmisi WHERE basvuru_id=? AND neden LIKE 'deneme gönderimi%' "
                "ORDER BY id", (b["id"],))]
        kayitlar.append(k)
    return {"basvurular": kayitlar}


def belirsiz_sonucu_coz(d: Depo, gonderim_id: int, sonuc: str) -> dict[str, Any]:
    if sonuc not in ("gitti", "gitmedi"):
        raise KullaniciHatasi("sonuc: gitti | gitmedi (kullanıcının Gmail Gönderilenler klasöründe gördüğü)")
    g = d.db.execute("SELECT * FROM gonderim WHERE id=?", (gonderim_id,)).fetchone()
    if g is None or g["sonuc"] != "belirsiz":
        raise KullaniciHatasi("Sonucu belirsiz böyle bir gönderim yok")
    with d.islem() as db:
        db.execute("UPDATE gonderim SET sonuc=?, bitis=coalesce(bitis, ?) WHERE id=?",
                   ("belirsiz_" + sonuc, simdi(), gonderim_id))
        hedef = "gonderildi" if sonuc == "gitti" else "incelemede"
        durum_degistir_db(db, g["basvuru_id"], hedef, f"kullanıcı Gmail'de kontrol etti: {sonuc}", beklenen="sonuc_belirsiz")
    return {"basvuru_id": g["basvuru_id"], "durum": hedef,
            "not": None if sonuc == "gitti" else "Yeniden göndermek için yeni onay gerekir."}
