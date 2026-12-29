"""Faz 2 – SSH teknik servis ekranları. Boş veritabanıyla başlar, ürünleri kendisi yükler."""
import re
from datetime import date, datetime, time, timedelta

import pytest

from tests.test_senaryolar import BASE, O, Web, db, flash, one, q, upload_products  # ortam değişkenlerini de ayarlar
from app.models import AuditLog, Customer, Product, SshReceipt, StoredFile, User, UserPermission, WasteType
from app.models_servis import (ChecklistAnswer, ChecklistQuestion, CustomerLocation, Expense, Labor, Machine, Maintenance, PartRequest, PartRequestItem,
                                ServiceDef, ServiceDocument, ServiceLine, ServiceOrder, ServiceRegion, StockMove, WorkLog)
from app.permissions import PAGES
from app.routes.servis_tanim import TABLES
from app.services.parca_stok import balance
from app.services.reports import REPORT_FUNCS
from app.services.servis_aktarim import KINDS, LISTS, guess

T = date.today()
S = {}


@pytest.fixture(scope="module")
def w():
    w = Web()
    w.login("yonetici", "Yonetici123!")
    up, _ = upload_products(w, O.product_xlsx(BASE))
    w.post(f"/excel/{up.id}/tamamla")
    return w


def add(w, slug, **data):
    url = f"/ssh/t/{slug}/yeni"
    r = w.post(url, data={"form_token": w.token(url), **data})
    assert r.status_code == 200
    return r


def d(kind, name):
    return one(ServiceDef, ServiceDef.kind == kind, ServiceDef.name == name).id


def order(oid):
    return one(ServiceOrder, ServiceOrder.id == oid)


def test_tum_sayfalar_ve_formlar_acilir(w):
    for key, p in PAGES.items():
        if key.startswith("srv."):
            assert w.c.get(p.url).status_code == 200, p.url
    for slug in TABLES:
        assert w.c.get(f"/ssh/t/{slug}/yeni").status_code == 200, slug
        assert w.c.get(f"/ssh/t/{slug}?excel=1").headers["content-type"].startswith("application/vnd"), slug
    assert w.c.get("/ssh/t/olmayan").status_code == 404


def test_musteri_lokasyon_urun(w):
    for n in ("Servis Müşterisi A", "Servis Müşterisi B"):
        url = "/tanimlar/musteriler/yeni"
        w.post(url, data={"form_token": w.token(url), "name": n})
    a, b = (one(Customer, Customer.name == f"Servis Müşterisi {x}").id for x in "AB")
    add(w, "lokasyonlar", customer_id=a, name="Gebze", city="KOCAELİ")
    add(w, "lokasyonlar", customer_id=b, name="Merkez")
    la, lb = (one(CustomerLocation, CustomerLocation.customer_id == x).id for x in (a, b))
    r = add(w, "musteri-urunleri", serial_no="M1", customer_id=a, location_id=lb, model="48V")
    assert "bu müşteriye ait değil" in r.text and not q(Machine)
    add(w, "musteri-urunleri", serial_no="M1", customer_id=a, location_id=la, model="48V210Ah",
        device_id=d("cihaz", "Li-ion akü"), warranty_end=T.isoformat())
    r = add(w, "musteri-urunleri", serial_no="M1", customer_id=b, model="X")
    assert "zaten var" in r.text and len(q(Machine)) == 1
    S["m"] = one(Machine).id


def test_musteri_ve_lokasyon_fieldco_sutunlari(w):
    c = one(Customer, Customer.name == "Servis Müşterisi A")
    data = {"name": c.name, "contact": "Yetkili K", "phone": "0262", "email": "a@ornek.test", "mobile": "0555", "city": "KOCAELİ",
            "district": "GEBZE", "neighborhood": "Osman Yılmaz", "address": "Cadde 1", "gps": "40.80,29.43", "postal_code": "41400",
            "is_active": "1"}
    w.post(f"/tanimlar/musteriler/{c.id}", data={**data, "party_type": "Alıcı"})
    page = w.c.get("/tanimlar/musteriler?q=a@ornek.test").text
    for v in ("Yetkili K", "0555", "KOCAELİ", "GEBZE", "Osman Yılmaz", "Cadde 1", "40.80,29.43", "41400", "Alıcı", "Müşteri kayıt tarihi"):
        assert v in page, v
    r = w.post(f"/tanimlar/musteriler/{c.id}", data={**data, "party_type": "Geçersiz"})
    assert "listeden seçilmelidir" in r.text and one(Customer, Customer.id == c.id).party_type == "Alıcı"
    loc = one(CustomerLocation, CustomerLocation.customer_id == c.id)
    w.post(f"/ssh/t/lokasyonlar/{loc.id}", data={"customer_id": c.id, "name": loc.name, "branch_code": "ŞB-9", "contact_first": "Ad",
           "contact_last": "Soyadı9", "location_type_id": d("lokasyon_tipi", "Fabrika"), "gps": "41,29", "is_active": "1"})
    page = w.c.get(f"/ssh/t/lokasyonlar?musteri={c.id}").text
    assert "ŞB-9" in page and "Soyadı9" in page and "Fabrika" in page and "Servis Müşterisi B" not in page


def test_is_emri_olusturma_ve_cift_gonderim(w):
    url = f"/ssh/servis/yeni?urun={S['m']}"
    data = {"form_token": w.token(url), "urun": S["m"], "type_id": d("servis_turu", "Arıza / Onarım"),
            "status_id": d("servis_durumu", "İş Beklemede")}
    assert "zorunludur" in w.post("/ssh/servis/yeni", data=data).text and not q(ServiceOrder)
    data["complaint"] = "Şarj olmuyor"
    assert "iş emri oluşturuldu" in w.post("/ssh/servis/yeni", data=data).text
    w.post("/ssh/servis/yeni", data=data)
    o = one(ServiceOrder)
    assert o.location_id and o.customer_id
    S["o"] = o.id
    assert "Servis Müşterisi A" in w.c.get("/ssh/servis?q=M1").text


def test_kaydet_surum_ve_randevu(w):
    oid, url = S["o"], f"/ssh/servis/{S['o']}/kaydet"
    u = "/kullanicilar/yeni"
    w.post(u, data={"form_token": w.token(u), "full_name": "Servis Personeli", "username": "srvp", "password": "ServisParola12",
                    "can_login": "1", "is_ssh_staff": "1", "perm__srv.servis__goruntule": "1"})
    S["u"] = one(User, User.username == "srvp").id
    v = order(oid).version
    r = w.post(url, data={"sekme": "randevu", "version": v, "appt_start": f"{T}T10:00", "appt_end": f"{T}T09:00"})
    assert "sonra olmalıdır" in r.text
    w.post(url, data={"sekme": "randevu", "version": v, "appt_start": f"{T}T10:00", "appt_end": f"{T}T12:00", "staff_id": S["u"]})
    assert order(oid).staff_id == S["u"]
    # eski sürümle kaydetme reddedilir, başka personelin değişikliği ezilmez
    r = w.post(url, data={"sekme": "randevu", "version": v})
    assert "değiştirildi" in r.text and order(oid).staff_id == S["u"]
    assert "<span data-time>10:00</span> Servis Müşterisi A" in w.c.get("/ssh/ajanda").text


def test_maliyet_ve_satirlar(w):
    oid = S["o"]
    page = f"/ssh/servis/{oid}?sekme=maliyet"

    def line(**data):
        return w.post(f"/ssh/servis/{oid}/satir", data={"form_token": w.token(page), **data})

    line(kind="ISCILIK", text="İşçilik", qty="2", price="50", discount="10", currency="USD", charge="Ücretli")
    line(kind="YOL", text="Yol", qty="600", price="0,5", currency="USD", charge="Ücretli")
    line(kind="PARCA", text="Sigorta", qty="1", price="35", currency="USD", charge="Garanti")
    assert "390,00 USD" in w.c.get(page).text
    assert "bulunamadı" in line(kind="PARCA", stock_code="YOK-1", qty="1", price="1", currency="USD", charge="Ücretli").text
    assert "100" in line(kind="YOL", text="x", qty="1", price="1", discount="101", currency="USD", charge="Ücretli").text
    x = one(ServiceLine, ServiceLine.kind == "YOL")
    w.post(f"/ssh/servis/{oid}/satir/{x.id}/kaldir")
    assert not one(ServiceLine, ServiceLine.id == x.id).is_active and "90,00 USD" in w.c.get(page).text
    line(kind="TESPIT", text="Sigorta atık")
    line(kind="CAGRI", text="Müşteri arandı")
    assert "Sigorta atık" in w.c.get(f"/ssh/servis/{oid}?sekme=ariza").text


def test_dosya(w):
    oid = S["o"]
    page = f"/ssh/servis/{oid}?sekme=dosya"
    fid = w.upload("servis_dosya", "f.jpg", O.jpg_bytes()).json()["id"]
    w.post(f"/ssh/servis/{oid}/dosya", data={"form_token": w.token(page), "servis_dosya": fid})
    assert f"/dosya/{fid}" in w.c.get(page).text


