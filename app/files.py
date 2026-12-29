"""Dosya yükleme, tür kontrolü ve saklama."""
import hashlib
import io
import mimetypes
import os
import uuid
from datetime import datetime
from pathlib import Path

from starlette.concurrency import run_in_threadpool

from . import config
from .models import StoredFile
from .utils import UserError

IMAGE_EXT = {"jpg", "jpeg", "png", "webp", "heic", "heif"}
PHOTO_DOC_EXT = IMAGE_EXT | {"pdf"}
VIDEO_EXT = {"mp4", "mov", "3gp"}

PURPOSES = {
    # amaç: (izinli uzantılar, açıklama)
    "urun_excel": ({"xlsx", "xlsm"}, "Excel"),
    "satinalma_excel": ({"xlsx", "xlsm"}, "Excel"),
    "dokuman_zip": ({"zip", "rar"}, "ZIP veya RAR"),
    "dokuman": (None, "Teknik doküman"),  # uzantılar ayarlardan
    "ssh_etiket": (IMAGE_EXT, "Fotoğraf"),
    "tehlikeli_form": (PHOTO_DOC_EXT, "Fotoğraf veya PDF"),
    "atik_belge": (PHOTO_DOC_EXT, "Fotoğraf veya PDF"),
    "hurda_belge": (PHOTO_DOC_EXT, "Fotoğraf veya PDF"),
    "gkk_foto": (PHOTO_DOC_EXT, "Fotoğraf veya PDF"),
    "servis_dosya": (PHOTO_DOC_EXT | VIDEO_EXT, "Fotoğraf, video veya PDF"),
    "personel_imza": (IMAGE_EXT, "İmza fotoğrafı"),
    "musteri_imza": ({"png"}, "Müşteri imzası"),
    "servis_dokuman": (PHOTO_DOC_EXT | {"docx", "xlsx"}, "Servis dokümanı"),
    "liste_yukleme": ({"xlsx", "xlsm", "csv"}, "Excel (.xlsx) veya CSV"),
    "servis_aktarim": ({"xlsx", "xlsm", "csv"}, "Excel (.xlsx) veya CSV"),
    "servis_patlak": (PHOTO_DOC_EXT, "Parça şeması"),
    "urun_foto": (IMAGE_EXT, "Ürün fotoğrafı"),
}

MAGIC = {
    "pdf": [b"%PDF"],
    "png": [b"\x89PNG"],
    "jpg": [b"\xff\xd8\xff"],
    "jpeg": [b"\xff\xd8\xff"],
    "webp": [b"RIFF"],
    "zip": [b"PK\x03\x04", b"PK\x05\x06"],
    "rar": [b"Rar!\x1a\x07"],
    "xlsx": [b"PK\x03\x04"],
    "xlsm": [b"PK\x03\x04"],
    "docx": [b"PK\x03\x04"],
}


def ext_of(name: str) -> str:
    return Path(name or "").suffix.lower().lstrip(".")


def safe_name(name: str) -> str:
    name = os.path.basename((name or "dosya").replace("\\", "/"))
    name = "".join(c for c in name if c.isprintable() and c not in '<>:"|?*')
    return name[:200] or "dosya"


def check_content(ext: str, head: bytes):
    sigs = MAGIC.get(ext)
    if sigs and not any(head.startswith(s) for s in sigs):
        raise UserError("Dosya içeriği uzantısıyla uyuşmuyor. Lütfen geçerli bir dosya seçin.")
    if ext in {"heic", "heif"} | VIDEO_EXT and b"ftyp" not in head[:16]:
        raise UserError("Dosya içeriği uzantısıyla uyuşmuyor.")


def _prepare(name, purpose, size, head, allowed_ext=None):
    """Dosyayı denetler; (temiz ad, saklanacağı göreli yol) döner."""
    name = safe_name(name)
    ext = ext_of(name)
    allowed = allowed_ext if allowed_ext is not None else PURPOSES.get(purpose, (None, ""))[0]
    if allowed is not None and ext not in allowed:
        raise UserError(f"Bu alana yalnızca şu dosya türleri yüklenebilir: {', '.join(sorted(allowed))}.")
    limit = config.MAX_ZIP_MB if purpose == "dokuman_zip" else config.MAX_VIDEO_MB if ext in VIDEO_EXT else config.MAX_UPLOAD_MB
    if size == 0:
        raise UserError("Dosya boş.")
    if size > limit * 1024 * 1024:
        raise UserError(f"Dosya boyutu en fazla {limit} MB olabilir.")
    check_content(ext, head)
    now = datetime.now()
    return name, Path(purpose) / f"{now:%Y}" / f"{now:%m}" / f"{uuid.uuid4().hex}.{ext or 'bin'}"


