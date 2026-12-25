"""Rapor sorguları. Farklı birimler ve para birimleri ayrı ayrı toplanır."""
from collections import OrderedDict
from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from ..models import (ExcelUpload, Inspection, MaterialShipment, MaterialShipmentItem, PurchaseDelivery,
                      PurchaseLine, ReturnReceipt, ScrapShipment, SshReceipt, SshShipment, WasteShipment)
from ..models_servis import ExchangeRate, Expense, ServiceLine, ServiceOrder, WorkLog
from ..utils import D, fmt_num, local_day_bounds_utc, rec_no, to_local, today_local

INSP = {"BEKLIYOR": "Kontrol bekliyor", "KABUL": "Kabul", "KISMI": "Kısmi kabul", "RET": "Ret"}
UPLOAD = {"INCELEMEDE": "Karar bekliyor", "HATALI": "Hatalı – uygulanmadı", "IPTAL": "İptal", "TAMAMLANDI": "Tamamlandı"}


def _between(stmt, col, start, end):
    if start:
        stmt = stmt.where(col >= start)
    if end:
        stmt = stmt.where(col <= end)
    return stmt


def _between_dt(stmt, col, start, end):
    if start:
        stmt = stmt.where(col >= local_day_bounds_utc(start)[0])
    if end:
        stmt = stmt.where(col < local_day_bounds_utc(end)[1])
    return stmt


def _ldate(dt):
    return to_local(dt).date() if dt else None


def sum_by(rows, key_idx, qty_idx, label):
    """Aynı anahtar (ör. tür + birim) için toplam. Farklı birimler toplanmaz."""
    acc = OrderedDict()
    for r in rows:
        v = r[qty_idx]
        if v is None:
            continue
        k = tuple(r[i] for i in key_idx)
        acc[k] = acc.get(k, D(0)) + D(v)
    return [(f"{label}: " + " / ".join(str(x) for x in k if x), fmt_num(v)) for k, v in acc.items()]


def stock_state(i):
    if not i:
        return ""
    if i.status in ("KABUL", "KISMI"):
        return "Stoğa alındı" if i.stock_entry_done else "Stoğa alınmayı bekliyor"
    return "—"


# ------------------------------------------------------------------ raporlar
def r_gelen(db, s, e):
    rows = []
    for d in db.execute(_between(select(PurchaseDelivery), PurchaseDelivery.arrival_date, s, e)).scalars():
        rows.append(["Satın alma", rec_no("TES", d.id), d.arrival_date, d.line.supplier, d.line.order_no, d.line.stock_code,
                     d.line.stock_name, d.qty, d.line.unit, d.arrival_method, d.waybill_no, d.receiver.full_name])
    for r in db.execute(_between(select(ReturnReceipt), ReturnReceipt.arrival_date, s, e)).scalars():
        rows.append(["İade", rec_no("IAD", r.id), r.arrival_date, r.returned_by, "", r.stock_code, r.product_name, r.qty,
                     r.unit, r.arrival_method, r.waybill_no, r.receiver.full_name])
    for r in db.execute(_between(select(SshReceipt), SshReceipt.arrival_date, s, e)).scalars():
        rows.append(["SSH servis", rec_no("SSH", r.id), r.arrival_date, f"{r.customer.name} ({r.sender})", "",
                     r.product_code, f"{r.product_name} – SN {r.serial_no}", 1, "Adet", r.arrival_method, "",
                     r.receiver.full_name])
    rows.sort(key=lambda x: (x[2], x[1]))
    cols = ["Kategori", "Kayıt no", "Geliş tarihi", "Kimden", "Sipariş no", "Stok / ürün kodu", "Ürün", "Miktar", "Birim",
            "Geliş şekli", "İrsaliye / belge", "Teslim alan"]
    return cols, rows, sum_by(rows, [0, 8], 7, "Toplam miktar")


