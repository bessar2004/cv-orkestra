"""CV ve ön yazı üretimi (T3, T7, T8), PDF ön kontrolleri (T4) ve denetim kaydı.

İlke: ajan yalnızca içerik (JSON) üretir. Başlık bilgileri (kurum, unvan, tarih, iletişim)
kod tarafından onaylı profilden alınır; her madde profil kimliklerine dayanmak zorundadır.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import date
from importlib import resources
from pathlib import Path
from typing import Any

from . import profil as profil_mod
from .basvurular import basvuru_getir
from .depo import Depo, durum_degistir_db
from .ortak import KullaniciHatasi, json_oku, json_yaz, metin_yaz, sadelestir, sha256_bayt, sha256_metin, simdi

PAKET_SABLONLARI = resources.files(__package__).joinpath("sablonlar")
ORNEK = resources.files(__package__).joinpath("ornek")
DERLEME_ZAMAN_ASIMI = 60
CV_YAZILABILIR_DURUMLAR = ("secildi", "hazirlaniyor", "incelemede", "onaylandi", "gonderim_hatasi",
                           "bekletiliyor", "elle_basvurulacak")

BOLUM_ONEKI = {"egitim": "egt", "deneyim": "dny", "projeler": "prj", "beceriler": "bcr", "diller": "dil",
               "sertifikalar": "srt"}
BASLIKLAR = {
    "tr": {"ozet": "Özet", "egitim": "Eğitim", "deneyim": "Deneyim", "projeler": "Projeler", "beceriler": "Beceriler",
           "diller": "Diller", "sertifikalar": "Sertifikalar"},
    "en": {"ozet": "Summary", "egitim": "Education", "deneyim": "Experience", "projeler": "Projects",
           "beceriler": "Skills", "diller": "Languages", "sertifikalar": "Certificates"},
}
KATEGORILER = {
    "tr": {"programlama_dili": "Programlama dilleri", "cerceve": "Çerçeveler ve kütüphaneler", "veritabani": "Veritabanları",
           "arac": "Araçlar", "diger": "Diğer"},
    "en": {"programlama_dili": "Programming Languages", "cerceve": "Frameworks & Libraries", "veritabani": "Databases",
           "arac": "Tools", "diger": "Other"},
}
# İngilizce CV'de profilde "<alan>_en" yoksa kullanılan sabit karşılıklar: yalnızca anlamı tek olan
# dil adları, dil seviyeleri ve yaygın kişisel beceriler. Unvan, bölüm ve proje adı burada yok;
# onlar kullanıcı onaylı "_en" alanından gelir (unvan şişirmesi riski).
SOZLUK_EN = {
    "türkçe": "Turkish", "ingilizce": "English", "almanca": "German", "fransızca": "French", "ispanyolca": "Spanish",
    "italyanca": "Italian", "rusça": "Russian", "arapça": "Arabic", "japonca": "Japanese", "çince": "Chinese",
    "korece": "Korean", "portekizce": "Portuguese", "felemenkçe": "Dutch", "hollandaca": "Dutch", "farsça": "Persian",
    "ana dil": "Native", "anadil": "Native", "başlangıç": "Beginner", "temel": "Elementary", "orta": "Intermediate",
    "orta-ileri": "Upper-Intermediate", "ileri": "Advanced", "akıcı": "Fluent",
    "problem çözme": "Problem Solving", "takım çalışması": "Teamwork", "analitik düşünme": "Analytical Thinking",
    "hızlı öğrenme": "Fast Learning", "planlama": "Planning", "detaylara dikkat": "Attention to Detail",
    "iletişim": "Communication", "liderlik": "Leadership", "zaman yönetimi": "Time Management",
    "eleştirel düşünme": "Critical Thinking", "yaratıcılık": "Creativity", "sunum": "Presentation",
}
TURKCE_HARF = re.compile(r"[çğıöşüÇĞİÖŞÜ]")
# C58 (canlı deneme #12): Türkçe kısaltmalar "May" ve "Mar" İngilizceyle aynı; "May 2024" İngilizce sanıldı. Tam ad.
AYLAR = {"tr": "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split(),
         "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()}
DERECELER = {"tr": {"lisans": "Lisans", "yuksek_lisans": "Yüksek Lisans", "onlisans": "Ön Lisans", "doktora": "Doktora"},
             "en": {"lisans": "B.Sc.", "yuksek_lisans": "M.Sc.", "onlisans": "Associate", "doktora": "Ph.D."}}

# Kullanıcı şablonlarında reddedilen yapılar (derleme ayrıca openin_any=p ve -no-shell-escape ile yapılır)
YASAK_LATEX = re.compile(
    r"\\(write18|immediate|openout|openin|read\b|directlua|luaexec|ShellEscape|includegraphics\s*(\[[^]]*])?\s*\{\s*([A-Za-z]:|/|\.\.)"
    r"|input\s*\{?\s*([A-Za-z]:|/|\\\\|\.\.)|include\s*\{?\s*([A-Za-z]:|/|\.\.)|catcode)"
)


# ---------------------------------------------------------------- LaTeX kaçışı ve Jinja2
_KACIS = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "{": r"\{",
          "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}", "<": r"\textless{}", ">": r"\textgreater{}",
          "|": r"\textbar{}", "\u2022": r"\textbullet{}", "\u2026": r"\ldots{}", "\u00a0": "~"}
_DESTEKLENEN = re.compile(r"[\u0020-\u007e\u00a0-\u017f\u2013\u2014\u2018\u2019\u201c\u201d\u2022\u2026\u20ac]")


def latex(deger: Any) -> str:
    metin = re.sub(r"\s+", " ", str(deger if deger is not None else "")).strip()
    return "".join(_KACIS.get(c, c) if _DESTEKLENEN.match(c) else "" for c in metin)


def desteklenmeyen_karakterler(metin: str) -> set[str]:
    return {c for c in metin if not c.isspace() and not _DESTEKLENEN.match(c)}


def jinja_ortami(klasor: Path):
    import jinja2
    from jinja2.sandbox import SandboxedEnvironment

    ortam = SandboxedEnvironment(
        loader=jinja2.FileSystemLoader(str(klasor)),
        block_start_string=r"\BLOCK{", block_end_string="}",
        variable_start_string=r"\VAR{", variable_end_string="}",
        comment_start_string=r"\#{", comment_end_string="}",
        trim_blocks=True, lstrip_blocks=True, autoescape=False, keep_trailing_newline=True,
        undefined=jinja2.StrictUndefined,
    )
    ortam.filters["latex"] = latex
    ortam.filters["href"] = href
    return ortam


def href(adres: Any) -> str:
    """\\href'in ilk bağımsız değişkeni için bağlantı (C38): şema yoksa https:// eklenir, boşluk ve URL'de
    geçersiz karakterler yüzde kodlanır, LaTeX'te özel olan % ve # kaçırılır. Görünen metin ayrıca |latex ile basılır.
    Yalnızca http(s) ve mailto: başka şemalar (javascript:, file:) boş bağlantıya döner."""
    from urllib.parse import quote

    adres = str(adres or "").strip()
    if not adres:
        return ""
    if "@" in adres and "/" not in adres and ":" not in adres:
        adres = "mailto:" + adres
    elif not re.match(r"(?i)^(https?://|mailto:)", adres):
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", adres) and not re.match(r"^[^:/]+:\d", adres):
            return ""
        adres = "https://" + adres
    adres = quote(adres, safe=":/?&=@+,;~!$*'()[]-._%")
    return adres.replace("\\", "").replace("%", r"\%").replace("#", r"\#").replace("{", "").replace("}", "")


# ---------------------------------------------------------------- profil fotoğrafı (C38)
FOTOGRAF_DERLEME_ADI = "fotograf.png"
FOTOGRAF_AZAMI_BAYT = 20 * 1024 * 1024
FOTOGRAF_AZAMI_KENAR = 1200  # piksel; CV'de ~3 cm, fazlası yalnızca PDF'i büyütür


def _png_orani(yol: Path) -> float:
    with open(yol, "rb") as f:
        bas = f.read(24)
    gen, yuk = int.from_bytes(bas[16:20], "big"), int.from_bytes(bas[20:24], "big")
    return round(gen / yuk, 4) if gen and yuk else 1.0


def fotograf_yolu(d: Depo) -> Path | None:
    yol = d.kok / "fotograf" / FOTOGRAF_DERLEME_ADI
    return yol if yol.is_file() else None


def _pdf_fotografi(pymupdf: Any, belge: Any) -> Any:
    """PDF'teki en büyük, portreye uygun görüntü (ilk iki sayfa): ikonları ve ince şeritleri atlar."""
    en_iyi, alan = None, 0
    for sayfa in list(belge)[:2]:
        # get_image_info satır içi görüntüleri de verir (xref 0; Canva/tarayıcı PDF'lerinde fotoğraf böyle gömülü)
        for g in sayfa.get_image_info(xrefs=True):
            gen, yuk = g["width"], g["height"]
            if min(gen, yuk) < 100 or not 0.5 <= gen / yuk <= 2 or gen * yuk <= alan:
                continue
            en_iyi, alan = (sayfa, g), gen * yuk
    if en_iyi is None:
        raise KullaniciHatasi("PDF'te fotoğraf bulunamadı (en az 100×100 piksellik görüntü yok); fotoğrafı JPG ya da PNG olarak ver")
    sayfa, g = en_iyi
    if g.get("xref"):
        return pymupdf.Pixmap(belge, g["xref"])
    # Satır içi görüntü: önce ham baytları (tasarımın çerçevesi ve kırpma maskesi olmadan) metin sözlüğünden al
    kutu = pymupdf.Rect(g["bbox"])
    for blok in sayfa.get_text("dict", clip=kutu)["blocks"]:
        if blok.get("type") == 1 and (blok.get("width"), blok.get("height")) == (g["width"], g["height"]) and blok.get("image"):
            try:
                return pymupdf.Pixmap(blok["image"])
            except Exception:  # noqa: BLE001 — çözülemeyen biçim: sayfadan çizerek al
                break
    # Son çare: kutu, görüntünün kendi çözünürlüğünde çizilir (en fazla FOTOGRAF_AZAMI_KENAR)
    olcek = min(max(g["width"], g["height"]), FOTOGRAF_AZAMI_KENAR) / max(kutu.width, kutu.height)
    return sayfa.get_pixmap(matrix=pymupdf.Matrix(olcek, olcek), clip=kutu, alpha=False)


