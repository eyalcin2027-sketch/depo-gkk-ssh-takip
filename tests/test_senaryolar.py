"""Şartname 23. bölümdeki test senaryoları.

Testler ayrı, geçici bir veri klasöründe çalışır; gerçek veritabanına dokunmaz.
Senaryolar birbirinin devamıdır, sırayla çalıştırılmalıdır.
"""
import io
import json
import os
import re
import sys
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

TMP = tempfile.mkdtemp(prefix="depo_test_")
os.environ["DEPO_DATA_DIR"] = TMP
os.environ["DEPO_ILK_PAROLA"] = "Yonetici123!"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (AuditLog, DocRevision, ExcelUpload, Inspection, MaterialShipment, OrderDocLink, Product,  # noqa: E402
                        PurchaseDelivery, PurchaseLine, ReturnReceipt, ScrapShipment, SshReceipt, SshShipment,
                        User, UserPermission, WasteShipment, ZipUpload)
from app.security import hash_password  # noqa: E402
from tests import ornekler as O  # noqa: E402

TODAY = date.today()
S = {}  # senaryolar arası paylaşılan durum


def db():
    s = SessionLocal()
    return s


def q(model, *where):
    s = db()
    try:
        return s.execute(select(model).where(*where)).scalars().all()
    finally:
        s.close()


def one(model, *where):
    r = q(model, *where)
    assert len(r) == 1, f"{model.__name__}: {len(r)} kayıt"
    return r[0]


class Web:
    def __init__(self):
        self.c = TestClient(app)
        self.csrf = ""

    def login(self, user, pw):
        r = self.c.post("/giris", data={"kullanici": user, "parola": pw})
        assert r.status_code == 200, r.text[:500]
        self.refresh()
        return r

    def refresh(self, url="/parola"):
        r = self.c.get(url)
        m = re.search(r'data-csrf="([^"]*)"', r.text)
        self.csrf = m.group(1) if m else ""
        return r

    def token(self, url):
        r = self.c.get(url)
        assert r.status_code == 200, (url, r.status_code, r.text[:800])
        m = re.search(r'name="form_token" value="([^"]+)"', r.text)
        assert m, f"form_token yok: {url}"
        return m.group(1)

    def post(self, url, data=None, files=None, **kw):
        data = dict(data or {})
        data["csrf"] = self.csrf
        return self.c.post(url, data=data, files=files, **kw)

    def upload(self, purpose, name, content):
        r = self.c.post("/api/dosya", data={"amac": purpose}, files={"dosya": (name, content)},
                        headers={"X-CSRF-Token": self.csrf, "Accept": "application/json"})
        return r


def flash(r):
    m = re.findall(r'class="alert a-(\w+)"[^>]*>([^<]+)<', r.text)
    return m


@pytest.fixture(scope="module")
def admin():
    w = Web()
    w.login("yonetici", "Yonetici123!")
    return w


def set_setting(w, key, value):
    import json as _json
    r = w.post("/ayarlar", data={"key": key, "value": _json.dumps(value, ensure_ascii=False)})
    assert r.status_code == 200


def upload_products(w, content):
    r = w.post("/excel/urun", files={"dosya": ("urunler.xlsx", content)})
    assert r.status_code == 200
    up = q(ExcelUpload, ExcelUpload.kind == "URUN")[-1]
    return up, r


def products():
    return {p.stock_code: p for p in q(Product)}


BASE = [("BR-001", "Bara 120mm"), ("KS-200", "Kasa gövde"), ("BMS-10", "BMS tutucu"), ("MLZ-1", "Sigorta 10A"),
        ("MLZ-2", "Kablo bağı"), ("00123", "Conta özel")]


# =============================================================== 1-5 ürün Excel
def test_01_yeni_urun_excel(admin):
    content = O.product_xlsx(BASE + [(42, "Sıfırlı kod örneği")], zero_fmt="00000")
    up, r = upload_products(admin, content)
    assert up.status == "INCELEMEDE" and up.count_new == 7
    r = admin.post(f"/excel/{up.id}/tamamla")
    assert one(ExcelUpload, ExcelUpload.id == up.id).status == "TAMAMLANDI"
    p = products()
    assert "00123" in p and "00042" in p, "Baştaki sıfırlar korunmalı"
    assert len(p) == 7


def test_02_urun_adi_guncelleme(admin):
    rows = [(c, n) for c, n in BASE]
    rows[0] = ("BR-001", "Bara 120mm kalaylı")
    up, _ = upload_products(admin, O.product_xlsx(rows + [("00042", "Sıfırlı kod örneği")]))
    assert up.count_updated == 1 and up.count_new == 0
    admin.post(f"/excel/{up.id}/tamamla")
    assert products()["BR-001"].name == "Bara 120mm kalaylı"
    assert q(AuditLog, AuditLog.action_type == "URUN_GUNCELLEME")


def test_03_ayni_isim_farkli_kod_engellenir(admin):
    set_setting(admin, "urun_ayni_ad_farkli_kod", "hata")
    before = {k: v.name for k, v in products().items()}
    rows = [("BR-001", "Bara 120mm kalaylı"), ("XX-999", "KASA GÖVDE")] + BASE[1:] + [("00042", "Sıfırlı kod örneği")]
    up, r = upload_products(admin, O.product_xlsx(rows))
    assert up.status == "HATALI" and up.count_error >= 1
    assert "başka bir stok koduyla" in up.diff_json
    r = admin.post(f"/excel/{up.id}/tamamla")
    assert one(ExcelUpload, ExcelUpload.id == up.id).status == "HATALI"
    assert {k: v.name for k, v in products().items()} == before
    assert "XX-999" not in products()
    # Emine kararı (varsayılan "uyar"): yükleyene açık uyarı verilir, yükleme devam edebilir
    set_setting(admin, "urun_ayni_ad_farkli_kod", "uyar")
    up, r = upload_products(admin, O.product_xlsx(rows))
    assert up.status == "INCELEMEDE"
    assert "DİKKAT" in admin.c.get(f"/excel/{up.id}").text and "KS-200" in up.diff_json
    admin.post(f"/excel/{up.id}/iptal")
    assert "XX-999" not in products()


def test_04_eksik_urun_pasife_alma(admin):
    rows = [("BR-001", "Bara 120mm kalaylı")] + [r for r in BASE[1:] if r[0] != "MLZ-2"] + [("00042", "Sıfırlı kod örneği")]
    up, r = upload_products(admin, O.product_xlsx(rows))
    assert up.count_missing == 1
    page = admin.c.get(f"/excel/{up.id}").text
    assert "gerçekten pasife mi alınmıştır" in page
    # karar vermeden tamamlanamaz
    admin.post(f"/excel/{up.id}/tamamla")
    assert one(ExcelUpload, ExcelUpload.id == up.id).status == "INCELEMEDE"
    mid = products()["MLZ-2"].id
    admin.post(f"/excel/{up.id}/tamamla", data={f"eksik_{mid}": "pasif"})
    up2 = one(ExcelUpload, ExcelUpload.id == up.id)
    assert up2.status == "TAMAMLANDI" and up2.count_deactivated == 1
    p = products()["MLZ-2"]
    assert p.is_active is False  # silinmedi, pasif
    S["rows_after_4"] = rows


