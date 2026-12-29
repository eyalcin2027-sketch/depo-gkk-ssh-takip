"""El yazısı not listesindeki revizeler (2026-12-29). Tek başına da çalışır: python -m pytest tests/test_revize.py"""
import base64
import io
import json
import re
from datetime import date, datetime, time, timedelta
from urllib.parse import quote

import pytest
from openpyxl import load_workbook

from tests.test_senaryolar import O, Web, db, one, q  # ortam değişkenlerini de ayarlar
from tests.test_servis import add, d, order
from app.models import AuditLog, Customer, StoredFile, User
from app.models_servis import CustomerLocation, Machine, ServiceDef, ServiceOrder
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
    term = one(ServiceDef, ServiceDef.name == "Test koşulu")
    w.c.post(f"/ssh/servis/{oid}/form/kosullar", data={"csrf": w.csrf, "kosul": term.id, f"metin_{term.id}": term.note})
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


def _png(blank=False):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (400, 160), "white")
    if not blank:
        ImageDraw.Draw(im).line([(20, 120), (120, 30), (200, 130), (380, 40)], fill="#0b1f4b", width=7)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def test_musteri_imzasi_forma_gelir(w):
    oid = S["n1"]
    url = f"/ssh/servis/{oid}/imza"
    assert url in w.c.get(f"/ssh/servis/{oid}").text and "sign-pad" in w.c.get(url).text

    def sign(**data):
        return w.c.post(url, data={"csrf": w.csrf, **data})
    for data, msg in (({"ad": "", "imza": _png()}, "adını soyadını"), ({"ad": "Ali", "imza": ""}, "Önce müşteri"), ({"ad": "Ali", "imza": _png(True)}, "Önce müşteri"),
                      ({"ad": "Ali", "imza": "data:image/png;base64,QUJD"}, "okunamadı"), ({"ad": "Ali", "imza": "data:image/svg+xml;base64,QUJD"}, "Önce müşteri")):
        r = sign(**data)
        assert r.status_code == 400 and msg in r.json()["hata"], data["imza"][:40]
    assert not q(StoredFile, StoredFile.purpose == "musteri_imza")
    assert sign(ad="Ali Şen", imza=_png()).json() == {"adres": f"/ssh/servis/{oid}/form"}
    assert sign(ad="Veli Öz", imza=_png()).status_code == 200  # yeni imza eskisinin yerine geçer
    old, new = q(StoredFile, StoredFile.purpose == "musteri_imza")
    form = w.c.get(f"/ssh/servis/{oid}/form").text
    assert f'src="/dosya/{new.id}"' in form and f"/dosya/{old.id}" not in form and "Ad soyad: Veli Öz" in form
    assert w.c.get(f"/ssh/servis/{oid}/form.pdf").content[:4] == b"%PDF"
    assert len(q(AuditLog, AuditLog.action_type == "MUSTERI_IMZASI")) == 2
    x = Web()
    x.login("bakan", "BakanParola1")
    assert x.c.get(url).status_code == 403 and x.c.post(url, data={"csrf": x.csrf, "ad": "A", "imza": _png()}).status_code == 403


def test_ticari_kosullar_secmeli(w):
    oid = S["n1"]
    url = f"/ssh/servis/{oid}/form"
    add(w, "ticari-kosullar", name="Ödeme", note="Ana ödeme metni", sort="2")
    t = one(ServiceDef, ServiceDef.name == "Ödeme")

    def printed():
        return w.c.get(url).text.split('id="kosullar"')[1].split("</div>")[0]
    assert "Ana ödeme" not in printed() and "Ana ödeme metni" in w.c.get(url).text  # seçilmeden formda çıkmaz
    r = w.c.post(url + "/kosullar", data={"csrf": w.csrf, "kosul": t.id, f"metin_{t.id}": "Bu forma özel <metin>"})
    assert r.json() == {"tamam": True}
    assert "Bu forma özel &lt;metin&gt;" in printed() and "Test koşulu" not in printed()
    assert one(ServiceDef, ServiceDef.id == t.id).note == "Ana ödeme metni"  # ana liste değişmez
    assert "Bu forma özel" in w.c.get(f"/ssh/servis/{oid}/imza").text
    assert w.c.get(url + ".pdf").content[:4] == b"%PDF"
    other = next(o for o in q(ServiceOrder) if o.id != oid)
    assert "Bu forma özel" not in w.c.get(f"/ssh/servis/{other.id}/form").text
    w.c.post(url + "/kosullar", data={"csrf": w.csrf})
    assert "Bu forma özel" not in w.c.get(url).text
    x = Web()
    x.login("bakan", "BakanParola1")
    assert x.c.post(url + "/kosullar", data={"csrf": x.csrf}).status_code == 403


