"""Profil ve tercihler (02 §3, §4).

Onay kuralları:
- `dogrulandi` alanını model belirleyemez. Taslak kaydedilirken, onaylı profildekiyle
  birebir aynı olmayan her üst kayıt `dogrulandi: false` yapılır.
- `profil_onayla`, kullanıcıya gösterilen taslak sürümünü ister; taslak değiştiyse reddeder.
- Maddeler onayı üst kayıttan alır (onay kalıtımı).
"""

from __future__ import annotations

import copy
import re
import shutil
from datetime import date
from pathlib import Path
from typing import Any

from .depo import Depo
from .ortak import KullaniciHatasi, json_oku, json_yaz, sadelestir, simdi

SEMA_SURUMU = 1
LISTE_BOLUMLERI = ("egitim", "deneyim", "projeler", "beceriler", "diller", "sertifikalar")
ONEKLER = {"egitim": "egt", "deneyim": "dny", "projeler": "prj", "beceriler": "bcr", "diller": "dil", "sertifikalar": "srt"}
KIMLIK_DESENI = re.compile(r"^[a-z]{3}-[a-z0-9][a-z0-9-]*$")


# ---------------------------------------------------------------- doğrulama
def kimlik_sorunlari(profil: dict[str, Any]) -> list[str]:
    """Kimlik biçimi, tekilliği ve başvuru bütünlüğü (02 §3.2)."""
    sorunlar: list[str] = []
    tanimli: set[str] = set()
    beceriler: set[str] = set()
    for bolum in LISTE_BOLUMLERI:
        ogeler = profil.get(bolum) or []
        if not isinstance(ogeler, list):
            sorunlar.append(f"{bolum} bir liste olmalı")
            continue
        for oge in ogeler:
            kimlik = oge.get("id") if isinstance(oge, dict) else None
            if not kimlik or not KIMLIK_DESENI.match(kimlik):
                sorunlar.append(f"{bolum}: geçersiz kimlik {kimlik!r}")
                continue
            if not kimlik.startswith(ONEKLER[bolum] + "-"):
                sorunlar.append(f"{bolum}: {kimlik} '{ONEKLER[bolum]}-' ile başlamalı")
            if kimlik in tanimli:
                sorunlar.append(f"Kimlik iki kez kullanılmış: {kimlik}")
            tanimli.add(kimlik)
            if bolum == "beceriler":
                beceriler.add(kimlik)
            for madde in oge.get("maddeler") or []:
                mk = madde.get("id")
                if not mk or not re.fullmatch(re.escape(kimlik) + r"-m\d+", mk):
                    sorunlar.append(f"{kimlik}: madde kimliği '{kimlik}-m<sıra>' biçiminde olmalı ({mk!r})")
                    continue
                if mk in tanimli:
                    sorunlar.append(f"Kimlik iki kez kullanılmış: {mk}")
                tanimli.add(mk)
    for bolum in LISTE_BOLUMLERI:
        for oge in profil.get(bolum) or []:
            if not isinstance(oge, dict):
                continue
            for b in oge.get("teknolojiler") or []:
                if b not in beceriler:
                    sorunlar.append(f"{oge.get('id')}: teknolojiler içinde tanımsız beceri {b}")
            for k in oge.get("kanit") or []:
                if k not in tanimli:
                    sorunlar.append(f"{oge.get('id')}: kanit içinde tanımsız kimlik {k}")
            for madde in oge.get("maddeler") or []:
                for b in madde.get("beceri_idleri") or []:
                    if b not in beceriler:
                        sorunlar.append(f"{madde.get('id')}: beceri_idleri içinde tanımsız beceri {b}")
    return sorunlar


# 02 §3.1: (zorunlu alanlar, isteğe bağlı alanlar). Ajan şemayı tahmin ederse (ör. diller.ad,
# egitim.gno) CV'de alanlar sessizce boş kalıyordu; bu yüzden bilinmeyen alan reddedilir.
_ORTAK = {"kaynak", "dogrulandi"}
# İngilizce CV'de basılan başlık alanlarının kullanıcı onaylı karşılıkları (isteğe bağlı, "<alan>_en").
# Ajan uydurmasın diye kod çevirmez; bu alanlar da profil onayından geçer.
EN_ALANLARI = {"egitim": {"bolum"}, "deneyim": {"unvan"}, "projeler": {"ad"}, "beceriler": {"ad"},
               "diller": {"dil", "seviye"}, "sertifikalar": {"ad"}}