def test_atama_ve_kapatma(w):
    oid = S["o"]
    w.post("/ssh/atama", data={"is": oid, "islem": "kaldir"})
    assert order(oid).staff_id is None
    w.post("/ssh/atama", data={"is": oid, "personel": S["u"]})
    assert order(oid).staff_id == S["u"] and q(AuditLog, AuditLog.action_type == "SERVIS_ATAMA")
    assert "Yapılanlar" in str(flash(w.post(f"/ssh/servis/{oid}/kapat", data={"version": order(oid).version})))
    o = order(oid)
    w.post(f"/ssh/servis/{oid}/kaydet", data={"sekme": "detay", "version": o.version, "status_id": d("servis_durumu", "Tamir Tamamlandı"),
                                              "type_id": o.type_id, "done_text": "Sigorta değişti"})
    w.post(f"/ssh/servis/{oid}/kapat", data={"version": order(oid).version})
    assert order(oid).closed_at
    r = w.post(f"/ssh/servis/{oid}/kaydet", data={"sekme": "ariza", "version": order(oid).version, "complaint": "değişti"})
    assert "Kapalı iş emri" in r.text and order(oid).complaint == "Şarj olmuyor"
    assert "Sigorta değişti" in w.c.get(f"/ssh/servis/{oid}?sekme=kayit").text
    w.post(f"/ssh/servis/{oid}/ac")
    assert order(oid).closed_at is None
    assert "Servis Personeli" in w.c.get("/ssh/grafikler?aralik=tumu").text


def test_kaldirilan_sekmeler(w):
    """Periyodik Bakım, Mesai ve Masraflar kaldırıldı: bağlantı kalmaz, girilmiş kayıtlar durur."""
    s = db()
    mt = ServiceDef(kind="masraf_turu", name="Eski masraf türü")
    s.add_all([mt, Maintenance(machine_id=S["m"], planned_date=T), WorkLog(staff_id=S["u"], work="Eski mesai", start_at=datetime.combine(T, time(8)))])
    s.flush()
    s.add(Expense(expense_date=T, staff_id=S["u"], type_id=mt.id, amount=10, currency="TRY"))
    s.add_all([UserPermission(user_id=S["u"], page_key=p, action="goruntule") for p in ("srv.masraf", "rapor.servis_masraf")])
    s.commit()
    s.close()
    for url in ("/ssh/t/periyodik-bakim", "/ssh/t/mesai", "/ssh/t/masraflar", "/ssh/aktar/masraflar", "/raporlar/servis_masraf"):
        assert w.c.get(url).status_code == 404, url
    for url in ("/ssh/ajanda", "/ssh/ekip", "/raporlar", "/raporlar/servis_personel", "/ssh/t/tanim-listeleri", f"/kullanicilar/{S['u']}", "/ssh/aktar"):
        r = w.c.get(url)
        assert r.status_code == 200, url
        for word in ("periyodik-bakim", "/ssh/t/mesai", "masraf", "Masraf", "Mesai"):
            assert word not in r.text, (url, word)
    u = Web()
    u.login("srvp", "ServisParola12")
    assert 'href="/raporlar"' not in u.c.get(f"/ssh/servis/{S['o']}").text  # tek yetkisi kaldırılan rapor olan boş sayfa görmez
    assert len(q(Maintenance)) == len(q(WorkLog)) == len(q(Expense)) == 1


def accept(w, serial, customer, note=""):
    """Deponun SSH kabulü."""
    url = "/gelen/ssh/yeni"
    photos = [w.upload("urun_foto", f"{i}.jpg", O.jpg_bytes()).json()["id"] for i in range(3)]
    r = w.post(url, data={"form_token": w.token(url), "musteri": customer, "gonderen": "Kargo", "urun_kodu": "AKU-1", "urun_adi": "80V315Ah",
                          "seri_no": serial, "seri_dogrulandi": "1", "gelis_tarihi": T.isoformat(), "gelis_sekli": "Kargo",
                          "aciklama": note, "urun_foto": photos})
    assert "kabul edildi" in r.text
    return q(SshReceipt, SshReceipt.serial_no == serial)[-1].id


def test_depo_kabulu_is_listesine_duser_ve_isleme_alinir(w):
    b = one(Customer, Customer.name == "Servis Müşterisi B").id
    rid = accept(w, "Z77", b, "Hücre arızası")
    n = len(q(ServiceOrder))
    page = w.c.get("/ssh/servis?gorunum=bekleyen").text
    assert "Z77" in page and f"/ssh/servis/yeni?kabul={rid}" in page and len(q(ServiceOrder)) == n  # kabulde iş emri açılmaz
    url = f"/ssh/servis/yeni?kabul={rid}"
    form = w.c.get(url).text
    assert "Hücre arızası" in form and "Servis Müşterisi B" in form
    data = {"kabul": rid, "complaint": "Hücre arızası", "type_id": d("servis_turu", "Arıza / Onarım"),
            "status_id": d("servis_durumu", "İşlemde / Tamir Aşamasında")}
    t2 = w.token(url)
    w.post("/ssh/servis/yeni", data={"form_token": w.token(url), **data})
    r = one(SshReceipt, SshReceipt.id == rid)
    o = order(r.order_id)
    assert o.customer_id == b and one(Machine, Machine.serial_no == "Z77").id == o.machine_id
    assert "Z77" not in w.c.get("/ssh/servis?gorunum=bekleyen").text
    # başka bir ekranda açık kalan form ikinci iş emrini açamaz
    assert "işleme alınmış" in w.post("/ssh/servis/yeni", data={"form_token": t2, **data}).text and len(q(ServiceOrder)) == n + 1
    assert f"/ssh/kayit/{rid}" in w.c.get(f"/ssh/servis/{o.id}").text and f"/ssh/servis/{o.id}" in w.c.get(f"/ssh/kayit/{rid}").text


def test_kabul_acik_is_emrine_baglanir(w):
    b = one(Customer, Customer.name == "Servis Müşterisi B").id
    n, target = len(q(ServiceOrder)), one(SshReceipt, SshReceipt.serial_no == "Z77").order_id
    rid = accept(w, " z77 ".strip(), b)
    assert "Bu iş emrine bağla" in w.c.get(f"/ssh/servis/yeni?kabul={rid}").text
    r = w.post(f"/ssh/servis/kabul/{rid}/bagla", data={"is_emri": S["o"]})
    assert "ait değil" in r.text and one(SshReceipt, SshReceipt.id == rid).order_id is None
    url = f"/ssh/servis/yeni?kabul={rid}"
    page = w.c.get(url).text
    assert 'name="complaint"' not in page  # açık iş emri varken yeni iş emri formu gösterilmez
    r = w.post("/ssh/servis/yeni", data={"form_token": "kabul-bagla-1", "kabul": rid, "complaint": "x", "type_id": d("servis_turu", "Arıza / Onarım"),
                                         "status_id": d("servis_durumu", "İş Beklemede")})
    assert "o iş emrine bağlayın" in r.text and len(q(ServiceOrder)) == n
    w.post(f"/ssh/servis/kabul/{rid}/bagla", data={"is_emri": target})
    assert one(SshReceipt, SshReceipt.id == rid).order_id == target and len(q(ServiceOrder)) == n
    assert order(target).status_id == d("servis_durumu", "Fabrikaya Alındı")


def ship(w, rid):
    return w.post("/giden/ssh/yeni", data={"form_token": f"sevk-{rid}-{len(q(AuditLog))}", "kayit": rid, "gonderim_tarihi": T.isoformat(),
                                           "alici": "Müşteri", "gonderim_sekli": "Kargo"})


def test_sevke_hazir_ve_kendiliginden_kapanma(w):
    first, second = [r.id for r in q(SshReceipt) if r.serial_no.upper() == "Z77"]
    oid = one(SshReceipt, SshReceipt.id == first).order_id
    assert "yapmadan gönderilemez" in ship(w, first).text and one(SshReceipt, SshReceipt.id == first).status == "ACIK"
    assert "Yapılanlar" in w.post(f"/ssh/servis/{oid}/hazir", data={"version": order(oid).version}).text
    o = order(oid)
    w.post(f"/ssh/servis/{oid}/kaydet", data={"sekme": "detay", "version": o.version, "status_id": o.status_id, "type_id": o.type_id,
                                              "done_text": "Hücre değişti"})
    r = w.post(f"/ssh/servis/{oid}/kapat", data={"version": order(oid).version})
    assert "kendiliğinden kapanır" in r.text and order(oid).closed_at is None
    w.post(f"/ssh/servis/{oid}/hazir", data={"version": order(oid).version})
    assert f"/giden/ssh/yeni?kayit={first}" in w.c.get("/giden/ssh/hazir").text
    w.post(f"/ssh/servis/{oid}/hazir", data={"version": order(oid).version, "geri": "1"})
    assert f"/giden/ssh/yeni?kayit={first}" not in w.c.get("/giden/ssh/hazir").text
    w.post(f"/ssh/servis/{oid}/hazir", data={"version": order(oid).version})
    ship(w, first)
    assert order(oid).closed_at is None  # iş emrinin ikinci ürünü hâlâ fabrikada
    assert "iş emri kapandı" in ship(w, second).text
    assert order(oid).closed_at and order(oid).status_id == d("servis_durumu", "Müşteriye Teslim Edildi")
    assert "depo tarafından gönderildi" in w.c.get(f"/ssh/servis/{oid}?sekme=kayit").text


def test_tek_urun_listesi_ve_parca_fiyati(w):
    from tests.test_senaryolar import upload_products
    p = q(Product, Product.is_active.is_(True))[0]
    url = f"/tanimlar/urunler/{p.id}"
    assert "para birimi" in w.post(url, data={"sell_price": "35"}).text
    w.post(url, data={"category": "Yedek parça", "brand": "Solion", "sell_price": "35,5", "buy_price": "20", "currency": "USD", "features": "400A"})
    assert "35,50 USD" in w.c.get(f"/tanimlar/urunler?q={p.stock_code}").text
    # yeni ürün Excel'i ek bilgileri silmez
    up, _ = upload_products(w, O.product_xlsx([(x.stock_code, x.name + (" YENİ" if x.id == p.id else "")) for x in q(Product, Product.is_active.is_(True))]))
    w.post(f"/excel/{up.id}/tamamla")
    p2 = one(Product, Product.id == p.id)
    assert p2.name.endswith("YENİ") and p2.brand == "Solion" and float(p2.sell_price) == 35.5
    page = f"/ssh/servis/{S['o']}?sekme=maliyet"
    w.post(f"/ssh/servis/{S['o']}/satir", data={"form_token": w.token(page), "kind": "PARCA", "stock_code": f"{p2.stock_code} – {p2.name}",
                                               "qty": "2", "source": "yok", "currency": "TRY", "charge": "Ücretli"})
    x = q(ServiceLine, ServiceLine.stock_code == p2.stock_code)[-1]
    assert float(x.amount) == 71 and x.currency == "USD"


