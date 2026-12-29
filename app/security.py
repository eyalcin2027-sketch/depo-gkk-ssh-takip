"""Giriş, yetki kontrolü, CSRF, çift gönderim engeli ve işlem geçmişi."""
import hashlib
import hmac
import secrets
from datetime import timedelta

from fastapi import Depends, Request
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import config
from .db import get_db
from .models import AuditLog, FormToken, User, UserPermission, UserSession, utcnow
from .permissions import PermissionSet, PAGES
from .utils import UserError, jdump


# ------------------------------------------------------------------ parola
def hash_password(pw: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 260_000)
    return f"pbkdf2${salt}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 260_000)
    return hmac.compare_digest(dk.hex(), h)


def validate_password(pw: str):
    if len(pw or "") < config.MIN_PASSWORD:
        raise UserError(f"Parola en az {config.MIN_PASSWORD} karakter olmalıdır.")


# ------------------------------------------------------------------ oturum
def _session_limit():
    return utcnow() - timedelta(days=config.SESSION_MAX_DAYS)


def open_session(db, request, user):
    """Yeni oturum açar; çağıran commit eder."""
    db.execute(delete(UserSession).where(UserSession.created_at < _session_limit()))
    sid = secrets.token_urlsafe(32)
    db.add(UserSession(token=sid, user_id=user.id))
    request.session.clear()
    request.session.update(uid=user.id, sid=sid, pwv=user.password_hash[-12:])


def close_sessions(db, user_id, keep=None):
    """Kullanıcının oturumlarını kapatır (keep: açık kalacak oturum). Çağıran commit eder."""
    db.execute(delete(UserSession).where(UserSession.user_id == user_id, UserSession.token != (keep or "")))


def session_valid(db, request, user):
    row = db.get(UserSession, request.session.get("sid") or "")
    return bool(row and row.user_id == user.id and row.created_at >= _session_limit())


# ------------------------------------------------------------------ hatalar
class NotLoggedIn(Exception):
    pass


class Forbidden(Exception):
    def __init__(self, msg="Bu sayfa veya işlem için yetkiniz bulunmuyor."):
        self.msg = msg


class MustChangePassword(Exception):
    pass


class DuplicateSubmit(Exception):
    pass


# ------------------------------------------------------------------ bağlam
class Ctx:
    """Her istekte kullanıcı, yetkiler ve veritabanı oturumu."""

    def __init__(self, request: Request, db: Session, user: User | None):
        self.request = request
        self.db = db
        self.user = user
        perms = []
        if user:
            perms = db.execute(select(UserPermission.page_key, UserPermission.action)
                               .where(UserPermission.user_id == user.id)).all()
        self.perms = PermissionSet(user, [tuple(p) for p in perms])
        self.page_key = None  # sayfanın yetki anahtarı (Excel'e aktarma yetkisi için)

    @property
    def own_only(self):
        """Kullanıcı yalnızca kendisine atanan iş emirlerini mi görür?"""
        return self.perms.own_only

    def sees_order(self, order_id):
        """İş emri bu kullanıcıya açık mı? Yalnızca atanan işleri gören personelde her istekte veritabanından bakılır."""
        if not self.own_only:
            return True
        from .models_servis import ServiceOrder, assigned_to
        return order_id is not None and self.db.execute(
            select(ServiceOrder.id).where(ServiceOrder.id == order_id, assigned_to(self.user.id))).first() is not None

    def can(self, page, action="goruntule"):
        return self.perms.can(page, action)

    def require(self, page, action="goruntule"):
        if not self.user:
            raise NotLoggedIn()
        if page not in PAGES or not self.perms.can(page, action):
            raise Forbidden()
        if self.page_key is None:
            self.page_key = page

    def require_any(self, pairs):
        if not self.user:
            raise NotLoggedIn()
        ok = [p for p, a in pairs if self.perms.can(p, a)]
        if not ok:
            raise Forbidden()
        if self.page_key is None:
            self.page_key = ok[0]

    def can_export(self):
        """Ekrandaki listeyi Excel'e aktarma: sayfanın "Rapor / Excel indirme" yetkisi."""
        return bool(self.user and self.page_key and self.perms.can(self.page_key, "rapor"))

    # ---- CSRF
    @property
    def csrf(self):
        tok = self.request.session.get("csrf")
        if not tok:
            tok = secrets.token_urlsafe(32)
            self.request.session["csrf"] = tok
        return tok

    def check_csrf(self, form_value: str | None):
        header = self.request.headers.get("x-csrf-token")
        sent = form_value or header
        if not sent or not hmac.compare_digest(sent, self.request.session.get("csrf", "")):
            raise Forbidden("Oturum doğrulaması başarısız. Sayfayı yenileyip tekrar deneyin.")

    # ---- çift gönderim
    def new_form_token(self):
        return secrets.token_urlsafe(24)

    def claim_form_token(self, token: str | None):
        """Aynı form anahtarı ikinci kez kullanılırsa DuplicateSubmit fırlatır.

        Anahtar, işlemle aynı veritabanı işlemi içinde kaydedilir; işlem hata
        verirse anahtar da geri alınır ve kullanıcı formu düzeltip tekrar gönderebilir.
        """
        if not token:
            raise UserError("Form anahtarı eksik. Sayfayı yenileyip tekrar deneyin.")
        if self.db.get(FormToken, token) is not None:
            raise DuplicateSubmit()
        self.db.add(FormToken(token=token, user_id=self.user.id))
        try:
            self.db.flush()
        except IntegrityError:
            self.db.rollback()
            raise DuplicateSubmit()

    # ---- işlem geçmişi
    def audit(self, action_type, entity_type="", entity_id=None, record_no="", before=None, after=None, note=""):
        audit(self.db, self.user, action_type, entity_type, entity_id, record_no, before, after, note)


def audit(db, user, action_type, entity_type="", entity_id=None, record_no="", before=None, after=None, note=""):
    db.add(AuditLog(
        user_id=user.id if user else None,
        username=(user.full_name if user else "Sistem"),
        action_type=action_type, entity_type=entity_type, entity_id=entity_id,
        record_no=record_no or "",
        before_json=jdump(before) if before is not None else None,
        after_json=jdump(after) if after is not None else None,
        note=note or "",
    ))


def get_ctx(request: Request, db: Session = Depends(get_db)) -> Ctx:
    uid = request.session.get("uid")
    user = None
    if uid:
        user = db.get(User, uid)
        if user and (not user.is_active or not user.can_login
                     or request.session.get("pwv") != user.password_hash[-12:]
                     or not session_valid(db, request, user)):
            request.session.clear()
            user = None
    db.rollback()  # okuma işlemini kapat
    ctx = Ctx(request, db, user)
    db.rollback()
    return ctx


def login_required(ctx: Ctx = Depends(get_ctx)) -> Ctx:
    if not ctx.user:
        raise NotLoggedIn()
    if ctx.user.must_change_pw and ctx.request.url.path != "/parola":
        raise MustChangePassword()
    return ctx
