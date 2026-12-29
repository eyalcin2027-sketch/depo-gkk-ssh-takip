"""Yalnızca kendi işlerini gören SSH personeli, Başlat / Duruş / Bitir ve Fieldco personelinin eklenmesi."""
import csv
import importlib
import io
import pkgutil
import re
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from tests.test_senaryolar import O, TMP, Web, db, one, q
from tests.test_servis import accept, add, d, order
from app import routes
from app.models import AuditLog, Customer, SshReceipt, StoredFile, User, UserPermission, utcnow
from app.models_servis import Labor, Machine, OrderStaff, ServiceDef, ServiceLine, ServiceOrder, WorkSession
from app.db import SessionLocal
from app.files import store_bytes
from app.permissions import PAGES
from app.security import hash_password

S = {}
PW = "SahaParola12"


@pytest.fixture(scope="module")
def w():
    w = Web()
    w.login("yonetici", "Yonetici123!")
    for name in ("Benim Müşterim", "Gizli Müşteri"):
        w.post("/tanimlar/musteriler/yeni", data={"form_token": w.token("/tanimlar/musteriler/yeni"), "name": name})
    for key, name in (("a", "Ali Usta"), ("b", "Berk Usta")):
        S[key] = new_user(w, key, name, own_jobs_only="1")
    S["mine"], S["other"] = new_order(w, "BENIM-1", "Benim Müşterim", S["a"]), new_order(w, "GIZLI-1", "Gizli Müşteri", S["b"])
    S["free"] = new_order(w, "GIZLI-2", "Gizli Müşteri", "")
    for k in ("mine", "other"):
        S[f"f_{k}"] = file(w, S[k])
    return w


def new_user(w, login, name, perms=("goruntule", "belge"), **extra):
    url = "/kullanicilar/yeni"
    w.post(url, data={"form_token": w.token(url), "full_name": name, "username": f"saha.{login}", "password": PW, "can_login": "1", "is_ssh_staff": "1",
                      **{f"perm__srv.servis__{p}": "1" for p in perms}, **extra})
    return one(User, User.username == f"saha.{login}").id


def new_order(w, serial, customer, staff):
    if not q(Machine, Machine.serial_no == serial):
        add(w, "musteri-urunleri", serial_no=serial, customer_id=one(Customer, Customer.name == customer).id, model="Akü")
    mid = one(Machine, Machine.serial_no == serial).id
    url = "/ssh/servis/yeni"
    w.post(url, data={"form_token": w.token(f"{url}?urun={mid}"), "urun": mid, "type_id": d("servis_turu", "Montaj"), "complaint": f"{serial} arızası", "staff_id": staff})
    return q(ServiceOrder, ServiceOrder.machine_id == mid)[-1].id


def file(web, oid):
    fid = web.upload("servis_dosya", "foto.jpg", O.jpg_bytes()).json()["id"]
    web.post(f"/ssh/servis/{oid}/dosya", data={"hemen": "1", "servis_dosya": fid})
    assert one(StoredFile, StoredFile.id == fid).entity_id == oid
    return fid


def user(login):
    u = Web()
    u.login(f"saha.{login}", PW)
    return u


def work(web, oid, what, **data):
    return web.post(f"/ssh/servis/{oid}/calisma", data={"form_token": f"{what}-{utcnow()}", "eylem": what, **data})


def status(oid):
    return one(ServiceDef, ServiceDef.id == order(oid).status_id).name


