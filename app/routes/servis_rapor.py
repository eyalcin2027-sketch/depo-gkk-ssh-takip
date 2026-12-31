"""Servis Grafikleri'nin rapor sekmeleri: Açık İşler, Kapanmış İşler, Haftalık Trend, Arıza Analizi."""
from decimal import Decimal

from ..services import servis_rapor as sr
from ..utils import fmt_num
from ..web import render

TABS = [("genel", "Genel Bakış"), ("acik", "Açık İşler"), ("kapali", "Kapanmış İşler"), ("haftalik", "Haftalık Trend"), ("ariza", "Arıza Analizi")]
PERIOD = ("yil", "ay", "hafta")


def _tile(title, item, color, value=None, sub=""):
    return {"t": title, "v": fmt_num(item["n"]) if value is None else value, "n": item["n"], "url": item["url"], "c": color, "sub": sub}


def _money(item):
    return " + ".join([f"{fmt_num(item['usd'], digits=0)} USD"] + [f"{fmt_num(v, digits=0)} {c}" for c, v in item["other"].items()])


def _summary(rep, title, color, can_money):
    """Rapordaki işlerin toplamı: adet ve tutar kutuları."""
    whole = rep.item("Genel toplam", rep.rows)
    return whole, [_tile(title, whole, color)] + ([_tile("Toplam tutar", whole, "green", _money(whole))] if can_money else [])


def _average(rows):
    return fmt_num(Decimal(sum(r.days for r in rows)) / len(rows), digits=1) + " gün" if rows else "—"


def _jobs(data, sel, link, tab, can_money):
    rep = sr.Report(data, {"statu": [tab], **sel}, link)
    whole, tiles = _summary(rep, "Açık iş" if tab == "acik" else "Kapanmış iş", "blue", can_money)
    tiles.append(_tile("Ortalama bekleme süresi" if tab == "acik" else "Ortalama kapanma süresi", whole, "yellow", _average(rep.rows)))
    if tab == "acik":
        idle = next((x for x in rep.group("ekip") if x["value"] == sr.NONE), None)
        tiles.append(_tile("Personeli belli olmayan iş", idle or {"n": 0, "url": None}, "red" if idle else "gray"))
    return {"tiles": tiles, "whole": whole, "people": rep.pivot("ekip", "musteri"),
            "bars_data": [("Servis durumuna göre", rep.group("durum"), "durum"), ("Müşteriye göre", rep.group("musteri"), "müşteri"),
                     ("Kaç gündür açık" if tab == "acik" else "Kaç günde kapandı", rep.ages(), "aralık"), ("Servis merkezine göre", rep.group("merkez"), "merkez")]}


def _weekly(data, sel, link):
    out = []
    for kind, dim, title in (("ac", "ac_hafta", "Haftalık açılan kayıt"), ("bt", "bt_hafta", "Haftalık kapanan kayıt")):
        mine = {f"{kind}_{k[3:]}" if k[:3] == "ac_" else k: v for k, v in sel.items()}
        rep = sr.Report(data, mine if kind == "ac" else {"statu": ["kapali"], **mine}, link)
        weeks, more = rep.weeks(dim)
        for w in weeks:  # açılanlardan bugün hâlâ açık olanlar
            still = [r for r in w["rows"] if r.closed is None]
            w["open"] = rep.item("Hâlâ açık", still, **{dim: w["value"], "statu": "acik"})
        whole = rep.item("Genel toplam", rep.rows)
        still = [r for r in rep.rows if r.closed is None]
        out.append({"kind": kind, "title": title, "weeks": weeks, "more": more, "whole": whole,
                    "open": rep.item("Hâlâ açık", still, statu="acik"),
                    "top": max((w["n"] for w in weeks), default=0) or 1, "top_usd": max((w["usd"] for w in weeks), default=0) or 1})
    a, b = out
    now = sr.week_key(data.today)

    def this(block):
        return next((w for w in block["weeks"] if w["value"] == now), {"n": 0, "url": None})
    return {"blocks": out, "tiles": [_tile("Bu hafta açılan", this(a), "blue"), _tile("Bu hafta kapanan", this(b), "green"),
                                     _tile("Açılan toplam", a["whole"], "blue", sub=f"{fmt_num(a['open']['n'])} tanesi hâlâ açık"),
                                     _tile("Kapanan toplam", b["whole"], "green")]}


