"""SSH teknik servis: tek yapıdan beslenen liste + form ekranları (tanımlar, müşteri ürünleri, dokümanlar ...).

Yeni bir sekme eklemek için TABLES sözlüğüne bir kayıt ve permissions.py'ye bir sayfa eklemek yeterlidir.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..files import attach_pending
from ..models import Customer, User
from ..models_servis import (LOCATION_SEARCH, Accessory, ChecklistQuestion, CustomerLocation, ExchangeRate, Fault, Labor, Machine,
                             News, PartDiagram, ServiceDef, ServiceDocument, ServiceOrder, ServiceRegion, Vehicle)
from ..security import Ctx, login_required
from ..services import garanti
from ..utils import UserError, clean, fmt_date, fmt_money, fmt_num, get_setting, parse_date, parse_decimal, rec_no
from ..web import C, Listing, R, badge, link, redirect, render
from .common import get_or_404, read_form

router = APIRouter()

DEF_KINDS = [("servis_durumu", "Servis durumu"), ("servis_turu", "Servis türü"), ("istek_sekli", "İstek şekli"),
             ("oncelik", "Öncelik seviyesi"), ("ariza_tipi", "Arıza tipi"), ("durus_nedeni", "Duruş nedeni"),
             ("lokasyon_tipi", "Lokasyon tipi"), ("dokuman_turu", "Doküman türü")]
ANSWER_TYPES = ["Evet / Hayır", "Metin", "Sayı"]
COLORS = [("gray", "Gri"), ("blue", "Mavi"), ("yellow", "Sarı"), ("green", "Yeşil"), ("red", "Kırmızı")]


def F(name, label, kind="text", req=False, ref=None, show=True, help=""):
    """Form alanı. kind: text, area, date, dt, money, num, choice, ref, file (ref: yükleme amacı)"""
    return dict(name=name, label=label, kind=kind, req=req, ref=ref, show=show, help=help)


NAME = F("name", "Ad", req=True)
NOTE = F("note", "Açıklama", "area", show=False)
CUR = F("currency", "Para birimi", "choice", ref="para", show=False)
ADDR = [F("contact", "Yetkili"), F("phone", "Telefon"), F("city", "İl"), F("district", "İlçe"),
        F("address", "Adres", "area", show=False)]


def defs(title, one, page, kind):
    return dict(model=ServiceDef, title=title, one=one, page=page, kind=kind, sort="ad", fields=[NAME, NOTE])


TABLES = {
    "tanim-listeleri": dict(model=ServiceDef, title="Tanım Listeleri", one="Tanım", page="srv.tanimlar", sort="sira",
                            fields=[F("kind", "Liste", "choice", True, "def_kinds"), NAME,
                                    F("color", "Renk", "choice", True, "colors", show=False),
                                    F("sort", "Sıra", "int", show=False), NOTE]),
    "lokasyonlar": dict(model=CustomerLocation, title="Müşteri Lokasyonları", one="Lokasyon", page="srv.lokasyon", sort="ad",
                        fields=[F("customer_id", "Müşteri", "ref", True, "customer"), F("name", "Lokasyon", req=True),
                                F("branch_code", "Şube kodu"), F("contact_first", "Yetkili adı"), F("contact_last", "Yetkili soyadı"),
                                F("mobile", "Cep telefonu"), F("phone", "Telefon no"),
                                F("extension", "Dahili hat", show=False), F("email", "E-posta", show=False), F("city", "İl"), F("district", "İlçe"),
                                F("neighborhood", "Mahalle"), F("address", "Adres", "area"), F("gps", "GPS konum"),
                                F("location_type_id", "Lokasyon tipi", "ref", ref="lokasyon_tipi"), NOTE]),
    "musteri-urunleri": dict(model=Machine, title="Müşteri Ürünleri", one="Ürün", page="srv.urun", sort="seri",
                             fields=[F("serial_no", "Seri no", req=True), F("customer_id", "Müşteri", "ref", True, "customer"),
                                     F("location_id", "Konum", "ref", ref="location"), F("model", "Model", req=True),
                                     F("device_id", "Ürün kategori", "ref", ref="cihaz"), F("brand_id", "Marka", "ref", ref="marka"),
                                     F("stock_code", "Stok kodu", show=False), F("serial_no2", "Seri no 2", show=False),
                                     F("warranty_start", "Garanti başlangıç tarihi", "date", show=False, help="Hücre garantisi"),
                                     F("warranty_end", "Garanti bitiş tarihi", "date", help="Hücre garantisi"),
                                     F("elec_warranty_start", "Elektronik garanti başlangıcı", "date", show=False),
                                     F("elec_warranty_end", "Elektronik garanti bitişi", "date", show=False), NOTE]),
    "servisler": dict(model=ServiceRegion, title="Servisler (Bölgeler)", one="Servis", page="srv.bolge", sort="ad",
                      fields=[NAME, F("company", "Firma", help="Unvan. Firma, adres, ilçe, il ve telefon servis formundaki Yetkili servis kutusunda görünür.")] + ADDR + [NOTE]),
    "iscilikler": dict(model=Labor, title="İşçilikler", one="İşçilik", page="srv.iscilik", sort="ad",
                       fields=[NAME, F("price", "Saat ücreti", "money"), F("extra_price", "Artan saat", "money"), CUR,
                               F("vat", "KDV %", "num"), F("cost_price", "Maliyet fiyatı", "money"),
                               F("code", "İşçilik kodu"), F("group_code", "Grup kodu"),
                               F("auto_montaj", "Montaj otomatik eklensin mi?", "choice", ref="yes",
                                 help="Evet: montaj türünde yeni iş emri açılınca bu işçilik 1 saat olarak maliyete eklenir."), NOTE]),
    "yol-ucretleri": dict(model=Vehicle, title="Yol Ücretleri", one="Araç", page="srv.yol", sort="ad",
                          fields=[F("name", "Araç adı", req=True), F("plate", "Plaka no"), F("price", "Km başı ücret", "money"),
                                  CUR, F("km", "Araç km", "num"), NOTE]),
    "arizalar": dict(model=Fault, title="Arızalar", one="Arıza", page="srv.ariza", sort="ad",
                     fields=[F("name", "Arıza adı", req=True), F("type_id", "Arıza tipi", "ref", ref="ariza_tipi"),
                             F("device_id", "Cihaz", "ref", ref="cihaz"), F("brand_id", "Marka", "ref", ref="marka"), NOTE]),
    "yapilanlar": defs("Yapılanlar Tanımları", "Yapılan işlem", "srv.yapilan", "yapilan"),
    "aksesuarlar": dict(model=Accessory, title="Aksesuarlar", one="Aksesuar", page="srv.aksesuar", sort="ad",
                        fields=[NAME, F("device_id", "Cihaz", "ref", ref="cihaz"), F("brand_id", "Marka", "ref", ref="marka"), NOTE]),
    "cihazlar": defs("Cihazlar", "Cihaz", "srv.cihaz", "cihaz"),
    "markalar": defs("Markalar", "Marka", "srv.marka", "marka"),
    "departmanlar": defs("Departmanlar", "Departman", "srv.departman", "departman"),
    "depolar": defs("Depo Tanımları", "Depo", "srv.depolar", "depo"),
    "dis-servisler": defs("Dış Servis Tanımları", "Dış servis", "srv.dis_servis", "dis_servis"),
    "ticari-kosullar": dict(model=ServiceDef, title="Ticari Koşullar", one="Koşul", page="srv.kosul", kind="ticari_kosul", sort="sira",
                            intro="Buradaki koşullar servis formu ekranında seçilebilir. Seçilenler formda maddeler halinde çıkar, metni o form için ayrıca değiştirilebilir.",
                            fields=[F("sort", "Sıra", "int"), F("name", "Başlık", req=True), F("note", "Koşul metni", "area", True)]),
    "servis-dokumanlari": dict(model=ServiceDocument, title="Servis Dokümanları", one="Doküman", page="srv.dokuman", sort="ad",
                               intro="Kılavuzlar ve servis formları. Ürün çizimleri Teknik Doküman Yönetimi'ndedir.",
                               fields=[F("name", "Doküman adı", req=True), F("type_id", "Tür", "ref", True, "dokuman_turu"),
                                       F("device_id", "Ürün kategori", "ref", ref="cihaz", help="Seçilirse bu ürünün iş emirlerinde görünür."),
                                       F("file_id", "Dosya", "file", True, "servis_dokuman", help="PDF, fotoğraf, Word (.docx) veya Excel (.xlsx)"),
                                       NOTE]),
    "patlaklar": dict(model=PartDiagram, title="Patlak Tanımları", one="Patlak", page="srv.patlak", sort="ad",
                      intro="Ürünlerin parça şemaları (patlak resimleri).",
                      fields=[F("name", "Patlak adı", req=True), F("device_id", "Ürün kategori", "ref", ref="cihaz"),
                              F("brand_id", "Marka", "ref", ref="marka"), F("model", "Model"),
                              F("file_id", "Şema dosyası", "file", True, "servis_patlak", help="PDF veya fotoğraf"), NOTE]),
    "kontrol-listesi": dict(model=ChecklistQuestion, title="Kontrol Listesi", one="Soru", page="srv.kontrol", sort="sira",
                            intro="Sorular, ürün kategorisi uyan iş emirlerinin Kontrol Listesi sekmesinde cevaplanır.",
                            fields=[F("list_name", "Liste adı", req=True),
                                    F("device_id", "Ürün kategori", "ref", ref="cihaz", help="Boş bırakılırsa tüm iş emirlerinde sorulur."),
                                    F("sort", "Soru no", "int"), F("name", "Soru", req=True),
                                    F("answer_type", "Cevap tipi", "choice", True, "answer_types"),
                                    F("photo", "Fotoğraf istensin", "choice", ref="yes"),
                                    F("parent_id", "Üst soru", "ref", ref="question"), NOTE]),
    "doviz": dict(model=ExchangeRate, title="Döviz Kurları", one="Kur", page="srv.doviz", sort="-tarih",
                  intro="Elle girilir. Servis raporlarındaki TRY karşılığı, işlem tarihindeki veya ondan önceki son kurla hesaplanır.",
                  fields=[F("currency", "Döviz", "choice", True, "para"), F("rate_date", "Tarih", "date", True),
                          F("rate", "Satış kuru (TRY)", "rate", True), NOTE]),
    "haberler": dict(model=News, title="Haberler", one="Haber", page="srv.haber", sort="-tarih",
                     fields=[F("name", "Haber başlığı", req=True), F("note", "Haber", "area", True),
                             F("publish_date", "Yayın tarihi", "date", True), F("end_date", "Bitiş tarihi", "date")]),
}
DATE_FIELD = {News: "publish_date", ExchangeRate: "rate_date"}
REL_MODEL = {"customer": Customer, "location": CustomerLocation, "machine": Machine, "region": ServiceRegion, "staff": User,
             "question": ChecklistQuestion}


def order_no(o):
    return rec_no("SRV", o.id)


def ref_label(ref, o):
    if o is None:
        return ""
    if ref == "staff":
        return o.full_name
    if ref == "machine":
        return f"{o.serial_no} · {o.model} · {o.customer.name}"
    if ref == "location":
        return f"{o.customer.name} – {o.name}"
    if ref == "order":
        return order_no(o)
    if ref == "question":
        return f"{o.list_name} {o.sort}: {o.name}"
    return o.name


def options(db, ref, current=None):
    """Seçim listesi: aktif kayıtlar + düzenlenen kayıtta seçili olan (pasif olsa da)."""
    if ref == "para":
        return get_setting(db, "para_birimleri")
    if ref == "colors":
        return COLORS
    if ref == "def_kinds":
        return DEF_KINDS
    if ref == "answer_types":
        return ANSWER_TYPES
    if ref == "yes":
        return ["Evet"]
    M = REL_MODEL.get(ref, ServiceDef)
    active = M.is_active.is_(True)
    if ref == "staff":
        active = active & M.is_ssh_staff.is_(True)
    elif M is ServiceDef:
        active = active & (M.kind == ref)
    items = db.execute(select(M).where(active | (M.id == current) if current else active)).scalars().all()
    if M is ServiceDef:
        items.sort(key=lambda o: (o.sort, o.name))
        return [(o.id, o.name) for o in items]
    return sorted(((o.id, ref_label(ref, o)) for o in items), key=lambda x: x[1].casefold())


def parse_dt(value, label, required=False):
    s = (value or "").strip()
    if not s:
        if required:
            raise UserError(f"{label} alanı zorunludur.")
        return None
    try:
        return datetime.strptime(s[:16], "%Y-%m-%dT%H:%M")
    except ValueError:
        raise UserError(f"{label} geçerli bir tarih ve saat değil.")


def pick(db, ref, value, label, required=False, current=None):
    """Formdan gelen seçimi doğrular; listede olmayan veya pasif kayıt kabul edilmez."""
    s = str(value or "").strip()
    if not s:
        if required:
            raise UserError(f"{label} seçilmelidir.")
        return None
    if ref == "order":
        s = s.upper().removeprefix("SRV-")
        o = db.get(ServiceOrder, int(s)) if s.isdecimal() else None
        if o is None:
            raise UserError(f"{label} bulunamadı: {value}")
        return o.id
    if s not in {str(k) for k, _ in options(db, ref, current)}:
        raise UserError(f"{label} listeden seçilmelidir.")
    return int(s)


def fmt_local(dt):
    return dt.strftime("%d.%m.%Y %H:%M") if dt else "—"


def parse_field(db, f, form, obj):
    raw, label, req = form.get(f["name"]), f["label"], f["req"]
    k = f["kind"]
    if k in ("text", "area"):
        v = clean(raw, 4000 if k == "area" else getattr(type(obj), f["name"]).type.length)
        if req and not v:
            raise UserError(f"{label} zorunludur.")
        return v
    if k == "date":
        return parse_date(raw, label, required=req)
    if k == "dt":
        return parse_dt(raw, label, req)
    if k in ("money", "num", "rate"):
        return parse_decimal(raw, label, required=req, allow_zero=True, places=4 if k == "rate" else 3)
    if k == "int":
        s = clean(raw)
        if s and not s.isdecimal():
            raise UserError(f"{label} tam sayı olmalıdır.")
        return int(s) if s else 100
    if k == "choice":
        opts = options(db, f["ref"])
        allowed = [o if isinstance(o, str) else o[0] for o in opts]
        if not raw and not req:
            return ""
        if raw not in allowed:
            raise UserError(f"{label} listeden seçilmelidir.")
        return raw
    return pick(db, f["ref"], raw, label, req, getattr(obj, f["name"]))


def show_value(f, o):
    v = getattr(o, f["name"])
    k = f["kind"]
    if k == "date":
        return fmt_date(v) if v else ""
    if k == "dt":
        return fmt_local(v) if v else ""
    if k == "money":
        return fmt_money(v, o.currency) if v is not None else ""
    if k in ("num", "rate"):
        return fmt_num(v)
    if k == "choice" and f["ref"] == "def_kinds":
        return dict(DEF_KINDS).get(v, v)
    if k == "file":
        return link(o.file.original_name, f"/dosya/{v}") if v else ""
    if k == "ref":
        r = getattr(o, f["name"].removesuffix("_id"))
        if f["ref"] == "order" and r is not None:
            return link(order_no(r), f"/ssh/servis/{r.id}")
        return ref_label(f["ref"], r)
    return v


def input_value(f, o):
    v = getattr(o, f["name"])
    if v is None:
        return ""
    if f["kind"] == "date":
        return v.isoformat()
    if f["kind"] == "dt":
        return v.strftime("%Y-%m-%dT%H:%M")
    if f["kind"] in ("money", "num", "rate"):
        return fmt_num(v)
    return v


def _cfg(slug):
    if slug not in TABLES:
        raise HTTPException(404)
    return TABLES[slug]


def _snapshot(cfg, o):
    return {f["label"]: (o.file.original_name if o.file else None) if f["kind"] == "file" else getattr(o, f["name"]) for f in cfg["fields"]} | {"aktif": o.is_active}


@router.get("/ssh/t/{slug}")
def table_list(slug: str, ctx: Ctx = Depends(login_required)):
    cfg = _cfg(slug)
    ctx.require(cfg["page"])
    M, q = cfg["model"], ctx.request.query_params
    stmt = select(M)
    if M is ServiceDef:
        stmt = stmt.where(M.kind == cfg["kind"] if cfg.get("kind") else M.kind.in_([k for k, _ in DEF_KINDS]))
    if q.get("durum") in ("aktif", "pasif"):
        stmt = stmt.where(M.is_active.is_(q["durum"] == "aktif"))
    filters = [("durum", "Durum", [("aktif", "Aktif"), ("pasif", "Pasif")])]
    if slug == "tanim-listeleri":
        filters.insert(0, ("liste", "Liste", DEF_KINDS))
        if q.get("liste"):
            stmt = stmt.where(M.kind == q["liste"])
    search = [getattr(M, f["name"]) for f in cfg["fields"] if f["kind"] in ("text", "area")]
    if hasattr(M, "customer_id"):
        if (q.get("musteri") or "").isdecimal():  # Müşteri Tanımları'ndaki "Lokasyonlar" bağlantısı
            stmt = stmt.where(M.customer_id == int(q["musteri"]))
        stmt = stmt.outerjoin(Customer, M.customer_id == Customer.id)
        search.append(Customer.name)
        if M is Machine:
            stmt = stmt.outerjoin(CustomerLocation, M.location_id == CustomerLocation.id)
            search += LOCATION_SEARCH
    date_col = getattr(M, DATE_FIELD[M]) if M in DATE_FIELD else None
    if date_col is not None:
        from datetime import timedelta
        try:
            if q.get("bas"):
                stmt = stmt.where(date_col >= parse_date(q["bas"]))
            if q.get("bit"):
                stmt = stmt.where(date_col < parse_date(q["bit"]) + timedelta(days=1))
        except UserError:
            pass
    sorts = {"no": M.id}
    if hasattr(M, "name"):
        sorts["ad"] = M.name
    if M is ServiceDef:
        sorts["sira"] = [M.kind, M.sort, M.name]
    if M is ChecklistQuestion:
        sorts["sira"] = [M.list_name, M.sort, M.id]
    if M is Machine:
        sorts["seri"] = M.serial_no
    if date_col is not None:
        sorts["tarih"] = [date_col, M.id]
    lst = Listing(ctx.request, stmt, sorts, cfg["sort"], search, db=ctx.db)
    shown = [f for f in cfg["fields"] if f["show"]]
    sort_of = {"name": "ad", "serial_no": "seri", DATE_FIELD.get(M): "tarih"}
    cols = [C(f["label"], sort_of.get(f["name"]), num=f["kind"] in ("money", "num", "rate")) for f in shown]
    cols += [C("Durum"), C("İşlem")]
    can_edit, can_order = ctx.can(cfg["page"], "duzenle"), ctx.can("srv.servis", "olustur")
    rows = []
    for o in lst.items:
        acts = []
        if M is Machine and o.is_active and can_order:
            acts.append(link("İş emri aç", f"/ssh/servis/yeni?urun={o.id}"))
        if can_edit:
            acts.append(link("Düzenle", f"/ssh/t/{slug}/{o.id}"))
        rows.append(R([show_value(f, o) for f in shown] + [badge("active", o.is_active), {"many": acts} if acts else ""]))
    actions = [(f"Yeni {cfg['one'].lower()}", f"/ssh/t/{slug}/yeni", "btn-primary")] if ctx.can(cfg["page"], "olustur") else []
    from .servis_aktar import excel_action  # döngüsel içe aktarma olmasın diye burada
    actions += excel_action(ctx, slug, table=True)
    return render(ctx, "list.html", title=cfg["title"], crumb="SSH – Teknik Servis", lst=lst, cols=cols, rows=rows,
                  head_actions=actions, filters=filters, intro=cfg.get("intro", ""), date_filter=date_col is not None)


def _form(ctx, slug, cfg, obj, token, values=None, error=None):
    fields = []
    for f in cfg["fields"]:
        cur = getattr(obj, f["name"]) if obj is not None else None
        val = values.get(f["name"], "") if values is not None else (input_value(f, obj) if obj is not None else "")
        opts = options(ctx.db, f["ref"], cur) if f["kind"] == "choice" or (f["kind"] == "ref" and f["ref"] != "order") else None
        if values is None and obj is None:
            val = {"color": "gray", "sort": "100", "publish_date": _today(), "rate_date": _today()}.get(f["name"], "")
        fields.append(f | {"value": val, "options": opts, "file": obj.file if obj is not None and f["kind"] == "file" else None})
    active = values.get("is_active") == "1" if values is not None else (obj is None or obj.is_active)
    return render(ctx, "servis_form.html", title=(f"{cfg['one']} düzenle" if obj is not None else f"Yeni {cfg['one'].lower()}"),
                  warranty_years=garanti.years(ctx.db) if obj is None and cfg["model"] is Machine else None, cfg=cfg, slug=slug, oid=obj.id if obj is not None else None, fields=fields, active=active, token=token, error=error)


def _today():
    from ..utils import today_local
    return today_local().isoformat()


@router.get("/ssh/t/{slug}/{oid}")
def table_form(slug: str, oid: str, ctx: Ctx = Depends(login_required)):
    cfg = _cfg(slug)
    ctx.require(cfg["page"], "olustur" if oid == "yeni" else "duzenle")
    obj = None if oid == "yeni" else _load(ctx.db, cfg, oid)
    return _form(ctx, slug, cfg, obj, ctx.new_form_token())


def _load(db, cfg, oid):
    if not oid.isdecimal():
        raise HTTPException(404)
    obj = get_or_404(db, cfg["model"], int(oid))
    if cfg["model"] is ServiceDef:
        allowed = [cfg["kind"]] if cfg.get("kind") else [k for k, _ in DEF_KINDS]
        if obj.kind not in allowed:
            raise HTTPException(404)
    return obj


def _check(db, obj, before):
    """Tabloya özel kurallar."""
    if isinstance(obj, Machine) and obj.location_id:
        if db.get(CustomerLocation, obj.location_id).customer_id != obj.customer_id:
            raise UserError("Seçilen konum bu müşteriye ait değil.")
    if isinstance(obj, Labor) and obj.vat is not None and obj.vat > 100:
        raise UserError("KDV %100'den büyük olamaz.")
    if isinstance(obj, Machine):
        for a, b, label in ((obj.warranty_start, obj.warranty_end, "Garanti"), (obj.elec_warranty_start, obj.elec_warranty_end, "Elektronik garanti")):
            if a and b and b < a:
                raise UserError(f"{label} bitişi başlangıcından önce olamaz.")
    if isinstance(obj, News) and obj.end_date and obj.end_date < obj.publish_date:
        raise UserError("Bitiş tarihi yayın tarihinden önce olamaz.")
    if isinstance(obj, ChecklistQuestion) and obj.parent_id:
        if obj.parent_id == obj.id or db.get(ChecklistQuestion, obj.parent_id).parent_id:
            raise UserError("Üst soru, kendisi alt soru olmayan başka bir soru olmalıdır.")
        if obj.id and db.execute(select(ChecklistQuestion.id).where(ChecklistQuestion.parent_id == obj.id)).first():
            raise UserError("Alt soruları olan bir soru başka bir soruya bağlanamaz.")
    if isinstance(obj, ExchangeRate) and obj.rate <= 0:
        raise UserError("Satış kuru sıfırdan büyük olmalıdır.")
    if isinstance(obj, ServiceDef) and before is not None and before.get("Liste") not in (None, obj.kind):
        raise UserError("Kayıtlı bir tanımın listesi değiştirilemez; yeni tanım ekleyin.")


@router.post("/ssh/t/{slug}/{oid}")
async def table_save(slug: str, oid: str, ctx: Ctx = Depends(login_required)):
    cfg = _cfg(slug)
    creating = oid == "yeni"
    ctx.require(cfg["page"], "olustur" if creating else "duzenle")
    form = await read_form(ctx)
    db, M = ctx.db, cfg["model"]
    obj = M() if creating else _load(db, cfg, oid)
    before = None if creating else _snapshot(cfg, obj)
    error = None
    try:
        if creating:
            ctx.claim_form_token(form.get("form_token"))
            if cfg.get("kind"):
                obj.kind = cfg["kind"]
        files = [f for f in cfg["fields"] if f["kind"] == "file"]
        for f in cfg["fields"]:
            if f not in files:
                setattr(obj, f["name"], parse_field(db, f, form, obj))
        obj.is_active = creating or form.get("is_active") == "1"
        if creating and M is Machine:
            garanti.fill(db, obj)
        _check(db, obj, before)
        if creating:
            db.add(obj)
        db.flush()
        for f in files:  # dosya, kayıt numarası oluştuktan sonra bağlanır; boşsa mevcut dosya kalır
            sf = attach_pending(db, form.get(f["name"]), f["ref"], ctx.user.id, M.__tablename__, obj.id)
            if sf is not None:
                obj.file = sf
            elif f["req"] and obj.file is None:
                raise UserError(f"{f['label']} yüklenmelidir.")
        db.flush()
    except IntegrityError:
        error = f"Bu {'seri numarasıyla' if M is Machine else 'tarihle' if M is ExchangeRate else 'adla'} kayıtlı bir {cfg['one'].lower()} zaten var."
    except UserError as e:
        error = str(e)
    if error:
        db.rollback()
        return _form(ctx, slug, cfg, None if creating else _load(db, cfg, oid), form.get("form_token"), dict(form), error)
    label = getattr(obj, "serial_no", None) or getattr(obj, "name", None) or f"{cfg['one']} {obj.id}"
    ctx.audit("TANIM_EKLEME" if creating else "TANIM_DUZENLEME", M.__tablename__, obj.id, label[:80], before, _snapshot(cfg, obj))
    db.commit()
    return redirect(f"/ssh/t/{slug}", ctx.request, f"{cfg['one']} kaydedildi.")
