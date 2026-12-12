"""Yapı testleri: yalnızca standart kütüphane, ağ ve e-posta yok.

Çalıştırma (cv-orkestra/sunucu klasöründen):
    python -X utf8 -m unittest discover -s testler -v
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SUNUCU = Path(__file__).resolve().parents[1]
EKLENTI = SUNUCU.parent
PROJE = EKLENTI.parent
sys.path.insert(0, str(SUNUCU / "src"))

from cv_orkestra import araclar, ayarlar, hooklar, veritabani  # noqa: E402

TASARIM_02 = PROJE / "tasarim" / "02-veri-modeli.md"
TASARIM_03 = PROJE / "tasarim" / "03-teknik-secimler.md"


def hook_girdisi(arac: str, izin_modu: str = "default", **girdi) -> dict:
    return {
        "session_id": "test",
        "hook_event_name": "PreToolUse",
        "tool_name": arac,
        "tool_input": girdi,
        "permission_mode": izin_modu,
    }


def karar(sonuc: dict) -> str:
    return sonuc["hookSpecificOutput"]["permissionDecision"]


EKLENTI_ONEK = "mcp__plugin_cv-orkestra_cv-orkestra__"
PLANLI_ONEK = "mcp__cvo-planli__"


class SemaTestleri(unittest.TestCase):
    def test_sema_tasarim_belgesiyle_ayni(self):
        if not TASARIM_02.exists():
            self.skipTest("tasarim klasörü yok")
        md = TASARIM_02.read_text(encoding="utf-8")
        beklenen = re.search(r"```sql\n(--.*?CREATE TABLE planli_arama.*?)```", md, re.S).group(1)
        self.assertEqual(veritabani.sema_metni(), beklenen, "sema.sql ile 02-veri-modeli.md ayrıştı")

    def test_bos_veritabani_kurulur_ve_ikinci_acilis_bozmaz(self):
        with tempfile.TemporaryDirectory() as klasor:
            yol = Path(klasor) / "t.sqlite"
            b = veritabani.ac(yol)
            self.assertEqual(b.execute("PRAGMA user_version").fetchone()[0], veritabani.SEMA_SURUMU)
            self.assertEqual(b.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(b.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            tablolar = {r[0] for r in b.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for t in ("ilan", "basvuru", "belge", "gonderim_paketi", "onay_talebi", "onay", "gonderim"):
                self.assertIn(t, tablolar)
            b.close()
            b = veritabani.ac(yol)  # ikinci açılış şemayı yeniden kurmaya çalışmaz
            b.close()

    def test_surumsuz_tablolu_veritabani_reddedilir(self):
        with tempfile.TemporaryDirectory() as klasor:
            yol = Path(klasor) / "t.sqlite"
            c = sqlite3.connect(yol)
            c.execute("CREATE TABLE yabanci(x)")
            c.commit()
            c.close()
            with self.assertRaises(RuntimeError):
                veritabani.ac(yol)

    def test_yeni_surumlu_veritabani_reddedilir(self):
        with tempfile.TemporaryDirectory() as klasor:
            yol = Path(klasor) / "t.sqlite"
            c = sqlite3.connect(yol)
            c.execute(f"PRAGMA user_version = {veritabani.SEMA_SURUMU + 1}")
            c.close()
            with self.assertRaises(RuntimeError):
                veritabani.ac(yol)


class AyarTestleri(unittest.TestCase):
    def test_mod(self):
        self.assertEqual(ayarlar.mod({}), ayarlar.ETKILESIMLI)
        self.assertEqual(ayarlar.mod({"CV_ORKESTRA_MOD": "etkilesimli"}), ayarlar.ETKILESIMLI)
        self.assertEqual(ayarlar.mod({"CV_ORKESTRA_MOD": "planli"}), ayarlar.PLANLI)
        # Tanınmayan değer kısıtlayıcı moda düşer
        self.assertEqual(ayarlar.mod({"CV_ORKESTRA_MOD": "bilinmeyen"}), ayarlar.PLANLI)
        self.assertEqual(ayarlar.mod({"CV_ORKESTRA_MOD": ""}), ayarlar.PLANLI)

    def test_veri_klasoru_gecersiz_kilma(self):
        self.assertEqual(ayarlar.veri_klasoru({"CV_ORKESTRA_VERI": "X:/deneme"}), Path("X:/deneme"))
        self.assertEqual(
            ayarlar.veritabani_yolu({"CV_ORKESTRA_VERI": "X:/deneme"}), Path("X:/deneme/cv-orkestra.sqlite")
        )

    def test_veri_klasoru_belgeler_altinda(self):
        yol = ayarlar.veri_klasoru({})
        self.assertEqual(yol.name, "CV Orkestra")
        self.assertTrue(yol.is_absolute())

    def test_klasorleri_olustur(self):
        with tempfile.TemporaryDirectory() as klasor:
            ayarlar.klasorleri_olustur(Path(klasor))
            for alt in ayarlar.ALT_KLASORLER:
                self.assertTrue((Path(klasor) / alt).is_dir(), alt)


class AracKaydiTestleri(unittest.TestCase):
    def test_kayit_tasarim_tablosuyla_ayni(self):
        if not TASARIM_03.exists():
            self.skipTest("tasarim klasörü yok")
        md = TASARIM_03.read_text(encoding="utf-8")
        tablo = re.search(r"\*\*Sunucunun araçları:\*\*\s*\n((?:\|.*\n)+)", md).group(1)
        beklenen = set()
        for satir in tablo.splitlines()[2:]:
            hucre = satir.split("|")[2]
            beklenen |= set(re.findall(r"`([a-z_]+)`", hucre))
        self.assertEqual(set(araclar.KAYIT), beklenen)

    def test_planli_mod_tasarim_tablosuyla_ayni(self):
        planli = {a.ad for a in araclar.secili_araclar(ayarlar.PLANLI)}
        self.assertEqual(
            planli,
            {
                "profil_oku", "tercihler_oku",
                "arastirma_baslat", "arastirma_bitir",
                "ilanlari_kaydet", "jobspy_ara", "ilan_listele", "degerlendirme_kaydet",  # jobspy_ara: C68
            },
        )

    def test_planli_modda_onay_ve_gonderim_yok(self):
        planli = {a.ad for a in araclar.secili_araclar(ayarlar.PLANLI)}
        for ad in ("paket_olustur", "onay_kaydet", "eposta_gonder", "gmail_durumu"):
            self.assertNotIn(ad, planli)
        with self.assertRaises(ValueError):
            araclar.arac(araclar.ONAY_GONDERIM, planli=True)

    def test_etkilesimli_modda_hepsi(self):
        self.assertEqual(len(araclar.secili_araclar(ayarlar.ETKILESIMLI)), len(araclar.KAYIT))

    def test_her_aracin_aciklamasi_var(self):
        for a in araclar.KAYIT.values():
            self.assertTrue(a.aciklama, a.ad)

    def test_komut_ve_skill_yalnizca_var_olan_araclari_anar(self):
        bilinen_disi = {
            "eksik_alanlar", "kullaniciya_sorulacaklar", "sonuc_belirsiz", "basvuru_adresi",
            "cv_tex_j2", "ats_uyarisi",
            # profil_taslak_kaydet parametreleri ve yanıt alanları (C31)
            "onceki_profilden_tamamla", "korunacak_kayitlar", "onceki_profilden_tasinan",
            "ceviri_yeniden_sorulacak", "taslakta_olmayan_onayli_kayitlar",
            # profil_taslak_kaydet yanıt alanları (C32)
            "degisiklik_yok", "profil_surumu", "birlikte_gelen_beceriler",
            # C33: yanıt alanları ve durum adları
            "belge_kimlikleri", "atlananlar", "onaydan_once_sorulacak", "ilan_kimlikleri", "arastirma_id",
            "elle_basvurulacak", "ilan_id", "taslak_surumu",
            # C62: yanıt alanları (paket_olustur, sablon_listele, pdf_incele)
            "imza_profilden_olusturuldu", "sorulacak_kendi_sablonlar", "son_sayfa_satir",
            # C66: profil_taslak_kaydet yanıt alanı
            "gosterilecek_degisiklikler",
            # C67: gecmis yanıt alanları
            "basvuru_tarihi", "deneme_gonderimleri",
            # C68: jobspy_ara yanıt alanları
            "degerlendirme_dosyasi", "aciklamasi_alinamayan", "ilan_ozeti",
        }
        metinler = list((EKLENTI / "commands").glob("*.md")) + [EKLENTI / "skills" / "cv-orkestra" / "SKILL.md"]
        for dosya in metinler:
            for ad in re.findall(r"`([a-z]+(?:_[a-z]+)+)`", dosya.read_text(encoding="utf-8")):
                if ad in bilinen_disi:
                    continue
                self.assertIn(ad, araclar.KAYIT, f"{dosya.name}: `{ad}` adlı araç yok")


class HookTestleri(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hooks_json = json.loads((EKLENTI / "hooks" / "hooks.json").read_text(encoding="utf-8"))

    def eslestiriciler(self) -> dict[str, str]:
        sonuc = {}
        for grup in self.hooks_json["hooks"]["PreToolUse"]:
            for h in grup["hooks"]:
                sonuc[h["args"][-1]] = grup["matcher"]
                # Güvenlik hook'ları çökerse çağrı engellenir; web-okuma yalnızca izin verir, çökerse
                # karar vermez (kullanıcı yine sorulur), bu yüzden engellemez.
                beklenen = None if h["args"][-1] in hooklar.ENGELLEMEYEN else "block"
                self.assertEqual(h.get("onFailure"), beklenen, h["args"][-1])
        return sonuc

    def test_hooks_json_kodla_ayni(self):
        e = self.eslestiriciler()
        self.assertEqual(e["onay"], hooklar.ESLESTIRICI_ONAY)
        self.assertEqual(e["gonderim"], hooklar.ESLESTIRICI_GONDERIM)
        self.assertEqual(e["gmail-koruma"], hooklar.ESLESTIRICI_GMAIL)
        self.assertEqual(e["web-okuma"], hooklar.ESLESTIRICI_WEB)
        self.assertEqual(set(e), set(hooklar.HOOKLAR))

    def test_eklenti_araclari_yalnizca_guvenli_listeye_izin_verir(self):
        """C41: eklentinin her aracı için izin penceresi çıkıyordu; riskli olanlar sorulmaya devam eder."""
        e = self.eslestiriciler()
        self.assertEqual(e["eklenti-araclari"], hooklar.ESLESTIRICI_EKLENTI)
        self.assertEqual(hooklar.EKLENTI_ONEK, EKLENTI_ONEK)
        # İki küme ayrık ve birlikte bütün araçları kapsar: yeni bir araç bilinçli olarak sınıflanmalı
        self.assertFalse(hooklar.OTOMATIK_ARACLAR & hooklar.SORULAN_ARACLAR)
        self.assertEqual(hooklar.OTOMATIK_ARACLAR | hooklar.SORULAN_ARACLAR, set(araclar.KAYIT))
        # Riskli adımlar asla otomatik değil
        for ad in ("onay_kaydet", "eposta_gonder", "deneme_gonder", "tumunu_sil", "basvuru_sil",
                   "planli_arama_kaydet", "planli_arama_sil", "fotograf_sil", "belirsiz_sonucu_coz"):
            self.assertIn(ad, hooklar.SORULAN_ARACLAR)
        # C60 (canlı deneme #4, kullanıcı kararı): profil onayı yalnızca K1 seçenekli sorusuyla alınır; izin
        # penceresi aynı onayı ikinci kez (yalnızca taslak sürüm numarasıyla) istiyordu
        self.assertIn("profil_onayla", hooklar.OTOMATIK_ARACLAR)
        for dosya in ("profil.md", "github.md"):
            metin = (EKLENTI / "commands" / dosya).read_text(encoding="utf-8")
            kural = next(s for s in metin.splitlines() if "`profil_onayla`" in s and "Onaylıyorum" in s)
            self.assertIn("izin penceresi açılmaz", kural, dosya)
            self.assertIn("`profil_onayla` çağırma", kural, dosya)
        for ad in araclar.KAYIT:
            for mod in ("default", "acceptEdits"):
                s = hooklar.eklenti_araclari_hook(hook_girdisi(EKLENTI_ONEK + ad, mod))
                if ad in hooklar.OTOMATIK_ARACLAR:
                    self.assertEqual(karar(s), "allow", (ad, mod))
                else:
                    self.assertEqual(s, {}, (ad, mod))
            # plan modu ve diğer modlar aşılmaz; planlı oturumun adları ve başka sunucular etkilenmez
            for mod in ("plan", "auto", "bypassPermissions", "dontAsk", None):
                self.assertEqual(hooklar.eklenti_araclari_hook(hook_girdisi(EKLENTI_ONEK + ad, mod)), {}, (ad, mod))
            self.assertEqual(hooklar.eklenti_araclari_hook(hook_girdisi(PLANLI_ONEK + ad, "default")), {})
            self.assertEqual(hooklar.eklenti_araclari_hook(hook_girdisi("mcp__baska__" + ad, "default")), {})
        p = self._komut(["eklenti-araclari"], b"{bozuk")
        self.assertEqual((p.returncode, p.stdout), (0, b"{}"))

    def test_web_okuma_yalnizca_ilan_arastiricisina_izin_verir(self):
        """C40: ilan-arastirici'nin her web araması ve sayfa açışı için izin penceresi çıkıyordu."""
        e = self.eslestiriciler()
        for arac in ("WebSearch", "WebFetch"):
            self.assertTrue(re.fullmatch(e["web-okuma"], arac))
            for ajan in ("cv-orkestra:ilan-arastirici", "ilan-arastirici"):
                g = {"tool_name": arac, "agent_type": ajan, "permission_mode": "default"}
                self.assertEqual(karar(hooklar.web_okuma_hook(g)), "allow", (arac, ajan))
            # Ana oturum, başka ajanlar ve başka eklentilerin aynı adlı ajanları: karar yok
            for ajan in (None, "", "Explore", "cv-orkestra:cv-yazari", "baska-eklenti:ilan-arastirici"):
                g = {"tool_name": arac, "permission_mode": "default"}
                if ajan is not None:
                    g["agent_type"] = ajan
                self.assertEqual(hooklar.web_okuma_hook(g), {}, (arac, ajan))
        # Aynı ajan başka bir araç çağırırsa izin verilmez
        for arac in ("Bash", "Read", "mcp__x__eposta_gonder"):
            self.assertEqual(hooklar.web_okuma_hook({"tool_name": arac, "agent_type": "cv-orkestra:ilan-arastirici"}), {})
        self.assertFalse(re.fullmatch(e["web-okuma"], "Bash"))
        # Bozuk girdi engellemez: karar yok, çıkış 0
        for girdi in (b"{bozuk", b"[]"):
            p = self._komut(["web-okuma"], girdi)
            self.assertEqual((p.returncode, p.stdout), (0, b"{}"), girdi)
        p = self._komut(["web-okuma"], json.dumps({"tool_name": "WebFetch", "agent_type": "cv-orkestra:ilan-arastirici"}).encode())
        self.assertEqual(karar(json.loads(p.stdout)), "allow")

    def test_eslestirici_kapsami(self):
        e = self.eslestiriciler()

        def tetiklenen(arac):
            return {tur for tur, desen in e.items() if re.fullmatch(desen, arac)}

        self.assertEqual(tetiklenen(EKLENTI_ONEK + "onay_kaydet"), {"onay", "eklenti-araclari"})
        self.assertEqual(tetiklenen(PLANLI_ONEK + "onay_kaydet"), {"onay"})
        self.assertEqual(tetiklenen(EKLENTI_ONEK + "eposta_gonder"), {"gonderim", "eklenti-araclari"})
        self.assertEqual(tetiklenen(EKLENTI_ONEK + "cv_olustur"), {"eklenti-araclari"})
        self.assertEqual(tetiklenen(PLANLI_ONEK + "ilanlari_kaydet"), set())
        self.assertEqual(tetiklenen("mcp__claude_ai_Gmail__send_message"), {"gmail-koruma"})
        self.assertEqual(tetiklenen("mcp__gmail__create_draft"), {"gmail-koruma"})
        self.assertEqual(tetiklenen("mcp__google-workspace__reply_to_message"), {"gmail-koruma"})
        self.assertEqual(tetiklenen("mcp__claude_ai_Gmail__search_threads"), set())
        # Kendi araçlarımızın hiçbiri Gmail koruma hook'una takılmaz
        for ad in araclar.KAYIT:
            self.assertNotIn("gmail-koruma", tetiklenen(EKLENTI_ONEK + ad), ad)

    def test_gmail_koruma_her_zaman_reddeder(self):
        for mod in ("default", "acceptEdits", "bypassPermissions", "dontAsk"):
            self.assertEqual(karar(hooklar.gmail_koruma_hook(hook_girdisi("mcp__gmail__send_message", mod))), "deny")
        self.assertEqual(karar(hooklar.gmail_koruma_hook(hook_girdisi("tuhaf_ad"))), "deny")

    def test_onay_ve_gonderim_izin_modu(self):
        for tur, ad in (("onay", "onay_kaydet"), ("gonderim", "eposta_gonder")):
            hook = hooklar.HOOKLAR[tur]
            for mod in ("bypassPermissions", "dontAsk", "auto", "plan", None):
                s = hook(hook_girdisi(EKLENTI_ONEK + ad, mod))
                self.assertEqual(karar(s), "deny", (tur, mod))
                self.assertIn("izin penceresini", s["hookSpecificOutput"]["permissionDecisionReason"])

    def test_onay_ve_gonderim_planli_modda_reddedilir(self):
        for tur, ad in (("onay", "onay_kaydet"), ("gonderim", "eposta_gonder")):
            s = hooklar.HOOKLAR[tur](hook_girdisi(PLANLI_ONEK + ad, "default"))
            self.assertEqual(karar(s), "deny")
            self.assertIn("Planlı modda", s["hookSpecificOutput"]["permissionDecisionReason"])

    def test_veritabani_yoksa_onay_ve_gonderim_reddedilir(self):
        # Kayıtlı paket/onay yoksa izinli modda da hiçbir şey onaylanmaz ya da gönderilmez
        with tempfile.TemporaryDirectory() as klasor, mock.patch.dict(os.environ, {"CV_ORKESTRA_VERI": klasor}):
            for mod in ("default", "acceptEdits"):
                s = hooklar.onay_hook(hook_girdisi(EKLENTI_ONEK + "onay_kaydet", mod, paket_kimlikleri=[1]))
                self.assertEqual(karar(s), "deny")
                s = hooklar.gonderim_hook(hook_girdisi(EKLENTI_ONEK + "eposta_gonder", mod, basvuru_id=1, onay_id=1))
                self.assertEqual(karar(s), "deny")
            self.assertFalse((Path(klasor) / "cv-orkestra.sqlite").exists(), "hook veritabanı oluşturmamalı")

    def _komut(self, args, girdi: bytes):
        return subprocess.run(
            # hooks.json ile aynı biçim: paket kurulmadan, yalıtılmış modda betik olarak
            [sys.executable, "-I", "src/cv_orkestra/hooklar.py", *args],
            input=girdi, capture_output=True, cwd=SUNUCU, timeout=30,
        )

    def test_hooks_json_betik_olarak_ortamsiz_calisir(self):
        for grup in self.hooks_json["hooks"]["PreToolUse"]:
            for h in grup["hooks"]:
                self.assertEqual(h["command"], "uv")
                self.assertEqual(
                    h["args"][:-1],
                    ["run", "--no-project", "--directory", "${CLAUDE_PLUGIN_ROOT}/sunucu",
                     "python", "-I", "src/cv_orkestra/hooklar.py"],
                )
        # Hook, bağımlılıklar kurulmadan (uv --no-project) çalışır: yalnızca standart kütüphaneye
        # dayanan paket modüllerini içe aktarabilir
        izinli = {"__init__", "ayarlar", "veritabani", "ortak", "paket_ozeti"}
        kod = ("import sys, runpy; sys.argv=['x']; "
               "import importlib.util as u; s=u.spec_from_file_location('h', 'src/cv_orkestra/hooklar.py'); "
               "m=u.module_from_spec(s); s.loader.exec_module(m); "
               "print(sorted(k for k in sys.modules if k.startswith('cv_orkestra') or k in "
               "('jinja2','pymupdf','mcp','keyring','google','docx')))")
        p = subprocess.run([sys.executable, "-I", "-c", kod], capture_output=True, text=True, cwd=SUNUCU, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        yuklenen = {m.split(".", 1)[1] if "." in m else "__init__" for m in eval(p.stdout)}
        self.assertLessEqual(yuklenen, izinli, yuklenen - izinli)

    def test_komut_satiri_json_cikti(self):
        girdi = json.dumps(hook_girdisi("mcp__gmail__send_message", "default", konu="Başvuru — İş")).encode("utf-8")
        p = self._komut(["gmail-koruma"], girdi)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(karar(json.loads(p.stdout)), "deny")

    def test_bozuk_girdi_engeller(self):
        for args, girdi in ((["onay"], b"{bozuk"), (["onay"], b"[]"), (["bilinmeyen"], b"{}"), ([], b"{}")):
            p = self._komut(args, girdi)
            self.assertEqual(p.returncode, 2, (args, girdi))


class SunucuKayitTestleri(unittest.TestCase):
    """mcp paketi gerekmeden, sahte sunucuyla araç kaydını sınar."""

    class SahteSunucu:
        def __init__(self):
            self.araclar = {}

        def add_tool(self, fn, name, description):
            self.araclar[name] = (fn, description)

    class AracHatasi(Exception):
        pass

    def test_kullanici_hatasi_okunur_hataya_cevrilir(self):
        from cv_orkestra import sunucu
        from cv_orkestra.ortak import KullaniciHatasi
        s = self.SahteSunucu()
        sunucu.araclari_kaydet(s, ayarlar.PLANLI, self.AracHatasi)
        self.assertNotIn("eposta_gonder", s.araclar)
        self.assertTrue(s.araclar["profil_oku"][1])

        def kural_ihlali():
            raise KullaniciHatasi("onay yok")

        def beklenmeyen():
            raise RuntimeError("iç hata")

        with self.assertRaisesRegex(self.AracHatasi, "onay yok"):
            sunucu._kullanici_hatasina_cevir(kural_ihlali, self.AracHatasi)()
        with self.assertRaises(RuntimeError):  # iç hatalar ayrıntısıyla modele sızmaz (SDK gizler)
            sunucu._kullanici_hatasina_cevir(beklenmeyen, self.AracHatasi)()

        # C34 (B11): ajanın gönderdiği değerden doğan veritabanı ve tür hataları modele mesajıyla ulaşır
        import sqlite3

        def kisit():
            raise sqlite3.IntegrityError("CHECK constraint failed: oncelik IN ('yuksek','orta','dusuk')")

        def tur_hatasi():
            raise TypeError("object of type 'NoneType' has no len()")

        with self.assertRaisesRegex(self.AracHatasi, "veritabanı kuralına uymuyor.*oncelik"):
            sunucu._kullanici_hatasina_cevir(kisit, self.AracHatasi)()
        with self.assertRaisesRegex(self.AracHatasi, "Beklenmeyen değer türü.*NoneType"):
            sunucu._kullanici_hatasina_cevir(tur_hatasi, self.AracHatasi)()

    def test_imza_korunur(self):
        import inspect
        from cv_orkestra import sunucu
        s = self.SahteSunucu()
        sunucu.araclari_kaydet(s, ayarlar.ETKILESIMLI, self.AracHatasi)
        imza = inspect.signature(s.araclar["eposta_gonder"][0])
        self.assertEqual(list(imza.parameters), ["basvuru_id", "onay_id"])


class EklentiDosyaTestleri(unittest.TestCase):
    def test_json_dosyalari_gecerli(self):
        for yol in (".claude-plugin/plugin.json", ".mcp.json", "hooks/hooks.json"):
            json.loads((EKLENTI / yol).read_text(encoding="utf-8"))

    def test_mcp_json_betik_adi_pyproject_ile_ayni(self):
        mcp = json.loads((EKLENTI / ".mcp.json").read_text(encoding="utf-8"))
        betik = mcp["mcpServers"]["cv-orkestra"]["args"][-1]
        pyproject = (SUNUCU / "pyproject.toml").read_text(encoding="utf-8")
        for ad in (betik, "cvo-hook", "cv-orkestra-kurulum"):
            self.assertRegex(pyproject, rf'(?m)^{re.escape(ad)} = "cv_orkestra\.')

    def test_ajanlarda_yazma_ve_mcp_araci_yok(self):
        yasak = {"Write", "Edit", "Bash", "NotebookEdit"}
        for dosya in (EKLENTI / "agents").glob("*.md"):
            on = dosya.read_text(encoding="utf-8").split("---")[1]
            araclar_satiri = re.search(r"(?m)^tools:\s*(.+)$", on)
            self.assertIsNotNone(araclar_satiri, f"{dosya.name}: tools listesi yok (İ7)")
            listesi = {t.strip() for t in araclar_satiri.group(1).split(",")}
            self.assertFalse(listesi & yasak, dosya.name)
            self.assertFalse([t for t in listesi if t.startswith("mcp__")], dosya.name)

    def test_ilk_kullanimda_ornek_yol_kisisel_bilgi_icermez(self):
        # Canlı deneme #2 (C59): profil yokken örnek yol olarak kullanıcının adını içeren uydurma bir dosya adı gösterildi.
        profil = (EKLENTI / "commands" / "profil.md").read_text(encoding="utf-8")
        adim = profil[profil.index("Profil yoksa (ilk kullanım)"):]
        adim = adim.splitlines()[0]
        for parca in ("PDF, DOCX, TXT ve MD", "sürükleyip bırakabilir", "genel bir yol", "kullanıcının adını",
                      "dosya adı uydurma"):
            self.assertIn(parca, adim)

    def test_teknoloji_projeye_profilde_birlikteyse_baglanir(self):
        # Canlı deneme #10 (C56): özet PostgreSQL'i yalnızca Java projesinde geçerken Python projelerine bağladı.
        yazar = (EKLENTI / "agents" / "cv-yazari.md").read_text(encoding="utf-8")
        kural = yazar[yazar.index("**Teknolojiyi bir projeye"):]
        kural = kural.splitlines()[0]
        for parca in ("profilde birlikte geçiyorsa", "yalnızca beceri olarak", "birleşik genellemeler", "özet için de",
                      "`ozet.kaynaklar`"):
            self.assertIn(parca, kural)
        denetci = (EKLENTI / "agents" / "icerik-denetcisi.md").read_text(encoding="utf-8")
        self.assertIn("teknoloji–proje/iş eşleşmesini", denetci)
        self.assertIn("Özet dahil", denetci)

    def test_disa_aktarim_aciklamalari_c44_ile_tutarli(self):
        # Canlı deneme #1 (C54): tumunu_sil açıklaması C44 öncesini anlatıyordu ("dışa aktarım dosyaları da silinir").
        sil, aktar = araclar.KAYIT["tumunu_sil"].aciklama, araclar.KAYIT["disa_aktar"].aciklama
        for metin in (sil, aktar):
            self.assertIn("CV Orkestra Dışa Aktarım", metin)
            self.assertNotIn("disa-aktarim/", metin)
        self.assertIn("SİLİNMEZ", sil)
        self.assertNotRegex(sil, r"dışa aktarım[^.]*silinir")
        self.assertNotIn("disa-aktarim", ayarlar.ALT_KLASORLER)
        veri_komutu = (EKLENTI / "commands" / "veri.md").read_text(encoding="utf-8")
        self.assertIn("arşivlerinin silinmeyeceğini", veri_komutu)

    def test_deneme_gonderimi_kanal_degistirmeden(self):
        # 11 Ara 2026 canlı deneme #13 (C51): kendine deneme için kanal e-postaya çevrildi, başvuru "gönderildi" oldu
        skill = (EKLENTI / "skills" / "cv-orkestra" / "SKILL.md").read_text(encoding="utf-8")
        gonder = (EKLENTI / "commands" / "gonder.md").read_text(encoding="utf-8")
        for parca in ("`deneme_gonder(<basvuru_id>, <alıcı>)`", "kanalı e-postaya çevirme", "kullanıcının yazdığı adres",
                      "durumu ve kanalı değişmez"):
            self.assertIn(parca, skill)
        self.assertIn("`deneme_gonder(", gonder)
        self.assertIn("deneme_gonder", araclar.KAYIT)

    def test_kapali_sorular_secenekli_sorulur(self):
        # 11 Ara 2026 (C46): evet/hayır ve sabit seçenekli sorular yazdırılmıyor, AskUserQuestion ile oklarla seçiliyor;
        # gönderim onayı, kalıcı silme ve numaralı ilan seçimi yazılı kalıyor.
        skill = (EKLENTI / "skills" / "cv-orkestra" / "SKILL.md").read_text(encoding="utf-8")
        kural = skill[skill.index("## 7. Seçenekli sorular"):]
        for parca in ("`AskUserQuestion`", "\"Diğer\"", "`multiSelect`", "en fazla 4", "Seçenekli SORMA",
                      "Gönderim onayı (K4)", "onay sayılmaz", "`TÜMÜNÜ SİL`", "**İlan seçimi (§3, C62):**", "Planlı mod"):
            self.assertIn(parca, kural, f"SKILL §7'de yok: {parca}")
        # C50 (canlı deneme #3): kullanıcı bir pencereyi Esc ile kapatınca orkestra oturumun geri kalanında (komut
        # değişse de) hiç AskUserQuestion açmadı, 11 soruyu yazıyla sordu. Kapatma yalnızca o soruyu geri çevirir.
        esc = kural[kural.index("Kullanıcı pencereyi kapatırsa"):kural.index("Yarı açık sorular")]
        for parca in ("yalnızca o soruyu", "hemen yeniden açma", "**Sonraki** kapalı uçlu soruları yine `AskUserQuestion`",
                      "komut değişince de", "kendi sözleriyle"):
            self.assertIn(parca, esc, f"SKILL §7 Esc kuralında yok: {parca}")
        isaretli = {
            "profil.md": ["Bu CV'nin tasarımını şablon olarak da ekleyeyim mi?", "Profilde kalsın mı?",
                          "\"Onaylıyorum\" / \"Düzeltmem var\"", "GitHub hesabım yok", "Profilin hazır. Şimdi ne yapalım?"],
            "ilan-ara.md": ["Bu kriterlerle arayayım mı?", "Nasıl ilanlar arayalım?"],
            "sablon-ekle.md": ["\"Kaydet ve varsayılan yap\""],
            "cv-hazirla.md": ["Kanal, adres ve şablon sorularını", "\"Başka ilanlar için CV hazırla\""],
            "basvurdum.md": ["Kanal bilinmiyorsa"],
            # C65 (C64 canlı deneme #1): /veri işlem türünü numaralı liste olarak yazıyla sordu.
            "veri.md": ["Ne yapmak istiyorsun?"],
            "github.md": ["`tur` (kisisel | ekip | ders | staj)", "Hazır bir iskelet, şablon ya da örnek kod kullandın mı?"],
        }
        for dosya, sorular in isaretli.items():
            metin = (EKLENTI / "commands" / dosya).read_text(encoding="utf-8")
            for soru in sorular:
                i = metin.index(soru)
                satir_basi = metin.rfind("\n", 0, i)
                onceki_satir_basi = metin.rfind("\n", 0, satir_basi)  # alıntı soru bir alt satırda olabilir
                cumle = metin[onceki_satir_basi:metin.find("\n", i)]
                self.assertIn("§7", cumle, f"{dosya}: '{soru}' seçenekli sor olarak işaretlenmemiş")
        gonder = (EKLENTI / "commands" / "gonder.md").read_text(encoding="utf-8")
        self.assertIn("seçenekli soru (`AskUserQuestion`) ile sorma", gonder)
        veri = (EKLENTI / "commands" / "veri.md").read_text(encoding="utf-8")
        self.assertIn("onayı **yazılı** al (seçenekli sorma", veri)

    def test_k1_oncesi_eklemeler_gosterilir(self):
        """C66 (C64 canlı deneme #6): GitHub'dan eklenen projeler gösterilmeden K1 soruldu."""
        profil = (EKLENTI / "commands" / "profil.md").read_text(encoding="utf-8")
        k1 = profil[profil.index("- **K1 (tek onay):**"):]
        k1 = k1[:k1.index("\n")]
        for parca in ("**Önce göster, sonra sor (C66):**", "`gosterilecek_degisiklikler`", "CV maddeleri ve teknolojiler",
                      "Bu mesajı yazmadan onay penceresini açma", "seçenek açıklaması bunun yerine geçmez"):
            self.assertIn(parca, k1, f"profil.md K1'de yok: {parca}")
        github = (EKLENTI / "commands" / "github.md").read_text(encoding="utf-8")
        ic_mod = github[github.index("**Profil akışının içinden (C61):**"):]
        self.assertIn("Eklemeleri göstermeyi atlama", ic_mod[:ic_mod.index("\n")])
        self.assertIn("soru penceresi yerine geçmez (C66)", github)

    def test_ilan_ozeti_ve_baglanti_gosterilir(self):
        """C68 (12 Aralık, kullanıcı isteği): JobSpy ilanlarının metni yalnızca dosyaya yazılıyordu; kullanıcı ilanların
        sohbette görünmesini istedi: tablonun altında kısa özet ve bağlantı."""
        ilan_ara = (EKLENTI / "commands" / "ilan-ara.md").read_text(encoding="utf-8")
        ozet = ilan_ara[ilan_ara.index("**İlan özetleri (C68"):]
        ozet = ozet[:ozet.index("\n")]
        for parca in ("`ilan_ozeti`", "ilan bağlantısı", "`kaydedilen[].url`", "`ilan_getir`"):
            self.assertIn(parca, ozet)
        ajan = (EKLENTI / "agents" / "uygunluk-degerlendirici.md").read_text(encoding="utf-8")
        self.assertIn('"ilan_ozeti": "…"', ajan)
        self.assertIn("yalnızca ilandaki bilgiyle", ajan)

    def test_soru_penceresinden_once_gosterilir(self):
        """C67 (C64 canlı deneme #8, #9, #14): kriter bloğu, ilan listesi, şablon önizlemesi, CV hazır özeti ve geçmiş
        sohbete yazılmadan doğrudan soru penceresi açıldı; kullanıcı yalnızca Claude Code'un otomatik özet satırını gördü.
        Kullanıcı önerisi: listeler tabloyla gösterilsin."""
        skill = (EKLENTI / "skills" / "cv-orkestra" / "SKILL.md").read_text(encoding="utf-8")
        kural = skill[skill.index("- **Önce göster, sonra sor (C67):**"):skill.index("- **Birden çok soru:**")]
        for parca in ("**metin olarak yaz**", "araç çağrısından önce", "kısa özet satırını", "yerine geçmez",
                      "kendin okumuş olman", "kriter bloğu", "ilan tablosu", "önizleme PDF'inin tam yolu",
                      "CV hazır özeti", "geçmiş tablosu"):
            self.assertIn(parca, kural, f"SKILL §7 'Önce göster' kuralında yok: {parca}")
        s3 = skill[skill.index("## 3. Numaralar"):skill.index("## 4.")]
        tablo = s3[s3.index("**Listeler tabloyla (C67):**"):]
        for parca in ("**Markdown tablosuyla**", "`gosterim_kaydet`", "No · Şirket · Pozisyon · Konum / çalışma biçimi · Uyum",
                      "No · Şirket · Pozisyon · Kanal · Durum · Tarih · CV sürümü · Not",
                      "No · Şirket · Pozisyon · Kanal · Durum · Son başvuru · Not", "okunur Türkçe"):
            self.assertIn(parca, tablo, f"SKILL §3 tablo kuralında yok: {parca}")
        s8 = skill[skill.index("## 8. Sıradaki adım"):]
        self.assertIn("Pencereden önce biten adımın sonucunu metin olarak yaz", s8)

        def oku(ad):
            return (EKLENTI / "commands" / ad).read_text(encoding="utf-8")

        ilan_ara = oku("ilan-ara.md")
        kriter = ilan_ara[:ilan_ara.index("Bu kriterlerle arayayım mı?")]
        self.assertIn("**Önce göster, sonra sor (C67):**", kriter)
        self.assertIn("kaydettim satırını ve bloğu pencereden önce yaz; C67", ilan_ara)
        self.assertIn("numaralı **tablo** olarak göster (skill §3, C67)", ilan_ara)
        self.assertNotIn("Sonucu numaralı liste olarak göster", ilan_ara)
        sira = ilan_ara[ilan_ara.index("**Sıradaki adım (C62):**"):]
        self.assertLess(sira.index("yazmadan seçim penceresini açma"), sira.index("ilanları listeden seçtir"))

        sablon = oku("sablon-ekle.md")
        goster = sablon.index("**Önce göster, sonra sor (C67):**")
        self.assertLess(goster, sablon.index("**tek soruda** seçenekli sor"))
        for parca in ("önizleme PDF'inin tam yolu", "`farklar`", "kendin okumuş olman", "karar sorusunu açma"):
            self.assertIn(parca, sablon[goster:sablon.index("**tek soruda**")], f"sablon-ekle.md: {parca}")
        self.assertIn("sıradaki adım penceresinden önce yaz (skill §8, C67)", sablon)

        hazirla = oku("cv-hazirla.md")
        ozet = hazirla[hazirla.index("6. **CV hazır özeti (K4; önce göster, C67):**"):hazirla.index("\n7. ")]
        for parca in ("ayrı bir mesajla", "tam PDF yolu", "`ats_uyarisi`", "kalan uyarılar"):
            self.assertIn(parca, ozet, f"cv-hazirla.md 6. adım: {parca}")
        k4 = hazirla[hazirla.index("8. **K4 ve sıradaki adım tek pencerede (C62):**"):]
        self.assertLess(k4.index("6. ve 7. adımın metnini yazmadan bu pencereyi açma"), k4.index("Seçenekli sor"))

        gecmis = oku("gecmis.md")
        for parca in ("**Markdown tablosu**", "No · Şirket · Pozisyon · Kanal · Durum · Tarih · CV sürümü · Not",
                      "`deneme_gonderimleri`", "`gosterim_kaydet(tur='gecmis'", "tabloyu yazmadan soru penceresi açma",
                      "yanıtta olmayan bir gönderim ya da tarih ekleme"):
            self.assertIn(parca, gecmis, f"gecmis.md: {parca}")
        self.assertNotIn("numaralı liste olarak göster", gecmis)

    def test_tekrar_eden_sorular_kalkti(self):
        """C61 (11 Ara 2026 canlı deneme, kullanıcı onayı): profil iki kez onaylanıyordu; beceri kategorisi, ad yazımı,
        ülke, şablon kaydı, varsayılan ve fotoğraf ayrı ayrı soruluyordu; arama tercihleri /profil'de ve /ilan-ara'da
        iki kez geliyordu; kişisel projede "sen mi yazdın?" soruluyordu."""
        profil = (EKLENTI / "commands" / "profil.md").read_text(encoding="utf-8")
        sira = profil[profil.index("**Sıra (C61"):]
        self.assertIn("GitHub incelemesi → **tek K1** → tasarım sorusu", sira.splitlines()[0])
        self.assertIn("Arama tercihlerini burada sorma", sira.splitlines()[0])
        self.assertNotIn("Nasıl ilanlar arayalım?", profil)
        sorma = profil[profil.index("**Bunları sorma (C61)"):profil.index("**GitHub (C42")]
        for parca in ("beceri kategorileri", "ad soyadın yazımı", "ülke", "\"kaymış\""):
            self.assertIn(parca, sorma)
        k1 = profil[profil.index("**K1 (tek onay)"):profil.index("**Tasarım sorusu")]
        for parca in ("(GitHub'dan)", "`profil_onayla`", "`github_analiz_kaydet`", "yeniden tam gösterme"):
            self.assertIn(parca, k1)
        tasarim = profil[profil.index("**Tasarım sorusu"):]
        self.assertIn('"Evet, tasarımımı ekle" / "Başka bir tasarım ekleyeceğim" / "Hayır, `<varsayılan şablon adı>` ile devam"',
                      tasarim)
        baska = tasarim[tasarim.index("**Başka bir tasarım ekleyeceğim (C61)"):tasarim.index("**Hayır:**")]
        for parca in ("`.tex`/`.zip`", "`cv-orkestra:sablon-ekle`", "varsayılanla devam et"):
            self.assertIn(parca, baska)

        github = (EKLENTI / "commands" / "github.md").read_text(encoding="utf-8")
        icinden = github[github.index("**Profil akışının içinden (C61)"):github.index("\n1. ")]
        for parca in ("o taslaktan al", "ayrı onay sorma", "`github_analiz_kaydet`'i çağırma", "kendi onayıyla"):
            self.assertIn(parca, icinden)
        katki = github[github.index("**Katkı soruları koşulludur (C61)"):github.index("\n4. ")]
        for parca in ("önce proje türünü", "Kişisel projede \"sen mi yazdın?\" diye sorma", "payın"):
            self.assertIn(parca, katki)
        self.assertLess(katki.index("önce proje türünü"), katki.index("`kullaniciya_sorulacaklar`"))
        analizci = (EKLENTI / "agents" / "github-analizci.md").read_text(encoding="utf-8")
        self.assertIn("yalnızca proje ekiple yazıldıysa sorulur (C61)", analizci)

        cikarici = (EKLENTI / "agents" / "profil-cikarici.md").read_text(encoding="utf-8")
        kural = cikarici[cikarici.index("**Sorulmadan doldurulanlar (C61)"):cikarici.index("- Her üst kayda")]
        for parca in ("**Beceri kategorisi:**", "**Ad soyad:**", "**Ülke:**", "Ankara → Türkiye", "Şehir de yoksa"):
            self.assertIn(parca, kural)

        sablon_ekle = (EKLENTI / "commands" / "sablon-ekle.md").read_text(encoding="utf-8")
        self.assertIn('"Kaydet ve varsayılan yap" / "Kaydet, varsayılan yapma" / "Düzeltme istiyorum"', sablon_ekle)
        self.assertNotIn("varsayılan yapayım mı?", sablon_ekle)
        self.assertNotIn("Fotoğrafını da CV'ye ekleyeyim mi?", sablon_ekle)
        foto = sablon_ekle[sablon_ekle.index("**Fotoğraf ayrı sorulmaz (C61)"):]
        for parca in ("`fotograf_kaydet(<özgün PDF>)`", "önizleme fotoğraflı", "`fotograf_sil`", "fotoğraftan hiç söz etme"):
            self.assertIn(parca, foto)

        ilan_ara = (EKLENTI / "commands" / "ilan-ara.md").read_text(encoding="utf-8")
        ilk = ilan_ara[ilan_ara.index("**İlk arama: tercihler hiç ayarlanmadıysa**"):]
        ilk = ilk[:ilk.index("\n  - ")]
        for parca in ("Nasıl ilanlar arayalım?", "`tercihler_kaydet`", "özet noktası"):
            self.assertIn(parca, ilk)
        self.assertNotIn("`/cv-orkestra:profil`'den hemen sonra", ilan_ara)

    def test_kullaniciyla_turkce_konusulur(self):
        """C63 (canlı deneme gözlemi): orkestra şablon hatasını ayıklarken sohbete İngilizce ara notlar yazdı."""
        skill = (EKLENTI / "skills" / "cv-orkestra" / "SKILL.md").read_text(encoding="utf-8")
        s1 = skill[skill.index("## 1. Değişmez kurallar"):skill.index("## 2. Alt ajanlara veri verme")]
        for parca in ("**Kullanıcıyla Türkçe konuş (C63).**", "ara notlar", "yalnızca belgenin dili değişir"):
            self.assertIn(parca, s1, f"SKILL §1'de yok: {parca}")

    def test_secimle_ilerleyen_akis(self):
        """C62 (11 Ara 2026, kullanıcı kararları): sıradaki adım penceresi, özette geri dönme, ilanların listeden seçimi,
        imzanın profilden oluşması, şablon sorusunun bir kez sorulması, tek sayfa hedefi, becerilerin kayıtlara bağlanması."""
        skill = (EKLENTI / "skills" / "cv-orkestra" / "SKILL.md").read_text(encoding="utf-8")
        s8 = skill[skill.index("## 8. Sıradaki adım ve özette geri dönme (C62)"):]
        for parca in ("**Sıradaki adım penceresi:**", "\"Şimdilik dur\"", "ancak kullanıcı seçince başlar",
                      "**Gönderim hiçbir zaman seçenek olmaz**", "**Özette geri dönme:**", "yalnızca o soruyu yeniden sor",
                      "Baştan başlatma", "**Geri alınamayanlar:**"):
            self.assertIn(parca, s8, f"SKILL §8'de yok: {parca}")
        s3 = skill[skill.index("## 3. Numaralar"):skill.index("## 4.")]
        for parca in ("**İlanlar listeden seçilir (C62):**", "`multiSelect`", "en fazla 4 ilan", "ayrıca teyit isteme",
                      "numaraları adlarla tekrar et"):
            self.assertIn(parca, s3)
        sorma = skill[skill.index("- **Seçenekli SORMA"):skill.index("- **Planlı mod:**")]
        self.assertNotIn("ilan seçimi", sorma.lower(), "ilan seçimi artık seçenekli")
        s4 = skill[skill.index("## 4. CV döngüsü"):skill.index("## 5.")]
        for parca in ("**Sayfa hedefi (C62):**", "`son_sayfa_satir`", "`sorulacak_kendi_sablonlar`",
                      "sablon_sorusu_yanitlanan", "bundan sonra hep"):
            self.assertIn(parca, s4)
        self.assertNotIn("imza (önerin", skill)

        hazirla = (EKLENTI / "commands" / "cv-hazirla.md").read_text(encoding="utf-8")
        for parca in ("İmzayı sorma (C62", "`imza_profilden_olusturuldu`", "`sorulacak_kendi_sablonlar`",
                      "**K4 ve sıradaki adım tek pencerede (C62):**", "Gönderimi seçenek yapma", "skill §3"):
            self.assertIn(parca, hazirla)
        self.assertNotIn("imza (önerin", hazirla)
        profil = (EKLENTI / "commands" / "profil.md").read_text(encoding="utf-8")
        self.assertIn("**Sıradaki adım (C62):**", profil)
        self.assertIn("`cv-orkestra:ilan-ara`", profil[profil.index("**Sıradaki adım (C62):**"):])
        self.assertNotIn("her seferinde bu şablonu", profil)
        ilan_ara = (EKLENTI / "commands" / "ilan-ara.md").read_text(encoding="utf-8")
        sira = ilan_ara[ilan_ara.index("**Sıradaki adım (C62):**"):]
        for parca in ("skill §3", "`cv-orkestra:cv-hazirla`", "\"Kriterleri değiştir\"", "Planlı çalışmada soru sorma"):
            self.assertIn(parca, sira)
        self.assertIn("hangisini değiştireceğini seçenekli sor", ilan_ara)
        for dosya in ("gonder.md", "basvurdum.md", "github.md"):
            metin = (EKLENTI / "commands" / dosya).read_text(encoding="utf-8")
            self.assertIn("skill §7, §8; C62", metin, dosya)
        for dosya in ("gonder.md", "cv-hazirla.md", "profil.md", "ilan-ara.md"):
            metin = (EKLENTI / "commands" / dosya).read_text(encoding="utf-8")
            self.assertNotRegex(metin, r'"Gönder(eyim)?"\s*/', f"{dosya}: gönderim seçenek olmamalı")

        yazar = (EKLENTI / "agents" / "cv-yazari.md").read_text(encoding="utf-8")
        self.assertIn("**Sayfa hedefi (C62):**", yazar)
        self.assertIn("son sayfada N satır var", yazar)
        cikarici = (EKLENTI / "agents" / "profil-cikarici.md").read_text(encoding="utf-8")
        bag = cikarici[cikarici.index("**Becerileri kayıtlara bağla (C62"):]
        bag = bag[:bag.index("\n")]
        for parca in ("`teknolojiler`", "`beceri_idleri`", "`kanit`", "REST API", "bağlama"):
            self.assertIn(parca, bag)

    def test_pdf_cv_once_metne_cevrilir(self):
        # 10 Ara 2026 (C35, ilk gerçek CV denemesi): PDF yolu doğrudan profil-cikarici'ya veriliyordu; Claude Code'un
        # Read aracı şifresiz bir PDF için "password-protected" dedi, akış kullanıcıya yanlışlıkla parola sordu.
        profil = (EKLENTI / "commands" / "profil.md").read_text(encoding="utf-8")
        adim = profil[profil.index("- Bir CV yolu verildiyse"):profil.index("- **CV yeniden yükleniyorsa")]
        self.assertNotIn("DOCX ise önce", adim)
        self.assertIn("PDF, DOCX ya da TXT olsun, **önce `cv_metne_cevir` çağır**", adim)
        self.assertIn("ajana dosya yolunu verme", adim)
        self.assertIn("password-protected", adim)
        ajan = (EKLENTI / "agents" / "profil-cikarici.md").read_text(encoding="utf-8")
        self.assertIn("`cv_metne_cevir` ile çıkardığı CV metni", ajan)
        self.assertIn("parolalı olduğunu varsayma", ajan)
        skill = (EKLENTI / "skills" / "cv-orkestra" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("| profil-cikarici | `cv_metne_cevir` çıktısı (PDF, DOCX, TXT", skill)

    def test_tasarim_ve_sablon_kullaniciya_soru_olarak_sorulur(self):
        # 10 Ara 2026 (C29): yüklenen CV'nin tasarımı yalnızca bilgi notuyla anılıyordu, soru olarak
        # sorulmuyordu; kullanıcı CV'nin kendi kalıbında değil `sade` ile üretildiğini gönderimde fark etti.
        profil = (EKLENTI / "commands" / "profil.md").read_text(encoding="utf-8")
        soru = profil.find("Bu CV'nin tasarımını şablon olarak da ekleyeyim mi?")
        self.assertNotEqual(soru, -1, "profil.md: tasarım sorusu yok")
        self.assertGreater(soru, profil.find("`profil_onayla`"), "tasarım sorusu K1'den sonra gelmeli")
        evet_yolu = profil[soru:]
        for parca in ("sablon-ekle", "`sablon_kaynagi_incele`", "`sablon_onizle`", "`sablon_kaydet`",
                      "\"Kaydet ve varsayılan yap\"", "`tercihler_kaydet`"):
            self.assertIn(parca, evet_yolu, f"profil.md tasarım sorusunun evet yolunda yok: {parca}")
        self.assertIn("yanıtını bekle", profil)

        skill = (EKLENTI / "skills" / "cv-orkestra" / "SKILL.md").read_text(encoding="utf-8")
        dongu = skill[skill.index("## 4. CV döngüsü"):skill.index("## 5.")]
        self.assertIn("ilk `cv-yazari` ve `cv_olustur` çağrısından önce `sablon_listele`", dongu)
        self.assertIn("**bir kez**", dongu)
        self.assertIn("K4'te göster", dongu)

        hazirla = (EKLENTI / "commands" / "cv-hazirla.md").read_text(encoding="utf-8")
        self.assertIn("`sablon_listele`", hazirla)
        self.assertIn("kullanılan şablon", hazirla)

    def test_arama_kriterleri_kullaniciya_sorulur(self):
        # 10 Ara 2026 (C30): staj mı iş mi hiç sorulmuyordu; tercih yoksa kod sessizce yalnızca staj arıyordu.
        # C61 (canlı deneme): tercih soruları /profil sonundan ilk /ilan-ara'ya taşındı.
        ilan_ara = (EKLENTI / "commands" / "ilan-ara.md").read_text(encoding="utf-8")
        soru = ilan_ara.find("**Staj mı, iş mi**")
        self.assertNotEqual(soru, -1, "ilan-ara.md: staj/iş sorusu yok")
        self.assertLess(ilan_ara.find("`tercihler_oku`"), soru)
        self.assertLess(soru, ilan_ara.find("`arastirma_baslat`"), "tercihler aramadan önce sorulmalı")
        self.assertIn("`tercihler_kaydet`", ilan_ara[soru:])
        onay = ilan_ara.find("Bu kriterlerle arayayım mı?")
        self.assertNotEqual(onay, -1, "ilan-ara.md: kriter onayı yok")
        self.assertLess(ilan_ara.find("`tercihler_oku`"), onay)
        self.assertLess(onay, ilan_ara.find("`arastirma_baslat`"), "kriterler aramadan önce onaylanmalı")
        self.assertLess(onay, ilan_ara.find("`planli_arama_kaydet`"), "planlı arama da onaylı kriterlerle kurulmalı")

        skill = (EKLENTI / "skills" / "cv-orkestra" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("**Arama kriterleri:**", skill)
        self.assertIn("Planlı çalışmada sorma", skill)
        ajan = (EKLENTI / "agents" / "ilan-arastirici.md").read_text(encoding="utf-8")
        self.assertIn("Yalnızca verilen iş türlerindeki ilanları döndür", ajan)

    def test_yanitlanan_sorular_yeniden_sorulmaz(self):
        # 10 Ara 2026 (C31): CV yeniden yüklenince önceki yanıtlar soruluyordu; şablon her hazırlıkta,
        # tercihler ve tasarım aynı sohbette ikinci kez soruluyordu; paket /gonder'de yeniden tam gösteriliyordu.
        profil = (EKLENTI / "commands" / "profil.md").read_text(encoding="utf-8")
        yeniden = profil.index("CV yeniden yükleniyorsa")
        self.assertLess(yeniden, profil.index("`profil_onayla`"), "taşıma K1'den önce yapılmalı")
        for parca in ("onceki_profilden_tamamla=true", "`onceki_profilden_tasinan`", "`ceviri_yeniden_sorulacak`",
                      "`taslakta_olmayan_onayli_kayitlar`", "`korunacak_kayitlar`", "Profilde kalsın mı?"):
            self.assertIn(parca, profil[yeniden:profil.index("`profil_onayla`")], parca)
        tasarim = profil[profil.index("**Tasarım sorusu"):]
        self.assertIn('"sablon_karari_verildi": true', tasarim)

        skill = (EKLENTI / "skills" / "cv-orkestra" / "SKILL.md").read_text(encoding="utf-8")
        dongu = skill[skill.index("## 4. CV döngüsü"):skill.index("## 5.")]
        self.assertLess(dongu.index("`belge.sablon_karari_verildi` true"), dongu.index("**bir kez**"))
        self.assertIn('"sablon_karari_verildi": true', dongu)
        self.assertIn("iş türünü ve pozisyonu bu istekte açıkça yazdıysa", skill)
        self.assertIn("`/gonder`'de yeniden tam gösterme", skill)

        hazirla = (EKLENTI / "commands" / "cv-hazirla.md").read_text(encoding="utf-8")
        self.assertIn("`belge.sablon_karari_verildi` true", hazirla)
        sablon_ekle = (EKLENTI / "commands" / "sablon-ekle.md").read_text(encoding="utf-8")
        self.assertEqual(sablon_ekle.count('"sablon_karari_verildi": true'), 2, "evet ve hayır yanıtı kararı kaydetmeli")
        ilan_ara = (EKLENTI / "commands" / "ilan-ara.md").read_text(encoding="utf-8")
        self.assertIn("iş türünü ve pozisyonu bu istekte açıkça yazdıysa", ilan_ara)
        gonder = (EKLENTI / "commands" / "gonder.md").read_text(encoding="utf-8")
        self.assertIn("yeniden tam gösterme", gonder)
        self.assertLess(gonder.index("yeniden tam gösterme"), gonder.index("`onay_kaydet`"))
        ajan = (EKLENTI / "agents" / "profil-cikarici.md").read_text(encoding="utf-8")
        self.assertIn("**listedeki kimliği** kullan", ajan)

    def test_gereksiz_sorular_sorulmaz(self):
        # 10 Ara 2026 (C32): değişmeyen profil onaya sunuluyordu; şablon kararı yeni CV'nin tasarım sorusunu
        # susturuyordu; incelenmiş GitHub depoları, projeyle gelen beceriler, tercih kaydetme sorusu ve
        # CV'siz düzeltmeden sonra tercih satırı gereksiz yere çıkıyordu.
        profil = (EKLENTI / "commands" / "profil.md").read_text(encoding="utf-8")
        yeniden = profil[profil.index("CV yeniden yükleniyorsa"):profil.index("Kullanıcı açıkça onaylayınca")]
        self.assertIn("**`degisiklik_yok` true ise**", yeniden)
        self.assertIn("onay sorma, K1'i atla", yeniden)
        self.assertIn("`birlikte_gelen_beceriler`", yeniden)
        self.assertNotIn("**Arama tercihleri", profil, "C61: arama tercihleri /profil'de sorulmaz")
        tasarim = profil[profil.index("**Tasarım sorusu"):]
        sorma = tasarim[tasarim.index("**Sorma, bir satırla söyle**"):tasarim.index("Bu CV'nin tasarımını şablon olarak")]
        self.assertNotIn("`belge.sablon_karari_verildi` true", sorma, "şablon kararı tasarım sorusunu susturmamalı")
        self.assertIn('`kaynak: "kullanici"`', sorma)
        self.assertIn("`belge.sablon_karari_verildi` bu soruyu susturmaz", tasarim)

        github = (EKLENTI / "commands" / "github.md").read_text(encoding="utf-8")
        self.assertLess(github.index("`profil_oku`"), github.index("`github_depolari_listele`"))
        self.assertIn("zaten profilde", github)
        ajan = (EKLENTI / "agents" / "github-analizci.md").read_text(encoding="utf-8")
        self.assertIn('"zaten_profilde"', ajan)
        skill = (EKLENTI / "skills" / "cv-orkestra" / "SKILL.md").read_text(encoding="utf-8")
        tablo = skill[skill.index("| github-analizci |"):]
        self.assertIn("profilde zaten olan depolar", tablo.splitlines()[0])

        ilan_ara = (EKLENTI / "commands" / "ilan-ara.md").read_text(encoding="utf-8")
        # C53 (canlı deneme #8): ilk aramada sormadan kaydedip genişletmede "kaydedeyim mi?" diye sormak tutarsızdı;
        # açıkça yazılan kriter değişikliği her zaman sormadan kaydedilir ve bir satırla söylenir.
        self.assertNotIn("kaydedeyim mi", ilan_ara)
        kural = ilan_ara[ilan_ara.index("**Kriter değişikliği sormadan kaydedilir"):ilan_ara.index("- `--planla` varsa")]
        for parca in ("aramadan önce `tercihler_kaydet`", "kaydetmeyi sorma", "tam liste", "Tercihlerine kaydettim:",
                      "İlk aramada da genişletmede de", "tek seferlik", "tercihlerin değişmedi", "`--planla`"):
            self.assertIn(parca, kural)
        self.assertIn("sormadan `tercihler_kaydet`", skill)

    def test_profil_github_adimi(self):
        """C42: CV'de GitHub varsa analiz sorulmadan başlar; yoksa kullanıcı adı sorulur."""
        profil = (EKLENTI / "commands" / "profil.md").read_text(encoding="utf-8")
        tasarim, gh, k1 = profil.index("**Tasarım sorusu"), profil.index("**GitHub (C42"), profil.index("**K1 (tek onay)")
        self.assertLess(gh, k1, "C61: GitHub incelemesi tek K1'den önce gelir")
        self.assertLess(k1, tasarim, "tasarım sorusu K1'den sonra gelir")
        adim = profil[gh:k1]
        varsa = adim[adim.index("**CV'de GitHub varsa"):adim.index("**CV'de GitHub yoksa")]
        self.assertIn("sorma, doğrudan başlat", varsa)
        self.assertIn("`kisisel.baglantilar.github`", varsa)
        self.assertIn("`cv-orkestra:github`", varsa)
        yoksa = adim[adim.index("**CV'de GitHub yoksa"):]
        self.assertIn("GitHub kullanıcı adın varsa yazar mısın?", yoksa)
        self.assertIn("yanıtı bekle", yoksa)
        self.assertIn("bu sohbette yeniden sorma", yoksa)
        self.assertIn("CV yüklemeden yapılan profil düzeltmesinden sonra bu adımı çalıştırma", adim)
        github = (EKLENTI / "commands" / "github.md").read_text(encoding="utf-8")
        self.assertIn("`kisisel.baglantilar.github` boşsa", github)


if __name__ == "__main__":
    unittest.main()
