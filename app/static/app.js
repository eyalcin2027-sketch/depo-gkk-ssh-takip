// Ortak arayüz davranışları. Uygulama JavaScript olmadan da temel işlevlerini korur;
// tüm kurallar ayrıca sunucu tarafında kontrol edilir.
(function () {
  const csrf = document.body.dataset.csrf || "";

  // Form taslağı: kayıt sırasında hata çıkarsa girilen bilgiler kaybolmaz.
  // Gönderimden hemen önce değerler oturum belleğine yazılır; sayfa hata mesajıyla dönerse geri doldurulur.
  // Hatasız açılan sayfada taslaklar silinir. Gizli güvenlik alanları ve parolalar saklanmaz.
  (function () {
    const KEY = "form-taslak";
    const hasError = !!document.querySelector(".alert.a-error, .alert.a-warning[role=alert]");
    let store = {};
    try { store = JSON.parse(sessionStorage.getItem(KEY) || "{}"); } catch (e) {}
    const keyOf = f => (f.getAttribute("action") || location.pathname).split("?")[0] + "#" +
      [...document.querySelectorAll("form[method=post]")].filter(x => (x.getAttribute("action") || "") === (f.getAttribute("action") || "")).indexOf(f);
    const skip = el => !el.name || el.hasAttribute("data-no-draft") || ["csrf", "form_token", "version"].includes(el.name) || el.type === "password" ||
      el.type === "file" || el.type === "submit" || el.type === "button" || el.disabled;
    const snapshot = f => {
      const fields = [];
      f.querySelectorAll("input, select, textarea").forEach(el => {
        if (skip(el)) return;
        if (el.type === "hidden" && !el.closest("[data-upload], [data-upload-multi]") && !el.dataset.keep) return;
        if (el.type === "checkbox" || el.type === "radio") fields.push([el.name, el.value, el.checked, el.type]);
        else if (el.tagName === "SELECT" && el.multiple) fields.push([el.name, [...el.selectedOptions].map(o => o.value), null, "multi"]);
        else fields.push([el.name, el.value, null, el.type]);
      });
      const uploads = [...f.querySelectorAll("[data-upload]")].map(b => [b.dataset.name, b.querySelector("input[type=hidden]").value,
        (b.querySelector(".upload-status") || {}).textContent || ""]);
      const multis = [...f.querySelectorAll("[data-upload-multi]")].map(b => [b.dataset.name,
        [...b.querySelectorAll("[data-photo-list] input[type=hidden]")].map(i => i.value)]);
      return { t: Date.now(), fields, uploads, multis };
    };
    document.querySelectorAll("form[method=post]").forEach(f => {
      if (f.dataset.noDraft !== undefined || f.action.endsWith("/giris")) return;
      f.addEventListener("submit", () => {
        store[keyOf(f)] = snapshot(f);
        try { sessionStorage.setItem(KEY, JSON.stringify(store)); } catch (e) {}
      }, true);
    });
    if (!hasError) { try { sessionStorage.removeItem(KEY); } catch (e) {} return; }
    // Sayfaya özel betikler yüklendikten sonra geri doldur
    document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("form[method=post]").forEach(f => {
      const d = store[keyOf(f)];
      if (!d || Date.now() - d.t > 30 * 60 * 1000) return;
      const used = {};
      d.fields.forEach(([name, value, checked, type]) => {
        const els = [...f.querySelectorAll(`[name="${CSS.escape(name)}"]`)].filter(el => !skip(el) && el.type !== "hidden");
        if (type === "checkbox" || type === "radio") {
          els.filter(el => el.value === value).forEach(el => { el.checked = checked; });
          return;
        }
        const i = used[name] || 0; used[name] = i + 1;
        const el = els[i];
        if (!el) return;
        if (type === "multi") [...el.options].forEach(o => { o.selected = value.includes(o.value); });
        else el.value = value;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
      });
      d.uploads.forEach(([name, value, text]) => {
        const b = f.querySelector(`[data-upload][data-name="${CSS.escape(name)}"]`);
        if (!b || !value) return;
        const h = b.querySelector("input[type=hidden]");
        if (h.value) return;
        h.value = value;
        const st = b.querySelector(".upload-status");
        if (st) { st.className = "upload-status ok"; st.textContent = text || "✔ Yüklendi"; }
      });
      d.multis.forEach(([name, ids]) => {
        const b = f.querySelector(`[data-upload-multi][data-name="${CSS.escape(name)}"]`);
        if (!b) return;
        const list = b.querySelector("[data-photo-list]");
        const have = new Set([...list.querySelectorAll("input[type=hidden]")].map(i => i.value));
        ids.filter(id => !have.has(id)).forEach(id => {
          const li = document.createElement("li");
          li.dataset.id = id;
          li.innerHTML = '<input type="hidden"><a target="_blank"><img alt="Ürün fotoğrafı"></a>' +
            '<button type="button" class="btn btn-sm" data-remove aria-label="Fotoğrafı kaldır">✕</button>';
          const h = li.querySelector("input"); h.name = name; h.value = id;
          li.querySelector("a").href = "/dosya/" + id; li.querySelector("img").src = "/dosya/" + id;
          list.appendChild(li);
        });
        b.dispatchEvent(new Event("photos-changed"));
      });
      if (window.refreshGates) window.refreshGates(f);
    });
    document.dispatchEvent(new Event("form-restored"));
    });
  })();

  // Çoklu personel seçimi: kapalı kutuda seçilen adlar görünür
  document.querySelectorAll("[data-people]").forEach(d => {
    const show = () => { d.querySelector("summary").textContent =
      [...d.querySelectorAll("input:checked")].map(i => i.nextElementSibling.textContent).join(", ") || d.dataset.people; };
    d.addEventListener("change", show); show();
    document.addEventListener("click", e => { if (!d.contains(e.target)) d.open = false; });
  });

  // Mobil menü
  document.querySelectorAll("[data-menu-toggle]").forEach(el =>
    el.addEventListener("click", () => document.body.classList.toggle("menu-open")));

  // Çift tıklama ile ikinci gönderimi engelle
  document.querySelectorAll("form").forEach(f => {
    f.addEventListener("submit", e => {
      if (f.dataset.sending === "1") { e.preventDefault(); return; }
      f.dataset.sending = "1";
      if (e.submitter && e.submitter.name) {  // pasifleştirilen butonun değeri gönderilmediği için gizli alanla taşınır
        const h = document.createElement("input");
        h.type = "hidden"; h.name = e.submitter.name; h.value = e.submitter.value;
        f.appendChild(h);
      }
      f.querySelectorAll("button[type=submit], button:not([type])").forEach(b => {
        b.disabled = true;
        if (b.dataset.busy !== "no") b.dataset.label = b.textContent, b.textContent = "Kaydediliyor...";
      });
      // Dosya indirme gibi sayfa değiştirmeyen gönderimlerde butonu geri aç
      setTimeout(() => {
        if (f.method.toLowerCase() === "get" || f.dataset.reenable === "1") {
          f.dataset.sending = "0";
          f.querySelectorAll("button").forEach(b => { b.disabled = false; if (b.dataset.label) b.textContent = b.dataset.label; });
        }
      }, 1500);
    });
  });

  // Yükleme kapıları: zorunlu dosyalar yüklenmeden gönder butonu pasif kalır
  function refreshGates(form) {
    if (!form) return;
    const boxes = [...form.querySelectorAll("[data-upload]")].filter(b => b.hasAttribute("data-required") && b.offsetParent !== null);
    const multis = [...form.querySelectorAll("[data-upload-multi]")].filter(b => b.offsetParent !== null);
    const ok = boxes.every(b => b.querySelector("input[type=hidden]").value) &&
      multis.every(b => b.querySelectorAll("[data-photo-list] input[type=hidden]").length >= (parseInt(b.dataset.min, 10) || 0));
    form.querySelectorAll("[data-gate]").forEach(btn => {
      btn.disabled = !ok;
      btn.title = ok ? "" : "Önce zorunlu dosyayı yükleyin";
    });
    const note = form.querySelector("[data-gate-note]");
    if (note) note.hidden = ok;
  }
  window.refreshGates = refreshGates;

  document.querySelectorAll("[data-upload]").forEach(box => {
    const hidden = box.querySelector("input[type=hidden]");
    const status = box.querySelector(".upload-status");
    box.querySelectorAll("input[data-file]").forEach(inp => inp.addEventListener("change", () => {
      const file = inp.files && inp.files[0];
      if (!file) return;
      hidden.value = "";
      refreshGates(box.closest("form"));
      status.className = "upload-status";
      status.textContent = "Yükleniyor... %0";
      const fd = new FormData();
      fd.append("dosya", file);
      fd.append("amac", box.dataset.purpose);
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/dosya");
      xhr.setRequestHeader("X-CSRF-Token", csrf);
      xhr.setRequestHeader("Accept", "application/json");
      xhr.upload.onprogress = ev => { if (ev.lengthComputable) status.textContent = "Yükleniyor... %" + Math.round(ev.loaded * 100 / ev.total); };
      xhr.onload = () => {
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch (e) {}
        if (xhr.status === 200 && data.id) {
          hidden.value = data.id;
          status.className = "upload-status ok";
          status.textContent = "✔ Yüklendi: " + data.ad;
          box.dispatchEvent(new CustomEvent("uploaded", { detail: data, bubbles: true }));
        } else {
          status.className = "upload-status err";
          status.textContent = "✖ Yüklenemedi: " + (data.hata || "Bağlantı hatası. Tekrar deneyin.");
        }
        refreshGates(box.closest("form"));
        inp.value = "";
      };
      xhr.onerror = () => {
        status.className = "upload-status err";
        status.textContent = "✖ Yüklenemedi: bağlantı hatası. Tekrar deneyin.";
        refreshGates(box.closest("form"));
      };
      xhr.send(fd);
    }));
  });

  // Çoklu ürün fotoğrafı: her dosya ayrı yüklenir, listeye eklenir; en az data-min adet gerekir
  document.querySelectorAll("[data-upload-multi]").forEach(box => {
    const list = box.querySelector("[data-photo-list]");
    const status = box.querySelector("[data-count-status]");
    const min = parseInt(box.dataset.min, 10) || 0;
    let busy = 0, lastErr = "", pct = "";
    const update = () => {
      const n = list.querySelectorAll("input[type=hidden]").length;
      let t = n + " fotoğraf yüklendi";
      if (min) t += n >= min ? " ✔" : " – en az " + min + " gerekli (" + (min - n) + " eksik)";
      if (busy) t += " · " + busy + " yükleniyor..." + pct;
      if (lastErr) t += " · ✖ " + lastErr;
      status.textContent = t;
      status.className = "upload-status " + (n >= min && !lastErr ? "ok" : (lastErr ? "err" : "muted"));
      refreshGates(box.closest("form"));
    };
    const add = (id, url) => {
      const li = document.createElement("li");
      li.dataset.id = id;
      li.innerHTML = '<input type="hidden"><a target="_blank"><img alt="Ürün fotoğrafı"></a>' +
        '<button type="button" class="btn btn-sm" data-remove aria-label="Fotoğrafı kaldır">✕</button>';
      const h = li.querySelector("input"); h.name = box.dataset.name; h.value = id;
      li.querySelector("a").href = url; li.querySelector("img").src = url;
      list.appendChild(li);
    };
    list.addEventListener("click", e => {
      const b = e.target.closest("[data-remove]");
      if (b) { b.closest("li").remove(); update(); }
    });
    box.addEventListener("photos-changed", update);
    // PDF gibi resim olmayan dosyalar için küçük resim yerine simge göster
    list.addEventListener("error", e => {
      if (e.target.tagName === "IMG") { const sp = document.createElement("span"); sp.className = "file-icon"; sp.textContent = "📄"; e.target.replaceWith(sp); }
    }, true);
    const send = file => new Promise(resolve => {
      const fd = new FormData();
      fd.append("dosya", file);
      fd.append("amac", box.dataset.purpose);
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/dosya");
      xhr.setRequestHeader("X-CSRF-Token", csrf);
      xhr.setRequestHeader("Accept", "application/json");
      xhr.upload.onprogress = ev => { if (ev.lengthComputable && ev.total > 5e6) { pct = " %" + Math.round(ev.loaded * 100 / ev.total); update(); } };
      xhr.onloadend = () => { pct = ""; };
      xhr.onload = () => {
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch (e) {}
        if (xhr.status === 200 && data.id) add(data.id, "/dosya/" + data.id);
        else lastErr = file.name + ": " + (data.hata || "yüklenemedi");
        resolve();
      };
      xhr.onerror = () => { lastErr = file.name + ": bağlantı hatası"; resolve(); };
      xhr.send(fd);
    });
    box.querySelectorAll("input[data-file]").forEach(inp => inp.addEventListener("change", async () => {
      const files = [...(inp.files || [])];
      inp.value = "";
      if (!files.length) return;
      lastErr = "";
      busy += files.length; update();
      for (const f of files) { await send(f); busy--; update(); }
    }));
    update();
  });
  document.querySelectorAll("form").forEach(refreshGates);

  // Toplam tutar otomatik hesaplama (atık/hurda)
  document.querySelectorAll("[data-price-calc]").forEach(form => {
    const conv = JSON.parse(form.dataset.priceCalc || "{}");
    const q = n => form.querySelector(`[name=${n}]`);
    const num = v => { if (!v) return null; v = String(v).trim().replace(/\s/g, ""); if (v.includes(",")) v = v.replace(/\./g, "").replace(",", "."); const x = parseFloat(v); return isNaN(x) ? null : x; };
    let manual = false;
    q("toplam_tutar").addEventListener("input", () => { manual = q("toplam_tutar").value !== ""; });
    const calc = () => {
      if (manual) return;
      const qty = num(q("miktar").value), price = num(q("birim_fiyat").value);
      const u1 = q("birim").value, u2 = q("fiyat_birimi").value || u1;
      const note = form.querySelector("[data-calc-note]");
      if (qty === null || price === null || !u1) { q("toplam_tutar").value = ""; if (note) note.textContent = ""; return; }
      const a = conv[u1] || [u1, 1], b = conv[u2] || [u2, 1];
      if (a[0] !== b[0]) { q("toplam_tutar").value = ""; if (note) note.textContent = "Birimler uyumlu olmadığı için toplam hesaplanmadı."; return; }
      q("toplam_tutar").value = (qty * a[1] / b[1] * price).toFixed(2).replace(".", ",");
      if (note) note.textContent = "Toplam otomatik hesaplandı.";
    };
    ["miktar", "birim_fiyat", "birim", "fiyat_birimi"].forEach(n => q(n) && q(n).addEventListener("input", calc));
    ["birim", "fiyat_birimi"].forEach(n => q(n) && q(n).addEventListener("change", calc));
  });

  // Yetki matrisinde satır/sütun seçimi
  document.querySelectorAll("[data-check-row]").forEach(btn => btn.addEventListener("click", () => {
    const row = btn.closest("tr");
    const boxes = row.querySelectorAll("input[type=checkbox]");
    const all = [...boxes].every(b => b.checked);
    boxes.forEach(b => b.checked = !all);
  }));
})();

