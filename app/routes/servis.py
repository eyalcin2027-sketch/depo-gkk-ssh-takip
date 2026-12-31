"""SSH teknik servis: iş emri, servis listesi, personel atama, ajanda ve grafikler."""
import base64
import binascii
import calendar
import io
import json
import re
import secrets
from collections import Counter
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func, or_, select, true

from ..db import text_has
from ..files import attach_pending, attach_photos, photos_of, store_bytes
from ..models import Attachment, AuditLog, Customer, Product, SshReceipt, User, utcnow
from ..models_servis import (COST_KINDS as COST, LOCATION_SEARCH, Accessory, CustomerLocation, new_status, ChecklistAnswer, ChecklistQuestion, Fault, Labor, Machine, News, OrderShare, OrderTerms, PartDiagram, PartRequest, ServiceDef, ServiceDocument, ServiceHistory, ServiceLine, ServiceOrder, 
                             ServiceRegion, Vehicle, WorkSession, assigned_to, set_staff, unassigned)
from ..security import Ctx, Forbidden, login_required
from ..utils import (D, Names, UserError, clean, fold, fmt_date, fmt_dt, fmt_money, fmt_num, get_setting, local_day_bounds_utc, name_key, parse_date,
                     parse_decimal, rec_no, today_local)
from ..web import C, Listing, R, date_range, link, redirect, render, search_hit
from .common import check_choice, get_or_404, read_form
from ..security import hash_password
from ..services import calisma, servis_formu
from ..services import servis_rapor
from ..services.fabrika import ARRIVED_STATUS
from ..services.parca_stok import move, places
from .audit_log import ACTION_LABELS
from .returns import active_product
from .servis_aktar import excel_action
from .servis_imza import can_set_signature
from .servis_rapor import TABS as REPORT_TABS, report_page
from .servis_tanim import fmt_local, options, order_no, parse_dt, pick


def _own_job(oid: int | None = None, ctx: Ctx = Depends(login_required)):
    """Adresinde iş emri no'su olan her sayfa ve işlem için: yalnızca kendi işlerini gören personel başkasının işini açamaz."""
    if oid is not None:
        ok = ctx.sees_order(oid)
        ctx.db.rollback()
        if not ok:
            raise Forbidden("Bu iş size atanmamış.")


router = APIRouter(dependencies=[Depends(_own_job)])

TABS = [("detay", "Detaylar"), ("ariza", "Arızalar"), ("randevu", "Personel & Randevu"), ("maliyet", "Maliyet Kalemi"),
        ("kontrol", "Kontrol Listesi"), ("dosya", "Dosya"), ("aksesuar", "Aksesuar"), ("cagri", "Çağrı"), ("kayit", "İşlem Kayıtları")]
LINE_KINDS = {"BILDIRILEN": ("ariza", "Bildirilen arıza"), "TESPIT": ("ariza", "Tespit edilen arıza"),
              "AKSESUAR": ("aksesuar", "Aksesuar"), "CAGRI": ("cagri", "Çağrı")}
CHARGE = ["Ücretli", "Garanti", "İyi Niyet Garantisi"]


def status_badge(o):
    return {"badge": o.status.name, "color": o.status.color}


def status_cell(ctx, o):
    """Listedeki durum etiketi; iş emrini düzenleyebilen açık işlerde tıklayıp değiştirir."""
    cell = status_badge(o)
    if o.closed_at is None and ctx.can("srv.servis", "duzenle"):
        cell["edit"] = {"id": o.id, "version": o.version, "status": o.status_id}
    return cell


def status_choices(ctx):
    if not ctx.can("srv.servis", "duzenle"):
        return []
    color = dict(ctx.db.execute(select(ServiceDef.id, ServiceDef.color).where(ServiceDef.kind == "servis_durumu")).all())
    return [[i, name, color[i]] for i, name in options(ctx.db, "servis_durumu")]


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
NONE = "yok"  # personel ve kategori filtresinde: boş olanlar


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
    st = new_status(db)
    state = {"badge": st.name, "color": st.color}
    rows = [R([link(rec_no("SSH", r.id), f"/ssh/kayit/{r.id}"), fmt_date(r.arrival_date), (today_local() - r.arrival_date).days,
               state, r.customer.name, r.product_name, r.serial_no, r.note, r.receiver.full_name,
               link("İşleme al", f"/ssh/servis/yeni?kabul={r.id}") if can else ""]) for r in lst.items]
    actions = [("İş emri oluştur (fabrikaya gelmeyen ürün)", "/ssh/servis/yeni", "")] if can else []
    actions += excel_action(ctx, "servisler")
    return render(ctx, "list.html", title="Servis Listesi", crumb="SSH – Teknik Servis", tabs=_list_tabs(db), tab_active="bekleyen",
                  lst=lst, rows=rows, date_filter=True, head_actions=actions, search_ph="Seri no, ürün, müşteri", keep={"gorunum": "bekleyen"},
                  intro="Deponun kabul ettiği SSH ürünleri buraya kendiliğinden düşer. İşleme alınca iş emri açılır.",
                  empty="İşleme alınmayı bekleyen ürün yok.",
                  cols=[C("SSH no"), C("Geliş tarihi", "tarih"), C("Bekleme (gün)", num=True), C("Servis durumu"), C("Müşteri", "musteri"), C("Ürün / model"),
                        C("Seri no", "seri"), C("Kabul açıklaması"), C("Teslim alan"), C("İşlem")])


def _place(o):
    return [o.location.name, o.location.city, o.location.district] if o.location else []


def _hit(search, o, place, more=()):
    """Aranan kelime işin kısaltılan veya listede olmayan bir metninde geçiyorsa yeri."""
    return search_hit(search, [o.machine.serial_no, o.machine.model, o.customer.name, *place],
                      [("Servis kayıt açıklama", o.complaint), *more, ("Aktarılan servis no", o.ext_no)])


def _report_filter(ctx, stmt):
    """Servis Grafikleri raporundaki bir sayıya tıklanarak gelinmişse, o sayıyı oluşturan iş emirleri."""
    ids, pinned = servis_rapor.list_filter(ctx.db, ctx.request.query_params)
    return (stmt if ids is None else stmt.where(ServiceOrder.id.in_(ids))), pinned