def _setting(w, key, value):
    r = w.post("/ayarlar", data={"key": key, "value": json.dumps(value)})
    assert r.status_code == 200
    return r.text


def _pdf_links(w, oid):
    pdf = w.c.get(f"/ssh/servis/{oid}/form.pdf")
    assert pdf.content[:4] == b"%PDF"
    return {x.decode() for x in re.findall(rb"/URI \(([^)]*/paylas/[^)]*)\)", pdf.content)}


def test_formdaki_resim_ve_video_baglantilari(w):
    oid = S["n1"]
    vid = w.upload("servis_dosya", "iphone.mov", b"\x00\x00\x00\x14ftypqt  " + b"0" * 500).json()["id"]
    img = w.upload("servis_dosya", "sahne.jpg", O.jpg_bytes()).json()["id"]
    for fid in (vid, img):
        w.c.post(f"/ssh/servis/{oid}/dosya", data={"csrf": w.csrf, "hemen": "1", "servis_dosya": fid})
    form = w.c.get(f"/ssh/servis/{oid}/form").text
    key = re.search(rf'href="/paylas/([^/"]+)/{vid}"', form).group(1)
    assert f'href="/paylas/{key}/{img}"' in form and "Videoyu aç" in form
    assert "<th>Bağlantı</th>" in form and f'<img src="/dosya/{img}"' not in form  # resimler formda görünmez, yalnızca bağlantı
    links = _pdf_links(w, oid)
    assert {f"http://testserver/paylas/{key}/{x}" for x in (vid, img)} <= links  # PDF'te sitenin tam adresi
    sign = max(q(StoredFile, StoredFile.purpose == "musteri_imza"), key=lambda f: f.id).id
    assert not any(x.endswith(f"/{sign}") for x in links)

    # ayar kapalıyken: girişe yönlenir, girişten sonra dosya açılır; yetki aynen geçerlidir
    link = f"/paylas/{key}/{vid}"
    guest = Web()
    r = guest.c.get(link)
    assert str(r.url.path) == "/giris" and f'value="/dosya/{vid}/ac"' in r.text
    r = guest.c.post("/giris", data={"kullanici": "yonetici", "parola": "Yonetici123!", "sonra": f"/dosya/{vid}/ac"})
    assert r.url.path == f"/dosya/{vid}/ac" and f'<video src="/dosya/{vid}"' in r.text
    assert guest.c.get(f"/giris?sonra=/dosya/{vid}/ac").url.path == f"/dosya/{vid}/ac"
    r = guest.c.get(f"/dosya/{vid}", headers={"Range": "bytes=0-9"})  # ileri sarma
    assert r.status_code == 206 and r.headers["content-disposition"].startswith("inline")
    assert guest.c.get(f"/dosya/{vid}?indir=1").headers["content-disposition"].startswith("attachment")
    bakan = Web()
    bakan.login("bakan", "BakanParola1")
    assert bakan.c.get(link).status_code == 403
    anon = Web()
    assert anon.c.get(link + "/dosya").status_code == 404 and "Bağlantı açılamıyor" in anon.c.get(link + "/dosya").text

    # ayar açılınca önceden üretilmiş bağlantı girişsiz açılır, yalnızca o formdaki dosya için
    assert "http:// veya https://" in _setting(w, "site_adresi", "javascript:alert(1)")
    _setting(w, "site_adresi", "https://servis.ornek.test/")
    _setting(w, "musteri_baglantilari", True)
    try:
        assert all(x.startswith("https://servis.ornek.test/paylas/") for x in _pdf_links(w, oid))
        r = anon.c.get(link)
        assert r.status_code == 200 and r.url.path == link and f'src="{link}/dosya"' in r.text and "/static/" not in r.text
        assert anon.c.get(link + "/dosya").content[4:8] == b"ftyp"
        assert anon.c.get(f"/paylas/{key}/{sign}").status_code == 404  # imza formdan ayrı açılmaz
        assert anon.c.get(f"/paylas/yanlis/{vid}").status_code == 404
        other = w.upload("servis_dosya", "baska.jpg", O.jpg_bytes()).json()["id"]
        assert anon.c.get(f"/paylas/{key}/{other}/dosya").status_code == 404
        assert anon.c.get(f"/dosya/{vid}").url.path == "/giris"  # iç adres girişsiz açılmaz
        assert bakan.post(f"/ssh/servis/{oid}/form/baglanti-iptal").status_code == 403
        assert "iptal edildi" in w.post(f"/ssh/servis/{oid}/form/baglanti-iptal").text
        assert anon.c.get(link).status_code == 404 and anon.c.get(link + "/dosya").status_code == 404
        fresh = re.search(rf'href="(/paylas/[^/"]+/{vid})"', w.c.get(f"/ssh/servis/{oid}/form").text).group(1)
        assert fresh != link and anon.c.get(fresh).status_code == 200
    finally:
        _setting(w, "musteri_baglantilari", False)
        _setting(w, "site_adresi", "")
    assert anon.c.get(fresh).url.path == "/giris"


