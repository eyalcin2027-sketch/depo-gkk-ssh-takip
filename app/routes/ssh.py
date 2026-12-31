"""Gelen SSH servis ürünleri ve SSH takip ekranları."""
import json

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from ..db import text_has
from ..files import attach_pending, attach_photos
from ..models import (Customer, MaterialShipment, MaterialShipmentItem, Product, SshHandover, SshReceipt, SshShipment,
                      StoredFile, User, utcnow)
from ..models_servis import LOCATION_SEARCH, CustomerLocation, Machine, ServiceOrder
from ..security import Ctx, Forbidden, login_required
from ..services.fabrika import expected_orders, factory_items
from ..utils import UserError, clean, fmt_date, fmt_num, get_setting, parse_date, rec_no, today_local
from ..web import C, Listing, R, badge, date_range, link, redirect, render, search_hit
from .common import check_choice, choices, get_or_404, read_form
from .servis import attach_receipt
from .servis_tanim import order_no

router = APIRouter()

IN_TABS = [("Kabul Edilecekler", "/gelen/ssh/bekleyen", "bekleyen"), ("Yeni SSH Ürün Kabulü", "/gelen/ssh/yeni", "yeni"), ("SSH Ürün Kayıtları", "/gelen/ssh/kayitlar", "kayit")]
SSH_TABS = [("Gelen SSH Ürünleri", "/ssh/gelen", "ssh.gelen"),
            ("Gönderilen SSH Ürünleri", "/ssh/gonderilen", "ssh.gonderilen"),
            ("SSH Personeline Gönderilen Malzemeler", "/ssh/malzeme", "ssh.malzeme"),
            ("Geçmiş Kayıtlar", "/ssh/gecmis", "ssh.gecmis")]
VIEW_PAGES = ["gelen.ssh", "giden.ssh", "ssh.gelen", "ssh.gonderilen", "ssh.gecmis", "srv.servis"]


def ssh_no(r):
    return rec_no("SSH", r.id)


def ssh_state(r):
    if r.status == "GONDERILDI":
        return "GONDERILDI"
    return "PERSONELDE" if r.handovers else "FABRIKADA"


def holder(r):
    if r.status == "GONDERILDI":
        return "Gönderildi"
    return r.handovers[-1].staff.full_name if r.handovers else "Depo"


def days_in(r):
    end = r.shipment.ship_date if r.shipment else today_local()
    return (end - r.arrival_date).days


def ssh_staff(db):
    return db.execute(select(User).where(User.is_ssh_staff.is_(True), User.is_active.is_(True))
                      .order_by(User.full_name)).scalars().all()


def receipt_rows(items, base="/ssh/kayit"):
    return [R([link(ssh_no(r), f"{base}/{r.id}"), r.customer.name, r.product_code, r.product_name, r.serial_no,
               fmt_date(r.arrival_date), badge("ssh", ssh_state(r)), holder(r), days_in(r)]) for r in items]


RECEIPT_COLS = [C("SSH no", "no"), C("Müşteri"), C("Ürün kodu", "kod"), C("Ürün / model"), C("Seri no", "seri"),
                C("Geliş tarihi", "tarih"), C("Durum"), C("Kimde"), C("Fabrikada (gün)", num=True)]
RECEIPT_SORT = {"no": SshReceipt.id, "kod": SshReceipt.product_code, "seri": SshReceipt.serial_no,
                "tarih": SshReceipt.arrival_date}
RECEIPT_SEARCH = [SshReceipt.product_code, SshReceipt.product_name, SshReceipt.serial_no, SshReceipt.sender]


