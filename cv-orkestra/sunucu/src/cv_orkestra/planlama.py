"""Planlı aramalar: Windows Görev Zamanlayıcı + `claude -p` (T5).

Planlı çalışma yalnızca `cvo-planli` adlı, planlı moddaki sunucuyu yükler
(`--strict-mcp-config`), izinler `dontAsk` + açık izin listesiyle sınırlanır.
Eklenti yolu güncellemelerde değiştiği için `planli-mcp.json` sunucunun her açılışında
yeniden üretilir.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .depo import Depo
from .ortak import KullaniciHatasi, json_oku, json_yaz, metin_yaz, satir_sozluk, simdi, zaman_coz

# Görev Zamanlayıcı bir çalışmayı 1 saatte durdurur (ExecutionTimeLimit); 2 saatten eski 'calisiyor' kaydı yarım kalmıştır.
CALISMA_SURESI_SINIRI = timedelta(hours=2)

GUNLER = {"pazartesi": "Monday", "sali": "Tuesday", "carsamba": "Wednesday", "persembe": "Thursday",
          "cuma": "Friday", "cumartesi": "Saturday", "pazar": "Sunday"}
IZINLI_ARACLAR = ["WebSearch", "WebFetch", "Read", "Agent", "mcp__cvo-planli__*"]
GOREV_KLASORU = "\\CV Orkestra\\"


def eklenti_yollari() -> tuple[Path, Path] | None:
    kok, veri = os.environ.get("CV_ORKESTRA_EKLENTI_KOK"), os.environ.get("CV_ORKESTRA_EKLENTI_VERI")
    if not kok or not veri or "${" in kok or "${" in veri:
        return None
    return Path(kok), Path(veri)


def planli_yapilandirma_yaz() -> Path | None:
    """planli-mcp.json'ı güncel eklenti yoluyla yeniden üretir (etkileşimli açılışta çağrılır)."""
    yollar = eklenti_yollari()
    if yollar is None:
        return None
    kok, veri = yollar
    yapilandirma = {"mcpServers": {"cvo-planli": {
        "command": "uv", "args": ["run", "--directory", str(kok / "sunucu"), "cv-orkestra-sunucu"],
        "env": {"UV_PROJECT_ENVIRONMENT": str(veri / "venv"), "CV_ORKESTRA_MOD": "planli"}}}}
    if os.environ.get("CV_ORKESTRA_VERI"):
        yapilandirma["mcpServers"]["cvo-planli"]["env"]["CV_ORKESTRA_VERI"] = os.environ["CV_ORKESTRA_VERI"]
    yol = veri / "planli-mcp.json"
    if json_oku(yol) != yapilandirma:
        json_yaz(yol, yapilandirma)
    return yol


def _ps_dize(metin: str) -> str:
    return "'" + metin.replace("'", "''") + "'"


def _betik(arama_id: int, mcp_yolu: Path, gunluk: Path) -> str:
    araclar = " ".join(_ps_dize(a) for a in IZINLI_ARACLAR)
    # Kriterler istemde taşınmaz: Windows PowerShell 5.1 yerel programa giden argümandaki çift tırnakları bozar ve
    # JSON yarıda kesiliyordu (C19). Model kriterleri arastirma_baslat yanıtındaki kayıttan alır.
    istem = (f"CV Orkestra planlı arama #{arama_id} çalıştır. "
             f"arastirma_baslat(tur='planli', planli_arama_id={arama_id}) ile başla; kriterleri yanıttaki planli_arama "
             "kaydından al, ilanları ilan-arastirici ajanlarıyla ve aynı anda jobspy_ara ile ara, ikisinin ilanlarını değerlendir, "
             "raporu arastirma_bitir ile kaydet. Belge hazırlama, onay ya da gönderim yapma.")
    assert '"' not in istem, "PowerShell 5.1 çift tırnaklı argümanı bozar"
    # Çıktı günlüğe yazılır: Görev Zamanlayıcı'da konsol yok; başarısız bir çalışmanın nedeni başka türlü görünmez.
    # 'Continue': Windows PowerShell 5.1'de yerel komutun stderr'i 'Stop' altında betiği yarıda keser.
    return "\n".join([
        "# CV Orkestra planlı arama betiği (otomatik üretildi; elle değiştirmeyin)",
        "$ErrorActionPreference = 'Continue'",
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8",
        "$env:CV_ORKESTRA_MOD = 'planli'",
        f"$gunluk = {_ps_dize(str(gunluk))}",
        '"=== $(Get-Date -Format s) başladı" | Out-File -FilePath $gunluk -Encoding utf8',
        f"claude -p {_ps_dize(istem)} `",
        f"  --strict-mcp-config --mcp-config {_ps_dize(str(mcp_yolu))} `",
        f"  --permission-mode dontAsk --allowedTools {araclar} 2>&1 | Out-File -FilePath $gunluk -Encoding utf8 -Append",
        "$kod = $LASTEXITCODE",
        '"=== $(Get-Date -Format s) bitti (çıkış kodu: $kod)" | Out-File -FilePath $gunluk -Encoding utf8 -Append',
        "exit $kod",
        "",
    ])


