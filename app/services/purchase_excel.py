"""Satın alma Excel (SQL raporu) aktarımı ve güncellemesi.

Sütun başlıkları ve kalem eşleştirme anahtarı Sistem Ayarları'ndan değiştirilebilir;
gerçek SQL raporu örneği geldiğinde kesinleştirilecektir.
"""
import hashlib
import json

from sqlalchemy import select

from ..files import full_path
from ..models import ExcelUpload, Product, PurchaseLine, utcnow
from ..security import audit
from ..utils import UserError, D, get_setting, parse_date, parse_decimal, tr_upper
from .excel_io import cell_text, read_tables

FIELD_LABELS = {"siparis_no": "Sipariş no", "kalem_no": "Kalem no", "tedarikci": "Tedarikçi",
                "stok_kodu": "Stok kodu", "stok_adi": "Stok adı", "miktar": "Sipariş miktarı",
                "birim": "Ölçü birimi", "termin": "Termin tarihi", "onceki_teslim": "Önceden teslim alınan",
                "satir_turu": "Satır türü"}


def lines_signature(db):
    h = hashlib.sha256()
    for i, v in db.execute(select(PurchaseLine.id, PurchaseLine.version).order_by(PurchaseLine.id)):
        h.update(f"{i}:{v};".encode())
    return h.hexdigest()


def _val(rec, f):
    c = rec.get(f)
    return cell_text(c) if c is not None else ""


def analyze(db, path):
    aliases = get_setting(db, "satinalma_excel_sutunlari")
    key_fields = get_setting(db, "satinalma_anahtar_alanlari") or ["siparis_no", "kalem_no"]
    required = list(dict.fromkeys(["siparis_no", "stok_kodu", "miktar"] + key_fields))
    rows = read_tables(path, aliases, required, get_setting(db, "satinalma_excel_sayfalari"))
    def kind_key(x):
        return tr_upper(x).strip().replace("İ", "I")
    include = {kind_key(x) for x in get_setting(db, "satinalma_dahil_satir_turleri")}
    multi = len({sh for sh, _, _ in rows}) > 1
    errors, warnings = [], []
    items = {}
    skipped = {}
    for sheet, r0, rec in rows:
        r = f"{sheet} / {r0}" if multi else r0
        if include and rec.get("satir_turu") is not None:
            kind = kind_key(_val(rec, "satir_turu"))
            if kind not in include:
                skipped[kind or "(boş)"] = skipped.get(kind or "(boş)", 0) + 1
                continue
        try:
            order_no = _val(rec, "siparis_no")
            code = _val(rec, "stok_kodu")
            if not order_no:
                raise UserError("Sipariş numarası boş.")
            if not code:
                raise UserError("Stok kodu boş.")
            key_parts = []
            for f in key_fields:
                v = _val(rec, f)
                if not v:
                    raise UserError(f"Eşleştirme alanı boş: {FIELD_LABELS.get(f, f)}.")
                key_parts.append(v)
            key = " | ".join(key_parts)
            qcell = rec.get("miktar")
            qty = parse_decimal(qcell.value if qcell is not None else None, "Sipariş miktarı")
            pcell = rec.get("onceki_teslim")
            prior = D(0)
            if pcell is not None and pcell.value not in (None, ""):
                prior = parse_decimal(pcell.value, "Önceden teslim alınan miktar", allow_zero=True)
            tcell = rec.get("termin")
            due = parse_date(tcell.value if tcell is not None else None, "Termin tarihi", required=False)
        except UserError as e:
            errors.append({"satir": r, "anahtar": "", "mesaj": str(e)})
            continue
        item = {"anahtar": key, "siparis_no": order_no, "kalem_no": _val(rec, "kalem_no"),
                "tedarikci": _val(rec, "tedarikci"), "stok_kodu": code, "stok_adi": _val(rec, "stok_adi"),
                "miktar": str(qty), "onceki_teslim": str(prior), "birim": _val(rec, "birim"), "termin": due.isoformat() if due else None,
                "satir": r}
        if key in items:
            errors.append({"satir": r, "anahtar": key,
                           "mesaj": f"Aynı sipariş kalemi dosyada tekrar ediyor (satır {items[key]['satir']}). Mükerrer kalem oluşturulamaz."})
            continue
        items[key] = item

    for kind, n in sorted(skipped.items()):
        warnings.append(f"Satır türü {kind} olan {n} satır alınmadı (yalnızca {', '.join(sorted(include))} satırları alınır).")
    existing = {l.line_key: l for l in db.execute(select(PurchaseLine)).scalars()}
    product_codes = set(db.execute(select(Product.stock_code)).scalars())
    new, updated, unchanged, completed_skipped = [], [], [], []
    for key, it in items.items():
        if it["stok_kodu"] not in product_codes:
            warnings.append(f"Satır {it['satir']}: {it['stok_kodu']} stok kodu ürün tanımlarında bulunmuyor.")
        line = existing.get(key)
        if line is None:
            new.append(it)
            continue
        if line.stock_code != it["stok_kodu"]:
            errors.append({"satir": it["satir"], "anahtar": key,
                           "mesaj": f"Mevcut sipariş kaleminin stok kodu farklı geliyor ({line.stock_code} → {it['stok_kodu']}). Çakışma."})
            continue
        changes = {}
        if D(line.order_qty) != D(it["miktar"]):
            changes["miktar"] = [str(line.order_qty), it["miktar"]]
        old_due = line.due_date.isoformat() if line.due_date else None
        if old_due != it["termin"]:
            changes["termin"] = [old_due, it["termin"]]
        for f, attr in (("tedarikci", "supplier"), ("stok_adi", "stock_name"), ("birim", "unit")):
            if it[f] and it[f] != (getattr(line, attr) or ""):
                changes[f] = [getattr(line, attr), it[f]]
        if not changes:
            unchanged.append(key)
            continue
        if line.status in ("TESLIM_TAMAM", "KAPATILDI"):
            completed_skipped.append({"anahtar": key, "id": line.id, "degisiklik": changes,
                                      "durum": line.status})
            continue
        if "miktar" in changes and D(it["miktar"]) < D(line.received_qty):
            errors.append({"satir": it["satir"], "anahtar": key,
                           "mesaj": f"Yeni sipariş miktarı ({it['miktar']}) daha önce teslim alınan miktarın "
                                    f"({line.received_qty}) altında. Geçmiş teslimatlar değiştirilemez."})
            continue
        updated.append({"anahtar": key, "id": line.id, "degisiklik": changes, "veri": it})
    missing = [{"id": l.id, "anahtar": k, "siparis_no": l.order_no, "stok_kodu": l.stock_code,
                "stok_adi": l.stock_name, "kalan": str(D(l.order_qty) - D(l.received_qty))}
               for k, l in sorted(existing.items()) if l.status == "ACIK" and k not in items]
    if not items and not errors:
        errors.append({"satir": 0, "anahtar": "", "mesaj": "Dosyada hiç sipariş satırı bulunamadı."})
    for c in completed_skipped:
        warnings.append(f"{c['anahtar']}: tamamlanmış/kapatılmış kalem yeniden açılmadı, değişiklikler uygulanmayacak.")
    return {"new": new, "updated": updated, "unchanged": unchanged, "missing": missing,
            "errors": errors, "warnings": warnings, "completed_skipped": completed_skipped}


