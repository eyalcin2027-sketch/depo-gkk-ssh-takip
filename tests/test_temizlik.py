"""SSH verilerini temizleme ve yeniden aktarım sonrası bağlama."""
from datetime import date, datetime

from sqlalchemy import func, select

from tests.test_senaryolar import O, q  # ortam değişkenlerini de ayarlar
from app import config
from app.db import SessionLocal
from app.models import Attachment, AuditLog, Customer, Product, SshReceipt, StoredFile, User, UserPermission
from app.models_servis import CustomerLocation, Machine, OrderStaff, ServiceDef, ServiceHistory, ServiceLine, ServiceOrder, StaffSignature, StockMove, WorkSession
from app.files import full_path, store_bytes
from app.security import audit
from app.services.ssh_temizlik import clean, relink


def n(M):
    with SessionLocal() as s:
        return s.execute(select(func.count()).select_from(M)).scalar()


def test_temizle_ve_yeniden_bagla():
    now = datetime(2026, 12, 1)
    with SessionLocal() as s:
        u = User(username="temizlik", full_name="Temizlik", password_hash="x", is_admin=True)
        depo, yalniz = Customer(name="Depoda Kaydı Olan"), Customer(name="Yalnız Serviste")
        p = Product(stock_code="TMZ-1", name="Parça", name_key="parca")
        st, ty = ServiceDef(kind="servis_durumu", name="T1"), ServiceDef(kind="servis_turu", name="T2")
        s.add_all([u, depo, yalniz, p, st, ty])
        s.flush()
        uid = u.id
        orders = []
        for i, (c, no) in enumerate(((depo, "501"), (yalniz, "502"), (yalniz, ""))):
            loc = CustomerLocation(customer_id=c.id, name=f"L{i}")
            s.add(loc)
            s.flush()
            m = Machine(serial_no=f"TMZ-S{i}", customer_id=c.id, location_id=loc.id, model="M")
            s.add(m)
            s.flush()
            o = ServiceOrder(ext_no=no, machine_id=m.id, customer_id=c.id, location_id=loc.id, status_id=st.id, type_id=ty.id, created_by=uid)
            s.add(o)
            s.flush()
            orders.append(o.id)
        line = ServiceLine(order_id=orders[0], kind="PARCA", text="x", created_by=uid)
        r = SshReceipt(customer_id=depo.id, product_code="M", product_name="M", serial_no="TMZ-S0", arrival_date=date(2026, 12, 1), sender="x",
                       arrival_method="Kargo", received_by=uid, serial_verified_by=uid, serial_verified_at=now, order_id=orders[0])
        saha = User(username="tmz.saha", full_name="Saha Personeli", password_hash="x", is_ssh_staff=True, own_jobs_only=True)
        s.add(saha)
        s.flush()
        s.add(OrderStaff(order_id=orders[0], user_id=saha.id))
        s.add_all([UserPermission(user_id=saha.id, page_key="srv.servis", action="goruntule"),
                   WorkSession(order_id=orders[0], staff_id=saha.id, start_at=now, end_at=now, finished=True, started_by=saha.id),
                   WorkSession(order_id=orders[1], staff_id=saha.id, start_at=now, started_by=saha.id)])  # hâlâ süren iş
        s.add_all([line, r, ServiceHistory(order_id=orders[0], at=now, status="A")])
        s.flush()
        s.add(StockMove(kind="GIRIS", product_id=p.id, qty=5, to_key="D:1", move_date=date(2026, 12, 1), created_by=uid, line_id=line.id))
        f = store_bytes(s, O.jpg_bytes(), "501_a.jpg", "servis_dosya", uid, entity_type="srv_order", entity_id=orders[0])
        sign = store_bytes(s, O.jpg_bytes(), "imza.jpg", "personel_imza", uid, entity_type="user", entity_id=uid)
        s.add_all([Attachment(entity_type="srv_order", entity_id=orders[0], file_id=f.id), StaffSignature(user_id=uid, file_id=sign.id)])
        audit(s, u, "SERVIS_IS_EMRI", "srv_order", orders[2], "SRV")
        s.commit()
        rid, path = r.id, full_path(f)

    tables = (ServiceOrder, ServiceLine, ServiceHistory, StoredFile, Customer, Machine, StockMove, AuditLog, WorkSession, User, UserPermission, StaffSignature)
    before = [n(t) for t in tables]
    count, cut, manual, _, _ = clean(SessionLocal, uid, ["urunler", "musteriler", "stok"])
    assert [n(t) for t in tables] == before and path.exists()  # kaydet denmeden değişmez
    assert count["srv_orders"] == before[0] and count["srv_work_sessions"] == 2 and cut["ssh_receipts"] >= 1 and any("TMZ-S2" in x for x in manual["Sitede açılmış iş emri"])

    folder = clean(SessionLocal, uid, ["urunler", "musteriler"], save=True, stamp="test")[-1]
    assert n(ServiceOrder) == n(ServiceLine) == n(ServiceHistory) == n(WorkSession) == n(OrderStaff) == 0
    assert (n(User), n(UserPermission)) == (before[9], before[10])  # personel kullanıcıları ve yetkileri durur
    assert not path.exists() and (folder / "dosyalar" / path.relative_to(config.UPLOAD_DIR)).exists() and (folder / "uygulama.db").exists()
    assert n(StaffSignature) == before[-1] and n(StockMove) == before[6]  # stok seçilmedi, imza hiç silinmez
    names = {c.name for c in q(Customer)}
    assert "Depoda Kaydı Olan" in names and "Yalnız Serviste" not in names
    with SessionLocal() as s:
        assert s.get(SshReceipt, rid).order_id is None
        c = s.execute(select(Customer).where(Customer.name == "Depoda Kaydı Olan")).scalar_one()
        m = Machine(serial_no="TMZ-S0", customer_id=c.id, model="M")
        s.add(m)
        s.flush()
        new = [ServiceOrder(ext_no=x, machine_id=m.id, customer_id=c.id, created_by=uid, status_id=s.execute(select(ServiceDef.id).where(ServiceDef.name == "T1")).scalar(),
                            type_id=s.execute(select(ServiceDef.id).where(ServiceDef.name == "T2")).scalar()) for x in ("501", "502")]
        s.add_all(new)
        s.commit()
        ids = [o.id for o in new]
    assert min(ids) > orders[2] and len(set(ids)) == 2  # eski işin numarası, dolayısıyla işlem geçmişi yeni işe geçmez
    assert relink(SessionLocal, uid, folder / "kabul_baglari.json", save=True) == (1, [])
    with SessionLocal() as s:
        assert s.get(SshReceipt, rid).order_id == ids[0]
    assert relink(SessionLocal, uid, folder / "kabul_baglari.json", save=True)[0] == 0
