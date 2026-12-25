"""Fieldco kayıtlarını Excel ile aktarma: dosya yükle → sütunları eşleştir → kontrol et → aktar."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from ..files import full_path, store_upload
from ..models import StoredFile
from ..security import Ctx, login_required
from ..services.servis_aktarim import KINDS, guess, read_file, run
from ..utils import UserError
from ..web import redirect, render
from .common import read_form

router = APIRouter()


@router.get("/ssh/aktar")
def home(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.aktar")
    past = ctx.db.execute(select(StoredFile).where(StoredFile.purpose == "servis_aktarim", StoredFile.entity_type.is_not(None))
                          .order_by(StoredFile.id.desc()).limit(30)).scalars().all()
    return render(ctx, "servis_aktar.html", title="Fieldco Kayıtlarını Aktar", kinds=KINDS, past=past,
                  can_upload=ctx.can("srv.aktar", "excel"))


@router.post("/ssh/aktar")
async def upload(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.aktar", "excel")
    form = await read_form(ctx)
    db = ctx.db
    kind = form.get("tur")
    try:
        if kind not in KINDS:
            raise UserError("Listenin türünü seçin.")
        sf = await store_upload(db, form.get("dosya"), "servis_aktarim", ctx.user.id)
        read_file(full_path(sf), kind)
    except UserError as e:
        db.rollback()
        return redirect("/ssh/aktar", ctx.request, str(e), "error")
    db.commit()
    return redirect(f"/ssh/aktar/{kind}/{sf.id}")


def _file(ctx, kind, fid):
    sf = ctx.db.get(StoredFile, fid)
    if kind not in KINDS or sf is None or sf.purpose != "servis_aktarim":
        raise HTTPException(404)
    return sf


def _page(ctx, kind, sf, headers, rows, mapping, result=None, error=None, close_all=False):
    return render(ctx, "servis_aktar_eslestir.html", title=f"{KINDS[kind]['title']} aktarımı", cfg=KINDS[kind], kind=kind, sf=sf,
                  columns=[(i, h or f"(başlıksız {i + 1}. sütun)") for i, h in enumerate(headers)], headers=headers, total=len(rows),
                  sample=[[t for t, _ in r] for _, r in rows[:5]], mapping=mapping, result=result, error=error, close_all=close_all,
                  token=ctx.new_form_token())


@router.get("/ssh/aktar/{kind}/{fid}")
def mapping_page(kind: str, fid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("srv.aktar", "excel")
    sf = _file(ctx, kind, fid)
    headers, rows = read_file(full_path(sf), kind)
    return _page(ctx, kind, sf, headers, rows, guess(kind, headers))


@router.post("/ssh/aktar/{kind}/{fid}")
async def import_rows(kind: str, fid: int, ctx: Ctx = Depends(login_required)):
    """eylem=kontrol: hiçbir şey kaydetmeden sonucu gösterir; eylem=aktar: kaydeder."""
    ctx.require("srv.aktar", "excel")
    form = await read_form(ctx)
    db = ctx.db
    sf = _file(ctx, kind, fid)
    headers, rows = read_file(full_path(sf), kind)
    mapping = {f["name"]: int(form[f"col_{f['name']}"]) for f in KINDS[kind]["fields"]
               if (form.get(f"col_{f['name']}") or "").isdecimal() and int(form[f"col_{f['name']}"]) < len(headers)}
    close_all = form.get("acik_olanlar") == "kapali"
    save = form.get("eylem") == "aktar"
    try:
        if save:
            ctx.claim_form_token(form.get("form_token"))
        result = run(db, ctx.user.id, kind, mapping, rows, close_all)
    except UserError as e:
        db.rollback()
        return _page(ctx, kind, sf, headers, rows, mapping, error=str(e), close_all=close_all)
    if not save:
        db.rollback()
        return _page(ctx, kind, _file(ctx, kind, fid), headers, rows, mapping, result=result, close_all=close_all)
    sf.entity_type, sf.entity_id = f"aktarim_{kind}", sf.id
    ctx.audit("SERVIS_AKTARIM", "stored_file", sf.id, KINDS[kind]["title"][:80], None,
              {"dosya": sf.original_name, "yeni": result.new, "tamamlanan": result.filled, "zaten_kayitli": result.same,
               "hatali_satir": len(result.errors), "yan_kayitlar": dict(result.created)})
    db.commit()
    result.saved = True
    return _page(ctx, kind, sf, headers, rows, mapping, result=result, close_all=close_all)
