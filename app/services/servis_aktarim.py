"""Listelerin Excel/CSV ile yüklenmesi (liste sayfalarındaki "Excel'den yükle" ve Fieldco aktarımı).

Sütunlar başlıktan tahmin edilir, kullanıcı ekranda düzeltebilir. Aynı dosya yeniden aktarılabilir: kayıt varsa yalnızca
boş alanları doldurulur (istenirse dolu alanları da güncellenir), yenisi açılmaz. Hatalı satır atlanır ve bildirilir;
her satır kendi kayıt noktasında (savepoint) işlendiği için hatalı satır yarım kayıt bırakmaz.
"""
import csv
import io
import re
import secrets
from collections import Counter
from decimal import Decimal
from datetime import date, datetime, timezone

from openpyxl import load_workbook
from sqlalchemy import select

from ..models import Customer, Product, ScrapType, User, WasteType
from ..models_servis import (COST_KINDS, FIELDCO_AMOUNT, Accessory, CustomerLocation, Fault, Labor, Machine, ServiceDef, ServiceLine, ServiceOrder, ServiceRegion, set_staff)
from ..routes.servis_tanim import ANSWER_TYPES, COLORS, DEF_KINDS, TABLES, _check
from ..security import hash_password
from ..utils import TZ, UserError, clean, fold, get_setting, name_key, parse_decimal
from .excel_io import cell_text, norm_header

MAX_ROWS = 50000


def F(name, label, req=False, *aliases, kind="text", help=""):
    return dict(name=name, label=label, req=req, kind=kind, help=help, keys=[norm_header(x) for x in (label, *aliases)])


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
        F("phone", "Telefon no", False, "Telefon"),
        F("extension", "Dahili hat", False, "Dahili hattı", "Dahili"), F("email", "E-posta", False, "Eposta", "E mail", "Mail"), *ADDR, F("location_type", "Lokasyon tipi"), NOTE]),
    "urunler": dict(title="Müşteri ürünleri (seri numaralı)", source="Müşteri ürünleri listesi", fields=[
        F("serial_no", "Seri no", True, "Seri numarası", "Serino"), CUST, F("location", "Konum", False, "Lokasyon", "Lokasyon adı"),
        MODEL, DEVICE, BRAND, F("stock_code", "Stok kodu", False, "Ürün kodu"),
        F("warranty_end", "Hücre garanti bitişi", False, "Garanti bitiş tarihi", "Garanti bitiş", "Garanti bitişi", "Hücre garanti bitiş tarihi", kind="date"),
        F("serial_no2", "Seri no 2", False, "S/N 2", "Seri numarası 2"),
        F("warranty_start", "Hücre garanti başlangıcı", False, "Garanti başlangıç tarihi", "Garanti başlangıcı", "Garanti başlangıç", "Hücre garanti başlangıç tarihi", kind="date"),
        F("elec_warranty_start", "Elektronik garanti başlangıcı", False, "Elektronik garanti başlangıç tarihi", kind="date"),
        F("elec_warranty_end", "Elektronik garanti bitişi", False, "Elektronik garanti bitiş tarihi", kind="date"), NOTE]),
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
        F("staff", "Personel", False, "Teknisyen", "Servis personeli", "Atanan personel"), F("region", "Servis merkezi", False, "Servis", "Bölge", "Servis adı"),
        F("planned", "Planlama", False, "Planlama tarihi", "Randevu", "Randevu tarihi", kind="date"),
        F("city", "Şehir", False, "İl"), F("district", "İlçe"),
        F("complaint", "Arıza", False, "Arıza açıklaması", "Şikayet", "Servis kayıt açıklama", "Servis kayıt açıklaması", "Bildirilen arıza", "Servis detayı", "Müşteri şikayeti"),
        F("done", "Yapılanlar", False, "Servis yapılanlar", "Yapılan işlem", "Yapılan işlemler", "Yapılan iş"),
        F("amount", "Tutar (USD)", False, "Tutar USD", kind="num", help="İş emrine ücretli maliyet kalemi olarak eklenir"), NOTE]),
    "bolgeler": dict(title="Servisler (bölgeler)", source="Hizmetler > Servisler", model=ServiceRegion, fields=[
        F("name", "Ad", True, "Servis adı", "Bölge adı", "Bölge", "Servis"), F("company", "Firma", False, "Firma adı", "Ünvan"),
        F("contact", "Yetkili"), F("phone", "Telefon", False, "Telefon no"), F("city", "İl"), F("district", "İlçe"), F("address", "Adres"), NOTE]),
    "iscilikler": dict(title="İşçilikler", source="Tanımlar > İşçilikler", model=Labor, fields=[
        F("name", "Ad", True, "İşçilik adı", "İşçilik"),
        F("price", "Saat ücreti", False, "Fiyat", "İşçilik saati", "Ücret", "Birim fiyat", kind="num"), F("extra_price", "Artan saat", kind="num"), PRICE[1],
        F("vat", "KDV %", False, "KDV", "KDV oranı", kind="num"), F("cost_price", "Maliyet fiyatı", False, "Maliyet", kind="num"),
        F("code", "İşçilik kodu", False, "Kod"), F("group_code", "Grup kodu"), NOTE]),
    "arizalar": dict(title="Arızalar", source="Tanımlar > Arızalar", model=Fault, fields=[
        F("name", "Arıza adı", True, "Arıza", "Ad"), F("type", "Arıza tipi", False, "Tip"), DEVICE, BRAND, NOTE]),
    "aksesuarlar": dict(title="Aksesuarlar", source="Tanımlar > Aksesuarlar", model=Accessory, fields=[
        F("name", "Ad", True, "Aksesuar adı", "Aksesuar"), DEVICE, BRAND, NOTE]),
    "yapilanlar": dict(title="Yapılanlar", source="Tanımlar > Yapılanlar", model=ServiceDef, kind="yapilan", fields=[
        F("name", "Ad", True, "Yapılan işlem", "Yapılanlar", "Tanım", "Açıklama")]),
}
FIELDCO = list(KINDS)  # "Fieldco Kayıtlarını Aktar" sayfasındaki listeler

