"""Veritabanı bağlantısı.

SQLite kullanılırken her işlem `BEGIN IMMEDIATE` ile başlatılır; böylece aynı anda
gelen yazma işlemleri sıraya girer ve miktar hesapları tutarlı kalır.
PostgreSQL'e geçişte DEPO_DATABASE_URL değiştirilmesi yeterlidir; kritik
satırlar ayrıca `with_for_update()` ile kilitlenir.
"""
from contextlib import contextmanager

from sqlalchemy import String, cast, create_engine, event, func
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from . import config
from .utils import fold


class Base(DeclarativeBase):
    pass


def make_engine(url: str):
    is_sqlite = url.startswith("sqlite")
    if is_sqlite:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        eng = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

        @event.listens_for(eng, "connect")
        def _on_connect(dbapi_conn, _):
            dbapi_conn.isolation_level = None  # işlemleri biz yönetiyoruz
            dbapi_conn.create_function("tr_fold", 1, fold, deterministic=True)
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.close()

        @event.listens_for(eng, "begin")
        def _on_begin(conn):
            conn.exec_driver_sql("BEGIN IMMEDIATE")

        return eng
    return create_engine(url, pool_pre_ping=True)


engine = make_engine(config.DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def text_has(col, text):
    """Sütunda metin geçiyor mu (SQLite'ta Türkçe harflere duyarsız; SQLite'ın kendi LIKE'ı İ/ı/ş farkını tanımaz)."""
    if engine.url.get_backend_name() == "sqlite":
        return func.tr_fold(cast(col, String)).contains(fold(text), autoescape=True)
    return cast(col, String).icontains(text, autoescape=True)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
