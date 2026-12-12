"""Gönderim paketi, onay ve e-posta gönderimi (01 §4.1, 02 §6.1, T2).

Bu modül yalnızca etkileşimli modda yüklenir. Hiçbir işlev alıcı, konu ya da ek bilgisini
onaydan sonra modelden almaz: eposta_gonder yalnızca başvuru ve onay kimliği alır.
"""

from __future__ import annotations

import base64
import json
import re
import shutil
from datetime import timedelta
from pathlib import Path
from typing import Any

from . import gmail
from . import profil as profil_mod
from .basvurular import basvuru_getir
from .depo import GOOGLE_ONAYI_BEKLENIYOR, Depo, durum_degistir_db
from .ortak import KullaniciHatasi, metin_yaz, satir_sozluk, sha256_bayt, sha256_dosya, sha256_metin, simdi, zaman_coz
from .paket_ozeti import (BAGLI_DEGIL, GMAIL_EK_SINIRI, ONAY_TALEBI_OMRU_SN, onay_on_kontrol, paket_kodu, paket_ozeti,
                          paketi_oku)

EPOSTA_DESENI = re.compile(r"^[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[A-Za-z]{2,}$")


def gmail_durumu(d: Depo) -> dict[str, Any]:
    return gmail.durum()


# ---------------------------------------------------------------- paket
def _alicilar(liste: list[str] | None, ad: str) -> list[str]:
    sonuc = []
    for a in liste or []:
        a = str(a).strip()
        if not EPOSTA_DESENI.match(a):
            raise KullaniciHatasi(f"Geçersiz e-posta adresi ({ad}): {a!r}")
        sonuc.append(a)
    return sonuc


def _sade_satirlar(metin: str) -> list[str]:
    return [" ".join(s.split()).casefold() for s in metin.splitlines() if s.strip()]


def imza_ekle(govde: str, imza: str) -> str:
    """C34 (B10): imzayı gövdenin sonuna bir kez ekler.

    Ajan imzayı satır sonu ya da boşluk farkıyla zaten yazdıysa (imzanın bütün satırları gövdenin son
    satırlarında varsa) eklemez. Gövde yalnızca imzanın ilk satırıyla (genelde ad soyad) bitiyorsa o satırı
    imzayla değiştirir; böylece ad iki kez görünmez."""
    govde, imza = govde.rstrip(), imza.strip()
    imza_satirlari = _sade_satirlar(imza)
    if not imza_satirlari:
        return govde
    son = _sade_satirlar(govde)[-(len(imza_satirlari) + 2):]
    if all(s in son for s in imza_satirlari):
        return govde
    satirlar = govde.splitlines()
    if satirlar and " ".join(satirlar[-1].split()).casefold() == imza_satirlari[0]:
        govde = "\n".join(satirlar[:-1]).rstrip()
        return f"{govde}\n{imza}" if govde.endswith(",") else f"{govde}\n\n{imza}"
    return f"{govde}\n\n{imza}"


# C43: e-posta düz metindir ama alıcının e-posta programı web adresine benzeyen her ifadeyi (https://…,
# www.…, github.com/…, hatta "ASP.NET") tıklanabilir bağlantıya çevirir. Kullanıcı gövdede bağlantı istemiyor.
BAGLANTI_DESENI = re.compile(
    r"(?i)(?:https?://|www\.)\S+"
    r"|\b[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|io|dev|me|tr|app|ai|co|edu|gov|info|biz|ly|gg|xyz|us|uk|de|eu)\b(?:/\S*)?")


def baglantilari_bul(konu: str, govde: str, imza: str = "") -> list[str]:
    """C43: konu ve gövdede bağlantıya dönüşecek ifadeleri döndürür. İmzanın satırları (kullanıcının
    kendi iletişim bilgisi, kodun eklediği) sayılmaz; böylece kayıtlı bir paketten yeniden paket kurulabilir."""
    imza_satirlari = set(_sade_satirlar(imza))
    satirlar = [s for s in str(govde).splitlines() if " ".join(s.split()).casefold() not in imza_satirlari]
    bulunan = BAGLANTI_DESENI.findall("\n".join([str(konu), *satirlar]))
    return list(dict.fromkeys(x.rstrip(".,;:)") for x in bulunan))


PAKET_KURULABILIR = ("hazirlaniyor", "incelemede", "gonderim_hatasi", "onaylandi", "elle_basvurulacak")


