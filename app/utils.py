"""Yardımcı fonksiyonlar: sayı/tarih ayrıştırma, biçimlendirme, ayarlar."""
import json
import re
import unicodedata
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from . import config

TZ = ZoneInfo(config.TIMEZONE)


class UserError(Exception):
    """Kullanıcıya gösterilecek anlaşılır hata."""


# ------------------------------------------------------------------ sayı
def parse_decimal(value, field="Miktar", required=True, positive=True, allow_zero=False, places=3):
    """Türkçe ve İngilizce sayı biçimlerini kabul eder. Boş değer None döner."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        if required:
            raise UserError(f"{field} alanı zorunludur.")
        return None
    if isinstance(value, (int, float, Decimal)):
        d = Decimal(str(value))
    else:
        s = str(value).strip().replace(" ", "")
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        try:
            d = Decimal(s)
        except InvalidOperation:
            raise UserError(f"{field} geçerli bir sayı değil: {value}")
    if not d.is_finite():
        raise UserError(f"{field} geçerli bir sayı değil.")
    if d < 0:
        raise UserError(f"{field} negatif olamaz.")
    if positive and not allow_zero and d == 0:
        raise UserError(f"{field} sıfırdan büyük olmalıdır.")
    if d != d.quantize(Decimal(1).scaleb(-places)):
        raise UserError(f"{field} en fazla {places} ondalık basamak içerebilir.")
    return d


def D(v):
    if v is None:
        return Decimal(0)
    return v if isinstance(v, Decimal) else Decimal(str(v))


def fmt_num(v, empty="—", digits=None):
    if v is None or v == "":
        return empty
    d = D(v)
    if digits is None:
        d = d.normalize()
        s = f"{d:f}"
    else:
        s = f"{d:.{digits}f}"
    if "." in s:
        whole, frac = s.split(".")
    else:
        whole, frac = s, ""
    neg = whole.startswith("-")
    whole = whole.lstrip("-")
    groups = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    out = ("-" if neg else "") + ".".join(groups)
    return out + ("," + frac if frac else "")


def fmt_money(v, currency=""):
    if v is None:
        return "—"
    return f"{fmt_num(v, digits=2)} {currency}".strip()


# ------------------------------------------------------------------ tarih
def parse_date(value, field="Tarih", required=True):
    if value is None or (isinstance(value, str) and value.strip() == ""):
        if required:
            raise UserError(f"{field} alanı zorunludur.")
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    for f in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M"):
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            pass
    raise UserError(f"{field} geçerli bir tarih değil: {value}")


def today_local() -> date:
    return datetime.now(TZ).date()


def to_local(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TZ)


def fmt_date(d):
    if d is None:
        return "—"
    if isinstance(d, datetime):
        d = to_local(d)
        return d.strftime("%d.%m.%Y")
    return d.strftime("%d.%m.%Y")


def fmt_dt(dt):
    if dt is None:
        return "—"
    return to_local(dt).strftime("%d.%m.%Y %H:%M")


def local_day_bounds_utc(d: date):
    start = datetime(d.year, d.month, d.day, tzinfo=TZ).astimezone(timezone.utc).replace(tzinfo=None)
    from datetime import timedelta
    end = (datetime(d.year, d.month, d.day, tzinfo=TZ) + timedelta(days=1)).astimezone(timezone.utc).replace(tzinfo=None)
    return start, end


# ------------------------------------------------------------------ metin
_TR_UPPER = str.maketrans("iıçğöşü", "İIÇĞÖŞÜ")


def tr_upper(s: str) -> str:
    return (s or "").translate(_TR_UPPER).upper()


def name_key(s: str) -> str:
    """Ürün adı karşılaştırma anahtarı: boşluklar sadeleştirilir, büyük/küçük harf yok sayılır."""
    return re.sub(r"\s+", " ", tr_upper(s).strip())


_FOLD = str.maketrans("ıİI", "iii")


def fold(s) -> str:
    """Arama anahtarı: büyük/küçük harf ve Türkçe karakter farkı yok sayılır (İSTANBUL = istanbul, ŞARJ = sarj)."""
    s = unicodedata.normalize("NFD", str(s if s is not None else "").translate(_FOLD).lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def clean(s, maxlen=None):
    if s is None:
        return ""
    s = str(s).strip()
    return s[:maxlen] if maxlen else s


class Names(str):
    """"Ali Usta, Berk Usta" yazısı. Sütun filtresi kişileri ayrı ayrı listeler (birlikte yapılan iş, her kişinin filtresinde çıkar)."""
    def __new__(cls, people):
        s = super().__new__(cls, ", ".join(people))
        s.people = list(people)
        return s


def rec_no(prefix, id_):
    return f"{prefix}-{id_:06d}" if id_ else ""


# ------------------------------------------------------------------ ayarlar
DEFAULT_SETTINGS = {
    "gelis_sekilleri": ["Kargo", "Ambar / Nakliye", "Tedarikçi aracı", "Firma aracı", "Elden teslim", "Diğer"],
    "gonderim_sekilleri": ["Kargo", "Ambar / Nakliye", "Firma aracı", "Alıcı aracı", "Elden teslim", "Diğer"],
    "olcu_birimleri": ["Adet", "kg", "ton", "g", "lt", "m³", "m", "Paket", "Koli", "Palet"],
    "birim_donusumleri": {"kg": ["kg", 1], "ton": ["kg", 1000], "g": ["kg", 0.001], "lt": ["lt", 1], "m³": ["lt", 1000]},
    "para_birimleri": ["TRY", "USD", "EUR"],
    "urun_excel_sutunlari": {
        "stok_kodu": ["Stok Kodu", "STOK KODU", "STOK_KODU", "Stok Kod", "Kod"],
        "stok_adi": ["Stok Adı", "STOK ADI", "STOK_ADI", "Ürün Adı", "Ürün Açıklaması", "Açıklama"],
        "birim": ["Birim", "BİRİM", "BIRIM", "Ölçü Birimi"],
    },
    "urun_excel_sayfasi": "",
    "urun_excel_kodsuz_satir": "atla",
    "urun_excel_atlanacak_adlar": ["BOŞ KOD"],
    "urun_ayni_ad_farkli_kod": "uyar",
    "satinalma_excel_sutunlari": {
        "siparis_no": ["Sipariş No", "Sipariş Numarası", "SIPARIS_NO", "Siparis No", "FIS_NO", "OPERASYON_FIS_NO"],
        "kalem_no": ["Kalem No", "Sıra No", "Satır No", "KALEM_NO", "SATIR_ID"],
        "tedarikci": ["Tedarikçi", "Tedarikçi Firma", "Cari Adı", "TEDARIKCI", "CARI_HESAP_ACIKLAMASI",
                      "TEDARIKCI_ADI"],
        "stok_kodu": ["Stok Kodu", "STOK_KODU", "STOK KODU", "MALZEME_KODU", "KODU"],
        "stok_adi": ["Stok Adı", "STOK_ADI", "STOK ADI", "MALZEME_ACIKLAMASI"],
        "miktar": ["Sipariş Miktarı", "Miktar", "MIKTAR"],
        "birim": ["Ölçü Birimi", "Birim", "BIRIM"],
        "termin": ["Termin Tarihi", "Termin", "TERMIN", "TEMIN_TARIHI", "FABRIKA_TESLIM_TARIHI"],
        "onceki_teslim": ["SEVKEDILEN", "Sevkedilen", "Teslim Alınan"],
        "satir_turu": ["SATIR_TURU", "TUR", "Satır Türü"],
    },
    "satinalma_excel_sayfalari": [],
    "satinalma_dahil_satir_turleri": ["MALZEME"],
    "satinalma_anahtar_alanlari": ["siparis_no", "stok_kodu"],
    "dokuman_eslestirme": {"yontem": "dosya_adi_icerir", "klasor_adi_kullan": True},
    "dokuman_izinli_uzantilar": ["pdf", "dwg", "dxf", "step", "stp", "igs", "iges", "png", "jpg", "jpeg",
                                 "tif", "tiff", "xlsx", "xls", "docx", "doc", "txt", "nc", "sldprt", "sldasm", "slddrw"],
    "gkk_dokuman_eksik_davranisi": "uyar",
    "gelen_urun_foto_sayisi": 3,
    "fabrikadaki_servis_durumlari": ["Fabrikaya Alındı", "İşlem Sırası Bekliyor / Beklemede", "İşlemde / Tamir Aşamasında", "YEÇ Kontrol",
                                     "SSH Son Kontrol", "Tamir Tamamlandı", "Tamir Edilemiyor", "İrsaliye Hazırlama / Onay"],
    "servis_kdv_orani": 20,
    "garanti_hucre_yil": 3,
    "garanti_elektronik_yil": 5,
    "servis_formu_iletisim": {"web": "www.solionbattery.com.tr", "eposta": "info@solionbattery.com.tr"},
    "site_adresi": "",
    "musteri_baglantilari": False,
    "musteri_baglanti_gun": 365,
    "gkk_kontrol_kriterleri": [],
    "gkk_ret_takip_secenekleri": [],
    "ocr_dil": "tur+eng",
    "ocr_alan_kaliplari": {
        "urun_kodu": [r"(?:ÜRÜN\s*KODU|URUN\s*KODU|PRODUCT\s*CODE|P/?N|PART\s*NO)\s*[:.\-]?\s*([A-Z0-9][A-Z0-9\-_/.]{2,})"],
        "model": [r"(?:MODEL|TİP|TIP|TYPE)\s*[:.\-]?\s*([A-Z0-9][A-Z0-9\-_/. ]{1,40})"],
        "seri_no": [r"(?:SER[İI]\s*NO|SER[İI]\s*NUMARASI|SERIAL\s*(?:NO|NUMBER)?|S/?N)\s*[:.\-]?\s*([A-Z0-9][A-Z0-9\-_/]{3,})"],
        "uretim_tarihi": [r"(?:ÜRETİM\s*TAR[İI]H[İI]|URETIM\s*TARIHI|MFG\.?\s*DATE|PROD\.?\s*DATE|DATE)\s*[:.\-]?\s*([0-9]{1,4}[./\-][0-9]{1,2}(?:[./\-][0-9]{1,4})?)"],
    },
}

SETTING_LABELS = {
    "gelis_sekilleri": "Geliş şekilleri",
    "gonderim_sekilleri": "Gönderim şekilleri",
    "olcu_birimleri": "Ölçü birimleri",
    "birim_donusumleri": "Birim dönüşümleri (fiyat hesabı için)",
    "para_birimleri": "Para birimleri",
    "urun_excel_sutunlari": "Ürün Excel sütun başlıkları (birim isteğe bağlı)",
    "urun_excel_sayfasi": "Ürün Excel'inde okunacak sayfa (boşsa başlıkları içeren ilk sayfa)",
    "urun_excel_kodsuz_satir": "Ürün Excel'inde stok kodu veya adı boş satırlar: \"hata\" (yükleme durur) veya \"atla\" (uyarı verilir)",
    "urun_excel_atlanacak_adlar": "Ürün Excel'inde bu adları taşıyan satırlar alınmaz (ör. BOŞ KOD)",
    "urun_ayni_ad_farkli_kod": "Aynı ürün adı farklı stok koduyla gelirse: \"uyar\" (uyarı verilir, ikisi de alınır) veya \"hata\" (yükleme durur)",
    "satinalma_excel_sutunlari": "Satın alma Excel sütun başlıkları (onceki_teslim: ilk aktarımda daha önce teslim alınmış sayılan miktar; satir_turu: süzme sütunu)",
    "satinalma_excel_sayfalari": "Satın alma Excel'inde okunacak sayfalar (boşsa gerekli başlıkları içeren tüm sayfalar)",
    "satinalma_dahil_satir_turleri": "Alınacak satır türleri (ör. MALZEME; HIZMET alınmaz). Boşsa tüm satırlar",
    "satinalma_anahtar_alanlari": "Satın alma kalem eşleştirme anahtarı (fiş no + stok kodu)",
    "dokuman_eslestirme": "Teknik doküman otomatik eşleştirme kuralı (kesinleşmedi)",
    "dokuman_izinli_uzantilar": "Teknik dokümanda izin verilen dosya uzantıları",
    "fabrikadaki_servis_durumlari": "Ürünün fabrikada sayıldığı servis durumları (depo kabulü olmayan açık iş emirleri için)",
    "gelen_urun_foto_sayisi": "Gelen ürün kabulünde (satın alma, iade, SSH) her kayıt için zorunlu en az ürün fotoğrafı sayısı (0: zorunlu değil)",
    "servis_kdv_orani": "Servis formundaki KDV oranı (%)",
    "garanti_hucre_yil": "Yeni müşteri ürününde hücre garantisi süresi (yıl). 0: bitiş kendiliğinden hesaplanmaz",
    "garanti_elektronik_yil": "Yeni müşteri ürününde elektronik aksam garantisi süresi (yıl). 0: bitiş kendiliğinden hesaplanmaz",
    "servis_formu_iletisim": "Servis formunun altındaki web ve e-posta adresi",
    "gkk_dokuman_eksik_davranisi": "GKK'da teknik doküman eksikse: \"uyar\" veya \"engelle\"",
    "musteri_baglantilari": "Servis formundaki resim ve video bağlantıları giriş yapmadan açılsın mı: true (müşteri de açar) veya false (giriş gerekir)",
    "musteri_baglanti_gun": "Müşteri bağlantıları, form en son açıldıktan veya indirildikten kaç gün sonra kapansın. 0: süresiz",
    "site_adresi": "İndirilen PDF'teki resim ve video bağlantılarında kullanılan site adresi (ör. \"http://172.16.0.51:8000\"). Boşsa PDF'in indirildiği adres kullanılır",
    "gkk_kontrol_kriterleri": "GKK genel kontrol kriterleri (kesinleşmedi, boş bırakılabilir)",
    "gkk_ret_takip_secenekleri": "GKK ret sonrası takip seçenekleri (kesinleşmedi, boş bırakılabilir)",
    "ocr_dil": "OCR dili",
    "ocr_alan_kaliplari": "OCR alan okuma kalıpları",
}


def get_setting(db, key):
    from .models import AppSetting
    row = db.get(AppSetting, key)
    if row is None:
        return json.loads(json.dumps(DEFAULT_SETTINGS[key]))
    try:
        return json.loads(row.value)
    except ValueError:
        return json.loads(json.dumps(DEFAULT_SETTINGS[key]))


def unit_factor(db, unit):
    conv = get_setting(db, "birim_donusumleri")
    if unit in conv:
        base, f = conv[unit]
        return base, Decimal(str(f))
    return unit, Decimal(1)


def compute_total(db, qty, unit, price, price_unit):
    """Birimler uyumluysa toplam tutarı hesaplar, değilse None döner."""
    if qty is None or price is None:
        return None
    price_unit = price_unit or unit
    b1, f1 = unit_factor(db, unit)
    b2, f2 = unit_factor(db, price_unit)
    if b1 != b2:
        return None
    return (D(qty) * f1 / f2 * D(price)).quantize(Decimal("0.01"))


def jdump(obj):
    def default(o):
        if isinstance(o, Decimal):
            return str(o)
        if isinstance(o, (date, datetime)):
            return o.isoformat()
        return str(o)
    return json.dumps(obj, ensure_ascii=False, default=default)


# ------------------------------------------------------------------ iller (il alanlarında öneri listesi)
ILLER = (
    "Adana Adıyaman Afyonkarahisar Ağrı Aksaray Amasya Ankara Antalya Ardahan Artvin Aydın Balıkesir Bartın Batman "
    "Bayburt Bilecik Bingöl Bitlis Bolu Burdur Bursa Çanakkale Çankırı Çorum Denizli Diyarbakır Düzce Edirne Elazığ "
    "Erzincan Erzurum Eskişehir Gaziantep Giresun Gümüşhane Hakkari Hatay Iğdır Isparta İstanbul İzmir "
    "Kahramanmaraş Karabük Karaman Kars Kastamonu Kayseri Kırıkkale Kırklareli Kırşehir Kilis Kocaeli Konya Kütahya "
    "Malatya Manisa Mardin Mersin Muğla Muş Nevşehir Niğde Ordu Osmaniye Rize Sakarya Samsun Siirt Sinop Sivas "
    "Şanlıurfa Şırnak Tekirdağ Tokat Trabzon Tunceli Uşak Van Yalova Yozgat Zonguldak "
).split()