def fotograf_kaydet(d: Depo, dosya_yolu: str) -> dict[str, Any]:
    """Fotoğrafı (JPG/PNG ya da içinde fotoğraf olan PDF) doğrular, küçültür, üst verisini (EXIF, konum) atarak PNG
    olarak saklar. Şablonu fotoğraf alanı olan CV'lere bundan sonra basılır."""
    import pymupdf

    yol = Path(str(dosya_yolu).strip().strip('"')).expanduser()
    if not yol.is_file():
        raise KullaniciHatasi(f"Dosya bulunamadı: {yol}")
    uzanti = yol.suffix.lower()
    if uzanti not in (".jpg", ".jpeg", ".png", ".pdf"):
        raise KullaniciHatasi("Fotoğraf JPG, PNG ya da fotoğraflı bir PDF olmalı")
    if yol.stat().st_size > FOTOGRAF_AZAMI_BAYT:
        raise KullaniciHatasi("Dosya 20 MB'tan büyük")
    try:
        if uzanti == ".pdf":
            with pymupdf.open(str(yol)) as belge:
                pix = _pdf_fotografi(pymupdf, belge)
        else:
            pix = pymupdf.Pixmap(str(yol))
    except KullaniciHatasi:
        raise
    except Exception as e:  # noqa: BLE001 — bozuk ya da görüntü olmayan dosya
        raise KullaniciHatasi(f"Görüntü okunamadı: {e}") from None
    if pix.colorspace is None or pix.colorspace.n not in (1, 3):  # CMYK ya da maske: RGB'ye çevir
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    while max(pix.width, pix.height) > FOTOGRAF_AZAMI_KENAR:
        pix.shrink(1)
    if min(pix.width, pix.height) < 100:
        raise KullaniciHatasi("Fotoğraf çok küçük (en az 100×100 piksel olmalı)")
    hedef = d.kok / "fotograf" / FOTOGRAF_DERLEME_ADI
    hedef.parent.mkdir(parents=True, exist_ok=True)
    gecici = hedef.with_suffix(".tmp")
    gecici.write_bytes(pix.tobytes("png"))  # PNG yeniden kodlama: EXIF ve konum bilgisi taşınmaz
    os.replace(gecici, hedef)
    return {"fotograf": str(hedef), "genislik": pix.width, "yukseklik": pix.height,
            "not": "Fotoğrafı kullanıcıya göster (dosya yolu). Yalnızca fotoğraf alanı olan şablonlar basar; "
                   "önceden hazırlanmış CV'ler değişmez, yeni sürüm gerekir. Kaldırmak için fotograf_sil."}


def fotograf_sil(d: Depo) -> dict[str, Any]:
    yol = fotograf_yolu(d)
    if yol is not None:
        yol.unlink()
    return {"silindi": yol is not None, "not": "Bundan sonraki CV'lerde fotoğraf olmaz; önceki CV'ler değişmez."}


# ---------------------------------------------------------------- şablonlar
def _sablon_klasoru(d: Depo | None, ad: str) -> Path:
    if d is not None:
        kullanici = d.kok / "sablonlar" / ad
        if (kullanici / "sablon.json").exists():
            return kullanici
    hazir = Path(str(PAKET_SABLONLARI.joinpath(ad)))
    if not ad.startswith("_") and (hazir / "sablon.json").exists():
        return hazir
    raise KullaniciHatasi(f"Şablon bulunamadı: {ad} (sablon_listele ile bakın)")


def sablon_listele(d: Depo) -> dict[str, Any]:
    sablonlar = []
    for kok in (Path(str(PAKET_SABLONLARI)), d.kok / "sablonlar"):
        if not kok.exists():
            continue
        for k in sorted(kok.iterdir()):
            bildirim = json_oku(k / "sablon.json") if k.is_dir() and not k.name.startswith("_") else None
            if bildirim:
                sablonlar.append(bildirim)
    belge = profil_mod.tercihler_oku(d)["belge"]
    varsayilan = belge["varsayilan_sablon"]
    # C62: kullanıcının varsayılan olmayan ve /cv-hazirla'da henüz sorulmamış kendi şablonları; boşsa soru sorulmaz.
    yanitlanan = set(belge.get("sablon_sorusu_yanitlanan") or [])
    sorulacak = [s["ad"] for s in sablonlar
                 if s.get("kaynak") == "kullanici" and s.get("ad") != varsayilan and s.get("ad") not in yanitlanan]
    return {"sablonlar": sablonlar, "varsayilan": varsayilan, "sorulacak_kendi_sablonlar": sorulacak}


# ---------------------------------------------------------------- bağlam
def _tarih(metin: str | None, dil: str) -> str:
    if not metin:
        return ""
    m = re.fullmatch(r"(\d{4})-(\d{2})(?:-\d{2})?", str(metin))
    if not m:
        return str(metin)
    return f"{AYLAR[dil][int(m.group(2)) - 1]} {m.group(1)}"


def _aralik(kayit: dict, dil: str) -> str:
    bas = _tarih(kayit.get("baslangic"), dil)
    if kayit.get("bitis"):
        bit = _tarih(kayit.get("bitis"), dil)
    elif bas:
        bit = "Devam ediyor" if dil == "tr" else "Present"
    else:  # hiç tarih yok: tek başına "Present" anlamsız kalıyordu
        bit = "Devam ediyor" if dil == "tr" else "In progress"
    if kayit.get("bitis_beklenen") and kayit.get("bitis"):
        bit += " (beklenen)" if dil == "tr" else " (expected)"
    elif bas and bit == bas:  # tek tarihli kayıt (ör. "Ocak 2026 | 1 ay"): "Ocak 2026 – Ocak 2026" yazılmaz
        return bas
    return f"{bas} – {bit}" if bas else bit


SOZLUKLU_BOLUMLER = ("beceriler", "diller")


def yerel(kayit: dict, alan: str, dil: str, sozluk: bool = False) -> str:
    """Basılacak başlık alanı: İngilizcede önce kullanıcı onaylı '<alan>_en', sonra (dil/beceri adlarında) sabit sözlük."""
    deger = kayit.get(alan)
    if dil != "en" or not deger:
        return deger or ""
    if kayit.get(f"{alan}_en"):
        return kayit[f"{alan}_en"]
    # Türkçe küçük harf: Python "İ".lower() → "i̇" (noktalı) verir, sözlükte eşleşmez
    anahtar = str(deger).strip().replace("İ", "i").replace("I", "ı").lower()
    return SOZLUK_EN.get(anahtar, str(deger)) if sozluk else str(deger)


def cevrilmemis_alanlar(profil: dict, icerik: dict) -> list[dict[str, Any]]:
    """İngilizce CV'de Türkçe kalacak başlık alanları (uyarı): '<kimlik>.<alan>_en' profile eklenmeli."""
    if icerik.get("dil") != "en":
        return []
    kayitlar = {o["id"]: (b, o) for b in profil_mod.LISTE_BOLUMLERI for o in profil.get(b) or [] if "id" in o}
    kullanilan: list[str] = []
    for bolum in icerik.get("bolumler") or []:
        for o in bolum.get("ogeler") or []:
            pid = o.get("profil_id")
            if pid in kayitlar and pid not in kullanilan:
                kullanilan.append(pid)
            if bolum.get("tur") == "projeler" and pid in kayitlar:  # proje satırındaki teknoloji adları
                kullanilan += [b for b in kayitlar[pid][1].get("teknolojiler") or [] if b not in kullanilan]
    sorunlar = []
    for pid in kullanilan:
        bolum, kayit = kayitlar[pid]
        for alan in sorted(profil_mod.EN_ALANLARI.get(bolum, ())):
            basilan = yerel(kayit, alan, "en", bolum in SOZLUKLU_BOLUMLER)
            if TURKCE_HARF.search(basilan):
                sorunlar.append({"konum": f"{pid}.{alan}", "onem": "uyari",
                                 "neden": f"İngilizce CV'de Türkçe basılacak: '{basilan}'. Kullanıcıya İngilizce "
                                          f"karşılığını sor; profile '{alan}_en' olarak ekleyip onaylat"})
    return sorunlar