ALANLAR: dict[str, tuple[set[str], set[str]]] = {
    "kisisel": ({"ad_soyad", "eposta"}, {"telefon", "sehir", "ulke", "baglantilar", "dogrulandi"}),
    "egitim": ({"id", "kurum", "bolum", "derece"},
               {"baslangic", "bitis", "bitis_beklenen", "not_ortalamasi", "sehir"} | _ORTAK),
    "deneyim": ({"id", "kurum", "unvan", "tur"}, {"sehir", "baslangic", "bitis", "maddeler"} | _ORTAK),
    "projeler": ({"id", "ad", "tur"},
                 {"aciklama", "teknolojiler", "tamamlanma", "github", "maddeler", "baslangic", "bitis"} | _ORTAK),
    "beceriler": ({"id", "ad", "kategori"}, {"kanit"} | _ORTAK),
    "diller": ({"id", "dil", "seviye"}, {"belge"} | _ORTAK),
    "sertifikalar": ({"id", "ad"}, {"kurum", "tarih", "url"} | _ORTAK),
}
for _bolum, _alanlar in EN_ALANLARI.items():
    ALANLAR[_bolum][1].update(f"{a}_en" for a in _alanlar)
MADDE_ALANLARI = ({"id", "metin"}, {"beceri_idleri"})
# C33: CV'lerde çoğu zaman yazmayan zorunlu alanlar. Taslakta boş kalabilir (ajan uydurmasın, taslak reddedilmesin);
# kullanıcıya onaydan önce sorulur, profil_onayla boşsa reddeder.
ONAYDA_ZORUNLU: dict[str, set[str]] = {"kisisel": {"eposta"}, "egitim": {"bolum", "derece"}, "deneyim": {"tur"},
                                       "projeler": {"tur"}, "beceriler": {"kategori"}, "diller": {"seviye"}}
UST_ALANLAR = {"sema_surumu", "profil_surumu", "durum", "olusturulma", "guncellenme", "kisisel", *LISTE_BOLUMLERI,
               "eksik_alanlar", "kaynak_dosya", "taslak_surumu"}
SECENEKLER = {
    ("egitim", "derece"): {"onlisans", "lisans", "yuksek_lisans", "doktora"},
    ("deneyim", "tur"): {"staj", "tam_zamanli", "yari_zamanli", "gonullu", "serbest"},
    ("projeler", "tur"): {"kisisel", "ekip", "ders", "staj"},
    ("projeler", "tamamlanma"): {"fikir", "gelistiriliyor", "calisiyor", "tamamlandi"},
    ("beceriler", "kategori"): {"programlama_dili", "cerceve", "veritabani", "arac", "diger"},
    ("*", "kaynak"): {"cv", "github", "kullanici"},
}


def _kayit_alanlari(yer: str, kayit: Any, zorunlu: set[str], izinli: set[str], bolum: str) -> list[str]:
    if not isinstance(kayit, dict):
        return [f"{yer}: nesne olmalı"]
    sorunlar = []
    for alan in sorted(zorunlu - {k for k, v in kayit.items() if v not in (None, "", [])}):
        sorunlar.append(f"{yer}: zorunlu alan '{alan}' eksik ya da boş")
    for alan in sorted(set(kayit) - zorunlu - izinli):
        sorunlar.append(f"{yer}: bilinmeyen alan '{alan}' (izinli: {', '.join(sorted(zorunlu | izinli))})")
    for (b, alan), degerler in SECENEKLER.items():
        if b in (bolum, "*") and kayit.get(alan) is not None and kayit.get(alan) not in degerler:
            sorunlar.append(f"{yer}: '{alan}' = {kayit.get(alan)!r} geçersiz (geçerli: {', '.join(sorted(degerler))})")
    return sorunlar


def _alanlar(bolum: str, taslak: bool) -> tuple[set[str], set[str]]:
    zorunlu, izinli = ALANLAR[bolum]
    if not taslak:
        return zorunlu, izinli
    ertelenen = ONAYDA_ZORUNLU.get(bolum, set())
    return zorunlu - ertelenen, izinli | ertelenen


def alan_sorunlari(profil: dict[str, Any], taslak: bool = False) -> list[str]:
    """Alan adları ve seçenek değerleri 02 §3.1'e uyuyor mu. taslak=True: ONAYDA_ZORUNLU alanlar boş olabilir."""
    sorunlar = [f"bilinmeyen üst düzey alan '{a}'" for a in sorted(set(profil) - UST_ALANLAR)]
    sorunlar += _kayit_alanlari("kisisel", profil.get("kisisel"), *_alanlar("kisisel", taslak), "kisisel")
    for bolum in LISTE_BOLUMLERI:
        for i, oge in enumerate(profil.get(bolum) or []):
            yer = f"{bolum}[{i}]" + (f" ({oge.get('id')})" if isinstance(oge, dict) else "")
            sorunlar += _kayit_alanlari(yer, oge, *_alanlar(bolum, taslak), bolum)
            for j, madde in enumerate((oge.get("maddeler") if isinstance(oge, dict) else None) or []):
                sorunlar += _kayit_alanlari(f"{yer}.maddeler[{j}]", madde, *MADDE_ALANLARI, "madde")
    return sorunlar


