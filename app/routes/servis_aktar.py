"""Listeleri Excel ile yükleme: dosya yükle → sütunları eşleştir → kontrol et → kaydet.

Liste sayfalarındaki "Excel'den yükle" düğmesi ve "Fieldco Kayıtlarını Aktar" sayfası aynı ekranları kullanır.
"""
from fastapi import APIRouter, Depends, HTTPException
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from sqlalchemy import select

from ..files import full_path, store_upload
from ..models import StoredFile
from ..security import Ctx, Forbidden, login_required
from ..services.servis_aktarim import FIELDCO, KINDS, LISTS, _TABLE_OF, guess, read_file, run
from ..utils import UserError
from ..web import redirect, render
from ..xlsx import download
from .common import read_form

router = APIRouter()
KIND_OF_TABLE = {slug: kind for kind, slug in _TABLE_OF.items()}


def _full(ctx, kind):
    """Fieldco aktarım yetkisi: o listelerde ayrıca sayfa yetkisi aranmaz."""
    return kind in FIELDCO and ctx.can("srv.aktar", "excel")


def _allowed(ctx, kind):
    return _full(ctx, kind) or all(ctx.can(p, a) for p, a in LISTS[kind][1])


def _guard(ctx, kind):
    if kind not in KINDS:
        raise HTTPException(404)
    if not _allowed(ctx, kind):
        raise Forbidden("Bu listeyi Excel'den yüklemek için sayfanın oluşturma ve düzenleme yetkisi gerekir.")


def excel_action(ctx, kind, label="Excel'den yükle", table=False):
    """Liste sayfasının başlığına eklenecek düğme; yetki yoksa boş liste. table=True: kind, /ssh/t/<slug> adresidir."""
    kind = KIND_OF_TABLE.get(kind) if table else kind
    return [(label, f"/ssh/aktar/{kind}", "")] if kind in LISTS and _allowed(ctx, kind) else []


@router.get("/ssh/aktar")
def home(ctx: Ctx = Depends(login_required)):
    ctx.require("srv.aktar")
    past = ctx.db.execute(select(StoredFile).where(StoredFile.purpose == "servis_aktarim", StoredFile.entity_type.is_not(None))
                          .order_by(StoredFile.id.desc()).limit(30)).scalars().all()
    return render(ctx, "servis_aktar.html", title="Fieldco Kayıtlarını Aktar", kinds={k: KINDS[k] for k in FIELDCO}, past=past, kind=None,
                  can_upload=ctx.can("srv.aktar", "excel"))


@router.post("/ssh/aktar")
async def upload(ctx: Ctx = Depends(login_required)):
    form = await read_form(ctx)
    db = ctx.db
    kind = form.get("tur")
    back = f"/ssh/aktar/{kind}" if form.get("tek") == "1" and kind in KINDS else "/ssh/aktar"
    try:
        if kind not in KINDS:
            raise UserError("Listenin türünü seçin.")
        _guard(ctx, kind)
        sf = await store_upload(db, form.get("dosya"), "servis_aktarim" if _full(ctx, kind) else "liste_yukleme", ctx.user.id)
        read_file(full_path(sf), kind)
    except UserError as e:
        db.rollback()
        return redirect(back, ctx.request, str(e), "error")
    db.commit()
    return redirect(f"/ssh/aktar/{kind}/{sf.id}")


@router.get("/ssh/aktar/{kind}")
def list_upload(kind: str, ctx: Ctx = Depends(login_required)):
    _guard(ctx, kind)
    return render(ctx, "servis_aktar.html", title=f"{KINDS[kind]['title']}: Excel'den yükle", kinds={kind: KINDS[kind]}, kind=kind,
                  back=LISTS[kind][0], menu_path=LISTS[kind][0].split("?")[0], past=[], can_upload=True)


