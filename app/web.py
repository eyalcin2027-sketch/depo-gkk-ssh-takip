"""Şablon motoru, listeler (arama/sıralama/sayfalama) ve ortak yardımcılar."""
import re
from pathlib import Path
from urllib.parse import urlencode

from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select

from . import config
from .db import text_has
from .files import open_path
from .permissions import ACTIONS
from .utils import ILLER, Names, fold, fmt_date, fmt_dt, fmt_money, fmt_num, rec_no

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
env = templates.env
env.filters["num"] = fmt_num
env.filters["money"] = fmt_money
env.filters["d"] = fmt_date
env.filters["dt"] = fmt_dt
env.globals["rec_no"] = rec_no
env.globals["open_path"] = open_path
env.globals["ILLER"] = ILLER
env.globals["ACTIONS"] = ACTIONS
env.globals["MIN_PASSWORD"] = config.MIN_PASSWORD


def _photos(ctx, entity_type, entity_id, purpose="urun_foto"):
    from .files import photos_of
    if not entity_id:
        return []
    return photos_of(ctx.db, entity_type, entity_id, purpose)


def _setting(ctx, key):
    from .utils import get_setting
    return get_setting(ctx.db, key)


env.globals["photos"] = _photos
env.globals["setting"] = _setting

# Durum -> (yazı, renk)
STATUS = {
    "insp": {"BEKLIYOR": ("Kontrol bekliyor", "yellow"), "KABUL": ("Kabul", "green"),
             "KISMI": ("Kısmi kabul", "blue"), "RET": ("Ret", "red")},
    "line": {"ACIK": ("Açık", "yellow"), "GECIKMIS": ("Gecikmiş", "red"),
             "TESLIM_TAMAM": ("Teslim tamamlandı", "green"), "KAPATILDI": ("Kapatıldı", "gray")},
    "stock": {False: ("Stoğa alınmayı bekliyor", "yellow"), True: ("Stoğa alındı", "green")},
    "istek": {"BEKLIYOR": ("Onay bekliyor", "yellow"), "ONAYLANDI": ("Onaylandı, gönderilecek", "blue"),
              "KISMI": ("Kısmen gönderildi", "blue"), "GONDERILDI": ("Gönderildi", "green"), "RET": ("Reddedildi", "red"),
              "IPTAL": ("İptal edildi", "gray"), "KAPATILDI": ("Kalanı gönderilmeden kapatıldı", "gray")},
    "ssh": {"FABRIKADA": ("Fabrikada", "yellow"), "PERSONELDE": ("SSH personelinde", "blue"),
            "GONDERILDI": ("Gönderildi", "gray")},
    "upload": {"INCELEMEDE": ("Karar bekliyor", "yellow"), "HATALI": ("Hatalı – uygulanmadı", "red"),
               "IPTAL": ("İptal edildi", "gray"), "TAMAMLANDI": ("Tamamlandı", "green")},
    "zip": {"INCELEMEDE": ("Eşleştirme bekliyor", "yellow"), "ONAYLANDI": ("Onaylandı", "green"),
            "IPTAL": ("İptal edildi", "gray")},
    "active": {True: ("Aktif", "green"), False: ("Pasif", "gray")},
    "hazard": {True: ("Tehlikeli", "red"), False: ("Tehlikesiz", "gray")},
}


def badge(kind, value):
    text, color = STATUS[kind].get(value, (str(value), "gray"))
    return {"badge": text, "color": color}


env.globals["badge"] = badge



def link(text, url):
    return {"text": text, "url": url}


def flash(request, msg, kind="success"):
    request.session.setdefault("flash", []).append([kind, msg])


def _plain(v):
    """Tablo hücresini Excel için düz değere çevirir."""
    if isinstance(v, dict):
        if "badge" in v:
            return v["badge"]
        if "post" in v:
            return None
        if "many" in v:
            return " ".join(str(_plain(x) or "") for x in v["many"]).strip()
        if "lines" in v:
            return "\n".join(str(x) for x in v["lines"])
        return v.get("text")
    if v is None or v == "":
        return None
    if hasattr(v, "__html__"):
        import html as _html
        import re as _re
        return _html.unescape(_re.sub(r"<[^>]+>", " ", str(v))).strip()
    return v


_TR_NUM = __import__("re").compile(r"-?\d{1,3}(?:\.\d{3})*(?:,\d+)?|-?\d+(?:,\d+)?")


def _num(v):
    if isinstance(v, str) and _TR_NUM.fullmatch(v.strip()) and not (len(v.strip()) > 1 and v.strip()[0] == "0" and v.strip()[1].isdigit()):
        try:
            return float(v.strip().replace(".", "").replace(",", "."))
        except ValueError:
            return v
    return v