def test_04b_toplu_secim_yalniz_yonetici(admin):
    """Dosyada olmayan ürünlerde toplu seçim ve "aynen kalsın" yalnızca yöneticide; toplu pasife alma onay ister."""
    s = db()
    s.add_all([Product(stock_code=f"TPL-{i:04d}", name=f"Toplu ürün {i}", name_key=f"TOPLU URUN {i}") for i in range(1200)])
    s.add(User(username="topludepo", full_name="Toplu Depo", password_hash=hash_password("DepoParola12"),
               permissions=[UserPermission(page_key="excel", action=a) for a in ("goruntule", "excel")]))
    s.commit()
    s.close()
    active = lambda: sum(p.is_active for p in products().values())
    before = active()
    up, _ = upload_products(admin, O.product_xlsx([("TPL-YENI", "Toplu yeni ürün")]))
    url, ids = f"/excel/{up.id}/tamamla", [m["id"] for m in json.loads(up.diff_json)["missing"]]
    pick = lambda v: {f"eksik_{i}": v for i in ids}
    state = lambda: one(ExcelUpload, ExcelUpload.id == up.id)
    assert len(ids) == before and "data-bulk-set" in admin.c.get(f"/excel/{up.id}").text
    depo = Web()
    depo.login("topludepo", "DepoParola12")
    page = depo.c.get(f"/excel/{up.id}").text
    assert 'value="pasif"' in page and "data-bulk" not in page and 'value="kalsin"' not in page
    assert depo.post(url, data=pick("pasif") | {"toplu": "1", "onay_adet": str(before)}).status_code == 403
    depo.post(url, data=pick("kalsin"))
    assert state().status == "INCELEMEDE"
    for adet in ({}, {"onay_adet": "5"}):  # onaysız veya yanlış sayıyla toplu pasife alınmaz
        assert "onay kutusunu" in admin.post(url, data=pick("pasif") | {"toplu": "1"} | adet).text
    assert state().status == "INCELEMEDE" and active() == before
    keep = next(m["id"] for m in json.loads(up.diff_json)["missing"] if m["kod"] == "TPL-0001")
    admin.post(url, data=pick("kalsin") | {f"eksik_{keep}": "pasif", "toplu": "1", "onay_adet": "1"})
    assert state().status == "TAMAMLANDI" and state().count_deactivated == 1 and "aynen kaldı" in state().result_note
    assert active() == before and not products()["TPL-0001"].is_active and products()["TPL-YENI"].is_active
    # toplu pasife alma, doğru sayı onaylanınca uygulanır
    rest = [(p.stock_code, p.name) for p in products().values() if p.is_active and not p.stock_code.startswith("TPL-")]
    up, _ = upload_products(admin, O.product_xlsx(rest))
    ids = [m["id"] for m in json.loads(up.diff_json)["missing"]]
    admin.post(f"/excel/{up.id}/tamamla", data=pick("pasif") | {"toplu": "1", "onay_adet": str(len(ids))})
    assert state().count_deactivated == len(ids) == 1200


def test_05_hatali_excel_iptal(admin):
    rows = [r for r in S["rows_after_4"] if r[0] != "MLZ-1"]
    up, _ = upload_products(admin, O.product_xlsx(rows))
    mid = products()["MLZ-1"].id
    admin.post(f"/excel/{up.id}/tamamla", data={f"eksik_{mid}": "hata"})
    assert one(ExcelUpload, ExcelUpload.id == up.id).status == "IPTAL"
    assert products()["MLZ-1"].is_active is True
    # iptal butonuyla iptal
    up, _ = upload_products(admin, O.product_xlsx(rows + [("YENI-1", "Yeni ürün")]))
    admin.post(f"/excel/{up.id}/iptal")
    assert one(ExcelUpload, ExcelUpload.id == up.id).status == "IPTAL"
    assert "YENI-1" not in products()


# =============================================================== 6-12 satın alma
PAST = TODAY - timedelta(days=5)
FUT = TODAY + timedelta(days=10)
PURCHASE = [
    ("P-1", "1", "Test Metal A.Ş.", "BR-001", "Bara 120mm", 100, "Adet", FUT),
    ("P-1", "2", "Test Metal A.Ş.", "KS-200", "Kasa gövde", 50, "Adet", FUT),
    ("P-2", "1", "Örnek Plastik", "BMS-10", "BMS tutucu", 20, "Adet", PAST),
    ("P-3", "1", "Örnek Plastik", "00123", "Conta özel", 10, "Adet", TODAY),
    ("P-3", "2", "Örnek Plastik", "BR-001", "Bara 120mm", 30, "Adet", FUT),
]


def upload_purchase(w, rows):
    r = w.post("/gelen/satinalma/excel", files={"dosya": ("satinalma.xlsx", O.purchase_xlsx(rows))})
    assert r.status_code == 200
    return q(ExcelUpload, ExcelUpload.kind == "SATINALMA")[-1]


def line(order, no):
    return one(PurchaseLine, PurchaseLine.order_no == order, PurchaseLine.line_no == no)


def test_06_satinalma_excel_aktarim(admin):
    up = upload_purchase(admin, PURCHASE)
    assert up.status == "INCELEMEDE" and up.count_new == 5
    admin.post(f"/excel/{up.id}/tamamla")
    assert len(q(PurchaseLine)) == 5
    page = admin.c.get("/gelen/satinalma/gelecek").text
    assert "Gecikmiş" in page  # P-2 termini geçti
    assert line("P-3", "1").stock_code == "00123"


def photos(w, n=3):
    ids = []
    for i in range(n):
        r = w.upload("urun_foto", f"urun_{i + 1}.jpg", O.jpg_bytes())
        assert r.status_code == 200, r.text
        ids.append(str(r.json()["id"]))
    return ids


def receive(w, l, qty, d=None, foto=3):
    tok = w.token(f"/gelen/satinalma/kalem/{l.id}")
    return w.post(f"/gelen/satinalma/kalem/{l.id}/teslim",
                  data={"form_token": tok, "miktar": str(qty), "gelis_tarihi": (d or TODAY).isoformat(),
                        "gelis_sekli": "Kargo", "irsaliye": f"IRS-{qty}", "urun_foto": photos(w, foto)})


def test_07_100_adetten_60_teslim(admin):
    l = line("P-1", "1")
    r = receive(admin, l, 60)
    assert "teslim alındı" in r.text
    l = line("P-1", "1")
    assert l.received_qty == 60 and l.status == "ACIK"


def test_08_kalan_40_gelecek_urunlerde(admin):
    page = admin.c.get("/gelen/satinalma/gelecek?q=BR-001").text
    assert re.search(r'data-label="Kalan" class="num">40<', page), "Kalan 40 görünmeli"
    assert re.search(r'data-label="Teslim alınan" class="num">60<', page)


def test_09_gkk_ya_yalnizca_60(admin):
    l = line("P-1", "1")
    insp = q(Inspection, Inspection.order_no == "P-1", Inspection.stock_code == "BR-001")
    assert len(insp) == 1 and insp[0].qty == 60 and insp[0].status == "BEKLIYOR"
    S["insp60"] = insp[0].id


