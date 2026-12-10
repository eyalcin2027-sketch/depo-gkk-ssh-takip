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


def erp_purchase_xlsx(yerli_rows, ithalat_rows):
    """ERP satın alma raporu biçiminde örnek (sayfa ve sütun adları gerçek rapora benzer, veriler uydurmadır).
    yerli_rows: (kod, ad, satir_turu, fis_no, cari, miktar, sevkedilen, temin)
    ithalat_rows: (tur, fis_no, tedarikci, kod, ad, miktar, teslim_tarihi)"""
    wb = Workbook()
    ws = wb.active
    ws.title = "SOL-İth_Bilgileri"
    ws.append(["TUR", "ITHALAT_DOSYA_KODU", "OPERASYON_FIS_NO", "TEDARIKCI_ADI", "KODU", "MALZEME_ACIKLAMASI",
               "MIKTAR", "FABRIKA_TESLIM_TARIHI"])
    for tur, fis, ted, kod, ad, mik, tarih in ithalat_rows:
        ws.append([tur, "TEST-0001", fis, ted, kod, ad, mik, tarih])
    ws2 = wb.create_sheet("stok")
    ws2.append(["MALZEME_KODU", "MALZEME_ACIKLAMASI", "BİRİM", "MRK_STK"])
    ws2.append(["X-1", "Stok sayfası satırı (alınmamalı)", "ADET", 5])
    ws3 = wb.create_sheet("YI-YD Satınalmalar")
    ws3.append(["MALZEME_KODU", "MALZEME_ACIKLAMASI", "SATIR_TURU", "FIS_NO", "CARI_HESAP_ACIKLAMASI", "MIKTAR",
                "SEVKEDILEN", "KALAN", "TEMIN_TARIHI"])
    for kod, ad, tur, fis, cari, mik, sevk, temin in yerli_rows:
        ws3.append([kod, ad, tur, fis, cari, mik, sevk, mik - sevk, temin])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def master_product_xlsx(rows):
    """Ürün ana listesi biçiminde örnek: ilk satır başlık değil, birim sütunu var, kodsuz satırlar var.
    rows: (kod veya None, ad, birim)"""
    wb = Workbook()
    ws = wb.active
    ws.append(["f", "✅ HATA YOK"])
    ws.append(["STOK KODU", "STOK ADI", "BİRİM", "ÜRÜN TİPİ", "AÇIKLAMA"])
    for kod, ad, birim in rows:
        ws.append([kod, ad, birim, "MHM", ""])
    ws2 = wb.create_sheet("Sayfa2")
    ws2.append(["başlıksız", "veri"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
