"""Excel okuma yardımcıları. Stok kodları her zaman metin olarak okunur."""
import re
from datetime import date, datetime
from decimal import Decimal

from openpyxl import load_workbook

from ..utils import UserError, tr_upper


def norm_header(s) -> str:
    return re.sub(r"[\s_\-.]+", " ", tr_upper(str(s or "")).strip())


def cell_text(cell) -> str:
    v = cell.value
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float, Decimal)):
        fmt = (cell.number_format or "").strip()
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        if isinstance(v, int):
            s = str(v)
            # "00000" gibi biçimlerle girilmiş kodlarda baştaki sıfırları koru
            if re.fullmatch(r"0+", fmt):
                s = s.zfill(len(fmt))
            return s
        return format(Decimal(str(v)).normalize(), "f")
    if isinstance(v, datetime):
        return v.strftime("%d.%m.%Y")
    if isinstance(v, date):
        return v.strftime("%d.%m.%Y")
    return str(v).strip()


def _find_header(ws, wanted, required):
    for r_idx, row in enumerate(ws.iter_rows(min_row=1, max_row=15), start=1):
        found = {}
        for c in row:
            h = norm_header(c.value)
            if not h:
                continue
            for f, names in wanted.items():
                if h in names and f not in found:
                    found[f] = c.column - 1
        if all(f in found for f in required):
            return r_idx, found
    return None, {}


def _load(path):
    try:
        return load_workbook(path, read_only=False, data_only=True)
    except Exception:
        raise UserError("Excel dosyası okunamadı. Dosyanın bozuk olmadığından ve .xlsx biçiminde olduğundan emin olun.")


def _rows(ws, header_row, colmap):
    out = []
    for r_idx, row in enumerate(ws.iter_rows(min_row=header_row + 1), start=header_row + 1):
        rec = {f: row[i] if i < len(row) else None for f, i in colmap.items()}
        if all((c is None or c.value is None or str(c.value).strip() == "") for c in rec.values()):
            continue
        out.append((r_idx, rec))
    return out


def _pick_sheets(wb, sheets):
    if not sheets:
        return wb.worksheets
    by_name = {norm_header(ws.title): ws for ws in wb.worksheets}
    out = []
    for name in sheets:
        ws = by_name.get(norm_header(name))
        if ws is None:
            raise UserError(f"Excel dosyasında \"{name}\" adlı sayfa bulunamadı. Dosyadaki sayfalar: "
                            + ", ".join(ws.title for ws in wb.worksheets))
        out.append(ws)
    return out


def _missing_msg(aliases, required):
    names = "; ".join(f"{f}: {', '.join(aliases[f])}" for f in required)
    return "Excel dosyasında gerekli sütun başlıkları bulunamadı. Beklenen başlıklar → " + names


def read_tables(path, aliases: dict, required: list, sheets=None):
    """Birden çok sayfayı okur. sheets boşsa gerekli başlıkları içeren tüm sayfalar okunur;
    doluysa listelenen her sayfa gerekli başlıkları içermelidir.
    Dönüş: [(sayfa_adı, satır_no, {alan: hücre})]"""
    wb = _load(path)
    wanted = {f: {norm_header(a) for a in al} for f, al in aliases.items()}
    out, used = [], 0
    for ws in _pick_sheets(wb, sheets or []):
        header_row, colmap = _find_header(ws, wanted, required)
        if header_row is None:
            if sheets:
                raise UserError(f"\"{ws.title}\" sayfası: " + _missing_msg(aliases, required))
            continue
        used += 1
        out += [(ws.title, r, rec) for r, rec in _rows(ws, header_row, colmap)]
    wb.close()
    if not used:
        raise UserError(_missing_msg(aliases, required))
    return out


def read_table(path, aliases: dict, required: list, sheet: str = ""):
    """Tek sayfa okur: sheet boşsa gerekli başlıkları içeren ilk sayfa. Dönüş: [(satır_no, {alan: hücre})]"""
    wb = _load(path)
    wanted = {f: {norm_header(a) for a in al} for f, al in aliases.items()}
    for ws in _pick_sheets(wb, [sheet] if sheet else []):
        header_row, colmap = _find_header(ws, wanted, required)
        if header_row is not None:
            rows = _rows(ws, header_row, colmap)
            wb.close()
            return rows
    wb.close()
    raise UserError(_missing_msg(aliases, required))