def test_aramada_konum(w):
    a = _customer(w)
    add(w, "lokasyonlar", customer_id=a, name="Ayhanlar Platform", city="DİYARBAKIR", district="Kayapınar")
    loc = one(CustomerLocation, CustomerLocation.name == "Ayhanlar Platform").id
    add(w, "musteri-urunleri", serial_no="KONUM-1", customer_id=a, location_id=loc, model="24V210Ah")
    oid = _new_order(w, "KONUM-1")
    _new_order(w, "KONUM-2")
    assert order(oid).location_id == loc
    for term in ("Ayhanlar Platform", "AYHANLAR", "diyarbakır", "kayapinar", "konum-1 ayhanlar"):  # Türkçe harf farkı aramayı bozmaz
        for url in ("/ssh/servis?gorunum=acik&q=", "/ssh/atama?q=", "/ssh/servis/yeni?parca=1&ara=", "/ssh/t/musteri-urunleri?q="):
            page = w.c.get(url + quote(term)).text
            assert "KONUM-1" in page and "KONUM-2" not in page, (url, term)
    assert "KONUM-2" in w.c.get("/ssh/servis?q=KONUM").text  # konumu olmayan iş listeden düşmez
    assert "KONUM-1 DİYARBAKIR Kayapınar" in w.c.get("/ssh/ajanda").text
    w.post(f"/ssh/servis/{oid}/kaydet", data={"sekme": "detay", "version": order(oid).version, "type_id": order(oid).type_id,
                                              "status_id": d("servis_durumu", "Fabrikaya Gönderilecek")})
    assert "KONUM-1" in w.c.get("/gelen/ssh/bekleyen?q=ayhanlar").text and "KONUM-1" not in w.c.get("/gelen/ssh/bekleyen?q=izmir").text
    r = w.post("/ssh/atama", data={"q": "ayhanlar", "servis": ""})
    assert "Önce atanacak" in r.text and "q=ayhanlar" in str(r.url)


def test_aramanin_gectigi_yer(w):
    def text(url):
        return re.sub(r"<[^>]+>", "", w.c.get(url).text)
    oid, other = _new_order(w, "M3849"), _new_order(w, "M4515")
    add(w, "lokasyonlar", customer_id=_customer(w), name="Murat Vinç")
    with db() as s:
        s.get(ServiceOrder, oid).location_id = one(CustomerLocation, CustomerLocation.name == "Murat Vinç").id
        s.get(ServiceOrder, other).done_text = "Akü kontrol edildi, hücre değerleri normal. Ürün MURAT Bey'e teslim edildi."
        s.commit()
    page = w.c.get("/ssh/servis?q=murat").text
    assert "M3849" in page and "M4515" in page and page.count('class="hit') == 2 and page.count("<mark>") == 1
    assert "normal. Ürün MURAT Bey&#39;e teslim edildi." in text("/ssh/servis?q=murat")
    assert "yapılanlar" in re.search(r'name="q"[^>]*placeholder="([^"]*)"', page).group(1)
    assert "geçtiği yer" not in w.c.get("/ssh/servis?q=M3849").text and "geçtiği yer" not in w.c.get("/ssh/servis").text
    # ek sütun, sütun filtrelerinin sırasını değiştirmez (3: seri no)
    page = w.c.get("/ssh/servis?q=murat&s3=M4515").text
    assert "M4515" in page and "M3849" not in page
    assert "<mark>Not</mark>" in w.c.get("/ssh/atama?q=not listesi".replace(" ", "+")).text


def _machine(serial):
    return one(Machine, Machine.serial_no == serial)


def _warranty(serial):
    m = _machine(serial)
    return [x and x.isoformat() for x in (m.warranty_start, m.warranty_end, m.elec_warranty_start, m.elec_warranty_end)]


