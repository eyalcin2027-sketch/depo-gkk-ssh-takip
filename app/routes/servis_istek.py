"""Parça İstekleri: SSH ister, yetkili onaylar, depo Malzeme Gönderimi'nden aynı kayıtla gönderir."""
from fastapi import APIRouter, Depends
from sqlalchemy import select

from ..models import User, utcnow
from ..models_servis import PartRequest, PartRequestItem, ServiceOrder
from ..security import Ctx, Forbidden, login_required
from ..utils import UserError, clean, fmt_date, fmt_dt, fmt_num, parse_date, parse_decimal, rec_no, today_local
from ..web import STATUS, C, Listing, R, badge, date_range, link, redirect, render
from .common import check_choice, choices, get_or_404, read_form
from .returns import active_product
from .servis_tanim import options, pick

router = APIRouter()
OPEN = ("ONAYLANDI", "KISMI")  # deponun göndereceği istekler
MAX_ROWS = 100


@router.get("/ssh/istek")
def request_list(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.istek")
    q = ctx.request.query_params
    stmt = date_range(ctx.request, select(PartRequest).join(User, PartRequest.staff_id == User.id), PartRequest.created_at, utc=True)
    if q.get("durum") in STATUS["istek"]:
        stmt = stmt.where(PartRequest.status == q["durum"])
    term = (q.get("q") or "").strip().upper()
    if term.startswith("PRC-") and term[4:].isdecimal():
        stmt = stmt.where(PartRequest.id == int(term[4:]))
        search = []
    else:
        search = [User.full_name, PartRequest.note]
    lst = Listing(ctx.request, stmt, {"tarih": PartRequest.id, "gerekli": PartRequest.needed_on, "personel": User.full_name}, "-tarih",
                  search, db=ctx.db)
    rows = [R([link(rec_no("PRC", r.id), f"/ssh/istek/{r.id}"), fmt_dt(r.created_at), r.staff.full_name,
               {"lines": [f"{i.product.stock_code} – {fmt_num(i.qty)} {i.unit}" for i in r.items[:5]]},
               rec_no("SRV", r.order_id), fmt_date(r.needed_on) if r.needed_on else "", badge("istek", r.status)]) for r in lst.items]
    actions = [("Yeni parça isteği", "/ssh/istek/yeni", "btn-primary")] if ctx.can("srv.istek", "olustur") else []
    return render(ctx, "list.html", title="Parça İstekleri", crumb="SSH – Teknik Servis", lst=lst, rows=rows, head_actions=actions,
                  date_filter=True, search_ph="Personel, açıklama veya PRC no",
                  filters=[("durum", "Durum", [(k, v[0]) for k, v in STATUS["istek"].items()])],
                  intro="Onaylanan istek depoya düşer; depo gönderince parça personelin SSH stoğuna eklenir.",
                  cols=[C("İstek no", "tarih"), C("Tarih"), C("SSH personeli", "personel"), C("Parçalar"), C("İş emri"),
                        C("Gerekli tarih", "gerekli"), C("Durum")])


def _form(ctx, token, values, items=None, error=None):
    return render(ctx, "servis_istek_form.html", title="Yeni Parça İsteği", token=token, values=values, items=items or [{}],
                  staff=options(ctx.db, "staff"), ch=choices(ctx.db), today=today_local().isoformat(), error=error)


@router.get("/ssh/istek/yeni")
def request_new(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.istek", "olustur")
    values = {"personel": ctx.user.id}
    oid = ctx.request.query_params.get("is_emri") or ""
    o = ctx.db.get(ServiceOrder, int(oid)) if oid.isdecimal() else None
    if o is not None:
        values = {"is_emri": rec_no("SRV", o.id), "personel": ctx.user.id if any(u.id == ctx.user.id for u in o.team) else o.staff_id or ctx.user.id}
    return _form(ctx, ctx.new_form_token(), values)


@router.post("/ssh/istek/yeni")
async def request_create(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.istek", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    raw = [{k: form.get(f"{k}_{i}") or "" for k in ("kod", "miktar", "birim")} for i in range(MAX_ROWS)]
    raw = [x for x in raw if x["kod"].strip() or x["miktar"].strip()]
    try:
        ctx.claim_form_token(form.get("form_token"))
        r = PartRequest(staff_id=pick(db, "staff", form.get("personel"), "SSH personeli", True),
                        order_id=pick(db, "order", form.get("is_emri"), "İş emri"),
                        needed_on=parse_date(form.get("gerekli_tarih"), "Gerekli tarih", required=False),
                        note=clean(form.get("aciklama"), 4000), created_by=ctx.user.id, status="BEKLIYOR")
        if r.order_id and db.get(ServiceOrder, r.order_id).closed_at:
            raise UserError("Kapalı iş emri için parça istenemez.")
        if not raw:
            raise UserError("En az bir parça satırı girilmelidir.")
        db.add(r)
        db.flush()
        seen = set()
        for n, it in enumerate(raw, 1):
            try:
                p = active_product(db, it["kod"])
                qty = parse_decimal(it["miktar"], "Miktar")
                unit = check_choice(clean(it["birim"], 30), choices(db)["birimler"], "Birim")
            except UserError as e:
                raise UserError(f"{n}. satır: {e}")
            if p.id in seen:
                raise UserError(f"{n}. satır: {p.stock_code} birden fazla kez girilmiş. Miktarı tek satırda toplayın.")
            seen.add(p.id)
            db.add(PartRequestItem(request_id=r.id, product_id=p.id, unit=unit, qty=qty, shipped_qty=0))
        db.flush()
    except UserError as e:
        db.rollback()
        return _form(ctx, form.get("form_token"), dict(form), raw, str(e))
    ctx.audit("PARCA_ISTEGI", "srv_part_request", r.id, rec_no("PRC", r.id), None,
              {"personel": r.staff.full_name, "is_emri": rec_no("SRV", r.order_id), "parcalar": _lines(r)})
    db.commit()
    return redirect(f"/ssh/istek/{r.id}", ctx.request, f"Parça isteği {rec_no('PRC', r.id)} onaya gönderildi.")


def _lines(r):
    return [{"stok_kodu": i.product.stock_code, "istenen": i.qty, "onaylanan": i.approved_qty, "gonderilen": i.shipped_qty,
             "birim": i.unit} for i in r.items]


def _can_cancel(ctx, r):
    return r.status == "BEKLIYOR" and (ctx.user.id in (r.created_by, r.staff_id) or ctx.can("srv.istek", "onayla"))


@router.get("/ssh/istek/{rid}")
def request_detail(rid: int, ctx: Ctx = Depends(login_required)):
    ctx.require_any([("srv.istek", "goruntule"), ("giden.malzeme", "goruntule")])
    r = get_or_404(ctx.db, PartRequest, rid)
    return render(ctx, "servis_istek_detay.html", title=f"Parça isteği {rec_no('PRC', r.id)}", r=r,
                  can_decide=r.status == "BEKLIYOR" and ctx.can("srv.istek", "onayla"), can_cancel=_can_cancel(ctx, r),
                  can_ship=r.status in OPEN and ctx.can("giden.malzeme", "olustur"),
                  can_close=r.status in OPEN and ctx.can("srv.istek", "onayla"))


@router.post("/ssh/istek/{rid}/karar")
async def request_decide(rid: int, ctx: Ctx = Depends(login_required)):
    """karar: onay | ret | iptal (onaydan önce) | kapat (onaydan sonra kalanı göndermeden)."""
    form = await read_form(ctx)
    db = ctx.db
    r = get_or_404(db, PartRequest, rid)
    what, url = form.get("karar"), f"/ssh/istek/{rid}"
    if what == "iptal":
        if r.status == "BEKLIYOR" and not _can_cancel(ctx, r):
            raise Forbidden("Bu isteği yalnızca isteyen veya onay yetkisi olan iptal edebilir.")
    else:
        ctx.require("srv.istek", "onayla")
    before = {"durum": STATUS["istek"][r.status][0], "parcalar": _lines(r)}
    note = clean(form.get("not"), 2000)
    try:
        if str(r.version) != form.get("version") or r.status not in (OPEN if what == "kapat" else ("BEKLIYOR",)):
            raise UserError("Bu istek siz sayfayı açtıktan sonra değiştirildi. Güncel durumunu kontrol edin.")
        if what == "onay":
            for i in r.items:
                i.approved_qty = parse_decimal(form.get(f"onay_{i.id}"), f"{i.product.stock_code} onaylanan miktar", allow_zero=True)
            if not any(i.approved_qty for i in r.items):
                raise UserError("Hiçbir parça onaylanmadı. İsteği reddetmek için Reddet'i kullanın.")
            r.status, msg = "ONAYLANDI", "İstek onaylandı ve depoya iletildi."
        elif what in ("ret", "kapat"):
            if not note:
                raise UserError("Neden yazılmalıdır.")
            r.status, msg = ("RET", "İstek reddedildi.") if what == "ret" else ("KAPATILDI", "İstek kapatıldı, kalan parçalar gönderilmeyecek.")
        elif what == "iptal":
            r.status, msg = "IPTAL", "İstek iptal edildi."
        else:
            raise UserError("Geçersiz karar.")
    except UserError as e:
        db.rollback()
        return redirect(url, ctx.request, str(e), "error")
    if what == "kapat":  # onaylayan ve onay tarihi korunur, kapatan işlem geçmişindedir
        r.decision_note = f"{r.decision_note}\nKapatma nedeni: {note}".strip()
    else:
        r.decided_by, r.decided_at, r.decision_note = ctx.user.id, utcnow(), note
    db.flush()
    ctx.audit("PARCA_ISTEGI_KARAR", "srv_part_request", r.id, rec_no("PRC", r.id), before,
              {"durum": STATUS["istek"][r.status][0], "parcalar": _lines(r), "not": note})
    db.commit()
    return redirect(url, ctx.request, msg)