def profilden_imza(profil: dict[str, Any]) -> str:
    """C62: profildeki ad soyad ve (varsa) telefon; ad soyad yoksa boş. E-posta adresi konmaz: gönderen satırında
    zaten görünür, imzada alıcıda bağlantıya dönüşür."""
    kisi = profil.get("kisisel") or {}
    ad = str(kisi.get("ad_soyad") or "").strip()
    telefon = str(kisi.get("telefon") or "").strip()
    return "\n".join(x for x in (ad, telefon) if x) if ad else ""


def paket_olustur(d: Depo, basvuru_id: int, alicilar_to: list[str], konu: str, govde: str, belge_kimlikleri: list[int],
                  alicilar_cc: list[str] | None = None, alicilar_bcc: list[str] | None = None) -> dict[str, Any]:
    b = basvuru_getir(d, basvuru_id)
    if b["kanal"] != "eposta":
        raise KullaniciHatasi("Bu başvurunun kanalı e-posta değil; paket oluşturulmaz")
    # C33: 'onaylandi' (ör. paket Gmail bağlanmadan onaylandı, sonra hesap bağlandı) ve 'elle_basvurulacak'
    # durumundan da yeni paket kurulabilir; yeni paket eskisini ve eski onayı geçersiz kılar, durum 'incelemede' olur.
    if b["durum"] not in PAKET_KURULABILIR:
        raise KullaniciHatasi(f"Başvuru '{b['durum']}' durumunda; paket oluşturulamaz")
    to = _alicilar(alicilar_to, "Kime")
    if not to:
        raise KullaniciHatasi("En az bir alıcı gerekir")
    cc, bcc = _alicilar(alicilar_cc, "CC"), _alicilar(alicilar_bcc, "BCC")
    konu = " ".join(str(konu).split())
    if not konu or not str(govde).strip():
        raise KullaniciHatasi("Konu ve gövde boş olamaz")
    imza = profil_mod.tercihler_oku(d)["belge"].get("eposta_imzasi") or ""
    imza_olusturuldu = None
    if not imza.strip():
        # C44: canlı denemede imza boştu, e-posta adsız çıktı. C62 (kullanıcı kararı): imza sorulmaz; profildeki ad soyad
        # ve telefondan oluşturulur, paket kurulunca tercihe kaydedilir. Kullanıcı onu K4'te ve izin penceresinde görür.
        imza = profilden_imza(profil_mod.guncel_profil(d))
        if not imza:
            raise KullaniciHatasi("E-posta imzası boş ve profilde ad soyad yok; paket kurulmadı. Kullanıcıya imzasını "
                                  "sor, tercihler_kaydet ile belge.eposta_imzasi olarak kaydet, sonra paketi kur.")
        imza_olusturuldu = imza
    baglantilar = baglantilari_bul(konu, govde, imza)
    if baglantilar:
        raise KullaniciHatasi(
            "E-posta konusuna ve gövdesine bağlantı yazılmaz (C43); şunlar alıcıda tıklanabilir bağlantıya dönüşür: "
            + ", ".join(baglantilar) + ". Metni bağlantısız yeniden yaz: adres yerine 'CV'mdeki GitHub hesabım' gibi "
            "bir ifade kullan; 'ASP.NET Identity' gibi alan adına benzeyen bir adı 'Identity' diye yaz.")
    govde = imza_ekle(str(govde), imza) + "\n"

    if not belge_kimlikleri or len(set(belge_kimlikleri)) != len(belge_kimlikleri):
        raise KullaniciHatasi("Ek olarak en az bir, birbirinden farklı belge gerekir")
    belgeler = []
    for bid in belge_kimlikleri:
        belge = d.db.execute("SELECT * FROM belge WHERE id=? AND basvuru_id=?", (bid, basvuru_id)).fetchone()
        if belge is None:
            raise KullaniciHatasi(f"Belge {bid} bu başvuruya ait değil")
        if not belge["guncel"]:
            raise KullaniciHatasi(f"Belge {bid} güncel sürüm değil")
        if not belge["pdf_dosya"]:
            raise KullaniciHatasi(f"Belge {bid}'nin PDF'i yok")
        yol = d.kok / belge["pdf_dosya"]
        if not yol.is_file() or sha256_dosya(yol) != belge["bayt_sha256"]:
            raise KullaniciHatasi(f"Belge {bid} diskte değişmiş ya da okunamıyor; yeniden oluşturun")
        belgeler.append(belge)
    cv = d.db.execute("SELECT id, kritik_sorun FROM belge WHERE basvuru_id=? AND tur='cv' AND guncel=1",
                      (basvuru_id,)).fetchone()
    if cv is None or cv["id"] not in belge_kimlikleri:
        raise KullaniciHatasi("Güncel CV eklerde olmalı")
    if cv["kritik_sorun"]:
        raise KullaniciHatasi(f"Güncel CV'de {cv['kritik_sorun']} çözülmemiş kritik sorun var; paket oluşturulmaz")
    if sum(x["boyut"] for x in belgeler) > GMAIL_EK_SINIRI:
        raise KullaniciHatasi("Eklerin toplamı 25 MB sınırını aşıyor")

    hesap = gmail.bagli_hesap() or BAGLI_DEGIL
    # Özet, kayıt eklenmeden önce aynı kanonik tanımla hesaplanır; paket_sha256 bir kez yazılır
    # ve değişmezlik tetikleyicisi sayesinde sonradan değiştirilemez.
    taslak_paket = {"gonderen_hesap": hesap, "alicilar_to": json.dumps(to), "alicilar_cc": json.dumps(cc),
                    "alicilar_bcc": json.dumps(bcc), "konu": konu, "govde_sha256": sha256_metin(govde)}
    taslak_ekler = [{"sira": sira, "dosya_adi": x["ek_dosya_adi"], "mime": x["mime"], "belge_id": x["id"],
                     "belge_surum": x["surum"], "bayt_sha256": x["bayt_sha256"], "boyut": x["boyut"]}
                    for sira, x in enumerate(belgeler)]
    ozet = paket_ozeti(taslak_paket, taslak_ekler)
    with d.islem() as db:
        db.execute("UPDATE gonderim_paketi SET gecerli=0 WHERE basvuru_id=? AND gecerli=1", (basvuru_id,))
        pid = db.execute(
            "INSERT INTO gonderim_paketi(basvuru_id, gonderen_hesap, alicilar_to, alicilar_cc, alicilar_bcc, konu, govde,"
            " govde_sha256, paket_sha256, olusturulma) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (basvuru_id, hesap, taslak_paket["alicilar_to"], taslak_paket["alicilar_cc"], taslak_paket["alicilar_bcc"],
             konu, govde, taslak_paket["govde_sha256"], ozet, simdi()),
        ).lastrowid
        for e in taslak_ekler:
            db.execute(
                "INSERT INTO paket_eki(paket_id, basvuru_id, belge_id, sira, dosya_adi, mime, belge_surum, bayt_sha256, boyut)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (pid, basvuru_id, e["belge_id"], e["sira"], e["dosya_adi"], e["mime"], e["belge_surum"], e["bayt_sha256"],
                 e["boyut"]),
            )
        paket, ekler = paketi_oku(db, pid)
        if paket_ozeti(paket, ekler) != ozet:
            raise RuntimeError("Paket özeti kayıttan sonra doğrulanamadı")
        if b["durum"] != "incelemede":
            durum_degistir_db(db, basvuru_id, "incelemede", f"paket {pid}", beklenen=b["durum"])
        elif db.execute("SELECT durum FROM basvuru WHERE id=?", (basvuru_id,)).fetchone()["durum"] != "incelemede":
            raise KullaniciHatasi("Başvurunun durumu bu sırada değişti; paket oluşturulmadı, yeniden deneyin")
    if imza_olusturuldu:
        profil_mod.tercihler_kaydet(d, {"belge": {"eposta_imzasi": imza_olusturuldu}})
    paket, ekler = paketi_oku(d.db, pid)
    okunur = _okunur_paket(d, paket, ekler)
    metin_yaz(d.kok / b["klasor"] / f"eposta-paket-{pid}.md", okunur)
    uyari = None if hesap != BAGLI_DEGIL else (
        "Gmail bağlı değil: bu paket onaylansa da gönderilemez. Kullanıcı terminalde 'cv-orkestra-kurulum gmail' "
        "çalıştırabilir ya da paketi elle gönderebilir.")
    return {"paket_id": pid, "paket_kodu": paket_kodu(ozet), "gonderen_hesap": hesap, "kime": to, "cc": cc, "bcc": bcc,
            "konu": konu, "govde": govde,
            "ekler": [{"dosya_adi": e["dosya_adi"], "surum": e["belge_surum"], "boyut": e["boyut"],
                       "yol": str(d.kok / d.db.execute("SELECT pdf_dosya FROM belge WHERE id=?", (e["belge_id"],)).fetchone()[0])}
                      for e in ekler],
            "uyari": uyari, "imza_profilden_olusturuldu": imza_olusturuldu,
            "not": "Paketi kullanıcıya EKSİKSİZ göster. Gönderim için onay_kaydet(paket_kimlikleri) çağrılır; "
                   "onayı kullanıcı Claude Code izin penceresinde verir."
                   + (" E-posta imzası profilden oluşturuldu ve kaydedildi; kullanıcıya bir satırla söyle. Başka bir "
                      "imza isterse tercihler_kaydet ile kaydet ve paketi yeniden kur." if imza_olusturuldu else "")}


