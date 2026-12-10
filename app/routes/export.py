"""Liste dışı sayfalardaki tabloları (detay sayfaları vb.) Excel'e aktarma.

Tarayıcı ekrandaki tabloları gönderir; sunucu, sayfanın "Rapor / Excel indirme" yetkisini kontrol edip
xlsx dosyası üretir. Liste sayfaları ise ?excel=1 ile tüm kayıtları sunucudan doğrudan alır.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from openpyxl import Workbook

from ..permissions import PAGES
from ..security import Ctx, Forbidden, login_required
from ..utils import UserError, fmt_dt
from ..xlsx import download, fill_sheet, safe_sheet_title

router = APIRouter()
MAX_CELLS = 200000


def _s(v, n=2000):
    return str(v if v is not None else "")[:n]


@router.post("/api/tablo-excel")
async def table_xlsx(ctx: Ctx = Depends(login_required)):
    data = await ctx.request.json()
    ctx.check_csrf(None)
    page = _s(data.get("sayfa"), 100)
    if page not in PAGES or not ctx.can(page, "goruntule") or not ctx.can(page, "rapor"):
        raise Forbidden("Bu sayfayı Excel'e aktarma yetkiniz bulunmuyor (Rapor / Excel indirme).")
    title = _s(data.get("baslik") or "Sayfa", 150)
    tables = data.get("tablolar") or []
    if not isinstance(tables, list) or not tables:
        raise UserError("Sayfada aktarılacak tablo bulunamadı.")
    cells = 0
    wb = Workbook()
    wb.remove(wb.active)
    used = set()
    sub = f"Oluşturan: {ctx.user.full_name} · {fmt_dt(datetime.now(timezone.utc))} · {_s(data.get('adres'), 300)}"
    for i, t in enumerate(tables[:30], 1):
        cols = [_s(c, 200) for c in (t.get("sutunlar") or [])][:100]
        rows = [[_s(c) for c in r][:len(cols) or 100] for r in (t.get("satirlar") or [])]
        cells += sum(len(r) for r in rows)
        if cells > MAX_CELLS:
            raise UserError("Tablo çok büyük. Liste sayfalarındaki Excel'e aktar düğmesini kullanın.")
        name = safe_sheet_title(_s(t.get("baslik"), 100) or f"Tablo {i}")
        while name in used:
            name = safe_sheet_title(f"{name[:27]} {i}")
        used.add(name)
        ws = wb.create_sheet()
        fill_sheet(ws, _s(t.get("baslik"), 100) or title, cols, rows, None, f"{title} · {sub}")
        ws.title = name
    ctx.audit("TABLO_EXCEL_INDIRME", "sayfa", None, title,
              after={"sayfa": page, "adres": _s(data.get("adres"), 300), "tablo": len(used)})
    ctx.db.commit()
    return download(wb, f"{title}.xlsx")
