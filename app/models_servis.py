"""Faz 2 – SSH teknik servis tabloları (iş emri, planlama ve tanımlar).

Yalnızca yeni tablolar eklenir; Faz 1 tablolarına yabancı anahtarla bağlanır. Kayıtlar silinmez, pasife alınır.
"""
from datetime import datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, delete, event, func, or_, select
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.orm.attributes import flag_modified

from .db import Base
from .models import MONEY, QTY, AuditLog, TimestampMixin
from .utils import Names


class ActiveMixin(TimestampMixin):
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(Text, default="")


class ServiceDef(ActiveMixin, Base):
    """Basit seçim listeleri (servis durumu, servis türü, marka, cihaz, departman ...)."""
    __tablename__ = "srv_defs"
    __table_args__ = (UniqueConstraint("kind", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    color: Mapped[str] = mapped_column(String(10), default="gray")
    sort: Mapped[int] = mapped_column(Integer, default=100)


class CustomerLocation(ActiveMixin, Base):
    __tablename__ = "customer_locations"
    __table_args__ = (UniqueConstraint("customer_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    branch_code: Mapped[str] = mapped_column(String(50), default="")
    contact_first: Mapped[str] = mapped_column(String(100), default="")
    contact_last: Mapped[str] = mapped_column(String(100), default="")
    mobile: Mapped[str] = mapped_column(String(50), default="")
    phone: Mapped[str] = mapped_column(String(50), default="")
    extension: Mapped[str] = mapped_column(String(20), default="", server_default="")  # dahili hat
    email: Mapped[str] = mapped_column(String(200), default="", server_default="")
    city: Mapped[str] = mapped_column(String(60), default="")
    district: Mapped[str] = mapped_column(String(80), default="")
    neighborhood: Mapped[str] = mapped_column(String(120), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    gps: Mapped[str] = mapped_column(String(100), default="")
    location_type_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    location_type = relationship("ServiceDef")
    customer = relationship("Customer")


class ServiceRegion(ActiveMixin, Base):
    """Servis veren bölge/merkez (ör. fabrika, müşteri lokasyonu, dış servis)."""
    __tablename__ = "srv_regions"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    company: Mapped[str] = mapped_column(String(300), default="")
    contact: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(50), default="")
    city: Mapped[str] = mapped_column(String(60), default="")
    district: Mapped[str] = mapped_column(String(80), default="")
    address: Mapped[str] = mapped_column(Text, default="")


class Labor(ActiveMixin, Base):
    __tablename__ = "srv_labors"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), default="")
    group_code: Mapped[str] = mapped_column(String(50), default="", server_default="")
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    price: Mapped[object | None] = mapped_column(MONEY)  # saat ücreti
    extra_price: Mapped[object | None] = mapped_column(MONEY)  # artan saat
    vat: Mapped[object | None] = mapped_column(MONEY)  # KDV %
    cost_price: Mapped[object | None] = mapped_column(MONEY)
    auto_montaj: Mapped[str] = mapped_column(String(10), default="", server_default="")  # "Evet": yeni montaj iş emrine kendiliğinden eklenir
    currency: Mapped[str] = mapped_column(String(10), default="")


class Vehicle(ActiveMixin, Base):
    __tablename__ = "srv_vehicles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    plate: Mapped[str] = mapped_column(String(30), default="")
    price: Mapped[object | None] = mapped_column(MONEY)  # km başı ücret
    currency: Mapped[str] = mapped_column(String(10), default="")
    km: Mapped[object | None] = mapped_column(QTY)


class Fault(ActiveMixin, Base):
    __tablename__ = "srv_faults"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    type_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    type = relationship("ServiceDef", foreign_keys=[type_id])
    brand = relationship("ServiceDef", foreign_keys=[brand_id])
    device = relationship("ServiceDef", foreign_keys=[device_id])


class Accessory(ActiveMixin, Base):
    __tablename__ = "srv_accessories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    brand = relationship("ServiceDef", foreign_keys=[brand_id])
    device = relationship("ServiceDef", foreign_keys=[device_id])


class News(ActiveMixin, Base):
    __tablename__ = "srv_news"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    publish_date: Mapped[object] = mapped_column(Date, nullable=False)
    end_date: Mapped[object | None] = mapped_column(Date)


class Machine(ActiveMixin, Base):
    """Müşterideki seri numaralı ürün (iş emirleri bu ürüne açılır)."""
    __tablename__ = "srv_machines"
    id: Mapped[int] = mapped_column(primary_key=True)
    serial_no: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), nullable=False, index=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("customer_locations.id"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    stock_code: Mapped[str] = mapped_column(String(100), default="")
    serial_no2: Mapped[str] = mapped_column(String(150), default="", server_default="")
    warranty_start: Mapped[object | None] = mapped_column(Date)  # hücre garantisi
    warranty_end: Mapped[object | None] = mapped_column(Date)
    elec_warranty_start: Mapped[object | None] = mapped_column(Date)  # elektronik garantisi
    elec_warranty_end: Mapped[object | None] = mapped_column(Date)
    customer = relationship("Customer")
    location = relationship("CustomerLocation")
    device = relationship("ServiceDef", foreign_keys=[device_id])
    brand = relationship("ServiceDef", foreign_keys=[brand_id])


class ServiceOrder(TimestampMixin, Base):
    """İş emri / servis kaydı. closed_at doluysa kapalıdır."""
    __tablename__ = "srv_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    ext_no: Mapped[str] = mapped_column(String(50), default="", server_default="")  # aktarılan kaydın Fieldco servis no'su
    machine_id: Mapped[int] = mapped_column(ForeignKey("srv_machines.id"), nullable=False, index=True)
    # Müşteri ve konum iş emri anındaki haliyle saklanır (ürün sonra el değiştirebilir)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), nullable=False, index=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("customer_locations.id"))
    status_id: Mapped[int] = mapped_column(ForeignKey("srv_defs.id"), nullable=False, index=True)
    type_id: Mapped[int] = mapped_column(ForeignKey("srv_defs.id"), nullable=False)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    priority_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    region_id: Mapped[int | None] = mapped_column(ForeignKey("srv_regions.id"))
    staff_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    complaint: Mapped[str] = mapped_column(Text, default="")
    done_text: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    appt_start: Mapped[datetime | None] = mapped_column(DateTime)  # yerel saat
    appt_end: Mapped[datetime | None] = mapped_column(DateTime)
    visit_start: Mapped[datetime | None] = mapped_column(DateTime)  # müşteriye varış, yerel saat
    visit_end: Mapped[datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    machine = relationship("Machine")
    customer = relationship("Customer")
    location = relationship("CustomerLocation")
    status = relationship("ServiceDef", foreign_keys=[status_id])
    type = relationship("ServiceDef", foreign_keys=[type_id])
    request = relationship("ServiceDef", foreign_keys=[request_id])
    priority = relationship("ServiceDef", foreign_keys=[priority_id])
    region = relationship("ServiceRegion")
    staff = relationship("User", foreign_keys=[staff_id])
    helpers = relationship("User", secondary="srv_order_staff", order_by="OrderStaff.id", viewonly=True, lazy="selectin")  # staff dışındaki atananlar
    closer = relationship("User", foreign_keys=[closed_by])
    creator = relationship("User", foreign_keys=[created_by])
    lines = relationship("ServiceLine", order_by="ServiceLine.id")
    receipts = relationship("SshReceipt", back_populates="order", order_by="SshReceipt.id")
    __mapper_args__ = {"version_id_col": version}

    @property
    def team(self):
        """İşe birlikte atanan bütün personel. Yetkileri aynıdır; staff yalnızca ilk sıradakidir."""
        return ([self.staff] if self.staff else []) + [u for u in self.helpers if u.id != self.staff_id]

    @property
    def staff_names(self):
        return Names(u.full_name for u in self.team)


class OrderStaff(Base):
    """Birden çok personele atanan işte, srv_orders.staff_id dışındaki personel. Yalnızca set_staff yazar."""
    __tablename__ = "srv_order_staff"
    __table_args__ = (UniqueConstraint("order_id", "user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("srv_orders.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)


def assigned_to(user_id):
    """Sorgu koşulu: iş emri bu personele (tek başına veya birlikte) atanmış."""
    return or_(ServiceOrder.staff_id == user_id, ServiceOrder.id.in_(select(OrderStaff.order_id).where(OrderStaff.user_id == user_id)))


def unassigned():
    """Sorgu koşulu: iş emrine hiç personel atanmamış."""
    return ServiceOrder.staff_id.is_(None) & ServiceOrder.id.not_in(select(OrderStaff.order_id))


def set_staff(db, o, ids):
    """İşin personelini ids yapar (boşsa atama kalkar). Zaten atanmış olanların sırası korunur. o kaydedilmiş (flush) olmalıdır."""
    now = [u.id for u in o.team]
    ids = list(dict.fromkeys(ids))
    ids = [i for i in now if i in ids] + [i for i in ids if i not in now]
    if ids == now:
        return False
    if (ids[0] if ids else None) == o.staff_id:
        flag_modified(o, "staff_id")  # yalnızca diğer kişiler değişse de satır sürümü artsın (eş zamanlı değişiklik kontrolü)
    o.staff_id = ids[0] if ids else None
    db.execute(delete(OrderStaff).where(OrderStaff.order_id == o.id, OrderStaff.user_id.not_in(ids[1:])))
    have = set(db.execute(select(OrderStaff.user_id).where(OrderStaff.order_id == o.id)).scalars())
    db.add_all([OrderStaff(order_id=o.id, user_id=i) for i in ids[1:] if i not in have])
    db.flush()
    db.expire(o, ["staff", "helpers"])
    return True


class OrderTerms(TimestampMixin, Base):
    """İş emrinin servis formuna seçilen ticari koşullar. Metin bu forma özel değiştirilebilir, ana koşul listesi etkilenmez."""
    __tablename__ = "srv_order_terms"
    order_id: Mapped[int] = mapped_column(ForeignKey("srv_orders.id"), primary_key=True)
    items_json: Mapped[str] = mapped_column(Text, default="[]")  # [{"id": koşul no, "name": başlık, "note": metin}]


# İş listelerindeki arama kutusunun baktığı konum sütunları (sorguya outerjoin ile eklenir)
LOCATION_SEARCH = [CustomerLocation.name, CustomerLocation.city, CustomerLocation.district]


class OrderShare(TimestampMixin, Base):
    """Servis formundaki resim ve video bağlantılarının anahtarı. Anahtar değişince eski bağlantılar müşteride açılmaz."""
    __tablename__ = "srv_order_shares"
    order_id: Mapped[int] = mapped_column(ForeignKey("srv_orders.id"), primary_key=True)
    key: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)


class ServiceLine(ActiveMixin, Base):
    """İş emri alt kayıtları.

    kind: BILDIRILEN / TESPIT (arıza), AKSESUAR, CAGRI, PARCA / ISCILIK / DIS_SERVIS / YOL / DIGER (maliyet kalemi)
    """
    __tablename__ = "srv_order_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("srv_orders.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    text: Mapped[str] = mapped_column(Text, default="")
    stock_code: Mapped[str] = mapped_column(String(100), default="")
    qty: Mapped[object | None] = mapped_column(QTY)
    price: Mapped[object | None] = mapped_column(MONEY)
    discount: Mapped[object | None] = mapped_column(MONEY)  # yüzde
    amount: Mapped[object | None] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(10), default="")
    source_key: Mapped[str] = mapped_column(String(20), default="")  # parçanın düşüldüğü SSH stok yeri
    charge: Mapped[str] = mapped_column(String(20), default="")  # Ücretli / Garanti
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    creator = relationship("User")


@event.listens_for(ServiceOrder, "before_insert")
def _unique_number(_, conn, o):
    """SQLite, en sondaki kayıtlar silinince numaralarını yeniden kullanır; işlem geçmişi eski işe ait numara yeni işe verilmez."""
    if o.id is None and conn.dialect.name == "sqlite":
        used = [conn.execute(select(func.max(ServiceOrder.id))).scalar(), conn.info.get("srv_order_id"),
                conn.execute(select(func.max(AuditLog.entity_id)).where(AuditLog.entity_type == "srv_order")).scalar()]
        o.id = conn.info["srv_order_id"] = max(n or 0 for n in used) + 1


Index("ix_srv_line_order", ServiceLine.order_id, ServiceLine.kind)


class WorkSession(TimestampMixin, Base):
    """İş emrindeki çalışma: Başlat ile açılır, Duruş veya Bitir ile kapanır. Zamanlar UTC'dir."""
    __tablename__ = "srv_work_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("srv_orders.id"), nullable=False, index=True)
    staff_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished: Mapped[bool] = mapped_column(Boolean, default=False)  # Bitir ile kapandı (değilse duruş)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)  # Bitir'e basıldığı an (duruştayken bitirilirse end_at'ten sonradır)
    reason: Mapped[str] = mapped_column(String(200), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    started_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    staff = relationship("User", foreign_keys=[staff_id])


# Bir personelin aynı işte aynı anda tek çalışması sürer; birlikte yapılan işte herkesin kaydı ayrıdır
WORK_INDEX = Index("ux_srv_work_person", WorkSession.order_id, WorkSession.staff_id, unique=True, sqlite_where=WorkSession.end_at.is_(None), postgresql_where=WorkSession.end_at.is_(None))


class StaffSignature(TimestampMixin, Base):
    """SSH personelinin servis formuna kendiliğinden gelen imzası."""
    __tablename__ = "srv_staff_signatures"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"), nullable=False)


class ServiceHistory(Base):
    """Fieldco'dan aktarılan durum geçmişi. Yeni işlemler buraya değil denetim kaydına yazılır."""
    __tablename__ = "srv_order_history"
    __table_args__ = (UniqueConstraint("order_id", "at", "status", "user_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("srv_orders.id"), nullable=False, index=True)
    at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(200), nullable=False)
    user_name: Mapped[str] = mapped_column(String(200), default="")


# Periyodik bakım, mesai ve masraf ekranları 2026-12-25'te kaldırıldı; tablolar girilmiş kayıtlar silinmesin diye durur.
class Maintenance(ActiveMixin, Base):
    __tablename__ = "srv_maintenances"
    id: Mapped[int] = mapped_column(primary_key=True)
    planned_date: Mapped[object] = mapped_column(Date, nullable=False, index=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("srv_machines.id"), nullable=False)
    region_id: Mapped[int | None] = mapped_column(ForeignKey("srv_regions.id"))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("srv_orders.id"))
    machine = relationship("Machine")
    region = relationship("ServiceRegion")
    order = relationship("ServiceOrder")


class WorkLog(ActiveMixin, Base):
    """Personel mesai kaydı."""
    __tablename__ = "srv_worklogs"
    id: Mapped[int] = mapped_column(primary_key=True)
    staff_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    place: Mapped[str] = mapped_column(String(200), default="")
    work: Mapped[str] = mapped_column(String(300), nullable=False)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("srv_orders.id"))
    start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_at: Mapped[datetime | None] = mapped_column(DateTime)
    route: Mapped[str] = mapped_column(String(300), default="")
    staff = relationship("User")
    order = relationship("ServiceOrder")


class Expense(ActiveMixin, Base):
    __tablename__ = "srv_expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    expense_date: Mapped[object] = mapped_column(Date, nullable=False)
    staff_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    type_id: Mapped[int] = mapped_column(ForeignKey("srv_defs.id"), nullable=False)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("srv_orders.id"))
    amount: Mapped[object] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False)
    staff = relationship("User")
    type = relationship("ServiceDef")
    customer = relationship("Customer")
    order = relationship("ServiceOrder")


