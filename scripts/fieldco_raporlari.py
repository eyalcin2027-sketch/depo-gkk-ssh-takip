"""Fieldco raporlarındaki durum geçmişini ve maliyet kalemlerini iş emirlerine aktarır.

    python scripts/fieldco_raporlari.py Is_Emri_Listesi_Islem_Detayli_V3.xlsx Isemri_Listesi_Parca_Iscilik_Yol.xlsx            # yalnızca sayar
    python scripts/fieldco_raporlari.py Is_Emri_Listesi_Islem_Detayli_V3.xlsx Isemri_Listesi_Parca_Iscilik_Yol.xlsx --kaydet   # kaydeder

Önce servis listesi aktarılmış olmalıdır (kayıtlar "Aktarılan servis no" ile eşleşir). Yeniden çalıştırılabilir.
Kaydederken veritabanı birkaç saniye kilitlenir.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select

from app import config
from app.db import SessionLocal
from app.models import User
from app.services.fieldco_rapor import read_report, transfer
from app.utils import UserError

ap = argparse.ArgumentParser()
ap.add_argument("rapor", type=Path, nargs="+")
ap.add_argument("--kaydet", action="store_true")
ap.add_argument("--kullanici", default="yonetici", help="kayıtları ekleyen olarak görünecek kullanıcı adı")
args = ap.parse_args()

print(f"Veri klasörü: {config.DATA_DIR}")
try:
    reports = [(p, *read_report(p)) for p in args.rapor]
except UserError as e:
    sys.exit(str(e))
with SessionLocal() as db:
    user_id = db.execute(select(User.id).where(User.username == args.kullanici)).scalar_one_or_none()
if user_id is None:
    sys.exit(f"Kullanıcı bulunamadı: {args.kullanici}")
for path, kind, report, empty in reports:
    result, missing = transfer(SessionLocal, user_id, kind, report, args.kaydet)
    print(f"\n{path.name}: {len(report)} servis, {sum(map(len, report.values()))} kayıt" + (f", {empty} boş kalem alınmadı" if empty else ""))
    for k, n in result.items():
        print(f"  {k}: {n}")
    if missing:
        print(f"  İş emri bulunamayan {len(missing)} servis: {', '.join(missing)}")
if not args.kaydet:
    print("\nHiçbir şey kaydedilmedi. Kaydetmek için --kaydet ekleyin.")
