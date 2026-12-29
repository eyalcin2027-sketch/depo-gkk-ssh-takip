from fastapi import APIRouter, Depends
from sqlalchemy import select

from ..models import User
from ..security import Ctx, get_ctx, hash_password, login_required, validate_password, verify_password
from ..utils import UserError
from ..web import redirect, render
from .common import read_form

router = APIRouter()


@router.get("/giris")
def login_page(ctx: Ctx = Depends(get_ctx)):
    if ctx.user:
        return redirect("/")
    return render(ctx, "login.html", sonra=ctx.request.query_params.get("sonra", "/"))


@router.post("/giris")
async def login(ctx: Ctx = Depends(get_ctx)):
    form = await ctx.request.form()
    username = (form.get("kullanici") or "").strip().lower()
    pw = form.get("parola") or ""
    user = ctx.db.execute(select(User).where(User.username == username)).scalar_one_or_none()
    ctx.db.rollback()
    if not user or not user.is_active or not user.can_login or not verify_password(pw, user.password_hash):
        return render(ctx, "login.html", status_code=401, error="Kullanıcı adı veya parola hatalı.",
                      sonra=form.get("sonra", "/"), kullanici=username)
    ctx.request.session.clear()
    ctx.request.session["uid"] = user.id
    ctx.request.session["pwv"] = user.password_hash[-12:]
    ctx.user = user
    ctx.audit("GIRIS", "user", user.id, user.username)
    ctx.db.commit()
    sonra = form.get("sonra") or "/"
    if not sonra.startswith("/") or sonra.startswith("//"):
        sonra = "/"
    return redirect(sonra)


@router.post("/cikis")
async def logout(ctx: Ctx = Depends(get_ctx)):
    await read_form(ctx)
    ctx.request.session.clear()
    return redirect("/giris")


@router.get("/parola")
def pw_page(ctx: Ctx = Depends(login_required)):
    return render(ctx, "password.html")


@router.post("/parola")
async def pw_change(ctx: Ctx = Depends(login_required)):
    form = await read_form(ctx)
    try:
        if not verify_password(form.get("eski") or "", ctx.user.password_hash):
            raise UserError("Mevcut parola hatalı.")
        if form.get("yeni") != form.get("yeni2"):
            raise UserError("Yeni parolalar birbiriyle aynı değil.")
        validate_password(form.get("yeni"))
        if form.get("yeni") == form.get("eski"):
            raise UserError("Yeni parola mevcut paroladan farklı olmalıdır.")
    except UserError as e:
        return render(ctx, "password.html", error=str(e))
    user = ctx.db.get(User, ctx.user.id)
    user.password_hash = hash_password(form.get("yeni"))
    user.must_change_pw = False
    ctx.audit("PAROLA_DEGISIKLIGI", "user", user.id, user.username)
    ctx.db.commit()
    ctx.request.session["pwv"] = user.password_hash[-12:]
    return redirect("/", ctx.request, "Parolanız değiştirildi.")
