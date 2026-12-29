"""Fieldco'nun iki raporundaki durum geçmişini ve maliyet kalemlerini iş emirlerine aktarır (scripts/fieldco_raporlari.py kullanır).

Durum geçmişi (Is_Emri_Listesi_Islem_Detayli_V3, açık servisler için Acik_Is_Emri_Listesi_Islem_Detayli): her servis
satırının altında "Tarih / Durum / Kullanıcı" satırları vardır.
Maliyet (Isemri_Listesi_Parca_Iscilik_Yol, açık servisler için Açık İş Emri Listesi): her kalem ayrı satırdır, kapalı
servislerde kalemi olmayan servis de bir satırdır. Açık rapor stok kodu ve satış tipi içermez.
Yeniden çalıştırılabilir: yeni rapor verilince eksikler eklenir, Fieldco'da değişen kalemler güncellenir.
"""
import re
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

from openpyxl import load_workbook
from sqlalchemy import select

from ..models import AuditLog, User
from ..models_servis import COST_KINDS, FIELDCO_AMOUNT, ServiceHistory, ServiceLine, ServiceOrder
from ..security import audit
from ..utils import UserError, clean, name_key, rec_no
from .servis_aktarim import Run, _date, _utc

MARK = "Fieldco: "  # aktarılan kalemin notu bununla başlar, devamı Fieldco'daki satış tipidir
KIND = {0: "PARCA", 1: "ISCILIK", 3: "YOL", 6: "DIGER"}  # rapordaki "İşlem T."
# Fieldco iki kalemde para birimi yerine 1 yazmış; aynı türdeki bütün diğer kalemler USD
CURRENCY = {"USD": "USD", "TL": "TRY", "EUR": "EUR", "EURO": "EUR", "1": "USD"}
UNKNOWN = "Belirtilmemiş"  # raporda satış tipi yoksa
HISTORY_HEAD = {"Ref No.", "Müşteri Ünvanı", "Servis Baş. Tar.", "İşçilik Tutar"}
COST_HEAD = ["Ref No", "Müşteri Ünvanı", "Açıklama", "Kullanılan Model", "Miktar", "Birim Fiyat", "Tutar", "Döviz T.", "İşlem T.", "Satış Tipi"]
OPEN_HEAD = ["Ref NO", "Servis Durumu", "Açıklama", "Miktar", "Birim Fiyat", "Tutar", "Döviz T.", "Tutar TL"]


class Report(NamedTuple):
    kind: str  # "gecmis" / "maliyet"
    items: dict  # servis no → [kayıt]
    empty: int = 0  # alınmayan boş kalem
    repeated: int = 0  # alınmayan tekrar kalem
    states: dict = {}  # servis no → (durum, bitiş veya None)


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
    def get(k):
        return _text(row[col[k]]) if k in col else ""
    text, qty, price, amount = _text(row[col["Açıklama"]]), *(_num(row[col[k]], line) for k in ("Miktar", "Birim Fiyat", "Tutar"))
    kind, currency = KIND.get(int(_num(row[col["İşlem T."]], line))), CURRENCY.get(_text(row[col["Döviz T."]]))
    if kind is None or currency is None:
        raise UserError(f"{line}. satırda işlem türü veya para birimi tanınmadı: {row[col['İşlem T.']]}, {row[col['Döviz T.']]}")
    sale = get("Satış Tipi")
    full = qty * price
    amount = amount.quantize(Decimal("0.01"))
    if amount > full + Decimal("0.02") or min(qty, price, amount) < 0:
        raise UserError(f"{line}. satırda tutar, miktar x birim fiyattan büyük veya eksi: {text}")
    discount = ((full - amount) * 100 / full).quantize(Decimal("0.0001")) if full and full - amount > Decimal("0.02") else Decimal(0)
    return dict(kind=kind, text=clean(text, 2000), stock_code=clean(get("Kullanılan Model"), 100), qty=qty.quantize(Decimal("0.001")),
                price=price.quantize(Decimal("0.0001")), discount=discount, amount=amount, currency=currency,
                charge="Ücretli" if sale == "Ücretli" else "Garanti" if sale else UNKNOWN, note=(MARK + sale).strip())