def list_xlsx(ctx, title, cols, rows):
    from datetime import datetime, timezone
    from .security import Forbidden
    from .xlsx import xlsx_response
    if not ctx.can_export():
        raise Forbidden("Bu listeyi Excel'e aktarma yetkiniz bulunmuyor (Rapor / Excel indirme).")
    raw = [(r["cells"] if isinstance(r, dict) else r) for r in rows]
    data = [[_plain(c) for c in cells] for cells in raw]

    def skip(i):  # başlıksız (Ayrıntı bağlantısı) ve yalnızca buton içeren sütunlar Excel'e alınmaz
        if (cols[i]["label"] or "").strip() in ("", "İşlem", "İşlemler"):
            return True
        return all((isinstance(c[i], dict) and "post" in c[i]) or c[i] in (None, "") for c in raw) and \
            any(isinstance(c[i], dict) and "post" in c[i] for c in raw)
    keep = [i for i in range(len(cols)) if not skip(i)] or list(range(len(cols)))
    heads = [cols[i]["label"] for i in keep]
    out = [[_num(row[i]) if cols[i].get("num") else row[i] for i in keep] for row in data]
    q = ctx.request.query_params
    lst_filter = ColumnFilter(ctx.request)
    flt = ", ".join([f"{k}={v}" for k, v in q.items() if k not in ("excel", "sayfa", "adet") and v and not COL_PARAM.fullmatch(k)]
                    + [f"{label}: {text}" for label, text, _ in lst_filter.chips(cols)])
    sub = (f"Oluşturan: {ctx.user.full_name} · {fmt_dt(datetime.now(timezone.utc))} · {len(out)} kayıt"
           + (f" · Filtre: {flt}" if flt else ""))
    ctx.audit("LISTE_EXCEL_INDIRME", "liste", None, title, after={"sayfa": ctx.request.url.path, "kayit": len(out),
                                                                 "filtre": flt})
    ctx.db.commit()
    return xlsx_response(title, heads, out, None, sub, f"{title}.xlsx")


def render(ctx, name, status_code=200, **kw):
    req = ctx.request
    lst, cols = kw.get("lst"), kw.get("cols")
    if lst is not None and cols is not None and kw.get("rows") is not None and lst.loaded_all:
        if lst.values_of is not None:  # sütun filtresi penceresi: o sütundaki farklı değerler
            ctx.db.rollback()
            return JSONResponse(lst.columns.values(kw["rows"], lst.values_of))
        kw["rows"] = lst.paginate(lst.columns.apply(kw["rows"]))
    if req.query_params.get("excel") == "1" and kw.get("cols") is not None and kw.get("rows") is not None \
            and kw.get("lst") is not None:
        return list_xlsx(ctx, kw.get("title") or "Liste", kw["cols"], kw["rows"])
    flashes = req.session.pop("flash", []) if "session" in req.scope else []
    data = dict(request=req, ctx=ctx, user=ctx.user, menu=ctx.perms.menu() if ctx.user else [],
                csrf=ctx.csrf if ctx.user else "", demo=config.DEMO_MODE, flashes=flashes,
                current_path=req.url.path, **kw)
    ctx.db.rollback()
    return templates.TemplateResponse(req, name, data, status_code=status_code)


def redirect(url, request=None, msg=None, kind="success"):
    if request is not None and msg:
        flash(request, msg, kind)
    return RedirectResponse(url, status_code=303)


EXPORT_LIMIT = 100000
PAGE_SIZES = (15, 25, 50, 75, 100)
COL_PARAM = re.compile(r"[sa]\d{1,2}")  # s3=değer (listeden seçilen, birden çok olabilir), a3=metin (içinde geçen)
_DATE_TIME = re.compile(r"(\d{2}\.\d{2}\.\d{4}) \d{2}:\d{2}")


def url_with(request, drop=(), **changes):
    """Şu anki adres; drop'taki ve değiştirilen parametreler çıkarılıp yenileri eklenir (aynı adlı birden çok parametre korunur)."""
    items = [(k, v) for k, v in request.query_params.multi_items() if k not in changes and k not in drop]
    return f"{request.url.path}?{urlencode(items + [(k, v) for k, v in changes.items() if v is not None])}"


def _cells(row):
    return row["cells"] if isinstance(row, dict) else row


def cell_text(v):
    """Hücrenin ekranda görünen yazısı."""
    v = _plain(v)
    s = "" if v is None else " ".join(str(v).split())
    return "" if s == "—" else s


def cell_value(v):
    """Filtre listesindeki değer: tarih-saatte yalnızca gün, uzun metinde ilk 120 karakter."""
    s = cell_text(v)
    m = _DATE_TIME.fullmatch(s)
    return m.group(1) if m else s if len(s) <= 120 else s[:120] + "…"


