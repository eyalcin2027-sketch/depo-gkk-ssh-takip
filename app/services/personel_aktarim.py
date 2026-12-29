"""Fieldco servis listesinde adı geçen personeli kullanıcı olarak açma ve eski servislerine bağlama (scripts/ssh_personel_ekle.py)."""
import re
import secrets
from collections import Counter, defaultdict
from difflib import SequenceMatcher

from sqlalchemy import select

from ..files import full_path
from ..models import StoredFile, User, UserPermission
from ..models_servis import ServiceOrder, set_staff
from ..security import audit, hash_password
from ..utils import UserError, clean, fold, name_key, rec_no
from .servis_aktarim import guess, is_unit, read_file, split_names

PERMS = [("srv.servis", "goruntule"), ("srv.servis", "belge")]
COMPANY = {"ltd", "sti", "as", "san", "tic", "servis", "servisi", "teknik", "elektrik", "elektronik", "makina", "makine", "firma", "bayi", "dis", "ekip",
           "ekibi", "merkez", "fabrika", "depo", "solion", "enerji", "forklift", "otomasyon", "test", "personel", "genel", "admin", "destek"}
HEADERS = ["Listedeki ad", "Servis", "Açık", "Eklenecek ad", "Kullanıcı adı", "Uyarı"]


def words(name):
    return re.findall(r"[a-z0-9]+", fold(name))


def staff_by_service(db, paths=()):
    """{servis no: personel}, okunan dosyalar. Dosya verilmezse siteye yüklenmiş servis listeleri okunur; yeni dosya eskisini geçer."""
    if not paths:
        paths = [full_path(f) for f in db.execute(select(StoredFile).where(StoredFile.entity_type == "aktarim_servisler").order_by(StoredFile.id)).scalars()]
    out, used = {}, []
    for p in paths:
        if not p.exists():
            raise UserError(f"Dosya bulunamadı: {p}")
        headers, rows = read_file(p, "servisler")
        cols = guess("servisler", headers)
        if "ext_no" not in cols or "staff" not in cols:
            raise UserError(f"{p.name}: servis no veya personel sütunu bulunamadı.")
        for _, r in rows:
            no, name = (clean(r[cols[k]][0]) if cols[k] < len(r) else "" for k in ("ext_no", "staff"))
            if no and name not in ("", "-", "—"):
                out[no] = " ".join(name.split())
        used.append((p.name, headers[cols["staff"]], len(rows)))
    if not used:
        raise UserError("Siteye yüklenmiş servis listesi bulunamadı. Dosyanın yolunu verin.")
    return out, used


def unlinked(db, by_no):
    """{ad anahtarı: (en sık yazılış, bağlanmadığı iş emirleri)}. İki adlı servis iki kişide de sayılır.

    Personeli boş olan veya listedeki adlardan yalnızca bir kısmı bağlanmış servisler alınır; elle başka birine atanmış işe dokunulmaz.
    Birim adı yanında kişi varsa yalnızca kişi alınır.
    """
    spell, jobs = defaultdict(Counter), defaultdict(list)
    for o in db.execute(select(ServiceOrder).where(ServiceOrder.ext_no != "").order_by(ServiceOrder.id)).scalars():
        names = split_names(by_no.get(o.ext_no))
        names = [n for n in names if not is_unit(n)] or names
        now = {name_key(u.full_name) for u in o.team}
        if now <= {name_key(n) for n in names}:
            for n in names:
                if name_key(n) not in now:
                    spell[name_key(n)][n] += 1
                    jobs[name_key(n)].append(o)
    return {k: (spell[k].most_common(1)[0][0], jobs[k]) for k in sorted(jobs, key=lambda k: -len(jobs[k]))}


def close(a, b):
    """Aynı kişinin farklı yazılışı olabilir mi: aynı kelimeler, eksik soyad/ikinci ad veya birkaç harf farkı."""
    x, y = words(a), words(b)
    if not x or not y:
        return False
    return set(x) <= set(y) or set(y) <= set(x) or SequenceMatcher(None, " ".join(sorted(x)), " ".join(sorted(y))).ratio() >= 0.85


def same_person(name, users):
    """Adı biraz farklı yazılmış, sitede kayıtlı tek kişi ("Yusuf Çakmak" / "Yusuf Emre Çakmak", "Sütcü" / "SÜTÇÜ")."""
    w = set(words(name))
    found = [u for u in users if (x := set(words(u.full_name))) == w or (len(w & x) >= 2 and (w <= x or x <= w))]
    return found[0] if len(found) == 1 else None