YES_NO = "Evet veya Hayır"
KINDS |= {
    "kullanicilar": dict(title="Kullanıcılar ve personel",
                         help="Yeni kullanıcılar giriş yapamaz ve yetkisiz eklenir; parolayı ve yetkileri kullanıcı sayfasından siz verirsiniz.", fields=[
        F("full_name", "Ad soyad", True, "Adı soyadı", "Personel", "Ad"), F("surname", "Soyad", False, "Soyadı", help="Ad ve soyad ayrı sütunlardaysa"),
        F("username", "Kullanıcı adı", help="Boşsa ad soyaddan üretilir"), F("phone", "Telefon", False, "Cep telefonu", "Telefon no"),
        F("department", "Departman"), F("region", "Bölge", False, "Bölge adı", "Servis"),
        F("hired_on", "İşe başlama tarihi", False, "İşe başlama", "İş başlangıcı", kind="date"), F("is_ssh_staff", "SSH personeli", help=YES_NO)]),
    "atik-turleri": dict(title="Atık türleri", model=WasteType, key=["name"], fields=[
        F("name", "Atık türü adı", True, "Atık türü", "Ad"), F("is_hazardous", "Tehlikeli atık", True, "Tehlikeli", help=YES_NO), NOTE]),
    "hurda-turleri": dict(title="Hurda türleri", model=ScrapType, key=["name"], fields=[F("name", "Hurda türü adı", True, "Hurda türü", "Ad"), NOTE]),
}

# Tek yapıdan beslenen tanım sayfaları: alanlar TABLES'tan gelir. Değer: aynı kaydı tanıyan alanlar.
AUTO = {"tanim-listeleri": ["kind", "name"], "cihazlar": ["name"], "markalar": ["name"], "departmanlar": ["name"], "depolar": ["name"],
        "dis-servisler": ["name"], "yol-ucretleri": ["name"], "kontrol-listesi": ["list_name", "name"], "doviz": ["currency", "rate_date"],
        "haberler": ["name", "publish_date"]}
REF_HELP = {"answer_types": ", ".join(ANSWER_TYPES), "yes": YES_NO, "colors": ", ".join(v for _, v in COLORS), "def_kinds": ", ".join(v for _, v in DEF_KINDS)}