def kisi_bilgisi(profil: dict) -> dict[str, Any]:
    k = profil.get("kisisel") or {}
    bag = k.get("baglantilar") or {}
    parcalar = (k.get("ad_soyad") or "").split()
    konum = ", ".join(x for x in (k.get("sehir"), k.get("ulke")) if x)
    iletisim = [x for x in (k.get("eposta"), k.get("telefon"), konum, bag.get("linkedin"), bag.get("github"), bag.get("web")) if x]
    return {"ad_soyad": k.get("ad_soyad") or "", "ad": " ".join(parcalar[:-1]) or (parcalar[0] if parcalar else ""),
            "soyad": parcalar[-1] if len(parcalar) > 1 else "", "eposta": k.get("eposta"), "telefon": k.get("telefon"),
            "konum": konum, "linkedin": bag.get("linkedin"), "github": bag.get("github"), "web": bag.get("web"),
            "iletisim": iletisim}


def _oge(tur: str, kayit: dict, dil: str, beceri_adlari: dict[str, str]) -> dict[str, Any]:
    if tur == "egitim":
        derece = DERECELER[dil].get(kayit.get("derece") or "", kayit.get("derece") or "")
        bolum = yerel(kayit, "bolum", dil)
        if dil == "en":  # "B.Sc. in Computer Engineering"
            alt = f"{derece} in {bolum}" if derece and bolum else (derece or bolum)
        else:
            alt = ", ".join(x for x in (bolum, derece) if x)
        if kayit.get("not_ortalamasi"):
            alt += (" — Not ortalaması: " if dil == "tr" else " — GPA: ") + str(kayit["not_ortalamasi"])
        return {"baslik": kayit.get("kurum"), "alt_baslik": alt, "tarih": _aralik(kayit, dil), "yer": kayit.get("sehir"),
                "url": ""}
    if tur == "deneyim":
        return {"baslik": kayit.get("kurum"), "alt_baslik": yerel(kayit, "unvan", dil), "tarih": _aralik(kayit, dil),
                "yer": kayit.get("sehir"), "url": ""}
    if tur == "projeler":
        teknolojiler = ", ".join(beceri_adlari.get(b, b) for b in kayit.get("teknolojiler") or [])
        tarih = _aralik(kayit, dil) if kayit.get("baslangic") or kayit.get("bitis") else ""
        return {"baslik": yerel(kayit, "ad", dil), "alt_baslik": teknolojiler, "tarih": tarih, "yer": "",
                "url": kayit.get("github") or ""}
    if tur == "sertifikalar":
        return {"baslik": yerel(kayit, "ad", dil), "alt_baslik": kayit.get("kurum"), "tarih": _tarih(kayit.get("tarih"), dil),
                "yer": "", "url": kayit.get("url") or ""}
    raise KullaniciHatasi(f"Bilinmeyen bölüm türü: {tur}")


def icerik_denetle(profil: dict, icerik: dict) -> list[dict[str, Any]]:
    """Kod denetimi (T8): her kimliğin etkin doğrulanmış olması; kimliksiz madde kritik."""
    sorunlar: list[dict[str, Any]] = []
    gecerli = profil_mod.etkin_dogrulanmis(profil)

    def kontrol(konum: str, kimlikler: list[str] | None, gerekli: bool = True) -> None:
        if not kimlikler:
            if gerekli:
                sorunlar.append({"konum": konum, "onem": "kritik", "neden": "Kaynak kimliği yok"})
            return
        for k in kimlikler:
            if k not in gecerli:
                sorunlar.append({"konum": konum, "onem": "kritik", "neden": f"Profilde olmayan kaynak: {k}"})
            elif not gecerli[k]:
                sorunlar.append({"konum": konum, "onem": "kritik", "neden": f"Doğrulanmamış kaynak: {k}"})

    if profil.get("durum") != "onayli":
        sorunlar.append({"konum": "profil", "onem": "kritik", "neden": "Profil onaylı değil"})
    if icerik.get("dil") not in ("tr", "en"):
        sorunlar.append({"konum": "dil", "onem": "kritik", "neden": "dil 'tr' ya da 'en' olmalı"})
    ozet = icerik.get("ozet") or {}
    if ozet.get("metin"):
        kontrol("ozet", ozet.get("kaynaklar"))
    for i, bolum in enumerate(icerik.get("bolumler") or []):
        tur = bolum.get("tur")
        if tur not in BOLUM_ONEKI:
            sorunlar.append({"konum": f"bolumler[{i}]", "onem": "kritik", "neden": f"Bilinmeyen bölüm türü: {tur}"})
            continue
        for j, oge in enumerate(bolum.get("ogeler") or []):
            konum = f"bolumler[{i}].ogeler[{j}]"
            pid = oge.get("profil_id")
            kontrol(konum + ".profil_id", [pid] if pid else None)
            if pid and not pid.startswith(BOLUM_ONEKI[tur] + "-"):
                sorunlar.append({"konum": konum, "onem": "kritik", "neden": f"{pid} '{tur}' bölümüne ait değil"})
            for m, madde in enumerate(oge.get("maddeler") or []):
                if not str(madde.get("metin") or "").strip():
                    sorunlar.append({"konum": f"{konum}.maddeler[{m}]", "onem": "uyari", "neden": "Boş madde"})
                kontrol(f"{konum}.maddeler[{m}]", madde.get("kaynaklar"))
    metinler = [ozet.get("metin") or ""] + [
        str(m.get("metin") or "") for b in icerik.get("bolumler") or [] for o in b.get("ogeler") or [] for m in o.get("maddeler") or []
    ]
    garip = set().union(*(desteklenmeyen_karakterler(t) for t in metinler))
    if garip:
        sorunlar.append({"konum": "metin", "onem": "uyari", "neden": f"PDF'e konamayan karakterler çıkarıldı: {''.join(sorted(garip))}"})
    sorunlar += cevrilmemis_alanlar(profil, icerik)
    return sorunlar


def baglam(profil: dict, icerik: dict, fotograf: Path | None = None) -> dict[str, Any]:
    """fotograf (C38): kayıtlı fotoğraf (fotograf_yolu) ya da None. Şablon derleme klasöründeki kopyayı kisi.fotograf
    adıyla basar; kisi.fotograf_oran = genişlik / yükseklik (kırpılmış çerçevede bozmadan doldurmak için)."""
    dil = icerik.get("dil") if icerik.get("dil") in ("tr", "en") else "tr"
    kayitlar = {o["id"]: o for b in profil_mod.LISTE_BOLUMLERI for o in profil.get(b) or []}
    beceri_adlari = {b["id"]: yerel(b, "ad", dil, True) or b["id"] for b in profil.get("beceriler") or []}
    bolumler = []
    for bolum in icerik.get("bolumler") or []:
        tur = bolum.get("tur")
        if tur not in BOLUM_ONEKI:
            continue
        ogeler_girdi = [o for o in bolum.get("ogeler") or [] if o.get("profil_id") in kayitlar]
        if tur == "beceriler":
            gruplar: dict[str, list[str]] = {}
            for o in ogeler_girdi:
                b = kayitlar[o["profil_id"]]
                gruplar.setdefault(b.get("kategori") or "diger", []).append(beceri_adlari[b["id"]])
            ogeler = [{"baslik": KATEGORILER[dil].get(k, k), "alt_baslik": ", ".join(v), "url": "", "maddeler": []}
                      for k, v in gruplar.items()]
            bolumler.append({"tur": tur, "baslik": BASLIKLAR[dil][tur], "duz": True, "ogeler": ogeler})
            continue
        if tur == "diller":
            ogeler = [{"baslik": yerel(kayitlar[o["profil_id"]], "dil", dil, True),
                       "alt_baslik": yerel(kayitlar[o["profil_id"]], "seviye", dil, True), "url": "", "maddeler": []}
                      for o in ogeler_girdi]
            bolumler.append({"tur": tur, "baslik": BASLIKLAR[dil][tur], "duz": True, "ogeler": ogeler})
            continue
        ogeler = []
        for o in ogeler_girdi:
            oge = _oge(tur, kayitlar[o["profil_id"]], dil, beceri_adlari)
            oge["maddeler"] = [str(m.get("metin")) for m in o.get("maddeler") or [] if str(m.get("metin") or "").strip()]
            ogeler.append(oge)
        bolumler.append({"tur": tur, "baslik": BASLIKLAR[dil][tur], "duz": False, "ogeler": ogeler})
    kisi = kisi_bilgisi(profil)
    kisi["fotograf"], kisi["fotograf_oran"] = (FOTOGRAF_DERLEME_ADI, _png_orani(fotograf)) if fotograf else (None, 1.0)
    return {"dil": dil, "kisi": kisi, "basliklar": BASLIKLAR[dil],
            "ozet": (icerik.get("ozet") or {}).get("metin"), "bolumler": bolumler}