def test_yalniz_kendi_isleri_her_yerde(w):
    u = user("a")
    r = u.c.get("/")
    assert "Bana Atanan İşler" in r.text and "BENIM-1" in r.text
    for x in ("", "acik", "kapali", "tumu", "bekleyen", "uydurma"):
        for extra in ("", "&q=GIZLI", f"&personel={S['b']}"):
            body = u.c.get(f"/ssh/servis?gorunum={x}{extra}").text.split("<tbody>")[1]
            assert "GIZLI" not in body and "Gizli M" not in body
    for i in range(12):
        assert "GIZLI" not in u.c.get(f"/ssh/servis?gorunum=tumu&degerler={i}").text and "Gizli" not in u.c.get(f"/ssh/servis?gorunum=tumu&degerler={i}").text
    for oid in (S["other"], S["free"]):
        for page in ("", "/form", "/form.pdf", "/imza"):
            assert u.c.get(f"/ssh/servis/{oid}{page}").status_code == 403, page
        for act in ("calisma", "kaydet", "durum", "satir", "satir/1/kaldir", "dosya", "imza", "kontrol", "form/kosullar", "hazir", "kapat", "ac"):
            assert u.post(f"/ssh/servis/{oid}/{act}").status_code == 403, act
    assert u.c.get(f"/dosya/{S['f_other']}").status_code == 403 and u.c.get(f"/dosya/{S['f_mine']}").status_code == 200
    for page in ("", "/form", "/form.pdf", "/imza"):
        assert u.c.get(f"/ssh/servis/{S['mine']}{page}").status_code == 200, page
    # düzenleme yetkisi olmayan personel kendi işinin durumunu da listeden değiştiremez
    assert "status-pick" not in u.c.get("/ssh/servis").text and u.post(f"/ssh/servis/{S['mine']}/durum").status_code == 403


def test_baska_hicbir_sayfa_acilmaz(w):
    """Bütün yetkiler işaretli olsa bile; yeni eklenen sayfa da burada kendiliğinden denenir."""
    s = db()
    s.add_all([UserPermission(user_id=S["a"], page_key=k, action=x) for k, p in PAGES.items() for x in p.actions
               if (k, x) not in (("srv.servis", "goruntule"), ("srv.servis", "belge"))])
    s.commit()
    s.close()
    u, n = user("a"), 0
    modules = [importlib.import_module(f"app.routes.{m.name}") for m in pkgutil.iter_modules(routes.__path__)]
    names = {r.path for m in modules if hasattr(m, "router") for r in m.router.routes if "GET" in r.methods}
    for path in sorted(names):
        url = re.sub(r"\{[^}]+\}", str(S["other"]), path)
        r = u.c.get(url)
        text = r.text if "text" in r.headers.get("content-type", "") or "json" in r.headers.get("content-type", "") else ""
        assert "GIZLI" not in text and "Gizli Müşteri" not in text and "Berk" not in text, url
        if r.status_code == 200:
            n += 1
            assert str(r.url).removeprefix("http://testserver").split("?")[0] in ("/ssh/servis", "/parola", "/ssh/imzalar", "/api/urunler"), url
    assert n >= 3 and len(names) > 60
    x = u.c.get("/ssh/servis?gorunum=tumu&excel=1")
    text = str(list(load_workbook(io.BytesIO(x.content)).active.values))
    assert "BENIM-1" in text and "GIZLI" not in text
    # düzenleme yetkisi verilse bile işi başkasına devredemez, başkasının adını görmez
    o = order(S["mine"])
    for tab in ("detay", "randevu"):
        assert "Berk" not in u.c.get(f"/ssh/servis/{o.id}?sekme={tab}").text
        u.post(f"/ssh/servis/{o.id}/kaydet", data={"sekme": tab, "version": order(o.id).version, "status_id": o.status_id, "type_id": o.type_id, "staff_id": S["b"]})
        assert order(o.id).staff_id == S["a"]
    assert "Berk" not in u.c.get(f"/ssh/servis/{o.id}?sekme=maliyet").text
    s = db()
    for p in s.query(UserPermission).filter(UserPermission.user_id == S["a"]):
        if (p.page_key, p.action) not in (("srv.servis", "goruntule"), ("srv.servis", "belge")):
            s.delete(p)
    s.commit()
    s.close()


def test_depo_kabulu_ve_fotograflari(w):
    for serial, key in (("BENIM-1", "mine"), ("GIZLI-1", "other")):
        accept(w, serial, one(Customer, Customer.name == ("Benim Müşterim" if key == "mine" else "Gizli Müşteri")).id)
        rid = q(SshReceipt)[-1].id
        w.post(f"/ssh/servis/kabul/{rid}/bagla", data={"is_emri": S[key]})
        S[f"r_{key}"] = rid
    accept(w, "BOSTA-1", one(Customer, Customer.name == "Gizli Müşteri").id)
    loose = q(SshReceipt)[-1].id
    u = user("a")
    pic = lambda rid: q(StoredFile, StoredFile.entity_type == "ssh_receipt", StoredFile.entity_id == rid)[0].id
    assert u.c.get(f"/ssh/kayit/{S['r_mine']}").status_code == 200 and u.c.get(f"/dosya/{pic(S['r_mine'])}").status_code == 200
    for rid in (S["r_other"], loose):
        assert u.c.get(f"/ssh/kayit/{rid}").status_code == 403 and u.c.get(f"/dosya/{pic(rid)}").status_code == 403


