"""Canlıdaki SSH servis verilerini temizler (scripts/ssh_temizle.py kullanır). Fieldco'dan yeniden aktarım öncesi içindir.

İş emirleri ve onlara bağlı her şey silinir. Depo kayıtları (SSH kabul, gönderim, malzeme gönderimi) silinmez, yalnızca iş emri
bağı kopar; bağ Fieldco servis no'suyla dosyaya yazılır ve yeniden aktarımdan sonra `relink` ile kurulur. İşlem geçmişi silinemez.
Silmeden önce veritabanının kopyası alınır, dosyalar silinmez, aynı klasöre taşınır.
"""
import json
import sqlite3
from collections import Counter

from sqlalchemy import delete, func, inspect, select, update

from .. import config
from ..db import Base, engine
from ..models import AuditLog, Customer, SshReceipt, StoredFile, User
from ..models_servis import CustomerLocation, Machine, PartRequest, ServiceOrder, StockMove
from ..security import audit
from ..utils import UserError, rec_no

# İş emri silinince duran, yalnızca bağı boşaltılan tablolar. Listede olmayan, iş emrine bağlı her tablo (sonradan eklenenler dahil) silinir.
KEEP = {"ssh_receipts", "srv_part_requests", "srv_expenses", "srv_worklogs", "srv_maintenances", "srv_stock_moves"}
GROUPS = {"urunler": "Müşteri ürünleri", "musteriler": "Müşteriler ve lokasyonları", "stok": "SSH parça stoğu hareketleri ve gönderilmemiş parça istekleri"}
LABELS = {"srv_orders": "iş emri", "srv_order_lines": "arıza, maliyet ve görüşme satırı", "srv_order_history": "durum geçmişi",
          "srv_answers": "kontrol listesi cevabı", "srv_order_staff": "birlikte atanan personel bağı", "srv_work_sessions": "Başlat/Duruş/Bitir kaydı", "srv_order_terms": "forma seçilen ticari koşul", "srv_order_shares": "servis formu bağlantı anahtarı", "attachments": "dosya bağlantısı",
          "stored_files": "dosya ve müşteri imzası", "srv_machines": "müşteri ürünü", "customers": "müşteri", "customer_locations": "müşteri lokasyonu",
          "srv_stock_moves": "SSH stok hareketi", "srv_part_requests": "parça isteği", "srv_part_request_items": "parça isteği satırı"}


def _refs(table):
    """Tabloya yabancı anahtarla bağlı (tablo, sütun) listesi."""
    return [(t, c) for t in Base.metadata.tables.values() for c in t.columns for fk in c.foreign_keys if fk.column.table is table]


def _delete(db, table, ids, count, cut):
    """ids alt sorgusundaki kayıtları, önce bağlılarını temizleyerek siler."""
    for t, c in _refs(table):
        if t.name in KEEP:
            n = db.execute(update(t).where(c.in_(ids)).values({c.name: None})).rowcount
            cut[t.name] += n
        else:
            _delete(db, t, select(list(t.primary_key)[0]).where(c.in_(ids)), count, cut)
    count[table.name] += db.execute(delete(table).where(list(table.primary_key)[0].in_(ids))).rowcount


def _unused(table):
    """Hiçbir kayıtta kullanılmayan satırların id'leri."""
    q = select(table.c.id)
    for t, c in _refs(table):
        q = q.where(table.c.id.not_in(select(c).where(c.is_not(None))))
    return q


def manual_records(db):
    """Sitede elle açılmış iş emirleri ve ekrandan eklenmiş/değiştirilmiş müşteri, lokasyon, ürünler; bunlar Fieldco'dan geri gelmeyebilir."""
    out = {"Sitede açılmış iş emri": [f"{rec_no('SRV', o.id)} · {o.customer.name} · {o.machine.serial_no}" for o in
                                      db.execute(select(ServiceOrder).where(ServiceOrder.ext_no == "").order_by(ServiceOrder.id)).scalars()]}
    for M, label, name in ((Customer, "Ekrandan eklenen veya değiştirilen müşteri", "name"), (CustomerLocation, "Ekrandan eklenen veya değiştirilen lokasyon", "name"),
                           (Machine, "Ekrandan eklenen veya değiştirilen müşteri ürünü", "serial_no")):
        ids = select(AuditLog.entity_id).where(AuditLog.entity_type == M.__tablename__, AuditLog.entity_id.is_not(None))
        out[label] = [getattr(x, name) for x in db.execute(select(M).where(M.id.in_(ids)).order_by(M.id)).scalars()]
    return out


