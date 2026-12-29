"""Servis formu (servis raporu): ekran ve PDF aynı veriden üretilir. Düzen Fieldco'daki servis raporuyla aynıdır."""
import io
import json
import secrets
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from ..files import full_path, photos_of
from ..models_servis import COST_KINDS, FIELDCO_AMOUNT, OrderShare, OrderTerms, ServiceDef, StaffSignature
from . import calisma
from ..utils import D, UserError, fmt_date, fmt_dt, fmt_money, fmt_num, get_setting, rec_no, to_local

FONTS = Path(__file__).resolve().parent.parent / "fonts"
LOGO = Path(__file__).resolve().parent.parent / "static" / "solion-logo.png"
CENT = Decimal("0.01")


def _local(dt):
    return dt.strftime("%d.%m.%Y %H:%M") if dt else ""


def _range(a, b):
    return " – ".join(fmt_date(x) if x else "…" for x in (a, b)) if a or b else ""


def _duration(a, b):
    if not a or not b:
        return ""
    return calisma.fmt_minutes(int((b - a).total_seconds() // 60))


def chosen_terms(db, oid):
    row = db.get(OrderTerms, oid)
    return json.loads(row.items_json) if row else []


def term_choices(db, oid):
    """Forma seçilebilecek koşullar: aktif koşullar ve daha önce seçilmiş olup listeden kaldırılanlar."""
    chosen = {x["id"]: x for x in chosen_terms(db, oid)}
    out = []
    for d in db.execute(select(ServiceDef).where(ServiceDef.kind == "ticari_kosul", ServiceDef.is_active.is_(True) | ServiceDef.id.in_(chosen))
                        .order_by(ServiceDef.sort, ServiceDef.id)).scalars():
        c = chosen.get(d.id)
        out.append({"id": d.id, "name": c["name"] if c else d.name, "note": c["note"] if c else d.note, "original": d.note, "on": c is not None})
    return out


def build(db, o, with_price=True):
    work = calisma.sessions(db, o.id)  # Başlat/Bitir kullanıldıysa duruşlar düşülmüş süre yazılır
    mac, cust, loc, reg = o.machine, o.customer, o.location, o.region
    lines = [x for x in o.lines if x.is_active]
    texts = {k: [x.text for x in lines if x.kind == k] for k in ("BILDIRILEN", "TESPIT", "AKSESUAR")}
    costs, sums = [], {}
    for x in lines:
        if x.kind not in COST_KINDS or x.text == FIELDCO_AMOUNT:
            continue
        gross = (D(x.qty) * D(x.price)).quantize(CENT)
        paid = "Garanti" not in x.charge  # garanti ve iyi niyet garantisi kalemleri müşteriye yansımaz
        net = D(x.amount) if paid else Decimal(0)
        sale = x.note.removeprefix("Fieldco:").strip() if x.note.startswith("Fieldco:") else ""  # aktarılan kalemin asıl satış tipi
        costs.append({"code": x.stock_code, "text": x.text, "kind": COST_KINDS[x.kind], "charge": sale or x.charge, "price": fmt_money(x.price, x.currency),
                      "discount": fmt_num(x.discount or 0) if paid else "100", "qty": fmt_num(x.qty), "amount": fmt_money(net, x.currency)})
        s = sums.setdefault(x.currency, [Decimal(0), Decimal(0)])
        s[0] += gross
        s[1] += net
    rate = D(get_setting(db, "servis_kdv_orani"))
    totals = []
    for cur, (gross, net) in sums.items():
        vat = (net * rate / 100).quantize(CENT)
        totals.append([("Ara toplam / Subtotal", fmt_money(gross, cur)), ("İndirim / Discount", fmt_money(gross - net, cur)),
                       ("Toplam / Total", fmt_money(net, cur)), (f"KDV / VAT (%{fmt_num(rate)})", fmt_money(vat, cur)),
                       ("Genel toplam / Grand total", fmt_money(net + vat, cur))])
    day = to_local(o.created_at).date()
    warranty = "" if not mac.warranty_end else "Garanti kapsamında" if mac.warranty_end >= day else "Garanti süresi dolmuş"
    files = photos_of(db, "srv_order", o.id, None)
    # Ekranda atılan son imza; yoksa Fieldco'dan aktarılan imza
    drawn = [f for f in files if f.purpose == "musteri_imza"]
    signed = drawn or [f for f in files if f.original_name.startswith("imza_") and f.mime.startswith("image/")]
    rest = form_files(db, o.id)
    addr = loc if loc and (loc.address or loc.city) else cust
    phone = " / ".join(dict.fromkeys(x for x in ((loc.phone, loc.mobile) if loc and (loc.phone or loc.mobile) else (cust.phone, cust.mobile)) if x))
    person = f"{loc.contact_first} {loc.contact_last}".strip() if loc else ""
    signs = [(u.full_name, s.file_id if (s := db.get(StaffSignature, u.id)) else None) for u in o.team]
    return {
        "no": rec_no("SRV", o.id), "ref": o.ext_no or rec_no("SRV", o.id), "ext": o.ext_no, "region": reg.name if reg else "",
        "times": [("Arıza bildirim tarihi", "Call receive date", fmt_dt(o.created_at)), ("Gidiş tarihi", "Arrive date", _local(o.visit_start)),
                  ("Ayrılış tarihi", "Leaving date", _local(o.visit_end)), ("Toplam çalışma", "Total workhour", calisma.fmt_minutes(calisma.minutes(work)) if work else _duration(o.visit_start, o.visit_end))],
        "customer": [("Müşteri / Customer", f"{cust.name}{' / ' + loc.name if loc else ''}"), ("Adres / Address", addr.address),
                     ("İl, ilçe / City", ", ".join(x for x in (addr.city, addr.district) if x)), ("Telefon / Tel", phone),
                     ("Yetkili / Authorized person", person or cust.contact)],
        "device": [("Cihaz / Device", mac.device.name if mac.device else ""), ("Marka / Brand", mac.brand.name if mac.brand else ""),
                   ("Model", mac.model), ("Stok kodu / Stock code", mac.stock_code), ("Seri no / S/N", mac.serial_no), ("Seri no 2 / S/N 2", mac.serial_no2),
                   ("Servis türü / Service type", o.type.name), ("Garanti durumu / Warranty status", warranty),
                   ("Hücre garantisi / Cell warranty", _range(mac.warranty_start, mac.warranty_end)),
                   ("Elektronik garantisi / Electronic warranty", _range(mac.elec_warranty_start, mac.elec_warranty_end))],
        "reported": texts["BILDIRILEN"], "found": texts["TESPIT"], "complaint": o.complaint, "done": o.done_text, "accessories": texts["AKSESUAR"],
        "costs": costs, "totals": totals if with_price else [], "with_price": with_price, "terms": chosen_terms(db, o.id),
        "staff_signs": signs or [("", None)],
        "customer_sign": signed[-1].id if signed else None, "customer_signer": signed[-1].note.removeprefix("Müşteri imzası:").strip() if signed else "",
        "customer_sign_at": fmt_dt(drawn[-1].uploaded_at) if drawn else "",
        "service": ([x for x in (reg.company or reg.name, reg.address, ", ".join(y for y in (reg.district, reg.city) if y), reg.phone) if x] if reg else []),
        "images": [f for f in rest if f.mime.startswith("image/")], "videos": [f for f in rest if f.mime.startswith("video/")],
        "others": [f for f in rest if not f.mime.startswith(("image/", "video/"))],
        "contact": get_setting(db, "servis_formu_iletisim"),
    }


def file_name(o):
    parts = [o.customer.name, o.location.name if o.location else "", o.ext_no or rec_no("SRV", o.id)]
    return "_".join(p for p in parts if p) + ".pdf"


# ------------------------------------------------------------------ PDF
def _picture(sf, w, h, px):
    """Resmi küçültüp PDF'e hazırlar; açılamayan biçimde (ör. HEIC) None."""
    from PIL import Image, ImageOps
    from reportlab.platypus import Image as Pic
    try:
        with Image.open(full_path(sf)) as im:
            im = ImageOps.exif_transpose(im)
            im.thumbnail((px, px))
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                flat = Image.new("RGB", im.size, "white")
                flat.paste(im, mask=im.getchannel("A"))
                im = flat
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=80)
            k = min(w / im.width, h / im.height)
            size = im.width * k, im.height * k
    except Exception:  # bozuk veya desteklenmeyen resim formu engellemesin
        return None
    buf.seek(0)
    return Pic(buf, *size)


def share_key(db, oid):
    row = db.get(OrderShare, oid)
    if row is None:
        db.add(row := OrderShare(order_id=oid, key=secrets.token_urlsafe(18)))
        db.flush()
    return row.key


def share_path(f, sf):
    """Formdaki dosyanın bağlantısı (app/routes/paylas.py). Girişsiz açma kapalıyken giriş ister."""
    return f"/paylas/{f['share_key']}/{sf.id}"


def form_files(db, oid):
    """Formda görünen resim, video ve belgeler (imzalar hariç)."""
    return [f for f in photos_of(db, "srv_order", oid, None) if f.purpose != "musteri_imza" and not f.original_name.startswith("imza_")]


def link_base(db, request):
    """PDF başka bilgisayarda da açıldığı için bağlantılar sitenin tam adresiyle yazılır."""
    fixed = get_setting(db, "site_adresi")
    if fixed:
        return fixed
    url = request.base_url
    if url.hostname in ("localhost", "127.0.0.1", "::1"):  # sitenin çalıştığı bilgisayarda indirilen PDF başka yerde de açılsın
        import socket
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 1))  # veri göndermez, yalnızca ağ adresini öğrenir
                url = url.replace(hostname=s.getsockname()[0])
        except OSError:
            pass
    return str(url).rstrip("/")