def onaydan_once_sorulacak(profil: dict[str, Any]) -> list[str]:
    """Taslakta boş bırakılmış, onay için gereken alanlar: ["projeler[0] (prj-x).tur", ...]."""
    eksik = [f"kisisel.{a}" for a in sorted(ONAYDA_ZORUNLU["kisisel"]) if _bos((profil.get("kisisel") or {}).get(a))]
    for bolum in LISTE_BOLUMLERI:
        for i, oge in enumerate(profil.get(bolum) or []):
            if isinstance(oge, dict):
                eksik += [f"{bolum}[{i}] ({oge.get('id')}).{a}" for a in sorted(ONAYDA_ZORUNLU.get(bolum, ())) if _bos(oge.get(a))]
    return eksik


def etkin_dogrulanmis(profil: dict[str, Any] | None) -> dict[str, bool]:
    """Her kimlik için CV'de kullanılabilir mi (02 §3.2 etkin doğrulama)."""
    sonuc: dict[str, bool] = {}
    if not profil:
        return sonuc
    onayli = profil.get("durum") == "onayli"
    for bolum in LISTE_BOLUMLERI:
        for oge in profil.get(bolum) or []:
            gecerli = onayli and oge.get("dogrulandi") is True
            sonuc[oge["id"]] = gecerli
            for madde in oge.get("maddeler") or []:
                sonuc[madde["id"]] = gecerli
    return sonuc


def _kayit_haritasi(profil: dict[str, Any] | None) -> dict[str, dict]:
    if not profil:
        return {}
    return {o["id"]: o for b in LISTE_BOLUMLERI for o in profil.get(b) or [] if isinstance(o, dict) and "id" in o}


def _maddeleri_temizle(kayit: dict) -> None:
    """Maddelerin kendi doğrulama alanı yoktur; üst kaydın onayını devralır (etkin_dogrulanmis).
    Modelin maddeye yazdığı 'dogrulandi' atılır; yoksa onaydan sonra yanıltıcı biçimde false kalır."""
    for madde in kayit.get("maddeler") or []:
        if isinstance(madde, dict):
            madde.pop("dogrulandi", None)


# ---------------------------------------------------------------- CV'yi yeniden yükleme (C31)
# CV'den yeniden çıkarılan taslak önceki onaylı profilin yerine geçiyordu; kullanıcının daha önce
# verdiği yanıtlar (proje türü, İngilizce karşılıklar, GitHub'dan eklenenler) kayboluyor ve yeniden
# soruluyordu. Taşınmayanlar: kimlik/kaynak/onay ve başka kayıtlara bağlanan listeler (CV'den gelir).
_TASINMAZ = {"id", "kaynak", "dogrulandi", "maddeler", "teknolojiler", "kanit"}
_EKSIK_YERI = re.compile(r"^\s*(?:([a-z]+)\[(\d+)\]|(kisisel))\.([a-z_]+)")


def _bos(deger: Any) -> bool:
    return deger is None or deger == "" or deger == [] or deger == {}


def _onceki_profilden_tamamla(taslak: dict, onceki: dict) -> tuple[dict[str, Any], list[str]]:
    """Taslakta boş kalan alanları aynı kimlikli onaylı kayıttan doldurur.

    `<alan>_en` yalnızca Türkçe alan değişmediyse taşınır; değiştiyse çeviri yeniden sorulmalıdır.
    Dönüş: ({"<kimlik>.<alan>": değer} taşınanlar, ["<kimlik>.<alan>_en"] taşınmayan çeviriler).
    """
    tasinan: dict[str, Any] = {}
    ceviri: list[str] = []
    eski_kayitlar = _kayit_haritasi(onceki)
    giderilen: set[tuple[str, int | None, str]] = set()
    for bolum in LISTE_BOLUMLERI:
        for i, oge in enumerate(taslak.get(bolum) or []):
            eski = eski_kayitlar.get(oge.get("id")) if isinstance(oge, dict) else None
            if not eski:
                continue
            for alan, deger in eski.items():
                if alan in _TASINMAZ or _bos(deger) or not _bos(oge.get(alan)):
                    continue
                if alan.endswith("_en") and oge.get(alan[:-3]) != eski.get(alan[:-3]):
                    ceviri.append(f"{oge['id']}.{alan}")
                    continue
                oge[alan] = copy.deepcopy(deger)
                tasinan[f"{oge['id']}.{alan}"] = deger
                giderilen.add((bolum, i, alan))
    kisisel = taslak.get("kisisel")
    if isinstance(kisisel, dict):
        for alan, deger in (onceki.get("kisisel") or {}).items():
            if alan == "dogrulandi" or _bos(deger):
                continue
            if alan == "baglantilar" and isinstance(deger, dict):
                hedef = kisisel.get("baglantilar") if isinstance(kisisel.get("baglantilar"), dict) else {}
                for anahtar, adres in deger.items():
                    if not _bos(adres) and _bos(hedef.get(anahtar)):
                        hedef[anahtar] = adres
                        tasinan[f"kisisel.baglantilar.{anahtar}"] = adres
                kisisel["baglantilar"] = hedef
            elif _bos(kisisel.get(alan)):
                kisisel[alan] = copy.deepcopy(deger)
                tasinan[f"kisisel.{alan}"] = deger
                giderilen.add(("kisisel", None, alan))
    # Taşınan alanlara ait eksik alan notları artık geçersiz; kullanıcıya yeniden sorulmasın
    kalan = []
    for satir in taslak.get("eksik_alanlar") or []:
        m = _EKSIK_YERI.match(str(satir))
        if m:
            yer = ("kisisel", None, m.group(4)) if m.group(3) else (m.group(1), int(m.group(2)), m.group(4))
            if yer in giderilen:
                continue
        kalan.append(satir)
    taslak["eksik_alanlar"] = kalan
    return tasinan, ceviri