# ---------------------------------------------------------------- derleme
def derle(tex: str, motor: str, ek_dosyalar: Path | None = None, tek_dosyalar: dict[str, Path] | None = None) -> bytes:
    """Geçici klasörde latexmk ile derler; PDF baytlarını döndürür.

    Güvenlik: -no-shell-escape; openin_any=p / openout_any=p ile mutlak yollar ve üst
    klasörler okunamaz (kullanıcı şablonunun diskteki dosyaları PDF'e gömmesini önler).
    """
    if motor not in ("pdflatex", "xelatex"):
        raise KullaniciHatasi("motor: pdflatex | xelatex")
    klasor = Path(tempfile.mkdtemp(prefix="cvo-derleme-"))
    try:
        if ek_dosyalar is not None:
            for f in ek_dosyalar.iterdir():
                if f.is_file() and f.suffix not in (".j2",) and f.name != "sablon.json":
                    shutil.copy2(f, klasor / f.name)
        for ad, kaynak in (tek_dosyalar or {}).items():  # C38: profil fotoğrafı (göreli adla, derleme klasöründe)
            shutil.copy2(kaynak, klasor / ad)
        (klasor / "belge.tex").write_text(tex, encoding="utf-8")
        ortam = dict(os.environ, openin_any="p", openout_any="p", TEXMFOUTPUT=str(klasor))
        komut = ["latexmk", "-pdf" if motor == "pdflatex" else "-xelatex", "-interaction=nonstopmode", "-halt-on-error",
                 "-no-shell-escape", "-file-line-error", "belge.tex"]
        try:
            sonuc = subprocess.run(komut, cwd=klasor, env=ortam, capture_output=True, timeout=DERLEME_ZAMAN_ASIMI,
                                   stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise KullaniciHatasi(f"LaTeX derlemesi {DERLEME_ZAMAN_ASIMI} saniyede bitmedi") from None
        except FileNotFoundError:
            raise KullaniciHatasi("latexmk bulunamadı; TeX Live kurulu olmalı") from None
        pdf = klasor / "belge.pdf"
        if sonuc.returncode != 0 or not pdf.exists():
            gunluk = (klasor / "belge.log").read_text(encoding="utf-8", errors="replace") if (klasor / "belge.log").exists() else ""
            raise KullaniciHatasi("LaTeX derlemesi başarısız: " + latex_hata_ozeti(gunluk))
        return pdf.read_bytes()
    finally:
        shutil.rmtree(klasor, ignore_errors=True)


def latex_hata_ozeti(gunluk: str, en_cok: int = 8) -> str:
    """C45: LaTeX günlüğünden hata özeti. "! Undefined control sequence." tek başına hangi komutun
    tanımsız olduğunu söylemez; asıl bilgi birkaç satır aşağıdaki "l.42 \\komut" satırındadır. Her hata satırına
    o satırı (satır numarası ve hatanın geçtiği yer) eklenir; böylece ajan hatayı tahminle düzeltmez.

    C49 (canlı deneme #5): derleme -file-line-error ile yapılır, hata satırı "!" ile değil "./belge.tex:48: …" ile
    başlar; bu biçime de aynı ek yapılır. Tanımsız komutta, TeX'in "top line" dediği hatadan sonraki ilk satırın
    sonundaki komut adı da verilir: hata bir makronun içindeyse "l.<n>" satırı yalnızca makroyu (ör. \\cvhead)
    gösterir, tanımsız olan (ör. \\parGitHub) yalnızca o satırdadır."""
    satirlar = gunluk.splitlines()
    hatalar: list[str] = []
    for i, s in enumerate(satirlar):
        if not (s.startswith("!") or ":error" in s or re.match(r"^.*:\d+: ", s)):
            continue
        sonraki = satirlar[i + 1:i + 8]
        ekler = []
        if "Undefined control sequence" in s and sonraki:
            tanimsiz = re.search(r"(\\[A-Za-z@]+)\s*$", sonraki[0])
            if tanimsiz:
                ekler.append(f"tanımsız komut: {tanimsiz.group(1)}")
        yer = next((x.strip() for x in sonraki if re.match(r"^l\.\d+", x)), None)
        if yer:
            ekler.append(yer)
        hatalar.append(f"{s} ({'; '.join(ekler)})" if ekler else s)
        if len(hatalar) >= en_cok:
            break
    return " | ".join(hatalar or satirlar[-en_cok:])


def _render(sablon_klasoru: Path, ana_dosya: str, baglam_: dict) -> str:
    import jinja2

    try:
        return jinja_ortami(sablon_klasoru).get_template(ana_dosya).render(**baglam_)
    except jinja2.UndefinedError as e:
        raise KullaniciHatasi(f"Şablon işlenemedi: {e}. Kullanılabilir değişkenler: {', '.join(sorted(baglam_))} "
                              "(alanları sablon-uyarlayici talimatındaki 'Şablon bağlamı' bölümünde)") from None
    except jinja2.TemplateError as e:
        raise KullaniciHatasi(f"Şablon işlenemedi: {e}") from None


# ---------------------------------------------------------------- denetim kaydı
def _denetim_yolu(d: Depo, belge: Any) -> Path:
    return d.kok / belge["denetim_dosyasi"]


def _denetimi_guncelle(d: Depo, belge_id: int, kaynak: str, sorunlar: list[dict], tur_artir: bool = False) -> int:
    """Denetim dosyasındaki bir kaynağın bulgularını yazar ve kritik sayısını yeniden hesaplar.

    C33: iki denetçinin sonucu paralel kaydedilince oku-değiştir-yaz yarışında biri diğerini eziyor, kritik
    bulgu kayboluyordu. Okuma, yazma ve hesap tek BEGIN IMMEDIATE içinde yapılır (süreçler ve iş parçacıkları
    arasında sıraya girer)."""
    with d.islem() as db:
        b = db.execute("SELECT denetim_dosyasi FROM belge WHERE id=?", (belge_id,)).fetchone()
        yol = _denetim_yolu(d, b)
        denetim = json_oku(yol, {}) or {}
        denetim[kaynak] = sorunlar
        if kaynak in ("icerik", "pdf"):
            denetim.setdefault("gecmis", []).append({"kaynak": kaynak, "zaman": simdi(), "sorun_sayisi": len(sorunlar)})
        json_yaz(yol, denetim)
        tumu = [s for k in ("kod", "pdf_kod", "icerik", "pdf") for s in denetim.get(k) or []]
        kritik = sum(1 for s in tumu if s.get("onem") == "kritik")
        uyarilar = [s for s in tumu if s.get("onem") != "kritik"]
        db.execute("UPDATE belge SET kritik_sorun=?, kalan_sorunlar=? WHERE id=?",
                   (kritik, json.dumps(uyarilar, ensure_ascii=False), belge_id))
        if tur_artir:
            db.execute("UPDATE belge SET denetim_turu=min(3, denetim_turu+1) WHERE id=?", (belge_id,))
    return kritik


def _belge(d: Depo, belge_id: int) -> Any:
    b = d.db.execute("SELECT * FROM belge WHERE id=?", (belge_id,)).fetchone()
    if b is None:
        raise KullaniciHatasi(f"Belge yok: {belge_id}")
    return b


def denetim_kaydet(d: Depo, belge_id: int, kaynak: str, sorunlar: list[dict]) -> dict[str, Any]:
    if kaynak not in ("icerik", "pdf"):
        raise KullaniciHatasi("kaynak: icerik (icerik-denetcisi) | pdf (pdf-denetcisi)")
    b = _belge(d, belge_id)
    if not b["guncel"]:
        raise KullaniciHatasi("Bu belge güncel sürüm değil")
    for s in sorunlar:
        if s.get("onem") not in ("kritik", "uyari"):
            raise KullaniciHatasi("Her sorunun onem alanı 'kritik' ya da 'uyari' olmalı")
    if not b["denetim_dosyasi"]:
        raise KullaniciHatasi("Bu belgenin denetim kaydı yok; denetçiler yalnızca CV için çalışır")
    kritik = _denetimi_guncelle(d, belge_id, kaynak, sorunlar, tur_artir=kaynak == "icerik")
    return {"belge_id": belge_id, "kritik_sorun": kritik,
            "not": "Kritik sorun kaldıkça bu belge için gönderim paketi oluşturulamaz."}


# ---------------------------------------------------------------- CV
def _ek_adi(profil: dict, ek: str) -> str:
    ad = "-".join(p.capitalize() for p in sadelestir(profil.get("kisisel", {}).get("ad_soyad") or "aday").split("-"))
    return f"{ad}-{ek}.pdf"


def _yeni_belge(d: Depo, basvuru: dict, tur: str, dil: str, sablon: str | None, dosyalar: dict[str, Path],
                pdf: bytes, ek_dosya_adi: str, kritik: int, uyarilar: list,
                profil_surumu: int | None = None) -> tuple[int, int]:
    with d.islem() as db:
        if profil_surumu is not None:
            # Başvurunun profil sürümü, güncel belgenin dayandığı sürümdür (C24: başvuru eski profille açılıp
            # CV yeni profille yazılınca "eski profile göre" yanlış alarmı veriliyordu).
            db.execute("UPDATE basvuru SET profil_surumu=? WHERE id=?", (profil_surumu, basvuru["id"]))
        surum = (db.execute("SELECT max(surum) AS m FROM belge WHERE basvuru_id=? AND tur=?",
                            (basvuru["id"], tur)).fetchone()["m"] or 0) + 1
        hedefler = {k: Path(str(v).replace("{surum}", str(surum))) for k, v in dosyalar.items()}
        hedefler["pdf"].parent.mkdir(parents=True, exist_ok=True)
        hedefler["pdf"].write_bytes(pdf)
        db.execute("UPDATE belge SET guncel=0 WHERE basvuru_id=? AND tur=? AND guncel=1", (basvuru["id"], tur))
        imlec = db.execute(
            "INSERT INTO belge(basvuru_id, tur, surum, dil, sablon, kaynak_dosya, pdf_dosya, icerik_dosyasi, denetim_dosyasi,"
            " kritik_sorun, kalan_sorunlar, ek_dosya_adi, mime, bayt_sha256, boyut, olusturulma)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (basvuru["id"], tur, surum, dil, sablon, d.goreli(hedefler["kaynak"]), d.goreli(hedefler["pdf"]),
             d.goreli(hedefler["icerik"]) if "icerik" in hedefler else None,
             d.goreli(hedefler["denetim"]) if "denetim" in hedefler else None,
             kritik, json.dumps(uyarilar, ensure_ascii=False), ek_dosya_adi, "application/pdf",
             sha256_bayt(pdf), len(pdf), simdi()),
        )
        # Yeni belge, eski paketi ve onayı geçersiz kılar (yeniden paket + onay gerekir)
        db.execute("UPDATE gonderim_paketi SET gecerli=0 WHERE basvuru_id=? AND gecerli=1", (basvuru["id"],))
        guncel = db.execute("SELECT durum FROM basvuru WHERE id=?", (basvuru["id"],)).fetchone()["durum"]
        if guncel in ("secildi", "incelemede", "onaylandi", "gonderim_hatasi"):
            durum_degistir_db(db, basvuru["id"], "hazirlaniyor", f"yeni {tur} sürümü {surum}")
    return imlec.lastrowid, surum