// Ürün arama (datalist doldurur)
window.bindProductSearch = function (inp) {
  const dl = document.getElementById(inp.getAttribute("list"));
  let timer = null;
  inp.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = inp.value.split(" – ")[0].trim();
      if (q.length < 1) return;
      try {
        const res = await fetch("/api/urunler?q=" + encodeURIComponent(q), { headers: { Accept: "application/json" } });
        if (!res.ok) return;
        const items = await res.json();
        dl.innerHTML = "";
        items.forEach(it => { const o = document.createElement("option"); o.value = it.kod + " – " + it.ad; dl.appendChild(o); });
      } catch (e) {}
    }, 200);
  });
};
document.querySelectorAll("[data-product-search]").forEach(window.bindProductSearch);

// Yazdıkça açılan öneri listesi. find(metin) -> [{title, sub}] (veya Promise), pick(öğe) seçileni forma yazar.
// Listede olmayan değerin yazılıp yazılamayacağına çağıran karar verir.
window.bindSuggest = function (inp, { find, pick, empty }) {
  const field = inp.closest(".field"), list = document.createElement("div");
  let items = [], active = -1, seq = 0, timer = null;
  list.className = "suggest"; list.hidden = true; list.id = "oneri-" + Math.random().toString(36).slice(2);
  list.setAttribute("role", "listbox");
  field.classList.add("has-suggest"); field.appendChild(list);
  inp.setAttribute("role", "combobox"); inp.setAttribute("aria-autocomplete", "list");
  inp.setAttribute("aria-controls", list.id); inp.setAttribute("aria-expanded", "false");
  const open = on => { list.hidden = !on; inp.setAttribute("aria-expanded", String(on)); if (!on) mark(-1); };
  const close = () => { seq++; clearTimeout(timer); open(false); };  // yoldaki arama listeyi yeniden açmaz
  const mark = i => {
    active = i;
    [...list.querySelectorAll("[role=option]")].forEach((o, j) => {
      o.setAttribute("aria-selected", String(j === i));
      if (j === i) { inp.setAttribute("aria-activedescendant", o.id); o.scrollIntoView({ block: "nearest" }); }
    });
    if (i < 0) inp.removeAttribute("aria-activedescendant");
  };
  const say = text => { const p = document.createElement("div"); p.className = "suggest-note"; p.textContent = text; list.replaceChildren(p); };
  const choose = it => { pick(it); close(); };
  const run = async () => {
    const n = ++seq;
    let failed = false, found = [];
    try { found = await find(inp.value.trim()); } catch (e) { failed = true; }
    if (n !== seq || document.activeElement !== inp) return;  // geç gelen eski sonuç yenisini ezmez
    items = found;
    if (items.length) list.replaceChildren(...items.map((it, i) => {
      const o = document.createElement("div"), b = document.createElement("b"), s = document.createElement("small");
      o.setAttribute("role", "option"); o.id = list.id + "-" + i;
      b.textContent = it.title; s.textContent = it.sub || "";
      o.append(b, s);
      o.addEventListener("click", () => choose(it));
      return o;
    })); else say(failed ? "Liste alınamadı. Bağlantıyı kontrol edin." : empty);
    list.style.top = inp.offsetTop + inp.offsetHeight + 2 + "px";
    list.scrollTop = 0;
    open(true); mark(-1);
  };
  list.addEventListener("mousedown", e => e.preventDefault());  // odak kutuda kalır
  list.addEventListener("click", e => e.preventDefault());      // etiket tıklaması listeyi yeniden açmaz
  inp.addEventListener("focus", run);
  inp.addEventListener("click", () => { if (list.hidden) run(); });
  inp.addEventListener("blur", close);
  inp.addEventListener("input", () => { clearTimeout(timer); seq++; mark(-1); timer = setTimeout(run, 200); });
  inp.addEventListener("keydown", e => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (list.hidden) run();
      else if (items.length) mark((active + (e.key === "ArrowDown" ? 1 : active < 0 ? 0 : -1) + items.length) % items.length);
    } else if (e.key === "Enter" && !list.hidden) {
      e.preventDefault();
      if (active >= 0) choose(items[active]); else close();
    } else if (e.key === "Escape" && !list.hidden) { e.preventDefault(); close(); }
  });
};