def test_garanti_bitisi_hesaplanir(w):
    c = _customer(w)

    def new(serial, **data):
        add(w, "musteri-urunleri", serial_no=serial, customer_id=c, model="48V", **data)
        return _warranty(serial)
    assert "hücre 3 yıl, elektronik 5 yıl" in w.c.get("/ssh/t/musteri-urunleri/yeni").text
    assert new("GR-1", warranty_start="2022-01-06") == ["2022-01-06", "2025-01-06", "2022-01-06", "2027-01-06"]
    assert new("GR-2", warranty_start="2024-02-29") == ["2024-02-29", "2027-02-28", "2024-02-29", "2029-02-28"]
    assert new("GR-3", warranty_start="2026-01-01", warranty_end="2027-01-01", elec_warranty_start="2026-02-01", elec_warranty_end="2026-08-01") == \
        ["2026-01-01", "2027-01-01", "2026-02-01", "2026-08-01"]  # elle yazılan ezilmez
    assert new("GR-4") == [None] * 4
    # kayıtlı ürün düzenlenince hesap yapılmaz
    m = _machine("GR-4")
    edit = f"/ssh/t/musteri-urunleri/{m.id}"
    assert "data-warranty" not in w.c.get(edit).text
    w.post(edit, data={"serial_no": "GR-4", "customer_id": c, "model": "48V", "warranty_start": "2026-01-01", "is_active": "1"})
    assert _warranty("GR-4") == ["2026-01-01", None, None, None]
    assert "0 ile 30" in _setting(w, "garanti_hucre_yil", 50)
    _setting(w, "garanti_hucre_yil", 2)
    _setting(w, "garanti_elektronik_yil", 0)
    try:
        assert new("GR-5", warranty_start="2026-01-01") == ["2026-01-01", "2028-01-01", None, None]
    finally:
        _setting(w, "garanti_hucre_yil", 3)
        _setting(w, "garanti_elektronik_yil", 5)


def test_garanti_excel_yuklemesi(w):
    from app.services.servis_aktarim import KINDS
    c = one(Customer, Customer.id == _customer(w)).name
    names = ["serial_no", "customer", "model", "warranty_start", "warranty_end"]
    fields = {f["name"]: f["label"] for f in KINDS["urunler"]["fields"]}
    rows = [["GX-1", c, "48V", "06.01.2022", ""], ["GX-2", c, "48V", "06.01.2022", "06.01.2024"], ["GR-4", c, "48V", "01.01.2026", ""]]
    data = "\n".join(";".join(r) for r in [[fields[n] for n in names], *rows]).encode("utf-8-sig")
    url = str(w.c.post("/ssh/aktar", data={"csrf": w.csrf, "tur": "urunler"}, files={"dosya": ("u.csv", data)}).url)
    r = w.post(url, data={"form_token": w.token(url), "eylem": "aktar", **{f"col_{n}": i for i, n in enumerate(names)}})
    assert "Yükleme tamamlandı" in r.text
    assert _warranty("GX-1") == ["2022-01-06", None, None, None]  # Excel'den yüklemede hesap yapılmaz
    assert _warranty("GX-2") == ["2022-01-06", "2024-01-06", None, None]  # dosyadaki tarihler olduğu gibi kalır
    assert _warranty("GR-4") == ["2026-01-01", None, None, None]  # kayıtlı ürün


def test_garanti_basliklari(w):
    from app.services.servis_aktarim import KINDS, norm_header
    for url in ("/ssh/t/musteri-urunleri/yeni", f"/ssh/t/musteri-urunleri/{_machine('GR-1').id}"):
        page = w.c.get(url).text
        assert "Hücre garanti başlangıcı" in page and "Hücre garanti bitişi" in page
        assert "Garanti başlangıç tarihi" not in page and ">Hücre garantisi<" not in page
    assert "Hücre garanti bitişi" in w.c.get("/ssh/t/musteri-urunleri").text
    keys = {f["name"]: f["keys"] for f in KINDS["urunler"]["fields"]}  # eski Excel ve Fieldco başlıkları tanınır
    assert all(norm_header(x) in keys["warranty_start"] for x in ("Garanti başlangıç tarihi", "Garanti başlangıç", "Hücre garanti başlangıcı"))
    assert all(norm_header(x) in keys["warranty_end"] for x in ("Garanti bitiş tarihi", "Garanti Bitiş", "Hücre garanti bitişi"))


