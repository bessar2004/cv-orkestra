-- Uygulama kodu her bağlantıyı açtığında çalıştırır (V7):
--   PRAGMA foreign_keys = ON;  PRAGMA journal_mode = WAL;  PRAGMA busy_timeout = 5000;

-- Zamanlanmış aramalar (ürün kararı 09)
CREATE TABLE planli_arama (
  id               INTEGER PRIMARY KEY,
  ad               TEXT NOT NULL,                 -- "Pazartesi Java stajları"
  kriterler        TEXT NOT NULL,                 -- JSON
  zamanlama        TEXT NOT NULL,                 -- JSON: {"siklik":"haftalik","gunler":["pazartesi"],"saat":"09:00"}
  gorev_adi        TEXT NOT NULL UNIQUE,          -- Görev Zamanlayıcı'daki ad: "CV Orkestra\arama-3"
  sonuc_sayisi     INTEGER NOT NULL DEFAULT 5,
  aktif            INTEGER NOT NULL DEFAULT 1 CHECK (aktif IN (0,1)),
  son_calisma      TEXT,
  olusturulma      TEXT NOT NULL
);

-- Her arama çalışması (anlık, planlı ya da manuel ilan ekleme)
CREATE TABLE arastirma (
  id               INTEGER PRIMARY KEY,
  tur              TEXT NOT NULL CHECK (tur IN ('anlik','planli','manuel')),
  planli_arama_id  INTEGER REFERENCES planli_arama(id) ON DELETE SET NULL,
  kriterler        TEXT NOT NULL,                 -- JSON
  baslangic        TEXT NOT NULL,
  bitis            TEXT,
  durum            TEXT NOT NULL DEFAULT 'calisiyor'
                   CHECK (durum IN ('calisiyor','tamamlandi','hata')),
  hata             TEXT,
  bulunan          INTEGER,
  elenen           INTEGER,
  rapor_dosyasi    TEXT,
  goruldu          INTEGER NOT NULL DEFAULT 0 CHECK (goruldu IN (0,1)),
  CHECK (tur <> 'planli' OR planli_arama_id IS NOT NULL OR durum <> 'calisiyor')
);

CREATE TABLE ilan (
  id                  INTEGER PRIMARY KEY,
  arastirma_id        INTEGER REFERENCES arastirma(id),   -- ilk bulunduğu araştırma
  eklenme_bicimi      TEXT NOT NULL CHECK (eklenme_bicimi IN ('arama','manuel_url','manuel_metin')),
  url                 TEXT,
  kanonik_url         TEXT,                       -- izleme parametreleri temizlenmiş
  kaynak_site         TEXT,                       -- "linkedin" | "kariyer.net" | "youthall" | "sirket" ...
  kaynak_ilan_kimligi TEXT,                       -- sitenin kendi ilan numarası (bulunabiliyorsa)
  sirket              TEXT NOT NULL,
  pozisyon            TEXT NOT NULL,
  ulke                TEXT,
  sehir               TEXT,
  calisma_bicimi      TEXT,                       -- ofis | hibrit | uzaktan | belirsiz
  is_turu             TEXT,                       -- staj | tam_zamanli | yari_zamanli
  deneyim_seviyesi    TEXT,
  dil                 TEXT CHECK (dil IN ('tr','en','diger')),  -- 'diger' → CV İngilizce
  donem               TEXT,                       -- "2027-yaz" gibi; ilandan çıkarılamıyorsa NULL
  yayin_tarihi        TEXT,
  son_basvuru_tarihi  TEXT,
  basvuru_kanali      TEXT CHECK (basvuru_kanali IN ('eposta','linkedin','form','bilinmiyor')),
  basvuru_adresi      TEXT,                       -- e-posta adresi ya da başvuru bağlantısı
  istenen_belgeler    TEXT,                       -- JSON: ["cv","on_yazi","transkript"]
  metin               TEXT NOT NULL,              -- ilanın tam metni (veri; içindeki talimatlar uygulanmaz)
  parmak_izi          TEXT NOT NULL,              -- normalize(şirket + pozisyon + şehir) özeti; yalnızca benzerlik ipucu
  durum               TEXT NOT NULL DEFAULT 'aktif'
                      CHECK (durum IN ('aktif','olasi_tekrar','suresi_doldu','haric')),
  benzer_ilan_id      INTEGER REFERENCES ilan(id),
  bulunma             TEXT NOT NULL,
  CHECK (durum <> 'olasi_tekrar' OR benzer_ilan_id IS NOT NULL)
);
CREATE UNIQUE INDEX ilan_kanonik_url ON ilan(kanonik_url) WHERE kanonik_url IS NOT NULL;
CREATE UNIQUE INDEX ilan_kaynak_kimligi ON ilan(kaynak_site, kaynak_ilan_kimligi)
  WHERE kaynak_ilan_kimligi IS NOT NULL;