// Açılır liste (select) yazarak aranır; formda gönderilen değer yine select'indir
document.querySelectorAll("select[data-select-search]").forEach(sel => {
  const fold = s => s.replace(/[ıİI]/g, "i").toLowerCase().normalize("NFD").replace(/\p{M}/gu, "");
  const opts = [...sel.options].filter(o => o.value).map(o => ({ title: o.text, value: o.value, key: fold(o.text) }));
  const inp = document.createElement("input");
  inp.type = "text"; inp.autocomplete = "off"; inp.placeholder = "Yazarak arayın veya listeden seçin";
  inp.required = sel.required; sel.required = false; sel.hidden = true;
  sel.before(inp);
  const chosen = () => sel.value ? sel.selectedOptions[0].text : "";
  const check = () => inp.setCustomValidity(inp.value.trim() && !sel.value ? "Listeden seçin." : "");
  const show = () => { inp.value = chosen(); check(); };
  window.bindSuggest(inp, {
    find: q => {
      const words = q === chosen() ? [] : fold(q).split(/\s+/).filter(Boolean);  // seçim yapılmışken kutu açılınca listenin tamamı görünür
      return opts.filter(o => words.every(w => o.key.includes(w)));
    },
    pick: o => { sel.value = o.value; sel.dispatchEvent(new Event("change", { bubbles: true })); },
    empty: "Eşleşen kayıt yok.",
  });
  inp.addEventListener("focus", () => inp.select());
  inp.addEventListener("input", () => {  // yazı değişince eski seçim kalmaz; ad tam yazıldıysa seçilir
    const same = opts.find(o => o.key === fold(inp.value.trim()));
    const v = same ? same.value : "";
    if (sel.value !== v) { const typed = inp.value; sel.value = v; sel.dispatchEvent(new Event("change", { bubbles: true })); inp.value = typed; }
    check();
  });
  sel.addEventListener("change", show);
  show();
});

