"""Giriş, çıkış ve parola değiştirme."""
import math
import secrets

from fastapi import APIRouter, Depends
from sqlalchemy import delete, select

from ..koruma import login_limiter, safe_next
from ..models import User, UserSession
from ..security import (Ctx, audit, close_sessions, get_ctx, hash_password, login_required, open_session,
                        validate_password, verify_password)
from ..utils import UserError
from ..web import redirect, render
from .common import read_form

router = APIRouter()
_NO_USER_HASH = hash_password(secrets.token_urlsafe(16))


@router.get("/giris")
def login_page(ctx: Ctx = Depends(get_ctx)):
    if ctx.user:
        return redirect(safe_next(ctx.request.query_params.get("sonra")))
    return render(ctx, "login.html", sonra=safe_next(ctx.request.query_params.get("sonra")))


@router.post("/giris")
async def login(ctx: Ctx = Depends(get_ctx)):
    form = await ctx.request.form()
    username = str(form.get("kullanici") or "").strip().lower()[:80]
    pw = str(form.get("parola") or "")
    sonra = safe_next(str(form.get("sonra") or "/"))
    address = ctx.request.client.host if ctx.request.client else ""

    def refuse(status, error):
        return render(ctx, "login.html", status_code=status, error=error, sonra=sonra, kullanici=username)

    wait = login_limiter.wait_seconds(username, address)
    if wait:
        return refuse(429, f"Çok fazla yanlış deneme yapıldı. {math.ceil(wait / 60)} dakika sonra tekrar deneyin.")
    user = ctx.db.execute(select(User).where(User.username == username)).scalar_one_or_none()
    ctx.db.rollback()
    # Kullanıcı yoksa da aynı hesap yapılır; yanıt süresinden kullanıcı adının var olup olmadığı anlaşılmaz.
    pw_ok = verify_password(pw, user.password_hash if user else _NO_USER_HASH)
    if not (pw_ok and user and user.is_active and user.can_login):
        login_limiter.fail(username, address)
        blocked = login_limiter.wait_seconds(username, address) > 0
        audit(ctx.db, None, "GIRIS_BASARISIZ", "user", user.id if user else None, username,
              note=f"Adres: {address}" + (" · Giriş geçici olarak engellendi" if blocked else ""))
        ctx.db.commit()
        return refuse(401, "Kullanıcı adı veya parola hatalı.")
    login_limiter.success(username, address)
    open_session(ctx.db, ctx.request, user)
    ctx.user = user
    ctx.audit("GIRIS", "user", user.id, user.username, note=f"Adres: {address}")
    ctx.db.commit()
    return redirect(sonra)


@router.post("/cikis")
async def logout(ctx: Ctx = Depends(get_ctx)):
    await read_form(ctx)
    if ctx.user:
        ctx.db.execute(delete(UserSession).where(UserSession.token == ctx.request.session.get("sid")))
        ctx.db.commit()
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
    close_sessions(ctx.db, user.id, keep=ctx.request.session.get("sid"))
    ctx.audit("PAROLA_DEGISIKLIGI", "user", user.id, user.username)
    ctx.db.commit()
    ctx.request.session["pwv"] = user.password_hash[-12:]
    return redirect("/", ctx.request, "Parolanız değiştirildi.")