@router.get("/ssh/servis")
def order_list(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis")
    q = ctx.request.query_params
    stmt = (select(ServiceOrder).join(Machine, ServiceOrder.machine_id == Machine.id)
            .join(Customer, ServiceOrder.customer_id == Customer.id)
            .outerjoin(CustomerLocation, ServiceOrder.location_id == CustomerLocation.id))
    view = q.get("gorunum") or "acik"
    if ctx.own_only:
        return _own_list(ctx, stmt.where(assigned_to(ctx.user.id)), view)
    if view == "bekleyen":
        return _waiting_list(ctx)
    if view == "acik":
        stmt = stmt.where(ServiceOrder.closed_at.is_(None))
    elif view == "kapali":
        stmt = stmt.where(ServiceOrder.closed_at.is_not(None))
    for key, col in (("durum", ServiceOrder.status_id), ("tur", ServiceOrder.type_id)):
        if (q.get(key) or "").isdecimal():
            stmt = stmt.where(col == int(q[key]))
    if (q.get("personel") or "").isdecimal():
        stmt = stmt.where(assigned_to(int(q["personel"])))
    elif q.get("personel") == NONE:
        stmt = stmt.where(unassigned())
    if (q.get("kategori") or "").isdecimal():
        stmt = stmt.where(Machine.device_id == int(q["kategori"]))
    elif q.get("kategori") == NONE:
        stmt = stmt.where(Machine.device_id.is_(None))
    pinned = []  # filtre çubuğunda seçim kutusu olmayan süzmeler; listenin üstünde kaldırılabilir etiket olarak görünür
    if (q.get("musteri") or "").isdecimal():
        c = ctx.db.get(Customer, int(q["musteri"]))
        stmt = stmt.where(ServiceOrder.customer_id == int(q["musteri"]))
        pinned.append(("musteri", q["musteri"], "Müşteri", c.name if c else "Bulunamadı"))
    if q.get("kapanis"):
        try:
            day = parse_date(q["kapanis"])
            stmt = stmt.where(ServiceOrder.closed_at >= local_day_bounds_utc(day)[0])
            pinned.append(("kapanis", q["kapanis"], "Bitiş tarihi", f"{fmt_date(day)} ve sonrası"))
        except UserError:
            pass
    stmt, chips = _report_filter(ctx, stmt)
    pinned += chips
    stmt = date_range(ctx.request, stmt, ServiceOrder.created_at, utc=True)
    lst = Listing(ctx.request, stmt, {"no": ServiceOrder.id, "tarih": ServiceOrder.created_at, "seri": Machine.serial_no, "model": Machine.model,
                                      "musteri": Customer.name, "planlama": ServiceOrder.appt_start, "bitis": ServiceOrder.closed_at}, "-no",
                  [Machine.serial_no, Machine.model, Customer.name, ServiceOrder.complaint, ServiceOrder.done_text, ServiceOrder.ext_no, *LOCATION_SEARCH], db=ctx.db)

    def opts(key, ref):  # pasif veya SSH personeli olmayan bir kayıtla süzülmüşse o da seçili görünsün
        return options(ctx.db, ref, int(q[key]) if (q.get(key) or "").isdecimal() else None)
    # Sütunların adı ve sırası Fieldco'daki Servis Listesi ile aynıdır (Emine isteği)
    rows = [R([totals(o), link(order_no(o), f"/ssh/servis/{o.id}"), fmt_dt(o.created_at), o.machine.serial_no,
               o.machine.device.name if o.machine.device else "", o.machine.model, status_cell(ctx, o), o.customer.name,
               o.location.name if o.location else "", o.location.city if o.location else "", o.location.district if o.location else "",
               o.staff_names or (Names(f"{n} (Fieldco)" for n in servis_rapor.fieldco_staff(o.note)) if chips else ""), fmt_local(o.appt_start) if o.appt_start else "", o.region.name if o.region else "",
               {"text": o.complaint, "clip": True}, {"text": o.done_text, "clip": True}, o.type.name, o.priority.name if o.priority else "",
               o.machine.brand.name if o.machine.brand else "", fmt_dt(o.closed_at) if o.closed_at else ""], hit=_hit(lst.search, o, _place(o), [("Servis yapılanlar", o.done_text)])) for o in lst.items]
    tabs = _list_tabs(ctx.db)
    actions = [("İş emri oluştur", "/ssh/servis/yeni", "btn-primary")] if ctx.can("srv.servis", "olustur") else []
    actions += excel_action(ctx, "servisler")
    return render(ctx, "list.html", title="Servis Listesi", crumb="SSH – Teknik Servis", tabs=tabs, tab_active=view, lst=lst,
                  rows=rows, date_filter=True, head_actions=actions, search_ph="Seri no, model, müşteri, konum, açıklama, yapılanlar", keep={"gorunum": view},
                  cols=[C("Tutar", num=True), C("Kayıt no", "no"), C("Kayıt tarihi", "tarih"), C("Seri no", "seri"), C("Ürün kategori"), C("Model", "model"),
                        C("Servis durumu"), C("Müşteri", "musteri"), C("Konum"), C("Şehir"), C("İlçe"), C("Personel"), C("Planlama", "planlama"),
                        C("Servis merkezi"), C("Servis kayıt açıklama"), C("Servis yapılanlar"), C("Servis türü"), C("Öncelik"), C("Marka"),
                        C("Bitiş tarihi", "bitis")],
                  pinned=pinned, status_choices=status_choices(ctx),
                  filters=[("durum", "Servis durumu", opts("durum", "servis_durumu")),
                           ("personel", "Personel", [(NONE, "Atanmamış")] + opts("personel", "staff")), ("tur", "Servis türü", opts("tur", "servis_turu")),
                           ("kategori", "Ürün kategorisi", [(NONE, "Belirtilmemiş")] + opts("kategori", "cihaz"))])


def _own_list(ctx, stmt, view):
    """Yalnızca kendi işlerini gören personelin listesi. Başka personelin işi ve depoda bekleyen kabuller burada hiç sorgulanmaz."""
    view = view if view in ("kapali", "tumu") else "acik"
    if view != "tumu":
        stmt = stmt.where(ServiceOrder.closed_at.is_(None) if view == "acik" else ServiceOrder.closed_at.is_not(None))
    stmt = date_range(ctx.request, stmt, ServiceOrder.created_at, utc=True)
    lst = Listing(ctx.request, stmt, {"no": ServiceOrder.id, "tarih": ServiceOrder.created_at, "seri": Machine.serial_no, "model": Machine.model,
                                      "musteri": Customer.name, "planlama": ServiceOrder.appt_start, "bitis": ServiceOrder.closed_at}, "-no",
                  [Machine.serial_no, Machine.model, Customer.name, ServiceOrder.complaint, ServiceOrder.ext_no, *LOCATION_SEARCH], db=ctx.db)
    rows = [R([link(order_no(o), f"/ssh/servis/{o.id}"), calisma.badge(calisma.sessions(ctx.db, o.id)), status_cell(ctx, o), Names(u.full_name for u in o.team if u.id != ctx.user.id), o.customer.name,
               o.location.name if o.location else "", o.location.city if o.location else "", o.machine.model, o.machine.serial_no,
               fmt_local(o.appt_start) if o.appt_start else "", {"text": o.complaint, "clip": True}, fmt_dt(o.created_at),
               fmt_dt(o.closed_at) if o.closed_at else ""], hit=_hit(lst.search, o, _place(o)[:2], [("İlçe", o.location.district if o.location else "")]))
            for o in lst.items]
    return render(ctx, "list.html", title="Bana Atanan İşler", crumb="SSH – Teknik Servis", lst=lst, rows=rows, date_filter=True, tab_active=view,
                  tabs=[(t, f"/ssh/servis?gorunum={k}", k) for k, t in (("acik", "Açık İşler"), ("kapali", "Kapalı İşler"), ("tumu", "Tümü"))],
                  status_choices=status_choices(ctx), keep={"gorunum": view}, search_ph="Seri no, model, müşteri, konum, açıklama", empty="Size atanmış iş yok.",
                  cols=[C("Kayıt no", "no"), C("Çalışma"), C("Servis durumu"), C("Birlikte"), C("Müşteri", "musteri"), C("Konum"), C("Şehir"), C("Model", "model"),
                        C("Seri no", "seri"), C("Planlama", "planlama"), C("Servis kayıt açıklama"), C("Kayıt tarihi", "tarih"), C("Bitiş tarihi", "bitis")])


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
    ref = {k: options(db, k) for k in ("servis_turu", "istek_sekli", "oncelik", "region", "staff")}
    if receipt:
        values = {"complaint": receipt.note, **values}
    chosen = {str(x) for x in (values.get("staff_ids") or [values.get("staff_id")])}
    return render(ctx, "servis_yeni.html", title="Ürünü İşleme Al" if receipt else "İş Emri Oluştur", token=token, values=values,
                  machine=machine, receipt=receipt, open_orders=_open_orders(db, machine) if receipt else [],
                  history=history, ref=ref, chosen_staff=[i for i, _ in ref["staff"] if str(i) in chosen], order_no=order_no, new_status=new_status(db), status_badge=status_badge, error=error,
                  **({} if machine or receipt else _find_machines(db, values.get("ara"))))


def _find_machines(db, text):
    """İş emri açılacak ürünü arar: yazılan her kelime seri no, model, stok kodu, müşteri veya konumda geçmelidir."""
    limit = 50
    stmt = (select(Machine).join(Customer, Machine.customer_id == Customer.id)
            .outerjoin(CustomerLocation, Machine.location_id == CustomerLocation.id).where(Machine.is_active.is_(True)))
    words = (text or "").split()[:8]
    for word in words:
        stmt = stmt.where(or_(*[text_has(c, word) for c in (Machine.serial_no, Machine.serial_no2, Machine.model, Machine.stock_code, Customer.name,
                                                            *LOCATION_SEARCH)]))
    n = db.execute(select(func.count()).select_from(stmt.subquery())).scalar()
    found = db.execute(stmt.order_by(Machine.id.desc()).limit(limit)).scalars().all()
    if words:  # seri numarası tam tutan ürün en üstte
        found.sort(key=lambda m: fold(m.serial_no) != fold(text.strip()))
    busy = {}
    for o in db.execute(select(ServiceOrder).where(ServiceOrder.closed_at.is_(None), ServiceOrder.machine_id.in_([m.id for m in found]))).scalars():
        busy[o.machine_id] = o
    return {"found": found, "found_total": n, "busy": busy, "ara": " ".join(words)}


@router.get("/ssh/servis/yeni")
def order_new(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis", "olustur")
    q = ctx.request.query_params
    if q.get("parca") == "1":  # arama kutusuna yazdıkça yalnızca sonuç tablosu yenilenir
        return render(ctx, "_servis_urun_sonuc.html", order_no=order_no, **_find_machines(ctx.db, q.get("ara")))
    return _new_form(ctx, ctx.new_form_token(), dict(q))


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
                         status_id=new_status(db).id,
                         type_id=pick(db, "servis_turu", form.get("type_id"), "Servis türü", True),
                         request_id=pick(db, "istek_sekli", form.get("request_id"), "İstek şekli"),
                         priority_id=pick(db, "oncelik", form.get("priority_id"), "Öncelik"),
                         region_id=pick(db, "region", form.get("region_id"), "Servis"),
                         complaint=complaint, appt_start=start, appt_end=end, created_by=ctx.user.id)
        staff = _picked_staff(db, form)
        db.add(o)
        db.flush()
        set_staff(db, o, staff)
        if receipt:
            receipt.order_id = o.id
        labors = _add_montaj_labor(ctx, o)
        db.flush()
    except UserError as e:
        db.rollback()
        return _new_form(ctx, form.get("form_token"), {**form, "staff_ids": form.getlist("staff_id")}, str(e))
    ctx.audit("SERVIS_IS_EMRI", "srv_order", o.id, order_no(o), None,
              {"seri_no": mach.serial_no, "musteri": db.get(Customer, customer_id).name, "aciklama": complaint,
               "ssh_kabul": rec_no("SSH", receipt.id) if receipt else None})
    for x in labors:
        ctx.audit("SERVIS_SATIR_EKLEME", "srv_order", o.id, order_no(o), None,
                  {"tur": COST["ISCILIK"], "aciklama": x.text, "miktar": x.qty, "tutar": x.amount, "para": x.currency}, note="Montaj işçiliği kendiliğinden eklendi")
    db.commit()
    return redirect(f"/ssh/servis/{o.id}", ctx.request, f"{order_no(o)} numaralı iş emri oluşturuldu.")


def _picked_staff(db, form, field="staff_id", current=()):
    """Formda seçilen personel. İşte zaten atanmış olan, sonradan pasife alınmış olsa da kabul edilir."""
    now = {str(u.id): u.id for u in current}
    return [pick(db, "staff", x, "Personel", current=now.get(x)) for x in dict.fromkeys(form.getlist(field)) if x]


def _add_montaj_labor(ctx, o):
    """Montaj işinde, İşçilikler'de "Montaj otomatik eklensin" seçilmiş işçilikleri maliyete ekler (Emine kararı). Aktarılan servisler buradan geçmez."""
    db = ctx.db
    if name_key(db.get(ServiceDef, o.type_id).name) != name_key("Montaj"):
        return []
    out = []
    for w in db.execute(select(Labor).where(Labor.is_active.is_(True), Labor.auto_montaj == "Evet").order_by(Labor.name)).scalars():
        price = D(w.price)
        out.append(ServiceLine(order_id=o.id, kind="ISCILIK", text=w.name, qty=Decimal(1), price=price, discount=Decimal(0), charge="Ücretli",
                               amount=price.quantize(Decimal("0.01")), currency=w.currency or get_setting(db, "para_birimleri")[0], created_by=ctx.user.id))
    db.add_all(out)
    return out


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
                                                 ("region", o.region_id))}
    ref["staff"] = sorted(dict(options(db, "staff")).items() | {(u.id, u.full_name) for u in o.team}, key=lambda x: x[1].casefold())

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
                                                                 ServiceOrder.id != o.id,
                                                                 *([assigned_to(ctx.user.id)] if ctx.own_only else []))).scalar()
    work = calisma.sessions(db, oid)
    mine = any(u.id == ctx.user.id for u in o.team)
    states = [calisma.person_state(work, i) for i in _work_targets(ctx, o)]
    people = {u.id: u.full_name for u in o.team} | {x.staff_id: x.staff.full_name for x in work}
    return render(ctx, "servis_detay.html", title=f"İş emri {order_no(o)}", o=o, no=order_no(o), tab=tab, lines=lines, logs=logs, history=history,
                  tabs=[(t, f"/ssh/servis/{oid}?sekme={k}", k) for k, t in TABS], ref=ref, COST=COST, CHARGE=CHARGE,
                  faults=names(Fault), accessories=names(Accessory), labors=names(Labor), vehicles=names(Vehicle), done=done,
                  outside=db.execute(select(ServiceDef.name).where(ServiceDef.kind == "dis_servis", ServiceDef.is_active.is_(True))).scalars().all(),
                  status=status_badge(o), total=totals(o), currencies=get_setting(db, "para_birimleri"), other=other,
                  checklist=_checklist(db, o) if tab == "kontrol" else [],
                  product_docs=product_files(ServiceDocument, "srv.dokuman") + product_files(PartDiagram, "srv.patlak"),
                  files=photos_of(db, "srv_order", oid, None),
                  part_requests=db.execute(select(PartRequest).where(PartRequest.order_id == oid).order_by(PartRequest.id)).scalars().all(),
                  work=work, work_state=states[0] if mine else calisma.state(work), mine=mine, chosen_staff=[u.id for u in o.team],
                  own_team=[u.full_name for u in o.team if u.id != ctx.user.id] if mine else [],
                  work_people=[(name, calisma.person_badge(work, i), calisma.fmt_minutes(calisma.minutes([x for x in work if x.staff_id == i])))
                               for i, name in people.items()],
                  can_start=any(s != "CALISIYOR" for s in states), can_pause="CALISIYOR" in states,
                  can_finish=calisma.state(work) in ("CALISIYOR", "DURUS"), work_badge=calisma.badge(work), work_time=calisma.fmt_minutes(calisma.minutes(work)),
                  can_work=_can_work(ctx, o), work_files=calisma.new_file_count(db, o, work, ctx.user.id), stop_reasons=options(db, "durus_nedeni"),
                  places=_places(ctx, o), place_names=dict(places(db, only_active=False)),
                  accept_files=[f for r in o.receipts for f in ([r.label_photo] if r.label_photo else []) + photos_of(db, "ssh_receipt", r.id)],
                  in_factory=_in_factory(o), all_ready=all(r.ready_at for r in _in_factory(o)), fmt_local=fmt_local, token=ctx.new_form_token(),
                  charge_of=lambda x: x.note.removeprefix("Fieldco:").strip() if x.note.startswith("Fieldco: ") else x.charge,
                  can_files=ctx.can("srv.servis", "belge") and o.closed_at is None, can_staff=_can_staff(ctx), audit_text=audit_text, audit_label=lambda t: ACTION_LABELS.get(t, t),
                  can_edit=ctx.can("srv.servis", "duzenle") and o.closed_at is None)