# ------------------------------------------------------------------ kabul
@router.get("/gelen/ssh")
def home(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.ssh")
    return redirect("/gelen/ssh/yeni" if ctx.can("gelen.ssh", "olustur") else "/gelen/ssh/kayitlar")


def _expected(db, oid):
    """Fabrikaya gelmesi beklenen iş emri (kilitli); bu arada kabul edilmiş veya durumu değişmişse hata."""
    o = db.execute(expected_orders(db).where(ServiceOrder.id == int(oid)).with_for_update(of=ServiceOrder)).scalar_one_or_none() \
        if str(oid).isdecimal() else None
    if o is None:
        raise UserError("Bu iş emrinin ürünü kabul edilmiş, iş emri kapanmış veya durumu değişmiş. Listeyi yenileyin.")
    return o


def _expected_by_serial(db, serial, customer_id):
    """Depo listeden seçmeden kabul ettiyse: aynı müşteri ve seri numarası için beklenen tek iş emri."""
    found = db.execute(expected_orders(db).where(func.upper(func.trim(Machine.serial_no)) == func.upper(func.trim(serial)),
                                                 ServiceOrder.customer_id == customer_id)
                       .with_for_update(of=ServiceOrder)).scalars().all()
    return found[0] if len(found) == 1 else None


@router.get("/gelen/ssh/bekleyen")
def expected_list(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.ssh")
    db = ctx.db
    stmt = date_range(ctx.request, expected_orders(db).outerjoin(CustomerLocation, ServiceOrder.location_id == CustomerLocation.id), ServiceOrder.created_at, utc=True)
    lst = Listing(ctx.request, stmt, {"no": ServiceOrder.id, "tarih": ServiceOrder.created_at, "seri": Machine.serial_no,
                                      "musteri": Customer.name}, "-no",
                  [Machine.serial_no, Machine.model, Machine.stock_code, Customer.name, ServiceOrder.complaint, ServiceOrder.ext_no, *LOCATION_SEARCH], db=db)
    can, see = ctx.can("gelen.ssh", "olustur"), ctx.can("srv.servis")
    rows = [R([link(order_no(o), f"/ssh/servis/{o.id}") if see else order_no(o), fmt_date(o.created_at), o.customer.name,
               o.location.name if o.location else "", o.machine.stock_code, o.machine.model, o.machine.serial_no,
               {"text": o.complaint, "clip": True}, o.staff_names,
               link("Teslim al", f"/gelen/ssh/yeni?is_emri={o.id}") if can else ""],
              hit=search_hit(lst.search, [o.machine.stock_code, o.machine.serial_no, o.machine.model, o.customer.name, o.location.name if o.location else ""],
                             [("Servis kayıt açıklama", o.complaint), ("Aktarılan servis no", o.ext_no)]
                             + ([("Şehir", o.location.city), ("İlçe", o.location.district)] if o.location else []))) for o in lst.items]
    return render(ctx, "list.html", title="Kabul Edilecek SSH Ürünleri", crumb="SSH / Gelen", tabs=IN_TABS, tab_active="bekleyen",
                  lst=lst, rows=rows, date_filter=True, search_ph="Seri no, model, müşteri, konum, açıklama",
                  intro="Teknik servisin \"Fabrikaya Gönderilecek\" durumundaki iş emirleri buraya kendiliğinden düşer. "
                        "Ürün gelince Teslim al ile kabul edin; kabul o iş emrine bağlanır.",
                  empty="Fabrikaya gelmesi beklenen ürün yok.",
                  cols=[C("İş emri", "no"), C("Kayıt tarihi", "tarih"), C("Müşteri", "musteri"), C("Konum"), C("Ürün kodu"),
                        C("Ürün / model"), C("Seri no", "seri"), C("Servis kayıt açıklama"), C("Personel"), C("İşlem")])


def _form(ctx, token, values=None, error=None, pending_photos=None, order=None):
    customers = ctx.db.execute(select(Customer).where(Customer.is_active.is_(True)).order_by(Customer.name)).scalars().all()
    return render(ctx, "ssh_form.html", title="SSH Servis Ürünleri", tabs=IN_TABS, token=token, values=values or {},
                  order=order, order_no=order_no(order) if order else "",
                  ch=choices(ctx.db), customers=[(c.id, c.name) for c in customers],
                  today=today_local().isoformat(), error=error,
                  pending_photos=pending_photos or [])


@router.get("/gelen/ssh/yeni")
def new_form(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.ssh", "olustur")
    oid = ctx.request.query_params.get("is_emri")
    if not oid:
        return _form(ctx, ctx.new_form_token())
    try:
        o = _expected(ctx.db, oid)
    except UserError as e:
        return redirect("/gelen/ssh/bekleyen", ctx.request, str(e), "error")
    return _form(ctx, ctx.new_form_token(), {"musteri": o.customer_id, "gonderen": o.customer.name, "urun_kodu": o.machine.stock_code,
                                             "urun_adi": o.machine.model, "seri_no": o.machine.serial_no}, order=o)


@router.get("/api/ssh-seri")
def serial_search(ctx: Ctx = Depends(login_required)):
    """Kabul formu için kayıtlı seri numaraları: müşteri ürünleri ve önceki SSH kabulleri. Seçilen müşterininkiler önce gelir."""
    ctx.require("gelen.ssh", "olustur")
    db, params = ctx.db, ctx.request.query_params
    text, cid = clean(params.get("q")), params.get("musteri") or ""
    cid = int(cid) if cid.isdecimal() else 0

    def find(model, newest):
        stmt = select(model)
        if text:
            stmt = stmt.where(text_has(model.serial_no, text))
        return db.execute(stmt.order_by(func.upper(func.trim(model.serial_no)) != text.upper(), model.customer_id != cid, newest).limit(60)).scalars().all()

    found = {}
    # Müşteri ürünü kaydı esastır; kabul kaydı yalnızca eksik ürün kodunu tamamlar
    for x in [m for m in find(Machine, Machine.serial_no) if m.is_active] + find(SshReceipt, SshReceipt.id.desc()):
        code, name = (x.stock_code, x.model) if isinstance(x, Machine) else (x.product_code, x.product_name)
        it = found.setdefault(x.serial_no.strip().upper(), {"seri": x.serial_no.strip(), "kod": code, "ad": name, "musteri": x.customer_id,
                                                            "musteri_adi": x.customer.name})
        it["kod"] = it["kod"] or code
    items = sorted(found.values(), key=lambda i: (i["seri"].upper() != text.upper(), i["musteri"] != cid))[:30]
    names = dict(db.execute(select(Product.stock_code, Product.name).where(Product.is_active.is_(True), Product.stock_code.in_([i["kod"] for i in items]))).all())
    for i in items:
        i["ad"] = names.get(i["kod"], i["ad"])  # tanımlı ürün kodunda ad, ürün tanımından gelir
    db.rollback()
    return items


@router.post("/gelen/ssh/yeni")
async def create(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.ssh", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    values = dict(form)
    order = None
    try:
        ctx.claim_form_token(form.get("form_token"))
        if form.get("is_emri"):
            order = _expected(db, form.get("is_emri"))
        try:
            cust = order.customer if order else db.get(Customer, int(form.get("musteri") or 0))
        except ValueError:
            cust = None
        if cust is None or not (cust.is_active or order):
            raise UserError("Müşteri seçimi zorunludur.")
        req = {"urun_kodu": "Ürün kodu", "urun_adi": "Ürün adı veya model", "seri_no": "Seri numarası",
               "gonderen": "Gönderen firma veya kişi"}
        for k, label in req.items():
            if not clean(form.get(k)):
                raise UserError(f"{label} zorunludur.")
        if form.get("seri_dogrulandi") != "1":
            raise UserError("Seri numarası depocu tarafından doğrulanmadan kabul işlemi tamamlanamaz. "
                            "Seri numarasını ürün etiketiyle karşılaştırıp doğrulama kutusunu işaretleyin.")
        if order and clean(form.get("seri_no")).upper() != order.machine.serial_no.strip().upper():
            raise UserError(f"Seri numarası {order_no(order)} iş emrindeki ürünle ({order.machine.serial_no}) aynı değil. Etiketteki numara "
                            "farklıysa başka bir ürün gelmiştir: Yeni SSH Ürün Kabulü sayfasından kabul edin.")
        arrival = parse_date(form.get("gelis_tarihi"), "Geliş tarihi")
        method = check_choice(form.get("gelis_sekli"), choices(db)["gelis"], "Geliş şekli")
        if form.get("etiket_foto") and not ctx.can("gelen.ssh", "belge"):
            raise Forbidden()
        r = SshReceipt(customer_id=cust.id, product_code=clean(form.get("urun_kodu"), 100),
                       product_name=clean(form.get("urun_adi"), 300), serial_no=clean(form.get("seri_no"), 150),
                       production_date=clean(form.get("uretim_tarihi"), 50), label_info=clean(form.get("etiket_bilgi"), 4000),
                       arrival_date=arrival, sender=clean(form.get("gonderen"), 300), arrival_method=method,
                       received_by=ctx.user.id, note=clean(form.get("aciklama"), 4000),
                       ocr_text=clean(form.get("ocr_metin"), 8000), ocr_fields_json=form.get("ocr_alanlar") or "{}",
                       serial_verified_by=ctx.user.id, serial_verified_at=utcnow())
        try:
            json.loads(r.ocr_fields_json)
        except ValueError:
            r.ocr_fields_json = "{}"
        order = order or _expected_by_serial(db, r.serial_no, cust.id)
        db.add(r)
        db.flush()
        sf = attach_pending(db, form.get("etiket_foto"), "ssh_etiket", ctx.user.id, "ssh_receipt", r.id)
        if sf:
            r.label_photo_id = sf.id
        photos = attach_photos(db, form, "urun_foto", ctx.user.id, "ssh_receipt", r.id,
                               get_setting(db, "gelen_urun_foto_sayisi"))
        db.flush()
    except UserError as e:
        db.rollback()
        values.pop("etiket_foto", None)
        return _form(ctx, form.get("form_token"), values, str(e), form.getlist("urun_foto"),
                     db.get(ServiceOrder, int(form["is_emri"])) if str(form.get("is_emri") or "").isdecimal() else None)
    ocr_fields = json.loads(r.ocr_fields_json or "{}")
    ctx.audit("URUN_KABULU", "ssh_receipt", r.id, ssh_no(r), None,
              {"kategori": "SSH", "musteri": cust.name, "urun_kodu": r.product_code, "seri_no": r.serial_no,
               "ocr_seri_no": ocr_fields.get("seri_no"), "seri_no_dogrulandi": True, "gelis_tarihi": arrival,
               "etiket_fotografi": bool(r.label_photo_id), "urun_fotografi": len(photos),
               "is_emri": order_no(order) if order else None})
    if order:
        attach_receipt(ctx, order, r)
    db.commit()
    return redirect(f"/ssh/kayit/{r.id}", ctx.request, f"SSH ürünü {ssh_no(r)} numarasıyla kabul edildi"
                    + (f" ve {order_no(order)} iş emrine bağlandı." if order else "."))


@router.get("/gelen/ssh/kayitlar")
def in_records(ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.ssh")
    stmt = select(SshReceipt)
    st = ctx.request.query_params.get("durum")
    if st == "acik":
        stmt = stmt.where(SshReceipt.status == "ACIK")
    elif st == "gonderildi":
        stmt = stmt.where(SshReceipt.status == "GONDERILDI")
    stmt = date_range(ctx.request, stmt, SshReceipt.arrival_date)
    lst = Listing(ctx.request, stmt, RECEIPT_SORT, "-no", RECEIPT_SEARCH, db=ctx.db)
    return render(ctx, "list.html", title="SSH Servis Ürünleri", crumb="SSH / Gelen", tabs=IN_TABS, tab_active="kayit",
                  lst=lst, cols=RECEIPT_COLS, rows=receipt_rows(lst.items), date_filter=True,
                  search_ph="Ürün kodu, model, seri no, gönderen",
                  filters=[("durum", "Durum", [("acik", "Açık (fabrikada / personelde)"), ("gonderildi", "Gönderildi")])])


@router.get("/ssh/kayit/{rid}")
def detail(rid: int, ctx: Ctx = Depends(login_required)):
    if not any(ctx.can(p) for p in VIEW_PAGES):
        raise Forbidden()
    r = get_or_404(ctx.db, SshReceipt, rid)
    if not ctx.sees_order(r.order_id):
        raise Forbidden("Bu kayıt size atanmış bir işe ait değil.")
    ocr_fields = json.loads(r.ocr_fields_json or "{}")
    return render(ctx, "ssh_detail.html", title=f"SSH kaydı {ssh_no(r)}", r=r, no=ssh_no(r), state=ssh_state(r),
                  holder=holder(r), days=days_in(r), ocr_fields=ocr_fields, staff=ssh_staff(ctx.db),
                  token=ctx.new_form_token(), today=today_local().isoformat())


@router.post("/ssh/kayit/{rid}/teslim")
async def handover(rid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("gelen.ssh", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    try:
        ctx.claim_form_token(form.get("form_token"))
        r = db.execute(select(SshReceipt).where(SshReceipt.id == rid).with_for_update()).scalar_one_or_none()
        if r is None:
            raise UserError("Kayıt bulunamadı.")
        if r.status != "ACIK":
            raise UserError("Gönderilmiş (kapanmış) bir SSH kaydı personele teslim edilemez.")
        try:
            staff = db.get(User, int(form.get("personel") or 0))
        except ValueError:
            staff = None
        if staff is None or not staff.is_ssh_staff or not staff.is_active:
            raise UserError("Teslim edilen SSH personeli seçilmelidir.")
        hd = parse_date(form.get("teslim_tarihi"), "Teslim tarihi")
        if hd < r.arrival_date:
            raise UserError("Teslim tarihi geliş tarihinden önce olamaz.")
        prev = holder(r)
        h = SshHandover(receipt_id=r.id, staff_id=staff.id, handover_date=hd, note=clean(form.get("aciklama"), 4000),
                        created_by=ctx.user.id)
        db.add(h)
        db.flush()
    except UserError as e:
        db.rollback()
        return redirect(f"/ssh/kayit/{rid}", ctx.request, str(e), "error")
    ctx.audit("SSH_PERSONEL_TESLIMI", "ssh_handover", h.id, ssh_no(r), {"kimde": prev},
              {"kimde": staff.full_name, "teslim_tarihi": hd})
    db.commit()
    return redirect(f"/ssh/kayit/{rid}", ctx.request, f"Ürün {staff.full_name} adlı SSH personeline teslim edildi.")


# ------------------------------------------------------------------ SSH takip ekranları
def _tabs(ctx):
    return [t for t in SSH_TABS if ctx.can(t[2])]


@router.get("/ssh")
def ssh_home(ctx: Ctx = Depends(login_required)):
    t = _tabs(ctx)
    if not t:
        raise Forbidden()
    return redirect(t[0][1])


@router.get("/ssh/gelen")
def v_in(ctx: Ctx = Depends(login_required)):
    ctx.require("ssh.gelen")
    db, x = ctx.db, factory_items(ctx.db, ctx.request.query_params.get("yer")).c
    stmt = date_range(ctx.request, select(x.tur, x.id), x.gelis)
    lst = Listing(ctx.request, stmt, {"no": [x.tur, x.id], "kod": x.kod, "seri": x.seri, "tarih": [x.tur, x.gelis, x.id]}, "tarih",
                  [x.kod, x.model, x.seri, x.musteri], db=db)
    rows = []
    for kind, oid in lst.items:
        if kind == "K":
            r = db.get(SshReceipt, oid)
            row = receipt_rows([r])[0]
            h = r.handovers[-1] if r.handovers else None  # ürünün şu an kimde olduğunu gösteren son teslim
            row["cells"] += [fmt_date(h.handover_date) if h else "", h.creator.full_name if h else ""]
        else:  # depo kabulü olmayan iş emri: geliş tarihi ve teslim bilgisi yoktur
            o = db.get(ServiceOrder, oid)
            no = rec_no("SRV", o.id)
            row = R([link(no, f"/ssh/servis/{o.id}") if ctx.can("srv.servis") else no, o.customer.name, o.machine.stock_code, o.machine.model,
                     o.machine.serial_no, "", {"badge": o.status.name, "color": o.status.color}, o.staff_names, "", "", ""])
        rows.append(row)
    return render(ctx, "list.html", title="Gelen SSH Ürünleri", crumb="SSH – Satış Sonrası Hizmetler", tabs=_tabs(ctx),
                  tab_active="ssh.gelen", lst=lst, cols=RECEIPT_COLS + [C("Personele teslim tarihi"), C("Teslim eden")], rows=rows,
                  date_filter=True, filters=[("yer", "Nerede", [("depoda", "Depoda"), ("personelde", "SSH personelinde"),
                                                                ("isemri", "Depo kabulü yok (iş emri)")])],
                  intro="Fabrikada bulunan (depoda veya SSH personelinde) SSH ürünleri. İşleme alınmayanlar Servis Listesi'nde bekler. "
                        "SRV numaralılar, depo kabulü olmayan ama iş emri durumu fabrikada olan ürünlerdir.",
                  search_ph="Ürün kodu, model, seri no, müşteri")


@router.get("/ssh/personel")
def v_staff(ctx: Ctx = Depends(login_required)):
    """Eski sayfa Gelen SSH Ürünleri ile birleştirildi (Emine kararı); eski bağlantılar çalışmaya devam eder."""
    ctx.require("ssh.gelen")
    return redirect("/ssh/gelen?yer=personelde")


@router.get("/ssh/gonderilen")
def v_sent(ctx: Ctx = Depends(login_required)):
    ctx.require("ssh.gonderilen")
    stmt = date_range(ctx.request, select(SshShipment).join(SshReceipt), SshShipment.ship_date)
    lst = Listing(ctx.request, stmt, {"tarih": [SshShipment.ship_date, SshShipment.id]}, "-tarih",
                  [SshReceipt.serial_no, SshReceipt.product_code, SshShipment.recipient], db=ctx.db)
    rows = [R([link(ssh_no(s.receipt), f"/ssh/kayit/{s.receipt_id}"), s.receipt.customer.name, s.receipt.product_name,
               s.receipt.serial_no, fmt_date(s.receipt.arrival_date), fmt_date(s.ship_date), s.recipient, s.method,
               s.days_in_factory]) for s in lst.items]
    return render(ctx, "list.html", title="Gönderilen SSH Ürünleri", crumb="SSH – Satış Sonrası Hizmetler",
                  tabs=_tabs(ctx), tab_active="ssh.gonderilen", lst=lst, rows=rows, date_filter=True,
                  cols=[C("SSH no"), C("Müşteri"), C("Ürün"), C("Seri no"), C("Geliş tarihi"), C("Gönderim tarihi", "tarih"),
                        C("Gönderilen"), C("Gönderim şekli"), C("Fabrikada (gün)", num=True)],
                  search_ph="Seri no, ürün kodu, alıcı")


@router.get("/ssh/malzeme")
def v_material(ctx: Ctx = Depends(login_required)):
    ctx.require("ssh.malzeme")
    stmt = select(MaterialShipmentItem).join(MaterialShipment)
    stmt = date_range(ctx.request, stmt, MaterialShipment.ship_date)
    lst = Listing(ctx.request, stmt, {"tarih": [MaterialShipment.ship_date, MaterialShipmentItem.id]}, "-tarih",
                  [MaterialShipmentItem.stock_code, MaterialShipmentItem.product_name], db=ctx.db)
    rows = [R([rec_no("MLZ", i.shipment_id), fmt_date(i.shipment.ship_date), i.shipment.staff.full_name, i.stock_code,
               i.product_name, f"{fmt_num(i.qty)} {i.unit}".strip(), i.shipment.method]) for i in lst.items]
    return render(ctx, "list.html", title="SSH Personeline Gönderilen Malzemeler", crumb="SSH – Satış Sonrası Hizmetler",
                  tabs=_tabs(ctx), tab_active="ssh.malzeme", lst=lst, rows=rows, date_filter=True,
                  cols=[C("Gönderim no"), C("Gönderim tarihi", "tarih"), C("SSH personeli"), C("Stok kodu"), C("Ürün adı"),
                        C("Miktar", num=True), C("Gönderim şekli")], search_ph="Stok kodu, ürün",
                  intro="Gönderilen malzeme personelin SSH parça stoğuna eklenir; güncel miktarlar Depo (SSH Parça Stoğu) sayfasındadır.")


@router.get("/ssh/gecmis")
def v_history(ctx: Ctx = Depends(login_required)):
    ctx.require("ssh.gecmis")
    stmt = date_range(ctx.request, select(SshReceipt), SshReceipt.arrival_date)
    lst = Listing(ctx.request, stmt, RECEIPT_SORT, "-no", RECEIPT_SEARCH, db=ctx.db)
    return render(ctx, "list.html", title="SSH Geçmiş Kayıtlar", crumb="SSH – Satış Sonrası Hizmetler", tabs=_tabs(ctx),
                  tab_active="ssh.gecmis", lst=lst, cols=RECEIPT_COLS, rows=receipt_rows(lst.items), date_filter=True,
                  search_ph="Ürün kodu, model, seri no, gönderen")