def _auto(slug, key):
    cfg = TABLES[slug]
    kinds = {"date": "date", "dt": "date", "money": "num", "num": "num", "rate": "num", "int": "num"}
    fields = [F(f["name"], f["label"], f["req"], *(["Ad", cfg["one"]] if f["name"] == "name" else []),
                kind=kinds.get(f["kind"], "text"), help=REF_HELP.get(f["ref"], "")) | {"src": f}
              for f in cfg["fields"] if f["name"] != "parent_id"]
    return dict(title=cfg["title"], model=cfg["model"], kind=cfg.get("kind"), key=key, fields=fields)


KINDS |= {slug: _auto(slug, key) for slug, key in AUTO.items()}

# Yüklenen listenin sayfası ve gereken yetkiler: tür → (adres, [(sayfa, işlem), ...])
_TABLE_OF = {"lokasyonlar": "lokasyonlar", "urunler": "musteri-urunleri", "bolgeler": "servisler", "iscilikler": "iscilikler",
             "arizalar": "arizalar", "aksesuarlar": "aksesuarlar", "yapilanlar": "yapilanlar"} | {s: s for s in AUTO}


def _both(page):
    return [(page, "olustur"), (page, "duzenle")]


LISTS = {k: (f"/ssh/t/{s}", _both(TABLES[s]["page"])) for k, s in _TABLE_OF.items()} | {
    "musteriler": ("/tanimlar/musteriler", _both("musteriler")), "atik-turleri": ("/tanimlar/atik-turleri", _both("atik_turleri")),
    "hurda-turleri": ("/tanimlar/hurda-turleri", _both("hurda_turleri")), "kullanicilar": ("/kullanicilar", _both("kullanicilar")),
    "parcalar": ("/tanimlar/urunler", [("urunler", "duzenle")]), "servisler": ("/ssh/servis?gorunum=tumu", _both("srv.servis"))}
# Satırdaki eksik yan kayıt (müşteri, cihaz ...) ancak bu sayfada ekleme yetkisi olana açılır
DEF_PAGE = {"cihaz": "srv.cihaz", "marka": "srv.marka", "departman": "srv.departman", "yapilan": "srv.yapilan", "depo": "srv.depolar",
            "dis_servis": "srv.dis_servis"}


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
            raw = round(raw, 4) if isinstance(raw, float) else raw  # Fieldco Excel'indeki 631.1300048828125 gibi değerler
            out[f["name"]] = parse_decimal(raw, f["label"], allow_zero=True, places=4)
        else:
            out[f["name"]] = text
    return out


# ------------------------------------------------------------------ aktarma
STAFF_NOTE = "Listedeki personel: "  # sitede kullanıcısı olmayan Fieldco personeli iş emrinin notunda böyle durur


def split_names(text):
    """"Ümit Ulupınar, Baybars Şen" -> iki ad. Aynı ad iki kez yazılmışsa bir kez alınır."""
    parts = (" ".join(x.split()) for x in re.split(r"[,;/&+\n]|\s+ve\s+", str(text or ""), flags=re.I))
    return list({name_key(x): x for x in reversed([x for x in parts if re.search(r"[^\W\d_]", x)])}.values())[::-1]


def is_unit(name):
    """Fieldco'da personel yerine yazılmış birim adı (Emine kararı: bu servislerde personel boş kalır)."""
    return bool(re.fullmatch(r"ssh (marmara|merkez)\W*\d*|yonetim( yonetim)?", " ".join(fold(name).split())))