def r_giden(db, s, e):
    rows = []
    for x in db.execute(_between(select(SshShipment), SshShipment.ship_date, s, e)).scalars():
        rows.append(["SSH ürün gönderimi", rec_no("SSH", x.receipt_id), x.ship_date, x.recipient, x.receipt.product_code,
                     f"{x.receipt.product_name} – SN {x.receipt.serial_no}", 1, "Adet", x.method, x.waybill_no])
    for i in db.execute(select(MaterialShipmentItem).join(MaterialShipment)
                        .where(*([MaterialShipment.ship_date >= s] if s else []), *([MaterialShipment.ship_date <= e] if e else []))).scalars():
        rows.append(["SSH personeline malzeme", rec_no("MLZ", i.shipment_id), i.shipment.ship_date, i.shipment.staff.full_name,
                     i.stock_code, i.product_name, i.qty, i.unit, i.shipment.method, i.shipment.waybill_no])
    for w in db.execute(_between(select(WasteShipment), WasteShipment.ship_date, s, e)).scalars():
        rows.append(["Atık" + (" (tehlikeli)" if w.is_hazardous else ""), rec_no("ATK", w.id), w.ship_date, w.company, "",
                     w.waste_type.name, w.qty, w.unit, w.method, ""])
    for x in db.execute(_between(select(ScrapShipment), ScrapShipment.ship_date, s, e)).scalars():
        rows.append(["Hurda", rec_no("HRD", x.id), x.ship_date, x.company, "", x.scrap_type.name, x.qty, x.unit, x.method,
                     x.doc_no])
    rows.sort(key=lambda r: (r[2], r[1]))
    cols = ["Kategori", "Kayıt no", "Gönderim tarihi", "Alıcı", "Stok / ürün kodu", "Ürün / tür", "Miktar", "Birim",
            "Gönderim şekli", "İrsaliye / belge"]
    return cols, rows, sum_by(rows, [0, 7], 6, "Toplam miktar")


def r_satinalma_teslimat(db, s, e):
    rows = []
    for d in db.execute(_between(select(PurchaseDelivery), PurchaseDelivery.arrival_date, s, e).order_by(PurchaseDelivery.arrival_date)).scalars():
        i = d.inspection
        rows.append([rec_no("TES", d.id), d.line.order_no, d.line.line_no, d.line.supplier, d.line.stock_code, d.line.stock_name,
                     d.line.order_qty, d.qty, d.line.unit, d.arrival_date, d.arrival_method, d.waybill_no, d.receiver.full_name,
                     INSP.get(i.status, "") if i else "", stock_state(i)])
    cols = ["Teslimat no", "Sipariş no", "Kalem", "Tedarikçi", "Stok kodu", "Ürün adı", "Sipariş miktarı", "Teslim alınan",
            "Birim", "Geliş tarihi", "Geliş şekli", "İrsaliye", "Teslim alan", "GKK durumu", "Stok girişi"]
    return cols, rows, sum_by(rows, [4, 8], 7, "Teslim alınan")


def r_geciken(db, s, e):
    t = today_local()
    stmt = select(PurchaseLine).where(PurchaseLine.status == "ACIK", PurchaseLine.due_date < t)
    stmt = _between(stmt, PurchaseLine.due_date, s, e).order_by(PurchaseLine.due_date)
    rows = [[l.order_no, l.line_no, l.supplier, l.stock_code, l.stock_name, l.order_qty, l.received_qty,
             D(l.order_qty) - D(l.received_qty), l.unit, l.due_date, (t - l.due_date).days]
            for l in db.execute(stmt).scalars()]
    cols = ["Sipariş no", "Kalem", "Tedarikçi", "Stok kodu", "Ürün adı", "Sipariş", "Teslim alınan", "Kalan", "Birim",
            "Termin tarihi", "Gecikme (gün)"]
    return cols, rows, [("Geciken kalem sayısı", str(len(rows)))]


def _insp_rows(items):
    return [[rec_no("GKK", i.id), "Satın alma" if i.source == "SATINALMA" else "İade", i.order_no, i.counterparty,
             i.stock_code, i.product_name, i.qty, i.accepted_qty, i.rejected_qty, i.unit, INSP[i.status],
             i.inspector.full_name if i.inspector else "", to_local(i.inspected_at).replace(tzinfo=None) if i.inspected_at else None,
             i.revision_label or ("Doküman yok" if i.inspected_at else ""), i.nonconformity_note, stock_state(i)] for i in items]


INSP_COLS = ["GKK no", "Kategori", "Sipariş no", "Tedarikçi / gönderen", "Stok kodu", "Ürün adı", "Kontrol miktarı",
             "Kabul", "Ret", "Birim", "Sonuç", "Kontrol eden", "Kontrol tarihi", "Teknik revizyon", "Uygunsuzluk açıklaması",
             "Stok girişi"]


