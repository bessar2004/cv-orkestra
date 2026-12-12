"""PreToolUse hook'ları (T10). Yalnızca standart kütüphane kullanır.

Çağrı: cvo-hook <onay | gonderim | gmail-koruma>
Girdi: Claude Code'un stdin'e yazdığı JSON (tool_name, tool_input, permission_mode, ...).
Çıktı: hookSpecificOutput.permissionDecision içeren JSON, çıkış kodu 0.

Güvenlik ilkesi: emin olunamayan her durumda karar "deny"dir. Girdi okunamaz ya da
beklenmeyen bir hata olursa stderr'e yazılır ve 2 koduyla çıkılır (Claude Code çağrıyı
engeller; hooks.json'daki onFailure: block zaman aşımı ve çökmeleri de engeller).

Hook'lar paket kurulmadan betik olarak çalışır (`python -I .../hooklar.py <tür>`); bu yüzden
yalnızca standart kütüphaneye dayanan paket modüllerini (ayarlar, veritabani, ortak,
paket_ozeti) içe aktarır.

- onay: paketleri veritabanından okur, pencere metnini kendisi üretir, onay_talebi + nonce
  yazar, nonce'u updatedInput ile araç girdisine koyar ve "ask" döndürür (01 §4.1).
- gonderim: 02 §6.1 A ön kontrollerini veritabanından yapar; geçerse "allow".
- deneme (C51): deneme_gonder için pencere metnini veritabanından üretip "ask" döndürür; izin penceresi
  açılamayan modlarda ve planlı modda reddeder.
- gmail-koruma: CV Orkestra dışındaki gönderme/yanıt/iletme/taslak araçlarını reddeder.
- web-okuma (C40): yalnızca ilan-arastirici alt ajanının WebSearch/WebFetch çağrılarına "allow"
  verir; böylece kullanıcıya her arama ve sayfa için izin penceresi çıkmaz. Başka her çağrıda
  karar vermez (boş JSON): Claude Code'un normal izin akışı sürer. Bu hook hiçbir şeyi engellemez;
  hata olursa da karar vermeden çıkar (kullanıcı yine sorulur).
- eklenti-araclari (C41): eklentinin kendi araçlarından OTOMATIK_ARACLAR listesindekilere, yalnızca
  default/acceptEdits modunda "allow" verir. Silme, Görev Zamanlayıcı, gönderim sonucu, onay ve
  gönderim araçları sorulmaya devam eder. Engellemez.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import sys
from pathlib import Path
from typing import Any

if not __package__:  # betik olarak çalıştırıldı: src klasörünü yola ekle
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cv_orkestra import ayarlar, veritabani  # noqa: E402  (yalnızca standart kütüphane)
from cv_orkestra.ortak import sha256_metin, simdi  # noqa: E402
from cv_orkestra.paket_ozeti import deneme_icerigi, deneme_pencere_metni, onay_on_kontrol, pencere_metni  # noqa: E402

# hooks.json'daki eşleştiricilerle aynı olmalı (testler denetler).
ESLESTIRICI_ONAY = r"mcp__.*__onay_kaydet"
ESLESTIRICI_GONDERIM = r"mcp__.*__eposta_gonder"
ESLESTIRICI_DENEME = r"mcp__.*__deneme_gonder"
# depo.GOOGLE_ONAYI_BEKLENIYOR ile aynı (hook depo'yu içe aktarmaz; eşitliği test denetler)
GOOGLE_ONAYI_BEKLENIYOR = "Google gönderim onayı bekleniyor (henüz gönderilmedi)"
ESLESTIRICI_GMAIL = r"mcp__.*([Gg]mail|[Gg]oogle|[Mm]ail).*__.*(send|reply|forward|draft).*"
ESLESTIRICI_WEB = r"WebSearch|WebFetch"

# C41: eklentinin kendi araçları. Claude Code her MCP aracını kullanıcıya sorar ve eklentiler izin
# kuralı tanımlayamaz; bu hook yalnızca aşağıdaki listede adı geçen araçlara "allow" verir.
# Listede olmayan (yeni eklenen araçlar dahil) her araç sorulmaya devam eder. SORULAN_ARACLAR
# bilerek dışarıda bırakılanlardır: kullanıcının kararı (gönderim sonucu), silme, Windows Görev
# Zamanlayıcı'yı değiştirme ve kendi hook'u olan onay/gönderim. İki küme birlikte bütün araçları
# kapsar (test denetler).
# C60 (canlı deneme #4): profil_onayla otomatik. Kullanıcı profili K1 seçenekli sorusunda ("Onaylıyorum")
# onaylıyor; ardından açılan izin penceresi aynı onayı ikinci kez, yalnızca taslak sürüm numarasıyla istiyordu.
# Profil onayı yereldir ve geri alınabilir (yeni taslak); dışarıya giden gönderim kendi penceresinde kalır.
ESLESTIRICI_EKLENTI = r"mcp__plugin_cv-orkestra_cv-orkestra__.*"
EKLENTI_ONEK = "mcp__plugin_cv-orkestra_cv-orkestra__"
OTOMATIK_ARACLAR = frozenset({
    "cv_metne_cevir", "profil_oku", "profil_taslak_kaydet", "profil_onayla", "tercihler_oku", "tercihler_kaydet",
    "github_depolari_listele", "depo_klonla", "git_katki_ozeti", "github_analiz_kaydet", "depo_temizle",
    "arastirma_baslat", "arastirma_bitir", "okunmamis_raporlar", "ilanlari_kaydet", "jobspy_ara", "ilan_listele",
    "ilan_getir", "degerlendirme_kaydet", "gosterim_kaydet", "basvuru_olustur", "kanal_degistir", "durum_degistir",
    "bekleyenler", "gecmis", "sablon_listele", "sablon_kaynagi_incele", "sablon_onizle", "sablon_kaydet",
    "fotograf_kaydet", "cv_olustur", "pdf_incele", "denetim_kaydet", "metin_belgesi_kaydet",
    "paket_olustur", "gmail_durumu", "planli_arama_listele", "disa_aktar",
})
SORULAN_ARACLAR = frozenset({
    "belirsiz_sonucu_coz", "onay_kaydet", "eposta_gonder", "deneme_gonder",
    "planli_arama_kaydet", "planli_arama_sil", "fotograf_sil", "basvuru_sil", "tumunu_sil",
})

# Web okuma izni verilen alt ajan. Eklenti ajanları "<eklenti>:<ajan>" adıyla gelir (agent_type).
WEB_AJANI = "ilan-arastirici"
WEB_ARACLARI = frozenset({"WebSearch", "WebFetch"})

# Onay penceresinin anlamlı olduğu izin modları (01 §4.1 adım 3).
IZINLI_MODLAR = frozenset({"default", "acceptEdits"})

# Planlı oturumda sunucu bu adla yüklenir (T5, T12).
PLANLI_ONEK = "mcp__cvo-planli__"

GMAIL_RED = (
    "CV Orkestra e-postaları yalnızca kendi onaylı gönderim yolundan (eposta_gonder) gönderir. "
    "Başka bir e-posta gönderme, yanıtlama, iletme ya da taslak aracı kullanılamaz."
)


def karar(tur: str, neden: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": tur,
            "permissionDecisionReason": neden,
        }
    }


def reddet(neden: str) -> dict[str, Any]:
    return karar("deny", neden)


def _ortak_kisitlar(girdi: dict[str, Any], islem: str) -> dict[str, Any] | None:
    arac = str(girdi.get("tool_name", ""))
    if arac.startswith(PLANLI_ONEK):
        return reddet(f"Planlı modda {islem} yapılamaz; planlı çalışma yalnızca rapor üretir.")
    izin_modu = girdi.get("permission_mode")
    if izin_modu not in IZINLI_MODLAR:
        return reddet(
            f"{islem.capitalize()} yalnızca kullanıcının izin penceresini gördüğü modlarda "
            f"(default, acceptEdits) yapılabilir; şu anki mod: {izin_modu!r}."
        )
    return None


def _veritabani() -> sqlite3.Connection | None:
    yol = ayarlar.veritabani_yolu()
    if not yol.exists():
        return None
    db = veritabani.baglan(yol)
    if db.execute("PRAGMA user_version").fetchone()[0] != veritabani.SEMA_SURUMU:
        db.close()
        return None
    return db


def onay_hook(girdi: dict[str, Any]) -> dict[str, Any]:
    kisit = _ortak_kisitlar(girdi, "gönderim onayı")
    if kisit:
        return kisit
    arac_girdisi = girdi.get("tool_input") or {}
    paketler = arac_girdisi.get("paket_kimlikleri")
    db = _veritabani()
    if db is None:
        return reddet("CV Orkestra veritabanı bulunamadı; onay oluşturulmadı.")
    try:
        sorunlar, bilgiler = onay_on_kontrol(db, paketler)
        if sorunlar:
            return reddet("Onaya sunulamaz: " + "; ".join(sorunlar))
        metin = pencere_metni(bilgiler)
        nonce = secrets.token_urlsafe(24)
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "INSERT INTO onay_talebi(nonce, paketler, gosterilen_ozet, permission_mode, olusturulma) VALUES (?,?,?,?,?)",
            (nonce, json.dumps([{"paket_id": b["paket"]["id"], "paket_sha256": b["paket"]["paket_sha256"]} for b in bilgiler]),
             metin, str(girdi.get("permission_mode")), simdi()),
        )
        db.execute("COMMIT")
    finally:
        db.close()
    sonuc = karar("ask", metin)
    # Modelin yazdığı her şey atılır: araca yalnızca paket kimlikleri ve hook'un nonce'u gider.
    sonuc["hookSpecificOutput"]["updatedInput"] = {"paket_kimlikleri": paketler, "nonce": nonce}
    return sonuc


def gonderim_hook(girdi: dict[str, Any]) -> dict[str, Any]:
    kisit = _ortak_kisitlar(girdi, "e-posta gönderimi")
    if kisit:
        return kisit
    arac_girdisi = girdi.get("tool_input") or {}
    basvuru_id, onay_id = arac_girdisi.get("basvuru_id"), arac_girdisi.get("onay_id")
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in (basvuru_id, onay_id)):
        return reddet("basvuru_id ve onay_id tam sayı olmalı.")
    db = _veritabani()
    if db is None:
        return reddet("CV Orkestra veritabanı bulunamadı.")
    try:
        b = db.execute("SELECT durum, kanal FROM basvuru WHERE id=?", (basvuru_id,)).fetchone()
        if b is None:
            return reddet(f"Başvuru {basvuru_id} yok.")
        paket = db.execute("SELECT id FROM gonderim_paketi WHERE basvuru_id=? AND gecerli=1", (basvuru_id,)).fetchone()
        # C37: Google onayı turu: aynı onayla açık kalan deneme (ileti gitmedi), istemci yanıtla yeniden çağırıyor.
        onay_turu = paket is not None and b["kanal"] == "eposta" and b["durum"] == "gonderiliyor" and db.execute(
            "SELECT 1 FROM gonderim WHERE onay_id=? AND paket_id=? AND sonuc='deneniyor' AND hata=?",
            (onay_id, paket["id"], GOOGLE_ONAYI_BEKLENIYOR)).fetchone() is not None
        if not onay_turu and (b["kanal"] != "eposta" or b["durum"] != "onaylandi"):
            return reddet(f"Başvuru gönderime hazır değil (kanal {b['kanal']}, durum {b['durum']}).")
        if paket is None:
            return reddet("Geçerli gönderim paketi yok.")
        if db.execute("SELECT 1 FROM onay_kalemi WHERE onay_id=? AND paket_id=?", (onay_id, paket["id"])).fetchone() is None:
            return reddet("Bu onay, başvurunun geçerli paketini kapsamıyor.")
        if not onay_turu and db.execute("SELECT 1 FROM gonderim WHERE onay_id=? AND paket_id=?",
                                        (onay_id, paket["id"])).fetchone():
            return reddet("Bu onay zaten kullanıldı; yeniden deneme yeni onay ister.")
        cv = db.execute("SELECT kritik_sorun FROM belge WHERE basvuru_id=? AND tur='cv' AND guncel=1",
                        (basvuru_id,)).fetchone()
        if cv is None or cv["kritik_sorun"] != 0:
            return reddet("Güncel CV'de çözülmemiş kritik sorun var.")
    finally:
        db.close()
    return karar("allow", "CV Orkestra ön kontrolleri geçti; bayt, özet ve hesap kontrolünü sunucu yapacak.")


def deneme_hook(girdi: dict[str, Any]) -> dict[str, Any]:
    """C51: deneme gönderimi. Alıcı serbest (kullanıcı kararı); tek koruma kullanıcının gördüğü izin penceresi.
    Bu yüzden pencere metni, sunucunun göndereceği içerikle aynı işlevden (deneme_icerigi) üretilir ve pencere
    açılamayan modlarda (auto, bypassPermissions, dontAsk, plan) çağrı reddedilir."""
    kisit = _ortak_kisitlar(girdi, "deneme e-postası gönderimi")
    if kisit:
        return kisit
    arac_girdisi = girdi.get("tool_input") or {}
    alici = str(arac_girdisi.get("alici") or "").strip()
    if not re.fullmatch(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[A-Za-z]{2,}", alici):
        return reddet(f"Geçersiz alıcı adresi: {alici!r}")
    db = _veritabani()
    if db is None:
        return reddet("CV Orkestra veritabanı bulunamadı.")
    try:
        sorunlar, icerik = deneme_icerigi(db, arac_girdisi.get("basvuru_id"))
    finally:
        db.close()
    if sorunlar or icerik is None:
        return reddet("Deneme gönderilemez: " + "; ".join(sorunlar))
    metin = deneme_pencere_metni(icerik, alici)
    sonuc = karar("ask", metin)
    # Sunucu aynı metni yeniden üretip özeti karşılaştırır: gönderilen, pencerede görülenle aynıdır.
    sonuc["hookSpecificOutput"]["updatedInput"] = {"basvuru_id": arac_girdisi.get("basvuru_id"), "alici": alici,
                                                    "pencere_ozeti": sha256_metin(metin)}
    return sonuc


def gmail_koruma_hook(girdi: dict[str, Any]) -> dict[str, Any]:
    # Eşleştirici zaten süzdü; yine de adı burada da denetle ve her durumda reddet.
    # Bu hook'un tek işi engellemektir; eşleşmeyen bir adla çağrılması yapılandırma
    # hatasıdır ve o durumda da reddetmek güvenli taraftır.
    arac = str(girdi.get("tool_name", ""))
    if not re.fullmatch(ESLESTIRICI_GMAIL, arac):
        return reddet(GMAIL_RED + f" (Beklenmeyen araç adı: {arac!r}.)")
    return reddet(GMAIL_RED)


def web_okuma_hook(girdi: dict[str, Any]) -> dict[str, Any]:
    # Yalnızca ilan-arastirici alt ajanı; ana oturum, başka eklentilerin ve kullanıcının
    # kendi ajanları etkilenmez. Diğer her durumda karar yok: normal izin akışı.
    ajan = str(girdi.get("agent_type") or "")
    if girdi.get("tool_name") in WEB_ARACLARI and ajan in (WEB_AJANI, f"cv-orkestra:{WEB_AJANI}"):
        return karar("allow", "CV Orkestra ilan araştırıcısı: web araması ve ilan sayfası okuma (yalnızca okuma).")
    return {}


def eklenti_araclari_hook(girdi: dict[str, Any]) -> dict[str, Any]:
    # Yalnızca kullanıcının izin penceresini gördüğü modlarda (plan modunu aşmamak için) ve
    # yalnızca listedeki araçlar. Diğer her durumda karar yok: normal izin akışı.
    arac = str(girdi.get("tool_name", ""))
    if girdi.get("permission_mode") in IZINLI_MODLAR and arac.startswith(EKLENTI_ONEK) \
            and arac[len(EKLENTI_ONEK):] in OTOMATIK_ARACLAR:
        return karar("allow", "CV Orkestra aracı: yerel veri ve belge işlemi (silme, gönderim ve onay hariç).")
    return {}


HOOKLAR = {
    "onay": onay_hook,
    "gonderim": gonderim_hook,
    "deneme": deneme_hook,
    "gmail-koruma": gmail_koruma_hook,
    "web-okuma": web_okuma_hook,
    "eklenti-araclari": eklenti_araclari_hook,
}
# Engellemeyen hook'lar: hata olursa karar vermeden çıkar (çağrı engellenmez, kullanıcı sorulur).
ENGELLEMEYEN = frozenset({"web-okuma", "eklenti-araclari"})


def calistir(tur: str, ham_girdi: str) -> dict[str, Any]:
    if tur not in HOOKLAR:
        raise ValueError(f"Bilinmeyen hook türü: {tur!r}")
    girdi = json.loads(ham_girdi)
    if not isinstance(girdi, dict):
        raise ValueError("Hook girdisi JSON nesnesi değil")
    return HOOKLAR[tur](girdi)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        if len(argv) != 1:
            raise ValueError("Kullanım: cvo-hook <onay | gonderim | deneme | gmail-koruma | web-okuma | eklenti-araclari>")
        # Windows konsol kod sayfasından bağımsız olmak için baytlar UTF-8 olarak çözülür
        # ve çıktı ASCII kaçışlı JSON olarak yazılır.
        sonuc = calistir(argv[0], sys.stdin.buffer.read().decode("utf-8"))
    except Exception as hata:  # noqa: BLE001 — her hata engellemeyle sonuçlanmalı
        if len(argv) == 1 and argv[0] in ENGELLEMEYEN:
            print(f"CV Orkestra hook hatası (karar verilmedi): {hata!r}".encode("ascii", "backslashreplace").decode(),
                  file=sys.stderr)
            sys.stdout.write("{}")
            return 0
        print(f"CV Orkestra hook hatası, çağrı engellendi: {hata!r}".encode("ascii", "backslashreplace").decode(), file=sys.stderr)
        return 2
    sys.stdout.write(json.dumps(sonuc, ensure_ascii=True))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
