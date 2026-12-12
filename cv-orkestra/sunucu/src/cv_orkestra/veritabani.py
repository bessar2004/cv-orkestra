"""SQLite bağlantısı ve şema başlatma (yalnızca standart kütüphane).

sema.sql, tasarim/02-veri-modeli.md §5.2'deki SQL bloğunun birebir kopyasıdır;
testler ikisinin aynı kaldığını denetler.
"""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

SEMA_SURUMU = 1


def sema_metni() -> str:
    return resources.files(__package__).joinpath("sema.sql").read_text(encoding="utf-8")


def baglan(yol: Path | str, zaman_asimi_ms: int = 5000) -> sqlite3.Connection:
    """Her bağlantıda V7 ayarları: yabancı anahtarlar, WAL, bekleme süresi.

    isolation_level=None: işlemler açıkça BEGIN IMMEDIATE ile başlatılır
    (gönderim kilidi, 02 §6.1). Her bağlantı tek bir iş parçacığında kullanılır (depo.Depo);
    check_same_thread=False yalnızca kapatmanın başka iş parçacığından yapılabilmesi içindir.
    """
    baglanti = sqlite3.connect(str(yol), isolation_level=None, timeout=zaman_asimi_ms / 1000,
                               check_same_thread=False)
    baglanti.row_factory = sqlite3.Row
    baglanti.execute("PRAGMA foreign_keys = ON")
    baglanti.execute(f"PRAGMA busy_timeout = {int(zaman_asimi_ms)}")
    if str(yol) != ":memory:":
        baglanti.execute("PRAGMA journal_mode = WAL")
    if baglanti.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        baglanti.close()
        raise RuntimeError("SQLite yabancı anahtar desteği açılamadı")
    return baglanti


def semayi_hazirla(baglanti: sqlite3.Connection) -> int:
    """Boş veritabanına şemayı kurar; kuruluysa sürümü denetler. Şema sürümünü döndürür."""
    surum = baglanti.execute("PRAGMA user_version").fetchone()[0]
    if surum == SEMA_SURUMU:
        return surum
    if surum > SEMA_SURUMU:
        raise RuntimeError(
            f"Veritabanı şema sürümü ({surum}) bu sunucudan yeni ({SEMA_SURUMU}); eklentiyi güncelleyin."
        )
    tablolar = baglanti.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchone()[0]
    if tablolar:
        raise RuntimeError("Veritabanında sürümsüz tablolar var; geçiş betiği gerekir.")
    baglanti.executescript("BEGIN;\n" + sema_metni() + f"\nPRAGMA user_version = {SEMA_SURUMU};\nCOMMIT;")
    return SEMA_SURUMU


def ac(yol: Path | str) -> sqlite3.Connection:
    baglanti = baglan(yol)
    try:
        semayi_hazirla(baglanti)
    except Exception:
        baglanti.close()
        raise
    return baglanti
