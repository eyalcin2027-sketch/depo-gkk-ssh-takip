"""Ayrı bir demo veritabanına TEST VERİSİ yükler.

Gerçek veritabanına (data/canli) dokunmaz. Kullanım:
    python scripts/demo_veri.py
Sonra demo uygulamayı başlatmak için:
    python calistir.py --demo
"""
import os
import re
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = ROOT / "data" / "demo"
if DEMO_DIR.exists():
    shutil.rmtree(DEMO_DIR)
os.environ["DEPO_DATA_DIR"] = str(DEMO_DIR)
os.environ["DEPO_DEMO"] = "1"
os.environ["DEPO_ILK_PAROLA"] = "Demo1234"
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from tests import ornekler as O  # noqa: E402

T = date.today()
c = TestClient(app)


def csrf():
    return re.search(r'data-csrf="([^"]*)"', c.get("/parola").text).group(1)


def tok(url):
    return re.search(r'name="form_token" value="([^"]+)"', c.get(url).text).group(1)


def post(url, data=None, files=None):
    d = dict(data or {})
    d["csrf"] = CS
    r = c.post(url, data=d, files=files)
    assert r.status_code == 200, (url, r.status_code)
    return r


c.post("/giris", data={"kullanici": "yonetici", "parola": "Demo1234"})
CS = csrf()

products = [("BR-001", "Bara 120mm kalaylı"), ("BR-002", "Bara 80mm"), ("KS-200", "Kasa gövde 200"),
            ("KS-210", "Kasa kapak 210"), ("BMS-10", "BMS tutucu"), ("HC-3200", "Hücre 3200mAh"),
            ("MLZ-1", "Sigorta 10A"), ("MLZ-2", "Kablo bağı 200mm"), ("MLZ-3", "Konnektör 4 pin"), ("00123", "Conta özel")]
post("/excel/urun", files={"dosya": ("urunler_TEST.xlsx", O.product_xlsx(products))})
post("/excel/1/tamamla")

rows = [("SA-24001", "10", "Test Metal A.Ş.", "BR-001", "Bara 120mm kalaylı", 100, "Adet", T + timedelta(days=7)),
        ("SA-24001", "20", "Test Metal A.Ş.", "KS-200", "Kasa gövde 200", 50, "Adet", T + timedelta(days=3)),
        ("SA-24002", "10", "Örnek Plastik Ltd.", "BMS-10", "BMS tutucu", 200, "Adet", T - timedelta(days=4)),
        ("SA-24003", "10", "Örnek Elektronik", "HC-3200", "Hücre 3200mAh", 1000, "Adet", T),
        ("SA-24003", "20", "Örnek Elektronik", "00123", "Conta özel", 40, "Adet", T + timedelta(days=12))]
post("/gelen/satinalma/excel", files={"dosya": ("satinalma_TEST.xlsx", O.purchase_xlsx(rows))})
post("/excel/2/tamamla")


def photos(n=3):
    """TEST VERİSİ: gri örnek ürün fotoğrafları."""
    ids = []
    for i in range(n):
        r = c.post("/api/dosya", data={"amac": "urun_foto"}, files={"dosya": (f"TEST_urun_{i + 1}.jpg", O.jpg_bytes())},
                   headers={"X-CSRF-Token": CS, "Accept": "application/json"})
        assert r.status_code == 200, r.text
        ids.append(str(r.json()["id"]))
    return ids


def receive(lid, qty):
    post(f"/gelen/satinalma/kalem/{lid}/teslim", {"form_token": tok(f"/gelen/satinalma/kalem/{lid}"), "miktar": str(qty),
                                                  "gelis_tarihi": T.isoformat(), "gelis_sekli": "Kargo", "irsaliye": f"IRS-{lid}{qty}",
                                                  "urun_foto": photos()})


