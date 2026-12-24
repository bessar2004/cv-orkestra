"""MCP araç kaydı (T1). `mcp` paketine bağlı değildir.

Her araç bir grup ve planlı modda yüklenip yüklenmeyeceği bilgisiyle kaydedilir.
Planlı modda yalnızca `planli=True` olanlar sunucuya eklenir; onay ve gönderim grubu
hiçbir koşulda planlı moda girmez. Onay/gönderim, belge ve GitHub modülleri araç
gövdelerinde içe aktarılır; planlı modda Gmail istemci kodu hiç yüklenmez (T2.6).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from . import ayarlar
from .depo import depo
from .ortak import KullaniciHatasi


@dataclass(frozen=True)
class Arac:
    ad: str
    grup: str
    planli: bool
    aciklama: str
    fn: Callable[..., Any]


KAYIT: dict[str, Arac] = {}

ONAY_GONDERIM = "onay_gonderim"
PLANLI_YASAK_GRUPLAR = frozenset({ONAY_GONDERIM, "belge", "basvuru", "github", "sablon", "planlama", "veri"})


def arac(grup: str, planli: bool = False) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    if planli and grup in PLANLI_YASAK_GRUPLAR:
        raise ValueError(f"'{grup}' grubundaki araçlar planlı modda tanımlanamaz (T1).")

    def kaydet(fn: Callable[..., Any]) -> Callable[..., Any]:
        if fn.__name__ in KAYIT:
            raise ValueError(f"Araç iki kez kaydedildi: {fn.__name__}")
        KAYIT[fn.__name__] = Arac(fn.__name__, grup, planli, (fn.__doc__ or "").strip(), fn)
        return fn

    return kaydet


def secili_araclar(mod: str) -> list[Arac]:
    if mod == ayarlar.ETKILESIMLI:
        return list(KAYIT.values())
    return [a for a in KAYIT.values() if a.planli and a.grup not in PLANLI_YASAK_GRUPLAR]


def _planli_degil() -> None:
    """Planlı modda yazma araçları kayıtlı olmasa da ikinci bir kilit."""
    if ayarlar.mod() != ayarlar.ETKILESIMLI:
        raise KullaniciHatasi("Bu işlem planlı modda yapılamaz")


# ---------------------------------------------------------------- Profil
@arac("profil")
def cv_metne_cevir(dosya_yolu: str) -> dict:
    """DOCX, PDF ya da TXT CV'yi düz metne çevirir ve orijinali profil/kaynak-cv altına kopyalar; profil-cikarici ajanına girdi olur. Tıklanabilir bağlantıların adresleri metnin sonunda ayrı bir blokta ve `baglantilar` alanında döner."""
    from . import profil
    _planli_degil()
    return profil.cv_metne_cevir(depo(), dosya_yolu)


@arac("profil", planli=True)
def profil_oku() -> dict:
    """Güncel onaylı profili (profil.json), sürüm numarasını ve bekleyen taslak olup olmadığını döndürür."""
    from . import profil
    return profil.profil_oku(depo())


@arac("profil")
def profil_taslak_kaydet(profil: dict, onceki_profilden_tamamla: bool = False,
                         korunacak_kayitlar: list[str] | None = None) -> dict:
    """profil-cikarici çıktısını ya da kullanıcının düzeltmelerini onaylanmamış taslak olarak kaydeder. Değişen kayıtlar onay bekler. CV yeniden yüklendiyse onceki_profilden_tamamla=true: taslakta boş kalan alanlar aynı kimlikli onaylı kayıttan doldurulur, yeni CV'de olmayan onaylı kayıtlar listelenir. korunacak_kayitlar: kullanıcının profilde kalsın dediği bu kayıtlar (andıkları becerilerle) önceki onaylı profilden eklenir. Yanıtta degisiklik_yok true ise içerik onaylı profille aynıdır: taslak yazılmaz, onay sorulmaz. gosterilecek_degisiklikler: önceki taslağa göre eklenen/değişen/çıkarılan kayıtlar; onay sorusundan önce sohbette gösterilir (C66)."""
    from . import profil as p
    _planli_degil()
    return p.profil_taslak_kaydet(depo(), profil, onceki_profilden_tamamla, korunacak_kayitlar)