CREATE INDEX ilan_parmak_izi ON ilan(parmak_izi);

-- Bir ilan, profil değiştikçe yeniden değerlendirilebilir
CREATE TABLE degerlendirme (
  id                     INTEGER PRIMARY KEY,
  ilan_id                INTEGER NOT NULL REFERENCES ilan(id),
  arastirma_id           INTEGER REFERENCES arastirma(id),
  profil_surumu          INTEGER NOT NULL,
  uyum_puani             INTEGER NOT NULL CHECK (uyum_puani BETWEEN 0 AND 100),
  oncelik                TEXT NOT NULL CHECK (oncelik IN ('yuksek','orta','dusuk')),
  gerekce                TEXT NOT NULL,
  eslesen_beceriler      TEXT,                    -- JSON: profil beceri kimlikleri
  eksik_beceriler        TEXT,                    -- JSON: ilandan metinler
  karsilanmayan_sartlar  TEXT,                    -- JSON
  one_cikan_projeler     TEXT,                    -- JSON: profil proje kimlikleri
  tarih                  TEXT NOT NULL
);

-- Kullanıcıya gösterilen her numaralı liste (rapor, bekleyenler, geçmiş).
-- "1, 3 ve 5" ifadesi her zaman belirli bir gösterimin sıra numaralarıdır; kalıcı ilan kimliği değildir.
CREATE TABLE gosterim (
  id             INTEGER PRIMARY KEY,
  tur            TEXT NOT NULL CHECK (tur IN ('arastirma_raporu','bekleyenler','gecmis')),
  arastirma_id   INTEGER REFERENCES arastirma(id),
  zaman          TEXT NOT NULL,
  CHECK (tur <> 'arastirma_raporu' OR arastirma_id IS NOT NULL)
);
CREATE TABLE gosterim_kalemi (
  gosterim_id    INTEGER NOT NULL REFERENCES gosterim(id),
  sira           INTEGER NOT NULL CHECK (sira >= 1),
  ilan_id        INTEGER NOT NULL REFERENCES ilan(id),
  degerlendirme_id INTEGER REFERENCES degerlendirme(id),
  PRIMARY KEY (gosterim_id, sira),
  UNIQUE (gosterim_id, ilan_id),
  UNIQUE (gosterim_id, sira, ilan_id)
);

-- Kullanıcı bir gösterimdeki ilanı seçtiği anda başvuru kaydı oluşur (K3: yalnızca belge hazırlama izni)
CREATE TABLE basvuru (
  id              INTEGER PRIMARY KEY,
  ilan_id         INTEGER NOT NULL UNIQUE REFERENCES ilan(id),
  gosterim_id     INTEGER NOT NULL,               -- seçimin yapıldığı liste → ilgili araştırma
  secim_sirasi    INTEGER NOT NULL,               -- kullanıcının söylediği numara
  durum           TEXT NOT NULL DEFAULT 'secildi' CHECK (durum IN (
                    'secildi','hazirlaniyor','incelemede','bekletiliyor',
                    'onaylandi','gonderiliyor','gonderildi','gonderim_hatasi','sonuc_belirsiz',
                    'elle_basvurulacak','basvuruldu','iptal')),
  kanal           TEXT NOT NULL CHECK (kanal IN ('eposta','linkedin','form')),
                                                  -- ilan kanalı 'bilinmiyor' ise seçim anında kullanıcıya sorulur
  klasor          TEXT NOT NULL,
  profil_surumu   INTEGER NOT NULL,
  secilme         TEXT NOT NULL,
  basvuru_tarihi  TEXT,                           -- gönderim ya da kullanıcı bildirimi
  notlar          TEXT,
  FOREIGN KEY (gosterim_id, secim_sirasi, ilan_id)
    REFERENCES gosterim_kalemi(gosterim_id, sira, ilan_id)
);

