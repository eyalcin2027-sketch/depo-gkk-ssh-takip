# Solion Gelen-Giden Ürün Takip Sistemi – Faz 1 (depo, GKK ve SSH)

ERP, MRP ve üretim planlama sistemlerinden **bağımsız** çalışan web uygulaması. Gerçek stok hareketleri
harici sistemde yapılmaya devam eder; bu uygulama operasyonel takip, kayıt, girdi kalite kontrol,
dokümantasyon ve raporlama içindir. Harici sistemlere hiçbir bağlantı yoktur.

## Kurulum (Windows)

1. [Python 3.11 veya üzeri](https://www.python.org/downloads/) kurun ("Add Python to PATH" işaretli olsun).
2. OCR için [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) kurun ve kurulumda **Turkish** dilini seçin.
   Tesseract kurulu değilse uygulama çalışır, yalnızca etiket otomatik okunmaz (bilgiler elle girilir).
3. Bu klasörde komut istemini açıp:

```
python -m pip install -r requirements.txt
python calistir.py
```

> **Windows notları**
> - Saat dilimi (Europe/Istanbul) için `tzdata` paketi gerekir; `requirements.txt` ile kurulur.
> - Windows Uygulama Denetimi (Smart App Control / WDAC) SQLAlchemy'nin derlenmiş dosyasını engellerse
>   SQLAlchemy'yi saf Python olarak yeniden kurun:
>   ```
>   set DISABLE_SQLALCHEMY_CEXT=1
>   python -m pip install --force-reinstall --no-binary sqlalchemy sqlalchemy
>   ```
> - RAR arşivleri Windows'un yerleşik `tar` aracıyla açılır (Windows 10 ve sonrası).

4. Tarayıcıda `http://localhost:8000` adresini açın. Aynı ağdaki telefon/tablet için `http://BILGISAYAR-IP:8000`.
5. İlk çalıştırmada yönetici parolası `data\canli\ilk_yonetici_parolasi.txt` dosyasına yazılır
   (kullanıcı adı: `yonetici`). Girişten sonra parolayı değiştirip dosyayı silin.

> Fotoğraf alanlarında iki seçenek vardır: "📷 Fotoğraf çek" telefon/tabletin kamerasını doğrudan açar,
> "🖼 Galeriden / dosyadan seç" ise isteğe bağlı olarak galeriden yükleme sağlar. Kalıcı kullanımda uygulamayı
> şirket içi bir sunucuda HTTPS (ör. IIS/nginx ters vekil) arkasında yayınlamanız güvenlik için önerilir.

> **Listeler:** her sütun başlığındaki huni simgesi o sütunu filtreler (birden çok sütun ve değer birlikte seçilebilir). Filtre listenin
> tamamına ve Excel'e aktarmaya uygulanır. Sayfa başına satır sayısı (15-100) listenin altından seçilir.
>
> **Videolar:** iş emrinde telefonla çekilen video en fazla 500 MB olabilir (`DEPO_MAX_VIDEO_MB`); diğer dosyalarda sınır 50 MB'tır.
> **Servis formu PDF'i** `reportlab` paketini kullanır; güncellemeden sonra `python -m pip install -r requirements.txt` çalıştırın.
> KDV oranı ve formun altındaki iletişim bilgisi Sistem Ayarları'ndadır.

## Test verisi (demo) – gerçek veriden ayrı

```
python scripts/demo_veri.py      # data\demo klasörüne örnek veri yükler
python calistir.py --demo        # demo veritabanıyla başlatır (ekranda "TEST VERİSİ" bandı görünür)
```
Demo girişleri: `yonetici / Demo1234`, `depo / DepoDemo1234`. Gerçek veritabanı `data\canli` klasöründedir ve demo
verisinden tamamen ayrıdır.

## Testler

```
python -m pytest tests -q
```
Şartnamenin 23. bölümündeki senaryolar `tests/test_senaryolar.py` içindedir ve geçici bir klasörde çalışır.

## Yedekleme

```
python scripts/yedekle.py D:\Yedekler
```
Veritabanı ve yüklenen tüm dosyalar zaman damgalı ZIP olarak yedeklenir (uygulama çalışırken de güvenlidir).
Windows Görev Zamanlayıcı ile her gece çalıştırılması önerilir.

## Henüz kesinleşmemiş konular (Sistem Ayarları'ndan yapılandırılır)

| Konu | Ayar | Şu anki varsayılan |
|---|---|---|
| Satın alma raporunun sayfa ve sütunları | Satın alma Excel sütun başlıkları / okunacak sayfalar | ERP raporundaki "YI-YD Satınalmalar" (FIS_NO, MALZEME_KODU, CARI_HESAP_ACIKLAMASI, MIKTAR, SEVKEDILEN, TEMIN_TARIHI) ve "SOL-İth_Bilgileri" (OPERASYON_FIS_NO, KODU, TEDARIKCI_ADI, MIKTAR, FABRIKA_TESLIM_TARIHI) sayfaları otomatik bulunur; "stok" gibi başka sayfalar alınmaz |
| Sipariş kalemi benzersiz eşleştirme anahtarı | Satın alma kalem eşleştirme anahtarı | Fiş no + stok kodu (Emine kararı) |
| Alınacak satır türleri | Alınacak satır türleri | Yalnızca MALZEME; HIZMET satırları alınmaz (Emine kararı) |
| ERP'de önceden teslim alınmış miktar | onceki_teslim sütunu (SEVKEDILEN) | Yalnızca ilk aktarımda teslim alınmış sayılır, kalan ERP'deki KALAN ile aynı başlar; bu miktar için GKK kaydı açılmaz (Emine kararı) |
| Ürün listesinde kodsuz / adsız satırlar | Ürün Excel'inde stok kodu veya adı boş satırlar | atla: uyarıyla alınmaz, kod gelince eklenir (Emine kararı) |
| "BOŞ KOD" satırları | Ürün Excel'inde atlanacak adlar | BOŞ KOD adlı satırlar alınmaz (Emine kararı) |
| Aynı ad farklı stok kodu | Aynı ürün adı farklı stok koduyla gelirse | uyar: yükleyene satırlar listelenerek uyarı verilir, ikisi de ayrı ürün olarak alınır (Emine kararı) |
| Ürün ölçü birimi | Ürün Excel sütun başlıkları → birim | Ürün listesindeki BİRİM sütunu; satın alma raporunda birim yoksa ürünün birimi kullanılır |
| Doküman dosya isimlendirme / arşiv eşleştirme | Teknik doküman otomatik eşleştirme kuralı | Dosya adında stok kodu (ayrı kelime olarak) veya klasör adı = stok kodu. Gerçek imalat dosyalarında stok kodu olmadığı için dosyalar listeden elle ürüne atanır. Dosya adındaki _V02 gibi işaretler revizyon önerisi olarak gösterilir. ZIP ve RAR kabul edilir. |
| Gelen ürün fotoğrafı | Gelen ürün kabulünde zorunlu en az ürün fotoğrafı sayısı | 3 (satın alma teslim alma, iade ve SSH kabulünde her kayıt için; kamera veya galeriden; SSH etiket fotoğrafı ayrıdır) (Emine kararı) |
| GKK'da doküman eksikse | "uyar" / "engelle" | uyar (kontrolör dokümansız kontrolü onaylamak zorunda) |
| Ürüne özel GKK kontrol kriterleri | GKK genel kontrol kriterleri | Boş |
| GKK ret sonrası süreç | GKK ret sonrası takip seçenekleri | Boş (yalnızca serbest takip notu; otomatik karar yok) |

RAR dosyalarını açmak için Windows'un yerleşik `tar` aracı kullanılır (Windows 10 ve sonrası). Bulunamazsa 7-Zip veya WinRAR kuruluysa o kullanılır; araç yolu `DEPO_RAR_ARACI` ortam değişkeniyle de verilebilir.

## Mimari özet

- Python FastAPI, sunucu tarafında üretilen Türkçe sayfalar (Jinja2), az miktarda JavaScript.
- SQLite (WAL, her yazma işlemi sıralı); `DEPO_DATABASE_URL` ile PostgreSQL'e geçilebilir.
- Dosyalar `data\canli\dosyalar` altında, veritabanında kayıtlarıyla bağlantılı tutulur. Uzantı + içerik imzası + boyut kontrolü yapılır.
- Yetkiler sayfa × işlem (görüntüleme, oluşturma, düzenleme, onaylama, Excel, belge, rapor) bazında, sunucu tarafında kontrol edilir.
- Giriş güvenliği (`app/koruma.py`, `app/security.py`): 15 dakikada aynı adresten 5 yanlış denemede o kullanıcı için giriş bekletilir;
  başarısız girişler İşlem Geçmişi'ne yazılır. Oturumlar veritabanında tutulur; çıkışta ve Kullanıcı ekranındaki "Açık oturumları kapat"
  ile geçersiz olur. Yeni parolalar en az 12 karakterdir, eskiler geçerli kalır. Çerez https'te "Secure" olur, http'te olduğu gibi çalışır.
- Çift kayıt engeli: tek kullanımlık form anahtarı + veritabanı kısıtları + buton kilidi. Eş zamanlı değişiklik: satır sürümü.
- İşlem geçmişi, ürünler, teslimatlar, GKK kayıtları ve teknik revizyonlar veritabanı tetikleyicileriyle silinmeye/değiştirilmeye karşı korunur.
- Faz 2 (SSH teknik servis) `app/models_servis.py`, `app/routes/servis.py` (iş emri, atama, ajanda, grafik) ve
  `app/routes/servis_tanim.py` (tek yapıdan beslenen liste + form ekranları) içindedir. Yeni tablolar ve müşteri,
  ürün, kullanıcı, SSH kabul tablolarına yeni (boş) sütunlar ekler; mevcut kayıtlar korunur. Müşteriler tek listededir (Emine kararı). Yeni sayfaların yetkileri yönetici dışındaki kullanıcılara ayrıca verilmelidir.
- SSH akışı (Emine kararı): depo kabul eder → Servis Listesi "İşleme Alınacaklar" → SSH işleme alınca iş emri açılır → "Sevke hazır" →
  depo gönderince iş emri kendiliğinden kapanır. İşleme alınmış ürün sevke hazır olmadan gönderilemez.
- SSH parça stoğu (`app/services/parca_stok.py`) yalnızca SSH deposu ve SSH personelinin üzerindeki parçaları tutar; ana stok ERP'dedir.
  Malzeme gönderimi personelin stoğunu artırır, iş emrinde kullanılan parça azaltır. Eski gönderimler stoğa eklenmez, "Devir" ile girilir.
- Personel ve kullanıcılar tek listededir (Kullanıcı ve Yetki Yönetimi); departman ve bölge seçenekleri Servis Tanımları'ndan gelir.
- "Yalnızca kendisine atanan işleri görür" işaretli kullanıcıya (saha personeli) yalnızca `permissions.py` içindeki OWN_JOBS_PERMS açıktır; iş emri adresleri
  `servis.py` içindeki `_own_job`, dosyalar `files.py`, depo kabulü `ssh.py` ile atamaya göre süzülür (Emine kararı).
- Başlat / Duruş / Bitir (`app/services/calisma.py`): Bitir için Yapılanlar ve personelin eklediği en az bir dosya zorunludur (Emine kararı).
  Bitir iş emrini kapatmaz; kapatma onaylama yetkisindedir. Duruş nedenleri Tanım Listeleri'nden düzenlenir.
- Bir işe birden çok personel atanabilir: ilk kişi `srv_orders.staff_id`, diğerleri `srv_order_staff`. Atamayı yalnızca `set_staff` yazar, sorgular
  `assigned_to` kullanır (`app/models_servis.py`). Birlikte yapılan işte Başlat ve Duruş kişiye özeldir; Bitir'e bir kişinin basması herkes için bitirir.
- Fieldco personelini ekleme: `python scripts/ssh_personel_ekle.py --liste personel.csv` sayar, `--kaydet` ekler (açıklama dosyanın başında).
- Parça isteği (`app/routes/servis_istek.py`): SSH ister → yetkili onaylar → depo Malzeme Gönderimi'nden aynı kayıtla (parça parça da) gönderir.
- Liste sayfalarındaki "Excel'den yükle" ve "Fieldco Kayıtlarını Aktar" aynı yapıyı kullanır (`app/services/servis_aktarim.py`, `app/routes/servis_aktar.py`).
  Kaydetmeden önce kontrol sonucu gösterilir; yeniden yükleme çift kayıt açmaz. Yeni liste eklemek için KINDS ve LISTS'e kayıt eklenir.
- Servis formu (`app/services/servis_formu.py`): müşteri, iş emrindeki "Müşteriye imzalat" ekranında imza atar, son imza forma ve PDF'e gelir (Emine kararı).
  Ticari koşullar form ekranında seçilir ve o form için değiştirilebilir (`srv_order_terms`), ana koşul listesi etkilenmez (Emine kararı).
  Formdaki resim ve videolar `/paylas/<anahtar>/<dosya no>` bağlantısıyla açılır (`app/routes/paylas.py`). Sistem Ayarları'nda `musteri_baglantilari` false iken
  giriş ister; true yapılınca daha önce verilen PDF'lerdeki bağlantılar da girişsiz açılır. Bağlantılar form ekranından iptal edilir. PDF'e yazılan site adresi
  `site_adresi` ayarıdır (boşsa PDF'in indirildiği adres). Site dışarı açılırken müşteri için yalnızca `/paylas/` yolu girişsiz bırakılmalıdır.
  Bağlantılar form en son açıldıktan `musteri_baglanti_gun` (365) gün sonra kapanır. Cloudflare üzerinden gelen istekte uygulama da yalnızca bu yolu açar
  (`app/koruma.py`, `DEPO_DIS_ERISIM`). Cloudflare Free/Pro/Business planları video ve ağırlıklı resim sunumunu tünelden yasaklar; dosyalar R2'den sunulmadan
  `musteri_baglantilari` internete açılmamalıdır.
- Şimdilik eklenmeyenler (Emine kararı): Hakediş, Hakediş Onay, Anket, Servis Şirketleri.
- Yedek parça bilgileri (fiyat, marka vb.) Ürün Tanımları'ndadır; ürün Excel'i bu alanlara dokunmaz.
- Sipariş, dokümanlar, servis raporları ve personel alanları henüz eklenmedi.

## Klasör yapısı

```
app/            uygulama (routes: ekranlar, services: Excel/ZIP/OCR/rapor mantığı, templates: sayfalar)
scripts/        demo verisi ve yedekleme
tests/          test senaryoları ve örnek dosya üreticileri (TEST VERİSİ)
data/canli      gerçek veritabanı ve dosyalar (git'e eklenmez)
data/demo       demo veritabanı (git'e eklenmez)
```
