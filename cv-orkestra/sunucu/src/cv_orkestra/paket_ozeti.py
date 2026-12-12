"""Gönderim paketinin kanonik özeti, onay ön kontrolleri ve izin penceresi metni.

Yalnızca standart kütüphane: onay hook'u (betik olarak) ve sunucu aynı kodu kullanır.
Böylece kullanıcının izin penceresinde gördüğü özet ile sunucunun doğruladığı özet
aynı tanımdan üretilir (01 §4.1, 02 §6.1 A5).
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .ortak import sha256_metin

# Hook'un açtığı onay talebinin geçerlilik süresi. Asıl koruma tek kullanımlık, paket özetine bağlı
# nonce'tur; süre, unutulmuş eski pencerelerin kullanılmasını önler. 120 sn canlı denemede
# (03 §6, C16) kullanıcının pencereye ulaşmasına yetmedi.
ONAY_TALEBI_OMRU_SN = 600
BAGLI_DEGIL = "bagli-degil"  # Gmail bağlı değilken oluşturulan paketin gönderen alanı
GMAIL_EK_SINIRI = 25 * 1024 * 1024


def kanonik(paket: Any, ekler: list[Any]) -> dict[str, Any]:
    return {
        "gonderen_hesap": paket["gonderen_hesap"],
        "alicilar_to": json.loads(paket["alicilar_to"]),
        "alicilar_cc": json.loads(paket["alicilar_cc"]),
        "alicilar_bcc": json.loads(paket["alicilar_bcc"]),
        "konu": paket["konu"],
        "govde_sha256": paket["govde_sha256"],
        "ekler": [
            {"sira": e["sira"], "dosya_adi": e["dosya_adi"], "mime": e["mime"], "belge_id": e["belge_id"],
             "belge_surum": e["belge_surum"], "bayt_sha256": e["bayt_sha256"], "boyut": e["boyut"]}
            for e in sorted(ekler, key=lambda x: x["sira"])
        ],
    }


def paket_ozeti(paket: Any, ekler: list[Any]) -> str:
    return sha256_metin(json.dumps(kanonik(paket, ekler), ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def paket_kodu(paket_sha256: str) -> str:
    """Kullanıcının pencerede ve sohbette karşılaştırabileceği kısa kod."""
    return f"{paket_sha256[:4]}-{paket_sha256[4:8]}".upper()


def paketi_oku(db: sqlite3.Connection, paket_id: int) -> tuple[Any, list[Any]]:
    paket = db.execute("SELECT * FROM gonderim_paketi WHERE id=?", (paket_id,)).fetchone()
    if paket is None:
        return None, []
    ekler = db.execute("SELECT * FROM paket_eki WHERE paket_id=? ORDER BY sira", (paket_id,)).fetchall()
    return paket, list(ekler)


def onay_on_kontrol(db: sqlite3.Connection, paket_kimlikleri: list[Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Onaya sunulabilirlik. (sorunlar, paket bilgileri) döndürür."""
    sorunlar: list[str] = []
    bilgiler: list[dict[str, Any]] = []
    if not isinstance(paket_kimlikleri, list) or not paket_kimlikleri:
        return ["En az bir paket kimliği gerekir"], []
    if len(set(map(str, paket_kimlikleri))) != len(paket_kimlikleri):
        return ["Aynı paket iki kez verilmiş"], []
    for pid in paket_kimlikleri:
        if not isinstance(pid, int) or isinstance(pid, bool):
            sorunlar.append(f"Geçersiz paket kimliği: {pid!r}")
            continue
        paket, ekler = paketi_oku(db, pid)
        if paket is None:
            sorunlar.append(f"Paket {pid} yok")
            continue
        if paket["gecerli"] != 1:
            sorunlar.append(f"Paket {pid} artık geçerli değil (yeni belge ya da paket oluşturulmuş)")
            continue
        b = db.execute(
            "SELECT b.id, b.durum, b.kanal, i.sirket, i.pozisyon FROM basvuru b JOIN ilan i ON i.id=b.ilan_id WHERE b.id=?",
            (paket["basvuru_id"],),
        ).fetchone()
        if b["kanal"] != "eposta":
            sorunlar.append(f"Paket {pid}: başvuru kanalı e-posta değil")
        if b["durum"] != "incelemede":
            sorunlar.append(f"Paket {pid}: başvuru durumu '{b['durum']}' (onay için 'incelemede' olmalı)")
        cv = db.execute(
            "SELECT kritik_sorun FROM belge WHERE basvuru_id=? AND tur='cv' AND guncel=1", (b["id"],)
        ).fetchone()
        if cv is None or cv["kritik_sorun"] != 0:
            sorunlar.append(f"Paket {pid}: güncel CV'de çözülmemiş kritik sorun var ya da CV yok")
        for e in ekler:
            belge = db.execute("SELECT guncel FROM belge WHERE id=?", (e["belge_id"],)).fetchone()
            if belge is None or belge["guncel"] != 1:
                sorunlar.append(f"Paket {pid}: ek '{e['dosya_adi']}' artık güncel belge değil")
        if paket_ozeti(paket, ekler) != paket["paket_sha256"]:
            sorunlar.append(f"Paket {pid}: kayıtlı özet içerikle eşleşmiyor")
        bilgiler.append({"paket": paket, "ekler": ekler, "basvuru": b})
    return sorunlar, bilgiler