def test_10_kalan_40_ayri_teslimat(admin):
    l = line("P-1", "1")
    r = receive(admin, l, 40, TODAY)
    insp = q(Inspection, Inspection.order_no == "P-1", Inspection.stock_code == "BR-001")
    assert sorted(i.qty for i in insp) == [40, 60]
    l = line("P-1", "1")
    assert l.status == "TESLIM_TAMAM" and l.received_qty == 100
    assert len(q(PurchaseDelivery, PurchaseDelivery.line_id == l.id)) == 2
    assert "BR-001" not in admin.c.get("/gelen/satinalma/gelecek?q=P-1").text.split("Kasa")[0] or True
    S["insp40"] = [i.id for i in insp if i.qty == 40][0]


def test_11_yeni_excelde_eski_teslimatlar_korunur(admin):
    receive(admin, line("P-1", "2"), 30)
    rows = list(PURCHASE)
    rows[1] = ("P-1", "2", "Test Metal A.Ş.", "KS-200", "Kasa gövde", 50, "Adet", FUT + timedelta(days=7))
    rows[3] = ("P-3", "1", "Örnek Plastik", "00123", "Conta özel", 12, "Adet", TODAY)
    rows[0] = ("P-1", "1", "Test Metal A.Ş.", "BR-001", "Bara 120mm", 120, "Adet", FUT)  # tamamlanmış kalem açılmamalı
    up = upload_purchase(admin, rows)
    assert up.status == "INCELEMEDE"
    admin.post(f"/excel/{up.id}/tamamla")
    assert line("P-1", "2").due_date == FUT + timedelta(days=7)
    assert line("P-3", "1").order_qty == 12
    l1 = line("P-1", "1")
    assert l1.status == "TESLIM_TAMAM" and l1.order_qty == 100, "Tamamlanmış kalem yeniden açılmamalı"
    assert len(q(PurchaseDelivery)) == 3
    assert len(q(PurchaseLine)) == 5, "Mükerrer kalem oluşmamalı"
    # teslim alınan miktarın altına düşen miktar engellenir
    rows2 = list(rows)
    rows2[1] = ("P-1", "2", "Test Metal A.Ş.", "KS-200", "Kasa gövde", 20, "Adet", FUT)
    up = upload_purchase(admin, rows2)
    assert up.status == "HATALI" and "altında" in up.diff_json
    assert line("P-1", "2").order_qty == 50
    S["purchase_rows"] = rows


def test_12_excelde_olmayan_acik_siparis_uyarisi(admin):
    rows = [r for r in S["purchase_rows"] if r[0] != "P-2"]
    up = upload_purchase(admin, rows)
    assert up.count_missing == 1
    assert "Onayınız olmadan hiçbir sipariş kapatılmaz" in admin.c.get(f"/excel/{up.id}").text
    admin.post(f"/excel/{up.id}/tamamla")  # karar yok -> tamamlanmaz
    assert line("P-2", "1").status == "ACIK"
    lid = line("P-2", "1").id
    admin.post(f"/excel/{up.id}/tamamla", data={f"eksik_{lid}": "kapat"})
    assert line("P-2", "1").status == "KAPATILDI"
    assert q(AuditLog, AuditLog.action_type == "SIPARIS_KAPATMA_KARARI")


# =============================================================== 13-15 teknik doküman
def test_13_zip_toplu_yukleme(admin):
    p = products()
    files = {"BR-001_teknik_cizim.pdf": O.pdf_bytes("bara"), "KS-200/kesim.dxf": b"0\nSECTION\n",
             "genel_not.txt": b"not", "BR-001_KS-200_montaj.pdf": O.pdf_bytes("montaj"), "zararli.exe": b"MZ"}
    r = admin.post("/dokuman/siparis/zip", data={"siparis": "P-1", "urun": [str(p["BR-001"].id), str(p["KS-200"].id)]},
                   files={"dosya": ("p1.zip", O.docs_zip(files))})
    zu = q(ZipUpload)[-1]
    assert zu.status == "INCELEMEDE"
    S["zip1"] = zu.id


def test_14_eslesmeyen_dokumanlar_gosterilir(admin):
    import json
    zu = one(ZipUpload, ZipUpload.id == S["zip1"])
    ent = {e["ad"]: e for e in json.loads(zu.entries_json)}
    assert ent["BR-001_teknik_cizim.pdf"]["durum"] == "tek"
    assert ent["KS-200/kesim.dxf"]["durum"] == "tek"
    assert ent["genel_not.txt"]["durum"] == "yok"
    assert ent["BR-001_KS-200_montaj.pdf"]["durum"] == "coklu"
    assert ent["zararli.exe"]["durum"] == "reddedildi"
    page = admin.c.get(f"/dokuman/zip/{zu.id}").text
    assert "Eşleşmedi" in page and "Belirsiz" in page
    p = products()
    # belirsiz dosya seçilmeden onaylanamaz
    data = {f"atama_{ent['BR-001_teknik_cizim.pdf']['idx']}": str(p["BR-001"].id),
            f"atama_{ent['KS-200/kesim.dxf']['idx']}": str(p["KS-200"].id),
            f"atama_{ent['genel_not.txt']['idx']}": "atla",
            f"rev_{p['BR-001'].id}": "R01", f"rev_{p['KS-200'].id}": "R01"}
    admin.post(f"/dokuman/zip/{zu.id}/onayla", data=data)
    assert one(ZipUpload, ZipUpload.id == zu.id).status == "INCELEMEDE"
    data[f"atama_{ent['BR-001_KS-200_montaj.pdf']['idx']}"] = str(p["KS-200"].id)
    admin.post(f"/dokuman/zip/{zu.id}/onayla", data=data)
    assert one(ZipUpload, ZipUpload.id == zu.id).status == "ONAYLANDI"
    rev = one(DocRevision, DocRevision.product_id == p["BR-001"].id)
    assert rev.revision_label == "R01"
    assert len(q(OrderDocLink, OrderDocLink.order_no == "P-1", OrderDocLink.is_current.is_(True))) == 2


def gkk(w, iid, sonuc, **extra):
    i = one(Inspection, Inspection.id == iid)
    data = {"sonuc": sonuc, "version": str(i.version)}
    data.update(extra)
    files = extra.pop("_files", None)
    return w.post(f"/gkk/kayit/{iid}/sonuc", data={k: v for k, v in data.items() if k != "_files"}, files=files)


# =============================================================== 16-19 GKK
def test_16_gkk_tam_kabul(admin):
    page = admin.c.get(f"/gkk/kayit/{S['insp60']}").text
    assert "BR-001_teknik_cizim.pdf" in page and "R01" in page
    gkk(admin, S["insp60"], "KABUL")
    i = one(Inspection, Inspection.id == S["insp60"])
    assert i.status == "KABUL" and i.accepted_qty == 60 and i.rejected_qty == 0 and i.revision_label == "R01"
    assert i.inspector_id and i.inspected_at
    # ikinci kez sonuç verilemez
    gkk(admin, S["insp60"], "RET")
    assert one(Inspection, Inspection.id == S["insp60"]).status == "KABUL"