def warnings(name, others, users):
    out = []
    w = words(name)
    if set(w) & COMPANY or re.search(r"a\.\s?ş|\d", name.lower()):
        out.append("kişi olmayabilir")
    elif len(w) < 2:
        out.append("soyadı yok")
    if " - " in name:
        out.append("birden çok kişi olabilir")
    out += [f"benzer: {o}" for o in others if name_key(o) != name_key(name) and close(o, name)]
    out += [f"sitedeki kullanıcıya benzer: {u.full_name}{'' if u.is_active else ' (pasif)'}" for u in users
            if name_key(u.full_name) != name_key(name) and close(u.full_name, name)]
    return out


def username(name, taken):
    base = (".".join(words(name)) or "personel")[:70]
    base = base if len(base) >= 3 else f"{base}.personel"
    return next(x for i in range(1, 10000) if (x := base if i == 1 else f"{base}{i}") not in taken)


def plan(db, by_no):
    """[(ad, servis sayısı, açık servis sayısı, eklenecek ad, kullanıcı adı, uyarılar)]. Kayıtlı kullanıcıda kullanıcı adı mevcut hesaptır."""
    people = unlinked(db, by_no)
    users = db.execute(select(User).order_by(User.id)).scalars().all()
    known, taken = {name_key(u.full_name): u for u in users}, {u.username for u in users}
    names, rows = [n for n, _ in people.values()], []
    for k, (name, orders) in people.items():
        u = known.get(k)
        if u:
            login, notes = u.username, ["sitede kayıtlı; yalnızca servisleri bağlanır"]
        elif is_unit(name):
            rows.append((name, len(orders), sum(o.closed_at is None for o in orders), "", "", "birim adı, kişi değil; personel boş kalır"))
            continue
        elif u := same_person(name, users):
            login, notes = u.username, [f"sitedeki {u.full_name} sayıldı; farklı kişiyse Eklenecek ad sütununu düzeltin"]
        else:
            login, notes = username(name, taken), warnings(name, names, users)
            taken.add(login)
        rows.append((name, len(orders), sum(o.closed_at is None for o in orders), u.full_name if u else name, login, "; ".join(notes)))
    return rows


def new_password():
    """Telefonda kolay yazılan, karışan harfleri içermeyen parola (yaklaşık 59 bit)."""
    chars = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(chars) for _ in range(4)) for _ in range(3))


def apply(db, actor, by_no, decisions):
    """decisions: {ad anahtarı: eklenecek ad ("" ise atlanır)}. Döner: (yeni [(kullanıcı, parola)], {ad: bağlanan servis}, atlananlar).

    Kaydetmez; çağıran commit eder. Mevcut kullanıcının parolası ve yetkileri değişmez, atanmış personel işten alınmaz.
    """
    people = unlinked(db, by_no)
    missing = [n for k, (n, _) in people.items() if k not in decisions]
    if missing:
        raise UserError(f"Onaylı listede olmayan personel var: {', '.join(missing)}. Listeyi yeniden çıkarın.")
    users = db.execute(select(User)).scalars().all()
    known, taken = defaultdict(list), {u.username for u in users}
    for u in users:
        known[name_key(u.full_name)].append(u)
    new, linked, skipped, add = [], Counter(), [], defaultdict(list)
    for k, (name, orders) in people.items():
        full = clean(" ".join(decisions[k].split()), 150)
        if not full:
            skipped.append(name)
            continue
        match = known[name_key(full)]
        if len(match) > 1:
            raise UserError(f"{full} adında birden çok kullanıcı var; önce Kullanıcı ve Yetki Yönetimi'nde düzeltin.")
        if match:
            u = match[0]
        else:
            pw = new_password()
            u = User(username=username(full, taken), full_name=full, password_hash=hash_password(pw), can_login=True, is_admin=False, is_active=True,
                     is_ssh_staff=True, own_jobs_only=True, must_change_pw=True)
            db.add(u)
            db.flush()
            db.add_all([UserPermission(user_id=u.id, page_key=p, action=a) for p, a in PERMS])
            audit(db, actor, "KULLANICI_OLUSTURMA", "user", u.id, u.username, None,
                  {"ad": full, "ssh_personeli": True, "yalniz_kendi_isleri": True, "giris": True}, note="Fieldco servis listesindeki personel")
            taken.add(u.username)
            known[name_key(full)].append(u)
            new.append((u, pw))
        for o in orders:
            add[o].append(u)
    for o, found in add.items():
        order = [name_key(n) for n in split_names(by_no[o.ext_no])]
        found.sort(key=lambda u: order.index(name_key(u.full_name)) if name_key(u.full_name) in order else len(order))
        old = o.staff_names
        if set_staff(db, o, [u.id for u in [*o.team, *found]]):
            linked.update({u.full_name for u in found if u.full_name not in old.people})
            audit(db, actor, "SERVIS_ATAMA", "srv_order", o.id, rec_no("SRV", o.id), {"personel": old or None}, {"personel": o.staff_names},
                  note=f"Fieldco servis listesindeki personel: {by_no[o.ext_no]}")
    db.flush()
    return new, linked, skipped