@router.get("/ssh/aktar/{kind}/sablon.xlsx")
def template(kind: str, ctx: Ctx = Depends(login_required)):
    """Yalnızca başlıkları olan boş dosya; ikinci sayfada sütun açıklamaları."""
    _guard(ctx, kind)
    ctx.db.rollback()
    wb = Workbook()
    ws, info = wb.active, wb.create_sheet("Açıklama")
    ws.title = "Liste"
    info.append(["Sütun", "Zorunlu", "Açıklama"])
    for i, f in enumerate(KINDS[kind]["fields"], 1):
        ws.cell(row=1, column=i, value=f["label"]).font = Font(bold=True)
        ws.column_dimensions[get_column_letter(i)].width = max(14, len(f["label"]) + 4)
        info.append([f["label"], "Evet" if f["req"] else "Hayır", f["help"] or {"date": "Tarih, ör. 25.12.2026", "num": "Sayı"}.get(f["kind"], "")])
    for c in info[1]:
        c.font = Font(bold=True)
    for col, width in zip("ABC", (28, 10, 70)):
        info.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    return download(wb, f"{KINDS[kind]['title']} şablonu.xlsx")


def _file(ctx, kind, fid):
    _guard(ctx, kind)
    sf = ctx.db.get(StoredFile, fid)
    if sf is None or sf.purpose not in ("servis_aktarim", "liste_yukleme") or sf.uploaded_by != ctx.user.id:
        raise HTTPException(404)
    return sf


def _page(ctx, kind, sf, headers, rows, mapping, result=None, error=None, close_all=False, overwrite=False):
    return render(ctx, "servis_aktar_eslestir.html", title=f"{KINDS[kind]['title']}: Excel'den yükle", cfg=KINDS[kind], kind=kind, sf=sf,
                  columns=[(i, h or f"(başlıksız {i + 1}. sütun)") for i, h in enumerate(headers)], headers=headers, total=len(rows),
                  sample=[[t for t, _ in r] for _, r in rows[:5]], mapping=mapping, result=result, error=error, close_all=close_all,
                  overwrite=overwrite, back=LISTS[kind][0], menu_path=LISTS[kind][0].split("?")[0], token=ctx.new_form_token())


@router.get("/ssh/aktar/{kind}/{fid}")
def mapping_page(kind: str, fid: int, ctx: Ctx = Depends(login_required)):
    sf = _file(ctx, kind, fid)
    headers, rows = read_file(full_path(sf), kind)
    return _page(ctx, kind, sf, headers, rows, guess(kind, headers))


@router.post("/ssh/aktar/{kind}/{fid}")
async def import_rows(kind: str, fid: int, ctx: Ctx = Depends(login_required)):
    """eylem=kontrol: hiçbir şey kaydetmeden sonucu gösterir; eylem=aktar: kaydeder."""
    form = await read_form(ctx)
    db = ctx.db
    sf = _file(ctx, kind, fid)
    headers, rows = read_file(full_path(sf), kind)
    mapping = {f["name"]: int(form[f"col_{f['name']}"]) for f in KINDS[kind]["fields"]
               if (form.get(f"col_{f['name']}") or "").isdecimal() and int(form[f"col_{f['name']}"]) < len(headers)}
    opts = {"close_all": form.get("acik_olanlar") == "kapali", "overwrite": form.get("guncelle") == "1" and kind != "servisler"}
    save = form.get("eylem") == "aktar"
    try:
        if save:
            ctx.claim_form_token(form.get("form_token"))
        result = run(db, ctx.user, kind, mapping, rows, can=(lambda p, a: True) if _full(ctx, kind) else ctx.can, **opts)
    except UserError as e:
        db.rollback()
        return _page(ctx, kind, sf, headers, rows, mapping, error=str(e), **opts)
    if not save:
        db.rollback()
        return _page(ctx, kind, _file(ctx, kind, fid), headers, rows, mapping, result=result, **opts)
    sf.entity_type, sf.entity_id = f"aktarim_{kind}", sf.id
    ctx.audit("SERVIS_AKTARIM", "stored_file", sf.id, KINDS[kind]["title"][:80], None,
              {"dosya": sf.original_name, "yeni": result.new, "guncellenen": result.filled, "zaten_kayitli": result.same,
               "hatali_satir": len(result.errors), "yan_kayitlar": dict(result.created)}
              | ({"degisen_degerler": result.changes} if result.changes else {}))
    for u in result.new_users:
        ctx.audit("KULLANICI_OLUSTURMA", "user", u.id, u.username, None, {"ad": u.full_name, "giris": False, "ssh_personeli": u.is_ssh_staff},
                  note=f"Excel'den yüklendi: {sf.original_name}")
    db.commit()
    result.saved = True
    return _page(ctx, kind, sf, headers, rows, mapping, result=result, **opts)
