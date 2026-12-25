"""Fieldco'nun iki raporundaki durum geçmişini ve maliyet kalemlerini iş emirlerine aktarır (scripts/fieldco_raporlari.py kullanır).

Is_Emri_Listesi_Islem_Detayli_V3: her servis satırının altında "Tarih / Durum / Kullanıcı" satırları vardır.
Isemri_Listesi_Parca_Iscilik_Yol: her maliyet kalemi ayrı satırdır, kalemi olmayan servis tek satırdır.
Yeniden çalıştırılabilir: yeni rapor verilince eksikler eklenir, Fieldco'da değişen kalemler güncellenir.
"""
import re
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation

from openpyxl import load_workbook
from sqlalchemy import select

from ..models import User
from ..models_servis import COST_KINDS, FIELDCO_AMOUNT, ServiceHistory, ServiceLine, ServiceOrder
from ..security import audit
from ..utils import UserError, clean, rec_no
from .servis_aktarim import _utc

MARK = "Fieldco: "  # aktarılan kalemin notu bununla başlar, devamı Fieldco'daki satış tipidir
KIND = {0: "PARCA", 1: "ISCILIK", 3: "YOL", 6: "DIGER"}  # rapordaki "İşlem T."
# Fieldco iki kalemde para birimi yerine 1 yazmış; aynı türdeki bütün diğer kalemler USD
CURRENCY = {"USD": "USD", "TL": "TRY", "EUR": "EUR", "EURO": "EUR", "1": "USD"}
HISTORY_HEAD = ["Ref No.", "Servis", "Müşteri Ünvanı"]
COST_HEAD = ["Ref No", "Müşteri Ünvanı", "Açıklama", "Kullanılan Model", "Miktar", "Birim Fiyat", "Tutar", "Döviz T.", "İşlem T.", "Satış Tipi"]


def _text(v):
    return "" if v is None else str(v).strip()


def _no(v):
    """912.0 → "912"; servis no değilse boş."""
    m = re.fullmatch(r"(\d+)(?:\.0+)?", _text(v))
    return m[1] if m else ""


def _num(v, line):
    try:
        return Decimal(_text(v) or "0")
    except InvalidOperation:
        raise UserError(f"{line}. satırda sayı okunamadı: {v}")


def _cost(row, col, line):
    text, qty, price, amount = _text(row[col["Açıklama"]]), *(_num(row[col[k]], line) for k in ("Miktar", "Birim Fiyat", "Tutar"))
    kind, currency = KIND.get(int(_num(row[col["İşlem T."]], line))), CURRENCY.get(_text(row[col["Döviz T."]]))
    if kind is None or currency is None:
        raise UserError(f"{line}. satırda işlem türü veya para birimi tanınmadı: {row[col['İşlem T.']]}, {row[col['Döviz T.']]}")
    sale = _text(row[col["Satış Tipi"]])
    full = qty * price
    amount = amount.quantize(Decimal("0.01"))
    if amount > full + Decimal("0.02") or min(qty, price, amount) < 0:
        raise UserError(f"{line}. satırda tutar, miktar x birim fiyattan büyük veya eksi: {text}")
    discount = ((full - amount) * 100 / full).quantize(Decimal("0.0001")) if full and full - amount > Decimal("0.02") else Decimal(0)
    return dict(kind=kind, text=clean(text, 2000), stock_code=clean(_text(row[col["Kullanılan Model"]]), 100), qty=qty.quantize(Decimal("0.001")),
                price=price.quantize(Decimal("0.0001")), discount=discount, amount=amount, currency=currency,
                charge="Ücretli" if sale == "Ücretli" or (not sale and amount) else "Garanti", note=(MARK + sale).strip())


def read_report(path):
    """("gecmis" | "maliyet", {servis no: [kayıt]}, boş kalem sayısı)."""
    rows = list(load_workbook(path, data_only=True).worksheets[0].iter_rows(values_only=True))
    for i, r in enumerate(rows[:15]):
        head = [_text(c) for c in r]
        if head[:3] == HISTORY_HEAD:
            return "gecmis", _history(rows, i + 1), 0
        if set(COST_HEAD) <= set(head):
            return "maliyet", *_costs(rows, i + 1, {h: head.index(h) for h in COST_HEAD})
    raise UserError(f"Rapor tanınmadı: {path}")