def pdf(db, o, f, base):
    """base: bağlantıların başına yazılan site adresi."""
    try:
        from reportlab.graphics.barcode.code128 import Code128
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import Flowable, Image as Pic, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError:
        raise UserError("PDF bileşeni bu bilgisayarda kurulu değil. Kurulum: python -m pip install -r requirements.txt")
    from xml.sax.saxutils import escape
    from ..models import StoredFile

    if "Dj" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("Dj", str(FONTS / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("DjB", str(FONTS / "DejaVuSans-Bold.ttf")))
        pdfmetrics.registerFontFamily("Dj", normal="Dj", bold="DjB", italic="Dj", boldItalic="DjB")
    line, soft = colors.HexColor("#8a94a3"), colors.HexColor("#5b6677")
    W = A4[0] - 24 * mm

    def st(size=8, bold=False, align=0, color=colors.black):
        return ParagraphStyle("x", fontName="DjB" if bold else "Dj", fontSize=size, leading=size * 1.35, alignment=align, textColor=color, splitLongWords=1)

    def P(text, *a, **k):
        return Paragraph(escape(str(text or "")).replace("\n", "<br/>"), st(*a, **k))

    def H(text):
        return P(text, 9, True)

    def T(rows, widths, *extra, box=True, **k):
        style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                 ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4), *extra]
        return Table(rows, colWidths=widths, style=TableStyle(style + ([("BOX", (0, 0), (-1, -1), .8, line)] if box else [])), splitInRow=1, **k)

    def pairs(items, cols):
        """Etiket ve değer çiftleri, yan yana cols çift."""
        cells = [c for k, v in items for c in (P(k, 7, color=soft), P(v, 8, True))]
        cells += [""] * (-len(cells) % (cols * 2))
        lab, val = (.17, .33) if cols == 2 else (.22, .78)
        return T([cells[i:i + cols * 2] for i in range(0, len(cells), cols * 2)], [W * lab, W * val] * cols)

    gap = Spacer(1, 2.5 * mm)
    bar = Code128(f["ref"], barHeight=9 * mm, barWidth=.32 * mm, quiet=False)
    head = T([[Pic(str(LOGO), 44 * mm, 44 * mm * 29 / 146), [P("SERVİS RAPORU", 14, True, 1), P("SERVICE REPORT", 10, True, 1, soft)],
               [P(f"Referans / Ref. No: {f['ref']}", 8, True), Spacer(1, 1.5 * mm), bar, Spacer(1, 1 * mm),
                P(f"Bölge / Region: {f['region'] or '—'}", 7.5)]]], [W * .3, W * .36, W * .34], ("VALIGN", (0, 0), (1, 0), "MIDDLE"),
             ("BOX", (2, 0), (2, 0), .8, line), box=False)
    story = [head, gap,
             T([[[P(a, 7, color=soft), P(b, 6.5, color=soft)] for a, b, _ in f["times"]], [P(v or "—", 8.5, True) for *_, v in f["times"]]], [W / 4] * 4,
               ("INNERGRID", (0, 0), (-1, -1), .4, line)), gap,
             pairs(f["customer"], 1), gap, pairs(f["device"], 2), gap,
             T([[P("Bildirilen / Reported", 7, color=soft), P("Tespit edilen / Detected", 7, color=soft), P("Açıklama / Description", 7, color=soft)],
                [P("\n".join(f["reported"]) or "—"), P("\n".join(f["found"]) or "—"), P(f["complaint"] or "—")]], [W * .25, W * .25, W * .5]), gap,
             # Uzun metin sayfayı aşarsa bölünebilsin diye her paragraf ayrı satırdır
             T([[P("Yapılanlar / Notes", 7, color=soft)]] + [[P(x or " ")] for x in (f["done"] or "—").splitlines()], [W], ("TOPPADDING", (0, 1), (-1, -1), 0),
               ("BOTTOMPADDING", (0, 1), (-1, -2), 0))]
    if f["accessories"]:
        story += [gap, pairs([("Ürünle gelen aksesuarlar / Accessories", ", ".join(f["accessories"]))], 1)]
    if f["costs"]:
        cols = [("Stok kodu", "Stock code", "code", .16, 0), ("Açıklama", "Description", "text", .24, 0), ("Tür", "Type", "kind", .08, 0),
                ("Servis tipi", "Service type", "charge", .12, 0)]
        cols += [("Birim fiyat", "Unit price", "price", .13, 2), ("İnd. %", "Disc. %", "discount", .08, 2), ("Miktar", "Qty", "qty", .085, 2),
                 ("Tutar", "Amount", "amount", .13, 2)] if f["with_price"] else [("Miktar", "Quantity", "qty", .1, 2)]
        k = W / sum(c[3] for c in cols)
        story += [gap, H("İŞLEM DETAYI / PROCESS DETAILS"), Spacer(1, 1 * mm),
                  T([[[P(a, 7, True, al), P(b, 6.5, False, al, soft)] for a, b, _, _, al in cols]]
                    + [[P(x[key], 7.5, False, al) for _, _, key, _, al in cols] for x in f["costs"]], [c[3] * k for c in cols],
                    ("LINEBELOW", (0, 0), (-1, -1), .4, line), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1f5")), repeatRows=1)]
    for t in f["totals"]:
        story += [gap, KeepTogether(T([[P(a, 8, a == t[-1][0], color=soft), P(b, 8.5, True, 2)] for a, b in t], [W * .28, W * .2],
                                      ("INNERGRID", (0, 0), (-1, -1), .4, line), hAlign="RIGHT"))]
    if f["terms"]:
        story += [gap, H("TİCARİ KOŞULLAR / COMMERCIAL TERMS")]
        story += [P(f"{i}. {x['name']}: {x['note']}", 7.5) for i, x in enumerate(f["terms"], 1)]

    def sign(title, name, fid, at=""):
        sf = db.get(StoredFile, fid) if fid else None
        return ([P(title, 7, color=soft)] if title else []) + [P(f"Adı soyadı: {name}", 8), Spacer(1, 1 * mm), (_picture(sf, 48 * mm, 17 * mm, 600) if sf else None) or Spacer(1, 17 * mm)] + ([P(at, 7, color=soft)] if at else [])
    story += [gap, KeepTogether([P("Bilgilerin doğruluğunu onaylarım. / I confirm the accuracy of the information.", 7.5, color=soft), Spacer(1, 1 * mm),
                                 T([[sign("Müşteri yetkilisi / Customer", f["customer_signer"], f["customer_sign"], f["customer_sign_at"]),
                                     [x for i, (name, fid) in enumerate(f["staff_signs"]) for x in sign("" if i else "Servis personeli / Service staff", name, fid)],
                                     [P("Yetkili servis / Authorized service", 7, color=soft)] + [P(x, 8, i == 0) for i, x in enumerate(f["service"])]]],
                                   [W / 3] * 3, ("INNERGRID", (0, 0), (-1, -1), .8, line))])]
    blue = colors.HexColor("#1d4ed8")

    def A(text, sf, size=8):
        return Paragraph(f'<a href="{escape(base + share_path(f, sf))}"><u>{escape(text)}</u></a>', st(size, color=blue))

    class Linked(Flowable):
        """Tamamı tıklanabilir resim."""
        def __init__(self, inner, url):
            super().__init__()
            self.inner, self.url = inner, url

        def wrap(self, aw, ah):
            self.width, self.height = self.inner.wrap(aw, ah)
            return self.width, self.height

        def draw(self):
            self.inner.drawOn(self.canv, 0, 0)
            self.canv.linkURL(self.url, (0, 0, self.width, self.height), relative=1)

    class VideoBox(Flowable):
        """Oynat işaretli, tamamı tıklanabilir video kutusu."""
        def __init__(self, url):
            super().__init__()
            self.url, self.width, self.height = url, W / 2 - 6 * mm, 45 * mm

        def wrap(self, aw, ah):
            return self.width, self.height

        def draw(self):
            c, w, h = self.canv, self.width, self.height
            c.setFillColor(colors.HexColor("#1f2937"))
            c.roundRect(0, 0, w, h, 2 * mm, stroke=0, fill=1)
            c.setFillColor(colors.white)
            x, y, r = w / 2, h / 2 + 4 * mm, 8 * mm
            c.circle(x, y, r, stroke=0, fill=1)
            c.setFillColor(colors.HexColor("#1f2937"))
            p = c.beginPath()
            p.moveTo(x - r * .3, y - r * .5)
            p.lineTo(x - r * .3, y + r * .5)
            p.lineTo(x + r * .55, y)
            p.close()
            c.drawPath(p, stroke=0, fill=1)
            c.setFillColor(colors.white)
            c.setFont("DjB", 9)
            c.drawCentredString(x, 7 * mm, "Videoyu açmak için tıklayın")
            c.linkURL(self.url, (0, 0, w, h), relative=1)

    if f["images"] or f["videos"] or f["others"]:
        story += [PageBreak(), P("GÖRSELLER", 13, True, 1), gap]
        cells = []
        for x in f["images"]:
            pic = _picture(x, W / 2 - 6 * mm, 80 * mm, 1100)
            cells.append([Linked(pic, base + share_path(f, x)) if pic else P(f"{x.original_name} (bu biçim PDF'te gösterilemiyor)", 7.5, color=soft), Spacer(1, 1 * mm)]
                         + ([P(x.note, 8)] if x.note else []) + [A("Resmi aç", x)])
        for x in f["videos"]:
            cells.append([VideoBox(base + share_path(f, x)), Spacer(1, 1 * mm), P(x.note or x.original_name, 8), A("Videoyu aç", x)])
        cells += [""] * (len(cells) % 2)
        # Her satır bütün kalır: açıklama ve bağlantı resminden ayrı sayfaya düşmez
        story += [KeepTogether(T([cells[i:i + 2]], [W / 2] * 2, box=False)) for i in range(0, len(cells), 2)]
        if f["others"]:
            story += [gap, H("Diğer dosyalar")] + [A(f"{x.note or 'Dosya'} ({x.original_name})", x) for x in f["others"]]

    def foot(c, doc):
        c.saveState()
        c.setStrokeColor(line)
        c.line(12 * mm, 12 * mm, A4[0] - 12 * mm, 12 * mm)
        c.setFont("Dj", 7.5)
        c.drawString(12 * mm, 8 * mm, str(f["contact"].get("web", "")))
        c.drawCentredString(A4[0] / 2, 8 * mm, f"{f['no']} · Sayfa {doc.page}")
        c.drawRightString(A4[0] - 12 * mm, 8 * mm, str(f["contact"].get("eposta", "")))
        c.restoreState()
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=10 * mm, bottomMargin=16 * mm,
                      title=f"Servis Raporu {f['ref']}", author="Solion").build(story, onFirstPage=foot, onLaterPages=foot)
    return out.getvalue()
