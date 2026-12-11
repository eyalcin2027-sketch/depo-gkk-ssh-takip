"""GKK – Girdi Kalite Kontrol."""
import json

from fastapi import APIRouter, Depends
from sqlalchemy import select

from ..files import attach_photos, store_upload
from ..models import Attachment, Inspection, utcnow
from ..security import Ctx, Forbidden, login_required
from ..services.docs import required_revision
from ..utils import D, UserError, clean, fmt_date, fmt_dt, fmt_num, get_setting, parse_decimal, rec_no
from ..web import C, Listing, R, badge, date_range, link, redirect, render
from .common import get_or_404, read_form

router = APIRouter()

SOURCE_LABEL = {"SATINALMA": "Satın alma", "IADE": "İade"}
GKK_TABS = [("Kontrol Bekleyen", "/gkk/bekleyen", "gkk.bekleyen"), ("Kabul Edilen", "/gkk/kabul", "gkk.kabul"),
            ("Kısmi Kabul", "/gkk/kismi", "gkk.kismi"), ("Reddedilen", "/gkk/ret", "gkk.ret"),
            ("Geçmiş Kontrol Kayıtları", "/gkk/gecmis", "gkk.gecmis")]


def insp_no(i):
    return rec_no("GKK", i.id)


def insp_sort():
    return {"no": Inspection.id, "tarih": Inspection.arrival_date, "kod": Inspection.stock_code,
            "kontrol": Inspection.inspected_at}


def insp_search():
    return [Inspection.stock_code, Inspection.product_name, Inspection.order_no, Inspection.counterparty]


def can_view_insp(ctx, i):
    pages = [k for _, _, k in GKK_TABS]
    pages.append("gelen.satinalma" if i.source == "SATINALMA" else "gelen.iade")
    return any(ctx.can(p) for p in pages)


def stock_cell(ctx, i):
    if i.status not in ("KABUL", "KISMI"):
        return None
    if i.stock_entry_done:
        return badge("stock", True)
    page = "gelen.satinalma" if i.source == "SATINALMA" else "gelen.iade"
    if ctx.can(page, "onayla"):
        return {"post": f"/stok-girisi/{i.id}", "label": "Harici sistemde stoğa alındı", "cls": "btn-primary",
                "field": "ref", "ph": "Harici belge no (ops.)"}
    return badge("stock", False)


def insp_rows(ctx, items, mode="genel"):
    rows = []
    for i in items:
        cells = [link(insp_no(i), f"/gkk/kayit/{i.id}"), SOURCE_LABEL[i.source], i.order_no or None,
                 i.counterparty, i.stock_code, i.product_name, f"{fmt_num(i.qty)} {i.unit}".strip(),
                 fmt_date(i.arrival_date)]
        if mode == "bekleyen":
            cells.append(badge("insp", i.status))
        else:
            cells += [fmt_num(i.accepted_qty, empty="—"), fmt_num(i.rejected_qty, empty="—"),
                      badge("insp", i.status), fmt_dt(i.inspected_at) if i.inspected_at else None]
            if mode in ("stok", "genel"):
                cells.append(stock_cell(ctx, i))
            if mode == "genel":
                rc = i.delivery if i.delivery_id else i.return_receipt
                cells += [rc.receiver.full_name if rc else None, i.inspector.full_name if i.inspector else None,
                          i.revision_label or ("Dokümansız (onaylı)" if i.docs_missing_ack else None),
                          photo_count(ctx.db, i)]
        rows.append(R(cells, "row-red" if i.status == "RET" else ("row-yellow" if i.status == "BEKLIYOR" else "")))
    return rows


def insp_cols(mode="genel"):
    cols = [C("GKK no", "no"), C("Kategori"), C("Sipariş no"), C("Tedarikçi / gönderen"), C("Stok kodu", "kod"),
            C("Ürün adı"), C("Miktar", num=True), C("Geliş tarihi", "tarih")]
    if mode == "bekleyen":
        cols.append(C("Kontrol durumu"))
    else:
        cols += [C("Kabul", num=True), C("Ret", num=True), C("Sonuç"), C("Kontrol tarihi", "kontrol")]
        if mode in ("stok", "genel"):
            cols.append(C("Stok girişi"))
        if mode == "genel":
            cols += [C("Teslim alan"), C("Kontrol eden"), C("Kullanılan doküman"), C("Fotoğraf", num=True)]
    return cols


def photo_count(db, i):
    from sqlalchemy import func
    ent = [("inspection", i.id), ("purchase_delivery", i.delivery_id) if i.delivery_id else ("return_receipt", i.return_id)]
    n = 0
    for t, eid in ent:
        if eid:
            n += db.execute(select(func.count()).select_from(Attachment)
                            .where(Attachment.entity_type == t, Attachment.entity_id == eid)).scalar()
    return n


