"""Müşteri ürününün garanti süreleri: hücre ve elektronik aksam bitişi başlangıçtan hesaplanır (Emine kararı, süreler Sistem Ayarları'nda)."""
import calendar

from ..utils import get_setting


def add_years(day, years):
    """Aynı günün `years` yıl sonrası; 29 Şubat, artık olmayan yılda 28 Şubat olur."""
    y = day.year + years
    return day.replace(year=y, day=min(day.day, calendar.monthrange(y, day.month)[1]))


def years(db):
    return get_setting(db, "garanti_hucre_yil"), get_setting(db, "garanti_elektronik_yil")


def fill(db, m, electronic=True):
    """Yeni ürünün boş garanti alanlarını doldurur, dolu olanlara dokunmaz. Süre 0 ise hesaplanmaz.

    electronic: elektronik garanti başlangıcı boşsa hücre garantisi başlangıcı kullanılsın mı.
    """
    cell, elec = years(db)
    if m.warranty_start and not m.warranty_end and cell:
        m.warranty_end = add_years(m.warranty_start, cell)
    if electronic and m.warranty_start and not m.elec_warranty_start and not m.elec_warranty_end and elec:
        m.elec_warranty_start = m.warranty_start
    if m.elec_warranty_start and not m.elec_warranty_end and elec:
        m.elec_warranty_end = add_years(m.elec_warranty_start, elec)


def status(m, day):
    """Verilen gündeki garanti durumu; bitiş tarihi bilinmiyorsa boş."""
    known = [(name, end >= day) for name, end in (("Hücre", m.warranty_end), ("Elektronik", m.elec_warranty_end)) if end]
    if not known:
        return ""
    if len({ok for _, ok in known}) == 1:
        return "Garanti kapsamında" if known[0][1] else "Garanti süresi dolmuş"
    return ", ".join(f"{name} garantisi {'sürüyor' if ok else 'dolmuş'}" for name, ok in known)