def r_gkk(db, s, e):
    stmt = _between_dt(select(Inspection).where(Inspection.status != "BEKLIYOR"), Inspection.inspected_at, s, e)
    rows = _insp_rows(db.execute(stmt.order_by(Inspection.inspected_at)).scalars())
    return INSP_COLS, rows, sum_by(rows, [9], 7, "Toplam kabul") + sum_by(rows, [9], 8, "Toplam ret")


def r_uygunsuz(db, s, e):
    stmt = _between_dt(select(Inspection).where(Inspection.rejected_qty > 0), Inspection.inspected_at, s, e)
    items = db.execute(stmt.order_by(Inspection.inspected_at)).scalars().all()
    rows = [r + [i.followup_note] for r, i in zip(_insp_rows(items), items)]
    return INSP_COLS + ["Ret sonrası takip notu"], rows, sum_by(rows, [4, 9], 8, "Reddedilen")


def r_iade(db, s, e):
    rows = []
    for r in db.execute(_between(select(ReturnReceipt), ReturnReceipt.arrival_date, s, e).order_by(ReturnReceipt.arrival_date)).scalars():
        i = r.inspection
        rows.append([rec_no("IAD", r.id), r.arrival_date, r.returned_by, r.stock_code, r.product_name, r.qty, r.unit,
                     r.reason, r.waybill_no, r.receiver.full_name, INSP.get(i.status, "") if i else "",
                     i.accepted_qty if i else None, i.rejected_qty if i else None, stock_state(i)])
    cols = ["İade no", "Geliş tarihi", "İade eden", "Stok kodu", "Ürün adı", "Miktar", "Birim", "İade nedeni",
            "İrsaliye / belge", "Teslim alan", "GKK sonucu", "Kabul", "Ret", "Stok girişi"]
    return cols, rows, sum_by(rows, [3, 6], 5, "İade miktarı")


def _ssh_rows(db, s, e):
    stmt = _between(select(SshReceipt), SshReceipt.arrival_date, s, e).order_by(SshReceipt.arrival_date)
    out = []
    for r in db.execute(stmt).scalars():
        sh = r.shipment
        days = sh.days_in_factory if sh else (today_local() - r.arrival_date).days
        hold = "Gönderildi" if sh else (r.handovers[-1].staff.full_name if r.handovers else "Depo")
        out.append((r, sh, days, hold))
    return out


def r_ssh_giris_cikis(db, s, e):
    rows = [[rec_no("SSH", r.id), r.customer.name, r.product_code, r.product_name, r.serial_no, r.production_date,
             r.arrival_date, r.sender, r.arrival_method, hold, sh.ship_date if sh else None, sh.recipient if sh else "",
             sh.method if sh else "", sh.tracking_no if sh else "", days]
            for r, sh, days, hold in _ssh_rows(db, s, e)]
    cols = ["SSH no", "Müşteri", "Ürün kodu", "Ürün / model", "Seri no", "Üretim tarihi", "Geliş tarihi", "Gönderen",
            "Geliş şekli", "Durum / kimde", "Gönderim tarihi", "Gönderilen", "Gönderim şekli", "Kargo takip", "Fabrikada (gün)"]
    return cols, rows, [("Giriş", str(len(rows))), ("Gönderilen", str(sum(1 for r in rows if r[10])))]


def r_ssh_bekleme(db, s, e):
    data = _ssh_rows(db, s, e)
    rows = [[rec_no("SSH", r.id), r.customer.name, r.product_name, r.serial_no, r.arrival_date,
             sh.ship_date if sh else None, "Gönderildi" if sh else "Fabrikada", hold, days] for r, sh, days, hold in data]
    cols = ["SSH no", "Müşteri", "Ürün", "Seri no", "Geliş tarihi", "Gönderim tarihi", "Durum", "Kimde", "Fabrikada (gün)"]
    sent = [r[8] for r in rows if r[5]]
    totals = [("Kayıt sayısı", str(len(rows)))]
    if sent:
        totals.append(("Gönderilenlerde ortalama bekleme (gün)", fmt_num(D(sum(sent)) / len(sent), digits=1)))
    return cols, rows, totals


