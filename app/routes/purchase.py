"""Gelen Ürünler / Satın Alma Ürünleri."""
from fastapi import APIRouter, Depends
from sqlalchemy import and_, or_, select

from ..files import attach_photos, store_upload
from ..models import ExcelUpload, Inspection, PurchaseDelivery, PurchaseLine, utcnow
from ..security import Ctx, login_required
from ..services import purchase_excel
from ..utils import D, UserError, clean, fmt_date, fmt_num, get_setting, parse_date, parse_decimal, rec_no, today_local
from ..web import C, Listing, R, badge, date_range, link, redirect, render
from .common import check_choice, choices, get_or_404, read_form
from .gkk import insp_cols, insp_rows, insp_search, insp_sort

router = APIRouter()

TABS = [("Gelecek Ürünler", "/gelen/satinalma/gelecek", "gelecek"),
        ("GKK Bekleyen Ürünler", "/gelen/satinalma/gkk-bekleyen", "gkk"),
        ("Stoğa Alınabilir Ürünler", "/gelen/satinalma/stoga-alinabilir", "stok"),
        ("Uygunsuz Ürünler", "/gelen/satinalma/uygunsuz", "uygunsuz"),
        ("Tamamlanan Ürünler", "/gelen/satinalma/tamamlanan", "tamam")]


def line_status(l):
    if l.status == "ACIK" and l.due_date and l.due_date < today_local():
        return "GECIKMIS"
    return l.status


def head_actions(ctx):
    a = []
    if ctx.can("gelen.satinalma", "excel"):
        a.append(("Satın alma Excel'i yükle / güncelle", "/gelen/satinalma/excel", "btn-primary"))
    return a


