"""Fieldco'dan indirilen Excel/CSV listelerinin aktarılması.

Sütunlar başlıktan tahmin edilir, kullanıcı ekranda düzeltebilir. Aynı dosya yeniden aktarılabilir: kayıt varsa yalnızca
boş alanları doldurulur, yenisi açılmaz. Hatalı satır atlanır ve bildirilir. Satırdaki bütün değerler, veritabanına bir şey
eklenmeden önce doğrulanır; bu yüzden hatalı satır yarım kayıt bırakmaz.
"""
import csv
import io
from collections import Counter
from datetime import date, datetime, timezone

from openpyxl import load_workbook
from sqlalchemy import select

from ..models import Customer, Product, User
from ..models_servis import (Accessory, CustomerLocation, Fault, Labor, Machine, ServiceDef, ServiceOrder, ServiceRegion)
from ..utils import TZ, UserError, clean, get_setting, name_key, parse_decimal
from .excel_io import cell_text, norm_header

MAX_ROWS = 50000


def F(name, label, req=False, *aliases, kind="text"):
    return dict(name=name, label=label, req=req, kind=kind, keys=[norm_header(x) for x in (label, *aliases)])


ADDR = [F("city", "İl", False, "Şehir"), F("district", "İlçe"), F("neighborhood", "Mahalle"), F("address", "Adres"),
        F("gps", "GPS konum", False, "GPS koordinatları", "GPS", "Konum bilgisi")]
CUST = F("customer", "Müşteri", True, "Müşteri adı", "Müşteri ünvanı", "Ünvan", "Firma", "Firma adı", "Cari")
DEVICE = F("device", "Ürün kategori", False, "Cihaz", "Ürün kategorisi", "Cihaz adı", "Kategori")
BRAND = F("brand", "Marka", False, "Marka adı")
MODEL = F("model", "Model", False, "Ürün adı", "Ürün", "Model adı")
NOTE = F("note", "Açıklama", False, "Not", "Notlar", "Özel açıklama")
PRICE = [F("price", "Fiyat", False, "Saat ücreti", "Km başı ücret", "Ücret", "Birim fiyat", kind="num"), F("currency", "Para birimi", False, "Döviz", "Birim")]

