"""Ürün listesi Excel karşılaştırma ve uygulama."""
import hashlib
import json

from sqlalchemy import select

from ..files import full_path
from ..models import ExcelUpload, Product, utcnow
from ..security import audit
from ..utils import UserError, get_setting, name_key
from .excel_io import cell_text, read_table


def products_signature(db) -> str:
    h = hashlib.sha256()
    for code, name, active in db.execute(select(Product.stock_code, Product.name, Product.is_active)
                                         .order_by(Product.stock_code)):
        h.update(f"{code}\x1f{name}\x1f{int(active)}\x1e".encode())
    return h.hexdigest()


def analyze(db, path) -> dict:
    aliases = get_setting(db, "urun_excel_sutunlari")
    rows = read_table(path, aliases, ["stok_kodu", "stok_adi"], get_setting(db, "urun_excel_sayfasi"))
    skip_codeless = get_setting(db, "urun_excel_kodsuz_satir") == "atla"
    codeless = 0
    skip_names = {name_key(x) for x in get_setting(db, "urun_excel_atlanacak_adlar")}
    skipped_named = 0
    dup_warn = get_setting(db, "urun_ayni_ad_farkli_kod") == "uyar"
    keys = {}                # kod -> kaydedilecek ad anahtarı (benzersiz)
    dup_rows = []
    errors, warnings = [], []
    file_items = {}          # kod -> (ad, satır)
    units = {}               # kod -> birim
    name_in_file = {}        # ad anahtarı -> kod
    for r, rec in rows:
        code = cell_text(rec["stok_kodu"]) if rec.get("stok_kodu") is not None else ""
        name = cell_text(rec["stok_adi"]) if rec.get("stok_adi") is not None else ""
        name = " ".join(name.split())
        unit = cell_text(rec["birim"]).upper() if rec.get("birim") is not None else ""
        if name and name_key(name) in skip_names:
            skipped_named += 1
            continue
        if not code and skip_codeless:
            codeless += 1
            continue
        if not code:
            errors.append({"satir": r, "kod": "", "ad": name, "mesaj": "Stok kodu boş."})
            continue
        if not name and skip_codeless:
            codeless += 1
            continue
        if not name:
            errors.append({"satir": r, "kod": code, "ad": "", "mesaj": "Stok adı boş."})
            continue
        if code in file_items:
            prev_name, prev_r = file_items[code]
            if name_key(prev_name) == name_key(name):
                warnings.append(f"Satır {r}: {code} stok kodu dosyada tekrar ediyor (satır {prev_r}), tek kayıt olarak alındı.")
            else:
                errors.append({"satir": r, "kod": code, "ad": name,
                               "mesaj": f"Aynı stok kodu dosyada farklı adla tekrar ediyor (satır {prev_r}: {prev_name})."})
            continue
        nk = name_key(name)
        keys[code] = nk
        if nk in name_in_file and name_in_file[nk] != code:
            if not dup_warn:
                errors.append({"satir": r, "kod": code, "ad": name,
                               "mesaj": f"Aynı ürün adı dosyada farklı stok koduyla tekrar ediyor ({name_in_file[nk]})."})
                continue
            dup_rows.append(f"Satır {r}: {code} – {name} (aynı ad: {name_in_file[nk]})")
            keys[code] = f"{nk} #{code}"
        else:
            name_in_file[nk] = code
        file_items[code] = (name, r)
        units[code] = unit[:30]
    if dup_rows:
        warnings.append("DİKKAT: Aynı ürün adı farklı stok koduyla tekrar ediyor, ikisi de ayrı ürün olarak alınacak. "
                        "Excel'i kontrol edin: " + "; ".join(dup_rows))
    if skipped_named:
        warnings.append(f"Adı atlanacak adlar listesinde olan {skipped_named} satır (ör. BOŞ KOD) alınmadı.")
    if codeless:
        warnings.append(f"Stok kodu veya adı boş olan {codeless} satır alınmadı.")

    existing = {p.stock_code: p for p in db.execute(select(Product)).scalars()}
    by_name = {p.name_key: p for p in existing.values()}
    new, updated, unchanged, passive_in_file = [], [], [], []
    for code, (name, r) in file_items.items():
        nk = keys.get(code, name_key(name))
        cur = existing.get(code)
        if cur is not None and name_key(cur.name) == name_key(name):
            nk = cur.name_key  # mevcut ürünün anahtarı korunur
        other = by_name.get(nk)
        if other is not None and other.stock_code != code:
            if not dup_warn:
                errors.append({"satir": r, "kod": code, "ad": name,
                               "mesaj": f"Bu ürün adı sistemde başka bir stok koduyla kayıtlı: {other.stock_code} – {other.name}."})
                continue
            warnings.append(f"DİKKAT: Satır {r}: {code} – {name} adı sistemde {other.stock_code} koduyla da kayıtlı; "
                            "ayrı ürün olarak alınacak.")
            nk = f"{name_key(name)} #{code}"
        p = existing.get(code)
        if p is None:
            new.append({"kod": code, "ad": name, "satir": r, "birim": units.get(code, ""), "anahtar": nk})
        else:
            if p.name != name or (units.get(code) and units[code] != (p.unit or "")):
                updated.append({"kod": code, "eski": p.name, "yeni": name, "satir": r, "id": p.id,
                                "birim": units.get(code, ""), "eski_birim": p.unit or "", "anahtar": nk})
            else:
                unchanged.append(code)
            if not p.is_active:
                passive_in_file.append({"id": p.id, "kod": code, "ad": p.name})
    missing = [{"id": p.id, "kod": p.stock_code, "ad": p.name}
               for code, p in sorted(existing.items()) if p.is_active and code not in file_items]
    if not file_items and not errors:
        errors.append({"satir": 0, "kod": "", "ad": "", "mesaj": "Dosyada hiç ürün satırı bulunamadı."})
    return {"new": new, "updated": updated, "unchanged": unchanged, "missing": missing,
            "errors": errors, "warnings": warnings, "passive_in_file": passive_in_file}


