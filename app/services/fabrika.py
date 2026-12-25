"""Fabrikada bulunan SSH ürünleri: depo kabulleri + kabulü olmayan, durumu fabrikada olan açık iş emirleri."""
from sqlalchemy import Date, Integer, String, cast, exists, func, literal, null, select, union_all

from ..models import Customer, SshReceipt
from ..models_servis import Machine, ServiceDef, ServiceOrder
from ..utils import get_setting, name_key


def factory_items(db, where=""):
    """Alt sorgu: tur (K: depo kabulü, S: iş emri), id, kod, model, seri, gelis, musteri. Her ürün bir kez yer alır.

    where: depoda / personelde (yalnızca kabuller), isemri (yalnızca kabulü olmayan iş emirleri).
    """
    receipts = (select(literal("K", String).label("tur"), SshReceipt.id.label("id"), SshReceipt.product_code.label("kod"),
                       SshReceipt.product_name.label("model"), SshReceipt.serial_no.label("seri"), SshReceipt.arrival_date.label("gelis"),
                       Customer.name.label("musteri"))
                .join(Customer, SshReceipt.customer_id == Customer.id).where(SshReceipt.status == "ACIK"))
    if where in ("depoda", "personelde"):
        given = SshReceipt.handovers.any()
        return receipts.where(given if where == "personelde" else ~given).subquery()
    names = {name_key(x) for x in get_setting(db, "fabrikadaki_servis_durumlari")}
    ids = [i for i, n in db.execute(select(ServiceDef.id, ServiceDef.name).where(ServiceDef.kind == "servis_durumu")) if name_key(n) in names]
    same = exists().where(SshReceipt.status == "ACIK", func.lower(SshReceipt.serial_no) == func.lower(Machine.serial_no))
    # Aynı ürünün birden çok açık iş emri varsa en yenisi alınır
    last = (select(func.max(ServiceOrder.id)).join(Machine, ServiceOrder.machine_id == Machine.id)
            .where(ServiceOrder.closed_at.is_(None), ServiceOrder.status_id.in_(ids), ~ServiceOrder.receipts.any(), ~same)
            .group_by(ServiceOrder.machine_id))
    orders = (select(literal("S", String).label("tur"), cast(ServiceOrder.id, Integer).label("id"), Machine.stock_code.label("kod"),
                     Machine.model.label("model"), Machine.serial_no.label("seri"), cast(null(), Date).label("gelis"),  # geliş tarihi bilinmiyor
                     Customer.name.label("musteri"))
              .join(Machine, ServiceOrder.machine_id == Machine.id).join(Customer, ServiceOrder.customer_id == Customer.id)
              .where(ServiceOrder.id.in_(last)))
    return orders.subquery() if where == "isemri" else union_all(receipts, orders).subquery()