class Run:
    """can(sayfa, işlem): yükleyenin yetkisi; Fieldco aktarımında her zaman doğru."""

    def __init__(self, db, user, close_all=False, overwrite=False, can=lambda page, action: True):
        self.db, self.user, self.user_id, self.close_all, self.overwrite, self.can = db, user, user.id, close_all, overwrite, can
        self.new = self.filled = self.same = 0
        self.journal, self.changes, self.new_users = [], [], []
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

    def put(self, cache, key, o):
        """Önbelleğe ekler; satır hata verirse geri alınabilsin diye not eder."""
        cache[key] = o
        self.journal.append((cache, key))
        return o

    def need(self, page, what):
        if not self.can(page, "olustur"):
            raise UserError(f"{what} kayıtlı değil ve eklemek için yetkiniz yok.")

    def set(self, o, **values):
        """Boş alanları doldurur; overwrite seçiliyse dolu alanları da günceller. Excel'de boş olan alan silinmez."""
        changed = False
        for k, v in values.items():
            if v in (None, ""):
                continue
            col = getattr(type(o), k).type
            v = v[:col.length] if isinstance(v, str) and getattr(col, "length", None) else v
            old = getattr(o, k)
            if old in (None, "") or (self.overwrite and old != v):
                if old not in (None, "") and o.id:
                    self.changes.append(f"{getattr(o, 'serial_no', None) or getattr(o, 'name', None) or getattr(o, 'full_name', None) or o.id}"
                                        f" · {k}: {old} → {v}")
                setattr(o, k, v)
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
            self.need(DEF_PAGE.get(kind, "srv.tanimlar"), f"{label} \"{name}\"")
            self.put(self.defs, key, self.add(ServiceDef(kind=kind, name=name, color="gray", sort=500), label))
        return self.defs[key].id

    def customer(self, name):
        name = clean(name, 300)
        key = name_key(name)
        if key not in self.customers:
            self.need("musteriler", f"Müşteri \"{name}\"")
            self.put(self.customers, key, self.add(Customer(name=name), "Müşteri"))
        return self.customers[key]

    def location(self, customer, name):
        name = clean(name, 200)
        if not name:
            return None
        key = (customer.id, name_key(name))
        if key not in self.locations:
            self.need("srv.lokasyon", f"Lokasyon \"{name}\"")
            self.put(self.locations, key, self.add(CustomerLocation(customer_id=customer.id, name=name), "Müşteri lokasyonu"))
        return self.locations[key]

    def region(self, name):
        name = clean(name, 200)
        if not name:
            return None
        key = name_key(name)
        if key not in self.regions:
            self.need("srv.bolge", f"Servis (bölge) \"{name}\"")
            self.put(self.regions, key, self.add(ServiceRegion(name=name), "Servis (bölge)"))
        return self.regions[key].id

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
            self.need("srv.urun", f"Müşteri ürünü \"{serial}\"")
            m = Machine(serial_no=clean(serial, 150), customer_id=customer.id, model=clean(v["model"], 200) or "Belirtilmemiş")
        same_customer = m.customer_id == customer.id
        changed = self.set(m, device_id=self.definition("cihaz", v["device"], "Cihaz"), brand_id=self.definition("marka", v["brand"], "Marka"),
                           location_id=location.id if location and same_customer else None, stock_code=v.get("stock_code"),
                           serial_no2=clean(v.get("serial_no2"), 150),
                           **{k: v[k].date() for k in ("warranty_start", "warranty_end", "elec_warranty_start", "elec_warranty_end") if v.get(k)})
        if is_new:
            # Garanti bitişi burada hesaplanmaz: Fieldco'daki tarihler, boş olanlar dahil, olduğu gibi gelir (garanti.fill yalnızca ekrandan eklemede)
            self.put(self.machines, key, self.add(m))
        return m, is_new, changed

    # --- satır türleri
    def row_musteriler(self, v):
        key = name_key(v["name"])
        c = self.customers.get(key)
        is_new = c is None
        if is_new:
            c = self.put(self.customers, key, Customer(name=clean(v["name"], 300)))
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
        old = self.machines.get(name_key(v["serial_no"]))
        moved = self.overwrite and old is not None and old.customer_id != c.id
        if moved:  # ürün el değiştirmiş; eski müşterinin konumu taşınmaz, geçmiş iş emirleri kendi müşterisinde kalır
            self.changes.append(f"{old.serial_no} · müşteri: {old.customer.name} → {c.name}")
            old.customer_id, old.location_id = c.id, None
        m, is_new, changed = self.machine(v["serial_no"], c, self.location(c, v["location"]), v)
        changed = self.set(m, note=v["note"], model=None if is_new else v["model"]) or changed or moved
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
        if p.currency and currency and p.currency != currency and not self.overwrite:  # farklı para birimindeki fiyat, mevcut fiyatla karıştırılmaz
            raise UserError(f"Para birimi mevcut kayıttan farklı ({p.currency} / {currency}).")
        self.count(False, self.set(p, category=category, device=v["device"], brand=v["brand"], features=v["features"], buy_price=v["buy_price"],
                                   sell_price=v["sell_price"], currency=currency, labor=self.labors.get(name_key(v["labor"]), "")))

    def row_servisler(self, v):
        if not hasattr(self, "orders"):
            self.orders = {o.ext_no: o for o in self.db.execute(select(ServiceOrder).where(ServiceOrder.ext_no != "")).scalars()}
        no = clean(v["ext_no"], 50)
        own = re.fullmatch(r"SRV-0*(\d+)", no.upper())  # bu sistemden dışa aktarılmış liste geri yüklenirse
        if no in self.orders or (own and self.db.get(ServiceOrder, int(own[1])) is not None):
            o = self.orders.get(no)
            self.count(False, o is not None and self.fill_order(o, v))
            return
        if v["closed"] and v["closed"] < v["opened"]:
            if v["closed"].date() < v["opened"].date():
                raise UserError("Kapanış tarihi, kayıt tarihinden önce.")
            v["closed"] = v["opened"]  # kapanışta yalnızca gün yazıyor
        closed = v["closed"] or (v["opened"] if self.close_all else None)
        if closed and not self.can("srv.servis", "onayla"):
            raise UserError("Kapalı iş emri yüklemek için onaylama yetkisi gerekir.")
        c = self.customer(v["customer"])
        loc = self.location(c, v["location"])
        self.place(loc, v)
        m = self.machine(v["serial_no"] or f"SERİ-YOK-{no}", c, loc, v)[0]
        note = [v["note"]] if v["note"] else []
        team, missing = self.team(v["staff"])
        if missing:
            note.append(f"{STAFF_NOTE}{v['staff']}")
        o = self.add(ServiceOrder(ext_no=no, machine_id=m.id, customer_id=c.id, location_id=loc.id if loc else None,
                              status_id=self.definition("servis_durumu", v["status"] or ("Müşteriye Teslim Edildi" if closed else "İş Beklemede"),
                                                        "Servis durumu"),
                              type_id=self.definition("servis_turu", v["type"] or "Arıza / Onarım", "Servis türü"),
                              request_id=self.definition("istek_sekli", v["request"], "İstek şekli"),
                              priority_id=self.definition("oncelik", v["priority"], "Öncelik"), region_id=self.region(v["region"]),
                              appt_start=v["planned"], complaint=v["complaint"] or "Belirtilmemiş", done_text=v["done"],
                              note="\n".join(note), created_at=_utc(v["opened"]), closed_at=_utc(closed) if closed else None,
                              closed_by=self.user_id if closed else None, created_by=self.user_id))
        set_staff(self.db, o, team)
        self.add_amount(o, v["amount"])
        self.put(self.orders, no, o)
        self.new += 1

    def place(self, loc, v):
        return loc is not None and self.set(loc, city=v["city"], district=v["district"])

    def team(self, text):
        """Personel sütunu: (sitede kayıtlı kişilerin id'leri, bulunamayan ad var mı). Birim adları kişi değildir, aktarım özetinde de sayılmaz."""
        ids, missing = [], False
        for name in split_names(text):
            u = self.staff.get(name_key(name))
            if u:
                ids.append(u.id)
            else:
                missing = True
                if not is_unit(name):
                    self.unknown[name] += 1
        return ids, missing

    def add_amount(self, o, amount):
        """Fieldco'daki toplam tutarı bir kez ekler; elle girilmiş maliyet kalemi varsa toplam iki kat olmasın diye eklemez."""
        if not amount:
            return False
        for x in self.db.execute(select(ServiceLine).where(ServiceLine.order_id == o.id, ServiceLine.kind.in_(COST_KINDS))).scalars():
            if x.is_active or x.text == FIELDCO_AMOUNT:  # kullanıcının kaldırdığı tutar da geri gelmez
                return False
        self.add(ServiceLine(order_id=o.id, kind="DIGER", text=FIELDCO_AMOUNT, qty=1, price=amount, discount=0, amount=amount.quantize(Decimal("0.01")),
                             currency=self.currency("USD"), charge="Ücretli", created_at=o.created_at, created_by=self.user_id))
        return True

    def fill_order(self, o, v):
        """Daha önce yüklenmiş servis kaydının yalnızca boş alanları tamamlanır; durum ve kapanış değişmez."""
        if o.closed_at and not self.can("srv.servis", "onayla"):
            return False
        changed = False
        if name_key(o.customer.name) == name_key(clean(v["customer"], 300)):  # müşteri sonradan değişmişse konuma dokunulmaz
            if o.location_id is None and v["location"]:
                changed = self.set(o, location_id=self.location(o.customer, v["location"]).id)
            loc = self.db.get(CustomerLocation, o.location_id) if o.location_id else None
            if loc and name_key(loc.name) == name_key(clean(v["location"], 200)):
                changed = self.place(loc, v) or changed
        if name_key(o.machine.serial_no) == name_key(clean(v["serial_no"], 150)):
            for f, kind, label in (("device", "cihaz", "Cihaz"), ("brand", "marka", "Marka")):
                if getattr(o.machine, f"{f}_id") is None:
                    changed = self.set(o.machine, **{f"{f}_id": self.definition(kind, v[f], label)}) or changed
        if o.complaint == "Belirtilmemiş" and v["complaint"]:
            o.complaint, changed = v["complaint"], True
        for f, get in (("region_id", lambda: self.region(v["region"])), ("priority_id", lambda: self.definition("oncelik", v["priority"], "Öncelik")),
                       ("request_id", lambda: self.definition("istek_sekli", v["request"], "İstek şekli")),
                       ("appt_start", lambda: v["planned"]), ("done_text", lambda: v["done"])):
            if getattr(o, f) in (None, ""):
                changed = self.set(o, **{f: get()}) or changed
        changed = self.add_amount(o, v["amount"]) or changed
        if o.staff_id is None:
            changed = set_staff(self.db, o, self.team(v["staff"])[0]) or changed
        return changed

    def row_simple(self, kind, v):
        cfg = KINDS[kind]
        M = cfg["model"]
        if "price" in v:
            v["currency"] = self.currency(v["currency"])
            if any(v.get(k) for k in ("price", "extra_price", "cost_price")) and not v["currency"]:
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
            o = self.put(self.known, name_key(name), M(name=name))
            if M is ServiceDef:
                o.kind = cfg["kind"]
        changed = self.set(o, **v)
        _check(self.db, o, None)
        if is_new:
            self.add(o)
        self.count(is_new, changed)


    def row_kullanicilar(self, v):
        name = clean(f"{v['full_name']} {v['surname']}", 150)
        username = clean(v["username"], 80).lower()
        if not hasattr(self, "usernames"):
            self.usernames = {u.username: u for u in self.db.execute(select(User)).scalars()}
            self.no_password = hash_password(secrets.token_urlsafe(24))  # yönetici parola verene kadar giriş yok
        if username and not re.fullmatch(r"[a-z0-9._-]{3,80}", username):
            raise UserError(f"Kullanıcı adı geçersiz: {username} (küçük harf, rakam, nokta, tire; en az 3 karakter).")
        ssh = {"EVET": True, "HAYIR": False, "": None}.get(name_key(v["is_ssh_staff"]), "?")
        if ssh == "?":
            raise UserError("SSH personeli sütununa Evet veya Hayır yazılmalıdır.")
        u = self.usernames.get(username) if username else self.staff.get(name_key(name))
        is_new = u is None
        if is_new:
            if not username:
                base = re.sub(r"[^a-z0-9]+", ".", name.translate(str.maketrans("çğıöşüÇĞİÖŞÜI", "cgiosucgiosui")).lower()).strip(".")[:70]
                base = base if len(base) >= 3 else f"{base}.kullanici".strip(".")
                username = next(x for i in range(1, 10000) if (x := base if i == 1 else f"{base}{i}") not in self.usernames)
            u = User(username=username, full_name=name, password_hash=self.no_password, can_login=False, is_admin=False, is_ssh_staff=bool(ssh))
        elif not self.user.is_admin and (u.is_admin or u.id == self.user.id):
            raise UserError(f"{u.full_name} kaydını yalnızca yönetici değiştirebilir.")
        changed = self.set(u, phone=v["phone"], hired_on=v["hired_on"].date() if v["hired_on"] else None, region_id=self.region(v["region"]),
                           department_id=self.definition("departman", v["department"], "Departman"))
        if not is_new and self.overwrite and ssh is not None and ssh != u.is_ssh_staff:
            changed = self.set(u, is_ssh_staff=ssh)
        if is_new:
            self.add(u)
            self.put(self.usernames, username, u)
            self.put(self.staff, name_key(name), u)
            self.new_users.append(u)
        self.count(is_new, changed)

    def _table_value(self, f, v):
        """TABLES alanının Excel'deki değerini veritabanı değerine çevirir."""
        src, x = f.get("src"), v[f["name"]]
        if f["name"] == "is_hazardous":
            if name_key(x) not in ("EVET", "HAYIR"):
                raise UserError("Tehlikeli atık sütununa Evet veya Hayır yazılmalıdır.")
            return name_key(x) == "EVET"
        if x in (None, "") and src and src["kind"] == "ref":
            return None
        if src is None or x in (None, ""):
            return x
        k, ref, label = src["kind"], src["ref"], src["label"]
        if k == "date":
            return x.date()
        if k == "int":
            if x != int(x):
                raise UserError(f"{label} tam sayı olmalıdır.")
            return int(x)
        if k == "choice":
            if ref == "para":
                return self.currency(x)
            opts = {"colors": COLORS, "def_kinds": DEF_KINDS, "answer_types": [(a, a) for a in ANSWER_TYPES], "yes": [("Evet", "Evet"), ("", "Hayır")]}[ref]
            found = [a for a, b in opts if name_key(x) == name_key(b)]
            if not found:
                raise UserError(f"{label} tanınmadı: {x}. Seçenekler: {', '.join(b for _, b in opts)}.")
            return found[0]
        if k != "ref":
            return clean(x) if isinstance(x, str) else x
        if ref == "customer":
            return self.customer(x).id
        if ref == "region":
            return self.region(x)
        return self.definition(ref, x, label)

    def row_table(self, kind, v):
        cfg = KINDS[kind]
        M, key_fields = cfg["model"], cfg["key"]
        values = {f["name"]: self._table_value(f, v) for f in cfg["fields"]}
        if ("price" in values and values["price"] is not None) and not values.get("currency"):
            raise UserError("Fiyat var ama para birimi yok.")

        def norm(x):
            return name_key(x) if isinstance(x, str) else x.normalize() if hasattr(x, "normalize") else x or ""
        if not hasattr(self, "known"):
            stmt = select(M)
            if M is ServiceDef:
                stmt = stmt.where(M.kind == cfg["kind"] if cfg["kind"] else M.kind.in_([k for k, _ in DEF_KINDS]))
            self.known = {}
            for o in self.db.execute(stmt).scalars():
                k = tuple(norm(getattr(o, f)) for f in key_fields)
                self.known[k] = o
        for f in cfg["fields"]:  # uzun metin, kayıttaki haliyle karşılaştırılsın
            col = getattr(M, f["name"]).type
            if isinstance(values[f["name"]], str) and getattr(col, "length", None):
                values[f["name"]] = values[f["name"]][:col.length]
        k = tuple(norm(values[f]) for f in key_fields)
        o = self.known.get(k)
        is_new = o is None
        if is_new:
            o = M(**{f: values[f] for f in key_fields})
            if cfg.get("kind"):
                o.kind = cfg["kind"]
        changed = self.set(o, **{f: x for f, x in values.items() if f not in key_fields})
        if kind in TABLES:
            _check(self.db, o, None)
        if is_new:
            self.put(self.known, k, self.add(o))
        self.count(is_new, changed)


def run(db, user, kind, mapping, rows, close_all=False, overwrite=False, can=lambda page, action: True):
    missing = [f["label"] for f in KINDS[kind]["fields"] if f["req"] and f["name"] not in mapping]
    if missing:
        raise UserError(f"Şu alanlar için sütun seçilmelidir: {', '.join(missing)}.")
    r = Run(db, user, close_all, overwrite, can)
    fn = getattr(r, f"row_{kind}", None) or (lambda v: (r.row_table if "key" in KINDS[kind] else r.row_simple)(kind, v))
    for no, row in rows:
        r.journal, created, n_changes = [], r.created.copy(), len(r.changes)
        try:
            values = _values(kind, mapping, row)
            with db.begin_nested():
                fn(values)
        except UserError as e:
            r.errors.append((no, str(e)))
            r.created = created
            del r.changes[n_changes:]
            for cache, key in r.journal:
                cache.pop(key, None)
    db.flush()
    r.created = +r.created  # sıfırları at
    return r