def clean(session, user_id, groups=(), save=False, stamp=""):
    """(silinen sayılar, bağı kopan sayılar, elle girilmiş kayıtlar, klasör). save=False: aynı işlem yapılır ama geri alınır."""
    if set(groups) - set(GROUPS):
        raise UserError("Bilinmeyen grup.")
    if engine.url.get_backend_name() != "sqlite":
        raise UserError("Temizleme aracı yalnızca SQLite veritabanında çalışır.")
    folder = config.DATA_DIR / f"ssh_temizlik_{stamp}"
    if save:
        folder.mkdir()
        src, dst = sqlite3.connect(engine.url.database), sqlite3.connect(folder / "uygulama.db")
        src.backup(dst)
        dst.close()
        src.close()
    T, count, cut = Base.metadata.tables, Counter(), Counter()
    with session() as db:
        manual = manual_records(db)
        links = [{"kabul": r, "servis": no} for r, no in db.execute(
            select(SshReceipt.id, ServiceOrder.ext_no).join(ServiceOrder, SshReceipt.order_id == ServiceOrder.id).where(ServiceOrder.ext_no != ""))]
        files = db.execute(select(StoredFile.id, StoredFile.stored_path).where(StoredFile.entity_type == "srv_order")).all()
        if "stok" in groups:
            shipped = select(T["material_shipments"].c.request_id).where(T["material_shipments"].c.request_id.is_not(None))
            count["srv_stock_moves"] += db.execute(delete(StockMove)).rowcount
            _delete(db, T["srv_part_requests"], select(PartRequest.id).where(PartRequest.id.not_in(shipped)), count, cut)
        _delete(db, T["srv_orders"], select(ServiceOrder.id), count, cut)
        count["attachments"] += db.execute(delete(T["attachments"]).where(T["attachments"].c.entity_type == "srv_order")).rowcount
        count["stored_files"] += db.execute(delete(T["stored_files"]).where(T["stored_files"].c.entity_type == "srv_order")).rowcount
        if "urunler" in groups:
            count["srv_machines"] += db.execute(delete(Machine).where(Machine.id.in_(_unused(T["srv_machines"])))).rowcount
        if "musteriler" in groups:
            for M in (CustomerLocation, Customer):
                count[M.__tablename__] += db.execute(delete(M).where(M.id.in_(_unused(T[M.__tablename__])))).rowcount
        left = {M.__tablename__: db.execute(select(func.count()).select_from(M)).scalar() for M in (Customer, CustomerLocation, Machine, SshReceipt, StockMove)}
        audit(db, db.get(User, user_id), "SSH_TEMIZLIK", "", None, "", None, dict(+count), note=f"Yedek klasörü: {folder.name}")
        if save:
            (folder / "kabul_baglari.json").write_text(json.dumps(links), encoding="utf-8")
            db.commit()
        else:
            db.rollback()
    if save:
        for _, path in files:
            src, dst = config.UPLOAD_DIR / path, folder / "dosyalar" / path
            if src.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.rename(dst)
    return +count, +cut, manual, left, folder


def relink(session, user_id, path, save=False):
    """Temizlikte bağı kopan SSH kabullerini, aynı Fieldco servis no'lu yeni iş emrine bağlar. (bağlanan, bulunamayan servis no'ları)"""
    done, missing = 0, []
    with session() as db:
        user = db.get(User, user_id)
        orders = {o.ext_no: o.id for o in db.execute(select(ServiceOrder).where(ServiceOrder.ext_no != "")).scalars()}
        for x in json.loads(path.read_text(encoding="utf-8")):
            r = db.get(SshReceipt, x["kabul"])
            if r is None or r.order_id is not None:
                continue
            if x["servis"] not in orders:
                missing.append(x["servis"])
                continue
            r.order_id = orders[x["servis"]]
            audit(db, user, "SERVIS_KABUL_BAGLAMA", "srv_order", r.order_id, rec_no("SRV", r.order_id), None, {"kabul": rec_no("SSH", r.id)}, note="Yeniden aktarım")
            done += 1
        if save:
            db.commit()
        else:
            db.rollback()
    return done, missing


def missing_columns(db):
    """Sürüm veritabanından yeniyse (site bu sürümle hiç açılmadıysa) eksik tablo veya sütunlar."""
    insp = inspect(db.get_bind())
    names = set(insp.get_table_names())
    return [t.name for t in Base.metadata.tables.values() if t.name not in names or {c.name for c in t.columns} - {c["name"] for c in insp.get_columns(t.name)}]
