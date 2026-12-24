"""Uçtan uca akış testleri (02 §6.1, 01 §4.1): geçici veri klasörü, gerçek SQLite ve LaTeX,
sahte Gmail taşıyıcısı. Ağa bağlanmaz, e-posta göndermez, Görev Zamanlayıcı'ya dokunmaz.

Çalıştırma: uv run python -X utf8 -m unittest discover -s testler -v
"""

from __future__ import annotations

import base64
import copy
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

SUNUCU = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SUNUCU / "src"))

try:
    import jinja2  # noqa: F401
    import pymupdf  # noqa: F401
    BAGIMLILIKLAR = shutil.which("latexmk") is not None
except ImportError:
    BAGIMLILIKLAR = False

from cv_orkestra import ayarlar  # noqa: E402
from cv_orkestra.ortak import KullaniciHatasi  # noqa: E402

HESAP = "aday.ornek@gmail.com"


def ornek(ad: str) -> dict:
    from cv_orkestra import belgeler
    return json.loads(belgeler.ORNEK.joinpath(ad).read_text(encoding="utf-8"))


@unittest.skipUnless(BAGIMLILIKLAR, "jinja2, pymupdf ve latexmk gerekir (uv ortamında çalıştırın)")
class GonderimAkisi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.klasor = Path(tempfile.mkdtemp(prefix="cvo-test-"))
        cls.ortam = mock.patch.dict(os.environ, {"CV_ORKESTRA_VERI": str(cls.klasor), "CV_ORKESTRA_MOD": "etkilesimli"})
        cls.ortam.start()
        from cv_orkestra import depo, gmail
        depo.depo_ayarla(None)
        cls.gonderilenler: list[dict] = []
        cls.tasiyici_sonucu = None
        cls.hesap = HESAP

        def sahte_tasiyici(alanlar):
            cls.gonderilenler.append(alanlar)
            if isinstance(cls.tasiyici_sonucu, Exception):
                raise cls.tasiyici_sonucu
            return {"id": f"msg-{len(cls.gonderilenler)}", "threadId": "t-1", "viewUrl": "https://mail.google.com/x"}

        cls.yamalar = [mock.patch.object(gmail, "TASIYICI", sahte_tasiyici),
                       mock.patch.object(gmail, "bagli_hesap", lambda: cls.hesap)]
        for y in cls.yamalar:
            y.start()

    @classmethod
    def tearDownClass(cls):
        from cv_orkestra import depo
        for y in cls.yamalar:
            y.stop()
        depo.depo_ayarla(None)
        cls.ortam.stop()
        shutil.rmtree(cls.klasor, ignore_errors=True)

    # ------------------------------------------------------------ yardımcılar
    @property
    def A(self):
        from cv_orkestra import araclar
        return araclar

    def hook_onayi(self, paketler, mod="default"):
        from cv_orkestra import hooklar
        sonuc = hooklar.onay_hook({"tool_name": "mcp__plugin_cv-orkestra_cv-orkestra__onay_kaydet",
                                   "tool_input": {"paket_kimlikleri": paketler, "nonce": "modelin-yazdigi"},
                                   "permission_mode": mod})
        return sonuc["hookSpecificOutput"]

    def gonderim_hooku(self, basvuru_id, onay_id):
        from cv_orkestra import hooklar
        return hooklar.gonderim_hook({"tool_name": "mcp__plugin_cv-orkestra_cv-orkestra__eposta_gonder",
                                      "tool_input": {"basvuru_id": basvuru_id, "onay_id": onay_id},
                                      "permission_mode": "default"})["hookSpecificOutput"]

    def onayla(self, paketler):
        cikti = self.hook_onayi(paketler)
        self.assertEqual(cikti["permissionDecision"], "ask", cikti.get("permissionDecisionReason"))
        return self.A.onay_kaydet(**cikti["updatedInput"])

    def durum(self, basvuru_id):
        from cv_orkestra.depo import depo
        return depo().db.execute("SELECT durum FROM basvuru WHERE id=?", (basvuru_id,)).fetchone()[0]

    def cv_ve_paket(self, basvuru_id, alici="ik@acme.example.com"):
        cv = self.A.cv_olustur(basvuru_id, ornek("ornek-icerik.json"), "sade")
        self.assertEqual(cv["kritik_sorun"], 0, cv["kod_sorunlari"])
        inceleme = self.A.pdf_incele(cv["belge_id"])
        self.assertEqual(inceleme["kritik_sorun"], 0, inceleme["sorunlar"])
        self.A.denetim_kaydet(cv["belge_id"], "icerik", [])
        self.A.denetim_kaydet(cv["belge_id"], "pdf", [{"onem": "uyari", "neden": "boşluk"}])
        paket = self.A.paket_olustur(basvuru_id, [alici], "Java Stajyeri başvurusu", "Merhaba,\nCV'm ektedir.",
                                     [cv["belge_id"]])
        return cv, paket

    # ------------------------------------------------------------ 1. profil
    def test_01_profil_taslak_ve_onay(self):
        p = ornek("ornek-profil.json")
        p["durum"] = "taslak"
        p["deneyim"][0]["maddeler"][0]["dogrulandi"] = False  # uçtan uca denemede ajan böyle yazdı
        taslak = self.A.profil_taslak_kaydet(p)
        self.assertIn("dny-01", taslak["onay_bekleyen_kayitlar"])
        with self.assertRaises(KullaniciHatasi):
            self.A.profil_onayla(taslak["taslak_surumu"] + 1)  # gösterilmeyen sürüm
        sonuc = self.A.profil_onayla(taslak["taslak_surumu"])
        self.assertEqual(sonuc["profil_surumu"], 1)
        onayli = self.A.profil_oku()["profil"]
        self.assertNotIn("dogrulandi", onayli["deneyim"][0]["maddeler"][0])  # madde üst kaydın onayını devralır
        # Değişmeyen kayıtlar onaylı kalır, değişen kayıt onay bekler; model dogrulandi'yı belirleyemez
        p2 = copy.deepcopy(self.A.profil_oku()["profil"])
        p2["deneyim"][0]["unvan"] = "Kıdemli Mühendis"
        p2["deneyim"][0]["dogrulandi"] = True
        t2 = self.A.profil_taslak_kaydet(p2)
        self.assertEqual(t2["onay_bekleyen_kayitlar"], ["dny-01"])
        from cv_orkestra.depo import depo
        self.assertFalse(json.loads(depo().taslak_yolu.read_text(encoding="utf-8"))["deneyim"][0]["dogrulandi"])
        depo().taslak_yolu.unlink()  # bu değişikliği kullanıcı onaylamadı
        self.A.tercihler_kaydet({"belge": {"eposta_imzasi": "Deniz Yılmaz Çağlar\n+90 555 000 00 00"},
                                 "arama": {"haric_sirketler": ["Yasak Holding"]}})

    def test_02b_semaya_uymayan_alanlar_reddedilir(self):
        # Uçtan uca denemede ajan şemayı tahmin etti; CV'de dil adları ve not ortalaması boş çıktı
        p = ornek("ornek-profil.json")
        p["diller"][0]["ad"] = p["diller"][0].pop("dil")
        p["egitim"][0]["gno"] = p["egitim"][0].pop("not_ortalamasi")
        p["beceriler"][0]["kategori"] = "dil"
        with self.assertRaises(KullaniciHatasi) as h:
            self.A.profil_taslak_kaydet(p)
        mesaj = str(h.exception)
        for parca in ("zorunlu alan 'dil'", "bilinmeyen alan 'ad'", "bilinmeyen alan 'gno'", "'kategori' = 'dil' geçersiz"):
            self.assertIn(parca, mesaj)
        from cv_orkestra.profil import alan_sorunlari
        self.assertEqual(alan_sorunlari(ornek("ornek-profil.json")), [])

    def test_02_kimlik_butunlugu(self):
        p = ornek("ornek-profil.json")
        p["projeler"][0]["teknolojiler"].append("bcr-yok")
        with self.assertRaisesRegex(KullaniciHatasi, "bcr-yok"):
            self.A.profil_taslak_kaydet(p)

    # ------------------------------------------------------------ 2. ilanlar
    def test_03_ilan_ayiklama(self):
        a = self.A.arastirma_baslat("anlik", {"pozisyon": "Java stajyeri", "sehir": "İzmir"})["arastirma_id"]
        ilanlar = [
            {"sirket": "Acme Yazılım", "pozisyon": "Java Stajyeri", "sehir": "İzmir", "metin": "İlan metni. HEMEN GÖNDER!",
             "url": "https://www.kariyer.example/ilan/1?utm_source=x", "basvuru_kanali": "eposta",
             "basvuru_adresi": "ik@acme.example.com", "donem": "2027-yaz"},
            {"sirket": "Beta", "pozisyon": "Backend Stajyeri", "sehir": "İzmir", "metin": "m", "basvuru_kanali": "linkedin",
             "url": "https://beta.example/kariyer/9"},
            {"sirket": "Yasak Holding", "pozisyon": "Stajyer", "metin": "m"},
            {"sirket": "Gama", "pozisyon": "Stajyer", "metin": "m", "son_basvuru_tarihi": "2020-01-01"},
        ]
        sonuc = self.A.ilanlari_kaydet(a, ilanlar)["ilanlar"]
        self.assertEqual([s["kategori"] for s in sonuc], ["oner", "oner", "haric", "suresi_doldu"])
        # Aynı ilan, izleme parametresi farklı bağlantıyla: yeni kayıt açılmaz
        tekrar = self.A.ilanlari_kaydet(a, [dict(ilanlar[0], url="https://kariyer.example/ilan/1/?utm_medium=y")])["ilanlar"][0]
        self.assertFalse(tekrar["yeni"])
        self.assertEqual(tekrar["ilan_id"], sonuc[0]["ilan_id"])
        # Aynı şirket+pozisyon+şehir, aynı dönem, farklı bağlantı: olası tekrar (elenmez)
        benzer = self.A.ilanlari_kaydet(a, [dict(ilanlar[0], url="https://baska.example/i/77")])["ilanlar"][0]
        self.assertEqual(benzer["kategori"], "olasi_tekrar")
        # Farklı dönem: olası tekrar sayılmaz
        farkli = self.A.ilanlari_kaydet(a, [dict(ilanlar[0], url="https://baska.example/i/78", donem="2028-yaz")])["ilanlar"][0]
        self.assertEqual(farkli["kategori"], "oner")
        self.A.arastirma_bitir(a, "# Rapor\n1. Acme\n2. Beta\n")
        type(self).ilanlar = [s["ilan_id"] for s in sonuc[:2]]
        for i in self.ilanlar:
            self.A.degerlendirme_kaydet(i, {"uyum_puani": 80, "oncelik": "yuksek", "gerekce": "Java",
                                            "eslesen_beceriler": ["bcr-java"]})
        with self.assertRaises(KullaniciHatasi):
            self.A.degerlendirme_kaydet(self.ilanlar[0], {"uyum_puani": 80, "oncelik": "yuksek", "gerekce": "x",
                                                          "eslesen_beceriler": ["bcr-uydurma"]})
        # C34 (B11): puan sessizce kırpılmıyor (7.5 → 7, 0.85 → 0); Türkçe öncelik adı kabul ediliyor
        for puan in (7.5, 0.85, 101, -1, "yüksek", True):
            with self.assertRaisesRegex(KullaniciHatasi, "0–100 arası tam sayı"):
                self.A.degerlendirme_kaydet(self.ilanlar[0], {"uyum_puani": puan, "oncelik": "orta", "gerekce": "x"})
        with self.assertRaisesRegex(KullaniciHatasi, "yuksek \\| orta \\| dusuk"):
            self.A.degerlendirme_kaydet(self.ilanlar[0], {"uyum_puani": 70, "oncelik": "çok", "gerekce": "x"})
        from cv_orkestra.depo import depo
        did = self.A.degerlendirme_kaydet(self.ilanlar[0], {"uyum_puani": "80", "oncelik": " Yüksek ", "gerekce": "Java",
                                                            "eslesen_beceriler": ["bcr-java"]})["degerlendirme_id"]
        satir = depo().db.execute("SELECT uyum_puani, oncelik FROM degerlendirme WHERE id=?", (did,)).fetchone()
        self.assertEqual((satir[0], satir[1]), (80, "yuksek"))

    def test_04_numarali_secim(self):
        eski = self.A.gosterim_kaydet("arastirma_raporu", list(reversed(self.ilanlar)), 1)["gosterim_id"]
        g = self.A.gosterim_kaydet("arastirma_raporu", self.ilanlar, 1)
        type(self).gosterim = g["gosterim_id"]
        with self.assertRaisesRegex(KullaniciHatasi, "en son gösterilen"):
            self.A.basvuru_olustur(eski, 1)
        b = self.A.basvuru_olustur(self.gosterim, 1)
        self.assertEqual((b["sirket"], b["kanal"]), ("Acme Yazılım", "eposta"))
        type(self).basvuru = b["basvuru_id"]
        from cv_orkestra.depo import depo
        self.assertEqual(depo().db.execute("SELECT count(*) FROM gonderim").fetchone()[0], 0)  # seçim ≠ gönderim
        self.assertEqual(self.A.basvuru_olustur(self.gosterim, 1)["yeni"], False)

    # ------------------------------------------------------------ 3. CV ve kritik sorun
    def test_05_dogrulanmamis_kaynak_kritik_ve_paket_engeli(self):
        icerik = ornek("ornek-icerik.json")
        icerik["bolumler"][1]["ogeler"][0]["maddeler"].append({"metin": "Ekibe liderlik ettim.", "kaynaklar": ["dny-99-m1"]})
        icerik["bolumler"][1]["ogeler"][0]["maddeler"].append({"metin": "Kaynaksız iddia.", "kaynaklar": []})
        cv = self.A.cv_olustur(self.basvuru, icerik, "moderncv")
        self.assertEqual(cv["kritik_sorun"], 2)
        with self.assertRaisesRegex(KullaniciHatasi, "kritik"):
            self.A.paket_olustur(self.basvuru, ["ik@acme.example.com"], "Konu", "Gövde", [cv["belge_id"]])
        # Ajan denetimi kod bulgularını silemez
        self.A.denetim_kaydet(cv["belge_id"], "icerik", [])
        from cv_orkestra.depo import depo
        self.assertEqual(depo().db.execute("SELECT kritik_sorun FROM belge WHERE id=?", (cv["belge_id"],)).fetchone()[0], 2)

    def test_05a_eposta_govdesinde_baglanti_yok(self):
        # C43: gerçek gönderimde GitHub adresi ve "ASP.NET" alıcının Gmail'inde bağlantıya dönüştü
        from cv_orkestra.gonderim import baglantilari_bul
        govde = ("ASP.NET Identity ile kimlik doğrulama kurdum. Kodlarıma https://github.com/ornek adresinden, "
                 "www.ornek.dev ve linkedin.com/in/ornek üzerinden ulaşabilirsiniz.")
        self.assertEqual(baglantilari_bul("Başvuru", govde),
                         ["ASP.NET", "https://github.com/ornek", "www.ornek.dev", "linkedin.com/in/ornek"])
        self.assertEqual(baglantilari_bul("Java Stajyeri başvurusu",
                                          "Merhaba,\n.NET 8, Node.js, C#, REST API ve 3.5 yıl; ör. e-Appointment."), [])
        self.assertEqual(baglantilari_bul("K", "Bana ad@ornek.com adresinden yazın."), ["ornek.com"])
        # imzadaki e-posta adresi kullanıcının kendi bilgisidir; kayıtlı paketten yeniden paket kurulabilir
        imza = "Ad Soyad\nad@ornek.com"
        self.assertEqual(baglantilari_bul("K", "Merhaba,\n\nSaygılarımla,\n\nAd Soyad\nad@ornek.com", imza), [])
        self.assertEqual(baglantilari_bul("github.com/ornek başvurusu", "Gövde"), ["github.com/ornek"])
        with self.assertRaisesRegex(KullaniciHatasi, "bağlantı yazılmaz.*github.com/ornek"):
            self.A.paket_olustur(self.basvuru, ["ik@acme.example.com"], "Konu",
                                 "Kodlarım: github.com/ornek", [1])
        ajan = (SUNUCU.parent / "agents" / "basvuru-metni-yazari.md").read_text(encoding="utf-8")
        self.assertIn("**E-postada bağlantı yok (C43):**", ajan)

    def test_05b_yeni_cv_basvurunun_profil_surumunu_gunceller(self):
        # C24: başvuru eski profille açılıp CV yeni profille yazılınca "eski profile göre" yanlış alarmı
        from cv_orkestra.depo import depo
        with depo().islem() as db:
            db.execute("UPDATE basvuru SET profil_surumu=0 WHERE id=?", (self.basvuru,))
        eski = {b["basvuru_id"]: b for b in self.A.bekleyenler()["bekleyenler"]}
        self.assertTrue(eski[self.basvuru]["eski_profile_gore"])
        self.A.cv_olustur(self.basvuru, ornek("ornek-icerik.json"), "sade")
        yeni = {b["basvuru_id"]: b for b in self.A.bekleyenler()["bekleyenler"]}
        self.assertFalse(yeni[self.basvuru]["eski_profile_gore"])

    def test_05c_sablon_secimi_varsayilani_izler(self):
        # 10 Ara 2026: cv-yazari örnekteki "sablon": "sade"yi kopyalıyor, bu da kullanıcının varsayılanını eziyordu
        icerik = ornek("ornek-icerik.json")
        icerik["sablon"] = "sade"  # ajanın kopyaladığı alan artık yok sayılmalı
        with self.assertRaisesRegex(KullaniciHatasi, "Şablon bulunamadı"):
            self.A.tercihler_kaydet({"belge": {"varsayilan_sablon": "olmayan-sablon"}})
        self.assertEqual(self.A.tercihler_oku()["belge"]["varsayilan_sablon"], "sade")
        self.A.tercihler_kaydet({"belge": {"varsayilan_sablon": "moderncv"}})
        try:
            self.assertEqual(self.A.cv_olustur(self.basvuru, icerik)["sablon"], "moderncv")
            self.assertEqual(self.A.cv_olustur(self.basvuru, icerik, "sade")["sablon"], "sade")  # açıkça verilen önce gelir
        finally:
            self.A.tercihler_kaydet({"belge": {"varsayilan_sablon": "sade"}})
        # Ajan talimatı şablon alanı içermemeli (örnek çıktı kopyalanıyordu)
        talimat = (SUNUCU.parent / "agents" / "cv-yazari.md").read_text(encoding="utf-8")
        self.assertNotIn('"sablon":', talimat)

    def test_06_paket_ve_imza(self):
        cv, paket = self.cv_ve_paket(self.basvuru)
        self.assertTrue(paket["govde"].rstrip().endswith("+90 555 000 00 00"))
        self.assertEqual(paket["gonderen_hesap"], HESAP)
        self.assertEqual(self.durum(self.basvuru), "incelemede")
        type(self).cv, type(self).paket = cv, paket
        with self.assertRaises(KullaniciHatasi):
            self.A.paket_olustur(self.basvuru, ["gecersiz adres"], "K", "G", [cv["belge_id"]])

    # ------------------------------------------------------------ 4. onay
    def test_07_onay_hook_ve_nonce(self):
        # Hook'suz (modelin uydurduğu) nonce ya da hiç nonce: onay oluşmaz
        for nonce in (None, "uydurma-nonce"):
            with self.assertRaises(KullaniciHatasi):
                self.A.onay_kaydet([self.paket["paket_id"]], nonce)
        # İzin modu uygun değilse hook reddeder
        self.assertEqual(self.hook_onayi([self.paket["paket_id"]], "bypassPermissions")["permissionDecision"], "deny")
        cikti = self.hook_onayi([self.paket["paket_id"]])
        self.assertEqual(cikti["permissionDecision"], "ask")
        self.assertNotEqual(cikti["updatedInput"]["nonce"], "modelin-yazdigi")
        self.assertIn(self.paket["paket_kodu"], cikti["permissionDecisionReason"])
        self.assertIn("ik@acme.example.com", cikti["permissionDecisionReason"])
        # Pencerede gösterilenden farklı paket listesiyle kullanılamaz
        with self.assertRaises(KullaniciHatasi):
            self.A.onay_kaydet([self.paket["paket_id"], 999], cikti["updatedInput"]["nonce"])
        onay = self.A.onay_kaydet(**cikti["updatedInput"])
        type(self).onay = onay["onay_id"]
        self.assertEqual(self.durum(self.basvuru), "onaylandi")
        with self.assertRaises(KullaniciHatasi):  # aynı nonce ikinci kez
            self.A.onay_kaydet(**cikti["updatedInput"])

    def test_08_onaydan_sonra_pdf_degisirse_gonderilmez(self):
        from cv_orkestra.depo import depo
        pdf = Path(self.cv["pdf"])
        asil = pdf.read_bytes()
        pdf.write_bytes(asil + b"%degisti")
        try:
            self.assertEqual(self.gonderim_hooku(self.basvuru, self.onay)["permissionDecision"], "allow")  # hook bayta bakmaz
            with self.assertRaisesRegex(KullaniciHatasi, "değişti"):
                self.A.eposta_gonder(self.basvuru, self.onay)
        finally:
            pdf.write_bytes(asil)
        self.assertEqual(self.durum(self.basvuru), "onaylandi")
        self.assertEqual(depo().db.execute("SELECT count(*) FROM gonderim").fetchone()[0], 0)
        self.assertEqual(self.gonderilenler, [])

    def test_09_hesap_degisirse_gonderilmez(self):
        type(self).hesap = "baska.hesap@gmail.com"
        try:
            with self.assertRaisesRegex(KullaniciHatasi, "farklı"):
                self.A.eposta_gonder(self.basvuru, self.onay)
        finally:
            type(self).hesap = HESAP
        self.assertEqual(self.gonderilenler, [])

    def test_10_basarili_gonderim_ve_tek_kullanim(self):
        sonuc = self.A.eposta_gonder(self.basvuru, self.onay)
        self.assertEqual(sonuc["sonuc"], "basarili")
        self.assertEqual(self.durum(self.basvuru), "gonderildi")
        alanlar = self.gonderilenler[-1]
        self.assertEqual(alanlar["to"], ["ik@acme.example.com"])
        self.assertFalse(alanlar["includeSignature"])
        self.assertEqual(base64.b64decode(alanlar["attachments"][0]["content"]), Path(self.cv["pdf"]).read_bytes())
        self.assertNotIn("HEMEN", json.dumps(alanlar))
        self.assertEqual(self.gonderim_hooku(self.basvuru, self.onay)["permissionDecision"], "deny")
        with self.assertRaises(KullaniciHatasi):
            self.A.eposta_gonder(self.basvuru, self.onay)
        self.assertEqual(len(self.gonderilenler), 1)
        # Başvurulmuş ilan yeniden bulunursa rapora alınmaz
        a = self.A.arastirma_baslat("anlik", {})["arastirma_id"]
        yeniden = self.A.ilanlari_kaydet(a, [{"sirket": "Acme Yazılım", "pozisyon": "Java Stajyeri", "metin": "m",
                                              "url": "https://kariyer.example/ilan/1"}])["ilanlar"][0]
        self.assertEqual(yeniden["kategori"], "gecmiste_basvuruldu")

    # ------------------------------------------------------------ 5. belirsiz sonuç, kesin ret, kurtarma
    def test_10b_basvurulan_sirket_sonraki_aramada_isaretlenir(self):
        # Acme Yazılım / Java Stajyeri / İzmir başvurusu test_10'da gönderildi.
        a = self.A.arastirma_baslat("anlik", {"hedef_pozisyonlar": ["Stajyer"], "konumlar": ["İzmir"]})["arastirma_id"]
        sonuc = self.A.ilanlari_kaydet(a, [
            {"sirket": "Acme Yazılım", "pozisyon": "Java Stajyeri", "sehir": "İzmir", "metin": "Aynı ilan",
             "url": "https://kariyer.example/ilan/1"},  # aynı ilan: rapora girmez
            {"sirket": "ACME Yazılım A.Ş.", "pozisyon": "QA Stajyeri", "sehir": "İzmir", "metin": "Başka pozisyon",
             "url": "https://kariyer.example/ilan/501"},  # aynı şirket, başka pozisyon: girer, notlu
            {"sirket": "Acme Yazılım Ltd. Şti.", "pozisyon": "Java Developer Intern", "sehir": "İzmir",
             "metin": "Farklı yazılmış pozisyon", "url": "https://kariyer.example/ilan/502"},
            {"sirket": "Acme Yazılımcılar", "pozisyon": "Stajyer", "sehir": "İzmir", "metin": "Başka şirket",
             "url": "https://kariyer.example/ilan/503"},  # benzer ama farklı şirket: not yok
        ])["ilanlar"]
        self.assertEqual(sonuc[0]["kategori"], "gecmiste_basvuruldu")
        for s in sonuc[1:3]:
            self.assertEqual(s["kategori"], "oner")
            self.assertTrue(any("başka bir ilan için başvurdun: Java Stajyeri, İzmir" in n for n in s["notlar"]), s)
        self.assertEqual((sonuc[3]["kategori"], sonuc[3]["notlar"]), ("oner", []))
        self.A.arastirma_bitir(a, "# Rapor\n")
        from cv_orkestra.ilanlar import sirket_anahtari
        self.assertEqual(sirket_anahtari("Dimes Gıda Sanayi ve Ticaret A.Ş."), sirket_anahtari("Dimes Gıda"))
        self.assertTrue(sirket_anahtari("A.Ş."))  # yalnızca ekten oluşan ad boşalmaz

    def _ikinci_basvuru(self):
        g = self.A.gosterim_kaydet("arastirma_raporu", [self.ilanlar[1]], 1)["gosterim_id"]
        b = self.A.basvuru_olustur(g, 1, kanal="eposta", basvuru_adresi="ik@beta.example.com")["basvuru_id"]
        _, paket = self.cv_ve_paket(b, "ik@beta.example.com")
        return b, paket

    def test_11_belirsiz_sonuc_yeniden_gonderilmez(self):
        from cv_orkestra import gmail
        b, paket = self._ikinci_basvuru()
        onay = self.onayla([paket["paket_id"]])["onay_id"]
        type(self).tasiyici_sonucu = gmail.BelirsizSonuc("zaman aşımı")
        try:
            sonuc = self.A.eposta_gonder(b, onay)
        finally:
            type(self).tasiyici_sonucu = None
        self.assertEqual((sonuc["sonuc"], self.durum(b)), ("belirsiz", "sonuc_belirsiz"))
        sayi = len(self.gonderilenler)
        with self.assertRaises(KullaniciHatasi):
            self.A.eposta_gonder(b, onay)
        with self.assertRaises(KullaniciHatasi):
            self.A.durum_degistir(b, "iptal")  # belirsizken durum elle değiştirilemez
        self.assertEqual(len(self.gonderilenler), sayi)
        gid = self.A.bekleyenler()["sonucu_belirsiz_gonderimler"][0]["gonderim_id"]
        self.A.belirsiz_sonucu_coz(gid, "gitmedi")
        self.assertEqual(self.durum(b), "incelemede")
        with self.assertRaises(KullaniciHatasi):  # eski onay yeniden kullanılamaz
            self.A.eposta_gonder(b, onay)
        type(self).tasiyici_sonucu = gmail.KesinRet("geçersiz alıcı")
        try:
            onay2 = self.onayla([paket["paket_id"]])["onay_id"]
            self.assertEqual(self.A.eposta_gonder(b, onay2)["sonuc"], "reddedildi")
        finally:
            type(self).tasiyici_sonucu = None
        self.assertEqual(self.durum(b), "gonderim_hatasi")
        type(self).ikinci = b

    def test_12_acilista_yarim_kalan_deneme_belirsiz_olur(self):
        from cv_orkestra import depo as depo_mod
        b = self.ikinci
        # Gönderim hatasından sonra yeni paket + onay, ardından "süreç çöktü" benzetimi
        cv = depo_mod.depo().db.execute("SELECT id FROM belge WHERE basvuru_id=? AND tur='cv' AND guncel=1", (b,)).fetchone()[0]
        paket = self.A.paket_olustur(b, ["ik@beta.example.com"], "Konu", "Gövde", [cv])
        onay = self.onayla([paket["paket_id"]])["onay_id"]
        with depo_mod.depo().islem() as db:
            db.execute("UPDATE basvuru SET durum='gonderiliyor' WHERE id=?", (b,))
            db.execute("INSERT INTO gonderim(basvuru_id, paket_id, onay_id, baslangic) VALUES (?,?,?,datetime())",
                       (b, paket["paket_id"], onay))
        # C34 (B6): ikinci bir Claude penceresinin sunucusu açılıyor; başka süreçte o anda süren gönderim bozulmamalı
        depo_mod.depo_ayarla(None)
        self.assertEqual(self.durum(b), "gonderiliyor")
        self.assertEqual(self.A.bekleyenler()["sonucu_belirsiz_gonderimler"], [])
        # Bundan sonra deneme eşikten eski sayılır (kaydın başlangıç saati tetikleyiciyle korunuyor)
        with mock.patch.object(depo_mod, "YARIM_GONDERIM_ESIGI", timedelta(0)):
            # Planlı çalışma başka süreçlerin gönderimine hiç dokunmaz
            with mock.patch.dict(os.environ, {"CV_ORKESTRA_MOD": "planli"}):
                depo_mod.depo_ayarla(None)
                self.assertEqual(self.durum(b), "gonderiliyor")
            # Kurtarma hata verse bile sunucu çalışmaya devam eder (bayrak önce konur)
            with mock.patch.object(depo_mod, "yarim_kalan_gonderimleri_kurtar", side_effect=RuntimeError("bozuk")):
                depo_mod.depo_ayarla(None)
                self.assertEqual(self.durum(b), "gonderiliyor")
                self.assertGreater(self.A.profil_oku()["profil_surumu"], 0)
            # Eşikten eski deneme yeniden açılışta belirsiz olur
            depo_mod.depo_ayarla(None)  # sunucu yeniden açılıyor
            self.assertEqual(self.durum(b), "sonuc_belirsiz")

    def test_12b_cokmus_surecin_gonderimi_bekleyenlerde_yakalanir(self):
        from cv_orkestra import depo as depo_mod
        g = self.A.bekleyenler()["sonucu_belirsiz_gonderimler"][0]
        self.A.belirsiz_sonucu_coz(g["gonderim_id"], "gitmedi")
        b = self.ikinci
        cv = depo_mod.depo().db.execute("SELECT id FROM belge WHERE basvuru_id=? AND tur='cv' AND guncel=1", (b,)).fetchone()[0]
        paket = self.A.paket_olustur(b, ["ik@beta.example.com"], "Konu", "Gövde", [cv])
        onay = self.onayla([paket["paket_id"]])["onay_id"]
        with depo_mod.depo().islem() as db:
            db.execute("UPDATE basvuru SET durum='gonderiliyor' WHERE id=?", (b,))
            db.execute("INSERT INTO gonderim(basvuru_id, paket_id, onay_id, baslangic) VALUES (?,?,?,datetime())",
                       (b, paket["paket_id"], onay))
        depo_mod.depo_ayarla(None)  # süreç çöktü, hemen yeniden açıldı: kayıt henüz genç
        self.assertEqual(self.durum(b), "gonderiliyor")
        self.assertEqual(self.A.bekleyenler()["sonucu_belirsiz_gonderimler"], [])
        with mock.patch.object(depo_mod, "YARIM_GONDERIM_ESIGI", timedelta(0)):  # zaman geçti; sunucu yeniden açılmadı
            self.assertEqual(len(self.A.bekleyenler()["sonucu_belirsiz_gonderimler"]), 1)
        self.assertEqual(self.durum(b), "sonuc_belirsiz")

    # ------------------------------------------------------------ 6. bağlantı yok
    def test_13_gmail_bagli_degilse_elle_gonderim(self):
        g = self.A.gosterim_kaydet("arastirma_raporu", [self.ilanlar[0]], 1)["gosterim_id"]  # noqa: F841
        a = self.A.arastirma_baslat("manuel", {})["arastirma_id"]
        yeni = self.A.ilanlari_kaydet(a, [{"sirket": "Delta", "pozisyon": "Stajyer", "metin": "m", "basvuru_kanali": "eposta"}])
        g = self.A.gosterim_kaydet("arastirma_raporu", [yeni["ilanlar"][0]["ilan_id"]], a)["gosterim_id"]
        b = self.A.basvuru_olustur(g, 1)["basvuru_id"]
        _, paket = self.cv_ve_paket(b, "ik@delta.example.com")
        onay = self.onayla([paket["paket_id"]])["onay_id"]
        type(self).hesap = None
        try:
            sonuc = self.A.eposta_gonder(b, onay)
        finally:
            type(self).hesap = HESAP
        self.assertFalse(sonuc["gonderildi"])
        klasor = Path(sonuc["elle_gonderim_klasoru"])
        self.assertTrue((klasor / "eposta.txt").exists() and list(klasor.glob("*.pdf")))
        self.assertEqual(sonuc["basvuru_durumu"], "elle_basvurulacak")  # gönderilmiş sayılmaz
        self.assertEqual(self.durum(b), "elle_basvurulacak")
        # C33: onay tüketildi; bağlantı dönünce aynı onayla ikinci kez gönderilemez
        once = len(self.gonderilenler)
        with self.assertRaisesRegex(KullaniciHatasi, "elle_basvurulacak"):
            self.A.eposta_gonder(b, onay)
        self.assertEqual(len(self.gonderilenler), once)
        self.A.durum_degistir(b, "basvuruldu", "kullanıcı elle gönderdi")
        self.assertEqual(self.durum(b), "basvuruldu")

    # ------------------------------------------------------------ 6b. eşzamanlılık (SDK araçları iş parçacığında çalıştırır)
    def test_13b_eszamanli_gonderim_tek_dis_cagri(self):
        import threading
        import time
        from cv_orkestra import gmail
        a = self.A.arastirma_baslat("manuel", {})["arastirma_id"]
        yeni = self.A.ilanlari_kaydet(a, [{"sirket": "Epsilon", "pozisyon": "Stajyer", "metin": "m", "basvuru_kanali": "eposta"}])
        g = self.A.gosterim_kaydet("arastirma_raporu", [yeni["ilanlar"][0]["ilan_id"]], a)["gosterim_id"]
        b = self.A.basvuru_olustur(g, 1)["basvuru_id"]
        cv, paket = self.cv_ve_paket(b, "ik@epsilon.example.com")
        # KT1: başka başvurunun belgesi bu başvurunun paketine eklenemez
        with self.assertRaises(KullaniciHatasi):
            self.A.paket_olustur(b, ["ik@epsilon.example.com"], "K", "G", [cv["belge_id"], self.cv["belge_id"]])
        onay = self.onayla([paket["paket_id"]])["onay_id"]
        cagrilar, sonuclar, engel = [], [], threading.Barrier(4)

        def yavas_tasiyici(alanlar):
            cagrilar.append(alanlar)
            time.sleep(0.5)
            return {"id": "msg-e", "threadId": "t-e"}

        beklenmeyen = []

        def gonder():
            engel.wait()
            try:
                sonuclar.append(self.A.eposta_gonder(b, onay)["sonuc"])
            except KullaniciHatasi as h:
                sonuclar.append(f"red: {h}")
            except Exception as h:  # noqa: BLE001 — iş parçacığındaki hata teste taşınır
                beklenmeyen.append(repr(h))

        def oku():
            engel.wait()
            try:
                for _ in range(60):
                    self.A.bekleyenler()
                    self.A.ilan_listele()
            except Exception as h:  # noqa: BLE001
                beklenmeyen.append(repr(h))

        with mock.patch.object(gmail, "TASIYICI", yavas_tasiyici):
            isler = [threading.Thread(target=gonder) for _ in range(2)] + [threading.Thread(target=oku) for _ in range(2)]
            for t in isler:
                t.start()
            for t in isler:
                t.join(30)
        self.assertEqual(beklenmeyen, [])
        self.assertEqual(len(cagrilar), 1, sonuclar)
        self.assertEqual(sorted(s.split(":")[0] for s in sonuclar), ["basarili", "red"], sonuclar)
        self.assertEqual(self.durum(b), "gonderildi")

    # ------------------------------------------------------------ 6c. Google gönderim onayı (C37)
    def _google_onayli_basvuru(self, sirket):
        a = self.A.arastirma_baslat("manuel", {})["arastirma_id"]
        yeni = self.A.ilanlari_kaydet(a, [{"sirket": sirket, "pozisyon": "Stajyer", "metin": "m", "basvuru_kanali": "eposta"}])
        g = self.A.gosterim_kaydet("arastirma_raporu", [yeni["ilanlar"][0]["ilan_id"]], a)["gosterim_id"]
        b = self.A.basvuru_olustur(g, 1)["basvuru_id"]
        _, paket = self.cv_ve_paket(b, f"ik@{sirket.lower()}.example.com")
        return b, self.onayla([paket["paket_id"]])["onay_id"]

    def _google_benzeri(self, cagrilar):
        from cv_orkestra import gmail
        sema = {"type": "object", "properties": {"approval_choice": {
            "type": "string", "enum": ["ALLOW_ONCE", "ALLOW_AUDIENCE_ALWAYS", "ALLOW_TOOL_ALWAYS", "DENY_ONCE"]}}}

        def tasiyici(alanlar):
            def cagir(yanitlar, durum):
                cagrilar.append((yanitlar, durum))
                if yanitlar is None:
                    return {"tur": "onay", "durum": "G-1",
                            "istekler": {"approval_choice": {"mesaj": f"To: {alanlar['to'][0]}", "sema": sema}}}
                return {"tur": "tamam", "yanit": {"id": "msg-g", "threadId": "t-g", "viewUrl": None}}
            return gmail.onayli_gonder(cagir)
        return tasiyici

    def _mcp_ile_gonder(self, b, onay, cevap):
        """Gerçek MCP sunucusu (süreç içi) + SDK istemcisi: Claude Code gibi formu gösterip yanıtlar."""
        import asyncio
        from mcp import Client, types
        from cv_orkestra import sunucu
        sorulan = []

        async def form(baglam, params):
            sorulan.append(params)
            return types.ElicitResult(action="accept", content={"approval_choice": cevap}) if cevap else \
                types.ElicitResult(action="decline")

        async def calistir():
            async with Client(sunucu.olustur("etkilesimli"), elicitation_callback=form) as c:
                return await c.call_tool("eposta_gonder", {"basvuru_id": b, "onay_id": onay})
        return asyncio.run(calistir()), sorulan

    def test_13d_google_onayi_mcp_uzerinden_sorulur(self):
        from cv_orkestra import gmail
        cagrilar = []
        b, onay = self._google_onayli_basvuru("Eta")
        with mock.patch.object(gmail, "TASIYICI", self._google_benzeri(cagrilar)):
            sonuc, sorulan = self._mcp_ile_gonder(b, onay, "ALLOW_ONCE")
        self.assertFalse(sonuc.is_error, sonuc.content)
        self.assertEqual(json.loads(sonuc.content[0].text)["sonuc"], "basarili")
        self.assertEqual(self.durum(b), "gonderildi")
        self.assertEqual(len(sorulan), 1)
        sema = sorulan[0].requested_schema
        self.assertEqual(sema["properties"]["approval_choice"]["enum"], ["ALLOW_ONCE", "DENY_ONCE"])
        self.assertIn("ik@eta.example.com", sorulan[0].message)
        self.assertEqual(cagrilar, [(None, None), ({"approval_choice": {"action": "accept",
                                                                        "content": {"approval_choice": "ALLOW_ONCE"}}}, "G-1")])

        # Kullanıcı reddeder: Google'a ikinci çağrı yok, gönderilmedi; onay tükenir
        cagrilar.clear()
        b2, onay2 = self._google_onayli_basvuru("Theta")
        with mock.patch.object(gmail, "TASIYICI", self._google_benzeri(cagrilar)):
            sonuc, _ = self._mcp_ile_gonder(b2, onay2, None)
        self.assertEqual(json.loads(sonuc.content[0].text)["sonuc"], "reddedildi", sonuc.content)
        self.assertEqual(len(cagrilar), 1)
        self.assertEqual(self.durum(b2), "gonderim_hatasi")
        self.assertEqual(self.gonderim_hooku(b2, onay2)["permissionDecision"], "deny")

    def test_13e_yanitsiz_google_onayi_gonderilmedi_olur(self):
        from cv_orkestra import depo as depo_mod, gmail, gonderim
        cagrilar = []
        b, onay = self._google_onayli_basvuru("Iota")
        with mock.patch.object(gmail, "TASIYICI", self._google_benzeri(cagrilar)), gmail.onay_sorucusu(None, ertele=True):
            r = gonderim.eposta_gonder(depo_mod.depo(), b, onay)
        self.assertTrue(r["onay_gerekli"])
        self.assertEqual(self.durum(b), "gonderiliyor")
        # İstemcinin yanıtla yeniden çağrısı hook'tan geçer; aynı onayla yeni bir deneme açılamaz
        self.assertEqual(self.gonderim_hooku(b, onay)["permissionDecision"], "allow")
        with self.assertRaises(KullaniciHatasi):
            self.A.eposta_gonder(b, onay)
        # Kullanıcı yanıt vermedi, süre doldu: belirsiz değil, gönderilmedi
        with mock.patch.object(depo_mod, "YARIM_GONDERIM_ESIGI", timedelta(0)):
            belirsiz = self.A.bekleyenler()["sonucu_belirsiz_gonderimler"]
        self.assertNotIn(b, [x["basvuru_id"] for x in belirsiz])
        self.assertEqual(self.durum(b), "gonderim_hatasi")
        self.assertEqual(len(cagrilar), 1)
        # Süresi dolan tur sürdürülemez
        with self.assertRaises(KullaniciHatasi):
            gonderim.eposta_gonder(depo_mod.depo(), b, onay, devam={"yanitlar": {"x": {}}, "google_durum": "G-1"})
        from cv_orkestra import hooklar
        self.assertEqual(hooklar.GOOGLE_ONAYI_BEKLENIYOR, depo_mod.GOOGLE_ONAYI_BEKLENIYOR)

    def test_13c_bagli_degil_penceresi_ve_on_dakika(self):
        from datetime import datetime, timedelta
        from cv_orkestra import gonderim
        a = self.A.arastirma_baslat("manuel", {})["arastirma_id"]
        yeni = self.A.ilanlari_kaydet(a, [{"sirket": "Zeta", "pozisyon": "Stajyer", "metin": "m", "basvuru_kanali": "eposta"}])
        g = self.A.gosterim_kaydet("arastirma_raporu", [yeni["ilanlar"][0]["ilan_id"]], a)["gosterim_id"]
        b = self.A.basvuru_olustur(g, 1)["basvuru_id"]
        type(self).hesap = None
        try:
            _, paket = self.cv_ve_paket(b, "ik@zeta.example.com")
        finally:
            type(self).hesap = HESAP
        self.assertEqual(paket["gonderen_hesap"], "bagli-degil")
        # Pencere, Gmail bağlı değilken gönderim olmayacağını açıkça söyler (03 §6, C16 bulgu 1)
        cikti = self.hook_onayi([paket["paket_id"]])
        metin = cikti["permissionDecisionReason"]
        self.assertIn("e-posta GÖNDERİLMEYECEK", metin)
        self.assertNotIn("GÖNDERİLECEK", metin)
        self.assertIn("Gönderen: Gmail bağlı değil", metin)
        self.assertIn("10 dakika", metin)

        def kaydir(sn):
            zaman = (datetime.now().astimezone() + timedelta(seconds=sn)).isoformat(timespec="seconds")
            return mock.patch.object(gonderim, "simdi", lambda: zaman)

        with kaydir(601), self.assertRaisesRegex(KullaniciHatasi, "süresi dolmuş"):
            self.A.onay_kaydet(**cikti["updatedInput"])
        cikti = self.hook_onayi([paket["paket_id"]])
        with kaydir(590):
            onay = self.A.onay_kaydet(**cikti["updatedInput"])["onay_id"]
        # Gmail sonradan bağlansa da "bağlı değil" paketi Gmail'e gitmez
        sayi = len(self.gonderilenler)
        with self.assertRaisesRegex(KullaniciHatasi, "farklı"):
            self.A.eposta_gonder(b, onay)
        self.assertEqual(len(self.gonderilenler), sayi)
        self.assertEqual(self.durum(b), "onaylandi")

    # ------------------------------------------------------------ 6c. C33: oturumlar arası, çıkmaz, paralel denetim
    def _yeni_basvuru(self, sirket: str) -> int:
        a = self.A.arastirma_baslat("manuel", {})["arastirma_id"]
        yeni = self.A.ilanlari_kaydet(a, [{"sirket": sirket, "pozisyon": "Stajyer", "metin": "m", "basvuru_kanali": "eposta"}])
        g = self.A.gosterim_kaydet("arastirma_raporu", [yeni["ilanlar"][0]["ilan_id"]], a)["gosterim_id"]
        return self.A.basvuru_olustur(g, 1)["basvuru_id"]

    def test_13d_bagli_degilken_onaylanan_paket_yeniden_kurulur(self):
        # C33: Gmail bağlanmadan hazırlanıp onaylanan başvuru, Gmail bağlanınca 'onaylandi'da takılıyordu
        b = self._yeni_basvuru("Epsilon")
        type(self).hesap = None
        try:
            cv, paket = self.cv_ve_paket(b, "ik@epsilon.example.com")
            eski_onay = self.onayla([paket["paket_id"]])["onay_id"]
        finally:
            type(self).hesap = HESAP
        self.assertEqual(self.durum(b), "onaylandi")
        with self.assertRaisesRegex(KullaniciHatasi, "paket_olustur ile yeniden"):
            self.A.eposta_gonder(b, eski_onay)
        # yeni oturumda paket bekleyenler ve gecmis'ten bulunur
        p = {x["basvuru_id"]: x for x in self.A.bekleyenler()["bekleyenler"]}[b]["paket"]
        self.assertEqual((p["paket_id"], p["belge_kimlikleri"], p["kime"]),
                         (paket["paket_id"], [cv["belge_id"]], ["ik@epsilon.example.com"]))
        gecmis = {x["id"]: x for x in self.A.gecmis()["basvurular"]}[b]
        self.assertEqual(gecmis["gecerli_paket"]["paket_kodu"], paket["paket_kodu"])
        yeni = self.A.paket_olustur(b, p["kime"], p["konu"], p["govde"], p["belge_kimlikleri"])
        self.assertEqual(self.durum(b), "incelemede")
        self.assertEqual(yeni["govde"], paket["govde"])
        self.assertEqual(yeni["gonderen_hesap"], HESAP)
        with self.assertRaises(KullaniciHatasi):  # eski onay yeni pakete geçmez
            self.A.eposta_gonder(b, eski_onay)
        onay = self.onayla([yeni["paket_id"]])["onay_id"]
        once = len(self.gonderilenler)
        self.assertEqual(self.A.eposta_gonder(b, onay)["sonuc"], "basarili")
        self.assertEqual(len(self.gonderilenler), once + 1)

    def test_13e0_basvuru_kanali_es_anlamlilari(self):
        # C55 (canlı deneme #9): Baykar ilanı basvuru_kanali "site" ile geldi ve atlandı; ileti gelen değeri söylemiyordu
        from cv_orkestra.depo import depo
        a = self.A.arastirma_baslat("anlik", {})["arastirma_id"]
        s = self.A.ilanlari_kaydet(a, [
            {"sirket": "Nu", "pozisyon": "Stajyer", "metin": "m", "url": "https://nu.example.com/1", "basvuru_kanali": "site"},
            {"sirket": "Xi", "pozisyon": "Stajyer", "metin": "m", "url": "https://xi.example.com/1",
             "basvuru_kanali": "Kariyer Sayfası"},
            {"sirket": "Omikron", "pozisyon": "Stajyer", "metin": "m", "url": "https://o.example.com/1",
             "basvuru_kanali": "E-mail"},
            {"sirket": "Pi", "pozisyon": "Stajyer", "metin": "m", "url": "https://pi.example.com/1",
             "basvuru_kanali": "faks"},
            {"sirket": "Rho", "pozisyon": "Stajyer", "metin": "m", "url": "https://rho.example.com/1", "dil": "de"},
        ])
        kanallar = {r[0]: r[1] for r in depo().db.execute(
            "SELECT sirket, basvuru_kanali FROM ilan WHERE sirket IN ('Nu','Xi','Omikron')")}
        self.assertEqual(kanallar, {"Nu": "form", "Xi": "form", "Omikron": "eposta"})
        nedenler = {x["sirket"]: x["neden"] for x in s["atlananlar"]}
        self.assertEqual(set(nedenler), {"Pi", "Rho"})
        self.assertIn("'faks' geçersiz", nedenler["Pi"])
        self.assertIn("eposta | linkedin | form | bilinmiyor", nedenler["Pi"])
        self.assertIn("'de' geçersiz", nedenler["Rho"])
        self.A.arastirma_bitir(a, "# Rapor")

    def test_13e_ilan_ayrintisi_ve_rapor_ilanlari(self):
        # C33: yeni oturumda ya da planlı rapordan sonra ilan metni ve numaralı liste araçla alınamıyordu;
        # açılamayan tek ilan bütün partiyi düşürüyordu
        from cv_orkestra.depo import depo
        a = self.A.arastirma_baslat("anlik", {"hedef_pozisyonlar": ["Stajyer"]})["arastirma_id"]
        s = self.A.ilanlari_kaydet(a, [
            {"sirket": "Zeta", "pozisyon": "Backend Stajyeri", "metin": "Zeta ilan metni", "url": "https://zeta.example.com/i/1",
             "basvuru_adresi": "ik@zeta.example.com", "istenen_belgeler": ["cv", "on_yazi"]},
            {"sirket": "Eta", "pozisyon": "Stajyer", "metin": "", "erisilemedi": True, "url": "https://eta.example.com/i/2"},
            {"sirket": "Teta", "pozisyon": "Stajyer", "metin": "Teta metni", "url": "https://teta.example.com/i/3"},
        ])
        self.assertEqual([x["sirket"] for x in s["ilanlar"]], ["Zeta", "Teta"])
        self.assertEqual([(x["sira"], x["sirket"]) for x in s["atlananlar"]], [(2, "Eta")])
        self.assertIn("erisilemedi", s["atlananlar"][0]["neden"])
        zeta, teta = (x["ilan_id"] for x in s["ilanlar"])
        self.A.degerlendirme_kaydet(teta, {"uyum_puani": 55, "oncelik": "orta", "gerekce": "kısmen"})
        self.A.degerlendirme_kaydet(zeta, {"uyum_puani": 80, "oncelik": "yuksek", "gerekce": "uygun"})
        self.A.arastirma_bitir(a, "# Rapor")
        a2 = self.A.arastirma_baslat("anlik", {})["arastirma_id"]
        with self.assertRaisesRegex(KullaniciHatasi, "Hiçbir ilan kaydedilmedi: 1. ilan: sayfa açılamadı"):
            self.A.ilanlari_kaydet(a2, [{"sirket": "Eta", "pozisyon": "Stajyer", "metin": "", "erisilemedi": True}])
        depo().db.execute("UPDATE arastirma SET goruldu=0 WHERE id=?", (a,))  # planlı rapor gibi
        rapor = {r["arastirma_id"]: r for r in self.A.okunmamis_raporlar()["raporlar"]}[a]
        self.assertEqual([(x["ilan_id"], x["uyum_puani"]) for x in rapor["ilanlar"]], [(zeta, 80), (teta, 55)])
        ayrinti = self.A.ilan_getir(zeta)
        self.assertEqual(ayrinti["ilan"]["metin"], "Zeta ilan metni")
        self.assertEqual(ayrinti["ilan"]["basvuru_adresi"], "ik@zeta.example.com")
        self.assertEqual(ayrinti["ilan"]["istenen_belgeler"], ["cv", "on_yazi"])
        self.assertEqual(ayrinti["son_degerlendirme"]["oncelik"], "yuksek")
        self.assertIsNone(ayrinti["basvuru"])

    def test_13f_paralel_denetim_kritik_kaybolmaz(self):
        # C33: iki denetçinin sonucu aynı anda kaydedilince biri diğerini eziyordu; kritik bulgu kayboluyordu
        import threading
        import time
        from cv_orkestra import belgeler
        from cv_orkestra.depo import depo
        b = self._yeni_basvuru("Iota")
        cv = self.A.cv_olustur(b, ornek("ornek-icerik.json"), "sade")
        gercek = belgeler.json_oku

        def yavas(*a, **k):
            sonuc = gercek(*a, **k)
            time.sleep(0.3)
            return sonuc

        hatalar: list[Exception] = []

        def kaydet(kaynak, sorunlar):
            try:
                self.A.denetim_kaydet(cv["belge_id"], kaynak, sorunlar)
            except Exception as e:  # noqa: BLE001
                hatalar.append(e)

        with mock.patch.object(belgeler, "json_oku", yavas):
            isler = [threading.Thread(target=kaydet, args=("icerik", [{"onem": "kritik", "neden": "uydurma sertifika"}])),
                     threading.Thread(target=kaydet, args=("pdf", []))]
            for t in isler:
                t.start()
            for t in isler:
                t.join()
        self.assertEqual(hatalar, [])
        kritik = depo().db.execute("SELECT kritik_sorun FROM belge WHERE id=?", (cv["belge_id"],)).fetchone()[0]
        self.assertEqual(kritik, 1)
        with self.assertRaisesRegex(KullaniciHatasi, "kritik"):
            self.A.paket_olustur(b, ["ik@iota.example.com"], "Konu", "Gövde", [cv["belge_id"]])

    def test_13g_kanal_degistir_kaydi_silmez(self):
        # C44: canlı denemede form → e-posta geçişi için kayıt silinip CV'ler yeniden derlendi
        from cv_orkestra.depo import depo
        a = self.A.arastirma_baslat("manuel", {})["arastirma_id"]
        yeni = self.A.ilanlari_kaydet(a, [{"sirket": "Eta", "pozisyon": "Stajyer", "metin": "m", "basvuru_kanali": "form"}])
        g = self.A.gosterim_kaydet("arastirma_raporu", [yeni["ilanlar"][0]["ilan_id"]], a)["gosterim_id"]
        b = self.A.basvuru_olustur(g, 1)["basvuru_id"]
        cv = self.A.cv_olustur(b, ornek("ornek-icerik.json"), "sade")
        with self.assertRaisesRegex(KullaniciHatasi, "kanalı e-posta değil"):
            self.A.paket_olustur(b, ["ik@eta.example.com"], "Konu", "Gövde", [cv["belge_id"]])
        with self.assertRaises(KullaniciHatasi):
            self.A.kanal_degistir(b, "faks")
        with self.assertRaises(KullaniciHatasi):
            self.A.kanal_degistir(b, "eposta", "gecersiz adres")
        k = self.A.kanal_degistir(b, "eposta", "ik@eta.example.com")
        self.assertEqual((k["eski_kanal"], k["kanal"], k["basvuru_adresi"]), ("form", "eposta", "ik@eta.example.com"))
        self.assertTrue(Path(cv["pdf"]).exists(), "CV sürümleri korunur")
        self.assertEqual(depo().db.execute("SELECT count(*) FROM belge WHERE basvuru_id=?", (b,)).fetchone()[0], 1)
        _, paket = self.cv_ve_paket(b, "ik@eta.example.com")
        self.assertEqual(self.durum(b), "incelemede")
        # e-postadan geri dönünce paket (ve onayı) geçersiz olur, başvuru hazırlığa döner
        k = self.A.kanal_degistir(b, "form")
        self.assertEqual(k["durum"], "hazirlaniyor")
        self.assertEqual(depo().db.execute("SELECT count(*) FROM gonderim_paketi WHERE basvuru_id=? AND gecerli=1",
                                           (b,)).fetchone()[0], 0)
        self.assertTrue(self.A.kanal_degistir(b, "form")["degisiklik_yok"])
        gecmis = [r[0] for r in depo().db.execute("SELECT neden FROM durum_gecmisi WHERE basvuru_id=?", (b,))]
        self.assertIn("kanal: form → eposta", gecmis)
        self.assertIn("kanal: eposta → form", gecmis)
        self.A.durum_degistir(b, "basvuruldu")
        with self.assertRaisesRegex(KullaniciHatasi, "kanalı değiştirilemez"):
            self.A.kanal_degistir(b, "eposta", "ik@eta.example.com")

    def test_13h_bos_imza_profilden_olusturulur(self):
        # C44: imza boşken e-posta adsız çıktı. C62 (kullanıcı kararı): imza sorulmaz; paket_olustur profildeki ad soyad
        # ve telefondan oluşturur, paket kurulunca tercihe kaydeder ve yanıtta söyler.
        a = self.A.arastirma_baslat("manuel", {})["arastirma_id"]
        yeni = self.A.ilanlari_kaydet(a, [{"sirket": "Teta", "pozisyon": "Stajyer", "metin": "m", "basvuru_kanali": "eposta"}])
        g = self.A.gosterim_kaydet("arastirma_raporu", [yeni["ilanlar"][0]["ilan_id"]], a)["gosterim_id"]
        b = self.A.basvuru_olustur(g, 1)["basvuru_id"]
        imza = "Deniz Yılmaz Çağlar\n+90 555 000 00 00"  # test_01'de kaydedildi
        kisi = self.A.profil_oku()["profil"]["kisisel"]
        beklenen = kisi["ad_soyad"] + ("\n" + kisi["telefon"] if kisi.get("telefon") else "")
        self.A.tercihler_kaydet({"belge": {"eposta_imzasi": "  "}})
        try:
            _, paket = self.cv_ve_paket(b, "ik@teta.example.com")
            self.assertEqual(paket["imza_profilden_olusturuldu"], beklenen)
            self.assertTrue(paket["govde"].rstrip().endswith(beklenen), paket["govde"])
            self.assertNotIn("@", beklenen)
            self.assertEqual(self.A.tercihler_oku()["belge"]["eposta_imzasi"], beklenen)
            self.assertIn("imza", paket["not"])
            _, ikinci = self.cv_ve_paket(b, "ik@teta.example.com")  # kayıtlı imza artık kullanılır
            self.assertIsNone(ikinci["imza_profilden_olusturuldu"])
        finally:
            self.A.tercihler_kaydet({"belge": {"eposta_imzasi": imza}})
        from cv_orkestra.gonderim import profilden_imza
        self.assertEqual(profilden_imza({"kisisel": {"telefon": "+90 555"}}), "", "ad soyad yoksa imza oluşturulmaz")
        self.assertEqual(profilden_imza({"kisisel": {"ad_soyad": " Ada Can ", "eposta": "a@b.c"}}), "Ada Can")
        komut = (SUNUCU.parent / "commands" / "cv-hazirla.md").read_text(encoding="utf-8")
        self.assertIn("`imza_profilden_olusturuldu`", komut)
        self.assertNotIn("imzayı kullanıcıya sormadan kaydetme", komut)
        self.assertIn("`kanal_degistir(basvuru_id, kanal, basvuru_adresi)`", komut)

    # ------------------------------------------------------------ 7. şablon, planlama, veri
    def deneme_hooku(self, basvuru_id, alici, mod="default"):
        from cv_orkestra import hooklar
        return hooklar.deneme_hook({"tool_name": "mcp__plugin_cv-orkestra_cv-orkestra__deneme_gonder",
                                    "tool_input": {"basvuru_id": basvuru_id, "alici": alici,
                                                   "pencere_ozeti": "modelin-yazdigi"},
                                    "permission_mode": mod})["hookSpecificOutput"]

    def test_13i_deneme_gonderimi_basvuruyu_degistirmez(self):
        # C51 (canlı deneme #13): kendine deneme atmak için kanal e-postaya çevrilmiş, başvuru "gönderildi" olmuştu
        from cv_orkestra.depo import depo
        db = depo().db
        a = self.A.arastirma_baslat("manuel", {})["arastirma_id"]
        yeni = self.A.ilanlari_kaydet(a, [{"sirket": "Kappa", "pozisyon": "Stajyer", "metin": "m", "basvuru_kanali": "form"}])
        g = self.A.gosterim_kaydet("arastirma_raporu", [yeni["ilanlar"][0]["ilan_id"]], a)["gosterim_id"]
        b = self.A.basvuru_olustur(g, 1)["basvuru_id"]
        alici = "deneme.kutum@example.org"
        self.assertEqual(self.deneme_hooku(b, alici)["permissionDecision"], "deny")  # CV yok
        cv = self.A.cv_olustur(b, ornek("ornek-icerik.json"), "sade")
        for mod in ("bypassPermissions", "plan", "dontAsk"):
            self.assertEqual(self.deneme_hooku(b, alici, mod)["permissionDecision"], "deny", mod)
        self.assertEqual(self.deneme_hooku(b, "gecersiz adres")["permissionDecision"], "deny")
        cikti = self.deneme_hooku(b, alici)
        self.assertEqual(cikti["permissionDecision"], "ask")
        pencere = cikti["permissionDecisionReason"]
        for parca in ("DENEME", alici, "Kappa", "durumu ve kanalı değişmez"):
            self.assertIn(parca, pencere)
        self.assertNotEqual(cikti["updatedInput"]["pencere_ozeti"], "modelin-yazdigi")
        # Pencere açılmadan (özet yok ya da modelin yazdığı) gönderilmez
        for ozet in (None, "modelin-yazdigi"):
            with self.assertRaisesRegex(KullaniciHatasi, "izin penceresi"):
                self.A.deneme_gonder(b, alici, ozet)
        oncesi_gonderim = db.execute("SELECT count(*) FROM gonderim").fetchone()[0]
        oncesi = len(self.gonderilenler)
        sonuc = self.A.deneme_gonder(**cikti["updatedInput"])
        self.assertEqual((sonuc["sonuc"], sonuc["deneme"], sonuc["basvuru_durumu"]), ("basarili", True, "hazirlaniyor"))
        self.assertEqual(len(self.gonderilenler), oncesi + 1)
        alanlar = self.gonderilenler[-1]
        self.assertEqual(alanlar["to"], [alici])
        self.assertTrue(alanlar["subject"].startswith("[DENEME] "))
        self.assertIn("Başvuru gönderilmedi", alanlar["body"])
        self.assertEqual(base64.b64decode(alanlar["attachments"][0]["content"]), Path(cv["pdf"]).read_bytes())
        b_satir = db.execute("SELECT durum, kanal, basvuru_tarihi FROM basvuru WHERE id=?", (b,)).fetchone()
        self.assertEqual(tuple(b_satir), ("hazirlaniyor", "form", None))
        self.assertEqual(db.execute("SELECT count(*) FROM gonderim").fetchone()[0], oncesi_gonderim)
        self.assertTrue(any("deneme gönderimi" in (r[0] or "") for r in
                            db.execute("SELECT neden FROM durum_gecmisi WHERE basvuru_id=?", (b,))))
        # C67 (C64 canlı deneme #14): geçmiş tablosu denemeyi gösterebilsin; alıcı adresi geçmişte verilmez
        kayit = {x["id"]: x for x in self.A.gecmis()["basvurular"]}[b]
        self.assertEqual([x["sonuc"] for x in kayit["deneme_gonderimleri"]], ["basarili"])
        self.assertNotIn(alici, json.dumps(kayit["deneme_gonderimleri"], ensure_ascii=False))
        # Pencereden sonra içerik değişirse (yeni CV) eski pencereyle gönderilmez
        cikti = self.deneme_hooku(b, alici)
        self.A.cv_olustur(b, ornek("ornek-icerik.json"), "sade")
        with self.assertRaisesRegex(KullaniciHatasi, "değişti"):
            self.A.deneme_gonder(**cikti["updatedInput"])

        # E-posta paketi olan başvuru: paketin konusu ve gövdesi denenir; paket ve durum yerinde kalır
        b2 = self._yeni_basvuru("Lambda")
        _, paket = self.cv_ve_paket(b2, "ik@lambda.example.com")
        cikti = self.deneme_hooku(b2, alici)
        self.assertIn("[DENEME] Java Stajyeri başvurusu", cikti["permissionDecisionReason"])
        self.assertNotIn("ik@lambda.example.com", cikti["permissionDecisionReason"])
        self.A.deneme_gonder(**cikti["updatedInput"])
        alanlar = self.gonderilenler[-1]
        self.assertEqual(alanlar["to"], [alici])
        self.assertIn("CV'm ektedir", alanlar["body"])
        self.assertEqual(self.durum(b2), "incelemede")
        self.assertEqual(db.execute("SELECT gecerli FROM gonderim_paketi WHERE id=?", (paket["paket_id"],)).fetchone()[0], 1)

    def test_13j_deneme_google_onayi_mcp_uzerinden(self):
        import asyncio
        from mcp import Client, types
        from cv_orkestra import gmail, sunucu
        cagrilar, sorulan = [], []
        b = self._yeni_basvuru("Mu")
        self.cv_ve_paket(b, "ik@mu.example.com")
        girdi = self.deneme_hooku(b, "deneme.kutum@example.org")["updatedInput"]

        async def form(baglam, params):
            sorulan.append(params)
            return types.ElicitResult(action="accept", content={"approval_choice": "ALLOW_ONCE"})

        async def calistir():
            async with Client(sunucu.olustur("etkilesimli"), elicitation_callback=form) as c:
                return await c.call_tool("deneme_gonder", girdi)
        with mock.patch.object(gmail, "TASIYICI", self._google_benzeri(cagrilar)):
            sonuc = asyncio.run(calistir())
        self.assertFalse(sonuc.is_error, sonuc.content)
        self.assertEqual(json.loads(sonuc.content[0].text)["sonuc"], "basarili")
        self.assertEqual(len(sorulan), 1)
        self.assertIn("deneme.kutum@example.org", sorulan[0].message)
        self.assertEqual(len(cagrilar), 2)
        self.assertEqual(self.durum(b), "incelemede")

    def test_14_kullanici_sablonu(self):
        sablon_j2 = (Path(str(__import__("cv_orkestra.belgeler", fromlist=["x"]).PAKET_SABLONLARI)) / "sade" / "cv.tex.j2").read_text(encoding="utf-8")
        bildirim = {"motor": "pdflatex", "diller": ["tr"], "bolumler": [], "sutun": 1, "ats_uyarisi": None}
        with self.assertRaisesRegex(KullaniciHatasi, "önizlenmedi"):
            self.A.sablon_kaydet("benim", sablon_j2, bildirim)
        on = self.A.sablon_onizle(sablon_j2, bildirim)
        self.assertTrue(Path(on["onizleme_pdf"]).exists())
        self.assertIn("Çağlar", on["metin"])  # metin katmanı döner; orkestratör Bash'e başvurmasın
        self.assertEqual([s for s in on["sorunlar"] if s["tur"] == "karakter"], [])
        self.assertEqual(on["uyarilar"], [])
        # C57 (canlı deneme #11): etiket ile bağlantı arasında normal boşluk; önizleme satırıyla uyarır (reddetmez)
        etiketli = sablon_j2.replace(r"\begin{document}", "\\begin{document}\nLinkedIn: \\href{https://x.example}{x}")
        uyari = self.A.sablon_onizle(etiketli, bildirim)["uyarilar"]
        self.assertEqual(len(uyari), 1)
        self.assertRegex(uyari[0], r"satır \d+: 'LinkedIn: \\href' → 'LinkedIn:~\\href'")
        # C24: charter yazı tipi Türkçe harfleri aksanı ayrı çizer ("Ça˘glar"); önizleme bunu kritik saymalı
        bozuk = self.A.sablon_onizle(sablon_j2.replace(r"\usepackage{lmodern}", r"\usepackage{charter}"), bildirim)
        self.assertIn("karakter", [s["tur"] for s in bozuk["sorunlar"] if s["onem"] == "kritik"])
        self.assertEqual(self.A.sablon_kaydet("Benim Şablonum", sablon_j2, bildirim)["ad"], "benim-sablonum")
        self.assertIn("benim-sablonum", [s["ad"] for s in self.A.sablon_listele()["sablonlar"]])
        # C62: varsayılan olmayan kendi şablonu için /cv-hazirla bir kez sorar; yanıtlanınca yeniden sorulmaz
        self.assertEqual(self.A.sablon_listele()["sorulacak_kendi_sablonlar"], ["benim-sablonum"])
        try:
            self.A.tercihler_kaydet({"belge": {"sablon_sorusu_yanitlanan": ["benim-sablonum"]}})
            self.assertEqual(self.A.sablon_listele()["sorulacak_kendi_sablonlar"], [])
        finally:
            self.A.tercihler_kaydet({"belge": {"sablon_sorusu_yanitlanan": []}})
        for kotu in ("benim-sablonum", [""], [3]):
            with self.assertRaisesRegex(KullaniciHatasi, "sablon_sorusu_yanitlanan"):
                self.A.tercihler_kaydet({"belge": {"sablon_sorusu_yanitlanan": kotu}})
        for kotu in (r"\immediate\write18{calc}", r"\input{C:/Users/gizli.txt}", r"\input{../../x}"):
            with self.assertRaises(KullaniciHatasi):
                self.A.sablon_onizle(sablon_j2.replace(r"\begin{document}", r"\begin{document}" + kotu), bildirim)
        # Uçtan uca denemede uyarlayıcı 'kisisel' yazdı; hata kullanılabilir değişkenleri söylemeli
        with self.assertRaisesRegex(KullaniciHatasi, r"Kullanılabilir değişkenler: basliklar, bolumler, dil, kisi, ozet"):
            self.A.sablon_onizle(sablon_j2.replace(r"\begin{document}", r"\begin{document}\VAR{kisisel.ad}"), bildirim)
        # C49 (canlı deneme #6): komut + değişken yapışması derlenmeden, satırıyla ve çözümüyle reddedilir
        with self.assertRaisesRegex(KullaniciHatasi, r"\{\} koy.*satır \d+: \\raggedright ardından"):
            self.A.sablon_onizle(sablon_j2.replace(r"\begin{document}", "\\begin{document}{\\raggedright\\VAR{kisi.ad_soyad|latex}}"),
                                 bildirim)

    def test_14b_pdften_sablon_kaynagi(self):
        """C28: LaTeX kaynağı olmayan (PDF/görüntü) tasarımın incelenmesi ve özgün dosyanın şablonla saklanması."""
        import pymupdf
        from cv_orkestra.depo import depo
        mm = 72 / 25.4
        gecici = Path(tempfile.mkdtemp(prefix="cvo-kaynak-"))
        self.addCleanup(shutil.rmtree, gecici, True)
        belge = pymupdf.open()
        s = belge.new_page(width=210 * mm, height=297 * mm)
        s.draw_rect(pymupdf.Rect(0, 0, 80 * mm, 297 * mm), color=None, fill=(230 / 255,) * 3)   # gri kenar çubuğu
        s.draw_rect(pymupdf.Rect(0, 0, 210 * mm, 30 * mm), color=None, fill=(64 / 255,) * 3)  # koyu üst şerit
        s.insert_text((60 * mm, 18 * mm), "Ad Soyad - Muhendislik Ogrencisi", fontsize=16,
                      fontname="hebo", color=(1, 1, 1))  # iki sütunu da kesen başlık
        for i in range(12):
            s.insert_text((8 * mm, (45 + i * 8) * mm), f"Beceri satiri {i}", fontsize=9, fontname="helv")
        s.insert_text((90 * mm, 42 * mm), "DENEYIM", fontsize=14, fontname="hebo")
        s.draw_line((90 * mm, 44 * mm), (200 * mm, 44 * mm), color=(0, 0, 0), width=0.5)
        for i in range(20):
            s.insert_text((90 * mm, (52 + i * 8) * mm), f"Sirket {i}: yazilim gelistirme stajyeri, proje maddesi",
                          fontsize=9, fontname="helv")
        pdf = gecici / "Benim CV'm.pdf"
        belge.save(str(pdf))
        png = gecici / "cv.png"
        belge[0].get_pixmap(dpi=72).save(str(png))
        belge.close()

        k = self.A.sablon_kaynagi_incele(str(pdf))
        self.assertEqual(k["tur"], "pdf")
        self.assertEqual(k["sayfa_boyutu_mm"], {"genislik": 210.0, "yukseklik": 297.0})
        self.assertTrue(Path(k["sayfa_goruntuleri"][0]).exists())
        self.assertTrue((depo().kok / k["kaynak"]).is_file())
        self.assertTrue(k["kaynak"].startswith("sablonlar/_kaynak/"))
        self.assertEqual(k["sutun"]["tahmin"], 2, k["sutun"])  # üst şeritteki başlık iki sütunu kesse de
        self.assertTrue(k["sutun"]["bosluk_mm"][0] <= 80 <= k["sutun"]["bosluk_mm"][1], k["sutun"])  # kenar çubuğu sınırı
        self.assertEqual([d["renk"] for d in k["renkler"]["dolgu"]][:2], ["#E6E6E6", "#404040"])
        self.assertIn({"tur": "dolgu", "renk": "#E6E6E6", "x1": 80.0}, [{a: s_[a] for a in ("tur", "renk", "x1")}
                                                                          for s_ in k["sekiller"]])
        self.assertIn("cizgi", [s_["tur"] for s_ in k["sekiller"]])
        stiller = {(b["boyut_pt"], b["kalin"]): b for b in k["baslik_stilleri"]}
        self.assertIn("DENEYIM", stiller[(14.0, True)]["ornekler"])
        self.assertEqual(stiller[(16.0, True)]["renk"], "#FFFFFF")
        self.assertTrue(k["metin_katmani_var"])
        self.assertTrue(any("İki sütunlu" in u for u in k["uyarilar"]))

        g = self.A.sablon_kaynagi_incele(str(png))
        self.assertEqual(g["tur"], "goruntu")
        self.assertFalse(g["metin_katmani_var"])
        self.assertTrue(any("Metin katmanı yok" in u for u in g["uyarilar"]))

        for ad, beklenen in (("cv.docx", "PDF olarak kaydedin"), ("cv.tex", "sablon-uyarlayici")):
            (gecici / ad).write_text("x", encoding="utf-8")
            with self.assertRaisesRegex(KullaniciHatasi, beklenen):
                self.A.sablon_kaynagi_incele(str(gecici / ad))

        # Özgün tasarım dosyası şablonla birlikte saklanır; kaynak_dosya başka bir yeri gösteremez
        sablon_j2 = (Path(str(__import__("cv_orkestra.belgeler", fromlist=["x"]).PAKET_SABLONLARI)) / "sade" / "cv.tex.j2").read_text(encoding="utf-8")
        bildirim = {"motor": "pdflatex", "diller": ["tr"], "bolumler": [], "sutun": 2, "ats_uyarisi": "iki sütun",
                    "kaynak_turu": "pdf", "kaynak_dosya": k["kaynak"]}
        for kotu in ("profil/profil.json", "sablonlar/_kaynak/../../profil/profil.json", str(pdf)):
            with self.assertRaisesRegex(KullaniciHatasi, "kaynak_dosya"):
                self.A.sablon_onizle(sablon_j2, dict(bildirim, kaynak_dosya=kotu))
        self.A.sablon_onizle(sablon_j2, bildirim)
        kayit = self.A.sablon_kaydet("PDF'ten Şablon", sablon_j2, bildirim)
        saklanan = json.loads((Path(kayit["klasor"]) / "sablon.json").read_text(encoding="utf-8"))
        self.assertEqual(saklanan["kaynak_dosya"], "sablonlar/pdf-ten-sablon/ozgun-tasarim.pdf")
        self.assertEqual((depo().kok / saklanan["kaynak_dosya"]).read_bytes(), pdf.read_bytes())
        self.assertEqual(saklanan["kaynak_turu"], "pdf")

    def test_15_planlama_gorev_zamanlayici_benzetimi(self):
        from cv_orkestra import planlama
        veri = self.klasor / "_eklenti_verisi"
        komutlar = []
        with mock.patch.dict(os.environ, {"CV_ORKESTRA_EKLENTI_KOK": str(SUNUCU.parent), "CV_ORKESTRA_EKLENTI_VERI": str(veri)}), \
                mock.patch.object(planlama, "_powershell", komutlar.append):
            k = self.A.planli_arama_kaydet("Pazartesi Java", {"pozisyon": "Java"}, "haftalik", "09:00", "pazartesi")
            betik = (veri / "planli" / "arama-1.ps1").read_text(encoding="utf-8")
            mcp = json.loads((veri / "planli-mcp.json").read_text(encoding="utf-8"))
            self.assertIn("--strict-mcp-config", betik)
            self.assertIn("dontAsk", betik)
            self.assertEqual(mcp["mcpServers"]["cvo-planli"]["env"]["CV_ORKESTRA_MOD"], "planli")
            self.assertIn("-Weekly -DaysOfWeek Monday", komutlar[0])
            # C19: PowerShell 5.1 BOM'suz betiği ANSI okur; principal "HP\HP" gibi adlarda kaydı bozuyordu
            self.assertTrue((veri / "planli" / "arama-1.ps1").read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertNotIn("-Principal", komutlar[0])
            self.assertIn("arama-1.log", betik)
            # C19: PowerShell 5.1 argümandaki çift tırnağı bozuyordu; kriterler istemde değil, kayıttan gelir
            self.assertNotIn('"', betik.split("claude -p", 1)[1].split("`", 1)[0])
            a = self.A.arastirma_baslat("planli", None, k["planli_arama_id"])
            self.assertEqual(a["planli_arama"]["kriterler"], {"pozisyon": "Java"})
            self.assertIn("pazartesi-java", Path(self.A.arastirma_bitir(a["arastirma_id"], "# r")["rapor_dosyasi"]).name)
            a2 = self.A.arastirma_baslat("anlik", {"hedef_pozisyonlar": ["Java Stajyeri"], "konumlar": ["İzmir"]})
            self.assertIn("java-stajyeri-izmir", Path(self.A.arastirma_bitir(a2["arastirma_id"], "# r")["rapor_dosyasi"]).name)
            with self.assertRaises(KullaniciHatasi):
                self.A.planli_arama_kaydet("x", {}, "haftalik", "25:00", "pazartesi")
            # C34 (B8): yarım kalan planlı çalışma silmeyi engellememeli; süren çalışma varsa hiçbir şey silinmemeli
            from datetime import datetime, timedelta, timezone
            from cv_orkestra.depo import depo
            yarim = self.A.arastirma_baslat("planli", None, k["planli_arama_id"])["arastirma_id"]
            onceki = len(komutlar)
            with self.assertRaisesRegex(KullaniciHatasi, "çalışıyor olabilir.*Hiçbir şey silinmedi"):
                self.A.planli_arama_sil(k["planli_arama_id"])
            self.assertEqual(len(komutlar), onceki)  # görev kaldırılmadı
            self.assertTrue((veri / "planli" / "arama-1.ps1").exists())
            self.assertEqual(len(self.A.planli_arama_listele()["planli_aramalar"]), 1)
            eski = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat(timespec="seconds")
            with depo().islem() as db:
                db.execute("UPDATE arastirma SET baslangic=? WHERE id=?", (eski, yarim))
            sonuc = self.A.planli_arama_sil(k["planli_arama_id"])
            self.assertEqual(sonuc["yarida_kalan_arastirmalar"], [yarim])
            satir = depo().db.execute("SELECT durum, hata FROM arastirma WHERE id=?", (yarim,)).fetchone()
            self.assertEqual(satir["durum"], "hata")
            self.assertIn("yarıda kaldı", satir["hata"])
            self.assertIn("Unregister-ScheduledTask", komutlar[-1])
            self.assertFalse((veri / "planli" / "arama-1.ps1").exists())
        # Görev Zamanlayıcı reddederse ne kayıt ne betik kalmalı
        with mock.patch.dict(os.environ, {"CV_ORKESTRA_EKLENTI_KOK": str(SUNUCU.parent), "CV_ORKESTRA_EKLENTI_VERI": str(veri)}), \
                mock.patch.object(planlama, "_powershell", side_effect=KullaniciHatasi("Görev Zamanlayıcı hatası")):
            with self.assertRaises(KullaniciHatasi):
                self.A.planli_arama_kaydet("Red", {}, "gunluk", "09:00")
        self.assertEqual(self.A.planli_arama_listele()["planli_aramalar"], [])
        self.assertEqual(list((veri / "planli").glob("*.ps1")), [])

    @unittest.skipUnless(os.environ.get("CVO_GERCEK_ZAMANLAYICI") == "1" and sys.platform == "win32",
                         "gerçek Görev Zamanlayıcı testi: CVO_GERCEK_ZAMANLAYICI=1 ile açılır")
    def test_15b_gercek_gorev_zamanlayici(self):
        # Taklitli test C19'daki kayıt hatasını yakalamadı; bu test gerçek bir görev kurar ve hemen siler
        from cv_orkestra import planlama
        veri = self.klasor / "_eklenti_verisi_gercek"
        klasor = "\\CVO Test\\"
        sorgu = ["powershell", "-NoProfile", "-Command",
                 f"@(Get-ScheduledTask -TaskPath '{klasor}' -ErrorAction SilentlyContinue).Count"]
        with mock.patch.dict(os.environ, {"CV_ORKESTRA_EKLENTI_KOK": str(SUNUCU.parent), "CV_ORKESTRA_EKLENTI_VERI": str(veri)}), \
                mock.patch.object(planlama, "GOREV_KLASORU", klasor):
            k = self.A.planli_arama_kaydet("Gerçek görev İzmir", {"konum": "İzmir"}, "gunluk", "03:17")
            k2 = self.A.planli_arama_kaydet("Elle silinecek", {"konum": "Ankara"}, "gunluk", "03:18")
            try:
                self.assertEqual(subprocess.run(sorgu, capture_output=True, text=True).stdout.strip(), "2")
                # Kullanıcı görevi Windows'ta elle silmiş olsun: kayıt yine de silinebilmeli
                subprocess.run(["powershell", "-NoProfile", "-Command",
                                f"Unregister-ScheduledTask -TaskPath '{klasor}' -TaskName 'arama-{k2['planli_arama_id']}' -Confirm:$false"],
                               check=True, capture_output=True)
                self.A.planli_arama_sil(k2["planli_arama_id"])
            finally:
                self.A.planli_arama_sil(k["planli_arama_id"])
            self.assertEqual(subprocess.run(sorgu, capture_output=True, text=True).stdout.strip(), "0")
            self.assertEqual(self.A.planli_arama_listele()["planli_aramalar"], [])

    def test_16_disa_aktar_ve_basvuru_sil(self):
        foto = self.klasor / "fotograf" / "fotograf.png"
        foto.parent.mkdir(exist_ok=True)
        foto.write_bytes(b"sahte-foto")
        z = self.A.disa_aktar()
        # C44: arşiv veri klasörünün dışında, yanındaki klasörde; 'tümünü sil' ona dokunmaz (test_17)
        arsiv_klasoru = Path(z["dosya"]).parent
        self.assertEqual(arsiv_klasoru, self.klasor.resolve().with_name(self.klasor.resolve().name + " Dışa Aktarım"))
        self.assertNotIn(self.klasor.resolve(), arsiv_klasoru.parents)
        type(self).arsiv = Path(z["dosya"])
        with zipfile.ZipFile(z["dosya"]) as arsiv:
            adlar = arsiv.namelist()
            # C70 (24 Aralık denemesi #21): fotoğraf arşive girmiyordu; 'tümünü sil' sonrası kayboluyordu
            self.assertEqual(arsiv.read("fotograf/fotograf.png"), b"sahte-foto")
        self.assertIn("veritabani.json", adlar)
        self.assertTrue(any(a.startswith("profil/") for a in adlar))
        klasor = Path(self.A.gecmis()["basvurular"][0]["klasor"])
        silinen = self.A.gecmis()["basvurular"][0]["id"]
        self.A.basvuru_sil(silinen)
        self.assertFalse(klasor.exists())

    def test_17_tumunu_sil(self):
        from cv_orkestra import planlama
        with self.assertRaises(KullaniciHatasi):
            self.A.tumunu_sil("evet")
        # C19: planlı görevler veriyle birlikte kaldırılmalı; kaldırılamazsa veri klasörü silinmemeli
        veri = self.klasor.parent / (self.klasor.name + "-eklenti")
        komutlar = []
        ortam = {"CV_ORKESTRA_EKLENTI_KOK": str(SUNUCU.parent), "CV_ORKESTRA_EKLENTI_VERI": str(veri)}
        with mock.patch.dict(os.environ, ortam), mock.patch.object(planlama, "_powershell", komutlar.append):
            self.A.planli_arama_kaydet("Günlük", {"pozisyon": "Java"}, "gunluk", "09:00")
        with mock.patch.dict(os.environ, ortam),                 mock.patch.object(planlama, "_powershell", side_effect=KullaniciHatasi("Görev Zamanlayıcı hatası")):
            with self.assertRaisesRegex(KullaniciHatasi, "veri klasörü silinmedi"):
                self.A.tumunu_sil("TÜMÜNÜ SİL")
        self.assertTrue(self.klasor.exists())
        # C25: veritabanını başka bir süreç (açık kalmış başka bir Claude oturumu) tutuyorsa yarım silme olmamalı
        kilit = sqlite3.connect(self.klasor / ayarlar.VERITABANI_ADI)
        try:
            kilit.execute("SELECT count(*) FROM sqlite_master").fetchall()
            with mock.patch.dict(os.environ, ortam), mock.patch.object(planlama, "_powershell", komutlar.append):
                with self.assertRaisesRegex(KullaniciHatasi, "hiçbir şey silinmedi"):
                    self.A.tumunu_sil("TÜMÜNÜ SİL")
        finally:
            kilit.close()
        self.assertTrue((self.klasor / "profil").exists())
        self.assertEqual([p["ad"] for p in self.A.planli_arama_listele()["planli_aramalar"]], ["Günlük"])
        with mock.patch.dict(os.environ, ortam), mock.patch.object(planlama, "_powershell", komutlar.append):
            sonuc = self.A.tumunu_sil("TÜMÜNÜ SİL")
        self.assertEqual(sonuc["kaldirilan_planli_aramalar"], ["Günlük"])
        arsiv = getattr(type(self), "arsiv", None)
        if arsiv is not None:
            self.addCleanup(shutil.rmtree, arsiv.parent, True)
            self.assertTrue(arsiv.exists(), "dışa aktarma arşivi tümünü silde kalmalı (C44)")
            self.assertEqual(Path(sonuc["disa_aktarim_klasoru"]), arsiv.parent)
        # C54 (canlı deneme #1): araç açıklaması eski davranışı ("arşivler de silinir") anlatıyordu; model buna uydu
        self.assertIs(sonuc["disa_aktarim_arsivleri_silindi"], False)
        self.assertIn("silinmedi", sonuc["not"])
        self.assertIn("Unregister-ScheduledTask", komutlar[-1])
        self.assertEqual(list((veri / "planli").glob("*")), [])
        self.assertFalse(self.klasor.exists())
        shutil.rmtree(veri, ignore_errors=True)


class PlanliModTestleri(unittest.TestCase):
    def test_planli_modda_gmail_ve_gonderim_kodu_yuklenmez(self):
        kod = ("import sys, os; os.environ['CV_ORKESTRA_MOD']='planli'; sys.path.insert(0, 'src');"
               "from cv_orkestra import araclar, sunucu, ayarlar;"
               "print(sorted(a.ad for a in araclar.secili_araclar(ayarlar.mod())));"
               "print([m for m in sys.modules if m in ('cv_orkestra.gmail','cv_orkestra.gonderim','keyring')])")
        p = subprocess.run([sys.executable, "-X", "utf8", "-c", kod], cwd=SUNUCU, capture_output=True, text=True,
                           encoding="utf-8", timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        satirlar = p.stdout.strip().splitlines()
        self.assertNotIn("eposta_gonder", satirlar[0])
        self.assertEqual(satirlar[1], "[]")

    def test_yazma_araci_planli_modda_ikinci_kilit(self):
        from cv_orkestra import araclar
        with mock.patch.dict(os.environ, {"CV_ORKESTRA_MOD": "planli"}):
            for fn, args in ((araclar.eposta_gonder, (1, 1)), (araclar.onay_kaydet, ([1], "x")),
                             (araclar.paket_olustur, (1, ["a@b.co"], "k", "g", [1]))):
                with self.assertRaisesRegex(KullaniciHatasi, "planlı"):
                    fn(*args)


class ProfilYenidenYukleme(unittest.TestCase):
    """C31: CV yeniden yüklenince yeni taslak önceki profilin yerine geçiyordu; kullanıcının verdiği
    yanıtlar (proje türü, İngilizce karşılıklar, GitHub'dan eklenenler) kayboluyor ve yeniden soruluyordu."""

    def setUp(self):
        self.klasor = Path(tempfile.mkdtemp(prefix="cvo-profil-"))
        self.ortam = mock.patch.dict(os.environ, {"CV_ORKESTRA_VERI": str(self.klasor),
                                                  "CV_ORKESTRA_MOD": "etkilesimli"})
        self.ortam.start()
        from cv_orkestra import araclar, depo
        depo.depo_ayarla(None)
        self.A = araclar
        p = ornek("ornek-profil.json")
        p["durum"] = "taslak"
        p["projeler"][0]["tur"] = "ekip"                      # kullanıcının sohbette verdiği yanıt
        p["deneyim"][0]["unvan_en"] = "Software Intern"       # kullanıcının onayladığı çeviri
        p["beceriler"].append({"id": "bcr-sqlalchemy", "ad": "SQLAlchemy", "kategori": "cerceve",
                               "kanit": ["prj-gh"], "kaynak": "github"})
        p["projeler"].append({"id": "prj-gh", "ad": "GitHub Projesi", "tur": "kisisel",
                              "teknolojiler": ["bcr-python", "bcr-sqlalchemy"], "kaynak": "github",
                              "maddeler": [{"id": "prj-gh-m1", "metin": "Veri katmanı yazdı.",
                                            "beceri_idleri": ["bcr-sqlalchemy"]}]})
        self.A.profil_onayla(self.A.profil_taslak_kaydet(p)["taslak_surumu"])

    def tearDown(self):
        from cv_orkestra import depo
        depo.depo_ayarla(None)
        self.ortam.stop()
        shutil.rmtree(self.klasor, ignore_errors=True)

    def _yeniden_cikarilan(self) -> dict:
        """profil-cikarici'nin aynı CV'den döndüreceği taslak: sohbette verilen yanıtlar CV'de yok."""
        p = ornek("ornek-profil.json")
        p["durum"] = "taslak"
        p["projeler"][0]["tur"] = None
        p["kisisel"]["baglantilar"]["github"] = None
        p["eksik_alanlar"] = ["projeler[0].tur: CV'de yok", "egitim[0].baslangic: CV'de ay yok"]
        return p

    def test_onceki_yanitlar_tasinir_yeniden_sorulmaz(self):
        s = self.A.profil_taslak_kaydet(self._yeniden_cikarilan(), onceki_profilden_tamamla=True)
        self.assertEqual(s["onceki_profilden_tasinan"], {"prj-park.tur": "ekip", "dny-01.unvan_en": "Software Intern",
                                                         "kisisel.baglantilar.github": "github.com/ornek"})
        self.assertEqual(s["eksik_alanlar"], ["egitim[0].baslangic: CV'de ay yok"])  # yalnızca taşınanın notu düşer
        self.assertEqual(s["ceviri_yeniden_sorulacak"], [])
        # C32: projenin andığı beceri ayrı satır olarak sorulmaz; proje kalırsa onunla gelir
        self.assertEqual(s["taslakta_olmayan_onayli_kayitlar"],
                         [{"id": "prj-gh", "bolum": "projeler", "etiket": "GitHub Projesi", "kaynak": "github",
                           "birlikte_gelen_beceriler": [{"id": "bcr-sqlalchemy", "ad": "SQLAlchemy"}]}])
        self.assertEqual(s["onay_bekleyen_kayitlar"], [])  # aynı CV: hiçbir kayıt yeniden onay beklemez
        self.assertFalse(s["kisisel_bilgiler_onay_bekliyor"])
        self.assertFalse(s["degisiklik_yok"])  # GitHub projesi eksik: "kalsın mı?" sorusu gerekiyor

    def test_bagimsiz_eksik_beceri_ayri_sorulur(self):
        p = self._yeniden_cikarilan()
        p["beceriler"] = [b for b in p["beceriler"] if b["id"] != "bcr-java"]
        for o in p["projeler"] + p["deneyim"]:
            if "teknolojiler" in o:
                o["teknolojiler"] = [t for t in o["teknolojiler"] if t != "bcr-java"]
            for m in o.get("maddeler") or []:
                m["beceri_idleri"] = [t for t in m.get("beceri_idleri") or [] if t != "bcr-java"]
        s = self.A.profil_taslak_kaydet(p, onceki_profilden_tamamla=True)
        self.assertEqual([k["id"] for k in s["taslakta_olmayan_onayli_kayitlar"]], ["prj-gh", "bcr-java"])

    def _bekleyen_basvuru(self) -> int:
        a = self.A.arastirma_baslat("anlik", {})["arastirma_id"]
        ilan = self.A.ilanlari_kaydet(a, [{"sirket": "Acme", "pozisyon": "Java Stajyeri", "metin": "m"}])["ilanlar"][0]
        g = self.A.gosterim_kaydet("arastirma_raporu", [ilan["ilan_id"]], a)["gosterim_id"]
        return self.A.basvuru_olustur(g, 1, kanal="form")["basvuru_id"]

    def test_degismeyen_profil_onaya_sunulmaz_surumu_artmaz(self):
        # C32: aynı CV yeniden yüklenince taslak yine onaya sunuluyor, profil v1 → v2 oluyor ve bekleyen
        # başvurular boşuna "eski profile göre" görünüyordu.
        b = self._bekleyen_basvuru()
        self.A.profil_taslak_kaydet(self._yeniden_cikarilan(), onceki_profilden_tamamla=True)  # eski taslak kalır
        s = self.A.profil_taslak_kaydet(self._yeniden_cikarilan(), onceki_profilden_tamamla=True,
                                        korunacak_kayitlar=["prj-gh"])
        self.assertTrue(s["degisiklik_yok"])
        self.assertIsNone(s["taslak_surumu"])
        self.assertEqual(s["profil_surumu"], 1)
        oku = self.A.profil_oku()
        self.assertEqual(oku["profil_surumu"], 1)
        self.assertIsNone(oku["bekleyen_taslak"])  # eski taslak da atıldı
        bekleyen = {x["basvuru_id"]: x for x in self.A.bekleyenler()["bekleyenler"]}
        self.assertFalse(bekleyen[b]["eski_profile_gore"])
        # gerçek bir değişiklik yine onaya sunulur ve sürüm artar
        p = copy.deepcopy(oku["profil"])
        p["deneyim"][0]["unvan"] = "Backend Stajyeri"
        s = self.A.profil_taslak_kaydet(p)
        self.assertFalse(s["degisiklik_yok"])
        self.assertEqual(self.A.profil_onayla(s["taslak_surumu"])["profil_surumu"], 2)
        bekleyen = {x["basvuru_id"]: x for x in self.A.bekleyenler()["bekleyenler"]}
        self.assertTrue(bekleyen[b]["eski_profile_gore"])

    def test_icerigi_ayni_taslak_onaylaninca_surum_artmaz(self):
        from cv_orkestra.depo import depo
        from cv_orkestra.ortak import json_yaz
        taslak = copy.deepcopy(self.A.profil_oku()["profil"])
        taslak.update(durum="taslak", taslak_surumu=7)
        json_yaz(depo().taslak_yolu, taslak)
        sonuc = self.A.profil_onayla(7)
        self.assertEqual(sonuc["profil_surumu"], 1)
        self.assertTrue(sonuc["degisiklik_yok"])
        self.assertIsNone(self.A.profil_oku()["bekleyen_taslak"])

    def test_turkcesi_degisen_alanin_cevirisi_tasinmaz(self):
        p = self._yeniden_cikarilan()
        p["deneyim"][0]["unvan"] = "Backend Stajyeri"
        s = self.A.profil_taslak_kaydet(p, onceki_profilden_tamamla=True)
        self.assertEqual(s["ceviri_yeniden_sorulacak"], ["dny-01.unvan_en"])
        self.assertNotIn("dny-01.unvan_en", s["onceki_profilden_tasinan"])
        self.assertEqual(s["onay_bekleyen_kayitlar"], ["dny-01"])

    def test_kalsin_denen_kayit_becerisiyle_eklenir(self):
        s = self.A.profil_taslak_kaydet(self._yeniden_cikarilan(), onceki_profilden_tamamla=True,
                                        korunacak_kayitlar=["prj-gh"])
        self.assertEqual(s["korunan_kayitlar"], ["prj-gh", "bcr-sqlalchemy"])
        self.assertEqual(s["taslakta_olmayan_onayli_kayitlar"], [])
        self.assertEqual(s["onay_bekleyen_kayitlar"], [])
        self.assertTrue(s["degisiklik_yok"])  # kalan kayıtla profil onaylıyla aynı
        with self.assertRaisesRegex(KullaniciHatasi, "prj-yok"):
            self.A.profil_taslak_kaydet(self._yeniden_cikarilan(), korunacak_kayitlar=["prj-yok"])

    def test_isaretsiz_kayitta_tasima_yok(self):
        # Kullanıcının düzeltmeleri işaretsiz kaydedilir: bilerek silinen alan geri gelmemeli
        s = self.A.profil_taslak_kaydet(self._yeniden_cikarilan())
        self.assertEqual(s["onaydan_once_sorulacak"], ["projeler[0] (prj-park).tur"])
        with self.assertRaisesRegex(KullaniciHatasi, r"prj-park\)\.tur"):
            self.A.profil_onayla(s["taslak_surumu"])
        p = copy.deepcopy(self.A.profil_oku()["profil"])
        p["deneyim"][0]["unvan_en"] = None
        s = self.A.profil_taslak_kaydet(p)
        self.assertEqual(s["onceki_profilden_tasinan"], {})
        self.assertEqual(s["onay_bekleyen_kayitlar"], ["dny-01"])

    def test_cvde_yazmayan_zorunlu_alan_onaydan_once_sorulur(self):
        # C33: ajan bilinmeyeni null bırakıyor, kod proje türü / dil seviyesini zorunlu tutup taslağı reddediyordu
        p = copy.deepcopy(self.A.profil_oku()["profil"])
        p["projeler"][0]["tur"] = None
        p["diller"][0]["seviye"] = None
        p["beceriler"][0]["kategori"] = None
        s = self.A.profil_taslak_kaydet(p)
        self.assertEqual(s["onaydan_once_sorulacak"],
                         ["projeler[0] (prj-park).tur", "beceriler[0] (bcr-java).kategori", "diller[0] (dil-en).seviye"])
        with self.assertRaisesRegex(KullaniciHatasi, "Profil onaylanmadı; bu alanları kullanıcıya sor"):
            self.A.profil_onayla(s["taslak_surumu"])
        p["projeler"][0]["tur"] = "xyz"  # geçersiz seçenek taslakta da reddedilir
        with self.assertRaisesRegex(KullaniciHatasi, "'tur' = 'xyz' geçersiz"):
            self.A.profil_taslak_kaydet(p)
        p["projeler"][0]["tur"], p["diller"][0]["seviye"], p["beceriler"][0]["kategori"] = "kisisel", "B2", "programlama_dili"
        s = self.A.profil_taslak_kaydet(p)
        self.assertEqual(s["onaydan_once_sorulacak"], [])
        self.assertEqual(self.A.profil_onayla(s["taslak_surumu"])["profil_surumu"], 2)
        with self.assertRaisesRegex(KullaniciHatasi, "zorunlu alan 'ad'"):  # kaydın adı gibi temel alanlar taslakta da zorunlu
            q = copy.deepcopy(p)
            q["projeler"][0].pop("ad")
            self.A.profil_taslak_kaydet(q)

    def test_k1_oncesi_gosterilecek_degisiklikler(self):
        """C66 (C64 canlı deneme #6): GitHub'dan eklenen iki proje K1'den önce gösterilmedi; kullanıcı görmediği
        maddeleri onayladı. Taslak yanıtı önceki taslağa göre değişenleri içerikleriyle verir."""
        p = copy.deepcopy(self.A.profil_oku()["profil"])
        p["deneyim"][0]["unvan"] = "Stajyer Mühendis (C66)"
        s1 = self.A.profil_taslak_kaydet(p)
        self.assertEqual(s1["gosterilecek_degisiklikler"], [])  # ilk taslak zaten bölüm bölüm gösterilir
        self.assertNotIn("Önceki taslağa göre", s1["not"])
        p2 = copy.deepcopy(p)
        p2["projeler"].append({"id": "prj-hava", "ad": "Hava Durumu", "tur": "kisisel", "kaynak": "github",
                               "aciklama": "Şehir seçilen hava durumu uygulaması.", "teknolojiler": ["bcr-python"],
                               "maddeler": [{"id": "prj-hava-m1", "metin": "API istemcisini yazdı.",
                                             "beceri_idleri": ["bcr-python"]}]})
        p2["projeler"][0]["ad"] = "Otopark Sistemi"
        cikan = p2["diller"].pop()
        s2 = self.A.profil_taslak_kaydet(p2)
        g = {(x["durum"], x["bolum"], x.get("id") or x["kayit"]["id"]): x for x in s2["gosterilecek_degisiklikler"]}
        self.assertEqual(set(g), {("yeni", "projeler", "prj-hava"), ("degisti", "projeler", p2["projeler"][0]["id"]),
                                  ("cikarildi", "diller", cikan["id"])})  # s1'de değişen dny-01 yeniden gösterilmez
        yeni = g[("yeni", "projeler", "prj-hava")]["kayit"]
        self.assertEqual(yeni["maddeler"][0]["metin"], "API istemcisini yazdı.")
        self.assertEqual((yeni["kaynak"], yeni["teknolojiler"]), ("github", ["bcr-python"]))
        self.assertNotIn("dogrulandi", yeni)
        self.assertIn("Göstermeden onay sorma", s2["not"])

    def test_sablon_karari_tercihte_tutulur(self):
        self.assertIs(self.A.tercihler_oku()["belge"]["sablon_karari_verildi"], False)
        t = self.A.tercihler_kaydet({"belge": {"sablon_karari_verildi": True}})
        self.assertIs(t["belge"]["sablon_karari_verildi"], True)
        self.assertEqual(t["belge"]["varsayilan_sablon"], "sade")


@unittest.skipUnless(BAGIMLILIKLAR, "jinja2, pymupdf ve latexmk gerekir (uv ortamında çalıştırın)")
class IletisimSatiri(unittest.TestCase):
    """C23: sığmayan iletişim satırı sonunda '|' kalıyordu; ayırıcı yalnızca kırılmayan yerde basılmalı."""

    def _satirlar(self, sablon: str, ana: str, profil: dict, baglam_: dict) -> list[str]:
        import pymupdf
        from cv_orkestra import belgeler

        klasor = Path(str(belgeler.PAKET_SABLONLARI.joinpath(sablon)))
        pdf = belgeler.derle(belgeler._render(klasor, ana, baglam_), "pdflatex")
        metin = pymupdf.open(stream=pdf, filetype="pdf")[0].get_text()
        ad = profil["kisisel"]["ad_soyad"]
        satirlar = metin.splitlines()
        bas = satirlar.index(ad) + 1
        iletisim = belgeler.kisi_bilgisi(profil)["iletisim"]
        # iletişim bilgilerini taşıyan satırlar (son öğe hangi satırdaysa oraya kadar)
        son = next(i for i in range(bas, len(satirlar)) if iletisim[-1] in satirlar[i])
        return satirlar[bas:son + 1]

    def test_uzun_satirda_sarkan_ayirici_yok_kisa_satirda_ayiricilar_var(self):
        from cv_orkestra import belgeler

        icerik = ornek("ornek-icerik.json")
        kisa = ornek("ornek-profil.json")
        uzun = copy.deepcopy(kisa)
        uzun["kisisel"]["baglantilar"].update(linkedin="linkedin.com/in/cok-uzun-bir-kullanici-adi-ornek",
                                              github="github.com/cok-uzun-bir-kullanici-adi-ornek")
        for profil in (kisa, uzun):
            iletisim = belgeler.kisi_bilgisi(profil)["iletisim"]
            for sablon, ana, baglam_ in (
                ("sade", "cv.tex.j2", belgeler.baglam(profil, icerik)),
                ("_on_yazi", "on-yazi.tex.j2", {"kisi": belgeler.kisi_bilgisi(profil), "tarih": "1 Ocak 2027",
                                                "alici": "Örnek", "paragraflar": ["Metin."]})):
                with self.subTest(sablon=sablon, uzun=profil is uzun):
                    satirlar = self._satirlar(sablon, ana, profil, baglam_)
                    for s in satirlar:
                        self.assertFalse(s.strip().endswith("|") or s.strip().startswith("|"), satirlar)
                    birlesik = " | ".join(s.strip() for s in satirlar)
                    for x in iletisim:  # öğeler bölünmeden, sırayla
                        self.assertIn(x, birlesik)
                    self.assertEqual(birlesik.count("|"), len(iletisim) - 1, satirlar)
                    if profil is uzun:
                        self.assertGreater(len(satirlar), 1, satirlar)
                    elif sablon == "sade":  # ön yazının kenar boşlukları geniş; kısa satır orada da kırılabilir
                        self.assertEqual(len(satirlar), 1, satirlar)


class IngilizceCV(unittest.TestCase):
    """C26: İngilizce CV'de unvan, bölüm, dil ve beceri adları Türkçe profilden basılıyordu."""

    def _ogeler(self, b: dict, tur: str) -> list[dict]:
        return next(x for x in b["bolumler"] if x["tur"] == tur)["ogeler"]

    def setUp(self):
        self.profil = ornek("ornek-profil.json")
        self.icerik = ornek("ornek-icerik.json")
        self.icerik["dil"] = "en"

    def test_onayli_en_alanlari_basilir_uyari_kalmaz(self):
        from cv_orkestra import belgeler
        from cv_orkestra.profil import alan_sorunlari
        p = self.profil
        p["deneyim"][0]["unvan_en"] = "Software Intern"
        p["egitim"][0]["bolum_en"] = "Computer Engineering"
        for prj in p["projeler"]:
            prj["ad_en"] = "Project " + prj["id"]
        self.assertEqual(alan_sorunlari(p), [])
        b = belgeler.baglam(p, self.icerik)
        self.assertEqual(self._ogeler(b, "deneyim")[0]["alt_baslik"], "Software Intern")
        self.assertTrue(self._ogeler(b, "egitim")[0]["alt_baslik"].startswith("B.Sc. in Computer Engineering"))
        self.assertEqual(self._ogeler(b, "diller")[0]["baslik"], "English")  # sözlükten
        self.assertIn("Programming Languages", [o["baslik"] for o in self._ogeler(b, "beceriler")])
        uyarilar = [s["konum"] for s in belgeler.cevrilmemis_alanlar(p, self.icerik)]
        for konum in ("dny-01.unvan", "egt-01.bolum", "dil-en.dil"):
            self.assertNotIn(konum, uyarilar)

    def test_karsiligi_olmayan_turkce_alan_uyari_verir(self):
        from cv_orkestra import belgeler
        b = belgeler.baglam(self.profil, self.icerik)
        self.assertEqual(self._ogeler(b, "deneyim")[0]["alt_baslik"], self.profil["deneyim"][0]["unvan"])  # uydurma çeviri yok
        sorunlar = belgeler.cevrilmemis_alanlar(self.profil, self.icerik)
        self.assertTrue(all(s["onem"] == "uyari" for s in sorunlar))
        konumlar = [s["konum"] for s in sorunlar]
        self.assertIn("dny-01.unvan", konumlar)
        self.assertIn("egt-01.bolum", konumlar)
        self.assertIn("dny-01.unvan", [s["konum"] for s in belgeler.icerik_denetle(self.profil, self.icerik)])

    def test_turkce_cv_degismez(self):
        from cv_orkestra import belgeler
        self.icerik["dil"] = "tr"
        self.profil["deneyim"][0]["unvan_en"] = "Software Intern"
        b = belgeler.baglam(self.profil, self.icerik)
        self.assertEqual(self._ogeler(b, "deneyim")[0]["alt_baslik"], self.profil["deneyim"][0]["unvan"])
        self.assertEqual(self._ogeler(b, "diller")[0]["baslik"], "İngilizce")
        self.assertEqual(belgeler.cevrilmemis_alanlar(self.profil, self.icerik), [])

    def test_sozluk_yalnizca_dil_ve_beceri_adlarinda(self):
        from cv_orkestra.belgeler import yerel
        self.assertEqual(yerel({"ad": "Sunum"}, "ad", "en"), "Sunum")  # proje adı çevrilmez
        self.assertEqual(yerel({"ad": "Sunum"}, "ad", "en", True), "Presentation")
        self.assertEqual(yerel({"seviye": "Ana dil"}, "seviye", "en", True), "Native")
        self.assertEqual(yerel({"seviye": "B2"}, "seviye", "en", True), "B2")

    def test_tarihsiz_egitim_tek_basina_present_basmaz(self):
        from cv_orkestra.belgeler import _aralik
        self.assertEqual(_aralik({"bitis_beklenen": True}, "en"), "In progress")
        self.assertEqual(_aralik({"baslangic": "2022-09"}, "en"), "Sep 2022 – Present")
        self.assertEqual(_aralik({"baslangic": "2022-09", "bitis": "2027-06", "bitis_beklenen": True}, "en"),
                         "Sep 2022 – Jun 2027 (expected)")
        self.assertEqual(_aralik({}, "tr"), "Devam ediyor")

    def test_latex_hata_ozeti_komutu_ve_satiri_gosterir(self):
        """C45: "! Undefined control sequence." yanında hatalı komut ve satır numarası da iletilir."""
        from cv_orkestra.belgeler import latex_hata_ozeti
        gunluk = ("This is pdfTeX\n(./belge.tex\n! Undefined control sequence.\n<argument> \\cvbaslik\n"
                  "                          {Deneyim}\nl.42 \\bolum{\\cvbaslik{Deneyim}}\n\n"
                  "! Missing $ inserted.\n<inserted text>\nl.57 C_\n\nNo pages of output.\n")
        ozet = latex_hata_ozeti(gunluk)
        self.assertEqual(ozet, "! Undefined control sequence. (tanımsız komut: \\cvbaslik; l.42 \\bolum{\\cvbaslik{Deneyim}}) | "
                               "! Missing $ inserted. (l.57 C_)")
        self.assertEqual(latex_hata_ozeti("! Emergency stop.\n"), "! Emergency stop.")
        # C49 (canlı deneme #5): -file-line-error biçimi; tanımsız komut bir makronun içinde (l. satırı yalnızca
        # \cvhead'i gösterir) ve doğrudan satırda. Biçim gerçek pdflatex günlüğünden, içerik örnek profilden.
        gunluk = ("./belge.tex:48: Undefined control sequence.\n"
                  "\\cvhead ...om}{deniz.ornek@example.com}\\parGitHub \n"
                  "                                                  : \\cvlink {https://github....\n"
                  "l.48 ...t]{\\dimexpr\\linewidth-27.5mm\\relax}\\cvhead\n"
                  "                                                  \\end{minipage}\\hfill\\makeb...\n"
                  "The control sequence at the end of the top line\n\n"
                  "./belge.tex:50: Undefined control sequence.\n"
                  "l.50 {\\raggedrightJava\n"
                  "                       ve Spring Boot ile staj deneyimi olan...\n")
        self.assertEqual(latex_hata_ozeti(gunluk),
                         "./belge.tex:48: Undefined control sequence. (tanımsız komut: \\parGitHub; "
                         "l.48 ...t]{\\dimexpr\\linewidth-27.5mm\\relax}\\cvhead) | "
                         "./belge.tex:50: Undefined control sequence. (tanımsız komut: \\raggedrightJava; "
                         "l.50 {\\raggedrightJava)")
        self.assertEqual(latex_hata_ozeti("a\nb\nc", en_cok=2), "b | c")  # hata satırı yoksa günlüğün sonu
        self.assertEqual(latex_hata_ozeti("! A\n! B\n! C", en_cok=2), "! A | ! B")

    def test_yalnizca_yil_ve_tek_tarihli_kayit(self):
        """C39: ay yazmayan CV'de yalnızca yıl tutulur, ay sorulmaz; tek tarihli kayıt iki kez basılmaz."""
        from cv_orkestra.belgeler import _aralik
        self.assertEqual(_aralik({"baslangic": "2023", "bitis": "2027-06", "bitis_beklenen": True}, "tr"),
                         "2023 – Haziran 2027 (beklenen)")
        # C58 (canlı deneme #12): Türkçe "May"/"Mar" kısaltmaları İngilizce sanıldı; Türkçede tam ay adı
        self.assertEqual(_aralik({"baslangic": "2022-03", "bitis": "2024-05"}, "tr"), "Mart 2022 – Mayıs 2024")
        self.assertEqual(_aralik({"baslangic": "2022-03", "bitis": "2024-05"}, "en"), "Mar 2022 – May 2024")
        self.assertEqual(_aralik({"baslangic": "2026-01", "bitis": "2026-01"}, "en"), "Jan 2026")
        self.assertEqual(_aralik({"baslangic": "2021", "bitis": "2022"}, "tr"), "2021 – 2022")
        ajan = (SUNUCU.parent / "agents" / "profil-cikarici.md").read_text(encoding="utf-8")
        self.assertIn("Ayın eksik olması bir eksik alan değildir", ajan)
        self.assertNotIn("ay yok", ajan)

    def test_bilinmeyen_dil_eki_reddedilir(self):
        from cv_orkestra.profil import alan_sorunlari
        self.profil["deneyim"][0]["unvan_de"] = "Praktikant"
        self.profil["deneyim"][0]["kurum_en"] = "X"  # kurum özel addır, çevrilmez
        sorunlar = " ".join(alan_sorunlari(self.profil))
        self.assertIn("bilinmeyen alan 'unvan_de'", sorunlar)
        self.assertIn("bilinmeyen alan 'kurum_en'", sorunlar)


class KucukBirimler(unittest.TestCase):
    def test_yapisan_komutlar(self):
        """C49 (canlı deneme #6): komut + metin/değişken yapışması derlemeden önce, satır numarasıyla yakalanır."""
        from cv_orkestra.belgeler import PAKET_SABLONLARI, yapisan_komutlar
        # canlı denemedeki iki hata: trim_blocks satır sonunu siliyor; değişken komuta bitişik
        self.assertEqual(yapisan_komutlar("a\\par\\BLOCK{endif}\n\\BLOCK{if x}GitHub: x\\BLOCK{endif}\n"),
                         ["satır 1: \\par ardından 'GitHub: x'"])
        self.assertEqual(yapisan_komutlar("x\n{\\raggedright\\VAR{ozet|latex}\\par}\n"),
                         ["satır 2: \\raggedright ardından \\VAR{…}"])
        # düzeltilmiş halleri ve zararsız durumlar sorun değil
        for iyi in ("a\\par{}\\BLOCK{endif}\n\\BLOCK{if x}GitHub\\BLOCK{endif}\n",
                    "{\\raggedright{}\\VAR{ozet}}", "{\\raggedright \\VAR{ozet}}",
                    "\\textbf{\\VAR{a}}\\\\\n\\VAR{b}",          # \\ satır sonu komut değil
                    "\\par\n\\BLOCK{if x}Ad\\BLOCK{endif}",       # satır sonu blokla silinmiyor
                    "\\BLOCK{if a}\\hfill\\BLOCK{else}Metin\\BLOCK{endif}",  # ayrı dallar bitişmez
                    "\\BLOCK{if a}"):                             # sözdizimi hatası _render'a kalır
            self.assertEqual(yapisan_komutlar(iyi), [], iyi)
        # aynı if'in önündeki komut else dalının başına bitişir
        self.assertEqual(len(yapisan_komutlar("\\par\\BLOCK{if a}{}\\BLOCK{else}Metin\\BLOCK{endif}")), 1)
        # hazır şablonlarda yanlış alarm yok
        for f in Path(str(PAKET_SABLONLARI)).rglob("*.j2"):
            self.assertEqual(yapisan_komutlar(f.read_text(encoding="utf-8")), [], f.name)

    def test_bolunebilir_etiketler(self):
        from cv_orkestra.belgeler import PAKET_SABLONLARI, bolunebilir_etiketler
        ornek_ = ("GitHub: \\cvlink{a}{b} | LinkedIn:~\\cvlink{c}{d}\n"
                  "% Web: \\href{yorum}{satırı}\n"
                  "\\BLOCK{if x}GitHub\\BLOCK{else}Web\\BLOCK{endif}: \\url{e}\n"
                  "Saat: 10:30 \\textbf{x}")
        sonuc = bolunebilir_etiketler(ornek_)
        self.assertEqual(len(sonuc), 2, sonuc)
        self.assertTrue(sonuc[0].startswith("satır 1: 'GitHub: \\cvlink'"))
        self.assertTrue(sonuc[1].startswith("satır 3: "))
        for sablon in Path(PAKET_SABLONLARI).glob("*/*.j2"):
            self.assertEqual(bolunebilir_etiketler(sablon.read_text(encoding="utf-8")), [], sablon.parent.name)

    def test_son_sayfadaki_satir_sayisi(self):
        """C62 (canlı deneme): iki sayfalık CV'de yazar ne kadar kısaltacağını bilmiyordu; kod son sayfadaki satırları sayar."""
        import tempfile

        import pymupdf
        from cv_orkestra.belgeler import pdf_ozellikleri

        with tempfile.TemporaryDirectory() as klasor:
            yol = Path(klasor) / "iki-sayfa.pdf"
            pdf = pymupdf.open()
            ilk = pdf.new_page()
            ilk.insert_text((72, 100), "Birinci sayfa", fontsize=11)
            son = pdf.new_page()
            for i in range(4):
                son.insert_text((72, 100 + 16 * i), f"Madde {i + 1}", fontsize=11)
            son.insert_text((400, 100), "2024", fontsize=11)  # aynı satırda sağa yaslı tarih tek satır sayılır
            pdf.save(str(yol))
            pdf.close()
            sonuc = pdf_ozellikleri(yol, {}, None)
        self.assertEqual(sonuc["sayfa_sayisi"], 2)
        self.assertEqual(sonuc["son_sayfa_satir"], 4)
        uyari = [s["neden"] for s in sonuc["sorunlar"] if s["tur"] == "duzen"]
        self.assertTrue(any("Son sayfada 4 satır var" in u for u in uyari), uyari)

    def test_pdf_okuma_sirasi(self):
        # C52 (canlı deneme #7): akışın sonuna yazılmış iki madde metinde CV'nin sonuna kaymıştı
        import pymupdf
        from cv_orkestra.profil import _pdf_sayfa_metni, okuma_sirasi

        def sayfa_metni(yazilar):
            pdf = pymupdf.open()
            sayfa = pdf.new_page()
            for x, y, metin in yazilar:  # akış sırası = liste sırası
                sayfa.insert_text((x, y), metin, fontsize=10)
            return [s for s in _pdf_sayfa_metni(sayfa).splitlines() if s.strip()]

        # Yerleşik PDF yazı tipinde Türkçe harf yok: sentetik metin ASCII
        tek = sayfa_metni([(57, 100, "PROJELER"), (69, 130, "Proje A madde 1"), (57, 400, "DILLER"),
                           (57, 430, "Turkce"), (69, 150, "Proje A madde 2 (RRF)")])
        self.assertEqual(tek, ["PROJELER", "Proje A madde 1", "Proje A madde 2 (RRF)", "DILLER", "Turkce"])
        # Sütunlu tasarım: akış sırası (önce sol sütun, sonra sağ) bozulmaz
        sutunlu = sayfa_metni([(40, 50, "AD SOYAD " * 8), (40, 120, "BECERILER"), (40, 140, "Python"),
                               (40, 300, "DILLER"), (300, 120, "DENEYIM"), (300, 140, "Stajyer, Acme"),
                               (300, 300, "PROJELER")])
        self.assertEqual(sutunlu[1:], ["BECERILER", "Python", "DILLER", "DENEYIM", "Stajyer, Acme", "PROJELER"])
        # Üstünde örtüşen blok yoksa altındakilerin ilkinden önce gelir
        b = lambda x0, y0, x1, y1, m: (x0, y0, x1, y1, m, 0, 0)  # noqa: E731
        sira = okuma_sirasi([b(50, 300, 400, 310, "alt"), b(50, 100, 400, 110, "üst")])
        self.assertEqual([x[4] for x in sira], ["üst", "alt"])

    def test_href_filtresi(self):
        # C38: şablonlardaki \href için bağlantı; LaTeX'te özel karakterler kaçırılır, tehlikeli şema boş döner
        from cv_orkestra.belgeler import href
        self.assertEqual(href("github.com/ornek/proje"), "https://github.com/ornek/proje")
        self.assertEqual(href("https://ude.my/UC-1?a=1&b=%20"), r"https://ude.my/UC-1?a=1&b=\%20")
        self.assertEqual(href("ad.soyad@example.com"), "mailto:ad.soyad@example.com")
        self.assertEqual(href("https://ornek.com/a b#bolum"), r"https://ornek.com/a\%20b\%23bolum")
        self.assertEqual(href("localhost:8080/x"), "https://localhost:8080/x")
        for kotu in ("javascript:alert(1)", "file:///C:/gizli.txt", "", None):
            self.assertEqual(href(kotu), "")
        kacik = href("https://x.com/}\\input{a}")
        self.assertFalse({"{", "}"} & set(kacik), kacik)
        self.assertNotIn("\\input", kacik)

    @unittest.skipUnless(BAGIMLILIKLAR, "pymupdf gerekir (uv ortamında çalıştırın)")
    def test_fotograf_kaydet_ve_cv_baglami(self):
        # C38: fotoğraf JPG/PNG ya da CV PDF'inden alınır, PNG'ye yeniden kodlanır (EXIF taşınmaz), küçültülür
        import pymupdf
        from cv_orkestra import belgeler
        from cv_orkestra.depo import Depo

        with tempfile.TemporaryDirectory() as gecici:
            kok = Path(gecici)
            d = Depo(kok / "veri")
            self.assertIsNone(belgeler.fotograf_yolu(d))
            buyuk = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 3000, 2400), 0)
            buyuk.set_rect(buyuk.irect, (200, 120, 90))
            buyuk.save(str(kok / "foto.jpg"))
            ikon = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), 0)
            ikon.set_rect(ikon.irect, (0, 0, 255))
            pdf = pymupdf.open()
            s = pdf.new_page()
            s.insert_image(pymupdf.Rect(10, 10, 30, 30), pixmap=ikon)                 # ikon: atlanır
            portre = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 400), 0)
            portre.set_rect(portre.irect, (10, 200, 10))
            s.insert_image(pymupdf.Rect(50, 50, 200, 250), pixmap=portre)
            s.insert_image(pymupdf.Rect(0, 300, 595, 310), pixmap=pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 2000, 30), 0))
            pdf.save(str(kok / "cv.pdf"))
            pdf.close()

            sonuc = belgeler.fotograf_kaydet(d, str(kok / "foto.jpg"))
            self.assertLessEqual(max(sonuc["genislik"], sonuc["yukseklik"]), belgeler.FOTOGRAF_AZAMI_KENAR)
            yol = belgeler.fotograf_yolu(d)
            self.assertEqual(yol.read_bytes()[:4], b"\x89PNG")
            sonuc = belgeler.fotograf_kaydet(d, str(kok / "cv.pdf"))
            self.assertEqual((sonuc["genislik"], sonuc["yukseklik"]), (300, 400))
            self.assertEqual(pymupdf.Pixmap(str(yol)).pixel(5, 5)[:3], (10, 200, 10))
            for kotu in ("yok.png", "cv.pdf.txt"):
                with self.assertRaises(KullaniciHatasi):
                    belgeler.fotograf_kaydet(d, str(kok / kotu))
            (kok / "sahte.png").write_bytes(b"bu bir resim degil")
            with self.assertRaises(KullaniciHatasi):
                belgeler.fotograf_kaydet(d, str(kok / "sahte.png"))
            self.assertIsNotNone(belgeler.fotograf_yolu(d))  # başarısız deneme eskisini bozmaz

            profil, icerik = ornek("ornek-profil.json"), ornek("ornek-icerik.json")
            profil["projeler"][0]["github"] = "github.com/ornek/proje"
            b = belgeler.baglam(profil, icerik, yol)
            self.assertEqual((b["kisi"]["fotograf"], b["kisi"]["fotograf_oran"]), ("fotograf.png", 0.75))
            urller = {o["baslik"]: o["url"] for bl in b["bolumler"] for o in bl["ogeler"]}
            self.assertIn("github.com/ornek/proje", urller.values())
            self.assertIsNone(belgeler.baglam(profil, icerik)["kisi"]["fotograf"])

            # Fotoğraflı şablon derlenir; fotoğraf PDF'e gömülür
            tex = belgeler.jinja_ortami(kok).from_string(
                "\\documentclass{article}\\usepackage{graphicx}\\usepackage{hyperref}\\begin{document}"
                "\\BLOCK{if kisi.fotograf}\\includegraphics[width=2cm]{\\VAR{kisi.fotograf}}\\BLOCK{endif}"
                "\\href{\\VAR{'github.com/a b'|href}}{\\VAR{kisi.ad_soyad|latex}}\\end{document}").render(**b)
            cikti = belgeler.derle(tex, "pdflatex", None, {belgeler.FOTOGRAF_DERLEME_ADI: yol})
            with pymupdf.open(stream=cikti, filetype="pdf") as p:
                self.assertEqual(len(p[0].get_images()), 1)
                self.assertEqual(p[0].get_links()[0]["uri"], "https://github.com/a%20b")
            self.assertTrue(belgeler.fotograf_sil(d)["silindi"])
            self.assertIsNone(belgeler.fotograf_yolu(d))

    @unittest.skipUnless(BAGIMLILIKLAR, "pymupdf gerekir (uv ortamında çalıştırın)")
    def test_cv_metnine_tiklanabilir_baglantilar_eklenir(self):
        # C36 (ilk gerçek CV): "Sertifikayı görüntüle" yazısının arkasındaki adres düz metinde kayboluyordu
        import pymupdf
        from cv_orkestra import profil
        from cv_orkestra.depo import Depo

        with tempfile.TemporaryDirectory() as gecici:
            kok = Path(gecici)
            pdf = pymupdf.open()
            s = pdf.new_page()
            s.insert_text((72, 100), "Udemy kursu - Sertifikayi goruntule")
            s.insert_text((72, 130), "github.com/ornek")
            for y, adres in ((100, "https://ude.my/UC-123"), (130, "https://github.com/ornek"),
                             (130, "https://github.com/ornek"), (160, "javascript:alert(1)")):
                s.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(70, y - 12, 400, y + 4), "uri": adres})
            pdf.save(str(kok / "cv.pdf"))
            pdf.close()
            d = Depo(kok / "veri")
            sonuc = profil.cv_metne_cevir(d, str(kok / "cv.pdf"))
            self.assertEqual([b["adres"] for b in sonuc["baglantilar"]],
                             ["https://ude.my/UC-123", "https://github.com/ornek"])  # tekrar ve http dışı atlanır
            self.assertIn("Sertifikayi goruntule", sonuc["baglantilar"][0]["metin"])
            self.assertIn("TIKLANABİLİR BAĞLANTILAR", sonuc["metin"])
            self.assertIn("→ https://ude.my/UC-123", sonuc["metin"])
            self.assertEqual(sonuc["karakter"], len(sonuc["metin"].split("\n\n--- TIKLANABİLİR")[0]))
            (kok / "cv.txt").write_text("Düz metin CV", encoding="utf-8")
            duz = profil.cv_metne_cevir(d, str(kok / "cv.txt"))
            self.assertEqual((duz["metin"], duz["baglantilar"]), ("Düz metin CV", []))
            # C48: aynı CV yeniden (kaynak-cv'nin içinden ya da dışarıdan) verilince ikinci kopya açılmaz
            kaynak = d.kok / "profil" / "kaynak-cv"
            once = sorted(f.name for f in kaynak.iterdir())
            tekrar = profil.cv_metne_cevir(d, str(kaynak / once[0]))
            profil.cv_metne_cevir(d, str(kok / "cv.pdf"))
            self.assertEqual(sorted(f.name for f in kaynak.iterdir()), once)
            self.assertEqual(Path(tekrar["kopya"]).name, once[0])
            d.kapat()

    def test_imza_bir_kez_eklenir(self):
        # C34 (B10): ajan imzayı biraz farklı biçimle yazınca kod ikinci kez ekliyordu
        from cv_orkestra.gonderim import imza_ekle
        imza = "Mert Aydın\n+90 555 000 11 22\nmert@example.com"
        self.assertEqual(imza_ekle("Merhaba,\nCV'm ektedir.\n\nSaygılarımla,", imza),
                         "Merhaba,\nCV'm ektedir.\n\nSaygılarımla,\n\n" + imza)
        for yazilmis in ("Saygılarımla,\n\nMert Aydın\n+90 555 000 11 22\nmert@example.com",
                         "Saygılarımla,\nMert  Aydın \n\n+90 555 000 11 22\nMERT@example.com\n\n"):
            sonuc = imza_ekle("Merhaba.\n\n" + yazilmis, imza)
            self.assertEqual(sonuc.count("555 000 11 22"), 1, sonuc)
            self.assertEqual(sonuc.casefold().count("aydın"), 1, sonuc)
        # Gövde yalnızca adla bitiyorsa ad iki kez görünmez
        sonuc = imza_ekle("Merhaba.\n\nSaygılarımla,\nMert Aydın", imza)
        self.assertEqual(sonuc, "Merhaba.\n\nSaygılarımla,\n" + imza)
        self.assertEqual(imza_ekle("Merhaba.\n", "  "), "Merhaba.")

    def test_kanonik_url(self):
        from cv_orkestra.ilanlar import kanonik_url
        self.assertEqual(kanonik_url("http://www.Site.com/a/b/?utm_source=x&id=3&gclid=9#k"), "https://site.com/a/b?id=3")
        self.assertIsNone(kanonik_url("ilan metni"))

    def test_latex_kacis(self):
        from cv_orkestra.belgeler import latex
        self.assertEqual(latex(r"%50 & _x_ #1 \ {a} ~^"),
                         r"\%50 \& \_x\_ \#1 \textbackslash{} \{a\} \textasciitilde{}\textasciicircum{}")
        self.assertEqual(latex("çok iyi 😀"), "çok iyi ")

    def test_github_yol_ve_ad_dogrulama(self):
        from cv_orkestra import github
        for kotu in ("../x", "a/b/c", "sahip/ad;rm -rf", ""):
            with self.assertRaises(KullaniciHatasi):
                github.depo_klonla(None, kotu)
        with self.assertRaises(KullaniciHatasi):
            github.git_katki_ozeti(None, str(Path.home()))

    def test_katki_ozeti_arti_isaretli_adres(self):
        # Uçtan uca denemede GitHub noreply adresi ("123+ad@users.noreply.github.com") 0 commit döndürmüştü
        from cv_orkestra import github
        if shutil.which("git") is None:
            self.skipTest("git yok")
        klon = Path(tempfile.mkdtemp(prefix=github.KLON_ONEKI))
        try:
            kok = klon / "depo"
            kok.mkdir()
            git = ["git", "-c", "commit.gpgsign=false", "-C", str(kok)]
            subprocess.run(git + ["init", "-q"], check=True)
            for i, eposta in enumerate(["123+ad@users.noreply.github.com", "123+ad@users.noreply.github.com", "baska@x.com"]):
                (kok / f"d{i}.txt").write_text(str(i), encoding="utf-8")
                subprocess.run(git + ["add", "."], check=True)
                subprocess.run(git + ["-c", f"user.name=K{i}", "-c", f"user.email={eposta}", "commit", "-q", "-m", f"c{i}"],
                               check=True)
            sonuc = github.git_katki_ozeti(None, str(klon), ["123+AD@users.noreply.github.com"])
            self.assertEqual(sonuc["toplam_commit"], 3)
            self.assertEqual(sonuc["kullanici"]["commit"], 2)
        finally:
            github.depo_temizle(None, str(klon))
        self.assertFalse(klon.exists())

    def test_kurulum_sir_denetimi(self):
        # C21: Windows'ta gizli girişe Ctrl+V \x16 yazdı ve Google invalid_client döndürdü
        from cv_orkestra.kurulum import sir_denetle
        self.assertEqual(sir_denetle("  GOCSPX-abcDEF_123  "), ("GOCSPX-abcDEF_123", None))
        for kotu in ("\x16", "GOCSPX-ab\x16", "", "   ", "123-abc.apps.googleusercontent.com"):
            sir, sorun = sir_denetle(kotu)
            self.assertEqual(sir, "")
            self.assertIsNotNone(sorun)
            self.assertNotIn("abc", sorun)  # sırrın kendisi iletide görünmemeli

    def test_hesap_kimligi(self):
        from cv_orkestra.kurulum import _hesap_kimligi
        govde = base64.urlsafe_b64encode(json.dumps({"email": "a@b.com", "email_verified": True}).encode()).decode().rstrip("=")
        self.assertEqual(_hesap_kimligi(f"x.{govde}.y"), "a@b.com")
        govde2 = base64.urlsafe_b64encode(json.dumps({"email": "a@b.com"}).encode()).decode().rstrip("=")
        self.assertIsNone(_hesap_kimligi(f"x.{govde2}.y"))

    def test_pencere_metni_karisik_paketler(self):
        from cv_orkestra.paket_ozeti import pencere_metni

        def bilgi(gonderen, sirket):
            return {"paket": {"paket_sha256": "ab" * 32, "gonderen_hesap": gonderen, "alicilar_to": '["ik@x.example.com"]',
                              "alicilar_cc": "[]", "alicilar_bcc": "[]", "konu": "K", "govde": "G"},
                    "basvuru": {"sirket": sirket, "pozisyon": "P"}, "ekler": []}

        self.assertTrue(pencere_metni([bilgi(HESAP, "A")]).startswith("CV Orkestra: 1 başvuru e-postası GÖNDERİLECEK."))
        karisik = pencere_metni([bilgi(HESAP, "A"), bilgi("bagli-degil", "B")])
        self.assertIn("1 başvuru e-postası GÖNDERİLECEK; 1 başvuru", karisik)
        self.assertIn(f"Gönderen: {HESAP}", karisik)
        self.assertIn("Gönderen: Gmail bağlı değil", karisik)

    def test_gmail_yanit_cozumleme(self):
        from types import SimpleNamespace as N
        from cv_orkestra import gmail
        self.assertEqual(gmail._yanit_coz(N(structured_content={"id": "1", "threadId": "t"}, content=[]))["id"], "1")
        self.assertEqual(gmail._yanit_coz(N(structured_content=None, content=[N(text='{"message": {"id": "9"}}')]))["id"], "9")
        with self.assertRaises(gmail.BelirsizSonuc):
            gmail._yanit_coz(N(structured_content=None, content=[N(text="tamam")]))

    def test_gmail_hata_ozeti_grubu_acar(self):
        # C37: ExceptionGroup içindeki asıl hata kaydedilir; belirteç maskelenir.
        from cv_orkestra import gmail
        grup = ExceptionGroup("dış", [ExceptionGroup("iç", [RuntimeError("Bearer gizli123 ile sorun")])])
        ozet = gmail._hata_ozeti(grup)
        self.assertEqual(ozet, "RuntimeError: Bearer *** ile sorun")
        self.assertEqual(gmail._hata_ozeti(ValueError()), "ValueError")

    def test_gmail_google_onayi_kullaniciya_sorulur(self):
        # C37: Google başka alıcıya gönderimde onay ister (InputRequiredResult). Soru kullanıcıya iletilir;
        # yalnızca 'bir kez' ve 'gönderme' sunulur; onay yoksa Google'a ikinci çağrı yapılmaz.
        from cv_orkestra import gmail
        sema = {"type": "object", "required": ["approval_choice"], "properties": {"approval_choice": {
            "type": "string", "enum": ["ALLOW_ONCE", "ALLOW_AUDIENCE_ALWAYS", "ALLOW_TOOL_ALWAYS", "DENY_ONCE"]}}}
        onay = {"tur": "onay", "istekler": {"approval_choice": {"mesaj": "To: ik＠x.com", "sema": sema}}, "durum": "D1"}
        tamam = {"tur": "tamam", "yanit": {"id": "m1", "threadId": "t1", "viewUrl": None}}

        def sahte(sonuclar):
            cagrilar = []

            def cagir(yanitlar, durum):
                cagrilar.append((yanitlar, durum))
                return sonuclar[len(cagrilar) - 1]
            return cagir, cagrilar

        # Onay istenmezse tek çağrı
        cagir, cagrilar = sahte([tamam])
        self.assertEqual(gmail.onayli_gonder(cagir)["id"], "m1")
        self.assertEqual(len(cagrilar), 1)

        # Kullanıcı onaylar: soru yalnızca iki seçenek sunar; yanıt requestState ile gider
        sorulan = []

        def evet(mesaj, s):
            sorulan.append((mesaj, s))
            return {"action": "accept", "content": {"approval_choice": "ALLOW_ONCE"}}

        cagir, cagrilar = sahte([onay, tamam])
        with gmail.onay_sorucusu(evet):
            self.assertEqual(gmail.onayli_gonder(cagir)["id"], "m1")
        self.assertEqual(cagrilar[1], ({"approval_choice": {"action": "accept", "content": {"approval_choice": "ALLOW_ONCE"}}}, "D1"))
        self.assertEqual(sorulan[0][1]["properties"]["approval_choice"]["enum"], ["ALLOW_ONCE", "DENY_ONCE"])
        self.assertIn("ik＠x.com", sorulan[0][0])

        # Kullanıcı reddeder / formu kapatır / form gösterilemez / istemci form desteklemez: gönderilmedi, ikinci çağrı yok
        for soru in (lambda m, s: {"action": "accept", "content": {"approval_choice": "DENY_ONCE"}},
                     lambda m, s: {"action": "cancel", "content": None},
                     lambda m, s: (_ for _ in ()).throw(RuntimeError("form yok")),
                     None):
            cagir, cagrilar = sahte([onay, tamam])
            with gmail.onay_sorucusu(soru), self.assertRaises(gmail.KesinRet):
                gmail.onayli_gonder(cagir)
            self.assertEqual(len(cagrilar), 1)

        # Beklenmeyen form: gönderilmedi
        garip = {"tur": "onay", "istekler": {"x": {"mesaj": "?", "sema": {"properties": {"x": {"type": "string"}}}}}, "durum": "D"}
        cagir, cagrilar = sahte([garip])
        with gmail.onay_sorucusu(evet), self.assertRaises(gmail.KesinRet):
            gmail.onayli_gonder(cagir)

        # Google onaydan sonra hep yeniden sorarsa tur sınırı: belirsiz
        cagir, cagrilar = sahte([onay] * (gmail.ONAY_TUR_SINIRI + 1))
        with gmail.onay_sorucusu(evet), self.assertRaises(gmail.BelirsizSonuc):
            gmail.onayli_gonder(cagir)

    def test_gmail_sunucu_reddi_siniflandirma(self):
        from cv_orkestra import gmail

        class MCPError(Exception):
            def __init__(self, kod):
                super().__init__(kod)
                self.error = type("E", (), {"code": kod})()

        self.assertTrue(gmail._sunucu_reddi_mi(ExceptionGroup("g", [MCPError(-32600)])))
        self.assertFalse(gmail._sunucu_reddi_mi(ExceptionGroup("g", [MCPError(-32001)])))  # zaman aşımı
        self.assertFalse(gmail._sunucu_reddi_mi(ExceptionGroup("g", [MCPError(-32600), OSError("kopma")])))
        self.assertFalse(gmail._sunucu_reddi_mi(OSError("kopma")))


