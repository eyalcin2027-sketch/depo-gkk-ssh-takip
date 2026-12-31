"""Servis Grafikleri raporları (pivot tablolar, haftalık eğilim, arıza analizi).

Rapordaki sayı ile sayıya tıklanınca açılan Servis Listesi aynı süzmeden (Data.pick) geçer; bu yüzden kayıt sayıları hep aynıdır.
Süzme alanları (DIMS) listede "r_<alan>" adıyla adres satırında taşınır; bir alanda birden çok değer "|" ile ayrılır.
"""
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from functools import cached_property
from urllib.parse import urlencode

from sqlalchemy import select

from ..models import Customer, User
from ..models_servis import COST_KINDS, Machine, OrderStaff, ServiceDef, ServiceLine, ServiceOrder, ServiceRegion
from ..utils import D, fold, name_key, get_setting, to_local, today_local
from .ariza_turu import EMPTY, OTHER, Classifier
from .servis_aktarim import STAFF_NOTE, split_names

NONE, SEP = "yok", "|"
MONTHS = "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split()
AGES = [("0", 0, 7, "0-7 gün"), ("8", 8, 30, "8-30 gün"), ("31", 31, 60, "31-60 gün"), ("61", 61, 90, "61-90 gün"), ("91", 91, 10 ** 6, "90 günden uzun")]
DIMS = {"statu": "Açık / kapalı", "ac_yil": "Açılış yılı", "ac_ay": "Açılış ayı", "ac_hafta": "Açılış haftası", "bt_yil": "Bitiş yılı", "bt_ay": "Bitiş ayı",
        "bt_hafta": "Bitiş haftası", "merkez": "Servis merkezi", "kisi": "Personel", "ekip": "Personel", "durum": "Servis durumu", "tur": "Servis türü",
        "musteri": "Müşteri", "model": "Ürün modeli", "kategori": "Ürün kategorisi", "seri": "Seri no", "sure": "Açık kalma süresi",
        "sikayet": "Bildirilen arıza", "neden": "Tespit edilen arıza", "haric": "Kapsam", "tekrar": "Kapsam"}
EXCLUDE = {"iptal": "İptal edilen işler hariç", "montaj": "Montaj ve keşif hariç"}
REPEAT = "Birden çok kez arızalanan ürünler"


def week_key(d):
    y, w, _ = d.isocalendar()
    return f"{y}-{w:02}"


def week_start(key):
    return date.fromisocalendar(int(key[:4]), int(key[5:]), 1)


def week_label(key):
    a = week_start(key)
    b = a + timedelta(days=6)
    return f"{int(key[5:])}. hafta ({a:%d.%m} - {b:%d.%m.%Y})"


def fieldco_staff(note):
    """Fieldco'dan aktarılan ve henüz sitedeki bir kullanıcıya bağlanmamış işin notundaki personel adları."""
    line = next((x for x in (note or "").splitlines() if x.startswith(STAFF_NOTE)), "")
    return split_names(line[len(STAFF_NOTE):]) if line else []


class Row:
    """Bir iş emri. Alan adı → [(değer, görünen ad)] eşlemesi items() ile okunur."""

    def __init__(self, data, r, team, lines):
        self.data, self.r, self.team, self.lines = data, r, team, lines
        self.id = r.id
        self.opened = to_local(r.created_at).date()
        self.closed = to_local(r.closed_at).date() if r.closed_at else None
        self.money = defaultdict(Decimal)
        for x in lines:
            if x.kind in COST_KINDS and x.charge == "Ücretli" and x.amount is not None:
                self.money[x.currency] += D(x.amount)

    @cached_property
    def days(self):
        return max(0, ((self.closed or self.data.today) - self.opened).days)

    def _texts(self, *kinds):
        return [x.text for x in self.lines if x.kind in kinds]

    def _period(self, name, d):
        if d is None:
            return []
        if name == "yil":
            return [(str(d.year), str(d.year))]
        return [(str(d.month), MONTHS[d.month - 1])] if name == "ay" else [(week_key(d), week_label(week_key(d)))]

    @cached_property
    def _cache(self):
        return {}

    def items(self, dim):
        if dim not in self._cache:
            self._cache[dim] = self._items(dim)
        return self._cache[dim]

    def _items(self, dim):
        r = self.r
        if dim[:3] in ("ac_", "bt_"):
            return self._period(dim[3:], self.opened if dim[0] == "a" else self.closed)
        if dim == "statu":
            return [("kapali", "Kapalı")] if self.closed else [("acik", "Açık")]
        if dim == "kisi":
            return list(self.team.items()) or [(NONE, "Atanmamış")]
        if dim == "ekip":  # birlikte yapılan iş ayrı satırdır; böylece satırların toplamı iş emri sayısına eşittir
            return [("+".join(sorted(self.team)), " + ".join(sorted(self.team.values(), key=fold)))] if self.team else [(NONE, "Atanmamış")]
        if dim == "model":
            text = " ".join(r.model.replace(SEP, " ").split())
            return [(fold(text).replace(" ", ""), text)]
        if dim == "sure":
            return [(k, t) for k, a, b, t in AGES if a <= self.days <= b]
        if dim == "sikayet":
            return [(x.replace(SEP, "/"), x) for x in self.data.classifier.reported(self._texts("BILDIRILEN"), r.complaint)]
        if dim == "neden":
            return [(x.replace(SEP, "/"), x) for x in self.data.classifier.found(self._texts("TESPIT"), r.complaint, r.done_text, *self._texts("PARCA"))]
        if dim == "haric":
            kind = fold(r.type)
            return [(k, EXCLUDE[k]) for k, out in (("iptal", fold(r.status).startswith("iptal")), ("montaj", "montaj" in kind or "kesif" in kind)) if not out]
        value, text = {"merkez": (r.region_id, r.region), "durum": (r.status_id, r.status), "tur": (r.type_id, r.type), "musteri": (r.customer_id, r.customer),
                       "kategori": (r.device_id, r.device), "seri": (r.machine_id, r.serial_no)}[dim]
        return [(str(value), text)] if value else [(NONE, "Belirtilmemiş")]


