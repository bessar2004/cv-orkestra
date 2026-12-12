"""Google Gmail MCP istemcisi (T2). Yalnızca etkileşimli modda içe aktarılır (T2.6).

- Belirteçler Windows Kimlik Bilgisi Yöneticisi'nde (keyring); dosyaya, veritabanına,
  ortam değişkenine ya da sohbete yazılmaz.
- Gönderim sonucu üç sınıfa ayrılır (02 §6.1 C):
  GonderimOncesiHata  → istek Gmail MCP'ye hiç gitmedi (kesin: gönderilmedi)
  KesinRet            → Gmail MCP isteği işleyip hata döndürdü (gönderilmedi)
  BelirsizSonuc       → istek gitti ama sonucu bilinmiyor (otomatik yeniden gönderim YOK)
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import json
import re
import threading
from typing import Any, Callable

KEYRING_SERVISI = "cv-orkestra.gmail"
# C21 (canlı yoklama, 10 Ara 2026): /mcp/v1self gönderme araçlarını (send_message, reply, forward) hiç sunmuyor;
# send_message yalnızca /mcp/v1'de var. Google'ın gönderim onayı (form) kullanıcıya sorulur: bkz. C37, onayli_gonder.
GMAIL_MCP_URL = "https://gmailmcp.googleapis.com/mcp/v1"
TOKEN_URI = "https://oauth2.googleapis.com/token"
# "email" kısaltması yerine tam ad: Google verdiği izni bu adla döndürüyor, kısaltma her yenilemede uyarı yazdırıyordu.
KAPSAMLAR = ["https://www.googleapis.com/auth/gmail.send", "openid", "https://www.googleapis.com/auth/userinfo.email"]
CAGRI_ZAMAN_ASIMI_SN = 90


class GonderimOncesiHata(RuntimeError):
    pass


class KesinRet(RuntimeError):
    pass


class BelirsizSonuc(RuntimeError):
    pass


class OnayGerekli(RuntimeError):
    """Google gönderim için kullanıcı onayı istedi ve soru bu turda sorulamıyor (2026-07-28 istemcisi):
    ileti GÖNDERİLMEDİ. Soru istemciye InputRequiredResult ile iletilir; yanıtla onay_devami içinde
    yeniden gonder çağrılır (C37)."""

    def __init__(self, istekler: dict[str, Any], durum: str | None):
        super().__init__("Gmail gönderim onayı bekleniyor")
        self.istekler = istekler
        self.durum = durum


# ---------------------------------------------------------------- kimlik bilgileri
def _keyring():
    import keyring

    return keyring


def bilgileri_oku() -> dict[str, Any] | None:
    kr = _keyring()
    istemci = kr.get_password(KEYRING_SERVISI, "istemci")
    yenileme = kr.get_password(KEYRING_SERVISI, "yenileme")
    hesap = kr.get_password(KEYRING_SERVISI, "hesap")
    if not (istemci and yenileme and hesap):
        return None
    return {"istemci": json.loads(istemci), "yenileme": yenileme, "hesap": hesap}


def bilgileri_yaz(istemci_kimligi: str, istemci_sirri: str, yenileme: str, hesap: str) -> None:
    kr = _keyring()
    kr.set_password(KEYRING_SERVISI, "istemci", json.dumps({"client_id": istemci_kimligi, "client_secret": istemci_sirri}))
    kr.set_password(KEYRING_SERVISI, "yenileme", yenileme)
    kr.set_password(KEYRING_SERVISI, "hesap", hesap)


def bilgileri_sil() -> None:
    kr = _keyring()
    for anahtar in ("istemci", "yenileme", "hesap"):
        try:
            kr.delete_password(KEYRING_SERVISI, anahtar)
        except Exception:  # noqa: BLE001 — kayıt zaten yoksa sorun değil
            pass


def bagli_hesap() -> str | None:
    try:
        bilgi = bilgileri_oku()
    except Exception:  # noqa: BLE001 — keyring erişilemezse bağlı değil say
        return None
    return bilgi["hesap"] if bilgi else None


def durum() -> dict[str, Any]:
    hesap = bagli_hesap()
    return {"bagli": hesap is not None, "hesap": hesap, "uc_nokta": GMAIL_MCP_URL, "izinler": KAPSAMLAR,
            "kurulum_komutu": None if hesap else "cv-orkestra-kurulum gmail"}


def erisim_belirteci(bilgi: dict[str, Any]) -> str:
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    kimlik = Credentials(None, refresh_token=bilgi["yenileme"], token_uri=TOKEN_URI,
                         client_id=bilgi["istemci"]["client_id"], client_secret=bilgi["istemci"]["client_secret"],
                         scopes=KAPSAMLAR)
    try:
        kimlik.refresh(Request())
    except GoogleAuthError as e:
        raise GonderimOncesiHata(f"Gmail yetkisi yenilenemedi; 'cv-orkestra-kurulum gmail --yeniden' gerekebilir ({type(e).__name__})") from None
    except Exception as e:  # noqa: BLE001 — ağ hatası: istek henüz gitmedi
        raise GonderimOncesiHata(f"Google'a bağlanılamadı: {type(e).__name__}") from None
    return kimlik.token


# ---------------------------------------------------------------- gönderim
def _yanit_coz(sonuc: Any) -> dict[str, Any]:
    veri = getattr(sonuc, "structured_content", None)
    if not veri:
        for parca in getattr(sonuc, "content", None) or []:
            metin = getattr(parca, "text", None)
            if metin:
                try:
                    veri = json.loads(metin)
                    break
                except ValueError:
                    continue
    if isinstance(veri, dict):
        for anahtar in ("message", "result", "sentMessage"):
            if isinstance(veri.get(anahtar), dict):
                veri = veri[anahtar]
                break
    if not isinstance(veri, dict) or not veri.get("id"):
        raise BelirsizSonuc("Gmail MCP yanıtında ileti kimliği bulunamadı")
    return {"id": str(veri["id"]), "threadId": veri.get("threadId"), "viewUrl": veri.get("viewUrl")}


def _hata_ozeti(e: BaseException, sinir: int = 400) -> str:
    """ExceptionGroup'u açar; asıl hataların türü ve mesajı görünsün (C37: yalnızca 'ExceptionGroup' kaydediliyordu).

    Mesajlar Authorization başlığı taşımaz; yine de 'Bearer …' ifadeleri maskelenir.
    """
    yapraklar: list[BaseException] = []

    def topla(x: BaseException) -> None:
        alt = getattr(x, "exceptions", None)
        if alt:
            for a in alt:
                topla(a)
        else:
            yapraklar.append(x)

    topla(e)
    parcalar = []
    for y in yapraklar[:3]:
        mesaj = re.sub(r"Bearer\s+\S+", "Bearer ***", str(y)).strip()
        parcalar.append(f"{type(y).__name__}: {mesaj}"[:sinir] if mesaj else type(y).__name__)
    return "; ".join(parcalar) or type(e).__name__


def _sunucu_reddi_mi(e: BaseException) -> bool:
    """Gmail MCP'nin JSON-RPC hata yanıtı mı? (istek işlendi ve reddedildi: gönderilmedi).
    Zaman aşımı ve bağlantı kopması belirsizdir."""
    yapraklar: list[BaseException] = []

    def topla(x: BaseException) -> None:
        alt = getattr(x, "exceptions", None)
        for a in alt or []:
            topla(a)
        if not alt:
            yapraklar.append(x)

    topla(e)
    kodlar = [getattr(getattr(y, "error", None), "code", None) for y in yapraklar if type(y).__name__ == "MCPError"]
    return bool(kodlar) and len(kodlar) == len(yapraklar) and all(k not in (-32000, -32001, None) for k in kodlar)


# C37 (canlı, 10 Ara 2026): Gmail MCP başka bir alıcıya send_message için kullanıcı onayı ister. Bunu yalnızca
# 2026-07-28 protokolünde (discover + InputRequiredResult) standart biçimde yapar; eski el sıkışmada (initialize)
# "this client does not support form elicitation" hatasıyla reddeder. Sunucu durumsuzdur: onay yanıtı
# requestState ile yeni bir bağlantıda verilebilir. Kendine giden iletide onay sorulmaz.
ONAY_TUR_SINIRI = 3


async def _mcp_cagir(url: str, belirtec: str, alanlar: dict[str, Any], yanitlar: dict[str, Any] | None,
                     durum: str | None) -> dict[str, Any]:
    """Tek send_message turu. Dönüş: {"tur": "tamam", "yanit": …} ya da {"tur": "onay", "istekler": …, "durum": …}."""
    from mcp import ClientSession, types
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    gonderildi = False
    try:
        istemci = create_mcp_http_client(headers={"Authorization": f"Bearer {belirtec}"})
        async with istemci, streamable_http_client(url, http_client=istemci) as akislar:
            # Geri çağrı yalnızca form desteğini bildirmek için: Google soruyu InputRequiredResult ile döndürür,
            # sunucudan istemciye istek göndermez. Gelirse yanıtlanmaz (gönderim olmaz).
            async def _form_bildirimi(baglam: Any, params: Any) -> Any:
                return types.ErrorData(code=types.INVALID_REQUEST, message="Onay InputRequiredResult ile beklenir")

            async with ClientSession(akislar[0], akislar[1], elicitation_callback=_form_bildirimi) as oturum:
                await oturum.discover()
                gonderildi = True  # bu noktadan sonra istek gitmiş olabilir
                ek: dict[str, Any] = {}
                if yanitlar is not None:
                    ek = {"input_responses": {k: types.ElicitResult(**v) for k, v in yanitlar.items()},
                          "request_state": durum}
                sonuc = await oturum.call_tool("send_message", alanlar, read_timeout_seconds=CAGRI_ZAMAN_ASIMI_SN,
                                               allow_input_required=True, **ek)
    except (KesinRet, BelirsizSonuc):
        raise
    except Exception as e:  # noqa: BLE001
        if gonderildi and _sunucu_reddi_mi(e):
            raise KesinRet(f"Gmail MCP isteği reddetti: {_hata_ozeti(e)}") from None
        if gonderildi:
            raise BelirsizSonuc(f"Gmail MCP çağrısı sırasında bağlantı sorunu: {_hata_ozeti(e)}") from None
        raise GonderimOncesiHata(f"Gmail MCP'ye bağlanılamadı: {_hata_ozeti(e)}") from None
    if isinstance(sonuc, types.InputRequiredResult):
        istekler = {}
        for anahtar, istek in (sonuc.input_requests or {}).items():
            p = istek.model_dump(by_alias=True, exclude_none=True).get("params") or {}
            istekler[anahtar] = {"mesaj": p.get("message", ""), "sema": p.get("requestedSchema") or {}}
        return {"tur": "onay", "istekler": istekler, "durum": sonuc.request_state}
    if getattr(sonuc, "is_error", False):
        metin = " ".join(getattr(p, "text", "") for p in getattr(sonuc, "content", None) or [])
        raise KesinRet(f"Gmail MCP isteği reddetti: {metin[:300]}")
    return {"tur": "tamam", "yanit": _yanit_coz(sonuc)}


# Onay modu (iş parçacığına özel; sunucu eposta_gonder süresince ayarlar):
# - soru: (mesaj, şema) -> {"action": "accept"|"decline"|"cancel", "content": {...}|None}; soru çağrı içinde sorulur
#   (el sıkışma dönemi istemcisi, sunucu→istemci isteği mümkün).
# - ertele: soru çağrı içinde sorulamaz (2026-07-28 istemcisi); OnayGerekli yükseltilir.
# İkisi de yoksa istemci form desteklemiyor: gönderilmedi (KesinRet).
_ONAY = threading.local()


@contextlib.contextmanager
def onay_sorucusu(soru: Callable[[str, dict[str, Any]], dict[str, Any]] | None, ertele: bool = False):
    onceki = (getattr(_ONAY, "soru", None), getattr(_ONAY, "ertele", False))
    _ONAY.soru, _ONAY.ertele = soru, ertele
    try:
        yield
    finally:
        _ONAY.soru, _ONAY.ertele = onceki


@contextlib.contextmanager
def onay_devami(yanitlar: dict[str, Any], durum: str | None):
    """İkinci tur: kullanıcının onay yanıtı ve Google'ın requestState'i ile send_message yeniden çağrılır."""
    onceki = getattr(_ONAY, "devam", None)
    _ONAY.devam = (yanitlar, durum)
    try:
        yield
    finally:
        _ONAY.devam = onceki


def onay_formu(istek: dict[str, Any]) -> tuple[str, str, dict[str, Any], str]:
    """Google'ın onay isteğinden kullanıcıya gösterilecek form: (alan, 'bir kez izin' değeri, şema, mesaj).
    Yalnızca 'bir kez gönder' ve 'gönderme' sunulur: 'her zaman izin ver' seçenekleri Google tarafındaki
    korumayı kalıcı olarak kaldırırdı. Beklenmeyen formda KesinRet (gönderilmedi)."""
    alan, (evet, hayir) = _onay_alani(istek.get("sema") or {})
    if alan is None:
        raise KesinRet("Gmail beklenmeyen bir onay formu gönderdi; e-posta gönderilmedi")
    sema = {"type": "object", "required": [alan], "properties": {alan: {
        "type": "string", "title": "Gmail bu e-postayı göndersin mi?", "enum": [evet, hayir],
        "enumNames": ["Evet, bu e-postayı gönder (bir kez)", "Hayır, gönderme"]}}}
    mesaj = ("Google, CV Orkestra'nın bu e-postayı Gmail hesabından göndermesi için senden ayrıca onay istiyor.\n\n"
             + str(istek.get("mesaj", ""))[:4000])
    return alan, evet, sema, mesaj


def _google_onayi(istekler: dict[str, Any], durum: str | None = None) -> dict[str, Any]:
    """Google'ın onay sorularını kullanıcıya sorar (ya da ertelenecekse OnayGerekli yükseltir)."""
    for istek in istekler.values():
        onay_formu(istek)  # beklenmeyen form: soru sorulmadan gönderilmedi
    soru = getattr(_ONAY, "soru", None)
    if soru is None:
        if getattr(_ONAY, "ertele", False):
            raise OnayGerekli(istekler, durum)
        raise KesinRet("Gmail bu alıcıya gönderim için kullanıcı onayı istiyor, ancak onay sorulamadı "
                       "(istemci form desteklemiyor); e-posta gönderilmedi")
    yanitlar: dict[str, Any] = {}
    for anahtar, istek in istekler.items():
        alan, evet, sema, mesaj = onay_formu(istek)
        try:
            cevap = soru(mesaj, sema)
        except Exception as e:  # noqa: BLE001 — form gösterilemedi: Google'a yanıt verilmez, gönderim olmaz
            raise KesinRet(f"Gmail onayı sorulamadı ({_hata_ozeti(e)}); e-posta gönderilmedi") from None
        secim = (cevap.get("content") or {}).get(alan) if cevap.get("action") == "accept" else None
        if secim != evet:
            raise KesinRet("Kullanıcı Google'ın gönderim onayını vermedi; e-posta gönderilmedi")
        yanitlar[anahtar] = {"action": "accept", "content": {alan: evet}}
    return yanitlar