def _okunur_paket(d: Depo, paket: Any, ekler: list[Any]) -> str:
    satirlar = [f"# Gönderim paketi {paket['id']} (kod {paket_kodu(paket['paket_sha256'])})", "",
                f"- Gönderen: {paket['gonderen_hesap']}", f"- Kime: {', '.join(json.loads(paket['alicilar_to']))}"]
    if json.loads(paket["alicilar_cc"]):
        satirlar.append(f"- CC: {', '.join(json.loads(paket['alicilar_cc']))}")
    if json.loads(paket["alicilar_bcc"]):
        satirlar.append(f"- BCC: {', '.join(json.loads(paket['alicilar_bcc']))}")
    satirlar += [f"- Konu: {paket['konu']}", "- Ekler:"]
    satirlar += [f"  - {e['dosya_adi']} (sürüm {e['belge_surum']}, {e['boyut']} bayt, sha256 {e['bayt_sha256'][:12]}…)" for e in ekler]
    satirlar += ["", "## Gövde", "", paket["govde"]]
    return "\n".join(satirlar)


# ---------------------------------------------------------------- onay
def _eski_talepleri_kapat(db) -> None:
    for t in db.execute("SELECT id, olusturulma FROM onay_talebi WHERE durum='bekliyor'").fetchall():
        if zaman_coz(simdi()) - zaman_coz(t["olusturulma"]) > timedelta(seconds=ONAY_TALEBI_OMRU_SN):
            db.execute("UPDATE onay_talebi SET durum='suresi_doldu' WHERE id=?", (t["id"],))