def read_report(path):
    rows = list(load_workbook(path, data_only=True).worksheets[0].iter_rows(values_only=True))
    for i, r in enumerate(rows[:15]):
        head = [_text(c) for c in r]
        col = {h: j for j, h in reversed(list(enumerate(head))) if h}
        if HISTORY_HEAD <= set(col):
            return Report("gecmis", _history(rows, i + 1), states=_states(rows, i + 1, col["Ref No."], col.get("Servis Durumu"), None))
        if set(COST_HEAD) <= set(col):
            items, empty, repeated = _costs(rows, i + 1, col)
            return Report("maliyet", items, empty, repeated, _states(rows, i + 1, col["Ref No"], col.get("Servis Durumu"), col.get("Servis Bit. Tar.")))
        if set(OPEN_HEAD) <= set(col):  # işlem türü sütununun başlığı boş; Tutar TL'den iki sonra
            items, empty, repeated = _costs(rows, i + 1, col | {"Ref No": col["Ref NO"], "İşlem T.": col["Tutar TL"] + 2})
            return Report("maliyet", items, empty, repeated, _states(rows, i + 1, col["Ref NO"], col["Servis Durumu"], None))
    raise UserError(f"Rapor tanınmadı: {path}")


def _states(rows, start, no_col, status_col, end_col):
    out = {}
    for r in rows[start:] if status_col is not None else []:
        if _no(r[no_col]) and _text(r[status_col]):
            end = r[end_col] if end_col is not None else None
            out[_no(r[no_col])] = (clean(_text(r[status_col]), 200), _utc(_date(end, "Servis bitiş tarihi")) if _text(end) else None)
    return out


def _history(rows, start):
    out, no, col = {}, None, None
    for line, r in enumerate(rows[start:], start + 1):
        a = _text(r[0])
        if _no(a):
            no, col = _no(a), None
            out.setdefault(no, [])
        elif a == "Tarih":  # alt başlık; kullanıcı sütunu açık ve kapalı raporda farklı yerdedir
            head = [_text(c) for c in r]
            if "Durum" not in head or "Kullanıcı" not in head:
                raise UserError(f"{line}. satırda Durum veya Kullanıcı başlığı yok.")
            col = head.index("Durum"), head.index("Kullanıcı")
        elif re.match(r"\d{4}-\d\d-\d\d ", a) and no and col and _text(r[col[0]]):
            out[no].append((_utc(datetime.fromisoformat(a[:19])), clean(_text(r[col[0]]), 200), clean(_text(r[col[1]]), 200)))
        elif a and not a.startswith("TOPLAM"):
            raise UserError(f"{line}. satır tanınmadı: {a}")
    return out


def _costs(rows, start, col):
    out, empty, repeated = {}, 0, 0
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
    if "Satış Tipi" in col:  # kapalı raporda satış tipi boş kalem, satış tipi dolu bir kalemin ikinci kez yazılmış halidir
        for no, items in out.items():
            typed = {_key(x)[:-1] for x in items if x["charge"] != UNKNOWN}
            keep = [x for x in items if x["charge"] != UNKNOWN or _key(x)[:-1] not in typed]
            repeated += len(items) - len(keep)
            out[no] = keep
    return out, empty, repeated


def _key(x):
    g = x.get if isinstance(x, dict) else lambda k: getattr(x, k)
    return (g("kind"), g("text"), g("stock_code"), *(Decimal(g(k) or 0) for k in ("qty", "price", "amount")), g("currency"), g("note"))


def _add_history(db, o, items, user_id, result, notes):
    have = {tuple(r) for r in db.execute(select(ServiceHistory.at, ServiceHistory.status, ServiceHistory.user_name).where(ServiceHistory.order_id == o.id))}
    new = [x for x in dict.fromkeys(items) if x not in have]
    db.add_all(ServiceHistory(order_id=o.id, at=at, status=status, user_name=user) for at, status, user in new)
    result["zaten var"] += len(items) - len(new)
    result["eklenen durum geçmişi"] += len(new)
    return {"durum_gecmisi": len(new)} if new else None


