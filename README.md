# Depo, Gelen-Giden Ürün, GKK ve SSH Yönetim Sistemi – Faz 1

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

4. Tarayıcıda `http://localhost:8000` adresini açın. Aynı ağdaki telefon/tablet için `http://BILGISAYAR-IP:8000`.
5. İlk çalıştırmada yönetici parolası `data\canli\ilk_yonetici_parolasi.txt` dosyasına yazılır
   (kullanıcı adı: `yonetici`). Girişten sonra parolayı değiştirip dosyayı silin.

> Fotoğraf alanlarında iki seçenek vardır: "📷 Fotoğraf çek" telefon/tabletin kamerasını doğrudan açar,
> "🖼 Galeriden / dosyadan seç" ise isteğe bağlı olarak galeriden yükleme sağlar. Kalıcı kullanımda uygulamayı
> şirket içi bir sunucuda HTTPS (ör. IIS/nginx ters vekil) arkasında yayınlamanız güvenlik için önerilir.

## Test verisi (demo) – gerçek veriden ayrı

```
python scripts/demo_veri.py      # data\demo klasörüne örnek veri yükler
python calistir.py --demo        # demo veritabanıyla başlatır (ekranda "TEST VERİSİ" bandı görünür)
```
Demo girişleri: `yonetici / Demo1234`, `depo / Depo1234`. Gerçek veritabanı `data\canli` klasöründedir ve demo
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
| Satın alma SQL raporunun Excel sütun isimleri | Satın alma Excel sütun başlıkları | "Sipariş No", "Kalem No", "Tedarikçi", "Stok Kodu", "Stok Adı", "Sipariş Miktarı", "Ölçü Birimi", "Termin Tarihi" ve benzer yazımlar |
| Sipariş kalemi benzersiz eşleştirme anahtarı | Satın alma kalem eşleştirme anahtarı | Sipariş no + kalem no |
| Doküman dosya isimlendirme / ZIP eşleştirme | Teknik doküman otomatik eşleştirme kuralı | Dosya adında stok kodu (ayrı kelime olarak) veya klasör adı = stok kodu. Sonuç her zaman öneridir, tasarımcı onaylar. |
| GKK'da doküman eksikse | "uyar" / "engelle" | uyar (kontrolör dokümansız kontrolü onaylamak zorunda) |
| Ürüne özel GKK kontrol kriterleri | GKK genel kontrol kriterleri | Boş |
| GKK ret sonrası süreç | GKK ret sonrası takip seçenekleri | Boş (yalnızca serbest takip notu; otomatik karar yok) |

Gerçek SQL raporu ve doküman örnekleri geldiğinde bu ayarlar güncellenecektir.

## Mimari özet

- Python FastAPI, sunucu tarafında üretilen Türkçe sayfalar (Jinja2), az miktarda JavaScript.
- SQLite (WAL, her yazma işlemi sıralı); `DEPO_DATABASE_URL` ile PostgreSQL'e geçilebilir.
- Dosyalar `data\canli\dosyalar` altında, veritabanında kayıtlarıyla bağlantılı tutulur. Uzantı + içerik imzası + boyut kontrolü yapılır.
- Yetkiler sayfa × işlem (görüntüleme, oluşturma, düzenleme, onaylama, Excel, belge, rapor) bazında, sunucu tarafında kontrol edilir.
- Çift kayıt engeli: tek kullanımlık form anahtarı + veritabanı kısıtları + buton kilidi. Eş zamanlı değişiklik: satır sürümü.
- İşlem geçmişi, ürünler, teslimatlar, GKK kayıtları ve teknik revizyonlar veritabanı tetikleyicileriyle silinmeye/değiştirilmeye karşı korunur.
- Faz 2 (SSH servis/tamir, personel stokları) eklenmedi; SSH kayıtları ve malzeme gönderimleri ayrı tablolarda olduğu için Faz 2 tabloları bunlara bağlanabilir.

## Klasör yapısı

```
app/            uygulama (routes: ekranlar, services: Excel/ZIP/OCR/rapor mantığı, templates: sayfalar)
scripts/        demo verisi ve yedekleme
tests/          test senaryoları ve örnek dosya üreticileri (TEST VERİSİ)
data/canli      gerçek veritabanı ve dosyalar (git'e eklenmez)
data/demo       demo veritabanı (git'e eklenmez)
```
