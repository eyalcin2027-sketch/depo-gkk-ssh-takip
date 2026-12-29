"""Kullanıcı ve Yetki Yönetimi."""
import re
import secrets

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..models import AuditLog, User, UserPermission
from ..models_servis import ServiceDef, ServiceRegion
from ..permissions import ACTION_ORDER, ACTIONS, PAGES, permission_tree
from ..security import Ctx, Forbidden, close_sessions, hash_password, login_required, validate_password
from ..utils import UserError, clean, fmt_date, parse_date
from ..web import C, Listing, R, badge, link, redirect, render
from .common import get_or_404, read_form
from .servis_aktar import excel_action
from .servis_tanim import options, pick

router = APIRouter()


def perm_set(db, uid):
    return {(p.page_key, p.action) for p in db.execute(select(UserPermission).where(UserPermission.user_id == uid)).scalars()}


def perm_labels(perms):
    return sorted(f"{PAGES[p].title} / {ACTIONS[a]}" for p, a in perms if p in PAGES)


def user_state(u):
    return {"kullanici_adi": u.username, "ad": u.full_name, "yonetici": u.is_admin, "aktif": u.is_active,
            "giris": u.can_login, "ssh_personeli": u.is_ssh_staff, "yalniz_kendi_isleri": u.own_jobs_only,
            "departman": u.department.name if u.department else None, "bolge": u.region.name if u.region else None,
            "telefon": u.phone, "ise_baslama": fmt_date(u.hired_on) if u.hired_on else None}


@router.get("/kullanicilar")
def users(ctx: Ctx = Depends(login_required)):
    ctx.require("kullanicilar")
    lst = Listing(ctx.request, select(User).outerjoin(User.department).outerjoin(User.region),
                  {"ad": User.full_name, "kadi": User.username, "departman": ServiceDef.name, "bolge": ServiceRegion.name,
                   "baslama": User.hired_on}, "ad",
                  [User.full_name, User.username, User.phone, ServiceDef.name, ServiceRegion.name], db=ctx.db)
    rows = []
    for u in lst.items:
        n = len(u.permissions)
        rows.append(R([link(u.full_name, f"/kullanicilar/{u.id}") if ctx.can("kullanicilar", "duzenle") else u.full_name,
                       u.username, u.department.name if u.department else "", u.region.name if u.region else "", u.phone,
                       fmt_date(u.hired_on) if u.hired_on else "", "Yönetici (tüm yetkiler)" if u.is_admin else "Yalnızca kendi işleri" if u.own_jobs_only else f"{n} yetki",
                       "Evet" if u.is_ssh_staff else "Hayır", "Evet" if u.can_login else "Hayır",
                       badge("active", u.is_active)]))
    actions = [("Yeni kullanıcı", "/kullanicilar/yeni", "btn-primary")] if ctx.can("kullanicilar", "olustur") else []
    actions += excel_action(ctx, "kullanicilar")
    if ctx.can("kullanicilar", "duzenle"):
        actions.append(("SSH personel imzaları", "/ssh/imzalar", ""))
    return render(ctx, "list.html", title="Kullanıcı ve Yetki Yönetimi", lst=lst, rows=rows, head_actions=actions,
                  cols=[C("Ad soyad", "ad"), C("Kullanıcı adı", "kadi"), C("Departman", "departman"),
                        C("Bölge", "bolge"), C("Telefon"), C("İşe başlama", "baslama"), C("Yetkiler"), C("SSH personeli"),
                        C("Giriş yapabilir"), C("Durum")], search_ph="Ad, kullanıcı adı, telefon, departman veya bölge",
                  intro="Yetkiler departman veya rol yerine her kullanıcı için sayfa ve işlem bazında ayrı ayrı verilir.")


def _form(ctx, u, perms, token, error=None, values=None):
    logs = []
    if u and u.id:
        logs = ctx.db.execute(select(AuditLog).where(AuditLog.entity_type == "user", AuditLog.entity_id == u.id,
                                                     AuditLog.action_type.in_(["YETKI_DEGISIKLIGI", "KULLANICI_DUZENLEME",
                                                                               "KULLANICI_OLUSTURMA", "OTURUM_KAPATMA"]))
                              .order_by(AuditLog.id.desc()).limit(30)).scalars().all()
    return render(ctx, "user_form.html", title=("Yeni kullanıcı" if not (u and u.id) else f"{u.full_name} – kullanıcı ve yetkiler"),
                  u=u, perms=perms, tree=permission_tree(), action_order=ACTION_ORDER, token=token, error=error,
                  values=values or {}, logs=logs,
                  departments=options(ctx.db, "departman", u.department_id if u else None),
                  regions=options(ctx.db, "region", u.region_id if u else None))


@router.get("/kullanicilar/yeni")
def new_user(ctx: Ctx = Depends(login_required)):
    ctx.require("kullanicilar", "olustur")
    return _form(ctx, None, set(), ctx.new_form_token())


@router.get("/kullanicilar/{uid}")
def edit_user(uid: int, ctx: Ctx = Depends(login_required)):
    ctx.require("kullanicilar", "duzenle")
    u = get_or_404(ctx.db, User, uid)
    return _form(ctx, u, perm_set(ctx.db, uid), ctx.new_form_token())