// ---- Yazdırma ve Excel'e aktarma (tüm sayfalar)
(function () {
  const stamp = () => {
    const t = new Date().toLocaleString("tr-TR");
    document.querySelectorAll("[data-print-time]").forEach(el => { el.textContent = t; });
  };
  window.addEventListener("beforeprint", () => {
    stamp();
    document.querySelectorAll("details:not([open])").forEach(d => { d.dataset.printOpened = "1"; d.open = true; });
  });
  window.addEventListener("afterprint", () => {
    document.querySelectorAll("details[data-print-opened]").forEach(d => { d.open = false; delete d.dataset.printOpened; });
  });
  document.querySelectorAll("[data-print]").forEach(b => b.addEventListener("click", () => { stamp(); window.print(); }));

  const cellText = td => {
    const c = td.cloneNode(true);
    c.querySelectorAll("form, button, input, select, script").forEach(x => x.remove());
    return c.innerText.replace(/\s+\n/g, "\n").trim();
  };
  const collect = () => {
    const out = [];
    document.querySelectorAll("main table.tbl").forEach((tbl, i) => {
      const ths = Array.from(tbl.querySelectorAll("thead th"));
      const skip = new Set(ths.map((th, j) => th.classList.contains("no-print") ? j : -1).filter(j => j >= 0));
      const cols = ths.map(th => th.innerText.replace(/[▲▼]/g, "").trim()).filter((_, j) => !skip.has(j));
      const rows = Array.from(tbl.querySelectorAll("tbody tr")).filter(tr => !tr.classList.contains("empty") && !tr.classList.contains("f-off"))
        .map(tr => Array.from(tr.children).filter((_, j) => !skip.has(j)).map(cellText));
      if (!rows.length) return;
      let title = "";
      let el = tbl.closest(".table-wrap") || tbl;
      for (let p = el.previousElementSibling; p; p = p.previousElementSibling) {
        if (/^H[1-3]$/.test(p.tagName)) { title = p.innerText.trim(); break; }
      }
      out.push({ baslik: title || ("Tablo " + (i + 1)), sutunlar: cols.length ? cols : rows[0].map((_, j) => "Sütun " + (j + 1)), satirlar: rows });
    });
    return out;
  };
  document.querySelectorAll("[data-table-export]").forEach(btn => {
    if (!document.querySelector("main table.tbl tbody tr:not(.empty)")) return;
    btn.hidden = false;
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const res = await fetch("/api/tablo-excel", {
          method: "POST",
          headers: { "Content-Type": "application/json", "Accept": "application/json",
                     "X-CSRF-Token": document.body.dataset.csrf || "" },
          body: JSON.stringify({ sayfa: btn.dataset.tableExport, baslik: btn.dataset.title,
                                 adres: location.pathname, tablolar: collect() })
        });
        if (!res.ok) {
          let msg = "Excel dosyası oluşturulamadı.";
          try { msg = (await res.json()).hata || msg; } catch (e) {}
          alert(msg);
          return;
        }
        const blob = await res.blob();
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = (btn.dataset.title || "sayfa").replace(/[\\/:*?"<>|]+/g, "-") + ".xlsx";
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      } finally { btn.disabled = false; }
    });
  });
})();