def create_upload(db, sf, user):
    try:
        diff = analyze(db, full_path(sf))
    except UserError as e:
        diff = {"new": [], "updated": [], "unchanged": [], "missing": [], "warnings": [], "completed_skipped": [],
                "errors": [{"satir": 0, "anahtar": "", "mesaj": str(e)}]}
    up = ExcelUpload(kind="SATINALMA", file_id=sf.id, uploaded_by=user.id,
                     status="HATALI" if diff["errors"] else "INCELEMEDE",
                     base_signature=lines_signature(db), count_new=len(diff["new"]),
                     count_updated=len(diff["updated"]), count_unchanged=len(diff["unchanged"]),
                     count_missing=len(diff["missing"]), count_error=len(diff["errors"]),
                     diff_json=json.dumps(diff, ensure_ascii=False))
    if diff["errors"]:
        up.result_note = "Hatalı veya çakışan kayıtlar nedeniyle güncelleme yapılmadı. Mevcut siparişler değişmedi."
        up.finished_at = utcnow()
    db.add(up)
    db.flush()
    sf.entity_type, sf.entity_id = "excel_upload", up.id
    audit(db, user, "EXCEL_YUKLEME", "excel_upload", up.id, f"SAT-XL-{up.id:05d}",
          after={"dosya": sf.original_name, "durum": up.status, "yeni": up.count_new,
                 "guncellenen": up.count_updated, "eksik": up.count_missing, "hatali": up.count_error})
    return up