def test_ssh_parca_stogu(w):
    p = q(Product, Product.is_active.is_(True))[0]
    depot, staff = f"D:{d('depo', 'SSH Deposu')}", f"P:{S['u']}"

    def bal(place):
        s = db()
        try:
            return float(balance(s, place, p.id))
        finally:
            s.close()

    def mv(**data):
        url = "/ssh/stok/yeni"
        return w.post(url, data={"form_token": w.token(url), "stock_code": p.stock_code, "move_date": T.isoformat(), **data})

    assert "yeterli" in mv(kind="CIKIS", from_key=depot, qty="1", note="x").text
    mv(kind="DEVIR", to_key=depot, qty="10")
    mv(kind="TRANSFER", from_key=depot, to_key=staff, qty="4")
    assert "aynı olamaz" in mv(kind="TRANSFER", from_key=depot, to_key=depot, qty="1").text
    assert "zorunludur" in mv(kind="CIKIS", from_key=depot, qty="1").text
    assert bal(depot) == 6 and bal(staff) == 4
    # depo personele malzeme gönderince personelin stoğu artar
    url = "/giden/malzeme/yeni"
    w.post(url, data={"form_token": w.token(url), "personel": S["u"], "gonderim_tarihi": T.isoformat(), "gonderim_sekli": "Kargo",
                      "kod_0": p.stock_code, "miktar_0": "3", "birim_0": "Adet"})
    assert bal(staff) == 7
    # iş emrinde kullanılan parça düşer; satır kaldırılınca geri döner
    oid = S["o"]
    page = f"/ssh/servis/{oid}?sekme=maliyet"

    def use(qty):
        return w.post(f"/ssh/servis/{oid}/satir", data={"form_token": w.token(page), "kind": "PARCA", "stock_code": p.stock_code, "qty": qty,
                                                       "price": "1", "currency": "USD", "charge": "Ücretli", "source": staff})

    n = len(q(ServiceLine))
    assert "yeterli" in use("8").text and len(q(ServiceLine)) == n
    use("5")
    assert bal(staff) == 2
    x = q(ServiceLine, ServiceLine.source_key == staff)[-1]
    for _ in range(2):  # iki kez basılsa da bir kez geri döner
        w.post(f"/ssh/servis/{oid}/satir/{x.id}/kaldir")
    assert bal(staff) == 7
    page = w.c.get(f"/ssh/stok?yer={staff}").text
    assert p.stock_code in page and "Servis Personeli" in page
    assert "İş emrinden geri alma" in w.c.get("/ssh/stok/islemler").text


def test_tanim_kurallari(w):
    # pasif tanım yeni işlemde seçilemez; başka sayfanın tanımı bu sayfadan düzenlenemez
    did = d("servis_turu", "Montaj")
    w.post(f"/ssh/t/tanim-listeleri/{did}", data={"kind": "servis_turu", "name": "Montaj", "color": "gray"})
    assert ">Montaj</option>" not in w.c.get(f"/ssh/servis/yeni?urun={S['m']}").text
    assert w.c.get(f"/ssh/t/markalar/{did}").status_code == 404


def test_yetki(w):
    u = Web()
    u.login("srvp", "ServisParola12")
    assert u.c.get(f"/ssh/servis/{S['o']}").status_code == 200
    for url in ("/ssh/servis/yeni", "/ssh/atama", "/ssh/ajanda", "/ssh/t/lokasyonlar", "/ssh/t/markalar/yeni"):
        assert u.c.get(url).status_code == 403, url
    for url in (f"/ssh/servis/{S['o']}/kaydet", f"/ssh/servis/{S['o']}/kapat", f"/ssh/servis/{S['o']}/satir", "/ssh/atama"):
        assert u.post(url).status_code == 403, url


def test_tek_kullanici_listesi(w):
    """Personel bilgileri Kullanıcı ve Yetki Yönetimi'nde tutulur; departman ve bölge servis tanımlarından gelir."""
    add(w, "departmanlar", name="Saha Servis")
    add(w, "servisler", name="Ege Bölgesi")
    dep, reg = d("departman", "Saha Servis"), one(ServiceRegion, ServiceRegion.name == "Ege Bölgesi").id
    url = f"/kullanicilar/{S['u']}"
    data = {"full_name": "Servis Personeli", "username": "srvp", "can_login": "1", "is_ssh_staff": "1", "is_active": "1",
            "perm__srv.servis__goruntule": "1", "phone": "0532 000 00 00", "department_id": dep, "region_id": reg}
    assert "geçerli bir tarih değil" in w.post(url, data={**data, "hired_on": "abc"}).text
    assert "listeden seçilmelidir" in w.post(url, data={**data, "department_id": d("oncelik", "Normal")}).text
    assert one(User, User.id == S["u"]).department_id is None
    w.post(url, data={**data, "hired_on": "2024-03-01"})
    page = w.c.get("/kullanicilar?q=Ege").text
    for s in ("Servis Personeli", "Saha Servis", "Ege Bölgesi", "0532 000 00 00", "01.03.2024"):
        assert s in page, s
    assert 'value="2024-03-01"' in w.c.get(url).text
    log = q(AuditLog, AuditLog.action_type == "KULLANICI_DUZENLEME", AuditLog.entity_id == S["u"])[-1]
    assert "Saha Servis" in log.after_json
    # pasife alınan departman mevcut kişide korunur, yeni kullanıcıda seçilemez
    w.post(f"/ssh/t/departmanlar/{dep}", data={"name": "Saha Servis"})
    w.post(url, data=data)
    assert one(User, User.id == S["u"]).department_id == dep
    assert "Saha Servis" not in w.c.get("/kullanicilar/yeni").text


def test_parca_istegi(w):
    """İstek → onay (azaltılabilir) → depo kısmi gönderim → kalan gönderim; parça personelin stoğuna eklenir."""
    ps = q(Product, Product.is_active.is_(True))[:2]
    new = f"/ssh/istek/yeni?is_emri={S['o']}"
    data = {"personel": S["u"], "is_emri": f"SRV-{S['o']:06d}", "kod_0": ps[0].stock_code, "miktar_0": "5", "birim_0": "Adet",
            "kod_1": ps[1].stock_code, "miktar_1": "2", "birim_1": "Adet"}
    assert "listeden seçilmelidir" in w.post("/ssh/istek/yeni", data={**data, "form_token": w.token(new), "birim_1": "yok"}).text
    assert not q(PartRequest)
    assert "onaya gönderildi" in w.post("/ssh/istek/yeni", data={**data, "form_token": w.token(new)}).text
    rid = one(PartRequest).id
    url, ship = f"/ssh/istek/{rid}", "/giden/malzeme/yeni"
    items = q(PartRequestItem)

    def decide(**kw):
        return w.post(f"{url}/karar", data={"version": one(PartRequest, PartRequest.id == rid).version, **kw})

    def send(**kw):
        return w.post(ship, data={"form_token": w.token(ship), "istek": rid, "personel": S["u"], "gonderim_tarihi": T.isoformat(),
                                  "gonderim_sekli": "Kargo", "kod_0": ps[0].stock_code, "birim_0": "Adet", **kw})

    def status():
        return one(PartRequest, PartRequest.id == rid).status

    assert "gönderim beklemiyor" in send(miktar_0="1").text  # onaysız gönderilemez
    assert "Neden yazılmalıdır" in decide(karar="ret").text
    assert "Hiçbir parça onaylanmadı" in decide(karar="onay", **{f"onay_{i.id}": "0" for i in items}).text
    assert status() == "BEKLIYOR"
    old = one(PartRequest, PartRequest.id == rid).version
    decide(karar="onay", **{f"onay_{items[0].id}": "4", f"onay_{items[1].id}": "0"})
    assert status() == "ONAYLANDI"
    assert "değiştirildi" in w.post(f"{url}/karar", data={"version": old, "karar": "ret", "not": "x"}).text and status() == "ONAYLANDI"
    page = w.c.get("/giden/malzeme/istekler").text
    assert ps[0].stock_code in page and ps[1].stock_code not in page
    assert 'value="4"' in w.c.get(f"{ship}?istek={rid}").text
    n = len(q(StockMove))
    assert "kalan miktar 4 Adet" in send(miktar_0="5").text
    assert "kalan miktar" in send(miktar_0="1", kod_0=ps[1].stock_code).text
    assert len(q(StockMove)) == n and status() == "ONAYLANDI"
    send(miktar_0="3")
    assert status() == "KISMI" and len(q(StockMove)) == n + 1
    send(miktar_0="1")
    assert status() == "GONDERILDI"
    assert "gönderim beklemiyor" in send(miktar_0="1").text
    assert "MLZ-" in w.c.get(url).text and f"PRC-{rid:06d}" in w.c.get(f"/ssh/servis/{S['o']}?sekme=maliyet").text
    # yetkisiz kullanıcı ne isteyebilir ne onaylayabilir
    u = Web()
    u.login("srvp", "ServisParola12")
    assert u.c.get("/ssh/istek/yeni").status_code == 403 and u.post(f"{url}/karar", data={"karar": "onay"}).status_code == 403