def cv_olustur(d: Depo, basvuru_id: int, icerik: dict, sablon: str | None = None) -> dict[str, Any]:
    b = basvuru_getir(d, basvuru_id)
    if b["durum"] not in CV_YAZILABILIR_DURUMLAR:
        raise KullaniciHatasi(f"Başvuru '{b['durum']}' durumunda; yeni CV oluşturulamaz")
    profil = profil_mod.guncel_profil(d)
    # Şablonu içerik JSON'u seçmez: cv-yazari talimatındaki örnekten kopyalanan "sade", kullanıcının varsayılan
    # şablonunu eziyordu (10 Ara 2026). Yalnızca açıkça verilen şablon ya da tercihlerdeki varsayılan geçerli.
    sablon = sablon or profil_mod.tercihler_oku(d)["belge"]["varsayilan_sablon"]
    sablon_klasoru = _sablon_klasoru(d, sablon)
    bildirim = json_oku(sablon_klasoru / "sablon.json")
    kod_sorunlari = icerik_denetle(profil, icerik)
    foto = fotograf_yolu(d)
    tex = _render(sablon_klasoru, bildirim["ana_dosya"], baglam(profil, icerik, foto))
    pdf = derle(tex, bildirim["motor"], sablon_klasoru, {FOTOGRAF_DERLEME_ADI: foto} if foto else None)

    klasor = d.kok / b["klasor"]
    taban = klasor / "cv-v{surum}"
    dosyalar = {"kaynak": Path(f"{taban}.tex"), "pdf": Path(f"{taban}.pdf"), "icerik": Path(f"{taban}.icerik.json"),
                "denetim": Path(f"{taban}.denetim.json")}
    kritik = sum(1 for s in kod_sorunlari if s["onem"] == "kritik")
    uyarilar = [s for s in kod_sorunlari if s["onem"] != "kritik"]
    belge_id, surum = _yeni_belge(d, b, "cv", icerik.get("dil", "tr"), sablon, dosyalar, pdf,
                                  _ek_adi(profil, "CV"), kritik, uyarilar, profil.get("profil_surumu"))
    yollar = {k: Path(str(v).replace("{surum}", str(surum))) for k, v in dosyalar.items()}
    metin_yaz(yollar["kaynak"], tex)
    json_yaz(yollar["icerik"], icerik)
    json_yaz(yollar["denetim"], {"kod": kod_sorunlari, "pdf_kod": [], "icerik": [], "pdf": [], "gecmis": []})
    return {"belge_id": belge_id, "surum": surum, "sablon": sablon, "pdf": str(yollar["pdf"]),
            "kod_sorunlari": kod_sorunlari, "kritik_sorun": kritik,
            "sonraki_adim": "pdf_incele, sonra icerik-denetcisi ve pdf-denetcisi; sonuçları denetim_kaydet ile kaydet."}


# ---------------------------------------------------------------- PDF inceleme
def _sade(metin: str) -> str:
    return sadelestir(metin).replace("-", "")


def pdf_ozellikleri(pdf_yolu: Path, profil: dict, png_klasoru: Path | None) -> dict[str, Any]:
    import pymupdf

    sorunlar: list[dict[str, Any]] = []
    pngler: list[str] = []
    son_sayfa_satir = 0
    with pymupdf.open(str(pdf_yolu)) as pdf:
        metin = "\n".join(s.get_text() for s in pdf)
        sayfa_sayisi = pdf.page_count
        if sayfa_sayisi > 1:
            son_sayfa_satir = gorunen_satir_sayisi(pdf[sayfa_sayisi - 1])
        for i, sayfa in enumerate(pdf, start=1):
            if png_klasoru is not None:
                yol = png_klasoru / f"sayfa-{i}.png"
                sayfa.get_pixmap(dpi=150).save(str(yol))
                pngler.append(str(yol))
            alan = sayfa.rect
            for blok in sayfa.get_text("blocks"):
                x0, y0, x1, y1 = blok[:4]
                if x0 < 8 or y0 < 8 or x1 > alan.width - 8 or y1 > alan.height - 8:
                    sorunlar.append({"sayfa": i, "tur": "tasma", "onem": "uyari", "neden": "Metin sayfa kenarına taşıyor"})
                    break
            for f in sayfa.get_fonts():
                if f[1] == "n/a" or f[1] == "":
                    sorunlar.append({"sayfa": i, "tur": "duzen", "onem": "uyari", "neden": f"Gömülü olmayan yazı tipi: {f[3]}"})
    if sayfa_sayisi > 1:
        # C62 (canlı deneme): yazar yalnızca "2 sayfa" bilgisiyle ne kadar kısaltacağını bilemedi; CV tek sayfaya
        # üçüncü derlemede indi. Son sayfadaki satır sayısı kısaltma miktarını verir.
        sorunlar.append({"tur": "duzen", "onem": "uyari",
                         "neden": f"{sayfa_sayisi} sayfa; staj ve yeni mezun CV'si için 1 sayfa önerilir. Son sayfada "
                                  f"{son_sayfa_satir} satır var: tek sayfaya sığması için en az bu kadar satır kısaltılmalı"})
    if "\ufffd" in metin:
        sorunlar.append({"tur": "karakter", "onem": "kritik", "neden": "Metin katmanında bozuk karakter var"})
    # C24: bazı Type 1 yazı tipleri (ör. charter) ğ/ş/İ'yi harf + ayrı aksanla çizer; metin katmanı "Ça˘glar"
    # olur ve ATS adı yanlış okur. Bu aksan işaretleri normal Türkçe/İngilizce metinde geçmez.
    ayri_aksanlar = sorted({c for c in metin if c in "˘˙¸˛ˇ˝"})
    if ayri_aksanlar:
        sorunlar.append({"tur": "karakter", "onem": "kritik",
                         "neden": f"Metin katmanında harften ayrı aksan işareti var ({' '.join(ayri_aksanlar)}): yazı tipi "
                                  "Türkçe harfleri birleşik çizmiyor; ATS 'Ça˘glar' gibi okur. Tam T1 glifli bir yazı tipi "
                                  "(ör. lmodern, XCharter) kullanın"})
    duz = _sade(metin)
    kisi = profil.get("kisisel") or {}
    for alan in ("ad_soyad", "eposta"):
        if kisi.get(alan) and _sade(kisi[alan]) not in duz:
            sorunlar.append({"tur": "ats", "onem": "kritik", "neden": f"{alan} metin katmanında bulunamadı"})
    if kisi.get("telefon"):
        rakamlar = re.sub(r"\D", "", kisi["telefon"])
        if rakamlar and rakamlar not in re.sub(r"\D", "", metin):
            sorunlar.append({"tur": "ats", "onem": "kritik", "neden": "telefon metin katmanında bulunamadı"})
    return {"sayfa_sayisi": sayfa_sayisi, "son_sayfa_satir": son_sayfa_satir, "metin": metin,
            "sayfa_goruntuleri": pngler, "sorunlar": sorunlar}


