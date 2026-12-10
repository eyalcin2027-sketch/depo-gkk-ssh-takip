"""Teknik Doküman Yönetimi."""
import json
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select

from ..files import store_upload
from ..models import DocRevision, Inspection, OrderDocLink, Product, PurchaseLine, ZipUpload
from ..security import Ctx, login_required
from ..services import docs as svc
from ..utils import UserError, fmt_dt
from ..web import C, Listing, R, badge, link, redirect, render
from .common import get_or_404, read_form

router = APIRouter()


def order_url(no):
    return f"/dokuman/siparis?no={quote(no)}"


@router.get("/dokuman")
def orders(ctx: Ctx = Depends(login_required)):
    ctx.require("dokuman")
    db = ctx.db
    stmt = (select(PurchaseLine.order_no, func.max(PurchaseLine.supplier).label("supplier"),
                   func.count(func.distinct(PurchaseLine.stock_code)).label("n"),
                   func.min(PurchaseLine.due_date).label("due"))
            .group_by(PurchaseLine.order_no))
    st = ctx.request.query_params.get("durum")
    if st != "tumu":
        stmt = stmt.where(PurchaseLine.status.in_(["ACIK", "TESLIM_TAMAM"]))
    lst = Listing(ctx.request, stmt, {"siparis": PurchaseLine.order_no, "termin": func.min(PurchaseLine.due_date)},
                  "termin", [PurchaseLine.order_no, PurchaseLine.supplier, PurchaseLine.stock_code], db=db)
    rows = []
    for o in lst.items:
        linked = db.execute(select(func.count(func.distinct(OrderDocLink.product_id)))
                            .where(OrderDocLink.order_no == o.order_no, OrderDocLink.is_current.is_(True))).scalar()
        cls = "" if linked >= o.n else "row-yellow"
        rows.append(R([link(o.order_no, order_url(o.order_no)), o.supplier, o.n, f"{linked} / {o.n}",
                       o.due.strftime("%d.%m.%Y") if o.due else None,
                       {"badge": "Tamam", "color": "green"} if linked >= o.n else {"badge": "Eksik doküman", "color": "yellow"}], cls))
    return render(ctx, "list.html", title="Teknik Doküman Yönetimi", lst=lst, rows=rows,
                  intro="Satın alma siparişini seçin; birden fazla stok kodu için teknik dokümanları tek ZIP veya RAR dosyasıyla yükleyin "
                        "veya mevcut revizyonu sipariş için onaylayın.",
                  cols=[C("Sipariş no", "siparis"), C("Tedarikçi"), C("Stok kodu sayısı", num=True),
                        C("Revizyonu onaylı ürün", num=True), C("En yakın termin", "termin"), C("Durum")],
                  search_ph="Sipariş no, tedarikçi, stok kodu",
                  filters=[("durum", "Kapsam", [("tumu", "Kapatılanlar dahil tümü")])])


@router.get("/dokuman/siparis")
def order_detail(ctx: Ctx = Depends(login_required)):
    ctx.require("dokuman")
    db = ctx.db
    no = ctx.request.query_params.get("no") or ""
    lines = db.execute(select(PurchaseLine).where(PurchaseLine.order_no == no).order_by(PurchaseLine.id)).scalars().all()
    if not lines:
        raise HTTPException(404)
    items, seen = [], set()
    for l in lines:
        if l.stock_code in seen:
            continue
        seen.add(l.stock_code)
        p = l.product or db.execute(select(Product).where(Product.stock_code == l.stock_code)).scalar_one_or_none()
        cur = svc.current_link(db, no, p.id) if p else None
        revs = db.execute(select(DocRevision).where(DocRevision.product_id == p.id)
                          .order_by(DocRevision.id.desc())).scalars().all() if p else []
        items.append({"line": l, "product": p, "current": cur, "revs": revs})
    zips = db.execute(select(ZipUpload).where(ZipUpload.order_no == no).order_by(ZipUpload.id.desc())).scalars().all()
    return render(ctx, "doc_order.html", title=f"Sipariş {no} – teknik dokümanlar", no=no, items=items, zips=zips,
                  supplier=lines[0].supplier, order_url=order_url(no))


@router.post("/dokuman/siparis/zip")
async def upload_zip(ctx: Ctx = Depends(login_required)):
    ctx.require("dokuman", "belge")
    form = await read_form(ctx)
    db = ctx.db
    no = form.get("siparis") or ""
    try:
        pids = [int(x) for x in form.getlist("urun")]
        valid = set(db.execute(select(Product.id).join(PurchaseLine, PurchaseLine.stock_code == Product.stock_code)
                               .where(PurchaseLine.order_no == no)).scalars())
        if not pids:
            raise UserError("Arşiv yüklemek için siparişten en az bir stok kodu seçin.")
        if not set(pids) <= valid:
            raise UserError("Seçilen ürünler bu siparişe ait değil.")
        sf = await store_upload(db, form.get("dosya"), "dokuman_zip", ctx.user.id)
        zu = svc.create_zip_upload(db, no, pids, sf, ctx.user)
    except UserError as e:
        db.rollback()
        return redirect(order_url(no), ctx.request, str(e), "error")
    db.commit()
    return redirect(f"/dokuman/zip/{zu.id}")