def _faults(data, sel, link):
    rep = sr.Report(data, sel, link)
    whole = rep.item("Genel toplam", rep.rows)
    groups = {k: rep.group(k) for k in ("sikayet", "neden", "musteri", "model", "seri")}
    again = data.pick({"tekrar": ["1"]}, rep.rows)
    repeat = rep.item("", again, tekrar="1")
    first = [(t, next((x for x in groups[k] if not x["rest"]), None)) for t, k in (("En çok bildirilen arıza", "sikayet"), ("En çok tespit edilen arıza", "neden"),
                                                                                  ("En çok arıza bildiren müşteri", "musteri"), ("En çok arızalanan model", "model"))]
    for x in groups["seri"]:
        r = x["rows"][-1].r
        x["label"] = f"{x['label']} · {r.model}"
        x["sub"] = r.customer
    return {"tops": [(t, x) for t, x in first if x], "whole": whole,
            "tiles": [_tile("Arıza bildirimi", whole, "blue"), _tile("Arıza bildiren müşteri", whole, "green", fmt_num(len(groups["musteri"]))),
                      _tile("Arızalanan ürün (seri no)", whole, "yellow", fmt_num(len(groups["seri"]))),
                      _tile("Tekrar arızalanan ürün", repeat, "red", fmt_num(len({r.r.machine_id for r in again})), f"{fmt_num(repeat['n'])} kayıt")],
            "bars_data": [("En çok bildirilen arızalar", groups["sikayet"], "arıza türü"), ("Tespit edilen arızalar", groups["neden"], "arıza türü"),
                     ("En çok arıza bildiren müşteriler", groups["musteri"], "müşteri"), ("En çok arızalanan ürün modelleri", groups["model"], "model"),
                     ("En çok arızalanan ürünler (seri no)", [x for x in groups["seri"] if x["n"] > 1], "ürün"), ("Ürün kategorisine göre", rep.group("kategori"), "kategori")],
            "matrices": [("Hangi müşteriden hangi arıza geliyor", "Müşteri", rep.matrix("musteri", "sikayet")),
                         ("Hangi üründe hangi arıza tespit ediliyor", "Ürün modeli", rep.matrix("model", "neden"))]}


def report_page(ctx, tab):
    q = ctx.request.query_params
    data = sr.Data(ctx.db)
    link = ctx.can("srv.servis")
    kind = "bt" if tab == "kapali" else "ac"
    dims = [f"{kind}_{k}" for k in PERIOD] + ["merkez", "kisi", "durum", "tur"]
    if tab == "haftalik":
        dims = [f"{kind}_yil", "merkez", "kisi", "durum", "tur"]
    excl = ["iptal", "montaj"] if tab == "ariza" else ["iptal"]
    sel = {k: v for k, v in sr.read(q).items() if k in dims}
    haric = [k for k in excl if k in q.getlist("haric")] if q.get("f") else excl
    if haric:
        sel["haric"] = haric
    base = data.pick({"statu": [tab]} if tab in ("acik", "kapali") else {})
    # Haftalık sekmede tek yıl seçimi hem açılış hem bitiş yılına uygulanır
    years = [*data.options("ac_yil", base).items(), *data.options("bt_yil", base).items()] if tab == "haftalik" else None
    filters = []
    for dim in dims:
        opts = dict(years) if years and dim.endswith("_yil") else data.options(dim, base)
        name = {"yil": "Yıl", "ay": "Ay", "hafta": "Hafta"}.get(dim[3:], sr.DIMS[dim]) if dim[:3] in ("ac_", "bt_") else sr.DIMS[dim]
        if dim.endswith(("_yil", "_ay", "_hafta")):
            order = sorted(opts.items(), key=lambda x: x[0].zfill(2), reverse=not dim.endswith("_ay"))
        else:
            order = sorted(opts.items(), key=lambda x: (x[0] != sr.NONE, sr.fold(x[1])))
        for v in sel.get(dim, []):  # seçili olup artık kayıtta bulunmayan değer de kaldırılabilsin
            if v not in opts:
                order.append((v, v))
        filters.append((dim, name, order, sel.get(dim, [])))
    body = (_weekly(data, sel, link) if tab == "haftalik" else _faults(data, sel, link) if tab == "ariza" else _jobs(data, sel, link, tab, link))
    return render(ctx, "servis_rapor.html", title=f"Servis Grafikleri – {dict(TABS)[tab]}", sekmeler=TABS, sekme=tab, filters=filters, show_money=link,
                  excl=[(k, sr.EXCLUDE[k], k in haric) for k in excl], filtered=bool(q.get("f")), **body)