def _kayitlari_koru(taslak: dict, onceki: dict, kimlikler: list[str]) -> list[str]:
    """Kullanıcının "profilde kalsın" dediği onaylı kayıtları, andıkları becerilerle birlikte taslağa ekler."""
    eski = _kayit_haritasi(onceki)
    bolumu = {o["id"]: b for b in LISTE_BOLUMLERI for o in onceki.get(b) or [] if isinstance(o, dict) and "id" in o}
    mevcut = set(_kayit_haritasi(taslak))
    eklenen: list[str] = []
    bekleyen = list(kimlikler)
    while bekleyen:
        kimlik = bekleyen.pop(0)
        if kimlik in mevcut:
            continue
        if kimlik not in eski:
            raise KullaniciHatasi(f"Korunacak kayıt önceki onaylı profilde yok: {kimlik}")
        kayit = copy.deepcopy(eski[kimlik])
        taslak.setdefault(bolumu[kimlik], []).append(kayit)
        mevcut.add(kimlik)
        eklenen.append(kimlik)
        bekleyen += [b for b in _anilan_beceriler(kayit) if b not in mevcut]
    tanimli = {k for b in LISTE_BOLUMLERI for o in taslak.get(b) or [] if isinstance(o, dict)
               for k in [o.get("id"), *[m.get("id") for m in o.get("maddeler") or [] if isinstance(m, dict)]]}
    for oge in taslak.get("beceriler") or []:  # eklenen becerinin kanıtı taslakta olmayan kayda bağlanmasın
        if isinstance(oge, dict) and oge.get("id") in eklenen and oge.get("kanit"):
            oge["kanit"] = [k for k in oge["kanit"] if k in tanimli]
    return eklenen


def _anilan_beceriler(kayit: dict) -> list[str]:
    anilan = list(kayit.get("teknolojiler") or [])
    anilan += [b for m in kayit.get("maddeler") or [] if isinstance(m, dict) for b in m.get("beceri_idleri") or []]
    return list(dict.fromkeys(anilan))


def _taslakta_olmayanlar(taslak: dict, onayli: dict) -> list[dict[str, Any]]:
    """Yeni CV'de olmayan onaylı kayıtlar. Eksik bir kaydın andığı eksik beceri ayrı satır olmaz (C32):
    o kaydın `birlikte_gelen_beceriler` alanında listelenir; kayıt kalırsa beceri de onunla gelir."""
    taslaktakiler = set(_kayit_haritasi(taslak))
    eksik = [(b, o) for b in LISTE_BOLUMLERI for o in onayli.get(b) or []
             if isinstance(o, dict) and "id" in o and o["id"] not in taslaktakiler]
    eksik_beceri = {o["id"]: o for b, o in eksik if b == "beceriler"}
    bagli: set[str] = set()
    sonuc = []
    for b, o in eksik:
        if b == "beceriler":
            continue
        gelen = [k for k in _anilan_beceriler(o) if k in eksik_beceri]
        bagli.update(gelen)
        satir = {"id": o["id"], "bolum": b, "etiket": _etiket(o), "kaynak": o.get("kaynak")}
        if gelen:
            satir["birlikte_gelen_beceriler"] = [{"id": k, "ad": eksik_beceri[k].get("ad")} for k in gelen]
        sonuc.append(satir)
    sonuc += [{"id": k, "bolum": "beceriler", "etiket": _etiket(o), "kaynak": o.get("kaynak")}
              for k, o in eksik_beceri.items() if k not in bagli]
    return sonuc


def _etiket(kayit: dict) -> str:
    return kayit.get("ad") or kayit.get("dil") or " — ".join(
        str(x) for x in (kayit.get("kurum"), kayit.get("unvan") or kayit.get("bolum")) if x) or kayit.get("id", "")


def _karsilastirilabilir(kayit: dict) -> dict:
    sade = {k: v for k, v in kayit.items() if k != "dogrulandi"}
    if isinstance(sade.get("maddeler"), list):
        sade["maddeler"] = [{k: v for k, v in m.items() if k != "dogrulandi"} if isinstance(m, dict) else m
                            for m in sade["maddeler"]]
    return sade


