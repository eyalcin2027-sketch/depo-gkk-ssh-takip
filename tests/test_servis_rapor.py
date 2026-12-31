"""Servis Grafikleri raporları: her sayı, aynı sayıda kaydı olan listeyi açar; toplamlar ve arıza türleri doğrudur."""
import html
import random
import re
from datetime import timedelta
from decimal import Decimal

import pytest

from tests.test_grafik import total
from tests.test_personel import new_user, user
from tests.test_senaryolar import Web, db
from app.models import Customer, User, UserPermission, utcnow
from app.models_servis import Machine, ServiceDef, ServiceLine, ServiceOrder, ServiceRegion, set_staff
from app.services.ariza_turu import EMPTY, OTHER, Classifier
from app.services.servis_rapor import week_key
from app.utils import DEFAULT_SETTINGS

TEXTS = ["Şarj almıyor.", "ÇIKIŞ VOLTAJI YOK", "AKÜ AÇILMIYOR", "Araç yükte ELEKTRİK KESİYOR", "AKÜ ÇABUK BİTİYOR", "Belirtilmemiş", "Müşteri aradı", "ÇIKIŞ YOK, ŞARJ ALMIYOR"]
DONE = ["", "Hücreler arası balans yapıldı", "BMS değiştirildi, sigorta yenilendi", "Sıvı teması var"]


def fill(w, n=140):
    """Farklı tarih, ekip, müşteri, tutar ve arızalarla iş emirleri. Test ve ekran görüntüsü için ortaktır."""
    rnd = random.Random(7)
    for login, name in (("p1", "Ali Usta"), ("p2", "Berk Usta"), ("p3", "Can Usta")):
        new_user(w, login, name, **({"own_jobs_only": "1"} if login == "p3" else {}))
    s = db()
    admin = s.query(User).filter_by(username="yonetici").one()
    p = [s.query(User).filter_by(username=f"saha.{x}").one().id for x in ("p1", "p2", "p3")]
    teams = [[p[0]], [p[0]], [p[1]], [p[0], p[1]], [p[1], p[0]], [p[2]], []]
    status = s.query(ServiceDef).filter_by(kind="servis_durumu").order_by(ServiceDef.id).limit(5).all()
    cancel = next((x for x in s.query(ServiceDef).filter_by(kind="servis_durumu") if x.name.upper().startswith("İPTAL")), None)
    if cancel is None:
        cancel = ServiceDef(kind="servis_durumu", name="İPTAL")
    types = [ServiceDef(kind="servis_turu", name="Saha arızası"), ServiceDef(kind="servis_turu", name="MONTAJ/KURULUM")]
    places = [ServiceRegion(name="Fabrika A"), ServiceRegion(name="Müşteri Lokasyonu A")]
    cats = [ServiceDef(kind="cihaz", name="Li-ion Akü A"), ServiceDef(kind="cihaz", name="Redresör A")]
    customers = [Customer(name=f"Örnek & Müşteri {i:02}") for i in range(14)]
    s.add_all([cancel, *types, *places, *cats, *customers])
    s.flush()
    machines = []
    for i in range(90):
        c = customers[min(13, int(rnd.expovariate(0.3)))]
        machines.append(Machine(serial_no=f"RP{i:03}", customer_id=c.id, model=rnd.choice(["80V690Ah", "48V210Ah", "48v 210Ah", "24V105Ah", "80V|460Ah", "48V105Ah"]),
                                device_id=rnd.choice([cats[0].id, cats[0].id, cats[1].id, None])))
    s.add_all(machines)
    s.flush()
    now = utcnow().replace(tzinfo=None)
    for i in range(n):
        m = rnd.choice(machines)
        opened = now - timedelta(days=rnd.randint(0, 170), hours=rnd.randint(0, 23))
        closed = min(now, opened + timedelta(days=rnd.randint(0, 100))) if rnd.random() < 0.7 else None
        o = ServiceOrder(machine_id=m.id, customer_id=m.customer_id, status_id=cancel.id if i % 11 == 0 else rnd.choice(status).id,
                         type_id=types[i % 23 == 0].id, region_id=rnd.choice([places[0].id, places[1].id, None]), complaint=rnd.choice(TEXTS), done_text=rnd.choice(DONE),
                         created_by=admin.id, created_at=opened, closed_at=closed)
        s.add(o)
        s.flush()
        set_staff(s, o, rnd.choice(teams))
        if rnd.random() < 0.6:
            s.add(ServiceLine(order_id=o.id, kind="PARCA", text="Kablo", qty=1, price=1, amount=Decimal(rnd.randint(1, 60) * 25), currency="USD" if i % 9 else "TRY",
                              charge="Ücretli" if i % 5 else "Garanti", created_by=admin.id))
        if i == 3:
            s.add(ServiceLine(order_id=o.id, kind="TESPIT", text="Kendi yazdığım | arıza", created_by=admin.id))
    s.commit()
    s.close()


