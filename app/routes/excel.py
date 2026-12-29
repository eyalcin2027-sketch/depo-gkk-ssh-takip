"""Excel Yükleme ve Güncelleme: ürün listesi ve yükleme geçmişi (ürün + satın alma)."""
import json

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from ..files import store_upload
from ..models import ExcelUpload, Product
from ..security import Ctx, Forbidden, login_required
from ..services import product_excel, purchase_excel
from ..utils import UserError, fmt_dt
from ..web import C, Listing, R, badge, link, redirect, render
from .common import get_or_404, read_form

router = APIRouter()

KIND_LABEL = {"URUN": "Ürün listesi", "SATINALMA": "Satın alma siparişleri"}


def upload_no(up):
    return f"{'URN' if up.kind == 'URUN' else 'SAT'}-XL-{up.id:05d}"


def _view_perm(ctx, up):
    if up.kind == "URUN":
        ctx.require("excel")
    else:
        ctx.require_any([("gelen.satinalma", "goruntule"), ("excel", "goruntule")])


def _decide_perm(ctx, up):
    if up.kind == "URUN":
        ctx.require("excel", "excel")
    else:
        ctx.require("gelen.satinalma", "excel")


@router.get("/excel")
def excel_home(ctx: Ctx = Depends(login_required)):
    ctx.require("excel")
    stmt = select(ExcelUpload)
    tur = ctx.request.query_params.get("tur")
    if tur in KIND_LABEL:
        stmt = stmt.where(ExcelUpload.kind == tur)
    if not ctx.can("gelen.satinalma"):
        stmt = stmt.where(ExcelUpload.kind == "URUN")
    lst = Listing(ctx.request, stmt, {"tarih": ExcelUpload.id}, "-tarih", db=ctx.db)
    rows = [R([link(upload_no(u), f"/excel/{u.id}"), KIND_LABEL[u.kind], u.file.original_name, fmt_dt(u.created_at),
               u.uploader.full_name, u.count_new, u.count_updated, u.count_unchanged, u.count_missing,
               u.count_error, badge("upload", u.status)], "row-yellow" if u.status == "INCELEMEDE" else "")
            for u in lst.items]
    return render(ctx, "excel_home.html", title="Excel Yükleme ve Güncelleme", lst=lst, rows=rows,
                  cols=[C("No", "tarih"), C("Tür"), C("Dosya"), C("Tarih"), C("Yükleyen"), C("Yeni", num=True),
                        C("Güncellenen", num=True), C("Değişmeyen", num=True), C("Eksik", num=True),
                        C("Hatalı", num=True), C("Sonuç")])


@router.post("/excel/urun")
async def upload_products(ctx: Ctx = Depends(login_required)):
    ctx.require("excel", "excel")
    form = await read_form(ctx)
    db = ctx.db
    pending = db.execute(select(ExcelUpload).where(ExcelUpload.kind == "URUN",
                                                   ExcelUpload.status == "INCELEMEDE")).scalars().first()
    if pending:
        db.rollback()
        return redirect(f"/excel/{pending.id}", ctx.request,
                        "Karar bekleyen bir ürün yüklemesi var. Yeni dosya yüklemeden önce bu yüklemeyi tamamlayın veya iptal edin.",
                        "warning")
    try:
        sf = await store_upload(db, form.get("dosya"), "urun_excel", ctx.user.id)
        up = product_excel.create_upload(db, sf, ctx.user)
    except UserError as e:
        db.rollback()
        return redirect("/excel", ctx.request, str(e), "error")
    db.commit()
    return redirect(f"/excel/{up.id}")


@router.get("/excel/{uid}")
def upload_detail(uid: int, ctx: Ctx = Depends(login_required)):
    up = get_or_404(ctx.db, ExcelUpload, uid)
    _view_perm(ctx, up)
    diff = json.loads(up.diff_json or "{}")
    decisions = json.loads(up.decisions_json or "{}")
    can_decide = ctx.can("excel", "excel") if up.kind == "URUN" else ctx.can("gelen.satinalma", "excel")
    active = None
    if up.kind == "URUN" and up.status == "INCELEMEDE" and can_decide and ctx.user.is_admin:  # toplu seçim yalnızca yöneticide
        active = ctx.db.execute(select(func.count(Product.id)).where(Product.is_active.is_(True))).scalar()
    return render(ctx, "excel_detail.html", active_count=active, title=f"Excel yüklemesi {upload_no(up)}", up=up, diff=diff,
                  decisions=decisions, no=upload_no(up), kind_label=KIND_LABEL[up.kind], can_decide=can_decide)


@router.post("/excel/{uid}/tamamla")
async def upload_apply(uid: int, ctx: Ctx = Depends(login_required)):
    form = await read_form(ctx, max_fields=100_000)  # her eksik ürün için bir karar alanı gelir
    db = ctx.db
    up = get_or_404(db, ExcelUpload, uid)
    _decide_perm(ctx, up)
    svc = product_excel if up.kind == "URUN" else purchase_excel
    if form.get("toplu") and not ctx.user.is_admin:
        raise Forbidden()
    try:
        svc.apply(db, up, form, ctx.user)
        db.commit()
    except UserError as e:
        db.rollback()
        return redirect(f"/excel/{uid}", ctx.request, str(e), "error")
    kind = "success" if up.status == "TAMAMLANDI" else "warning"
    return redirect(f"/excel/{uid}", ctx.request, up.result_note, kind)


@router.post("/excel/{uid}/iptal")
async def upload_cancel(uid: int, ctx: Ctx = Depends(login_required)):
    await read_form(ctx)
    db = ctx.db
    up = get_or_404(db, ExcelUpload, uid)
    _decide_perm(ctx, up)
    svc = product_excel if up.kind == "URUN" else purchase_excel
    try:
        svc.cancel(db, up, ctx.user)
        db.commit()
    except UserError as e:
        db.rollback()
        return redirect(f"/excel/{uid}", ctx.request, str(e), "error")
    return redirect(f"/excel/{uid}", ctx.request, "Yükleme iptal edildi. Mevcut veriler değişmedi.", "warning")
