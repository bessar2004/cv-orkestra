"""C68: JobSpy'ı ayrı bir süreçte çalıştırır (jobspy_kaynak.py çağırır; zaman aşımında süreç öldürülür).

Bu dosya cv_orkestra'yı içe aktarmaz: `python -I jobspy_calistir.py <girdi.json> <cikti.json>` ile çalışır.
Girdi: {"aramalar": [{"site": "linkedin" | "indeed", "search_term", "location", "results_wanted", ...}]}
Çıktı: {"kayitlar": [...], "uyarilar": [...], "engellenen": [...]}

Kurallar (kullanıcı kararı, 12 Aralık 2026): vekil sunucu (proxy) yok; bir site 429 ile engellerse o siteye bu
aramada bir daha istek gönderilmez (yeniden deneme yok); açıklama alınamayan ilan olduğu gibi (açıklamasız) döner.
"""

from __future__ import annotations

import json
import math
import sys
import warnings
from datetime import date, datetime

ALANLAR = ("id", "site", "job_url", "job_url_direct", "title", "company", "location", "date_posted", "job_type",
           "is_remote", "job_level", "work_from_home_type", "description")
IZINLI_PARAMETRELER = {"search_term", "location", "results_wanted", "job_type", "hours_old", "is_remote",
                       "country_indeed", "distance"}


def _deger(v):
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    if isinstance(v, (datetime, date)):
        return v.isoformat()[:10]
    if isinstance(v, (str, int, bool)):
        return v
    try:  # pandas NA, numpy türleri
        if v != v:
            return None
    except Exception:
        pass
    return str(v)


def _engel_mi(metin: str) -> bool:
    return "429" in metin or "blocked" in metin.lower()


def main() -> int:
    girdi_yolu, cikti_yolu = sys.argv[1], sys.argv[2]
    with open(girdi_yolu, encoding="utf-8") as f:
        girdi = json.load(f)
    kayitlar, uyarilar, engellenen = [], [], []
    try:
        warnings.filterwarnings("ignore")
        from jobspy import scrape_jobs
    except Exception as e:  # kurulum eksik ya da bozuk
        uyarilar.append(f"JobSpy yüklenemedi: {type(e).__name__}: {e}")
        aramalar = []
    else:
        aramalar = girdi.get("aramalar") or []
    for arama in aramalar:
        site = arama.get("site")
        if site in engellenen:
            continue
        parametreler = {k: v for k, v in arama.items() if k in IZINLI_PARAMETRELER and v not in (None, "")}
        try:
            df = scrape_jobs(site_name=[site], description_format="markdown", fetch_description=True, verbose=0,
                             **parametreler)
        except Exception as e:
            metin = f"{site}: {type(e).__name__}: {str(e)[:300]}"
            uyarilar.append(metin)
            if _engel_mi(metin):
                engellenen.append(site)
            continue
        for tur in ("errors", "warnings"):
            for kaynak, mesajlar in (df.attrs.get(tur) or {}).items():
                for m in (mesajlar if isinstance(mesajlar, list) else [mesajlar]):
                    uyarilar.append(f"{kaynak}: {str(m)[:300]}")
                    if _engel_mi(str(m)) and site not in engellenen:
                        engellenen.append(site)
        for _, satir in df.iterrows():
            kayitlar.append({a: _deger(satir.get(a)) for a in ALANLAR})
    with open(cikti_yolu, "w", encoding="utf-8") as f:
        json.dump({"kayitlar": kayitlar, "uyarilar": uyarilar, "engellenen": engellenen}, f, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
