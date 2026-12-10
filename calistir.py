"""Uygulamayı başlatır.

    python calistir.py            -> gerçek veritabanı (data/canli)
    python calistir.py --demo     -> TEST VERİSİ veritabanı (data/demo)
    python calistir.py --port 8080 --host 0.0.0.0
"""
import argparse
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="Ayrı demo veritabanını kullan")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    if a.demo:
        os.environ["DEPO_DATA_DIR"] = str(ROOT / "data" / "demo")
        os.environ["DEPO_DEMO"] = "1"
    import uvicorn
    uvicorn.run("app.main:app", host=a.host, port=a.port, workers=1, proxy_headers=True)
