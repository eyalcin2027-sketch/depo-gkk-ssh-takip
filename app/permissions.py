"""Menü ağacı ve sayfa bazlı yetkiler.

Her sayfa için hangi işlem yetkilerinin anlamlı olduğu burada tanımlıdır. Yetki
yönetim ekranı, menü ve sunucu tarafı kontroller bu tek kaynaktan beslenir.
"""
from dataclasses import dataclass, field

ACTIONS = {
    "goruntule": "Görüntüleme",
    "olustur": "Yeni kayıt oluşturma",
    "duzenle": "Düzenleme",
    "onayla": "Onaylama",
    "excel": "Excel yükleme",
    "belge": "Belge ve fotoğraf yükleme",
    "rapor": "Rapor / Excel indirme",
}
ACTION_ORDER = list(ACTIONS.keys())


@dataclass
class Page:
    key: str
    title: str
    url: str
    actions: list = field(default_factory=lambda: ["goruntule"])
    section: str = ""  # menüde alt başlık (yalnızca görünüm; yetki anahtarı değişmez)


@dataclass
class Group:
    key: str
    title: str
    pages: list


V = ["goruntule"]
CRUD = ["goruntule", "olustur", "duzenle"]

REPORTS = [
    ("gelen", "Gelen ürün raporu"),
    ("giden", "Giden ürün raporu"),
    ("satinalma_teslimat", "Satın alma teslimat raporu"),
    ("geciken", "Geciken satın alma siparişleri"),
    ("gkk", "GKK kabul ve ret raporu"),
    ("uygunsuz", "Uygunsuz ürün raporu"),
    ("iade", "İade ürün raporu"),
    ("ssh_giris_cikis", "SSH ürün giriş ve çıkış raporu"),
    ("ssh_bekleme", "SSH ürünlerinin fabrikada bekleme süreleri"),
    ("ssh_malzeme", "SSH personeline gönderilen malzemeler"),
    ("servis_is_emri", "Servis iş emirleri raporu (açık ve kapalı)"),
    ("servis_personel", "Servis personeli raporu"),
    ("servis_maliyet", "Servis parça ve maliyet raporu"),
    ("servis_masraf", "Servis masrafları raporu"),
    ("atik", "Atık gönderim raporu"),
    ("tehlikeli_atik", "Tehlikeli atık gönderim raporu"),
    ("hurda", "Hurda gönderim raporu"),
    ("satis_tutarlari", "Atık ve hurda satış tutarları"),
    ("bertaraf", "Atık bertaraf maliyetleri"),
    ("excel_gecmisi", "Excel yükleme geçmişi"),
]

