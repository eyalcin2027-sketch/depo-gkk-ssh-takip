"""Veritabanı tabloları.

Faz 2 (SSH servis/tamir, personel stokları) için tablolar eklenmedi; ancak SSH
kayıtları, personel teslimleri ve malzeme gönderimleri ayrı tablolarda tutulduğu
için Faz 2 tabloları bunlara yabancı anahtarla bağlanabilir.
"""
from datetime import datetime, timezone

from sqlalchemy import (Boolean, Date, DateTime, ForeignKey, Integer, Numeric,
                        String, Text, UniqueConstraint, Index, event)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

QTY = Numeric(18, 3, asdecimal=True)
MONEY = Numeric(18, 4, asdecimal=True)


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


# ---------------------------------------------------------------- Kullanıcılar
class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    can_login: Mapped[bool] = mapped_column(Boolean, default=True)
    is_ssh_staff: Mapped[bool] = mapped_column(Boolean, default=False)
    own_jobs_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # yalnızca kendisine atanan işleri görür
    must_change_pw: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # ilk girişte parolasını değiştirir
    department_id: Mapped[int | None] = mapped_column(ForeignKey("srv_defs.id"))
    region_id: Mapped[int | None] = mapped_column(ForeignKey("srv_regions.id"))
    phone: Mapped[str] = mapped_column(String(50), default="")
    hired_on: Mapped[object | None] = mapped_column(Date)
    department = relationship("ServiceDef")
    region = relationship("ServiceRegion")
    permissions = relationship("UserPermission", cascade="all, delete-orphan", back_populates="user")


