"""Şablon motoru, listeler (arama/sıralama/sayfalama) ve ortak yardımcılar."""
from pathlib import Path
from urllib.parse import urlencode

from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select

from . import config
from .permissions import ACTIONS
from .utils import fmt_date, fmt_dt, fmt_money, fmt_num, rec_no

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
env = templates.env
env.filters["num"] = fmt_num
env.filters["money"] = fmt_money
env.filters["d"] = fmt_date
env.filters["dt"] = fmt_dt
env.globals["rec_no"] = rec_no
env.globals["ACTIONS"] = ACTIONS

# Durum -> (yazı, renk)
STATUS = {
    "insp": {"BEKLIYOR": ("Kontrol bekliyor", "yellow"), "KABUL": ("Kabul", "green"),
             "KISMI": ("Kısmi kabul", "blue"), "RET": ("Ret", "red")},
    "line": {"ACIK": ("Açık", "yellow"), "GECIKMIS": ("Gecikmiş", "red"),
             "TESLIM_TAMAM": ("Teslim tamamlandı", "green"), "KAPATILDI": ("Kapatıldı", "gray")},
    "stock": {False: ("Stoğa alınmayı bekliyor", "yellow"), True: ("Stoğa alındı", "green")},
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


def render(ctx, name, status_code=200, **kw):
    req = ctx.request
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


def date_range(request, stmt, col):
    """?bas=YYYY-MM-DD&bit=YYYY-MM-DD filtresi (tarih sütununa göre)."""
    from .utils import parse_date, UserError
    q = request.query_params
    try:
        if q.get("bas"):
            stmt = stmt.where(col >= parse_date(q.get("bas")))
        if q.get("bit"):
            stmt = stmt.where(col <= parse_date(q.get("bit")))
    except UserError:
        pass
    return stmt


env.globals["link"] = link
env.filters["zip"] = lambda a, b: zip(a, b)