MENU = [
    Group("gelen", "Gelen Ürünler", [
        Page("gelen.satinalma", "Satın Alma Ürünleri", "/gelen/satinalma",
             ["goruntule", "olustur", "duzenle", "onayla", "excel", "belge"]),
        Page("gelen.iade", "İade Ürünleri", "/gelen/iade", ["goruntule", "olustur", "duzenle", "onayla", "belge"]),
        Page("gkk.bekleyen", "Kontrol Bekleyen Ürünler", "/gkk/bekleyen", ["goruntule", "onayla", "belge"],
             section="GKK – Girdi Kalite Kontrol"),
        Page("gkk.kabul", "Kabul Edilen Ürünler", "/gkk/kabul", V, section="GKK – Girdi Kalite Kontrol"),
        Page("gkk.kismi", "Kısmi Kabul Edilen Ürünler", "/gkk/kismi", V, section="GKK – Girdi Kalite Kontrol"),
        Page("gkk.ret", "Reddedilen Ürünler", "/gkk/ret", ["goruntule", "duzenle"], section="GKK – Girdi Kalite Kontrol"),
        Page("gkk.gecmis", "Geçmiş Kontrol Kayıtları", "/gkk/gecmis", V, section="GKK – Girdi Kalite Kontrol"),
    ]),
    Group("giden", "Giden Ürünler", [
        Page("giden.atik", "Atık Gönderimi", "/giden/atik", ["goruntule", "olustur", "duzenle", "belge"]),
        Page("giden.hurda", "Hurda Gönderimi", "/giden/hurda", ["goruntule", "olustur", "duzenle", "belge"]),
    ]),
    Group("ssh", "SSH – Satış Sonrası Hizmetler", [
        Page("gelen.ssh", "SSH Ürün Kabulü (Gelen)", "/gelen/ssh", ["goruntule", "olustur", "duzenle", "belge"],
             section="Gelen"),
        Page("ssh.gelen", "Gelen SSH Ürünleri", "/ssh/gelen", V, section="Gelen"),
        Page("ssh.personel", "SSH Personeline Teslim Edilen Ürünler", "/ssh/personel", V, section="Gelen"),
        Page("giden.ssh", "SSH Ürün Gönderimi (Giden)", "/giden/ssh", ["goruntule", "olustur", "duzenle"],
             section="Giden"),
        Page("ssh.gonderilen", "Gönderilen SSH Ürünleri", "/ssh/gonderilen", V, section="Giden"),
        Page("giden.malzeme", "SSH Personeline Malzeme Gönderimi", "/giden/malzeme", ["goruntule", "olustur", "duzenle"],
             section="Giden"),
        Page("ssh.malzeme", "SSH Personeline Gönderilen Malzemeler", "/ssh/malzeme", V, section="Giden"),
        Page("ssh.gecmis", "SSH Geçmiş Kayıtlar", "/ssh/gecmis", V, section="Geçmiş"),
        Page("srv.servis", "Servis Listesi ve İş Emri", "/ssh/servis", ["goruntule", "olustur", "duzenle", "onayla", "belge"],
             section="Teknik Servis"),
        Page("srv.atama", "Personel Atama", "/ssh/atama", ["goruntule", "duzenle"], section="Teknik Servis"),
        Page("srv.ajanda", "Ajanda", "/ssh/ajanda", V, section="Teknik Servis"),
        *[Page(k, t, f"/ssh/t/{u}", CRUD, section="Teknik Servis") for k, t, u in (
            ("srv.bakim", "Periyodik Bakım", "periyodik-bakim"), ("srv.mesai", "Personel Mesai Takip", "mesai"),
            ("srv.masraf", "Masraflar", "masraflar"), ("srv.urun", "Müşteri Ürünleri", "musteri-urunleri"),
            ("srv.dokuman", "Servis Dokümanları", "servis-dokumanlari"))],
        Page("srv.ekip", "Ekip Takip", "/ssh/ekip", V, section="Teknik Servis"),
        Page("srv.istek", "Parça İstekleri", "/ssh/istek", ["goruntule", "olustur", "onayla"], section="Teknik Servis"),
        Page("srv.depo", "Depo (SSH Parça Stoğu)", "/ssh/stok", V, section="Teknik Servis"),
        Page("srv.stok", "Stok İşlemleri", "/ssh/stok/islemler", ["goruntule", "olustur"], section="Teknik Servis"),
        Page("srv.grafik", "Servis Grafikleri", "/ssh/grafikler", V, section="Teknik Servis"),
        *[Page(k, t, f"/ssh/t/{u}", CRUD, section="Servis Tanımları") for k, t, u in (
            ("srv.tanimlar", "Tanım Listeleri", "tanim-listeleri"), ("srv.lokasyon", "Müşteri Lokasyonları", "lokasyonlar"),
            ("srv.bolge", "Servisler (Bölgeler)", "servisler"), ("srv.iscilik", "İşçilikler", "iscilikler"),
            ("srv.yol", "Yol Ücretleri", "yol-ucretleri"), ("srv.ariza", "Arızalar", "arizalar"),
            ("srv.yapilan", "Yapılanlar Tanımları", "yapilanlar"), ("srv.aksesuar", "Aksesuarlar", "aksesuarlar"),
            ("srv.cihaz", "Cihazlar", "cihazlar"), ("srv.marka", "Markalar", "markalar"),
            ("srv.departman", "Departmanlar", "departmanlar"), ("srv.depolar", "Depo Tanımları", "depolar"), ("srv.dis_servis", "Dış Servis Tanımları", "dis-servisler"),
            ("srv.kontrol", "Kontrol Listesi", "kontrol-listesi"), ("srv.patlak", "Patlak Tanımları", "patlaklar"),
            ("srv.doviz", "Döviz Kurları", "doviz"), ("srv.haber", "Haberler", "haberler"))],
        Page("srv.aktar", "Fieldco Kayıtlarını Aktar", "/ssh/aktar", ["goruntule", "excel"], section="Servis Tanımları"),
        Page("srv.birlestir", "Müşteri Birleştir", "/ssh/musteri-birlestir", ["goruntule", "onayla"], section="Servis Tanımları"),
    ]),
    Group("yardimci", "Yardımcı Menüler", [
        Page("panel", "Ana Panel", "/", V),
        Page("urunler", "Ürün Tanımları", "/tanimlar/urunler", ["goruntule", "duzenle"]),
        Page("musteriler", "Müşteri Tanımları", "/tanimlar/musteriler", ["goruntule", "olustur", "duzenle"]),
        Page("atik_turleri", "Atık Türleri", "/tanimlar/atik-turleri", ["goruntule", "olustur", "duzenle"]),
        Page("hurda_turleri", "Hurda Türleri", "/tanimlar/hurda-turleri", ["goruntule", "olustur", "duzenle"]),
        Page("excel", "Excel Yükleme ve Güncelleme", "/excel", ["goruntule", "excel"]),
        Page("dokuman", "Teknik Doküman Yönetimi", "/dokuman", ["goruntule", "onayla", "belge"]),
        Page("raporlar", "Raporlar", "/raporlar", V),
        Page("kullanicilar", "Kullanıcı ve Yetki Yönetimi", "/kullanicilar", ["goruntule", "olustur", "duzenle"]),
        Page("islem_gecmisi", "İşlem Geçmişi", "/islem-gecmisi", ["goruntule", "rapor"]),
        Page("ayarlar", "Sistem Ayarları", "/ayarlar", ["goruntule", "duzenle"]),
    ]),
]