class UserPermission(Base):
    __tablename__ = "user_permissions"
    __table_args__ = (UniqueConstraint("user_id", "page_key", "action"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    page_key: Mapped[str] = mapped_column(String(80), nullable=False)
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    user = relationship("User", back_populates="permissions")


class FormToken(Base):
    """Aynı formun iki kez gönderilmesini engellemek için tek kullanımlık anahtar."""
    __tablename__ = "form_tokens"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    used_at: Mapped[datetime | None] = mapped_column(DateTime)


class UserSession(Base):
    """Açık oturumlar. Çıkışta veya yönetici kapattığında satır silinir; çerez kopyalanmış olsa da geçersiz kalır."""
    __tablename__ = "user_sessions"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class AppSetting(Base):
    """Henüz kesinleşmemiş kurallar ve seçim listeleri (JSON)."""
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_by: Mapped[int | None] = mapped_column(Integer)


class AuditLog(Base):
    """İşlem geçmişi. Veritabanı tetikleyicisiyle güncelleme/silme engellenir."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    user_id: Mapped[int | None] = mapped_column(Integer)
    username: Mapped[str] = mapped_column(String(150), default="")
    action_type: Mapped[str] = mapped_column(String(60), index=True)
    entity_type: Mapped[str] = mapped_column(String(60), default="")
    entity_id: Mapped[int | None] = mapped_column(Integer)
    record_no: Mapped[str] = mapped_column(String(80), default="", index=True)
    before_json: Mapped[str | None] = mapped_column(Text)
    after_json: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, default="")


class StoredFile(Base):
    __tablename__ = "stored_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    purpose: Mapped[str] = mapped_column(String(40), nullable=False)
    original_name: Mapped[str] = mapped_column(String(300), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(500), nullable=False)
    mime: Mapped[str] = mapped_column(String(100), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    note: Mapped[str] = mapped_column(Text, default="", server_default="")  # kullanıcının dosya açıklaması
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    entity_type: Mapped[str | None] = mapped_column(String(60))
    entity_id: Mapped[int | None] = mapped_column(Integer)


# ---------------------------------------------------------------- Tanımlar
class Product(TimestampMixin, Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    stock_code: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    name_key: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    unit: Mapped[str] = mapped_column(String(30), default="", server_default="")
    # SSH'nin doldurduğu yedek parça bilgileri; ürün Excel'i bu alanlara dokunmaz
    category: Mapped[str] = mapped_column(String(50), default="", server_default="")
    device: Mapped[str] = mapped_column(String(200), default="", server_default="")
    brand: Mapped[str] = mapped_column(String(200), default="", server_default="")
    features: Mapped[str] = mapped_column(Text, default="", server_default="")
    buy_price: Mapped[object | None] = mapped_column(MONEY)
    sell_price: Mapped[object | None] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(10), default="", server_default="")
    labor: Mapped[str] = mapped_column(String(200), default="", server_default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime)
    deactivated_by: Mapped[int | None] = mapped_column(Integer)


@event.listens_for(Product, "before_update")
def _stock_code_immutable(mapper, connection, target):
    from sqlalchemy import inspect
    hist = inspect(target).attrs.stock_code.history
    if hist.has_changes() and hist.deleted:
        raise ValueError("Stok kodu değiştirilemez.")


class Customer(TimestampMixin, Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300), unique=True, nullable=False)
    contact: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(50), default="")
    mobile: Mapped[str] = mapped_column(String(50), default="", server_default="")
    email: Mapped[str] = mapped_column(String(200), default="", server_default="")
    city: Mapped[str] = mapped_column(String(60), default="", server_default="")
    district: Mapped[str] = mapped_column(String(80), default="", server_default="")
    neighborhood: Mapped[str] = mapped_column(String(120), default="", server_default="")
    address: Mapped[str] = mapped_column(Text, default="", server_default="")
    postal_code: Mapped[str] = mapped_column(String(20), default="", server_default="")
    gps: Mapped[str] = mapped_column(String(100), default="", server_default="")
    party_type: Mapped[str] = mapped_column(String(30), default="", server_default="")  # Alıcı / Satıcı
    note: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class WasteType(TimestampMixin, Base):
    __tablename__ = "waste_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    is_hazardous: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ScrapType(TimestampMixin, Base):
    __tablename__ = "scrap_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


# ---------------------------------------------------------------- Excel yüklemeleri
class ExcelUpload(TimestampMixin, Base):
    """Ürün ve satın alma Excel yüklemeleri.

    status: INCELEMEDE (karar bekliyor), HATALI, IPTAL, TAMAMLANDI
    """
    __tablename__ = "excel_uploads"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # URUN / SATINALMA
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"), nullable=False)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    base_signature: Mapped[str] = mapped_column(String(64), default="")
    count_new: Mapped[int] = mapped_column(Integer, default=0)
    count_updated: Mapped[int] = mapped_column(Integer, default=0)
    count_unchanged: Mapped[int] = mapped_column(Integer, default=0)
    count_missing: Mapped[int] = mapped_column(Integer, default=0)
    count_error: Mapped[int] = mapped_column(Integer, default=0)
    count_deactivated: Mapped[int] = mapped_column(Integer, default=0)
    diff_json: Mapped[str] = mapped_column(Text, default="{}")
    decisions_json: Mapped[str] = mapped_column(Text, default="{}")
    result_note: Mapped[str] = mapped_column(Text, default="")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    file = relationship("StoredFile")
    uploader = relationship("User", foreign_keys=[uploaded_by])
    finisher = relationship("User", foreign_keys=[finished_by])


# ---------------------------------------------------------------- Satın alma
class PurchaseLine(TimestampMixin, Base):
    """Satın alma sipariş kalemi. status: ACIK, TESLIM_TAMAM, KAPATILDI"""
    __tablename__ = "purchase_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_key: Mapped[str] = mapped_column(String(300), unique=True, nullable=False)
    order_no: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    line_no: Mapped[str] = mapped_column(String(100), default="")
    supplier: Mapped[str] = mapped_column(String(300), default="")
    stock_code: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    stock_name: Mapped[str] = mapped_column(String(500), default="")
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    order_qty: Mapped[object] = mapped_column(QTY, nullable=False)
    received_qty: Mapped[object] = mapped_column(QTY, nullable=False, default=0)
    # İlk Excel aktarımında ERP'de zaten teslim alınmış görünen miktar (GKK kaydı yoktur)
    prior_received_qty: Mapped[object] = mapped_column(QTY, nullable=False, default=0, server_default="0")
    unit: Mapped[str] = mapped_column(String(30), default="")
    due_date: Mapped[object | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="ACIK", index=True)
    last_upload_id: Mapped[int | None] = mapped_column(ForeignKey("excel_uploads.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    close_note: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    product = relationship("Product")
    deliveries = relationship("PurchaseDelivery", back_populates="line", order_by="PurchaseDelivery.id")
    __mapper_args__ = {"version_id_col": version}


class PurchaseDelivery(TimestampMixin, Base):
    __tablename__ = "purchase_deliveries"
    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("purchase_lines.id"), nullable=False, index=True)
    qty: Mapped[object] = mapped_column(QTY, nullable=False)
    arrival_date: Mapped[object] = mapped_column(Date, nullable=False)
    arrival_method: Mapped[str] = mapped_column(String(100), nullable=False)
    waybill_no: Mapped[str] = mapped_column(String(100), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    received_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    line = relationship("PurchaseLine", back_populates="deliveries")
    receiver = relationship("User")
    inspection = relationship("Inspection", uselist=False, back_populates="delivery")


# ---------------------------------------------------------------- İade
class ReturnReceipt(TimestampMixin, Base):
    __tablename__ = "return_receipts"
    id: Mapped[int] = mapped_column(primary_key=True)
    returned_by: Mapped[str] = mapped_column(String(300), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    stock_code: Mapped[str] = mapped_column(String(100), nullable=False)
    product_name: Mapped[str] = mapped_column(String(500), nullable=False)
    qty: Mapped[object] = mapped_column(QTY, nullable=False)
    unit: Mapped[str] = mapped_column(String(30), default="")
    arrival_date: Mapped[object] = mapped_column(Date, nullable=False)
    arrival_method: Mapped[str] = mapped_column(String(100), nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="")
    waybill_no: Mapped[str] = mapped_column(String(100), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    received_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    product = relationship("Product")
    receiver = relationship("User")
    inspection = relationship("Inspection", uselist=False, back_populates="return_receipt")


# ---------------------------------------------------------------- GKK
class Inspection(TimestampMixin, Base):
    """Girdi kalite kontrol kaydı. Her teslimat/iade için ayrı kayıt.

    status: BEKLIYOR, KABUL, KISMI, RET
    """
    __tablename__ = "inspections"
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False)  # SATINALMA / IADE
    delivery_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_deliveries.id"), unique=True)
    return_id: Mapped[int | None] = mapped_column(ForeignKey("return_receipts.id"), unique=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    stock_code: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    product_name: Mapped[str] = mapped_column(String(500), default="")
    order_no: Mapped[str] = mapped_column(String(100), default="")
    counterparty: Mapped[str] = mapped_column(String(300), default="")
    qty: Mapped[object] = mapped_column(QTY, nullable=False)
    unit: Mapped[str] = mapped_column(String(30), default="")
    arrival_date: Mapped[object] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="BEKLIYOR", index=True)
    accepted_qty: Mapped[object | None] = mapped_column(QTY)
    rejected_qty: Mapped[object | None] = mapped_column(QTY)
    inspector_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime)
    nonconformity_note: Mapped[str] = mapped_column(Text, default="")
    criteria_json: Mapped[str] = mapped_column(Text, default="")
    docs_missing_ack: Mapped[bool] = mapped_column(Boolean, default=False)
    revision_id: Mapped[int | None] = mapped_column(ForeignKey("doc_revisions.id"))
    revision_label: Mapped[str] = mapped_column(String(100), default="")
    followup_note: Mapped[str] = mapped_column(Text, default="")
    stock_entry_done: Mapped[bool] = mapped_column(Boolean, default=False)
    stock_entry_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    stock_entry_at: Mapped[datetime | None] = mapped_column(DateTime)
    stock_entry_ref: Mapped[str] = mapped_column(String(100), default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    delivery = relationship("PurchaseDelivery", back_populates="inspection")
    return_receipt = relationship("ReturnReceipt", back_populates="inspection")
    inspector = relationship("User", foreign_keys=[inspector_id])
    stock_user = relationship("User", foreign_keys=[stock_entry_by])
    revision = relationship("DocRevision")
    __mapper_args__ = {"version_id_col": version}


# ---------------------------------------------------------------- Teknik doküman
class DocRevision(TimestampMixin, Base):
    __tablename__ = "doc_revisions"
    __table_args__ = (UniqueConstraint("product_id", "revision_label"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False, index=True)
    revision_label: Mapped[str] = mapped_column(String(100), nullable=False)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    product = relationship("Product")
    creator = relationship("User")
    files = relationship("DocFile", back_populates="revision", order_by="DocFile.id")


class DocFile(TimestampMixin, Base):
    __tablename__ = "doc_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("doc_revisions.id"), nullable=False)
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"), nullable=False)
    zip_upload_id: Mapped[int | None] = mapped_column(ForeignKey("zip_uploads.id"))
    added_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    revision = relationship("DocRevision", back_populates="files")
    file = relationship("StoredFile")


class OrderDocLink(TimestampMixin, Base):
    """Bir siparişteki stok kodu için onaylanan teknik revizyon.

    Aynı sipariş/ürün için yeni bağlantı yapılırsa eskisi is_current=False olur, silinmez.
    """
    __tablename__ = "order_doc_links"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    revision_id: Mapped[int] = mapped_column(ForeignKey("doc_revisions.id"), nullable=False)
    method: Mapped[str] = mapped_column(String(20), nullable=False)  # YUKLEME / MEVCUT_ONAY
    approved_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    revision = relationship("DocRevision")
    approver = relationship("User")


Index("ix_order_doc_current", OrderDocLink.order_no, OrderDocLink.product_id, OrderDocLink.is_current)


class ZipUpload(TimestampMixin, Base):
    """status: INCELEMEDE, ONAYLANDI, IPTAL"""
    __tablename__ = "zip_uploads"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"), nullable=False)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="INCELEMEDE")
    selected_product_ids: Mapped[str] = mapped_column(Text, default="[]")
    entries_json: Mapped[str] = mapped_column(Text, default="[]")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    file = relationship("StoredFile")
    uploader = relationship("User")


# ---------------------------------------------------------------- SSH
class SshReceipt(TimestampMixin, Base):
    """SSH için fabrikaya gelen ürün. status: ACIK, GONDERILDI"""
    __tablename__ = "ssh_receipts"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), nullable=False)
    product_code: Mapped[str] = mapped_column(String(100), nullable=False)
    product_name: Mapped[str] = mapped_column(String(300), nullable=False)
    serial_no: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    production_date: Mapped[str] = mapped_column(String(50), default="")
    label_info: Mapped[str] = mapped_column(Text, default="")
    arrival_date: Mapped[object] = mapped_column(Date, nullable=False)
    sender: Mapped[str] = mapped_column(String(300), nullable=False)
    arrival_method: Mapped[str] = mapped_column(String(100), nullable=False)
    received_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    note: Mapped[str] = mapped_column(Text, default="")
    label_photo_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    ocr_text: Mapped[str] = mapped_column(Text, default="")
    ocr_fields_json: Mapped[str] = mapped_column(Text, default="{}")
    serial_verified_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    serial_verified_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="ACIK", index=True)
    # SSH ürünü işleme alınca bağlanan iş emri; boşsa ürün SSH iş listesinde bekler
    order_id: Mapped[int | None] = mapped_column(ForeignKey("srv_orders.id"))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime)  # SSH işi bitirdi, depo gönderebilir
    ready_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    customer = relationship("Customer")
    order = relationship("ServiceOrder", back_populates="receipts")
    ready_user = relationship("User", foreign_keys=[ready_by])
    receiver = relationship("User", foreign_keys=[received_by])
    label_photo = relationship("StoredFile")
    handovers = relationship("SshHandover", back_populates="receipt", order_by="SshHandover.id")
    shipment = relationship("SshShipment", uselist=False, back_populates="receipt")
    __mapper_args__ = {"version_id_col": version}


class SshHandover(TimestampMixin, Base):
    __tablename__ = "ssh_handovers"
    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("ssh_receipts.id"), nullable=False)
    staff_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    handover_date: Mapped[object] = mapped_column(Date, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    receipt = relationship("SshReceipt", back_populates="handovers")
    staff = relationship("User", foreign_keys=[staff_id])
    creator = relationship("User", foreign_keys=[created_by])


class SshShipment(TimestampMixin, Base):
    __tablename__ = "ssh_shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("ssh_receipts.id"), unique=True, nullable=False)
    ship_date: Mapped[object] = mapped_column(Date, nullable=False)
    recipient: Mapped[str] = mapped_column(String(300), nullable=False)
    method: Mapped[str] = mapped_column(String(100), nullable=False)
    waybill_no: Mapped[str] = mapped_column(String(100), default="")
    tracking_no: Mapped[str] = mapped_column(String(100), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    days_in_factory: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    receipt = relationship("SshReceipt", back_populates="shipment")
    creator = relationship("User")


class MaterialShipment(TimestampMixin, Base):
    __tablename__ = "material_shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    staff_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    ship_date: Mapped[object] = mapped_column(Date, nullable=False)
    method: Mapped[str] = mapped_column(String(100), nullable=False)
    waybill_no: Mapped[str] = mapped_column(String(100), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("srv_part_requests.id"))
    staff = relationship("User", foreign_keys=[staff_id])
    creator = relationship("User", foreign_keys=[created_by])
    request = relationship("PartRequest", back_populates="shipments")
    items = relationship("MaterialShipmentItem", back_populates="shipment", order_by="MaterialShipmentItem.id")


class MaterialShipmentItem(Base):
    __tablename__ = "material_shipment_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("material_shipments.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    stock_code: Mapped[str] = mapped_column(String(100), nullable=False)
    product_name: Mapped[str] = mapped_column(String(500), nullable=False)
    qty: Mapped[object] = mapped_column(QTY, nullable=False)
    unit: Mapped[str] = mapped_column(String(30), default="")
    shipment = relationship("MaterialShipment", back_populates="items")


# ---------------------------------------------------------------- Atık / Hurda
class WasteShipment(TimestampMixin, Base):
    __tablename__ = "waste_shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    waste_type_id: Mapped[int] = mapped_column(ForeignKey("waste_types.id"), nullable=False)
    is_hazardous: Mapped[bool] = mapped_column(Boolean, nullable=False)
    qty: Mapped[object] = mapped_column(QTY, nullable=False)
    unit: Mapped[str] = mapped_column(String(30), nullable=False)
    company: Mapped[str] = mapped_column(String(300), nullable=False)
    ship_date: Mapped[object] = mapped_column(Date, nullable=False)
    method: Mapped[str] = mapped_column(String(100), nullable=False)
    unit_price: Mapped[object | None] = mapped_column(MONEY)
    price_unit: Mapped[str] = mapped_column(String(30), default="")
    total_amount: Mapped[object | None] = mapped_column(MONEY)
    disposal_cost: Mapped[object | None] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(10), default="")
    doc_file_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    form_photo_id: Mapped[int | None] = mapped_column(ForeignKey("stored_files.id"))
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    waste_type = relationship("WasteType")
    creator = relationship("User")
    doc_file = relationship("StoredFile", foreign_keys=[doc_file_id])
    form_photo = relationship("StoredFile", foreign_keys=[form_photo_id])


class ScrapShipment(TimestampMixin, Base):
    __tablename__ = "scrap_shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    scrap_type_id: Mapped[int] = mapped_column(ForeignKey("scrap_types.id"), nullable=False)
    qty: Mapped[object] = mapped_column(QTY, nullable=False)
    unit: Mapped[str] = mapped_column(String(30), nullable=False)
    company: Mapped[str] = mapped_column(String(300), nullable=False)
    ship_date: Mapped[object] = mapped_column(Date, nullable=False)
    method: Mapped[str] = mapped_column(String(100), nullable=False)
    unit_price: Mapped[object | None] = mapped_column(MONEY)
    price_unit: Mapped[str] = mapped_column(String(30), default="")
    total_amount: Mapped[object | None] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(10), default="")
    doc_no: Mapped[str] = mapped_column(String(100), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    scrap_type = relationship("ScrapType")
    creator = relationship("User")


# ---------------------------------------------------------------- Ek dosyalar (GKK fotoğrafları vb.)
class Attachment(TimestampMixin, Base):
    __tablename__ = "attachments"
    id: Mapped[int] = mapped_column(primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)
    file_id: Mapped[int] = mapped_column(ForeignKey("stored_files.id"), nullable=False, unique=True)
    file = relationship("StoredFile")


Index("ix_attach_entity", Attachment.entity_type, Attachment.entity_id)


DB_TRIGGERS_SQLITE = [
    """CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'İşlem geçmişi değiştirilemez'); END;""",
    """CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'İşlem geçmişi silinemez'); END;""",
    """CREATE TRIGGER IF NOT EXISTS product_code_immutable BEFORE UPDATE OF stock_code ON products
       WHEN NEW.stock_code <> OLD.stock_code
       BEGIN SELECT RAISE(ABORT, 'Stok kodu değiştirilemez'); END;""",
    """CREATE TRIGGER IF NOT EXISTS product_no_delete BEFORE DELETE ON products
       BEGIN SELECT RAISE(ABORT, 'Ürünler silinemez'); END;""",
    """CREATE TRIGGER IF NOT EXISTS revision_no_delete BEFORE DELETE ON doc_revisions
       BEGIN SELECT RAISE(ABORT, 'Teknik revizyonlar silinemez'); END;""",
    """CREATE TRIGGER IF NOT EXISTS docfile_no_delete BEFORE DELETE ON doc_files
       BEGIN SELECT RAISE(ABORT, 'Teknik dokümanlar silinemez'); END;""",
    """CREATE TRIGGER IF NOT EXISTS delivery_no_delete BEFORE DELETE ON purchase_deliveries
       BEGIN SELECT RAISE(ABORT, 'Teslimat kayıtları silinemez'); END;""",
    """CREATE TRIGGER IF NOT EXISTS inspection_no_delete BEFORE DELETE ON inspections
       BEGIN SELECT RAISE(ABORT, 'GKK kayıtları silinemez'); END;""",
]
