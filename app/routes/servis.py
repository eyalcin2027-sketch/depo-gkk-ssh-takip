"""SSH teknik servis: iş emri, servis listesi, personel atama, ajanda ve grafikler."""
import calendar
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from ..files import attach_pending, attach_photos, photos_of
from ..models import Attachment, AuditLog, Customer, Product, SshReceipt, User, utcnow
from ..models_servis import (COST_KINDS as COST, FIELDCO_AMOUNT, Accessory, ChecklistAnswer, ChecklistQuestion, Fault, Labor, Machine, News, PartDiagram, PartRequest, ServiceDef, ServiceDocument, ServiceHistory, ServiceLine, ServiceOrder, StaffSignature,
                             ServiceRegion, Vehicle)
from ..security import Ctx, login_required
from ..utils import (D, UserError, clean, fmt_date, fmt_dt, fmt_money, fmt_num, get_setting, local_day_bounds_utc, name_key, parse_date,
                     parse_decimal, rec_no, today_local)
from ..web import C, Listing, R, date_range, link, redirect, render
from .common import check_choice, get_or_404, read_form
from ..services.fabrika import ARRIVED_STATUS
from ..services.parca_stok import move, places
from .audit_log import ACTION_LABELS
from .returns import active_product
from .servis_aktar import excel_action
from .servis_imza import can_set_signature
from .servis_tanim import fmt_local, options, order_no, parse_dt, pick

router = APIRouter()

TABS = [("detay", "Detaylar"), ("ariza", "Arızalar"), ("randevu", "Personel & Randevu"), ("maliyet", "Maliyet Kalemi"),
        ("kontrol", "Kontrol Listesi"), ("dosya", "Dosya"), ("aksesuar", "Aksesuar"), ("cagri", "Çağrı"), ("kayit", "İşlem Kayıtları")]
LINE_KINDS = {"BILDIRILEN": ("ariza", "Bildirilen arıza"), "TESPIT": ("ariza", "Tespit edilen arıza"),
              "AKSESUAR": ("aksesuar", "Aksesuar"), "CAGRI": ("cagri", "Çağrı")}
CHARGE = ["Ücretli", "Garanti"]


def status_badge(o):
    return {"badge": o.status.name, "color": o.status.color}


def audit_text(raw):
    """İşlem kaydındaki JSON'u ekranda okunur hale getirir."""
    data = json.loads(raw) if raw else {}
    return "; ".join(f"{k.replace('_', ' ')}: {', '.join(v) if isinstance(v, list) else v}" for k, v in data.items()
                     if v not in (None, "")) or "—"


def totals(o):
    out = {}
    for x in o.lines:
        if x.is_active and x.kind in COST and x.charge == "Ücretli":
            out[x.currency] = out.get(x.currency, Decimal(0)) + D(x.amount)
    return " + ".join(fmt_money(v, c) for c, v in out.items())


# ------------------------------------------------------------------ servis listesi
def _waiting():
    """Deponun kabul ettiği, SSH'nin henüz işleme almadığı ürünler."""
    return select(SshReceipt).where(SshReceipt.status == "ACIK", SshReceipt.order_id.is_(None))


def _list_tabs(db):
    n = db.execute(select(func.count()).select_from(_waiting().subquery())).scalar()
    return [(t, f"/ssh/servis?gorunum={k}", k) for k, t in (("bekleyen", f"İşleme Alınacaklar ({n})"), ("acik", "Açık İşler"),
                                                            ("kapali", "Kapalı İşler"), ("tumu", "Tümü"))]


def _waiting_list(ctx):
    db = ctx.db
    stmt = date_range(ctx.request, _waiting().join(Customer, SshReceipt.customer_id == Customer.id), SshReceipt.arrival_date)
    lst = Listing(ctx.request, stmt, {"tarih": [SshReceipt.arrival_date, SshReceipt.id], "seri": SshReceipt.serial_no,
                                      "musteri": Customer.name}, "tarih",
                  [SshReceipt.serial_no, SshReceipt.product_name, SshReceipt.product_code, Customer.name], db=db)
    can = ctx.can("srv.servis", "olustur")
    rows = [R([link(rec_no("SSH", r.id), f"/ssh/kayit/{r.id}"), fmt_date(r.arrival_date), (today_local() - r.arrival_date).days,
               r.customer.name, r.product_name, r.serial_no, r.note, r.receiver.full_name,
               link("İşleme al", f"/ssh/servis/yeni?kabul={r.id}") if can else ""]) for r in lst.items]
    actions = [("İş emri oluştur (fabrikaya gelmeyen ürün)", "/ssh/servis/yeni", "")] if can else []
    actions += excel_action(ctx, "servisler")
    return render(ctx, "list.html", title="Servis Listesi", crumb="SSH – Teknik Servis", tabs=_list_tabs(db), tab_active="bekleyen",
                  lst=lst, rows=rows, date_filter=True, head_actions=actions, search_ph="Seri no, ürün, müşteri", keep={"gorunum": "bekleyen"},
                  intro="Deponun kabul ettiği SSH ürünleri buraya kendiliğinden düşer. İşleme alınca iş emri açılır.",
                  empty="İşleme alınmayı bekleyen ürün yok.",
                  cols=[C("SSH no"), C("Geliş tarihi", "tarih"), C("Bekleme (gün)", num=True), C("Müşteri", "musteri"), C("Ürün / model"),
                        C("Seri no", "seri"), C("Kabul açıklaması"), C("Teslim alan"), C("İşlem")])


