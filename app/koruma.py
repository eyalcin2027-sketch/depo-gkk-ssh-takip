"""Giriş denemesi sınırı, oturum çerezi ve tarayıcı koruma başlıkları."""
import mimetypes
import re
import threading
import time

from starlette.datastructures import MutableHeaders
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import PlainTextResponse

from . import config

# Windows kayıt defteri .js/.css türünü yanlış bildirebilir; "nosniff" ile sayfanın bozulmaması için sabitlenir.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")


class LoginLimiter:
    """Yanlış giriş denemelerini sayar. Tek süreç çalıştığı için bellekte tutulur, yeniden başlatınca sıfırlanır.

    Kullanıcı + adres sınırı düşük tutulur; böylece başka bir adresten deneme yapan biri gerçek kullanıcıyı
    kolayca dışarıda bırakamaz. Kullanıcı geneli ve adres geneli sınırlar dağıtık denemeleri yavaşlatır.
    """
    WINDOW = 15 * 60
    PAIR, USER, ADDRESS = 5, 50, 30

    def __init__(self):
        self._fails = {}
        self._lock = threading.Lock()

    def _limits(self, username, address):
        return ((("p", username, address), self.PAIR), (("u", username), self.USER), (("a", address), self.ADDRESS))

    def _recent(self, key, now):
        rows = [t for t in self._fails.get(key, ()) if now - t < self.WINDOW]
        if rows:
            self._fails[key] = rows
        else:
            self._fails.pop(key, None)
        return rows

    def wait_seconds(self, username, address):
        """Giriş engelliyse kalan saniye, değilse 0."""
        now = time.monotonic()
        with self._lock:
            waits = [rows[-limit] + self.WINDOW - now for key, limit in self._limits(username, address)
                     if len(rows := self._recent(key, now)) >= limit]
        return max(waits, default=0)

    def fail(self, username, address):
        now = time.monotonic()
        with self._lock:
            if len(self._fails) > 5000:
                for key in list(self._fails):
                    self._recent(key, now)
            for key, _ in self._limits(username, address):
                self._fails.setdefault(key, []).append(now)

    def success(self, username, address):
        with self._lock:
            self._fails.pop(("p", username, address), None)

    def reset(self):
        with self._lock:
            self._fails.clear()


login_limiter = LoginLimiter()


class SchemeSessionMiddleware:
    """Oturum çerezi: https ile gelen istekte "Secure" işaretlenir, fabrika ağındaki http adresinde eskisi gibi çalışır."""

    def __init__(self, app, **kw):
        self.plain = SessionMiddleware(app, https_only=False, **kw)
        self.secure = SessionMiddleware(app, https_only=True, **kw)

    async def __call__(self, scope, receive, send):
        await (self.secure if scope.get("scheme") == "https" else self.plain)(scope, receive, send)


class SecurityHeadersMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                h.setdefault("X-Content-Type-Options", "nosniff")
                h.setdefault("X-Frame-Options", "DENY")
                h.setdefault("Content-Security-Policy", "frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'")
                h.setdefault("Referrer-Policy", "same-origin")
                if not scope["path"].startswith("/static/"):
                    h.setdefault("Cache-Control", "private")
                if scope.get("scheme") == "https":
                    h.setdefault("Strict-Transport-Security", "max-age=31536000")
            await send(message)
        await self.app(scope, receive, send_with_headers)


class ExternalAccessMiddleware:
    """İnternetten gelen istekte yalnızca müşteri bağlantıları açılır; giriş sayfası dahil gerisi 404 döner.

    Aynı sınır Cloudflare tünelinde de tanımlanır; bu ikinci kilittir, tünel ayarı yanlış yapılsa da site açılmaz.
    Cloudflare her isteğe cf-ray ve cf-connecting-ip ekler; fabrika ağından gelen istekte bunlar yoktur.
    """
    HEADERS = {b"cf-ray", b"cf-connecting-ip", b"cdn-loop"}
    ALLOWED = re.compile(r"/paylas/[A-Za-z0-9_-]+/[0-9]+(/dosya)?")

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and any(k in self.HEADERS for k, _ in scope["headers"]):
            scope["external"] = True
            if config.EXTERNAL_ACCESS != "hepsi" and not (scope["method"] in ("GET", "HEAD") and self.ALLOWED.fullmatch(scope["path"])):
                return await PlainTextResponse("Sayfa bulunamadı.", status_code=404)(scope, receive, send)
        await self.app(scope, receive, send)


def safe_next(url):
    """Giriş sonrası yalnızca bu sitedeki bir adrese gidilir."""
    url = url or "/"
    if not url.startswith("/") or url.startswith("//") or "\\" in url or not url.isprintable():
        return "/"
    return url