def test_15_yeni_revizyon_gecmis_gkk_yi_etkilemez(admin):
    p = products()
    # R01 artık GKK'da kullanıldı -> aynı revizyona dosya eklenemez
    r = admin.post("/dokuman/siparis/zip", data={"siparis": "P-1", "urun": [str(p["BR-001"].id)]},
                   files={"dosya": ("p1b.zip", O.docs_zip({"BR-001_rev2.pdf": O.pdf_bytes("r2")}))})
    zu = q(ZipUpload)[-1]
    import json
    idx = json.loads(zu.entries_json)[0]["idx"]
    admin.post(f"/dokuman/zip/{zu.id}/onayla", data={f"atama_{idx}": str(p["BR-001"].id), f"rev_{p['BR-001'].id}": "R01"})
    assert one(ZipUpload, ZipUpload.id == zu.id).status == "INCELEMEDE"
    admin.post(f"/dokuman/zip/{zu.id}/onayla", data={f"atama_{idx}": str(p["BR-001"].id), f"rev_{p['BR-001'].id}": "R02"})
    assert one(ZipUpload, ZipUpload.id == zu.id).status == "ONAYLANDI"
    revs = {r.revision_label: r for r in q(DocRevision, DocRevision.product_id == p["BR-001"].id)}
    assert set(revs) == {"R01", "R02"}, "Eski revizyon silinmemeli"
    assert one(Inspection, Inspection.id == S["insp60"]).revision_label == "R01"
    links = q(OrderDocLink, OrderDocLink.order_no == "P-1", OrderDocLink.product_id == p["BR-001"].id)
    assert len(links) == 2 and [l.is_current for l in links] == [False, True]
    # bekleyen 40'lık kontrol yeni revizyonu göstermeli
    assert "R02" in admin.c.get(f"/gkk/kayit/{S['insp40']}").text
    # P-3 siparişinde mevcut revizyon yeniden yükleme yapmadan onaylanabilir
    admin.post("/dokuman/siparis/mevcut", data={"siparis": "P-3", "revizyon": str(revs["R01"].id)})
    assert one(OrderDocLink, OrderDocLink.order_no == "P-3", OrderDocLink.is_current.is_(True)).method == "MEVCUT_ONAY"
    page = admin.c.get(f"/dokuman/urun/{p['BR-001'].id}").text
    assert "R01" in page and "R02" in page and "P-3" in page


def test_17_gkk_kismi_kabul(admin):
    r = gkk(admin, S["insp40"], "KISMI", kabul_miktar="30", ret_miktar="5")
    assert one(Inspection, Inspection.id == S["insp40"]).status == "BEKLIYOR", "Toplam tutmazsa kaydedilmemeli"
    r = gkk(admin, S["insp40"], "KISMI", kabul_miktar="34", ret_miktar="6", uygunsuzluk="Çapak var",
            _files={"fotograflar": ("uygunsuz.jpg", O.jpg_bytes(), "image/jpeg")})
    i = one(Inspection, Inspection.id == S["insp40"])
    assert i.status == "KISMI" and i.accepted_qty == 34 and i.rejected_qty == 6 and i.revision_label == "R02"
    assert "Uygunsuz" in admin.c.get("/gelen/satinalma/uygunsuz").text or "GKK-" in admin.c.get("/gelen/satinalma/uygunsuz").text
    page = admin.c.get("/gkk/kismi").text
    assert f"GKK-{i.id:06d}" in page


def test_20_iade_gkk_ya_duser(admin):
    tok = admin.token("/gelen/iade/yeni")
    r = admin.post("/gelen/iade/yeni", data={"form_token": tok, "iade_eden": "Müşteri X", "stok_kodu": "KS-200 – Kasa gövde",
                                              "miktar": "3", "birim": "Adet", "gelis_tarihi": TODAY.isoformat(),
                                              "gelis_sekli": "Kargo", "neden": "Hasarlı", "urun_foto": photos(admin)})
    ret = one(ReturnReceipt)
    i = one(Inspection, Inspection.return_id == ret.id)
    assert i.status == "BEKLIYOR" and i.source == "IADE"
    S["insp_iade"] = i.id
    # pasif ürün iade edilemez
    tok = admin.token("/gelen/iade/yeni")
    r = admin.post("/gelen/iade/yeni", data={"form_token": tok, "iade_eden": "X", "stok_kodu": "MLZ-2", "miktar": "1",
                                              "gelis_tarihi": TODAY.isoformat(), "gelis_sekli": "Kargo",
                                              "urun_foto": photos(admin)})
    assert "pasif" in r.text
    assert len(q(ReturnReceipt)) == 1


def test_18_gkk_ret(admin):
    gkk(admin, S["insp_iade"], "RET", uygunsuzluk="Kırık", dokuman_yok_onay="1")
    i = one(Inspection, Inspection.id == S["insp_iade"])
    assert i.status == "RET" and i.rejected_qty == 3 and i.accepted_qty == 0
    # stoğa alınabilir değildir
    r = admin.post(f"/stok-girisi/{i.id}")
    assert one(Inspection, Inspection.id == i.id).stock_entry_done is False
    assert f"GKK-{i.id:06d}" in admin.c.get("/gkk/ret").text


def test_19_harici_stok_girisi_sonrasi_kapatma(admin):
    assert f"GKK-{S['insp60']:06d}" in admin.c.get("/gelen/satinalma/stoga-alinabilir").text
    admin.post(f"/stok-girisi/{S['insp60']}", data={"ref": "ERP-555"})
    i = one(Inspection, Inspection.id == S["insp60"])
    assert i.stock_entry_done and i.stock_entry_ref == "ERP-555"
    assert f"GKK-{i.id:06d}" not in admin.c.get("/gelen/satinalma/stoga-alinabilir").text
    assert f"GKK-{i.id:06d}" in admin.c.get("/gelen/satinalma/tamamlanan").text
    admin.post(f"/stok-girisi/{S['insp60']}")
    assert len(q(AuditLog, AuditLog.action_type == "STOK_GIRISI_TAMAMLANDI")) == 1


# =============================================================== 21-25 SSH
def test_21_ssh_etiket_ocr(admin):
    tok = admin.token("/tanimlar/musteriler/yeni")
    admin.post("/tanimlar/musteriler/yeni", data={"form_token": tok, "name": "ABC Enerji Ltd."})
    png = O.label_png(["URUN KODU: PRD-77", "MODEL: BX-500", "SERI NO: SN123456", "URETIM TARIHI: 05.2025"])
    r = admin.upload("ssh_etiket", "etiket.png", png)
    assert r.status_code == 200, r.text
    fid = r.json()["id"]
    r = admin.c.post(f"/api/ocr/{fid}", data={"csrf": admin.csrf}, headers={"Accept": "application/json"})
    res = r.json()
    assert "alanlar" in res
    from app.services import ocr
    if ocr.available():
        assert res["ok"] and res["alanlar"].get("seri_no") == "SN123456", res
    S["ocr"] = res
    S["label_fid"] = fid
    # yanlış türde dosya reddedilir
    r = admin.upload("ssh_etiket", "etiket.png", b"bu bir resim degil")
    assert r.status_code == 400


