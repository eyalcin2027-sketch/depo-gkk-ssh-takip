"""Müşteri bağlantıları: internetten yalnızca /paylas/ açılır, anahtar başka işe geçmez, süresi dolar."""
import re
from datetime import timedelta

import pytest

from tests import ornekler as O
from tests.test_senaryolar import app, db, one  # noqa: F401
from tests.test_revize import _new_order, _setting, w  # noqa: F401

from fastapi.testclient import TestClient  # noqa: E402

from app import config  # noqa: E402
from app.koruma import login_limiter  # noqa: E402
from app.models import utcnow  # noqa: E402
from app.models_servis import OrderShare  # noqa: E402

CF = {"cf-ray": "abc", "cf-connecting-ip": "203.0.113.7", "x-forwarded-proto": "https"}


@pytest.fixture
def baglanti(w):  # noqa: F811
    oid = _new_order(w, "DIS-1")
    data = b"\x00\x00\x00\x14ftypmp42" + bytes(range(256)) * 8
    vid = w.upload("servis_dosya", "v.mp4", data).json()["id"]
    w.c.post(f"/ssh/servis/{oid}/dosya", data={"csrf": w.csrf, "hemen": "1", "servis_dosya": vid})
    _setting(w, "musteri_baglantilari", True)
    link = re.search(rf'href="(/paylas/[^/"]+/{vid})"', w.c.get(f"/ssh/servis/{oid}/form").text).group(1)
    yield oid, vid, link, data
    _setting(w, "musteri_baglantilari", False)


def dis(**kw):
    return TestClient(app, follow_redirects=False, headers=CF, **kw)


@pytest.mark.parametrize("yol", ["/", "/giris", "/static/app.js", "/dosya/1", "/ayarlar", "/paylas/", "/paylas/a/b", "/paylas/%2e%2e/giris",
                                 "/paylas/a/1/dosya/%2e%2e/%2e%2e/%2e%2e/%2e%2e/giris", "//giris", "/paylas/a/1%0a"])
def test_disaridan_baska_yol_kapali(yol):
    r = dis().get(yol)
    assert r.status_code == 404 and r.text == "Sayfa bulunamadı."


def test_disaridan_giris_denenemez():
    login_limiter.reset()
    assert dis().post("/giris", data={"kullanici": "yonetici", "parola": "Yonetici123!"}).status_code == 404
    assert TestClient(app).get("/giris").status_code == 200  # fabrika ağı etkilenmez


def test_disaridan_baglanti_acilir(baglanti):
    oid, vid, link, data = baglanti
    c = dis()
    r = c.get(link)
    assert r.status_code == 200 and "set-cookie" not in r.headers
    assert set(re.findall(r'(?:src|href)="([^"]+)"', r.text)) == {f"{link}/dosya", f"{link}/dosya?indir=1"}  # başka dosya istemez
    r = c.get(link + "/dosya", headers={"range": "bytes=10-19"})
    assert r.status_code == 206 and r.content == data[10:20]  # telefonda video için şart
    assert c.post(link).status_code == 404


def test_disaridan_gecersiz_baglanti_girise_yonlenmez(w, baglanti):  # noqa: F811
    _, vid, link, _ = baglanti
    assert dis().get(f"/paylas/yanlis/{vid}").status_code == 404
    _setting(w, "musteri_baglantilari", False)
    r = dis().get(link)
    assert r.status_code == 404 and "/giris" not in r.text


def test_baglanti_suresi(w, baglanti):  # noqa: F811
    oid, vid, link, _ = baglanti

    def yaslandir(gun):
        s = db()
        s.get(OrderShare, oid).created_at = utcnow() - timedelta(days=gun)
        s.commit()
        s.close()
    yaslandir(364)
    assert dis().get(link).status_code == 200
    assert link in w.c.get(f"/ssh/servis/{oid}/form").text  # form açılınca süre yenilenir
    assert one(OrderShare, OrderShare.order_id == oid).created_at > utcnow() - timedelta(minutes=5)
    yaslandir(366)
    assert dis().get(link).status_code == 404 and dis().get(link + "/dosya").status_code == 404
    assert link not in w.c.get(f"/ssh/servis/{oid}/form").text  # süresi dolan eski bağlantı canlanmaz
    assert dis().get(link).status_code == 404
    assert "0 ile 3650" in _setting(w, "musteri_baglanti_gun", -1)


def test_dis_erisim_ayari(monkeypatch):
    monkeypatch.setattr(config, "EXTERNAL_ACCESS", "hepsi")
    assert dis().get("/giris").status_code == 200