class Data:
    """Bütün iş emirleri, süzme ve gruplama için hazır halde."""

    def __init__(self, db):
        self.today = today_local()
        self.classifier = Classifier(get_setting(db, "ariza_turu_kelimeleri"))
        self.names = dict(db.execute(select(User.id, User.full_name)).all())
        # Fieldco'daki ad sitedekinden Türkçe harfle ayrılabilir (SÜTCÜ / Sütçü); harf farkı yalnızca tek bir kullanıcıya uyuyorsa yok sayılır
        by_name = {name_key(n): i for i, n in self.names.items()}
        alike = Counter(fold(k) for k in by_name)
        by_fold = {fold(k): i for k, i in by_name.items() if alike[fold(k)] == 1}
        helpers, lines = defaultdict(list), defaultdict(list)
        for oid, uid in db.execute(select(OrderStaff.order_id, OrderStaff.user_id).order_by(OrderStaff.id)):
            helpers[oid].append(uid)
        for x in db.execute(select(ServiceLine.order_id, ServiceLine.kind, ServiceLine.text, ServiceLine.amount, ServiceLine.currency, ServiceLine.charge)
                            .where(ServiceLine.is_active.is_(True))):
            lines[x.order_id].append(x)
        defs = dict(db.execute(select(ServiceDef.id, ServiceDef.name)).all())
        regions = dict(db.execute(select(ServiceRegion.id, ServiceRegion.name)).all())
        stmt = (select(ServiceOrder.id, ServiceOrder.created_at, ServiceOrder.closed_at, ServiceOrder.status_id, ServiceOrder.type_id, ServiceOrder.region_id,
                       ServiceOrder.staff_id, ServiceOrder.complaint, ServiceOrder.done_text, ServiceOrder.note, ServiceOrder.customer_id, Customer.name.label("customer"),
                       ServiceOrder.machine_id, Machine.serial_no, Machine.model, Machine.device_id)
                .join(Machine, ServiceOrder.machine_id == Machine.id).join(Customer, ServiceOrder.customer_id == Customer.id))
        self.rows = []
        for r in db.execute(stmt.order_by(ServiceOrder.id)):
            team = {str(i): self.names[i] for i in ([r.staff_id] if r.staff_id else []) + helpers[r.id]}
            if not team:
                for name in fieldco_staff(r.note):
                    uid = by_name.get(name_key(name)) or by_fold.get(fold(name_key(name)))
                    team[str(uid) if uid else fold(name).replace("+", " ")] = self.names[uid] if uid else name
            self.rows.append(Row(self, _Named(r, status=defs.get(r.status_id, ""), type=defs.get(r.type_id, ""), region=regions.get(r.region_id, ""),
                                              device=defs.get(r.device_id, "")), team, lines[r.id]))

    def pick(self, sel, rows=None):
        """sel: {alan: [değer]}. Alanlar "ve", bir alanın değerleri "veya" ile birleşir; "haric" değerlerinin hepsi aranır."""
        rows = self.rows if rows is None else rows
        for dim, want in sel.items():
            if want and dim != "tekrar":
                want, test = set(want), all if dim == "haric" else any
                rows = [r for r in rows if test(v in {k for k, _ in r.items(dim)} for v in want)]
        if sel.get("tekrar"):  # diğer süzmelerden sonra kalan kayıtlarda aynı ürün en az iki kez geçmeli
            n = Counter(r.r.machine_id for r in rows)
            rows = [r for r in rows if n[r.r.machine_id] > 1]
        return rows

    def options(self, dim, rows=None):
        return dict(x for r in (self.rows if rows is None else rows) for x in r.items(dim))