def _list(ctx, page_key, title, where, mode, default_sort="-no", intro=""):
    ctx.require(page_key)
    stmt = select(Inspection).where(*where)
    src = ctx.request.query_params.get("kategori")
    if src in SOURCE_LABEL:
        stmt = stmt.where(Inspection.source == src)
    stmt = date_range(ctx.request, stmt, Inspection.arrival_date)
    lst = Listing(ctx.request, stmt, insp_sort(), default_sort, insp_search(), db=ctx.db)
    tabs = [t for t in GKK_TABS if ctx.can(t[2])]
    return render(ctx, "list.html", title=title, crumb="GKK – Girdi Kalite Kontrol", tabs=tabs, tab_active=page_key,
                  lst=lst, cols=insp_cols(mode), rows=insp_rows(ctx, lst.items, mode), date_filter=True,
                  search_ph="Stok kodu, ürün, sipariş, tedarikçi", intro=intro,
                  filters=[("kategori", "Kategori", list(SOURCE_LABEL.items()))])


@router.get("/gkk")
def gkk_home(ctx: Ctx = Depends(login_required)):
    for t in GKK_TABS:
        if ctx.can(t[2]):
            return redirect(t[1])
    raise Forbidden()


@router.get("/gkk/bekleyen")
def pending(ctx: Ctx = Depends(login_required)):
    return _list(ctx, "gkk.bekleyen", "Kontrol Bekleyen Ürünler", [Inspection.status == "BEKLIYOR"], "bekleyen",
                 "tarih", "Satın alma ve iade kategorilerinden teslim alınan ürünler. SSH servis ürünleri bu listeye düşmez.")


@router.get("/gkk/kabul")
def accepted(ctx: Ctx = Depends(login_required)):
    return _list(ctx, "gkk.kabul", "Kabul Edilen Ürünler", [Inspection.status == "KABUL"], "genel")


@router.get("/gkk/kismi")
def partial(ctx: Ctx = Depends(login_required)):
    return _list(ctx, "gkk.kismi", "Kısmi Kabul Edilen Ürünler", [Inspection.status == "KISMI"], "genel")


@router.get("/gkk/ret")
def rejected(ctx: Ctx = Depends(login_required)):
    return _list(ctx, "gkk.ret", "Reddedilen Ürünler", [Inspection.status == "RET"], "genel",
                 intro="Ret sonrası iade, yeniden işlem veya bertaraf süreci henüz kesinleşmediği için sistem otomatik karar vermez.")


@router.get("/gkk/gecmis")
def history(ctx: Ctx = Depends(login_required)):
    return _list(ctx, "gkk.gecmis", "Geçmiş Kontrol Kayıtları", [Inspection.status != "BEKLIYOR"], "genel", "-kontrol")


@router.get("/gkk/kayit/{iid}")
def detail(iid: int, ctx: Ctx = Depends(login_required)):
    db = ctx.db
    i = get_or_404(db, Inspection, iid)
    if not can_view_insp(ctx, i):
        raise Forbidden()
    rev, rev_note = required_revision(db, i)
    files = rev.files if rev else []
    atts = db.execute(select(Attachment).where(Attachment.entity_type == "inspection",
                                               Attachment.entity_id == i.id)).scalars().all()
    return render(ctx, "gkk_detail.html", title=f"GKK kaydı {insp_no(i)}", i=i, no=insp_no(i), rev=rev,
                  rev_note=rev_note, files=files, atts=atts, source_label=SOURCE_LABEL[i.source],
                  can_decide=(i.status == "BEKLIYOR" and ctx.can("gkk.bekleyen", "onayla")),
                  can_upload=ctx.can("gkk.bekleyen", "belge"),
                  doc_rule=get_setting(db, "gkk_dokuman_eksik_davranisi"),
                  criteria=get_setting(db, "gkk_kontrol_kriterleri"),
                  followups=get_setting(db, "gkk_ret_takip_secenekleri"),
                  criteria_done=json.loads(i.criteria_json) if i.criteria_json else [],
                  stock=stock_cell(ctx, i))


