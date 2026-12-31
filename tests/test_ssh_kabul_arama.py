"""SSH ürün kabulünde müşteri, ürün kodu ve seri no araması."""
import pytest

from tests.test_senaryolar import O, Web, one, q, upload_products  # ortam değişkenlerini de ayarlar
from tests.test_servis import accept, add
from app.models import Customer


@pytest.fixture(scope="module")
def w():
    w = Web()
    w.login("yonetici", "Yonetici123!")
    up, _ = upload_products(w, O.product_xlsx([("AKU-1", "Akü 80V tanımlı"), ("A-AKU-1", "Başka akü")]))
    w.post(f"/excel/{up.id}/tamamla")
    for n in ("Arama A", "Arama B"):
        w.post("/tanimlar/musteriler/yeni", data={"form_token": w.token("/tanimlar/musteriler/yeni"), "name": n})
    return w


def cid(name):
    return one(Customer, Customer.name == name).id


def seri(w, text="", musteri=""):
    r = w.c.get("/api/ssh-seri", params={"q": text, "musteri": musteri})
    assert r.status_code == 200
    return r.json()


def test_urun_kodu_tam_eslesen_once(w):
    items = w.c.get("/api/urunler?q=aku-1").json()
    assert [i["kod"] for i in items] == ["AKU-1", "A-AKU-1"] and items[0]["ad"] == "Akü 80V tanımlı"


def test_seri_no_onerileri(w):
    a, b = cid("Arama A"), cid("Arama B")
    add(w, "musteri-urunleri", serial_no="ŞRJ-100", customer_id=a, model="24V105Ah")
    add(w, "musteri-urunleri", serial_no="ŞRJ-10", customer_id=b, model="Eski ad", stock_code="AKU-1")
    accept(w, "ŞRJ-100", a)  # müşteri ürününde olmayan kod kabulden tamamlanır, kayıt tek kalır
    accept(w, "KABUL-9", b)  # yalnızca kabulde geçen seri no
    items = seri(w, "srj", a)
    assert [i["seri"] for i in items] == ["ŞRJ-100", "ŞRJ-10"]
    assert items[0]["kod"] == "AKU-1" and items[0]["musteri_adi"] == "Arama A"
    assert items[1]["ad"] == "Akü 80V tanımlı"  # ad ürün tanımından
    assert [i["seri"] for i in seri(w, "ŞRJ-10", a)][0] == "ŞRJ-10"  # tam eşleşen önce
    assert [i["seri"] for i in seri(w, "kabul-9")] == ["KABUL-9"]
    assert seri(w, "%") == [] and seri(w, "x", "abc") == []


def test_yetki_ve_form(w):
    c = Web().c
    assert c.get("/api/ssh-seri?q=x", headers={"Accept": "application/json"}, follow_redirects=False).status_code in (302, 303, 401)
    assert "data-select-search" in w.c.get("/gelen/ssh/yeni").text