# ---------------------------------------------------------------- deneme gönderimi (C51, canlı deneme #13)
# Kullanıcı belgeleri görmek için kendine (ya da istediği bir adrese) deneme e-postası atar. Gerçek gönderim
# yolunun (paket → onay → eposta_gonder) aksine başvurunun durumu ve kanalı değişmez; geçmişe yalnızca not düşülür.
# İçerik hook (izin penceresi) ve sunucu için aynı işlevden üretilir: pencerede görülen, gönderilenle aynıdır.
DENEME_ONEKI = "[DENEME] "
DENEME_NOTU = ("Bu bir deneme e-postasıdır: CV Orkestra ile hazırlanan başvuru belgelerinin alıcıya nasıl göründüğünü "
               "görmek için gönderildi. Başvuru gönderilmedi; başvuru kaydı değişmedi.")


def deneme_icerigi(db: sqlite3.Connection, basvuru_id: Any) -> tuple[list[str], dict[str, Any] | None]:
    """(sorunlar, içerik). Başvurunun geçerli e-posta paketi varsa onun konusu, gövdesi ve ekleri kullanılır (gerçek
    e-postanın görünüşü denenir); yoksa güncel CV ve varsa güncel ön yazı kısa bir açıklamayla gönderilir."""
    if not isinstance(basvuru_id, int) or isinstance(basvuru_id, bool):
        return [f"Geçersiz başvuru kimliği: {basvuru_id!r}"], None
    b = db.execute("SELECT b.id, b.durum, b.kanal, i.sirket, i.pozisyon FROM basvuru b JOIN ilan i ON i.id=b.ilan_id "
                   "WHERE b.id=?", (basvuru_id,)).fetchone()
    if b is None:
        return [f"Başvuru {basvuru_id} yok"], None
    cv = db.execute("SELECT * FROM belge WHERE basvuru_id=? AND tur='cv' AND guncel=1", (basvuru_id,)).fetchone()
    if cv is None or not cv["pdf_dosya"]:
        return ["Bu başvurunun güncel CV'si yok; önce CV hazırlanmalı"], None
    if cv["kritik_sorun"]:
        return [f"Güncel CV'de {cv['kritik_sorun']} çözülmemiş kritik sorun var"], None
    paket = db.execute("SELECT * FROM gonderim_paketi WHERE basvuru_id=? AND gecerli=1", (basvuru_id,)).fetchone()
    ekler: list[Any] = []
    if paket is not None:
        for e in db.execute("SELECT belge_id FROM paket_eki WHERE paket_id=? ORDER BY sira", (paket["id"],)).fetchall():
            belge = db.execute("SELECT * FROM belge WHERE id=? AND guncel=1", (e["belge_id"],)).fetchone()
            if belge is None:  # paket eskimiş: güncel belgelerle sade deneme
                paket, ekler = None, []
                break
            ekler.append(belge)
    if paket is not None:
        konu, govde = paket["konu"], f"{DENEME_NOTU}\n\n— — —\n\n{paket['govde']}"
    else:
        ekler = [cv] + list(db.execute("SELECT * FROM belge WHERE basvuru_id=? AND tur='on_yazi' AND guncel=1 "
                                       "AND pdf_dosya IS NOT NULL", (basvuru_id,)).fetchall())
        konu = f"{b['sirket']} — {b['pozisyon']}: başvuru belgeleri"
        govde = f"{DENEME_NOTU}\n\nBaşvuru: {b['sirket']} — {b['pozisyon']}\nEkler: " + ", ".join(
            str(x["ek_dosya_adi"] or _dosya_adi(x["pdf_dosya"])) for x in ekler)
    return [], {"basvuru": b, "konu": DENEME_ONEKI + konu, "govde": govde + "\n", "ekler": ekler,
                "gercek_paket": paket is not None}


