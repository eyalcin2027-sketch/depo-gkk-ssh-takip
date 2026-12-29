"""Bir servis merkezinin (Servisler (Bölgeler)) servis formunda görünen unvan ve adresini doldurur. Dolu alanların üstüne yazmaz.

    python scripts/servis_adresi.py --ad FABRİKA --firma "..." --adres "..." --ilce "..." --il "..."             # yalnızca gösterir
    python scripts/servis_adresi.py --ad FABRİKA --firma "..." --adres "..." --ilce "..." --il "..." --kaydet    # yazar

Adresi dolu olan kayda hiç dokunulmaz (eski ve yeni adres karışmasın); siteden düzenlenir. Önce yedek alın.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select

from app import config
from app.db import SessionLocal
from app.models_servis import ServiceRegion
from app.security import audit
from app.utils import UserError, name_key

LABELS = {"company": "Firma", "address": "Adres", "district": "İlçe", "city": "İl"}


def fill(db, name, values):
    """(yazılan alanlar, dolu olduğu için bırakılan alanlar)"""
    found = [r for r in db.execute(select(ServiceRegion)).scalars() if name_key(r.name) == name_key(name)]
    if not found:
        raise UserError(f"Servis merkezi bulunamadı: {name}")
    reg = found[0]
    values = {k: v.strip() for k, v in values.items() if v and v.strip()}
    if (reg.address or "").strip():
        return [], list(values)
    kept = [k for k in values if (getattr(reg, k) or "").strip()]
    new = {k: v for k, v in values.items() if k not in kept}
    if new:
        before = {k: getattr(reg, k) or "" for k in new}
        for k, v in new.items():
            setattr(reg, k, v)
        audit(db, None, "TANIM_DUZENLEME", "srv_regions", reg.id, reg.name[:80], before, new, "scripts/servis_adresi.py")
    return list(new), kept


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--ad", required=True)
    ap.add_argument("--firma", default="")
    ap.add_argument("--adres", default="")
    ap.add_argument("--ilce", default="")
    ap.add_argument("--il", default="")
    ap.add_argument("--kaydet", action="store_true")
    a = ap.parse_args()
    values = {"company": a.firma, "address": a.adres, "district": a.ilce, "city": a.il}
    print(f"Veri klasörü: {config.DATA_DIR}")
    with SessionLocal() as db:
        try:
            new, kept = fill(db, a.ad, values)
        except UserError as e:
            sys.exit(str(e))
        for k in new:
            print(f"{'Yazıldı' if a.kaydet else 'Yazılacak'}: {LABELS[k]} = {values[k]}")
        for k in kept:
            print(f"Dokunulmadı (kayıtta adres veya bu alan dolu): {LABELS[k]}")
        if a.kaydet:
            db.commit()
        else:
            db.rollback()
            print("Hiçbir şey kaydedilmedi. Yazmak için --kaydet ekleyin.")


if __name__ == "__main__":
    main()