def cell_values(v):
    """Hücrenin filtrede seçilebilen değerleri; birden çok kişi olan hücrede her kişi ayrı değerdir."""
    return (list(v.people) or [""]) if isinstance(v, Names) else [cell_value(v)]


def _value_order(s):
    if not s:
        return (0, 0, "")
    d = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", s)
    if d:  # yeni tarih önce
        return (1, -int(d.group(3) + d.group(2) + d.group(1)), "")
    n = _num(s)
    return (2, n, "") if isinstance(n, float) else (3, 0, fold(s))


class ColumnFilter:
    """Sütun başlığındaki filtreler. Ekranda görünen yazıya göre çalışır; böylece her listede ve her sütunda aynıdır."""

    def __init__(self, request):
        self.request, self.chosen, self.texts = request, {}, {}
        for k, v in request.query_params.multi_items():
            if COL_PARAM.fullmatch(k):
                if k[0] == "s":
                    self.chosen.setdefault(int(k[1:]), set()).add(v)
                elif v.strip():
                    self.texts[int(k[1:])] = v.strip()

    @property
    def active(self):
        return bool(self.chosen or self.texts)

    def apply(self, rows, skip=None):
        chosen = {i: v for i, v in self.chosen.items() if i != skip}
        texts = {i: fold(v) for i, v in self.texts.items() if i != skip}
        if not chosen and not texts:
            return rows

        def ok(row):
            c = _cells(row)
            return (all(i < len(c) and any(x in v for x in cell_values(c[i])) for i, v in chosen.items())
                    and all(i < len(c) and t in fold(cell_text(c[i])) for i, t in texts.items()))
        return [r for r in rows if ok(r)]

    def values(self, rows, i):
        """Sütundaki farklı değerler ve adetleri (diğer sütunların filtreleri uygulanmış haliyle)."""
        n = {}
        for r in self.apply(rows, skip=i):
            c = _cells(r)
            if i < len(c):
                for v in cell_values(c[i]):
                    n[v] = n.get(v, 0) + 1
        out = sorted(n.items(), key=lambda x: _value_order(x[0]))
        return {"degerler": out[:3000], "eksik": len(out) > 3000}

    def chips(self, cols):
        """[(sütun adı, seçim, filtreyi kaldıran adres)]"""
        out = []
        for i in sorted(set(self.chosen) | set(self.texts)):
            if i < len(cols):
                vals = sorted(self.chosen.get(i, ()), key=_value_order)
                text = ", ".join(v or "(Boş)" for v in vals[:3]) + (f" ve {len(vals) - 3} değer daha" if len(vals) > 3 else "")
                if i in self.texts:
                    text = " · ".join(x for x in (text, f"“{self.texts[i]}” geçen") if x)
                out.append((cols[i]["label"], text, url_with(self.request, drop=(f"s{i}", f"a{i}", "sayfa"))))
        return out

    def params(self):
        return [(k, v) for k, v in self.request.query_params.multi_items() if COL_PARAM.fullmatch(k)]

    def clear_url(self):
        return url_with(self.request, drop=[k for k, _ in self.params()] + ["sayfa"])

    def is_on(self, i):
        return i in self.chosen or i in self.texts