receive(1, 60)
receive(2, 50)
receive(4, 400)
post("/dokuman/siparis/zip", {"siparis": "SA-24001", "urun": ["1", "3"]},
     files={"dosya": ("SA-24001_TEST.zip", O.docs_zip({"BR-001_cizim.pdf": O.pdf_bytes("bara"),
                                                       "KS-200_kesim.pdf": O.pdf_bytes("kasa"),
                                                       "liste.txt": b"eslesmeyen"}))})
import json  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import ZipUpload  # noqa: E402
s = SessionLocal()
zu = s.get(ZipUpload, 1)
ent = json.loads(zu.entries_json)
s.close()
data = {"rev_1": "R01", "rev_3": "R01"}
for e in ent:
    data[f"atama_{e['idx']}"] = str(e["eslesme"][0]) if e["durum"] == "tek" else "atla"
post("/dokuman/zip/1/onayla", data)
post("/gkk/kayit/1/sonuc", {"sonuc": "KABUL", "version": "1"})
post("/gkk/kayit/2/sonuc", {"sonuc": "KISMI", "version": "1", "kabul_miktar": "45", "ret_miktar": "5",
                            "uygunsuzluk": "TEST: 5 adette ölçü dışı"})

post("/tanimlar/musteriler/yeni", {"form_token": tok("/tanimlar/musteriler/yeni"), "name": "TEST Müşteri Enerji A.Ş."})
post("/kullanicilar/yeni", {"form_token": tok("/kullanicilar/yeni"), "full_name": "Ayşe (SSH personeli)", "username": "ayse.ssh",
                            "is_ssh_staff": "1"})
post("/kullanicilar/yeni", {"form_token": tok("/kullanicilar/yeni"), "full_name": "Depo Kullanıcısı", "username": "depo",
                            "password": "DepoDemo1234", "can_login": "1",
                            **{f"perm__{p}__{a}": "1" for p, a in [("panel", "goruntule"), ("gelen.satinalma", "goruntule"),
                                                                   ("gelen.satinalma", "olustur"), ("gelen.satinalma", "onayla"),
                                                                   ("giden.atik", "goruntule"), ("giden.atik", "olustur"),
                                                                   ("giden.atik", "belge"), ("giden.hurda", "goruntule"),
                                                                   ("giden.hurda", "olustur")]}})
post("/gelen/ssh/yeni", {"form_token": tok("/gelen/ssh/yeni"), "musteri": "1", "gonderen": "TEST Müşteri", "urun_kodu": "PRD-77",
                         "urun_adi": "BX-500", "seri_no": "SN-TEST-0001", "gelis_tarihi": (T - timedelta(days=6)).isoformat(),
                         "gelis_sekli": "Kargo", "seri_dogrulandi": "1", "urun_foto": photos()})
for name, hz in (("Karton", ""), ("Plastik", ""), ("Elektronik atık", "1"), ("Atık yağ", "1"), ("Kimyasal atık", "1")):
    post("/tanimlar/atik-turleri/yeni", {"form_token": tok("/tanimlar/atik-turleri/yeni"), "name": name, "is_hazardous": hz})
for name in ("Alüminyum hurda", "Bakır hurda", "Demir hurda", "Kablo hurda"):
    post("/tanimlar/hurda-turleri/yeni", {"form_token": tok("/tanimlar/hurda-turleri/yeni"), "name": name})
post("/giden/hurda/yeni", {"form_token": tok("/giden/hurda/yeni"), "tur": "2", "miktar": "1,2", "birim": "ton",
                           "birim_fiyat": "310", "fiyat_birimi": "kg", "para_birimi": "TRY", "firma": "TEST Hurdacı",
                           "gonderim_tarihi": T.isoformat(), "gonderim_sekli": "Alıcı aracı"})
post("/giden/atik/yeni", {"form_token": tok("/giden/atik/yeni"), "tur": "1", "miktar": "350", "birim": "kg",
                          "firma": "TEST Geri Dönüşüm", "gonderim_tarihi": T.isoformat(), "gonderim_sekli": "Alıcı aracı"})
print("Demo verisi hazır:", DEMO_DIR)
print("Giriş: yonetici / Demo1234  ·  depo / Depo1234")