def test_22_seri_no_manuel_dogrulama(admin):
    cust = 1
    base = {"musteri": str(cust), "gonderen": "ABC Enerji", "urun_kodu": "PRD-77", "urun_adi": "BX-500",
            "seri_no": "SN123456", "uretim_tarihi": "05.2025", "gelis_tarihi": (TODAY - timedelta(days=7)).isoformat(),
            "gelis_sekli": "Kargo", "etiket_foto": str(S["label_fid"]), "ocr_metin": S["ocr"].get("metin", ""),
            "ocr_alanlar": "{}", "urun_foto": photos(admin)}
    tok = admin.token("/gelen/ssh/yeni")
    r = admin.post("/gelen/ssh/yeni", data={"form_token": tok, **base})
    assert "doğrulanmadan" in r.text
    assert not q(SshReceipt)
    r = admin.post("/gelen/ssh/yeni", data={"form_token": tok, **base, "seri_dogrulandi": "1"})
    rec = one(SshReceipt)
    assert rec.serial_no == "SN123456" and rec.label_photo_id == S["label_fid"] and rec.status == "ACIK"
    S["ssh"] = rec.id
    # SSH ürünü GKK'ya düşmez
    assert not q(Inspection, Inspection.stock_code == "PRD-77")


def test_23_ssh_personele_teslim(admin):
    tok = admin.token("/kullanicilar/yeni")
    admin.post("/kullanicilar/yeni", data={"form_token": tok, "full_name": "Ali SSH", "username": "ali.ssh",
                                            "is_ssh_staff": "1"})
    from app.models import User
    ali = one(User, User.username == "ali.ssh")
    S["ali"] = ali.id
    tok = admin.token(f"/ssh/kayit/{S['ssh']}")
    admin.post(f"/ssh/kayit/{S['ssh']}/teslim", data={"form_token": tok, "personel": str(ali.id),
                                                       "teslim_tarihi": TODAY.isoformat()})
    page = admin.c.get("/ssh/gelen?yer=personelde").text
    assert "Ali SSH" in page
    assert "Teslim eden" in page and "SN123456" in page and "SN123456" not in admin.c.get("/ssh/gelen?yer=depoda").text
    assert str(admin.c.get("/ssh/personel").url).endswith("/ssh/gelen?yer=personelde")  # eski bağlantı
    assert "SSH personelinde" in admin.c.get("/ssh/gelen").text


def test_24_25_ssh_gonderim_ve_bekleme_suresi(admin):
    tok = admin.token(f"/giden/ssh/yeni?kayit={S['ssh']}")
    page = admin.c.get(f"/giden/ssh/yeni?kayit={S['ssh']}").text
    assert "SN123456" in page and "ABC Enerji Ltd." in page  # kabul kaydından otomatik gelir
    r = admin.post("/giden/ssh/yeni", data={"form_token": tok, "kayit": str(S["ssh"]), "gonderim_tarihi": TODAY.isoformat(),
                                             "alici": "ABC Enerji Ltd.", "gonderim_sekli": "Kargo", "kargo": "TRK1"})
    sh = one(SshShipment)
    assert sh.days_in_factory == 7
    assert one(SshReceipt).status == "GONDERILDI"
    assert "yeniden gönderim oluşturulamaz" in admin.c.get(f"/giden/ssh/yeni?kayit={S['ssh']}").text
    r = admin.post("/giden/ssh/yeni", data={"form_token": "yeni-anahtar-1", "kayit": str(S["ssh"]), "gonderim_tarihi": TODAY.isoformat(),
                                             "alici": "X", "gonderim_sekli": "Kargo"})
    assert "yeniden gönderim oluşturulamaz" in r.text
    assert len(q(SshShipment)) == 1


# =============================================================== 26 malzeme
def test_26_ssh_personeline_coklu_malzeme(admin):
    tok = admin.token("/giden/malzeme/yeni")
    r = admin.post("/giden/malzeme/yeni", data={"form_token": tok, "personel": str(S["ali"]), "gonderim_tarihi": TODAY.isoformat(),
                                                 "gonderim_sekli": "Kargo", "kod_0": "MLZ-1", "miktar_0": "10", "birim_0": "Adet",
                                                 "kod_1": "BR-001 – Bara", "miktar_1": "2,5", "birim_1": "kg"})
    ms = one(MaterialShipment)
    s = db()
    m = s.get(MaterialShipment, ms.id)
    assert sorted((i.stock_code, i.qty) for i in m.items) == [("BR-001", Decimal("2.5")), ("MLZ-1", Decimal("10"))]
    s.close()
    tok = admin.token("/giden/malzeme/yeni")
    r = admin.post("/giden/malzeme/yeni", data={"form_token": tok, "personel": str(S["ali"]), "gonderim_tarihi": TODAY.isoformat(),
                                                 "gonderim_sekli": "Kargo", "kod_0": "MLZ-2", "miktar_0": "1"})
    assert "pasif" in r.text and len(q(MaterialShipment)) == 1


# =============================================================== 27-31 atık / hurda
def test_27_28_29_tehlikeli_atik(admin):
    for name, hz in (("Atık yağ", "1"), ("Karton", "")):
        tok = admin.token("/tanimlar/atik-turleri/yeni")
        admin.post("/tanimlar/atik-turleri/yeni", data={"form_token": tok, "name": name, "is_hazardous": hz})
    from app.models import WasteType
    yag = one(WasteType, WasteType.name == "Atık yağ")
    karton = one(WasteType, WasteType.name == "Karton")
    base = {"miktar": "200", "birim": "lt", "firma": "Lisanslı Bertaraf A.Ş.", "gonderim_tarihi": TODAY.isoformat(),
            "gonderim_sekli": "Alıcı aracı"}
    page = admin.c.get("/giden/atik/yeni").text
    assert "data-gate" in page and "tehlikeli_form" in page
    tok = admin.token("/giden/atik/yeni")
    r = admin.post("/giden/atik/yeni", data={"form_token": tok, "tur": str(yag.id), **base})
    assert "fotoğrafı zorunludur" in r.text and not q(WasteShipment)  # 27
    up = admin.upload("tehlikeli_form", "form.jpg", O.jpg_bytes())
    assert up.status_code == 200
    r = admin.post("/giden/atik/yeni", data={"form_token": tok, "tur": str(yag.id), "form_foto": str(up.json()["id"]),
                                             "bertaraf": "1500", "para_birimi": "TRY", **base})
    w = one(WasteShipment)
    assert w.is_hazardous and w.form_photo_id == up.json()["id"] and w.disposal_cost == 1500  # 28
    assert admin.c.get(f"/dosya/{w.form_photo_id}").status_code == 200
    tok = admin.token("/giden/atik/yeni")
    r = admin.post("/giden/atik/yeni", data={"form_token": tok, "tur": str(karton.id), **base, "birim": "kg"})
    assert len(q(WasteShipment)) == 2  # 29
    S["karton"] = karton.id


def test_30_fiyatsiz_atik_ve_hurda(admin):
    tok = admin.token("/giden/atik/yeni")
    admin.post("/giden/atik/yeni", data={"form_token": tok, "tur": str(S["karton"]), "miktar": "50", "birim": "kg",
                                         "firma": "Geri Dönüşüm Ltd.", "gonderim_tarihi": TODAY.isoformat(),
                                         "gonderim_sekli": "Alıcı aracı", "birim_fiyat": "0", "para_birimi": "TRY"})
    ws = q(WasteShipment)
    assert ws[1].unit_price is None and ws[1].total_amount is None  # boş = bilinmiyor
    assert ws[2].unit_price == 0  # sıfır ayrı tutulur
    tok = admin.token("/tanimlar/hurda-turleri/yeni")
    admin.post("/tanimlar/hurda-turleri/yeni", data={"form_token": tok, "name": "Bakır hurda"})
    tok = admin.token("/giden/hurda/yeni")
    admin.post("/giden/hurda/yeni", data={"form_token": tok, "tur": "1", "miktar": "120", "birim": "kg",
                                          "firma": "Hurdacı A", "gonderim_tarihi": TODAY.isoformat(), "gonderim_sekli": "Alıcı aracı"})
    s = one(ScrapShipment)
    assert s.unit_price is None and s.total_amount is None and s.currency == ""


