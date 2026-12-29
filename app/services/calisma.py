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


def current(items):
    """Son Bitir'den sonraki kayıtlar (iş yeniden başlatılmış olabilir)."""
    last = max((i for i, x in enumerate(items) if x.finished), default=-1)
    return items[last + 1:]


def state(items):
    """İşin durumu; birlikte yapılan işte bir kişi bile çalışıyorsa iş çalışılıyor sayılır."""
    now = current(items)
    if not now:
        return "BITTI" if items else "BASLAMADI"
    return "CALISIYOR" if any(x.end_at is None for x in now) else "DURUS"


def person_state(items, user_id):
    now = current(items)
    return state([x for x in now if x.staff_id == user_id]) if now else state(items)


def _badge(key, items):
    text, color = LABELS[key]
    if key == "DURUS":
        reason = max(items, key=lambda x: x.end_at).reason
        text += f": {reason}" if reason else ""
    return {"badge": text, "color": color}


def badge(items):
    return _badge(state(items), current(items))


def person_badge(items, user_id):
    return _badge(person_state(items, user_id), [x for x in current(items) if x.staff_id == user_id])


def minutes(items):
    """Duruşlar hariç toplam çalışma (dakika); süren çalışma şu ana kadar, birlikte çalışılan süre bir kez sayılır."""
    now, total, until = utcnow(), 0, None
    for a, b in sorted((x.start_at, x.end_at or now) for x in items):
        a = max(a, until) if until else a
        if b > a:
            total += (b - a).total_seconds()
            until = b
    return int(total) // 60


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
    """Atanan personelin bu işe eklediği dosyalar. İş yeniden başlatıldıysa yalnızca önceki bitişten sonra eklenenler sayılır."""
    last = max((x.finished_at or x.end_at for x in items if x.finished), default=None)
    stmt = (select(func.count(StoredFile.id)).join(Attachment, Attachment.file_id == StoredFile.id)
            .where(Attachment.entity_type == "srv_order", Attachment.entity_id == o.id, StoredFile.purpose == "servis_dosya",
                   StoredFile.uploaded_by.in_({user_id, *(u.id for u in o.team)})))
    return db.execute(stmt.where(StoredFile.uploaded_at > last) if last else stmt).scalar()


def start(db, o, items, user_id, targets):
    """targets: süresi başlayacak personel."""
    todo = [i for i in targets if person_state(items, i) != "CALISIYOR"]
    if not todo:
        raise UserError("Bu iş zaten başlatılmış.")
    factory = in_factory(db, o)
    now = utcnow()
    db.add_all([WorkSession(order_id=o.id, staff_id=i, start_at=now, started_by=user_id) for i in todo])
    if not factory and o.visit_start is None:  # servis formundaki gidiş saati
        o.visit_start = _local_minute(now)
    set_status(db, o, "baslat", factory)


def pause(db, o, items, reason, note, targets):
    running = [x for x in items if x.end_at is None]
    if not any(x.staff_id in targets for x in running):
        raise UserError("Duruş yalnızca başlatılmış işe girilir.")
    stop([x for x in running if x.staff_id in targets], reason, note)
    if all(x.staff_id in targets for x in running):  # birlikte yapılan işte başkası çalışmayı sürdürüyorsa işin durumu değişmez
        set_status(db, o, "durus", in_factory(db, o))


def finish(db, o, items):
    """İşi atanan herkes için bitirir; süren çalışmaların hepsi durur."""
    now = current(items)
    if not now:
        raise UserError("Bitirmek için önce işi başlatın.")
    factory = in_factory(db, o)
    running = [x for x in now if x.end_at is None]
    stop(running)
    for x in {*running, now[-1]}:
        x.finished, x.finished_at = True, utcnow()
    end = _local_minute(max(x.end_at for x in now))
    if not factory and o.visit_start and end > o.visit_start:  # formdaki ayrılış saati
        o.visit_end = end
    set_status(db, o, "bitir", factory)


def stop(items, reason="", note=""):
    at = utcnow()
    for x in items:
        x.end_at, x.reason, x.note = at, reason, note


def stop_open(db, o, reason, keep=()):
    """İş kapanınca veya personel işten alınınca süren çalışmayı durdurur (keep: çalışması sürecek personel)."""
    stop([x for x in sessions(db, o.id) if x.end_at is None and x.staff_id not in keep], reason)


def _local_minute(dt):
    return to_local(dt).replace(tzinfo=None, second=0, microsecond=0)
