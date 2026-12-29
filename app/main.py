"""Uygulama giriş noktası."""
import secrets
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import config
from .db import Base, SessionLocal, engine
from .koruma import ExternalAccessMiddleware, SchemeSessionMiddleware, SecurityHeadersMiddleware
from .models import DB_TRIGGERS_SQLITE, AuditLog, User, UserPermission
from .models_servis import WORK_INDEX, seed_defs
from .security import DuplicateSubmit, Forbidden, MustChangePassword, NotLoggedIn, get_ctx, hash_password
from .utils import UserError
from .web import redirect, render


# Sonradan eklenen sütunlar: mevcut veritabanlarına veri kaybı olmadan eklenir.
NEW_COLUMNS = [
    ("products", "unit", "VARCHAR(30) NOT NULL DEFAULT ''"),
    ("purchase_lines", "prior_received_qty", "NUMERIC(18, 3) NOT NULL DEFAULT 0"),
    *[("products", col, f"{typ} NOT NULL DEFAULT ''") for col, typ in (
        ("category", "VARCHAR(50)"), ("device", "VARCHAR(200)"), ("brand", "VARCHAR(200)"), ("features", "TEXT"),
        ("currency", "VARCHAR(10)"), ("labor", "VARCHAR(200)"))],
    ("products", "buy_price", "NUMERIC(18, 4)"),
    ("products", "sell_price", "NUMERIC(18, 4)"),
    ("ssh_receipts", "order_id", "INTEGER REFERENCES srv_orders(id)"),
    ("ssh_receipts", "ready_at", "DATETIME" if engine.url.get_backend_name() == "sqlite" else "TIMESTAMP"),
    ("ssh_receipts", "ready_by", "INTEGER REFERENCES users(id)"),
    ("material_shipments", "request_id", "INTEGER REFERENCES srv_part_requests(id)"),
    ("srv_machines", "serial_no2", "VARCHAR(150) NOT NULL DEFAULT ''"),
    *[("srv_machines", col, "DATE") for col in ("warranty_start", "elec_warranty_start", "elec_warranty_end")],
    *[("srv_orders", col, "DATETIME" if engine.url.get_backend_name() == "sqlite" else "TIMESTAMP") for col in ("visit_start", "visit_end")],
    ("srv_orders", "ext_no", "VARCHAR(50) NOT NULL DEFAULT ''"),
    ("srv_work_sessions", "finished_at", "DATETIME" if engine.url.get_backend_name() == "sqlite" else "TIMESTAMP"),
    ("srv_labors", "auto_montaj", "VARCHAR(10) NOT NULL DEFAULT ''"),
    ("srv_labors", "group_code", "VARCHAR(50) NOT NULL DEFAULT ''"),
    *[("srv_labors", col, "NUMERIC(18, 4)") for col in ("extra_price", "vat", "cost_price")],
    ("stored_files", "note", "TEXT NOT NULL DEFAULT ''"),
    ("customer_locations", "email", "VARCHAR(200) NOT NULL DEFAULT ''"),
    ("customer_locations", "extension", "VARCHAR(20) NOT NULL DEFAULT ''"),
    ("users", "department_id", "INTEGER REFERENCES srv_defs(id)"),
    ("users", "region_id", "INTEGER REFERENCES srv_regions(id)"),
    ("users", "phone", "VARCHAR(50) NOT NULL DEFAULT ''"),
    ("users", "hired_on", "DATE"),
    *[("users", col, "BOOLEAN NOT NULL DEFAULT " + ("0" if engine.url.get_backend_name() == "sqlite" else "FALSE"))
      for col in ("own_jobs_only", "must_change_pw")],
    *[("customers", col, f"{typ} NOT NULL DEFAULT ''") for col, typ in (
        ("mobile", "VARCHAR(50)"), ("email", "VARCHAR(200)"), ("city", "VARCHAR(60)"), ("district", "VARCHAR(80)"),
        ("neighborhood", "VARCHAR(120)"), ("address", "TEXT"), ("postal_code", "VARCHAR(20)"), ("gps", "VARCHAR(100)"),
        ("party_type", "VARCHAR(30)"))],
]


def _add_missing_columns():
    from sqlalchemy import inspect as sa_inspect
    with engine.begin() as conn:
        insp = sa_inspect(conn)
        for table, col, ddl in NEW_COLUMNS:
            if col not in {c["name"] for c in insp.get_columns(table)}:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        conn.exec_driver_sql("DROP INDEX IF EXISTS ux_srv_work_open")  # işte tek kişi çalışabilir kuralı; yerine kişi başına kural geçti
        WORK_INDEX.create(conn, checkfirst=True)


def _merge_page_perms(db, old, new):
    """Kaldırılan sayfanın yetkilerini, birleştirildiği sayfaya taşır (ikinci çalıştırmada yapacak iş kalmaz)."""
    rows = db.execute(select(UserPermission).where(UserPermission.page_key == old)).scalars().all()
    for p in rows:
        has = select(UserPermission.id).where(UserPermission.user_id == p.user_id, UserPermission.page_key == new,
                                              UserPermission.action == p.action)
        if db.execute(has).first():
            db.delete(p)
        else:
            p.page_key = new
        db.add(AuditLog(username="sistem", action_type="YETKI_DEGISIKLIGI", entity_type="user", entity_id=p.user_id, record_no=p.user.username,
                        note=f"Sayfa birleştirildi: {old} ({p.action}) yetkisi {new} sayfasına taşındı"))
    db.commit()