def test_atama_degisince_erisim_aninda_degisir(w):
    oid = new_order(w, "DEVIR-1", "Benim Müşterim", S["a"])
    a, b = user("a"), user("b")
    work(a, oid, "baslat")
    assert b.c.get(f"/ssh/servis/{oid}").status_code == 403
    w.post("/ssh/atama", data={"personel": S["b"], "is": oid})
    assert a.c.get(f"/ssh/servis/{oid}").status_code == 403 and b.c.get(f"/ssh/servis/{oid}").status_code == 200
    x = one(WorkSession, WorkSession.order_id == oid)
    assert x.end_at and x.reason == "Personel değişti" and x.staff_id == S["a"]


def test_baslat_durus_bitir(w):
    oid = new_order(w, "SAHA-1", "Benim Müşterim", S["a"])
    a, url = user("a"), f"/ssh/servis/{oid}"
    page = a.c.get(url).text
    assert "▶ Başlat" in page and "⏸" not in page and "✔ Bitir" not in page
    work(a, oid, "bitir", done_text="x")
    assert not order(oid).done_text and not q(WorkSession, WorkSession.order_id == oid)
    assert "yalnızca başlatılmış" in work(a, oid, "durus", neden=d("durus_nedeni", "Mola")).text
    assert "İş başlatıldı" in work(a, oid, "baslat").text and status(oid) == "İş Başlangıcı" and order(oid).visit_start
    assert "zaten başlatılmış" in work(a, oid, "baslat").text
    assert "Duruş nedeni seçilmelidir" in work(a, oid, "durus").text
    s = db()  # 90 dakika önce başlamış gibi
    x = s.query(WorkSession).filter_by(order_id=oid).one()
    x.start_at -= timedelta(minutes=90)
    s.commit()
    s.close()
    page = work(a, oid, "durus", neden=d("durus_nedeni", "Parça bekleniyor"), aciklama="BMS yok").text
    assert "Duruşta: Parça bekleniyor" in page and "1 saat 30 dk" in page and "Devam et" in page and status(oid) == "İş Beklemede"
    assert "Duruşta: Parça bekleniyor" in a.c.get("/ssh/servis").text
    work(a, oid, "baslat")
    assert "SAHA-1" not in w.c.get("/ssh/ekip").text and "SRV-" in w.c.get("/ssh/ekip").text
    # Bitir: yapılanlar ve personelin eklediği en az bir dosya zorunlu (Emine kararı); ofisin dosyası sayılmaz
    assert "Yapılanlar alanını" in work(a, oid, "bitir").text
    file(w, oid)
    assert "en az bir fotoğraf" in work(a, oid, "bitir", done_text="Hücre değişti").text
    assert not order(oid).done_text and q(WorkSession, WorkSession.order_id == oid)[-1].end_at is None
    fid = a.upload("servis_dosya", "son.jpg", O.jpg_bytes()).json()["id"]
    assert "İş bitirildi" in work(a, oid, "bitir", done_text="Hücre değişti", servis_dosya=fid).text
    o = order(oid)
    assert o.done_text == "Hücre değişti" and o.closed_at is None and status(oid) == "Dış Saha Görevi Tamamlandı"
    assert "1 saat 30 dk" in a.c.get(f"{url}/form").text
    # yeniden başlatılan iş yeni dosya ister; ofis kapatınca düğmeler kalkar
    work(a, oid, "baslat")
    assert "en az bir fotoğraf" in work(a, oid, "bitir", done_text="Tekrar").text
    file(a, oid)
    assert "İş bitirildi" in work(a, oid, "bitir", done_text="Tekrar").text
    assert a.post(f"{url}/kapat").status_code == 403
    work(w, oid, "baslat")
    w.post(f"{url}/kapat", data={"version": order(oid).version})
    assert order(oid).closed_at and q(WorkSession, WorkSession.order_id == oid)[-1].reason == "İş emri kapandı"
    assert "Başlat</button>" not in a.c.get(url).text and "Kapalı iş emri" in work(a, oid, "baslat").text
    assert len(q(AuditLog, AuditLog.action_type == "SERVIS_BITIR", AuditLog.entity_id == oid)) == 2