def onay_kaydet(d: Depo, paket_kimlikleri: list[int], nonce: str | None = None) -> dict[str, Any]:
    if not nonce:
        raise KullaniciHatasi("Onay yalnızca Claude Code izin penceresinden verilebilir; onay hook'u çalışmadı. Onay oluşturulmadı.")
    with d.islem() as db:
        _eski_talepleri_kapat(db)
        talep = db.execute("SELECT * FROM onay_talebi WHERE nonce=?", (nonce,)).fetchone()
        if talep is None or talep["durum"] != "bekliyor":
            raise KullaniciHatasi("Onay talebi bulunamadı, kullanılmış ya da süresi dolmuş; yeniden onay isteyin")
        talep_paketleri = json.loads(talep["paketler"])
        if sorted(p["paket_id"] for p in talep_paketleri) != sorted(paket_kimlikleri):
            raise KullaniciHatasi("İstenen paketler izin penceresinde gösterilenlerle aynı değil")
        sorunlar, bilgiler = onay_on_kontrol(db, list(paket_kimlikleri))
        if sorunlar:
            raise KullaniciHatasi("Onay oluşturulmadı: " + "; ".join(sorunlar))
        beklenen = {p["paket_id"]: p["paket_sha256"] for p in talep_paketleri}
        for bilgi in bilgiler:
            if bilgi["paket"]["paket_sha256"] != beklenen[bilgi["paket"]["id"]]:
                raise KullaniciHatasi("Paket, izin penceresi gösterildikten sonra değişti; onay oluşturulmadı")
        db.execute("UPDATE onay_talebi SET durum='kullanildi' WHERE id=?", (talep["id"],))
        onay_id = db.execute("INSERT INTO onay(talep_id, zaman, yontem) VALUES (?,?,'claude_code_izin_penceresi')",
                             (talep["id"], simdi())).lastrowid
        basvurular = []
        for bilgi in bilgiler:
            p = bilgi["paket"]
            db.execute("INSERT INTO onay_kalemi(onay_id, paket_id, basvuru_id, paket_sha256) VALUES (?,?,?,?)",
                       (onay_id, p["id"], p["basvuru_id"], p["paket_sha256"]))
            durum_degistir_db(db, p["basvuru_id"], "onaylandi", f"onay #{onay_id}", beklenen="incelemede")
            basvurular.append({"basvuru_id": p["basvuru_id"], "paket_id": p["id"],
                               "sirket": bilgi["basvuru"]["sirket"], "pozisyon": bilgi["basvuru"]["pozisyon"]})
    return {"onay_id": onay_id, "basvurular": basvurular,
            "not": "Her başvuru için eposta_gonder(basvuru_id, onay_id) çağır."}