def upload(w, purpose, name="kilavuz.pdf", data=b"%PDF-1.4 test"):
    r = w.c.post("/api/dosya", data={"csrf": w.csrf, "amac": purpose}, files={"dosya": (name, data)})
    return r.json().get("id")


def test_servis_dokumanlari_ve_patlak(w):
    r = add(w, "servis-dokumanlari", name="Akü kılavuzu", type_id=d("dokuman_turu", "Kılavuz"))
    assert "yüklenmelidir" in r.text and not q(ServiceDocument)
    fid = upload(w, "servis_dokuman")
    add(w, "servis-dokumanlari", name="Akü kılavuzu", type_id=d("dokuman_turu", "Kılavuz"), file_id=fid)
    doc = one(ServiceDocument)
    assert doc.file_id == fid and f"/dosya/{fid}" in w.c.get("/ssh/t/servis-dokumanlari").text
    # dosya seçmeden düzenleyince mevcut dosya kalır; iş emrinde görünür
    w.post(f"/ssh/t/servis-dokumanlari/{doc.id}", data={"name": "Akü kılavuzu 2", "type_id": doc.type_id, "is_active": "1"})
    assert one(ServiceDocument).file_id == fid
    assert "Akü kılavuzu 2" in w.c.get(f"/ssh/servis/{S['o']}?sekme=dosya").text
    add(w, "patlaklar", name="24V patlak", file_id=upload(w, "servis_patlak"))
    assert "24V patlak" in w.c.get("/ssh/t/patlaklar").text
    u = Web()
    u.login("srvp", "ServisParola12")
    assert u.c.get(f"/dosya/{fid}").status_code == 403


def test_kontrol_listesi(w):
    oid = S["o"]
    dev = db()
    o = dev.get(ServiceOrder, oid)
    device = o.machine.device_id or ""
    dev.close()
    base = dict(list_name="Akü kontrol", device_id=device)
    add(w, "kontrol-listesi", **base, sort="1", name="Hücre gerilimi normal mi?", answer_type="Evet / Hayır", photo="Evet")
    q1 = one(ChecklistQuestion).id
    add(w, "kontrol-listesi", **base, sort="2", name="Ölçülen gerilim", answer_type="Sayı", parent_id=q1)
    q2 = q(ChecklistQuestion)[-1].id
    assert "alt soru olmayan" in add(w, "kontrol-listesi", **base, name="x", answer_type="Metin", parent_id=q2).text
    page, url = f"/ssh/servis/{oid}?sekme=kontrol", f"/ssh/servis/{oid}/kontrol"
    assert "Ölçülen gerilim" in w.c.get(page).text

    def save(**kw):
        return w.post(url, data={"form_token": w.token(page), **kw})

    assert "geçerli" in save(**{f"cevap_{q1}": "Evet", f"cevap_{q2}": "abc"}).text.lower() and not q(ChecklistAnswer)
    fid = upload(w, "servis_dosya")
    save(**{f"cevap_{q1}": "Hayır", f"cevap_{q2}": "24,5", f"foto_{q1}": fid})
    assert [a.answer for a in q(ChecklistAnswer)] == ["Hayır", "24,5"] and q(ChecklistAnswer)[0].file_id == fid
    assert f"/dosya/{fid}" in w.c.get(f"/ssh/servis/{oid}?sekme=dosya").text


def test_servis_raporlari_doviz_ekip(w):
    add(w, "doviz", currency="USD", rate_date=(T - timedelta(days=3)).isoformat(), rate="40")
    assert "sıfırdan büyük" in add(w, "doviz", currency="USD", rate_date=T.isoformat(), rate="0").text
    assert "zaten var" in add(w, "doviz", currency="USD", rate_date=(T - timedelta(days=3)).isoformat(), rate="41").text
    for key in ("servis_is_emri", "servis_personel", "servis_maliyet"):
        for url in (f"/raporlar/{key}", f"/raporlar/{key}?bas={T}&bit={T}", f"/raporlar/{key}/excel"):
            assert w.c.get(url).status_code == 200, url
    s = db()
    cols, rows, totals = REPORT_FUNCS["servis_maliyet"](s, T, T)
    usd = [r for r in rows if r[12] == "USD"]
    assert usd and all(r[13] == r[11] * 40 for r in usd)
    assert "Servis Personeli" in str(REPORT_FUNCS["servis_personel"](s, T, T)[1])
    s.close()
    assert "Servis Personeli" in w.c.get("/ssh/ekip").text


def test_musteri_birlestir(w):
    ids = {}
    for name, kw in (("Çift A", {"phone": "111"}), ("Çift B", {"phone": "", "city": "Bursa"})):
        u = "/tanimlar/musteriler/yeni"
        w.post(u, data={"form_token": w.token(u), "name": name, **kw})
        ids[name] = one(Customer, Customer.name == name).id
        add(w, "lokasyonlar", customer_id=ids[name], name="Merkez depo")
    add(w, "musteri-urunleri", serial_no="BIRLESTIR-1", customer_id=ids["Çift A"], model="X")
    page, pair = "/ssh/musteri-birlestir", {"kaynak": ids["Çift A"], "hedef": ids["Çift B"]}
    tok = f"{page}?kaynak={pair['kaynak']}&hedef={pair['hedef']}"
    assert "Müşteri ürünü" in w.c.get(page, params=pair).text
    assert "farklı" in w.post(page, data={"form_token": w.token(tok), "kaynak": ids["Çift A"], "hedef": ids["Çift A"]}).text
    w.post(page, data={"form_token": w.token(tok), **pair})
    a, b = one(Customer, Customer.id == ids["Çift A"]), one(Customer, Customer.id == ids["Çift B"])
    assert not a.is_active and b.is_active and b.phone == "111" and b.city == "Bursa"
    assert one(Machine, Machine.serial_no == "BIRLESTIR-1").customer_id == b.id
    assert len(q(CustomerLocation, CustomerLocation.customer_id == b.id)) == 2
    u = Web()
    u.login("srvp", "ServisParola12")
    assert u.post(page, data=pair).status_code == 403


def test_fieldco_aktarimi(w):
    from io import BytesIO
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Servis Listesi"])
    ws.append(["Servis No", "Tarih", "Bitiş Tarihi", "Müşteri", "Seri No", "Model", "Durum", "Personel", "Arıza", "Bilinmeyen"])
    ws.append([501, datetime(2024, 3, 1, 9, 30), datetime(2024, 3, 5), "Eski Müşteri", "ESKI-1", "24V100Ah", "Tamir Tamamlandı", "servis personeli", "Şarj olmuyor", "x"])
    ws.append([502, "02.03.2024", None, "eski müşteri", "", "", "Beklemede (eski)", "Ayrılan Usta", "Ses", ""])
    ws.append([503, "bozuk", None, "Eski Müşteri 2", "ESKI-3", "", "", "", "", ""])
    ws.append([504, datetime(2024, 3, 9), datetime(2024, 3, 1), "Eski Müşteri 2", "ESKI-4", "", "", "", "", ""])
    b = BytesIO()
    wb.save(b)

    def up(kind, name, data):
        return str(w.c.post("/ssh/aktar", data={"csrf": w.csrf, "tur": kind}, files={"dosya": (name, data)}).url)

    url = up("servisler", "servis.xlsx", b.getvalue())
    page = w.c.get(url).text
    assert "4 satır" in page and "Bilinmeyen" in page
    cols = {"col_ext_no": 0, "col_opened": 1, "col_closed": 2, "col_customer": 3, "col_serial_no": 4, "col_model": 5, "col_status": 6,
            "col_staff": 7, "col_complaint": 8}
    for k, i in cols.items():  # başlıklardan tahmin edilen eşleştirme
        assert re.search(rf'name="{k}".*?value="{i}" selected', page, re.S), k
    before = (len(q(ServiceOrder)), len(q(Customer)))
    assert "sütun seçilmelidir" in w.post(url, data={"eylem": "kontrol", "col_ext_no": 0}).text
    r = w.post(url, data={"eylem": "kontrol", **cols})
    assert "henüz kaydedilmedi" in r.text and "geçerli bir tarih değil" in r.text and "Ayrılan Usta" in r.text
    assert (len(q(ServiceOrder)), len(q(Customer))) == before
    for _ in range(2):  # yeniden aktarınca çift kayıt oluşmaz
        assert "Yükleme tamamlandı" in w.post(url, data={"form_token": w.token(url), "eylem": "aktar", **cols}).text
    assert (len(q(ServiceOrder)), len(q(Customer))) == (before[0] + 2, before[1] + 1)  # hatalı satırlar müşteri de açmaz
    a, c = one(ServiceOrder, ServiceOrder.ext_no == "501"), one(ServiceOrder, ServiceOrder.ext_no == "502")
    assert a.closed_at and a.staff_id == S["u"] and a.created_at == datetime(2024, 3, 1, 6, 30)
    assert c.closed_at is None and "Ayrılan Usta" in c.note and c.customer_id == a.customer_id
    # CSV müşteri listesi: var olan müşterinin dolu alanı ezilmez, boş alanı dolar
    one_c = one(Customer, Customer.id == a.customer_id)
    w.post(f"/tanimlar/musteriler/{one_c.id}", data={"name": one_c.name, "phone": "555", "is_active": "1"})
    url = up("musteriler", "m.csv", "Müşteri Ünvanı;Telefon;İl\nEski Müşteri;999;İzmir\nYeni CSV;1;Muş\n".encode("cp1254"))
    w.post(url, data={"form_token": w.token(url), "eylem": "aktar", "col_name": 0, "col_phone": 1, "col_city": 2})
    x = one(Customer, Customer.id == a.customer_id)
    assert (x.phone, x.city) == ("555", "İzmir") and one(Customer, Customer.name == "Yeni CSV").city == "Muş"
    # yedek parça: stok kodu ürün listesinde yoksa eklenmez
    p = q(Product, Product.is_active.is_(True))[1]
    url = up("parcalar", "p.csv", f"Stok Kodu;Marka;Satış Fiyatı;Para Birimi\n{p.stock_code};Solion;12,5;TL\nYOK-1;A;1;TL\n".encode())
    r = w.post(url, data={"form_token": w.token(url), "eylem": "aktar", "col_stock_code": 0, "col_brand": 1, "col_sell_price": 2, "col_currency": 3})
    assert "ürün listesinde yok" in r.text
    p2 = one(Product, Product.id == p.id)
    assert float(p2.sell_price) == 12.5 and p2.currency == "TRY"
    for kind, text in (("lokasyonlar", "Müşteri;Lokasyon;Lokasyon tipi\nEski Müşteri;Depo 9;Şube"), ("urunler", "Seri No;Müşteri;Garanti Bitiş\nCSV-1;Eski Müşteri;01.02.2027"),
                       ("bolgeler", "Servis adı;Firma\nMarmara;X"), ("iscilikler", "İşçilik adı;Fiyat;Para birimi\nLehim;10;USD"),
                       ("arizalar", "Arıza adı;Cihaz\nŞişme;Redresör"), ("aksesuarlar", "Aksesuar\nKablo 9"), ("yapilanlar", "Yapılanlar\nHücre 9 değişti")):
        url = up(kind, "x.csv", text.encode())
        form = {m[0]: m[1] for m in re.findall(r'name="(col_\w+)"(?:(?!</select>).)*?value="(\d+)" selected', w.c.get(url).text, re.S)}
        r = w.post(url, data={"form_token": w.token(url), "eylem": "aktar", **form}).text
        assert re.search(r"Yeni kayıt</dt><dd>\s*1\b", r), kind