def test_fabrikadaki_ve_fabrikaya_gidecek_is(w):
    a = user("a")
    work(a, S["mine"], "baslat")
    assert status(S["mine"]) == "İşlemde / Tamir Aşamasında" and order(S["mine"]).visit_start is None
    file(a, S["mine"])
    work(a, S["mine"], "bitir", done_text="Onarıldı")
    assert status(S["mine"]) == "Tamir Tamamlandı"
    oid = new_order(w, "GIDECEK-1", "Benim Müşterim", S["a"])
    o = order(oid)
    w.post(f"/ssh/servis/{oid}/kaydet", data={"sekme": "detay", "version": o.version, "status_id": d("servis_durumu", "Fabrikaya Gönderilecek"),
                                              "type_id": o.type_id, "staff_id": S["a"]})
    work(a, oid, "baslat")
    file(a, oid)
    work(a, oid, "bitir", done_text="Fabrikaya gidecek")
    assert status(oid) == "Fabrikaya Gönderilecek" and "GIDECEK-1" in w.c.get("/gelen/ssh/bekleyen").text


def test_eski_personelin_gorunumu_degismez(w):
    new_user(w, "ofis", "Ofis Görevlisi")
    text = user("ofis").c.get("/ssh/servis?gorunum=tumu").text
    assert "GIZLI-1" in text and "BENIM-1" in text


def _tool(*args):
    root = Path(__file__).resolve().parent.parent
    return subprocess.run([sys.executable, "scripts/ssh_personel_ekle.py", *map(str, args)], cwd=root, capture_output=True, text=True, encoding="utf-8")


def test_fieldco_personeli_eklenir(w, tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Servis no", "Kayıt tarihi", "Müşteri", "Seri no", "Model", "Personel", "Bitiş tarihi"])
    names = ["Şükrü Işık", "ŞÜKRÜ IŞIK", "Sukru Isik", "Cem Deniz", "Örnek Elektrik Ltd.", "Ali Usta", "", "Cem Deniz"]
    for i, n in enumerate(names, 1):
        ws.append([str(5000 + i), "01.09.2026", "Benim Müşterim", f"FC-{i}", "Akü", n, "" if i == 4 else "02.09.2026"])
    buf = io.BytesIO()
    wb.save(buf)
    r = w.post("/ssh/aktar", data={"tur": "servisler"}, files={"dosya": ("servis.xlsx", buf.getvalue())})
    url = str(r.url).removeprefix("http://testserver")
    cols = {"col_ext_no": 0, "col_opened": 1, "col_customer": 2, "col_serial_no": 3, "col_model": 4, "col_staff": 5, "col_closed": 6}
    w.post(url, data={"form_token": w.token(url), "eylem": "aktar", **cols})
    assert len(q(ServiceOrder, ServiceOrder.ext_no.like("500%"))) == 8
    before, csv_path = len(q(User)), tmp_path / "personel.csv"
    r = _tool("--liste", csv_path)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "4 ad, 6 servis bağı (1 açık;" in r.stdout and "kişi olmayabilir" in r.stdout and "benzer: Şükrü Işık" in r.stdout
    assert len(q(User)) == before and not q(ServiceOrder, ServiceOrder.ext_no == "5001")[0].staff_id
    assert _tool("--liste", csv_path).returncode != 0  # düzeltilmiş listenin üzerine yazmaz
    rows = list(csv.reader(csv_path.open(encoding="utf-8-sig"), delimiter=";"))
    for x in rows:
        x[3] = {"Sukru Isik": "Şükrü Işık", "Örnek Elektrik Ltd.": ""}.get(x[0], x[3])
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, delimiter=";").writerows(rows[:-1])
    assert "Onaylı listede olmayan" in _tool("--liste", csv_path, "--kaydet").stderr and len(q(User)) == before
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, delimiter=";").writerows(rows)
    r = _tool("--liste", csv_path, "--kaydet")
    assert r.returncode == 0, r.stderr
    assert "Eklenen kullanıcı: 2" in r.stdout and "Atlanan: Örnek Elektrik Ltd." in r.stdout
    u = one(User, User.full_name == "Şükrü Işık")
    assert u.username == "sukru.isik" and u.is_ssh_staff and u.own_jobs_only and u.must_change_pw and u.can_login
    assert {x.ext_no for x in q(ServiceOrder, ServiceOrder.staff_id == u.id)} == {"5001", "5002", "5003"}
    out = next(Path(TMP).rglob("ssh_personel_ilk_parolalar_*.xlsx"))
    pw = {r[1]: r[2] for r in load_workbook(out).active.iter_rows(min_row=2, values_only=True)}
    assert not any(p in r.stdout for p in pw.values())
    # ilk girişte parola değiştirilmeden hiçbir sayfa açılmaz
    p = Web()
    p.login("sukru.isik", pw["sukru.isik"])
    for page in ("/", "/ssh/servis"):
        assert str(p.c.get(page).url).endswith("/parola")
    assert "farklı olmalıdır" in p.post("/parola", data={"eski": pw["sukru.isik"], "yeni": pw["sukru.isik"], "yeni2": pw["sukru.isik"]}).text
    p.post("/parola", data={"eski": pw["sukru.isik"], "yeni": "YeniParolam-2026", "yeni2": "YeniParolam-2026"})
    page = p.c.get("/ssh/servis?gorunum=kapali").text
    assert "FC-1" in page and "FC-4" not in page and "GIZLI" not in page
    assert "Eklenen kullanıcı: 0" in _tool("--liste", csv_path, "--kaydet").stdout  # yeniden çalıştırılabilir