def init_db():
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(engine)
    _add_missing_columns()
    if engine.url.get_backend_name() == "sqlite":
        with engine.begin() as conn:
            for t in DB_TRIGGERS_SQLITE:
                conn.exec_driver_sql(t)
    db = SessionLocal()
    try:
        if db.execute(select(User.id).limit(1)).first() is None:
            import os
            pw = os.environ.get("DEPO_ILK_PAROLA") or secrets.token_urlsafe(9)
            db.add(User(username="yonetici", full_name="Sistem Yöneticisi", password_hash=hash_password(pw),
                        is_admin=True))
            db.commit()
            f = config.DATA_DIR / "ilk_yonetici_parolasi.txt"
            f.write_text(f"Kullanıcı adı: yonetici\nParola: {pw}\nİlk girişten sonra parolayı değiştirip bu dosyayı silin.\n",
                         encoding="utf-8")
        else:
            db.rollback()
        seed_defs(db)
        _merge_page_perms(db, "ssh.personel", "ssh.gelen")
    finally:
        db.close()


def create_app():
    init_db()
    app = FastAPI(title="Depo, Gelen-Giden, GKK ve SSH Yönetim Sistemi", docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.add_middleware(SchemeSessionMiddleware, secret_key=config.SECRET_KEY, session_cookie="depo_oturum",
                       max_age=config.SESSION_MAX_AGE, same_site="lax")
    app.add_middleware(ExternalAccessMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")

    from .routes import (export, auth, dashboard, definitions, excel, purchase, returns, gkk, docs, ssh,
                         outgoing, paylas, reports, users, audit_log, settings, files, servis, servis_aktar, servis_imza, servis_istek, servis_musteri, servis_stok, servis_tanim)
    for m in (export, auth, dashboard, definitions, excel, purchase, returns, gkk, docs, ssh, outgoing,
              paylas, reports, users, audit_log, settings, files, servis, servis_aktar, servis_imza, servis_istek, servis_musteri, servis_stok, servis_tanim):
        app.include_router(m.router)

    def _wants_json(request):
        return request.url.path.startswith("/api/") or "application/json" in request.headers.get("accept", "")

    def _ctx(request):
        return get_ctx(request, SessionLocal())

    @app.exception_handler(NotLoggedIn)
    async def _nl(request: Request, exc):
        if _wants_json(request):
            return JSONResponse({"hata": "Oturum açmanız gerekiyor."}, status_code=401)
        return redirect(f"/giris?sonra={request.url.path}")

    @app.exception_handler(MustChangePassword)
    async def _pw(request: Request, exc):
        msg = "Devam etmek için önce kendi parolanızı belirleyin."
        if _wants_json(request):
            return JSONResponse({"hata": msg}, status_code=403)
        return redirect("/parola", request, msg, "warning")

    @app.exception_handler(Forbidden)
    async def _fb(request: Request, exc: Forbidden):
        if _wants_json(request):
            return JSONResponse({"hata": exc.msg}, status_code=403)
        ctx = _ctx(request)
        try:
            return render(ctx, "error.html", status_code=403, title="Yetkisiz işlem", message=exc.msg)
        finally:
            ctx.db.close()

    @app.exception_handler(DuplicateSubmit)
    async def _dup(request: Request, exc):
        msg = "Bu işlem zaten kaydedildi. Aynı işlem ikinci kez yapılmadı."
        if _wants_json(request):
            return JSONResponse({"hata": msg}, status_code=409)
        return redirect(request.headers.get("referer") or "/", request, msg, "warning")

    @app.exception_handler(StaleDataError)
    async def _stale(request: Request, exc):
        msg = "Bu kayıt siz işlem yaparken başka bir kullanıcı tarafından değiştirildi. Lütfen sayfayı yenileyip tekrar deneyin."
        if _wants_json(request):
            return JSONResponse({"hata": msg}, status_code=409)
        return redirect(request.headers.get("referer") or "/", request, msg, "error")

    @app.exception_handler(UserError)
    async def _ue(request: Request, exc: UserError):
        if _wants_json(request):
            return JSONResponse({"hata": str(exc)}, status_code=400)
        return redirect(request.headers.get("referer") or "/", request, str(exc), "error")

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc):
        if _wants_json(request):
            return JSONResponse({"hata": "İstek işlenemedi."}, status_code=exc.status_code)
        ctx = _ctx(request)
        try:
            title = "Sayfa bulunamadı" if exc.status_code == 404 else "İstek işlenemedi"
            return render(ctx, "error.html", status_code=exc.status_code, title=title,
                          message="Aradığınız sayfa veya kayıt bulunamadı." if exc.status_code == 404 else str(exc.detail))
        finally:
            ctx.db.close()

    return app


app = create_app()