def _history(rows, start):
    out, no = {}, None
    for line, r in enumerate(rows[start:], start + 1):
        a = _text(r[0])
        if _no(a):
            no = _no(a)
            out.setdefault(no, [])
        elif re.match(r"\d{4}-\d\d-\d\d ", a) and no and _text(r[2]):
            out[no].append((_utc(datetime.fromisoformat(a[:19])), clean(_text(r[2]), 200), clean(_text(r[3]), 200)))
        elif a and a != "Tarih" and not a.startswith("TOPLAM"):
            raise UserError(f"{line}. satır tanınmadı: {a}")
    return out


def _costs(rows, start, col):
    out, empty = {}, 0
    for line, r in enumerate(rows[start:], start + 1):
        no = _no(r[col["Ref No"]])
        if not no:
            if _text(r[col["Ref No"]]) and not _text(r[col["Ref No"]]).startswith("TOPLAM"):
                raise UserError(f"{line}. satır tanınmadı: {r[col['Ref No']]}")
            continue
        items = out.setdefault(no, [])
        if not _text(r[col["Açıklama"]]):
            continue
        x = _cost(r, col, line)
        if x["qty"] or x["amount"]:
            items.append(x)
        else:  # Fieldco her servise kendiliğinden 0 km yol satırı ekliyor
            empty += 1
    return out, empty


def _key(x):
    g = x.get if isinstance(x, dict) else lambda k: getattr(x, k)
    return (g("kind"), g("text"), g("stock_code"), *(Decimal(g(k) or 0) for k in ("qty", "price", "amount")), g("currency"), g("note"))


def _add_history(db, o, items, user_id, result):
    have = {tuple(r) for r in db.execute(select(ServiceHistory.at, ServiceHistory.status, ServiceHistory.user_name).where(ServiceHistory.order_id == o.id))}
    new = [x for x in dict.fromkeys(items) if x not in have]
    db.add_all(ServiceHistory(order_id=o.id, at=at, status=status, user_name=user) for at, status, user in new)
    result["zaten var"] += len(items) - len(new)
    result["eklenen durum geçmişi"] += len(new)
    return {"durum_gecmisi": len(new)} if new else None


def _add_costs(db, o, items, user_id, result):
    lines = db.execute(select(ServiceLine).where(ServiceLine.order_id == o.id, ServiceLine.kind.in_(COST_KINDS))).scalars().all()
    lump = [x for x in lines if x.is_active and x.text == FIELDCO_AMOUNT]
    ours = [x for x in lines if x.note.startswith(MARK.strip())]
    if any(x.is_active and x not in lump and x not in ours for x in lines):  # aynı masraf iki kez sayılmasın
        if items:
            result["elle kalem girilmiş, atlanan servis"] += 1
        return None
    want, old = Counter(_key(x) for x in items), defaultdict(list)
    for x in ours:
        old[_key(x)].append(x)
    added = removed = 0
    for k, xs in old.items():  # Fieldco'da değişen veya silinen kalem; kullanıcının kaldırdığı kalem geri gelmez
        for x in sorted(xs, key=lambda x: x.is_active)[want[k]:]:
            removed += x.is_active
            x.is_active = False
    for x in items:
        k = _key(x)
        if old[k]:
            old[k].pop()
            result["zaten var"] += 1
            continue
        db.add(ServiceLine(order_id=o.id, created_by=user_id, created_at=o.created_at, **x))
        added += 1
    if lump and items:
        total = sum(x["amount"] for x in items if x["currency"] == lump[0].currency)
        if total != lump[0].amount:
            result["toplamı servis listesindekinden farklı servis"] += 1
        for x in lump:
            x.is_active = False
        result["yerine kalemleri gelen toplam tutar"] += len(lump)
    result["eklenen maliyet kalemi"] += added
    result["Fieldco'da değişmiş, kaldırılan kalem"] += removed
    return {k: n for k, n in (("maliyet_kalemi", added), ("kaldirilan", removed)) if n} or None


def transfer(session, user_id, kind, report, save=False):
    """(sayılar, iş emri bulunamayan servis no'ları). save=False: aynı işlem yapılır ama geri alınır."""
    apply = {"gecmis": _add_history, "maliyet": _add_costs}[kind]
    result, missing = Counter(), []
    with session() as db:
        user = db.get(User, user_id)
        orders = {o.ext_no: o for o in db.execute(select(ServiceOrder).where(ServiceOrder.ext_no != "")).scalars()}
        for no, items in report.items():
            o = orders.get(no)
            if o is None:
                missing.append(no)
                continue
            result["eşleşen servis"] += 1
            after = apply(db, o, items, user_id, result)
            if after:
                audit(db, user, "SERVIS_AKTARIM", "srv_order", o.id, rec_no("SRV", o.id), None, after, note="Fieldco raporundan aktarıldı")
        if save:
            db.commit()
        else:
            db.rollback()
    return +result, missing