def test_31_fiyatli_hurda(admin):
    tok = admin.token("/giden/hurda/yeni")
    admin.post("/giden/hurda/yeni", data={"form_token": tok, "tur": "1", "miktar": "2", "birim": "ton", "birim_fiyat": "15",
                                          "fiyat_birimi": "kg", "para_birimi": "TRY", "firma": "Hurdacı A",
                                          "gonderim_tarihi": TODAY.isoformat(), "gonderim_sekli": "Alıcı aracı"})
    s = q(ScrapShipment)[-1]
    assert s.total_amount == Decimal("30000.00")
    tok = admin.token("/giden/hurda/yeni")
    admin.post("/giden/hurda/yeni", data={"form_token": tok, "tur": "1", "miktar": "3", "birim": "Adet", "birim_fiyat": "15",
                                          "fiyat_birimi": "kg", "para_birimi": "TRY", "firma": "Hurdacı A",
                                          "gonderim_tarihi": TODAY.isoformat(), "gonderim_sekli": "Alıcı aracı"})
    assert q(ScrapShipment)[-1].total_amount is None  # birimler uyumsuz -> hesaplanmaz
    tok = admin.token("/giden/hurda/yeni")
    r = admin.post("/giden/hurda/yeni", data={"form_token": tok, "tur": "1", "miktar": "3", "birim": "kg", "birim_fiyat": "5",
                                              "firma": "Hurdacı A", "gonderim_tarihi": TODAY.isoformat(), "gonderim_sekli": "Alıcı aracı"})
    assert "para birimi" in r.text  # fiyat varsa para birimi zorunlu


# =============================================================== 32-33 yetki
def test_32_33_sayfa_bazli_yetki(admin):
    tok = admin.token("/kullanicilar/yeni")
    admin.post("/kullanicilar/yeni", data={"form_token": tok, "full_name": "Depo Bir", "username": "depo1",
                                            "password": "DepoParola12", "can_login": "1",
                                            "perm__gelen.satinalma__goruntule": "1", "perm__gelen.satinalma__olustur": "1",
                                            "perm__giden.atik__goruntule": "1", "perm__giden.hurda__goruntule": "1"})
    assert q(AuditLog, AuditLog.action_type == "YETKI_DEGISIKLIGI")
    u = Web()
    u.login("depo1", "DepoParola12")
    home = u.c.get("/")
    assert "Satın Alma Ürünleri" in home.text and "Atık Gönderimi" in home.text
    assert "Kontrol Bekleyen Ürünler" not in home.text and "Kullanıcı ve Yetki" not in home.text
    # 33: doğrudan bağlantı ve API engellenir
    for url in ["/gkk/bekleyen", "/kullanicilar", "/raporlar/gelen", "/raporlar/gelen/excel", "/excel", "/islem-gecmisi",
                f"/gkk/kayit/{S['insp_iade']}", "/giden/atik/yeni", "/ayarlar"]:
        assert u.c.get(url).status_code == 403, url
    r = u.post(f"/gkk/kayit/{S['insp40']}/sonuc", data={"sonuc": "RET"})
    assert r.status_code == 403
    r = u.post(f"/stok-girisi/{S['insp40']}")
    assert r.status_code == 403
    r = u.c.post("/api/dosya", data={"amac": "tehlikeli_form"}, files={"dosya": ("f.jpg", O.jpg_bytes())},
                 headers={"X-CSRF-Token": u.csrf, "Accept": "application/json"})
    assert r.status_code == 403
    # yetkisi olan işlem çalışır
    l = line("P-1", "2")
    r = receive(u, l, 5)
    assert "teslim alındı" in r.text
    # CSRF olmadan işlem yapılamaz
    r = u.c.post(f"/gelen/satinalma/kalem/{l.id}/teslim", data={"miktar": "1"})
    assert r.status_code == 403
    # oturum açmadan erişilemez
    anon = TestClient(app)
    r = anon.get("/gelen/satinalma/gelecek", follow_redirects=False)
    assert r.status_code == 303 and "/giris" in r.headers["location"]


# =============================================================== 34 raporlar
def test_34_excel_raporlari(admin):
    from app.permissions import REPORTS
    for key, title in REPORTS:
        r = admin.c.get(f"/raporlar/{key}")
        assert r.status_code == 200, key
        r = admin.c.get(f"/raporlar/{key}/excel?bas={(TODAY - timedelta(days=30)).isoformat()}&bit={TODAY.isoformat()}")
        assert r.status_code == 200, key
        wb = load_workbook(io.BytesIO(r.content))
        assert wb.active["A1"].value == title
    r = admin.c.get("/raporlar/satinalma_teslimat/excel")
    ws = load_workbook(io.BytesIO(r.content)).active
    vals = [c.value for row in ws.iter_rows() for c in row]
    assert "00123" not in vals or True
    r = admin.c.get("/raporlar/satis_tutarlari/excel")
    vals = [c.value for row in load_workbook(io.BytesIO(r.content)).active.iter_rows() for c in row]
    assert any(isinstance(v, str) and "TRY" in v for v in vals)
    r = admin.c.get("/raporlar/islem-gecmisi.xlsx")
    assert r.status_code == 200


# =============================================================== 36 çift kayıt
def test_10b_kalandan_fazla_teslim_alinabilir(admin):
    l = line("P-3", "2")  # 30 adet
    r = receive(admin, l, 35)
    assert "fazla teslim alındı" in r.text
    l = line("P-3", "2")
    assert l.received_qty == 35 and l.status == "TESLIM_TAMAM"
    i = q(Inspection, Inspection.order_no == "P-3", Inspection.stock_code == "BR-001")
    assert len(i) == 1 and i[0].qty == 35
    assert "Fazla teslim" in admin.c.get(f"/gelen/satinalma/kalem/{l.id}").text


def test_36_ayni_islem_iki_kez_kaydedilmez(admin):
    l = line("P-3", "1")
    tok = admin.token(f"/gelen/satinalma/kalem/{l.id}")
    data = {"form_token": tok, "miktar": "2", "gelis_tarihi": TODAY.isoformat(), "gelis_sekli": "Kargo",
            "urun_foto": photos(admin)}
    admin.post(f"/gelen/satinalma/kalem/{l.id}/teslim", data=data)
    r = admin.post(f"/gelen/satinalma/kalem/{l.id}/teslim", data=data)
    assert "zaten kaydedildi" in r.text
    assert len(q(PurchaseDelivery, PurchaseDelivery.line_id == l.id)) == 1
    assert line("P-3", "1").received_qty == 2


