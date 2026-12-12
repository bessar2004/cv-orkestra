"""Terminal kurulum aracı (T2.3, T2.4).

    cv-orkestra-kurulum gmail              Gmail hesabını bağlar
    cv-orkestra-kurulum gmail --yeniden    Kayıtlı istemciyle yeniden yetkilendirir
    cv-orkestra-kurulum gmail --kaldir     Belirteci Google'da iptal eder ve kaydı siler
    cv-orkestra-kurulum durum              Bağlantı durumunu gösterir

İstemci sırrı ve belirteçler yalnızca bu terminalde girilir; sohbete, veri klasörüne ya da
eklenti klasörüne yazılmaz, Windows Kimlik Bilgisi Yöneticisi'nde (keyring) tutulur.
Bu araç kullanıcının kendisi tarafından çalıştırılır; Claude Code oturumu çalıştırmaz.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import sys
import urllib.parse
import urllib.request

from . import gmail


def _hesap_kimligi(id_token: str | None) -> str | None:
    """Google'ın belirteç uç noktasından TLS ile doğrudan alınan id_token'ın e-posta alanı."""
    if not id_token:
        return None
    try:
        govde = id_token.split(".")[1]
        veri = json.loads(base64.urlsafe_b64decode(govde + "=" * (-len(govde) % 4)))
    except (IndexError, ValueError):
        return None
    return veri.get("email") if veri.get("email_verified") else None


def sir_denetle(girilen: str) -> tuple[str, str | None]:
    """Girilen sırrı temizler; sorun varsa (sır, açıklama) döner. Sırrın kendisi hiçbir iletiye yazılmaz.

    C21: Windows'ta getpass alanında Ctrl+V metin yerine \\x16 yazıyor; Google 'invalid_client' döndürüyordu.
    """
    if any(not c.isprintable() for c in girilen.strip()):
        return "", "Girilen sırda görünmez denetim karakteri var (Ctrl+V ile yapıştırılmış olabilir)."
    sir = girilen.strip()
    if not sir:
        return "", "İstemci sırrı boş."
    if not sir.startswith("GOCSPX-"):
        return "", (f"Girilen sır 'GOCSPX-' ile başlamıyor ({len(sir)} karakter); Client ID ya da başka bir metin "
                    "yapıştırılmış olabilir.")
    return sir, None


def _yetkilendir(istemci_kimligi: str, istemci_sirri: str) -> tuple[str, str]:
    import os

    from google_auth_oauthlib.flow import InstalledAppFlow

    # Google ayrıntılı izin ekranında kullanıcı bir kutuyu boş bırakınca oauthlib "Scope has changed" ile çöküyordu
    # (C21). Gevşetince belirteç alınır; aşağıdaki gmail.send denetimi anlaşılır iletiyle durdurur.
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

    akis = InstalledAppFlow.from_client_config(
        {"installed": {"client_id": istemci_kimligi, "client_secret": istemci_sirri,
                       "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": gmail.TOKEN_URI,
                       "redirect_uris": ["http://127.0.0.1"]}},
        scopes=gmail.KAPSAMLAR,
    )
    print("Tarayıcıda Google hesabınızla oturum açın. İzin ekranında 'e-posta gönderme' (Send email on your behalf)")
    print("kutusunun İŞARETLİ olduğundan emin olun; işaretsiz kalırsa bağlantı kurulamaz.")
    kimlik = akis.run_local_server(host="127.0.0.1", port=0, open_browser=True, access_type="offline",
                                   prompt="consent", authorization_prompt_message="Tarayıcı açılmazsa bu adresi açın: {url}",
                                   success_message="CV Orkestra: yetkilendirme tamamlandı, bu pencereyi kapatabilirsiniz.")
    verilen = set(getattr(kimlik, "granted_scopes", None) or kimlik.scopes or [])
    if "https://www.googleapis.com/auth/gmail.send" not in verilen:
        raise SystemExit("Gmail gönderme izni verilmedi; bağlantı kurulmadı. Komutu yeniden çalıştırın ve Google'ın izin "
                         "ekranında 'e-posta gönderme' (Send email on your behalf) kutusunu işaretleyin.")
    if not kimlik.refresh_token:
        raise SystemExit("Google yenileme belirteci vermedi; bağlantı kurulmadı.")
    hesap = _hesap_kimligi(getattr(kimlik, "id_token", None))
    if not hesap:
        raise SystemExit("Bağlanan hesabın doğrulanmış e-posta adresi okunamadı; bağlantı kurulmadı.")
    return kimlik.refresh_token, hesap


def _iptal_et(belirtec: str) -> bool:
    istek = urllib.request.Request("https://oauth2.googleapis.com/revoke",
                                   data=urllib.parse.urlencode({"token": belirtec}).encode(),
                                   headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(istek, timeout=30) as yanit:
            return yanit.status == 200
    except OSError:
        return False


def gmail_kur(yeniden: bool) -> int:
    mevcut = gmail.bilgileri_oku()
    if yeniden and mevcut:
        kimlik, sir = mevcut["istemci"]["client_id"], mevcut["istemci"]["client_secret"]
    else:
        print("Google Cloud'da oluşturduğunuz Masaüstü (Desktop) OAuth istemcisinin bilgilerini girin.")
        print("Bu bilgiler yalnızca Windows Kimlik Bilgisi Yöneticisi'ne kaydedilir.")
        kimlik = input("İstemci kimliği (Client ID): ").strip()
        print("Sır ekranda görünmez. Yapıştırmak için sağ tıklayın (Windows Terminal'de Ctrl+Shift+V);")
        print("Ctrl+V gizli girişte metin yerine görünmez bir ^V karakteri yazar.")
        sir, sorun = sir_denetle(getpass.getpass("İstemci sırrı (Client secret): "))
        if not kimlik.endswith(".apps.googleusercontent.com"):
            print("İstemci kimliği '.apps.googleusercontent.com' ile bitmeli; bağlantı kurulmadı.")
            return 1
        if sorun:
            print(sorun + " Bağlantı kurulmadı; komutu yeniden çalıştırın.")
            return 1
    try:
        yenileme, hesap = _yetkilendir(kimlik, sir)
    except Exception as e:  # noqa: BLE001 — oauthlib hatalarını anlaşılır iletiye çevir
        if "invalid_client" in str(e):
            print("Google istemci sırrını kabul etmedi (invalid_client). Sırrın bu istemciye ait olduğundan ve")
            print("tam yapıştırıldığından emin olun. Sır artık görüntülenemiyorsa Google Auth Platform → Clients →")
            print("istemciniz → 'Add secret' ile yeni bir sır oluşturun. Bağlantı kurulmadı.")
            return 1
        raise
    gmail.bilgileri_yaz(kimlik, sir, yenileme, hesap)
    print(f"Gmail bağlandı: {hesap}")
    print("Not: CV Orkestra e-postaları yalnızca sizin Claude Code izin penceresinde onayladığınız paketler için gönderir.")
    return 0


def gmail_kaldir() -> int:
    mevcut = gmail.bilgileri_oku()
    if mevcut is None:
        print("Kayıtlı Gmail bağlantısı yok.")
        gmail.bilgileri_sil()
        return 0
    iptal = _iptal_et(mevcut["yenileme"])
    gmail.bilgileri_sil()
    print(f"Gmail bağlantısı kaldırıldı ({mevcut['hesap']}). Google'da iptal: {'başarılı' if iptal else 'yapılamadı'}.")
    if not iptal:
        print("Erişimi elle kaldırmak için: https://myaccount.google.com/connections")
    return 0


def main(argv: list[str] | None = None) -> int:
    ayristirici = argparse.ArgumentParser(prog="cv-orkestra-kurulum")
    alt = ayristirici.add_subparsers(dest="komut", required=True)
    g = alt.add_parser("gmail", help="Gmail hesabını bağla, yeniden yetkilendir ya da bağlantıyı kaldır")
    secenek = g.add_mutually_exclusive_group()
    secenek.add_argument("--kaldir", action="store_true", help="Belirteci iptal et ve kayıtları sil")
    secenek.add_argument("--yeniden", action="store_true", help="Kayıtlı istemciyle yeniden yetkilendir")
    alt.add_parser("durum", help="Bağlantı durumunu göster")
    secenekler = ayristirici.parse_args(argv)

    if secenekler.komut == "durum":
        d = gmail.durum()
        print(f"Gmail: {'bağlı — ' + d['hesap'] if d['bagli'] else 'bağlı değil'}")
        return 0
    if secenekler.kaldir:
        return gmail_kaldir()
    return gmail_kur(secenekler.yeniden)


if __name__ == "__main__":
    sys.exit(main())