# ---------------------------------------------------------------- gönderim
def _elle_gonderim(d: Depo, basvuru: dict, paket: Any, ekler: list[Any]) -> str:
    klasor = d.kok / basvuru["klasor"] / "elle-gonderim"
    klasor.mkdir(parents=True, exist_ok=True)
    for e in ekler:
        kaynak = d.kok / d.db.execute("SELECT pdf_dosya FROM belge WHERE id=?", (e["belge_id"],)).fetchone()[0]
        if kaynak.is_file():
            shutil.copy2(kaynak, klasor / e["dosya_adi"])
    metin_yaz(klasor / "eposta.txt", "\n".join([
        f"Kime: {', '.join(json.loads(paket['alicilar_to']))}",
        f"CC: {', '.join(json.loads(paket['alicilar_cc']))}",
        f"BCC: {', '.join(json.loads(paket['alicilar_bcc']))}",
        f"Konu: {paket['konu']}", f"Ekler: {', '.join(e['dosya_adi'] for e in ekler)}", "", paket["govde"]]))
    return str(klasor)


def eposta_gonder(d: Depo, basvuru_id: int, onay_id: int, devam: dict[str, Any] | None = None) -> dict[str, Any]:
    """devam (C37): Google'ın onay sorusuna verilen yanıtla ikinci tur: {"yanitlar": dict | None (onay yok),
    "google_durum": str}. Aynı onay ve aynı deneme kaydıyla sürer; ön kontroller yeniden yapılır."""
    from . import ayarlar

    # ---- A. Ön kontroller (02 §6.1 A); hiçbiri durum değiştirmez
    if ayarlar.mod() != ayarlar.ETKILESIMLI:
        raise KullaniciHatasi("Planlı modda e-posta gönderilemez")
    b = basvuru_getir(d, basvuru_id)
    if b["kanal"] != "eposta":
        raise KullaniciHatasi("Başvuru kanalı e-posta değil")
    beklenen_durum = "gonderiliyor" if devam is not None else "onaylandi"
    if b["durum"] != beklenen_durum:
        raise KullaniciHatasi(f"Başvuru durumu '{b['durum']}'; gönderim yalnızca 'onaylandi' durumunda yapılır")
    db = d.db
    paket = db.execute("SELECT * FROM gonderim_paketi WHERE basvuru_id=? AND gecerli=1", (basvuru_id,)).fetchone()
    if paket is None:
        raise KullaniciHatasi("Geçerli gönderim paketi yok")
    kalem = db.execute("SELECT * FROM onay_kalemi WHERE onay_id=? AND paket_id=?", (onay_id, paket["id"])).fetchone()
    if kalem is None:
        raise KullaniciHatasi("Bu onay, başvurunun geçerli paketini kapsamıyor")
    onceki = db.execute("SELECT id, sonuc, hata FROM gonderim WHERE onay_id=? AND paket_id=?",
                        (onay_id, paket["id"])).fetchone()
    if devam is None and onceki is not None:
        raise KullaniciHatasi("Bu onay bu paket için zaten kullanıldı; yeniden deneme yeni onay ister")
    if devam is not None and (onceki is None or onceki["sonuc"] != "deneniyor" or onceki["hata"] != GOOGLE_ONAYI_BEKLENIYOR):
        raise KullaniciHatasi("Bu onay için bekleyen bir Google onay turu yok; yeniden deneme yeni onay ister")
    paket, ekler = paketi_oku(db, paket["id"])
    ek_baytlari: list[tuple[Any, bytes]] = []
    for e in ekler:
        belge = db.execute("SELECT guncel, pdf_dosya FROM belge WHERE id=?", (e["belge_id"],)).fetchone()
        if belge is None or belge["guncel"] != 1:
            raise KullaniciHatasi(f"Ek '{e['dosya_adi']}' artık güncel belge değil")
        try:
            bayt = (d.kok / belge["pdf_dosya"]).read_bytes()
        except OSError:
            raise KullaniciHatasi(f"Ek '{e['dosya_adi']}' okunamadı; e-posta eksiz gönderilmez") from None
        if sha256_bayt(bayt) != e["bayt_sha256"]:
            raise KullaniciHatasi(f"Ek '{e['dosya_adi']}' onaydan sonra değişti; yeni paket ve onay gerekir")
        ek_baytlari.append((e, bayt))
    if paket_ozeti(paket, ekler) != kalem["paket_sha256"] or paket["paket_sha256"] != kalem["paket_sha256"]:
        raise KullaniciHatasi("Paket onaylanan hâliyle aynı değil; yeni onay gerekir")
    cv = db.execute("SELECT kritik_sorun FROM belge WHERE basvuru_id=? AND tur='cv' AND guncel=1", (basvuru_id,)).fetchone()
    if cv is None or cv["kritik_sorun"] != 0:
        raise KullaniciHatasi("Güncel CV'de çözülmemiş kritik sorun var")
    if sum(len(x) for _, x in ek_baytlari) > GMAIL_EK_SINIRI:
        raise KullaniciHatasi("Eklerin toplamı 25 MB sınırını aşıyor")
    hesap = gmail.bagli_hesap()
    if devam is not None:
        gid = onceki["id"]
        if hesap is None or hesap.lower() != paket["gonderen_hesap"].lower():
            return _sonuc(d, gid, basvuru_id, "reddedildi", "gonderim_hatasi",
                          hata="Gmail bağlantısı onay turu sırasında değişti; gönderilmedi")
        if devam.get("yanitlar") is None:
            return _sonuc(d, gid, basvuru_id, "reddedildi", "gonderim_hatasi",
                          hata="Kullanıcı Google'ın gönderim onayını vermedi; e-posta gönderilmedi")
        with d.islem() as idb:  # bekleme notu atomik kalkar: aynı turu ikinci kez sürdürmek mümkün olmaz
            if idb.execute("UPDATE gonderim SET hata=NULL WHERE id=? AND sonuc='deneniyor' AND hata=?",
                           (gid, GOOGLE_ONAYI_BEKLENIYOR)).rowcount != 1:
                raise KullaniciHatasi("Google onay turu artık geçerli değil; yeniden deneme yeni onay ister")
        return _gmail_cagrisi(d, gid, basvuru_id, paket, ek_baytlari, devam)
    if hesap is None:
        klasor = _elle_gonderim(d, b, paket, ekler)
        # C33: onay tüketilir. Yoksa kullanıcı elle gönderdikten sonra bağlantı dönünce aynı onayla ikinci kez gidebilirdi.
        with d.islem() as idb:
            durum_degistir_db(idb, basvuru_id, "elle_basvurulacak",
                              f"onay #{onay_id}: Gmail bağlı değil, elle gönderim klasörü hazırlandı", beklenen="onaylandi")
        return {"gonderildi": False, "neden": "Gmail bağlı değil", "elle_gonderim_klasoru": klasor,
                "basvuru_durumu": "elle_basvurulacak",
                "not": "Başvuru gönderilmiş sayılmadı ve bu onay bir daha kullanılamaz. Kullanıcı paketi elle gönderip "
                       "'gönderdim' derse durum_degistir(basvuruldu). Gmail'i bağlayıp otomatik göndermek isterse "
                       "paket_olustur ile paketi yeniden oluştur, göster ve yeniden onaylat."}
    if hesap.lower() != paket["gonderen_hesap"].lower():
        raise KullaniciHatasi(f"Bağlı Gmail hesabı ({hesap}) paketteki gönderenden ({paket['gonderen_hesap']}) farklı. "
                              "Paketi aynı alıcı, konu, gövde ve eklerle paket_olustur ile yeniden oluştur (bekleyenler "
                              "aracındaki 'paket' alanları), kullanıcıya göster ve yeniden onaylat")

    # ---- B. Atomik kilit: dışarıya yalnızca bir çağrı çıkar
    with d.islem() as idb:
        guncellenen = idb.execute("UPDATE basvuru SET durum='gonderiliyor' WHERE id=? AND durum='onaylandi'", (basvuru_id,))
        if guncellenen.rowcount != 1:
            raise KullaniciHatasi("Başka bir istek bu başvuruyu gönderiyor ya da durum değişti")
        idb.execute("INSERT INTO durum_gecmisi(basvuru_id, eski, yeni, zaman, neden) VALUES (?,?,?,?,?)",
                    (basvuru_id, "onaylandi", "gonderiliyor", simdi(), f"onay #{onay_id}"))
        gid = idb.execute("INSERT INTO gonderim(basvuru_id, paket_id, onay_id, baslangic) VALUES (?,?,?,?)",
                          (basvuru_id, paket["id"], onay_id, simdi())).lastrowid
    return _gmail_cagrisi(d, gid, basvuru_id, paket, ek_baytlari, None)


