"""Fieldco raporlarındaki durum geçmişini ve maliyet kalemlerini iş emirlerine aktarır.

    python scripts/fieldco_raporlari.py <rapor.xlsx> ...                    # yalnızca sayar
    python scripts/fieldco_raporlari.py <rapor.xlsx> ... --kaydet           # kaydeder
    python scripts/fieldco_raporlari.py <rapor.xlsx> ... --durum            # Fieldco'da durumu değişmiş servisleri de gösterir (--kaydet ile günceller)

Raporlar: Is_Emri_Listesi_Islem_Detayli_V3, Isemri_Listesi_Parca_Iscilik_Yol (kapalı servisler),
Acik_Is_Emri_Listesi_Islem_Detayli, Açık İş Emri Listesi (parça,işçilik,yol,vs ) (açık servisler).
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
ap.add_argument("--durum", action="store_true", help="servis durumunu ve kapanışı da rapora göre günceller")
ap.add_argument("--kullanici", default="yonetici", help="kayıtları ekleyen olarak görünecek kullanıcı adı")
args = ap.parse_args()

print(f"Veri klasörü: {config.DATA_DIR}")
try:
    reports = [(p, read_report(p)) for p in args.rapor]
except UserError as e:
    sys.exit(str(e))
with SessionLocal() as db:
    user_id = db.execute(select(User.id).where(User.username == args.kullanici)).scalar_one_or_none()
if user_id is None:
    sys.exit(f"Kullanıcı bulunamadı: {args.kullanici}")


def show(result, missing, notes):
    for k, n in result.items():
        print(f"  {k}: {n}")
    if missing:
        print(f"  İş emri bulunamayan {len(missing)} servis: {', '.join(missing)}")
    for x in notes:
        print(f"    {x}")


for path, r in reports:
    print(f"\n{path.name}: {len(r.items)} servis, {sum(map(len, r.items.values()))} kayıt")
    if r.empty or r.repeated:
        print(f"  alınmayan boş kalem: {r.empty}, alınmayan tekrar kalem: {r.repeated}")
    show(*transfer(SessionLocal, user_id, r.kind, r.items, args.kaydet))
if args.durum:
    states = {}
    for _, r in reports:  # iki rapor arasında kapanmış servis ikisinde de olabilir; kapalı olan geçerlidir
        states |= {no: s for no, s in r.states.items() if s[1] or not states.get(no, (None, None))[1]}
    print(f"\nServis durumları: {len(states)} servis")
    show(*transfer(SessionLocal, user_id, "durum", states, args.kaydet))
if not args.kaydet:
    print("\nHiçbir şey kaydedilmedi. Kaydetmek için --kaydet ekleyin.")