def _places(ctx, o):
    """Parçanın düşülebileceği yerler; yalnızca kendi işlerini gören personel kendi üzerindeki parçayı kullanır."""
    return [p for p in places(ctx.db) if not ctx.own_only or p[0] == f"P:{ctx.user.id}"]


def _can_work(ctx, o):
    """Başlat / Duruş / Bitir: işin atandığı personel, ayrıca unutulanı düzeltebilsin diye iş emrini düzenleyebilenler."""
    return o.closed_at is None and bool(o.team) and (any(u.id == ctx.user.id for u in o.team) or ctx.can("srv.servis", "duzenle"))


def _work_targets(ctx, o):
    """Başlat ve Duruş kimin süresine yazılır: atanan kişi kendisine; işi düzenleyen ofis, atananların hepsine."""
    ids = [u.id for u in o.team]
    return [ctx.user.id] if ctx.user.id in ids else ids


@router.post("/ssh/servis/{oid}/calisma")
async def order_work(oid: int, ctx: Ctx = Depends(login_required)):
    """eylem: baslat | durus (neden zorunlu) | bitir (yapılanlar ve en az bir dosya zorunlu; iş emri kapanmaz, kapatma onaylama yetkisindedir).

    Birlikte yapılan işte herkesin süresi ayrıdır; Bitir'e bir kişinin basması ve bir kişinin dosya eklemesi yeter, iş herkes için biter.
    """
    ctx.require("srv.servis")
    form = await read_form(ctx)
    db = ctx.db
    url, what = f"/ssh/servis/{oid}", form.get("eylem")
    try:
        ctx.claim_form_token(form.get("form_token"))
        o = _open_order(db, oid)
        if o.staff_id is None:
            raise UserError("Önce işe personel atanmalıdır.")
        if not _can_work(ctx, o):
            raise Forbidden("Bu iş size atanmamış.")
        items, before, extra = calisma.sessions(db, oid), _state(o), {}
        if what == "baslat":
            calisma.start(db, o, items, ctx.user.id, _work_targets(ctx, o))
            msg = "İş başlatıldı."
        elif what == "durus":
            reason = db.get(ServiceDef, pick(db, "durus_nedeni", form.get("neden"), "Duruş nedeni", True)).name
            extra = {"neden": reason, "aciklama": clean(form.get("aciklama"), 1000)}
            calisma.pause(db, o, items, reason, extra["aciklama"], _work_targets(ctx, o))
            msg = "Duruş kaydedildi. Devam ederken Devam et'e basın."
        elif what == "bitir":
            done = clean(form.get("done_text"), 8000)
            if not done:
                raise UserError("İşi bitirmek için Yapılanlar alanını doldurun.")
            files = attach_photos(db, form, "servis_dosya", ctx.user.id, "srv_order", o.id, 0, purpose="servis_dosya")
            db.flush()
            if not calisma.new_file_count(db, o, items, ctx.user.id):
                raise UserError("İşi bitirmek için en az bir fotoğraf veya dosya ekleyin.")
            o.done_text = done
            calisma.finish(db, o, items)
            extra = {"eklenen_dosyalar": [f.original_name for f in files]}
            msg = "İş bitirildi."
        else:
            raise UserError("Geçersiz işlem.")
        db.flush()
        _audit_change(ctx, o, before)
    except UserError as e:
        db.rollback()
        return redirect(url, ctx.request, str(e), "error")
    ctx.audit({"baslat": "SERVIS_BASLAT", "durus": "SERVIS_DURUS", "bitir": "SERVIS_BITIR"}[what], "srv_order", o.id, order_no(o), None,
              {"personel": Names(u.full_name for u in o.team if what == "bitir" or u.id in _work_targets(ctx, o)), "toplam_calisma": calisma.fmt_minutes(calisma.minutes(calisma.sessions(db, oid))), **extra})
    db.commit()
    return redirect(url, ctx.request, msg)