def create_upload(db, sf, user) -> ExcelUpload:
    try:
        diff = analyze(db, full_path(sf))
    except UserError as e:
        diff = {"new": [], "updated": [], "unchanged": [], "missing": [], "warnings": [],
                "passive_in_file": [], "errors": [{"satir": 0, "kod": "", "ad": "", "mesaj": str(e)}]}
    up = ExcelUpload(kind="URUN", file_id=sf.id, uploaded_by=user.id,
                     status="HATALI" if diff["errors"] else "INCELEMEDE",
                     base_signature=products_signature(db),
                     count_new=len(diff["new"]), count_updated=len(diff["updated"]),
                     count_unchanged=len(diff["unchanged"]), count_missing=len(diff["missing"]),
                     count_error=len(diff["errors"]), diff_json=json.dumps(diff, ensure_ascii=False))
    if diff["errors"]:
        up.result_note = "Hatalı veya çakışan kayıtlar nedeniyle güncelleme yapılmadı. Mevcut ürün verileri değişmedi."
        up.finished_at = utcnow()
    db.add(up)
    db.flush()
    sf.entity_type, sf.entity_id = "excel_upload", up.id
    audit(db, user, "EXCEL_YUKLEME", "excel_upload", up.id, f"URN-XL-{up.id:05d}",
          after={"dosya": sf.original_name, "durum": up.status, "yeni": up.count_new,
                 "guncellenen": up.count_updated, "eksik": up.count_missing, "hatali": up.count_error})
    return up


