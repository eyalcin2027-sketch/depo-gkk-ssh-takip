"""Müşteri Birleştir: aynı müşterinin iki kaydını tek kayda toplar."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select, update

from ..db import Base
from ..models import Customer
from ..models_servis import CustomerLocation
from ..security import Ctx, login_required
from ..utils import UserError
from ..web import redirect, render
from .common import read_form
from .servis_tanim import options

router = APIRouter()
FILL = ["contact", "phone", "mobile", "email", "city", "district", "neighborhood", "address", "postal_code", "gps", "party_type", "note"]
LABELS = {"customer_locations": "Müşteri lokasyonu", "srv_machines": "Müşteri ürünü", "srv_orders": "Servis iş emri",
          "srv_expenses": "Masraf", "ssh_receipts": "SSH ürün kabulü"}


def _refs():
    """Müşteriye bağlı bütün sütunlar; yeni eklenen tablolar kendiliğinden kapsanır."""
    return [c for t in Base.metadata.sorted_tables for c in t.columns if any(fk.column.table.name == "customers" for fk in c.foreign_keys)]


def _counts(db, cid):
    return {LABELS.get(c.table.name, c.table.name): db.execute(select(func.count()).select_from(c.table).where(c == cid)).scalar() for c in _refs()}


def _pair(db, data):
    ids = [int(v) if str(v or "").isdecimal() else 0 for v in (data.get("kaynak"), data.get("hedef"))]
    src, dst = (db.get(Customer, i) if i else None for i in ids)
    if src is None or dst is None:
        raise UserError("Birleştirilecek iki müşteriyi de seçin.")
    if src.id == dst.id:
        raise UserError("İki farklı müşteri seçin.")
    if not src.is_active or not dst.is_active:
        raise UserError("Pasif müşteri birleştirilemez.")
    return src, dst


@router.get("/ssh/musteri-birlestir")
def merge_form(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.birlestir")
    db, q = ctx.db, ctx.request.query_params
    src = dst = error = None
    if q.get("kaynak") or q.get("hedef"):
        try:
            src, dst = _pair(db, q)
        except UserError as e:
            error = str(e)
    return render(ctx, "servis_birlestir.html", title="Müşteri Birleştir", customers=options(db, "customer"), q=q, src=src, dst=dst,
                  counts=_counts(db, src.id) if src else {}, error=error, token=ctx.new_form_token())


@router.post("/ssh/musteri-birlestir")
async def merge(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.birlestir", "onayla")
    form = await read_form(ctx)
    db = ctx.db
    try:
        ctx.claim_form_token(form.get("form_token"))
        src, dst = _pair(db, form)
    except UserError as e:
        db.rollback()
        return redirect("/ssh/musteri-birlestir", ctx.request, str(e), "error")
    counts = _counts(db, src.id)
    before = {"kaynak": f"{src.id} · {src.name}", "hedef": f"{dst.id} · {dst.name}"}
    # iki müşteride aynı adlı lokasyon varsa kaynaktaki lokasyon adı ayırt edilir (hiçbiri kaybolmaz)
    taken = set(db.execute(select(CustomerLocation.name).where(CustomerLocation.customer_id == dst.id)).scalars())
    for loc in db.execute(select(CustomerLocation).where(CustomerLocation.customer_id == src.id)).scalars():
        if loc.name in taken:
            loc.name = f"{loc.name[:150]} ({src.name[:30]} #{loc.id})"
    db.flush()
    for c in _refs():
        db.execute(update(c.table).where(c == src.id).values({c.name: dst.id}))
    filled = [f for f in FILL if getattr(src, f) and not getattr(dst, f)]
    for f in filled:
        setattr(dst, f, getattr(src, f))
    src.is_active = False
    db.flush()
    ctx.audit("MUSTERI_BIRLESTIRME", "customers", dst.id, dst.name[:80], before,
              {"tasinan_kayitlar": {k: v for k, v in counts.items() if v}, "tamamlanan_alanlar": filled, "pasife_alinan": src.name})
    msg = f"{src.name} kayıtları {dst.name} müşterisine taşındı."
    db.commit()
    return redirect("/ssh/musteri-birlestir", ctx.request, msg)