KINDS = {
    "musteriler": dict(title="Müşteriler", source="Tanımlar > Müşteriler", fields=[
        F("name", "Müşteri ünvanı", True, "Ünvan", "Müşteri", "Müşteri adı", "Firma", "Firma adı", "Ad"),
        F("contact", "Yetkili", False, "Yetkili adı", "Yetkili kişi"), F("phone", "Telefon", False, "Telefon no", "Sabit telefon"),
        F("mobile", "Cep telefonu", False, "Cep", "GSM", "Cep tel"), F("email", "E-posta", False, "Eposta", "E mail", "Mail"), *ADDR,
        F("postal_code", "Posta kodu"), F("party_type", "Alıcı / Satıcı", False, "Alıcı/Satıcı", "Tip"), NOTE]),
    "lokasyonlar": dict(title="Müşteri lokasyonları", source="Tanımlar > Müşteri Lokasyonları", fields=[
        CUST, F("name", "Lokasyon", True, "Lokasyon adı", "Konum", "Şube", "Şube adı"), F("branch_code", "Şube kodu"),
        F("contact_first", "Yetkili adı", False, "Yetkili"), F("contact_last", "Yetkili soyadı"), F("mobile", "Cep telefonu", False, "Cep"),
        F("phone", "Telefon no", False, "Telefon"), *ADDR, F("location_type", "Lokasyon tipi"), NOTE]),
    "urunler": dict(title="Müşteri ürünleri (seri numaralı)", source="Müşteri ürünleri listesi", fields=[
        F("serial_no", "Seri no", True, "Seri numarası", "Serino"), CUST, F("location", "Konum", False, "Lokasyon", "Lokasyon adı"),
        MODEL, DEVICE, BRAND, F("stock_code", "Stok kodu", False, "Ürün kodu"),
        F("warranty_end", "Garanti bitiş tarihi", False, "Garanti bitiş", "Garanti bitişi", kind="date"), NOTE]),
    "parcalar": dict(title="Yedek parça bilgileri (fiyat, marka ...)", source="Tanımlar > Ürün ve Yedek Parçalar",
                     help="Ürünler, ürün Excel'indeki stok koduyla eşleştirilir; listede olmayan parça eklenmez.", fields=[
        F("stock_code", "Stok kodu", True, "Ürün kodu", "Parça kodu", "Kod"), F("category", "Kategori"),
        F("device", "Ürün kategori", False, "Cihaz", "Ürün kategorisi"), BRAND, F("features", "Özellikler", False, "Özellik"),
        F("buy_price", "Alış fiyatı", kind="num"), F("sell_price", "Satış fiyatı", False, "Fiyat", kind="num"),
        F("currency", "Para birimi", False, "Döviz"), F("labor", "İşçilik")]),
    "servisler": dict(title="Servis kayıtları (geçmiş iş emirleri)", source="Günlük İşlemler > Servis Listesi", fields=[
        F("ext_no", "Servis no", True, "No", "İş emri no", "İş emri", "Servis numarası", "Id", "Kayıt no"),
        F("opened", "Kayıt tarihi", True, "Tarih", "Açılış tarihi", "Servis tarihi", "Oluşturma tarihi", "Geliş tarihi", kind="date"),
        F("closed", "Kapanış tarihi", False, "Bitiş tarihi", "Kapatma tarihi", "Teslim tarihi", kind="date"), CUST,
        F("location", "Konum", False, "Lokasyon", "Lokasyon adı"), F("serial_no", "Seri no", False, "Seri numarası", "Serino"),
        MODEL, DEVICE, BRAND, F("status", "Servis durumu", False, "Durum", "Son durum"), F("type", "Servis türü", False, "Servis tipi", "Tür"),
        F("request", "İstek şekli"), F("priority", "Öncelik seviyesi", False, "Öncelik"),
        F("staff", "Personel", False, "Teknisyen", "Servis personeli", "Atanan personel"), F("region", "Servis", False, "Bölge", "Servis adı"),
        F("complaint", "Arıza", False, "Arıza açıklaması", "Şikayet", "Bildirilen arıza", "Servis detayı", "Müşteri şikayeti"),
        F("done", "Yapılanlar", False, "Yapılan işlem", "Yapılan işlemler", "Yapılan iş"), NOTE]),
    "bolgeler": dict(title="Servisler (bölgeler)", source="Hizmetler > Servisler", model=ServiceRegion, fields=[
        F("name", "Ad", True, "Servis adı", "Bölge adı", "Bölge", "Servis"), F("company", "Firma", False, "Firma adı", "Ünvan"),
        F("contact", "Yetkili"), F("phone", "Telefon", False, "Telefon no"), F("city", "İl"), F("district", "İlçe"), F("address", "Adres"), NOTE]),
    "iscilikler": dict(title="İşçilikler", source="Tanımlar > İşçilikler", model=Labor, fields=[
        F("name", "Ad", True, "İşçilik adı", "İşçilik"), F("code", "İşçilik kodu", False, "Kod"), *PRICE, NOTE]),
    "arizalar": dict(title="Arızalar", source="Tanımlar > Arızalar", model=Fault, fields=[
        F("name", "Arıza adı", True, "Arıza", "Ad"), F("type", "Arıza tipi", False, "Tip"), DEVICE, BRAND, NOTE]),
    "aksesuarlar": dict(title="Aksesuarlar", source="Tanımlar > Aksesuarlar", model=Accessory, fields=[
        F("name", "Ad", True, "Aksesuar adı", "Aksesuar"), DEVICE, BRAND, NOTE]),
    "yapilanlar": dict(title="Yapılanlar", source="Tanımlar > Yapılanlar", model=ServiceDef, kind="yapilan", fields=[
        F("name", "Ad", True, "Yapılan işlem", "Yapılanlar", "Tanım", "Açıklama")]),
}


