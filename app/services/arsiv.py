"""Teknik doküman arşivleri: ZIP ve RAR.

ZIP Python ile açılır. RAR'ın içerik listesi (ad, boyut, şifre) rarfile ile okunur; dosyaları çıkarmak
için bilgisayardaki bir araç kullanılır: Windows'ta yerleşik tar.exe, ya da bsdtar, 7-Zip veya UnRAR.
Araç yolu DEPO_RAR_ARACI ortam değişkeniyle de verilebilir.
"""
import os
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from ..utils import UserError


@dataclass
class Entry:
    name: str
    size: int
    encrypted: bool


def _rar_tool():
    env = os.environ.get("DEPO_RAR_ARACI", "").strip()
    cands = [env] if env else []
    cands += ["bsdtar", "7z", "7zz", "unrar"]
    if os.name == "nt":
        cands += ["tar", r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe",
                  r"C:\Program Files\WinRAR\UnRAR.exe"]
    for c in cands:
        path = shutil.which(c) or (c if c and Path(c).is_file() else None)
        if path:
            return path
    return None


def _extract_cmd(tool, archive, dest):
    name = Path(tool).name.lower()
    if name.startswith("7z"):
        return [tool, "x", "-y", "-p-", f"-o{dest}", str(archive)]
    if name.startswith("unrar"):
        return [tool, "x", "-y", "-p-", str(archive), str(dest) + os.sep]
    return [tool, "-x", "-f", str(archive), "-C", str(dest)]  # bsdtar / Windows tar.exe


def _norm(name):
    return name.replace("\\", "/")


class Archive:
    """with Archive(path, ext) as a: a.entries, a.open(entry) -> dosya nesnesi"""

    def __init__(self, path, ext):
        self.path, self.ext = Path(path), ext
        self._zip = None
        self._tmp = None

    def __enter__(self):
        if self.ext == "rar":
            self._open_rar()
        else:
            try:
                self._zip = zipfile.ZipFile(self.path)
            except zipfile.BadZipFile:
                raise UserError("ZIP dosyası açılamadı. Dosya bozuk olabilir.")
            self.entries = [Entry(_norm(i.filename), i.file_size, bool(i.flag_bits & 0x1))
                            for i in self._zip.infolist() if not i.is_dir()]
            self._zinfo = {_norm(i.filename): i for i in self._zip.infolist()}
        return self

    def _open_rar(self):
        try:
            import rarfile
        except ImportError:
            raise UserError("RAR desteği kurulu değil (rarfile paketi). Dosyayı ZIP olarak kaydedip yükleyin.")
        try:
            rf = rarfile.RarFile(str(self.path))
            infos = [i for i in rf.infolist() if not i.is_dir()]
        except rarfile.NeedFirstVolume:
            raise UserError("Çok parçalı RAR dosyası desteklenmiyor. Tek parça RAR veya ZIP yükleyin.")
        except rarfile.PasswordRequired:
            raise UserError("RAR dosyası şifreli, açılamadı.")
        except rarfile.Error:
            raise UserError("RAR dosyası açılamadı. Dosya bozuk olabilir.")
        self.entries = [Entry(_norm(i.filename), i.file_size, i.needs_password()) for i in infos]
        if not self.entries or all(e.encrypted for e in self.entries):
            return
        tool = _rar_tool()
        if not tool:
            raise UserError("Bu bilgisayarda RAR açma aracı bulunamadı (tar, 7-Zip veya UnRAR). "
                            "Dosyayı ZIP olarak kaydedip yükleyin ya da yöneticiye bildirin.")
        self._tmp = Path(tempfile.mkdtemp(prefix="rar_"))
        try:
            r = subprocess.run(_extract_cmd(tool, self.path, self._tmp), capture_output=True, timeout=600,
                               stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            raise UserError("RAR dosyası açılamadı (açma aracı çalışmadı).")
        if r.returncode != 0 and not any(self._tmp.rglob("*")):
            raise UserError("RAR dosyası açılamadı. Dosya bozuk veya şifreli olabilir.")

    def open(self, entry: Entry):
        if self._zip is not None:
            return self._zip.open(self._zinfo[entry.name])
        root = self._tmp.resolve()
        target = (root / entry.name).resolve()
        if root in target.parents and target.is_file():
            return open(target, "rb")
        # Bazı araçlar Türkçe karakterli adları farklı yazabilir: aynı boyutta tek dosya varsa onu kullan.
        same = [f for f in root.rglob("*") if f.is_file() and f.stat().st_size == entry.size]
        if len(same) == 1:
            return open(same[0], "rb")
        raise UserError(f"Arşivden çıkarılamayan dosya: {entry.name}")

    def __exit__(self, *a):
        if self._zip is not None:
            self._zip.close()
        if self._tmp is not None:
            shutil.rmtree(self._tmp, ignore_errors=True)
