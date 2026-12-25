"""SSH personelinin servis formunda kullanılan imzası. İmza yalnızca o personelin atandığı iş emirlerinde görünür."""
from fastapi import APIRouter, Depends
from sqlalchemy import select

from ..files import attach_pending
from ..models import User
from ..models_servis import StaffSignature
from ..security import Ctx, Forbidden, login_required
from ..utils import UserError
from ..web import redirect, render
from .common import get_or_404, read_form

router = APIRouter()


def can_set_signature(ctx, u):
    """Personel kendi imzasını, kullanıcı düzenleme yetkisi olan herkesinkini kaydeder; yöneticininkini yalnızca yönetici."""
    return u.id == ctx.user.id or (ctx.can("kullanicilar", "duzenle") and (ctx.user.is_admin or not u.is_admin))


@router.get("/ssh/imzalar")
def signatures(ctx: Ctx = Depends(login_required)):
    ctx.require_any([("srv.servis", "goruntule"), ("kullanicilar", "duzenle")])
    staff = ctx.db.execute(select(User).where(User.is_ssh_staff.is_(True), User.is_active.is_(True)).order_by(User.full_name)).scalars()
    signs = {s.user_id: s for s in ctx.db.execute(select(StaffSignature)).scalars()}
    return render(ctx, "servis_imza.html", title="SSH Personel İmzaları", staff=[(u, signs.get(u.id)) for u in staff if can_set_signature(ctx, u)])


@router.post("/ssh/imzalar/{uid}")
async def signature_save(uid: int, ctx: Ctx = Depends(login_required)):
    ctx.require_any([("srv.servis", "goruntule"), ("kullanicilar", "duzenle")])
    form = await read_form(ctx)
    db = ctx.db
    u = get_or_404(db, User, uid)
    if not can_set_signature(ctx, u):
        raise Forbidden()
    try:
        if not (u.is_ssh_staff and u.is_active):
            raise UserError("İmza yalnızca aktif SSH personeline eklenir.")
        if not form.get("imza"):
            raise UserError("Önce imza fotoğrafını yükleyin.")
        sf = attach_pending(db, form.get("imza"), "personel_imza", ctx.user.id, "user", u.id, required=True)
        old = db.get(StaffSignature, u.id)
        before = {"dosya": old.file_id} if old else None
        if old:
            old.file_id = sf.id
        else:
            db.add(StaffSignature(user_id=u.id, file_id=sf.id))
        ctx.audit("PERSONEL_IMZASI", "user", u.id, u.username, before, {"dosya": sf.id})
        db.commit()
    except UserError as e:
        db.rollback()
        return redirect("/ssh/imzalar", ctx.request, str(e), "error")
    return redirect("/ssh/imzalar", ctx.request, f"{u.full_name} imzası kaydedildi.")
