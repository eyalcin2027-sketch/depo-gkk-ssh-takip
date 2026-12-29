"""SSH servis verilerini temizler (Fieldco'dan yeniden aktarım öncesi).

    python scripts/ssh_temizle.py                                        # yalnızca sayar, hiçbir şey değiştirmez
    python scripts/ssh_temizle.py --urunler --musteriler --stok          # seçilen grupları da katarak sayar
    python scripts/ssh_temizle.py --urunler --musteriler --kaydet        # temizler
    python scripts/ssh_temizle.py --bagla <klasör>/kabul_baglari.json    # yeniden aktarımdan sonra depo kabullerini iş emrine bağlar (--kaydet ile)

Her zaman: iş emirleri, satırları, durum geçmişi, dosyaları ve müşteri imzaları. Depo kayıtları, kullanıcılar, SSH personel
imzaları, servis tanımları, ürün listesi ve işlem geçmişi hiçbir seçenekle silinmez. Depo kaydında kullanılan müşteri kalır.
--kaydet önce veri klasöründe ssh_temizlik_<tarih> klasörü açar: veritabanının kopyası ve kaldırılan dosyalar oradadır.
Geri almak için siteyi durdurup bu klasördeki uygulama.db ve dosyalar klasörünü yerine koyun.
Site durdurulmuşken çalıştırın.
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select

from app import config
from app.db import SessionLocal
from app.models import User
from app.services.ssh_temizlik import GROUPS, LABELS, clean, missing_columns, relink

ap = argparse.ArgumentParser()
for g, label in GROUPS.items():
    ap.add_argument(f"--{g}", action="store_true", help=f"{label} de temizlenir")
ap.add_argument("--kaydet", action="store_true")
ap.add_argument("--bagla", type=Path)
ap.add_argument("--kullanici", default="yonetici", help="işlem geçmişinde görünecek kullanıcı adı")
args = ap.parse_args()

print(f"Veri klasörü: {config.DATA_DIR}")
with SessionLocal() as db:
    if missing_columns(db):
        sys.exit("Veritabanı bu sürümle henüz açılmamış. Önce siteyi bu sürümle bir kez başlatın.")
    user_id = db.execute(select(User.id).where(User.username == args.kullanici)).scalar_one_or_none()
if user_id is None:
    sys.exit(f"Kullanıcı bulunamadı: {args.kullanici}")
if args.bagla:
    done, missing = relink(SessionLocal, user_id, args.bagla, args.kaydet)
    print(f"İş emrine bağlanan depo kabulü: {done}" + (f"\nServisi bulunamayan: {', '.join(missing)}" if missing else ""))
else:
    count, cut, manual, left, folder = clean(SessionLocal, user_id, [g for g in GROUPS if getattr(args, g)], args.kaydet, f"{datetime.now():%Y%m%d_%H%M%S}")
    print("\nSilinen:")
    for t, n in count.items():
        print(f"  {LABELS.get(t, t)}: {n}")
    print("\nDuran, yalnızca iş emri bağı kopan:")
    for t, n in cut.items():
        print(f"  {'SSH kabulü' if t == 'ssh_receipts' else LABELS.get(t, t)}: {n}")
    print("\nTemizlikten sonra kalan:")
    for t, n in left.items():
        print(f"  {'SSH kabulü' if t == 'ssh_receipts' else LABELS.get(t, t)}: {n}")
    print("\nFieldco'dan geri gelmeyebilecek kayıtlar (temizlikten önce kontrol edin):")
    for label, items in manual.items():
        print(f"  {label}: {len(items)}")
        for x in items:
            print(f"    {x}")
    if args.kaydet:
        print(f"\nYedek ve kaldırılan dosyalar: {folder}")
if not args.kaydet:
    print("\nHiçbir şey değişmedi. Uygulamak için --kaydet ekleyin.")