def _gmail_cagrisi(d: Depo, gid: int, basvuru_id: int, paket: Any, ek_baytlari: list[tuple[Any, bytes]],
                   devam: dict[str, Any] | None) -> dict[str, Any]:
    # ---- C. Gmail MCP çağrısı ve sınıflandırma
    alanlar = {
        "to": json.loads(paket["alicilar_to"]), "cc": json.loads(paket["alicilar_cc"]),
        "bcc": json.loads(paket["alicilar_bcc"]), "subject": paket["konu"], "body": paket["govde"],
        "includeSignature": False,
        "attachments": [{"filename": e["dosya_adi"], "mimeType": e["mime"], "content": base64.b64encode(x).decode("ascii")}
                        for e, x in ek_baytlari],
    }
    for bos in ("cc", "bcc"):
        if not alanlar[bos]:
            del alanlar[bos]
    try:
        if devam is not None:
            with gmail.onay_devami(devam["yanitlar"], devam.get("google_durum")):
                yanit = gmail.gonder(alanlar)
        else:
            yanit = gmail.gonder(alanlar)
    except gmail.OnayGerekli as e:
        # İleti gitmedi; soru istemciye iletilecek. Deneme ve kilit açık kalır, kayıt notla işaretlenir.
        with d.islem() as idb:
            idb.execute("UPDATE gonderim SET hata=? WHERE id=? AND sonuc='deneniyor'", (GOOGLE_ONAYI_BEKLENIYOR, gid))
        return {"onay_gerekli": True, "gonderim_id": gid, "istekler": e.istekler, "google_durum": e.durum,
                "basvuru_durumu": "gonderiliyor",
                "not": "E-posta henüz GÖNDERİLMEDİ: Google kullanıcı onayı istiyor."}
    except gmail.GonderimOncesiHata as e:
        return _sonuc(d, gid, basvuru_id, "reddedildi", "gonderim_hatasi", hata=f"Gönderilmedi: {e}")
    except gmail.KesinRet as e:
        return _sonuc(d, gid, basvuru_id, "reddedildi", "gonderim_hatasi", hata=str(e))
    except Exception as e:  # noqa: BLE001 — BelirsizSonuc ve beklenmeyen her şey
        return _sonuc(d, gid, basvuru_id, "belirsiz", "sonuc_belirsiz", hata=f"{type(e).__name__}: {e}")
    return _sonuc(d, gid, basvuru_id, "basarili", "gonderildi", yanit=yanit)


