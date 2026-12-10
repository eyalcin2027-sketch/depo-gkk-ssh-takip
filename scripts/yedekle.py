"""Veritabanını ve yüklenen dosyaları zaman damgalı ZIP olarak yedekler.

    python scripts/yedekle.py [hedef_klasör]

Uygulama çalışırken de güvenle kullanılabilir (SQLite yedekleme API'si).
Windows Görev Zamanlayıcı ile her gece çalıştırılması önerilir.
"""
import os
import sqlite3
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("DEPO_DATA_DIR", ROOT / "data" / "canli"))
target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "yedekler"
target.mkdir(parents=True, exist_ok=True)
stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
out = target / f"yedek_{stamp}.zip"
with tempfile.TemporaryDirectory() as tmp:
    db_copy = Path(tmp) / "uygulama.db"
    src = sqlite3.connect(DATA / "uygulama.db")
    dst = sqlite3.connect(db_copy)
    src.backup(dst)
    dst.close()
    src.close()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(db_copy, "uygulama.db")
        files = DATA / "dosyalar"
        if files.exists():
            for p in files.rglob("*"):
                if p.is_file() and "zip_inceleme" not in p.parts:
                    zf.write(p, Path("dosyalar") / p.relative_to(files))
        key = DATA / ".gizli_anahtar"
        if key.exists():
            zf.write(key, ".gizli_anahtar")
print("Yedek oluşturuldu:", out)
