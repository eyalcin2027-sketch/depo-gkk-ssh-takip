"""El yazısı not listesindeki revizeler (2026-12-29). Tek başına da çalışır: python -m pytest tests/test_revize.py"""
import io
import re
from datetime import date, datetime, time, timedelta
from urllib.parse import quote

import pytest
from openpyxl import load_workbook

from tests.test_senaryolar import O, Web, db, one, q  # ortam değişkenlerini de ayarlar
from tests.test_servis import add, d, order
from app.models import Customer, StoredFile, User
from app.models_servis import Machine, ServiceOrder
from app.permissions import PAGES
from app.routes.servis_tanim import TABLES

T = date.today()
S = {}


@pytest.fixture(scope="module")
def w():
    w = Web()
    w.login("yonetici", "Yonetici123!")
    return w


def _customer(w):
    if not q(Customer, Customer.name == "Revize Müşterisi"):
        w.post("/tanimlar/musteriler/yeni", data={"form_token": w.token("/tanimlar/musteriler/yeni"), "name": "Revize Müşterisi"})
    return one(Customer, Customer.name == "Revize Müşterisi").id


def _new_order(w, serial, **extra):
    a = _customer(w)
    if not q(Machine, Machine.serial_no == serial):
        add(w, "musteri-urunleri", serial_no=serial, customer_id=a, model="24V105Ah ŞARJLI")
    mid = one(Machine, Machine.serial_no == serial).id
    w.post("/ssh/servis/yeni", data={"form_token": w.token(f"/ssh/servis/yeni?urun={mid}"), "urun": mid, "type_id": d("servis_turu", "Arıza / Onarım"),
                                     "complaint": "Not listesi", **extra})
    return q(ServiceOrder, ServiceOrder.machine_id == mid)[-1].id


def test_yeni_is_servis_kaydi_alindi(w):
    new = d("servis_durumu", "Servis Kaydı Alındı")
    oid = _new_order(w, "NOT-1", status_id=d("servis_durumu", "Tamir Tamamlandı"))  # formdan başka durum gönderilse de otomatiktir
    assert order(oid).status_id == new and 'name="status_id"' not in w.c.get(f"/ssh/servis/yeni?urun={order(oid).machine_id}").text
    S["n1"] = oid


def test_is_emri_urun_aramasi(w):
    assert "NOT-1" in w.c.get("/ssh/servis/yeni?ara=sarjli+musterisi").text  # Türkçe harf ve kelime sırası fark etmez
    part = w.c.get("/ssh/servis/yeni?parca=1&ara=not-1").text
    assert "<html" not in part and "NOT-1" in part and f"/ssh/servis/{S['n1']}" in part
    assert "ürün bulunamadı" in w.c.get("/ssh/servis/yeni?parca=1&ara=olmayan123").text
    assert "ürün bulunamadı" in w.c.get("/ssh/servis/yeni?parca=1&ara=%25").text


def test_sutun_filtreleri_ve_sayfa_boyu(w):
    for i in range(2, 5):
        _new_order(w, f"NOT-{i}")
    url = "/ssh/servis?gorunum=tumu"
    cols = re.findall(r'data-col="(\d+)" data-label="([^"]+)"', w.c.get(url).text)
    no = {label: i for i, label in cols}
    assert len(cols) == 20
    vals = w.c.get(f"{url}&degerler={no['Servis durumu']}").json()["degerler"]
    assert dict(vals)["Servis Kaydı Alındı"] >= 4 and sum(n for _, n in vals) == len(q(ServiceOrder))
    body = lambda x: w.c.get(url + x).text.split("<tbody>")[1].split("</tbody>")[0]
    # birden çok sütun ve bir sütunda birden çok değer aynı anda
    both = body(f"&s{no['Seri no']}=NOT-2&s{no['Seri no']}=NOT-3&s{no['Servis durumu']}=Servis+Kaydı+Alındı&a{no['Müşteri']}=musterisi")
    assert "NOT-2" in both and "NOT-3" in both and "NOT-4" not in both and both.count("<tr") == 2
    assert "Kayıt bulunamadı" in body(f"&s{no['Seri no']}=NOT-2&a{no['Müşteri']}=olmayan")
    # filtre görünen sayfaya değil listenin tamamına uygulanır, sayfalama filtreden sonradır
    page = w.c.get(f"{url}&adet=15&a{no['Seri no']}=not-").text
    assert "Toplam 4 kayıt" in page and "option selected>15" in page
    assert "option selected>15" in w.c.get("/tanimlar/musteriler").text  # seçim diğer listelerde de geçerli
    assert "option selected>15" in w.c.get(f"{url}&adet=7").text
    w.c.get(f"{url}&adet=25")
    # Excel yalnızca filtrelenen satırları içerir
    ws = load_workbook(io.BytesIO(w.c.get(f"{url}&excel=1&s{no['Seri no']}=NOT-2").content)).active
    text = str(list(ws.values))
    assert "NOT-2" in text and "NOT-3" not in text and "Seri no: NOT-2" in text