def yukle(w, kind, text, **extra):
    """CSV'yi yükler, başlıktan tahmin edilen eşleştirmeyle kaydeder; (sonuç sayfası, yeni, güncellenen, kayıtlı, hatalı)."""
    url = str(w.c.post("/ssh/aktar", data={"csrf": w.csrf, "tur": kind, "tek": "1"}, files={"dosya": ("l.csv", text.encode())}).url)
    form = {m[0]: m[1] for m in re.findall(r'name="(col_\w+)"(?:(?!</select>).)*?value="(\d+)" selected', w.c.get(url).text, re.S)}
    r = w.post(url, data={"form_token": w.token(url), "eylem": "aktar", **form, **extra}).text
    return (r, *(int(re.search(rf"<dt>(?:{k})</dt><dd>\s*(\d+)", r)[1]) for k in ("Yeni kayıt", "Boş alanı tamamlanan|Güncellenen", "Zaten kayıtlı", "Yüklenemeyen satır")))


def test_liste_sayfalarinda_excelden_yukle(w):
    from io import BytesIO
    from openpyxl import load_workbook
    for kind, (url, _) in LISTS.items():
        assert f'href="/ssh/aktar/{kind}"' in w.c.get(url).text, kind
        assert w.c.get(f"/ssh/aktar/{kind}").status_code == 200, kind
        # şablonun başlıkları, yüklenince eksiksiz ve doğru alana eşleşir
        ws = load_workbook(BytesIO(w.c.get(f"/ssh/aktar/{kind}/sablon.xlsx").content)).worksheets[0]
        heads = [c.value for c in ws[1]]
        assert guess(kind, heads) == {f["name"]: i for i, f in enumerate(KINDS[kind]["fields"])}, kind
    assert 'href="/ssh/aktar/servisler"' in w.c.get("/ssh/servis?gorunum=bekleyen").text
    assert "/ssh/aktar/" not in w.c.get("/ssh/t/servis-dokumanlari").text.replace("/ssh/aktar\"", "")


def test_excelden_yukle_tanim_ve_kayitlar(w):
    for kind, text in {
        "cihazlar": "Ad;Açıklama\nInverter;x", "markalar": "Ad\nMarka X", "departmanlar": "Ad\nKalite", "depolar": "Ad\nAraç deposu", "dis-servisler": "Ad\nDış X",
        "tanim-listeleri": "Liste;Ad;Renk;Sıra\nArıza tipi;Otopark;Mavi;70", "yol-ucretleri": "Araç adı;Plaka no;Km başı ücret;Para birimi;Araç km\nTransit;34 X;1,5;TL;1000",
        "kontrol-listesi": "Liste adı;Soru no;Soru;Cevap tipi;Fotoğraf istensin\nGenel;1;Kutu sağlam mı?;evet / hayır;Evet", "doviz": "Döviz;Tarih;Satış kuru (TRY)\nEUR;01.12.2026;45,1234",
        "haberler": "Haber başlığı;Haber;Yayın tarihi\nDuyuru;Metin;01.12.2026",
        "atik-turleri": "Atık türü adı;Tehlikeli atık\nYağlı bez;Evet", "hurda-turleri": "Hurda türü adı\nBakır X"}.items():
        assert yukle(w, kind, text)[1:] == (1, 0, 0, 0), kind
        assert yukle(w, kind, text)[1:] == (0, 0, 1, 0), kind  # ikinci kez yüklenince çift kayıt yok
    assert one(WasteType, WasteType.name == "Yağlı bez").is_hazardous
    assert one(ServiceDef, ServiceDef.name == "Otopark").color == "blue"
    assert yukle(w, "doviz", "Döviz;Tarih;Satış kuru (TRY)\nXXX;02.12.2026;1")[4] == 1  # tanınmayan değer satırı durdurur
    assert yukle(w, "atik-turleri", "Atık türü adı;Tehlikeli atık\nBelirsiz;belki")[4] == 1


def test_iscilik_fieldco_alanlari(w):
    add(w, "iscilikler", name="Saha işçiliği", price="50", extra_price="35,5", currency="USD", vat="20", cost_price="12", code="ISC-1", group_code="GRP-9")
    page = w.c.get("/ssh/t/iscilikler").text
    for x in ("Artan saat", "KDV %", "Maliyet fiyatı", "Grup kodu", "35,50 USD", "GRP-9"):
        assert x in page, x
    assert "büyük olamaz" in add(w, "iscilikler", name="Hatalı KDV", vat="120").text
    text = "İşçilik Adı;Saat Ücreti;Artan Saat;KDV;Maliyet;Döviz;İşçilik Kodu;Grup Kodu;Açıklama\nExcel işçilik;60;5;20;7;USD;K1;G1;not"
    assert yukle(w, "iscilikler", text)[1:] == (1, 0, 0, 0) and yukle(w, "iscilikler", text)[1:] == (0, 0, 1, 0)
    x = one(Labor, Labor.name == "Excel işçilik")
    assert (x.price, x.extra_price, x.vat, x.cost_price, x.code, x.group_code) == (60, 5, 20, 7, "K1", "G1")
    assert yukle(w, "iscilikler", "Ad;KDV\nHatalı;150")[4] == 1 and not q(Labor, Labor.name == "Hatalı")


def test_excelden_yukle_guncelleme_ve_kullanici(w):
    text = "Müşteri ünvanı;Telefon\nYeni CSV;222"
    assert yukle(w, "musteriler", text)[1:] == (0, 0, 1, 0)
    r = yukle(w, "musteriler", text, guncelle="1")
    assert r[1:] == (0, 1, 0, 0) and "1 → 222" in r[0] and one(Customer, Customer.name == "Yeni CSV").phone == "222"
    r = yukle(w, "urunler", "Seri no;Müşteri\nBIRLESTIR-1;Yeni CSV", guncelle="1")
    assert r[2] == 1 and one(Machine, Machine.serial_no == "BIRLESTIR-1").customer_id == one(Customer, Customer.name == "Yeni CSV").id
    # kullanıcılar: parolasız, yetkisiz ve giriş yapamaz halde eklenir
    text = "Adı;Soyadı;Departman;Telefon;İş Başlangıcı;SSH personeli\nŞule;Işık;Kalite;1;01.01.2020;Evet\nŞule;Işık;Kalite;1;;\nX;Y;;;;belki".replace("Adı;", "Ad;", 1)
    assert yukle(w, "kullanicilar", text)[1:] == (1, 0, 1, 1)
    u = one(User, User.full_name == "Şule Işık")
    assert u.username == "sule.isik" and u.is_ssh_staff and not (u.can_login or u.is_admin) and not q(UserPermission, UserPermission.user_id == u.id)
    assert q(AuditLog, AuditLog.action_type == "KULLANICI_OLUSTURMA", AuditLog.entity_id == u.id)


def test_excelden_yukle_yetki(w):
    u = "/kullanicilar/yeni"
    w.post(u, data={"form_token": w.token(u), "full_name": "Lokasyoncu", "username": "lok", "password": "LokParola1234", "can_login": "1",
                    **{f"perm__srv.lokasyon__{a}": "1" for a in ("goruntule", "olustur", "duzenle")}, "perm__srv.marka__goruntule": "1"})
    k = Web()
    k.login("lok", "LokParola1234")
    assert "/ssh/aktar/markalar" not in k.c.get("/ssh/t/markalar").text and k.c.get("/ssh/aktar/markalar").status_code == 403
    assert k.c.get("/ssh/aktar/kullanicilar").status_code == 403 and k.c.get("/ssh/aktar").status_code == 403
    n = len(q(Customer))
    r = yukle(k, "lokasyonlar", "Müşteri;Lokasyon\nYeni CSV;Ofis 7\nHiç Yok Ltd;Ofis 8")
    assert r[1] == 1 and r[4] == 1 and "yetkiniz yok" in r[0] and len(q(Customer)) == n
    # başkasının yüklediği dosya açılamaz
    fid = q(StoredFile, StoredFile.purpose == "servis_aktarim")[-1].id
    assert k.c.get(f"/ssh/aktar/lokasyonlar/{fid}").status_code == 404