def _gosterilecek_degisiklikler(taslak: dict, eski_taslak: dict | None) -> list[dict[str, Any]]:
    """C66 (C64 canlı deneme #6): K1'den önce sohbette gösterilecek değişiklikler. Bir önceki taslağa göre
    eklenen ve değişen kayıtlar içerikleriyle, çıkarılanlar etiketleriyle döner. İlk taslakta boştur (taslak
    zaten bölüm bölüm gösterilir); GitHub'dan eklenen projeler ve beceriler burada görünür."""
    if not eski_taslak:
        return []
    eski = _kayit_haritasi(eski_taslak)
    yeni_kimlikler: set[str] = set()
    sonuc: list[dict[str, Any]] = []
    eski_kisisel = _karsilastirilabilir(eski_taslak.get("kisisel") or {})
    if _karsilastirilabilir(taslak.get("kisisel") or {}) != eski_kisisel:
        sonuc.append({"durum": "degisti", "bolum": "kisisel", "kayit": _karsilastirilabilir(taslak.get("kisisel") or {})})
    for bolum in LISTE_BOLUMLERI:
        for oge in taslak.get(bolum) or []:
            yeni_kimlikler.add(oge["id"])
            once = eski.get(oge["id"])
            kayit = _karsilastirilabilir(oge)
            if once is not None and _karsilastirilabilir(once) == kayit:
                continue
            sonuc.append({"durum": "yeni" if once is None else "degisti", "bolum": bolum, "kayit": kayit})
    for bolum in LISTE_BOLUMLERI:
        for oge in eski_taslak.get(bolum) or []:
            if isinstance(oge, dict) and oge.get("id") not in yeni_kimlikler:
                sonuc.append({"durum": "cikarildi", "bolum": bolum, "id": oge.get("id"), "etiket": _etiket(oge)})
    return sonuc


def _icerik(profil: dict) -> dict:
    """Profilin CV'ye giren içeriği (C32): kişisel bilgiler ve kimliğe göre kayıtlar; sıra, onay ve
    zaman/sürüm alanları sayılmaz. Aynıysa profil değişmemiştir."""
    return {
        "kisisel": _karsilastirilabilir(profil.get("kisisel") or {}),
        **{b: {o.get("id"): _karsilastirilabilir(o) for o in profil.get(b) or [] if isinstance(o, dict)}
           for b in LISTE_BOLUMLERI},
    }


# ---------------------------------------------------------------- araç işlevleri
def profil_oku(d: Depo) -> dict[str, Any]:
    profil = json_oku(d.profil_yolu)
    taslak = json_oku(d.taslak_yolu)
    return {
        "profil": profil,
        "profil_surumu": profil.get("profil_surumu") if profil else 0,
        "bekleyen_taslak": {"taslak_surumu": taslak["taslak_surumu"]} if taslak else None,
    }