// Menü grupları: açık/kapalı durumu hatırlanır (aktif sayfanın grubu her zaman açık)
(function () {
  const KEY = "menu-acik";
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) {}
  document.querySelectorAll("details[data-nav-group]").forEach(d => {
    const k = d.dataset.navGroup;
    if (!d.open && saved[k]) d.open = true;
    // yalnızca kullanıcının tıklaması kaydedilir (aktif sayfa nedeniyle açılan grup kaydedilmez)
    d.querySelector("summary").addEventListener("click", () => setTimeout(() => {
      saved[k] = d.open;
      try { localStorage.setItem(KEY, JSON.stringify(saved)); } catch (e) {}
    }, 0));
  });

  // Sayfa değişince menü kaldığı yerde durur; seçili sekme görünmüyorsa görünene kadar kaydırılır
  const side = document.getElementById("sidebar"), POS = "menu-konum";
  if (!side) return;
  try { side.scrollTop = Number(sessionStorage.getItem(POS)) || 0; } catch (e) {}
  const act = side.querySelector("a.active");
  if (act) {
    // Tıklanan bağlantı ekranda aynı yükseklikte kalır (üstündeki bir bölüm kapanmış olsa bile)
    try {
      const [url, top] = JSON.parse(sessionStorage.getItem("menu-tik") || "[]");
      if (url === act.getAttribute("href")) {
        const gap = () => act.getBoundingClientRect().top - top;
        side.scrollTop += gap();
        if (gap() > 1) { side.firstElementChild.style.paddingBottom = Math.ceil(gap()) + "px"; side.scrollTop += gap(); }  // menü kısaldıysa
      }
      sessionStorage.removeItem("menu-tik");
    } catch (e) {}
    const a = act.getBoundingClientRect(), b = side.getBoundingClientRect();
    if (a.top < b.top) side.scrollTop -= b.top - a.top + 8;
    else if (a.bottom > b.bottom) side.scrollTop += a.bottom - b.bottom + 8;
  }
  side.addEventListener("click", e => {
    const a = e.target.closest("a");
    if (a) try { sessionStorage.setItem("menu-tik", JSON.stringify([a.getAttribute("href"), a.getBoundingClientRect().top])); } catch (e) {}
  });
  window.addEventListener("pagehide", () => {
    try { sessionStorage.setItem(POS, side.scrollTop); } catch (e) {}
  });
})();

// Excel yüklemesinde dosyada olmayan ürünler için toplu seçim (yalnızca yöneticinin sayfasında bulunur)
(function () {
  const box = document.querySelector("[data-bulk]"), confirmBox = document.querySelector("[data-bulk-confirm]");
  if (!box || !confirmBox) return;
  const form = box.closest("form"), used = box.querySelector("[name=toplu]"), ok = confirmBox.querySelector("[name=onay_adet]");
  const radios = [...form.querySelectorAll('input[type=radio][name^="eksik_"]')], nf = n => n.toLocaleString("tr-TR");
  const refresh = () => {
    const passive = radios.filter(r => r.checked && r.value === "pasif").length;
    const show = used.checked && passive > 0 && !radios.some(r => r.checked && r.value === "hata");
    if (!show || ok.value !== String(passive)) ok.checked = false;  // sayı değiştiyse yeniden onaylanır
    ok.value = passive;
    confirmBox.hidden = !show;
    ok.required = show;
    const left = Number(confirmBox.dataset.active) - passive + Number(confirmBox.dataset.new);
    confirmBox.querySelector("[data-bulk-text]").textContent =
      `Kaydederseniz ${nf(passive)} ürün pasife alınacak. Şu an ${nf(Number(confirmBox.dataset.active))} aktif ürün var, geriye ${nf(left)} aktif ürün kalacak.`;
    confirmBox.querySelector("[data-bulk-label]").textContent = `${nf(passive)} ürünün pasife alınmasını onaylıyorum.`;
  };
  box.querySelectorAll("[data-bulk-set]").forEach(b => b.addEventListener("click", () => {
    radios.forEach(r => { r.checked = r.value === b.dataset.bulkSet; });
    used.checked = !!b.dataset.bulkSet;
    ok.checked = false;
    refresh();
  }));
  form.addEventListener("change", e => { if (e.target.type === "radio") refresh(); });
  document.addEventListener("DOMContentLoaded", refresh);  // hata sonrası geri yüklenen seçimler
  window.addEventListener("pageshow", refresh);
})();

// Kısa bilgi kutusu; undo verilirse "Geri al" düğmesi çıkar
window.toast = (text, undo) => {
  document.querySelectorAll(".toast").forEach(t => t.remove());
  const t = document.createElement("div");
  t.className = "toast"; t.setAttribute("role", "status"); t.textContent = text + " ";
  if (undo) { const b = document.createElement("button"); b.type = "button"; b.className = "btn btn-sm"; b.textContent = "Geri al"; b.onclick = () => { t.remove(); undo(); }; t.append(b); }
  document.body.append(t);
  setTimeout(() => t.remove(), 9000);
};