class StockMove(TimestampMixin, Base):
    """SSH parça stoğu hareketi (bkz. services/parca_stok.py). Silinmez; düzeltme ters hareketle yapılır."""
    __tablename__ = "srv_stock_moves"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False, index=True)
    qty: Mapped[object] = mapped_column(QTY, nullable=False)
    from_key: Mapped[str] = mapped_column(String(20), default="")
    to_key: Mapped[str] = mapped_column(String(20), default="")
    move_date: Mapped[object] = mapped_column(Date, nullable=False)
    line_id: Mapped[int | None] = mapped_column(ForeignKey("srv_order_lines.id"))
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    product = relationship("Product")
    line = relationship("ServiceLine")
    creator = relationship("User")


class PartRequest(TimestampMixin, Base):
    """SSH personelinin parça isteği. Onaylanan istek depoya düşer, malzeme gönderimi bu kayıttan yapılır."""
    __tablename__ = "srv_part_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    staff_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("srv_orders.id"), index=True)
    needed_on: Mapped[object | None] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default="")
    # BEKLIYOR → ONAYLANDI → KISMI → GONDERILDI; RET, IPTAL ve KAPATILDI (kalanı gönderilmeyecek) da son durumdur
    status: Mapped[str] = mapped_column(String(20), default="BEKLIYOR", index=True)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    staff = relationship("User", foreign_keys=[staff_id])
    decider = relationship("User", foreign_keys=[decided_by])
    creator = relationship("User", foreign_keys=[created_by])
    order = relationship("ServiceOrder")
    items = relationship("PartRequestItem", back_populates="request", order_by="PartRequestItem.id")
    shipments = relationship("MaterialShipment", back_populates="request", order_by="MaterialShipment.id")
    __mapper_args__ = {"version_id_col": version}


