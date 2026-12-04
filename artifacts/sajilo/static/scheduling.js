/* Sajilo scheduling: customer slot picker, in-app availability alerts, owner/provider schedule
   management and consent-based provider live location. Loaded before app.js; app.js calls
   window.SajiloSchedule(core). All times are India Standard Time (Asia/Kolkata, UTC+05:30). */
window.SajiloSchedule = function (core) {
  const I = window.SajiloI18n, T = I.T, TM = I.TM, orig = I.orig;
  const { S, API, $, app, esc, fmt, api, toast, icons_, show, errBox } = core;
  const TZ = "Asia/Kolkata";
  let epoch = 0;
  const token = () => ({ epoch, uid: S.user ? S.user.id : null, role: S.user ? S.user.role : null, path: location.pathname });
  const alive = (t) => t.epoch === epoch && !!S.user && S.user.id === t.uid && S.user.role === t.role && location.pathname === t.path;

  /* ---------- IST helpers ---------- */
  const todayIST = () => new Date().toLocaleDateString("en-CA", { timeZone: TZ });
  const addDays = (ymd, n) => { const d = new Date(ymd + "T00:00:00Z"); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
  const dayIST = (iso) => new Date(iso).toLocaleDateString("en-CA", { timeZone: TZ });
  const timeIST = (iso) => new Date(iso).toLocaleTimeString(I.locale(), { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
  const dayLabel = (ymd, opt) => new Date(ymd + "T12:00:00+05:30").toLocaleDateString(I.locale(), Object.assign({ timeZone: TZ }, opt || { weekday: "short", day: "numeric", month: "short" }));
  const istISO = (ymd, hm) => `${ymd}T${hm}:00+05:30`;
  const validDay = (v) => /^\d{4}-\d{2}-\d{2}$/.test(v || "");
  const ago = (iso) => { const s = Math.max(0, Math.round((Date.now() - new Date(iso)) / 1000)); return s < 60 ? T("{n} s ago", { n: s }) : s < 3600 ? T("{n} min ago", { n: Math.round(s / 60) }) : T("{n} h ago", { n: Math.round(s / 3600) }); };

  /* =====================================================================
     CUSTOMER SLOT PICKER (used by /book)
     ===================================================================== */
  function slotPicker(root, opts) {
    const t = token();
    const min = todayIST(), max = addDays(min, 365);
    let seq = 0, sel = null, data = null;
    const chips = Array.from({ length: 7 }, (_, i) => addDays(min, i));
    root.innerHTML = `<fieldset class="slot-pick"><legend>${T("Date and time")} <small class="muted">${T("(India time, IST)")}</small></legend>
      <div class="day-chips" role="group" aria-label="${T("Quick dates")}">${chips.map((d, i) => `<button type="button" class="day-chip" data-day="${d}" aria-pressed="false"><small>${i === 0 ? T("Today") : i === 1 ? T("Tomorrow") : esc(dayLabel(d, { weekday: "short" }))}</small><strong>${esc(dayLabel(d, { day: "numeric", month: "short" }))}</strong></button>`).join("")}</div>
      <div class="field" style="margin:10px 0 0"><label for="sdate">${T("Or pick any date")}</label><input id="sdate" type="date" min="${min}" max="${max}" value=""></div>
      <div id="slotList" class="slot-list" aria-live="polite"><p class="slot-hint"><i data-lucide="calendar-search"></i> ${T("Choose a date to check availability.")}</p></div></fieldset>`;
    icons_();
    const dateEl = $("#sdate", root), list = $("#slotList", root);
    const syncChips = () => root.querySelectorAll("[data-day]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.day === dateEl.value)));
    root.querySelectorAll("[data-day]").forEach((b) => b.onclick = () => { dateEl.value = b.dataset.day; syncChips(); refresh(); });
    dateEl.onchange = () => { syncChips(); refresh(); };
    const hint = (ico, m) => { list.innerHTML = `<p class="slot-hint"><i data-lucide="${ico}"></i> ${m}</p>`; icons_(); };

    async function refresh() {
      const my = ++seq; sel = null; data = null;
      if (opts.onChange) opts.onChange(null);
      const cat = opts.getCat(), prov = opts.getProv(), date = dateEl.value;
      if (!cat) return hint("list-checks", T("Choose a service first, then a date."));
      if (!date) return hint("calendar-search", T("Choose a date to check availability."));
      if (!validDay(date) || date < min || date > max) return hint("calendar-x", T("Choose a date between today and one year from today."));
      list.innerHTML = `<div class="slot-grid">${'<div class="skel slot-skel"></div>'.repeat(4)}</div><span class="sr-only">${T("Checking available times…")}</span>`;
      const p = new URLSearchParams({ category_id: cat, date }); if (prov) p.set("provider_id", prov);
      let r;
      try { r = await api("/scheduling/slots?" + p); }
      catch (e) {
        if (my !== seq || !alive(t) || !list.isConnected) return;
        list.innerHTML = errBox(T("Available times could not load: {error}", { error: TM(e.message) })) + `<button type="button" class="btn alt sm" id="slotRetry"><i data-lucide="rotate-cw"></i> ${T("Try again")}</button>`;
        icons_(); $("#slotRetry", root).onclick = refresh; return;
      }
      if (my !== seq || !alive(t) || !list.isConnected) return;
      data = r; render(cat, prov);
    }
    function render(cat, prov) {
      const slots = (data.slots || []).slice().sort((a, b) => String(a.start_at).localeCompare(String(b.start_at)));
      const open = slots.filter((s) => s.available && Number(s.remaining) > 0);
      const when = esc(dayLabel(data.date || dateEl.value, { weekday: "long", day: "numeric", month: "long" }));
      let h = `<p class="slot-day"><strong>${when}</strong> · ${open.length ? `${open.length} time${open.length === 1 ? "" : "s"} open` : T("No open times")}</p>`;
      if (slots.length) h += `<div class="slot-grid" role="radiogroup" aria-label="${T("Available times")}">${slots.map((s) => {
        const ok = s.available && Number(s.remaining) > 0;
        const rem = Number(s.remaining);
        return `<label class="slot ${ok ? "" : "off"}"><input type="radio" name="slot" value="${esc(s.id)}" ${ok ? "" : "disabled"}><span class="slot-t">${esc(timeIST(s.start_at))} – ${esc(timeIST(s.end_at))}</span><span class="slot-m">${ok ? (rem === 1 ? T("1 place left") : T("{n} places left", { n: rem })) : (s.reason ? orig(esc(s.reason), { noTag: true }) : T("Unavailable"))}</span><span class="slot-p">${s.provider_name ? orig(esc(s.provider_name), { noTag: true }) : T("Any approved provider")}</span></label>`;
      }).join("")}</div>`;
      if (!open.length) {
        h += `<div class="slot-none" role="status"><p><i data-lucide="calendar-off"></i> ${data.reason ? orig(esc(data.reason), { noTag: true }) : T("There are no open times on this date.")}</p>`;
        if (data.next_available_date) h += `<button type="button" class="btn alt sm" id="slotNext"><i data-lucide="calendar-arrow-up"></i> Check ${esc(dayLabel(data.next_available_date))}, the next open date</button>`;
        else h += alertOffer();
        h += `</div>`;
      }
      list.innerHTML = h; icons_();
      list.querySelectorAll("input[name=slot]").forEach((r) => r.onchange = () => {
        sel = slots.find((s) => String(s.id) === r.value) || null;
        list.querySelectorAll(".slot").forEach((l) => l.classList.toggle("on", l.contains(r) && r.checked));
        if (opts.onChange) opts.onChange(sel);
      });
      const nx = $("#slotNext", root);
      if (nx) nx.onclick = () => { dateEl.value = data.next_available_date; syncChips(); refresh(); };
      bindAlertOffer(cat, prov);
    }
    function alertOffer() {
      return `<div class="alert-offer" id="alOffer"><p style="margin:0 0 8px">${T("Nothing is open for this choice in the coming year. Want a heads-up?")}</p>
        <label class="consent"><input type="checkbox" id="alOk"><span>${opts.getProv() ? T("Show me an in-app alert on Sajilo when a time opens for this service and provider. No SMS, WhatsApp or email is sent, and nothing is booked or held for me.") : T("Show me an in-app alert on Sajilo when a time opens for this service. No SMS, WhatsApp or email is sent, and nothing is booked or held for me.")}</span></label>
        <div id="alMsg"></div><button type="button" class="btn sm" id="alGo"><i data-lucide="bell-plus"></i> ${T("Turn on alert")}</button></div>`;
    }
    function bindAlertOffer(cat, prov) {
      const go = $("#alGo", root); if (!go) return;
      go.onclick = async () => {
        const m = $("#alMsg", root);
        if (!$("#alOk", root).checked) { m.innerHTML = errBox(T("Tick the box to agree to an in-app alert.")); return icons_(); }
        go.disabled = true; m.innerHTML = "";
        try {
          await api("/availability-alerts", { method: "POST", body: { category_id: Number(cat), provider_id: prov ? Number(prov) : null, consent: true } });
          if (!alive(t) || !go.isConnected) return;
          $("#alOffer", root).innerHTML = `<p class="ok-line" role="status"><i data-lucide="bell-ring"></i> Alert on. You will see it under <a href="/alerts" data-link>${T("Alerts")}</a> when a time opens. It is not a reservation.</p>`;
          icons_(); toast(T("In-app alert turned on."));
        } catch (e) { if (alive(t) && m.isConnected) { m.innerHTML = errBox(e.message); icons_(); go.disabled = false; } }
      };
    }
    return { refresh, selected: () => sel };
  }

  /* =====================================================================
     ALERTS (/alerts, customer)
     ===================================================================== */
  async function alertsPage() {
    if (!S.user || S.user.role !== "customer") return core.go("/login");
    const t = token();
    const d = await api("/availability-alerts");
    if (!alive(t)) return;
    renderAlerts(d, t);
  }
  function renderAlerts(d, t) {
    const notes = (d.notifications || []).slice().sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
    const subs = d.subscriptions || [];
    const unread = notes.filter((n) => !n.read).length;
    const bookHref = (n) => "/book?" + new URLSearchParams(Object.assign({ category_id: n.category_id }, n.provider_id ? { provider_id: n.provider_id } : {}));
    show(`<div class="wrap page-head"><p class="eyebrow" style="color:var(--red)">${T("In-app only")}</p><h1 style="font-size:clamp(2rem,5vw,3.2rem)">${T("Alerts")}</h1><p class="muted lead-sm">${T("When a time opens for something you asked about, it appears here. Alerts are not reservations: open the booking form to see what is free right now.")}</p></div>
    <div class="wrap alerts-grid">
      <section aria-labelledby="an-h"><h2 id="an-h" style="font-size:1.5rem">Notifications ${unread ? `<span class="count-pill">${unread} new</span>` : ""}</h2>
      ${notes.length ? `<ul class="note-list">${notes.map((n) => `<li class="card note-item ${n.read ? "" : "unread"}"><div class="ni-top"><span class="ni-dot" aria-hidden="true"></span><p>${esc(TM(n.message))}</p></div><p class="muted ni-time">${esc(fmt(n.created_at))} IST${n.read ? " · " + T("Read") : ""}</p><div class="actions"><a class="btn sm" href="${bookHref(n)}" data-link><i data-lucide="calendar-search"></i> ${T("Check open times")}</a>${n.read ? "" : `<button type="button" class="btn alt sm" data-read="${n.id}">${T("Mark as read")}</button>`}</div></li>`).join("")}</ul>`
        : `<div class="empty"><div class="ico"><i data-lucide="bell"></i></div><h3>${T("No alerts yet")}</h3><p>${T("If a service has no open times, tick the alert box on the booking form. We will note it here when times open.")}</p><a class="btn alt sm" href="/book" data-link>${T("Book a job")}</a></div>`}</section>
      <section aria-labelledby="as-h"><h2 id="as-h" style="font-size:1.5rem">${T("Watching")}</h2>
      ${subs.length ? `<ul class="sub-list">${subs.map((s) => `<li class="card sub-item"><div><strong>${orig(esc(s.category_name), { noTag: true })}</strong><br><span class="muted">${s.provider_name ? orig(esc(s.provider_name), { noTag: true }) : T("Any approved provider")}</span> ${s.active ? `<span class="badge s-Approved">${T("Active")}</span>` : `<span class="badge">${T("Done")}</span>`}</div><button type="button" class="btn alt sm" data-unsub="${s.id}" aria-label="${T("Stop alerts for {name}", { name: esc(s.category_name) })}">${T("Stop")}</button></li>`).join("")}</ul>`
        : `<div class="empty slim"><div class="ico"><i data-lucide="bell-off"></i></div><p>${T("You are not watching any service.")}</p></div>`}</section>
    </div>`);
    const act = async (b, fn, msg) => {
      b.disabled = true;
      try { await fn(); if (!alive(t)) return; toast(msg); const next = await api("/availability-alerts"); if (alive(t)) renderAlerts(next, t); }
      catch (e) { if (alive(t)) { toast(e.message); if (b.isConnected) b.disabled = false; } }
    };
    app.querySelectorAll("[data-read]").forEach((b) => b.onclick = () => act(b, () => api("/availability-notifications/" + b.dataset.read, { method: "PATCH", body: { read: true } }), T("Marked as read.")));
    app.querySelectorAll("[data-unsub]").forEach((b) => b.onclick = () => { if (confirm(T("Stop these in-app alerts?"))) act(b, () => api("/availability-alerts/" + b.dataset.unsub, { method: "DELETE" }), T("Alert stopped.")); });
  }

  /* =====================================================================
     SCHEDULE MANAGEMENT (/schedule, owner + provider)
     ===================================================================== */
  let M = null, mbusy = false;
  const ownerPortal = `<a class="btn" href="/owner-admin" data-link><i data-lucide="key-round"></i> Open owner portal</a>`;
  async function schedulePage() {
    const u = S.user;
    if (!u || !["admin", "provider"].includes(u.role)) return show(`<div class="auth"><div class="empty"><div class="ico"><i data-lucide="lock-keyhole"></i></div><h2>${T("Schedule is for the team")}</h2><p>${T("Only the Sajilo owner and approved providers can manage working times.")}</p><a class="btn" href="/" data-link>${T("Back home")}</a></div></div>`);
    if (u.role === "admin" && u.must_change_password) return show(`<div class="auth"><div class="empty"><div class="ico"><i data-lucide="key-round"></i></div><h2>Change your password first</h2><p>The owner password must be changed before the schedule can be managed.</p>${ownerPortal}</div></div>`);
    const t = token();
    let d;
    try { d = await api("/scheduling/manage"); }
    catch (e) {
      if (!alive(t)) return;
      return show(`<div class="wrap section"><div class="empty"><div class="ico"><i data-lucide="calendar-x"></i></div><h2>${T("Schedule did not load")}</h2><p>${esc(TM(e.message))}</p><div class="actions" style="justify-content:center"><button class="btn" id="schRetry">${T("Try again")}</button>${u.role === "admin" ? ownerPortal.replace('class="btn"', 'class="btn alt"') : ""}</div></div></div>`), ($("#schRetry").onclick = schedulePage);
    }
    if (!alive(t)) return;
    M = d; renderManage(t);
  }
  async function reloadManage(t) {
    const d = await api("/scheduling/manage");
    if (!alive(t)) return;
    M = d; renderManage(t);
  }
  function renderManage(t) {
    const owner = S.user.role === "admin";
    const cats = M.categories || [], provs = M.providers || [];
    const own = provs.find((p) => p.id === M.own_provider_id) || null;
    const catName = (id) => (cats.find((c) => c.id === id) || {}).name || "Service";
    const provName = (id) => id == null ? "Service-wide" : (provs.find((p) => p.id === id) || {}).name || "Provider #" + id;
    const today = todayIST(), maxD = addDays(today, 365);
    const sa = (id) => (M.service_availability || []).find((x) => x.category_id === id) || { available: true, reason: "" };
    const pa = (id) => (M.provider_availability || []).find((x) => x.provider_id === id) || { available: true, reason: "" };
    const availRow = (kind, id, name, a) => `<form class="avail-row" data-avail="${kind}" data-id="${id}"><div class="av-name"><strong>${esc(name)}</strong> <span class="badge ${a.available ? "s-Approved" : "s-Cancelled"}">${a.available ? T("Taking bookings") : "Paused"}</span></div>
      <label class="switch"><input type="checkbox" name="available" ${a.available ? "checked" : ""}><span>${T("Taking bookings")}</span></label>
      <div class="av-reason"><label class="sr-only" for="av-${kind}-${id}">${T("Public reason shown to customers")}</label><input id="av-${kind}-${id}" name="reason" maxlength="200" value="${esc(a.reason || "")}" placeholder="Public reason, e.g. Away for Dashain"></div>
      <button class="btn alt sm" type="submit">${T("Save")}</button><div class="av-msg" data-msg></div></form>`;
    const visProvs = owner ? provs : provs.filter((p) => p.id === M.own_provider_id);
    const slots = (M.slots || []).slice().sort((a, b) => String(a.start_at).localeCompare(String(b.start_at)));
    const byDay = {}; slots.forEach((s) => { (byDay[dayIST(s.start_at)] = byDay[dayIST(s.start_at)] || []).push(s); });
    const busyList = (M.busy_periods || []).slice().sort((a, b) => String(a.start_at).localeCompare(String(b.start_at)));
    const catSel = owner ? `<select id="nsCat" name="category_id" required><option value="">${T("Choose a service")}</option>${cats.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select>`
      : `<input type="hidden" id="nsCat" value="${own ? own.category_id : ""}"><input value="${esc(own ? catName(own.category_id) : "")}" readonly aria-readonly="true" id="nsCatShow">`;
    show(`<div class="wrap page-head"><p class="eyebrow" style="color:var(--red)">${owner ? "Owner" : "Provider"} schedule</p><h1 style="font-size:clamp(2rem,5vw,3.2rem)">${T("Working times")}</h1>
      <p class="muted lead-sm">${T("Add each working slot one by one. Customers can only book times listed here.")} <strong>${T("All times are India Standard Time (IST, UTC+05:30)")}</strong>${T(", whatever this device's clock says.")}</p></div>
    <div class="wrap sch">
      <section class="card sch-avail" aria-labelledby="av-h"><h2 id="av-h">${T("Availability switches")}</h2><p class="muted">Reasons are <strong>public</strong>: customers see them on the booking form. Do not write private notes.</p>
        ${owner ? `<h3 class="sub-h">${T("Services")}</h3>${cats.length ? cats.map((c) => availRow("svc", c.id, c.name, sa(c.id))).join("") : `<p class="muted">No services yet.</p>`}` : ""}
        <h3 class="sub-h">${owner ? "Providers" : "You"}</h3>${visProvs.length ? visProvs.map((p) => availRow("prov", p.id, p.name + (owner ? " · " + catName(p.category_id) : ""), pa(p.id))).join("") : `<p class="muted">No approved providers yet.</p>`}
      </section>
      <div class="sch-forms">
      <form class="card" id="newSlot" novalidate aria-labelledby="ns-h"><h2 id="ns-h">${T("Add a working slot")}</h2><div data-msg></div>
        <div class="field"><label for="nsCat${owner ? "" : "Show"}">${T("Service")}</label>${catSel}</div>
        <div class="field"><label for="nsProv">${T("Who works it")}</label>${owner ? `<select id="nsProv"><option value="">Service-wide (any approved provider)</option></select>` : `<input id="nsProvShow" value="${esc(own ? own.name : "You")}" readonly aria-readonly="true"><input type="hidden" id="nsProv" value="${M.own_provider_id ?? ""}">`}</div>
        <div class="row3"><div class="field"><label for="nsDate">${T("Date")}</label><input id="nsDate" type="date" min="${today}" max="${maxD}" required></div><div class="field"><label for="nsStart">${T("Start (IST)")}</label><input id="nsStart" type="time" step="300" required></div><div class="field"><label for="nsEnd">${T("End (IST)")}</label><input id="nsEnd" type="time" step="300" required></div></div>
        <div class="field"><label for="nsCap">${T("Places")}</label>${owner ? `<input id="nsCap" type="number" min="1" max="20" step="1" value="1" required><small class="muted">1 to 20 bookings can share this slot. Provider slots hold 1.</small>` : `<input id="nsCap" type="number" value="1" readonly aria-readonly="true"><small class="muted">${T("Your own slots hold one booking.")}</small>`}</div>
        <button class="btn" type="submit"><i data-lucide="calendar-plus"></i> ${T("Add slot")}</button></form>
      <form class="card" id="newBusy" novalidate aria-labelledby="nb-h"><h2 id="nb-h">${T("Block busy time")}</h2><p class="muted" style="margin-top:-4px">${T("Blocks a provider's slots in this window.")}</p><div data-msg></div>
        <div class="field"><label for="nbProv">${T("Provider")}</label>${owner ? `<select id="nbProv" required><option value="">Choose a provider</option>${provs.map((p) => `<option value="${p.id}">${esc(p.name)} · ${esc(catName(p.category_id))}</option>`).join("")}</select>` : `<input value="${esc(own ? own.name : "You")}" readonly aria-readonly="true"><input type="hidden" id="nbProv" value="${M.own_provider_id ?? ""}">`}</div>
        <div class="row3"><div class="field"><label for="nbDate">${T("Date")}</label><input id="nbDate" type="date" min="${today}" max="${maxD}" required></div><div class="field"><label for="nbStart">${T("From (IST)")}</label><input id="nbStart" type="time" step="300" required></div><div class="field"><label for="nbEnd">${T("To (IST)")}</label><input id="nbEnd" type="time" step="300" required></div></div>
        <div class="field"><label for="nbReason">${T("Public label")}</label><input id="nbReason" maxlength="200" placeholder="e.g. Unavailable, family function" required><small class="muted">${T("Customers may see this. Keep private notes out.")}</small></div>
        <button class="btn alt" type="submit"><i data-lucide="calendar-x-2"></i> ${T("Block time")}</button></form>
      </div>
      <section class="sch-slots" aria-labelledby="sl-h"><h2 id="sl-h">${T("Slots")} <span class="count-pill">${slots.length}</span></h2>
        ${slots.length ? Object.keys(byDay).map((day) => `<div class="day-group"><h3>${esc(dayLabel(day, { weekday: "long", day: "numeric", month: "long", year: "numeric" }))}</h3><ul class="slot-rows">${byDay[day].map((s) => `<li class="slot-row ${s.enabled ? "" : "closed"}" data-slot="${s.id}"><div class="sr-time"><strong>${esc(timeIST(s.start_at))} – ${esc(timeIST(s.end_at))}</strong><span class="muted">${esc(catName(s.category_id))} · ${esc(s.provider_name || provName(s.provider_id))}</span></div>
          <div class="sr-cap"><span class="badge ${s.enabled ? (Number(s.remaining) > 0 ? "s-Approved" : "s-Pending") : "s-Cancelled"}">${s.enabled ? (Number(s.remaining) > 0 ? Number(s.remaining) + " of " + Number(s.capacity) + " open" : "Full") : "Closed"}</span>${!s.enabled && s.reason ? `<small class="muted">${esc(s.reason)}</small>` : ""}${s.enabled && !s.available && s.reason ? `<small class="muted">${esc(s.reason)}</small>` : ""}</div>
          <div class="sr-act">${owner && s.enabled ? `<label class="sr-only" for="cap${s.id}">${T("Places")}</label><input id="cap${s.id}" type="number" min="1" max="${s.provider_id == null ? 20 : 1}" value="${Number(s.capacity)}" class="cap-in"><button type="button" class="btn alt sm" data-cap="${s.id}">${T("Save places")}</button>` : ""}
          ${s.enabled ? `<button type="button" class="btn danger sm" data-close-slot="${s.id}">${T("Close")}</button>` : `<button type="button" class="btn alt sm" data-open-slot="${s.id}">${T("Reopen")}</button>`}</div><div class="sr-msg" data-msg></div></li>`).join("")}</ul></div>`).join("")
          : `<div class="empty"><div class="ico"><i data-lucide="calendar-clock"></i></div><h3>${T("No working slots yet")}</h3><p>${T("Customers cannot book until you add times. Use Add a working slot above.")}</p></div>`}
      </section>
      <section class="sch-busy" aria-labelledby="bl-h"><h2 id="bl-h">${T("Busy periods")}</h2>
        ${busyList.length ? `<ul class="slot-rows">${busyList.map((b) => `<li class="slot-row busy"><div class="sr-time"><strong>${esc(fmt(b.start_at))} – ${esc(dayIST(b.start_at) === dayIST(b.end_at) ? timeIST(b.end_at) : fmt(b.end_at))}</strong><span class="muted">${esc(provName(b.provider_id))} · ${esc(b.reason || "Busy")}</span></div><div class="sr-act"><button type="button" class="btn alt sm" data-unbusy="${b.id}">${T("Remove")}</button></div><div class="sr-msg" data-msg></div></li>`).join("")}</ul>`
          : `<p class="muted">${T("No busy periods blocked.")}</p>`}
      </section>
    </div>`);

    const msgIn = (el, m) => { const box = el && (el.querySelector("[data-msg]") || el.closest("li,form")?.querySelector("[data-msg]")); if (box) { box.innerHTML = m ? errBox(m) : ""; icons_(); if (m) box.scrollIntoView({ block: "nearest" }); } else if (m) toast(m); };
    const mut = async (btn, scope, fn, ok) => {
      if (mbusy) return; mbusy = true; if (btn) btn.disabled = true; msgIn(scope, "");
      try { await fn(); if (!alive(t)) return; toast(ok); await reloadManage(t); }
      catch (e) { if (alive(t)) msgIn(scope, e.message); }
      finally { mbusy = false; if (btn && btn.isConnected) btn.disabled = false; }
    };

    if (owner) {
      const cs = $("#nsCat"), ps = $("#nsProv");
      cs.onchange = () => { ps.innerHTML = `<option value="">Service-wide (any approved provider)</option>` + provs.filter((p) => String(p.category_id) === cs.value).map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join(""); ps.onchange(); };
      ps.onchange = () => { const c = $("#nsCap"); if (ps.value) { c.value = 1; c.max = 1; c.readOnly = true; } else { c.max = 20; c.readOnly = false; } };
    }
    $("#newSlot").onsubmit = (e) => {
      e.preventDefault(); const f = e.currentTarget;
      const cat = $("#nsCat").value, prov = $("#nsProv").value, date = $("#nsDate").value, st = $("#nsStart").value, en = $("#nsEnd").value, cap = Number($("#nsCap").value);
      if (!cat) return msgIn(f, owner ? "Choose a service." : T("Your provider account has no service yet."));
      if (!validDay(date) || date < today || date > maxD) return msgIn(f, T("Choose a date between today and one year ahead."));
      if (!st || !en) return msgIn(f, T("Enter start and end times."));
      if (en <= st) return msgIn(f, T("End time must be after start time on the same day."));
      const start_at = istISO(date, st), end_at = istISO(date, en);
      if (Date.parse(start_at) <= Date.now()) return msgIn(f, T("That start time has already passed in India time."));
      const maxCap = owner && !prov ? 20 : 1;
      if (!Number.isInteger(cap) || cap < 1 || cap > maxCap) return msgIn(f, `Places must be a whole number from 1 to ${maxCap}.`);
      mut(e.submitter, f, () => api("/scheduling/slots", { method: "POST", body: { category_id: Number(cat), provider_id: prov ? Number(prov) : null, start_at, end_at, capacity: cap } }), T("Slot added."));
    };
    $("#newBusy").onsubmit = (e) => {
      e.preventDefault(); const f = e.currentTarget;
      const prov = $("#nbProv").value, date = $("#nbDate").value, st = $("#nbStart").value, en = $("#nbEnd").value, reason = $("#nbReason").value.trim();
      if (!prov) return msgIn(f, "Choose a provider.");
      if (!validDay(date) || date < today || date > maxD) return msgIn(f, T("Choose a date between today and one year ahead."));
      if (!st || !en || en <= st) return msgIn(f, T("Enter a From time before the To time."));
      if (!reason) return msgIn(f, T("Add a short public label."));
      mut(e.submitter, f, () => api("/scheduling/busy", { method: "POST", body: { provider_id: Number(prov), start_at: istISO(date, st), end_at: istISO(date, en), reason } }), T("Busy time blocked."));
    };
    app.querySelectorAll("[data-avail]").forEach((f) => f.onsubmit = (e) => {
      e.preventDefault();
      const available = f.available.checked, reason = f.reason.value.trim();
      if (!available && !reason) return msgIn(f, T("Add a public reason when pausing bookings."));
      const path = f.dataset.avail === "svc" ? "/scheduling/service-availability/" + f.dataset.id : "/scheduling/provider-availability/" + f.dataset.id;
      mut(e.submitter, f, () => api(path, { method: "PUT", body: { available, reason } }), available ? T("Taking bookings.") : T("Bookings paused."));
    });
    const slotById = (id) => slots.find((s) => String(s.id) === String(id));
    app.querySelectorAll("[data-cap]").forEach((b) => b.onclick = () => {
      const s = slotById(b.dataset.cap), li = b.closest("li"), v = Number($("#cap" + s.id).value), mx = s.provider_id == null ? 20 : 1;
      if (!Number.isInteger(v) || v < 1 || v > mx) return msgIn(li, `Places must be 1 to ${mx}.`);
      mut(b, li, () => api("/scheduling/slots/" + s.id, { method: "PATCH", body: { enabled: true, reason: "", capacity: v } }), T("Places updated."));
    });
    app.querySelectorAll("[data-close-slot]").forEach((b) => b.onclick = () => {
      const s = slotById(b.dataset.closeSlot), li = b.closest("li");
      if (li.querySelector(".close-form")) return li.querySelector(".close-form input").focus();
      const f = document.createElement("form"); f.className = "close-form"; f.noValidate = true;
      f.innerHTML = `<label for="cr${s.id}">${T("Public reason for closing")}</label><div class="inline"><input id="cr${s.id}" maxlength="200" placeholder="e.g. Provider unwell" required><button class="btn danger sm" type="submit">${T("Close slot")}</button><button class="btn alt sm" type="button" data-x>${T("Keep open")}</button></div>`;
      li.appendChild(f); $("input", f).focus();
      $("[data-x]", f).onclick = () => f.remove();
      f.onsubmit = (e) => { e.preventDefault(); const reason = $("input", f).value.trim(); if (!reason) return msgIn(li, T("A public reason is required to close a slot.")); mut(e.submitter, li, () => api("/scheduling/slots/" + s.id, { method: "PATCH", body: { enabled: false, reason, capacity: Number(s.capacity) } }), T("Slot closed.")); };
    });
    app.querySelectorAll("[data-open-slot]").forEach((b) => b.onclick = () => { const s = slotById(b.dataset.openSlot); mut(b, b.closest("li"), () => api("/scheduling/slots/" + s.id, { method: "PATCH", body: { enabled: true, reason: "", capacity: Number(s.capacity) } }), T("Slot reopened.")); });
    app.querySelectorAll("[data-unbusy]").forEach((b) => b.onclick = () => { if (confirm(T("Remove this busy period?"))) mut(b, b.closest("li"), () => api("/scheduling/busy/" + b.dataset.unbusy, { method: "DELETE" }), T("Busy period removed.")); });
  }

  /* =====================================================================
     LIVE LOCATION — viewer (customer details modal, owner Accepted jobs)
     ===================================================================== */
  const STATE = { not_started: ["Not shared yet", ""], waiting: ["Waiting for first location", "s-Pending"], live: ["Live", "s-Approved"], stale: ["Stale", "s-Pending"], offline: ["Offline", "s-Cancelled"], paused: ["Paused", "s-Pending"], denied: ["Permission denied", "s-Cancelled"], stopped: ["Stopped", ""], completed: ["Job completed", "s-Completed"] };
  function trackView(r) {
    const [label, cls] = STATE[r.state] || [r.state || "Unknown", ""];
    const has = r.latitude != null && r.longitude != null;
    return `<div class="trk-head"><span class="trk-dot ${esc(r.state)}" aria-hidden="true"></span><strong>${T("Provider location")}</strong> <span class="badge ${cls}">${esc(T(label))}</span></div>
      ${r.reason ? `<p class="trk-reason">${esc(r.reason)}</p>` : ""}
      ${r.updated_at ? `<p class="muted trk-meta">Last update ${esc(fmt(r.updated_at))} IST (${esc(ago(r.updated_at))})${r.accuracy != null ? ` · accurate to about ${Math.round(Number(r.accuracy))} m` : ""}</p>` : ""}
      ${has ? `<a class="btn alt sm" href="https://www.google.com/maps/search/?api=1&query=${Number(r.latitude)},${Number(r.longitude)}" target="_blank" rel="noopener noreferrer"><i data-lucide="map-pin"></i> ${T("Open last shared point")}</a>` : ""}
      <p class="muted trk-fine">${T("Shared from the provider's open browser only. Sajilo does not estimate arrival time.")}</p>`;
  }
  const viewers = new Map();
  function stopViewer(key) { const v = viewers.get(key); if (v) { clearTimeout(v.timer); viewers.delete(key); } }
  function watchTracking(el, bookingId, key) {
    stopViewer(key);
    if (!el) return;
    const t = token(), v = { timer: null };
    viewers.set(key, v);
    const live = () => viewers.get(key) === v && el.isConnected && alive(t);
    const tick = async () => {
      if (!live()) return stopViewer(key);
      if (document.hidden) { v.timer = setTimeout(tick, 15000); return; }
      try {
        const r = await api("/bookings/" + encodeURIComponent(bookingId) + "/tracking");
        if (!live()) return;
        if (!r.eligible) { el.hidden = true; return stopViewer(key); }
        el.hidden = false; el.innerHTML = trackView(r); icons_();
        if (r.state === "completed") return stopViewer(key);
      } catch (e) {
        if (!live()) return;
        el.hidden = false; el.innerHTML = errBox(T("Live location could not load: {error}", { error: TM(e.message) })) + `<p class="muted trk-fine">${T("Trying again in 15 seconds.")}</p>`; icons_();
      }
      v.timer = setTimeout(tick, 15000);
    };
    tick();
  }
  let ownSel = null;
  function ownerTracking(el, accepted) {
    [...viewers.keys()].filter((k) => k.startsWith("own-")).forEach(stopViewer);
    if (!el) return;
    if (!accepted.length) { el.innerHTML = ""; el.hidden = true; return; }
    if (!accepted.some((b) => String(b.id) === String(ownSel))) ownSel = accepted[0].id;
    el.hidden = false;
    el.innerHTML = `<h2 style="font-size:1.3rem;margin:0 0 4px">Accepted jobs · live location</h2><p class="muted" style="margin:0 0 10px">Accepted means the provider took the job, not that they are on the way. The selected job refreshes every 15 seconds while this tab is visible.</p>
      <div class="field" style="max-width:520px"><label for="ownTrkSel">Job to watch</label><select id="ownTrkSel">${accepted.map((b) => `<option value="${b.id}" ${String(b.id) === String(ownSel) ? "selected" : ""}>${esc(b.reference)} · ${esc(b.category_name)} · ${esc(b.provider_name || "Unassigned")}</option>`).join("")}</select></div>
      <div class="trk-view" id="ownTrkView" aria-live="polite"><div class="skel" style="height:60px"></div></div>`;
    const sel = $("#ownTrkSel", el), view = $("#ownTrkView", el);
    const run = () => { [...viewers.keys()].filter((k) => k.startsWith("own-")).forEach(stopViewer); ownSel = Number(sel.value); view.innerHTML = `<div class="skel" style="height:60px"></div>`; watchTracking(view, ownSel, "own-" + ownSel); };
    sel.onchange = run; run();
  }

  /* =====================================================================
     LIVE LOCATION — provider sharing
     ===================================================================== */
  let share = null; const notes = {};
  function beacon(id, state) {
    try {
      fetch(API + "/bookings/" + id + "/tracking/state", { method: "POST", credentials: "same-origin", keepalive: true, headers: { "Content-Type": "application/json", "X-CSRF-Token": S.csrf }, body: JSON.stringify({ state }) }).catch(() => {});
    } catch {}
  }
  function endWatch(s) { if (!s) return; if (s.watch != null) try { navigator.geolocation.clearWatch(s.watch); } catch {} clearTimeout(s.timer); clearTimeout(s.endTimer); s.watch = null; s.timer = null; s.endTimer = null; }
  function pauseShare(state, msg) {
    const s = share; if (!s) return;
    endWatch(s); share = null; notes[s.id] = msg;
    beacon(s.id, state);
    renderPanel(s.id);
  }
  function endLocal(msg) { const s = share; if (!s) return; endWatch(s); share = null; notes[s.id] = msg; renderPanel(s.id); }
  function flush() {
    const s = share; if (!s || !s.pending || s.sending) return;
    const wait = 15000 - (Date.now() - s.last);
    if (wait > 0) { if (!s.timer) s.timer = setTimeout(() => { s.timer = null; flush(); }, wait); return; }
    const body = s.pending; s.pending = null; s.sending = true; s.last = Date.now();
    api("/bookings/" + s.id + "/tracking", { method: "PATCH", body }).then((r) => {
      if (share !== s) return;
      if (r && (r.sharing === false || ["completed", "stopped", "denied", "paused"].includes(r.state))) return endLocal(r.reason || T("Sharing has ended for this job."));
      if (!r || r.sharing !== true || r.state !== "live" || !r.updated_at) throw new Error("The server did not confirm this location update.");
      const first = !s.sent;
      s.sent = Date.now(); s.msg = ""; s.state = r.state;
      if (first) toast(T("Location shared with your customer."));
      renderPanel(s.id);
    }).catch((e) => {
      if (share !== s) return;
      if (["Sharing is not active.", "Booking not found."].some((m) => e.message.startsWith(m))) return endLocal(e.message.startsWith("Booking not found.") ? T("This job is no longer available. Sharing ended.") : T("Sharing ended for this job. Start it again only if it is still Accepted."));
      s.msg = T("Could not send your latest location: {error} Will retry with the next GPS reading.", { error: TM(e.message) });
      renderPanel(s.id);
    }).finally(() => { s.sending = false; if (share === s && s.pending) flush(); });
  }
  function onPos(p) {
    const s = share; if (!s) return;
    if (s.expires && Date.now() > Date.parse(s.expires)) return pauseShare("paused", T("Sharing reached its 2-hour limit and stopped. Tap Share again if you are still on the way."));
    s.pending = { latitude: p.coords.latitude, longitude: p.coords.longitude, accuracy: p.coords.accuracy };
    s.gotFix = true; flush();
  }
  function onErr(e) {
    const s = share; if (!s) return;
    if (e.code === 1) return pauseShare("denied", T("Location permission was denied, so sharing stopped. Allow location for this site in your browser, then tap Share again."));
    s.msg = e.code === 3 ? T("Still waiting for a GPS fix. The customer sees your last update marked stale until a new one arrives.") : T("Your position is unavailable right now. Move to open sky; the customer sees the last update as stale meanwhile.");
    renderPanel(s.id);
  }
  async function startShare(id, panel) {
    if (share && share.id !== id) return toast(T("Stop sharing for your other job first."));
    if (share) return;
    const m = $("[data-msg]", panel);
    if (!$("input[type=checkbox]", panel).checked) { m.innerHTML = errBox(T("Tick the box to agree before sharing.")); return icons_(); }
    if (!navigator.geolocation) { m.innerHTML = errBox(T("This browser cannot share location. Call or message the customer instead.")); return icons_(); }
    const btn = $("[data-trk-start]", panel); btn.disabled = true; m.innerHTML = "";
    const t = token();
    let st;
    try { st = await api("/bookings/" + id + "/tracking/start", { method: "POST", body: { consent: true } }); }
    catch (e) { if (alive(t) && panel.isConnected) { m.innerHTML = errBox(e.message); icons_(); btn.disabled = false; } return; }
    if (!alive(t)) {
      // Same account still signed in but the page changed: do not leave the server waiting.
      if (t.epoch === epoch && S.user && S.user.id === t.uid && S.user.role === t.role) beacon(id, "paused");
      return;
    }
    delete notes[id];
    share = { id, watch: null, last: 0, pending: null, timer: null, sending: false, state: st.state || "waiting", expires: new Date(Date.now() + 2 * 3600e3).toISOString(), sent: null, msg: "Waiting for your first GPS fix…" };
    const s = share;
    s.endTimer = setTimeout(() => { if (share === s) pauseShare("paused", T("Sharing reached its 2-hour limit and stopped. Tap Share again if you are still on the way.")); }, 2 * 3600e3);
    try {
      const watch = navigator.geolocation.watchPosition(
        (p) => { if (share === s) onPos(p); }, (e) => { if (share === s) onErr(e); },
        { enableHighAccuracy: true, maximumAge: 5000, timeout: 30000 });
      if (share !== s) { navigator.geolocation.clearWatch(watch); return; }
      s.watch = watch;
    }
    catch { return pauseShare("paused", T("This browser could not start location sharing. Call or message the customer instead.")); }
    toast(T("Waiting for location permission and a GPS update."));
    renderPanel(id);
  }
  async function stopShare(id) {
    const s = share; if (!s || s.id !== id) return;
    endWatch(s); share = null; notes[id] = T("You stopped sharing. The customer no longer sees new updates.");
    renderPanel(id);
    try { await api("/bookings/" + id + "/tracking", { method: "DELETE" }); toast(T("Location sharing stopped.")); }
    catch (e) { notes[id] = T("Sharing stopped on this device, but the server could not be told: {error}", { error: TM(e.message) }); renderPanel(id); }
  }
  function panelInner(id) {
    const s = share && share.id === id ? share : null;
    if (s) return `<div class="trk-live" role="status"><span class="trk-dot ${s.sent ? "live" : "waiting"}" aria-hidden="true"></span><div><strong>${s.sent ? T("Sharing your location") : T("Waiting for location")}</strong><br><small class="muted">${s.sent ? esc(T("Last sent {time} IST", { time: timeIST(new Date(s.sent).toISOString()) })) : T("Nothing sent yet")}${s.expires ? " · " + esc(T("sharing ends by {time} IST", { time: timeIST(s.expires) })) : ""}</small>${s.msg ? `<p class="trk-reason" style="margin:6px 0 0">${esc(TM(s.msg))}</p>` : ""}</div></div><p class="muted trk-fine">${T("Keep this page open and in front. Switching tabs, going offline or leaving pauses sharing.")}</p><button type="button" class="btn danger sm" data-trk-stop="${id}"><i data-lucide="circle-stop"></i> ${T("Stop sharing")}</button>`;
    const other = share && share.id !== id;
    return `${notes[id] ? `<p class="trk-reason" role="status">${esc(TM(notes[id]))}</p>` : ""}<details${other ? "" : ""}><summary class="btn gold sm"><i data-lucide="navigation"></i> ${T("On my way · Share location")}</summary>
      <div class="trk-consent"><ul><li>${T("Your exact location is shown only to this job's customer and the Sajilo owner.")}</li><li>${T("It works only while this page is open in the foreground. No background tracking and no arrival-time promise.")}</li><li>Only your latest point is kept and it stops being shown after about 5 minutes. Old points are cleared roughly every minute while Sajilo is running, so removal may lag if the server is asleep. Sharing ends after 2 hours at most.</li><li>${T("Stop any time. Leaving this page, hiding the tab or going offline pauses it.")}</li></ul>
      <label class="consent"><input type="checkbox"><span>${T("I agree to share my live location for this job.")}</span></label><div data-msg></div>
      <button type="button" class="btn sm" data-trk-start="${id}" ${other ? "disabled" : ""}>${T("Start sharing")}</button>${other ? `<small class="muted"> ${T("You are sharing for another job.")}</small>` : ""}</div></details>`;
  }
  function renderPanel(id) {
    const el = document.querySelector(`[data-trk="${id}"]`); if (!el) return;
    el.innerHTML = panelInner(id); icons_(); bindPanel(el);
  }
  function bindPanel(el) {
    const id = Number(el.dataset.trk);
    const st = $("[data-trk-start]", el); if (st) st.onclick = () => startShare(id, el);
    const sp = $("[data-trk-stop]", el); if (sp) sp.onclick = () => stopShare(id);
  }
  const providerPanel = (b) => b.status === "Accepted" ? `<div class="trk" data-trk="${b.id}">${panelInner(b.id)}</div>` : "";
  function providerSync(list) {
    if (share) {
      const b = list.find((x) => x.id === share.id);
      if (!b || b.status !== "Accepted") endLocal(b && b.status === "Completed" ? T("Job completed. Sharing ended.") : T("This job is no longer Accepted. Sharing ended."));
    }
    document.querySelectorAll("[data-trk]").forEach(bindPanel);
  }
  document.addEventListener("visibilitychange", () => { if (document.hidden && share) pauseShare("paused", T("Paused because this tab was hidden. Tap Share again when you are back.")); });
  window.addEventListener("offline", () => { if (share) pauseShare("paused", T("Paused because your device went offline. Tap Share again once you are connected.")); });
  window.addEventListener("pagehide", () => { if (share) pauseShare("paused", T("Paused because the page closed.")); });

  /* ---------- lifecycle ---------- */
  function leave() {
    if (share) pauseShare("paused", T("Paused because you left the provider desk. Tap Share again to resume."));
    [...viewers.keys()].forEach(stopViewer);
    mbusy = false;
  }
  function reset() { epoch++; ownSel = null; leave(); Object.keys(notes).forEach((k) => delete notes[k]); M = null; }

  return { slotPicker, alertsPage, schedulePage, watchTracking, stopViewer, ownerTracking, providerPanel, providerSync, leave, reset, todayIST };
};