def onay_yanitlari(istekler: dict[str, Any], cevaplar: dict[str, Any] | None) -> dict[str, Any] | None:
    """İkinci tur: kullanıcının form yanıtlarından Google'a gidecek yanıtlar. Her soruya 'bir kez gönder'
    seçilmediyse (reddetti, kapattı, yanıt yok) None: Google'a çağrı yapılmaz, gönderilmedi."""
    yanitlar: dict[str, Any] = {}
    for anahtar, istek in istekler.items():
        alan, evet, _, _ = onay_formu(istek)
        cevap = (cevaplar or {}).get(anahtar)
        if hasattr(cevap, "model_dump"):
            cevap = cevap.model_dump()
        if not isinstance(cevap, dict) or cevap.get("action") != "accept" or (cevap.get("content") or {}).get(alan) != evet:
            return None
        yanitlar[anahtar] = {"action": "accept", "content": {alan: evet}}
    return yanitlar


def _onay_alani(sema: dict[str, Any]) -> tuple[str | None, tuple[str, str]]:
    """Google onay şemasından (alan adı, (bir kez izin, izin verme)) değerlerini bulur."""
    for alan, tanim in (sema.get("properties") or {}).items():
        secenekler = tanim.get("enum") or []
        if "ALLOW_ONCE" in secenekler and "DENY_ONCE" in secenekler:
            return alan, ("ALLOW_ONCE", "DENY_ONCE")
    return None, ("", "")


