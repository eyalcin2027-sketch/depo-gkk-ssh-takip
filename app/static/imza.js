/* Ekrana parmakla veya kalemle imza. Çizgiler alan genişliğine oranla tutulur; telefon döndürülünce kaybolmaz. */
(() => {
  const form = document.querySelector(".sign-form"), pad = form.querySelector("canvas"), status = form.querySelector(".upload-status");
  const name = form.querySelector("input"), btn = form.querySelector(".btn-primary");
  const strokes = [];
  let cur = null, busy = false, saved = false;
  const say = (cls, text) => { status.className = "upload-status " + cls; status.textContent = text; };

  const paint = (ctx, k, dx, dy, width) => {
    ctx.strokeStyle = ctx.fillStyle = "#0b1f4b"; ctx.lineWidth = width; ctx.lineCap = ctx.lineJoin = "round";
    strokes.forEach(s => {
      ctx.beginPath();
      if (s.length === 1) { ctx.arc(s[0][0] * k - dx, s[0][1] * k - dy, width / 2, 0, 7); ctx.fill(); return; }
      s.forEach(([x, y], i) => ctx[i ? "lineTo" : "moveTo"](x * k - dx, y * k - dy));
      ctx.stroke();
    });
  };
  // Birim: alan genişliği. Döndürünce daha basık kalan alana çizimin tamamı sığacak kadar küçültülür.
  const scale = () => Math.min(pad.clientWidth, pad.clientHeight / strokes.reduce((m, s) => s.reduce((n, p) => Math.max(n, p[1]), m), 1e-9));
  const draw = () => {
    const w = pad.clientWidth, h = pad.clientHeight, r = devicePixelRatio || 1;
    if (pad.width !== Math.round(w * r) || pad.height !== Math.round(h * r)) { pad.width = Math.round(w * r); pad.height = Math.round(h * r); }
    const ctx = pad.getContext("2d");
    ctx.setTransform(r, 0, 0, r, 0, 0); ctx.clearRect(0, 0, w, h);
    paint(ctx, scale(), 0, 0, 2.5);
  };
  const point = e => { const b = pad.getBoundingClientRect(), k = scale(), fit = (v, m) => Math.max(0, Math.min(v, m)) / k;
    return [fit(e.clientX - b.left - pad.clientLeft, pad.clientWidth), fit(e.clientY - b.top - pad.clientTop, pad.clientHeight)]; };
  pad.addEventListener("pointerdown", e => {
    if (cur || busy || !e.isPrimary || e.button) return;
    e.preventDefault(); document.activeElement.blur();
    pad.setPointerCapture(e.pointerId);
    strokes.push(cur = [point(e)]); draw();
  });
  pad.addEventListener("pointermove", e => {
    if (!cur || !e.isPrimary) return;
    const all = e.getCoalescedEvents ? e.getCoalescedEvents() : [];
    (all.length ? all : [e]).forEach(x => cur.push(point(x))); draw();
  });
  ["pointerup", "pointercancel"].forEach(t => pad.addEventListener(t, e => { if (e.isPrimary) cur = null; }));
  new ResizeObserver(draw).observe(pad);
  form.querySelector("[data-clear]").addEventListener("click", () => { if (!busy) { strokes.length = 0; draw(); say("muted", "İmza temizlendi."); } });
  addEventListener("beforeunload", e => { if (strokes.length && !saved) e.preventDefault(); });

  // Yalnızca çizilen bölge, beyaz zemin üzerinde resme çevrilir
  const picture = () => {
    const pts = strokes.flat(), xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
    const min = a => a.reduce((m, v) => Math.min(m, v), Infinity), max = a => a.reduce((m, v) => Math.max(m, v), -Infinity);
    const x0 = min(xs), y0 = min(ys), w = max(xs) - x0, h = max(ys) - y0;
    if (Math.max(w, h) < .08) return null;  // yanlışlıkla dokunma imza sayılmaz
    const k = 800 / Math.max(w, h), c = document.createElement("canvas");
    c.width = Math.ceil(w * k) + 40; c.height = Math.ceil(h * k) + 40;
    const ctx = c.getContext("2d");
    ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, c.width, c.height);
    paint(ctx, k, x0 * k - 20, y0 * k - 20, 7);
    return c.toDataURL("image/png");
  };
  // Belge düzeyinde yakalanır: app.js'in genel "gönderiliyor" kilidi hatadan sonra butonu kapalı bırakmasın
  document.addEventListener("submit", async e => {
    if (e.target !== form) return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (busy) return;
    if (!name.value.trim()) { say("err", "İmzalayan kişinin adını soyadını yazın."); name.focus(); return; }
    const img = strokes.length ? picture() : null;
    if (!img) { say("err", "Önce müşteri imza alanına imzasını atmalıdır."); return; }
    busy = btn.disabled = true; say("muted", "Kaydediliyor...");
    try {
      const r = await fetch(location.pathname, { method: "POST", body: new URLSearchParams({ ad: name.value, imza: img }),
        headers: { "X-CSRF-Token": document.body.dataset.csrf || "", Accept: "application/json" } });
      const j = await r.json().catch(() => ({}));
      if (r.ok && j.adres) { saved = true; location.href = j.adres; return; }
      say("err", j.hata || "İmza kaydedilemedi, çizim duruyor. Yeniden deneyin.");
    } catch (err) { say("err", "Bağlantı kurulamadı, imza kaydedilmedi. Çizim duruyor, yeniden deneyin."); }
    busy = btn.disabled = false;
  }, true);
})();