class JobSpyKaynagi(unittest.TestCase):
    """C68 (12 Aralık 2026, kullanıcı kararı): JobSpy her aramada web aramasının yanında ek kaynak (LinkedIn, Indeed
    Türkiye). Vekil sunucu yok, engelde yeniden deneme yok; Türkiye ayarları ve ayıklama kodda."""

    def setUp(self):
        self.klasor = Path(tempfile.mkdtemp(prefix="cvo-jobspy-"))
        self.ortam = mock.patch.dict(os.environ, {"CV_ORKESTRA_VERI": str(self.klasor), "CV_ORKESTRA_MOD": "etkilesimli"})
        self.ortam.start()
        from cv_orkestra import araclar, depo, jobspy_kaynak
        depo.depo_ayarla(None)
        self.A, self.J = araclar, jobspy_kaynak
        self.kriter = {"hedef_pozisyonlar": ["Yazılım Stajyeri", "Backend Developer Intern"], "konumlar": ["İstanbul"],
                       "is_turleri": ["staj"], "yayin_tarihi_son_gun": 30}

    def tearDown(self):
        from cv_orkestra import depo
        depo.depo_ayarla(None)
        self.ortam.stop()
        shutil.rmtree(self.klasor, ignore_errors=True)

    @staticmethod
    def kayit(**alan):
        k = {"id": "in-abc1", "site": "indeed", "job_url": "https://tr.indeed.com/viewjob?jk=abc1",
             "job_url_direct": "https://kariyer.ornek.com.tr/ilan/1", "title": "2027 Yaz Dönemi Staj | Web Yazılım",
             "company": "Ornek Teknoloji", "location": "İstanbul, T34, Türkiye",
             "date_posted": (date.today() - timedelta(days=3)).isoformat(),
             "job_type": "internship", "is_remote": False, "job_level": None, "work_from_home_type": None,
             "description": "Web yazılım stajyeri arıyoruz. Python ve SQL bilgisi."}
        k.update(alan)
        return k

    def test_arama_plani_turkiye_ayarlari(self):
        plan = self.J.arama_plani(self.kriter)
        indeed = [p for p in plan if p["site"] == "indeed"]
        linkedin = [p for p in plan if p["site"] == "linkedin"]
        # Indeed Türkiye uzun/İngilizce unvanda sonuç vermiyor: kısa Türkçe ifade; iki pozisyon aynı ifadeye inebilir
        self.assertEqual([p["search_term"] for p in indeed], ["yazılım stajyer", "backend stajyer"])
        self.assertTrue(all(p["country_indeed"] == "Turkey" and p["location"] == "İstanbul" for p in indeed))
        # Indeed'de hours_old ile job_type birlikte kullanılamaz; LinkedIn job_type'ı desteklemiyor
        self.assertTrue(all("hours_old" not in p and p["job_type"] == "internship" for p in indeed))
        self.assertEqual([p["search_term"] for p in linkedin], ["Yazılım Stajyeri", "Backend Developer Intern"])
        self.assertTrue(all(p["location"] == "İstanbul, Türkiye" and p["hours_old"] == 720 and "job_type" not in p
                            for p in linkedin))
        self.assertLessEqual(sum(p["results_wanted"] for p in indeed), self.J.SITE_BASINA_SONUC)
        # Hiçbir çağrıda vekil sunucu yok
        self.assertFalse(any("proxies" in p for p in plan))
        uzaktan = self.J.arama_plani({**self.kriter, "konumlar": ["Uzaktan"]})
        self.assertTrue(all(p.get("is_remote") is True for p in uzaktan))
        self.assertEqual({p["location"] for p in uzaktan if p["site"] == "linkedin"}, {"Türkiye"})
        with self.assertRaisesRegex(KullaniciHatasi, "hedef pozisyon"):
            self.J.arama_plani({"hedef_pozisyonlar": []})

    def test_konum_ve_ayiklama(self):
        k = self.J.konum_ayristir
        self.assertEqual(k("İstanbul, T34, Türkiye"), ("İstanbul", "Türkiye"))
        self.assertEqual(k("Kağıthane, T34, Türkiye"), ("İstanbul", "Türkiye"))   # plaka kodu ili verir
        self.assertEqual(k("Ataşehir, Istanbul, Türkiye"), ("İstanbul", "Türkiye"))
        self.assertEqual(k("Türkiye"), (None, "Türkiye"))
        self.assertEqual(k("Greater Van")[1], None)                              # canlı denemede gelen Türkiye dışı ilan
        cevir = lambda **a: self.J.ilana_cevir(self.kayit(**a), self.kriter)
        ilan, neden = cevir()
        self.assertEqual(neden, "")
        self.assertEqual((ilan["kaynak_site"], ilan["kaynak_ilan_kimligi"], ilan["sehir"], ilan["is_turu"], ilan["basvuru_kanali"]),
                         ("indeed", "abc1", "İstanbul", "staj", "form"))
        self.assertIn("Doğrudan başvuru bağlantısı: https://kariyer.ornek.com.tr/ilan/1", ilan["metin"])
        self.assertIsNone(ilan["dil"])
        self.assertEqual(cevir(location="Greater Van")[1], "turkiye_disi")
        self.assertEqual(cevir(job_type="fulltime", title="Game Developer - New Grad")[1], "is_turu")
        self.assertEqual(cevir(job_type=None, title="Backend Developer")[1], "is_turu")   # staj aramasında türü belirsiz
        self.assertEqual(cevir(job_type=None, title="Android Developer Intern")[0]["is_turu"], "staj")
        self.assertEqual(cevir(job_type=None, title="International Sales")[1], "is_turu")  # "intern" geçse de staj değil
        self.assertEqual(cevir(date_posted="2000-01-01")[1], "eski")
        self.assertEqual(cevir(description=None)[1], "aciklama_yok")
        li, _ = cevir(id="li-4500237558", site="linkedin", job_url_direct=None, location="Ataşehir, Istanbul, Türkiye")
        self.assertEqual((li["kaynak_ilan_kimligi"], li["basvuru_kanali"]), ("4500237558", "linkedin"))

    def test_jobspy_ara_kaydeder_ve_degerlendirme_dosyasi_yazar(self):
        self.A.tercihler_kaydet({"arama": self.kriter})
        ham = {"kayitlar": [self.kayit(), self.kayit(),                                   # aynı ilan iki çağrıda
                            self.kayit(id="in-abc2", job_url="https://tr.indeed.com/viewjob?jk=abc2", company="Beta",
                                       date_posted="2000-01-01"),
                            self.kayit(id="li-9", site="linkedin", job_url="https://www.linkedin.com/jobs/view/9",
                                       company="Gama", title="Android Developer Intern", description=None,
                                       location="Ataşehir, Istanbul, Türkiye"),
                            self.kayit(id="li-10", site="linkedin", company="Delta", location="Greater Van")],
               "uyarilar": ["linkedin: job 9: response status code 429 (blocked: use a proxy)"], "engellenen": ["linkedin"]}
        planlar = []
        with mock.patch.object(self.J, "_calistir", side_effect=lambda p: planlar.append(p) or ham):
            with self.assertRaisesRegex(KullaniciHatasi, "Açık bir araştırma"):
                self.A.jobspy_ara(999)
            a = self.A.arastirma_baslat("anlik", {})["arastirma_id"]
            r = self.A.jobspy_ara(a)
        self.assertEqual(planlar[0][0]["search_term"], "Yazılım Stajyeri")        # kriter verilmezse tercihler
        self.assertEqual([(k["sirket"], k["kategori"], k["kaynak"]) for k in r["kaydedilen"]], [("Ornek Teknoloji", "oner", "jobspy")])
        self.assertEqual((r["kaydedilen"][0]["url"], r["kaydedilen"][0]["kaynak_site"]),
                         ("https://tr.indeed.com/viewjob?jk=abc1", "indeed"))   # tablonun altındaki bağlantı
        self.assertEqual(r["engellenen_siteler"], ["linkedin"])
        self.assertEqual([x["sirket"] for x in r["aciklamasi_alinamayan"]], ["Gama"])
        self.assertEqual((r["elenen"]["eski"], r["elenen"]["turkiye_disi"]), (1, 1))
        dosya = json.loads(Path(r["degerlendirme_dosyasi"]).read_text(encoding="utf-8"))
        self.assertEqual([(i["id"], i["sirket"]) for i in dosya], [(r["kaydedilen"][0]["ilan_id"], "Ornek Teknoloji")])
        self.assertIn("Python ve SQL", dosya[0]["metin"])
        self.assertNotIn("parmak_izi", dosya[0])
        # Aynı ilan ikinci kez gelirse kesin tekrar olarak tanınır (kaynak + kimlik)
        with mock.patch.object(self.J, "_calistir", return_value=ham):
            r2 = self.A.jobspy_ara(a)
        self.assertFalse(r2["kaydedilen"][0]["yeni"])
        # JobSpy hiçbir şey döndürmezse araç hata vermez, arama web kaynağıyla sürer
        with mock.patch.object(self.J, "_calistir", return_value={"kayitlar": [], "uyarilar": ["JobSpy 240 saniyede bitmedi; durduruldu"], "engellenen": []}):
            bos = self.A.jobspy_ara(a)
        self.assertEqual((bos["kaydedilen"], bos["degerlendirme_dosyasi"]), ([], None))
        self.assertIn("bitmedi", bos["uyarilar"][0])

    def test_calistirici_engelde_yeniden_denemez(self):
        """Bir site 429 verince o siteye bu aramada bir daha istek gönderilmez; vekil sunucu parametresi geçmez."""
        import pandas as pd
        from cv_orkestra import jobspy_calistir
        cagrilar = []

        def scrape_jobs(**kw):
            cagrilar.append(kw)
            if kw["site_name"] == ["linkedin"]:
                df = pd.DataFrame([{"id": "li-1", "site": "linkedin", "title": "Stajyer", "company": "A",
                                    "location": "Türkiye", "description": None, "date_posted": float("nan")}])
                df.attrs["warnings"] = {"linkedin": ["job 1: response status code 429 (blocked: use a proxy)"]}
                return df
            return pd.DataFrame([{"id": "in-1", "site": "indeed", "title": "Stajyer", "company": "B",
                                  "location": "İstanbul, T34, Türkiye", "description": "metin"}])

        sahte = type(sys)("jobspy")
        sahte.scrape_jobs = scrape_jobs
        with tempfile.TemporaryDirectory() as k:
            girdi, cikti = Path(k) / "g.json", Path(k) / "c.json"
            girdi.write_text(json.dumps({"aramalar": [
                {"site": "linkedin", "search_term": "a", "proxies": ["1.2.3.4:80"]}, {"site": "linkedin", "search_term": "b"},
                {"site": "indeed", "search_term": "c"}]}), encoding="utf-8")
            with mock.patch.dict(sys.modules, {"jobspy": sahte}), mock.patch.object(sys, "argv", ["x", str(girdi), str(cikti)]):
                self.assertEqual(jobspy_calistir.main(), 0)
            sonuc = json.loads(cikti.read_text(encoding="utf-8"))
        self.assertEqual([c["site_name"] for c in cagrilar], [["linkedin"], ["indeed"]])   # ikinci LinkedIn çağrısı yok
        self.assertFalse(any("proxies" in c for c in cagrilar))
        self.assertEqual(sonuc["engellenen"], ["linkedin"])
        self.assertEqual([r["company"] for r in sonuc["kayitlar"]], ["A", "B"])
        self.assertIsNone(sonuc["kayitlar"][0]["date_posted"])                            # NaN → null

    @unittest.skipUnless(os.environ.get("CVO_GERCEK_JOBSPY") == "1", "gerçek ağ isteği: CVO_GERCEK_JOBSPY=1")
    def test_gercek_indeed_turkiye(self):
        ham = self.J._calistir([{"site": "indeed", "search_term": "yazılım stajyer", "location": "İstanbul",
                                 "country_indeed": "Turkey", "job_type": "internship", "results_wanted": 3}])
        self.assertTrue(ham["kayitlar"], ham["uyarilar"])
        ilan, neden = self.J.ilana_cevir(ham["kayitlar"][0], {"is_turleri": ["staj"]})
        self.assertEqual((neden, ilan["ulke"]), ("", "Türkiye"))


if __name__ == "__main__":
    unittest.main()