def gorunen_satir_sayisi(sayfa) -> int:
    """Sayfadaki görünen metin satırı sayısı: aynı yükseklikteki parçalar (ör. sağa yaslı tarih) tek satır sayılır."""
    yukseklikler = set()
    for blok in sayfa.get_text("dict")["blocks"]:
        if blok.get("type") != 0:
            continue
        for satir in blok["lines"]:
            if "".join(s["text"] for s in satir["spans"]).strip():
                yukseklikler.add(round(satir["bbox"][3] / 3))
    return len(yukseklikler)


def pdf_incele(d: Depo, belge_id: int) -> dict[str, Any]:
    b = _belge(d, belge_id)
    if not b["pdf_dosya"]:
        raise KullaniciHatasi("Bu belgenin PDF'i yok")
    profil = profil_mod.guncel_profil(d)
    png_klasoru = Path(tempfile.mkdtemp(prefix=f"cvo-pdf-{belge_id}-"))
    sonuc = pdf_ozellikleri(d.kok / b["pdf_dosya"], profil, png_klasoru)
    if b["denetim_dosyasi"]:
        sonuc["kritik_sorun"] = _denetimi_guncelle(d, belge_id, "pdf_kod", sonuc["sorunlar"])
    sonuc["not"] = "Sayfa görüntüleri geçicidir; pdf-denetcisi'ne yolları ve metin katmanını ver."
    return sonuc


# ---------------------------------------------------------------- ön yazı ve diğer metinler
def metin_belgesi_kaydet(d: Depo, basvuru_id: int, tur: str, metin: dict) -> dict[str, Any]:
    b = basvuru_getir(d, basvuru_id)
    klasor = d.kok / b["klasor"]
    if tur in ("eposta", "form"):
        sayi = len(list(klasor.glob(f"{tur}-taslak-v*.md"))) + 1
        yol = klasor / f"{tur}-taslak-v{sayi}.md"
        if tur == "eposta":
            govde = f"Konu: {metin.get('konu', '')}\n\n{metin.get('govde', '')}\n"
        else:
            govde = str(metin.get("metin") or metin.get("on_yazi") or "") + "\n"
        metin_yaz(yol, govde)
        return {"dosya": str(yol), "not": "Taslak kaydedildi; e-posta gönderimi için paket_olustur gerekir."}
    if tur != "on_yazi":
        raise KullaniciHatasi("tur: on_yazi | eposta | form")
    if b["durum"] not in CV_YAZILABILIR_DURUMLAR:
        raise KullaniciHatasi(f"Başvuru '{b['durum']}' durumunda; yeni belge oluşturulamaz")
    profil = profil_mod.guncel_profil(d)
    dil = metin.get("dil") if metin.get("dil") in ("tr", "en") else "tr"
    paragraflar = metin.get("paragraflar") or [p for p in str(metin.get("on_yazi") or "").split("\n\n") if p.strip()]
    if not paragraflar:
        raise KullaniciHatasi("Ön yazı metni boş")
    bugun = date.today()
    baglam_ = {"kisi": kisi_bilgisi(profil), "alici": metin.get("alici") or "",
               "tarih": f"{bugun.day} {AYLAR[dil][bugun.month - 1]} {bugun.year}", "paragraflar": paragraflar}
    klasor_sablon = Path(str(PAKET_SABLONLARI.joinpath("_on_yazi")))
    tex = _render(klasor_sablon, "on-yazi.tex.j2", baglam_)
    pdf = derle(tex, "pdflatex", None)
    taban = klasor / "on-yazi-v{surum}"
    dosyalar = {"kaynak": Path(f"{taban}.tex"), "pdf": Path(f"{taban}.pdf")}
    belge_id, surum = _yeni_belge(d, b, "on_yazi", dil, "_on_yazi", dosyalar, pdf,
                                  _ek_adi(profil, "On-Yazi" if dil == "tr" else "Cover-Letter"), 0, [])
    yol_tex = Path(str(dosyalar["kaynak"]).replace("{surum}", str(surum)))
    metin_yaz(yol_tex, tex)
    metin_yaz(yol_tex.with_suffix(".md"), "\n\n".join(paragraflar) + "\n")
    return {"belge_id": belge_id, "surum": surum, "pdf": str(yol_tex.with_suffix(".pdf"))}


# ---------------------------------------------------------------- kullanıcı şablonları (T7)
def _sablon_dogrula(cv_tex_j2: str, sablon: dict) -> dict:
    if sablon.get("motor") not in ("pdflatex", "xelatex"):
        raise KullaniciHatasi("sablon.motor: pdflatex | xelatex")
    yasak = YASAK_LATEX.search(cv_tex_j2)
    if yasak:
        raise KullaniciHatasi(f"Şablonda izin verilmeyen LaTeX yapısı: {yasak.group(0)[:40]}")
    yapisanlar = yapisan_komutlar(cv_tex_j2)
    if yapisanlar:
        raise KullaniciHatasi(
            "Şablonda bir LaTeX komutu ardından gelen metne ya da değişkene yapışıyor; derlemede tanımsız komut olur "
            "(ör. \\par + GitHub → \\parGitHub). \\BLOCK{…} ile biten satırın sonundaki satır sonu silinir (trim_blocks). "
            "Komuttan hemen sonra {} koy (ör. \\par{}, \\raggedright{}): " + "; ".join(yapisanlar[:6]))
    bildirim = dict(sablon)
    bildirim.update(kaynak="kullanici", ana_dosya="cv.tex.j2")
    return bildirim


_KOMUTLA_BITER = re.compile(r"(?<!\\)(?:\\\\)*(\\[A-Za-z]+)\Z")  # $ sondaki satır sonundan önce de eşleşirdi


# C57 (canlı deneme #11): "LinkedIn: \cvlink{…}" gibi etiket ile bağlantı arasında normal boşluk olunca uzun bağlantı
# satır sonunda etiketten koptu. Etiketten sonra bölünmez boşluk (~) gerekir.
_BOLUNEBILIR_ETIKET = re.compile(r"(\S{0,24}):[ \t]+(\\(?:href|url|[A-Za-z]*link)\b)")


def bolunebilir_etiketler(cv_tex_j2: str) -> list[str]:
    r"""Etiketinden ayrı satıra düşebilecek bağlantılar: "satır N: 'LinkedIn: \cvlink' → 'LinkedIn:~\cvlink'"."""
    sonuc = []
    for no, satir in enumerate(cv_tex_j2.splitlines(), start=1):
        if satir.lstrip().startswith("%"):
            continue
        for m in _BOLUNEBILIR_ETIKET.finditer(satir):
            etiket = m.group(1).rsplit("}", 1)[-1] or m.group(1)  # etiket bir \BLOCK{…} ile bitebilir
            sonuc.append(f"satır {no}: '{etiket}: {m.group(2)}' → '{etiket}:~{m.group(2)}'")
    return sonuc


def yapisan_komutlar(cv_tex_j2: str) -> list[str]:
    """C49 (canlı deneme #6): harfle biten bir LaTeX komutunun hemen ardından gelen metin ya da \\VAR{…} değeri
    komut adına yapışır: "{\\raggedright\\VAR{ozet}}" → "\\raggedrightJava", "\\par\\BLOCK{endif}⏎GitHub" →
    "\\parGitHub" (trim_blocks blok etiketinden sonraki satır sonunu siler). Derleme bunu "Undefined control
    sequence" olarak bildirir ve şablon ajanı tahminle düzeltmeye çalışıyordu (önizleme iki kez düştü).
    Jinja'nın kendi lexer'ı kullanılır: trim_blocks/lstrip_blocks uygulanmış haliyle hangi metin parçalarının
    yan yana geleceği görülür. Bloklar çıktı üretmez, aradan geçilir; if/elif/else dalları birbirine bağlanmaz."""
    import jinja2

    try:
        tokenler = list(jinja_ortami(Path(".")).lex(cv_tex_j2))
    except jinja2.TemplateSyntaxError:
        return []  # sözdizimi hatasını _render ayrıca bildirir
    sorunlar: list[str] = []
    onceki: tuple[int, str] | None = None  # (satır, komut): son metin parçası bir komutla bitiyorsa
    if_yigini: list[tuple[int, str] | None] = []
    blok_basi = False
    for satir, tur, deger in tokenler:
        if tur == "block_begin":
            blok_basi = True
            continue
        if tur == "name" and blok_basi:
            blok_basi = False
            if deger == "if":
                if_yigini.append(onceki)
            elif deger in ("elif", "else") and if_yigini:
                onceki = if_yigini[-1]  # başka dal: önceki dalın sonu bu dalın başına bitişmez
            elif deger == "endif" and if_yigini:
                if_yigini.pop()
            continue
        if tur not in ("whitespace", "name"):
            blok_basi = False
        if tur == "data":
            if onceki and re.match(r"[A-Za-z]", deger):
                sorunlar.append(f"satır {onceki[0]}: {onceki[1]} ardından '{deger[:15].strip()}'")
            komut = _KOMUTLA_BITER.search(deger)
            onceki = (satir + deger.count("\n"), komut.group(1)) if komut else None
        elif tur == "variable_begin":
            if onceki:
                sorunlar.append(f"satır {onceki[0]}: {onceki[1]} ardından \\VAR{{…}}")
            onceki = None
    return sorunlar