@router.post("/kullanicilar/{uid}")
async def save_user(uid: str, ctx: Ctx = Depends(login_required)):
    creating = uid == "yeni"
    ctx.require("kullanicilar", "olustur" if creating else "duzenle")
    form = await read_form(ctx)
    db = ctx.db
    me = ctx.user
    u = User() if creating else get_or_404(db, User, int(uid))
    old_perms = set() if creating else perm_set(db, u.id)
    before = None if creating else user_state(u)
    try:
        if creating:
            ctx.claim_form_token(form.get("form_token"))
        if not me.is_admin:
            if not creating and u.is_admin:
                raise Forbidden("Yönetici hesaplarını yalnızca yöneticiler düzenleyebilir.")
            if not creating and u.id == me.id:
                raise Forbidden("Kendi yetkilerinizi değiştiremezsiniz.")
            if form.get("is_admin") == "1":
                raise Forbidden("Yönetici yetkisini yalnızca yöneticiler verebilir.")
        username = clean(form.get("username"), 80).lower()
        if not re.fullmatch(r"[a-z0-9._-]{3,80}", username or ""):
            raise UserError("Kullanıcı adı en az 3 karakter olmalı; yalnızca küçük harf, rakam, nokta, tire ve alt çizgi içerebilir.")
        full_name = clean(form.get("full_name"), 150)
        if not full_name:
            raise UserError("Ad soyad zorunludur.")
        u.username, u.full_name = username, full_name
        u.is_admin = form.get("is_admin") == "1"
        u.is_active = form.get("is_active") == "1" or creating
        u.can_login = form.get("can_login") == "1"
        u.is_ssh_staff = form.get("is_ssh_staff") == "1"
        own_only = form.get("own_jobs_only") == "1"
        if u.own_jobs_only and not own_only and not (me.is_admin or ctx.can("srv.servis")):
            raise Forbidden("Kendiniz bütün işleri göremediğiniz için bu sınırlamayı kaldıramazsınız.")
        u.own_jobs_only = own_only
        u.department_id = pick(db, "departman", form.get("department_id"), "Departman", current=u.department_id)
        u.region_id = pick(db, "region", form.get("region_id"), "Bölge", current=u.region_id)
        u.phone = clean(form.get("phone"), 50)
        u.hired_on = parse_date(form.get("hired_on"), "İşe başlama tarihi", required=False)
        if me.is_admin and u.id == me.id and not (u.is_admin and u.is_active and u.can_login):
            raise UserError("Kendi yönetici yetkinizi, aktifliğinizi veya giriş izninizi kaldıramazsınız.")
        pw = form.get("password") or ""
        if pw:
            validate_password(pw)
            u.password_hash = hash_password(pw)
        elif creating:
            if u.can_login:
                raise UserError("Giriş yapabilecek yeni kullanıcı için parola zorunludur.")
            u.password_hash = hash_password(secrets.token_urlsafe(24))
        new_perms = set()
        for page, action in ((p, a) for p in PAGES for a in ACTION_ORDER):
            if form.get(f"perm__{page}__{action}") == "1" and action in PAGES[page].actions:
                new_perms.add((page, action))
        if not me.is_admin:
            mine = perm_set(db, me.id)
            extra = new_perms - mine - old_perms
            if extra:
                raise Forbidden("Kendinizde olmayan yetkileri başka bir kullanıcıya veremezsiniz.")
        if creating:
            db.add(u)
        db.flush()
        for p, a in old_perms - new_perms:
            db.execute(UserPermission.__table__.delete().where(UserPermission.user_id == u.id,
                                                               UserPermission.page_key == p, UserPermission.action == a))
        for p, a in new_perms - old_perms:
            db.add(UserPermission(user_id=u.id, page_key=p, action=a))
        db.flush()
    except IntegrityError:
        db.rollback()
        return _form(ctx, u if not creating else None, old_perms, form.get("form_token"),
                     "Bu kullanıcı adı zaten kullanılıyor.", dict(form))
    except UserError as e:
        db.rollback()
        return _form(ctx, u if not creating else None, old_perms, form.get("form_token"), str(e), dict(form))
    db.refresh(u)
    after = user_state(u)
    ctx.audit("KULLANICI_OLUSTURMA" if creating else "KULLANICI_DUZENLEME", "user", u.id, u.username, before, after,
              note="Parola değiştirildi" if pw and not creating else "")
    if old_perms != new_perms:
        ctx.audit("YETKI_DEGISIKLIGI", "user", u.id, u.username, {"yetkiler": perm_labels(old_perms)},
                  {"yetkiler": perm_labels(new_perms), "eklenen": perm_labels(new_perms - old_perms),
                   "kaldirilan": perm_labels(old_perms - new_perms)})
    db.commit()
    return redirect(f"/kullanicilar/{u.id}", ctx.request, "Kullanıcı ve yetkiler kaydedildi.")


@router.post("/kullanicilar/{uid}/oturumlar")
async def end_sessions(uid: int, ctx: Ctx = Depends(login_required)):
    """Kaybolan telefon veya ayrılan personel: kullanıcının açık bütün oturumlarını kapatır."""
    ctx.require("kullanicilar", "duzenle")
    await read_form(ctx)
    u = get_or_404(ctx.db, User, uid)
    if u.is_admin and not ctx.user.is_admin:
        raise Forbidden("Yönetici hesaplarını yalnızca yöneticiler düzenleyebilir.")
    mine = u.id == ctx.user.id
    close_sessions(ctx.db, u.id, keep=ctx.request.session.get("sid") if mine else None)
    ctx.audit("OTURUM_KAPATMA", "user", u.id, u.username)
    ctx.db.commit()
    return redirect(f"/kullanicilar/{u.id}", ctx.request,
                    "Bu cihaz dışındaki oturumlarınız kapatıldı." if mine else "Kullanıcının bütün oturumları kapatıldı.")
