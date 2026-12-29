// Ajandada sürükle bırak. Fare ile hemen, dokunmatik ekranda kısa basılı tutunca başlar (kaydırma bozulmasın diye).
(function () {
  const cal = document.querySelector(".cal[data-move]"), free = document.querySelector("[data-free]");
  if (!cal) return;
  const HOLD = 350;
  let d = null;  // {el, ghost, x, y, on, timer, over, id}
  let noClick = 0, busy = false;

  const toast = (text, undo) => {
    document.querySelectorAll(".toast").forEach(t => t.remove());
    const t = document.createElement("div");
    t.className = "toast"; t.setAttribute("role", "status"); t.textContent = text + " ";
    if (undo) { const b = document.createElement("button"); b.type = "button"; b.className = "btn btn-sm"; b.textContent = "Geri al"; b.onclick = () => { t.remove(); undo(); }; t.append(b); }
    document.body.append(t);
    setTimeout(() => t.remove(), 9000);
  };
  const mark = day => day && day.classList.toggle("none", !day.querySelector(".cal-ev"));
  const put = (el, to, at) => {
    const from = el.closest("[data-day]");
    el.dataset.at = at; el.querySelector("[data-time]").textContent = at;
    if (to) to.insertBefore(el, [...to.querySelectorAll(".cal-ev")].find(x => x !== el && x.dataset.at > at) || null);
    else if (free) free.prepend(el);
    mark(from); mark(to);
    const no = document.querySelector("[data-no-appt]");
    if (no) no.hidden = !!cal.querySelector(".cal-ev");
  };
  const move = async (el, to, undoing) => {
    if (busy) return;
    busy = true;
    const from = el.closest("[data-day]"), body = new FormData();
    body.append("is", el.dataset.id); body.append("version", el.dataset.version); body.append("gun", to ? to.dataset.day : "");
    el.classList.add("saving");
    try {
      const r = await fetch("/ssh/ajanda/tasi", { method: "POST", body, headers: { "X-CSRF-Token": document.body.dataset.csrf || "", Accept: "application/json" } });
      const j = await r.json();
      if (!r.ok) throw new Error(j.hata);
      el.dataset.version = j.version;
      put(el, to, j.saat);
      toast(undoing ? "Taşıma geri alındı." : j.no + " randevusu " + j.gun + " " + j.saat + " oldu.", undoing ? null : () => move(el, from, true));
    } catch (e) { toast("Taşınamadı: " + (e.message && !/fetch|JSON/i.test(e.message) ? e.message : "bağlantı hatası, tekrar deneyin.")); }
    el.classList.remove("saving");
    busy = false;
  };

  const start = () => {
    d.on = true;
    d.ghost = d.el.cloneNode(true);
    d.ghost.classList.add("ghost"); d.ghost.style.width = Math.min(d.el.offsetWidth, 220) + "px";
    document.body.append(d.ghost);
    // Telefonda boş günler de açılır; sayfa kayıp parmağın altındaki kart uzaklaşmasın
    const top = d.el.getBoundingClientRect().top;
    document.body.classList.add("cal-dragging");
    d.el.classList.add("moving");
    scrollBy(0, d.el.getBoundingClientRect().top - top);
    if (navigator.vibrate) navigator.vibrate(15);
    follow(d.x, d.y);
  };
  const follow = (x, y) => {
    d.x = x; d.y = y;
    d.ghost.style.transform = `translate(${x + 8}px, ${y + 8}px)`;
    const day = (document.elementFromPoint(x, y) || document.body).closest("[data-day]");
    if (day !== d.over) { if (d.over) d.over.classList.remove("drop"); d.over = day; if (day) day.classList.add("drop"); }
  };
  const scroll = () => {  // kenara yaklaşınca sayfa kayar
    if (!d || !d.on) return;
    const v = d.y < 90 ? -10 : d.y > innerHeight - 60 ? 10 : 0;
    if (v) { scrollBy(0, v); follow(d.x, d.y); }
    requestAnimationFrame(scroll);
  };
  const stop = drop => {
    if (!d) return;
    clearTimeout(d.timer);
    const { el, over, on, ghost } = d;
    d = null;
    if (!on) return;
    noClick = Date.now();
    ghost.remove(); el.classList.remove("moving");
    if (over) over.classList.remove("drop");
    document.body.classList.remove("cal-dragging");
    if (drop && over && over !== el.closest("[data-day]")) move(el, over);
  };

  document.addEventListener("pointerdown", e => {
    const el = e.target.closest(".cal-ev.can-move");
    if (!el || e.button || d || busy) return;
    d = { el, x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, on: false, over: null, id: e.pointerId, touch: e.pointerType !== "mouse" };
    if (d.touch) d.timer = setTimeout(() => { if (d) { start(); scroll(); } }, HOLD);
  });
  document.addEventListener("pointermove", e => {
    if (!d || e.pointerId !== d.id) return;
    if (d.on) { follow(e.clientX, e.clientY); return; }
    const far = Math.hypot(e.clientX - d.x0, e.clientY - d.y0);
    if (d.touch) { if (far > 10) stop(false); else { d.x = e.clientX; d.y = e.clientY; } }
    else if (far > 5) { d.x = e.clientX; d.y = e.clientY; start(); scroll(); }
  });
  document.addEventListener("pointerup", e => { if (d && e.pointerId === d.id) stop(true); });
  document.addEventListener("pointercancel", e => { if (d && e.pointerId === d.id) stop(false); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") stop(false); });
  document.addEventListener("touchmove", e => { if (d && d.on) e.preventDefault(); }, { passive: false });
  document.addEventListener("contextmenu", e => { if (d && d.touch) e.preventDefault(); });
  document.addEventListener("dragstart", e => { if (e.target.closest && e.target.closest(".cal-ev")) e.preventDefault(); });
  document.addEventListener("click", e => { if (Date.now() - noClick < 400 && e.target.closest(".cal-ev, .cal-day")) { e.preventDefault(); e.stopPropagation(); } }, true);

  const s = document.querySelector("[data-free-search]");
  const fold = t => t.replace(/[İIı]/g, "i").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  if (s) s.addEventListener("input", () => {
    const words = fold(s.value).split(/\s+/).filter(Boolean);
    free.querySelectorAll(".cal-ev").forEach(x => { const t = fold(x.textContent + " " + (x.dataset.ara || "")); x.hidden = !words.every(w => t.includes(w)); });
  });
})();
