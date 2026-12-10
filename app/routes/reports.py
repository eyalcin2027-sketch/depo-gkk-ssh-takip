"""Raporlar: ekranda önizleme ve Excel indirme."""
import io
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..permissions import REPORTS
from ..security import Ctx, Forbidden, login_required
from ..services.reports import REPORT_FUNCS
from ..utils import UserError, fmt_date, fmt_dt, fmt_num, parse_date, to_local
from ..web import render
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


def _cell_text(v):
    if v is None:
        return ""
    if isinstance(v, Decimal):
        return fmt_num(v)
    if isinstance(v, datetime):
        return v.strftime("%d.%m.%Y %H:%M")
    if isinstance(v, date):
        return fmt_date(v)
    return v


def xlsx_response(title, cols, rows, totals, subtitle, filename):
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31].replace("/", "-")
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([subtitle])
    ws.append([])
    ws.append(cols)
    hdr = 4
    for c in range(1, len(cols) + 1):
        cell = ws.cell(row=hdr, column=c)
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="E5E7EB")
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    widths = [len(str(c)) + 2 for c in cols]
    for r in rows:
        out = []
        for v in r:
            if isinstance(v, Decimal):
                v = float(v)
            out.append(v)
        ws.append(out)
        rr = ws.max_row
        for ci, v in enumerate(r, 1):
            cell = ws.cell(row=rr, column=ci)
            if isinstance(v, datetime):
                cell.number_format = "DD.MM.YYYY HH:MM"
            elif isinstance(v, date):
                cell.number_format = "DD.MM.YYYY"
            elif isinstance(v, str):
                cell.data_type = "s"
            widths[ci - 1] = min(60, max(widths[ci - 1], len(str(_cell_text(v))) + 2))
    if rows:
        ws.auto_filter.ref = f"A{hdr}:{get_column_letter(len(cols))}{ws.max_row}"
    ws.freeze_panes = f"A{hdr + 1}"
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    if totals:
        ws.append([])
        ws.append(["Toplamlar (farklı birim ve para birimleri ayrı gösterilir)"])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
        for label, val in totals:
            ws.append([label, val])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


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
    try:
        page = max(1, int(ctx.request.query_params.get("sayfa") or 1))
    except ValueError:
        page = 1
    size = 50
    pages = max(1, (len(rows) + size - 1) // size)
    page = min(page, pages)
    view = [[_cell_text(v) for v in r] for r in rows[(page - 1) * size: page * size]]
    return render(ctx, "report_view.html", title=TITLES[key], key=key, cols=cols, rows=view, totals=totals, rng=rng,
                  total=len(rows), page=page, pages=pages, can_download=ctx.can(f"rapor.{key}", "rapor"))


@router.get("/raporlar/{key}/excel")
def report_xlsx(key: str, ctx: Ctx = Depends(login_required)):
    if key not in TITLES:
        raise HTTPException(404)
    ctx.require(f"rapor.{key}", "rapor")
    s, e, cols, rows, totals, rng = _run(ctx, key)
    sub = f"Tarih aralığı: {rng} · Oluşturan: {ctx.user.full_name} · {fmt_dt(datetime.now(timezone.utc))}"
    return xlsx_response(TITLES[key], cols, rows, totals, sub, f"{key}_raporu.xlsx")
