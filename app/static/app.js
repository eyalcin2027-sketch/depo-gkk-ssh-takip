// Ortak arayüz davranışları. Uygulama JavaScript olmadan da temel işlevlerini korur;
// tüm kurallar ayrıca sunucu tarafında kontrol edilir.
(function () {
  const csrf = document.body.dataset.csrf || "";

  // Mobil menü
  document.querySelectorAll("[data-menu-toggle]").forEach(el =>
    el.addEventListener("click", () => document.body.classList.toggle("menu-open")));

  // Çift tıklama ile ikinci gönderimi engelle
  document.querySelectorAll("form").forEach(f => {
    f.addEventListener("submit", e => {
      if (f.dataset.sending === "1") { e.preventDefault(); return; }
      f.dataset.sending = "1";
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
    let busy = 0, lastErr = "";
    const update = () => {
      const n = list.querySelectorAll("input[type=hidden]").length;
      let t = n + " fotoğraf yüklendi";
      if (min) t += n >= min ? " ✔" : " – en az " + min + " gerekli (" + (min - n) + " eksik)";
      if (busy) t += " · " + busy + " yükleniyor...";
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
    const send = file => new Promise(resolve => {
      const fd = new FormData();
      fd.append("dosya", file);
      fd.append("amac", box.dataset.purpose);
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/dosya");
      xhr.setRequestHeader("X-CSRF-Token", csrf);
      xhr.setRequestHeader("Accept", "application/json");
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

// ---- Yazdırma ve Excel'e aktarma (tüm sayfalar)
(function () {
  const stamp = () => {
    const t = new Date().toLocaleString("tr-TR");
    document.querySelectorAll("[data-print-time]").forEach(el => { el.textContent = t; });
  };
  window.addEventListener("beforeprint", stamp);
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
      const rows = Array.from(tbl.querySelectorAll("tbody tr")).filter(tr => !tr.classList.contains("empty"))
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