def test_montaj_isciligi_kendiliginden_eklenir(w):
    add(w, "iscilikler", name="Montaj işçiliği", price="1.250,50", currency="TRY", auto_montaj="Evet")
    add(w, "iscilikler", name="Onarım işçiliği", price="900", currency="TRY")
    add(w, "iscilikler", name="Fiyatsız montaj", auto_montaj="Evet")
    lines = lambda oid: [(x.text, x.amount, x.currency, x.charge) for x in q(ServiceLine, ServiceLine.order_id == oid)]
    got = {x[0]: x for x in lines(new_order(w, "MONTAJ-1", "Benim Müşterim", ""))}  # new_order montaj türünde açar
    assert set(got) == {"Montaj işçiliği", "Fiyatsız montaj"} and str(got["Montaj işçiliği"][1]) == "1250.5000" and got["Montaj işçiliği"][2:] == ("TRY", "Ücretli")
    assert "Montaj işçiliği" in w.c.get(f"/ssh/servis/{q(ServiceOrder)[-1].id}?sekme=maliyet").text
    assert not lines(S["mine"]) and not lines(q(ServiceOrder, ServiceOrder.ext_no == "5001")[0].id)  # eski ve aktarılan işlere dokunmaz
    w.post("/ssh/t/iscilikler/" + str(one(Labor, Labor.name == "Fiyatsız montaj").id), data={"name": "Fiyatsız montaj", "is_active": "1"})
    mid = one(Machine, Machine.serial_no == "MONTAJ-1").id
    assert len(lines(new_order(w, "MONTAJ-1", "Benim Müşterim", ""))) == 1
    o = q(ServiceOrder, ServiceOrder.machine_id == mid)[-1]
    for x in q(ServiceOrder, ServiceOrder.machine_id == mid):
        w.post(f"/ssh/servis/{x.id}/kaydet", data={"sekme": "detay", "version": x.version, "status_id": x.status_id, "type_id": x.type_id, "done_text": "ok"})
        w.post(f"/ssh/servis/{x.id}/kapat", data={"version": order(x.id).version})
    url = "/ssh/servis/yeni"
    w.post(url, data={"form_token": w.token(f"{url}?urun={mid}"), "urun": mid, "type_id": d("servis_turu", "Arıza / Onarım"), "complaint": "arıza"})
    last = q(ServiceOrder, ServiceOrder.machine_id == mid)[-1]
    assert last.id > o.id and not lines(last.id)


