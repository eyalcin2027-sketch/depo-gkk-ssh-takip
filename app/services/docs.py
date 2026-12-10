"""Teknik doküman: ZIP toplu yükleme, otomatik eşleştirme önerisi ve revizyonlar.

Eşleştirme yalnızca öneridir; tasarımcı onaylamadan hiçbir dosya ürüne bağlanmaz.
Eşleştirme kuralı Sistem Ayarları'ndan seçilir (kesinleşmedi).
"""
import json
import re
import shutil
from pathlib import PurePosixPath

from sqlalchemy import func, select

from .. import config
from ..files import ext_of, full_path, safe_name, store_bytes
from ..models import DocFile, DocRevision, Inspection, OrderDocLink, Product, ZipUpload, utcnow
from ..security import audit
from ..utils import UserError, clean, get_setting, tr_upper
from .arsiv import Archive

REV_PATTERN = re.compile(r"(?<![A-Z0-9])(?:REV[ ._-]?|V)(\d{1,3}(?:\.\d{1,2})?)(?![A-Z0-9])")


def guess_revision(filename: str) -> str:
    """Dosya adındaki revizyon işaretini öneri olarak döndürür (ör. ..._V02_... → V02). Kesin değildir."""
    stem = tr_upper(PurePosixPath(filename).stem).replace("_", " ")
    m = REV_PATTERN.search(stem)
    return f"V{m.group(1)}" if m else ""

MAX_TOTAL_UNCOMPRESSED = 2 * 1024 * 1024 * 1024


def staging_dir(zip_id):
    return config.UPLOAD_DIR / "zip_inceleme" / str(zip_id)


def _code_pattern(code):
    return re.compile(r"(?<![A-Z0-9])" + re.escape(tr_upper(code)) + r"(?![A-Z0-9])")


def match_entry(path_in_zip: str, products, rule) -> list:
    p = PurePosixPath(path_in_zip)
    fname = tr_upper(p.name)
    stem = tr_upper(p.stem)
    folders = [tr_upper(x) for x in p.parts[:-1]]
    mode = rule.get("yontem", "dosya_adi_icerir")
    use_folder = rule.get("klasor_adi_kullan", True)
    out = []
    for pid, code in products:
        uc = tr_upper(code)
        hit = False
        if mode == "dosya_adi_baslar":
            hit = bool(re.match(re.escape(uc) + r"(?![A-Z0-9])", stem))
        elif mode == "dosya_adi_esit":
            hit = stem == uc
        else:
            hit = bool(_code_pattern(code).search(fname))
        if not hit and use_folder and uc in folders:
            hit = True
        if hit:
            out.append(pid)
    return out


def create_zip_upload(db, order_no, product_ids, sf, user):
    rule = get_setting(db, "dokuman_eslestirme")
    allowed = set(get_setting(db, "dokuman_izinli_uzantilar"))
    products = [(p.id, p.stock_code) for p in db.execute(select(Product).where(Product.id.in_(product_ids))).scalars()]
    if not products:
        raise UserError("En az bir stok kodu seçmelisiniz.")
    zu = ZipUpload(order_no=order_no, file_id=sf.id, uploaded_by=user.id,
                   selected_product_ids=json.dumps([p[0] for p in products]))
    db.add(zu)
    db.flush()
    sf.entity_type, sf.entity_id = "zip_upload", zu.id
    sdir = staging_dir(zu.id)
    sdir.mkdir(parents=True, exist_ok=True)
    entries = []
    with Archive(full_path(sf), ext_of(sf.original_name)) as arc:
        infos = arc.entries
        if len(infos) > config.MAX_ZIP_FILES:
            raise UserError(f"Arşiv içinde en fazla {config.MAX_ZIP_FILES} dosya olabilir.")
        if sum(i.size for i in infos) > MAX_TOTAL_UNCOMPRESSED:
            raise UserError("Arşiv içeriği çok büyük.")
        for idx, info in enumerate(infos):
            name = info.name
            base = PurePosixPath(name).name
            if name.startswith("__MACOSX/") or base.startswith(".") or base.lower() == "thumbs.db":
                continue
            if info.encrypted:
                entries.append({"idx": idx, "ad": name, "durum": "reddedildi", "eslesme": [],
                                "mesaj": "Şifreli dosya açılamadı."})
                continue
            ext = ext_of(base)
            if ext not in allowed:
                entries.append({"idx": idx, "ad": name, "durum": "reddedildi", "eslesme": [],
                                "mesaj": f"İzin verilmeyen dosya türü (.{ext or '?'})."})
                continue
            target = sdir / f"{idx}.{ext}"
            with arc.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            m = match_entry(name, products, rule)
            durum = "tek" if len(m) == 1 else ("coklu" if m else "yok")
            entries.append({"idx": idx, "ad": name, "boyut": info.size, "ext": ext,
                            "durum": durum, "eslesme": m, "revizyon": guess_revision(base)})
    if not entries:
        raise UserError("Arşivde yüklenebilir dosya bulunamadı.")
    zu.entries_json = json.dumps(entries, ensure_ascii=False)
    audit(db, user, "TEKNIK_DOKUMAN_ZIP_YUKLEME", "zip_upload", zu.id, f"ZIP-{zu.id:05d}",
          after={"siparis": order_no, "dosya": sf.original_name, "dosya_sayisi": len(entries),
                 "eslesmeyen": sum(1 for e in entries if e["durum"] == "yok"),
                 "belirsiz": sum(1 for e in entries if e["durum"] == "coklu")})
    return zu


def revision_used(db, revision_id) -> bool:
    return db.execute(select(func.count()).select_from(Inspection)
                      .where(Inspection.revision_id == revision_id)).scalar() > 0