# ------------------------------------------------------------------ dosya okuma
def read_file(path, kind):
    """(başlıklar, [(satır no, [(metin, ham değer), ...])]). Başlık satırı, en çok sütun adının tanındığı satırdır."""
    if str(path).lower().endswith(".csv"):
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1254", errors="replace")
        delim = max(";\t,", key=text[:5000].count)
        rows = [[(c.strip(), c.strip()) for c in r] for r in csv.reader(io.StringIO(text), delimiter=delim)]
    else:
        try:
            wb = load_workbook(path, data_only=True)
        except Exception:
            raise UserError("Excel dosyası okunamadı. Eski .xls dosyasını Excel'de açıp .xlsx olarak kaydedin.")
        rows = [[(cell_text(c), c.value) for c in r] for r in wb.worksheets[0].iter_rows()]
    known = {k for f in KINDS[kind]["fields"] for k in f["keys"]}
    head = max(range(min(15, len(rows))), key=lambda i: (sum(norm_header(t) in known for t, _ in rows[i]), sum(bool(t) for t, _ in rows[i]), -i),
               default=None)
    if head is None or not any(t for t, _ in rows[head]):
        raise UserError("Dosyada başlık satırı bulunamadı.")
    data = [(i, r) for i, r in enumerate(rows[head + 1:], head + 2) if any(t for t, _ in r)]
    if len(data) > MAX_ROWS:
        raise UserError(f"Dosyada {MAX_ROWS} satırdan fazla kayıt var. Dosyayı bölüp ayrı ayrı yükleyin.")
    return [t for t, _ in rows[head]], data


def guess(kind, headers):
    """{alan: sütun sırası}: önce tam etiket, sonra diğer adlar; bir sütun tek alana verilir."""
    norm = [norm_header(h) for h in headers]
    out = {}
    fields = KINDS[kind]["fields"]
    for rank in range(max(len(f["keys"]) for f in fields)):
        for f in fields:
            if f["name"] not in out and rank < len(f["keys"]) and f["keys"][rank] in norm:
                i = norm.index(f["keys"][rank])
                if i not in out.values():
                    out[f["name"]] = i
    return out


def _date(raw, label):
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, date):
        return datetime(raw.year, raw.month, raw.day)
    s = str(raw).strip().replace("T", " ")
    for f in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M:%S",
              "%d/%m/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y %H:%M", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    raise UserError(f"{label} geçerli bir tarih değil: {s}")


def _utc(local):
    return local.replace(tzinfo=TZ).astimezone(timezone.utc).replace(tzinfo=None)


def _values(kind, mapping, row):
    out = {}
    for f in KINDS[kind]["fields"]:
        i = mapping.get(f["name"])
        text, raw = row[i] if i is not None and i < len(row) else ("", None)
        if text in ("-", "—"):
            text, raw = "", None
        if not text:
            if f["req"]:
                raise UserError(f"{f['label']} boş.")
            out[f["name"]] = None if f["kind"] != "text" else ""
        elif f["kind"] == "date":
            out[f["name"]] = _date(raw, f["label"])
        elif f["kind"] == "num":
            out[f["name"]] = parse_decimal(raw, f["label"], allow_zero=True, places=4)
        else:
            out[f["name"]] = text
    return out