def _copy(src, rel):
    """Akışı parça parça diske yazar (büyük video belleğe alınmaz); (boyut, sha256) döner."""
    full = config.UPLOAD_DIR / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    sha, size = hashlib.sha256(), 0
    try:
        with open(full, "wb") as out:
            while chunk := src.read(1024 * 1024):
                sha.update(chunk)
                size += len(chunk)
                out.write(chunk)
    except BaseException:
        full.unlink(missing_ok=True)
        raise
    return size, sha.hexdigest()


def _record(db, name, rel, size, sha, purpose, user_id, entity_type=None, entity_id=None):
    sf = StoredFile(purpose=purpose, original_name=name, stored_path=str(rel),
                    mime=mimetypes.guess_type(name)[0] or "application/octet-stream",
                    size=size, sha256=sha, uploaded_by=user_id, entity_type=entity_type, entity_id=entity_id)
    db.add(sf)
    db.flush()
    return sf


def store_bytes(db, data: bytes, original_name: str, purpose: str, user_id, allowed_ext=None,
                entity_type=None, entity_id=None) -> StoredFile:
    name, rel = _prepare(original_name, purpose, len(data), data[:16], allowed_ext)
    return _record(db, name, rel, *_copy(io.BytesIO(data), rel), purpose, user_id, entity_type, entity_id)


async def store_upload(db, upload, purpose, user_id, allowed_ext=None, required=True):
    if upload is None or not getattr(upload, "filename", ""):
        if required:
            raise UserError("Lütfen bir dosya seçin.")
        return None
    src = upload.file
    size = src.seek(0, os.SEEK_END)
    src.seek(0)
    head = src.read(16)
    src.seek(0)
    name, rel = _prepare(upload.filename, purpose, size, head, allowed_ext)
    return _record(db, name, rel, *await run_in_threadpool(_copy, src, rel), purpose, user_id)


def open_path(sf) -> str:
    """Dosyayı tarayıcıda açan adres. Tarayıcı bazı videoları (iPhone .mov) tek başına oynatmayıp indirdiği için video oynatma sayfasında açılır."""
    page = sf.mime.startswith("video/") or ext_of(sf.original_name) in {"heic", "heif"}
    return f"/dosya/{sf.id}/ac" if page else f"/dosya/{sf.id}"


def full_path(sf: StoredFile) -> Path:
    p = (config.UPLOAD_DIR / sf.stored_path).resolve()
    if not str(p).startswith(str(config.UPLOAD_DIR.resolve())):
        raise UserError("Geçersiz dosya yolu.")
    return p


def attach_pending(db, file_id, purpose, user_id, entity_type, entity_id, required=False):
    """Önceden (AJAX ile) yüklenmiş bir dosyayı kayda bağlar. Sunucu tarafı kontrol."""
    if not file_id:
        if required:
            raise UserError("Zorunlu dosya yüklenmemiş.")
        return None
    try:
        fid = int(file_id)
    except (TypeError, ValueError):
        raise UserError("Geçersiz dosya.")
    sf = db.get(StoredFile, fid)
    if sf is None or sf.purpose != purpose or sf.uploaded_by != user_id:
        raise UserError("Yüklenen dosya bulunamadı. Lütfen dosyayı tekrar yükleyin.")
    if sf.entity_type is not None:
        raise UserError("Bu dosya başka bir kayda bağlanmış. Lütfen dosyayı tekrar yükleyin.")
    if not full_path(sf).exists():
        raise UserError("Dosya sunucuda bulunamadı. Lütfen tekrar yükleyin.")
    sf.entity_type = entity_type
    sf.entity_id = entity_id
    return sf


def attach_photos(db, form, name, user_id, entity_type, entity_id, minimum, purpose="urun_foto"):
    """Gelen ürün fotoğraflarını kayda bağlar. En az `minimum` farklı fotoğraf zorunludur (sunucu kontrolü)."""
    from .models import Attachment
    ids = []
    for v in form.getlist(name):
        if v and v not in ids:
            ids.append(v)
    if len(ids) < minimum:
        raise UserError(f"Her ürün için en az {minimum} ürün fotoğrafı yüklenmelidir (yüklenen: {len(ids)}). "
                        "Diğer bilgileriniz korunmuştur; eksik fotoğrafları ekleyip tekrar kaydedin.")
    if len(ids) > 30:
        raise UserError("En fazla 30 ürün fotoğrafı yüklenebilir.")
    out = []
    for fid in ids:
        sf = attach_pending(db, fid, purpose, user_id, entity_type, entity_id, required=True)
        db.add(Attachment(entity_type=entity_type, entity_id=entity_id, file_id=sf.id))
        out.append(sf)
    return out


def photos_of(db, entity_type, entity_id, purpose="urun_foto"):
    from sqlalchemy import select
    from .models import Attachment
    return db.execute(select(StoredFile).join(Attachment, Attachment.file_id == StoredFile.id)
                      .where(Attachment.entity_type == entity_type, Attachment.entity_id == entity_id,
                             *([StoredFile.purpose == purpose] if purpose else []))
                      .order_by(StoredFile.id)).scalars().all()