def profil_taslak_kaydet(d: Depo, profil: dict[str, Any], onceki_profilden_tamamla: bool = False,
                         korunacak_kayitlar: list[str] | None = None) -> dict[str, Any]:
    if not isinstance(profil, dict):
        raise KullaniciHatasi("Profil bir JSON nesnesi olmalı")
    onceki = json_oku(d.profil_yolu)
    onayli = onceki if onceki and onceki.get("durum") == "onayli" else None
    if korunacak_kayitlar and not onayli:
        raise KullaniciHatasi("Korunacak kayıt verildi ama önceki onaylı profil yok")
    korunan = _kayitlari_koru(profil, onayli, list(korunacak_kayitlar)) if korunacak_kayitlar else []
    tasinan: dict[str, Any] = {}
    ceviri: list[str] = []
    olmayan: list[dict[str, Any]] = []
    if onceki_profilden_tamamla and onayli:
        tasinan, ceviri = _onceki_profilden_tamamla(profil, onayli)
        olmayan = _taslakta_olmayanlar(profil, onayli)
    sorunlar = kimlik_sorunlari(profil)
    if sorunlar:
        raise KullaniciHatasi("Profil taslağı kaydedilmedi; kimlik sorunları: " + "; ".join(sorunlar[:20]))
    for bolum in LISTE_BOLUMLERI:
        for oge in profil.get(bolum) or []:
            _maddeleri_temizle(oge)
    sorunlar = alan_sorunlari(profil, taslak=True)
    if sorunlar:
        raise KullaniciHatasi("Profil taslağı kaydedilmedi; şemaya uymayan alanlar (02 §3.1): " + "; ".join(sorunlar[:20]))
    onayli_kayitlar = _kayit_haritasi(onayli)
    eski_taslak = json_oku(d.taslak_yolu)
    if onayli and not ceviri and _icerik(profil) == _icerik(onayli):
        # C32: aynı CV yeniden yüklendi ya da düzeltme geri alındı. Onaya sunulacak bir şey yok;
        # taslak yazılmaz (eskisi atılır), profil sürümü artmaz, başvurular "eski profile göre" görünmez.
        d.taslak_yolu.unlink(missing_ok=True)
        return {
            "degisiklik_yok": True,
            "profil_surumu": onayli.get("profil_surumu"),
            "taslak_surumu": None,
            "onay_bekleyen_kayitlar": [],
            "kisisel_bilgiler_onay_bekliyor": False,
            "eksik_alanlar": profil.get("eksik_alanlar") or [],
            "onceki_profilden_tasinan": tasinan,
            "ceviri_yeniden_sorulacak": [],
            "taslakta_olmayan_onayli_kayitlar": [],
            "korunan_kayitlar": korunan,
            "gosterilecek_degisiklikler": [],
            "not": "Profil onaylı sürümle aynı; taslak kaydedilmedi. Kullanıcıya bir satırla 'Profilde değişiklik yok' "
                   "de; taslağı gösterme, onay sorma, profil_onayla çağırma.",
        }

    taslak = dict(profil)
    degisen: list[str] = []
    for bolum in LISTE_BOLUMLERI:
        for oge in taslak.get(bolum) or []:
            _maddeleri_temizle(oge)
            eski = onayli_kayitlar.get(oge["id"])
            ayni = eski is not None and eski.get("dogrulandi") is True and _karsilastirilabilir(eski) == _karsilastirilabilir(oge)
            oge["dogrulandi"] = bool(ayni)
            if not ayni:
                degisen.append(oge["id"])
    kisisel = taslak.get("kisisel") or {}
    eski_kisisel = (onceki or {}).get("kisisel") or {}
    kisisel_ayni = bool(eski_kisisel.get("dogrulandi")) and _karsilastirilabilir(eski_kisisel) == _karsilastirilabilir(kisisel)
    kisisel["dogrulandi"] = kisisel_ayni
    taslak["kisisel"] = kisisel
    taslak.update(
        sema_surumu=SEMA_SURUMU,
        durum="taslak",
        profil_surumu=(onceki or {}).get("profil_surumu", 0),
        taslak_surumu=(eski_taslak or {}).get("taslak_surumu", 0) + 1,
        guncellenme=simdi(),
    )
    taslak.setdefault("olusturulma", (onceki or {}).get("olusturulma") or simdi())
    taslak.setdefault("eksik_alanlar", [])
    gosterilecek = _gosterilecek_degisiklikler(taslak, eski_taslak)
    json_yaz(d.taslak_yolu, taslak)
    return {
        "degisiklik_yok": False,
        "taslak_surumu": taslak["taslak_surumu"],
        "onay_bekleyen_kayitlar": degisen,
        "kisisel_bilgiler_onay_bekliyor": not kisisel_ayni,
        "eksik_alanlar": taslak["eksik_alanlar"],
        "onceki_profilden_tasinan": tasinan,
        "ceviri_yeniden_sorulacak": ceviri,
        "taslakta_olmayan_onayli_kayitlar": olmayan,
        "korunan_kayitlar": korunan,
        "onaydan_once_sorulacak": onaydan_once_sorulacak(taslak),
        "gosterilecek_degisiklikler": gosterilecek,
        "not": ("Önceki taslağa göre değişenler gosterilecek_degisiklikler'de. Onay sorusundan ÖNCE bunları sohbette "
                "ayrı bir mesajla göster (proje: ad, açıklama, maddeler, teknolojiler; beceri: ad; kaynak 'github' "
                "olanları '(GitHub'dan)' diye işaretle; çıkarılanları adıyla söyle). Göstermeden onay sorma; soru "
                "metni ya da seçenek açıklaması bunun yerine geçmez. " if gosterilecek else
                "Taslağı kullanıcıya bölüm bölüm göster. ")
               + "onaydan_once_sorulacak alanları eksik alanlarla birlikte sor, "
               "yanıtları işleyip taslağı yeniden kaydet. Kullanıcı açıkça onaylarsa profil_onayla(taslak_surumu) çağır."
               + (" Taşınan değerleri kendi taslak kopyana da işle; yeniden sorma." if tasinan else ""),
    }


