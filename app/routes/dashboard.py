"""Ana Panel: yetkiye göre operasyon göstergeleri."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from ..models import (ExcelUpload, Inspection, MaterialShipment, PurchaseDelivery, PurchaseLine, ReturnReceipt,
                      ScrapShipment, SshReceipt, SshShipment, WasteShipment)
from ..models_servis import PartRequest, ServiceOrder
from ..security import Ctx, Forbidden, login_required
from ..services.fabrika import expected_orders, factory_items
from ..utils import today_local
from ..web import redirect, render

router = APIRouter()


def count(db, stmt):
    return db.execute(select(func.count()).select_from(stmt.subquery())).scalar()


@router.get("/")
def home(ctx: Ctx = Depends(login_required)):
    if not ctx.can("panel"):
        url = ctx.perms.first_page_url()
        if url and url != "/":
            return redirect(url)
        raise Forbidden("Size henüz hiçbir sayfa yetkisi verilmemiş. Lütfen sistem yöneticisine başvurun.")
    db = ctx.db
    t = today_local()
    tiles = []

    def add(title, n, url, color, perm):
        if ctx.can(perm):
            tiles.append({"t": title, "n": n, "url": url, "c": color})

    incoming_today = (count(db, select(PurchaseDelivery.id).where(PurchaseDelivery.arrival_date == t))
                      + count(db, select(ReturnReceipt.id).where(ReturnReceipt.arrival_date == t))
                      + count(db, select(SshReceipt.id).where(SshReceipt.arrival_date == t)))
    outgoing_today = (count(db, select(SshShipment.id).where(SshShipment.ship_date == t))
                      + count(db, select(MaterialShipment.id).where(MaterialShipment.ship_date == t))
                      + count(db, select(WasteShipment.id).where(WasteShipment.ship_date == t))
                      + count(db, select(ScrapShipment.id).where(ScrapShipment.ship_date == t)))
    ts = t.isoformat()
    add("Bugün gelen ürünler (kayıt)", incoming_today, f"/raporlar/gelen?bas={ts}&bit={ts}", "blue", "rapor.gelen")
    add("Bugün gönderilen ürünler (kayıt)", outgoing_today, f"/raporlar/giden?bas={ts}&bit={ts}", "blue", "rapor.giden")
    add("Bugün gelmesi beklenen satın alma kalemleri",
        count(db, select(PurchaseLine.id).where(PurchaseLine.status == "ACIK", PurchaseLine.due_date == t)),
        "/gelen/satinalma/gelecek?durum=bugun", "yellow", "gelen.satinalma")
    add("Geciken satın alma kalemleri",
        count(db, select(PurchaseLine.id).where(PurchaseLine.status == "ACIK", PurchaseLine.due_date < t)),
        "/gelen/satinalma/gelecek?durum=gecikmis", "red", "gelen.satinalma")
    add("GKK bekleyen ürünler", count(db, select(Inspection.id).where(Inspection.status == "BEKLIYOR")),
        "/gkk/bekleyen", "yellow", "gkk.bekleyen")
    stock_wait = select(Inspection.id).where(Inspection.status.in_(["KABUL", "KISMI"]), Inspection.stock_entry_done.is_(False))
    if ctx.can("gelen.satinalma"):
        add("Stoğa alınmayı bekleyen (satın alma)", count(db, stock_wait.where(Inspection.source == "SATINALMA")),
            "/gelen/satinalma/stoga-alinabilir", "yellow", "gelen.satinalma")
    if ctx.can("gelen.iade"):
        add("Stoğa alınmayı bekleyen (iade)", count(db, stock_wait.where(Inspection.source == "IADE")),
            "/gelen/iade/stoga-alinabilir", "yellow", "gelen.iade")
    add("Uygunsuz ürünler (ret miktarı olan)", count(db, select(Inspection.id).where(Inspection.rejected_qty > 0)),
        "/gkk/ret", "red", "gkk.ret")
    add("Kabul edilecek SSH ürünleri", count(db, expected_orders(db).with_only_columns(ServiceOrder.id)),
        "/gelen/ssh/bekleyen", "yellow", "gelen.ssh")
    add("Fabrikada bulunan SSH ürünleri", count(db, select(factory_items(db).c.id)),
        "/ssh/gelen", "yellow", "ssh.gelen")
    add("SSH işleme alınacak ürünler",
        count(db, select(SshReceipt.id).where(SshReceipt.status == "ACIK", SshReceipt.order_id.is_(None))),
        "/ssh/servis?gorunum=bekleyen", "yellow", "srv.servis")
    add("Sevke hazır SSH ürünleri",
        count(db, select(SshReceipt.id).where(SshReceipt.status == "ACIK", SshReceipt.ready_at.is_not(None))),
        "/giden/ssh/hazir", "green", "giden.ssh")
    if ctx.can("srv.istek", "onayla"):
        add("Onay bekleyen parça istekleri", count(db, select(PartRequest.id).where(PartRequest.status == "BEKLIYOR")),
            "/ssh/istek?durum=BEKLIYOR", "yellow", "srv.istek")
    add("Depodan gönderilecek parça istekleri",
        count(db, select(PartRequest.id).where(PartRequest.status.in_(["ONAYLANDI", "KISMI"]))),
        "/giden/malzeme/istekler", "yellow", "giden.malzeme")
    add("Gönderilen SSH ürünleri", count(db, select(SshShipment.id)), "/ssh/gonderilen", "gray", "ssh.gonderilen")
    month_start = t.replace(day=1)
    add("Bu ay atık gönderimleri", count(db, select(WasteShipment.id).where(WasteShipment.ship_date >= month_start)),
        f"/giden/atik/kayitlar?bas={month_start.isoformat()}", "blue", "giden.atik")
    add("Bu ay hurda gönderimleri", count(db, select(ScrapShipment.id).where(ScrapShipment.ship_date >= month_start)),
        f"/giden/hurda/kayitlar?bas={month_start.isoformat()}", "blue", "giden.hurda")
    if ctx.can("excel") or ctx.can("gelen.satinalma", "excel"):
        n = count(db, select(ExcelUpload.id).where(ExcelUpload.status == "INCELEMEDE"))
        tiles.append({"t": "Bekleyen Excel güncelleme kararları", "n": n, "url": "/excel" if ctx.can("excel") else "/gelen/satinalma/excel",
                      "c": "red" if n else "gray"})
    return render(ctx, "dashboard.html", title="Ana Panel", tiles=tiles, today=t)