def test_garanti_durumu():
    from app.services.garanti import status
    day = date(2026, 1, 6)
    for cell, elec, text in ((None, None, ""), (day, None, "Garanti kapsamında"), (date(2026, 1, 5), None, "Garanti süresi dolmuş"),
                             (date(2025, 1, 6), date(2027, 1, 6), "Hücre garantisi dolmuş, Elektronik garantisi sürüyor"),
                             (date(2025, 1, 6), date(2025, 1, 6), "Garanti süresi dolmuş")):
        assert status(Machine(warranty_end=cell, elec_warranty_end=elec), day) == text


def test_yetkili_servis_adresi_forma_gelir(w):
    from app.models_servis import ServiceRegion
    from scripts.servis_adresi import fill
    add(w, "servisler", name="FABRİKA ADRES")
    rid = one(ServiceRegion, ServiceRegion.name == "FABRİKA ADRES").id
    oid = S["n1"]
    with db() as s:
        s.get(ServiceOrder, oid).region_id = rid
        s.commit()
    box = lambda: w.c.get(f"/ssh/servis/{oid}/form").text.split("Yetkili servis /")[1].split("rep-foot")[0]
    assert "<br>FABRİKA ADRES" in box() and "Adres ekle" in box() and f"/ssh/t/servisler/{rid}" in box()
    new = dict(company="Örnek Lokasyon", address="Örnek Cad. No:1", district="MERKEZ", city="ANTALYA")
    with db() as s:
        assert fill(s, "fabrika adres", new) == (list(new), [])
        s.commit()
    assert all(x in box() for x in ("Örnek Lokasyon", "Örnek Cad. No:1", "MERKEZ / ANTALYA", "Adresi düzenle"))
    with db() as s:  # dolu alanın üstüne yazılmaz
        assert fill(s, "FABRİKA ADRES", {**new, "address": "Başka"})[0] == []
        assert s.get(ServiceRegion, rid).address == "Örnek Cad. No:1"
    assert w.c.get(f"/ssh/servis/{oid}/form.pdf").content[:4] == b"%PDF"


def test_durum_listeden_degisir(w):
    oid = _new_order(w, "DURUM-1")
    st = lambda name: d("servis_durumu", name)
    url = f"/ssh/servis/{oid}/durum"

    def post(web, name, version, **extra):
        return web.c.post(url, data={"csrf": web.csrf, "status_id": st(name) if isinstance(name, str) else name, "version": version, **extra})
    v = order(oid).version
    page = w.c.get("/ssh/servis?q=DURUM-1").text
    assert f'status-pick" data-id="{oid}" data-version="{v}"' in page and 'id="durumlar"' in page

    r = post(w, "Fabrikaya Gönderilecek", v)
    assert r.status_code == 200 and r.json()["is"]["ad"] == "Fabrikaya Gönderilecek"
    assert order(oid).status_id == st("Fabrikaya Gönderilecek") and r.json()["is"]["version"] == order(oid).version
    assert "DURUM-1" in w.c.get("/gelen/ssh/bekleyen").text  # depo listesine düşer
    log = q(AuditLog, AuditLog.entity_type == "srv_order", AuditLog.entity_id == oid)[-1]
    assert log.action_type == "SERVIS_GUNCELLEME" and log.user_id and "Servis Kaydı Alındı" in log.before_json and "Fabrikaya Gönderilecek" in log.after_json

    r = post(w, "İş Beklemede", v)  # bu arada değişmiş: üstüne yazılmaz, güncel durum döner
    assert r.status_code == 400 and r.json()["is"]["ad"] == "Fabrikaya Gönderilecek" and order(oid).status_id == st("Fabrikaya Gönderilecek")
    assert post(w, 999999, order(oid).version).status_code == 400
    assert post(w, d("servis_turu", "Montaj"), order(oid).version).status_code == 400

    assert post(w, "Müşteriye Teslim Edildi", order(oid).version).status_code == 200
    assert order(oid).closed_at is None  # durum iş emrini kapatmaz

    x = Web()
    x.login("bakan", "BakanParola1")
    assert post(x, "İş Beklemede", order(oid).version).status_code == 403
    if (seen := x.c.get("/ssh/servis?q=DURUM-1")).status_code == 200:
        assert "status-pick" not in seen.text and 'id="durumlar"' not in seen.text

    with db() as s:
        s.get(ServiceOrder, oid).closed_at = datetime(2026, 1, 1)
        s.commit()
    r = post(w, "İş Beklemede", order(oid).version)
    assert r.status_code == 400 and r.json()["is"]["kapali"] and order(oid).status_id == st("Müşteriye Teslim Edildi")
    assert "status-pick" not in w.c.get("/ssh/servis?gorunum=kapali&q=DURUM-1").text