def test_her_listede_filtre_ve_sayfa_boyu_calisir(w):
    pages = {p.url for p in PAGES.values()} | {f"/ssh/t/{s}" for s in TABLES} | {"/ssh/servis?gorunum=bekleyen", "/ssh/servis?gorunum=kapali"}
    n = 0
    for u in sorted(pages):
        r = w.c.get(u)
        if "data-list" not in r.text:
            continue
        n += 1
        u = str(r.url).removeprefix("http://testserver")  # menü adresi alt sekmeye yönlendirebilir
        sep = "&" if "?" in u else "?"
        for i in re.findall(r'data-col="(\d+)"', r.text):
            data = w.c.get(f"{u}{sep}degerler={i}").json()["degerler"]
            if data:
                hit = w.c.get(f"{u}{sep}s{i}={quote(data[0][0])}")
                assert hit.status_code == 200 and f"Toplam {data[0][1]} kayıt" in hit.text, (u, i, data[0])
    assert n >= 40, n


def test_raporda_sutun_filtresi(w):
    url = f"/raporlar/servis_is_emri?bas={T}&bit={T}"
    no = {label: i for i, label in re.findall(r'data-col="(\d+)" data-label="([^"]+)"', w.c.get(url).text)}
    assert "Toplam 1 kayıt" in w.c.get(f"{url}&s{no['Seri no']}=NOT-2").text
    x = w.c.get(f"/raporlar/servis_is_emri/excel?bas={T}&bit={T}&s{no['Seri no']}=NOT-2")
    text = str(list(load_workbook(io.BytesIO(x.content)).active.values))
    assert "NOT-2" in text and "NOT-3" not in text


def test_personel_tanimla_ve_is_ata(w):
    w.post("/ssh/atama/personel", data={"ad": "Şükrü Çağlı"})
    u = one(User, User.full_name == "Şükrü Çağlı")
    assert u.is_ssh_staff and not u.can_login and u.username == "sukru.cagli"
    assert "zaten var" in w.post("/ssh/atama/personel", data={"ad": "şükrü çağlı"}).text
    w.post("/ssh/atama", data={"personel": u.id, "is": S["n1"]})
    assert order(S["n1"]).staff_id == u.id
    n = "/kullanicilar/yeni"
    w.post(n, data={"form_token": w.token(n), "full_name": "Ofis Kişisi", "username": "ofis1"})
    o = one(User, User.username == "ofis1")
    w.post("/ssh/atama/personel", data={"kullanici": o.id})
    assert one(User, User.username == "ofis1").is_ssh_staff
    # Detaylar sekmesinden de atanır
    x = order(S["n1"])
    w.post(f"/ssh/servis/{x.id}/kaydet", data={"sekme": "detay", "version": x.version, "status_id": x.status_id, "type_id": x.type_id, "staff_id": o.id})
    assert order(x.id).staff_id == o.id


def test_ajandada_tasima(w):
    oid = S["n1"]
    head = {"Accept": "application/json"}

    def move(day, version=None):
        return w.c.post("/ssh/ajanda/tasi", headers=head, data={"csrf": w.csrf, "is": oid, "version": version or order(oid).version, "gun": day})
    assert f'data-id="{oid}"' in w.c.get("/ssh/ajanda").text.split("data-free>")[1].split("</details>")[0]
    v = order(oid).version
    r = move((T + timedelta(days=1)).isoformat())
    assert r.status_code == 200 and r.json()["saat"] == "09:00" and r.json()["version"] == order(oid).version
    assert "değiştirildi" in move(T.isoformat(), v).json()["hata"]
    w.post(f"/ssh/servis/{oid}/kaydet", data={"sekme": "randevu", "version": order(oid).version, "appt_start": f"{T}T23:00", "appt_end": f"{T + timedelta(days=1)}T01:30",
                                              "staff_id": order(oid).staff_id})
    move((T + timedelta(days=3)).isoformat())
    o = order(oid)
    assert o.appt_start == datetime.combine(T + timedelta(days=3), time(23)) and o.appt_end - o.appt_start == timedelta(hours=2, minutes=30)
    assert move("yarın").status_code == 400
    assert move("").status_code == 200 and order(oid).appt_start is None


def test_ajanda_tasima_yetkisi(w):
    x = Web()
    u = "/kullanicilar/yeni"
    w.post(u, data={"form_token": w.token(u), "full_name": "Yalnız Bakan", "username": "bakan", "password": "BakanParola1", "can_login": "1",
                    "perm__srv.ajanda__goruntule": "1"})
    x.login("bakan", "BakanParola1")
    assert "data-move" not in x.c.get("/ssh/ajanda").text
    assert x.c.post("/ssh/ajanda/tasi", data={"csrf": x.csrf, "is": S["n1"], "version": 1, "gun": T.isoformat()}).status_code == 403