@arac("profil")
def profil_onayla(taslak_surumu: int) -> dict:
    """Kullanıcının sohbette açıkça onayladığı taslağı yeni profil sürümü yapar (K1). Taslak sürümü gösterilenle aynı olmalı. İçerik onaylı profille aynıysa sürüm artmaz."""
    from . import profil
    _planli_degil()
    return profil.profil_onayla(depo(), taslak_surumu)


@arac("profil", planli=True)
def tercihler_oku() -> dict:
    """Arama ve belge tercihlerini (tercihler.json) döndürür."""
    from . import profil
    return profil.tercihler_oku(depo())


@arac("profil")
def tercihler_kaydet(tercihler: dict) -> dict:
    """Arama ve belge tercihlerini günceller: {"arama": {...}, "belge": {...}} içinde yalnızca değişen alanlar."""
    from . import profil
    _planli_degil()
    return profil.tercihler_kaydet(depo(), tercihler)


# ---------------------------------------------------------------- GitHub
@arac("github")
def github_depolari_listele(kullanici_adi: str) -> dict:
    """Kullanıcının herkese açık depolarını listeler (yalnızca okuma)."""
    from . import github
    return github.github_depolari_listele(depo(), kullanici_adi)


@arac("github")
def depo_klonla(depo_adi: str) -> dict:
    """'sahip/ad' deposunu geçici klasöre yüzeysel klonlar ve yolunu döndürür. İş bitince depo_temizle çağrılmalı."""
    from . import github
    return github.depo_klonla(depo(), depo_adi)


@arac("github")
def git_katki_ozeti(depo_yolu: str, yazar_epostalari: list[str] | None = None) -> dict:
    """Klonlanan depoda katkıcıları ve verilen e-postalara ait commit'leri, değiştirilen dosyaları özetler (git log, yalnızca okuma)."""
    from . import github
    return github.git_katki_ozeti(depo(), depo_yolu, yazar_epostalari)


@arac("github")
def github_analiz_kaydet(depo_adi: str, analiz: dict) -> dict:
    """Kullanıcının doğruladığı depo analizini github/ altına kaydeder (K2). analiz.markdown varsa olduğu gibi yazılır."""
    from . import github
    return github.github_analiz_kaydet(depo(), depo_adi, analiz)


@arac("github")
def depo_temizle(depo_yolu: str) -> dict:
    """depo_klonla ile oluşturulan geçici klasörü siler."""
    from . import github
    return github.depo_temizle(depo(), depo_yolu)


# ---------------------------------------------------------------- Araştırma
@arac("arastirma", planli=True)
def arastirma_baslat(tur: str, kriterler: dict | None = None, planli_arama_id: int | None = None) -> dict:
    """Yeni bir araştırma kaydı açar (tur: anlik | planli | manuel) ve arastirma_id döndürür. Planlı aramada kayıtlı kriterleri ve adı da döndürür; kriterler boş verilebilir."""
    from . import ilanlar
    return ilanlar.arastirma_baslat(depo(), tur, kriterler, planli_arama_id)


@arac("arastirma", planli=True)
def arastirma_bitir(arastirma_id: int, rapor_markdown: str) -> dict:
    """Araştırmayı kapatır ve sıralı sonuç raporunu arastirmalar/ altına yazar."""
    from . import ilanlar
    return ilanlar.arastirma_bitir(depo(), arastirma_id, rapor_markdown)


@arac("arastirma")
def okunmamis_raporlar() -> dict:
    """Kullanıcının henüz görmediği planlı arama raporlarını, her raporun ilanlarıyla (numaralı gösterim için) döndürür ve görüldü olarak işaretler."""
    from . import ilanlar
    return ilanlar.okunmamis_raporlar(depo())


