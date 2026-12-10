"""Etiket fotoğrafından OCR ile alan okuma. Sonuçlar yalnızca öneridir."""
import re
import shutil

from ..utils import get_setting, tr_upper


def available() -> bool:
    return shutil.which("tesseract") is not None


def read_text(path, lang="tur+eng") -> str:
    from PIL import Image, ImageOps
    import pytesseract
    img = Image.open(path)
    img = ImageOps.exif_transpose(img).convert("L")
    if max(img.size) < 1600:
        scale = 1600 / max(img.size)
        img = img.resize((int(img.width * scale), int(img.height * scale)))
    return pytesseract.image_to_string(img, lang=lang, config="--psm 6")


def extract_fields(db, text: str) -> dict:
    patterns = get_setting(db, "ocr_alan_kaliplari")
    up = tr_upper(text)
    out = {}
    for field, pats in patterns.items():
        for pat in pats:
            try:
                m = re.search(pat, up)
            except re.error:
                continue
            if m:
                out[field] = (m.group(1) if m.groups() else m.group(0)).strip()
                break
    return out


def run(db, path):
    if not available():
        return {"ok": False, "mesaj": "OCR bileşeni sunucuda kurulu değil. Bilgileri elle girin.", "metin": "", "alanlar": {}}
    try:
        text = read_text(path, get_setting(db, "ocr_dil"))
    except Exception:
        return {"ok": False, "mesaj": "Fotoğraf okunamadı. Bilgileri elle girin.", "metin": "", "alanlar": {}}
    fields = extract_fields(db, text)
    msg = "Etiket okundu. Okunan bilgileri mutlaka etiketle karşılaştırın." if fields else \
        "Etiketten alan okunamadı. Bilgileri elle girin."
    return {"ok": True, "mesaj": msg, "metin": text.strip(), "alanlar": fields}
