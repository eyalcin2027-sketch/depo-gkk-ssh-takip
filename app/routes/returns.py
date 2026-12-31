"""Gelen Ürünler / İade Ürünleri."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, or_, select

from ..db import text_has
from ..files import attach_photos
from ..models import Customer, Inspection, Product, ReturnReceipt
from ..security import Ctx, login_required
from ..utils import UserError, clean, fmt_date, fmt_num, get_setting, parse_date, parse_decimal, rec_no, today_local
from ..web import C, Listing, R, badge, date_range, link, redirect, render
from .common import check_choice, choices, get_or_404, read_form
from .gkk import insp_cols, insp_rows, insp_search, insp_sort

router = APIRouter()

TABS = [("Yeni İade Kaydı", "/gelen/iade/yeni", "yeni"), ("İade Kayıtları", "/gelen/iade/kayitlar", "kayit"),
        ("Stoğa Alınabilir", "/gelen/iade/stoga-alinabilir", "stok")]


def active_product(db, code):
    code = (code or "").strip()
    if " – " in code:
        code = code.split(" – ", 1)[0].strip()
    if not code:
        raise UserError("Stok kodu zorunludur.")
    p = db.execute(select(Product).where(Product.stock_code == code)).scalar_one_or_none()
    if p is None:
        raise UserError(f"{code} stok kodu ürün tanımlarında bulunamadı.")
    if not p.is_active:
        raise UserError(f"{code} pasif bir ürün; yeni işlemlerde seçilemez.")
    return p


@router.get("/api/urunler")
def product_search(ctx: Ctx = Depends(login_required)):
    ctx.require_any([("gelen.iade", "olustur"), ("giden.malzeme", "olustur"), ("srv.servis", "duzenle"), ("srv.stok", "olustur"),
                     ("srv.istek", "olustur"), ("gelen.ssh", "olustur")])
    q = (ctx.request.query_params.get("q") or "").strip()
    stmt = select(Product).where(Product.is_active.is_(True))
    if q:
        stmt = stmt.where(or_(text_has(Product.stock_code, q), text_has(Product.name, q)))
    items = ctx.db.execute(stmt.order_by(func.upper(Product.stock_code) != q.upper(), Product.stock_code).limit(30)).scalars().all()
    ctx.db.rollback()
    prices = ctx.can("srv.servis", "duzenle")
    return [{"kod": p.stock_code, "ad": p.name}
            | ({"fiyat": fmt_num(p.sell_price), "doviz": p.currency} if prices and p.sell_price is not None else {}) for p in items]


@router.get("/gelen/iade")
def home(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.iade")
    return redirect("/gelen/iade/yeni" if ctx.can("gelen.iade", "olustur") else "/gelen/iade/kayitlar")


def _form(ctx, token, values=None, error=None, pending_photos=None):
    customers = ctx.db.execute(select(Customer.name).where(Customer.is_active.is_(True)).order_by(Customer.name)).scalars().all()
    return render(ctx, "return_form.html", title="İade Ürünleri", tabs=TABS, token=token, values=values or {},
                  ch=choices(ctx.db), customers=customers, today=today_local().isoformat(), error=error,
                  pending_photos=pending_photos or [])


@router.get("/gelen/iade/yeni")
def new_form(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.iade", "olustur")
    return _form(ctx, ctx.new_form_token())


@router.post("/gelen/iade/yeni")
async def create(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.iade", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    try:
        ctx.claim_form_token(form.get("form_token"))
        who = clean(form.get("iade_eden"), 300)
        if not who:
            raise UserError("İade eden firma veya kişi zorunludur.")
        p = active_product(db, form.get("stok_kodu"))
        qty = parse_decimal(form.get("miktar"), "İade edilen miktar")
        arrival = parse_date(form.get("gelis_tarihi"), "Geliş tarihi")
        method = check_choice(form.get("gelis_sekli"), choices(db)["gelis"], "Geliş şekli")
        unit = clean(form.get("birim"), 30)
        if unit:
            check_choice(unit, choices(db)["birimler"], "Ölçü birimi")
        r = ReturnReceipt(returned_by=who, product_id=p.id, stock_code=p.stock_code, product_name=p.name, qty=qty,
                          unit=unit, arrival_date=arrival, arrival_method=method,
                          reason=clean(form.get("neden"), 4000), waybill_no=clean(form.get("irsaliye"), 100),
                          note=clean(form.get("aciklama"), 4000), received_by=ctx.user.id)
        db.add(r)
        db.flush()
        photos = attach_photos(db, form, "urun_foto", ctx.user.id, "return_receipt", r.id,
                               get_setting(db, "gelen_urun_foto_sayisi"))
        insp = Inspection(source="IADE", return_id=r.id, product_id=p.id, stock_code=p.stock_code, product_name=p.name,
                          counterparty=who, qty=qty, unit=unit, arrival_date=arrival)
        db.add(insp)
        db.flush()
    except UserError as e:
        db.rollback()
        return _form(ctx, form.get("form_token"), dict(form), str(e), form.getlist("urun_foto"))
    ctx.audit("URUN_KABULU", "return_receipt", r.id, rec_no("IAD", r.id), None,
              {"kategori": "İade", "iade_eden": who, "stok_kodu": p.stock_code, "miktar": qty, "gelis_tarihi": arrival,
               "gkk_kaydi": rec_no("GKK", insp.id), "urun_fotografi": len(photos)})
    db.commit()
    return redirect(f"/gelen/iade/{r.id}", ctx.request,
                    f"İade kaydedildi ve {rec_no('GKK', insp.id)} numarasıyla GKK ekranına gönderildi.")


@router.get("/gelen/iade/kayitlar")
def records(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.iade")
    stmt = date_range(ctx.request, select(ReturnReceipt), ReturnReceipt.arrival_date)
    lst = Listing(ctx.request, stmt, {"no": ReturnReceipt.id, "tarih": ReturnReceipt.arrival_date,
                                      "kod": ReturnReceipt.stock_code},
                  "-no", [ReturnReceipt.returned_by, ReturnReceipt.stock_code, ReturnReceipt.product_name], db=ctx.db)
    rows = [R([link(rec_no("IAD", r.id), f"/gelen/iade/{r.id}"), r.returned_by, r.stock_code, r.product_name,
               f"{fmt_num(r.qty)} {r.unit}".strip(), fmt_date(r.arrival_date),
               badge("insp", r.inspection.status) if r.inspection else None]) for r in lst.items]
    return render(ctx, "list.html", title="İade Ürünleri", crumb="Gelen Ürünler", tabs=TABS, tab_active="kayit",
                  lst=lst, rows=rows, date_filter=True, search_ph="İade eden, stok kodu, ürün",
                  cols=[C("İade no", "no"), C("İade eden"), C("Stok kodu", "kod"), C("Ürün adı"), C("Miktar", num=True),
                        C("Geliş tarihi", "tarih"), C("GKK durumu")])


@router.get("/gelen/iade/stoga-alinabilir")
def stock_tab(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.iade")
    stmt = select(Inspection).where(Inspection.source == "IADE", Inspection.status.in_(["KABUL", "KISMI"]),
                                    Inspection.stock_entry_done.is_(False))
    lst = Listing(ctx.request, stmt, insp_sort(), "kontrol", insp_search(), db=ctx.db)
    return render(ctx, "list.html", title="İade Ürünleri", crumb="Gelen Ürünler", tabs=TABS, tab_active="stok",
                  lst=lst, rows=insp_rows(ctx, lst.items, "stok"), cols=insp_cols("stok"),
                  intro="GKK tarafından kabul edilen iade ürünleri. Harici sistemde stok girişini yaptıktan sonra işaretleyin.")


@router.get("/gelen/iade/{rid}")
def detail(rid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.iade")
    r = get_or_404(ctx.db, ReturnReceipt, rid)
    return render(ctx, "return_detail.html", title=f"İade {rec_no('IAD', r.id)}", r=r, tabs=TABS)