# ------------------------------------------------------------------ aktarma
class Run:
    def __init__(self, db, user_id, close_all=False):
        self.db, self.user_id, self.close_all = db, user_id, close_all
        self.new = self.filled = self.same = 0
        self.errors, self.created, self.unknown = [], Counter(), Counter()
        self.customers = {name_key(c.name): c for c in db.execute(select(Customer)).scalars()}
        self.locations = {(x.customer_id, name_key(x.name)): x for x in db.execute(select(CustomerLocation)).scalars()}
        self.machines = {name_key(x.serial_no): x for x in db.execute(select(Machine)).scalars()}
        self.defs = {(x.kind, name_key(x.name)): x for x in db.execute(select(ServiceDef)).scalars()}
        self.regions = {name_key(x.name): x for x in db.execute(select(ServiceRegion)).scalars()}
        self.staff = {name_key(x.full_name): x for x in db.execute(select(User)).scalars()}
        self.currencies = get_setting(db, "para_birimleri")

    def add(self, o, label=None):
        self.db.add(o)
        self.db.flush()
        if label:
            self.created[label] += 1
        return o

    def set(self, o, **values):
        """Yalnızca boş alanları doldurur; bir şey değiştiyse True."""
        changed = False
        for k, v in values.items():
            if v not in (None, "") and getattr(o, k) in (None, ""):
                col = getattr(type(o), k).type
                setattr(o, k, v[:col.length] if isinstance(v, str) and getattr(col, "length", None) else v)
                changed = True
        return changed

    def count(self, is_new, changed):
        if is_new:
            self.new += 1
        elif changed:
            self.filled += 1
        else:
            self.same += 1

    def definition(self, kind, name, label):
        name = clean(name, 200)
        if not name:
            return None
        key = (kind, name_key(name))
        if key not in self.defs:
            self.defs[key] = self.add(ServiceDef(kind=kind, name=name, color="gray", sort=500), label)
        return self.defs[key].id

    def customer(self, name):
        name = clean(name, 300)
        key = name_key(name)
        if key not in self.customers:
            self.customers[key] = self.add(Customer(name=name), "Müşteri")
        return self.customers[key]

    def location(self, customer, name):
        name = clean(name, 200)
        if not name:
            return None
        key = (customer.id, name_key(name))
        if key not in self.locations:
            self.locations[key] = self.add(CustomerLocation(customer_id=customer.id, name=name), "Müşteri lokasyonu")
        return self.locations[key]

    def currency(self, value):
        v = name_key(value or "")
        v = {"TL": "TRY", "₺": "TRY", "$": "USD", "€": "EUR", "EURO": "EUR", "DOLAR": "USD"}.get(v, v)
        if v and v not in self.currencies:
            raise UserError(f"Para birimi tanınmadı: {value}")
        return v

    def machine(self, serial, customer, location, v):
        key = name_key(serial)
        m = self.machines.get(key)
        is_new = m is None
        if is_new:
            m = Machine(serial_no=clean(serial, 150), customer_id=customer.id, model=clean(v["model"], 200) or "Belirtilmemiş")
        same_customer = m.customer_id == customer.id
        changed = self.set(m, device_id=self.definition("cihaz", v["device"], "Cihaz"), brand_id=self.definition("marka", v["brand"], "Marka"),
                           location_id=location.id if location and same_customer else None, stock_code=v.get("stock_code"),
                           warranty_end=v["warranty_end"].date() if v.get("warranty_end") else None)
        if is_new:
            self.machines[key] = self.add(m)
        return m, is_new, changed

    # --- satır türleri
    def row_musteriler(self, v):
        key = name_key(v["name"])
        c = self.customers.get(key)
        is_new = c is None
        if is_new:
            c = self.customers[key] = Customer(name=clean(v["name"], 300))
        kinds = {name_key(x): x for x in ("Alıcı", "Satıcı", "Alıcı ve Satıcı")}
        v["party_type"] = kinds.get(name_key(v["party_type"]), "")
        changed = self.set(c, **{k: x for k, x in v.items() if k != "name"})
        if is_new:
            self.add(c)
        self.count(is_new, changed)

    def row_lokasyonlar(self, v):
        c = self.customer(v["customer"])
        is_new = (c.id, name_key(clean(v["name"], 200))) not in self.locations
        x = self.location(c, v["name"])
        if is_new:
            self.created["Müşteri lokasyonu"] -= 1  # asıl kayıt, "yeni" olarak sayılır
        changed = self.set(x, location_type_id=self.definition("lokasyon_tipi", v["location_type"], "Lokasyon tipi"),
                           **{k: y for k, y in v.items() if k not in ("customer", "name", "location_type")})
        self.count(is_new, changed)

    def row_urunler(self, v):
        c = self.customer(v["customer"])
        m, is_new, changed = self.machine(v["serial_no"], c, self.location(c, v["location"]), v)
        changed = self.set(m, note=v["note"]) or changed
        self.count(is_new, changed)

    def row_parcalar(self, v):
        currency = self.currency(v["currency"])
        if not hasattr(self, "products"):
            self.products = {name_key(p.stock_code): p for p in self.db.execute(select(Product)).scalars()}
            self.labors = {name_key(n): n for n in self.db.execute(select(Labor.name)).scalars()}
        p = self.products.get(name_key(v["stock_code"]))
        if p is None:
            raise UserError(f"{v['stock_code']} ürün listesinde yok; önce ürün Excel'i ile ekleyin.")
        if (v["buy_price"] is not None or v["sell_price"] is not None) and not (currency or p.currency):
            raise UserError("Fiyat var ama para birimi yok.")
        for kind, name in (("cihaz", v["device"]), ("marka", v["brand"])):
            self.definition(kind, name, "Cihaz" if kind == "cihaz" else "Marka")
        category = {name_key(x): x for x in ("Cihaz", "Yedek parça")}.get(name_key(v["category"]), "")
        if p.currency and currency and p.currency != currency:  # farklı para birimindeki fiyat, mevcut fiyatla karıştırılmaz
            raise UserError(f"Para birimi mevcut kayıttan farklı ({p.currency} / {currency}).")
        self.count(False, self.set(p, category=category, device=v["device"], brand=v["brand"], features=v["features"], buy_price=v["buy_price"],
                                   sell_price=v["sell_price"], currency=currency, labor=self.labors.get(name_key(v["labor"]), "")))

    def row_servisler(self, v):
        if not hasattr(self, "orders"):
            self.orders = set(self.db.execute(select(ServiceOrder.ext_no).where(ServiceOrder.ext_no != "")).scalars())
        no = clean(v["ext_no"], 50)
        if no in self.orders:
            self.same += 1
            return
        if v["closed"] and v["closed"] < v["opened"]:
            if v["closed"].date() < v["opened"].date():
                raise UserError("Kapanış tarihi, kayıt tarihinden önce.")
            v["closed"] = v["opened"]  # kapanışta yalnızca gün yazıyor
        c = self.customer(v["customer"])
        loc = self.location(c, v["location"])
        m = self.machine(v["serial_no"] or f"SERİ-YOK-{no}", c, loc, v)[0]
        note = [v["note"]] if v["note"] else []
        u = self.staff.get(name_key(v["staff"]))
        if v["staff"] and u is None:
            self.unknown[v["staff"]] += 1
            note.append(f"Fieldco personeli: {v['staff']}")
        region = None
        if v["region"]:
            key = name_key(clean(v["region"], 200))
            if key not in self.regions:
                self.regions[key] = self.add(ServiceRegion(name=clean(v["region"], 200)), "Servis (bölge)")
            region = self.regions[key].id
        closed = v["closed"] or (v["opened"] if self.close_all else None)
        self.add(ServiceOrder(ext_no=no, machine_id=m.id, customer_id=c.id, location_id=loc.id if loc else None,
                              status_id=self.definition("servis_durumu", v["status"] or ("Müşteriye Teslim Edildi" if closed else "İş Beklemede"),
                                                        "Servis durumu"),
                              type_id=self.definition("servis_turu", v["type"] or "Arıza / Onarım", "Servis türü"),
                              request_id=self.definition("istek_sekli", v["request"], "İstek şekli"),
                              priority_id=self.definition("oncelik", v["priority"], "Öncelik"), region_id=region,
                              staff_id=u.id if u else None, complaint=v["complaint"] or "Belirtilmemiş", done_text=v["done"],
                              note="\n".join(note), created_at=_utc(v["opened"]), closed_at=_utc(closed) if closed else None,
                              closed_by=self.user_id if closed else None, created_by=self.user_id))
        self.orders.add(no)
        self.new += 1

    def row_simple(self, kind, v):
        cfg = KINDS[kind]
        M = cfg["model"]
        if "price" in v:
            v["currency"] = self.currency(v["currency"])
            if v["price"] is not None and not v["currency"]:
                raise UserError("Fiyat var ama para birimi yok.")
        if not hasattr(self, "known"):
            stmt = select(M).where(M.kind == cfg["kind"]) if M is ServiceDef else select(M)
            self.known = {name_key(o.name): o for o in self.db.execute(stmt).scalars()}
        for f, k, label in (("device", "cihaz", "Cihaz"), ("brand", "marka", "Marka"), ("type", "ariza_tipi", "Arıza tipi")):
            if f in v:
                v[f"{f}_id"] = self.definition(k, v.pop(f), label)
        name = clean(v.pop("name"), 200)
        o = self.known.get(name_key(name))
        is_new = o is None
        if is_new:
            o = self.known[name_key(name)] = M(name=name)
            if M is ServiceDef:
                o.kind = cfg["kind"]
        changed = self.set(o, **v)
        if is_new:
            self.add(o)
        self.count(is_new, changed)


def run(db, user_id, kind, mapping, rows, close_all=False):
    missing = [f["label"] for f in KINDS[kind]["fields"] if f["req"] and f["name"] not in mapping]
    if missing:
        raise UserError(f"Şu alanlar için sütun seçilmelidir: {', '.join(missing)}.")
    r = Run(db, user_id, close_all)
    fn = getattr(r, f"row_{kind}", None) or (lambda v: r.row_simple(kind, v))
    for no, row in rows:
        try:
            fn(_values(kind, mapping, row))
        except UserError as e:
            r.errors.append((no, str(e)))
    db.flush()
    r.created = +r.created  # sıfırları at
    return r
