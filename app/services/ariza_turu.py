"""Arıza türü: iş emrindeki serbest yazıdan, Sistem Ayarları'ndaki anahtar kelimelerle bulunur.

Bir ifade, kelimeleri aynı cümlede bu sırayla ve aralarında en çok 2 kelime olacak şekilde geçiyorsa bulunmuş sayılır; her
kelimenin yalnızca başı karşılaştırılır ("çıkış yok" = "ÇIKIŞ VOLTAJI YOK"). Büyük/küçük harf ve Türkçe karakter farkı yoktur.
"""
import re

from ..utils import fold

EMPTY, OTHER = "Belirtilmemiş", "Sınıflandırılmamış"
_BLANK = {"", "belirtilmemis", "genel ariza", "ariza", "arizali", "ariza bilgisi giriniz", "ariza bilgisini giriniz"}


def _words(text):
    return re.findall(r"[a-z0-9]+", fold(text))


def _pattern(phrases):
    gap = r"[a-z0-9]*(?: [a-z0-9]+){0,2}? "
    parts = [gap.join(w) for w in map(_words, phrases) if w]
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(parts) + ")") if parts else None


def _plain(text):
    """Cümleler " | " ile ayrılır; ifade iki cümleye yayılmaz."""
    return " | ".join(" ".join(_words(s)) for s in re.split(r"[.\n;!?]+", str(text or "")))


class Classifier:
    def __init__(self, setting):
        self.rules = {g: [(name, p) for name, words in (setting.get(g) or {}).items() if (p := _pattern(words))]
                      for g in ("sikayet", "neden")}

    def _find(self, group, text):
        return tuple(name for name, p in self.rules[group] if p.search(text))

    def _lines(self, lines, groups):
        """Personelin seçtiği arızalar: bilinen bir türe uyuyorsa o tür, uymuyorsa yazıldığı gibi."""
        out = []
        for x in lines:
            text = _plain(x)
            if text not in _BLANK:
                out += next((f for g in groups if (f := self._find(g, text))), (" ".join(x.split())[:80],))
        return tuple(dict.fromkeys(out))

    def reported(self, lines, complaint):
        """Müşterinin bildirdiği arıza: önce iş emrindeki "Bildirilen arıza" satırları, yoksa arıza açıklaması."""
        if found := self._lines(lines, ("sikayet", "neden")):
            return found
        text = _plain(complaint)
        if text.strip(" |") in _BLANK:
            return (EMPTY,)
        return self._find("sikayet", text) or self._find("neden", text) or (OTHER,)

    def found(self, lines, *texts):
        """Tespit edilen arıza: önce "Tespit edilen arıza" satırları, yoksa açıklama, yapılanlar ve kullanılan parçalar."""
        if found := self._lines(lines, ("neden", "sikayet")):
            return found
        text = " | ".join(_plain(t) for t in texts)
        return self._find("neden", text) or ((OTHER,) if any(_plain(t).strip(" |") not in _BLANK for t in texts) else (EMPTY,))