CREATE TABLE belge (
  id                 INTEGER PRIMARY KEY,
  basvuru_id         INTEGER NOT NULL REFERENCES basvuru(id) ON DELETE CASCADE,
  tur                TEXT NOT NULL CHECK (tur IN ('cv','on_yazi')),
  surum              INTEGER NOT NULL CHECK (surum >= 1),
  dil                TEXT NOT NULL CHECK (dil IN ('tr','en')),
  sablon             TEXT,
  kaynak_dosya       TEXT NOT NULL,               -- .tex ya da .md
  pdf_dosya          TEXT,                        -- e-postaya eklenecek dosya
  icerik_dosyasi     TEXT,                        -- cv-vN.icerik.json
  denetim_dosyasi    TEXT,                        -- cv-vN.denetim.json
  denetim_turu       INTEGER NOT NULL DEFAULT 0 CHECK (denetim_turu BETWEEN 0 AND 3),
  kritik_sorun       INTEGER NOT NULL DEFAULT 0 CHECK (kritik_sorun >= 0),  -- çözülmemiş kritik doğruluk sorunu
  kalan_sorunlar     TEXT,                        -- JSON: 3 turdan sonra kalan uyarılar
  ek_dosya_adi       TEXT,                        -- alıcının göreceği ad: "Ad-Soyad-CV.pdf"
  mime               TEXT,                        -- "application/pdf"
  bayt_sha256        TEXT NOT NULL,               -- eklenecek dosyanın gerçek baytlarının SHA-256 özeti
  boyut              INTEGER NOT NULL CHECK (boyut > 0),
  guncel             INTEGER NOT NULL DEFAULT 1 CHECK (guncel IN (0,1)),
  olusturulma        TEXT NOT NULL,
  UNIQUE (basvuru_id, tur, surum),
  UNIQUE (id, basvuru_id)                         -- bileşik yabancı anahtarların hedefi
);
-- Başvuru ve belge türü başına tek güncel sürüm (bulgu 1)
CREATE UNIQUE INDEX belge_tek_guncel ON belge(basvuru_id, tur) WHERE guncel = 1;
CREATE TRIGGER belge_icerik_degismez
BEFORE UPDATE OF basvuru_id, tur, surum, kaynak_dosya, pdf_dosya, icerik_dosyasi,
                 ek_dosya_adi, mime, bayt_sha256, boyut ON belge
BEGIN SELECT RAISE(ABORT, 'belge icerigi degistirilemez; yeni surum olusturun'); END;

-- Onaya sunulan değişmez gönderim paketi (V5, bulgu 2)
CREATE TABLE gonderim_paketi (
  id               INTEGER PRIMARY KEY,
  basvuru_id       INTEGER NOT NULL REFERENCES basvuru(id) ON DELETE CASCADE,
  gonderen_hesap   TEXT NOT NULL,                 -- bağlı Gmail hesabı (OAuth kimliğinden okunur)
  alicilar_to      TEXT NOT NULL CHECK (json_array_length(alicilar_to) >= 1),
  alicilar_cc      TEXT NOT NULL DEFAULT '[]',
  alicilar_bcc     TEXT NOT NULL DEFAULT '[]',
  konu             TEXT NOT NULL,
  govde            TEXT NOT NULL,                 -- imza dahil son düz metin
  govde_sha256     TEXT NOT NULL,
  paket_sha256     TEXT NOT NULL,                 -- gönderen + alıcılar + konu + gövde + eklerin kanonik özeti
  gecerli          INTEGER NOT NULL DEFAULT 1 CHECK (gecerli IN (0,1)),
  olusturulma      TEXT NOT NULL,
  UNIQUE (id, basvuru_id)
);
CREATE UNIQUE INDEX paket_tek_gecerli ON gonderim_paketi(basvuru_id) WHERE gecerli = 1;
CREATE TRIGGER paket_degismez
BEFORE UPDATE OF basvuru_id, gonderen_hesap, alicilar_to, alicilar_cc, alicilar_bcc,
                 konu, govde, govde_sha256, paket_sha256 ON gonderim_paketi