@pytest.fixture(scope="module")
def w():
    w = Web()
    w.login("yonetici", "Yonetici123!")
    fill(w)
    return w


def numbers(page):
    return {html.unescape(u): int(n) for u, n in re.findall(r'href="([^"]+)" data-n="(\d+)"', page)}


@pytest.mark.parametrize("query", ["sekme=acik", "sekme=kapali", "sekme=haftalik", "sekme=ariza", "sekme=ariza&f=1&ac_ay={ay}&haric=iptal",
                                   "sekme=kapali&f=1&merkez=yok&kisi={kisi}&kisi=yok"])
def test_her_sayi_ayni_sayida_kayit_acar(w, query):
    s = db()
    query = query.format(ay=utcnow().month, kisi=s.query(User).filter_by(username="saha.p1").one().id)
    s.close()
    r = w.c.get("/ssh/grafikler?" + query)
    assert r.status_code == 200
    found = numbers(r.text)
    assert len(found) > 8
    for url, n in found.items():
        got = w.c.get(url)
        assert got.status_code == 200 and total(got.text) == n, (n, url)


def test_toplamlar_ve_iptaller(w):
    s = db()
    rows = s.query(ServiceOrder).all()
    live = [o for o in rows if not o.status.name.upper().startswith("İPTAL")]
    counts = {"acik": sum(o.closed_at is None for o in live), "kapali": sum(o.closed_at is not None for o in live)}
    all_open = sum(o.closed_at is None for o in rows)
    usd = sum(x.amount for o in live if o.closed_at is None for x in o.lines if x.charge == "Ücretli" and x.currency == "USD")
    s.close()
    for tab, n in counts.items():
        page = w.c.get(f"/ssh/grafikler?sekme={tab}").text
        people = page.split("Personele göre")[1].split("</section>")[0]
        rows_n = [int(x) for x in re.findall(r'class="p-row">.*?<td class="num"><a[^>]*>(\d+)</a>', people, re.S)]
        assert sum(rows_n) == n == int(re.search(r'Genel toplam</th><td class="num"><a[^>]*>(\d+)', people).group(1))
        assert people.count("Ali Usta + Berk Usta</a>") == 1  # atama sırası farklı olsa da aynı ekip
    page = w.c.get("/ssh/grafikler?sekme=acik").text
    assert f"{int(usd):,}".replace(",", ".") + " USD" in page
    assert f">{all_open}<" in w.c.get("/ssh/grafikler?sekme=acik&f=1").text


def test_liste_filtreyi_gosterir_ve_excelde_korur(w):
    found = numbers(w.c.get("/ssh/grafikler?sekme=ariza").text)
    url, n = next((u, n) for u, n in found.items() if "r_sikayet=%C5%9Earj" in u and "r_musteri" not in u)
    page = w.c.get(url).text
    assert "<b>Bildirilen arıza:</b> Şarj almıyor" in page and 'name="r_sikayet" value="Şarj almıyor"' in page and "İptal edilen işler hariç" in page
    assert w.c.get(url + "&excel=1").status_code == 200