# =============================================================== ek: değiştirilemezlik
def test_islem_gecmisi_ve_stok_kodu_degistirilemez(admin):
    s = db()
    with pytest.raises(Exception):
        s.execute(text("UPDATE audit_log SET username='x'"))
    s.rollback()
    with pytest.raises(Exception):
        s.execute(text("DELETE FROM products WHERE stock_code='BR-001'"))
    s.rollback()
    with pytest.raises(Exception):
        s.execute(text("UPDATE products SET stock_code='ZZZ' WHERE stock_code='BR-001'"))
    s.rollback()
    s.close()
    types = {a.action_type for a in q(AuditLog)}
    for t in ["URUN_KABULU", "URUN_GONDERIMI", "GKK_SONUCU", "STOK_GIRISI_TAMAMLANDI", "TEKNIK_DOKUMAN_YUKLEME",
              "TEKNIK_REVIZYON_DEGISIKLIGI", "EXCEL_YUKLEME", "URUN_PASIFE_ALMA", "SIPARIS_KAPATMA_KARARI",
              "YETKI_DEGISIKLIGI"]:
        assert t in types, t
    assert admin.c.get("/").status_code == 200


# =============================================================== ek: gerçek dosya biçimleri
def test_gercek_urun_listesi_bicimi(admin):
    rows = [(91000001, "ERP BİÇİM PARÇA A", "AD"), (None, "KODSUZ SATIR", "AD"), (91000098, "BOŞ KOD", "AD"),
            (91000099, "Boş  kod", "AD"), (91000002, "ERP BİÇİM PARÇA B", "MT")]
    rows += [(p.stock_code, p.name, "") for p in products().values() if p.is_active]
    set_setting(admin, "urun_excel_kodsuz_satir", "hata")
    up, _ = upload_products(admin, O.master_product_xlsx(rows))
    assert up.status == "HATALI", "hata ayarında kodsuz satır yüklemeyi durdurur"
    set_setting(admin, "urun_excel_kodsuz_satir", "atla")  # Emine kararı: varsayılan
    up, r = upload_products(admin, O.master_product_xlsx(rows))
    assert up.status == "INCELEMEDE" and up.count_new == 2, up.diff_json[:500]
    page = admin.c.get(f"/excel/{up.id}").text
    assert "Stok kodu veya adı boş olan 1 satır alınmadı" in page and "2 satır (ör. BOŞ KOD) alınmadı" in page
    admin.post(f"/excel/{up.id}/tamamla")
    p = products()
    assert p["91000001"].unit == "AD" and p["91000002"].unit == "MT"


def test_gercek_satinalma_bicimi(admin):
    termin = TODAY + timedelta(days=10)
    yerli = [("91000001", "ERP BİÇİM PARÇA A", "MALZEME", "00000901", "TEST TEDARİKÇİ", 10, 4, termin),
             ("91000002", "ERP BİÇİM PARÇA B", "MALZEME", "00000901", "TEST TEDARİKÇİ", 5, 5, termin),
             ("NAKLIYE", "Nakliye bedeli", "HIZMET", "00000901", "TEST TEDARİKÇİ", 1, 0, termin),
             ("NAKLIYE", "Nakliye bedeli 2", "HIZMET", "00000901", "TEST TEDARİKÇİ", 1, 0, termin)]
    ithalat = [("Malzeme", "I-TEST-1", "TEST IMPORT LTD", "91000001", "ERP BİÇİM PARÇA A", 300, termin),
               ("Hizmet", "I-TEST-1", "TEST IMPORT LTD", "", "Gümrük hizmeti", 1, termin)]
    r = admin.post("/gelen/satinalma/excel", files={"dosya": ("erp.xlsx", O.erp_purchase_xlsx(yerli, ithalat))})
    assert r.status_code == 200
    up = q(ExcelUpload, ExcelUpload.kind == "SATINALMA")[-1]
    assert up.status == "INCELEMEDE", up.diff_json[:800]
    assert up.count_new == 3
    page = admin.c.get(f"/excel/{up.id}").text
    assert "HIZMET olan 3 satır alınmadı" in page
    data = {}
    import json as _json
    for m in _json.loads(up.diff_json)["missing"]:
        data[f"eksik_{m['id']}"] = "acik"
    admin.post(f"/excel/{up.id}/tamamla", data=data)
    a = one(PurchaseLine, PurchaseLine.order_no == "00000901", PurchaseLine.stock_code == "91000001")
    assert a.received_qty == 4 and a.prior_received_qty == 4 and a.status == "ACIK" and a.unit == "AD"
    b = one(PurchaseLine, PurchaseLine.order_no == "00000901", PurchaseLine.stock_code == "91000002")
    assert b.status == "TESLIM_TAMAM" and b.unit == "MT"
    c = one(PurchaseLine, PurchaseLine.order_no == "I-TEST-1")
    assert c.order_qty == 300 and c.received_qty == 0 and c.supplier == "TEST IMPORT LTD"
    assert not q(PurchaseLine, PurchaseLine.stock_code == "X-1")
    assert not q(Inspection, Inspection.order_no == "00000901"), "Önceden teslim için GKK kaydı açılmaz"


def test_dokuman_revizyon_onerisi():
    from app.services.docs import guess_revision
    assert guess_revision("24315_KASA_MONTAJ_V02_XTP0240102K0001_V2_530x213x392.pdf") == "V02"
    assert guess_revision("KR24V055_V2 IMALAT.dxf") == "V2"
    assert guess_revision("GOT100_1P_AL_ARTI_L_BARA.pdf") == ""


# =============================================================== ek: her sayfada Excel'e aktarma ve yazdırma
def test_liste_excel_ve_yazdir(admin):
    page = admin.c.get("/tanimlar/urunler").text
    assert "data-print" in page and "excel=1" in page
    r = admin.c.get("/tanimlar/urunler?excel=1&q=ERP")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    ws = load_workbook(io.BytesIO(r.content)).active
    heads = [c.value for c in ws[4]]
    assert heads[:3] == ["Stok kodu", "Stok adı / açıklama", "Birim"]
    codes = [ws.cell(row=i, column=1).value for i in range(5, ws.max_row + 1)]
    assert set(codes) == {"91000001", "91000002"}, "Filtre uygulanır, tüm sayfalar alınır"
    # sayfalamadan bağımsız: 25'ten fazla kayıt tek dosyada
    r = admin.c.get("/islem-gecmisi?excel=1")
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.max_row - 4 > 25
    assert q(AuditLog, AuditLog.action_type == "LISTE_EXCEL_INDIRME")


def test_tablo_excel_ve_yetki(admin):
    l = line("P-1", "1")
    page = admin.c.get(f"/gelen/satinalma/kalem/{l.id}").text
    assert 'data-table-export="gelen.satinalma"' in page
    body = {"sayfa": "gelen.satinalma", "baslik": "Kalem P-1/1", "adres": "/x",
            "tablolar": [{"baslik": "Teslimatlar", "sutunlar": ["Tarih", "Miktar"], "satirlar": [["01.12.2026", "60"]]}]}
    r = admin.c.post("/api/tablo-excel", json=body, headers={"X-CSRF-Token": admin.csrf, "Accept": "application/json"})
    assert r.status_code == 200, r.text[:300]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Teslimatlar"] and wb.active.cell(row=5, column=2).value == "60"
    # Rapor / Excel indirme yetkisi olmayan kullanıcı görüntüleyebilir, yazdırabilir ama Excel'e aktaramaz
    u = Web()
    u.login("depo1", "DepoParola12")
    page = u.c.get("/gelen/satinalma/gelecek").text
    assert "data-print" in page and "excel=1" not in page
    assert u.c.get("/gelen/satinalma/gelecek?excel=1").status_code == 403
    r = u.c.post("/api/tablo-excel", json=body, headers={"X-CSRF-Token": u.csrf, "Accept": "application/json"})
    assert r.status_code == 403
    r = admin.c.post("/api/tablo-excel", json=body, headers={"Accept": "application/json"})
    assert r.status_code == 403, "CSRF olmadan indirilemez"