@router.post("/dokuman/siparis/mevcut")
async def approve_existing(ctx: Ctx = Depends(login_required)):
    ctx.require("dokuman", "onayla")
    form = await read_form(ctx)
    db = ctx.db
    no = form.get("siparis") or ""
    try:
        rev = db.get(DocRevision, int(form.get("revizyon") or 0))
        if rev is None:
            raise UserError("Onaylanacak revizyonu seçin.")
        ok = db.execute(select(PurchaseLine.id).where(PurchaseLine.order_no == no,
                                                      PurchaseLine.stock_code == rev.product.stock_code)).first()
        if not ok:
            raise UserError("Bu ürün seçilen siparişte bulunmuyor.")
        if not rev.files:
            raise UserError("Seçilen revizyonda dosya yok.")
        svc.link_revision(db, no, rev.product_id, rev, "MEVCUT_ONAY", ctx.user)
    except (UserError, ValueError) as e:
        db.rollback()
        return redirect(order_url(no), ctx.request, str(e) if isinstance(e, UserError) else "Geçersiz seçim.", "error")
    db.commit()
    return redirect(order_url(no), ctx.request,
                    f"{rev.product.stock_code} için {rev.revision_label} revizyonu bu sipariş için onaylandı.")


@router.get("/dokuman/zip/{zid}")
def zip_review(zid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("dokuman")
    db = ctx.db
    zu = get_or_404(db, ZipUpload, zid)
    entries = json.loads(zu.entries_json)
    pids = json.loads(zu.selected_product_ids)
    products = {p.id: p for p in db.execute(select(Product).where(Product.id.in_(pids))).scalars()}
    suggest = {}
    for pid in pids:
        cur = svc.current_link(db, zu.order_no, pid)
        if cur and not svc.revision_used(db, cur.revision_id):
            suggest[pid] = cur.revision.revision_label
    return render(ctx, "doc_zip.html", title=f"ZIP eşleştirme ZIP-{zu.id:05d}", zu=zu, entries=entries,
                  products=products, suggest=suggest, order_url=order_url(zu.order_no),
                  can_confirm=ctx.can("dokuman", "belge") and zu.status == "INCELEMEDE")


@router.post("/dokuman/zip/{zid}/onayla")
async def zip_confirm(zid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("dokuman", "belge")
    form = await read_form(ctx)
    db = ctx.db
    zu = db.execute(select(ZipUpload).where(ZipUpload.id == zid).with_for_update()).scalar_one_or_none()
    if zu is None:
        raise HTTPException(404)
    try:
        summary = svc.confirm_zip(db, zu, form, ctx.user)
    except UserError as e:
        db.rollback()
        return redirect(f"/dokuman/zip/{zid}", ctx.request, str(e), "error")
    db.commit()
    return redirect(order_url(zu.order_no), ctx.request, "Dokümanlar kaydedildi: " + "; ".join(summary))


@router.post("/dokuman/zip/{zid}/iptal")
async def zip_cancel(zid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("dokuman", "belge")
    await read_form(ctx)
    db = ctx.db
    zu = get_or_404(db, ZipUpload, zid)
    try:
        svc.cancel_zip(db, zu, ctx.user)
    except UserError as e:
        db.rollback()
        return redirect(f"/dokuman/zip/{zid}", ctx.request, str(e), "error")
    db.commit()
    return redirect(order_url(zu.order_no), ctx.request, "Arşiv yüklemesi iptal edildi.", "warning")


@router.get("/dokuman/urun/{pid}")
def revision_history(pid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("dokuman")
    db = ctx.db
    p = get_or_404(db, Product, pid)
    revs = db.execute(select(DocRevision).where(DocRevision.product_id == pid).order_by(DocRevision.id.desc())).scalars().all()
    info = []
    for r in revs:
        links = db.execute(select(OrderDocLink).where(OrderDocLink.revision_id == r.id).order_by(OrderDocLink.id)).scalars().all()
        insps = db.execute(select(Inspection).where(Inspection.revision_id == r.id)).scalars().all()
        info.append({"rev": r, "links": links, "insps": insps})
    return render(ctx, "doc_history.html", title=f"{p.stock_code} revizyon geçmişi", p=p, info=info, order_url=order_url)
