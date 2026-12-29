"""Fieldco'daki resim, video, belge ve imzaları iş emirlerinin Dosya sekmesine aktarır.

    python scripts/fieldco_dosyalari.py fieldco_dosya_listesi.csv              # yalnızca sayar, hiçbir şey kaydetmez
    python scripts/fieldco_dosyalari.py fieldco_dosya_listesi.csv --kaydet     # indirir ve kaydeder

Önce servis listesi aktarılmış olmalıdır (dosyalar "Aktarılan servis no" ile eşleşir). Site çalışırken kullanılabilir;
yarıda kalırsa yeniden çalıştırın, aktarılmış dosyalar atlanır.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
from sqlalchemy import select

from app import config
from app.db import SessionLocal
from app.models import User
from app.services.fieldco_dosya import http_fetch, read_list, transfer

ap = argparse.ArgumentParser()
ap.add_argument("liste", type=Path)
ap.add_argument("--kaydet", action="store_true")
ap.add_argument("--kullanici", default="yonetici", help="dosyaları ekleyen olarak görünecek kullanıcı adı")
args = ap.parse_args()

with SessionLocal() as db:
    user_id = db.execute(select(User.id).where(User.username == args.kullanici)).scalar_one_or_none()
if user_id is None:
    sys.exit(f"Kullanıcı bulunamadı: {args.kullanici}")
items = read_list(args.liste)
print(f"Veri klasörü: {config.DATA_DIR}\nListede {len(items)} dosya var.")
with httpx.Client(timeout=120, follow_redirects=False) as client:
    result, missing, errors = transfer(SessionLocal, user_id, items, http_fetch(client), args.kaydet)
for k, n in result.items():
    print(f"{k}: {n}")
if missing:
    print(f"İş emri bulunamayan: {sum(missing.values())} dosya, servis no: {', '.join(sorted(missing))}")
for e in errors:
    print("HATA", e)
sys.exit(1 if errors else 0)
