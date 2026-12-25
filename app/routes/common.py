"""Rotalar için ortak yardımcılar."""
from fastapi import HTTPException

from ..security import Ctx
from ..utils import get_setting


async def read_form(ctx: Ctx, max_fields=1000):
    form = await ctx.request.form(max_fields=max_fields)
    ctx.check_csrf(form.get("csrf"))
    return form


def get_or_404(db, model, id_):
    obj = db.get(model, id_)
    if obj is None:
        raise HTTPException(404)
    return obj


def choices(db):
    return {
        "gelis": get_setting(db, "gelis_sekilleri"),
        "gonderim": get_setting(db, "gonderim_sekilleri"),
        "birimler": get_setting(db, "olcu_birimleri"),
        "para": get_setting(db, "para_birimleri"),
    }


def check_choice(value, allowed, field):
    from ..utils import UserError
    if value not in allowed:
        raise UserError(f"{field} listeden seçilmelidir.")
    return value
