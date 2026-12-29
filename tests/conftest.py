"""Her test dosyası kendi boş veritabanıyla başlar; dosyalar istenen sırayla veya tek tek çalıştırılabilir."""
import pytest

from tests.test_senaryolar import TMP  # geçici veri klasörünü uygulama yüklenmeden önce ayarlar


@pytest.fixture(scope="module", autouse=True)
def fresh_db():
    from app.db import engine
    from app.main import init_db
    path = engine.url.database
    assert path and path.startswith(TMP), f"Testler yalnızca geçici veritabanında çalışır: {path}"
    engine.dispose()
    with engine.connect() as c:
        raw = c.connection.driver_connection
        raw.commit()
        names = raw.execute("SELECT type, name FROM sqlite_master WHERE type IN ('trigger', 'table') AND name NOT LIKE 'sqlite_%'").fetchall()
        raw.execute("PRAGMA foreign_keys=OFF")
        for kind in ("trigger", "table"):
            for t, n in names:
                if t == kind:
                    raw.execute(f'DROP {kind} "{n}"')
        raw.commit()
    engine.dispose()
    init_db()