class _Named:
    """Sorgu satırı + ek adlar."""

    def __init__(self, row, **extra):
        self.__dict__.update(row._mapping, **extra)


def read(params, prefix=""):
    """Adres satırındaki süzme: {alan: [değer]}"""
    out = {}
    for dim in DIMS:
        vals = [v for raw in params.getlist(prefix + dim) for v in raw.split(SEP) if v]
        if vals:
            out[dim] = list(dict.fromkeys(vals))
    return out


def list_filter(db, params):
    """Servis Listesi için: (iş emri no'ları veya None, filtre etiketleri)."""
    sel = read(params, "r_")
    if not sel:
        return None, []
    data = Data(db)
    pinned = []
    for dim, vals in sel.items():
        names = {"haric": EXCLUDE, "tekrar": {"1": REPEAT}}.get(dim) or data.options(dim)
        shown = [names.get(v, v) for v in vals]
        pinned.append((f"r_{dim}", SEP.join(vals), DIMS[dim], ", ".join(shown[:3]) + (f" ve {len(shown) - 3} değer daha" if len(shown) > 3 else "")))
    return [r.id for r in data.pick(sel)], pinned


# ------------------------------------------------------------------ rapor parçaları
class Report:
    """Seçilen filtreyle bir sekmenin tablo ve grafik verisi. Her öğe {label, n, usd, other, url} sözlüğüdür."""

    def __init__(self, data, sel, link):
        self.data, self.sel, self.link = data, sel, link
        self.rows = data.pick(sel)

    def url(self, **more):
        if not self.link:
            return None
        sel = {**self.sel, **{k: [v] for k, v in more.items()}}
        view = {"acik": "acik", "kapali": "kapali"}.get("".join(sel.get("statu", [])), "tumu")
        return "/ssh/servis?" + urlencode({"gorunum": view, **{f"r_{k}": SEP.join(v) for k, v in sel.items() if v}})

    def item(self, label, rows, **more):
        money = defaultdict(Decimal)
        for r in rows:
            for c, v in r.money.items():
                money[c] += v
        return {"label": label, "n": len(rows), "usd": money.pop("USD", Decimal(0)), "other": {c: v for c, v in money.items() if v}, "url": self.url(**more)}

    def group(self, dim, rows=None, sort=True, **fixed):
        """Alanın değerlerine göre gruplar, çoktan aza. Sınıflandırılamayan/boş gruplar en sonda ve "dim" işaretlidir."""
        groups, names = defaultdict(list), defaultdict(Counter)
        for r in self.rows if rows is None else rows:
            for v, text in r.items(dim):
                groups[v].append(r)
                names[v][text] += 1  # aynı model farklı yazılmışsa en sık yazılan ad görünür
        names = {v: c.most_common(1)[0][0] for v, c in names.items()}
        out = [{**self.item(names[v], g, **fixed, **{dim: v}), "value": v, "rows": g, "rest": names[v] in (EMPTY, OTHER)} for v, g in groups.items()]
        return sorted(out, key=lambda x: (x["rest"], -x["n"], -x["usd"], fold(x["label"]))) if sort else out

    def pivot(self, dim, child):
        out = self.group(dim)
        for x in out:
            x["children"] = self.group(child, x["rows"], **{dim: x["value"]})
        return out

    def ages(self):
        have = {x["value"]: x for x in self.group("sure")}
        return [have.get(k) or {"label": t, "n": 0, "usd": Decimal(0), "other": {}, "url": None} for k, _, _, t in AGES]

    def weeks(self, dim, limit=53):
        """Kayıt olmayan haftalar da 0 olarak yer alır; en çok son `limit` hafta. (haftalar, gösterilmeyen hafta var mı)"""
        have = {x["value"]: x for x in self.group(dim, sort=False)}
        if not have:
            return [], False
        out, day = [], week_start(min(have))
        while day <= week_start(max(have)):
            k = week_key(day)
            x = have.get(k) or {"label": week_label(k), "n": 0, "usd": Decimal(0), "other": {}, "url": None, "rows": [], "value": k}
            x["short"] = str(int(k[5:]))
            x["children"] = self.group("musteri", x["rows"], **{dim: k})
            out.append(x)
            day += timedelta(days=7)
        return out[-limit:], len(out) > limit

    def matrix(self, dim, other, top=10, cols=7):
        """Satır: dim'in en kalabalık değerleri, sütun: other'ın en kalabalık (adı belli) değerleri."""
        heads = [x for x in self.group(other) if not x["rest"]][:cols]
        lines = []
        for x in [g for g in self.group(dim) if not g["rest"]][:top]:
            cells = {c["value"]: c for c in self.group(other, x["rows"], **{dim: x["value"]})}
            lines.append((x, [cells.get(h["value"]) for h in heads]))
        return {"heads": heads, "lines": lines, "max": max((c["n"] for _, cs in lines for c in cs if c), default=1)}
