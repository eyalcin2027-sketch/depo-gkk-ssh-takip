"""SSH parça stoğu: SSH depoları ve SSH personelinin üzerindeki parçalar.

Fabrikanın ana stoğu ERP'dedir, burada tutulmaz. Bakiye, silinmeyen hareketlerden hesaplanır.
Yer anahtarı: "D:<tanım id>" SSH deposu, "P:<kullanıcı id>" personel, "" sistem dışı.
"""
from decimal import Decimal

from sqlalchemy import func, literal, select, union_all

from ..models import User
from ..models_servis import ServiceDef, StockMove
from ..utils import D, UserError, fmt_num, tr_upper, unit_factor

KINDS = {"GIRIS": "Stok giriş", "CIKIS": "Stok çıkış", "TRANSFER": "Transfer", "DEVIR": "Devir (açılış stoğu)",
         "MALZEME": "Malzeme gönderimi", "IS_EMRI": "İş emrinde kullanım", "IS_EMRI_IADE": "İş emrinden geri alma"}
MANUAL = ["DEVIR", "GIRIS", "TRANSFER", "CIKIS"]


def places(db, only_active=True):
    """Seçilebilir yerler: [(anahtar, ad)]"""
    dep = select(ServiceDef).where(ServiceDef.kind == "depo")
    per = select(User).where(User.is_ssh_staff.is_(True)) if only_active else select(User)
    if only_active:
        dep, per = dep.where(ServiceDef.is_active.is_(True)), per.where(User.is_active.is_(True))
    return ([(f"D:{x.id}", x.name) for x in db.execute(dep.order_by(ServiceDef.sort, ServiceDef.name)).scalars()]
            + [(f"P:{u.id}", u.full_name) for u in db.execute(per.order_by(User.full_name)).scalars()])


def ledger(*where):
    """(yer, ürün, işaretli miktar) satırları."""
    return union_all(select(StockMove.to_key.label("place"), StockMove.product_id, StockMove.qty.label("qty")).where(StockMove.to_key != "", *where),
                     select(StockMove.from_key, StockMove.product_id, (StockMove.qty * literal(-1)).label("qty")).where(StockMove.from_key != "", *where)
                     ).subquery()


def balance(db, place, product_id):
    led = ledger(StockMove.product_id == product_id)
    v = db.execute(select(func.sum(led.c.qty)).where(led.c.place == place)).scalar()
    return D(v).quantize(Decimal("0.001"))


def move(db, user_id, kind, product, qty, src="", dst="", date=None, note="", line_id=None):
    """Hareket ekler; çıkış yapılan yerde yeterli parça yoksa kaydetmez."""
    if src:
        have = balance(db, src, product.id)
        if have < qty:
            name = dict(places(db, only_active=False)).get(src, src)
            raise UserError(f"{name} üzerinde yeterli {product.stock_code} yok (mevcut: {fmt_num(have)}, istenen: {fmt_num(qty)}).")
    m = StockMove(kind=kind, product_id=product.id, qty=qty, from_key=src, to_key=dst, move_date=date, note=note, line_id=line_id,
                  created_by=user_id)
    db.add(m)
    db.flush()
    return m


def to_product_unit(db, product, qty, unit):
    """Miktarı ürünün birimine çevirir; birimler uyuşmuyorsa None."""
    if not product.unit or not unit or tr_upper(product.unit) == tr_upper(unit):
        return D(qty)
    names = {tr_upper(k): k for k in ("Adet", "kg", "ton", "g", "lt", "m³", "m")}
    b1, f1 = unit_factor(db, unit)
    b2, f2 = unit_factor(db, names.get(tr_upper(product.unit), product.unit))
    return (D(qty) * f1 / f2).quantize(Decimal("0.001")) if b1 == b2 else None
