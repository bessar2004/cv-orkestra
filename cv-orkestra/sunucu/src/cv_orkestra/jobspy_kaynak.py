"""C68: JobSpy ek ilan kaynağı (LinkedIn ve Indeed Türkiye).

Kullanıcı kararı (12 Aralık 2026): JobSpy isteğe bağlı değil; her anlık ve planlı aramada `ilan-arastirici` web
aramasının yanında ek kaynak olarak çalışır. Ana yol web araması ve /ilan-ekle'dir (Kariyer.net, Youthall,
techcareer ve şirket sayfaları JobSpy'da yok). Sınırlar: vekil sunucu yok, engelde (429) yeniden deneme yok, az istek
(site başına ~20 sonuç), sürüm sabit (pyproject + uv.lock dosya özetleri). JobSpy ayrı süreçte, zaman aşımıyla çalışır;
hata ya da engel aramanın geri kalanını durdurmaz.

Türkiye ayarları ve ayıklama burada: konum ayrıştırma (Indeed "İstanbul, T34, Türkiye", LinkedIn
"Ataşehir, Istanbul, Türkiye"), Türkiye dışı ilanlar, istenmeyen iş türü (staj aramasında tam zamanlı), yayın tarihi
sınırı. Kesin/olası tekrar, hariç şirket ve geçmiş başvurular yine ilanlari_kaydet'te ayıklanır.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from . import profil as profil_mod
from .depo import Depo
from .ortak import KullaniciHatasi, json_yaz, sadelestir

SITELER = ("linkedin", "indeed")
EN_FAZLA_POZISYON = 2
EN_FAZLA_KONUM = 2
SITE_BASINA_SONUC = 20
ZAMAN_ASIMI_SN = 240
CALISTIRICI = Path(__file__).with_name("jobspy_calistir.py")

ILLER = (
    "Adana Adıyaman Afyonkarahisar Ağrı Amasya Ankara Antalya Artvin Aydın Balıkesir Bilecik Bingöl Bitlis Bolu Burdur "
    "Bursa Çanakkale Çankırı Çorum Denizli Diyarbakır Edirne Elazığ Erzincan Erzurum Eskişehir Gaziantep Giresun "
    "Gümüşhane Hakkari Hatay Isparta Mersin İstanbul İzmir Kars Kastamonu Kayseri Kırklareli Kırşehir Kocaeli Konya "
    "Kütahya Malatya Manisa Kahramanmaraş Mardin Muğla Muş Nevşehir Niğde Ordu Rize Sakarya Samsun Siirt Sinop Sivas "
    "Tekirdağ Tokat Trabzon Tunceli Şanlıurfa Uşak Van Yozgat Zonguldak Aksaray Bayburt Karaman Kırıkkale Batman Şırnak "
    "Bartın Ardahan Iğdır Yalova Karabük Kilis Osmaniye Düzce"
).split()  # plaka sırasıyla: ILLER[33] = İstanbul (34)
_IL_ANAHTARI = {sadelestir(il): il for il in ILLER}
_ULKE = {"turkiye", "turkey"}
_PLAKA = re.compile(r"^T(\d{2})$")
_STAJ = re.compile(r"\bstaj|\bintern\b|\binternship|\btrainee\b|\bstage\b", re.IGNORECASE)
_IS_TURU = {"internship": "staj", "fulltime": "tam_zamanli", "parttime": "yari_zamanli"}
_JOBSPY_TURU = {"staj": "internship", "tam_zamanli": "fulltime", "yari_zamanli": "parttime"}


def _uzaktan_mi(konum: str) -> bool:
    return sadelestir(konum) in ("uzaktan", "remote")


_UNVAN_SOZCUKLERI = re.compile(
    r"\b(?:stajyeri|stajyer|stajı|staj|intern|internship|trainee|geliştiricisi|geliştirici|developer|engineer|"
    r"mühendisi|mühendis|uzmanı|uzman|specialist|programı|program|yetenek|genç|new|grad|junior)\b", re.IGNORECASE)


def indeed_terimi(pozisyon: str, staj: bool) -> str:
    """Indeed Türkiye uzun ve İngilizce unvanlarda neredeyse sonuç vermiyor (12 Aralık denemesi: "Backend Developer
    Intern" 0, "Backend Geliştirici Stajyeri" 2, "backend stajyer" 7–8, "yazılım stajyer" 10 ilan). Staj aramasında
    unvan sözcükleri atılıp kısa Türkçe ifade kurulur."""
    if not staj:
        return pozisyon
    cekirdek = " ".join(_UNVAN_SOZCUKLERI.sub(" ", pozisyon).split()) or "yazılım"
    return f"{cekirdek} stajyer".lower()


def arama_plani(kriterler: dict[str, Any]) -> list[dict[str, Any]]:
    """Kriterlerden JobSpy çağrılarını kurar: en fazla 2 pozisyon × 2 konum, site başına toplam ~20 sonuç."""
    pozisyonlar = [str(p).strip() for p in kriterler.get("hedef_pozisyonlar") or [] if str(p).strip()][:EN_FAZLA_POZISYON]
    if not pozisyonlar:
        raise KullaniciHatasi("JobSpy için hedef pozisyon gerekir (kriterlerde hedef_pozisyonlar boş)")
    tum_konumlar = [str(k).strip() for k in kriterler.get("konumlar") or [] if str(k).strip()]
    sehirler = [k for k in tum_konumlar if not _uzaktan_mi(k)][:EN_FAZLA_KONUM]
    yalniz_uzaktan = bool(tum_konumlar) and not sehirler
    turler = set(kriterler.get("is_turleri") or [])
    is_turu = _JOBSPY_TURU.get(next(iter(turler))) if len(turler) == 1 else None
    gun = kriterler.get("yayin_tarihi_son_gun")
    saat = int(gun) * 24 if isinstance(gun, (int, float)) and gun > 0 else None
    konumlar = sehirler or [None]
    sonuc_sayisi = max(5, SITE_BASINA_SONUC // (len(pozisyonlar) * len(konumlar)))
    plan: list[dict[str, Any]] = []
    for site in SITELER:
        for poz in pozisyonlar:
            for sehir in konumlar:
                terim = poz if site == "linkedin" else indeed_terimi(poz, turler == {"staj"})
                arama: dict[str, Any] = {"site": site, "search_term": terim, "results_wanted": sonuc_sayisi}
                if site == "linkedin":
                    arama["location"] = f"{sehir}, Türkiye" if sehir else "Türkiye"
                    # LinkedIn job_type'ı desteklemiyor ("job_type isn't supported"); iş türünü kod ayıklar
                    arama.update(hours_old=saat, is_remote=yalniz_uzaktan or None)
                else:  # Indeed: hours_old ile job_type/is_remote birlikte kullanılamaz; tarihi kod ayıklar
                    arama.update(location=sehir, country_indeed="Turkey")
                    if is_turu or yalniz_uzaktan:
                        arama.update(job_type=is_turu, is_remote=yalniz_uzaktan or None)
                    else:
                        arama["hours_old"] = saat
                arama = {k: v for k, v in arama.items() if v is not None}
                if arama not in plan:  # iki pozisyon aynı kısa ifadeye inebilir
                    plan.append(arama)
    return plan


def konum_ayristir(konum: str | None) -> tuple[str | None, str | None]:
    """("Ataşehir, Istanbul, Türkiye") → ("İstanbul", "Türkiye"); ("İstanbul, T34, Türkiye") → ("İstanbul", "Türkiye").
    Türkiye'de olduğu anlaşılmayan konumda ülke None döner."""
    parcalar = [p.strip() for p in (konum or "").split(",") if p.strip()]
    ulke = "Türkiye" if any(sadelestir(p) in _ULKE for p in parcalar) else None
    yerel = [p for p in parcalar if sadelestir(p) not in _ULKE]
    for p in yerel:
        m = _PLAKA.match(p)
        if m and 1 <= int(m.group(1)) <= len(ILLER):
            return ILLER[int(m.group(1)) - 1], "Türkiye"
    for p in reversed(yerel):
        if sadelestir(p) in _IL_ANAHTARI:
            return _IL_ANAHTARI[sadelestir(p)], "Türkiye"
    return (yerel[0] if yerel else None), ulke


def ilana_cevir(kayit: dict[str, Any], kriterler: dict[str, Any], bugun: date | None = None) -> tuple[dict | None, str]:
    """Bir JobSpy kaydını ilanlari_kaydet biçimine çevirir. (ilan, "") ya da (None, eleme nedeni) döner;
    açıklaması alınamayan ilan için neden "aciklama_yok"."""
    site = kayit.get("site") if kayit.get("site") in SITELER else None
    sirket, pozisyon = (kayit.get("company") or "").strip(), (kayit.get("title") or "").strip()
    if not site or not sirket or not pozisyon:
        return None, "eksik"
    sehir, ulke = konum_ayristir(kayit.get("location"))
    if ulke is None:
        return None, "turkiye_disi"
    is_turu = _IS_TURU.get(str(kayit.get("job_type") or "").lower().split(",")[0].strip())
    if is_turu is None and (str(kayit.get("job_level") or "").lower() == "internship" or _STAJ.search(pozisyon)):
        is_turu = "staj"
    istenen = set(kriterler.get("is_turleri") or [])
    if istenen and is_turu is not None and is_turu not in istenen:
        return None, "is_turu"
    if istenen == {"staj"} and is_turu is None:
        return None, "is_turu"
    gun = kriterler.get("yayin_tarihi_son_gun")
    yayin = str(kayit.get("date_posted") or "")[:10] or None
    if yayin and isinstance(gun, (int, float)) and gun > 0:
        try:
            if date.fromisoformat(yayin) < (bugun or date.today()) - timedelta(days=int(gun)):
                return None, "eski"
        except ValueError:
            yayin = None
    metin = (kayit.get("description") or "").strip()
    if not metin:
        return None, "aciklama_yok"
    dogrudan = kayit.get("job_url_direct")
    if dogrudan:
        metin += f"\n\nDoğrudan başvuru bağlantısı: {dogrudan}"
    uzaktan = kayit.get("is_remote") is True
    bicim = "uzaktan" if uzaktan else ("hibrit" if "hybrid" in str(kayit.get("work_from_home_type") or "").lower()
                                       else "belirsiz")
    kimlik = str(kayit.get("id") or "")
    return {
        "url": kayit.get("job_url"), "kaynak_site": site,
        "kaynak_ilan_kimligi": kimlik.split("-", 1)[1] if "-" in kimlik else (kimlik or None),
        "sirket": sirket, "pozisyon": pozisyon, "ulke": ulke, "sehir": sehir, "calisma_bicimi": bicim,
        "is_turu": is_turu, "deneyim_seviyesi": kayit.get("job_level") or None, "dil": None,
        "yayin_tarihi": yayin, "basvuru_kanali": "linkedin" if site == "linkedin" and not dogrudan else "form",
        "metin": metin,
    }, ""


def _calistir(plan: list[dict[str, Any]]) -> dict[str, Any]:
    """JobSpy'ı ayrı süreçte çalıştırır (testlerde değiştirilir)."""
    with tempfile.TemporaryDirectory(prefix="cvo-jobspy-") as klasor:
        girdi, cikti = Path(klasor) / "girdi.json", Path(klasor) / "cikti.json"
        girdi.write_text(json.dumps({"aramalar": plan}, ensure_ascii=False), encoding="utf-8")
        try:
            subprocess.run([sys.executable, "-I", "-X", "utf8", str(CALISTIRICI), str(girdi), str(cikti)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=ZAMAN_ASIMI_SN, check=False)
        except subprocess.TimeoutExpired:
            return {"kayitlar": [], "uyarilar": [f"JobSpy {ZAMAN_ASIMI_SN} saniyede bitmedi; durduruldu"], "engellenen": []}
        if not cikti.exists():
            return {"kayitlar": [], "uyarilar": ["JobSpy sonuç üretmeden kapandı"], "engellenen": []}
        return json.loads(cikti.read_text(encoding="utf-8"))


def jobspy_ara(d: Depo, arastirma_id: int, kriterler: dict[str, Any] | None = None) -> dict[str, Any]:
    from . import ilanlar

    a = d.db.execute("SELECT durum FROM arastirma WHERE id=?", (arastirma_id,)).fetchone()
    if a is None or a["durum"] != "calisiyor":
        raise KullaniciHatasi("Açık bir araştırma gerekir (arastirma_baslat)")
    birlesik = dict(profil_mod.tercihler_oku(d)["arama"])
    birlesik.update({k: v for k, v in (kriterler or {}).items() if v not in (None, [], "")})
    plan = arama_plani(birlesik)
    ham = _calistir(plan)
    gecerli, aciklamasiz, elenen = [], [], {"turkiye_disi": 0, "is_turu": 0, "eski": 0, "eksik": 0}
    gorulen: set[tuple[str, str]] = set()
    for kayit in ham.get("kayitlar") or []:
        anahtar = (str(kayit.get("site")), str(kayit.get("id")))
        if anahtar in gorulen:
            continue
        gorulen.add(anahtar)
        ilan, neden = ilana_cevir(kayit, birlesik)
        if ilan is not None:
            gecerli.append(ilan)
        elif neden == "aciklama_yok":
            aciklamasiz.append({"sirket": kayit.get("company"), "pozisyon": kayit.get("title"),
                                "konum": kayit.get("location"), "url": kayit.get("job_url")})
        else:
            elenen[neden] += 1
    sonuc: dict[str, Any] = {"kaydedilen": [], "atlananlar": [], "degerlendirme_dosyasi": None}
    if gecerli:
        kayit = ilanlar.ilanlari_kaydet(d, arastirma_id, gecerli)
        # C68 (kullanıcı isteği): sonuç tablosunun altında her ilanın bağlantısı gösterilir
        sonuc["kaydedilen"] = [{**k, "kaynak": "jobspy", "kaynak_site": (i := ilanlar.ilan_getir(d, k["ilan_id"]))["kaynak_site"],
                                "url": i["url"]} for k in kayit["ilanlar"]]
        sonuc["atlananlar"] = kayit["atlananlar"]
        oneriler = [k["ilan_id"] for k in kayit["ilanlar"] if k["kategori"] == "oner"]
        if oneriler:
            yol = d.kok / "arastirmalar" / "jobspy" / f"{arastirma_id}.json"
            json_yaz(yol, [{k: v for k, v in ilanlar.ilan_getir(d, i).items() if k != "parmak_izi"} for i in oneriler])
            sonuc["degerlendirme_dosyasi"] = str(yol)
    kaynaklar: dict[str, int] = {}
    for ilan in gecerli:
        kaynaklar[ilan["kaynak_site"]] = kaynaklar.get(ilan["kaynak_site"], 0) + 1
    sonuc.update(
        aciklamasi_alinamayan=aciklamasiz, elenen=elenen, kaynak_sayilari=kaynaklar,
        engellenen_siteler=ham.get("engellenen") or [], uyarilar=(ham.get("uyarilar") or [])[:10],
    )
    sonuc["not"] = ("Ek kaynak (LinkedIn, Indeed Türkiye). 'oner' kategorisindeki ilanları uygunluk-degerlendirici'ye "
                    "degerlendirme_dosyasi yoluyla ver (ajan Read ile okur); web aramasının ilanlarıyla birlikte değerlendir "
                    "ve listele. Engellenen siteye yeniden istek gönderilmedi; açıklaması alınamayan ilanları bağlantısıyla "
                    "bir satırda söyle (istenirse /cv-orkestra:ilan-ekle).")
    return sonuc
