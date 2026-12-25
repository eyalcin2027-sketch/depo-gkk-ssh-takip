"""Giden Ürünler: SSH ürün gönderimi, SSH personeline malzeme, atık ve hurda gönderimleri."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from ..files import attach_pending
from ..models import (MaterialShipment, MaterialShipmentItem, ScrapShipment, ScrapType, SshReceipt, SshShipment,
                      User, WasteShipment, WasteType)
from ..models_servis import PartRequest
from ..security import Ctx, Forbidden, login_required
from ..utils import (UserError, clean, compute_total, fmt_date, fmt_dt, fmt_money, fmt_num, get_setting, parse_date,
                     parse_decimal, rec_no, today_local)
from ..web import C, Listing, R, badge, date_range, link, redirect, render
from ..services.parca_stok import move, to_product_unit
from .common import check_choice, choices, get_or_404, read_form
from .returns import active_product
from .servis import close_after_shipment
from .servis_istek import OPEN
from .ssh import ssh_no, ssh_staff

router = APIRouter()


def tabs(base):
    return [("Yeni Gönderim", f"{base}/yeni", "yeni"), ("Gönderim Kayıtları", f"{base}/kayitlar", "kayit")]


SSH_TABS = [("Sevke Hazır", "/giden/ssh/hazir", "hazir")] + tabs("/giden/ssh")
MAT_TABS = [("Parça İstekleri", "/giden/malzeme/istekler", "istek")] + tabs("/giden/malzeme")
NOT_READY = "Bu ürün SSH'de işlemde. SSH \"Sevke hazır\" yapmadan gönderilemez."


# ================================================================== SSH ürün gönderimi
@router.get("/giden/ssh")
def ssh_home(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.ssh")
    return redirect("/giden/ssh/hazir")


@router.get("/giden/ssh/hazir")
def ssh_ready(ctx: Ctx = Depends(login_required)):
    """SSH'nin işini bitirdiği, deponun göndereceği ürünler."""
    ctx.require("giden.ssh")
    stmt = select(SshReceipt).where(SshReceipt.status == "ACIK", SshReceipt.ready_at.is_not(None))
    lst = Listing(ctx.request, stmt, {"tarih": SshReceipt.ready_at, "seri": SshReceipt.serial_no}, "tarih",
                  [SshReceipt.serial_no, SshReceipt.product_name, SshReceipt.product_code], db=ctx.db)
    can = ctx.can("giden.ssh", "olustur")
    rows = [R([link(ssh_no(r), f"/ssh/kayit/{r.id}"), r.customer.name, r.product_name, r.serial_no, fmt_date(r.arrival_date),
               fmt_dt(r.ready_at), r.ready_user.full_name if r.ready_user else "", rec_no("SRV", r.order_id),
               link("Gönder", f"/giden/ssh/yeni?kayit={r.id}") if can else ""]) for r in lst.items]
    return render(ctx, "list.html", title="SSH Ürün Gönderimi", crumb="SSH / Giden", tabs=SSH_TABS, tab_active="hazir", lst=lst, rows=rows,
                  intro="SSH'nin işini bitirdiği ürünler. Gönderince SSH iş emri kendiliğinden kapanır.",
                  empty="Sevke hazır ürün yok.", search_ph="Seri no, ürün",
                  cols=[C("SSH no"), C("Müşteri"), C("Ürün"), C("Seri no", "seri"), C("Geliş tarihi"), C("Hazır olma", "tarih"),
                        C("Hazırlayan"), C("İş emri"), C("İşlem")])


def _ssh_form(ctx, token, values=None, error=None):
    db = ctx.db
    open_items = db.execute(select(SshReceipt).where(
        SshReceipt.status == "ACIK", SshReceipt.order_id.is_(None) | SshReceipt.ready_at.is_not(None)).order_by(SshReceipt.arrival_date)).scalars().all()
    sel = None
    kid = (values or {}).get("kayit") or ctx.request.query_params.get("kayit")
    if kid:
        try:
            sel = db.get(SshReceipt, int(kid))
        except ValueError:
            sel = None
    opts = [(r.id, f"{ssh_no(r)} · {r.customer.name} · {r.product_name} · SN {r.serial_no}") for r in open_items]
    return render(ctx, "ssh_ship_form.html", title="SSH Ürün Gönderimi", tabs=SSH_TABS, token=token,
                  values=values or {}, opts=opts, sel=sel, ch=choices(db), today=today_local().isoformat(), error=error, not_ready=NOT_READY)


