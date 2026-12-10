"""Test ve demo için örnek dosyalar (gerçek operasyon verisi DEĞİLDİR)."""
import io
import zipfile

from openpyxl import Workbook


def product_xlsx(rows, headers=("Stok Kodu", "Stok Adı"), zero_fmt=None):
    wb = Workbook()
    ws = wb.active
    ws.append(["TEST VERİSİ – ürün listesi"])
    ws.append(list(headers))
    for code, name in rows:
        ws.append([code, name])
        if zero_fmt and isinstance(code, int):
            ws.cell(row=ws.max_row, column=1).number_format = zero_fmt
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


PURCHASE_HEADERS = ["Sipariş No", "Kalem No", "Tedarikçi", "Stok Kodu", "Stok Adı", "Sipariş Miktarı", "Ölçü Birimi",
                    "Termin Tarihi"]


def purchase_xlsx(rows):
    wb = Workbook()
    ws = wb.active
    ws.append(PURCHASE_HEADERS)
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def docs_zip(files: dict):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def pdf_bytes(text="TEST"):
    return b"%PDF-1.4\n% " + text.encode() + b"\n%%EOF\n"


def label_png(lines):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1400, 120 + 90 * len(lines)), "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 56)
    except OSError:
        font = ImageFont.load_default()
    for i, line in enumerate(lines):
        d.text((40, 40 + i * 90), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def jpg_bytes():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (60, 40), "gray").save(buf, "JPEG")
    return buf.getvalue()
