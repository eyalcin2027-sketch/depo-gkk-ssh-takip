"""Uygulama yapılandırması. Ortam değişkenleriyle değiştirilebilir."""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Veritabanı ve dosya klasörü. Test/demo verisi için ayrı bir klasör kullanılır.
DATA_DIR = Path(os.environ.get("DEPO_DATA_DIR", BASE_DIR / "data" / "canli"))
DATABASE_URL = os.environ.get("DEPO_DATABASE_URL", f"sqlite:///{DATA_DIR / 'uygulama.db'}")
UPLOAD_DIR = Path(os.environ.get("DEPO_UPLOAD_DIR", DATA_DIR / "dosyalar"))

# Demo modu: arayüzde "TEST VERİSİ" bandı gösterilir.
DEMO_MODE = os.environ.get("DEPO_DEMO", "0") == "1"


def _secret_key() -> str:
    key = os.environ.get("DEPO_SECRET_KEY")
    if key:
        return key
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    key_file = DATA_DIR / ".gizli_anahtar"
    if not key_file.exists():
        key_file.write_text(secrets.token_hex(32))
    return key_file.read_text().strip()


SECRET_KEY = _secret_key()
SESSION_MAX_AGE = int(os.environ.get("DEPO_OTURUM_SURESI", 60 * 60 * 10))  # 10 saat
SESSION_MAX_DAYS = 30  # kullanılsa bile en geç bu kadar gün sonra yeniden giriş istenir
MIN_PASSWORD = 12  # yeni belirlenen parolalar için; mevcut parolalar geçerli kalır
# İnternetten (Cloudflare üzerinden) gelen istekte açılabilen adresler. "hepsi" yazılırsa bütün site açılır.
EXTERNAL_ACCESS = os.environ.get("DEPO_DIS_ERISIM", "paylas")
TIMEZONE = "Europe/Istanbul"

MAX_UPLOAD_MB = int(os.environ.get("DEPO_MAX_DOSYA_MB", 50))
MAX_VIDEO_MB = int(os.environ.get("DEPO_MAX_VIDEO_MB", 500))  # telefonla çekilen 2-3 dakikalık video
MAX_ZIP_MB = int(os.environ.get("DEPO_MAX_ZIP_MB", 300))
MAX_ZIP_FILES = 2000
PAGE_SIZE = 25
