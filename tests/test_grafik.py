"""Servis Grafikleri: her sayı, kendisini oluşturan iş emirlerinin listesini açar ve listedeki kayıt sayısı aynıdır."""
import html
import re
from datetime import datetime, timedelta

import pytest

from tests.test_personel import new_user, user
from tests.test_senaryolar import Web, db, one
from app.models import Customer, User, UserPermission, utcnow
from app.models_servis import Machine, ServiceDef, ServiceOrder, set_staff
from app.routes.servis import RANGES, range_start
from app.utils import local_day_bounds_utc, today_local


@pytest.fixture(scope="module")
def w():
    w = Web()
    w.login("yonetici", "Yonetici123!")
    for login, name in (("p1", "Aynı Ad"), ("p2", "Aynı Ad"), ("p3", "Pasif Usta")):
        new_user(w, login, name)
    s = db()
    admin = s.query(User).filter_by(username="yonetici").one()
    people = [s.query(User).filter_by(username=f"saha.{x}").one() for x in ("p1", "p2", "p3")]
    people[2].is_active = False
    defs = {k: s.query(ServiceDef).filter_by(kind=k).order_by(ServiceDef.id).limit(3).all() for k in ("servis_durumu", "servis_turu")}
    defs["cihaz"] = [ServiceDef(kind="cihaz", name=f"Kategori {i}") for i in range(3)]
    s.add_all(defs["cihaz"])
    defs["servis_durumu"][1].is_active = False
    customers = [Customer(name=f"Grafik & Müşteri {i:02}") for i in range(12)]
    s.add_all(customers)
    s.flush()
    now = utcnow()
    # Dönem sınırlarının iki yanı: yerel gün başlangıcı ve bir saniye öncesi
    times = [now, datetime(1999, 5, 1)]
    for key, _ in RANGES[:-1]:
        start = local_day_bounds_utc(range_start(key, today_local()))[0].replace(tzinfo=None)
        times += [start, start - timedelta(seconds=1)]
    teams = [[], [people[0]], [people[0], people[1]], [people[2]], [admin]]
    for i in range(60):
        m = Machine(serial_no=f"GR{i}", customer_id=customers[i % 12].id, model="X", device_id=[None, *[x.id for x in defs["cihaz"]]][i % 4])
        s.add(m)
        s.flush()
        o = ServiceOrder(machine_id=m.id, customer_id=m.customer_id, status_id=defs["servis_durumu"][i % 3].id, type_id=defs["servis_turu"][i % 2].id,
                         created_by=admin.id, created_at=times[i % len(times)], closed_at=times[(i // 2) % len(times)] if i % 3 == 0 else None)
        s.add(o)
        s.flush()
        set_staff(s, o, [u.id for u in teams[i % 5]])
    s.commit()
    s.close()
    return w


def figures(page):
    """[(ad, sayı, adres)]: kutular ve grafik satırları"""
    tiles = re.findall(r'<a class="tile[^>]*href="([^"]+)"><div class="n">(\d+)</div><div class="t">([^<]+)', page)
    rows = re.findall(r'<th scope="row"><a href="([^"]+)">([^<]+)</a></th>.*?<td class="num">(\d+)</td>', page)
    return [(t, int(n), html.unescape(u)) for u, n, t in tiles] + [(html.unescape(t), int(n), html.unescape(u)) for u, t, n in rows]


def total(page):
    m = re.search(r"Toplam (\d+) kayıt", page)
    return int(m.group(1)) if m else 0


@pytest.mark.parametrize("key", [k for k, _ in RANGES])
def test_her_sayi_ayni_sayida_kayit_acar(w, key):
    page = w.c.get(f"/ssh/grafikler?aralik={key}").text
    found = figures(page)
    assert len(found) == 3 + page.count('<th scope="row">') and len(found) > 12
    assert [n for t, n, _ in found if t == "Aynı Ad"] == [24 - 8, 12 - 4]  # aynı adlı iki kişi ayrı satırdır
    for name, n, url in found:
        r = w.c.get(url)
        assert r.status_code == 200 and total(r.text) == n, (key, name, n, url)


def test_liste_filtreyi_gosterir_ve_korur(w):
    found = {t: u for t, _, u in figures(w.c.get("/ssh/grafikler?aralik=ay").text)}
    first = today_local().replace(day=1)
    page = w.c.get(found["Kapanan iş emri"]).text
    assert f"{first:%d.%m.%Y} ve sonrası" in page and f'name="kapanis" value="{first}"' in page
    page = w.c.get(found["Atanmamış"]).text
    assert '<option value="yok" selected>Atanmamış' in page
    page = w.c.get(found["Pasif Usta"]).text  # pasif personel de seçili görünür
    assert re.search(r'<option value="\d+" selected>Pasif Usta', page)
    customer = next(t for t in found if t.startswith("Grafik &"))
    page = w.c.get(found[customer]).text
    assert "<b>Müşteri:</b>" in page and f'name="bas" value="{first}"' in page
    cid = one(Customer, Customer.name == customer).id
    assert f'name="musteri" value="{cid}"' in page


def test_yetki_sinirlari(w):
    new_user(w, "grafikci", "Grafik Gören", perms=())
    s = db()
    u = s.query(User).filter_by(username="saha.grafikci").one()
    s.add(UserPermission(user_id=u.id, page_key="srv.grafik", action="goruntule"))
    s.commit()
    s.close()
    g = user("grafikci")
    r = g.c.get("/ssh/grafikler?aralik=tumu")
    assert r.status_code == 200 and "/ssh/servis" not in r.text and 'class="tile t-blue"' in r.text
    assert g.c.get("/ssh/servis?gorunum=tumu").status_code == 403
