"""Raporlar: ekranda önizleme ve Excel indirme."""
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException

from ..permissions import REPORTS
from ..security import Ctx, Forbidden, login_required
from ..services.reports import REPORT_FUNCS
from ..utils import UserError, fmt_date, fmt_dt, fmt_num, parse_date, to_local
from ..web import C, ColumnFilter, Pager, R, render
from ..xlsx import _cell_text, xlsx_response  # noqa: F401
from .audit_log import ACTION_LABELS, filtered

router = APIRouter()
TITLES = dict(REPORTS)


def _range(request):
    q = request.query_params
    try:
        s = parse_date(q.get("bas"), required=False)
        e = parse_date(q.get("bit"), required=False)
    except UserError:
        s = e = None
    return s, e


@router.get("/raporlar")
def report_index(ctx: Ctx = Depends(login_required)):
    ctx.require("raporlar")
    items = [(k, t) for k, t in REPORTS if ctx.can(f"rapor.{k}")]
    if not items:
        raise Forbidden()
    return render(ctx, "reports.html", title="Raporlar", items=items)


@router.get("/raporlar/islem-gecmisi.xlsx")
def audit_xlsx(ctx: Ctx = Depends(login_required)):
    ctx.require("islem_gecmisi", "rapor")
    from sqlalchemy import select
    from ..models import AuditLog
    stmt = filtered(ctx.request).order_by(AuditLog.id)
    rows = [[to_local(a.created_at).replace(tzinfo=None), a.username, ACTION_LABELS.get(a.action_type, a.action_type),
             a.record_no, a.entity_type, a.before_json or "", a.after_json or "", a.note]
            for a in ctx.db.execute(stmt).scalars()]
    ctx.db.rollback()
    return xlsx_response("İşlem Geçmişi", ["Tarih ve saat", "İşlemi yapan", "İşlem türü", "Kayıt no", "Kayıt türü",
                                           "Değişiklik öncesi", "Değişiklik sonrası", "Not"], rows, [],
                         f"Oluşturma: {fmt_dt(datetime.now(timezone.utc))} · {ctx.user.full_name}", "islem_gecmisi.xlsx")


def _run(ctx, key):
    if key not in REPORT_FUNCS or key not in TITLES:
        raise HTTPException(404)
    s, e = _range(ctx.request)
    cols, rows, totals = REPORT_FUNCS[key](ctx.db, s, e)
    ctx.db.rollback()
    rng = f"{fmt_date(s) if s else 'başlangıç'} – {fmt_date(e) if e else 'bugün'}"
    return s, e, cols, rows, totals, rng


@router.get("/raporlar/{key}")
def report_view(key: str, ctx: Ctx = Depends(login_required)):
    if key not in TITLES:
        raise HTTPException(404)
    ctx.require(f"rapor.{key}")
    s, e, cols, rows, totals, rng = _run(ctx, key)
    lst = Pager(ctx.request)
    return render(ctx, "report_view.html", own_export=True, title=TITLES[key], key=key, cols=[C(c) for c in cols],
                  rows=[R([_cell_text(v) for v in r]) for r in rows], lst=lst, totals=[] if lst.columns.active else totals, rng=rng,
                  can_download=ctx.can(f"rapor.{key}", "rapor"))


@router.get("/raporlar/{key}/excel")
def report_xlsx(key: str, ctx: Ctx = Depends(login_required)):
    if key not in TITLES:
        raise HTTPException(404)
    ctx.require(f"rapor.{key}", "rapor")
    s, e, cols, rows, totals, rng = _run(ctx, key)
    flt = ColumnFilter(ctx.request)
    if flt.active:  # ekrandaki sütun filtreleri indirilen dosyada da geçerlidir; toplamlar tüm kayıtlara ait olduğundan yazılmaz
        keep = flt.apply([R([_cell_text(v) for v in r] + [r]) for r in rows])
        rows, totals = [r["cells"][-1] for r in keep], []
        rng += " · Filtre: " + "; ".join(f"{label}: {text}" for label, text, _ in flt.chips([C(c) for c in cols]))
    sub = f"Tarih aralığı: {rng} · Oluşturan: {ctx.user.full_name} · {fmt_dt(datetime.now(timezone.utc))}"
    return xlsx_response(TITLES[key], cols, rows, totals, sub, f"{key}_raporu.xlsx")