def _add_costs(db, o, items, user_id, result, notes):
    lines = db.execute(select(ServiceLine).where(ServiceLine.order_id == o.id, ServiceLine.kind.in_(COST_KINDS))).scalars().all()
    lump = [x for x in lines if x.is_active and x.text == FIELDCO_AMOUNT]
    ours = [x for x in lines if x.note.startswith(MARK.strip())]
    if any(x.is_active and x not in lump and x not in ours for x in lines):  # aynı masraf iki kez sayılmasın
        if items:
            result["elle kalem girilmiş, atlanan servis"] += 1
        return None
    # Fieldco'nun servis listesi yalnızca ücretli kalemleri toplar
    paid = sum(x["amount"] for x in items if x["charge"] != "Garanti")
    if lump and items and any(x["charge"] == UNKNOWN for x in items):
        if paid != lump[0].amount or any(x["currency"] != lump[0].currency for x in items):
            notes.append(f"{o.ext_no}: satış tipi bilinmeyen kalemlerin toplamı {paid}, listede {lump[0].amount} {lump[0].currency}; alınmadı")
            result["satış tipi belirsiz, atlanan servis"] += 1
            return None
        items = [x | {"charge": "Ücretli"} if x["charge"] == UNKNOWN and x["amount"] else x for x in items]  # toplam listedeki ücretli tutara eşit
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
        now = {(x["currency"], x["charge"]) for x in items if x["amount"]}
        if paid != lump[0].amount or any(c != lump[0].currency for c, charge in now if charge == "Ücretli"):
            result["ücretli toplamı servis listesindekinden farklı servis"] += 1
            totals = Counter()
            for x in items:
                totals[x["currency"]] += x["amount"] if x["charge"] == "Ücretli" else 0
            notes.append(f"{o.ext_no}: listede {lump[0].amount} {lump[0].currency}, kalemlerde " + " + ".join(f"{v} {c}" for c, v in totals.items()))
        for x in lump:
            x.is_active = False
        result["yerine kalemleri gelen toplam tutar"] += len(lump)
    result["eklenen maliyet kalemi"] += added
    result["Fieldco'da değişmiş, kaldırılan kalem"] += removed
    return {k: n for k, n in (("maliyet_kalemi", added), ("kaldirilan", removed)) if n} or None


def _set_state(db, o, state, user_id, result, notes):
    """Aktarımdan sonra Fieldco'da durumu değişmiş veya kapanmış servisi günceller; sitede işlem görmüş kayda dokunmaz."""
    status, end = state
    if name_key(o.status.name) == name_key(status) and bool(o.closed_at) == bool(end):
        result["durumu aynı"] += 1
        return None
    change = f"{o.ext_no}: {o.status.name}{' (kapalı)' if o.closed_at else ''} → {status}{' (kapalı)' if end else ''}"
    if o.closed_at or db.execute(select(AuditLog.id).where(AuditLog.entity_type == "srv_order", AuditLog.entity_id == o.id,
                                                           AuditLog.action_type.not_in(["SERVIS_AKTARIM", "SERVIS_DOSYA"])).limit(1)).first():
        result["durumu farklı, dokunulmayan servis"] += 1
        notes.append(f"{change}, sitede {'kapalı' if o.closed_at else 'işlem görmüş'}, dokunulmadı")
        return None
    o.status_id = Run(db, db.get(User, user_id)).definition("servis_durumu", status, "Servis durumu")
    if end:
        o.closed_at, o.closed_by = max(end, o.created_at), user_id
    result["kapatılan servis" if end else "durumu güncellenen servis"] += 1
    notes.append(change)
    return {"durum": status, "bitis": end}


def transfer(session, user_id, kind, report, save=False):
    """(sayılar, iş emri bulunamayan servis no'ları, notlar). kind "durum" ise report, Report.states'tir.

    save=False: aynı işlem yapılır ama geri alınır.
    """
    apply = {"gecmis": _add_history, "maliyet": _add_costs, "durum": _set_state}[kind]
    result, missing, notes = Counter(), [], []
    with session() as db:
        user = db.get(User, user_id)
        orders = {o.ext_no: o for o in db.execute(select(ServiceOrder).where(ServiceOrder.ext_no != "")).scalars()}
        for no, items in report.items():
            o = orders.get(no)
            if o is None:
                missing.append(no)
                continue
            result["eşleşen servis"] += 1
            after = apply(db, o, items, user_id, result, notes)
            if after:
                audit(db, user, "SERVIS_AKTARIM", "srv_order", o.id, rec_no("SRV", o.id), None, after, note="Fieldco raporundan aktarıldı")
        if save:
            db.commit()
        else:
            db.rollback()
    return +result, missing, notes