# Rapor türleri yetki ağacında Raporlar altında ayrı ayrı seçilebilir.
REPORT_PAGES = [Page(f"rapor.{k}", t, f"/raporlar/{k}", ["goruntule", "rapor"]) for k, t in REPORTS]

PAGES = {}
for g in MENU:
    for p in g.pages:
        if "rapor" not in p.actions:  # her sayfanın listesi Excel'e aktarılabilir (yetkiyle)
            p.actions = list(p.actions) + ["rapor"]
        PAGES[p.key] = p
for p in REPORT_PAGES:
    PAGES[p.key] = p


def permission_tree():
    """Yetki ekranı için ağaç: [(grup başlığı, [(sayfa, alt_sayfalar)])]"""
    tree = []
    for g in MENU:
        items = []
        for p in g.pages:
            items.append((p, REPORT_PAGES if p.key == "raporlar" else []))
        tree.append((g, items))
    return tree


class PermissionSet:
    def __init__(self, user, perms):
        self.user = user
        self.is_admin = bool(user and user.is_admin)
        self._perms = set(perms)

    def can(self, page_key: str, action: str = "goruntule") -> bool:
        if self.is_admin:
            return page_key in PAGES
        if page_key == "raporlar" and action == "goruntule":
            return any(k.startswith("rapor.") and a == "goruntule" for k, a in self._perms) or \
                ("raporlar", "goruntule") in self._perms
        return (page_key, action) in self._perms

    def any_view(self, *keys) -> bool:
        return any(self.can(k) for k in keys)

    def menu(self):
        out = []
        for g in MENU:
            pages = [p for p in g.pages if self.can(p.key)]
            if pages:
                out.append((g, pages))
        return out

    def first_page_url(self):
        for g, pages in self.menu():
            for p in pages:
                return p.url
        return None
