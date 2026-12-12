"""Yerel depo: veri klasörü + SQLite bağlantısı (V2: kalıcı yazmanın tek noktası)."""

from __future__ import annotations

import sqlite3
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from . import ayarlar, veritabani
from .ortak import simdi


class Depo:
    """mcp SDK'sı senkron araçları iş parçacığı havuzunda çalıştırır (anyio.to_thread) ve
    paralel araç çağrıları aynı anda gelebilir. Bu yüzden her iş parçacığının kendi SQLite
    bağlantısı vardır; eşzamanlılığı WAL + BEGIN IMMEDIATE + busy_timeout yönetir."""

    def __init__(self, kok: Path):
        self.kok = Path(kok)
        self._yerel = threading.local()
        self._kilit = threading.Lock()
        self._baglantilar: list[sqlite3.Connection] = []
        self._kurtarma_yapildi = False

    # ------------------------------------------------------------ yollar
    @property
    def profil_yolu(self) -> Path:
        return self.kok / "profil" / "profil.json"

    @property
    def taslak_yolu(self) -> Path:
        return self.kok / "profil" / "taslak.json"

    @property
    def tercihler_yolu(self) -> Path:
        return self.kok / "profil" / "tercihler.json"

    def yol(self, goreli: str) -> Path:
        """Veri klasörüne göreli yolu çözer; klasör dışına çıkmayı reddeder."""
        tam = (self.kok / goreli).resolve()
        if self.kok.resolve() not in (tam, *tam.parents):
            raise ValueError(f"Veri klasörü dışında yol: {goreli}")
        return tam

    def goreli(self, yol: Path) -> str:
        return Path(yol).resolve().relative_to(self.kok.resolve()).as_posix()

    # ------------------------------------------------------------ veritabanı
    @property
    def db(self) -> sqlite3.Connection:
        baglanti = getattr(self._yerel, "baglanti", None)
        if baglanti is None:
            with self._kilit:
                ayarlar.klasorleri_olustur(self.kok)
                baglanti = veritabani.ac(self.kok / ayarlar.VERITABANI_ADI)
                self._baglantilar.append(baglanti)
                if not self._kurtarma_yapildi:
                    # C34 (B6): bayrak önce konur; kurtarma hata verse bile sunucu her çağrıda yeniden denemez
                    # ve kalıcı olarak hata vermez. Planlı çalışma başka süreçlerin gönderimlerine dokunmaz.
                    self._kurtarma_yapildi = True
                    if ayarlar.mod() == ayarlar.ETKILESIMLI:
                        try:
                            yarim_kalan_gonderimleri_kurtar(baglanti)
                        except Exception as e:  # noqa: BLE001
                            print(f"CV Orkestra: açılış kurtarması yapılamadı: {e}", file=sys.stderr)
            self._yerel.baglanti = baglanti
        return baglanti

    @contextmanager
    def islem(self) -> Iterator[sqlite3.Connection]:
        """BEGIN IMMEDIATE ... COMMIT; hata olursa ROLLBACK."""
        db = self.db
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
        except BaseException:
            db.execute("ROLLBACK")
            raise
        db.execute("COMMIT")

    def kapat(self) -> None:
        with self._kilit:
            for b in self._baglantilar:
                b.close()
            self._baglantilar.clear()
            self._yerel = threading.local()


# Bir gönderim en fazla bir Gmail çağrısı sürer (gmail.CAGRI_ZAMAN_ASIMI_SN = 90 sn + bağlantı). Bundan çok daha
# eski 'deneniyor' kaydı, sonucu kaydedemeden kapanmış bir sürece aittir.
YARIM_GONDERIM_ESIGI = timedelta(minutes=10)
# C37: Google gönderim onayı istediğinde deneme bu notla açık kalır; ileti gitmemiştir. Kullanıcı yanıt
# vermeden eşik dolarsa deneme 'reddedildi' olur (belirsiz değil). hooklar.py aynı metni kullanır.
GOOGLE_ONAYI_BEKLENIYOR = "Google gönderim onayı bekleniyor (henüz gönderilmedi)"


def _zaman(metin: str) -> datetime:
    z = datetime.fromisoformat(str(metin).replace(" ", "T"))
    return z if z.tzinfo else z.replace(tzinfo=timezone.utc)  # SQLite datetime() UTC ve saat dilimsiz yazar