# ---------------------------------------------------------------- deneme gönderimi (C51)
def deneme_gonder(d: Depo, basvuru_id: int, alici: str, pencere_ozeti: str | None = None,
                  devam: dict[str, Any] | None = None) -> dict[str, Any]:
    """C51 (canlı deneme #13): başvuru belgelerini bir deneme adresine gönderir. Başvurunun durumu ve kanalı
    değişmez, gönderim/onay kaydı oluşmaz; durum geçmişine yalnızca "deneme gönderimi" notu düşülür. Onay,
    'deneme' hook'unun açtığı izin penceresidir (izin penceresi olmayan modlarda hook reddeder).
    pencere_ozeti: hook'un gösterdiği pencere metninin özeti (updatedInput); içerik pencerede gösterilenle aynı
    değilse ya da pencere açılmadıysa gönderilmez.
    devam: Google'ın onay sorusuna verilen yanıtla ikinci tur (eposta_gonder'deki gibi)."""
    from . import ayarlar
    from .paket_ozeti import deneme_icerigi, deneme_pencere_metni

    if ayarlar.mod() != ayarlar.ETKILESIMLI:
        raise KullaniciHatasi("Planlı modda e-posta gönderilemez")
    adres = _alicilar([alici], "deneme alıcısı")[0]
    sorunlar, icerik = deneme_icerigi(d.db, basvuru_id)
    if sorunlar or icerik is None:
        raise KullaniciHatasi("Deneme gönderilmedi: " + "; ".join(sorunlar))
    if devam is None and pencere_ozeti != sha256_metin(deneme_pencere_metni(icerik, adres)):
        raise KullaniciHatasi("Deneme gönderilmedi: izin penceresi açılmadı ya da penceredeki içerik değişti. "
                              "Aracı yeniden çağır; kullanıcı yeni pencerede onaylasın.")
    ek_baytlari = []
    for belge in icerik["ekler"]:
        try:
            bayt = (d.kok / belge["pdf_dosya"]).read_bytes()
        except OSError:
            raise KullaniciHatasi(f"Ek '{belge['ek_dosya_adi']}' okunamadı; deneme gönderilmedi") from None
        if sha256_bayt(bayt) != belge["bayt_sha256"]:
            raise KullaniciHatasi(f"Ek '{belge['ek_dosya_adi']}' diskte değişmiş; belgeyi yeniden oluşturun")
        ek_baytlari.append((belge, bayt))
    if sum(len(x) for _, x in ek_baytlari) > GMAIL_EK_SINIRI:
        raise KullaniciHatasi("Eklerin toplamı 25 MB sınırını aşıyor")
    hesap = gmail.bagli_hesap()
    if hesap is None:
        raise KullaniciHatasi("Gmail bağlı değil; deneme e-postası gönderilemez. Kullanıcı terminalde "
                              "'cv-orkestra-kurulum gmail' çalıştırabilir.")
    alanlar = {"to": [adres], "subject": icerik["konu"], "body": icerik["govde"], "includeSignature": False,
               "attachments": [{"filename": b["ek_dosya_adi"] or Path(b["pdf_dosya"]).name,
                                "mimeType": b["mime"] or "application/pdf",
                                "content": base64.b64encode(x).decode("ascii")} for b, x in ek_baytlari]}
    if devam is not None and devam.get("yanitlar") is None:
        return _deneme_kaydi(d, basvuru_id, adres, "gonderilmedi", "Kullanıcı Google'ın gönderim onayını vermedi")
    try:
        if devam is not None:
            with gmail.onay_devami(devam["yanitlar"], devam.get("google_durum")):
                yanit = gmail.gonder(alanlar)
        else:
            yanit = gmail.gonder(alanlar)
    except gmail.OnayGerekli as e:
        return {"onay_gerekli": True, "istekler": e.istekler, "google_durum": e.durum,
                "not": "Deneme e-postası henüz GÖNDERİLMEDİ: Google kullanıcı onayı istiyor."}
    except (gmail.GonderimOncesiHata, gmail.KesinRet) as e:
        return _deneme_kaydi(d, basvuru_id, adres, "gonderilmedi", str(e))
    except Exception as e:  # noqa: BLE001 — BelirsizSonuc ve beklenmeyen her şey
        return _deneme_kaydi(d, basvuru_id, adres, "belirsiz", f"{type(e).__name__}: {e}")
    return _deneme_kaydi(d, basvuru_id, adres, "basarili", None, hesap, yanit)


