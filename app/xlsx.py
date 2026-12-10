"""Excel (xlsx) dosyası üretimi: raporlar ve ekrandaki listeler."""
import io
import re
from datetime import date, datetime
from decimal import Decimal
from urllib.parse import quote

from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .utils import fmt_date, fmt_num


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


def safe_sheet_title(t):
    return re.sub(r"[\[\]:*?/\\]", "-", str(t))[:31] or "Sayfa"


def fill_sheet(ws, title, cols, rows, totals, subtitle):
    ws.title = safe_sheet_title(title)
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


def download(wb, filename):
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    tr = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    ascii_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", filename.translate(tr).encode("ascii", "ignore").decode()) or "liste.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; "
                                                             f"filename*=UTF-8''{quote(filename)}"})


def xlsx_response(title, cols, rows, totals, subtitle, filename):
    wb = Workbook()
    fill_sheet(wb.active, title, cols, rows, totals, subtitle)
    return download(wb, filename)