# ---------------------------------------------------------------- İlan
@arac("ilan", planli=True)
def ilanlari_kaydet(arastirma_id: int, ilanlar: list[dict]) -> dict:
    """İlanları kaydeder; açılamayan (erisilemedi) ya da eksik ilanlar atlanır ve 'atlananlar'da nedeniyle döner; kesin tekrarı, olası tekrarı (60 gün), süresi dolmuşu, hariç şirketi ve geçmiş/bekleyen başvuruları kod ayıklar (02 §6.2). Her ilan: sirket, pozisyon, metin zorunlu; url, kaynak_site, kaynak_ilan_kimligi, sehir, ulke, calisma_bicimi, is_turu, dil, donem, son_basvuru_tarihi, basvuru_kanali, basvuru_adresi, istenen_belgeler, kapandi isteğe bağlı."""
    from . import ilanlar as i
    return i.ilanlari_kaydet(depo(), arastirma_id, ilanlar)


@arac("ilan", planli=True)
def jobspy_ara(arastirma_id: int, kriterler: dict | None = None) -> dict:
    """Ek ilan kaynağı (C68): JobSpy ile LinkedIn ve Indeed Türkiye'de arar, Türkiye dışı/istenmeyen türdeki/eski ilanları ayıklar ve ilanlari_kaydet ile kaydeder. Her aramada ilan-arastirici ajanlarıyla aynı anda çağrılır; kriterler verilmezse kayıtlı tercihler kullanılır. Vekil sunucu yok, engelde yeniden deneme yok. Döner: kaydedilen, atlananlar, degerlendirme_dosyasi ('oner' ilanların tam metni; uygunluk-degerlendirici'ye yolu verilir), aciklamasi_alinamayan, elenen, engellenen_siteler, uyarilar."""
    from . import jobspy_kaynak
    return jobspy_kaynak.jobspy_ara(depo(), arastirma_id, kriterler)


@arac("ilan", planli=True)
def ilan_listele(durum: str | None = None) -> dict:
    """Kayıtlı ilanları son uyum puanı ve başvuru durumuyla listeler."""
    from . import ilanlar
    return ilanlar.ilan_listele(depo(), durum)


@arac("ilan")
def ilan_getir(ilan_id: int) -> dict:
    """İlanın tam metnini, başvuru adresini ve kanalını, istenen belgeleri, son uyum değerlendirmesini ve varsa başvuru kaydını döndürür. Sohbette ilan metni yoksa (yeni oturum, planlı rapor) ajanlara ilanı bununla ver."""
    from . import ilanlar
    return ilanlar.ilan_ayrinti(depo(), ilan_id)


@arac("ilan", planli=True)
def degerlendirme_kaydet(ilan_id: int, degerlendirme: dict) -> dict:
    """uygunluk-degerlendirici çıktısını kaydeder (uyum_puani, oncelik, gerekce zorunlu; beceri/proje kimlikleri profilde olmalı)."""
    from . import ilanlar
    return ilanlar.degerlendirme_kaydet(depo(), ilan_id, degerlendirme)


@arac("ilan")
def gosterim_kaydet(tur: str, ilan_kimlikleri: list[int], arastirma_id: int | None = None) -> dict:
    """Kullanıcıya gösterilen numaralı listeyi kaydeder (tur: arastirma_raporu | bekleyenler | gecmis). Numaralar bu listeye göre çözülür (02 §6.3)."""
    from . import ilanlar
    return ilanlar.gosterim_kaydet(depo(), tur, ilan_kimlikleri, arastirma_id)


# ---------------------------------------------------------------- Başvuru
@arac("basvuru")
def basvuru_olustur(gosterim_id: int, sira: int, kanal: str | None = None, basvuru_adresi: str | None = None) -> dict:
    """En son gösterilen listedeki sıra numarasıyla seçilen ilan için başvuru kaydı ve klasörü açar (K3). Gönderim değildir."""
    from . import basvurular
    return basvurular.basvuru_olustur(depo(), gosterim_id, sira, kanal, basvuru_adresi)


