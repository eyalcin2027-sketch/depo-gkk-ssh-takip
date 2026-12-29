"""İşlem Geçmişi (salt okunur)."""
import json

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from ..db import text_has
from ..models import AuditLog
from ..security import Ctx, login_required
from ..utils import fmt_dt, local_day_bounds_utc, parse_date, UserError
from ..web import C, Listing, R, link, render
from .common import get_or_404

router = APIRouter()

ACTION_LABELS = {
    "SERVIS_IS_EMRI": "Servis iş emri oluşturma", "SERVIS_GUNCELLEME": "Servis iş emri güncelleme",
    "SERVIS_RANDEVU_TASIMA": "Ajandada randevu taşıma", "SERVIS_ATAMA": "Servis personel atama", "SERVIS_KAPATMA": "Servis iş emri kapatma",
    "SERVIS_YENIDEN_ACMA": "Servis iş emri yeniden açma", "SERVIS_SATIR_EKLEME": "Servis satırı ekleme",
    "SERVIS_SATIR_KALDIRMA": "Servis satırı kaldırma", "SERVIS_DOSYA": "Servis dosyası ekleme",
    "SERVIS_KONTROL": "Servis kontrol listesi", "MUSTERI_BIRLESTIRME": "Müşteri birleştirme",
    "SERVIS_BASLAT": "Servis işine başlama", "SERVIS_DURUS": "Servis işinde duruş", "SERVIS_BITIR": "Servis işini bitirme",
    "SSH_TEMIZLIK": "SSH verilerini temizleme",
    "SERVIS_AKTARIM": "Excel'den liste yükleme",
    "PARCA_ISTEGI": "Parça isteği", "PARCA_ISTEGI_KARAR": "Parça isteği kararı",
    "PERSONEL_IMZASI": "Personel imzası kaydetme",
    "SERVIS_FORM_KOSUL": "Servis formu ticari koşulları",
    "SERVIS_BAGLANTI_IPTAL": "Servis formu bağlantılarını iptal etme",
    "MUSTERI_IMZASI": "Müşteri imzası alma",
    "SERVIS_STOK": "SSH stok işlemi",
    "SERVIS_SEVKE_HAZIR": "SSH ürünü sevke hazır",
    "SERVIS_KABUL_BAGLAMA": "SSH kabulünü iş emrine bağlama",
    "LISTE_EXCEL_INDIRME": "Liste Excel indirme", "TABLO_EXCEL_INDIRME": "Sayfa tablosu Excel indirme",
    "URUN_KABULU": "Ürün kabulü", "URUN_GONDERIMI": "Ürün gönderimi", "GKK_SONUCU": "GKK sonucu",
    "STOK_GIRISI_TAMAMLANDI": "Stok girişi tamamlandı", "TEKNIK_DOKUMAN_YUKLEME": "Teknik doküman yükleme",
    "TEKNIK_DOKUMAN_ZIP_YUKLEME": "Teknik doküman ZIP yükleme", "TEKNIK_DOKUMAN_ZIP_IPTAL": "ZIP yüklemesi iptal",
    "TEKNIK_REVIZYON_DEGISIKLIGI": "Teknik revizyon değişikliği", "TEKNIK_REVIZYON_ONAYI": "Teknik revizyon onayı",
    "EXCEL_YUKLEME": "Excel yükleme", "EXCEL_TAMAMLAMA": "Excel güncellemesi tamamlandı", "EXCEL_IPTAL": "Excel yüklemesi iptal",
    "URUN_GUNCELLEME": "Ürün adı güncelleme", "URUN_PASIFE_ALMA": "Ürün pasife alma", "URUN_AKTIF_ETME": "Ürün yeniden aktif",
    "SIPARIS_GUNCELLEME": "Sipariş güncelleme", "SIPARIS_KAPATMA_KARARI": "Sipariş kapatma kararı",
    "YETKI_DEGISIKLIGI": "Yetki değişikliği", "KULLANICI_OLUSTURMA": "Kullanıcı oluşturma",
    "KULLANICI_DUZENLEME": "Kullanıcı düzenleme", "KAYIT_DUZELTME": "Kayıt düzeltme", "SSH_PERSONEL_TESLIMI": "SSH personeline teslim",
    "TANIM_EKLEME": "Tanım ekleme", "TANIM_DUZENLEME": "Tanım düzenleme", "AYAR_DEGISIKLIGI": "Sistem ayarı değişikliği",
    "GIRIS": "Oturum açma", "GIRIS_BASARISIZ": "Başarısız giriş", "OTURUM_KAPATMA": "Oturumları kapatma", "PAROLA_DEGISIKLIGI": "Parola değişikliği",
}


def filtered(request):
    q = request.query_params
    stmt = select(AuditLog)
    if q.get("tur"):
        stmt = stmt.where(AuditLog.action_type == q.get("tur"))
    if q.get("kullanici"):
        stmt = stmt.where(text_has(AuditLog.username, q["kullanici"]))
    try:
        if q.get("bas"):
            stmt = stmt.where(AuditLog.created_at >= local_day_bounds_utc(parse_date(q.get("bas")))[0])
        if q.get("bit"):
            stmt = stmt.where(AuditLog.created_at < local_day_bounds_utc(parse_date(q.get("bit")))[1])
    except UserError:
        pass
    return stmt


@router.get("/islem-gecmisi")
def log_list(ctx: Ctx = Depends(login_required)):
    ctx.require("islem_gecmisi")
    lst = Listing(ctx.request, filtered(ctx.request), {"tarih": AuditLog.id}, "-tarih",
                  [AuditLog.record_no, AuditLog.username, AuditLog.note], db=ctx.db)
    rows = [R([fmt_dt(a.created_at), a.username, ACTION_LABELS.get(a.action_type, a.action_type), a.record_no or None,
               link("Ayrıntı", f"/islem-gecmisi/{a.id}")]) for a in lst.items]
    return render(ctx, "audit_list.html", title="İşlem Geçmişi", lst=lst, rows=rows, labels=ACTION_LABELS,
                  cols=[C("Tarih ve saat", "tarih"), C("İşlemi yapan"), C("İşlem türü"), C("İlgili kayıt no"), C("")])


@router.get("/islem-gecmisi/{aid}")
def log_detail(aid: int, ctx: Ctx = Depends(login_required)):
    ctx.require_any([("islem_gecmisi", "goruntule"), ("kullanicilar", "duzenle")])
    a = get_or_404(ctx.db, AuditLog, aid)
    if not ctx.can("islem_gecmisi") and a.entity_type != "user":
        from ..security import Forbidden
        raise Forbidden()

    def pretty(s):
        if not s:
            return None
        try:
            return json.dumps(json.loads(s), ensure_ascii=False, indent=2)
        except ValueError:
            return s
    return render(ctx, "audit_detail.html", title="İşlem ayrıntısı", a=a, label=ACTION_LABELS.get(a.action_type, a.action_type),
                  before=pretty(a.before_json), after=pretty(a.after_json))