def test_kameradan_hemen_ekleme(w):
    oid = S["n1"]
    page = w.c.get(f"/ssh/servis/{oid}").text
    assert 'accept="video/*" capture="environment"' in page
    vid = w.upload("servis_dosya", "VID.MOV", b"\x00\x00\x00\x14ftypqt  " + b"0" * 50).json()["id"]
    r = w.c.post(f"/ssh/servis/{oid}/dosya", data={"csrf": w.csrf, "hemen": "1", "servis_dosya": vid, "dosya_aciklama": "Eski BMS"})
    assert r.json() == {"eklenen": 1}
    r = w.c.post(f"/ssh/servis/{oid}/dosya", data={"csrf": w.csrf, "hemen": "1", "servis_dosya": vid})
    assert r.status_code == 400 and "hata" in r.json()
    assert "Eski BMS" in w.c.get(f"/ssh/servis/{oid}?sekme=dosya").text


def test_buyuk_video_sinirlari(w, monkeypatch):
    from app import config
    head = b"\x00\x00\x00\x18ftypmp42"
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 1)
    monkeypatch.setattr(config, "MAX_VIDEO_MB", 3)
    r = w.upload("servis_dosya", "uzun.mp4", head + b"0" * (2 << 20))
    assert r.status_code == 200 and one(StoredFile, StoredFile.id == r.json()["id"]).size == 12 + (2 << 20)
    assert "en fazla 3 MB" in w.upload("servis_dosya", "cok.mp4", head + b"0" * (4 << 20)).json()["hata"]
    assert "en fazla 1 MB" in w.upload("servis_dosya", "b.jpg", O.jpg_bytes() + b"0" * (2 << 20)).json()["hata"]


def test_servis_formu_fieldco_duzeni_ve_pdf(w):
    oid = S["n1"]
    o = order(oid)
    m = one(Machine, Machine.id == o.machine_id)
    w.post(f"/ssh/t/musteri-urunleri/{m.id}", data={"serial_no": m.serial_no, "customer_id": m.customer_id, "model": m.model, "stock_code": "Solion-24V105Ah",
           "serial_no2": "SN2-9", "warranty_start": "2022-01-06", "warranty_end": "2025-01-06", "is_active": "1"})
    w.post(f"/ssh/servis/{oid}/kaydet", data={"sekme": "randevu", "version": o.version, "visit_start": f"{T}T10:00", "visit_end": f"{T}T12:05", "staff_id": o.staff_id})
    page = f"/ssh/servis/{oid}?sekme=maliyet"
    for text, price, qty, charge in (("SM120 BMS", "145", "1", "Garanti"), ("Balans", "100", "1", "Ücretli"), ("İşçilik X", "50", "2", "İyi Niyet Garantisi")):
        w.post(f"/ssh/servis/{oid}/satir", data={"form_token": w.token(page), "kind": "DIGER", "text": text, "qty": qty, "price": price, "currency": "USD", "charge": charge})
    add(w, "ticari-kosullar", name="Test koşulu", note="Test metni ğüşıöç", sort="1")
    fid = w.upload("servis_dosya", "bms.jpg", O.jpg_bytes()).json()["id"]
    w.c.post(f"/ssh/servis/{oid}/dosya", data={"csrf": w.csrf, "hemen": "1", "servis_dosya": fid, "dosya_aciklama": "Yeni BMS SM120"})
    form = w.c.get(f"/ssh/servis/{oid}/form").text
    # örnek rapordaki tutarlar: ara toplam 345, indirim 245, toplam 100, KDV 20, genel toplam 120
    for v in ("345,00 USD", "245,00 USD", "100,00 USD", "20,00 USD", "120,00 USD", "2 saat 5 dk", "Garanti süresi dolmuş", "06.01.2022 – 06.01.2025", "SN2-9",
              "Yeni BMS SM120", "Test metni"):
        assert v in form, v
    r = w.c.get(f"/ssh/servis/{oid}/form.pdf")
    assert r.headers["content-type"] == "application/pdf" and r.content[:4] == b"%PDF" and "attachment" in r.headers["content-disposition"]
    with db() as s:  # sayfaya sığmayan metinler de PDF'i bozmaz
        x = s.get(ServiceOrder, oid)
        x.complaint, x.done_text = "uzun açıklama " * 280, "tek paragraf " * 600
        s.commit()
    r = w.c.get(f"/ssh/servis/{oid}/form.pdf?fiyat=0", follow_redirects=False)
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