def current_link(db, order_no, product_id):
    return db.execute(select(OrderDocLink).where(OrderDocLink.order_no == order_no,
                                                 OrderDocLink.product_id == product_id,
                                                 OrderDocLink.is_current.is_(True))).scalar_one_or_none()


def link_revision(db, order_no, product_id, revision, method, user):
    cur = current_link(db, order_no, product_id)
    if cur and cur.revision_id == revision.id:
        return cur
    before = None
    if cur:
        cur.is_current = False
        before = {"revizyon": cur.revision.revision_label}
    link = OrderDocLink(order_no=order_no, product_id=product_id, revision_id=revision.id,
                        method=method, approved_by=user.id)
    db.add(link)
    db.flush()
    audit(db, user, "TEKNIK_REVIZYON_DEGISIKLIGI" if cur else "TEKNIK_REVIZYON_ONAYI", "order_doc_link", link.id,
          f"{order_no} / {revision.product.stock_code}", before,
          {"revizyon": revision.revision_label,
           "yontem": "Mevcut revizyon onaylandı" if method == "MEVCUT_ONAY" else "Yeni yükleme"})
    return link


def confirm_zip(db, zu: ZipUpload, form, user):
    if zu.status != "INCELEMEDE":
        raise UserError("Bu ZIP yüklemesi daha önce sonuçlandırılmış.")
    entries = json.loads(zu.entries_json)
    allowed_pids = set(json.loads(zu.selected_product_ids))
    assign = {}
    for e in entries:
        if e["durum"] == "reddedildi":
            continue
        v = form.get(f"atama_{e['idx']}", "")
        if v == "":
            if e["durum"] == "coklu":
                raise UserError(f"Belirsiz eşleşen dosya için seçim yapılmadı: {e['ad']}. "
                                "Bir ürün seçin veya \"Yükleme dışı bırak\" seçeneğini işaretleyin.")
            if e["durum"] == "tek":
                raise UserError(f"Dosya için seçim yapılmadı: {e['ad']}")
            raise UserError(f"Eşleşmeyen dosya için seçim yapılmadı: {e['ad']}")
        if v == "atla":
            continue
        pid = int(v)
        if pid not in allowed_pids:
            raise UserError("Geçersiz ürün seçimi.")
        assign.setdefault(pid, []).append(e)
    if not assign:
        raise UserError("Hiçbir dosya bir ürüne atanmadı.")
    sdir = staging_dir(zu.id)
    summary = []
    for pid, files in assign.items():
        product = db.get(Product, pid)
        label = clean(form.get(f"rev_{pid}"), 100)
        if not label:
            raise UserError(f"{product.stock_code} için revizyon numarası girilmelidir.")
        rev = db.execute(select(DocRevision).where(DocRevision.product_id == pid,
                                                   DocRevision.revision_label == label)).scalar_one_or_none()
        if rev is not None and revision_used(db, rev.id):
            raise UserError(f"{product.stock_code} için {label} revizyonu daha önce GKK kontrolünde kullanıldı; "
                            "bu revizyona dosya eklenemez. Yeni bir revizyon numarası girin.")
        created = rev is None
        if created:
            rev = DocRevision(product_id=pid, revision_label=label, note=clean(form.get(f"revnot_{pid}"), 1000),
                              created_by=user.id)
            db.add(rev)
            db.flush()
        names = []
        for e in files:
            data = (sdir / f"{e['idx']}.{e['ext']}").read_bytes()
            sf = store_bytes(db, data, safe_name(PurePosixPath(e["ad"]).name), "dokuman", user.id,
                             allowed_ext=None, entity_type="doc_revision", entity_id=rev.id)
            db.add(DocFile(revision_id=rev.id, file_id=sf.id, zip_upload_id=zu.id, added_by=user.id))
            names.append(e["ad"])
        audit(db, user, "TEKNIK_DOKUMAN_YUKLEME", "doc_revision", rev.id, f"{product.stock_code} / {label}",
              after={"siparis": zu.order_no, "dosyalar": names, "yeni_revizyon": created})
        link_revision(db, zu.order_no, pid, rev, "YUKLEME", user)
        summary.append(f"{product.stock_code}: {len(names)} dosya → {label}")
    zu.status, zu.finished_at = "ONAYLANDI", utcnow()
    shutil.rmtree(sdir, ignore_errors=True)
    return summary


def cancel_zip(db, zu, user):
    if zu.status != "INCELEMEDE":
        raise UserError("Bu ZIP yüklemesi daha önce sonuçlandırılmış.")
    zu.status, zu.finished_at = "IPTAL", utcnow()
    shutil.rmtree(staging_dir(zu.id), ignore_errors=True)
    audit(db, user, "TEKNIK_DOKUMAN_ZIP_IPTAL", "zip_upload", zu.id, f"ZIP-{zu.id:05d}")


def required_revision(db, insp):
    """GKK'da kullanılması gereken revizyon. Satın almada siparişe bağlı revizyon esastır."""
    if insp.status != "BEKLIYOR":
        return insp.revision, "Kontrolde kullanılan revizyon"
    if insp.source == "SATINALMA" and insp.product_id:
        link = current_link(db, insp.order_no, insp.product_id)
        if link:
            return link.revision, "Sipariş için onaylanan revizyon"
        return None, "Bu sipariş için onaylanmış teknik revizyon yok"
    if insp.product_id:
        rev = db.execute(select(DocRevision).where(DocRevision.product_id == insp.product_id)
                         .order_by(DocRevision.id.desc())).scalars().first()
        if rev:
            return rev, "Ürünün en son revizyonu (iade ürünlerinde siparişe bağlı revizyon yoktur)"
    return None, "Teknik doküman bulunamadı"
