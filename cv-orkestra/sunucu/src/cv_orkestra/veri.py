"""Dışa aktarma ve silme (ürün kararı 10, 02 §6.6)."""

from __future__ import annotations

import json
import os
import shutil
import stat
import zipfile
from datetime import datetime
from typing import Any

from . import ayarlar
from .depo import Depo, depo_ayarla
from .ortak import KullaniciHatasi

TUMUNU_SIL_IFADESI = "TÜMÜNÜ SİL"
TABLOLAR = ("planli_arama", "arastirma", "ilan", "degerlendirme", "gosterim", "gosterim_kalemi", "basvuru", "belge",
            "gonderim_paketi", "paket_eki", "onay_talebi", "onay", "onay_kalemi", "gonderim", "durum_gecmisi")


def disa_aktarim_klasoru(d: Depo):
    """C44: arşiv veri klasörünün DIŞINA, yanındaki klasöre yazılır (ör. Belgeler\\CV Orkestra Dışa Aktarım).
    Önceden veri klasörünün içindeydi ve 'tümünü sil' yedeği de siliyordu (canlı denemede yaşandı)."""
    kok = d.kok.resolve()
    return kok.with_name(f"{kok.name} Dışa Aktarım")


def disa_aktar(d: Depo) -> dict[str, Any]:
    db = d.db
    dokum = {t: [dict(r) for r in db.execute(f"SELECT * FROM {t}")] for t in TABLOLAR}
    hedef = disa_aktarim_klasoru(d) / f"cv-orkestra-{datetime.now():%Y-%m-%d-%H%M%S}.zip"
    hedef.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(hedef, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("veritabani.json", json.dumps(dokum, ensure_ascii=False, indent=2))
        for klasor in ("profil", "fotograf", "github", "arastirmalar", "basvurular", "sablonlar"):
            for yol in (d.kok / klasor).rglob("*"):
                if yol.is_file() and "_onizleme" not in yol.parts:
                    z.write(yol, yol.relative_to(d.kok).as_posix())
    return {"dosya": str(hedef), "boyut": hedef.stat().st_size,
            "not": "Arşiv veri klasörünün dışında; 'tümünü sil' bu klasöre dokunmaz."}


def _salt_okunuru_kaldir(islev, yol, _hata):
    os.chmod(yol, stat.S_IWRITE)
    islev(yol)


def basvuru_sil(d: Depo, basvuru_id: int) -> dict[str, Any]:
    b = d.db.execute("SELECT durum, klasor FROM basvuru WHERE id=?", (basvuru_id,)).fetchone()
    if b is None:
        raise KullaniciHatasi(f"Başvuru yok: {basvuru_id}")
    if b["durum"] == "gonderiliyor":
        raise KullaniciHatasi("Gönderim sürerken başvuru silinemez")
    klasor = d.yol(b["klasor"])
    with d.islem() as db:
        db.execute("DELETE FROM gonderim WHERE basvuru_id=?", (basvuru_id,))
        db.execute("DELETE FROM basvuru WHERE id=?", (basvuru_id,))
    if klasor != d.kok.resolve() and klasor.exists():
        shutil.rmtree(klasor, onexc=_salt_okunuru_kaldir)
    return {"silindi": basvuru_id}


def _klasoru_tasi(kaynak, hedef) -> None:
    try:
        os.rename(kaynak, hedef)
    except OSError:
        raise KullaniciHatasi(
            f"Veri klasöründeki bir dosya başka bir süreç tarafından kullanılıyor ({kaynak}); hiçbir şey silinmedi. "
            "Büyük olasılıkla açık kalmış başka bir Claude oturumu CV Orkestra veritabanını tutuyor: diğer Claude "
            "oturumlarını ve veri klasöründen açık dosyaları kapatıp yeniden deneyin."
        ) from None


def tumunu_sil(d: Depo, onay_ifadesi: str) -> dict[str, Any]:
    if onay_ifadesi != TUMUNU_SIL_IFADESI:
        raise KullaniciHatasi(f"Tüm veriyi silmek için kullanıcının '{TUMUNU_SIL_IFADESI}' yazması gerekir")
    kok = d.kok.resolve()
    if kok.name != ayarlar.VERI_KLASORU_ADI and not os.environ.get("CV_ORKESTRA_VERI"):
        raise KullaniciHatasi("Beklenmeyen veri klasörü; silme yapılmadı")
    if not (kok / ayarlar.VERITABANI_ADI).exists() and not (kok / "profil").exists():
        raise KullaniciHatasi("Bu klasör bir CV Orkestra veri klasörüne benzemiyor; silme yapılmadı")
    # C25: Başka bir süreç (çoğunlukla açık kalmış başka bir Claude oturumunun CV Orkestra sunucusu) veritabanını
    # açık tutuyorsa Windows dosyayı silmez; rmtree klasörleri silip veritabanında yarıda kalıyordu. Klasörü
    # yeniden adlandırmak içinde açık dosya varken başarısız olur: önce böyle bir deneme yapılır, sonra
    # silme ad değiştirilmiş klasörde yapılır. Böylece ya hiçbir şey silinmez ya da hepsi silinir.
    d.kapat()
    gecici = kok.with_name(f"{kok.name}.siliniyor-{os.getpid()}")
    _klasoru_tasi(kok, gecici)
    _klasoru_tasi(gecici, kok)
    # Önce Görev Zamanlayıcı görevleri: kalırlarsa her gün claude'u başlatıp boş bir veri klasörü kurarlardı (C19).
    # Biri kaldırılamazsa hiçbir şey silinmez; kullanıcı yeniden deneyebilir.
    from . import planlama
    kaldirilan = []
    for kayit in planlama.planli_arama_listele(d)["planli_aramalar"]:
        try:
            planlama.planli_arama_sil(d, kayit["id"])
        except KullaniciHatasi as e:
            raise KullaniciHatasi(f"Planlı arama '{kayit['ad']}' görevi kaldırılamadı ({e}); veri klasörü silinmedi, yeniden deneyin") from None
        kaldirilan.append(kayit["ad"])
    depo_ayarla(None)
    d.kapat()
    try:
        _klasoru_tasi(kok, gecici)
    except KullaniciHatasi as e:
        raise KullaniciHatasi(f"{e} Planlı arama görevleri kaldırıldı: {', '.join(kaldirilan) or 'yok'}.") from None
    shutil.rmtree(gecici, onexc=_salt_okunuru_kaldir)
    arsiv = kok.with_name(f"{kok.name} Dışa Aktarım")  # disa_aktarim_klasoru(d) ile aynı; d artık kapalı
    return {"silinen_klasor": str(kok), "kaldirilan_planli_aramalar": kaldirilan,
            "disa_aktarim_klasoru": str(arsiv), "disa_aktarim_arsivleri_silindi": False,
            "not": f"Dışa aktarım arşivleri silinmedi; '{arsiv}' klasöründe duruyor (C44). Gmail bağlantısını da kaldırmak "
                   "için kullanıcı terminalde 'cv-orkestra-kurulum gmail --kaldir' çalıştırabilir."}