@arac("basvuru")
def kanal_degistir(basvuru_id: int, kanal: str, basvuru_adresi: str | None = None) -> dict:
    """Gönderilmemiş başvurunun kanalını kaydı silmeden değiştirir (eposta | linkedin | form); CV'ler korunur, geçerli e-posta paketi geçersiz olur. E-postaya geçişte alıcı adresi verilebilir."""
    from . import basvurular
    return basvurular.kanal_degistir(depo(), basvuru_id, kanal, basvuru_adresi)


@arac("basvuru")
def durum_degistir(basvuru_id: int, yeni_durum: str, aciklama: str | None = None) -> dict:
    """Kullanıcının bildirdiği durumu kaydeder: bekletiliyor | devam | iptal | elle_basvurulacak | basvuruldu. Onay ve gönderim durumları bu araçla değiştirilemez."""
    from . import basvurular
    return basvurular.durum_degistir(depo(), basvuru_id, yeni_durum, aciklama)


@arac("basvuru")
def bekleyenler() -> dict:
    """Sonuçlanmamış başvuruları son başvuru tarihine göre ve sonucu belirsiz gönderimleri döndürür."""
    from . import basvurular
    return basvurular.bekleyenler(depo())


@arac("basvuru")
def gecmis() -> dict:
    """Başvuru geçmişini, belge sürümlerini, gönderim sonuçlarını ve deneme e-postalarını (deneme_gonderimleri: zaman, sonuç) döndürür; kullanıcıya tabloyla gösterilir."""
    from . import basvurular
    return basvurular.gecmis(depo())


@arac("basvuru")
def belirsiz_sonucu_coz(gonderim_id: int, sonuc: str) -> dict:
    """Kullanıcının Gmail Gönderilenler klasöründe kontrol ettiği belirsiz gönderimi kaydeder (sonuc: gitti | gitmedi)."""
    from . import basvurular
    return basvurular.belirsiz_sonucu_coz(depo(), gonderim_id, sonuc)


# ---------------------------------------------------------------- Şablon
@arac("sablon")
def sablon_listele() -> dict:
    """Hazır ve kullanıcının yüklediği CV şablonlarını listeler. sorulacak_kendi_sablonlar: /cv-hazirla'da bir kez sorulacak, varsayılan olmayan kendi şablonları (boşsa sorma)."""
    from . import belgeler
    return belgeler.sablon_listele(depo())


@arac("sablon")
def sablon_kaynagi_incele(dosya_yolu: str) -> dict:
    """PDF ya da görüntü (.png/.jpg) olarak verilen CV tasarımını şablona yeniden çizmek için inceler: sayfa görüntüleri (geçici), yazı tipleri, başlık stilleri, renkler, şekiller, blok düzeni, kenar boşlukları ve sütun tahmini. Dosyanın kopyasını sablonlar/_kaynak altına alır. Word için önce PDF'e çevrilmesini söyler; .tex için kullanılmaz."""
    from . import belgeler
    return belgeler.sablon_kaynagi_incele(depo(), dosya_yolu)


@arac("sablon")
def sablon_onizle(cv_tex_j2: str, sablon: dict) -> dict:
    """Uyarlanan şablonu örnek profille derler; PDF ve sayfa görüntüsü yollarını ve ön kontrol sonuçlarını döndürür."""
    from . import belgeler
    return belgeler.sablon_onizle(depo(), cv_tex_j2, sablon)


@arac("sablon")
def sablon_kaydet(ad: str, cv_tex_j2: str, sablon: dict) -> dict:
    """Önizlenmiş ve kullanıcının onayladığı şablonu sablonlar/ altına kaydeder."""
    from . import belgeler
    return belgeler.sablon_kaydet(depo(), ad, cv_tex_j2, sablon)


@arac("sablon")
def fotograf_kaydet(dosya_yolu: str) -> dict:
    """Kullanıcının verdiği fotoğrafı (JPG/PNG ya da fotoğraflı CV PDF'i: en büyük portre görüntüsü alınır) CV fotoğrafı olarak saklar; küçültür, EXIF/konum bilgisini atar. Fotoğraf yalnızca fotoğraf alanı olan şablonlarda basılır (şablonda kisi.fotograf). Kaydettikten sonra dönen dosyayı kullanıcıya göster."""
    from . import belgeler
    return belgeler.fotograf_kaydet(depo(), dosya_yolu)