def r_ssh_malzeme(db, s, e):
    stmt = select(MaterialShipmentItem).join(MaterialShipment)
    if s:
        stmt = stmt.where(MaterialShipment.ship_date >= s)
    if e:
        stmt = stmt.where(MaterialShipment.ship_date <= e)
    rows = [[rec_no("MLZ", i.shipment_id), i.shipment.ship_date, i.shipment.staff.full_name, i.stock_code, i.product_name,
             i.qty, i.unit, i.shipment.method, i.shipment.waybill_no, i.shipment.note]
            for i in db.execute(stmt.order_by(MaterialShipment.ship_date)).scalars()]
    cols = ["Gönderim no", "Gönderim tarihi", "SSH personeli", "Stok kodu", "Ürün adı", "Miktar", "Birim", "Gönderim şekli",
            "İrsaliye", "Açıklama"]
    return cols, rows, sum_by(rows, [3, 6], 5, "Toplam")


# ------------------------------------------------------------------ SSH teknik servis
def _try_converter(db):
    """(tutar, para birimi, tarih) → TRY; o tarihte veya öncesinde kur yoksa None."""
    rates = {}
    for r in db.execute(select(ExchangeRate).where(ExchangeRate.is_active.is_(True)).order_by(ExchangeRate.rate_date.desc())).scalars():
        rates.setdefault(r.currency, []).append((r.rate_date, r.rate))

    def conv(amount, currency, day):
        if amount is None or currency == "TRY":
            return amount
        rate = next((v for d, v in rates.get(currency, []) if d <= day), None)
        return (D(amount) * D(rate)).quantize(D("0.01")) if rate else None
    return conv


def _charged(o):
    """İş emrinin ücretli toplamı, para birimine göre."""
    acc = OrderedDict()
    for x in o.lines:
        if x.is_active and x.amount is not None and x.charge == "Ücretli":
            acc[x.currency] = acc.get(x.currency, D(0)) + x.amount
    return " + ".join(f"{fmt_num(v)} {c}" for c, v in acc.items())


def r_servis_is_emri(db, s, e):
    rows = []
    for o in db.execute(_between_dt(select(ServiceOrder), ServiceOrder.created_at, s, e).order_by(ServiceOrder.id)).scalars():
        opened, closed = _ldate(o.created_at), _ldate(o.closed_at)
        rows.append([rec_no("SRV", o.id), "Kapalı" if closed else "Açık", opened, closed, ((closed or today_local()) - opened).days,
                     o.status.name, o.type.name, o.customer.name, o.machine.model, o.machine.serial_no,
                     o.machine.device.name if o.machine.device else "", o.staff.full_name if o.staff else "",
                     o.region.name if o.region else "", o.complaint, o.done_text, _charged(o)])
    cols = ["İş emri no", "Açık / kapalı", "Açılış tarihi", "Kapanış tarihi", "Süre (gün)", "Servis durumu", "Servis türü", "Müşteri",
            "Model", "Seri no", "Ürün kategori", "Personel", "Servis (bölge)", "Arıza", "Yapılanlar", "Ücretli toplam"]
    done = [r[4] for r in rows if r[3]]
    totals = [("Açık iş emri", str(len(rows) - len(done))), ("Kapalı iş emri", str(len(done)))]
    if done:
        totals.append(("Kapananlarda ortalama süre (gün)", fmt_num(D(sum(done)) / len(done), digits=1)))
    return cols, rows, totals


def r_servis_personel(db, s, e):
    """Seçilen aralıkta açılan/kapanan işler, mesai ve masraf; "açık iş" bugünkü durumdur."""
    end = datetime.combine(e + timedelta(days=1), time()) if e else None
    people = {}

    def row(u):
        return people.setdefault(u.id if u else 0, [u.full_name if u else "Atanmamış", 0, 0, 0, D(0), OrderedDict()])
    for o in db.execute(_between_dt(select(ServiceOrder), ServiceOrder.created_at, s, e)).scalars():
        row(o.staff)[1] += 1
    for o in db.execute(_between_dt(select(ServiceOrder).where(ServiceOrder.closed_at.is_not(None)), ServiceOrder.closed_at, s, e)).scalars():
        row(o.staff)[2] += 1
    for o in db.execute(select(ServiceOrder).where(ServiceOrder.closed_at.is_(None))).scalars():
        row(o.staff)[3] += 1
    logs = select(WorkLog).where(WorkLog.is_active.is_(True), WorkLog.end_at.is_not(None))
    if s:
        logs = logs.where(WorkLog.start_at >= datetime.combine(s, time()))
    if end:
        logs = logs.where(WorkLog.start_at < end)
    for w in db.execute(logs).scalars():
        row(w.staff)[4] += D(int((w.end_at - w.start_at).total_seconds())) / 3600
    for x in db.execute(_between(select(Expense).where(Expense.is_active.is_(True)), Expense.expense_date, s, e)).scalars():
        acc = row(x.staff)[5]
        acc[x.currency] = acc.get(x.currency, D(0)) + x.amount
    rows = [r[:4] + [r[4].quantize(D("0.1")), " + ".join(f"{fmt_num(v)} {c}" for c, v in r[5].items())]
            for r in sorted(people.values(), key=lambda r: r[0].casefold())]
    return ["Personel", "Açılan iş", "Kapanan iş", "Açık iş (şu an)", "Mesai (saat)", "Masraf"], rows, []