def profil_onayla(d: Depo, taslak_surumu: int) -> dict[str, Any]:
    taslak = json_oku(d.taslak_yolu)
    if not taslak:
        raise KullaniciHatasi("Onaylanacak profil taslağı yok")
    if taslak.get("taslak_surumu") != taslak_surumu:
        raise KullaniciHatasi(
            f"Taslak değişti (güncel taslak sürümü {taslak.get('taslak_surumu')}); güncel taslağı kullanıcıya yeniden göster"
        )
    sorunlar = kimlik_sorunlari(taslak)
    if sorunlar:
        raise KullaniciHatasi("Taslakta kimlik sorunları var: " + "; ".join(sorunlar[:20]))
    eksik = onaydan_once_sorulacak(taslak)
    if eksik:
        raise KullaniciHatasi("Profil onaylanmadı; bu alanları kullanıcıya sor (CV'de yazmıyorsa tahmin etme): "
                              + "; ".join(eksik[:20]) + ". Yanıtları taslağa işleyip profil_taslak_kaydet ile kaydet, "
                              "güncel taslağı göster ve onu onaylat.")
    mevcut = json_oku(d.profil_yolu)
    if mevcut and mevcut.get("durum") == "onayli" and _icerik(taslak) == _icerik(mevcut):
        # C32 savunması: içerik aynıysa yeni sürüm açma (başvurular boşuna "eski profile göre" olurdu)
        d.taslak_yolu.unlink(missing_ok=True)
        return {"profil_surumu": mevcut.get("profil_surumu"), "durum": "onayli", "degisiklik_yok": True}
    profil = dict(taslak)
    profil.pop("taslak_surumu", None)
    for bolum in LISTE_BOLUMLERI:
        for oge in profil.get(bolum) or []:
            oge["dogrulandi"] = True
    profil["kisisel"]["dogrulandi"] = True
    profil["durum"] = "onayli"
    profil["profil_surumu"] = int(profil.get("profil_surumu") or 0) + 1
    profil["guncellenme"] = simdi()
    json_yaz(d.kok / "profil" / "surumler" / f"profil-v{profil['profil_surumu']}.json", profil)
    json_yaz(d.profil_yolu, profil)
    d.taslak_yolu.unlink(missing_ok=True)
    return {"profil_surumu": profil["profil_surumu"], "durum": "onayli"}


def guncel_profil(d: Depo, onayli_olmali: bool = True) -> dict[str, Any]:
    profil = json_oku(d.profil_yolu)
    if not profil:
        raise KullaniciHatasi("Henüz profil yok; önce /profil ile CV yükleyin")
    if onayli_olmali and profil.get("durum") != "onayli":
        raise KullaniciHatasi("Profil onaylı değil")
    return profil


VARSAYILAN_TERCIHLER: dict[str, Any] = {
    "sema_surumu": 1,
    "arama": {
        "hedef_pozisyonlar": [],
        "konumlar": [],
        "is_turleri": ["staj"],
        "calisma_bicimleri": ["ofis", "hibrit", "uzaktan"],
        "deneyim_seviyeleri": ["stajyer", "yeni_mezun"],
        "yayin_tarihi_son_gun": 30,
        "oncelikli_sirketler": [],
        "haric_sirketler": [],
    },
    # sablon_karari_verildi (C31): kullanıcı şablon sorusunu bir kez yanıtladıysa true; sonra /cv-hazirla
    # yeniden sormaz, kullanılacak şablonu bir satırla söyler. /profil'deki tasarım sorusunu susturmaz (C32).
    # sablon_sorusu_yanitlanan (C62): /cv-hazirla'daki "hangi şablon?" sorusunun yanıtlandığı kendi şablonları; soru
    # her şablon için bir kez sorulur, yanıt kalıcıdır. Sonradan eklenen şablon listede olmadığı için bir kez sorulur.
    "belge": {"varsayilan_sablon": "sade", "sablon_karari_verildi": False, "dil": "ilana_gore", "eposta_imzasi": "",
              "sablon_sorusu_yanitlanan": []},
}


def tercihler_oku(d: Depo) -> dict[str, Any]:
    kayitli = json_oku(d.tercihler_yolu) or {}
    sonuc = {k: (dict(v) if isinstance(v, dict) else v) for k, v in VARSAYILAN_TERCIHLER.items()}
    for bolum in ("arama", "belge"):
        sonuc[bolum].update(kayitli.get(bolum) or {})
    return sonuc


def tercihler_kaydet(d: Depo, tercihler: dict[str, Any]) -> dict[str, Any]:
    mevcut = tercihler_oku(d)
    for bolum, alanlar in tercihler.items():
        if bolum not in ("arama", "belge") or not isinstance(alanlar, dict):
            raise KullaniciHatasi(f"Bilinmeyen tercih bölümü: {bolum}")
        bilinmeyen = set(alanlar) - set(VARSAYILAN_TERCIHLER[bolum])
        if bilinmeyen:
            raise KullaniciHatasi(f"Bilinmeyen tercih alanları: {', '.join(sorted(bilinmeyen))}")
        if bolum == "belge" and "varsayilan_sablon" in alanlar:
            from .belgeler import _sablon_klasoru

            _sablon_klasoru(d, str(alanlar["varsayilan_sablon"]))  # yoksa "Şablon bulunamadı" hatası
        if bolum == "belge" and "sablon_sorusu_yanitlanan" in alanlar:
            liste = alanlar["sablon_sorusu_yanitlanan"]
            if not isinstance(liste, list) or not all(isinstance(x, str) and x.strip() for x in liste):
                raise KullaniciHatasi("belge.sablon_sorusu_yanitlanan şablon adlarından oluşan bir liste olmalı")
        mevcut[bolum].update(alanlar)
    json_yaz(d.tercihler_yolu, mevcut)
    return mevcut


# ---------------------------------------------------------------- CV'yi metne çevirme
def _x_ortusur(a: tuple, b: tuple, en_az: float = 5.0) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > en_az


