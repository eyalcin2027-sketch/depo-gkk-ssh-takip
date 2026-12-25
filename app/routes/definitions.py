"""Ürün, müşteri, atık türü ve hurda türü tanımları."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..models import (AuditLog, Customer, DocRevision, Inspection, MaterialShipmentItem, Product,
                      PurchaseLine, ReturnReceipt, ScrapType, WasteType)
from ..models_servis import Labor, ServiceDef
from ..security import Ctx, login_required
from ..utils import UserError, clean, fmt_date, fmt_dt, fmt_money, fmt_num, get_setting, parse_decimal, rec_no
from ..web import C, Listing, R, badge, link, redirect, render
from .common import get_or_404, read_form
from .servis_aktar import excel_action

router = APIRouter()


# ------------------------------------------------------------------ ürünler
PART_CATEGORIES = ["Cihaz", "Yedek parça"]


def _sees_prices(ctx):
    return ctx.can("urunler", "duzenle") or ctx.can("srv.servis", "duzenle")


@router.get("/tanimlar/urunler")
def products(ctx: Ctx = Depends(login_required)):
    ctx.require("urunler")
    stmt = select(Product)
    durum = ctx.request.query_params.get("durum")
    if durum == "aktif":
        stmt = stmt.where(Product.is_active.is_(True))
    elif durum == "pasif":
        stmt = stmt.where(Product.is_active.is_(False))
    lst = Listing(ctx.request, stmt, {"kod": Product.stock_code, "ad": Product.name, "tarih": Product.updated_at},
                  "kod", [Product.stock_code, Product.name, Product.brand, Product.features], db=ctx.db)
    prices = _sees_prices(ctx)
    rows = [R([link(p.stock_code, f"/tanimlar/urunler/{p.id}"), p.name, p.unit or "—", badge("active", p.is_active),
               p.category, p.device, p.brand, p.features]
              + ([fmt_money(p.sell_price, p.currency) if p.sell_price is not None else "",
                  fmt_money(p.buy_price, p.currency) if p.buy_price is not None else ""] if prices else [])
              + [p.labor, fmt_dt(p.updated_at)]) for p in lst.items]
    actions = [("Excel ile ürün listesi yükle", "/excel", "btn-primary")] if ctx.can("excel", "excel") else []
    actions += excel_action(ctx, "parcalar", "Fiyat ve marka bilgisini Excel'den yükle")
    return render(ctx, "list.html", title="Ürün Tanımları", lst=lst, rows=rows,
                  intro="Ürünler yalnızca Excel dosyası ile eklenir ve güncellenir. Stok kodu değiştirilemez, ürünler silinmez.",
                  cols=[C("Stok kodu", "kod"), C("Stok adı / açıklama", "ad"), C("Birim"), C("Durum"), C("Kategori"),
                        C("Ürün kategori"), C("Marka"), C("Özellikler")]
                  + ([C("Satış fiyatı", num=True), C("Alış fiyatı", num=True)] if prices else [])
                  + [C("İşçilik"), C("Son güncelleme", "tarih")],
                  search_ph="Stok kodu, ad, marka veya özellik", head_actions=actions,
                  filters=[("durum", "Durum", [("aktif", "Aktif"), ("pasif", "Pasif")])])


@router.get("/tanimlar/urunler/{pid}")
def product_detail(pid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("urunler")
    db = ctx.db
    p = get_or_404(db, Product, pid)
    revs = db.execute(select(DocRevision).where(DocRevision.product_id == pid).order_by(DocRevision.id.desc())).scalars().all()
    lines = db.execute(select(PurchaseLine).where(PurchaseLine.stock_code == p.stock_code)
                       .order_by(PurchaseLine.id.desc()).limit(50)).scalars().all()
    insps = db.execute(select(Inspection).where(Inspection.stock_code == p.stock_code)
                       .order_by(Inspection.id.desc()).limit(50)).scalars().all()
    rets = db.execute(select(ReturnReceipt).where(ReturnReceipt.product_id == pid)
                      .order_by(ReturnReceipt.id.desc()).limit(50)).scalars().all()
    mats = db.execute(select(MaterialShipmentItem).where(MaterialShipmentItem.product_id == pid)
                      .order_by(MaterialShipmentItem.id.desc()).limit(50)).scalars().all()
    logs = db.execute(select(AuditLog).where(AuditLog.entity_type == "product", AuditLog.entity_id == pid)
                      .order_by(AuditLog.id.desc()).limit(50)).scalars().all()
    return render(ctx, "product_detail.html", title=f"{p.stock_code} – {p.name}", p=p, revs=revs, lines=lines,
                  insps=insps, rets=rets, mats=mats, logs=logs, prices=_sees_prices(ctx), categories=PART_CATEGORIES,
                  devices=_names(db, ServiceDef, ServiceDef.kind == "cihaz"), brands=_names(db, ServiceDef, ServiceDef.kind == "marka"),
                  labors=_names(db, Labor), currencies=get_setting(db, "para_birimleri"))


def _names(db, M, *where):
    return db.execute(select(M.name).where(M.is_active.is_(True), *where).order_by(M.name)).scalars().all()


@router.post("/tanimlar/urunler/{pid}")
async def product_part_info(pid: int, ctx: Ctx = Depends(login_required)):
    """Yedek parça bilgileri. Stok kodu, ad ve birim yalnızca Excel'den değişir."""
    ctx.require("urunler", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    p = get_or_404(db, Product, pid)
    fields = ["category", "device", "brand", "features", "buy_price", "sell_price", "currency", "labor"]
    before = {f: getattr(p, f) for f in fields}
    lists = {"category": ("Kategori", PART_CATEGORIES), "device": ("Ürün kategori", _names(db, ServiceDef, ServiceDef.kind == "cihaz")),
             "brand": ("Marka", _names(db, ServiceDef, ServiceDef.kind == "marka")), "labor": ("İşçilik", _names(db, Labor)),
             "currency": ("Para birimi", get_setting(db, "para_birimleri"))}
    try:
        for f, (label, allowed) in lists.items():
            v = form.get(f) or ""
            if v and v != before[f] and v not in allowed:
                raise UserError(f"{label} listeden seçilmelidir.")
            setattr(p, f, v)
        p.features = clean(form.get("features"), 2000)
        p.buy_price = parse_decimal(form.get("buy_price"), "Alış fiyatı", required=False, allow_zero=True)
        p.sell_price = parse_decimal(form.get("sell_price"), "Satış fiyatı", required=False, allow_zero=True)
        if (p.buy_price is not None or p.sell_price is not None) and not p.currency:
            raise UserError("Fiyat girildiğinde para birimi seçilmelidir.")
        db.flush()
    except UserError as e:
        db.rollback()
        return redirect(f"/tanimlar/urunler/{pid}", ctx.request, str(e), "error")
    ctx.audit("TANIM_DUZENLEME", "product", p.id, p.stock_code, before, {f: getattr(p, f) for f in fields})
    db.commit()
    return redirect(f"/tanimlar/urunler/{pid}", ctx.request, "Yedek parça bilgileri kaydedildi.")


# ------------------------------------------------------------------ basit tanımlar
SIMPLE = {
    "musteriler": dict(model=Customer, page="musteriler", title="Müşteri Tanımları", one="Müşteri",
                       fields=[("name", "Müşteri ünvanı", True), ("contact", "Yetkili", False), ("phone", "Telefon", False),
                               ("email", "E-posta", False), ("mobile", "Cep telefonu", False), ("city", "İl", False),
                               ("district", "İlçe", False), ("neighborhood", "Mahalle", False), ("address", "Adres", False),
                               ("gps", "GPS koordinatları", False), ("party_type", "Alıcı / Satıcı", False),
                               ("postal_code", "Posta kodu", False), ("note", "Açıklama", False)],
                       choices={"party_type": ["Alıcı", "Satıcı", "Alıcı ve Satıcı"]}, wide=True),
    "atik-turleri": dict(model=WasteType, page="atik_turleri", title="Atık Türleri", one="Atık türü",
                         fields=[("name", "Atık türü adı", True), ("note", "Açıklama", False)], hazard=True),
    "hurda-turleri": dict(model=ScrapType, page="hurda_turleri", title="Hurda Türleri", one="Hurda türü",
                          fields=[("name", "Hurda türü adı", True), ("note", "Açıklama", False)]),
}


def _cfg(kind):
    if kind not in SIMPLE:
        from fastapi import HTTPException
        raise HTTPException(404)
    return SIMPLE[kind]


@router.get("/tanimlar/{kind}")
def simple_list(kind: str, ctx: Ctx = Depends(login_required)):
    cfg = _cfg(kind)
    ctx.require(cfg["page"])
    M = cfg["model"]
    wide = [f for f in cfg["fields"][1:] if f[0] != "note"] if cfg.get("wide") else []
    lst = Listing(ctx.request, select(M), {"ad": M.name, "no": M.id}, "ad", [M.name] + [getattr(M, f) for f, _, _ in wide], db=ctx.db)
    cols = [C(cfg["fields"][0][1], "ad")]
    if wide:
        cols = [C("Kayıt no", "no"), C("Müşteri kayıt tarihi")] + cols + [C(label) for _, label, _ in wide]
    if cfg.get("hazard"):
        cols.append(C("Tehlikeli atık"))
    cols += [C("Durum"), C("İşlem")]
    rows = []
    for o in lst.items:
        cells = [o.id, fmt_dt(o.created_at), o.name] + [getattr(o, f) for f, _, _ in wide] if wide else [o.name]
        if cfg.get("hazard"):
            cells.append(badge("hazard", o.is_hazardous))
        acts = [link("Lokasyonlar", f"/ssh/t/lokasyonlar?musteri={o.id}")] if M is Customer and ctx.can("srv.lokasyon") else []
        if ctx.can(cfg["page"], "duzenle"):
            acts.append(link("Düzenle", f"/tanimlar/{kind}/{o.id}"))
        cells += [badge("active", o.is_active), {"many": acts} if acts else ""]
        rows.append(R(cells))
    actions = [(f"Yeni {cfg['one'].lower()}", f"/tanimlar/{kind}/yeni", "btn-primary")] if ctx.can(cfg["page"], "olustur") else []
    actions += excel_action(ctx, kind)
    intro = "Tehlikeli atık sınıflandırması kalite biriminin belirlediği tanımlara göre yapılmalıdır." if cfg.get("hazard") else ""
    return render(ctx, "list.html", title=cfg["title"], lst=lst, cols=cols, rows=rows, head_actions=actions, intro=intro)


@router.get("/tanimlar/{kind}/{oid}")
def simple_form(kind: str, oid: str, ctx: Ctx = Depends(login_required)):
    cfg = _cfg(kind)
    obj = None
    if oid == "yeni":
        ctx.require(cfg["page"], "olustur")
    else:
        ctx.require(cfg["page"], "duzenle")
        obj = get_or_404(ctx.db, cfg["model"], int(oid))
    return render(ctx, "simple_form.html", title=(f"Yeni {cfg['one'].lower()}" if obj is None else f"{cfg['one']} düzenle"),
                  cfg=cfg, obj=obj, kind=kind, token=ctx.new_form_token())


@router.post("/tanimlar/{kind}/{oid}")
async def simple_save(kind: str, oid: str, ctx: Ctx = Depends(login_required)):
    cfg = _cfg(kind)
    form = await read_form(ctx)
    M = cfg["model"]
    db = ctx.db
    creating = oid == "yeni"
    ctx.require(cfg["page"], "olustur" if creating else "duzenle")
    obj = M() if creating else get_or_404(db, M, int(oid))
    before = None if creating else {f: getattr(obj, f) for f, _, _ in cfg["fields"]} | {"aktif": obj.is_active}
    if before is not None and cfg.get("hazard"):
        before["tehlikeli"] = obj.is_hazardous
    try:
        if creating:
            ctx.claim_form_token(form.get("form_token"))
        for f, label, req in cfg["fields"]:
            v = clean(form.get(f), getattr(M, f).type.length or 2000)
            if v and v not in cfg.get("choices", {}).get(f, [v]):
                raise UserError(f"{label} listeden seçilmelidir.")
            if req and not v:
                raise UserError(f"{label} zorunludur.")
            setattr(obj, f, v)
        if cfg.get("hazard"):
            obj.is_hazardous = form.get("is_hazardous") == "1"
        obj.is_active = creating or form.get("is_active") == "1"
        if creating:
            db.add(obj)
        db.flush()
    except IntegrityError:
        db.rollback()
        return render(ctx, "simple_form.html", title=cfg["title"], cfg=cfg, obj=obj, kind=kind,
                      token=form.get("form_token"), error=f"Bu isimle kayıtlı bir {cfg['one'].lower()} zaten var.")
    except UserError as e:
        db.rollback()
        return render(ctx, "simple_form.html", title=cfg["title"], cfg=cfg, obj=obj, kind=kind,
                      token=form.get("form_token"), error=str(e))
    after = {f: getattr(obj, f) for f, _, _ in cfg["fields"]} | {"aktif": obj.is_active}
    if cfg.get("hazard"):
        after["tehlikeli"] = obj.is_hazardous
    ctx.audit("TANIM_EKLEME" if creating else "TANIM_DUZENLEME", M.__tablename__, obj.id, obj.name, before, after)
    db.commit()
    return redirect(f"/tanimlar/{kind}", ctx.request, f"{cfg['one']} kaydedildi.")