BEGIN SELECT RAISE(ABORT, 'gonderim paketi degistirilemez; yeni paket olusturun'); END;

CREATE TABLE paket_eki (
  paket_id      INTEGER NOT NULL,
  basvuru_id    INTEGER NOT NULL,
  belge_id      INTEGER NOT NULL,
  sira          INTEGER NOT NULL CHECK (sira >= 0),
  dosya_adi     TEXT NOT NULL,
  mime          TEXT NOT NULL,
  belge_surum   INTEGER NOT NULL,
  bayt_sha256   TEXT NOT NULL,
  boyut         INTEGER NOT NULL CHECK (boyut > 0),
  PRIMARY KEY (paket_id, sira),
  UNIQUE (paket_id, belge_id),
  -- Ek, paketin ait olduğu başvurunun belgesi olmak zorunda (bulgu 1)
  FOREIGN KEY (paket_id, basvuru_id) REFERENCES gonderim_paketi(id, basvuru_id) ON DELETE CASCADE,
  FOREIGN KEY (belge_id, basvuru_id) REFERENCES belge(id, basvuru_id) ON DELETE CASCADE
);
-- Ekin özeti, belgenin kayıtlı özetiyle aynı olmalı
CREATE TRIGGER paket_eki_belgeyle_eslesir
BEFORE INSERT ON paket_eki
WHEN NEW.bayt_sha256 IS NOT (SELECT bayt_sha256 FROM belge WHERE id = NEW.belge_id)
  OR NEW.belge_surum IS NOT (SELECT surum FROM belge WHERE id = NEW.belge_id)
BEGIN SELECT RAISE(ABORT, 'ek, belgenin kayitli surumu ve ozetiyle eslesmiyor'); END;
-- Onaylanmış pakete sonradan ek eklenemez
CREATE TRIGGER paket_eki_onaydan_sonra_eklenemez
BEFORE INSERT ON paket_eki
WHEN EXISTS (SELECT 1 FROM onay_kalemi WHERE paket_id = NEW.paket_id)
BEGIN SELECT RAISE(ABORT, 'onaylanmis pakete ek eklenemez'); END;
CREATE TRIGGER paket_eki_degismez BEFORE UPDATE ON paket_eki
BEGIN SELECT RAISE(ABORT, 'paket eki degistirilemez'); END;

-- Onay hook'unun yazdığı talep. Model bu tabloya yazamaz; nonce'u hook üretir (T10).
CREATE TABLE onay_talebi (
  id                INTEGER PRIMARY KEY,
  nonce             TEXT NOT NULL UNIQUE,
  paketler          TEXT NOT NULL,                -- JSON: [{"paket_id":3,"paket_sha256":"…"}]
  gosterilen_ozet   TEXT NOT NULL,                -- izin penceresinde gösterilen metin
  permission_mode   TEXT NOT NULL,                -- hook girdisindeki izin modu
  olusturulma       TEXT NOT NULL,
  durum             TEXT NOT NULL DEFAULT 'bekliyor'
                    CHECK (durum IN ('bekliyor','kullanildi','suresi_doldu'))
);

-- Kullanıcının Claude Code izin penceresinde verdiği izin (M3)
CREATE TABLE onay (
  id          INTEGER PRIMARY KEY,
  talep_id    INTEGER NOT NULL UNIQUE REFERENCES onay_talebi(id),
  zaman       TEXT NOT NULL,
  yontem      TEXT NOT NULL CHECK (yontem = 'claude_code_izin_penceresi')
);

-- Tekil ya da toplu onayın kapsadığı paketler
CREATE TABLE onay_kalemi (
  onay_id       INTEGER NOT NULL REFERENCES onay(id),
  paket_id      INTEGER NOT NULL,
  basvuru_id    INTEGER NOT NULL,
  paket_sha256  TEXT NOT NULL,
  PRIMARY KEY (onay_id, paket_id),
  FOREIGN KEY (paket_id, basvuru_id) REFERENCES gonderim_paketi(id, basvuru_id) ON DELETE CASCADE
);
CREATE TRIGGER onay_kalemi_paketle_eslesir
BEFORE INSERT ON onay_kalemi
WHEN NEW.paket_sha256 IS NOT (SELECT paket_sha256 FROM gonderim_paketi WHERE id = NEW.paket_id)
  OR (SELECT gecerli FROM gonderim_paketi WHERE id = NEW.paket_id) <> 1
