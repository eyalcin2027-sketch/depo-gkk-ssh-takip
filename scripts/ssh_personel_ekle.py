"""Fieldco servis listesinde adı geçen ama sitede kayıtlı olmayan personeli SSH personeli kullanıcısı olarak açar ve servislerine bağlar.

    python scripts/ssh_personel_ekle.py --liste personel.csv              # yalnızca sayar, adları personel.csv dosyasına yazar
    python scripts/ssh_personel_ekle.py --liste personel.csv --kaydet     # personel.csv'deki kararlara göre ekler ve bağlar

Servis listesi, siteye yüklenmiş dosyalardan okunur (başka dosya: --excel yol.xlsx).
personel.csv'de "Eklenecek ad" sütunu düzeltilebilir: boş bırakılan ad atlanır, iki satıra aynı ad yazılırsa ikisi tek kişi olur,
sitede kayıtlı birinin adı yazılırsa yeni kullanıcı açılmaz, servisler ona bağlanır. "Kullanıcı adı" ve diğer sütunlar bilgi içindir.
İlk parolalar ekrana yazılmaz; veri klasöründeki ssh_personel_ilk_parolalar_*.xlsx dosyasındadır. Herkes ilk girişte parolasını değiştirir.
Virgülle ayrılmış iki ad iki ayrı kişidir, servis ikisine birden bağlanır. Birim adlarında (SSH Marmara, SSH Merkez, Yönetim) personel boş kalır.
Önce yedek alın. Yeniden çalıştırılabilir; mevcut kullanıcıların parolası ve yetkileri değişmez, elle başka birine atanmış işe dokunulmaz.
"""
import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import Workbook
from sqlalchemy import select

from app import config
from app.db import SessionLocal
from app.models import User
from app.services.personel_aktarim import HEADERS, apply, plan, staff_by_service
from app.utils import UserError, name_key

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ap = argparse.ArgumentParser()
ap.add_argument("--liste", type=Path, required=True)
ap.add_argument("--excel", type=Path, nargs="+", default=[])
ap.add_argument("--kaydet", action="store_true")
ap.add_argument("--kullanici", default="yonetici", help="kayıtları ekleyen olarak görünecek kullanıcı adı")
args = ap.parse_args()
print(f"Veri klasörü: {config.DATA_DIR}")


def count(db):
    by_no, used = staff_by_service(db, args.excel)
    for name, header, n in used:
        print(f"Okunan: {name}, personel sütunu: {header}, {n} satır")
    rows = plan(db, by_no)
    if args.liste.exists():
        raise UserError(f"{args.liste} zaten var. Üzerine yazılmadı; başka bir ad verin.")
    with args.liste.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, delimiter=";").writerows([HEADERS, *rows])
    print(f"\nBağlanacak {len(rows)} ad, {sum(r[1] for r in rows)} servis bağı ({sum(r[2] for r in rows)} açık; iki adlı servis iki kişide de sayılır):")
    for name, n, n_open, _, login, note in rows:
        print(f"  {name} | {n} servis, {n_open} açık | {login}{' | ' + note if note else ''}")
    print(f"\nHiçbir şey kaydedilmedi. Kararlar için liste: {args.liste}")


def save(db):
    if not args.liste.exists():
        raise UserError(f"Karar listesi bulunamadı: {args.liste}. Önce --kaydet olmadan çalıştırın.")
    with args.liste.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    if not rows or not {HEADERS[0], HEADERS[3]} <= set(rows[0]):
        raise UserError("Karar listesinin sütunları tanınmadı.")
    actor = db.execute(select(User).where(User.username == args.kullanici)).scalar_one_or_none()
    if actor is None:
        raise UserError(f"Kullanıcı bulunamadı: {args.kullanici}")
    new, linked, skipped = apply(db, actor, staff_by_service(db, args.excel)[0], {name_key(r[HEADERS[0]]): r[HEADERS[3]] or "" for r in rows})
    out = None
    if new:
        out = config.DATA_DIR / f"ssh_personel_ilk_parolalar_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
        wb = Workbook()
        ws = wb.active
        ws.append(["Ad soyad", "Kullanıcı adı", "İlk parola"])
        for u, pw in new:
            ws.append([u.full_name, u.username, pw])
        for col in "ABC":
            ws.column_dimensions[col].width = 32
        wb.save(out)
    try:
        db.commit()
    except BaseException:
        if out:
            out.unlink(missing_ok=True)
        raise
    print(f"Eklenen kullanıcı: {len(new)}")
    for name, n in linked.items():
        print(f"  {name}: {n} servis bağlandı")
    if skipped:
        print(f"Atlanan: {', '.join(skipped)}")
    if out:
        print(f"İlk parolalar: {out}\nParolaları dağıttıktan sonra bu dosyayı silin.")


with SessionLocal() as session:
    try:
        (save if args.kaydet else count)(session)
    except UserError as e:
        session.rollback()
        sys.exit(str(e))