def _form_data(ctx, oid):
    ctx.require("srv.servis")
    o = get_or_404(ctx.db, ServiceOrder, oid)
    key = servis_formu.share_key(ctx.db, oid)
    ctx.db.commit()
    return o, {**servis_formu.build(ctx.db, o, with_price=ctx.request.query_params.get("fiyat") != "0"), "share_key": key}


def _can_terms(ctx):
    return ctx.can("srv.servis", "duzenle") or ctx.can("srv.servis", "belge")


@router.post("/ssh/servis/{oid}/form/kosullar")
async def order_form_terms(oid: int, ctx: Ctx = Depends(login_required)):
    """Formda görünecek ticari koşullar ve bu forma özel metinleri. Kapalı işin formu da çıktı alınabildiği için kapalıyken de seçilir."""
    ctx.require_any([("srv.servis", "duzenle"), ("srv.servis", "belge")])
    form = await read_form(ctx)
    db = ctx.db
    o = get_or_404(db, ServiceOrder, oid)
    ids = set(form.getlist("kosul"))
    items = [{"id": x["id"], "name": x["name"], "note": clean(form.get(f"metin_{x['id']}"), 8000)}
             for x in servis_formu.term_choices(db, oid) if str(x["id"]) in ids]
    before = servis_formu.chosen_terms(db, oid)
    if items != before:
        row = db.get(OrderTerms, oid)
        if row is None:
            db.add(row := OrderTerms(order_id=oid))
        row.items_json = json.dumps(items, ensure_ascii=False)
        ctx.audit("SERVIS_FORM_KOSUL", "srv_order", oid, order_no(o), {x["name"]: x["note"] for x in before}, {x["name"]: x["note"] for x in items})
        db.commit()
    else:
        db.rollback()
    return {"tamam": True}