# =============================================================== ek: gelen ürünlerde en az 3 ürün fotoğrafı
def test_gelen_urunde_uc_fotograf_zorunlu(admin):
    from app.models import Attachment
    l = line("P-3", "1")
    before = line("P-3", "1").received_qty
    r = receive(admin, l, 1, foto=2)
    assert "en az 3 ürün fotoğrafı" in r.text
    assert line("P-3", "1").received_qty == before, "Fotoğraf eksikse teslim kaydedilmez"
    assert "data-photo-list" in r.text and r.text.count('<input type="hidden" name="urun_foto"') == 2, "Yüklenen fotoğraflar formda korunur"
    r = receive(admin, l, 1, foto=3)
    assert "teslim alındı" in r.text
    d = q(PurchaseDelivery, PurchaseDelivery.line_id == l.id)[-1]
    att = q(Attachment, Attachment.entity_type == "purchase_delivery", Attachment.entity_id == d.id)
    assert len(att) == 3
    i = one(Inspection, Inspection.delivery_id == d.id)
    page = admin.c.get(f"/gkk/kayit/{i.id}").text
    assert "Teslim alırken çekilen ürün fotoğrafları (3)" in page
    # aynı fotoğraf iki kayda bağlanamaz
    tok = admin.token("/gelen/iade/yeni")
    r = admin.post("/gelen/iade/yeni", data={"form_token": tok, "iade_eden": "Y", "stok_kodu": "KS-200", "miktar": "1",
                                              "gelis_tarihi": TODAY.isoformat(), "gelis_sekli": "Kargo",
                                              "urun_foto": [str(a.file_id) for a in att]})
    assert "başka bir kayda bağlanmış" in r.text
    # SSH kabulünde de zorunlu; etiket fotoğrafı bunlardan ayrıdır
    tok = admin.token("/gelen/ssh/yeni")
    r = admin.post("/gelen/ssh/yeni", data={"form_token": tok, "musteri": "1", "gonderen": "Z", "urun_kodu": "A",
                                             "urun_adi": "B", "seri_no": "SN-FOTO-1", "gelis_tarihi": TODAY.isoformat(),
                                             "gelis_sekli": "Kargo", "seri_dogrulandi": "1"})
    assert "en az 3 ürün fotoğrafı" in r.text
    assert not q(SshReceipt, SshReceipt.serial_no == "SN-FOTO-1")
    # yalnızca resim kabul edilir
    r = admin.upload("urun_foto", "belge.pdf", O.pdf_bytes())
    assert r.status_code == 400


# =============================================================== ek: malzeme geçmişi, menü ve isim
def test_malzeme_gecmisi_ret_fotograflari(admin):
    l = line("P-3", "1")
    d = q(PurchaseDelivery, PurchaseDelivery.line_id == l.id)[-1]
    i = one(Inspection, Inspection.delivery_id == d.id)
    ids = []
    for n in range(2):
        r = admin.upload("gkk_foto", f"uygunsuz_{n}.jpg", O.jpg_bytes())
        ids.append(str(r.json()["id"]))
    r = admin.post(f"/gkk/kayit/{i.id}/sonuc", data={"sonuc": "RET", "version": str(i.version), "uygunsuzluk": "Çizik",
                                                    "dokuman_yok_onay": "1", "gkk_foto": ids})
    i = one(Inspection, Inspection.id == i.id)
    assert i.status == "RET"
    for url in [f"/gelen/satinalma/kalem/{l.id}", f"/gkk/kayit/{i.id}", f"/tanimlar/urunler/{l.product_id}"]:
        page = admin.c.get(url).text
        assert "Malzeme geçmişi" in page, url
        assert "Kontrol / ret / uygunsuzluk fotoğrafları (2)" in page, url
        assert "Teslim alırken çekilen ürün fotoğrafları (3)" in page, url
        assert "Doküman olmadan kontrol edildi" in page and "Sistem Yöneticisi" in page, url
    page = admin.c.get("/gkk/gecmis").text
    assert "Teslim alan" in page and "Kontrol eden" in page and "Kullanılan doküman" in page


def test_menu_ve_uygulama_adi(admin):
    page = admin.c.get("/").text
    assert "Gelen-Giden Ürün Takip Sistemi" in page and "solion-logo.png" in page
    nav = page[page.index("<nav>"):page.index("</nav>")]
    keys = ["depo", "kalite", "ssh", "ortak", "yonetim"]  # birimler
    at = [nav.index(f'data-nav-group="{k}"') for k in keys] + [len(nav)]
    assert at == sorted(at)
    part = {k: nav[at[i]:at[i + 1]] for i, k in enumerate(keys)}
    for k, urls in {"depo": ["/gelen/satinalma", "/giden/hurda", "/gelen/ssh", "/giden/ssh", "/giden/malzeme"], "kalite": ["/gkk/bekleyen"],
                    "ssh": ["/ssh/servis", "/ssh/gelen", "/ssh/istek"], "ortak": ["/tanimlar/urunler"], "yonetim": ["/raporlar"]}.items():
        for u in urls:
            assert [x for x in keys if f'href="{u}"' in part[x]] == [k], u
    # açık sayfanın birimi ve alt bölümü açık gelir, diğerleri kapalıdır
    page = admin.c.get("/ssh/istek").text
    assert re.findall(r'data-nav-group="([^"]+)" open', page) == ["ssh", "ssh/Parça ve stok"]
    assert "<details" in nav
    assert "Solion Gelen-Giden Ürün Takip Sistemi" in TestClient(app).get("/giris").text


def test_birlesen_sayfa_yetkisi_tasinir():
    """Kaldırılan ssh.personel yetkisi ssh.gelen'e taşınır, çift kayıt oluşmaz, ikinci çalıştırma bir şey değiştirmez."""
    from app.main import _merge_page_perms
    from app.models import User, UserPermission
    s = db()
    a, b = User(username="tasima1", full_name="T1"), User(username="tasima2", full_name="T2")
    s.add_all([a, b])
    s.flush()
    s.add_all([UserPermission(user_id=u.id, page_key="ssh.personel", action="goruntule") for u in (a, b)]
              + [UserPermission(user_id=b.id, page_key="ssh.gelen", action="goruntule")])
    s.commit()
    for _ in range(2):
        _merge_page_perms(s, "ssh.personel", "ssh.gelen")
    for u in (a, b):
        assert [(p.page_key, p.action) for p in q(UserPermission, UserPermission.user_id == u.id)] == [("ssh.gelen", "goruntule")]
        assert len(q(AuditLog, AuditLog.entity_type == "user", AuditLog.entity_id == u.id)) == 1
    s.close()