@arac("sablon")
def fotograf_sil() -> dict:
    """Kayıtlı CV fotoğrafını siler; bundan sonraki CV'ler fotoğrafsız hazırlanır."""
    from . import belgeler
    return belgeler.fotograf_sil(depo())


# ---------------------------------------------------------------- Belge
@arac("belge")
def cv_olustur(basvuru_id: int, icerik: dict, sablon: str | None = None) -> dict:
    """cv-yazari'nın içerik JSON'unu kaynak kimliklerine karşı denetler, şablona yerleştirir ve PDF derler. Başlık bilgileri profilden alınır. Şablon: verilen `sablon`, yoksa tercihlerdeki varsayılan (içerik JSON'undaki 'sablon' alanı yok sayılır); kullanılan şablon yanıtta döner. Yeni sürüm eski paketi geçersiz kılar."""
    from . import belgeler
    return belgeler.cv_olustur(depo(), basvuru_id, icerik, sablon)


@arac("belge")
def pdf_incele(belge_id: int) -> dict:
    """PDF'in sayfa görüntülerini (geçici), metin katmanını ve kod ön kontrollerini döndürür; ön kontrolleri denetim kaydına işler. Birden çok sayfada son_sayfa_satir: tek sayfa için kısaltılacak en az satır."""
    from . import belgeler
    return belgeler.pdf_incele(depo(), belge_id)


@arac("belge")
def denetim_kaydet(belge_id: int, kaynak: str, sorunlar: list[dict]) -> dict:
    """icerik-denetcisi (kaynak='icerik') ya da pdf-denetcisi (kaynak='pdf') bulgularını belgeye işler; kritik sorun sayısını yeniden hesaplar."""
    from . import belgeler
    return belgeler.denetim_kaydet(depo(), belge_id, kaynak, sorunlar)


@arac("belge")
def metin_belgesi_kaydet(basvuru_id: int, tur: str, metin: dict) -> dict:
    """Ön yazı PDF'i (tur='on_yazi': alici, paragraflar, dil) ya da e-posta/form metni taslağı (tur='eposta' | 'form') kaydeder."""
    from . import belgeler
    return belgeler.metin_belgesi_kaydet(depo(), basvuru_id, tur, metin)


# ---------------------------------------------------------------- Onay ve gönderim
@arac(ONAY_GONDERIM)
def paket_olustur(
    basvuru_id: int,
    alicilar_to: list[str],
    konu: str,
    govde: str,
    belge_kimlikleri: list[int],
    alicilar_cc: list[str] | None = None,
    alicilar_bcc: list[str] | None = None,
) -> dict:
    """Gönderen hesap, alıcılar, konu, gövde (imza kodla eklenir; kayıtlı imza yoksa profildeki ad soyad ve telefondan oluşturulup kaydedilir) ve eklerin özetinden değişmez gönderim paketi oluşturur. Kritik sorunlu CV'yle oluşturulamaz."""
    from . import gonderim
    _planli_degil()
    return gonderim.paket_olustur(depo(), basvuru_id, alicilar_to, konu, govde, belge_kimlikleri, alicilar_cc, alicilar_bcc)


@arac(ONAY_GONDERIM)
def onay_kaydet(paket_kimlikleri: list[int], nonce: str | None = None) -> dict:
    """Kullanıcının Claude Code izin penceresinde verdiği onayı kaydeder. Yalnızca paket kimliklerini ver; nonce'u hook ekler."""
    from . import gonderim
    _planli_degil()
    return gonderim.onay_kaydet(depo(), paket_kimlikleri, nonce)