# ------------------------------------------------------------------ bir işe birden çok personel (Emine, 29 Aralık)
@pytest.fixture(scope="module")
def team(w):
    S["c"] = new_user(w, "c", "Can Usta", own_jobs_only="1")
    oid = new_order(w, "ORTAK-1", "Benim Müşterim", [S["a"], S["b"]])
    return oid, user("a"), user("b"), user("c")


def names(oid):
    with SessionLocal() as s:
        return s.get(ServiceOrder, oid).staff_names


def save(w, oid, **data):
    o = order(oid)
    return w.post(f"/ssh/servis/{oid}/kaydet", data={"sekme": "detay", "version": o.version, "status_id": o.status_id, "type_id": o.type_id, **data})


def test_ortak_iste_herkes_birbirini_gorur(w, team):
    oid, a, b, c = team
    assert names(oid) == "Ali Usta, Berk Usta"
    fid = file(w, oid)
    for me, other in ((a, "Berk Usta"), (b, "Ali Usta")):
        text = me.c.get("/ssh/servis").text
        row = re.search(r"<tr[^>]*>(?:(?!</tr>).)*ORTAK-1.*?</tr>", text, re.S)[0]
        assert other in row
        page = me.c.get(f"/ssh/servis/{oid}").text
        assert "Bu işi birlikte yapıyorsunuz:</b> " + other in page
        assert me.c.get(f"/dosya/{fid}").status_code == 200
    assert c.c.get(f"/ssh/servis/{oid}").status_code == 403 and c.c.get(f"/dosya/{fid}").status_code == 403
    assert "ORTAK-1" not in c.c.get("/ssh/servis?gorunum=tumu").text


def test_ortak_is_ofis_sayfalarinda(w, team):
    oid = team[0]
    for k in ("a", "b"):
        assert "ORTAK-1" in w.c.get(f"/ssh/servis?gorunum=tumu&personel={S[k]}").text
        assert "ORTAK-1" in w.c.get("/ssh/servis", params={"gorunum": "tumu", "personel": S[k]}).text
    assert "ORTAK-1" not in w.c.get(f"/ssh/servis?gorunum=tumu&personel={S['c']}").text
    board = w.c.get("/ssh/atama").text
    assert board.count(f'name="is" value="{oid}"') == 2 and "Birlikte:</b> Ali Usta, Berk Usta" in board
    o = order(oid)
    w.post(f"/ssh/servis/{oid}/kaydet", data={"sekme": "randevu", "version": o.version, "appt_start": "2026-12-15T09:00", "appt_end": "2026-12-15T11:00",
                                              "staff_id_secimi": "1", "staff_id": [S["a"], S["b"]]})
    assert order(oid).appt_start and names(oid) == "Ali Usta, Berk Usta"
    for k in ("a", "b"):
        assert "Ali Usta, Berk Usta" in w.c.get(f"/ssh/ajanda?ay=2026-12&personel={S[k]}").text
    work(team[1], oid, "baslat")
    assert "Benim Müşterim · Berk Usta ile" in w.c.get("/ssh/ekip").text
    form = w.c.get(f"/ssh/servis/{oid}/form").text
    assert "Ad soyad: Ali Usta" in form and "Ad soyad: Berk Usta" in form
    assert w.c.get(f"/ssh/servis/{oid}/form.pdf").content[:4] == b"%PDF"
    assert "Ali Usta, Berk Usta" in w.c.get("/raporlar/servis_is_emri").text
    assert "Birlikte yapılan iş" in w.c.get("/raporlar/servis_personel").text


