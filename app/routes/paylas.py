"""Servis formundaki resim ve videoların bağlantıları.

Müşteriye açık tek adres yolu /paylas/ altındadır ve başka yola (stil, resim) ihtiyaç duymaz; site dışarı açılırken
yalnızca bu yol girişsiz bırakılabilir. "musteri_baglantilari" ayarı kapalıyken bütün bağlantılar girişe yönlendirir.
"""
from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import select

from ..files import full_path
from ..models_servis import OrderShare
from ..security import Ctx, get_ctx
from ..services.servis_formu import form_files, share_expired
from ..utils import get_setting
from ..web import env, redirect

router = APIRouter()
HEADERS = {"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}


def _shared(ctx, key, file_id):
    """Anahtarın ait olduğu formda görünen dosya; ayar kapalıysa veya bağlantı geçersizse None."""
    if not get_setting(ctx.db, "musteri_baglantilari"):
        return None
    row = ctx.db.execute(select(OrderShare).where(OrderShare.key == key)).scalar_one_or_none()
    if row is None or share_expired(ctx.db, row):
        return None
    sf = next((f for f in form_files(ctx.db, row.order_id) if f.id == file_id), None)
    return sf if sf is not None and full_path(sf).exists() else None


def _page(status=200, **kw):
    return HTMLResponse(env.get_template("paylas.html").render(**kw), status_code=status, headers=HEADERS)


@router.get("/paylas/{key}/{file_id}")
def shared_page(key: str, file_id: int, ctx: Ctx = Depends(get_ctx)):
    sf = _shared(ctx, key, file_id)
    if sf is None:
        if not ctx.request.scope.get("external") and (ctx.user or not get_setting(ctx.db, "musteri_baglantilari")):
            return redirect(f"/dosya/{file_id}/ac")  # giriş ve yetki orada denetlenir
        return _page(404, f=None)
    return _page(f=sf, src=f"/paylas/{key}/{file_id}/dosya", kind=sf.mime.split("/")[0])


@router.get("/paylas/{key}/{file_id}/dosya")
def shared_file(key: str, file_id: int, ctx: Ctx = Depends(get_ctx)):
    sf = _shared(ctx, key, file_id)
    if sf is None:
        return _page(404, f=None)
    path, inline = full_path(sf), sf.mime.startswith(("image/", "video/")) and ctx.request.query_params.get("indir") != "1"
    ctx.db.rollback()
    return FileResponse(path, media_type=sf.mime, filename=sf.original_name, headers={**HEADERS, "Cache-Control": "private"},
                        content_disposition_type="inline" if inline else "attachment")
