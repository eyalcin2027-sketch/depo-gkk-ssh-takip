"""Dosya yükleme (AJAX) ve yetkili indirme."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select

from ..files import full_path, store_upload
from ..models import SshReceipt, StoredFile
from ..models_servis import ServiceOrder, assigned_to
from ..security import Ctx, Forbidden, login_required
from ..services import ocr
from ..web import redirect, render

router = APIRouter()

UPLOAD_PERMS = {
    "ssh_etiket": [("gelen.ssh", "olustur")],
    "tehlikeli_form": [("giden.atik", "olustur")],
    "atik_belge": [("giden.atik", "olustur")],
    "hurda_belge": [("giden.hurda", "olustur")],
    "gkk_foto": [("gkk.bekleyen", "belge")],
    "servis_dosya": [("srv.servis", "belge"), ("srv.servis", "duzenle")],
    "personel_imza": [("srv.servis", "goruntule"), ("kullanicilar", "duzenle")],
    "servis_dokuman": [("srv.dokuman", "olustur"), ("srv.dokuman", "duzenle")],
    "servis_patlak": [("srv.patlak", "olustur"), ("srv.patlak", "duzenle")],
    "urun_foto": [("gelen.satinalma", "olustur"), ("gelen.iade", "olustur"), ("gelen.ssh", "olustur")],
}

GKK_VIEW = [("gkk.bekleyen", "goruntule"), ("gkk.kabul", "goruntule"), ("gkk.kismi", "goruntule"),
            ("gkk.ret", "goruntule"), ("gkk.gecmis", "goruntule")]
SSH_VIEW = [("gelen.ssh", "goruntule"), ("giden.ssh", "goruntule"), ("ssh.gelen", "goruntule"),
            ("ssh.gonderilen", "goruntule"), ("ssh.gecmis", "goruntule"),
            ("srv.servis", "goruntule")]
VIEW_PERMS = {
    "urun_excel": [("excel", "goruntule")],
    "satinalma_excel": [("gelen.satinalma", "goruntule"), ("excel", "goruntule")],
    "dokuman_zip": [("dokuman", "goruntule")],
    "dokuman": [("dokuman", "goruntule"), ("gelen.satinalma", "goruntule")] + GKK_VIEW,
    "ssh_etiket": SSH_VIEW,
    "servis_dosya": [("srv.servis", "goruntule")],
    "personel_imza": [("srv.servis", "goruntule"), ("kullanicilar", "duzenle")],
    "musteri_imza": [("srv.servis", "goruntule")],
    "servis_dokuman": [("srv.dokuman", "goruntule")],
    "servis_aktarim": [("srv.aktar", "goruntule")],
    "servis_patlak": [("srv.patlak", "goruntule")],
    "tehlikeli_form": [("giden.atik", "goruntule"), ("rapor.atik", "goruntule"), ("rapor.tehlikeli_atik", "goruntule")],
    "atik_belge": [("giden.atik", "goruntule"), ("rapor.atik", "goruntule")],
    "hurda_belge": [("giden.hurda", "goruntule"), ("rapor.hurda", "goruntule")],
    "gkk_foto": GKK_VIEW + [("gelen.satinalma", "goruntule"), ("gelen.iade", "goruntule"), ("rapor.uygunsuz", "goruntule")],
    "urun_foto": GKK_VIEW + SSH_VIEW + [("gelen.satinalma", "goruntule"), ("gelen.iade", "goruntule"),
                                        ("rapor.gelen", "goruntule"), ("rapor.uygunsuz", "goruntule")],
}


@router.post("/api/dosya")
async def upload(ctx: Ctx = Depends(login_required)):
    uid = ctx.user.id
    # Video yüklemesi sahadan dakikalar sürebilir; bu sırada veritabanı kilitli kalmasın diye işlem önce bırakılır
    ctx.db.rollback()
    form = await ctx.request.form()
    ctx.check_csrf(form.get("csrf"))
    purpose = form.get("amac") or ""
    if purpose not in UPLOAD_PERMS:
        return JSONResponse({"hata": "Geçersiz yükleme türü."}, status_code=400)
    ctx.require_any(UPLOAD_PERMS[purpose])
    sf = await store_upload(ctx.db, form.get("dosya"), purpose, uid)
    ctx.db.commit()
    return {"id": sf.id, "ad": sf.original_name, "boyut": sf.size}


@router.post("/api/ocr/{file_id}")
async def run_ocr(file_id: int, ctx: Ctx = Depends(login_required)):
    form = await ctx.request.form()
    ctx.check_csrf(form.get("csrf"))
    ctx.require("gelen.ssh", "olustur")
    sf = ctx.db.get(StoredFile, file_id)
    if not sf or sf.purpose != "ssh_etiket" or sf.uploaded_by != ctx.user.id:
        raise HTTPException(404)
    result = ocr.run(ctx.db, full_path(sf))
    ctx.db.rollback()
    return result


def _of_own_job(ctx, sf):
    """Yalnızca kendi işlerini gören personel: kendi imzası, kendi iş emirlerinin ve onlara bağlı depo kabullerinin dosyaları."""
    if sf.entity_type == "user":
        if sf.entity_id == ctx.user.id:
            return True
        # birlikte yapılan işin servis formunda diğer kişinin imzası da görünür
        return sf.purpose == "personel_imza" and ctx.db.execute(
            select(ServiceOrder.id).where(assigned_to(ctx.user.id), assigned_to(sf.entity_id)).limit(1)).first() is not None
    if sf.entity_type == "srv_order":
        return ctx.sees_order(sf.entity_id)
    if sf.entity_type == "ssh_receipt":
        r = ctx.db.get(SshReceipt, sf.entity_id)
        return r is not None and ctx.sees_order(r.order_id)
    return False


def _readable(ctx, file_id):
    """Kullanıcının görmeye yetkili olduğu dosya."""
    sf = ctx.db.get(StoredFile, file_id)
    if sf is None:
        raise HTTPException(404)
    own_pending = sf.uploaded_by == ctx.user.id and sf.entity_type is None
    if not own_pending and not any(ctx.can(p, a) for p, a in VIEW_PERMS.get(sf.purpose, [])):
        raise Forbidden()
    if ctx.own_only and not own_pending and not _of_own_job(ctx, sf):
        raise Forbidden()
    return sf


@router.get("/dosya/{file_id}/ac")
def viewer(file_id: int, ctx: Ctx = Depends(login_required)):
    """Videoyu (veya tarayıcının tek başına açamadığı resmi) sayfa içinde gösterir."""
    sf = _readable(ctx, file_id)
    if not sf.mime.startswith(("video/", "image/")):
        return redirect(f"/dosya/{file_id}")
    return render(ctx, "dosya_ac.html", title=sf.note or sf.original_name, f=sf, video=sf.mime.startswith("video/"))


@router.get("/dosya/{file_id}")
def download(file_id: int, ctx: Ctx = Depends(login_required)):
    sf = _readable(ctx, file_id)
    path = full_path(sf)
    ctx.db.rollback()
    if not path.exists():
        raise HTTPException(404)
    inline = ctx.request.query_params.get("indir") != "1" and (sf.mime.startswith(("image/", "video/")) or sf.mime == "application/pdf")
    return FileResponse(path, media_type=sf.mime, filename=sf.original_name,
                        content_disposition_type="inline" if inline else "attachment")