def test_atama_ekle_degistir_kaldir(w):
    oid = new_order(w, "ORTAK-2", "Benim Müşterim", "")
    w.post("/ssh/atama", data={"is": [oid, oid], "personel": [S["b"], S["a"]], "islem": "ata"})
    assert names(oid) == "Berk Usta, Ali Usta"
    w.post("/ssh/atama", data={"is": oid, "personel": S["c"], "islem": "ekle"})
    v = order(oid).version
    assert names(oid) == "Berk Usta, Ali Usta, Can Usta"
    assert "Önce personel seçin" in w.post("/ssh/atama", data={"is": oid, "islem": "ata"}).text
    save(w, oid, staff_id_secimi="1", staff_id=[S["a"], S["c"]])
    assert names(oid) == "Ali Usta, Can Usta" and order(oid).version > v
    v = order(oid).version
    save(w, oid, staff_id_secimi="1", staff_id=[S["a"]])  # yalnızca yanındaki kişi çıkınca da satır sürümü artar
    assert names(oid) == "Ali Usta" and order(oid).version > v
    save(w, oid)  # personel alanı olmayan istek atamaya dokunmaz
    assert names(oid) == "Ali Usta"
    save(w, oid, staff_id_secimi="1")
    assert names(oid) == "" and order(oid).staff_id is None
    w.post("/ssh/atama", data={"is": oid, "personel": [S["a"], S["b"]], "islem": "ata"})
    w.post("/ssh/atama", data={"is": oid, "islem": "kaldir"})
    assert names(oid) == "" and not q(OrderStaff, OrderStaff.order_id == oid)
    a = user("a")
    save(w, oid, staff_id=S["a"])
    save(a, oid, staff_id_secimi="1", staff_id=[S["a"], S["c"]])
    assert names(oid) == "Ali Usta"  # personel kendi işine kişi ekleyemez


def test_ortak_iste_calisma(w):
    oid = new_order(w, "ORTAK-3", "Benim Müşterim", [S["a"], S["b"]])
    a, b, url = user("a"), user("b"), f"/ssh/servis/{oid}"
    work(a, oid, "baslat")
    assert "▶ Başlat" in b.c.get(url).text and "⏸" not in b.c.get(url).text
    assert "İş başlatıldı" in work(b, oid, "baslat").text
    s = db()
    for x in s.query(WorkSession).filter_by(order_id=oid):
        x.start_at -= timedelta(minutes=60)
    s.commit()
    s.close()
    neden = d("durus_nedeni", "Mola")
    page = work(a, oid, "durus", neden=neden).text
    assert status(oid) == "İş Başlangıcı" and "Toplam 1 saat" in page  # Berk çalışıyor; birlikte geçen saat iki kez sayılmaz
    work(b, oid, "durus", neden=neden)
    assert status(oid) == "İş Beklemede"
    work(b, oid, "baslat")
    file(b, oid)
    assert "İş bitirildi" in work(a, oid, "bitir", done_text="Birlikte bitti").text  # duruştaki kişi, diğerinin fotoğrafıyla
    rows = q(WorkSession, WorkSession.order_id == oid)
    assert all(x.end_at for x in rows) and any(x.finished and x.finished_at for x in rows) and status(oid) == "Dış Saha Görevi Tamamlandı"
    assert "Yeniden başlat" in b.c.get(url).text and "✔ Bitir" not in b.c.get(url).text
    # yeniden başlatınca eski fotoğraf sayılmaz; işten çıkarılanın süresi durur, kalanınki sürer
    work(w, oid, "baslat")
    assert "en az bir fotoğraf" in work(a, oid, "bitir", done_text="x").text
    save(w, oid, staff_id_secimi="1", staff_id=[S["b"]])
    open_ = [x for x in q(WorkSession, WorkSession.order_id == oid) if x.end_at is None]
    assert [x.staff_id for x in open_] == [S["b"]] and a.c.get(url).status_code == 403


def test_imza_yalniz_is_arkadasina_acilir(w, team):
    _, a, b, c = team
    s = db()
    fid = store_bytes(s, O.jpg_bytes(), "imza.jpg", "personel_imza", S["a"], entity_type="user", entity_id=S["a"]).id
    s.commit()
    s.close()
    assert b.c.get(f"/dosya/{fid}").status_code == 200 and c.c.get(f"/dosya/{fid}").status_code == 403


