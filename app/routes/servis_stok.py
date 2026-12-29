"""SSH parça stoğu ekranları: Depo (bakiye) ve Stok İşlemleri."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, or_, select

from ..models import Product
from ..models_servis import StockMove
from ..security import Ctx, login_required
from ..services.parca_stok import KINDS, MANUAL, balance, ledger, move, places
from ..utils import UserError, clean, fmt_date, fmt_num, parse_date, parse_decimal, rec_no, today_local
from ..web import C, Listing, R, date_range, link, redirect, render
from .common import read_form
from .returns import active_product

router = APIRouter()
INTRO = "SSH deposu ve SSH personelinin üzerindeki parçalar. Fabrikanın ana stoğu ERP'dedir, burada tutulmaz."


@router.get("/ssh/stok")
def stock(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.depo")
    db, q = ctx.db, ctx.request.query_params
    names = dict(places(db, only_active=False))
    led = ledger()
    total = func.sum(led.c.qty)
    stmt = (select(led.c.place, Product.id, Product.stock_code, Product.name, Product.unit, total.label("qty"))
            .join(Product, Product.id == led.c.product_id)
            .group_by(led.c.place, Product.id, Product.stock_code, Product.name, Product.unit).having(func.abs(total) > 0.0005))
    if q.get("yer") in names:
        stmt = stmt.where(led.c.place == q["yer"])
    lst = Listing(ctx.request, stmt, {"kod": Product.stock_code, "ad": Product.name, "yer": [led.c.place, Product.stock_code]}, "yer",
                  [Product.stock_code, Product.name], db=db)
    rows = [R([names.get(x.place, x.place), link(x.stock_code, f"/ssh/stok/islemler?q={x.stock_code}") if ctx.can("srv.stok") else x.stock_code,
               x.name, fmt_num(x.qty), x.unit]) for x in lst.items]
    actions = [("Stok işlemi yap", "/ssh/stok/yeni", "btn-primary")] if ctx.can("srv.stok", "olustur") else []
    return render(ctx, "list.html", title="Depo (SSH Parça Stoğu)", crumb="SSH – Teknik Servis", lst=lst, rows=rows, intro=INTRO,
                  head_actions=actions, search_ph="Stok kodu veya ad", filters=[("yer", "Yer", places(db))], empty="Stokta parça yok.",
                  cols=[C("Yer", "yer"), C("Stok kodu", "kod"), C("Ürün adı", "ad"), C("Miktar", num=True), C("Birim")])


@router.get("/ssh/stok/islemler")
def moves(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.stok")
    db, q = ctx.db, ctx.request.query_params
    names = dict(places(db, only_active=False))
    stmt = date_range(ctx.request, select(StockMove).join(Product, StockMove.product_id == Product.id), StockMove.move_date)
    if q.get("tur") in KINDS:
        stmt = stmt.where(StockMove.kind == q["tur"])
    if q.get("yer") in names:
        stmt = stmt.where(or_(StockMove.from_key == q["yer"], StockMove.to_key == q["yer"]))
    lst = Listing(ctx.request, stmt, {"tarih": [StockMove.move_date, StockMove.id]}, "-tarih",
                  [Product.stock_code, Product.name, StockMove.note], db=db)
    rows = [R([rec_no("STK", m.id), fmt_date(m.move_date), KINDS.get(m.kind, m.kind), m.product.stock_code, m.product.name,
               f"{fmt_num(m.qty)} {m.product.unit}".strip(), names.get(m.from_key, ""), names.get(m.to_key, ""),
               link(rec_no("SRV", m.line.order_id), f"/ssh/servis/{m.line.order_id}") if m.line else "", m.creator.full_name, m.note])
            for m in lst.items]
    actions = [("Yeni stok işlemi", "/ssh/stok/yeni", "btn-primary")] if ctx.can("srv.stok", "olustur") else []
    return render(ctx, "list.html", title="Stok İşlemleri", crumb="SSH – Teknik Servis", lst=lst, rows=rows, head_actions=actions,
                  date_filter=True, search_ph="Stok kodu, ad, açıklama",
                  filters=[("tur", "İşlem", list(KINDS.items())), ("yer", "Yer", places(db))],
                  intro="Malzeme gönderimi ve iş emrinde kullanılan parçalar kendiliğinden işlenir. Hareketler silinmez, ters işlemle düzeltilir.",
                  cols=[C("İşlem no"), C("Tarih", "tarih"), C("İşlem adı"), C("Stok kodu"), C("Ürün adı"), C("Miktar", num=True),
                        C("Çıkan yer"), C("Giren yer"), C("İş emri"), C("Kullanıcı"), C("Açıklama")])


def _form(ctx, token, values, error=None):
    return render(ctx, "servis_stok.html", title="Yeni Stok İşlemi", token=token, values=values, error=error, places=places(ctx.db),
                  kinds=[(k, KINDS[k]) for k in MANUAL], today=today_local().isoformat(), intro=INTRO)


@router.get("/ssh/stok/yeni")
def move_new(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.stok", "olustur")
    return _form(ctx, ctx.new_form_token(), dict(ctx.request.query_params))


@router.post("/ssh/stok/yeni")
async def move_create(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.stok", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    try:
        ctx.claim_form_token(form.get("form_token"))
        kind = form.get("kind")
        if kind not in MANUAL:
            raise UserError("İşlem türü seçilmelidir.")
        names = dict(places(db))
        src = form.get("from_key") or "" if kind in ("CIKIS", "TRANSFER") else ""
        dst = form.get("to_key") or "" if kind != "CIKIS" else ""
        if kind in ("CIKIS", "TRANSFER") and src not in names:
            raise UserError("Çıkan yer seçilmelidir.")
        if kind != "CIKIS" and dst not in names:
            raise UserError("Giren yer seçilmelidir.")
        if src and src == dst:
            raise UserError("Çıkan ve giren yer aynı olamaz.")
        note = clean(form.get("note"), 2000)
        if kind == "CIKIS" and not note:
            raise UserError("Stok çıkışında açıklama (neden) zorunludur.")
        p = active_product(db, form.get("stock_code"))
        m = move(db, ctx.user.id, kind, p, parse_decimal(form.get("qty"), "Miktar"), src, dst,
                 parse_date(form.get("move_date"), "Tarih"), note)
        left = {names[k]: str(balance(db, k, p.id)) for k in (src, dst) if k}
    except UserError as e:
        db.rollback()
        return _form(ctx, form.get("form_token"), dict(form), str(e))
    ctx.audit("SERVIS_STOK", "srv_stock_move", m.id, rec_no("STK", m.id), None,
              {"islem": KINDS[kind], "stok_kodu": p.stock_code, "miktar": m.qty, "cikan": names.get(src), "giren": names.get(dst), "bakiye": left})
    db.commit()
    return redirect("/ssh/stok/islemler", ctx.request, f"{KINDS[kind]} kaydedildi.")
