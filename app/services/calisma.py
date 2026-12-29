"""İş emrinde Başlat / Duruş / Bitir: çalışma kayıtları, net süre ve bu düğmelerin servis durumuna etkisi."""
from sqlalchemy import func, select

from ..models import Attachment, StoredFile, utcnow
from ..models_servis import ServiceDef, WorkSession
from ..utils import UserError, get_setting, name_key, to_local
from .fabrika import EXPECTED_STATUS

LABELS = {"BASLAMADI": ("Başlanmadı", "gray"), "CALISIYOR": ("Çalışılıyor", "blue"), "DURUS": ("Duruşta", "yellow"), "BITTI": ("Çalışma bitti", "green")}
# Düğmeye basınca iş emrinin alacağı durum: (sahada, ürün fabrikadayken). Tanım Listeleri'nde yoksa veya pasifse durum değişmez.
STATUS_AFTER = {"baslat": ("İş Başlangıcı", "İşlemde / Tamir Aşamasında"), "durus": ("İş Beklemede", "İşlem Sırası Bekliyor / Beklemede"),
                "bitir": ("Dış Saha Görevi Tamamlandı", "Tamir Tamamlandı")}


def sessions(db, oid):
    return db.execute(select(WorkSession).where(WorkSession.order_id == oid).order_by(WorkSession.id)).scalars().all()


def state(items):
    if not items:
        return "BASLAMADI"
    return "CALISIYOR" if items[-1].end_at is None else "BITTI" if items[-1].finished else "DURUS"


def badge(items):
    text, color = LABELS[state(items)]
    if state(items) == "DURUS" and items[-1].reason:
        text += f": {items[-1].reason}"
    return {"badge": text, "color": color}


def minutes(items):
    """Duruşlar hariç toplam çalışma (dakika); süren çalışma şu ana kadar sayılır."""
    return sum(int(((x.end_at or utcnow()) - x.start_at).total_seconds()) for x in items) // 60


def fmt_minutes(m):
    return f"{m // 60} saat {m % 60} dk"


def in_factory(db, o):
    if any(r.status == "ACIK" for r in o.receipts):
        return True
    return name_key(o.status.name) in {name_key(x) for x in get_setting(db, "fabrikadaki_servis_durumlari")}


def set_status(db, o, action, factory):
    """"Fabrikaya Gönderilecek" işin durumu korunur: depo, gelecek ürünleri bu durumdan görür."""
    if name_key(o.status.name) == name_key(EXPECTED_STATUS):
        return
    want = name_key(STATUS_AFTER[action][factory])
    for s in db.execute(select(ServiceDef).where(ServiceDef.kind == "servis_durumu", ServiceDef.is_active.is_(True))).scalars():
        if name_key(s.name) == want:
            o.status_id = s.id


def new_file_count(db, o, items, user_id):
    """Personelin bu işe eklediği dosyalar. İş yeniden başlatıldıysa yalnızca önceki bitişten sonra eklenenler sayılır."""
    last = max((x.end_at for x in items if x.finished), default=None)
    stmt = (select(func.count(StoredFile.id)).join(Attachment, Attachment.file_id == StoredFile.id)
            .where(Attachment.entity_type == "srv_order", Attachment.entity_id == o.id, StoredFile.purpose == "servis_dosya",
                   StoredFile.uploaded_by.in_([user_id, o.staff_id])))
    return db.execute(stmt.where(StoredFile.uploaded_at > last) if last else stmt).scalar()


def start(db, o, items, user_id):
    if state(items) == "CALISIYOR":
        raise UserError("Bu iş zaten başlatılmış.")
    factory = in_factory(db, o)
    now = utcnow()
    db.add(WorkSession(order_id=o.id, staff_id=o.staff_id, start_at=now, started_by=user_id))
    if not factory and o.visit_start is None:  # servis formundaki gidiş saati
        o.visit_start = _local_minute(now)
    set_status(db, o, "baslat", factory)


def pause(db, o, items, reason, note):
    if state(items) != "CALISIYOR":
        raise UserError("Duruş yalnızca başlatılmış işe girilir.")
    stop(items, reason, note)
    set_status(db, o, "durus", in_factory(db, o))


def finish(db, o, items):
    if state(items) not in ("CALISIYOR", "DURUS"):
        raise UserError("Bitirmek için önce işi başlatın.")
    factory = in_factory(db, o)
    if state(items) == "CALISIYOR":
        stop(items)
    items[-1].finished = True
    end = _local_minute(items[-1].end_at)
    if not factory and o.visit_start and end > o.visit_start:  # formdaki ayrılış saati
        o.visit_end = end
    set_status(db, o, "bitir", factory)


def stop(items, reason="", note=""):
    x = items[-1]
    x.end_at, x.reason, x.note = utcnow(), reason, note


def stop_open(db, o, reason):
    """İş kapanınca veya başka personele geçince süren çalışmayı durdurur."""
    items = sessions(db, o.id)
    if state(items) == "CALISIYOR":
        stop(items, reason)


def _local_minute(dt):
    return to_local(dt).replace(tzinfo=None, second=0, microsecond=0)