def test_fieldco_iki_adli_servisler(w, tmp_path):
    """İki adlı servis ikisine de bağlanır; birim adı kişi sayılmaz; mevcut kullanıcı ve elle yapılmış atama değişmez."""
    new_user(w, "yusuf", "Yusuf Emre Çakmak", perms=("goruntule", "duzenle"))
    hashes = {u.id: (u.password_hash, u.own_jobs_only) for u in q(User)}
    perms = len(q(UserPermission))
    listed = ["Ali Usta, Berk Usta", "Ali Usta, Deniz Yeni", "SSH Marmara", "Yönetim Yönetim, Can Usta", "Yusuf Çakmak", "Ali Usta, Deniz Yeni", "SSH Merkez-2"]
    wb = Workbook()
    ws = wb.active
    ws.append(["Servis no", "Kayıt tarihi", "Müşteri", "Seri no", "Model", "Personel", "Bitiş tarihi"])
    for i, n in enumerate(listed, 1):
        ws.append([str(6000 + i), "01.09.2026", "Benim Müşterim", f"IKI-{i}", "Akü", n, ""])
    buf = io.BytesIO()
    wb.save(buf)
    r = w.post("/ssh/aktar", data={"tur": "servisler"}, files={"dosya": ("servis2.xlsx", buf.getvalue())})
    url = str(r.url).removeprefix("http://testserver")
    cols = {"col_ext_no": 0, "col_opened": 1, "col_customer": 2, "col_serial_no": 3, "col_model": 4, "col_staff": 5, "col_closed": 6}
    text = w.post(url, data={"form_token": w.token(url), "eylem": "aktar", **cols}).text
    assert "Deniz Yeni (2)" in text and "SSH Marmara (" not in text
    ids = [q(ServiceOrder, ServiceOrder.ext_no == str(6000 + i))[0].id for i in range(1, 8)]
    assert [names(i) for i in ids] == ["Ali Usta, Berk Usta", "Ali Usta", "", "Can Usta", "", "Ali Usta", ""]
    save(w, ids[5], staff_id_secimi="1", staff_id=[S["b"]])  # elle başka birine verildi
    path = tmp_path / "yeni.csv"
    out = _tool("--liste", path).stdout
    assert "sitedeki Yusuf Emre Çakmak sayıldı" in out and "birim adı, kişi değil" in out
    path.write_text("\n".join(x for x in path.read_text(encoding="utf-8-sig").splitlines()).replace("Ltd.;1;0;Örnek Elektrik Ltd.", "Ltd.;1;0;"), encoding="utf-8-sig")
    r = _tool("--liste", path, "--kaydet")
    assert "Eklenen kullanıcı: 1" in r.stdout, r.stdout + r.stderr
    assert [names(i) for i in ids] == ["Ali Usta, Berk Usta", "Ali Usta, Deniz Yeni", "", "Can Usta", "Yusuf Emre Çakmak", "Berk Usta", ""]
    now = {u.id: (u.password_hash, u.own_jobs_only) for u in q(User)}
    assert {k: now[k] for k in hashes} == hashes and len(q(UserPermission)) == perms + 2
    assert "Eklenen kullanıcı: 0" in _tool("--liste", path, "--kaydet").stdout


def test_ilk_parolayla_giris_ve_yeni_parola(w):
    """Canlıda ilk parolasıyla açılmış kullanıcılar, 12 karakter kuralıyla http adresinde parolasını belirleyebilir."""
    s = db()
    s.add(User(username="ilk.giris", full_name="İlk Giriş", password_hash=hash_password("abcd-efgh-2345"), can_login=True, is_ssh_staff=True,
               own_jobs_only=True, must_change_pw=True))
    s.flush()
    s.add(UserPermission(user_id=s.query(User).filter_by(username="ilk.giris").one().id, page_key="srv.servis", action="goruntule"))
    s.commit()
    s.close()
    p = Web()
    r = p.c.post("/giris", data={"kullanici": "ilk.giris", "parola": "abcd-efgh-2345"}, follow_redirects=False)
    assert r.status_code == 303 and "secure" not in r.headers["set-cookie"].lower()  # http'te çerez tarayıcıdan geri gelir
    p.refresh()
    assert str(p.c.get("/ssh/servis").url).endswith("/parola") and "En az 12 karakter" in p.c.get("/parola").text
    data = {"eski": "abcd-efgh-2345", "yeni": "Kisa12345", "yeni2": "Kisa12345"}
    assert "en az 12 karakter" in p.post("/parola", data=data).text and one(User, User.username == "ilk.giris").must_change_pw
    p.post("/parola", data={**data, "yeni": "UzunParola12", "yeni2": "UzunParola12"})
    assert not one(User, User.username == "ilk.giris").must_change_pw and not str(p.c.get("/ssh/imzalar").url).endswith(("/parola", "/giris"))
    p = Web()
    p.login("ilk.giris", "UzunParola12")