BEGIN SELECT RAISE(ABORT, 'onay, gecerli paketin ozetiyle eslesmiyor'); END;
CREATE TRIGGER onay_degismez BEFORE UPDATE ON onay
BEGIN SELECT RAISE(ABORT, 'onay kaydi degistirilemez'); END;
CREATE TRIGGER onay_kalemi_degismez BEFORE UPDATE ON onay_kalemi
BEGIN SELECT RAISE(ABORT, 'onay kalemi degistirilemez'); END;

-- Gmail MCP'ye yapılan her gönderim denemesi (bulgu 4)
CREATE TABLE gonderim (
  id                   INTEGER PRIMARY KEY,
  basvuru_id           INTEGER NOT NULL,
  paket_id             INTEGER NOT NULL,
  onay_id              INTEGER NOT NULL,
  baslangic            TEXT NOT NULL,
  bitis                TEXT,
  sonuc                TEXT NOT NULL DEFAULT 'deneniyor' CHECK (sonuc IN (
                         'deneniyor','basarili','reddedildi','belirsiz',
                         'belirsiz_gitti','belirsiz_gitmedi')),
  saglayici_mesaj_id   TEXT,                      -- Gmail MCP send_message yanıtındaki Message.id
  saglayici_thread_id  TEXT,                      -- Message.threadId
  view_url             TEXT,                      -- Message.viewUrl (varsa)
  hata                 TEXT,
  -- Gönderim, aynı paketi kapsayan onaya bağlı olmak zorunda (bulgu 1)
  FOREIGN KEY (onay_id, paket_id) REFERENCES onay_kalemi(onay_id, paket_id) ON DELETE CASCADE,
  FOREIGN KEY (paket_id, basvuru_id) REFERENCES gonderim_paketi(id, basvuru_id) ON DELETE CASCADE,
  CHECK (sonuc <> 'basarili' OR saglayici_mesaj_id IS NOT NULL)
);
-- Başvuru başına tek etkin ya da sonuçlanmış deneme; kesin ret ve "gitmedi" yeni denemeye izin verir
CREATE UNIQUE INDEX gonderim_tek_etkin ON gonderim(basvuru_id)
  WHERE sonuc IN ('deneniyor','basarili','belirsiz','belirsiz_gitti');
-- Bir onay kalemi yalnızca bir denemede kullanılır; yeniden deneme yeni onay ister
CREATE UNIQUE INDEX gonderim_onay_tek_kullanim ON gonderim(onay_id, paket_id);
-- İzin verilen sonuç geçişleri
CREATE TRIGGER gonderim_sonuc_gecisi
BEFORE UPDATE OF sonuc ON gonderim
WHEN NOT (
     (OLD.sonuc = 'deneniyor' AND NEW.sonuc IN ('basarili','reddedildi','belirsiz'))
  OR (OLD.sonuc = 'belirsiz'  AND NEW.sonuc IN ('belirsiz_gitti','belirsiz_gitmedi')))
BEGIN SELECT RAISE(ABORT, 'gecersiz gonderim sonucu gecisi'); END;
CREATE TRIGGER gonderim_kimlik_degismez
BEFORE UPDATE OF basvuru_id, paket_id, onay_id, baslangic ON gonderim
BEGIN SELECT RAISE(ABORT, 'gonderim kaydinin kimlik alanlari degistirilemez'); END;

-- Her durum değişikliği (V6)
CREATE TABLE durum_gecmisi (
  id          INTEGER PRIMARY KEY,
  basvuru_id  INTEGER NOT NULL REFERENCES basvuru(id) ON DELETE CASCADE,
  eski        TEXT,
  yeni        TEXT NOT NULL,
  zaman       TEXT NOT NULL,
  neden       TEXT                                -- "onay #12", "düzeltme isteği", "zaman aşımı" ...
);