class Pager:
    """Sayfa başına satır sayısı, sayfa numaraları ve sütun filtreleri. Tek başına, hazır satır listeleri (raporlar) için kullanılır."""
    loaded_all = True
    sizes = PAGE_SIZES

    def __init__(self, request):
        q = request.query_params
        self.request = request
        self.columns = ColumnFilter(request)
        self.values_of = int(q["degerler"]) if (q.get("degerler") or "").isdecimal() else None
        self.export = q.get("excel") == "1"
        size = q.get("adet") or ""
        if size.isdecimal() and int(size) in PAGE_SIZES:
            request.session["adet"] = int(size)  # seçim oturum boyunca bütün listelerde geçerlidir
        size = request.session.get("adet")
        self.page_size = size if size in PAGE_SIZES else config.PAGE_SIZE
        page = q.get("sayfa") or ""
        self.page = max(1, int(page)) if page.isdecimal() and len(page) < 9 else 1
        self.total, self.pages = 0, 1

    def set_total(self, n):
        self.total = n
        self.pages = max(1, (n + self.page_size - 1) // self.page_size)
        self.page = min(self.page, self.pages)

    def paginate(self, rows):
        self.set_total(len(rows))
        return rows if self.export else rows[(self.page - 1) * self.page_size: self.page * self.page_size]

    @property
    def first(self):
        return (self.page - 1) * self.page_size + 1 if self.total else 0

    @property
    def last(self):
        return min(self.total, self.page * self.page_size)

    def numbers(self):
        """Gösterilecek sayfa numaraları; atlanan yerlerde None."""
        show = sorted({1, self.pages} | {p for p in range(self.page - 2, self.page + 3) if 1 <= p <= self.pages})
        out = []
        for p in show:
            if out and p - out[-1] > 1:
                out.append(None)
            out.append(p)
        return out

    def params(self, *without):
        return [(k, v) for k, v in self.request.query_params.multi_items() if k not in without]

    def url(self, **changes):
        return url_with(self.request, **changes)


class Listing(Pager):
    """Liste sorgusu için arama, sıralama, sütun filtresi ve sayfalama."""

    def __init__(self, request, stmt, sort_map: dict, default_sort: str, search_cols=(), db=None):
        super().__init__(request)
        q = request.query_params
        self.search = (q.get("q") or "").strip()
        self.sort = q.get("sirala") or default_sort
        if self.sort.lstrip("-") not in sort_map:
            self.sort = default_sort
        if self.search and search_cols:
            for word in self.search.split():  # her kelime sütunlardan birinde geçmeli
                stmt = stmt.where(or_(*[text_has(c, word) for c in search_cols]))
        col = sort_map[self.sort.lstrip("-")]
        cols = col if isinstance(col, (list, tuple)) else [col]
        stmt = stmt.order_by(*[(c.desc() if self.sort.startswith("-") else c.asc()) for c in cols])
        # Excel'e aktarma ve sütun filtresi bütün kayıtlarla çalışır; sayfalama render() içinde, filtreden sonra yapılır
        self.loaded_all = self.export or self.columns.active or self.values_of is not None
        if self.loaded_all:
            stmt = stmt.limit(EXPORT_LIMIT)
        else:
            self.set_total(db.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar())
            stmt = stmt.limit(self.page_size).offset((self.page - 1) * self.page_size)
        res = db.execute(stmt)
        self.items = res.unique().scalars().all() if len(stmt.column_descriptions) == 1 else res.all()

    def sort_url(self, key):
        new = key if self.sort != key else f"-{key}"
        return self.url(sirala=new, sayfa=1)

    def sort_icon(self, key):
        if self.sort == key:
            return "▲"
        if self.sort == f"-{key}":
            return "▼"
        return ""


def html_page(title, body, code=200):
    return HTMLResponse(f"<!doctype html><meta charset=utf-8><title>{title}</title>{body}", status_code=code)


def C(label, sort=None, num=False):
    return {"label": label, "sort": sort, "num": num}


def R(cells, cls="", hit=None):
    """hit: arama sonucunun görünmeyen bir metinde geçtiği yer (search_hit)."""
    return {"cells": cells, "cls": cls, "hit": hit}


def search_hit(search, shown, hidden):
    """Aranan kelime listede hemen görünen alanlarda yoksa nerede geçtiği: {"where", "before", "match", "after"}; açıklama gerekmiyorsa None.

    shown: listede görünen kısa yazılar; hidden: [(alan adı, metin)] kısaltılan veya listede olmayan alanlar.
    """
    seen = [fold(x) for x in shown]
    for word in (search or "").split():
        w = fold(word)
        if not w or any(w in x for x in seen):
            continue
        for where, text in hidden:
            text = " ".join(str(text or "").split())
            folded = [fold(c) for c in text]
            at = "".join(folded).find(w)
            if at < 0:
                continue
            pos = [i for i, c in enumerate(folded) for _ in c]  # katlanmış yazıdaki yer -> asıl yazıdaki yer
            a, b = pos[at], pos[at + len(w) - 1] + 1
            return {"where": where, "before": ("…" if a > 15 else "") + text[max(0, a - 15):a], "match": text[a:b],
                    "after": text[b:b + 40] + ("…" if len(text) > b + 40 else "")}
    return None


def date_range(request, stmt, col, utc=False):
    """?bas=YYYY-MM-DD&bit=YYYY-MM-DD filtresi (tarih sütununa göre; utc=True: UTC kayıt zamanı sütunu)."""
    from .utils import local_day_bounds_utc, parse_date, UserError
    q = request.query_params
    try:
        if q.get("bas"):
            day = parse_date(q.get("bas"))
            stmt = stmt.where(col >= (local_day_bounds_utc(day)[0] if utc else day))
        if q.get("bit"):
            day = parse_date(q.get("bit"))
            stmt = stmt.where(col < local_day_bounds_utc(day)[1] if utc else col <= day)
    except UserError:
        pass
    return stmt


env.globals["link"] = link
env.filters["zip"] = lambda a, b: zip(a, b)
