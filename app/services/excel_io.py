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


def read_table(path, aliases: dict, required: list):
    """Excel'in ilk sayfasını okur.

    aliases: alan -> kabul edilen başlık isimleri. Başlık satırı ilk 15 satırda aranır.
    Dönüş: [(satır_no, {alan: hücre})]
    """
    try:
        wb = load_workbook(path, read_only=False, data_only=True)
    except Exception:
        raise UserError("Excel dosyası okunamadı. Dosyanın bozuk olmadığından ve .xlsx biçiminde olduğundan emin olun.")
    ws = wb.worksheets[0]
    wanted = {f: {norm_header(a) for a in al} for f, al in aliases.items()}
    header_row, colmap = None, {}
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
            header_row, colmap = r_idx, found
            break
    if header_row is None:
        names = "; ".join(f"{f}: {', '.join(aliases[f])}" for f in required)
        raise UserError("Excel dosyasında gerekli sütun başlıkları bulunamadı. Beklenen başlıklar → " + names)
    out = []
    for r_idx, row in enumerate(ws.iter_rows(min_row=header_row + 1), start=header_row + 1):
        rec = {f: row[i] if i < len(row) else None for f, i in colmap.items()}
        if all((c is None or c.value is None or str(c.value).strip() == "") for c in rec.values()):
            continue
        out.append((r_idx, rec))
    wb.close()
    return out
