"""Şablon motoru, listeler (arama/sıralama/sayfalama) ve ortak yardımcılar."""
from pathlib import Path
from urllib.parse import urlencode

from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select

from . import config
from .permissions import ACTIONS
from .utils import ILLER, fmt_date, fmt_dt, fmt_money, fmt_num, rec_no

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
env = templates.env
env.filters["num"] = fmt_num
env.filters["money"] = fmt_money
env.filters["d"] = fmt_date
env.filters["dt"] = fmt_dt
env.globals["rec_no"] = rec_no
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
    flt = ", ".join(f"{k}={v}" for k, v in q.items() if k not in ("excel", "sayfa") and v)
    sub = (f"Oluşturan: {ctx.user.full_name} · {fmt_dt(datetime.now(timezone.utc))} · {len(out)} kayıt"
           + (f" · Filtre: {flt}" if flt else ""))
    ctx.audit("LISTE_EXCEL_INDIRME", "liste", None, title, after={"sayfa": ctx.request.url.path, "kayit": len(out),
                                                                 "filtre": flt})
    ctx.db.commit()
    return xlsx_response(title, heads, out, None, sub, f"{title}.xlsx")


def render(ctx, name, status_code=200, **kw):
    req = ctx.request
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


class Listing:
    """Liste sorgusu için arama, sıralama ve sayfalama."""

    def __init__(self, request, stmt, sort_map: dict, default_sort: str, search_cols=(), page_size=None,
                 db=None):
        q = request.query_params
        self.request = request
        self.search = (q.get("q") or "").strip()
        self.sort = q.get("sirala") or default_sort
        if self.sort.lstrip("-") not in sort_map:
            self.sort = default_sort
        if self.search and search_cols:
            like = f"%{self.search}%"
            stmt = stmt.where(or_(*[c.ilike(like) for c in search_cols]))
        col = sort_map[self.sort.lstrip("-")]
        cols = col if isinstance(col, (list, tuple)) else [col]
        stmt = stmt.order_by(*[(c.desc() if self.sort.startswith("-") else c.asc()) for c in cols])
        self.page_size = page_size or config.PAGE_SIZE
        try:
            self.page = max(1, int(q.get("sayfa") or 1))
        except ValueError:
            self.page = 1
        self.export = q.get("excel") == "1"
        if self.export:  # Excel'e aktarma: filtreye uyan tüm kayıtlar, sayfalama yok
            self.page_size, self.page = EXPORT_LIMIT, 1
        self.total = db.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar()
        self.pages = max(1, (self.total + self.page_size - 1) // self.page_size)
        self.page = min(self.page, self.pages)
        self.items = db.execute(stmt.limit(self.page_size).offset((self.page - 1) * self.page_size)).unique().scalars().all() \
            if hasattr(stmt, "column_descriptions") and len(stmt.column_descriptions) == 1 \
            else db.execute(stmt.limit(self.page_size).offset((self.page - 1) * self.page_size)).all()

    def url(self, **changes):
        params = dict(self.request.query_params)
        params.update({k: v for k, v in changes.items() if v is not None})
        return f"{self.request.url.path}?{urlencode(params)}"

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


def R(cells, cls=""):
    return {"cells": cells, "cls": cls}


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