def _powershell(komut: str) -> None:
    # Yalnızca istisna iletisi, UTF-8 ile döner: ham stderr'in sonu konum satırlarından ibaretti ve asıl neden
    # ("Parametre hatalı ... UserId") kesiliyordu; OEM kod sayfası da Türkçe karakterleri bozuyordu (C19).
    sarili = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; $ErrorActionPreference = 'Stop'; "
              f"try {{ {komut}; exit 0 }} catch {{ [Console]::Error.WriteLine($_.Exception.Message); exit 1 }}")
    sonuc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", sarili],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    if sonuc.returncode != 0:
        ileti = " ".join(sonuc.stderr.decode("utf-8", "replace").split())
        raise KullaniciHatasi("Görev Zamanlayıcı hatası: " + ileti[:400])


def planli_arama_kaydet(d: Depo, ad: str, kriterler: dict, siklik: str, saat: str, gun: str | None = None) -> dict[str, Any]:
    if siklik not in ("gunluk", "haftalik"):
        raise KullaniciHatasi("siklik: gunluk | haftalik")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", saat or ""):
        raise KullaniciHatasi("saat 'SS:DD' biçiminde olmalı (ör. 09:00)")
    if siklik == "haftalik" and gun not in GUNLER:
        raise KullaniciHatasi(f"gun: {', '.join(GUNLER)}")
    yollar = eklenti_yollari()
    if yollar is None:
        raise KullaniciHatasi("Eklenti yolları bilinmiyor; planlı arama yalnızca eklenti olarak yüklenmiş CV Orkestra ile kurulabilir")
    mcp_yolu = planli_yapilandirma_yaz()
    assert mcp_yolu is not None
    zamanlama = {"siklik": siklik, "gunler": [gun] if gun else [], "saat": saat}
    with d.islem() as db:
        aid = db.execute(
            "INSERT INTO planli_arama(ad, kriterler, zamanlama, gorev_adi, olusturulma) VALUES (?,?,?,?,?)",
            (ad, json.dumps(kriterler, ensure_ascii=False), json.dumps(zamanlama), f"gecici-{simdi()}", simdi()),
        ).lastrowid
        gorev = f"arama-{aid}"
        db.execute("UPDATE planli_arama SET gorev_adi=? WHERE id=?", (GOREV_KLASORU + gorev, aid))
        betik = yollar[1] / "planli" / f"{gorev}.ps1"
        # BOM şart: Windows PowerShell 5.1 BOM'suz betiği ANSI okur ve istemdeki Türkçe karakterleri bozar.
        metin_yaz(betik, "\ufeff" + _betik(aid, mcp_yolu, betik.with_suffix(".log")))
        tetik = (f"New-ScheduledTaskTrigger -Daily -At {_ps_dize(saat)}" if siklik == "gunluk"
                 else f"New-ScheduledTaskTrigger -Weekly -DaysOfWeek {GUNLER[gun]} -At {_ps_dize(saat)}")
        # Principal verilmez: görev oturum açmış kullanıcı adına etkileşimli kurulur. "-UserId $env:USERNAME",
        # kullanıcı adı bilgisayar adıyla aynı olunca "Parametre hatalı" veriyordu (uçtan uca deneme, C19).
        komut = (
            f"$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "
            f"{_ps_dize('-NoProfile -ExecutionPolicy Bypass -File ' + chr(34) + str(betik) + chr(34))}; "
            f"$t = {tetik}; "
            "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1); "
            f"Register-ScheduledTask -TaskPath {_ps_dize(GOREV_KLASORU)} -TaskName {_ps_dize(gorev)} "
            "-Action $a -Trigger $t -Settings $s -Force | Out-Null"
        )
        try:
            _powershell(komut)
        except BaseException:
            betik.unlink(missing_ok=True)  # veritabanı kaydı geri alınıyor; betik de kalmasın
            raise
    return {"planli_arama_id": aid, "gorev": GOREV_KLASORU + gorev, "zamanlama": zamanlama,
            "not": "Planlı çalışma yalnızca rapor üretir; kullanıcı bir sonraki oturumda bildirimi görür."}