@arac(ONAY_GONDERIM)
def eposta_gonder(basvuru_id: int, onay_id: int) -> dict:
    """Onaylı paketi Gmail MCP send_message ile gönderir. Tüm içerik veritabanından ve diskten okunur; sonuç belirsizse yeniden göndermez."""
    from . import gonderim
    _planli_degil()
    return gonderim.eposta_gonder(depo(), basvuru_id, onay_id)


@arac(ONAY_GONDERIM)
def deneme_gonder(basvuru_id: int, alici: str, pencere_ozeti: str | None = None) -> dict:
    """Başvurunun güncel belgelerini (geçerli e-posta paketi varsa onun konusu ve gövdesiyle) bir deneme adresine gönderir; konu [DENEME] ile başlar. Başvurunun durumu ve kanalı DEĞİŞMEZ, başvuru gönderilmiş sayılmaz; geçmişe yalnızca not düşer. Kullanıcı belgeleri kendine ya da başka bir adrese 'deneme olarak' göndermek isterse bunu kullan, kanal_degistir ya da paket_olustur değil. Onayı izin penceresi verir; alıcıyı yalnızca kullanıcının yazdığı adresten al. pencere_ozeti'ni verme; hook ekler."""
    from . import gonderim
    _planli_degil()
    return gonderim.deneme_gonder(depo(), basvuru_id, alici, pencere_ozeti)


@arac(ONAY_GONDERIM)
def gmail_durumu() -> dict:
    """Gmail bağlantısının durumunu ve bağlı hesabı döndürür; gizli bilgi döndürmez."""
    from . import gonderim
    _planli_degil()
    return gonderim.gmail_durumu(depo())


# ---------------------------------------------------------------- Planlama
@arac("planlama")
def planli_arama_kaydet(ad: str, kriterler: dict, siklik: str, saat: str, gun: str | None = None) -> dict:
    """Windows Görev Zamanlayıcı'da planlı arama görevi oluşturur (siklik: gunluk | haftalik; saat 'SS:DD'; haftalık için gun: pazartesi…pazar)."""
    from . import planlama
    _planli_degil()
    return planlama.planli_arama_kaydet(depo(), ad, kriterler, siklik, saat, gun)


@arac("planlama")
def planli_arama_listele() -> dict:
    """Planlı aramaları listeler."""
    from . import planlama
    return planlama.planli_arama_listele(depo())


@arac("planlama")
def planli_arama_sil(planli_arama_id: int) -> dict:
    """Planlı aramayı ve Görev Zamanlayıcı kaydını siler (önce kullanıcıdan onay al)."""
    from . import planlama
    _planli_degil()
    return planlama.planli_arama_sil(depo(), planli_arama_id)


# ---------------------------------------------------------------- Veri
@arac("veri")
def disa_aktar() -> dict:
    """Profil, tercihler, profil fotoğrafı, belgeler ve veritabanının JSON dökümünü .zip olarak çıkarır. Arşiv veri klasörünün DIŞINDAKİ 'CV Orkestra Dışa Aktarım' klasörüne yazılır; tümünü silme ona dokunmaz."""
    from . import veri
    return veri.disa_aktar(depo())


@arac("veri")
def basvuru_sil(basvuru_id: int) -> dict:
    """Bir başvuruyu, belgelerini ve klasörünü kalıcı olarak siler (önce kullanıcıdan onay al)."""
    from . import veri
    _planli_degil()
    return veri.basvuru_sil(depo(), basvuru_id)


@arac("veri")
def tumunu_sil(onay_ifadesi: str) -> dict:
    """Tüm CV Orkestra verisini kalıcı olarak siler; önce planlı aramaların Görev Zamanlayıcı görevlerini de kaldırır (ayrıca silmeye gerek yok). Kullanıcının 'TÜMÜNÜ SİL' yazması gerekir. Dışa aktarım arşivleri veri klasörünün dışındaki 'CV Orkestra Dışa Aktarım' klasöründedir ve SİLİNMEZ (C44); yanıttaki disa_aktarim_klasoru ve not alanına göre bildir."""
    from . import veri
    _planli_degil()
    return veri.tumunu_sil(depo(), onay_ifadesi)
