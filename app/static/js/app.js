/* Shared front-end helpers: barcode scanning, money formatting, due-back alerts. */
(function () {
  "use strict";

  const body = document.body;
  const CURRENCY = body.dataset.currency || "";
  const CSRF = document.querySelector('meta[name="csrf-token"]')?.content;

  window.Shop = window.Shop || {};

  Shop.money = function (value) {
    const n = Number(value || 0);
    const sign = n < 0 ? "-" : "";
    return sign + CURRENCY + Math.abs(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };

  Shop.escape = function (s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  };

  Shop.lookup = async function (serial) {
    const res = await fetch("/api/laptops/lookup?serial=" + encodeURIComponent(serial), { headers: { Accept: "application/json" } });
    return res.json();
  };

  Shop.beep = function (ok) {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const o = ctx.createOscillator();
      o.frequency.value = ok ? 880 : 220;
      o.connect(ctx.destination);
      o.start();
      o.stop(ctx.currentTime + (ok ? 0.08 : 0.3));
    } catch (e) { /* sound is optional */ }
  };

  /**
   * Make an <input> act as a scan box. USB/Bluetooth barcode scanners type the
   * serial and press Enter, so Enter runs `onScan(value)` instead of submitting the form.
   */
  Shop.scanInput = function (input, onScan) {
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        const v = input.value.trim();
        if (v) onScan(v);
        input.value = "";
      }
    });
    input.addEventListener("scanned", (e) => onScan(e.detail));
  };

  // ------------------------------------------------------------ camera scanning
  let qr = null;
  let scanTarget = null;
  const modalEl = document.getElementById("cameraModal");

  function stopCamera() {
    if (qr) {
      qr.stop().catch(() => {}).finally(() => { qr.clear(); qr = null; });
    }
  }

  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-camera-scan]");
    if (!btn || !modalEl) return;
    scanTarget = document.querySelector(btn.dataset.cameraScan);
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    modal.show();
  });

  if (modalEl) {
    modalEl.addEventListener("shown.bs.modal", () => {
      const msg = document.getElementById("cameraMsg");
      msg.textContent = "Point the camera at the serial-number barcode.";
      if (typeof Html5Qrcode === "undefined") { msg.textContent = "Camera scanner failed to load."; return; }
      const F = Html5QrcodeSupportedFormats;
      qr = new Html5Qrcode("cameraReader", {
        formatsToSupport: [F.CODE_128, F.CODE_39, F.CODE_93, F.EAN_13, F.EAN_8, F.UPC_A, F.UPC_E, F.ITF, F.CODABAR, F.QR_CODE, F.DATA_MATRIX],
        useBarCodeDetectorIfSupported: true,
      });
      qr.start({ facingMode: "environment" }, { fps: 10, qrbox: { width: 300, height: 120 } }, (text) => {
        Shop.beep(true);
        bootstrap.Modal.getInstance(modalEl).hide();
        if (scanTarget) {
          if (scanTarget.dataset.scanMode === "fill") {
            scanTarget.value = text;
            scanTarget.dispatchEvent(new Event("change"));
          } else {
            scanTarget.dispatchEvent(new CustomEvent("scanned", { detail: text }));
          }
        }
      }).catch((err) => {
        msg.textContent = "Could not open the camera: " + err + ". The page must be opened over https (or on localhost) and camera permission allowed.";
      });
    });
    modalEl.addEventListener("hidden.bs.modal", stopCamera);
  }

  // ------------------------------------------------------------ global scan box in the navbar
  const navScan = document.getElementById("navScan");
  if (navScan) {
    Shop.scanInput(navScan, async (serial) => {
      const data = await Shop.lookup(serial);
      if (data.found) window.location = data.laptop.url;
      else if (confirm(data.message + "\n\nAdd it to stock now?")) window.location = data.add_url;
    });
  }

  // ------------------------------------------------------------ due-back alerts
  Shop.toast = function (html, variant) {
    const wrap = document.getElementById("toastArea");
    if (!wrap) return;
    const el = document.createElement("div");
    el.className = `toast align-items-center text-bg-${variant || "dark"} border-0`;
    el.setAttribute("role", "alert");
    el.innerHTML = `<div class="d-flex"><div class="toast-body">${html}</div>
      <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button></div>`;
    wrap.appendChild(el);
    new bootstrap.Toast(el, { autohide: false }).show();
  };

  async function pollAlerts() {
    if (!body.dataset.loggedIn) return;
    let data;
    try {
      const res = await fetch("/api/alerts", { headers: { Accept: "application/json" } });
      if (!res.ok) return;
      data = await res.json();
    } catch (e) { return; }

    const badge = document.getElementById("alertBadge");
    const n = data.overdue.length + data.due_soon.length;
    if (badge) {
      badge.textContent = n;
      badge.classList.toggle("d-none", n === 0);
      badge.classList.toggle("text-bg-danger", data.overdue.length > 0);
      badge.classList.toggle("text-bg-warning", data.overdue.length === 0);
    }

    // Notify once per checkout per state, per browser session.
    const seen = JSON.parse(sessionStorage.getItem("alertsSeen") || "{}");
    const fresh = [];
    data.overdue.forEach((a) => { if (seen[a.id] !== "overdue") { seen[a.id] = "overdue"; fresh.push(["OVERDUE", a, "danger"]); } });
    data.due_soon.forEach((a) => { if (!seen[a.id]) { seen[a.id] = "soon"; fresh.push(["Due soon", a, "warning"]); } });
    sessionStorage.setItem("alertsSeen", JSON.stringify(seen));

    fresh.slice(0, 5).forEach(([label, a, variant]) => {
      const text = `${label}: ${a.laptop} (S/N ${a.serial}) with ${a.reseller}, due ${a.due_at}`;
      Shop.toast(`<a class="text-reset" href="${data.url}">${Shop.escape(text)}</a>`, variant);
      if ("Notification" in window && Notification.permission === "granted") {
        new Notification("Laptop " + label.toLowerCase(), { body: text, tag: "co-" + a.id });
      }
    });
    if (fresh.length > 5) Shop.toast(`${fresh.length - 5} more alerts — <a class="text-reset" href="${data.url}">see all</a>`, "secondary");
  }

  const enableBtn = document.getElementById("enableNotifications");
  if (enableBtn && "Notification" in window && Notification.permission === "default") {
    enableBtn.classList.remove("d-none");
    enableBtn.addEventListener("click", () => Notification.requestPermission().then(() => enableBtn.classList.add("d-none")));
  }

  if (body.dataset.loggedIn) {
    pollAlerts();
    setInterval(pollAlerts, 60 * 1000);
  }

  // Confirm dangerous actions: <form data-confirm="Are you sure?">
  document.addEventListener("submit", (e) => {
    const msg = e.target.dataset.confirm;
    if (msg && !confirm(msg)) e.preventDefault();
  });

  Shop.csrf = CSRF;
})();