def planli_arama_listele(d: Depo) -> dict[str, Any]:
    satirlar = d.db.execute("SELECT id, ad, kriterler, zamanlama, aktif, son_calisma, olusturulma FROM planli_arama ORDER BY id")
    sonuc = []
    for s in satirlar:
        k = satir_sozluk(s)
        k["kriterler"], k["zamanlama"] = json.loads(k["kriterler"]), json.loads(k["zamanlama"])
        sonuc.append(k)
    return {"planli_aramalar": sonuc}


def planli_arama_getir(d: Depo, planli_arama_id: int) -> dict[str, Any]:
    s = d.db.execute("SELECT * FROM planli_arama WHERE id=?", (planli_arama_id,)).fetchone()
    if s is None:
        raise KullaniciHatasi(f"Planlı arama yok: {planli_arama_id}")
    k = satir_sozluk(s)
    k["kriterler"], k["zamanlama"] = json.loads(k["kriterler"]), json.loads(k["zamanlama"])
    return k


def planli_arama_sil(d: Depo, planli_arama_id: int) -> dict[str, Any]:
    kayit = planli_arama_getir(d, planli_arama_id)
    gorev = kayit["gorev_adi"].removeprefix(GOREV_KLASORU)
    # C34 (B8): çöken ya da kota yüzünden kesilen çalışma araştırmayı 'calisiyor' bırakır; kayıt silinince
    # planli_arama_id NULL olur ve şema CHECK'i silmeyi (ve tumunu_sil'i) engellerdi. Görev ve betik silinmeden
    # önce bakılır: süren bir çalışma varsa hiçbir şey silinmez; yarım kalanlar 'hata' ile kapatılır.
    simdiki = datetime.now(timezone.utc)
    yarim = []
    for a in d.db.execute("SELECT id, baslangic FROM arastirma WHERE planli_arama_id=? AND durum='calisiyor'",
                          (planli_arama_id,)):
        if simdiki - zaman_coz(a["baslangic"]) < CALISMA_SURESI_SINIRI:
            raise KullaniciHatasi(f"Planlı arama '{kayit['ad']}' şu anda çalışıyor olabilir (başlangıç {a['baslangic']}); "
                                  "bitince yeniden deneyin. Hiçbir şey silinmedi.")
        yarim.append(a["id"])
    # Görev Windows'ta elle silinmiş olabilir; o zaman kaydın silinmesi engellenmemeli (C19'da öyleydi)
    _powershell(f"$g = Get-ScheduledTask -TaskPath {_ps_dize(GOREV_KLASORU)} -TaskName {_ps_dize(gorev)} "
                "-ErrorAction SilentlyContinue; if ($g) { $g | Unregister-ScheduledTask -Confirm:$false }")
    yollar = eklenti_yollari()
    if yollar is not None:
        for uzanti in (".ps1", ".log"):
            (yollar[1] / "planli" / f"{gorev}{uzanti}").unlink(missing_ok=True)
    with d.islem() as db:
        for aid in yarim:
            db.execute("UPDATE arastirma SET durum='hata', bitis=?, hata=? WHERE id=? AND durum='calisiyor'",
                       (simdi(), "Planlı çalışma yarıda kaldı (süreç kapandı ya da kullanım sınırı doldu)", aid))
        db.execute("DELETE FROM planli_arama WHERE id=?", (planli_arama_id,))
    sonuc: dict[str, Any] = {"silindi": planli_arama_id}
    if yarim:
        sonuc["yarida_kalan_arastirmalar"] = yarim
    return sonuc
