"""Çalışma modu ve veri klasörü (yalnızca standart kütüphane).

- Mod: CV_ORKESTRA_MOD = "etkilesimli" | "planli". Tanınmayan değer güvenli tarafta
  kalmak için "planli" sayılır: onay ve gönderim araçları hiç tanımlanmaz (T1).
- Veri klasörü: Windows'un Belgeler klasörü (OneDrive'a yönlendirilmiş olabilir) altında
  "CV Orkestra" (D1). CV_ORKESTRA_VERI ortam değişkeni bu yolu geçersiz kılar (testler,
  tercihlerden değiştirilen yol).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ETKILESIMLI = "etkilesimli"
PLANLI = "planli"
VERI_KLASORU_ADI = "CV Orkestra"
VERITABANI_ADI = "cv-orkestra.sqlite"

# Klasör yapısı: 02-veri-modeli.md §2
ALT_KLASORLER = (
    "profil",
    "profil/surumler",
    "profil/kaynak-cv",
    "github",
    "arastirmalar",
    "basvurular",
    "sablonlar",
)  # C44: dışa aktarım veri klasörünün dışında (veri.disa_aktarim_klasoru); eski boş "disa-aktarim" artık açılmaz


def mod(ortam: dict[str, str] | None = None) -> str:
    deger = (ortam if ortam is not None else os.environ).get("CV_ORKESTRA_MOD", ETKILESIMLI)
    deger = deger.strip().lower()
    return ETKILESIMLI if deger == ETKILESIMLI else PLANLI


def _windows_belgeler() -> Path | None:
    """SHGetKnownFolderPath(FOLDERID_Documents): OneDrive yönlendirmesini de verir."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    # {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
    folderid = GUID(
        0xFDD39AD0, 0x238F, 0x46AF,
        (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7),
    )
    yol = ctypes.c_wchar_p()
    try:
        sonuc = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(folderid), 0, None, ctypes.byref(yol)
        )
        if sonuc != 0 or not yol.value:
            return None
        return Path(yol.value)
    finally:
        if yol:
            ctypes.windll.ole32.CoTaskMemFree(yol)


def veri_klasoru(ortam: dict[str, str] | None = None) -> Path:
    ortam = ortam if ortam is not None else dict(os.environ)
    gecersiz_kilan = ortam.get("CV_ORKESTRA_VERI")
    if gecersiz_kilan:
        return Path(gecersiz_kilan)
    belgeler = _windows_belgeler() or Path.home() / "Documents"
    return belgeler / VERI_KLASORU_ADI


def veritabani_yolu(ortam: dict[str, str] | None = None) -> Path:
    return veri_klasoru(ortam) / VERITABANI_ADI


def klasorleri_olustur(kok: Path) -> None:
    for alt in ALT_KLASORLER:
        (kok / alt).mkdir(parents=True, exist_ok=True)