def _calistir(coro: Any) -> Any:
    # Araç gövdesi bir olay döngüsünün içinden çağrılabilir: ayrı iş parçacığında yeni döngü.
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as havuz:
        return havuz.submit(asyncio.run, coro).result()


def onayli_gonder(cagir: Callable[[dict[str, Any] | None, str | None], dict[str, Any]]) -> dict[str, Any]:
    """send_message turlarını yürütür; Google onay isterse kullanıcıya sorar, yanıtla yeniden çağırır.
    Onay istenen turda ileti gönderilmemiştir; kullanıcı onaylamazsa Google'a ikinci çağrı yapılmaz.
    onay_devami içindeyse ilk çağrı kullanıcının önceki turda verdiği yanıtla yapılır; Google yine
    sorarsa yeni soru ertelenmez (tek tur): gönderilmedi."""
    devam = getattr(_ONAY, "devam", None)
    sonuc = cagir(*devam) if devam else cagir(None, None)
    for _ in range(ONAY_TUR_SINIRI):
        if sonuc["tur"] == "tamam":
            return sonuc["yanit"]
        if devam:
            raise KesinRet("Gmail onay yanıtından sonra yeniden onay istedi; e-posta gönderilmedi")
        yanitlar = _google_onayi(sonuc["istekler"], sonuc["durum"])
        sonuc = cagir(yanitlar, sonuc["durum"])
    if sonuc["tur"] == "tamam":
        return sonuc["yanit"]
    raise BelirsizSonuc("Gmail onaydan sonra yeniden onay istedi; tur sınırı aşıldı")


def _gercek_tasiyici(alanlar: dict[str, Any]) -> dict[str, Any]:
    bilgi = bilgileri_oku()
    if bilgi is None:
        raise GonderimOncesiHata("Gmail bağlı değil")
    belirtec = erisim_belirteci(bilgi)
    return onayli_gonder(lambda yanitlar, durum: _calistir(_mcp_cagir(GMAIL_MCP_URL, belirtec, alanlar, yanitlar, durum)))


# Testler gerçek ağ yerine sahte taşıyıcı koyar.
TASIYICI: Callable[[dict[str, Any]], dict[str, Any]] = _gercek_tasiyici


def gonder(alanlar: dict[str, Any]) -> dict[str, Any]:
    return TASIYICI(alanlar)