@router.get("/gelen/satinalma")
def home(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.satinalma")
    return redirect("/gelen/satinalma/gelecek")


@router.get("/gelen/satinalma/gelecek")
def upcoming(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.satinalma")
    stmt = select(PurchaseLine).where(PurchaseLine.status == "ACIK")
    if ctx.request.query_params.get("durum") == "gecikmis":
        stmt = stmt.where(PurchaseLine.due_date < today_local())
    elif ctx.request.query_params.get("durum") == "bugun":
        stmt = stmt.where(PurchaseLine.due_date == today_local())
    stmt = date_range(ctx.request, stmt, PurchaseLine.due_date)
    lst = Listing(ctx.request, stmt, {"termin": [PurchaseLine.due_date, PurchaseLine.id], "siparis": PurchaseLine.order_no,
                                      "tedarikci": PurchaseLine.supplier, "kod": PurchaseLine.stock_code},
                  "termin", [PurchaseLine.order_no, PurchaseLine.supplier, PurchaseLine.stock_code, PurchaseLine.stock_name],
                  db=ctx.db)
    rows = []
    for l in lst.items:
        st = line_status(l)
        remaining = D(l.order_qty) - D(l.received_qty)
        rows.append(R([l.order_no, l.supplier, l.stock_code, l.stock_name, f"{fmt_num(l.order_qty)} {l.unit}",
                       fmt_num(l.received_qty), fmt_num(remaining), fmt_date(l.due_date), badge("line", st),
                       link("Teslim al" if ctx.can("gelen.satinalma", "olustur") else "Detay",
                            f"/gelen/satinalma/kalem/{l.id}")],
                      "row-red" if st == "GECIKMIS" else ""))
    return render(ctx, "list.html", title="Satın Alma Ürünleri", crumb="Gelen Ürünler", tabs=TABS, tab_active="gelecek",
                  lst=lst, rows=rows, head_actions=head_actions(ctx), date_filter=True,
                  cols=[C("Sipariş no", "siparis"), C("Tedarikçi", "tedarikci"), C("Stok kodu", "kod"), C("Ürün adı"),
                        C("Toplam sipariş", num=True), C("Teslim alınan", num=True), C("Kalan", num=True),
                        C("Termin tarihi", "termin"), C("Durum"), C("İşlem")],
                  search_ph="Sipariş, tedarikçi, stok kodu, ürün",
                  filters=[("durum", "Termin", [("gecikmis", "Termini geçenler"), ("bugun", "Bugün gelmesi beklenenler")])],
                  intro="Henüz tamamı teslim alınmamış sipariş kalemleri termin tarihine göre listelenir. Kalan = Sipariş − Teslim alınan.")


def _insp_tab(ctx, key, title, where, mode, default_sort="-no"):
    ctx.require("gelen.satinalma")
    stmt = select(Inspection).where(Inspection.source == "SATINALMA", *where)
    stmt = date_range(ctx.request, stmt, Inspection.arrival_date)
    lst = Listing(ctx.request, stmt, insp_sort(), default_sort, insp_search(), db=ctx.db)
    return render(ctx, "list.html", title="Satın Alma Ürünleri", crumb="Gelen Ürünler", tabs=TABS, tab_active=key,
                  lst=lst, cols=insp_cols(mode), rows=insp_rows(ctx, lst.items, mode), head_actions=head_actions(ctx),
                  date_filter=True, search_ph="Stok kodu, ürün, sipariş, tedarikçi", intro=title)


@router.get("/gelen/satinalma/gkk-bekleyen")
def tab_gkk(ctx: Ctx = Depends(login_required)):
    return _insp_tab(ctx, "gkk", "Teslim alınmış ve kalite kontrol bekleyen teslimatlar.",
                     [Inspection.status == "BEKLIYOR"], "bekleyen", "tarih")


@router.get("/gelen/satinalma/stoga-alinabilir")
def tab_stock(ctx: Ctx = Depends(login_required)):
    return _insp_tab(ctx, "stok", "GKK tarafından kabul edilen ürünler. Harici sistemde stok girişini yaptıktan sonra işaretleyin.",
                     [Inspection.status.in_(["KABUL", "KISMI"]), Inspection.stock_entry_done.is_(False)], "stok", "kontrol")


@router.get("/gelen/satinalma/uygunsuz")
def tab_nonconf(ctx: Ctx = Depends(login_required)):
    return _insp_tab(ctx, "uygunsuz", "GKK'da reddedilen miktarı olan teslimatlar. Reddedilen miktar kullanılabilir stok değildir.",
                     [Inspection.rejected_qty > 0], "genel")


@router.get("/gelen/satinalma/tamamlanan")
def tab_done(ctx: Ctx = Depends(login_required)):
    return _insp_tab(ctx, "tamam", "GKK'sı tamamlanmış ve stok girişi yapılmış (veya tamamı reddedilmiş) teslimatlar.",
                     [or_(Inspection.status == "RET",
                          and_(Inspection.status.in_(["KABUL", "KISMI"]), Inspection.stock_entry_done.is_(True)))],
                     "genel", "-kontrol")


# ------------------------------------------------------------------ kalem detayı ve teslim alma
@router.get("/gelen/satinalma/kalem/{lid}")
def line_detail(lid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.satinalma")
    l = get_or_404(ctx.db, PurchaseLine, lid)
    return render(ctx, "purchase_line.html", title=f"Sipariş {l.order_no} – {l.stock_code}", l=l,
                  st=line_status(l), remaining=D(l.order_qty) - D(l.received_qty), ch=choices(ctx.db),
                  token=ctx.new_form_token(), today=today_local().isoformat(), values={})


@router.post("/gelen/satinalma/kalem/{lid}/teslim")
async def receive(lid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.satinalma", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    try:
        ctx.claim_form_token(form.get("form_token"))
        l = db.execute(select(PurchaseLine).where(PurchaseLine.id == lid).with_for_update()).scalar_one_or_none()
        if l is None:
            raise UserError("Sipariş kalemi bulunamadı.")
        if l.status != "ACIK":
            raise UserError("Bu sipariş kalemi açık değil; teslim alma yapılamaz.")
        qty = parse_decimal(form.get("miktar"), "Teslim alınan miktar")
        remaining = D(l.order_qty) - D(l.received_qty)
        over = qty - remaining if qty > remaining else D(0)
        arrival = parse_date(form.get("gelis_tarihi"), "Geliş tarihi")
        method = check_choice(form.get("gelis_sekli"), choices(db)["gelis"], "Geliş şekli")
        d = PurchaseDelivery(line_id=l.id, qty=qty, arrival_date=arrival, arrival_method=method,
                             waybill_no=clean(form.get("irsaliye"), 100), note=clean(form.get("aciklama"), 4000),
                             received_by=ctx.user.id)
        db.add(d)
        db.flush()
        photos = attach_photos(db, form, "urun_foto", ctx.user.id, "purchase_delivery", d.id,
                               get_setting(db, "gelen_urun_foto_sayisi"))
        l.received_qty = D(l.received_qty) + qty
        if D(l.received_qty) >= D(l.order_qty):
            l.status = "TESLIM_TAMAM"
        l.updated_at = utcnow()
        db.flush()
        insp = Inspection(source="SATINALMA", delivery_id=d.id, product_id=l.product_id, stock_code=l.stock_code,
                          product_name=l.stock_name, order_no=l.order_no, counterparty=l.supplier, qty=qty,
                          unit=l.unit, arrival_date=arrival)
        db.add(insp)
        db.flush()
    except UserError as e:
        db.rollback()
        l = get_or_404(db, PurchaseLine, lid)
        return render(ctx, "purchase_line.html", title=f"Sipariş {l.order_no} – {l.stock_code}", l=l,
                      st=line_status(l), remaining=D(l.order_qty) - D(l.received_qty), ch=choices(db),
                      token=form.get("form_token"), today=today_local().isoformat(), values=dict(form), error=str(e),
                      pending_photos=form.getlist("urun_foto"))
    ctx.audit("URUN_KABULU", "purchase_delivery", d.id, rec_no("TES", d.id), None,
              {"siparis": l.order_no, "kalem": l.line_key, "stok_kodu": l.stock_code, "miktar": qty,
               "gelis_tarihi": arrival, "gelis_sekli": method, "irsaliye": d.waybill_no,
               "toplam_teslim": l.received_qty, "fazla_teslim": over, "gkk_kaydi": rec_no("GKK", insp.id),
               "urun_fotografi": len(photos)})
    db.commit()
    msg = f"{fmt_num(qty)} {l.unit} teslim alındı ve {rec_no('GKK', insp.id)} numarasıyla GKK ekranına gönderildi."
    if over > 0:
        msg += f" Dikkat: sipariş miktarından {fmt_num(over)} {l.unit} fazla teslim alındı."
    return redirect(f"/gelen/satinalma/kalem/{lid}", ctx.request, msg, "warning" if over > 0 else "success")


# ------------------------------------------------------------------ Excel
@router.get("/gelen/satinalma/excel")
def excel_page(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.satinalma", "excel")
    pending = ctx.db.execute(select(ExcelUpload).where(ExcelUpload.kind == "SATINALMA",
                                                       ExcelUpload.status == "INCELEMEDE")).scalars().first()
    from ..utils import get_setting
    return render(ctx, "purchase_excel.html", title="Satın alma Excel yükleme", pending=pending,
                  cols_cfg=get_setting(ctx.db, "satinalma_excel_sutunlari"),
                  key_cfg=get_setting(ctx.db, "satinalma_anahtar_alanlari"), labels=purchase_excel.FIELD_LABELS)


@router.post("/gelen/satinalma/excel")
async def excel_upload(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.satinalma", "excel")
    form = await read_form(ctx)
    db = ctx.db
    pending = db.execute(select(ExcelUpload).where(ExcelUpload.kind == "SATINALMA",
                                                   ExcelUpload.status == "INCELEMEDE")).scalars().first()
    if pending:
        db.rollback()
        return redirect(f"/excel/{pending.id}", ctx.request,
                        "Karar bekleyen bir satın alma yüklemesi var. Önce onu tamamlayın veya iptal edin.", "warning")
    try:
        sf = await store_upload(db, form.get("dosya"), "satinalma_excel", ctx.user.id)
        up = purchase_excel.create_upload(db, sf, ctx.user)
    except UserError as e:
        db.rollback()
        return redirect("/gelen/satinalma/excel", ctx.request, str(e), "error")
    db.commit()
    return redirect(f"/excel/{up.id}")