class PartRequestItem(Base):
    __tablename__ = "srv_part_request_items"
    __table_args__ = (UniqueConstraint("request_id", "product_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("srv_part_requests.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    unit: Mapped[str] = mapped_column(String(30), nullable=False)
    qty: Mapped[object] = mapped_column(QTY, nullable=False)
    approved_qty: Mapped[object | None] = mapped_column(QTY)
    shipped_qty: Mapped[object] = mapped_column(QTY, default=0, nullable=False)
    request = relationship("PartRequest", back_populates="items")
    product = relationship("Product")

    @property
    def remaining(self):
        return max((self.approved_qty or 0) - self.shipped_qty, 0)


class ServiceDocument(ActiveMixin, Base):
    """Servis dokümanı (kılavuz, form). Ürün çizimleri Teknik Doküman Yönetimi'ndedir."""
    __tablename__ = "srv_documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    type_id: Mapped[int] = mapped_column(ForeignKey("srv_defs.id"), nullable=False)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    type = relationship("ServiceDef", foreign_keys=[type_id])
    device = relationship("ServiceDef", foreign_keys=[device_id])
    file = relationship("StoredFile")


class PartDiagram(ActiveMixin, Base):
    """Patlak (parça şeması) tanımı."""
    __tablename__ = "srv_part_diagrams"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    model: Mapped[str] = mapped_column(String(200), default="")
    file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    device = relationship("ServiceDef", foreign_keys=[device_id])
    brand = relationship("ServiceDef", foreign_keys=[brand_id])
    file = relationship("StoredFile")


class ExchangeRate(ActiveMixin, Base):
    """Elle girilen döviz satış kuru (1 birim = kaç TRY)."""
    __tablename__ = "srv_rates"
    __table_args__ = (UniqueConstraint("currency", "rate_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    currency: Mapped[str] = mapped_column(String(10), nullable=False)
    rate_date: Mapped[object] = mapped_column(Date, nullable=False)
    rate: Mapped[object] = mapped_column(MONEY, nullable=False)


class ChecklistQuestion(ActiveMixin, Base):
    """Kontrol listesi sorusu; iş emrindeki ürünün kategorisine göre sorulur (kategori boşsa hepsinde)."""
    __tablename__ = "srv_questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    list_name: Mapped[str] = mapped_column(String(200), nullable=False)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    sort: Mapped[int] = mapped_column(Integer, default=100)
    answer_type: Mapped[str] = mapped_column(String(20), nullable=False)
    photo: Mapped[str] = mapped_column(String(10), default="")
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("srv_questions.id"))
    device = relationship("ServiceDef")
    parent = relationship("ChecklistQuestion", remote_side=[id])


class ChecklistAnswer(TimestampMixin, Base):
    __tablename__ = "srv_answers"
    __table_args__ = (UniqueConstraint("order_id", "question_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("srv_orders.id"), nullable=False)
    question_id: Mapped[int] = mapped_column(ForeignKey("srv_questions.id"), nullable=False)
    answer: Mapped[str] = mapped_column(Text, default="")
    file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    answered_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    question = relationship("ChecklistQuestion")
    user = relationship("User")


COST_KINDS = {"PARCA": "Parça", "ISCILIK": "İşçilik", "DIS_SERVIS": "Dış servis", "YOL": "Yol", "DIGER": "Diğer"}
FIELDCO_AMOUNT = "Fieldco'dan aktarılan tutar"  # aktarılan servisin tutarı bu açıklamalı maliyet kalemidir

NEW_STATUS = "Servis Kaydı Alındı"  # yeni açılan her işin kendiliğinden aldığı durum (Emine kararı, 2026-12-29)

# İlk kurulumda eklenen seçim listeleri (Fieldco'daki kullanımla aynı adlar); ekrandan değiştirilebilir.
SEED = {
    "servis_durumu": [(NEW_STATUS, "blue"), ("İş Beklemede", "blue"), ("Planlama Yapıldı", "yellow"), ("İş Başlangıcı", "blue"),
                      ("Fabrikaya Gönderilecek", "yellow"), ("Fabrikaya Alındı", "blue"),
                      ("İşlem Sırası Bekliyor / Beklemede", "yellow"), ("İşlemde / Tamir Aşamasında", "blue"),
                      ("Teklif Verilecek", "yellow"), ("Teklif Verildi", "yellow"), ("YEÇ Kontrol", "blue"),
                      ("Tamir Tamamlandı", "green"), ("Tamir Edilemiyor", "red"), ("SSH Son Kontrol", "blue"),
                      ("İrsaliye Hazırlama / Onay", "yellow"), ("Dış Saha Görevi Tamamlandı", "green"),
                      ("Müşteriye Teslim Edildi", "green")],
    "servis_turu": [("Arıza / Onarım", "gray"), ("Periyodik Bakım", "gray"), ("Montaj", "gray")],
    "durus_nedeni": [("Parça bekleniyor", "gray"), ("Müşteri bekleniyor", "gray"), ("Mola", "gray"), ("Gün sonu", "gray"), ("Diğer", "gray")],
    "istek_sekli": [("Telefon", "gray"), ("E-posta", "gray"), ("WhatsApp", "gray")],
    "oncelik": [("Normal", "gray"), ("Acil", "red")],
    "ariza_tipi": [("Genel arıza", "gray")],
    "lokasyon_tipi": [("Merkez", "gray"), ("Şube", "gray"), ("Fabrika", "gray"), ("Depo", "gray")],
    "dokuman_turu": [("Kılavuz", "gray"), ("Servis formu", "gray"), ("Diğer", "gray")],
    "depo": [("SSH Deposu", "gray")],
    "cihaz": [("Li-ion akü", "gray"), ("Redresör", "gray")],
    "marka": [("Solion", "gray")],
}


def seed_defs(db):
    """Hiç kaydı olmayan listelere başlangıç tanımlarını ekler; kullanıcı değişikliklerine dokunmaz."""
    from sqlalchemy import select
    existing = set(db.execute(select(ServiceDef.kind).distinct()).scalars())
    for kind, items in SEED.items():
        if kind in existing:
            continue
        for i, (name, color) in enumerate(items, 1):
            db.add(ServiceDef(kind=kind, name=name, color=color, sort=i * 10))
    db.flush()
    new_status(db)
    db.commit()


def new_status(db):
    """Yeni işin durumu. Listede yoksa (eski veritabanı, adı değiştirilmiş kayıt) eklenir."""
    from sqlalchemy import select
    from .utils import name_key
    for s in db.execute(select(ServiceDef).where(ServiceDef.kind == "servis_durumu")).scalars():
        if name_key(s.name) == name_key(NEW_STATUS):
            return s
    s = ServiceDef(kind="servis_durumu", name=NEW_STATUS, color="blue", sort=5)
    db.add(s)
    db.flush()
    return s
