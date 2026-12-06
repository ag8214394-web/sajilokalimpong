/* Sajilo customer features: history filters, booking details, reorder, profile, favorites,
   provider business-contact sharing. Loaded before app.js; app.js calls window.SajiloCustomer(core)
   with its shared helpers and receives the functions below. */
window.SajiloCustomer = function (core) {
  const I = window.SajiloI18n, T = I.T, TM = I.TM, orig = I.orig;
  const { S, WA, $, app, esc, inr, fmt, catIco, api, toast, icons_, show, go, ensureRef, errBox, shrinkImg, waLink, reviewView, refreshDashboard } = core;
  const MAX_PHOTO = 1024 * 1024, MAX_SOURCE = 15 * 1024 * 1024;
  const CURRENT = ["Pending Quote", "Pending", "Approved", "Accepted"], PAST = ["Completed", "Cancelled"];
  const STATUSES = CURRENT.concat(PAST);
  const hist = { view: "all", status: "", q: "" };
  let histUid = null;
  // Filters are per account: read from the URL the first time a given account renders history.
  function histInit() {
    if (!S.user || histUid === S.user.id) return;
    histUid = S.user.id; hist.view = "all"; hist.status = ""; hist.q = "";
    const p = new URLSearchParams(location.search);
    if (["current", "past"].includes(p.get("view"))) hist.view = p.get("view");
    if (STATUSES.includes(p.get("status"))) hist.status = p.get("status");
  }
  let favBusy = false, epoch = 0, activeXhr = null;

  /* ---------- account / navigation guards ---------- */
  // A token captures who is signed in, which page is open and the reset epoch.
  // Any async result is dropped when one of those changed while it was in flight.
  const token = () => ({ epoch, uid: S.user ? S.user.id : null, role: S.user ? S.user.role : null, path: location.pathname });
  const alive = (t) => t.epoch === epoch && !!S.user && S.user.id === t.uid && S.user.role === t.role && location.pathname === t.path;
  const SJ = core.schedule;
  function closeDialog() { if (SJ) SJ.stopViewer("dlg"); const d = document.getElementById("bkDialog"); if (d) { if (d.open) d.close(); d.remove(); } }
  function leave() {
    closeDialog();
    if (activeXhr) { try { activeXhr.abort(); } catch {} activeXhr = null; }
    if (SJ) SJ.leave();
  }
  function reset() {
    epoch++;
    S.fav = null; S.favUser = null;
    hist.view = "all"; hist.status = ""; hist.q = ""; histUid = null;
    favBusy = false;
    leave();
    if (SJ) SJ.reset();
  }

  /* ---------- favorites state ---------- */
  async function loadFav(force) {
    if (!S.user || S.user.role !== "customer") { S.fav = null; S.favUser = null; return; }
    if (S.fav && !force && S.favUser === S.user.id) return;
    const t = token();
    const data = await api("/customer/favorites");
    if (t.epoch !== epoch || !S.user || S.user.id !== t.uid) throw new Error(T("Your account changed. Reload the page."));
    S.fav = data; S.favUser = S.user.id;
  }
  const svcSaved = (id) => !!(S.fav && S.fav.services.some((c) => c.id === id));
  const provFav = (id) => S.fav && S.fav.providers.find((p) => p.available && p.provider && p.provider.id === id);
  const heart = (on) => `<i data-lucide="${on ? "bookmark-check" : "bookmark-plus"}" aria-hidden="true"></i>`;
  const favLabel = (on, name, kind) => kind === "services" ? T(on ? "Remove {name} from saved services" : "Save {name} to saved services", { name }) : T(on ? "Remove {name} from saved providers" : "Save {name} to saved providers", { name });
  function saveSvcBtn(c) {
    if (!S.user || S.user.role !== "customer") return "";
    const on = svcSaved(c.id);
    return `<button type="button" class="save-btn ${on ? "on" : ""}" data-fav-svc="${c.id}" data-fav-name="${esc(c.name)}" aria-pressed="${on}" aria-label="${esc(favLabel(on, c.name, "services"))}">${heart(on)}<span>${on ? T("Saved") : T("Save")}</span></button>`;
  }
  function saveProvBtn(x) {
    if (!S.user || S.user.role !== "customer") return "";
    const f = provFav(x.id), on = !!f;
    return `<button type="button" class="save-btn ${on ? "on" : ""}" data-fav-prov="${x.id}" ${on ? `data-fav-id="${f.favorite_id}"` : ""} data-fav-name="${esc(x.name)}" aria-pressed="${on}" aria-label="${esc(favLabel(on, x.name, "providers"))}">${heart(on)}<span>${on ? T("Saved") : T("Save")}</span></button>`;
  }
  function syncSaveButtons() {
    document.querySelectorAll("[data-fav-svc]").forEach((b) => {
      const on = svcSaved(Number(b.dataset.favSvc));
      b.classList.toggle("on", on); b.setAttribute("aria-pressed", on);
      b.setAttribute("aria-label", favLabel(on, b.dataset.favName || "", "services"));
      b.innerHTML = heart(on) + `<span>${on ? T("Saved") : T("Save")}</span>`;
    });
    document.querySelectorAll("[data-fav-prov]").forEach((b) => {
      const f = provFav(Number(b.dataset.favProv)), on = !!f;
      if (on) b.dataset.favId = f.favorite_id; else delete b.dataset.favId;
      b.classList.toggle("on", on); b.setAttribute("aria-pressed", on);
      b.setAttribute("aria-label", favLabel(on, b.dataset.favName || "", "providers"));
      b.innerHTML = heart(on) + `<span>${on ? T("Saved") : T("Save")}</span>`;
    });
    icons_();
  }
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-fav-svc],[data-fav-prov]");
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    if (favBusy) return;
    favBusy = true; b.disabled = true;
    const t = token();
    try {
      if (b.dataset.favSvc) {
        const id = b.dataset.favSvc, on = b.getAttribute("aria-pressed") === "true";
        S.fav = await api("/customer/favorites/services/" + id, { method: on ? "DELETE" : "PUT" });
        toast(on ? T("Removed from saved services.") : T("Service saved."));
      } else {
        const on = b.getAttribute("aria-pressed") === "true";
        S.fav = on ? await api("/customer/favorites/providers/" + b.dataset.favId, { method: "DELETE" })
          : await api("/customer/favorites/providers/" + b.dataset.favProv, { method: "PUT" });
        toast(on ? T("Removed from saved providers.") : T("Provider saved."));
      }
      if (!alive(t)) { S.fav = null; return; }
      S.favUser = S.user.id;
      if (location.pathname === "/favorites") renderFavorites();
      else syncSaveButtons();
    } catch (er) { if (alive(t)) toast(er.message); } finally { if (t.epoch === epoch) favBusy = false; if (b.isConnected) b.disabled = false; }
  });

  function frequentStrip() {
    const fr = (S.fav && S.fav.frequent_services) || [];
    if (!fr.length) return "";
    return `<section class="freq" aria-labelledby="freq-h"><h2 id="freq-h">${T("Book again")}</h2><p class="muted">${T("Services you use most. Request a booking and review the final price before payment.")}</p><div class="chips">${fr.map((c) => `<a class="chip" href="/book?category_id=${c.id}" data-link><span class="chip-ico">${catIco(c)}</span>${orig(esc(c.name))}<small>${Number(c.booking_count)} ${T("{n} bookings", { n: Number(c.booking_count) })}</small></a>`).join("")}<a class="chip ghost" href="/favorites" data-link><span class="chip-ico"><i data-lucide="bookmark"></i></span>${T("All saved")}</a></div></section>`;
  }

  /* ---------- history filters ---------- */
  function histFilters(list) {
    histInit();
    const n = (f) => list.filter(f).length;
    const tab = (v, t, c) => `<button type="button" role="tab" data-hview="${v}" aria-selected="${hist.view === v}">${t} <span class="count">${c}</span></button>`;
    return `<div class="hist-filters"><div class="tabs" role="tablist" aria-label="${T("Booking history")}">${tab("all", "All", list.length)}${tab("current", "Current", n((b) => CURRENT.includes(b.status)))}${tab("past", "Past", n((b) => PAST.includes(b.status)))}</div>
    <div class="ofilter"><div><label for="hq">${T("Search bookings")}</label><input id="hq" type="search" value="${esc(hist.q)}" placeholder="${T("Reference, service, provider or address")}"></div><div><label for="hs">${T("Status")}</label><select id="hs"><option value="">${T("Any status")}</option>${STATUSES.map((s) => `<option value="${s}" ${hist.status === s ? "selected" : ""}>${esc(T(s))}</option>`).join("")}</select></div></div><p class="muted" id="hcount" role="status"></p></div>`;
  }
  function applyHist() {
    let shown = 0;
    app.querySelectorAll("[data-hist]").forEach((el) => {
      const st = el.dataset.hist;
      const ok = (hist.view === "all" || (hist.view === "current" ? CURRENT : PAST).includes(st)) && (!hist.status || hist.status === st) && (!hist.q || el.dataset.text.includes(hist.q.toLowerCase()));
      el.hidden = !ok; if (ok) shown++;
    });
    const none = $("#histNone"); if (none) none.hidden = shown > 0;
    const c = $("#hcount"); if (c) c.textContent = shown + " booking" + (shown === 1 ? "" : "s") + " shown";
    app.querySelectorAll("[data-hview]").forEach((b) => b.setAttribute("aria-selected", b.dataset.hview === hist.view));
    const p = new URLSearchParams(location.search);
    hist.view === "all" ? p.delete("view") : p.set("view", hist.view);
    hist.status ? p.set("status", hist.status) : p.delete("status");
    history.replaceState(history.state, "", location.pathname + (p.toString() ? "?" + p : ""));
  }
  function bindHist() {
    app.querySelectorAll("[data-hview]").forEach((b) => b.onclick = () => { hist.view = b.dataset.hview; applyHist(); });
    const q = $("#hq"), s = $("#hs");
    if (q) q.oninput = () => { hist.q = q.value.trim(); applyHist(); };
    if (s) s.onchange = () => { hist.status = s.value; applyHist(); };
    const r = $("#histReset"); if (r) r.onclick = () => { hist.view = "all"; hist.status = ""; hist.q = ""; if (q) q.value = ""; if (s) s.value = ""; applyHist(); };
    app.querySelectorAll("[data-detail]").forEach((b) => b.onclick = () => openDetail(b.dataset.detail));
    app.querySelectorAll("[data-reschedule]").forEach((b) => b.onclick = () => openReschedule(b.dataset.reschedule, b.dataset.date));
    applyHist();
  }
  const canReschedule = (b) => ["Pending Quote", "Pending", "Approved"].includes(b.status) && new Date(b.scheduled_at).getTime() > Date.now();
  const dayInKolkata = (v) => {
    const parts = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date(v));
    const part = (type) => parts.find((item) => item.type === type)?.value || "";
    return `${part("year")}-${part("month")}-${part("day")}`;
  };
  const histActions = (b) => `<div class="actions">${canReschedule(b) ? `<button type="button" class="btn sm" data-reschedule="${b.id}" data-date="${dayInKolkata(b.scheduled_at)}"><i data-lucide="calendar-clock"></i> ${T("Reschedule")}</button>` : ""}<button type="button" class="btn alt sm" data-detail="${b.id}"><i data-lucide="file-text"></i> ${T("Full details")}</button><a class="btn alt sm" href="/book?reorder_id=${b.id}" data-link><i data-lucide="repeat"></i> ${T("Book again")}</a></div>`;

  async function openReschedule(id, initialDate) {
    const old = document.getElementById("rescheduleDialog"); if (old) old.remove();
    const dl = document.createElement("dialog"); dl.id = "rescheduleDialog"; dl.className = "detail-dlg";
    dl.setAttribute("aria-labelledby", "reschedule-title");
    dl.innerHTML = `<h2 id="reschedule-title">${T("Reschedule appointment")}</h2><p class="muted">${T("Choose a real available slot in Kalimpong time. The old time stays booked until your new request succeeds.")}</p>
      <div class="field"><label for="reschedule-date">${T("New date")}</label><input id="reschedule-date" type="date" required></div><div id="reschedule-slots" aria-live="polite"><div class="skel"></div></div>
      <p class="note">${T("After a successful change, your request returns to Sajilo review. The reference, quote and payment status stay unchanged.")}</p>
      <div class="actions"><button class="btn" id="reschedule-confirm" type="button" disabled>${T("Confirm new time")}</button><button class="btn alt" type="button" data-reschedule-close>${T("Cancel")}</button></div>`;
    document.body.appendChild(dl); dl.showModal();
    const dateInput = $("#reschedule-date", dl), slotsBox = $("#reschedule-slots", dl), confirmButton = $("#reschedule-confirm", dl);
    const today = dayInKolkata(new Date());
    dateInput.min = today;
    dateInput.max = dayInKolkata(Date.now() + 365 * 24 * 60 * 60 * 1000);
    dateInput.value = initialDate && initialDate >= today ? initialDate : today;
    let selected = null, loading = false;
    const loadSlots = async () => {
      selected = null; confirmButton.disabled = true; slotsBox.innerHTML = `<div class="skel"></div>`;
      if (!dateInput.value) { slotsBox.textContent = T("Choose a date to view available times."); return; }
      loading = true;
      try {
        const data = await api(`/customer/bookings/${encodeURIComponent(id)}/reschedule-slots?date=${encodeURIComponent(dateInput.value)}`);
        const options = (data.slots || []).filter((slot) => slot.available && String(slot.id) !== String(data.current_slot_id));
        if (!options.length) {
          const why = (data.slots || []).map((slot) => slot.reason).find(Boolean);
          slotsBox.innerHTML = `<p class="muted">${T("No available appointment times for this date.")}${why ? ` ${esc(why)}` : ""}</p>`;
          return;
        }
        slotsBox.innerHTML = `<div class="slot-list">${options.map((slot) => `<label class="slot-option"><input type="radio" name="reschedule-slot" value="${esc(slot.id)}"><span><strong>${esc(fmt(slot.start_at))}</strong>${slot.provider_name ? `<small>${T("Provider")}: ${orig(esc(slot.provider_name))}</small>` : `<small>${T("Subject to provider assignment and review")}</small>`}</span></label>`).join("")}</div>`;
        slotsBox.querySelectorAll('input[name="reschedule-slot"]').forEach((radio) => radio.onchange = () => { selected = Number(radio.value); confirmButton.disabled = false; });
      } catch (error) { slotsBox.innerHTML = errBox(error.message); }
      finally { loading = false; }
    };
    dateInput.onchange = loadSlots;
    dl.addEventListener("click", (event) => {
      if (event.target === dl || event.target.closest("[data-reschedule-close]")) dl.close();
    });
    dl.addEventListener("close", () => dl.remove());
    await loadSlots();
    confirmButton.onclick = async () => {
      if (!selected || loading) return;
      confirmButton.disabled = true;
      try {
        const result = await api(`/customer/bookings/${encodeURIComponent(id)}/reschedule`, { method: "POST", body: { slot_id: selected } });
        dl.close(); toast(TM(result.message)); await refreshDashboard();
      } catch (error) { toast(error.message); confirmButton.disabled = !selected; }
    };
    icons_();
  }

  /* ---------- booking details ---------- */
  const digits = (v) => String(v || "").replace(/\D/g, "");
  function contactBlock(d) {
    const bp = d.provider_available && d.provider_business_phone ? digits(d.provider_business_phone) : "";
    if (bp) {
      const intl = bp.length === 10 ? "91" + bp : bp;
      return `<div class="contact-row"><p class="muted" style="margin:0 0 6px">${orig(esc(d.provider_name))} ${T("chose to share this business number with customers.")}</p><div class="actions"><a class="btn sm" href="tel:+${intl}"><i data-lucide="phone"></i> ${T("Call")} ${esc(bp)}</a><a class="btn alt sm" href="https://wa.me/${intl}?text=${encodeURIComponent("Hello, this is about Sajilo booking " + d.reference + ".")}" target="_blank" rel="noopener noreferrer"><i data-lucide="message-circle"></i> ${T("WhatsApp provider")}</a></div></div>`;
    }
    return `<div class="contact-row"><p class="muted" style="margin:0 0 6px">${d.provider_name ? T("This provider has not shared a business number.") + " " : ""}${T("Sajilo support can pass on your message.")}</p><a class="btn alt sm" href="${waLink("Hello Sajilo, I need help with booking " + d.reference + ".")}" target="_blank" rel="noopener noreferrer"><i data-lucide="message-circle"></i> WhatsApp Sajilo about ${esc(d.reference)}</a></div>`;
  }
  const row = (k, v) => v ? `<div><dt>${k}</dt><dd>${v}</dd></div>` : "";
  function detailHtml(d) {
    const pay = d.payment_status ? esc(d.payment_status) + (d.payment_method ? " &middot; " + esc(d.payment_method) : "") + (d.payment_id || d.razorpay_payment_id ? `<br><span class="ref">${esc(d.payment_id || d.razorpay_payment_id)}</span>` : "") : T("Not paid");
    const quotePayment = d.payment_link_status === "created" && d.payment_link_url && d.payment_status !== "Paid"
      ? `<a class="btn gold sm" href="${esc(d.payment_link_url)}" target="_blank" rel="noopener noreferrer"><i data-lucide="wallet"></i> ${T("Pay {price} securely", { price: inr(d.price) })}</a>`
      : d.payment_link_status === "paid_conflict"
        ? `<div class="note warn-line">${T("Razorpay received a payment that needs Sajilo review. Do not pay again.")}</div>`
        : ["cancelled", "expired"].includes(d.payment_link_status) && d.payment_status !== "Paid"
          ? `<div class="note">${T("This payment link is no longer active. Contact Sajilo for help.")}</div>`
          : "";
    const code = d.completion_code && CURRENT.includes(d.status) ? `<div class="note">${T("Completion code:")} <strong style="font-size:1.3rem;letter-spacing:.2em">${esc(d.completion_code)}</strong><br><small>${T("Share only after the work is finished.")}</small></div>` : "";
    const reschedulable = canReschedule(d);
    const rescheduleInfo = reschedulable ? "" : d.status === "Accepted" ? `<div class="note">${T("Your provider has accepted or started this job. Contact them or Sajilo to coordinate a time change; self-rescheduling is locked to protect the active dispatch.")}</div>` : ["Completed", "Cancelled"].includes(d.status) ? `<div class="note">${T("This booking has ended, so its appointment cannot be changed. Use Book again to create a new request.")}</div>` : new Date(d.scheduled_at).getTime() <= Date.now() ? `<div class="note">${T("This appointment time has passed, so it cannot be rescheduled.")}</div>` : "";
    return `<div class="bk-top"><div><span class="ref">${esc(d.reference)}</span><h2 id="dlg-h" style="font-size:1.6rem;margin:4px 0 0">${orig(esc(d.category_name))}</h2></div><span class="badge s-${esc(d.status)}">${esc(T(d.status))}</span></div>
    <dl class="dl">${row(T("Requested"), d.created_at ? esc(fmt(d.created_at)) : "")}${row(T("Scheduled for"), esc(fmt(d.scheduled_at)))}${row(T("Address"), orig(esc(d.address) + ", " + esc(d.city)))}${row(T("Map pin"), d.latitude != null ? `<a href="https://www.google.com/maps/search/?api=1&query=${Number(d.latitude)},${Number(d.longitude)}" target="_blank" rel="noopener">${Number(d.latitude).toFixed(5)}, ${Number(d.longitude).toFixed(5)}</a>` : "")}${row(T("Contact phone"), esc(d.phone))}${row(T("Notes"), orig(esc(d.notes)))}${row(d.price_set ? T("Final price") : T("Final price after review"), d.price != null ? inr(d.price) : T("Quote pending"))}${row(T("Payment"), pay)}</dl>${quotePayment}<dl class="dl" style="border:0;margin-top:0;padding-top:0">${row(T("Provider"), d.provider_name ? orig(esc(d.provider_name)) + (d.provider_available ? "" : ` <span class="badge s-Cancelled">${T("No longer available")}</span>`) : T("Awaiting provider match"))}</dl>
     ${d.status === "Accepted" ? `<section class="trk-view" id="dlTrack" aria-live="polite" aria-label="${T("Provider live location")}"><div class="skel" style="height:60px"></div></section>` : ""}${code}${rescheduleInfo}${reviewView(d)}${contactBlock(d)}
     <div class="actions" style="margin-top:14px">${reschedulable ? `<button class="btn" type="button" data-detail-reschedule="${d.id}" data-date="${dayInKolkata(d.scheduled_at)}"><i data-lucide="calendar-clock"></i> ${T("Reschedule")}</button>` : ""}<a class="btn sm" href="/book?reorder_id=${d.id}" data-link data-close><i data-lucide="repeat"></i> ${T("Book again")}</a><button class="btn alt sm" type="button" data-close>${T("Close")}</button></div>`;
  }
  async function openDetail(id) {
    const old = document.getElementById("bkDialog"); if (old) old.remove();
    const dl = document.createElement("dialog"); dl.id = "bkDialog"; dl.className = "detail-dlg"; dl.setAttribute("aria-labelledby", "dlg-h");
    dl.innerHTML = `<div class="skel"></div>`;
    document.body.appendChild(dl); dl.showModal();
    const p = new URLSearchParams(location.search); p.set("booking_id", id);
    history.replaceState(history.state, "", location.pathname + "?" + p);
    const close = () => { if (dl.open) dl.close(); };
    dl.addEventListener("close", () => { if (SJ) SJ.stopViewer("dlg"); dl.remove(); const q = new URLSearchParams(location.search); q.delete("booking_id"); if (location.pathname === "/dashboard") history.replaceState(history.state, "", location.pathname + (q.toString() ? "?" + q : "")); });
     dl.addEventListener("click", (e) => {
       const reschedule = e.target.closest("[data-detail-reschedule]");
       if (reschedule) { const bid = reschedule.dataset.detailReschedule, day = reschedule.dataset.date; close(); openReschedule(bid, day); return; }
       if (e.target === dl || e.target.closest("[data-close]")) close();
     });
    const t = token();
    const load = async () => {
      try { const d = await api("/customer/bookings/" + encodeURIComponent(id)); if (!alive(t) || !dl.isConnected) return; dl.innerHTML = detailHtml(d); if (SJ) { if (d.status === "Accepted") SJ.watchTracking($("#dlTrack", dl), d.id, "dlg"); else SJ.stopViewer("dlg"); } }
      catch (er) { if (!alive(t) || !dl.isConnected) return; dl.innerHTML = `<h2 id="dlg-h" style="font-size:1.4rem">${T("Booking details")}</h2>${errBox(er.message)}<div class="actions"><button class="btn sm" type="button" id="dlRetry">${T("Try again")}</button><button class="btn alt sm" type="button" data-close>${T("Close")}</button></div>`; $("#dlRetry", dl).onclick = load; }
      icons_();
    };
    load();
  }

  /* ---------- reorder note ---------- */
  function reorderNote(ro) {
    return `<div class="note reorder-note" role="status"><strong>${T("Booking again.")}</strong> ${esc(TM(ro.message))} ${T("No payment is due now. Sajilo will review the request and share the final price.")} ${T("Nothing is sent until you press Request booking.")}${ro.provider_available || !ro.had_provider ? "" : `<br><span class="warn-line"><i data-lucide="triangle-alert"></i> ${T("Your previous provider is no longer available, so this request is set to No preference. Sajilo will match an owner-approved provider.")}</span>`}</div>`;
  }

  /* ---------- profile ---------- */
  const initialsOf = (n) => (n || "?").split(/\s+/).filter(Boolean).map((w) => w[0]).slice(0, 2).join("").toUpperCase() || "?";
  function photoInner(p) {
    return `<h2 id="ph-h" style="font-size:1.3rem">${T("Photo")}</h2>
        <div class="avatar-lg">${p.photo_url ? `<img src="${esc(p.photo_url)}" alt="Your profile photo" width="140" height="140">` : `<span aria-hidden="true">${esc(initialsOf(p.name))}</span>`}</div>
        <div id="phMsg" role="status"></div><div class="progress" id="phProg" hidden><span></span></div>
        <div class="actions" style="justify-content:center"><label class="btn alt sm file-btn"><i data-lucide="image-plus"></i> ${p.photo_url ? T("Replace photo") : T("Add photo")}<input type="file" id="phIn" accept="image/png,image/jpeg,image/webp" class="sr-only"></label>${p.photo_url ? `<button class="btn danger sm" type="button" id="phDel">${T("Remove")}</button>` : ""}</div>
        <p class="muted" style="font-size:.85rem;margin:10px 0 0">${T("PNG, JPEG or WebP. Resized on your device to under 1 MB.")}</p>`;
  }
  function uploadBlob(url, blob, type, onProgress) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest(); activeXhr = x;
      x.open("PUT", url); x.timeout = 60000; x.setRequestHeader("Content-Type", type);
      x.upload.onprogress = (ev) => ev.lengthComputable && onProgress(ev.loaded / ev.total);
      const done = (fn) => { if (activeXhr === x) activeXhr = null; fn(); };
      x.onload = () => done(() => x.status >= 200 && x.status < 300 ? resolve() : reject(new Error(T("Upload failed ({status}). Please try again.", { status: x.status }))));
      x.onerror = () => done(() => reject(new Error(T("Upload failed. Check your connection and try again."))));
      x.ontimeout = () => done(() => reject(new Error(T("Upload timed out. Check your connection and try again."))));
      x.onabort = () => done(() => reject(new Error(T("Upload cancelled."))));
      x.send(blob);
    });
  }
  function bindPhoto(p, t) {
    const box = $("#photoBox"); if (!box) return;
    box.innerHTML = photoInner(p); icons_();
    const msg = (m, bad) => { const el = $("#phMsg"); if (!el) return; el.innerHTML = bad ? errBox(m) : `<p class="muted">${esc(m)}</p>`; icons_(); };
    const prog = (f) => { const el = $("#phProg"); if (!el) return; el.hidden = f == null; el.firstElementChild.style.transform = `scaleX(${f || 0})`; };
    const lock = (on) => box.querySelectorAll("input,button").forEach((el) => { el.disabled = on; });
    $("#phIn").onchange = async (e) => {
      const f = e.target.files[0]; e.target.value = "";
      if (!f || core.isBusy()) return;
      if (!["image/png", "image/jpeg", "image/webp"].includes(f.type)) return msg(T("Choose a PNG, JPEG or WebP image."), true);
      if (f.size > MAX_SOURCE) return msg(T("That image is larger than 15 MB. Choose a smaller one."), true);
      core.setBusy(true); lock(true);
      let next = null;
      try {
        msg(T("Preparing photo...")); prog(0.05);
        let blob = await shrinkImg(f, 720);
        if (blob.size > MAX_PHOTO) blob = await shrinkImg(f, 480);
        if (blob.size > MAX_PHOTO) throw new Error(T("This photo is still over 1 MB after resizing. Try another one."));
        if (!alive(t)) return;
        const type = blob.type || "image/webp";
        const up = await api("/customer/profile/photo-upload", { method: "POST", body: { size: blob.size, content_type: type } });
        if (!alive(t)) return;
        msg("Uploading...");
        await uploadBlob(up.upload_url, blob, type, (r) => prog(0.1 + 0.8 * r));
        if (!alive(t)) return;
        msg("Saving..."); prog(0.95);
        next = await api("/customer/profile/photo", { method: "POST", body: { upload_id: up.upload_id } });
        if (!alive(t)) return;
        toast(T("Photo saved."));
      } catch (er) { if (alive(t)) { prog(null); msg(er.message, true); } }
      finally { core.setBusy(false); if (box.isConnected) lock(false); }
      if (next && alive(t)) bindPhoto(next, t);
    };
    const del = $("#phDel");
    if (del) del.onclick = async () => {
      if (core.isBusy() || !confirm(T("Remove your profile photo?"))) return;
      core.setBusy(true); lock(true);
      let next = null;
      try { next = await api("/customer/profile/photo", { method: "DELETE" }); if (alive(t)) toast(T("Photo removed.")); }
      catch (er) { if (alive(t)) msg(er.message, true); }
      finally { core.setBusy(false); if (box.isConnected) lock(false); }
      if (next && alive(t)) bindPhoto(next, t);
    };
  }
  async function profilePage() {
    if (!S.user || S.user.role !== "customer") return go("/login");
    const t = token();
    const p = await api("/customer/profile");
    if (!alive(t)) return;
    const today = new Date(Date.now() - new Date().getTimezoneOffset() * 6e4).toISOString().slice(0, 10);
    show(`<div class="wrap page-head"><p class="eyebrow" style="color:var(--red)">${T("Your account")}</p><h1 style="font-size:clamp(2rem,5vw,3.2rem)">${T("Profile")}</h1><p class="muted lead-sm">${T("Your photo is private: only you can see it. Sign-in mobile and email are fixed here; contact Sajilo support to change them.")}</p></div>
    <div class="wrap profile-grid">
      <section class="card photo-card" id="photoBox" aria-labelledby="ph-h"></section>
      <section class="card" aria-labelledby="pd-h"><h2 id="pd-h" style="font-size:1.3rem">${T("Details")}</h2><div id="pMsg"></div>
        <form id="pf" novalidate><div class="field"><label for="pn">${T("Full name")}</label><input id="pn" value="${esc(p.name)}" autocomplete="name" minlength="2" maxlength="100" required></div>
        <div class="field"><label for="pdob">${T("Date of birth (optional)")}</label><input id="pdob" type="date" min="1900-01-01" max="${today}" value="${esc(p.date_of_birth || "")}"><small class="muted">${T("Leave blank to keep it off your profile.")}</small></div>
        <div class="row2"><div class="field"><label for="pm">${T("Mobile (sign-in)")}</label><input id="pm" value="${esc(p.mobile || "")}" readonly aria-readonly="true"></div><div class="field"><label for="pe">${T("Email")}</label><input id="pe" value="${esc(p.email || T("Not added"))}" readonly aria-readonly="true"></div></div>
        <p class="muted" style="font-size:.88rem">${T("Need to change your mobile or email?")} <a href="${waLink("Hello Sajilo, I want to change my sign-in mobile/email.")}" target="_blank" rel="noopener noreferrer">${T("WhatsApp support")}</a>.</p>
        <button class="btn" type="submit">${T("Save details")}</button></form></section>
    </div>`);
    bindPhoto(p, t);
    $("#pf").onsubmit = async (e) => {
      e.preventDefault(); if (core.isBusy()) return;
      const name = $("#pn").value.trim(), dob = $("#pdob").value;
      if (name.length < 2) { $("#pMsg").innerHTML = errBox(T("Enter your name (at least 2 characters).")); return icons_(); }
      if (dob && (dob > today || dob < "1900-01-01")) { $("#pMsg").innerHTML = errBox(T("Enter a date of birth between 1900 and today.")); return icons_(); }
      const btn = e.submitter || $("#pf button[type=submit]"); core.setBusy(true); btn.disabled = true; $("#pMsg").innerHTML = "";
      try { const r = await api("/customer/profile", { method: "PATCH", body: { name, date_of_birth: dob || null } }); if (!alive(t)) return; S.user.name = r.name; toast(T("Profile saved.")); }
      catch (er) { if (alive(t) && $("#pMsg")) { $("#pMsg").innerHTML = errBox(er.message); icons_(); } } finally { core.setBusy(false); if (btn.isConnected) btn.disabled = false; }
    };
  }

  /* ---------- favorites page ---------- */
  async function favoritesPage() {
    if (!S.user || S.user.role !== "customer") return go("/login");
    const t = token();
    await ensureRef();
    if (!alive(t)) return;
    if (!S.fav) throw new Error(T("Saved items could not load."));
    renderFavorites();
  }
  function renderFavorites() {
    if (!S.fav || location.pathname !== "/favorites") return;
    const f = S.fav, t = token();
    const svc = f.services.length ? `<div class="grid">${f.services.map((c) => `<article class="card fav-card">${saveSvcBtn(c)}<div class="ico">${catIco(c)}</div><h3>${orig(esc(c.name))}</h3><a class="btn sm" href="/book?category_id=${c.id}" data-link>${T("Book this")}</a></article>`).join("")}</div>`
      : `<div class="empty"><div class="ico"><i data-lucide="bookmark"></i></div><h3>${T("No saved services")}</h3><p>${T("Tap Save on any service to keep it here.")}</p><a class="btn alt sm" href="/services" data-link>${T("Browse services")}</a></div>`;
    const prov = f.providers.length ? `<div class="grid">${f.providers.map((x) => x.available && x.provider
      ? `<article class="card fav-card">${saveProvBtn(x.provider)}<h3>${orig(esc(x.name))}</h3><p class="pbadges"><span class="okbadge"><i data-lucide="badge-check"></i> ${T("Owner-approved")}</span></p><p class="muted">${orig(esc(x.provider.category_name))} · ${orig(esc(x.provider.city))}</p><a class="btn sm" href="/book?provider_id=${x.provider.id}&category_id=${x.provider.category_id}" data-link>${T("Book")} ${orig(esc(x.name.split(" ")[0]))}</a></article>`
      : `<article class="card fav-card gone"><h3>${esc(x.name || T("Former provider"))}</h3><p><span class="badge s-Cancelled">${T("Unavailable")}</span></p><p class="muted">${T("This provider is no longer listed on Sajilo.")}</p><button class="btn danger sm" type="button" data-unfav="${x.favorite_id}">${T("Remove")}</button></article>`).join("")}</div>`
      : `<div class="empty"><div class="ico"><i data-lucide="users-round"></i></div><h3>${T("No saved providers")}</h3><p>${T("Save providers you trust from the Services page.")}</p><a class="btn alt sm" href="/services" data-link>${T("Find providers")}</a></div>`;
    show(`<div class="wrap page-head"><p class="eyebrow" style="color:var(--red)">${T("Saved")}</p><h1 style="font-size:clamp(2rem,5vw,3.2rem)">${T("Your shortlist")}</h1><p class="muted lead-sm">${T("Services and providers you saved, plus the work you book most.")}</p></div>
    <div class="wrap">${frequentStrip() || ""}<section class="section" style="padding-top:20px"><h2>${T("Saved services")}</h2>${svc}</section><section class="section" style="padding-top:0"><h2>${T("Saved providers")}</h2>${prov}</section></div>`);
    app.querySelectorAll("[data-unfav]").forEach((b) => b.onclick = async () => {
      if (favBusy) return; favBusy = true; b.disabled = true;
      let ok = false;
      try { const next = await api("/customer/favorites/providers/" + b.dataset.unfav, { method: "DELETE" }); if (alive(t)) { S.fav = next; ok = true; toast("Removed."); } }
      catch (er) { if (alive(t)) toast(er.message); }
      finally { favBusy = false; if (b.isConnected) b.disabled = false; }
      if (ok) renderFavorites();
    });
  }

  /* ---------- provider business contact ---------- */
  function businessContactForm(me) {
    const cur = me.business_phone || "";
    return `<section class="card bc-card" style="margin:16px 0" aria-labelledby="bc-h"><h2 id="bc-h" style="font-size:1.3rem;margin:0 0 6px">${T("Business contact sharing")}</h2>
    <p style="margin:0 0 8px">${cur ? `<span class="badge s-Approved">${T("Shared")}</span> ${T("Customers you have served can call or WhatsApp")} <strong>${esc(cur)}</strong>.` : `<span class="badge">${T("Not shared")}</span> Customers contact you through Sajilo support only. Your sign-in number is never shown.`}</p>
    <form class="bc-form" id="bcf" novalidate><div id="bcMsg"></div><div class="inline"><div><label for="bcp">${T("Business number shared with customers")}</label><input id="bcp" type="tel" inputmode="tel" placeholder="98XXXXXXXX" value="${esc(cur)}"></div></div>
    <label style="display:flex;gap:10px;align-items:flex-start;font-weight:500;margin-top:10px"><input id="bcok" type="checkbox" style="width:auto;margin-top:4px"><span>${T("I agree that Sajilo shows this number to my customers on their booking details.")}</span></label>
    <div class="actions"><button class="btn sm" type="submit">${T("Save and share")}</button>${cur ? `<button class="btn alt sm" type="button" id="bcClear">${T("Stop sharing")}</button>` : ""}</div></form></section>`;
  }
  function bindBusinessContact(after) {
    const f = $("#bcf"); if (!f) return;
    const send = async (val, btn) => {
      if (core.isBusy()) return; core.setBusy(true); btn.disabled = true; $("#bcMsg").innerHTML = "";
      const t = token();
      let r = null;
      try { r = await api("/provider/business-contact", { method: "PATCH", body: { business_phone: val } }); }
      catch (er) { if (alive(t) && $("#bcMsg")) { $("#bcMsg").innerHTML = errBox(er.message); icons_(); } }
      finally { core.setBusy(false); if (btn.isConnected) btn.disabled = false; }
      if (!r || !alive(t)) return;
      toast(r.business_phone ? T("Business number shared.") : T("Business number no longer shared."));
      if (document.activeElement) document.activeElement.blur();
      const card = f.closest(".bc-card");
      if (card) { card.outerHTML = businessContactForm({ business_phone: r.business_phone }); icons_(); bindBusinessContact(after); }
      try { await after(); } catch {}
    };
    f.onsubmit = (e) => {
      e.preventDefault();
      const v = $("#bcp").value.trim();
      if (!v) { $("#bcMsg").innerHTML = errBox(T("Enter a number, or use Stop sharing.")); return icons_(); }
      if (!$("#bcok").checked) { $("#bcMsg").innerHTML = errBox(T("Tick the consent box to share this number with customers.")); return icons_(); }
      send(v, e.submitter);
    };
    const c = $("#bcClear"); if (c) c.onclick = () => { if (confirm(T("Stop sharing your business number with customers?"))) send("", c); };
  }

  return { reset, leave, token, alive, renderFavorites, loadFav, saveSvcBtn, saveProvBtn, frequentStrip, histFilters, histActions, bindHist, openDetail, reorderNote, profilePage, favoritesPage, businessContactForm, bindBusinessContact, WA };
};