@router.get("/ssh/servis")
def order_list(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis")
    q = ctx.request.query_params
    stmt = (select(ServiceOrder).join(Machine, ServiceOrder.machine_id == Machine.id)
            .join(Customer, ServiceOrder.customer_id == Customer.id))
    view = q.get("gorunum") or "acik"
    if view == "bekleyen":
        return _waiting_list(ctx)
    if view == "acik":
        stmt = stmt.where(ServiceOrder.closed_at.is_(None))
    elif view == "kapali":
        stmt = stmt.where(ServiceOrder.closed_at.is_not(None))
    for key, col in (("durum", ServiceOrder.status_id), ("personel", ServiceOrder.staff_id), ("tur", ServiceOrder.type_id)):
        if (q.get(key) or "").isdecimal():
            stmt = stmt.where(col == int(q[key]))
    stmt = date_range(ctx.request, stmt, ServiceOrder.created_at, utc=True)
    lst = Listing(ctx.request, stmt, {"no": ServiceOrder.id, "tarih": ServiceOrder.created_at, "seri": Machine.serial_no, "model": Machine.model,
                                      "musteri": Customer.name, "planlama": ServiceOrder.appt_start, "bitis": ServiceOrder.closed_at}, "-no",
                  [Machine.serial_no, Machine.model, Customer.name, ServiceOrder.complaint, ServiceOrder.done_text, ServiceOrder.ext_no], db=ctx.db)
    # Sütunların adı ve sırası Fieldco'daki Servis Listesi ile aynıdır (Emine isteği)
    rows = [R([totals(o), link(order_no(o), f"/ssh/servis/{o.id}"), fmt_dt(o.created_at), o.machine.serial_no,
               o.machine.device.name if o.machine.device else "", o.machine.model, status_badge(o), o.customer.name,
               o.location.name if o.location else "", o.location.city if o.location else "", o.location.district if o.location else "",
               o.staff.full_name if o.staff else "", fmt_local(o.appt_start) if o.appt_start else "", o.region.name if o.region else "",
               {"text": o.complaint, "clip": True}, {"text": o.done_text, "clip": True}, o.type.name, o.priority.name if o.priority else "",
               o.machine.brand.name if o.machine.brand else "", fmt_dt(o.closed_at) if o.closed_at else ""]) for o in lst.items]
    tabs = _list_tabs(ctx.db)
    actions = [("İş emri oluştur", "/ssh/servis/yeni", "btn-primary")] if ctx.can("srv.servis", "olustur") else []
    actions += excel_action(ctx, "servisler")
    return render(ctx, "list.html", title="Servis Listesi", crumb="SSH – Teknik Servis", tabs=tabs, tab_active=view, lst=lst,
                  rows=rows, date_filter=True, head_actions=actions, search_ph="Seri no, model, müşteri, açıklama", keep={"gorunum": view},
                  cols=[C("Tutar", num=True), C("Kayıt no", "no"), C("Kayıt tarihi", "tarih"), C("Seri no", "seri"), C("Ürün kategori"), C("Model", "model"),
                        C("Servis durumu"), C("Müşteri", "musteri"), C("Konum"), C("Şehir"), C("İlçe"), C("Personel"), C("Planlama", "planlama"),
                        C("Servis merkezi"), C("Servis kayıt açıklama"), C("Servis yapılanlar"), C("Servis türü"), C("Öncelik"), C("Marka"),
                        C("Bitiş tarihi", "bitis")],
                  filters=[("durum", "Servis durumu", options(ctx.db, "servis_durumu")),
                           ("personel", "Personel", options(ctx.db, "staff")), ("tur", "Servis türü", options(ctx.db, "servis_turu"))])


# ------------------------------------------------------------------ iş emri oluşturma
def _machine_by_serial(db, serial):
    return db.execute(select(Machine).where(func.upper(func.trim(Machine.serial_no)) == func.upper(func.trim(serial)))
                      .limit(1)).scalar_one_or_none()


def _open_orders(db, machine):
    return db.execute(select(ServiceOrder).where(ServiceOrder.machine_id == machine.id, ServiceOrder.closed_at.is_(None))
                      .order_by(ServiceOrder.id.desc())).scalars().all() if machine else []


def _waiting_receipt(db, rid):
    r = db.execute(_waiting().where(SshReceipt.id == int(rid)).with_for_update()).scalar_one_or_none() if str(rid).isdecimal() else None
    if r is None:
        raise UserError("Bu SSH kabulü işleme alınmış, gönderilmiş veya bulunamadı.")
    return r


def _new_form(ctx, token, values, error=None):
    db = ctx.db
    receipt = _waiting_receipt(db, values["kabul"]) if values.get("kabul") else None
    uid = str(values.get("urun") or "")
    machine = _machine_by_serial(db, receipt.serial_no) if receipt else (db.get(Machine, int(uid)) if uid.isdecimal() else None)
    history = db.execute(select(ServiceOrder).where(ServiceOrder.machine_id == machine.id).order_by(ServiceOrder.id.desc())
                         .limit(20)).scalars().all() if machine else []
    ref = {k: options(db, k) for k in ("servis_turu", "istek_sekli", "oncelik", "servis_durumu", "region", "staff")}
    if receipt and "status_id" not in values:
        started = [i for i, name in ref["servis_durumu"] if name == "İşlemde / Tamir Aşamasında"]
        values = {"complaint": receipt.note, **({"status_id": started[0]} if started else {}), **values}
    return render(ctx, "servis_yeni.html", title="Ürünü İşleme Al" if receipt else "İş Emri Oluştur", token=token, values=values,
                  machine=machine, receipt=receipt, open_orders=_open_orders(db, machine) if receipt else [],
                  machines=[] if machine or receipt else options(db, "machine"), history=history, ref=ref, order_no=order_no,
                  status_badge=status_badge, error=error)


@router.get("/ssh/servis/yeni")
def order_new(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis", "olustur")
    return _new_form(ctx, ctx.new_form_token(), dict(ctx.request.query_params))


@router.post("/ssh/servis/yeni")
async def order_create(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    try:
        ctx.claim_form_token(form.get("form_token"))
        receipt = _waiting_receipt(db, form.get("kabul")) if form.get("kabul") else None
        if receipt:
            mach = _machine_by_serial(db, receipt.serial_no)
            if mach is None:  # ilk kez gelen ürün, kabul bilgileriyle Müşteri Ürünleri'ne eklenir
                mach = Machine(serial_no=receipt.serial_no.strip(), customer_id=receipt.customer_id, model=receipt.product_name[:200],
                               stock_code=receipt.product_code)
                db.add(mach)
                db.flush()
        else:
            mach = db.get(Machine, pick(db, "machine", form.get("urun"), "Müşteri ürünü", True))
            already = _open_orders(db, mach)
            kind = db.get(ServiceDef, int(form["type_id"])) if str(form.get("type_id") or "").isdecimal() else None
            if already and not (kind and name_key(kind.name) == name_key("Montaj")):  # Fieldco'daki kural
                raise UserError(f"Bu ürünün açık iş emri var ({order_no(already[0])}). O iş emri kapanmadan yenisi yalnızca montaj için açılabilir.")
        if receipt and _open_orders(db, mach):
            raise UserError("Bu seri numarasının açık iş emri var. Yeni iş emri açmak yerine kabulü o iş emrine bağlayın.")
        customer_id = receipt.customer_id if receipt else mach.customer_id
        complaint = clean(form.get("complaint"), 4000)
        if not complaint:
            raise UserError("Bildirilen arıza / talep açıklaması zorunludur.")
        start, end = _appt(form)
        o = ServiceOrder(machine_id=mach.id, customer_id=customer_id,
                         location_id=mach.location_id if customer_id == mach.customer_id else None,
                         status_id=pick(db, "servis_durumu", form.get("status_id"), "Servis durumu", True),
                         type_id=pick(db, "servis_turu", form.get("type_id"), "Servis türü", True),
                         request_id=pick(db, "istek_sekli", form.get("request_id"), "İstek şekli"),
                         priority_id=pick(db, "oncelik", form.get("priority_id"), "Öncelik"),
                         region_id=pick(db, "region", form.get("region_id"), "Servis"),
                         staff_id=pick(db, "staff", form.get("staff_id"), "Personel"),
                         complaint=complaint, appt_start=start, appt_end=end, created_by=ctx.user.id)
        db.add(o)
        db.flush()
        if receipt:
            receipt.order_id = o.id
        db.flush()
    except UserError as e:
        db.rollback()
        return _new_form(ctx, form.get("form_token"), dict(form), str(e))
    ctx.audit("SERVIS_IS_EMRI", "srv_order", o.id, order_no(o), None,
              {"seri_no": mach.serial_no, "musteri": db.get(Customer, customer_id).name, "aciklama": complaint,
               "ssh_kabul": rec_no("SSH", receipt.id) if receipt else None})
    db.commit()
    return redirect(f"/ssh/servis/{o.id}", ctx.request, f"{order_no(o)} numaralı iş emri oluşturuldu.")


def attach_receipt(ctx, o, r):
    """Depo kabulünü açık iş emrine bağlar; iş emrinin durumu "Fabrikaya Alındı" olur."""
    r.order_id = o.id
    before = _state(o)
    arrived = ctx.db.execute(select(ServiceDef).where(ServiceDef.kind == "servis_durumu", ServiceDef.name == ARRIVED_STATUS,
                                                      ServiceDef.is_active.is_(True))).scalar_one_or_none()
    if arrived:
        o.status_id = arrived.id
    _audit_change(ctx, o, before)
    ctx.audit("SERVIS_KABUL_BAGLAMA", "srv_order", o.id, order_no(o), None, {"ssh_kabul": rec_no("SSH", r.id)})


@router.post("/ssh/servis/kabul/{rid}/bagla")
async def receipt_link(rid: int, ctx: Ctx = Depends(login_required)):
    """Kabul edilen ürünü, aynı seri numarasının zaten açık olan iş emrine bağlar."""
    ctx.require("srv.servis", "olustur")
    form = await read_form(ctx)
    db = ctx.db
    try:
        r = _waiting_receipt(db, rid)
        o = _open_order(db, int(form.get("is_emri")) if str(form.get("is_emri") or "").isdecimal() else 0)
        if o not in _open_orders(db, _machine_by_serial(db, r.serial_no)):
            raise UserError("Seçilen iş emri bu seri numarasına ait değil.")
        attach_receipt(ctx, o, r)
    except UserError as e:
        db.rollback()
        return redirect("/ssh/servis?gorunum=bekleyen", ctx.request, str(e), "error")
    db.commit()
    return redirect(f"/ssh/servis/{o.id}", ctx.request, f"{rec_no('SSH', rid)} kabulü {order_no(o)} iş emrine bağlandı.")


def _appt(form):
    start = parse_dt(form.get("appt_start"), "Randevu başlangıcı")
    end = parse_dt(form.get("appt_end"), "Randevu bitişi")
    if end and (start is None or end <= start):
        raise UserError("Randevu bitişi başlangıçtan sonra olmalıdır.")
    return start, end


# ------------------------------------------------------------------ iş emri ayrıntısı
@router.get("/ssh/servis/{oid}")
def order_detail(oid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis")
    db = ctx.db
    o = get_or_404(db, ServiceOrder, oid)
    tab = ctx.request.query_params.get("sekme") or "detay"
    if tab not in dict(TABS):
        tab = "detay"
    lines = [x for x in o.lines if x.is_active]
    logs = db.execute(select(AuditLog).where(AuditLog.entity_type == "srv_order", AuditLog.entity_id == oid)
                      .order_by(AuditLog.id.desc())).scalars().all() if tab == "kayit" else []
    history = db.execute(select(ServiceHistory).where(ServiceHistory.order_id == oid)
                         .order_by(ServiceHistory.at.desc(), ServiceHistory.id.desc())).scalars().all() if tab == "kayit" else []
    ref = {k: options(db, k, cur) for k, cur in (("servis_durumu", o.status_id), ("servis_turu", o.type_id),
                                                 ("istek_sekli", o.request_id), ("oncelik", o.priority_id),
                                                 ("region", o.region_id), ("staff", o.staff_id))}

    def names(M):
        return db.execute(select(M.name).where(M.is_active.is_(True)).order_by(M.name)).scalars().all()

    def product_files(M, page):
        """Ürün kategorisine uyan dokümanlar; kategorisi boş olanlar her iş emrinde görünür."""
        if tab != "dosya" or not ctx.can(page):
            return []
        same = M.device_id.is_(None) if M is ServiceDocument or o.machine.device_id is None else M.device_id == o.machine.device_id
        if M is ServiceDocument and o.machine.device_id:
            same = same | (M.device_id == o.machine.device_id)
        return db.execute(select(M).where(M.is_active.is_(True), M.file_id.is_not(None), same).order_by(M.name)).scalars().all()

    done = db.execute(select(ServiceDef.name).where(ServiceDef.kind == "yapilan", ServiceDef.is_active.is_(True))).scalars().all()
    other = db.execute(select(func.count(ServiceOrder.id)).where(ServiceOrder.machine_id == o.machine_id,
                                                                 ServiceOrder.id != o.id)).scalar()
    return render(ctx, "servis_detay.html", title=f"İş emri {order_no(o)}", o=o, no=order_no(o), tab=tab, lines=lines, logs=logs, history=history,
                  tabs=[(t, f"/ssh/servis/{oid}?sekme={k}", k) for k, t in TABS], ref=ref, COST=COST, CHARGE=CHARGE,
                  faults=names(Fault), accessories=names(Accessory), labors=names(Labor), vehicles=names(Vehicle), done=done,
                  outside=db.execute(select(ServiceDef.name).where(ServiceDef.kind == "dis_servis", ServiceDef.is_active.is_(True))).scalars().all(),
                  status=status_badge(o), total=totals(o), currencies=get_setting(db, "para_birimleri"), other=other,
                  checklist=_checklist(db, o) if tab == "kontrol" else [],
                  product_docs=product_files(ServiceDocument, "srv.dokuman") + product_files(PartDiagram, "srv.patlak"),
                  files=photos_of(db, "srv_order", oid, None),
                  part_requests=db.execute(select(PartRequest).where(PartRequest.order_id == oid).order_by(PartRequest.id)).scalars().all(),
                  places=places(db), place_names=dict(places(db, only_active=False)),
                  accept_files=[f for r in o.receipts for f in ([r.label_photo] if r.label_photo else []) + photos_of(db, "ssh_receipt", r.id)],
                  in_factory=_in_factory(o), all_ready=all(r.ready_at for r in _in_factory(o)), fmt_local=fmt_local, token=ctx.new_form_token(),
                  audit_text=audit_text, audit_label=lambda t: ACTION_LABELS.get(t, t),
                  can_edit=ctx.can("srv.servis", "duzenle") and o.closed_at is None)


@router.get("/ssh/servis/{oid}/form")
def order_form(oid: int, ctx: Ctx = Depends(login_required)):
    """Müşteriye verilen, fiyat içermeyen yazdırılabilir servis formu."""
    ctx.require("srv.servis")
    o = get_or_404(ctx.db, ServiceOrder, oid)
    lines = [x for x in o.lines if x.is_active]
    sign = ctx.db.get(StaffSignature, o.staff_id) if o.staff_id else None
    return render(ctx, "servis_formu.html", sign=sign, can_sign=o.staff_id is not None and can_set_signature(ctx, o.staff), title=f"Servis formu {order_no(o)}", o=o, no=order_no(o), COST=COST, fmt_local=fmt_local,
                  faults=[x.text for x in lines if x.kind == "BILDIRILEN"], found=[x.text for x in lines if x.kind == "TESPIT"],
                  accessories=[x.text for x in lines if x.kind == "AKSESUAR"],
                  costs=[x for x in lines if x.kind in COST and x.text != FIELDCO_AMOUNT])


def _open_order(db, oid, version=None):
    o = db.execute(select(ServiceOrder).where(ServiceOrder.id == oid).with_for_update()).scalar_one_or_none()
    if o is None:
        raise UserError("İş emri bulunamadı.")
    if o.closed_at is not None:
        raise UserError("Kapalı iş emri değiştirilemez. Önce yeniden açın.")
    if version is not None and str(o.version) != str(version):
        raise UserError("Bu iş emri siz işlem yaparken değiştirildi. Güncel bilgiler gösteriliyor, değişikliğinizi tekrar yapın.")
    return o


def _state(o):
    return {"durum": o.status.name, "personel": o.staff.full_name if o.staff else None, "yapilanlar": o.done_text,
            "randevu": o.appt_start, "randevu_bitis": o.appt_end, "servis": o.region.name if o.region else None,
            "tur": o.type.name, "oncelik": o.priority.name if o.priority else None, "ariza_aciklama": o.complaint,
            "istek": o.request.name if o.request else None, "ozel_aciklama": o.note}


def _audit_change(ctx, o, before, action="SERVIS_GUNCELLEME"):
    ctx.db.flush()
    ctx.db.refresh(o)
    after = _state(o)
    diff = [k for k in after if after[k] != before[k]]
    if diff:
        ctx.audit(action, "srv_order", o.id, order_no(o), {k: before[k] for k in diff}, {k: after[k] for k in diff})


@router.post("/ssh/servis/{oid}/kaydet")
async def order_save(oid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    tab = form.get("sekme") if form.get("sekme") in dict(TABS) else "detay"
    url = f"/ssh/servis/{oid}?sekme={tab}"
    try:
        o = _open_order(db, oid, form.get("version") or "")
        before = _state(o)
        if tab == "detay":
            o.status_id = pick(db, "servis_durumu", form.get("status_id"), "Servis durumu", True, o.status_id)
            o.type_id = pick(db, "servis_turu", form.get("type_id"), "Servis türü", True, o.type_id)
            o.request_id = pick(db, "istek_sekli", form.get("request_id"), "İstek şekli", current=o.request_id)
            o.priority_id = pick(db, "oncelik", form.get("priority_id"), "Öncelik", current=o.priority_id)
            o.done_text = clean(form.get("done_text"), 8000)
            o.note = clean(form.get("note"), 4000)
        elif tab == "ariza":
            o.complaint = clean(form.get("complaint"), 4000)
            if not o.complaint:
                raise UserError("Arıza açıklaması zorunludur.")
        elif tab == "randevu":
            o.appt_start, o.appt_end = _appt(form)
            o.region_id = pick(db, "region", form.get("region_id"), "Servis", current=o.region_id)
            o.staff_id = pick(db, "staff", form.get("staff_id"), "Personel", current=o.staff_id)
        _audit_change(ctx, o, before)
    except UserError as e:
        db.rollback()
        return redirect(url, ctx.request, str(e), "error")
    db.commit()
    return redirect(url, ctx.request, "İş emri kaydedildi.")


def _checklist(db, o):
    """[(soru, cevap | None)]: ürünün kategorisine uyan aktif sorular ve daha önce cevaplananlar; alt sorular üst sorunun altında."""
    answers = {a.question_id: a for a in db.execute(select(ChecklistAnswer).where(ChecklistAnswer.order_id == o.id)).scalars()}
    Q = ChecklistQuestion
    fits = Q.is_active.is_(True) & (Q.device_id.is_(None) | (Q.device_id == o.machine.device_id))
    qs = db.execute(select(Q).where(fits | Q.id.in_(answers)).order_by(Q.list_name, Q.sort, Q.id)).scalars().all()
    ids = {x.id for x in qs}
    out = []
    for x in qs:
        if x.parent_id not in ids:
            out += [x] + [c for c in qs if c.parent_id == x.id]
    return [(x, answers.get(x.id)) for x in out]


@router.post("/ssh/servis/{oid}/kontrol")
async def order_checklist(oid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    url = f"/ssh/servis/{oid}?sekme=kontrol"
    before, after = {}, {}
    try:
        ctx.claim_form_token(form.get("form_token"))
        o = _open_order(db, oid)
        for x, a in _checklist(db, o):
            if f"cevap_{x.id}" not in form:  # sayfa açıldıktan sonra eklenen soru
                continue
            v = clean(form.get(f"cevap_{x.id}"), 2000)
            if x.answer_type == "Evet / Hayır" and v not in ("", "Evet", "Hayır"):
                raise UserError(f"\"{x.name}\" için Evet veya Hayır seçilmelidir.")
            if x.answer_type == "Sayı" and v:
                v = fmt_num(parse_decimal(v, x.name, allow_zero=True))
            sf = attach_pending(db, form.get(f"foto_{x.id}"), "servis_dosya", ctx.user.id, "srv_order", o.id) if x.photo else None
            if v == (a.answer if a else "") and sf is None:
                continue
            if sf is not None:  # fotoğraf iş emrinin Dosya sekmesinde de görünür
                db.add(Attachment(entity_type="srv_order", entity_id=o.id, file_id=sf.id))
            before[x.name] = a.answer if a else None
            if a is None:
                a = ChecklistAnswer(order_id=o.id, question_id=x.id)
                db.add(a)
            a.answer, a.answered_by = v, ctx.user.id
            if sf is not None:
                a.file_id = sf.id
            after[x.name] = v + (" (fotoğraf eklendi)" if sf is not None else "")
        db.flush()
    except UserError as e:
        db.rollback()
        return redirect(url, ctx.request, str(e), "error")
    if after:
        ctx.audit("SERVIS_KONTROL", "srv_order", o.id, order_no(o), before, after)
    db.commit()
    return redirect(url, ctx.request, "Kontrol listesi kaydedildi.")


def _in_factory(o):
    return [r for r in o.receipts if r.status == "ACIK"]


@router.post("/ssh/servis/{oid}/hazir")
async def order_ready(oid: int, ctx: Ctx = Depends(login_required)):
    """SSH işi bitirdi: ürün deponun "Sevke Hazır" listesine düşer (geri=1 ile listeden çekilir)."""
    ctx.require("srv.servis", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    undo = form.get("geri") == "1"
    try:
        o = _open_order(db, oid, form.get("version") or "")
        items = [r for r in _in_factory(o) if (r.ready_at is not None) == undo]
        if not items:
            raise UserError("Fabrikada bu işlem için uygun ürün yok.")
        if not undo and not o.done_text:
            raise UserError("Sevke hazır yapmadan önce Yapılanlar alanını doldurup kaydedin.")
        for r in items:
            r.ready_at, r.ready_by = (None, None) if undo else (utcnow(), ctx.user.id)
        db.flush()
    except UserError as e:
        db.rollback()
        return redirect(f"/ssh/servis/{oid}", ctx.request, str(e), "error")
    ctx.audit("SERVIS_SEVKE_HAZIR", "srv_order", o.id, order_no(o), {"sevke_hazir": "Evet" if undo else "Hayır"},
              {"sevke_hazir": "Hayır" if undo else "Evet", "ssh_kabul": [rec_no("SSH", r.id) for r in items]})
    db.commit()
    return redirect(f"/ssh/servis/{oid}", ctx.request, "Ürün sevke hazır listesinden çekildi." if undo else
                    "Ürün deponun Sevke Hazır listesine düştü.")


def close_after_shipment(ctx, r):
    """Depo ürünü gönderince bağlı iş emrini kapatır (Emine kararı). İş emrinin başka ürünü fabrikadaysa açık kalır."""
    db, o = ctx.db, r.order
    if o is None or o.closed_at is not None or any(x.id != r.id for x in _in_factory(o)):
        return None
    before = _state(o)
    done = db.execute(select(ServiceDef).where(ServiceDef.kind == "servis_durumu", ServiceDef.name == "Müşteriye Teslim Edildi",
                                               ServiceDef.is_active.is_(True))).scalar_one_or_none()
    if done:
        o.status_id = done.id
    o.closed_at, o.closed_by = utcnow(), ctx.user.id
    _audit_change(ctx, o, before)
    ctx.audit("SERVIS_KAPATMA", "srv_order", o.id, order_no(o), {"kapali": "Hayır"},
              {"kapali": "Evet", "neden": f"{rec_no('SSH', r.id)} depo tarafından gönderildi"})
    return o


@router.post("/ssh/servis/{oid}/kapat")
async def order_close(oid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis", "onayla")
    form = await read_form(ctx)
    db = ctx.db
    url = f"/ssh/servis/{oid}"
    try:
        o = _open_order(db, oid, form.get("version") or "")
        if _in_factory(o):
            raise UserError("Bu iş emrinin ürünü fabrikada. İşi bitirince \"Sevke hazır\" yapın; depo ürünü gönderince iş emri kendiliğinden kapanır.")
        if not o.done_text:
            raise UserError("İş emrini kapatmadan önce Yapılanlar alanını doldurup kaydedin.")
        o.closed_at, o.closed_by = utcnow(), ctx.user.id
        db.flush()
    except UserError as e:
        db.rollback()
        return redirect(url, ctx.request, str(e), "error")
    ctx.audit("SERVIS_KAPATMA", "srv_order", o.id, order_no(o), {"kapali": False}, {"kapali": True, "durum": o.status.name})
    db.commit()
    return redirect(url, ctx.request, "İş emri kapatıldı.")


@router.post("/ssh/servis/{oid}/ac")
async def order_reopen(oid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis", "onayla")
    await read_form(ctx)
    db = ctx.db
    o = get_or_404(db, ServiceOrder, oid)
    if o.closed_at is not None:
        ctx.audit("SERVIS_YENIDEN_ACMA", "srv_order", o.id, order_no(o), {"kapali": True, "bitis": o.closed_at}, {"kapali": False})
        o.closed_at = o.closed_by = None
        db.commit()
    return redirect(f"/ssh/servis/{oid}", ctx.request, "İş emri yeniden açıldı.")


@router.post("/ssh/servis/{oid}/satir")
async def line_add(oid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    kind = form.get("kind") or ""
    tab = "maliyet" if kind in COST else LINE_KINDS.get(kind, ("detay", ""))[0]
    url = f"/ssh/servis/{oid}?sekme={tab}"
    try:
        ctx.claim_form_token(form.get("form_token"))
        o = _open_order(db, oid)
        if kind not in COST and kind not in LINE_KINDS:
            raise UserError("Geçersiz satır türü.")
        part = None
        x = ServiceLine(order_id=o.id, kind=kind, text=clean(form.get("text"), 2000), created_by=ctx.user.id)
        if kind in COST:
            price, currency = form.get("price"), form.get("currency")
            code = clean(form.get("stock_code"), 700)
            if kind == "PARCA" and code:
                p = part = active_product(db, code)
                x.stock_code, x.text = p.stock_code, x.text or p.name
                if not (form.get("price") or "").strip() and p.sell_price is not None:  # fiyat ürün listesinden
                    price, currency = p.sell_price, p.currency
            x.qty = parse_decimal(form.get("qty"), "Miktar")
            x.price = parse_decimal(price, "Birim fiyat", allow_zero=True)
            x.discount = parse_decimal(form.get("discount"), "İskonto", required=False, allow_zero=True) or Decimal(0)
            if x.discount > 100:
                raise UserError("İskonto %100'den büyük olamaz.")
            x.currency = check_choice(currency, get_setting(db, "para_birimleri"), "Para birimi")
            x.charge = check_choice(form.get("charge"), CHARGE, "Servis tipi")
            x.amount = (x.qty * x.price * (100 - x.discount) / 100).quantize(Decimal("0.01"))
        if not x.text:
            raise UserError("Açıklama zorunludur.")
        db.add(x)
        db.flush()
        if part and form.get("source") != "yok":
            x.source_key = form.get("source") or (f"P:{o.staff_id}" if o.staff_id else "")
            if x.source_key not in dict(places(db)):
                raise UserError("Parçanın hangi stoktan kullanıldığını seçin (veya \"Stoktan düşme\").")
            move(db, ctx.user.id, "IS_EMRI", part, x.qty, src=x.source_key, date=today_local(), line_id=x.id)
    except UserError as e:
        db.rollback()
        return redirect(url, ctx.request, str(e), "error")
    label = COST.get(kind) or LINE_KINDS[kind][1]
    ctx.audit("SERVIS_SATIR_EKLEME", "srv_order", o.id, order_no(o), None,
              {"tur": label, "aciklama": x.text, "miktar": x.qty, "tutar": x.amount, "para": x.currency or None})
    db.commit()
    return redirect(url, ctx.request, f"{label} eklendi.")


@router.post("/ssh/servis/{oid}/satir/{lid}/kaldir")
async def line_remove(oid: int, lid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis", "duzenle")
    await read_form(ctx)
    db = ctx.db
    x = get_or_404(db, ServiceLine, lid)
    try:
        o = _open_order(db, oid)
        if x.order_id != o.id:
            raise UserError("Satır bu iş emrine ait değil.")
    except UserError as e:
        db.rollback()
        return redirect(f"/ssh/servis/{oid}", ctx.request, str(e), "error")
    tab = "maliyet" if x.kind in COST else LINE_KINDS[x.kind][0]
    if x.is_active:
        if x.source_key:  # stoktan düşülen parça alındığı yere geri döner
            move(db, ctx.user.id, "IS_EMRI_IADE", db.execute(select(Product).where(Product.stock_code == x.stock_code)).scalar_one(),
                 x.qty, dst=x.source_key, date=today_local(), line_id=x.id)
        x.is_active = False  # kayıt silinmez, işlem geçmişinde kalır
        ctx.audit("SERVIS_SATIR_KALDIRMA", "srv_order", o.id, order_no(o), {"aciklama": x.text, "tutar": x.amount}, None)
        db.commit()
    return redirect(f"/ssh/servis/{oid}?sekme={tab}", ctx.request, "Satır kaldırıldı.")


@router.post("/ssh/servis/{oid}/dosya")
async def order_files(oid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis", "belge")
    form = await read_form(ctx)
    db = ctx.db
    url = f"/ssh/servis/{oid}?sekme=dosya"
    try:
        ctx.claim_form_token(form.get("form_token"))
        o = _open_order(db, oid)
        out = attach_photos(db, form, "servis_dosya", ctx.user.id, "srv_order", o.id, 0, purpose="servis_dosya")
        if not out:
            raise UserError("Önce en az bir dosya yükleyin.")
        note = clean(form.get("dosya_aciklama"), 1000)
        for f in out:
            f.note = note
        db.flush()
    except UserError as e:
        db.rollback()
        return redirect(url, ctx.request, str(e), "error")
    ctx.audit("SERVIS_DOSYA", "srv_order", o.id, order_no(o), None, {"dosyalar": [f.original_name for f in out], "aciklama": note or None})
    db.commit()
    return redirect(url, ctx.request, f"{len(out)} dosya eklendi.")


# ------------------------------------------------------------------ personel atama
@router.get("/ssh/atama")
def board(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.atama")
    db = ctx.db
    stmt = select(ServiceOrder).where(ServiceOrder.closed_at.is_(None)).order_by(ServiceOrder.id.desc())
    region = ctx.request.query_params.get("servis") or ""
    if region.isdecimal():
        stmt = stmt.where(ServiceOrder.region_id == int(region))
    orders = db.execute(stmt).scalars().all()
    staff = db.execute(select(User).where(User.is_ssh_staff.is_(True), User.is_active.is_(True)).order_by(User.full_name)).scalars().all()
    known = {u.id for u in staff}
    extra = {o.staff_id: o.staff for o in orders if o.staff_id and o.staff_id not in known}  # ayrılan personelin açık işleri
    cols = [(None, "Atanmamış işler")] + [(u.id, u.full_name) for u in staff + list(extra.values())]
    return render(ctx, "servis_atama.html", title="Personel Atama", regions=options(db, "region"), region=region,
                  columns=[(sid, name, [o for o in orders if o.staff_id == sid]) for sid, name in cols], order_no=order_no,
                  status_badge=status_badge, fmt_local=fmt_local, staff=[(u.id, u.full_name) for u in staff],
                  can_assign=ctx.can("srv.atama", "duzenle"))


@router.post("/ssh/atama")
async def assign(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.atama", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    region = form.get("servis") or ""
    url = "/ssh/atama" + (f"?servis={region}" if region.isdecimal() else "")
    ids = [int(x) for x in form.getlist("is") if x.isdecimal()]
    try:
        if not ids:
            raise UserError("Önce atanacak işleri işaretleyin.")
        target = None if form.get("personel") == "yok" else pick(db, "staff", form.get("personel"), "Personel", True)
        for i in ids:
            o = _open_order(db, i)
            before = _state(o)
            o.staff_id = target
            _audit_change(ctx, o, before, "SERVIS_ATAMA")
    except UserError as e:
        db.rollback()
        return redirect(url, ctx.request, str(e), "error")
    db.commit()
    return redirect(url, ctx.request, f"{len(ids)} iş için atama kaydedildi.")


# ------------------------------------------------------------------ ekip takip
@router.get("/ssh/ekip")
def team(ctx: Ctx = Depends(login_required)):
    """Personelin bugünkü randevuları ve açık işleri; telefon konumu izlenmez."""
    ctx.require("srv.ekip")
    db, today = ctx.db, today_local()
    day0 = datetime.combine(today, time())
    lst = Listing(ctx.request, select(User).where(User.is_ssh_staff.is_(True), User.is_active.is_(True)), {"ad": User.full_name}, "ad",
                  [User.full_name], db=db)

    rows = []
    for u in lst.items:
        appts = db.execute(select(ServiceOrder).where(ServiceOrder.staff_id == u.id, ServiceOrder.closed_at.is_(None),
                                                      ServiceOrder.appt_start >= day0, ServiceOrder.appt_start < day0 + timedelta(days=1))
                           .order_by(ServiceOrder.appt_start)).scalars().all()
        n = db.execute(select(func.count(ServiceOrder.id)).where(ServiceOrder.staff_id == u.id, ServiceOrder.closed_at.is_(None))).scalar()
        rows.append(R([u.full_name, u.region.name if u.region else "", u.phone,
                       {"lines": [f"{o.appt_start:%H:%M} {o.customer.name} ({order_no(o)})" for o in appts]}, n]))
    return render(ctx, "list.html", title="Ekip Takip", crumb="SSH – Teknik Servis", lst=lst, rows=rows, search_ph="Personel",
                  intro="Personelin bugünkü randevuları ve üzerindeki açık işler.", empty="SSH personeli yok.",
                  cols=[C("Personel", "ad"), C("Bölge"), C("Telefon"),
                        C("Bugünkü randevular"), C("Açık iş", num=True)])


# ------------------------------------------------------------------ ajanda
MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


@router.get("/ssh/ajanda")
def agenda(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.ajanda")
    db, q, today = ctx.db, ctx.request.query_params, today_local()
    try:
        first = datetime.strptime(q.get("ay") or "", "%Y-%m").date()
        if not 2000 <= first.year <= 2100:
            raise ValueError
    except ValueError:
        first = today.replace(day=1)
    weeks = calendar.Calendar().monthdatescalendar(first.year, first.month)
    lo, hi = weeks[0][0], weeks[-1][-1] + timedelta(days=1)
    stmt = select(ServiceOrder).where(ServiceOrder.appt_start >= datetime.combine(lo, time()),
                                      ServiceOrder.appt_start < datetime.combine(hi, time()))
    if (q.get("personel") or "").isdecimal():
        stmt = stmt.where(ServiceOrder.staff_id == int(q["personel"]))
    if (q.get("servis") or "").isdecimal():
        stmt = stmt.where(ServiceOrder.region_id == int(q["servis"]))
    days = {}
    for o in db.execute(stmt.order_by(ServiceOrder.appt_start)).scalars():
        days.setdefault(o.appt_start.date(), []).append(
            {"t": f"{o.appt_start:%H:%M} {o.customer.name}", "s": o.staff.full_name if o.staff else "Atanmamış",
             "url": f"/ssh/servis/{o.id}" if ctx.can("srv.servis") else "", "c": "gray" if o.closed_at else o.status.color})
    prev, nxt = (first - timedelta(days=1)).strftime("%Y-%m"), (first + timedelta(days=32)).strftime("%Y-%m")
    return render(ctx, "servis_ajanda.html", title="Ajanda", weeks=weeks, days=days, first=first, today=today, prev=prev, nxt=nxt,
                  month=f"{MONTHS[first.month - 1]} {first.year}", staff=options(db, "staff"), regions=options(db, "region"))


# ------------------------------------------------------------------ grafikler
RANGES = [("bugun", "Bugün"), ("hafta", "Bu hafta"), ("ay", "Bu ay"), ("yil", "Bu yıl"), ("12ay", "Son 12 ay"), ("tumu", "Tümü")]


def range_start(key, t: date):
    return {"bugun": t, "hafta": t - timedelta(days=t.weekday()), "ay": t.replace(day=1), "yil": t.replace(month=1, day=1),
            "12ay": t - timedelta(days=365)}.get(key)


@router.get("/ssh/grafikler")
def charts(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.grafik")
    db, t = ctx.db, today_local()
    key = ctx.request.query_params.get("aralik")
    key = key if key in dict(RANGES) else "ay"
    start = range_start(key, t)
    since = local_day_bounds_utc(start)[0] if start else datetime(2000, 1, 1)
    in_range = ServiceOrder.created_at >= since

    def by(col, *where, join=ServiceDef, name=None, empty="Belirtilmemiş"):
        name = name if name is not None else join.name
        rows = db.execute(select(name, func.count(ServiceOrder.id)).select_from(ServiceOrder)
                          .join(Machine, ServiceOrder.machine_id == Machine.id).outerjoin(join, col == join.id)
                          .where(*where).group_by(name).order_by(func.count(ServiceOrder.id).desc())).all()
        return [(n or empty, c) for n, c in rows]

    def count(*where):
        return db.execute(select(func.count(ServiceOrder.id)).where(*where)).scalar()

    is_open = ServiceOrder.closed_at.is_(None)
    groups = [("Açık iş emirleri: servis durumu (şu an)", by(ServiceOrder.status_id, is_open)),
              ("Açık iş emirleri: personel (şu an)", by(ServiceOrder.staff_id, is_open, join=User, name=User.full_name, empty="Atanmamış")),
              ("Açılan iş emirleri: servis türü", by(ServiceOrder.type_id, in_range)),
              ("Açılan iş emirleri: ürün kategorisi", by(Machine.device_id, in_range)),
              ("Açılan iş emirleri: müşteri (ilk 10)", by(ServiceOrder.customer_id, in_range, join=Customer)[:10])]
    news = db.execute(select(News).where(News.is_active.is_(True), News.publish_date <= t,
                                         News.end_date.is_(None) | (News.end_date >= t)).order_by(News.publish_date.desc()).limit(5)).scalars().all()
    return render(ctx, "servis_grafik.html", title="Servis Grafikleri", groups=groups, ranges=RANGES, active=key, news=news,
                  tiles=[("Açılan iş emri", count(in_range), "blue"), ("Kapanan iş emri", count(ServiceOrder.closed_at >= since), "green"),
                         ("Açık iş emri (şu an)", count(is_open), "yellow")])