def test_excelden_yuklerken_menude_kendi_sayfasi_secili(w):
    page = w.c.get("/ssh/aktar/musteriler").text
    assert re.search(r'href="/tanimlar/musteriler" class="active', page) and not re.search(r'href="/ssh/aktar" class="active', page)
    cd = w.c.get("/ssh/aktar/musteriler/sablon.xlsx").headers["content-disposition"]
    assert "filename=" in cd and ".xlsx" in cd


def test_servis_listesi_fieldco_sutunlari(w):
    """Sütun adları ve sırası Fieldco Servis Listesi ile aynı; eksik yüklenmiş kayıtlar yeniden yüklemede tamamlanır."""
    head = "Kayıt No;Kayıt Tarihi;Seri No;Müşteri;Konum;Servis Durumu"
    assert yukle(w, "servisler", head + "\n917;25.12.2026 15:30;FC-1;Fieldco Müşteri;Merkez;Servis Kaydı Alındı")[1:] == (1, 0, 0, 0)
    o = one(ServiceOrder, ServiceOrder.ext_no == "917")
    assert o.complaint == "Belirtilmemiş" and o.region_id is None
    full = ("TUTAR (USD);Kayıt No;Kayıt Tarihi;Seri No;Ürün Kategori;Model;Servis Durumu;Müşteri;Konum;Şehir;İlçe;Personel;Planlama;Servis Merkezi;"
            "Servis Kayıt Açıklama;Servis Yapılanlar;Servis Türü;Öncelik;Marka;Bitiş Tarihi\n"
            "385,00;917;25.12.2026 15:30;FC-1;Lİ-İON AKÜ;24V105Ah;Fabrikaya Alındı;Fieldco Müşteri;Merkez;ANKARA;AKYURT;Servis Personeli;30.12.2026 08:00;"
            "FABRİKA FC;AKÜ UYANMIYOR;Sigorta değişti FC;ARIZA / ONARIM;Normal;SOLİON FC;")
    assert yukle(w, "servisler", full)[1:] == (0, 1, 0, 0) and yukle(w, "servisler", full)[1:] == (0, 0, 1, 0)
    n = one(ServiceOrder, ServiceOrder.ext_no == "917")
    assert (n.complaint, n.done_text, n.appt_start, n.staff_id) == ("AKÜ UYANMIYOR", "Sigorta değişti FC", datetime(2026, 12, 30, 8), S["u"])
    assert n.status_id == o.status_id and n.closed_at is None  # durum yeniden yüklemede değişmez
    page = w.c.get("/ssh/servis?gorunum=tumu&q=FC-1").text
    heads = [re.sub(r"<[^>]+>|[▲▼↕]", "", h).strip().replace("İ", "i").lower() for h in re.findall(r"<th[^>]*>(.*?)</th>", page, re.S)]
    assert heads == ["tutar", "kayıt no", "kayıt tarihi", "seri no", "ürün kategori", "model", "servis durumu", "müşteri", "konum", "şehir", "ilçe",
                     "personel", "planlama", "servis merkezi", "servis kayıt açıklama", "servis yapılanlar", "servis türü", "öncelik", "marka", "bitiş tarihi"]
    row = [re.sub(r"<[^>]+>", " ", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", page, re.S)][:20]
    assert row[0] == "385,00 USD" and row[9:11] == ["ANKARA", "AKYURT"] and row[13:16] == ["FABRİKA FC", "AKÜ UYANMIYOR", "Sigorta değişti FC"] and row[18] == "SOLİON FC"
    for k in ("tarih", "model", "planlama", "bitis"):
        assert w.c.get(f"/ssh/servis?sirala=-{k}").status_code == 200
    from io import BytesIO
    from openpyxl import load_workbook
    ws = load_workbook(BytesIO(w.c.get("/ssh/servis?gorunum=tumu&excel=1").content)).worksheets[0]
    assert "AKÜ UYANMIYOR" in [c.value for r in ws for c in r]
    # başka kayıt yeni ve dolu gelirse de aynı alanlar yazılır
    assert yukle(w, "servisler", full.replace(";917;", ";918;").replace("FC-1", "FC-2"))[1:] == (1, 0, 0, 0)
    assert one(ServiceOrder, ServiceOrder.ext_no == "918").appt_start


def test_fieldco_tutari_ve_fabrikadaki_urunler(w):
    o = one(ServiceOrder, ServiceOrder.ext_no == "917")
    lines = q(ServiceLine, ServiceLine.order_id == o.id)
    assert [(x.kind, x.amount, x.currency, x.created_at) for x in lines] == [("DIGER", 385, "USD", o.created_at)]  # yeniden yüklemede çoğalmadı
    head = "Kayıt No;Kayıt Tarihi;Seri No;Müşteri;Servis Durumu;Tutar (USD);Bitiş Tarihi\n"
    w.post(f"/ssh/servis/{o.id}/satir/{lines[0].id}/kaldir")
    row917 = head + "917;25.12.2026 15:30;FC-1;Fieldco Müşteri;Servis Kaydı Alındı;385;"
    assert yukle(w, "servisler", row917)[3] == 1 and sum(x.is_active for x in q(ServiceLine, ServiceLine.order_id == o.id)) == 0

    def panel():
        return int(re.search(r"(\d+)\s*(?:<[^>]+>\s*)+Fabrikada bulunan SSH", w.c.get("/").text)[1])

    def listed(extra=""):
        return re.search(r"Toplam (\d+) kayıt", w.c.get("/ssh/gelen" + extra).text)
    n = panel()
    rows = ["F1;Fabrikaya Alındı;", "F2;işlemde / tamir aşamasında;", "F3;Fabrikaya Gönderilecek;", "F4;Tamir Tamamlandı;24.12.2026", "F1;SSH Son Kontrol;"]
    text = head + "\n".join(f"{950 + i};20.12.2026;{s};Fieldco Müşteri;{d};0;{k}" for i, (s, d, k) in enumerate(r.split(";") for r in rows))
    assert yukle(w, "servisler", text)[1] == 5
    assert panel() == n + 2  # gönderilecek ve kapalı sayılmaz; aynı ürünün iki açık işi bir kez sayılır
    assert int(listed()[1]) == n + 2
    page = w.c.get("/ssh/gelen?yer=isemri&q=F1").text
    assert "SSH Son Kontrol" in page and "SRV-" in page
    assert "SRV-" not in w.c.get("/ssh/gelen?yer=depoda").text.split("<tbody>")[1]
    # depo aynı ürünü kabul edince iki kez sayılmaz
    s = db()
    s.add(SshReceipt(customer_id=o.customer_id, product_code="K", product_name="M", serial_no="f1", arrival_date=T, sender="x", arrival_method="Kargo",
                     received_by=S["u"], serial_verified_by=S["u"], serial_verified_at=datetime(2026, 12, 25)))
    s.commit()
    s.close()
    assert panel() == n + 2 and w.c.get("/ssh/gelen?sirala=-seri&excel=1").status_code == 200
    from sqlalchemy.dialects import postgresql
    from app.services.fabrika import factory_items
    s = db()
    str(factory_items(s).select().compile(dialect=postgresql.dialect()))
    s.close()


def test_fabrikaya_gonderilecek_urun_depodan_teslim_alinir(w):
    cust, kind = one(Customer, Customer.name == "Fieldco Müşteri").id, d("servis_turu", "Arıza / Onarım")
    status = {n: d("servis_durumu", n) for n in ("Fabrikaya Gönderilecek", "İş Beklemede")}
    ids = {}
    s = db()
    for serial, st in (("GON-1", "Fabrikaya Gönderilecek"), ("GON-2", "Fabrikaya Gönderilecek"), ("GON-3", "İş Beklemede")):
        m = Machine(serial_no=serial, customer_id=cust, model="80V")
        s.add(m)
        s.flush()
        o = ServiceOrder(machine_id=m.id, customer_id=cust, status_id=status[st], type_id=kind,
                         complaint=f"Arıza {serial}", created_by=S["u"])
        s.add(o)
        s.flush()
        ids[serial] = o.id
    s.commit()
    s.close()
    lst = "/gelen/ssh/bekleyen"
    page = w.c.get(lst).text
    assert "GON-1" in page and "GON-2" in page and "GON-3" not in page
    assert lst in w.c.get("/").text and w.c.get(lst + "?excel=1").status_code == 200
    n = len(q(ServiceOrder))

    def send(oid, serial, **extra):
        url = "/gelen/ssh/yeni"
        photos = [w.upload("urun_foto", f"{i}.jpg", O.jpg_bytes()).json()["id"] for i in range(3)]
        return w.post(url, data={"form_token": w.token(url), "is_emri": oid, "gonderen": "Kargo", "urun_kodu": "AKU-1", "urun_adi": "80V",
                                               "seri_no": serial, "seri_dogrulandi": "1", "gelis_tarihi": T.isoformat(), "gelis_sekli": "Kargo",
                                               "urun_foto": photos, **extra})
    oid = ids["GON-1"]
    form = w.c.get(f"/gelen/ssh/yeni?is_emri={oid}").text
    assert 'value="GON-1"' in form and "Arıza GON-1" in form and "Fieldco Müşteri" in form
    r = send(oid, "BASKA")
    assert "aynı değil" in r.text and f'name="is_emri" value="{oid}"' in r.text and not q(SshReceipt, SshReceipt.serial_no == "BASKA")
    assert "iş emrine bağlandı" in send(oid, "gon-1").text
    rec = one(SshReceipt, SshReceipt.serial_no == "gon-1")
    assert rec.order_id == oid and rec.customer_id == cust and order(oid).status_id == d("servis_durumu", "Fabrikaya Alındı")
    assert "GON-1" not in w.c.get(lst).text.split("<tbody>")[1] and "gon-1" not in w.c.get("/ssh/servis?gorunum=bekleyen").text
    assert "kabul edilmiş" in send(oid, "GON-1").text and "kabul edilmiş" in w.c.get(f"/gelen/ssh/yeni?is_emri={oid}").text
    # depo listeden seçmeden kabul ederse de aynı iş emrine bağlanır; başka durumdaki iş emrine dokunulmaz
    assert one(SshReceipt, SshReceipt.id == accept(w, "GON-2", cust)).order_id == ids["GON-2"]
    assert one(SshReceipt, SshReceipt.id == accept(w, "GON-3", cust)).order_id is None
    assert len(q(ServiceOrder)) == n and order(ids["GON-3"]).status_id == d("servis_durumu", "İş Beklemede")
    # ayrı yetkisi yoktur: SSH kabulünü görebilen depocu menüde görür, göremeyen açamaz
    for name, perm in (("depocu9", "gelen.ssh"), ("satinalma9", "gelen.satinalma")):
        w.post("/kullanicilar/yeni", data={"form_token": w.token("/kullanicilar/yeni"), "full_name": name, "username": name, "password": "DepoParola12",
                                           "can_login": "1", f"perm__{perm}__goruntule": "1"})
        u = Web()
        u.login(name, "DepoParola12")
        ok = perm == "gelen.ssh"
        assert (u.c.get(lst).status_code == 200) == ok and ("Kabul Edilecek SSH" in u.c.get("/").text) == ok


def test_fieldco_eksikleri_dis_servis_dosya_form_ve_tek_acik_is(w):
    b = one(Customer, Customer.name == "Servis Müşterisi B").id
    add(w, "musteri-urunleri", serial_no="TEK-1", customer_id=b, model="48V")
    mid, url = one(Machine, Machine.serial_no == "TEK-1").id, "/ssh/servis/yeni"

    def new(kind):
        return w.post(url, data={"form_token": w.token(f"{url}?urun={mid}"), "urun": mid, "complaint": "Ses yapıyor",
                                 "type_id": d("servis_turu", kind), "status_id": d("servis_durumu", "İş Beklemede")}).text
    assert "iş emri oluşturuldu" in new("Arıza / Onarım")
    assert "açık iş emri var" in new("Arıza / Onarım") and len(q(ServiceOrder, ServiceOrder.machine_id == mid)) == 1
    w.post(f"/ssh/t/tanim-listeleri/{d('servis_turu', 'Montaj')}", data={"kind": "servis_turu", "name": "Montaj", "color": "gray", "is_active": "1"})
    t = new("Montaj")
    assert "iş emri oluşturuldu" in t
    oid = q(ServiceOrder, ServiceOrder.machine_id == mid)[0].id
    page = f"/ssh/servis/{oid}?sekme=maliyet"
    r = w.post(f"/ssh/servis/{oid}/satir", data={"form_token": w.token(page), "kind": "DIS_SERVIS", "text": "Bobinaj", "qty": "1", "price": "777",
                                                 "currency": "TRY", "charge": "Ücretli"})
    assert "Dış servis eklendi" in r.text
    assert "Dış servis" in w.c.get(f"/raporlar/servis_maliyet?bas={T}&bit={T}").text
    # video ve açıklama
    page = f"/ssh/servis/{oid}?sekme=dosya"
    assert w.upload("servis_dosya", "sahte.mp4", b"video degil....").status_code == 400
    vid = w.upload("servis_dosya", "v.mp4", b"\x00\x00\x00\x18ftypmp42" + b"0" * 50).json()["id"]
    w.post(f"/ssh/servis/{oid}/dosya", data={"form_token": w.token(page), "servis_dosya": [vid], "dosya_aciklama": "sıvı teması"})
    assert "sıvı teması" in w.c.get(page).text and w.c.get(f"/dosya/{vid}").headers["content-type"] == "video/mp4"
    # fiyatlı form Fieldco örneğindeki gibidir (KDV %20); fiyatsız seçenekte tutar görünmez
    assert "777,00 TRY" in (page := w.c.get(f"/ssh/servis/{oid}/form").text) and "932,40 TRY" in page
    form = w.c.get(f"/ssh/servis/{oid}/form?fiyat=0").text
    assert "TEK-1" in form and "Bobinaj" in form and "Ses yapıyor" in form and "777" not in form
    add(w, "lokasyonlar", customer_id=b, name="Ek Depo", email="depo@ornek.test", extension="123")
    assert one(CustomerLocation, CustomerLocation.name == "Ek Depo").extension == "123"


def test_fieldco_dosyalari_aktarilir(w, tmp_path):
    from app.db import SessionLocal
    from app.services.fieldco_dosya import read_list, transfer
    f = tmp_path / "liste.csv"
    f.write_text('\ufeff"Dosya No";"Klasör";"Dosya Adı";"Açıklama"\r\n"9";"imza";"917.jpg";"Ali; ""Usta"""\r\n'
                 '"5";"IsemriDosya";"2026/12/25/917_Sıvı-teması_1798199733.jpeg";"sıvı teması"\r\n"6";"IsemriDosya";"917_1784883056667.jpg";""\r\n'
                 '"7";"IsemriDosya";"917_bozuk_1798199733.jpg";""\r\n"8";"IsemriDosya";"99999_x_1798199733.jpg";""\r\n', encoding="utf-8")
    items = read_list(f)
    asked = []

    def fetch(path):
        asked.append(path)
        return b"<html>" if "bozuk" in path else b"\x89PNG...." if "667" in path else O.jpg_bytes()
    oid = one(ServiceOrder, ServiceOrder.ext_no == "917").id
    n = len(q(StoredFile))
    res, missing, errors = transfer(SessionLocal, S["u"], items, fetch)
    assert res["aktarılacak"] == 4 and list(missing) == ["99999"] and not asked and len(q(StoredFile)) == n
    res, missing, errors = transfer(SessionLocal, S["u"], items, fetch, save=True)
    assert res["aktarıldı"] == 3 and len(errors) == 1 and "bozuk" in errors[0]
    files = {x.original_name: x for x in q(StoredFile, StoredFile.entity_type == "srv_order", StoredFile.entity_id == oid)}
    assert files["917_Sıvı-teması_1798199733.jpeg"].note == "sıvı teması" and files["917_Sıvı-teması_1798199733.jpeg"].uploaded_at.year == 2026
    assert files["imza_917.jpg"].note == 'Müşteri imzası: Ali; "Usta"' and "917_1784883056667.jpg.png" in files  # uzantı içerikten
    assert "Müşteri imzası" in w.c.get(f"/ssh/servis/{oid}?sekme=dosya").text
    asked.clear()
    res = transfer(SessionLocal, S["u"], items, fetch, save=True)[0]
    assert res["zaten var"] == 3 and not res["aktarıldı"] and len(asked) == 1  # yalnızca hatalı olan yeniden denenir


def test_excel_kayan_nokta_tutari():
    from app.services.servis_aktarim import _values
    row = [("x", "x")] * 2 + [("631.13", 631.1300048828125)]
    assert str(_values("servisler", {"ext_no": 0, "opened": 3, "customer": 0, "amount": 2}, [*row, ("1.1.2026", "01.01.2026")])["amount"]) == "631.13"


def test_fieldco_raporlari_aktarilir(w, tmp_path):
    from app.db import SessionLocal
    from app.models_servis import FIELDCO_AMOUNT, ServiceHistory
    from app.services.fieldco_rapor import COST_HEAD, read_report, transfer
    from app.utils import UserError
    from openpyxl import Workbook

    def book(name, rows):
        wb = Workbook()
        for r in [["İŞEMRİ LİSTESİ"], ["Tarih Aralığı"], [], *rows]:
            wb.active.append(r)
        wb.save(tmp_path / name)
        return tmp_path / name

    def costs(*rows):
        return read_report(book("maliyet.xlsx", [COST_HEAD, *rows, ["TOPLAM İŞ EMRİ SAYISI: 2"]]))

    o = one(ServiceOrder, ServiceOrder.ext_no == "917")
    with SessionLocal() as s:  # yalnızca bu testin kalemleri kalsın
        for x in s.query(ServiceLine).filter(ServiceLine.order_id == o.id):
            x.is_active = False
        s.add(ServiceLine(order_id=o.id, kind="DIGER", text=FIELDCO_AMOUNT, qty=1, price=135, amount=135, currency="USD", charge="Ücretli", created_by=S["u"]))
        s.commit()

    kind, rep, *_ = read_report(book("gecmis.xlsx", [
        ["Ref No.", "Servis", "Müşteri Ünvanı", "Servis Baş. Tar.", "İşçilik Tutar"], [917.0, "SSH", "Petlas"], ["Tarih", None, "Durum", "Kullanıcı"],
        ["2026-12-24 17:25:51.0", None, "Servis Kaydı Alındı", "ALİ USTA"], ["2026-12-25 09:00:00.0", None, "İPTAL", "ALİ USTA"],
        [99999.0, "SSH", "Yok"], ["Tarih", None, "Durum", "Kullanıcı"], ["2026-12-24 10:00:00.0", None, "İPTAL", "X"]]))
    assert kind == "gecmis" and len(rep["917"]) == 2
    res, missing, _ = transfer(SessionLocal, S["u"], kind, rep)
    assert res["eklenen durum geçmişi"] == 2 and missing == ["99999"] and not q(ServiceHistory)  # kaydet denmeden yazılmaz
    transfer(SessionLocal, S["u"], kind, rep, save=True)
    assert transfer(SessionLocal, S["u"], kind, rep, save=True)[0]["eklenen durum geçmişi"] == 0
    assert len(q(ServiceHistory)) == 2 and q(ServiceHistory)[0].at.hour == 14  # yerel 17:25, UTC saklanır
    page = w.c.get(f"/ssh/servis/{o.id}?sekme=kayit").text
    assert "Fieldco durum geçmişi" in page and "24.12.2026 17:25" in page and "ALİ USTA" in page

    part = [917.0, "Petlas", "SİGORTA 400A", "25000015", 1.0, 35.0, 35.0, "USD", 0.0, "Ücretli"]
    labor = [917.0, "Petlas", "İşçilik", None, 2.0, 50.0, 100.0, "USD", 1.0, "Ücretli"]
    free = [917.0, "Petlas", "İşçilik", None, 4.0, 50.0, 0.0, "USD", 1.0, "İyi Niyet Garantisi"]
    road = [917.0, "Petlas", "YOL MASRAFI", None, 0.0, 0.5, 0.0, "TL", 3.0, "Ücretli"]
    kind, rep, empty, *_ = costs(part, labor, free, road, [918.0, "Petlas"])
    assert kind == "maliyet" and empty == 1 and rep["918"] == []

    def active():
        return [(x.kind, x.qty, x.discount, x.amount, x.charge) for x in
                sorted(q(ServiceLine, ServiceLine.order_id == o.id, ServiceLine.is_active.is_(True)), key=lambda x: x.id)]
    transfer(SessionLocal, S["u"], kind, rep, save=True)
    assert active() == [("PARCA", 1, 0, 35, "Ücretli"), ("ISCILIK", 2, 0, 100, "Ücretli"), ("ISCILIK", 4, 100, 0, "Garanti")]  # toplam tutarın yerine
    assert not transfer(SessionLocal, S["u"], kind, rep, save=True)[0]["eklenen maliyet kalemi"]
    labor[6] = 50.0  # Fieldco'da değişen kalem ikinci kez eklenmez, güncellenir
    res = transfer(SessionLocal, S["u"], *costs(part, labor, free)[:2], save=True)[0]
    assert res["eklenen maliyet kalemi"] == 1 and ("ISCILIK", 2, 50, 50, "Ücretli") in active() and len(active()) == 3
    with SessionLocal() as s:  # elle kalem girilmiş servise dokunulmaz
        s.add(ServiceLine(order_id=o.id, kind="YOL", text="Elle", qty=1, price=1, amount=1, currency="USD", charge="Ücretli", created_by=S["u"]))
        s.commit()
    res = transfer(SessionLocal, S["u"], *costs(part)[:2], save=True)[0]
    assert res["elle kalem girilmiş, atlanan servis"] == 1 and len(active()) == 4
    part[7] = "XYZ"
    with pytest.raises(UserError, match="para birimi tanınmadı"):
        costs(part)


def test_personel_imzasi_servis_formuna_gelir(w):
    u = Web()
    u.login("srvp", "ServisParola12")
    me = one(User, User.username == "srvp")
    others = [x for x in q(User, User.is_ssh_staff.is_(True), User.is_active.is_(True)) if x.id != me.id]
    page = u.c.get("/ssh/imzalar").text
    assert me.full_name in page and all(f"/ssh/imzalar/{x.id}\"" not in page for x in others)
    fid = u.upload("personel_imza", "imza.jpg", O.jpg_bytes()).json()["id"]
    assert u.post(f"/ssh/imzalar/{others[0].id}", data={"imza": fid}).status_code == 403  # başkasının adına imza yüklenemez
    assert "Önce imza" in u.post(f"/ssh/imzalar/{me.id}").text
    assert "imzası kaydedildi" in u.post(f"/ssh/imzalar/{me.id}", data={"imza": fid}).text
    orders = q(ServiceOrder)
    mine, other = next(o for o in orders if o.staff_id == me.id), next(o for o in orders if o.staff_id != me.id)
    form = w.c.get(f"/ssh/servis/{mine.id}/form").text
    assert f'src="/dosya/{fid}"' in form and form.count("İmza / tarih") == 1  # müşteri imza alanı boş kalır
    assert f"/dosya/{fid}" not in w.c.get(f"/ssh/servis/{other.id}/form").text
    new = w.upload("personel_imza", "yeni.jpg", O.jpg_bytes()).json()["id"]  # yönetici değiştirebilir
    w.post(f"/ssh/imzalar/{me.id}", data={"imza": new})
    assert f"/dosya/{new}" in w.c.get(f"/ssh/servis/{mine.id}/form").text
    assert len(q(AuditLog, AuditLog.action_type == "PERSONEL_IMZASI")) == 2


def test_fieldco_acik_servis_raporlari(w, tmp_path):
    from app.db import SessionLocal
    from app.models_servis import FIELDCO_AMOUNT, ServiceHistory
    from app.services.fieldco_rapor import read_report, transfer
    from openpyxl import Workbook

    def report(rows):
        wb = Workbook()
        for r in rows:
            wb.active.append(r)
        wb.save(tmp_path / "r.xlsx")
        return read_report(tmp_path / "r.xlsx")

    src = one(ServiceOrder, ServiceOrder.ext_no == "917")
    with SessionLocal() as s:
        ids = []
        for no, amount in (("7001", 145), ("7002", 99)):
            o = ServiceOrder(ext_no=no, machine_id=src.machine_id, customer_id=src.customer_id, status_id=src.status_id, type_id=src.type_id, created_by=S["u"],
                             created_at=datetime(2026, 12, 1))
            s.add(o)
            s.flush()
            s.add(ServiceLine(order_id=o.id, kind="DIGER", text=FIELDCO_AMOUNT, qty=1, price=amount, amount=amount, currency="USD", charge="Ücretli", created_by=S["u"]))
            ids.append(o.id)
        s.commit()
    # kullanıcı sütunu kapalı rapordakinden farklı yerde
    r = report([["İŞEMRİ LİSTESİ"], ["Ref No.", "Servis Ünvanı", "Servis", "Müşteri Ünvanı", None, "Servis Baş. Tar.", "Servis Durumu", "İşçilik Tutar"],
                [7001.0, "A", "B", "Petlas", None, "25.12.2026", "Fabrikaya Alındı"], ["Tarih", None, "Durum", None, "Kullanıcı"],
                ["2026-12-25 15:30:37.0", None, "Fabrikaya Alındı", None, "ALİ USTA"]])
    transfer(SessionLocal, S["u"], r.kind, r.items, save=True)
    assert one(ServiceHistory, ServiceHistory.order_id == ids[0]).user_name == "ALİ USTA"
    res, _, notes = transfer(SessionLocal, S["u"], "durum", r.states, save=True)
    assert res["durumu güncellenen servis"] == 1 and "→ Fabrikaya Alındı" in notes[0]
    assert transfer(SessionLocal, S["u"], "durum", r.states, save=True)[0]["durumu aynı"] == 1

    # stok kodu ve satış tipi yok; işlem türü başlıksız sütunda
    r = report([["AÇIK İŞ EMRİ LİSTESİ"], ["Ref NO", "Servis Durumu", "Açıklama", "Miktar", "Birim Fiyat", "Tutar", "Döviz T.", "Tutar TL"],
                [7001.0, "X", "SM120 BMS", 1.0, 145.0, 145.0, "USD", None, None, 0.0], [7001.0, "X", "İşçilik", 1.0, 50.0, 0.0, "USD", None, None, 1.0],
                [7002.0, "X", "Yeni BMS", 1.0, 460.0, 460.0, "USD", None, None, 6.0]])
    res, _, notes = transfer(SessionLocal, S["u"], r.kind, r.items, save=True)

    def active(oid):
        return [(x.kind, x.text, x.amount, x.charge) for x in q(ServiceLine, ServiceLine.order_id == oid, ServiceLine.is_active.is_(True))]
    assert sorted(active(ids[0])) == [("ISCILIK", "İşçilik", 0, "Belirtilmemiş"), ("PARCA", "SM120 BMS", 145, "Ücretli")]  # toplam listedeki tutara eşit
    assert active(ids[1]) == [("DIGER", FIELDCO_AMOUNT, 99, "Ücretli")] and notes[0].startswith("7002")  # uyuşmayan tutar tahminle değişmez
    assert not transfer(SessionLocal, S["u"], r.kind, r.items, save=True)[0]["eklenen maliyet kalemi"]

    # servis sonra kapanınca satış tipli kalemler eskilerin yerine geçer, tipsiz tekrar alınmaz
    head = ["Ref No", "Müşteri Ünvanı", "Servis Bit. Tar.", "Servis Durumu", "Açıklama", "Kullanılan Model", "Miktar", "Birim Fiyat", "Tutar", "Döviz T.", "İşlem T.", "Satış Tipi"]
    part = [7001.0, "Petlas", "26.12.2026 10:00", "İPTAL", "SM120 BMS", "K1", 1.0, 145.0, 145.0, "USD", 0.0]
    r = report([head, [*part, "Ücretli"], [*part, None]])
    assert r.repeated == 1
    transfer(SessionLocal, S["u"], r.kind, r.items, save=True)
    assert active(ids[0]) == [("PARCA", "SM120 BMS", 145, "Ücretli")]
    res = transfer(SessionLocal, S["u"], "durum", r.states | {"917": ("İPTAL", None)}, save=True)[0]
    assert res["kapatılan servis"] == 1 and res["durumu farklı, dokunulmayan servis"] == 1  # sitede işlem görmüş kayıt değişmez
    o = one(ServiceOrder, ServiceOrder.id == ids[0])
    assert o.closed_at.isoformat() == "2026-12-26T07:00:00"