// ---- Sütun filtreleri ve sayfalama
// Liste sayfalarında (table[data-list]) filtre sunucuda, listenin tamamına uygulanır. Diğer tablolarda ekrandaki satırlara uygulanır.
(function () {
  const fold = s => String(s).replace(/[İIı]/g, "i").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  document.querySelectorAll("[data-auto-submit]").forEach(s => s.addEventListener("change", () => s.form.submit()));

  let pop = null;
  const close = () => { if (pop) { pop.back.remove(); pop.box.remove(); pop = null; } };
  const place = (box, anchor) => {
    if (innerWidth <= 820) { box.classList.add("sheet"); return; }
    const a = anchor.getBoundingClientRect(), w = box.offsetWidth, h = box.offsetHeight;
    box.style.left = Math.max(8, Math.min(a.right - w, innerWidth - w - 8)) + "px";
    box.style.top = Math.max(8, Math.min(a.bottom + 4, innerHeight - h - 8)) + "px";
  };
  const open = (anchor, title) => {
    close();
    const back = el("div", "pop-back"), box = el("div", "pop");
    box.setAttribute("role", "dialog"); box.setAttribute("aria-label", title);
    back.addEventListener("click", close);
    document.body.append(back, box);
    pop = { back, box };
    box.append(el("div", "pop-title", title));
    return box;
  };
  document.addEventListener("keydown", e => { if (e.key === "Escape") close(); });

  // cur: {text, chosen:Set}; load(): [[değer, adet]]; apply({text, chosen})
  const openFilter = async (anchor, label, cur, load, apply) => {
    const box = open(anchor, label + " filtresi");
    const form = el("form"), inp = el("input"), list = el("div", "pop-list", "Yükleniyor..."), note = el("div", "muted pop-note");
    inp.type = "search"; inp.placeholder = "Yazın veya listeden seçin"; inp.value = cur.text; inp.setAttribute("aria-label", label + " içinde ara");
    const acts = el("div", "pop-acts"), ok = el("button", "btn btn-sm btn-primary", "Uygula"), clr = el("button", "btn btn-sm", "Temizle"), no = el("button", "btn btn-sm btn-ghost", "Vazgeç");
    ok.type = "submit"; clr.type = no.type = "button";
    acts.append(ok, clr, no); form.append(inp, list, note, acts); box.append(form);
    const chosen = new Set(cur.chosen);
    no.addEventListener("click", close);
    clr.addEventListener("click", () => { close(); apply({ text: "", chosen: new Set() }); });
    form.addEventListener("submit", e => { e.preventDefault(); close(); apply({ text: chosen.size ? "" : inp.value.trim(), chosen }); });
    place(box, anchor);
    if (innerWidth > 820) inp.focus();
    let data;
    try { data = await load(); } catch (e) { list.textContent = "Değerler alınamadı. Yazarak filtreleyebilirsiniz."; return; }
    if (!pop || pop.box !== box) return;
    const draw = () => {
      const t = fold(inp.value.trim()), hit = data.values.filter(([v]) => !t || fold(v).includes(t) || chosen.has(v));
      list.textContent = "";
      hit.slice(0, 300).forEach(([v, n]) => {
        const l = el("label"), c = el("input");
        c.type = "checkbox"; c.checked = chosen.has(v);
        c.addEventListener("change", () => { if (c.checked) chosen.add(v); else chosen.delete(v); say(); });
        l.append(c, el("span", "", v || "(Boş)"), el("small", "muted", n));
        list.append(l);
      });
      if (!hit.length) list.textContent = "Eşleşen değer yok.";
      const more = hit.length - 300;
      note.dataset.more = more > 0 || data.partial ? "Tüm değerler sığmadı, yazarak daraltın. " : "";
      say();
    };
    const say = () => {
      note.textContent = (note.dataset.more || "") + (chosen.size ? chosen.size + " değer seçili." : inp.value.trim() ? "Uygula, yazdığınızı içeren tüm satırları getirir." : "");
    };
    inp.addEventListener("input", draw);
    draw(); place(box, anchor);
  };

  // Telefonda tablo başlığı görünmez: önce sütun seçilir
  const pickColumn = (anchor, buttons) => {
    const box = open(anchor, "Hangi sütuna göre?"), list = el("div", "pop-list");
    buttons.forEach(b => {
      const x = el("button", "pop-col" + (b.classList.contains("on") ? " on" : ""), b.dataset.label); x.type = "button";
      x.addEventListener("click", () => b.click());
      list.append(x);
    });
    box.append(list); place(box, anchor);
  };

  // Tek satıra sığmayan hücre: üzerine gelince ipucu, tıklayınca pencere olarak tamamı gösterilir
  const isCut = td => [td, ...td.children].some(x => x.scrollWidth > x.clientWidth + 1 && getComputedStyle(x).textOverflow === "ellipsis");
  const cutCell = e => { const td = e.target.closest("table[data-list] tbody td"); return td && isCut(td) ? td : null; };
  const fullText = td => td.children.length > 1 && [...td.children].every(x => x.tagName === "DIV") ? [...td.children].map(x => x.textContent.trim()).join("\n") : td.textContent.trim();
  document.addEventListener("mouseover", e => {
    const td = cutCell(e);
    if (td) { td.classList.add("cut"); td.title = fullText(td); }
  });
  document.addEventListener("click", e => {
    if (e.target.closest("a, button, input, select, form") || String(getSelection())) return;
    const td = cutCell(e);
    if (td) { const box = open(td, td.dataset.label || "Tam metin"); box.append(el("div", "pop-text", fullText(td))); place(box, td); }
  });

  // --- Servis Listesi: durum etiketine tıklayınca durum değişir; sayfa yenilenmez, yer ve filtreler korunur
  const src = document.getElementById("durumlar"), choices = src ? JSON.parse(src.dataset.choices) : [];
  const showStatus = (b, o) => {
    b.dataset.version = o.version; b.dataset.status = o.id; b.textContent = o.ad;
    b.className = "badge b-" + o.renk + " status-pick";
    if (o.kapali) { const s = el("span", "badge b-" + o.renk, o.ad); b.replaceWith(s); }
  };
  const saveStatus = async (b, id, undoing) => {
    if (b.disabled) return;
    const old = b.dataset.status, body = new FormData();
    body.append("status_id", id); body.append("version", b.dataset.version);
    b.disabled = true;
    try {
      const r = await fetch("/ssh/servis/" + b.dataset.id + "/durum", { method: "POST", body, headers: { "X-CSRF-Token": document.body.dataset.csrf || "", Accept: "application/json" } });
      const j = await r.json();
      if (j.is) showStatus(b, j.is);
      if (!r.ok) throw new Error(j.hata);
      toast(j.is.no + " durumu " + (undoing ? "geri alındı: " : "değişti: ") + j.is.ad + ".",
        !undoing && choices.some(c => String(c[0]) === old) ? () => saveStatus(b, old, true) : null);
    } catch (e) {
      toast("Durum değişmedi. " + (e.message && !/fetch|JSON|load failed/i.test(e.message) ? e.message : "Sunucuya ulaşılamadı veya oturum kapandı. Sayfayı yenileyip tekrar deneyin."));
    }
    b.disabled = false;
    if (b.isConnected) b.focus({ preventScroll: true });
  };
  const askStatus = (b, id, name) => {  // işin bittiğini söyleyen (yeşil) durumlar onay ister
    const box = open(b, "Durum: " + name), acts = el("div", "pop-acts"), ok = el("button", "btn btn-sm btn-primary", "Evet, değiştir"), no = el("button", "btn btn-sm btn-ghost", "Vazgeç");
    ok.type = no.type = "button";
    ok.addEventListener("click", () => { close(); saveStatus(b, id); });
    no.addEventListener("click", () => { close(); b.focus(); });
    acts.append(ok, no);
    box.append(el("p", "", "Bu durum işin bittiğini gösterir, emin misiniz? İş emri açık kalır; kapatmak için işi açıp \"İş emrini kapat\" düğmesini kullanın."), acts);
    place(box, b); ok.focus();
  };
  document.addEventListener("click", e => {
    const b = e.target.closest("button.status-pick");
    if (!b || !choices.length) return;
    const box = open(b, "Servis durumu"), list = el("div", "pop-list status-list");
    choices.forEach(([id, name, color]) => {
      const on = String(id) === b.dataset.status, x = el("button", "pop-col" + (on ? " on" : ""));
      x.type = "button"; x.append(el("span", "badge b-" + color, name));
      if (on) { x.setAttribute("aria-current", "true"); x.append(el("small", "muted", " şu anki")); }
      x.addEventListener("click", () => { close(); if (!on) color === "green" ? askStatus(b, id, name) : saveStatus(b, id); });
      list.append(x);
    });
    box.append(list); place(box, b);
    (list.querySelector(".on") || list.firstChild).focus();
  });

  // --- liste sayfaları
  document.querySelectorAll("table[data-list]").forEach(tbl => {
    const buttons = [...tbl.querySelectorAll("thead .col-f")], bar = tbl.closest(".table-wrap").previousElementSibling;
    buttons.forEach(b => b.addEventListener("click", () => {
      const i = b.dataset.col, q = new URLSearchParams(location.search);
      openFilter(b, b.dataset.label, { text: q.get("a" + i) || "", chosen: new Set(q.getAll("s" + i)) }, async () => {
        const u = new URLSearchParams(location.search); u.delete("excel"); u.set("degerler", i);
        const r = await fetch(location.pathname + "?" + u, { headers: { Accept: "application/json" } });
        if (!r.ok) throw new Error();
        const d = await r.json();
        return { values: d.degerler, partial: d.eksik };
      }, f => {
        ["s" + i, "a" + i, "sayfa"].forEach(k => q.delete(k));
        f.chosen.forEach(v => q.append("s" + i, v));
        if (f.text) q.set("a" + i, f.text);
        location.href = location.pathname + "?" + q;
      });
    }));
    const pick = bar && bar.querySelector("[data-col-pick]");
    if (pick) pick.addEventListener("click", () => pickColumn(pick, buttons));
  });

  // --- ayrıntı sayfalarındaki tablolar
  document.querySelectorAll("main table.tbl:not([data-list]):not(.perm-table):not([data-plain])").forEach(tbl => {
    const rows = [...tbl.tBodies].flatMap(b => [...b.rows]).filter(r => !r.classList.contains("empty"));
    const ths = [...tbl.querySelectorAll("thead th")];
    if (rows.length < 2 || !ths.length || rows.some(r => r.cells.length !== ths.length)) return;
    const wrap = tbl.closest(".table-wrap") || tbl;
    const textOf = td => {
      const c = td.cloneNode(true);
      c.querySelectorAll("form, button, input, script").forEach(x => x.remove());
      c.querySelectorAll("select").forEach((x, i) => { const s = td.querySelectorAll("select")[i]; x.replaceWith(s.selectedOptions[0] ? s.selectedOptions[0].text : ""); });
      const t = c.textContent.replace(/\s+/g, " ").trim();
      return t === "—" ? "" : t;
    };
    const valueOf = td => { const t = textOf(td), m = /^(\d{2}\.\d{2}\.\d{4}) \d{2}:\d{2}$/.exec(t); return m ? m[1] : t.length > 120 ? t.slice(0, 120) + "…" : t; };
    const flt = {}, SIZES = [15, 25, 50, 75, 100];
    let size = 25, page = 1;
    const bar = el("div", "filter-bar no-print"), pick = el("button", "btn btn-sm col-pick", "Sütun filtresi"), chips = el("span", "chips");
    pick.type = "button"; bar.append(pick, chips); wrap.before(bar);
    const pager = el("div", "pager"); wrap.after(pager);
    const pass = (r, skip) => Object.entries(flt).every(([i, f]) => +i === skip || (f.chosen.size ? f.chosen.has(valueOf(r.cells[i])) : fold(textOf(r.cells[i])).includes(fold(f.text))));
    const draw = () => {
      const hit = rows.filter(r => pass(r)), pages = Math.max(1, Math.ceil(hit.length / size));
      page = Math.min(Math.max(1, page), pages);
      const vis = new Set(hit.slice((page - 1) * size, page * size)), hits = new Set(hit);
      rows.forEach(r => { r.classList.toggle("f-off", !hits.has(r)); r.classList.toggle("p-off", hits.has(r) && !vis.has(r)); });
      chips.textContent = "";
      buttons.forEach(b => {
        const f = flt[b.dataset.col];
        b.classList.toggle("on", !!f);
        if (!f) return;
        const c = el("button", "chip"), vals = [...f.chosen].map(v => v || "(Boş)");
        c.type = "button"; c.title = "Bu filtreyi kaldır";
        c.append(el("b", "", b.dataset.label + ": "), vals.length ? vals.slice(0, 3).join(", ") + (vals.length > 3 ? ` ve ${vals.length - 3} değer daha` : "") : `“${f.text}” geçen`, " ✕");
        c.addEventListener("click", () => { delete flt[b.dataset.col]; draw(); });
        chips.append(c);
      });
      pager.textContent = "";
      const on = Object.keys(flt).length > 0;
      if (rows.length <= SIZES[0] && !on) return;
      pager.append(el("span", "muted", `Sayfa aralığı ${hit.length ? (page - 1) * size + 1 : 0} - ${Math.min(hit.length, page * size)} · Toplam ${hit.length} kayıt`));
      const nav = el("span", "pages"), go = (t, p) => { const b = el("button", "btn btn-sm" + (p === page ? " btn-primary" : ""), t); b.type = "button"; b.addEventListener("click", () => { page = p; draw(); }); nav.append(b); };
      if (pages > 1) {
        if (page > 1) go("‹", page - 1);
        let last = 0;
        for (let p = 1; p <= pages; p++) if (p === 1 || p === pages || Math.abs(p - page) <= 2) { if (p - last > 1) nav.append(el("span", "muted", "…")); go(p, p); last = p; }
        if (page < pages) go("›", page + 1);
        const jl = el("label", "", "Bu sayfaya git: "), j = el("input"); j.type = "number"; j.min = 1; j.max = pages;
        const jump = () => { if (j.value) { page = +j.value; draw(); } };
        j.addEventListener("change", jump); j.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); jump(); } });
        jl.append(j); nav.append(jl);
      }
      const sl = el("label", "", "Sayfada "), s = el("select");
      SIZES.forEach(n => s.add(new Option(n, n, false, n === size)));
      s.addEventListener("change", () => { size = +s.value; page = 1; draw(); });
      sl.append(s, " satır"); nav.append(sl); pager.append(nav);
    };
    const buttons = [];
    ths.forEach((th, i) => {
      const label = th.textContent.trim();
      if (!label || th.classList.contains("no-print")) return;
      const b = el("button", "col-f"); b.type = "button"; b.dataset.col = i; b.dataset.label = label; b.setAttribute("aria-label", label + " sütununu filtrele");
      b.addEventListener("click", () => openFilter(b, label, flt[i] || { text: "", chosen: new Set() }, async () => {
        const n = new Map();
        rows.filter(r => pass(r, i)).forEach(r => { const v = valueOf(r.cells[i]); n.set(v, (n.get(v) || 0) + 1); });
        return { values: [...n].sort((x, y) => x[0].localeCompare(y[0], "tr", { numeric: true })) };
      }, f => { if (f.text || f.chosen.size) flt[i] = f; else delete flt[i]; page = 1; draw(); }));
      th.append(b); buttons.push(b);
    });
    pick.addEventListener("click", () => pickColumn(pick, buttons));
    draw();
  });
})();