@router.post("/gkk/kayit/{iid}/sonuc")
async def decide(iid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("gkk.bekleyen", "onayla")
    form = await read_form(ctx)
    db = ctx.db
    i = db.execute(select(Inspection).where(Inspection.id == iid).with_for_update()).scalar_one_or_none()
    if i is None:
        raise UserError("Kayıt bulunamadı.")
    try:
        if str(i.version) != (form.get("version") or ""):
            raise UserError("Bu kayıt siz işlem yaparken değiştirildi. Lütfen sayfayı yenileyin.")
        if i.status != "BEKLIYOR":
            raise UserError("Bu ürünün kalite kontrol sonucu daha önce kaydedilmiş. Aynı işlem ikinci kez yapılamaz.")
        result = form.get("sonuc")
        qty = D(i.qty)
        if result == "KABUL":
            acc, rej = qty, D(0)
        elif result == "RET":
            acc, rej = D(0), qty
        elif result == "KISMI":
            acc = parse_decimal(form.get("kabul_miktar"), "Kabul edilen miktar")
            rej = parse_decimal(form.get("ret_miktar"), "Reddedilen miktar")
            if acc + rej != qty:
                raise UserError(f"Kabul ve ret miktarlarının toplamı ({fmt_num(acc + rej)}) kontrol edilen miktara ({fmt_num(qty)}) eşit olmalıdır.")
        else:
            raise UserError("Lütfen kontrol sonucunu seçin: Kabul, Kısmi kabul veya Ret.")
        rev, _ = required_revision(db, i)
        has_docs = bool(rev and rev.files)
        rule = get_setting(db, "gkk_dokuman_eksik_davranisi")
        if not has_docs:
            if rule == "engelle":
                raise UserError("Bu ürün için gerekli teknik doküman bulunmuyor. Kontrol tamamlanamaz; "
                                "tasarım biriminin dokümanı yüklemesi veya onaylaması gerekiyor.")
            if form.get("dokuman_yok_onay") != "1":
                raise UserError("Teknik doküman eksik. Kontrolü doküman olmadan yaptığınızı onaylamanız gerekiyor.")
        criteria = get_setting(db, "gkk_kontrol_kriterleri")
        done = [c for idx, c in enumerate(criteria) if form.get(f"kriter_{idx}") == "1"]
        files = [f for f in form.getlist("fotograflar") + form.getlist("kamera") if getattr(f, "filename", "")]
        if len(files) > 10:
            raise UserError("Tek seferde en fazla 10 dosya yüklenebilir.")
        if files and not ctx.can("gkk.bekleyen", "belge"):
            raise Forbidden()
        if form.getlist("gkk_foto") and not ctx.can("gkk.bekleyen", "belge"):
            raise Forbidden()
        for f in files:
            sf = await store_upload(db, f, "gkk_foto", ctx.user.id)
            sf.entity_type, sf.entity_id = "inspection", i.id
            db.add(Attachment(entity_type="inspection", entity_id=i.id, file_id=sf.id))
        files = files + attach_photos(db, form, "gkk_foto", ctx.user.id, "inspection", i.id, 0, purpose="gkk_foto")
        i.status, i.accepted_qty, i.rejected_qty = result, acc, rej
        i.inspector_id, i.inspected_at = ctx.user.id, utcnow()
        i.nonconformity_note = clean(form.get("uygunsuzluk"), 4000)
        i.criteria_json = json.dumps(done, ensure_ascii=False) if criteria else ""
        i.docs_missing_ack = not has_docs
        i.revision_id = rev.id if rev else None
        i.revision_label = rev.revision_label if rev else ""
        db.flush()
    except UserError as e:
        db.rollback()
        return redirect(f"/gkk/kayit/{iid}", ctx.request, str(e), "error")
    ctx.audit("GKK_SONUCU", "inspection", i.id, insp_no(i), {"durum": "BEKLIYOR"},
              {"durum": result, "kabul": acc, "ret": rej, "revizyon": i.revision_label or "Doküman yok",
               "uygunsuzluk": i.nonconformity_note, "dosya_sayisi": len(files)})
    db.commit()
    return redirect(f"/gkk/kayit/{iid}", ctx.request, "Kalite kontrol sonucu kaydedildi.")


@router.post("/gkk/kayit/{iid}/takip")
async def followup(iid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("gkk.ret", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    i = get_or_404(db, Inspection, iid)
    if not i.rejected_qty or D(i.rejected_qty) <= 0:
        raise UserError("Bu kayıtta reddedilen miktar yok.")
    before = {"takip_notu": i.followup_note}
    i.followup_note = clean(form.get("takip"), 4000)
    ctx.audit("KAYIT_DUZELTME", "inspection", i.id, insp_no(i), before, {"takip_notu": i.followup_note},
              note="Ret sonrası takip notu")
    db.commit()
    return redirect(f"/gkk/kayit/{iid}", ctx.request, "Takip notu kaydedildi.")


@router.post("/stok-girisi/{iid}")
async def stock_entry(iid: int, ctx: Ctx = Depends(login_required)):
    form = await read_form(ctx)
    db = ctx.db
    i = db.execute(select(Inspection).where(Inspection.id == iid).with_for_update()).scalar_one_or_none()
    if i is None:
        raise UserError("Kayıt bulunamadı.")
    ctx.require("gelen.satinalma" if i.source == "SATINALMA" else "gelen.iade", "onayla")
    if i.status not in ("KABUL", "KISMI") or not i.accepted_qty or D(i.accepted_qty) <= 0:
        db.rollback()
        raise UserError("GKK onayı olmayan ürün stoğa alınabilir durumuna geçemez.")
    if i.stock_entry_done:
        db.rollback()
        return redirect(ctx.request.headers.get("referer") or "/", ctx.request,
                        "Bu kayıt zaten stoğa alındı olarak işaretlenmiş. İşlem ikinci kez yapılmadı.", "warning")
    i.stock_entry_done, i.stock_entry_by, i.stock_entry_at = True, ctx.user.id, utcnow()
    i.stock_entry_ref = clean(form.get("ref"), 100)
    ctx.audit("STOK_GIRISI_TAMAMLANDI", "inspection", i.id, insp_no(i), {"stok_girisi": False},
              {"stok_girisi": True, "kabul_miktar": i.accepted_qty, "harici_belge": i.stock_entry_ref})
    db.commit()
    return redirect(ctx.request.headers.get("referer") or "/", ctx.request,
                    f"{insp_no(i)} harici sistemde stoğa alındı olarak işaretlendi.")
