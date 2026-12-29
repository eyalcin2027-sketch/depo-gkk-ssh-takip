"""Fieldco'daki servis dosyalarını ve müşteri imzalarını iş emirlerine aktarır (scripts/fieldco_dosyalari.py kullanır).

Liste sütunları: Dosya No; Klasör; Dosya Adı; Açıklama. Dosya adı Fieldco servis no'su ile başlar.
Yeniden çalıştırılabilir: iş emrinde bulunan dosya ikinci kez indirilmez.
"""
import csv
import io
import re
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import quote

from sqlalchemy import select

from ..files import PURPOSES, ext_of, full_path, store_bytes
from ..models import Attachment, StoredFile
from ..models_servis import ServiceOrder
from ..security import audit
from ..utils import UserError, clean, rec_no

BASE_URL = "https://storage.googleapis.com/solionbattery-mbm-bucket/"
FOLDERS = {"IsemriDosya", "imza"}
ALLOWED = PURPOSES["servis_dosya"][0] | {"docx", "xlsx"}
SIGNS = [(b"\xff\xd8\xff", "jpg"), (b"\x89PNG", "png"), (b"RIFF", "webp"), (b"%PDF", "pdf")]


def read_list(path):
    """[(dosya no, klasör, yol, açıklama)], eskiden yeniye."""
    rows = list(csv.reader(io.StringIO(path.read_bytes().decode("utf-8-sig")), delimiter=";"))
    if not rows or rows[0] != ["Dosya No", "Klasör", "Dosya Adı", "Açıklama"]:
        raise UserError("Dosya listesi tanınmadı. Başlıklar: Dosya No; Klasör; Dosya Adı; Açıklama")
    out = {}
    for r in rows[1:]:
        if len(r) != 4 or not r[0].isdecimal() or r[1] not in FOLDERS or ".." in r[2]:
            raise UserError(f"Dosya listesinde geçersiz satır: {r}")
        out[(r[1], r[2])] = (int(r[0]), r[1], r[2], r[3].strip())  # aynı imza dosyası iki kez listelenebilir
    return sorted(out.values())


def service_no(name):
    m = re.match(r"(\d+)(?=[_.])", name.rsplit("/", 1)[-1])
    return m[1] if m else ""


def stored_name(folder, name):
    base = name.rsplit("/", 1)[-1]
    return f"imza_{base}" if folder == "imza" else base


def uploaded_at(name):
    """Dosya adının sonundaki saniye veya milisaniye damgası (UTC); yoksa None."""
    m = re.search(r"_(\d{10})(\d{3})?\.\w+$", name)
    return datetime.fromtimestamp(int(m[1]), timezone.utc).replace(tzinfo=None) if m else None


def _named_by_content(data, name):
    """Uzantısı yanlış yazılmış resim/PDF, içeriğine göre adlandırılır (ör. png içerikli .jpg)."""
    real = next((e for sig, e in SIGNS if data.startswith(sig)), None)
    same = {"jpeg": "jpg"}.get(ext_of(name), ext_of(name))
    return f"{name}.{real}" if real and real != same else name


def transfer(session, user_id, items, fetch, save=False, log=print):
    """fetch(yol) → bayt. save=False: indirmeden sayar. İndirme sırasında veritabanı kilitlenmez, her dosya ayrı kaydedilir."""
    from ..models import User
    with session() as db:
        orders = {o.ext_no: o.id for o in db.execute(select(ServiceOrder).where(ServiceOrder.ext_no != "")).scalars()}
        have = {(eid, name) for eid, name in db.execute(
            select(Attachment.entity_id, StoredFile.original_name).join(StoredFile, Attachment.file_id == StoredFile.id)
            .where(Attachment.entity_type == "srv_order"))}
    result, missing, errors, added = Counter(), Counter(), [], Counter()
    for i, (_, folder, path, note) in enumerate(items, 1):
        no, name = service_no(path), stored_name(folder, path)
        oid = orders.get(no)
        if oid is None:
            missing[no or path] += 1
            continue
        if any((oid, n) in have for n in (name, *(f"{name}.{e}" for _, e in SIGNS))):
            result["zaten var"] += 1
            continue
        if not save:
            result["aktarılacak"] += 1
            continue
        sf = None
        try:
            data = fetch(f"{folder}/{path}")
            with session() as db:
                sf = store_bytes(db, data, _named_by_content(data, name), "servis_dosya", user_id, ALLOWED, "srv_order", oid)
                sf.note = clean(f"Müşteri imzası: {note}" if folder == "imza" else note, 1000)
                sf.uploaded_at = uploaded_at(path) or sf.uploaded_at
                db.add(Attachment(entity_type="srv_order", entity_id=oid, file_id=sf.id))
                db.commit()
        except Exception as e:  # tek dosyanın hatası aktarımı durdurmaz; yeniden çalıştırınca tekrar denenir
            if sf is not None:
                full_path(sf).unlink(missing_ok=True)
            errors.append(f"{folder}/{path}: {e}")
            continue
        have.add((oid, name))
        added[oid] += 1
        result["aktarıldı"] += 1
        if i % 50 == 0:
            log(f"{i} / {len(items)}")
    if added:
        with session() as db:
            user = db.get(User, user_id)
            for oid, n in added.items():
                audit(db, user, "SERVIS_DOSYA", "srv_order", oid, rec_no("SRV", oid), None, {"dosya_sayisi": n}, note="Fieldco'dan aktarıldı")
            db.commit()
    return result, missing, errors


def http_fetch(client):
    def fetch(path):
        r = client.get(BASE_URL + quote(path))
        r.raise_for_status()
        return r.content
    return fetch