def yarim_kalan_gonderimleri_kurtar(db: sqlite3.Connection, esik: timedelta | None = None) -> list[int]:
    """02 §6.1 C son satır: sonucu kaydedilmeden kalan denemeler belirsizdir; ikinci çağrı yapılmaz.

    C34 (B6): yalnızca başlangıcı eşikten eski denemeler. Aynı veri klasörünü kullanan ikinci bir Claude
    penceresinin sunucusu, başka süreçte o anda süren gönderimi belirsiz yapmamalı. Sunucu açılışında ve
    `bekleyenler` her çağrıldığında çalışır; böylece çöken sürecin kaydı eşik dolunca yakalanır.
    Başvuru beklenmedik bir durumdaysa yalnızca gönderim kaydı kapatılır. Kurtarılan gönderim kimliklerini döndürür."""
    esik = YARIM_GONDERIM_ESIGI if esik is None else esik
    simdiki = datetime.now(timezone.utc)
    kalanlar = [g for g in db.execute("SELECT id, basvuru_id, baslangic, hata FROM gonderim WHERE sonuc = 'deneniyor'")
                if simdiki - _zaman(g["baslangic"]) >= esik]
    if not kalanlar:
        return []
    db.execute("BEGIN IMMEDIATE")
    try:
        for g in kalanlar:
            onay_bekliyordu = g["hata"] == GOOGLE_ONAYI_BEKLENIYOR
            sonuc, yeni, hata = (("reddedildi", "gonderim_hatasi", "Google onayı yanıtlanmadı; e-posta gönderilmedi")
                                 if onay_bekliyordu else
                                 ("belirsiz", "sonuc_belirsiz", "Süreç sonuç kaydedilmeden kapandı"))
            db.execute("UPDATE gonderim SET sonuc=?, bitis=?, hata=? WHERE id=? AND sonuc='deneniyor'",
                       (sonuc, simdi(), hata, g["id"]))
            durum = db.execute("SELECT durum FROM basvuru WHERE id=?", (g["basvuru_id"],)).fetchone()
            if durum is not None and durum["durum"] == "gonderiliyor":
                durum_degistir_db(db, g["basvuru_id"], yeni, "açılış kurtarması", beklenen="gonderiliyor")
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return [g["id"] for g in kalanlar]


def durum_degistir_db(
    db: sqlite3.Connection, basvuru_id: int, yeni: str, neden: str, beklenen: str | tuple[str, ...] | None = None
) -> str:
    """Başvuru durumunu değiştirir ve durum_gecmisi'ne yazar (V6). Eski durumu döndürür."""
    satir = db.execute("SELECT durum FROM basvuru WHERE id=?", (basvuru_id,)).fetchone()
    if satir is None:
        raise LookupError(f"Başvuru yok: {basvuru_id}")
    eski = satir["durum"]
    if beklenen is not None:
        izinli = (beklenen,) if isinstance(beklenen, str) else beklenen
        if eski not in izinli:
            raise ValueError(f"Başvuru {basvuru_id} durumu '{eski}'; beklenen: {', '.join(izinli)}")
    zaman = simdi()
    ek = ", basvuru_tarihi=?" if yeni in ("gonderildi", "basvuruldu") else ""
    degerler = (yeni, zaman, basvuru_id) if ek else (yeni, basvuru_id)
    db.execute(f"UPDATE basvuru SET durum=?{ek} WHERE id=?", degerler)
    db.execute(
        "INSERT INTO durum_gecmisi(basvuru_id, eski, yeni, zaman, neden) VALUES (?,?,?,?,?)",
        (basvuru_id, eski, yeni, zaman, neden),
    )
    return eski


_depo: Depo | None = None
_depo_kilidi = threading.Lock()


def depo() -> Depo:
    """Sunucu süreci boyunca tek depo (veri klasörü ayarlardan)."""
    global _depo
    with _depo_kilidi:
        if _depo is None:
            _depo = Depo(ayarlar.veri_klasoru())
        return _depo


def depo_ayarla(yeni: Depo | None) -> None:
    """Testler için."""
    global _depo
    if _depo is not None and _depo is not yeni:
        _depo.kapat()
    _depo = yeni