def apply(db, up, form, user):
    if up.status != "INCELEMEDE":
        raise UserError("Bu yükleme daha önce sonuçlandırılmış.")
    if lines_signature(db) != up.base_signature:
        raise UserError("Bu dosya yüklendikten sonra siparişlerde değişiklik oldu (ör. teslim alma). "
                        "Lütfen yüklemeyi iptal edip dosyayı yeniden yükleyin.")
    diff = json.loads(up.diff_json)
    decisions = {}
    for m in diff["missing"]:
        v = form.get(f"eksik_{m['id']}")
        if v not in ("kapat", "acik"):
            raise UserError(f"{m['anahtar']} kalemi için karar verilmedi. Eksik siparişlerin tamamı için karar verilmelidir.")
        decisions[m["anahtar"]] = v
    now = utcnow()
    prods = {p.stock_code: p for p in db.execute(select(Product)).scalars()}
    codes = {c: p.id for c, p in prods.items()}
    for it in diff["new"]:
        prior = D(it.get("onceki_teslim") or 0)
        qty = D(it["miktar"])
        unit = it["birim"] or (prods[it["stok_kodu"]].unit if it["stok_kodu"] in prods else "") or ""
        line = PurchaseLine(line_key=it["anahtar"], order_no=it["siparis_no"], line_no=it["kalem_no"],
                            supplier=it["tedarikci"], stock_code=it["stok_kodu"], stock_name=it["stok_adi"],
                            product_id=codes.get(it["stok_kodu"]), order_qty=qty, received_qty=prior,
                            prior_received_qty=prior, unit=unit,
                            due_date=parse_date(it["termin"], required=False), last_upload_id=up.id)
        if prior > 0 and prior >= qty:
            line.status = "TESLIM_TAMAM"
        db.add(line)
    for u in diff["updated"]:
        line = db.get(PurchaseLine, u["id"])
        it = u["veri"]
        before = {k: v[0] for k, v in u["degisiklik"].items()}
        line.order_qty = D(it["miktar"])
        line.due_date = parse_date(it["termin"], required=False)
        if it["tedarikci"]:
            line.supplier = it["tedarikci"]
        if it["stok_adi"]:
            line.stock_name = it["stok_adi"]
        if it["birim"]:
            line.unit = it["birim"]
        if line.product_id is None:
            line.product_id = codes.get(line.stock_code)
        if not line.unit and line.stock_code in prods:
            line.unit = prods[line.stock_code].unit or ""
        if D(line.received_qty) >= D(line.order_qty):
            line.status = "TESLIM_TAMAM"
        line.last_upload_id, line.updated_at = up.id, now
        audit(db, user, "SIPARIS_GUNCELLEME", "purchase_line", line.id, line.line_key, before,
              {k: v[1] for k, v in u["degisiklik"].items()}, note=f"Excel yüklemesi SAT-XL-{up.id:05d}")
    closed = 0
    for m in diff["missing"]:
        line = db.get(PurchaseLine, m["id"])
        if decisions[m["anahtar"]] == "kapat":
            line.status, line.closed_at, line.closed_by = "KAPATILDI", now, user.id
            line.close_note = f"Satın alma Excel'inde bulunmadığı için depocu kararıyla kapatıldı (SAT-XL-{up.id:05d})."
            closed += 1
        audit(db, user, "SIPARIS_KAPATMA_KARARI", "purchase_line", line.id, line.line_key,
              after={"karar": "Kapatıldı" if decisions[m["anahtar"]] == "kapat" else "Açık kalsın"},
              note=f"Excel yüklemesi SAT-XL-{up.id:05d}")
    up.decisions_json = json.dumps(decisions, ensure_ascii=False)
    up.status = "TAMAMLANDI"
    up.count_deactivated = closed
    up.finished_at, up.finished_by = now, user.id
    up.result_note = (f"{len(diff['new'])} yeni kalem eklendi, {len(diff['updated'])} kalem güncellendi, "
                      f"{closed} kalem kapatıldı.")
    audit(db, user, "EXCEL_TAMAMLAMA", "excel_upload", up.id, f"SAT-XL-{up.id:05d}",
          after={"kararlar": decisions, "sonuc": up.result_note})
    return up


def cancel(db, up, user):
    if up.status != "INCELEMEDE":
        raise UserError("Bu yükleme daha önce sonuçlandırılmış.")
    up.status = "IPTAL"
    up.finished_at, up.finished_by = utcnow(), user.id
    up.result_note = "Yükleme iptal edildi. Siparişler değişmedi."
    audit(db, user, "EXCEL_IPTAL", "excel_upload", up.id, f"SAT-XL-{up.id:05d}", note=up.result_note)