// İş emrinde hızlı çekim: telefonun kamerası açılır, çekilen fotoğraf veya video sayfadan ayrılmadan işe eklenir
document.querySelectorAll("[data-quick]").forEach(box => {
  const status = box.querySelector(".upload-status"), note = box.querySelector("input[type=text]");
  const say = (cls, text) => { status.className = "upload-status " + cls; status.textContent = text; };
  const head = { "X-CSRF-Token": document.body.dataset.csrf || "", Accept: "application/json" };
  let uploading = false;
  window.addEventListener("beforeunload", e => { if (uploading) e.preventDefault(); });
  box.querySelectorAll("input[type=file]").forEach(inp => inp.addEventListener("change", () => {
    const file = inp.files && inp.files[0];
    if (!file || uploading) return;
    const fd = new FormData(), xhr = new XMLHttpRequest();
    fd.append("dosya", file); fd.append("amac", box.dataset.purpose);
    const done = (cls, text) => { uploading = false; box.classList.remove("busy"); inp.value = ""; say(cls, text); };
    const fail = text => done("err", "✖ Eklenemedi: " + (text || "bağlantı hatası, tekrar deneyin."));
    uploading = true; box.classList.add("busy"); say("", "Yükleniyor... %0");
    xhr.open("POST", "/api/dosya");
    Object.entries(head).forEach(([k, v]) => xhr.setRequestHeader(k, v));
    xhr.upload.onprogress = ev => { if (ev.lengthComputable) say("", "Yükleniyor... %" + Math.round(ev.loaded * 100 / ev.total) + ". Sayfayı kapatmayın."); };
    xhr.onerror = () => fail();
    xhr.onload = async () => {
      let up = {};
      try { up = JSON.parse(xhr.responseText); } catch (e) {}
      if (xhr.status !== 200 || !up.id) return fail(up.hata);
      const body = new FormData();
      body.append("hemen", "1"); body.append("servis_dosya", up.id); body.append("dosya_aciklama", note.value);
      try {
        const r = await fetch(box.dataset.quick, { method: "POST", body, headers: head });
        const j = await r.json();
        if (!r.ok || !j.eklenen) return fail(j.hata);
      } catch (e) { return fail(); }
      note.value = "";
      done("ok", "✔ " + (file.type.startsWith("video/") ? "Video" : "Fotoğraf") + " işe eklendi. Dosya sekmesinde görünür.");
      if (box.hasAttribute("data-reload")) location.reload();
    };
    xhr.send(fd);
  }));
});