@router.get("/ssh/servis/{oid}/form")
def order_form(oid: int, ctx: Ctx = Depends(login_required)):
    """Müşteriye verilen servis raporu (yazdırılabilir); ?fiyat=0 fiyatsız gösterir."""
    o, f = _form_data(ctx, oid)
    return render(ctx, "servis_formu.html", title=f"Servis formu {f['no']}", o=o, f=f, own_export=True, share=lambda x: servis_formu.share_path(f, x),
                  can_revoke=ctx.can("srv.servis", "duzenle") and get_setting(ctx.db, "musteri_baglantilari"),
                  can_sign=any(can_set_signature(ctx, u) for u in o.team),
                  choices=servis_formu.term_choices(ctx.db, oid) if _can_terms(ctx) else None, can_define_terms=ctx.can("srv.kosul", "olustur"),
                  can_region=ctx.can("srv.bolge", "duzenle"),
                  can_customer_sign=ctx.can("srv.servis", "belge") and o.closed_at is None)


@router.post("/ssh/servis/{oid}/form/baglanti-iptal")
async def order_share_revoke(oid: int, ctx: Ctx = Depends(login_required)):
    """Daha önce verilen PDF'lerdeki bağlantılar müşteride açılmaz olur; yeni formlar yeni bağlantı taşır."""
    ctx.require("srv.servis", "duzenle")
    await read_form(ctx)
    o = get_or_404(ctx.db, ServiceOrder, oid)
    row = ctx.db.get(OrderShare, oid)
    if row is not None:
        ctx.db.delete(row)
    ctx.audit("SERVIS_BAGLANTI_IPTAL", "srv_order", oid, order_no(o), None, None)
    ctx.db.commit()
    return redirect(f"/ssh/servis/{oid}/form", ctx.request, "Eski bağlantılar iptal edildi. Müşteriye vereceğiniz PDF'i yeniden indirin.")


@router.get("/ssh/servis/{oid}/form.pdf")
def order_form_pdf(oid: int, ctx: Ctx = Depends(login_required)):
    o, f = _form_data(ctx, oid)
    try:
        data = servis_formu.pdf(ctx.db, o, f, servis_formu.link_base(ctx.db, ctx.request))
    except UserError as e:
        ctx.db.rollback()
        return redirect(f"/ssh/servis/{oid}/form", ctx.request, str(e), "error")
    name = servis_formu.file_name(o)
    ctx.db.rollback()
    plain = re.sub(r"[^A-Za-z0-9_.-]+", "_", fold(name)) or "servis_formu.pdf"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"})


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
    return {"durum": o.status.name, "personel": o.staff_names or None, "yapilanlar": o.done_text,
            "randevu": o.appt_start, "randevu_bitis": o.appt_end, "gidis": o.visit_start, "ayrilis": o.visit_end, "servis": o.region.name if o.region else None,
            "tur": o.type.name, "oncelik": o.priority.name if o.priority else None, "ariza_aciklama": o.complaint,
            "istek": o.request.name if o.request else None, "ozel_aciklama": o.note}


def _audit_change(ctx, o, before, action="SERVIS_GUNCELLEME"):
    ctx.db.flush()
    ctx.db.refresh(o)
    calisma.stop_open(ctx.db, o, "Personel değişti", keep=[u.id for u in o.team])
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
            if ("staff_id" in form or "staff_id_secimi" in form) and not ctx.own_only:  # personel işi başkasına devredemez, atamayı ofis yapar
                set_staff(db, o, _picked_staff(db, form, current=o.team))
            o.done_text = clean(form.get("done_text"), 8000)
            o.note = clean(form.get("note"), 4000)
        elif tab == "ariza":
            o.complaint = clean(form.get("complaint"), 4000)
            if not o.complaint:
                raise UserError("Arıza açıklaması zorunludur.")
        elif tab == "randevu":
            o.appt_start, o.appt_end = _appt(form)
            if "visit_start" in form:
                o.visit_start, o.visit_end = parse_dt(form.get("visit_start"), "Gidiş tarihi"), parse_dt(form.get("visit_end"), "Ayrılış tarihi")
                if o.visit_end and (o.visit_start is None or o.visit_end <= o.visit_start):
                    raise UserError("Ayrılış, gidişten (müşteriye varış) sonra olmalıdır.")
            o.region_id = pick(db, "region", form.get("region_id"), "Servis", current=o.region_id)
            if not ctx.own_only:
                set_staff(db, o, _picked_staff(db, form, current=o.team))
        _audit_change(ctx, o, before)
    except UserError as e:
        db.rollback()
        return redirect(url, ctx.request, str(e), "error")
    db.commit()
    return redirect(url, ctx.request, "İş emri kaydedildi.")