def _dosya_adi(yol: str) -> str:
    return str(yol).replace("\\", "/").rsplit("/", 1)[-1]


def deneme_pencere_metni(icerik: dict[str, Any], alici: str) -> str:
    b = icerik["basvuru"]
    satirlar = [
        "CV Orkestra: DENEME e-postası GÖNDERİLECEK. Başvuru gönderilmiş sayılmaz; başvurunun durumu ve kanalı "
        "değişmez. İzin vermek bu deneme gönderimini onaylar.",
        "",
        f"Başvuru: {b['sirket']} — {b['pozisyon']} (durum: {b['durum']})",
        f"Kime: {alici}",
        f"Konu: {icerik['konu']}",
    ]
    for e in icerik["ekler"]:
        satirlar.append(f"Ek: {e['ek_dosya_adi'] or _dosya_adi(e['pdf_dosya'])} (sürüm {e['surum']}, "
                        f"{max(1, round(e['boyut'] / 1024))} KB)")
    govde = " ".join(icerik["govde"].split())
    satirlar.append(f"Gövde: {govde[:220]}{'…' if len(govde) > 220 else ''}")
    if not icerik["gercek_paket"]:
        satirlar.append("(Bu başvurunun e-posta paketi yok: güncel belgeler kısa bir açıklamayla gönderilecek.)")
    return "\n".join(satirlar)


def _liste(json_metin: str) -> str:
    return ", ".join(json.loads(json_metin)) or "—"


def pencere_metni(bilgiler: list[dict[str, Any]]) -> str:
    """Claude Code izin penceresinde gösterilecek, veritabanından üretilmiş özet."""
    elle = sum(1 for b in bilgiler if b["paket"]["gonderen_hesap"] == BAGLI_DEGIL)
    gidecek = len(bilgiler) - elle
    if elle == 0:
        baslik = f"CV Orkestra: {gidecek} başvuru e-postası GÖNDERİLECEK. İzin vermek gönderimi onaylar."
    elif gidecek == 0:
        baslik = (f"CV Orkestra: Gmail bağlı değil; e-posta GÖNDERİLMEYECEK. İzin vermek, {elle} başvurunun "
                  "e-postasının ve eklerinin elle gönderim için bir klasöre hazırlanmasını onaylar.")
    else:
        baslik = (f"CV Orkestra: {gidecek} başvuru e-postası GÖNDERİLECEK; {elle} başvuru Gmail bağlı değilken "
                  "hazırlandığı için gönderilmeyecek, elle gönderim klasörüne konacak. İzin vermek bunları onaylar.")
    satirlar = [baslik, f"Bu onay {ONAY_TALEBI_OMRU_SN // 60} dakika geçerlidir ve yalnızca bir kez kullanılabilir."]
    for i, bilgi in enumerate(bilgiler, start=1):
        p, b = bilgi["paket"], bilgi["basvuru"]
        satirlar += [
            "",
            f"[{i}] {b['sirket']} — {b['pozisyon']}  (paket kodu {paket_kodu(p['paket_sha256'])})",
            "    Gönderen: Gmail bağlı değil (gönderilmez, elle gönderim klasörü hazırlanır)"
            if p["gonderen_hesap"] == BAGLI_DEGIL else f"    Gönderen: {p['gonderen_hesap']}",
            f"    Kime: {_liste(p['alicilar_to'])}",
        ]
        if json.loads(p["alicilar_cc"]):
            satirlar.append(f"    CC: {_liste(p['alicilar_cc'])}")
        if json.loads(p["alicilar_bcc"]):
            satirlar.append(f"    BCC: {_liste(p['alicilar_bcc'])}")
        satirlar.append(f"    Konu: {p['konu']}")
        for e in bilgi["ekler"]:
            satirlar.append(f"    Ek: {e['dosya_adi']} (sürüm {e['belge_surum']}, {max(1, round(e['boyut'] / 1024))} KB)")
        govde = " ".join(p["govde"].split())
        satirlar.append(f"    Gövde: {govde[:160]}{'…' if len(govde) > 160 else ''}")
    return "\n".join(satirlar)