def r_servis_maliyet(db, s, e):
    conv = _try_converter(db)
    kinds = {"PARCA": "Parça", "ISCILIK": "İşçilik", "YOL": "Yol"}
    stmt = select(ServiceLine).where(ServiceLine.is_active.is_(True), ServiceLine.kind.in_(kinds))
    orders = {}
    rows = []
    for x in db.execute(_between_dt(stmt, ServiceLine.created_at, s, e).order_by(ServiceLine.id)).scalars():
        o = orders.get(x.order_id) or orders.setdefault(x.order_id, db.get(ServiceOrder, x.order_id))
        day = _ldate(x.created_at)
        rows.append([day, rec_no("SRV", o.id), o.customer.name, o.machine.serial_no, kinds[x.kind], x.stock_code, x.text, x.charge,
                     x.qty, x.price, x.discount, x.amount, x.currency, conv(x.amount, x.currency, day)])
    cols = ["Tarih", "İş emri no", "Müşteri", "Seri no", "Tür", "Stok kodu", "Açıklama", "Servis tipi", "Miktar", "Birim fiyat",
            "İskonto %", "Tutar", "Para birimi", "TRY karşılığı"]
    return cols, rows, sum_by(rows, [7, 4, 12], 11, "Toplam") + _try_total(rows, 13)


def _try_total(rows, i):
    missing = sum(1 for r in rows if r[i] is None)
    note = f" (kuru girilmemiş {missing} satır hariç)" if missing else ""
    return [("TRY karşılığı toplamı" + note, fmt_num(sum((r[i] for r in rows if r[i] is not None), D(0))))] if rows else []


def r_servis_masraf(db, s, e):
    conv = _try_converter(db)
    rows = [[x.expense_date, x.staff.full_name, x.type.name, x.customer.name if x.customer else "", rec_no("SRV", x.order_id),
             x.amount, x.currency, conv(x.amount, x.currency, x.expense_date), x.note]
            for x in db.execute(_between(select(Expense).where(Expense.is_active.is_(True)), Expense.expense_date, s, e)
                                .order_by(Expense.expense_date, Expense.id)).scalars()]
    cols = ["Tarih", "Personel", "Masraf türü", "Müşteri", "İş emri no", "Tutar", "Para birimi", "TRY karşılığı", "Açıklama"]
    return cols, rows, sum_by(rows, [2, 6], 5, "Toplam") + _try_total(rows, 7)


def _waste_rows(db, s, e, hazardous=None):
    stmt = _between(select(WasteShipment), WasteShipment.ship_date, s, e)
    if hazardous is not None:
        stmt = stmt.where(WasteShipment.is_hazardous.is_(hazardous))
    return db.execute(stmt.order_by(WasteShipment.ship_date)).scalars().all()


WASTE_COLS = ["No", "Gönderim tarihi", "Atık türü", "Tehlikeli", "Miktar", "Birim", "Teslim edilen firma", "Gönderim şekli",
              "Birim fiyat", "Fiyat birimi", "Toplam satış tutarı", "Bertaraf maliyeti", "Para birimi", "Taşıma formu"]


def _wrow(w):
    return [rec_no("ATK", w.id), w.ship_date, w.waste_type.name, "Evet" if w.is_hazardous else "Hayır", w.qty, w.unit,
            w.company, w.method, w.unit_price, w.price_unit, w.total_amount, w.disposal_cost, w.currency,
            "Yüklendi" if w.form_photo_id else ("Eksik" if w.is_hazardous else "Gerekmez")]


def r_atik(db, s, e):
    rows = [_wrow(w) for w in _waste_rows(db, s, e)]
    return WASTE_COLS, rows, (sum_by(rows, [2, 5], 4, "Miktar") + sum_by(rows, [12], 10, "Satış tutarı")
                              + sum_by(rows, [12], 11, "Bertaraf maliyeti"))