@router.get("/giden/ssh/yeni")
def ssh_new(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.ssh", "olustur")
    return _ssh_form(ctx, ctx.new_form_token())


@router.post("/giden/ssh/yeni")
async def ssh_create(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.ssh", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    try:
        ctx.claim_form_token(form.get("form_token"))
        try:
            rid = int(form.get("kayit") or 0)
        except ValueError:
            rid = 0
        r = db.execute(select(SshReceipt).where(SshReceipt.id == rid).with_for_update()).scalar_one_or_none()
        if r is None:
            raise UserError("Gönderilecek SSH ürün kaydını seçin.")
        if r.status != "ACIK" or r.shipment is not None:
            raise UserError("Bu SSH kaydı daha önce gönderilmiş ve kapatılmış. Tamamlanmış kayıttan yeniden gönderim oluşturulamaz.")
        if r.order_id and not r.ready_at:
            raise UserError(NOT_READY)
        ship_date = parse_date(form.get("gonderim_tarihi"), "Gönderim tarihi")
        if ship_date < r.arrival_date:
            raise UserError("Gönderim tarihi geliş tarihinden önce olamaz.")
        recipient = clean(form.get("alici"), 300)
        if not recipient:
            raise UserError("Gönderilen firma veya kişi zorunludur.")
        method = check_choice(form.get("gonderim_sekli"), choices(db)["gonderim"], "Gönderim şekli")
        days = (ship_date - r.arrival_date).days
        s = SshShipment(receipt_id=r.id, ship_date=ship_date, recipient=recipient, method=method,
                        waybill_no=clean(form.get("irsaliye"), 100), tracking_no=clean(form.get("kargo"), 100),
                        note=clean(form.get("aciklama"), 4000), days_in_factory=days, created_by=ctx.user.id)
        db.add(s)
        r.status = "GONDERILDI"
        db.flush()
    except UserError as e:
        db.rollback()
        return _ssh_form(ctx, form.get("form_token"), dict(form), str(e))
    ctx.audit("URUN_GONDERIMI", "ssh_shipment", s.id, ssh_no(r), {"durum": "Açık"},
              {"durum": "Gönderildi", "gonderim_tarihi": ship_date, "alici": recipient, "fabrikada_gun": days})
    closed = close_after_shipment(ctx, r)
    db.commit()
    return redirect(f"/ssh/kayit/{r.id}", ctx.request,
                    f"SSH ürünü gönderildi, kayıt kapatıldı. Fabrikada kalma süresi: {days} gün."
                    + (f" {rec_no('SRV', closed.id)} iş emri kapandı." if closed else ""))


@router.get("/giden/ssh/kayitlar")
def ssh_records(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.ssh")
    stmt = date_range(ctx.request, select(SshShipment).join(SshReceipt), SshShipment.ship_date)
    lst = Listing(ctx.request, stmt, {"tarih": [SshShipment.ship_date, SshShipment.id]}, "-tarih",
                  [SshReceipt.serial_no, SshReceipt.product_code, SshShipment.recipient], db=ctx.db)
    rows = [R([link(ssh_no(s.receipt), f"/ssh/kayit/{s.receipt_id}"), s.receipt.customer.name, s.receipt.product_name,
               s.receipt.serial_no, fmt_date(s.ship_date), s.recipient, s.method, s.tracking_no or None,
               s.days_in_factory]) for s in lst.items]
    return render(ctx, "list.html", title="SSH Ürün Gönderimi", crumb="SSH / Giden", tabs=SSH_TABS,
                  tab_active="kayit", lst=lst, rows=rows, date_filter=True, search_ph="Seri no, ürün kodu, alıcı",
                  cols=[C("SSH no"), C("Müşteri"), C("Ürün"), C("Seri no"), C("Gönderim tarihi", "tarih"), C("Gönderilen"),
                        C("Gönderim şekli"), C("Kargo takip"), C("Fabrikada (gün)", num=True)])


# ================================================================== SSH personeline malzeme
@router.get("/giden/malzeme")
def mat_home(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.malzeme")
    return redirect("/giden/malzeme/istekler")


@router.get("/giden/malzeme/istekler")
def mat_requests(ctx: Ctx = Depends(login_required)):
    """Onaylanmış, deponun göndereceği parça istekleri."""
    ctx.require("giden.malzeme")
    stmt = (select(PartRequest).join(User, PartRequest.staff_id == User.id).where(PartRequest.status.in_(OPEN)))
    lst = Listing(ctx.request, stmt, {"tarih": PartRequest.decided_at, "gerekli": PartRequest.needed_on}, "tarih",
                  [User.full_name, PartRequest.note], db=ctx.db)
    can = ctx.can("giden.malzeme", "olustur")
    rows = [R([link(rec_no("PRC", r.id), f"/ssh/istek/{r.id}"), r.staff.full_name,
               {"lines": [f"{i.product.stock_code} – {fmt_num(i.remaining)} {i.unit}" for i in r.items if i.remaining]},
               fmt_date(r.needed_on) if r.needed_on else "", fmt_dt(r.decided_at), r.decider.full_name if r.decider else "",
               badge("istek", r.status), link("Gönder", f"/giden/malzeme/yeni?istek={r.id}") if can else ""]) for r in lst.items]
    return render(ctx, "list.html", title="SSH Personeline Malzeme Gönderimi", crumb="SSH / Giden", tabs=MAT_TABS, tab_active="istek",
                  lst=lst, rows=rows, intro="Onaylanan ve gönderilmeyi bekleyen parça istekleri.", empty="Gönderilecek parça isteği yok.",
                  search_ph="Personel, açıklama",
                  cols=[C("İstek no"), C("SSH personeli"), C("Gönderilecek parçalar"), C("Gerekli tarih", "gerekli"),
                        C("Onay tarihi", "tarih"), C("Onaylayan"), C("Durum"), C("İşlem")])


def _open_request(db, rid):
    r = db.get(PartRequest, int(rid)) if str(rid or "").isdecimal() else None
    if r is None or r.status not in OPEN:
        raise UserError("Bu parça isteği gönderim beklemiyor. Listeyi yenileyip durumunu kontrol edin.")
    return r


def _mat_form(ctx, token, values=None, items=None, error=None, req=None):
    staff = ssh_staff(ctx.db)
    return render(ctx, "material_form.html", title="SSH Personeline Malzeme Gönderimi", tabs=MAT_TABS, req=req,
                  token=token, values=values or {}, items=items or [{}], staff=[(u.id, u.full_name) for u in staff],
                  ch=choices(ctx.db), today=today_local().isoformat(), error=error)


@router.get("/giden/malzeme/yeni")
def mat_new(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.malzeme", "olustur")
    req = None
    if ctx.request.query_params.get("istek"):
        try:
            req = _open_request(ctx.db, ctx.request.query_params["istek"])
        except UserError as e:
            return redirect("/giden/malzeme/istekler", ctx.request, str(e), "error")
    items = [{"kod": f"{i.product.stock_code} – {i.product.name}", "miktar": fmt_num(i.remaining), "birim": i.unit}
             for i in req.items if i.remaining] if req else None
    return _mat_form(ctx, ctx.new_form_token(), {"personel": req.staff_id} if req else None, items, req=req)


@router.post("/giden/malzeme/yeni")
async def mat_create(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.malzeme", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    raw_items = []
    for i in range(100):
        k = form.get(f"kod_{i}")
        if k is None:
            continue
        if not k.strip() and not (form.get(f"miktar_{i}") or "").strip():
            continue
        raw_items.append({"kod": k, "miktar": form.get(f"miktar_{i}"), "birim": form.get(f"birim_{i}")})
    req = None
    try:
        ctx.claim_form_token(form.get("form_token"))
        try:
            staff = db.get(User, int(form.get("personel") or 0))
        except ValueError:
            staff = None
        if staff is None or not staff.is_ssh_staff or not staff.is_active:
            raise UserError("Malzemeyi alan SSH personeli seçilmelidir.")
        if form.get("istek"):
            req = _open_request(db, form["istek"])
            if req.staff_id != staff.id:
                raise UserError(f"Bu istek {req.staff.full_name} için onaylandı; malzemeyi alan personel değiştirilemez.")
        wanted = {i.product_id: i for i in req.items} if req else {}
        ship_date = parse_date(form.get("gonderim_tarihi"), "Gönderim tarihi")
        method = check_choice(form.get("gonderim_sekli"), choices(db)["gonderim"], "Gönderim şekli")
        if not raw_items:
            raise UserError("En az bir malzeme satırı girilmelidir.")
        ms = MaterialShipment(staff_id=staff.id, ship_date=ship_date, method=method,
                              waybill_no=clean(form.get("irsaliye"), 100), note=clean(form.get("aciklama"), 4000),
                              created_by=ctx.user.id, request_id=req.id if req else None)
        db.add(ms)
        db.flush()
        seen = set()
        lines = []
        no_stock = []
        for n, it in enumerate(raw_items, 1):
            try:
                p = active_product(db, it["kod"])
                qty = parse_decimal(it["miktar"], "Gönderilen miktar")
            except UserError as e:
                raise UserError(f"{n}. satır: {e}")
            if p.id in seen:
                raise UserError(f"{n}. satır: {p.stock_code} aynı gönderimde birden fazla kez girilmiş. Miktarı tek satırda toplayın.")
            seen.add(p.id)
            unit = clean(it["birim"], 30)
            if unit:
                check_choice(unit, choices(db)["birimler"], "Ölçü birimi")
            if req:
                w = wanted.get(p.id)
                if w is None or unit != w.unit or qty > w.remaining:
                    raise UserError(f"{n}. satır: {p.stock_code} için istekte onaylanan kalan miktar "
                                    f"{fmt_num(w.remaining) + ' ' + w.unit if w else '0'}. Fazlası veya başka parça için ayrı gönderim yapın.")
                w.shipped_qty += qty
            db.add(MaterialShipmentItem(shipment_id=ms.id, product_id=p.id, stock_code=p.stock_code,
                                        product_name=p.name, qty=qty, unit=unit))
            lines.append({"stok_kodu": p.stock_code, "miktar": qty, "birim": unit})
            stock_qty = to_product_unit(db, p, qty, unit)  # parça personelin SSH stoğuna eklenir
            if stock_qty is None:
                no_stock.append(f"{p.stock_code} ({unit} → {p.unit})")
            else:
                move(db, ctx.user.id, "MALZEME", p, stock_qty, dst=f"P:{staff.id}", date=ship_date, note=rec_no("MLZ", ms.id))
        if req:
            req.status = "KISMI" if any(i.remaining for i in req.items) else "GONDERILDI"
            flag_modified(req, "status")  # durum aynı kalsa da sürüm artsın (eş zamanlı gönderim koruması)
        db.flush()
    except UserError as e:
        db.rollback()
        return _mat_form(ctx, form.get("form_token"), dict(form), raw_items or [{}], str(e), req)
    ctx.audit("URUN_GONDERIMI", "material_shipment", ms.id, rec_no("MLZ", ms.id), None,
              {"kategori": "SSH personeline malzeme", "personel": staff.full_name, "tarih": ship_date, "kalemler": lines}
              | ({"parca_istegi": rec_no("PRC", req.id)} if req else {}))
    db.commit()
    return redirect(f"/giden/malzeme/{ms.id}", ctx.request, f"Malzeme gönderimi {rec_no('MLZ', ms.id)} kaydedildi."
                    + (f" Birimi çevrilemediği için SSH stoğuna eklenmeyenler: {', '.join(no_stock)}. Stok İşlemleri'nden elle girin."
                       if no_stock else ""), "warning" if no_stock else "success")


@router.get("/giden/malzeme/kayitlar")
def mat_records(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.malzeme")
    stmt = date_range(ctx.request, select(MaterialShipment).join(User, MaterialShipment.staff_id == User.id),
                      MaterialShipment.ship_date)
    lst = Listing(ctx.request, stmt, {"tarih": [MaterialShipment.ship_date, MaterialShipment.id]}, "-tarih",
                  [User.full_name, MaterialShipment.waybill_no], db=ctx.db)
    rows = [R([link(rec_no("MLZ", m.id), f"/giden/malzeme/{m.id}"), fmt_date(m.ship_date), m.staff.full_name,
               len(m.items), {"lines": [f"{i.stock_code} – {fmt_num(i.qty)} {i.unit}".strip() for i in m.items[:5]]},
               m.method, m.waybill_no or None]) for m in lst.items]
    return render(ctx, "list.html", title="SSH Personeline Malzeme Gönderimi", crumb="SSH / Giden",
                  tabs=MAT_TABS, tab_active="kayit", lst=lst, rows=rows, date_filter=True,
                  search_ph="Personel, irsaliye no",
                  cols=[C("Gönderim no"), C("Gönderim tarihi", "tarih"), C("SSH personeli"), C("Kalem sayısı", num=True),
                        C("Malzemeler"), C("Gönderim şekli"), C("İrsaliye")])


@router.get("/giden/malzeme/{mid}")
def mat_detail(mid: int, ctx: Ctx = Depends(login_required)):
    ctx.require_any([("giden.malzeme", "goruntule"), ("ssh.malzeme", "goruntule")])
    m = get_or_404(ctx.db, MaterialShipment, mid)
    return render(ctx, "material_detail.html", title=f"Malzeme gönderimi {rec_no('MLZ', m.id)}", ms=m)


# ================================================================== Atık ve hurda
def _price_fields(db, form, unit, with_disposal):
    price = parse_decimal(form.get("birim_fiyat"), "Birim fiyat", required=False, allow_zero=True)
    total = parse_decimal(form.get("toplam_tutar"), "Toplam satış tutarı", required=False, allow_zero=True)
    disposal = parse_decimal(form.get("bertaraf"), "Bertaraf maliyeti", required=False, allow_zero=True) if with_disposal else None
    price_unit = clean(form.get("fiyat_birimi"), 30)
    if price_unit:
        check_choice(price_unit, choices(db)["birimler"], "Fiyat birimi")
    currency = clean(form.get("para_birimi"), 10)
    if any(v is not None for v in (price, total, disposal)):
        if not currency:
            raise UserError("Fiyat veya tutar girildiğinde para birimi seçilmelidir.")
        check_choice(currency, choices(db)["para"], "Para birimi")
    elif currency:
        currency = ""  # fiyat yoksa para birimi anlamsız
    return price, price_unit, total, disposal, currency


def _total(db, qty, unit, price, price_unit, total):
    if total is None and price is not None:
        total = compute_total(db, qty, unit, price, price_unit or unit)
    return total


@router.get("/giden/atik")
def waste_home(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.atik")
    return redirect("/giden/atik/yeni" if ctx.can("giden.atik", "olustur") else "/giden/atik/kayitlar")


def _waste_form(ctx, token, values=None, error=None):
    types = ctx.db.execute(select(WasteType).where(WasteType.is_active.is_(True)).order_by(WasteType.name)).scalars().all()
    return render(ctx, "waste_form.html", title="Atık Gönderimi", tabs=tabs("/giden/atik"), token=token,
                  values=values or {}, types=types, ch=choices(ctx.db), conv=get_setting(ctx.db, "birim_donusumleri"),
                  today=today_local().isoformat(), error=error)


@router.get("/giden/atik/yeni")
def waste_new(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.atik", "olustur")
    return _waste_form(ctx, ctx.new_form_token())


@router.post("/giden/atik/yeni")
async def waste_create(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.atik", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    values = dict(form)
    try:
        ctx.claim_form_token(form.get("form_token"))
        try:
            wt = db.get(WasteType, int(form.get("tur") or 0))
        except ValueError:
            wt = None
        if wt is None or not wt.is_active:
            raise UserError("Atık türü seçilmelidir.")
        qty = parse_decimal(form.get("miktar"), "Miktar")
        unit = check_choice(form.get("birim"), choices(db)["birimler"], "Ölçü birimi")
        company = clean(form.get("firma"), 300)
        if not company:
            raise UserError("Teslim edilen firma zorunludur.")
        ship_date = parse_date(form.get("gonderim_tarihi"), "Gönderim tarihi")
        method = check_choice(form.get("gonderim_sekli"), choices(db)["gonderim"], "Gönderim şekli")
        price, price_unit, total, disposal, currency = _price_fields(db, form, unit, True)
        total = _total(db, qty, unit, price, price_unit, total)
        if wt.is_hazardous and not form.get("form_foto"):
            raise UserError("Tehlikeli atık gönderiminde doldurulmuş fiziksel taşıma formunun fotoğrafı zorunludur. "
                            "Fotoğraf yüklenmeden gönderim yapılamaz.")
        if (form.get("form_foto") or form.get("belge")) and not ctx.can("giden.atik", "belge"):
            raise Forbidden()
        w = WasteShipment(waste_type_id=wt.id, is_hazardous=wt.is_hazardous, qty=qty, unit=unit, company=company,
                          ship_date=ship_date, method=method, unit_price=price, price_unit=price_unit if price is not None else "",
                          total_amount=total, disposal_cost=disposal, currency=currency,
                          note=clean(form.get("aciklama"), 4000), created_by=ctx.user.id)
        db.add(w)
        db.flush()
        if wt.is_hazardous:
            sf = attach_pending(db, form.get("form_foto"), "tehlikeli_form", ctx.user.id, "waste_shipment", w.id, required=True)
            w.form_photo_id = sf.id
        doc = attach_pending(db, form.get("belge"), "atik_belge", ctx.user.id, "waste_shipment", w.id)
        if doc:
            w.doc_file_id = doc.id
        db.flush()
    except UserError as e:
        db.rollback()
        values.pop("form_foto", None)
        values.pop("belge", None)
        return _waste_form(ctx, form.get("form_token"), values, str(e))
    ctx.audit("URUN_GONDERIMI", "waste_shipment", w.id, rec_no("ATK", w.id), None,
              {"kategori": "Atık", "tur": wt.name, "tehlikeli": wt.is_hazardous, "miktar": qty, "birim": unit,
               "firma": company, "tarih": ship_date, "birim_fiyat": price, "toplam": total, "bertaraf": disposal,
               "para_birimi": currency, "form_fotografi": bool(w.form_photo_id)})
    db.commit()
    return redirect(f"/giden/atik/{w.id}", ctx.request, f"Atık gönderimi {rec_no('ATK', w.id)} kaydedildi.")


@router.get("/giden/atik/kayitlar")
def waste_records(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.atik")
    stmt = select(WasteShipment).join(WasteType)
    if ctx.request.query_params.get("tehlike") == "1":
        stmt = stmt.where(WasteShipment.is_hazardous.is_(True))
    elif ctx.request.query_params.get("tehlike") == "0":
        stmt = stmt.where(WasteShipment.is_hazardous.is_(False))
    stmt = date_range(ctx.request, stmt, WasteShipment.ship_date)
    lst = Listing(ctx.request, stmt, {"tarih": [WasteShipment.ship_date, WasteShipment.id]}, "-tarih",
                  [WasteType.name, WasteShipment.company], db=ctx.db)
    rows = [R([link(rec_no("ATK", w.id), f"/giden/atik/{w.id}"), fmt_date(w.ship_date), w.waste_type.name,
               badge("hazard", w.is_hazardous), f"{fmt_num(w.qty)} {w.unit}", w.company,
               fmt_money(w.total_amount, w.currency), fmt_money(w.disposal_cost, w.currency),
               link("Form fotoğrafı", f"/dosya/{w.form_photo_id}") if w.form_photo_id else None]) for w in lst.items]
    return render(ctx, "list.html", title="Atık Gönderimi", crumb="Giden Ürünler", tabs=tabs("/giden/atik"),
                  tab_active="kayit", lst=lst, rows=rows, date_filter=True, search_ph="Atık türü, firma",
                  filters=[("tehlike", "Tehlike", [("1", "Tehlikeli"), ("0", "Tehlikesiz")])],
                  cols=[C("No"), C("Gönderim tarihi", "tarih"), C("Atık türü"), C("Sınıf"), C("Miktar", num=True),
                        C("Teslim edilen firma"), C("Satış tutarı", num=True), C("Bertaraf maliyeti", num=True),
                        C("Taşıma formu")])


@router.get("/giden/atik/{wid}")
def waste_detail(wid: int, ctx: Ctx = Depends(login_required)):
    ctx.require_any([("giden.atik", "goruntule"), ("rapor.atik", "goruntule"), ("rapor.tehlikeli_atik", "goruntule")])
    w = get_or_404(ctx.db, WasteShipment, wid)
    return render(ctx, "waste_detail.html", title=f"Atık gönderimi {rec_no('ATK', w.id)}", w=w, kind="atik")


@router.get("/giden/hurda")
def scrap_home(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.hurda")
    return redirect("/giden/hurda/yeni" if ctx.can("giden.hurda", "olustur") else "/giden/hurda/kayitlar")


def _scrap_form(ctx, token, values=None, error=None):
    types = ctx.db.execute(select(ScrapType).where(ScrapType.is_active.is_(True)).order_by(ScrapType.name)).scalars().all()
    return render(ctx, "scrap_form.html", title="Hurda Gönderimi", tabs=tabs("/giden/hurda"), token=token,
                  values=values or {}, types=[(t.id, t.name) for t in types], ch=choices(ctx.db),
                  conv=get_setting(ctx.db, "birim_donusumleri"), today=today_local().isoformat(), error=error)


@router.get("/giden/hurda/yeni")
def scrap_new(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.hurda", "olustur")
    return _scrap_form(ctx, ctx.new_form_token())


@router.post("/giden/hurda/yeni")
async def scrap_create(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.hurda", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    try:
        ctx.claim_form_token(form.get("form_token"))
        try:
            st = db.get(ScrapType, int(form.get("tur") or 0))
        except ValueError:
            st = None
        if st is None or not st.is_active:
            raise UserError("Hurda türü seçilmelidir.")
        qty = parse_decimal(form.get("miktar"), "Miktar")
        unit = check_choice(form.get("birim"), choices(db)["birimler"], "Ölçü birimi")
        company = clean(form.get("firma"), 300)
        if not company:
            raise UserError("Teslim edilen firma zorunludur.")
        ship_date = parse_date(form.get("gonderim_tarihi"), "Gönderim tarihi")
        method = check_choice(form.get("gonderim_sekli"), choices(db)["gonderim"], "Gönderim şekli")
        price, price_unit, total, _, currency = _price_fields(db, form, unit, False)
        total = _total(db, qty, unit, price, price_unit, total)
        s = ScrapShipment(scrap_type_id=st.id, qty=qty, unit=unit, company=company, ship_date=ship_date, method=method,
                          unit_price=price, price_unit=price_unit if price is not None else "", total_amount=total,
                          currency=currency, doc_no=clean(form.get("belge_no"), 100),
                          note=clean(form.get("aciklama"), 4000), created_by=ctx.user.id)
        db.add(s)
        db.flush()
    except UserError as e:
        db.rollback()
        return _scrap_form(ctx, form.get("form_token"), dict(form), str(e))
    ctx.audit("URUN_GONDERIMI", "scrap_shipment", s.id, rec_no("HRD", s.id), None,
              {"kategori": "Hurda", "tur": st.name, "miktar": qty, "birim": unit, "firma": company, "tarih": ship_date,
               "birim_fiyat": price, "toplam": total, "para_birimi": currency})
    db.commit()
    return redirect(f"/giden/hurda/{s.id}", ctx.request, f"Hurda gönderimi {rec_no('HRD', s.id)} kaydedildi.")


@router.get("/giden/hurda/kayitlar")
def scrap_records(ctx: Ctx = Depends(login_required)):
    ctx.require("giden.hurda")
    stmt = date_range(ctx.request, select(ScrapShipment).join(ScrapType), ScrapShipment.ship_date)
    lst = Listing(ctx.request, stmt, {"tarih": [ScrapShipment.ship_date, ScrapShipment.id]}, "-tarih",
                  [ScrapType.name, ScrapShipment.company], db=ctx.db)
    rows = [R([link(rec_no("HRD", s.id), f"/giden/hurda/{s.id}"), fmt_date(s.ship_date), s.scrap_type.name,
               f"{fmt_num(s.qty)} {s.unit}", s.company,
               (fmt_money(s.unit_price, s.currency) + (f" / {s.price_unit}" if s.price_unit else "")) if s.unit_price is not None else None,
               fmt_money(s.total_amount, s.currency)]) for s in lst.items]
    return render(ctx, "list.html", title="Hurda Gönderimi", crumb="Giden Ürünler", tabs=tabs("/giden/hurda"),
                  tab_active="kayit", lst=lst, rows=rows, date_filter=True, search_ph="Hurda türü, firma",
                  cols=[C("No"), C("Gönderim tarihi", "tarih"), C("Hurda türü"), C("Miktar", num=True),
                        C("Teslim edilen firma"), C("Birim fiyat", num=True), C("Toplam tutar", num=True)])


@router.get("/giden/hurda/{sid}")
def scrap_detail(sid: int, ctx: Ctx = Depends(login_required)):
    ctx.require_any([("giden.hurda", "goruntule"), ("rapor.hurda", "goruntule")])
    s = get_or_404(ctx.db, ScrapShipment, sid)
    return render(ctx, "waste_detail.html", title=f"Hurda gönderimi {rec_no('HRD', s.id)}", w=s, kind="hurda")
