"""Giriş güvenliği: deneme sınırı, oturum kapatma, çerez, yönlendirme, başlıklar ve parola uzunluğu."""
import pytest
from sqlalchemy import select

from tests.test_senaryolar import Web, app, db, one, q  # önce bu modül geçici veri klasörünü ayarlar

from fastapi.testclient import TestClient  # noqa: E402

from app.koruma import LoginLimiter, login_limiter, safe_next  # noqa: E402
from app.models import AuditLog, User, UserPermission, UserSession  # noqa: E402
from app.security import hash_password  # noqa: E402

ADMIN = ("yonetici", "Yonetici123!")


@pytest.fixture(autouse=True)
def _temiz():
    login_limiter.reset()
    yield
    login_limiter.reset()


@pytest.fixture(scope="module", autouse=True)
def _kullanici():
    s = db()
    if not s.execute(select(User).where(User.username == "saha")).scalar_one_or_none():
        s.add(User(username="saha", full_name="Saha Personeli", password_hash=hash_password("Eski1234"),  # eski, 8 karakter
                   permissions=[UserPermission(page_key="panel", action="goruntule")]))
        s.commit()
    s.close()


def giris(c, user="saha", pw="Eski1234", **kw):
    return c.post("/giris", data={"kullanici": user, "parola": pw, **kw}, follow_redirects=False)


def istemci(**kw):
    return TestClient(app, follow_redirects=False, **kw)


def test_deneme_siniri_ve_kayit():
    c = istemci()
    once = len(q(AuditLog, AuditLog.action_type == "GIRIS_BASARISIZ"))
    assert [giris(c, pw="yanlis").status_code for _ in range(7)] == [401] * 5 + [429] * 2
    r = giris(c)  # doğru parola da bekletilir
    assert r.status_code == 429 and "15 dakika" in r.text
    logs = q(AuditLog, AuditLog.action_type == "GIRIS_BASARISIZ")[once:]
    assert len(logs) == 5 and logs[-1].record_no == "saha"
    assert "engellendi" in logs[-1].note and "yanlis" not in "".join(x.note for x in logs)
    assert giris(istemci(client=("10.0.0.9", 1))).status_code == 303  # başka adresteki gerçek kullanıcı girebilir
    assert giris(istemci(), *ADMIN).status_code == 303  # aynı adresteki başka kullanıcı da


def test_sinir_suresi_dolunca_acilir(monkeypatch):
    lim, t = LoginLimiter(), [1000.0]
    monkeypatch.setattr("app.koruma.time.monotonic", lambda: t[0])
    for _ in range(5):
        lim.fail("a", "x")
    assert lim.wait_seconds("a", "x") == lim.WINDOW and lim.wait_seconds("b", "x") == 0
    t[0] += lim.WINDOW
    assert lim.wait_seconds("a", "x") == 0
    for i in range(30):
        lim.fail(f"k{i}", "y")
    assert lim.wait_seconds("baska", "y") > 0  # adres geneli sınır


def test_cikista_kopyalanan_cerez_gecersiz():
    w = Web()
    w.login("saha", "Eski1234")
    kopya = w.c.cookies.get("depo_oturum")
    k = istemci(cookies={"depo_oturum": kopya})
    assert k.get("/").status_code == 200
    w.post("/cikis")
    assert k.get("/").status_code == 303
    assert "Saha Personeli" not in k.get("/olmayan-sayfa").text


def test_yonetici_oturumlari_kapatir():
    saha, admin = Web(), Web()
    saha.login("saha", "Eski1234")
    admin.login(*ADMIN)
    uid = one(User, User.username == "saha").id
    saha.post(f"/kullanicilar/{uid}/oturumlar")  # yetkisiz
    assert q(UserSession, UserSession.user_id == uid)
    admin.post(f"/kullanicilar/{uid}/oturumlar")
    assert not q(UserSession, UserSession.user_id == uid)
    assert saha.c.get("/", follow_redirects=False).status_code == 303
    assert giris(istemci()).status_code == 303  # parola değişmedi
    # kendi oturumlarını kapatan yönetici bu cihazda açık kalır
    diger = Web()
    diger.login(*ADMIN)
    admin.post(f"/kullanicilar/{one(User, User.username == 'yonetici').id}/oturumlar")
    assert admin.c.get("/", follow_redirects=False).status_code == 200
    assert diger.c.get("/", follow_redirects=False).status_code == 303


def test_cerez_http_ve_https():
    c = istemci()
    r = giris(c)
    assert "secure" not in r.headers["set-cookie"].lower() and c.get("/").status_code == 200
    assert "strict-transport-security" not in r.headers
    c = istemci(base_url="https://testserver")
    r = giris(c)
    assert "secure" in r.headers["set-cookie"].lower() and c.get("/").status_code == 200
    assert "strict-transport-security" in r.headers


@pytest.mark.parametrize("kotu", ["//evil.com", "/\\evil.com", "\\\\evil.com", "https://evil.com", "/\t/evil.com", "/\n/evil.com", ""])
def test_yonlendirme_yalnizca_site_icine(kotu):
    assert safe_next(kotu) == "/"
    assert giris(istemci(), sonra=kotu).headers["location"] == "/"


def test_yonlendirme_site_ici_adres_korunur():
    assert giris(istemci(), sonra="/ssh/servis?durum=1").headers["location"] == "/ssh/servis?durum=1"


def test_koruma_basliklari():
    c = istemci()
    r = c.get("/giris")
    assert r.headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "javascript" in c.get("/static/app.js").headers["content-type"]
    assert "text/css" in c.get("/static/style.css").headers["content-type"]


def test_yeni_parola_en_az_12():
    w = Web()
    w.login("saha", "Eski1234")  # mevcut kısa parola geçerli
    r = w.post("/parola", data={"eski": "Eski1234", "yeni": "Kisa12345", "yeni2": "Kisa12345"})
    assert "en az 12 karakter" in r.text
    baska = Web()
    baska.login("saha", "Eski1234")
    w.post("/parola", data={"eski": "Eski1234", "yeni": "UzunParola123", "yeni2": "UzunParola123"})
    assert w.c.get("/", follow_redirects=False).status_code == 200
    assert baska.c.get("/", follow_redirects=False).status_code == 303
    s = db()
    s.execute(select(User).where(User.username == "saha")).scalar_one().password_hash = hash_password("Eski1234")
    s.commit()
    s.close()