def okuma_sirasi(bloklar: list[tuple]) -> list[tuple]:
    """C52 (canlı deneme #7): PDF içerik akışındaki sıra, sayfada görünen sıradan farklı olabilir; canlı denemede iki
    madde sayfanın ortasında dururken akışın sonuna yazılmıştı ve metinde CV'nin sonuna kaymıştı.

    Akış sırası korunur (sütunlu tasarımlarda sütunları doğru sırayla verir); yalnızca kendisiyle aynı sütunda
    (yatayda örtüşen) ve tamamen altında duran bir bloktan sonra gelen blok, hemen üstündeki örtüşen bloğun arkasına
    taşınır. Blok: PyMuPDF get_text("blocks") demeti (x0, y0, x1, y1, metin, ...)."""
    sonuc: list[tuple] = []
    for b in bloklar:
        kayik = any(_x_ortusur(a, b) and a[1] >= b[3] - 1 for a in sonuc)
        if not kayik:
            sonuc.append(b)
            continue
        ustler = [i for i, a in enumerate(sonuc) if _x_ortusur(a, b) and a[3] <= b[1] + 2]
        if ustler:
            yer = max(ustler, key=lambda i: (sonuc[i][3], i)) + 1
        else:  # üstünde örtüşen blok yok: altındakilerin ilkinden önce
            yer = min(i for i, a in enumerate(sonuc) if _x_ortusur(a, b) and a[1] >= b[3] - 1)
        sonuc.insert(yer, b)
    return sonuc


def _pdf_sayfa_metni(sayfa: Any) -> str:
    bloklar = [b for b in sayfa.get_text("blocks") if b[6] == 0 and b[4].strip()]
    return "\n".join(b[4].rstrip("\n") for b in okuma_sirasi(bloklar))


def cv_metne_cevir(d: Depo, dosya_yolu: str) -> dict[str, Any]:
    yol = Path(dosya_yolu).expanduser()
    if not yol.is_file():
        raise KullaniciHatasi(f"Dosya bulunamadı: {dosya_yolu}")
    uzanti = yol.suffix.lower()
    # C36: "Sertifikayı görüntüle" gibi tıklanabilir yazıların adresi düz metinde kaybolur; ayrıca toplanır.
    baglantilar: list[dict[str, str]] = []
    if uzanti == ".docx":
        import docx  # python-docx

        belge = docx.Document(str(yol))
        parcalar = [p.text for p in belge.paragraphs]
        for tablo in belge.tables:
            for satir in tablo.rows:
                parcalar.append(" | ".join(h.text for h in satir.cells))
        metin = "\n".join(parcalar)
        hucre_paragraflari = [p for t in belge.tables for s in t.rows for h in s.cells for p in h.paragraphs]
        for p in [*belge.paragraphs, *hucre_paragraflari]:
            for kopru in getattr(p, "hyperlinks", []):
                baglantilar.append({"metin": kopru.text, "adres": kopru.address or ""})
    elif uzanti == ".pdf":
        import pymupdf

        with pymupdf.open(str(yol)) as pdf:
            metin = "\n".join(_pdf_sayfa_metni(sayfa) for sayfa in pdf)
            for sayfa in pdf:
                for bag in sayfa.get_links():
                    if bag.get("uri"):
                        gorunen = sayfa.get_textbox(bag["from"]) if bag.get("from") else ""
                        baglantilar.append({"metin": gorunen, "adres": bag["uri"]})
    elif uzanti in (".txt", ".md"):
        metin = yol.read_text(encoding="utf-8")
    else:
        raise KullaniciHatasi("Desteklenen biçimler: .docx, .pdf, .txt, .md")
    metin = metin.strip()
    karakter = len(metin)
    tekil: dict[str, dict[str, str]] = {}
    for b in baglantilar:
        adres = b["adres"].strip()
        if adres.lower().startswith(("http://", "https://", "mailto:")) and adres not in tekil:
            tekil[adres] = {"metin": " ".join(b["metin"].split()), "adres": adres}
    if tekil:
        satirlar = [f"- {b['metin'] or '(yazısız)'} → {b['adres']}" for b in tekil.values()]
        metin += "\n\n--- TIKLANABİLİR BAĞLANTILAR (görünen yazı → adres) ---\n" + "\n".join(satirlar)
    klasor = d.kok / "profil" / "kaynak-cv"
    klasor.mkdir(parents=True, exist_ok=True)
    # Aynı CV yeniden yüklenince (kaynak-cv'nin içinden verilse de) ikinci kopya açılmaz.
    icerik = yol.read_bytes()
    hedef = next((f for f in sorted(klasor.iterdir())
                  if f.is_file() and f.stat().st_size == len(icerik) and f.read_bytes() == icerik), None)
    if hedef is None:
        hedef = klasor / f"{date.today().isoformat()}-{sadelestir(yol.stem)}{uzanti}"
        shutil.copy2(yol, hedef)
    return {"metin": metin, "karakter": karakter, "baglantilar": list(tekil.values()), "kopya": d.goreli(hedef)}