def _sablon_ozeti(cv_tex_j2: str, bildirim: dict) -> str:
    """Önizlenen ile kaydedilenin aynı olduğunu bağlamak için (ad hariç)."""
    return sha256_metin(cv_tex_j2 + json.dumps({k: v for k, v in bildirim.items() if k != "ad"},
                                               sort_keys=True, ensure_ascii=False))


def sablon_onizle(d: Depo, cv_tex_j2: str, sablon: dict) -> dict[str, Any]:
    bildirim = _sablon_dogrula(cv_tex_j2, sablon)
    _kaynak_dosyasi(d, bildirim.get("kaynak_dosya"))
    profil = json.loads(ORNEK.joinpath("ornek-profil.json").read_text(encoding="utf-8"))
    icerik = json.loads(ORNEK.joinpath("ornek-icerik.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="cvo-sablon-") as gecici:
        Path(gecici, "cv.tex.j2").write_text(cv_tex_j2, encoding="utf-8")
        foto = fotograf_yolu(d)  # varsa kullanıcının fotoğrafıyla: fotoğraf alanının yerleşimi önizlemede görünsün
        tex = _render(Path(gecici), "cv.tex.j2", baglam(profil, icerik, foto))
    pdf = derle(tex, bildirim["motor"], None, {FOTOGRAF_DERLEME_ADI: foto} if foto else None)
    ozet = _sablon_ozeti(cv_tex_j2, bildirim)
    klasor = d.kok / "sablonlar" / "_onizleme"
    klasor.mkdir(parents=True, exist_ok=True)
    pdf_yolu = klasor / f"{sadelestir(str(sablon.get('ad') or 'sablon'))}-{ozet[:8]}.pdf"
    pdf_yolu.write_bytes(pdf)
    png = Path(tempfile.mkdtemp(prefix="cvo-sablon-png-"))
    inceleme = pdf_ozellikleri(pdf_yolu, profil, png)
    kayit = json_oku(klasor / "onizlenenler.json", {}) or {}
    kayit[ozet] = simdi()
    json_yaz(klasor / "onizlenenler.json", kayit)
    return {"onizleme_pdf": str(pdf_yolu), "sayfa_goruntuleri": inceleme["sayfa_goruntuleri"],
            "metin": inceleme["metin"], "sorunlar": inceleme["sorunlar"], "ats_uyarisi": bildirim.get("ats_uyarisi"),
            "uyarilar": [f"Bağlantı etiketinden ayrı satıra düşebilir; etiketten sonra ~ koy: {x}"
                         for x in bolunebilir_etiketler(cv_tex_j2)],
            "not": "metin, PDF'in metin katmanıdır (ATS'nin okuyacağı); Türkçe karakterleri burada denetle. "
                   "Kullanıcı önizlemeyi onaylarsa aynı içerikle sablon_kaydet çağır."}


def sablon_kaydet(d: Depo, ad: str, cv_tex_j2: str, sablon: dict) -> dict[str, Any]:
    bildirim = _sablon_dogrula(cv_tex_j2, dict(sablon, ad=ad))
    ozet = _sablon_ozeti(cv_tex_j2, bildirim)
    kayit = json_oku(d.kok / "sablonlar" / "_onizleme" / "onizlenenler.json", {}) or {}
    if ozet not in kayit:
        raise KullaniciHatasi("Bu şablon içeriği önizlenmedi; önce sablon_onizle ile derleyip kullanıcıya göster")
    kisa = sadelestir(ad)
    if (Path(str(PAKET_SABLONLARI)) / kisa).exists():
        raise KullaniciHatasi(f"'{kisa}' hazır bir şablonun adı; başka ad seçin")
    hedef = d.kok / "sablonlar" / kisa
    kaynak = _kaynak_dosyasi(d, bildirim.get("kaynak_dosya"))
    metin_yaz(hedef / "cv.tex.j2", cv_tex_j2)
    bildirim["ad"] = kisa
    if kaynak is not None:
        # PDF'ten yeniden çizilen şablonda özgün tasarım dosyası şablonla birlikte saklanır (karşılaştırma için)
        kopya = hedef / f"ozgun-tasarim{kaynak.suffix}"
        shutil.copy2(kaynak, kopya)
        bildirim["kaynak_dosya"] = d.goreli(kopya)
    json_yaz(hedef / "sablon.json", bildirim)
    return {"ad": kisa, "klasor": str(hedef)}


# ---------------------------------------------------------------- PDF ya da görüntüden şablon (C28)
KAYNAK_UZANTILARI = (".pdf", ".png", ".jpg", ".jpeg")
KAYNAK_AZAMI_BAYT = 20 * 1024 * 1024
KAYNAK_AZAMI_SAYFA = 2
BELGE_UZANTILARI = (".docx", ".doc", ".odt", ".rtf", ".pages")


def _kaynak_dosyasi(d: Depo, goreli: Any) -> Path | None:
    """sablon.json'daki kaynak_dosya yalnızca sablon_kaynagi_incele'nin kopyaladığı bir dosyayı gösterebilir."""
    if not goreli:
        return None
    kok = (d.kok / "sablonlar" / "_kaynak").resolve()
    yol = (d.kok / str(goreli)).resolve()
    if yol.parent != kok or not yol.is_file():
        raise KullaniciHatasi("sablon.kaynak_dosya, sablon_kaynagi_incele'nin döndürdüğü 'kaynak' yolu olmalı")
    return yol


def _mm(deger: float) -> float:
    return round(deger * 25.4 / 72, 1)


def _renk(renk: Any) -> str | None:
    if isinstance(renk, int):
        return f"#{renk & 0xFFFFFF:06X}"
    if isinstance(renk, (tuple, list)) and len(renk) >= 3:
        return "#" + "".join(f"{max(0, min(255, round(float(c) * 255))):02X}" for c in renk[:3])
    return None


def _beyaz(renk: str) -> bool:
    return all(int(renk[i:i + 2], 16) >= 0xF5 for i in (1, 3, 5))


def _en_cok(sayac: dict, adet: int) -> list:
    return sorted(sayac.items(), key=lambda x: -x[1])[:adet]


def _sutun_tahmini(bloklar: list[tuple], genislik: float) -> dict[str, Any]:
    """Metnin neredeyse hiç kesmediği ve iki yanında da metin bulunan dikey bir ayrım çizgisi arar.
    Sayfa başındaki ad/unvan şeridi gibi iki sütunu da kesen kısa bloklar (metnin en fazla %8'i) göz ardı edilir."""
    toplam = sum(len(b[4]) for b in bloklar) or 1
    # Aynı sol/sağ dağılımını veren ardışık x'ler bir sütun boşluğudur; ayrım, boşluğun ortasıdır.
    bosluklar: list[list] = []  # [ilk_x, son_x, sol]
    for x in range(int(genislik * 0.2), int(genislik * 0.8), 2):
        if sum(len(b[4]) for b in bloklar if b[0] < x < b[2]) / toplam > 0.08:
            continue
        sol = sum(len(b[4]) for b in bloklar if b[2] <= x)
        if sol + sum(len(b[4]) for b in bloklar if b[0] >= x) < toplam * 0.92:
            continue
        if min(sol, toplam - sol) / toplam < 0.12:
            continue
        if bosluklar and bosluklar[-1][1] == x - 2 and bosluklar[-1][2] == sol:
            bosluklar[-1][1] = x
        else:
            bosluklar.append([x, x, sol])
    if not bosluklar:
        return {"tahmin": 1}
    ilk, son, _ = min(bosluklar, key=lambda b: (abs(b[2] / toplam - 0.5), -(b[1] - b[0])))
    orta = (ilk + son) / 2
    return {"tahmin": 2, "ayrim_mm": _mm(orta), "bosluk_mm": [_mm(ilk), _mm(son)],
            "sol_genislik_orani": round(orta / genislik, 2)}


def sablon_kaynagi_incele(d: Depo, dosya_yolu: str) -> dict[str, Any]:
    import pymupdf

    yol = Path(dosya_yolu).expanduser()
    if not yol.is_file():
        raise KullaniciHatasi(f"Dosya bulunamadı: {dosya_yolu}")
    uzanti = yol.suffix.lower()
    if uzanti in (".tex", ".zip"):
        raise KullaniciHatasi("LaTeX kaynağı bu araçla incelenmez: .tex/.zip doğrudan sablon-uyarlayici'ya verilir "
                              "(tasarım birebir korunur)")
    if uzanti in BELGE_UZANTILARI:
        raise KullaniciHatasi("Word ya da belge dosyasından tasarım okunamaz. Dosyayı önce PDF olarak kaydedin "
                              "(Word: Dosya → Farklı Kaydet → PDF) ve PDF'i verin")
    if uzanti not in KAYNAK_UZANTILARI:
        raise KullaniciHatasi("Desteklenen biçimler: .pdf, .png, .jpg (LaTeX kaynağı için .tex)")
    if yol.stat().st_size > KAYNAK_AZAMI_BAYT:
        raise KullaniciHatasi("Dosya 20 MB'tan büyük")
    veri = yol.read_bytes()
    try:
        belge = pymupdf.open(stream=veri, filetype=uzanti[1:])
    except Exception as hata:  # bozuk ya da şifreli dosya
        raise KullaniciHatasi(f"Dosya açılamadı: {hata}") from None
    hedef = d.kok / "sablonlar" / "_kaynak" / f"{sadelestir(yol.stem)}-{sha256_bayt(veri)[:8]}{uzanti}"
    hedef.parent.mkdir(parents=True, exist_ok=True)
    hedef.write_bytes(veri)

    png_klasoru = Path(tempfile.mkdtemp(prefix="cvo-sablon-kaynak-"))
    pngler: list[str] = []
    yazi_tipleri: dict[tuple, int] = {}
    metin_renkleri: dict[str, int] = {}
    dolgu_renkleri: dict[str, float] = {}
    cizgi_renkleri: dict[str, int] = {}
    basliklar: dict[tuple, dict[str, Any]] = {}
    sekiller: list[dict[str, Any]] = []
    gorseller: list[dict[str, Any]] = []
    blok_ozeti: list[dict[str, Any]] = []
    kenar = {"sol": None, "ust": None, "sag": None}
    sutun: dict[str, Any] = {"tahmin": 1}
    uyarilar: list[str] = []
    with belge:
        sayfa_sayisi = belge.page_count
        if sayfa_sayisi > KAYNAK_AZAMI_SAYFA:
            uyarilar.append(f"{sayfa_sayisi} sayfa; yalnızca ilk {KAYNAK_AZAMI_SAYFA} sayfa incelendi")
        ilk = belge[0].rect
        boyut = {"genislik": _mm(ilk.width), "yukseklik": _mm(ilk.height)}
        for i in range(min(sayfa_sayisi, KAYNAK_AZAMI_SAYFA)):
            sayfa = belge[i]
            alan = sayfa.rect
            png = png_klasoru / f"ozgun-sayfa-{i + 1}.png"
            sayfa.get_pixmap(dpi=150).save(str(png))
            pngler.append(str(png))
            boyutlar: list[float] = []
            for blok in sayfa.get_text("dict")["blocks"]:
                for satir in blok.get("lines", []):
                    for parca in satir["spans"]:
                        metin = parca["text"].strip()
                        if not metin:
                            continue
                        font = parca["font"].split("+")[-1]
                        renk = _renk(parca["color"]) or "#000000"
                        kalin = bool(parca["flags"] & 16) or "bold" in font.lower()
                        anahtar = (font, round(parca["size"], 1), renk, kalin)
                        yazi_tipleri[anahtar] = yazi_tipleri.get(anahtar, 0) + len(metin)
                        metin_renkleri[renk] = metin_renkleri.get(renk, 0) + len(metin)
                        boyutlar.extend([parca["size"]] * len(metin))
            govde = sorted(boyutlar)[len(boyutlar) // 2] if boyutlar else 0
            for blok in sayfa.get_text("dict")["blocks"]:
                for satir in blok.get("lines", []):
                    metin = "".join(p["text"] for p in satir["spans"]).strip()
                    parca = max(satir["spans"], key=lambda p: len(p["text"].strip()), default=None)
                    if not parca or not metin or len(metin) > 40 or not any(c.isalpha() for c in metin):
                        continue
                    font = parca["font"].split("+")[-1]
                    kalin = bool(parca["flags"] & 16) or "bold" in font.lower()
                    buyuk = metin.upper() == metin
                    if parca["size"] >= govde * 1.15 or (kalin and buyuk and len(metin) > 2):
                        stil = (font, round(parca["size"], 1), _renk(parca["color"]), kalin, buyuk)
                        kayit = basliklar.setdefault(stil, {"adet": 0, "ornekler": [], "x_mm": _mm(satir["bbox"][0])})
                        kayit["adet"] += 1
                        if len(kayit["ornekler"]) < 3:
                            kayit["ornekler"].append(metin)
            bloklar = [b for b in sayfa.get_text("blocks") if b[6] == 0 and b[4].strip()]
            for b in bloklar:
                kenar["sol"] = _mm(b[0]) if kenar["sol"] is None else min(kenar["sol"], _mm(b[0]))
                kenar["ust"] = _mm(b[1]) if kenar["ust"] is None else min(kenar["ust"], _mm(b[1]))
                sag = _mm(alan.width - b[2])
                kenar["sag"] = sag if kenar["sag"] is None else min(kenar["sag"], sag)
                if len(blok_ozeti) < 40:
                    blok_ozeti.append({"sayfa": i + 1, "x0": _mm(b[0]), "y0": _mm(b[1]), "x1": _mm(b[2]), "y1": _mm(b[3]),
                                       "ilk_satir": b[4].strip().splitlines()[0][:40]})
            if i == 0:
                sutun = _sutun_tahmini(bloklar, alan.width)
            sayfa_alani = alan.width * alan.height
            for cizim in sayfa.get_drawings():
                r = cizim["rect"]
                dolgu = _renk(cizim.get("fill"))
                if dolgu and not _beyaz(dolgu):
                    dolgu_renkleri[dolgu] = dolgu_renkleri.get(dolgu, 0) + r.width * r.height
                    if r.width * r.height >= sayfa_alani * 0.01 and len(sekiller) < 15:
                        sekiller.append({"sayfa": i + 1, "tur": "dolgu", "renk": dolgu, "x0": _mm(r.x0), "y0": _mm(r.y0),
                                         "x1": _mm(r.x1), "y1": _mm(r.y1)})
                cizgi = _renk(cizim.get("color"))
                if cizgi and not _beyaz(cizgi) and not dolgu:
                    cizgi_renkleri[cizgi] = cizgi_renkleri.get(cizgi, 0) + 1
                    if (r.width >= alan.width * 0.3 or r.height >= alan.height * 0.3) and len(sekiller) < 15:
                        sekiller.append({"sayfa": i + 1, "tur": "cizgi", "renk": cizgi, "kalinlik_pt": cizim.get("width"),
                                         "x0": _mm(r.x0), "y0": _mm(r.y0), "x1": _mm(r.x1), "y1": _mm(r.y1)})
            if uzanti == ".pdf":
                for g in sayfa.get_image_info()[:10]:
                    x0, y0, x1, y1 = g["bbox"]
                    gorseller.append({"sayfa": i + 1, "x0": _mm(x0), "y0": _mm(y0), "x1": _mm(x1), "y1": _mm(y1)})
    metin_var = bool(yazi_tipleri)
    if not metin_var:
        uyarilar.append("Metin katmanı yok (görüntü ya da taranmış PDF): yazı tipi, boyut ve renkleri yalnızca "
                        "sayfa görüntüsünden tahmin et")
    if gorseller:
        uyarilar.append(r"Fotoğraf ya da ikon var: fotoğraf alanını \BLOCK{if kisi.fotograf} ile koşullu yap ve "
                        r"\includegraphics{\VAR{kisi.fotograf}} ile bas (yoksa yerini baş harflerle doldur); "
                        "ikonları fontawesome5 ya da metinle karşıla. Fotoğrafı kullanıcı fotograf_kaydet ile ekler")
    if sutun["tahmin"] == 2:
        uyarilar.append("İki sütunlu düzen: ATS'ler sütunları karıştırabilir; ats_uyarisi yaz")
    return {
        "kaynak": d.goreli(hedef), "tur": "pdf" if uzanti == ".pdf" else "goruntu", "sayfa_sayisi": sayfa_sayisi,
        "sayfa_boyutu_mm": boyut, "sayfa_goruntuleri": pngler,
        "yazi_tipleri": [{"ad": k[0], "boyut_pt": k[1], "renk": k[2], "kalin": k[3], "karakter": n}
                         for k, n in _en_cok(yazi_tipleri, 12)],
        "baslik_stilleri": [{"font": k[0], "boyut_pt": k[1], "renk": k[2], "kalin": k[3], "buyuk_harf": k[4], **v}
                            for k, v in sorted(basliklar.items(), key=lambda x: -x[0][1])][:10],
        "renkler": {"metin": [r for r, _ in _en_cok(metin_renkleri, 6)],
                    "dolgu": [{"renk": r, "alan_orani": round(a / (ilk.width * ilk.height), 3)}
                              for r, a in _en_cok(dolgu_renkleri, 6)],
                    "cizgi": [r for r, _ in _en_cok(cizgi_renkleri, 6)]},
        "sekiller": sekiller, "gorseller": gorseller, "bloklar": blok_ozeti,
        "kenar_bosluklari_mm": kenar, "sutun": sutun, "metin_katmani_var": metin_var, "uyarilar": uyarilar,
        "not": "Sayfa görüntüleri geçicidir. Bu çıktıyı ve görüntüleri sablon-uyarlayici'ya 'PDF'ten yeniden çizim' "
               "kipinde ver; ajan kullanıcının kişisel metnini şablona yazmaz. Sonuç yaklaşık bir yeniden çizimdir; "
               "sablon.json'a kaynak_turu ve bu yanıttaki 'kaynak' yolu (kaynak_dosya) yazılır.",
    }