@router.post("/ssh/servis/{oid}/durum")
async def order_status(oid: int, ctx: Ctx = Depends(login_required)):
    """Listeden durum değiştirme. Kurallar iş içindekiyle aynıdır; hiçbir durum iş emrini kapatmaz, kapatma ayrı işlemdir."""
    ctx.require("srv.servis", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    try:
        o = _open_order(db, oid, form.get("version") or "")
        before = _state(o)
        o.status_id = pick(db, "servis_durumu", form.get("status_id"), "Servis durumu", True, o.status_id)
        _audit_change(ctx, o, before)
    except UserError as e:
        db.rollback()
        o = db.get(ServiceOrder, oid)  # liste, başkasının yaptığı değişikliği göstersin
        return JSONResponse({"hata": str(e), **({"is": _status_out(o)} if o else {})}, status_code=400)
    out = _status_out(o)
    db.commit()
    return {"is": out}


def _status_out(o):
    return {"no": order_no(o), "version": o.version, "id": o.status_id, "ad": o.status.name, "renk": o.status.color, "kapali": o.closed_at is not None}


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
    calisma.stop_open(db, o, "İş emri kapandı")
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
        calisma.stop_open(db, o, "İş emri kapandı")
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
            mine = any(u.id == ctx.user.id for u in o.team)
            x.source_key = form.get("source") or (f"P:{ctx.user.id if mine else o.staff_id}" if o.staff_id else "")
            if x.source_key not in dict(_places(ctx, o)):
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
    direct = form.get("hemen") == "1"  # kamerayla çekilen dosya, açık sayfadan ayrılmadan eklenir (dosya zaten bir kez bağlanabilir)
    try:
        if not direct:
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
        if direct:
            return JSONResponse({"hata": str(e)}, status_code=400)
        return redirect(url, ctx.request, str(e), "error")
    ctx.audit("SERVIS_DOSYA", "srv_order", o.id, order_no(o), None, {"dosyalar": [f.original_name for f in out], "aciklama": note or None})
    db.commit()
    if direct:
        return {"eklenen": len(out)}
    return redirect(url, ctx.request, f"{len(out)} dosya eklendi.")


# ------------------------------------------------------------------ müşteri imzası
def _signature_png(value):
    """Ekranda çizilen imzayı (data:image/png;base64,...) denetleyip bayt olarak döner."""
    from PIL import Image
    head, _, body = (value or "").partition(",")
    if head != "data:image/png;base64" or not body:
        raise UserError("Önce müşteri imza alanına imzasını atmalıdır.")
    if len(body) > 2_000_000:
        raise UserError("İmza resmi çok büyük. Temizleyip yeniden deneyin.")
    try:
        data = base64.b64decode(body, validate=True)
        with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
            if im.width * im.height > 8_000_000:
                raise ValueError
            low, high = im.convert("L").getextrema()
    except (binascii.Error, ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        raise UserError("İmza okunamadı. Temizleyip yeniden deneyin.")
    if high - low < 50:
        raise UserError("Önce müşteri imza alanına imzasını atmalıdır.")
    return data


@router.get("/ssh/servis/{oid}/imza")
def customer_sign(oid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("srv.servis", "belge")
    o = get_or_404(ctx.db, ServiceOrder, oid)
    if o.closed_at is not None:
        return redirect(f"/ssh/servis/{oid}", ctx.request, "Kapalı iş emrine imza alınamaz. Önce yeniden açın.", "error")
    return render(ctx, "servis_musteri_imza.html", title="Müşteri İmzası", o=o, f=servis_formu.build(ctx.db, o))


@router.post("/ssh/servis/{oid}/imza")
async def customer_sign_save(oid: int, ctx: Ctx = Depends(login_required)):
    """Bağlantı koparsa çizim ekranda kalsın diye sayfa değişmeden kaydedilir. Yeni imza eskisinin yerine geçer, eskisi dosyalarda kalır."""
    ctx.require("srv.servis", "belge")
    form = await read_form(ctx)
    db = ctx.db
    try:
        o = _open_order(db, oid)
        name = clean(form.get("ad"), 200)
        if not name:
            raise UserError("İmzalayan kişinin adını soyadını yazın.")
        sf = store_bytes(db, _signature_png(form.get("imza")), f"imza_{order_no(o)}.png", "musteri_imza", ctx.user.id, entity_type="srv_order", entity_id=o.id)
        sf.note = f"Müşteri imzası: {name}"
        db.add(Attachment(entity_type="srv_order", entity_id=o.id, file_id=sf.id))
    except UserError as e:
        db.rollback()
        return JSONResponse({"hata": str(e)}, status_code=400)
    ctx.audit("MUSTERI_IMZASI", "srv_order", o.id, order_no(o), None, {"imzalayan": name, "dosya": sf.id})
    db.commit()
    return {"adres": f"/ssh/servis/{oid}/form"}


# ------------------------------------------------------------------ personel atama
@router.get("/ssh/atama")
def board(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.atama")
    db = ctx.db
    stmt = select(ServiceOrder).where(ServiceOrder.closed_at.is_(None)).order_by(ServiceOrder.id.desc())
    region = ctx.request.query_params.get("servis") or ""
    if region.isdecimal():
        stmt = stmt.where(ServiceOrder.region_id == int(region))
    words = (ctx.request.query_params.get("q") or "").split()[:8]
    if words:
        stmt = (stmt.join(Machine, ServiceOrder.machine_id == Machine.id).join(Customer, ServiceOrder.customer_id == Customer.id)
                .outerjoin(CustomerLocation, ServiceOrder.location_id == CustomerLocation.id))
        for word in words:
            stmt = stmt.where(or_(*[text_has(c, word) for c in (Machine.serial_no, Machine.model, Customer.name, ServiceOrder.complaint, ServiceOrder.ext_no,
                                                                *LOCATION_SEARCH)]))
    orders = db.execute(stmt).scalars().all()
    staff = db.execute(select(User).where(User.is_ssh_staff.is_(True), User.is_active.is_(True)).order_by(User.full_name)).scalars().all()
    known = {u.id for u in staff}
    extra = {u.id: u for o in orders for u in o.team if u.id not in known}  # ayrılan personelin açık işleri
    cols = [(None, "Atanmamış işler")] + [(u.id, u.full_name) for u in staff + list(extra.values())]
    return render(ctx, "servis_atama.html", title="Personel Atama", search=" ".join(words), hit=lambda o: _hit(" ".join(words), o, _place(o)[:1], [("Şehir", o.location.city), ("İlçe", o.location.district)] if o.location else []), regions=options(db, "region"), region=region,
                  columns=[(sid, name, [o for o in orders if sid in ([u.id for u in o.team] or [None])]) for sid, name in cols], order_no=order_no,
                  status_badge=status_badge, fmt_local=fmt_local, staff=[(u.id, u.full_name) for u in staff], can_staff=_can_staff(ctx),
                  others=[(u.id, u.full_name) for u in _not_staff(ctx)] if _can_staff(ctx) else [], can_new=ctx.can("kullanicilar", "olustur"),
                  can_assign=ctx.can("srv.atama", "duzenle"))


def _can_staff(ctx):
    return ctx.can("srv.atama", "duzenle") and ctx.can("kullanicilar", "duzenle")


def _not_staff(ctx):
    """SSH personeli olarak işaretlenmemiş aktif kullanıcılar (yöneticiyi ve kendini yalnızca yönetici değiştirebilir)."""
    users = ctx.db.execute(select(User).where(User.is_ssh_staff.is_(False), User.is_active.is_(True)).order_by(User.full_name)).scalars()
    return [u for u in users if ctx.user.is_admin or not (u.is_admin or u.id == ctx.user.id)]


@router.post("/ssh/atama/personel")
async def staff_add(ctx: Ctx = Depends(login_required)):
    """İş atanabilecek personel ekler: var olan kullanıcıyı işaretler veya girişi olmayan yeni personel açar."""
    ctx.require("srv.atama", "duzenle")
    ctx.require("kullanicilar", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    name = clean(form.get("ad"), 150)
    try:
        if form.get("kullanici"):
            u = next((x for x in _not_staff(ctx) if str(x.id) == form["kullanici"]), None)
            if u is None:
                raise UserError("Kullanıcı listeden seçilmelidir.")
            u.is_ssh_staff = True
            ctx.audit("KULLANICI_DUZENLEME", "user", u.id, u.username, {"ssh_personeli": False}, {"ssh_personeli": True})
        elif name:
            ctx.require("kullanicilar", "olustur")
            users = db.execute(select(User)).scalars().all()
            same = next((x for x in users if name_key(x.full_name) == name_key(name)), None)
            if same:
                raise UserError(f"{same.full_name} adlı kullanıcı zaten var"
                                + (" ve SSH personeli." if same.is_ssh_staff and same.is_active else ". Kullanıcı ve Yetki Yönetimi'nden kontrol edin."
                                   if same.is_ssh_staff or not same.is_active else ". Kayıtlı kullanıcı listesinden seçin."))
            base = (re.sub(r"[^a-z0-9]+", ".", fold(name)).strip(".") or "personel")[:70]
            base = base if len(base) >= 3 else f"{base}.personel"
            taken = {x.username for x in users}
            username = next(x for i in range(1, 10000) if (x := base if i == 1 else f"{base}{i}") not in taken)
            u = User(username=username, full_name=name, password_hash=hash_password(secrets.token_urlsafe(24)), can_login=False, is_ssh_staff=True, own_jobs_only=True)
            db.add(u)
            db.flush()
            ctx.audit("KULLANICI_OLUSTURMA", "user", u.id, u.username, None, {"ad": name, "ssh_personeli": True, "yalniz_kendi_isleri": True, "giris": False})
        else:
            raise UserError("Kayıtlı bir kullanıcı seçin veya yeni personelin adını yazın.")
        db.flush()
    except UserError as e:
        db.rollback()
        return redirect("/ssh/atama", ctx.request, str(e), "error")
    db.commit()
    return redirect("/ssh/atama", ctx.request, f"{u.full_name} SSH personeli oldu. Artık iş atanabilir.")


@router.post("/ssh/atama")
async def assign(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.atama", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    region = form.get("servis") or ""
    keep = {"servis": region if region.isdecimal() else "", "q": clean(form.get("q"), 200)}
    keep = urlencode({k: v for k, v in keep.items() if v})
    url = "/ssh/atama" + (f"?{keep}" if keep else "")
    ids = list(dict.fromkeys(int(x) for x in form.getlist("is") if x.isdecimal()))  # birlikte yapılan iş birden çok sütunda işaretlenebilir
    try:
        if not ids:
            raise UserError("Önce atanacak işleri işaretleyin.")
        what = form.get("islem")
        target = [] if what == "kaldir" else _picked_staff(db, form, "personel")
        if not target and what != "kaldir":
            raise UserError("Önce personel seçin.")
        for i in ids:
            o = _open_order(db, i)
            before = _state(o)
            set_staff(db, o, ([u.id for u in o.team] if what == "ekle" else []) + target)
            _audit_change(ctx, o, before, "SERVIS_ATAMA")
    except UserError as e:
        db.rollback()
        return redirect(url, ctx.request, str(e), "error")
    db.commit()
    return redirect(url, ctx.request, f"{len(ids)} iş için atama kaydedildi.")


# ------------------------------------------------------------------ ekip takip
def _with(o, u):
    others = [x.full_name for x in o.team if x.id != u.id]
    return f" · {', '.join(others)} ile" if others else ""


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
        appts = db.execute(select(ServiceOrder).where(assigned_to(u.id), ServiceOrder.closed_at.is_(None),
                                                      ServiceOrder.appt_start >= day0, ServiceOrder.appt_start < day0 + timedelta(days=1))
                           .order_by(ServiceOrder.appt_start)).scalars().all()
        n = db.execute(select(func.count(ServiceOrder.id)).where(assigned_to(u.id), ServiceOrder.closed_at.is_(None))).scalar()
        busy = db.execute(select(ServiceOrder).join(WorkSession, WorkSession.order_id == ServiceOrder.id)
                          .where(WorkSession.staff_id == u.id, WorkSession.end_at.is_(None))).scalars().all()
        rows.append(R([u.full_name, {"lines": [f"{order_no(o)} {o.customer.name}" + _with(o, u) for o in busy]}, u.region.name if u.region else "", u.phone,
                       {"lines": [f"{o.appt_start:%H:%M} {o.customer.name} ({order_no(o)})" + _with(o, u) for o in appts]}, n]))
    return render(ctx, "list.html", title="Ekip Takip", crumb="SSH – Teknik Servis", lst=lst, rows=rows, search_ph="Personel",
                  intro="Personelin bugünkü randevuları ve üzerindeki açık işler.", empty="SSH personeli yok.",
                  cols=[C("Personel", "ad"), C("Şu an çalıştığı iş"), C("Bölge"), C("Telefon"),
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
        stmt = stmt.where(assigned_to(int(q["personel"])))
    if (q.get("servis") or "").isdecimal():
        stmt = stmt.where(ServiceOrder.region_id == int(q["servis"]))
    can_move = ctx.can("srv.servis", "duzenle")

    def card(o):
        at = f"{o.appt_start:%H:%M}" if o.appt_start else ""
        return {"at": at, "t": o.customer.name, "s": o.staff_names or "Atanmamış", "no": order_no(o), "id": o.id, "v": o.version,
                "url": f"/ssh/servis/{o.id}" if ctx.can("srv.servis") else "", "c": "gray" if o.closed_at else o.status.color,
                "move": can_move and o.closed_at is None}
    days = {}
    for o in db.execute(stmt.order_by(ServiceOrder.appt_start)).scalars():
        days.setdefault(o.appt_start.date(), []).append(card(o))
    free, free_total = [], 0
    if can_move:  # randevusu olmayan açık işler, güne sürüklenerek planlanır
        rest = select(ServiceOrder).where(ServiceOrder.closed_at.is_(None), ServiceOrder.appt_start.is_(None))
        for key, cond in (("personel", assigned_to), ("servis", lambda v: ServiceOrder.region_id == v)):
            if (q.get(key) or "").isdecimal():
                rest = rest.where(cond(int(q[key])))
        free_total = db.execute(select(func.count()).select_from(rest.subquery())).scalar()
        free = [card(o) | {"s": " · ".join(x for x in (o.location.name if o.location else "", o.machine.model, o.staff_names or "Atanmamış") if x),
                           "ara": f"{o.machine.serial_no} {o.location.city} {o.location.district}" if o.location else o.machine.serial_no}
                for o in db.execute(rest.order_by(ServiceOrder.id.desc()).limit(300)).scalars()]
    prev, nxt = (first - timedelta(days=1)).strftime("%Y-%m"), (first + timedelta(days=32)).strftime("%Y-%m")
    return render(ctx, "servis_ajanda.html", title="Ajanda", weeks=weeks, days=days, first=first, today=today, prev=prev, nxt=nxt,
                  month=f"{MONTHS[first.month - 1]} {first.year}", can_move=can_move, free=free, free_total=free_total, staff=options(db, "staff"), regions=options(db, "region"))


@router.post("/ssh/ajanda/tasi")
async def agenda_move(ctx: Ctx = Depends(login_required)):
    """Sürükle bırak: randevunun saati ve süresi korunur, günü değişir. Randevusu olmayan iş 09:00-10:00'a yazılır; gün boşsa randevu kaldırılır."""
    ctx.require("srv.ajanda")
    ctx.require("srv.servis", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    try:
        o = _open_order(db, int(form["is"]) if str(form.get("is") or "").isdecimal() else 0, form.get("version") or "")
        day = parse_date(form.get("gun"), "Gün", required=False)
        before = _state(o)
        if day is None:
            o.appt_start = o.appt_end = None
        else:
            if not 2000 <= day.year <= 2100:
                raise UserError("Gün geçerli değil.")
            start = datetime.combine(day, o.appt_start.time() if o.appt_start else time(9))
            o.appt_end = start + (o.appt_end - o.appt_start) if o.appt_start and o.appt_end else None if o.appt_start else start + timedelta(hours=1)
            o.appt_start = start
        _audit_change(ctx, o, before, "SERVIS_RANDEVU_TASIMA")
    except UserError as e:
        db.rollback()
        return JSONResponse({"hata": str(e)}, status_code=400)
    out = {"version": o.version, "saat": f"{o.appt_start:%H:%M}" if o.appt_start else "", "gun": fmt_date(day) if day else "", "no": order_no(o)}
    db.commit()
    return out


# ------------------------------------------------------------------ grafikler
RANGES = [("bugun", "Bugün"), ("hafta", "Bu hafta"), ("ay", "Bu ay"), ("yil", "Bu yıl"), ("12ay", "Son 12 ay"), ("tumu", "Tümü")]


def range_start(key, t: date):
    return {"bugun": t, "hafta": t - timedelta(days=t.weekday()), "ay": t.replace(day=1), "yil": t.replace(month=1, day=1),
            "12ay": t - timedelta(days=365)}.get(key)


@router.get("/ssh/grafikler")
def charts(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.grafik")
    tab = ctx.request.query_params.get("sekme")
    if tab != "genel" and tab in dict(REPORT_TABS):
        return report_page(ctx, tab)
    db, t = ctx.db, today_local()
    key = ctx.request.query_params.get("aralik")
    key = key if key in dict(RANGES) else "ay"
    start = range_start(key, t)
    since = local_day_bounds_utc(start)[0] if start else None
    in_range = ServiceOrder.created_at >= since if start else true()
    closed = ServiceOrder.closed_at >= since if start else ServiceOrder.closed_at.is_not(None)
    is_open = ServiceOrder.closed_at.is_(None)
    can_list = ctx.can("srv.servis")

    def url(view, **filters):
        """Sayıyı oluşturan iş emirlerinin listesi. Süzme koşulları order_list ile aynı kalmalıdır."""
        return "/ssh/servis?" + urlencode({"gorunum": view, **{k: v for k, v in filters.items() if v}}) if can_list else None

    opened = {"bas": start.isoformat() if start else None}

    def by(param, col, where, view, join=ServiceDef, **filters):
        rows = db.execute(select(col, join.name, func.count(ServiceOrder.id)).select_from(ServiceOrder)
                          .join(Machine, ServiceOrder.machine_id == Machine.id).outerjoin(join, col == join.id)
                          .where(where).group_by(col, join.name).order_by(func.count(ServiceOrder.id).desc(), join.name)).all()
        return [(n or "Belirtilmemiş", c, url(view, **{param: i or NONE}, **filters)) for i, n, c in rows]

    def count(where):
        return db.execute(select(func.count(ServiceOrder.id)).where(where)).scalar()

    staff, names = Counter(), {NONE: "Atanmamış"}  # birlikte yapılan iş, atanan her personelde sayılır
    for o in db.execute(select(ServiceOrder).where(is_open)).scalars():
        names.update({u.id: u.full_name for u in o.team})
        staff.update([u.id for u in o.team] or [NONE])
    groups = [("Açık iş emirleri: servis durumu (şu an)", by("durum", ServiceOrder.status_id, is_open, "acik")),
              ("Açık iş emirleri: personel (şu an)", [(names[i], c, url("acik", personel=i)) for i, c in staff.most_common()]),
              ("Açılan iş emirleri: servis türü", by("tur", ServiceOrder.type_id, in_range, "tumu", **opened)),
              ("Açılan iş emirleri: ürün kategorisi", by("kategori", Machine.device_id, in_range, "tumu", **opened)),
              ("Açılan iş emirleri: müşteri (ilk 10)", by("musteri", ServiceOrder.customer_id, in_range, "tumu", join=Customer, **opened)[:10])]
    news = db.execute(select(News).where(News.is_active.is_(True), News.publish_date <= t,
                                         News.end_date.is_(None) | (News.end_date >= t)).order_by(News.publish_date.desc()).limit(5)).scalars().all()
    return render(ctx, "servis_grafik.html", title="Servis Grafikleri", groups=groups, sekmeler=REPORT_TABS, ranges=RANGES, active=key, news=news,
                  tiles=[("Açılan iş emri", count(in_range), "blue", url("tumu", **opened)),
                         ("Kapanan iş emri", count(closed), "green", url("kapali", kapanis=opened["bas"])),
                         ("Açık iş emri (şu an)", count(is_open), "yellow", url("acik"))])