def test_haftalar(w):
    page = w.c.get("/ssh/grafikler?sekme=haftalik").text
    assert f"r_ac_hafta={week_key(utcnow().date())}" in page or "Haftalık açılan kayıt trendi" in page
    assert week_key(__import__("datetime").date(2027, 1, 1)) == "2026-53"
    assert w.c.get("/ssh/grafikler?sekme=haftalik&f=1&ac_yil=1990").status_code == 200  # boş seçim
    assert w.c.get("/ssh/grafikler?sekme=acik&f=1&ac_hafta=bozuk&merkez=x").status_code == 200
    assert w.c.get("/ssh/servis?r_ac_hafta=bozuk&r_model=yok").status_code == 200


def test_fieldco_personeli(w):
    """Kullanıcısı olmayan Fieldco personeli de raporda adıyla görünür; sitede aynı adlı kullanıcı varsa onun satırına katılır."""
    s = db()
    free = [o for o in s.query(ServiceOrder).filter(ServiceOrder.closed_at.is_(None), ServiceOrder.staff_id.is_(None)) if not o.status.name.upper().startswith("İPTAL")]
    free[0].note = "Açıklama\nListedeki personel: SSH MARMARA,CAN USTA"
    free[1].note = "Listedeki personel: ÇAN USTA"  # kullanıcı "Can Usta": yalnızca Türkçe harf farkı var
    s.commit()
    s.close()
    found = numbers(w.c.get("/ssh/grafikler?sekme=acik").text)
    url, n = next((u, n) for u, n in found.items() if "marmara" in u and "r_musteri" not in u)
    page = w.c.get(url).text
    assert n == total(page) == 1 and "SSH MARMARA (Fieldco), CAN USTA (Fieldco)" in page and "<b>Personel:</b> Can Usta + SSH MARMARA" in page
    assert not [u for u in found if "r_ekip=can" in u]
    page = w.c.get("/ssh/grafikler?sekme=acik").text
    assert "ÇAN USTA" not in page and page.count("<span>Can Usta</span>") == 1  # tabloda ve filtrede tek kişi


def test_ariza_turu():
    c = Classifier(DEFAULT_SETTINGS["ariza_turu_kelimeleri"])
    assert c.reported([], "ÇIKIŞ VOLTAJI YOK, ŞARJ ALMIYOR") == ("Şarj almıyor", "Çıkış vermiyor")
    assert c.reported([], "Belirtilmemiş") == c.reported([], "....") == c.reported([], "Genel Arıza.") == (EMPTY,)
    assert c.reported([], "Müşteri aradı") == (OTHER,)
    assert c.reported([], "Akü şarjda. Almıyor dedi") == (OTHER,)  # ifade iki cümleye yayılmaz
    assert c.reported(["Sigorta attı"], "AKÜ AÇILMIYOR") == ("Sigorta arızası",)  # seçilen arıza yazıdan önce gelir
    assert c.found([], "Belirtilmemiş", "Arızalı BMS değiştirildi", "SİGORTA 400A") == ("BMS arızası", "Sigorta arızası")
    assert c.found(["Özel arıza"], "", "balans") == ("Özel arıza",)


def test_yetkiler(w):
    s = db()
    for name in ("p1", "p3"):
        s.add(UserPermission(user_id=s.query(User).filter_by(username=f"saha.{name}").one().id, page_key="srv.grafik", action="goruntule"))
    new = s.query(User).filter_by(username="saha.p1").one()
    s.query(UserPermission).filter_by(user_id=new.id, page_key="srv.servis").delete()
    s.commit()
    s.close()
    no_list = user("p1").c.get("/ssh/grafikler?sekme=kapali").text  # Servis Listesi yetkisi yok: sayı tıklanmaz, tutar görünmez
    assert "Personele göre" in no_list and 'data-n="' not in no_list and "USD" not in no_list
    own = user("p3")  # yalnızca kendi işlerini gören personel raporları açamaz, adres satırıyla da başkasının işini göremez
    assert own.c.get("/ssh/grafikler?sekme=kapali").status_code == 403
    page = own.c.get("/ssh/servis?gorunum=tumu&r_statu=kapali").text
    assert "Can Usta" in page and "Ali Usta" not in page