def _deneme_kaydi(d: Depo, basvuru_id: int, adres: str, sonuc: str, hata: str | None, hesap: str | None = None,
                  yanit: dict | None = None) -> dict[str, Any]:
    with d.islem() as db:  # durum aynı kalır; geçmişte görünsün diye eski = yeni ile not
        durum = db.execute("SELECT durum FROM basvuru WHERE id=?", (basvuru_id,)).fetchone()["durum"]
        db.execute("INSERT INTO durum_gecmisi(basvuru_id, eski, yeni, zaman, neden) VALUES (?,?,?,?,?)",
                   (basvuru_id, durum, durum, simdi(), f"deneme gönderimi → {adres}: {sonuc}"[:300]))
    notlar = {
        "basarili": "Deneme e-postası gönderildi. Başvuru GÖNDERİLMİŞ SAYILMAZ; durumu ve kanalı değişmedi.",
        "gonderilmedi": "Deneme e-postası GÖNDERİLMEDİ.",
        "belirsiz": "Sonuç bilinmiyor: kullanıcı Gmail Gönderilenler klasörüne baksın. Deneme olduğu için başvuru "
                    "kaydı etkilenmedi; gerekirse yeniden deneme gönderilebilir.",
    }
    return {"deneme": True, "sonuc": sonuc, "alici": adres, "gonderen_hesap": hesap, "hata": hata,
            "basvuru_durumu": durum, "view_url": (yanit or {}).get("viewUrl"), "not": notlar[sonuc]}


def _sonuc(d: Depo, gid: int, basvuru_id: int, sonuc: str, durum: str, hata: str | None = None,
           yanit: dict | None = None) -> dict[str, Any]:
    with d.islem() as db:
        db.execute(
            "UPDATE gonderim SET sonuc=?, bitis=?, hata=?, saglayici_mesaj_id=?, saglayici_thread_id=?, view_url=? WHERE id=?",
            (sonuc, simdi(), hata, (yanit or {}).get("id"), (yanit or {}).get("threadId"), (yanit or {}).get("viewUrl"), gid),
        )
        durum_degistir_db(db, basvuru_id, durum, f"gönderim #{gid}: {sonuc}", beklenen="gonderiliyor")
    notlar = {
        "basarili": "E-posta gönderildi ve geçmişe kaydedildi.",
        "reddedildi": "E-posta GÖNDERİLMEDİ. Yeniden deneme yeni onay ister.",
        "belirsiz": "Sonuç bilinmiyor. Otomatik yeniden gönderim YAPILMAZ: kullanıcıdan Gmail Gönderilenler klasörüne "
                    "bakmasını iste ve yanıtını belirsiz_sonucu_coz ile kaydet.",
    }
    return {"gonderim_id": gid, "sonuc": sonuc, "basvuru_durumu": durum, "hata": hata,
            "view_url": (yanit or {}).get("viewUrl"), "not": notlar[sonuc]}