def apply(db, up: ExcelUpload, form, user):
    """Depocunun kararlarıyla güncellemeyi tamamlar ya da iptal eder."""
    if up.status != "INCELEMEDE":
        raise UserError("Bu yükleme daha önce sonuçlandırılmış.")
    diff = json.loads(up.diff_json)
    if products_signature(db) != up.base_signature:
        raise UserError("Bu dosya yüklendikten sonra ürün listesi değişti. Lütfen yüklemeyi iptal edip dosyayı yeniden yükleyin.")
    decisions = {"eksik": {}, "pasif_dosyada": {}}
    for m in diff["missing"]:
        v = form.get(f"eksik_{m['id']}")
        if v not in ("pasif", "hata") and not (v == "kalsin" and user.is_admin):  # aynen bırakma yalnızca yöneticide
            raise UserError(f"{m['kod']} – {m['ad']} için karar verilmedi. Eksik ürünlerin tamamı için karar vermeden güncelleme tamamlanamaz.")
        decisions["eksik"][m["kod"]] = v
    toplu, n = bool(form.get("toplu")), sum(v == "pasif" for v in decisions["eksik"].values())
    if toplu and n and "hata" not in decisions["eksik"].values() and form.get("onay_adet") != str(n):
        raise UserError(f"Toplu seçimle {n} ürün pasife alınacak. Kaydetmek için onay kutusunu işaretleyin.")
    for m in diff["passive_in_file"]:
        v = form.get(f"pasifdosya_{m['id']}") or "pasif_kalsin"
        decisions["pasif_dosyada"][m["kod"]] = v
    up.decisions_json = json.dumps(decisions, ensure_ascii=False)
    up.finished_at = utcnow()
    up.finished_by = user.id
    if any(v == "hata" for v in decisions["eksik"].values()):
        up.status = "IPTAL"
        up.result_note = "Depocu Excel dosyasının hatalı olduğunu belirtti. Yükleme iptal edildi, ürün verileri değişmedi."
        audit(db, user, "EXCEL_IPTAL", "excel_upload", up.id, f"URN-XL-{up.id:05d}", after=decisions,
              note=up.result_note)
        return up
    now = utcnow()
    for n in diff["new"]:
        db.add(Product(stock_code=n["kod"], name=n["ad"], name_key=n.get("anahtar") or name_key(n["ad"]), unit=n.get("birim", "")))
    for u in diff["updated"]:
        p = db.get(Product, u["id"])
        before = {"ad": p.name, "birim": p.unit}
        p.name, p.name_key, p.updated_at = u["yeni"], u.get("anahtar") or name_key(u["yeni"]), now
        if u.get("birim"):
            p.unit = u["birim"]
        audit(db, user, "URUN_GUNCELLEME", "product", p.id, p.stock_code, before, {"ad": p.name, "birim": p.unit},
              note=f"Excel yüklemesi URN-XL-{up.id:05d}")
    deactivated = []
    for m in diff["missing"]:
        if decisions["eksik"][m["kod"]] != "pasif":
            continue
        p = db.get(Product, m["id"])
        p.is_active, p.deactivated_at, p.deactivated_by, p.updated_at = False, now, user.id, now
        deactivated.append(m["kod"])
        audit(db, user, "URUN_PASIFE_ALMA", "product", p.id, p.stock_code, {"aktif": True}, {"aktif": False},
              note=f"Excel yüklemesi URN-XL-{up.id:05d}: depocu ürünün pasife alındığını onayladı.")
    for m in diff["passive_in_file"]:
        if decisions["pasif_dosyada"].get(m["kod"]) == "aktif":
            p = db.get(Product, m["id"])
            p.is_active, p.deactivated_at, p.updated_at = True, None, now
            audit(db, user, "URUN_AKTIF_ETME", "product", p.id, p.stock_code, {"aktif": False}, {"aktif": True},
                  note=f"Excel yüklemesi URN-XL-{up.id:05d}")
    db.flush()
    up.count_deactivated = len(deactivated)
    up.status = "TAMAMLANDI"
    up.result_note = (f"{len(diff['new'])} yeni ürün eklendi, {len(diff['updated'])} ürün güncellendi, "
                      f"{len(deactivated)} ürün pasife alındı.")
    if kept := len(diff["missing"]) - len(deactivated):
        up.result_note += f" Dosyada olmayan {kept} ürün aynen kaldı."
    audit(db, user, "EXCEL_TAMAMLAMA", "excel_upload", up.id, f"URN-XL-{up.id:05d}",
          after={"kararlar": decisions, "sonuc": up.result_note} | ({"toplu_secim": "Evet"} if toplu else {}))
    return up


def cancel(db, up, user):
    if up.status != "INCELEMEDE":
        raise UserError("Bu yükleme daha önce sonuçlandırılmış.")
    up.status = "IPTAL"
    up.finished_at, up.finished_by = utcnow(), user.id
    up.result_note = "Yükleme depocu tarafından iptal edildi. Ürün verileri değişmedi."
    audit(db, user, "EXCEL_IPTAL", "excel_upload", up.id, f"URN-XL-{up.id:05d}", note=up.result_note)