def r_tehlikeli_atik(db, s, e):
    rows = [_wrow(w) for w in _waste_rows(db, s, e, True)]
    return WASTE_COLS, rows, sum_by(rows, [2, 5], 4, "Miktar")


SCRAP_COLS = ["No", "Gönderim tarihi", "Hurda türü", "Miktar", "Birim", "Teslim edilen firma", "Gönderim şekli",
              "Birim satış fiyatı", "Fiyat birimi", "Toplam satış tutarı", "Para birimi", "Belge no"]


def r_hurda(db, s, e):
    rows = [[rec_no("HRD", x.id), x.ship_date, x.scrap_type.name, x.qty, x.unit, x.company, x.method, x.unit_price,
             x.price_unit, x.total_amount, x.currency, x.doc_no]
            for x in db.execute(_between(select(ScrapShipment), ScrapShipment.ship_date, s, e).order_by(ScrapShipment.ship_date)).scalars()]
    return SCRAP_COLS, rows, sum_by(rows, [2, 4], 3, "Miktar") + sum_by(rows, [10], 9, "Satış tutarı")


def r_satis_tutarlari(db, s, e):
    rows = []
    for w in _waste_rows(db, s, e):
        rows.append(["Atık", rec_no("ATK", w.id), w.ship_date, w.waste_type.name, w.qty, w.unit, w.company, w.unit_price,
                     w.price_unit, w.total_amount, w.currency])
    for x in db.execute(_between(select(ScrapShipment), ScrapShipment.ship_date, s, e)).scalars():
        rows.append(["Hurda", rec_no("HRD", x.id), x.ship_date, x.scrap_type.name, x.qty, x.unit, x.company, x.unit_price,
                     x.price_unit, x.total_amount, x.currency])
    rows.sort(key=lambda r: (r[2], r[1]))
    cols = ["Kategori", "No", "Gönderim tarihi", "Tür", "Miktar", "Birim", "Firma", "Birim fiyat", "Fiyat birimi",
            "Toplam satış tutarı", "Para birimi"]
    totals = sum_by(rows, [0, 10], 9, "Satış tutarı")
    unknown = sum(1 for r in rows if r[9] is None)
    if unknown:
        totals.append(("Fiyatı bilinmeyen (boş) kayıt", str(unknown)))
    return cols, rows, totals


def r_bertaraf(db, s, e):
    rows = [[rec_no("ATK", w.id), w.ship_date, w.waste_type.name, "Evet" if w.is_hazardous else "Hayır", w.qty, w.unit,
             w.company, w.disposal_cost, w.currency] for w in _waste_rows(db, s, e)]
    cols = ["No", "Gönderim tarihi", "Atık türü", "Tehlikeli", "Miktar", "Birim", "Firma", "Bertaraf maliyeti", "Para birimi"]
    totals = sum_by(rows, [8], 7, "Bertaraf maliyeti")
    unknown = sum(1 for r in rows if r[7] is None)
    if unknown:
        totals.append(("Maliyeti bilinmeyen (boş) kayıt", str(unknown)))
    return cols, rows, totals


def r_excel_gecmisi(db, s, e):
    stmt = _between_dt(select(ExcelUpload), ExcelUpload.created_at, s, e).order_by(ExcelUpload.id)
    rows = []
    import json
    for u in db.execute(stmt).scalars():
        dec = json.loads(u.decisions_json or "{}")
        rows.append([f"{'URN' if u.kind == 'URUN' else 'SAT'}-XL-{u.id:05d}", "Ürün listesi" if u.kind == "URUN" else "Satın alma",
                     u.file.original_name, to_local(u.created_at).replace(tzinfo=None), u.uploader.full_name, u.count_new,
                     u.count_updated, u.count_unchanged, u.count_missing, u.count_deactivated, u.count_error,
                     UPLOAD[u.status], json.dumps(dec, ensure_ascii=False) if dec else "", u.result_note])
    cols = ["No", "Tür", "Dosya", "Yükleme tarihi", "Yükleyen", "Eklenen", "Güncellenen", "Değişmeyen", "Eksik",
            "Pasife alınan / kapatılan", "Hatalı", "Sonuç", "Kararlar", "Açıklama"]
    return cols, rows, [("Yükleme sayısı", str(len(rows)))]


REPORT_FUNCS = {k[2:]: v for k, v in globals().items() if k.startswith("r_") and callable(v)}
