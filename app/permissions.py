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
    same_as: str = ""  # doluysa ayrı yetkisi yoktur: bu sayfayı görebilen menüde bunu da görür


@dataclass
class Group:
    """Menüdeki birim. plain: açılmayan tek bağlantı; fold: alt başlıkları da açılır kapanır (uzun birimler)."""
    key: str
    title: str
    pages: list
    plain: bool = False
    fold: bool = False

    @staticmethod
    def sections(pages):
        """[(alt başlık, sayfalar)], menüdeki sırayla."""
        out = {}
        for p in pages:
            out.setdefault(p.section, []).append(p)
        return list(out.items())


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
    ("atik", "Atık gönderim raporu"),
    ("tehlikeli_atik", "Tehlikeli atık gönderim raporu"),
    ("hurda", "Hurda gönderim raporu"),
    ("satis_tutarlari", "Atık ve hurda satış tutarları"),
    ("bertaraf", "Atık bertaraf maliyetleri"),
    ("excel_gecmisi", "Excel yükleme geçmişi"),
]

def _t(section, *rows):
    """Tek yapıdan beslenen servis sayfaları: (anahtar, başlık, adres kısmı)."""
    return [Page(k, t, f"/ssh/t/{u}", CRUD, section) for k, t, u in rows]


# Menü fabrikadaki birimlere göre bölünür: her sayfa, işi yapan birimin altındadır (Emine isteği, 2026-12-25).
MENU = [
    Group("genel", "Genel", [Page("panel", "Ana Panel", "/", V)], plain=True),
    Group("depo", "Depo", [
        Page("gelen.satinalma", "Satın Alma Ürünleri", "/gelen/satinalma",
             ["goruntule", "olustur", "duzenle", "onayla", "excel", "belge"], "Gelen ürünler"),
        Page("gelen.iade", "İade Ürünleri", "/gelen/iade", ["goruntule", "olustur", "duzenle", "onayla", "belge"], "Gelen ürünler"),
        Page("giden.atik", "Atık Gönderimi", "/giden/atik", ["goruntule", "olustur", "duzenle", "belge"], "Giden ürünler"),
        Page("giden.hurda", "Hurda Gönderimi", "/giden/hurda", ["goruntule", "olustur", "duzenle", "belge"], "Giden ürünler"),
        Page("gelen.ssh_bekleyen", "Kabul Edilecek SSH Ürünleri", "/gelen/ssh/bekleyen", V, "SSH giriş ve çıkışı", same_as="gelen.ssh"),
        Page("gelen.ssh", "SSH Ürün Kabulü (Gelen)", "/gelen/ssh", ["goruntule", "olustur", "duzenle", "belge"], "SSH giriş ve çıkışı"),
        Page("giden.ssh", "SSH Ürün Gönderimi (Giden)", "/giden/ssh", ["goruntule", "olustur", "duzenle"], "SSH giriş ve çıkışı"),
        Page("giden.malzeme", "SSH Personeline Malzeme Gönderimi", "/giden/malzeme", ["goruntule", "olustur", "duzenle"],
             "SSH giriş ve çıkışı"),
    ]),
    Group("kalite", "Kalite (GKK)", [
        Page("gkk.bekleyen", "Kontrol Bekleyen Ürünler", "/gkk/bekleyen", ["goruntule", "onayla", "belge"]),
        Page("gkk.kabul", "Kabul Edilen Ürünler", "/gkk/kabul", V),
        Page("gkk.kismi", "Kısmi Kabul Edilen Ürünler", "/gkk/kismi", V),
        Page("gkk.ret", "Reddedilen Ürünler", "/gkk/ret", ["goruntule", "duzenle"]),
        Page("gkk.gecmis", "Geçmiş Kontrol Kayıtları", "/gkk/gecmis", V),
    ]),
    Group("ssh", "SSH – Satış Sonrası", [
        Page("srv.servis", "Servis Listesi ve İş Emri", "/ssh/servis", ["goruntule", "olustur", "duzenle", "onayla", "belge"], "Servis işleri"),
        Page("srv.atama", "Personel Atama", "/ssh/atama", ["goruntule", "duzenle"], "Servis işleri"),
        Page("srv.ajanda", "Ajanda", "/ssh/ajanda", V, "Servis işleri"),
        Page("srv.ekip", "Ekip Takip", "/ssh/ekip", V, "Servis işleri"),
        Page("srv.grafik", "Servis Grafikleri", "/ssh/grafikler", V, "Servis işleri"),
        Page("ssh.gelen", "Gelen SSH Ürünleri", "/ssh/gelen", V, "SSH ürün kayıtları"),
        Page("ssh.gonderilen", "Gönderilen SSH Ürünleri", "/ssh/gonderilen", V, "SSH ürün kayıtları"),
        Page("ssh.malzeme", "SSH Personeline Gönderilen Malzemeler", "/ssh/malzeme", V, "SSH ürün kayıtları"),
        Page("ssh.gecmis", "SSH Geçmiş Kayıtlar", "/ssh/gecmis", V, "SSH ürün kayıtları"),
        Page("srv.istek", "Parça İstekleri", "/ssh/istek", ["goruntule", "olustur", "onayla"], "Parça ve stok"),
        Page("srv.depo", "Depo (SSH Parça Stoğu)", "/ssh/stok", V, "Parça ve stok"),
        Page("srv.stok", "Stok İşlemleri", "/ssh/stok/islemler", ["goruntule", "olustur"], "Parça ve stok"),
        *_t("Müşteri ve doküman", ("srv.urun", "Müşteri Ürünleri", "musteri-urunleri"), ("srv.lokasyon", "Müşteri Lokasyonları", "lokasyonlar"),
            ("srv.dokuman", "Servis Dokümanları", "servis-dokumanlari")),
        Page("srv.birlestir", "Müşteri Birleştir", "/ssh/musteri-birlestir", ["goruntule", "onayla"], "Müşteri ve doküman"),
        *_t("Servis tanımları", ("srv.tanimlar", "Tanım Listeleri", "tanim-listeleri"), ("srv.bolge", "Servisler (Bölgeler)", "servisler"),
            ("srv.iscilik", "İşçilikler", "iscilikler"), ("srv.yol", "Yol Ücretleri", "yol-ucretleri"), ("srv.doviz", "Döviz Kurları", "doviz"),
            ("srv.ariza", "Arızalar", "arizalar"), ("srv.yapilan", "Yapılanlar Tanımları", "yapilanlar"),
            ("srv.kontrol", "Kontrol Listesi", "kontrol-listesi"), ("srv.cihaz", "Cihazlar", "cihazlar"), ("srv.marka", "Markalar", "markalar"),
            ("srv.kosul", "Ticari Koşullar", "ticari-kosullar"),
            ("srv.aksesuar", "Aksesuarlar", "aksesuarlar"), ("srv.patlak", "Patlak Tanımları", "patlaklar"),
            ("srv.depolar", "Depo Tanımları", "depolar"), ("srv.dis_servis", "Dış Servis Tanımları", "dis-servisler"),
            ("srv.departman", "Departmanlar", "departmanlar"), ("srv.haber", "Haberler", "haberler")),
        Page("srv.aktar", "Fieldco Kayıtlarını Aktar", "/ssh/aktar", ["goruntule", "excel"], "Servis tanımları"),
    ], fold=True),
    Group("ortak", "Ortak Tanımlar", [
        Page("urunler", "Ürün Tanımları", "/tanimlar/urunler", ["goruntule", "duzenle"]),
        Page("musteriler", "Müşteri Tanımları", "/tanimlar/musteriler", ["goruntule", "olustur", "duzenle"]),
        Page("atik_turleri", "Atık Türleri", "/tanimlar/atik-turleri", ["goruntule", "olustur", "duzenle"]),
        Page("hurda_turleri", "Hurda Türleri", "/tanimlar/hurda-turleri", ["goruntule", "olustur", "duzenle"]),
        Page("excel", "Excel Yükleme ve Güncelleme", "/excel", ["goruntule", "excel"]),
        Page("dokuman", "Teknik Doküman Yönetimi", "/dokuman", ["goruntule", "onayla", "belge"]),
    ]),
    Group("yonetim", "Yönetim ve Raporlar", [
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
        if p.same_as:
            continue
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
            if p.same_as:
                continue
            items.append((p, REPORT_PAGES if p.key == "raporlar" else []))
        tree.append((g, items))
    return tree


# "Yalnızca kendisine atanan işleri görür" işaretli kullanıcının sahip olabileceği yetkilerin tamamı. Verilmiş başka yetkiler
# sayılmaz; böylece sonradan eklenen sayfalar da kendiliğinden kapalı kalır. Buraya sayfa eklenirse o sayfa da atanan işe göre süzülmelidir.
OWN_JOBS_PERMS = {("srv.servis", a) for a in ("goruntule", "duzenle", "belge", "rapor")}


class PermissionSet:
    def __init__(self, user, perms):
        self.user = user
        self.is_admin = bool(user and user.is_admin)
        self.own_only = bool(user and user.own_jobs_only and not user.is_admin)
        if self.own_only:
            perms = [p for p in perms if tuple(p) in OWN_JOBS_PERMS]
        self._perms = {(k, a) for k, a in perms if k in PAGES}  # kaldırılan sayfaların eski yetkileri sayılmaz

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
            pages = [p for p in g.pages if self.can(p.same_as or p.key)]
            if pages:
                out.append((g, pages))
        return out

    def first_page_url(self):
        for g, pages in self.menu():
            for p in pages:
                return p.url
        return None
