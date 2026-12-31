"""Sistem Ayarları: henüz kesinleşmemiş kurallar ve seçim listeleri."""
import json
import re

from fastapi import APIRouter, Depends

from ..models import AppSetting, utcnow
from ..security import Ctx, login_required
from ..utils import DEFAULT_SETTINGS, SETTING_LABELS, get_setting
from ..web import redirect, render
from .common import read_form

router = APIRouter()


@router.get("/ayarlar")
def settings_page(ctx: Ctx = Depends(login_required)):
    ctx.require("ayarlar")
    items = [(k, SETTING_LABELS.get(k, k), json.dumps(get_setting(ctx.db, k), ensure_ascii=False, indent=2))
             for k in DEFAULT_SETTINGS]
    return render(ctx, "settings.html", title="Sistem Ayarları", items=items, can_edit=ctx.can("ayarlar", "duzenle"))


@router.post("/ayarlar")
async def settings_save(ctx: Ctx = Depends(login_required)):
    ctx.require("ayarlar", "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    key = form.get("key")
    if key not in DEFAULT_SETTINGS:
        return redirect("/ayarlar", ctx.request, "Geçersiz ayar.", "error")
    try:
        val = json.loads(form.get("value") or "")
    except ValueError as e:
        return redirect("/ayarlar", ctx.request, f"{SETTING_LABELS.get(key)}: geçerli JSON değil ({e}).", "error")
    default = DEFAULT_SETTINGS[key]
    if type(val) is not type(default):
        return redirect("/ayarlar", ctx.request, f"{SETTING_LABELS.get(key)}: biçim hatalı (beklenen: {type(default).__name__}).", "error")
    if key == "gkk_dokuman_eksik_davranisi" and val not in ("uyar", "engelle"):
        return redirect("/ayarlar", ctx.request, "Değer \"uyar\" veya \"engelle\" olmalıdır.", "error")
    if key == "gelen_urun_foto_sayisi" and not (0 <= val <= 20):
        return redirect("/ayarlar", ctx.request, "Değer 0 ile 20 arasında olmalıdır.", "error")
    if key == "ariza_turu_kelimeleri" and not (set(val) == {"sikayet", "neden"} and all(
            isinstance(g, dict) and all(isinstance(w, list) and all(isinstance(x, str) for x in w) for w in g.values()) for g in val.values())):
        return redirect("/ayarlar", ctx.request, "\"sikayet\" ve \"neden\" altında her arıza türü için ifade listesi olmalıdır.", "error")
    if key == "servis_kdv_orani" and not (0 <= val <= 100):
        return redirect("/ayarlar", ctx.request, "KDV oranı 0 ile 100 arasında olmalıdır.", "error")
    if key == "site_adresi":
        val = val.strip().rstrip("/")
        if val and not re.fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d{1,5})?", val):
            return redirect("/ayarlar", ctx.request, "Site adresi http:// veya https:// ile başlamalı ve yalnızca adresi içermelidir.", "error")
    if key in ("garanti_hucre_yil", "garanti_elektronik_yil") and not (0 <= val <= 30):
        return redirect("/ayarlar", ctx.request, "Garanti süresi 0 ile 30 yıl arasında olmalıdır.", "error")
    if key == "urun_ayni_ad_farkli_kod" and val not in ("uyar", "hata"):
        return redirect("/ayarlar", ctx.request, "Değer \"uyar\" veya \"hata\" olmalıdır.", "error")
    if key == "urun_excel_kodsuz_satir" and val not in ("hata", "atla"):
        return redirect("/ayarlar", ctx.request, "Değer \"hata\" veya \"atla\" olmalıdır.", "error")
    if key == "satinalma_anahtar_alanlari" and (not val or not set(val) <= set(get_setting(db, "satinalma_excel_sutunlari"))):
        return redirect("/ayarlar", ctx.request, "Anahtar alanları satın alma sütun tanımlarında bulunmalıdır.", "error")
    if key == "dokuman_eslestirme" and val.get("yontem") not in ("dosya_adi_icerir", "dosya_adi_baslar", "dosya_adi_esit"):
        return redirect("/ayarlar", ctx.request, "yontem: dosya_adi_icerir, dosya_adi_baslar veya dosya_adi_esit olmalıdır.", "error")
    before = get_setting(db, key)
    row = db.get(AppSetting, key)
    if row is None:
        row = AppSetting(key=key, value="")
        db.add(row)
    row.value, row.updated_at, row.updated_by = json.dumps(val, ensure_ascii=False), utcnow(), ctx.user.id
    ctx.audit("AYAR_DEGISIKLIGI", "app_setting", None, key, before, val)
    db.commit()
    return redirect("/ayarlar", ctx.request, f"{SETTING_LABELS.get(key)} kaydedildi.")
