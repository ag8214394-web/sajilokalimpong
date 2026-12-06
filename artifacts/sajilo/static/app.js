(() => {
const I = window.SajiloI18n, T = I.T, TM = I.TM, orig = I.orig;
const API = "/sajilo-api";
const WA = "https://wa.me/919641272924";
const S = { user: null, csrf: "", categories: [], locations: [], categoriesFull: false };
const $ = (s, r = document) => r.querySelector(s);
const app = $("#app");
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icons = ["wrench", "hammer", "car", "zap", "snowflake", "paintbrush", "sparkles", "settings"];
const ic = (n) => `<i data-lucide="${esc(icons.includes(n) ? n : "wrench")}" aria-hidden="true"></i>`;
const catIco = (c) => c && c.image_version != null ? `<img class="cat-img" src="${API}/categories/${c.id}/image?v=${c.image_version}" alt="" loading="lazy">` : ic((c || {}).icon);
const PH = "+91 3552-355627", TEL = "tel:+913552355627";
const LOCATION = "Kalimpong, West Bengal, India";
const inr = (n) => new Intl.NumberFormat(I.locale(), { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(Number(n || 0));
const fmt = (d) => new Date(d).toLocaleString(I.locale(), { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata" });
const membershipDate = (d) => d ? new Date(d + "T12:00:00+05:30").toLocaleDateString(I.locale(), { timeZone: "Asia/Kolkata" }) : "";
let formDirty = false, shownLang = I.active;
let refresher = null, maps = [], busy = false, authRedirecting = false;

async function api(path, opts = {}, csrfRetried = false) {
  const o = { credentials: "same-origin", method: opts.method || "GET", headers: {} };
  if (o.method !== "GET") {
    o.headers["Content-Type"] = opts.contentType || "application/json";
    o.headers["X-CSRF-Token"] = S.csrf;
    o.body = opts.rawBody !== undefined ? opts.rawBody : JSON.stringify(opts.body || {});
  }
  let r;
  try { r = await fetch(API + path, o); } catch { throw new Error(T("Network problem. Check your connection and try again.")); }
  let j = {};
  try { j = await r.json(); } catch {}
  if (!r.ok) {
    if (r.status === 403 && j.error === "Your session expired. Refresh the page and try again." && o.method !== "GET") {
      if (csrfRetried) throw new Error(T("Your changes are still on this page, but the security token could not be refreshed. Please sign in again."));
      const previous = S.user ? { id: S.user.id, role: S.user.role } : null;
      let refreshed;
      try { refreshed = await api("/session", {}, true); }
      catch { throw new Error(T("Could not refresh your sign-in. Check your connection and try again; your form is still open.")); }
      S.csrf = refreshed.csrf;
      const sameAccount = previous
        ? refreshed.user && refreshed.user.id === previous.id && refreshed.user.role === previous.role
        : !refreshed.user;
      if (sameAccount) {
        S.user = refreshed.user;
        renderNav();
        return api(path, opts, true);
      }
      S.user = refreshed.user;
      C.reset(); R.reset();
      renderNav();
      if (refreshed.user) await route();
      else forceLogin();
      throw new Error(refreshed.user
        ? T("The signed-in account changed in another tab. Review the page before saving again.")
        : T("Your login expired. Please sign in again."));
    }
    if (r.status === 401 && S.user) {
      forceLogin();
      throw new Error(T("Your login expired. Please sign in again."));
    }
    throw new Error(j.error || j.message || T("Something went wrong ({status}).", { status: r.status }));
  }
  return j;
}
let razorpayScriptPromise;
function loadRazorpayCheckout() {
  if (window.Razorpay) return Promise.resolve();
  if (!razorpayScriptPromise) razorpayScriptPromise = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "https://checkout.razorpay.com/v1/checkout.js";
    script.onload = () => resolve();
    script.onerror = () => { razorpayScriptPromise = null; reject(new Error(T("Razorpay checkout could not load. Check your connection and try again."))); };
    document.head.appendChild(script);
  });
  return razorpayScriptPromise;
}
async function startRazorpayPayment(orderPath, orderBody, afterPaid, opts = {}) {
  if (busy) return "busy";
  const fail = (m) => (opts.onError ? opts.onError(m) : toast(m));
  busy = true;
  let order;
  try {
    order = await api(orderPath, { method: "POST", body: orderBody });
  } catch (error) {
    busy = false; fail(error.message); return "error";
  }
  busy = false;
  // Fully covered by credits: settled server-side. Never load or open Razorpay.
  if (order.zero_cash || order.status === "paid") {
    try { await afterPaid(order); } catch (error) { toast(error.message); }
    return "paid";
  }
  if (!(Number(order.amount) > 0)) { fail(T("There is no cash amount to charge. Refresh the page to see this booking's status.")); return "error"; }
  if (opts.review && !(await opts.review(order))) return "cancelled";
  busy = true;
  try { await loadRazorpayCheckout(); } catch (error) { busy = false; fail(error.message); return "error"; }
  busy = false;
  const checkout = new window.Razorpay({
    key: order.key_id,
    amount: order.amount,
    currency: order.currency,
    name: "Sajilo",
    description: order.description,
    order_id: order.order_id,
    prefill: order.prefill,
    theme: { color: "#a11f3a" },
    modal: { ondismiss: () => { if (Number(order.credit_paise) > 0) toast(T("Payment window closed. Held credits return to your balance within 15 minutes.")); } },
    handler: async (response) => {
      if (busy) return;
      busy = true;
      try {
        const verified = await api("/payments/verify", {
          method: "POST",
          body: { payment_ref: order.payment_ref, ...response },
        });
        if (verified.status !== "paid") throw new Error(verified.message || T("Payment needs Sajilo owner review."));
        toast(T("Payment confirmed."));
        await afterPaid();
      } catch (error) {
        toast(error.message);
      } finally {
        busy = false;
      }
    },
  });
  checkout.on("payment.failed", () => toast(T("Payment failed. You can try again.") + (Number(order.credit_paise) > 0 ? " " + T("Any held credits return within 15 minutes.") : "")));
  checkout.open();
  return "checkout";
}
async function loadSession() {
  const previousId = S.user?.id ?? null;
  const j = await api("/session");
  S.user = j.user; S.csrf = j.csrf;
  if ((S.user?.id ?? null) !== previousId) {
    S.categories = []; S.locations = []; S.categoriesFull = false;
    C.reset(); R.reset();
  }
  renderNav();
}
let sessionRefreshing = false;
async function refreshSession() {
  if (!S.user || sessionRefreshing || document.hidden) return;
  sessionRefreshing = true;
  try {
    const previous = { id: S.user.id, role: S.user.role };
    const fresh = await api("/session");
    S.csrf = fresh.csrf;
    if (fresh.user && fresh.user.id === previous.id && fresh.user.role === previous.role) {
      S.user = fresh.user;
      return;
    }
    if (!fresh.user) {
      // Keep the current page and its edits visible; the next write will explain that sign-in is needed.
      return;
    }
    S.user = fresh.user;
    C.reset(); R.reset();
    renderNav();
    refresher = null;
    await route();
  } catch {
    // Temporary network failures should not interrupt an edit in progress.
  } finally {
    sessionRefreshing = false;
  }
}
function toast(m) { const t = $("#toast"); t.textContent = TM(m); t.classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), 3500); }
function icons_() { if (window.lucide) lucide.createIcons(); }
function show(html) {
  // Navigation is the safe point to release a deliberately held form/dialog
  // language. Keep the form and consent intact until this new screen is drawn.
  if (I.held) { I.release(); langNote(""); }
  formDirty = false; killMaps(); app.innerHTML = html; shownLang = I.active; icons_();
}
function killMaps() { maps.forEach((m) => m.remove()); maps = []; }
function errBox(m) { return `<div class="err" role="alert"><i data-lucide="triangle-alert"></i> ${esc(TM(m))}</div>`; }
function retry(m, fn) { show(`<div class="wrap section"><div class="empty">${"<div class='ico'><i data-lucide='cloud-off'></i></div>"}<h2>${T("That did not load")}</h2><p>${esc(TM(m))}</p><button class="btn" id="retry">${T("Try again")}</button></div></div>`); $("#retry").onclick = fn; }
function skeleton() { show(`<div class="wrap section"><div class="list"><div class="skel"></div><div class="skel"></div><div class="skel"></div></div></div>`); }

function renderNav() {
  const u = S.user, p = location.pathname;
  const a = (h, t, c = "") => `<a href="${h}" data-link class="${c} ${p === h ? "on" : ""}">${t}</a>`;
  let h = "";
  if (!u) h = a("/login", T("Log in")) + a("/signup", T("Sign up"), "cta") + a("/provider/login", T("For providers")) + a("/contact", T("Contact us")) + a("/cancellation-refunds", T("Cancellation &amp; refunds"));
  else {
    if (u.role === "customer") h = a("/home", T("Home")) + a("/services", T("Services")) + a("/book", T("Book a job")) + a("/dashboard", T("My bookings")) + a("/alerts", T("Alerts")) + a("/favorites", T("Saved")) + a("/rewards", T("Rewards")) + a("/profile", T("Profile")) + a("/contact", T("Contact us"));
    if (u.role === "provider") h = a("/services", T("Services")) + a("/provider/dashboard", T("Provider desk")) + a("/schedule", T("Schedule")) + a("/contact", T("Contact us"));
    if (u.role === "admin") h = a("/owner-admin", "Manage") + (u.must_change_password ? "" : a("/schedule", T("Schedule")) + a("/rewards-settings", T("Rewards")));
    h += `<button id="logout">${T("Log out")}</button>`;
  }
  h += `<a href="${TEL}" class="callnav" aria-label="Call Sajilo help line ${PH}"><i data-lucide="phone"></i> ${PH}</a>`;
  $("#nav").innerHTML = h; icons_();
  const l = $("#logout"); if (l) l.onclick = logout;
}
function forceLogin() {
  const current = location.pathname;
  const role = S.user?.role;
  const target = current === "/owner-admin" || current === "/rewards-settings" || (current === "/schedule" && role === "admin") ? "/owner-admin"
    : current === "/provider/dashboard" || current === "/provider/login" || (current === "/schedule" && role === "provider") ? "/provider/login" : "/login";
  authRedirecting = true;
  S.user = null; S.categories = []; S.locations = []; S.categoriesFull = false; refresher = null;
  C.reset(); R.reset();
  history.replaceState({}, "", target);
  renderNav();
  document.title = (target === "/owner-admin" ? "Owner sign in" : target === "/provider/login" ? T("Provider login") : T("Sign in")) + " — Sajilo";
  if (target === "/owner-admin") owner();
  else authPage(target === "/provider/login" ? "provider" : "customer", "login");
}
async function logout() {
  try { const wasAdmin = S.user.role === "admin"; await api("/auth/logout", { method: "POST" }); await loadSession(); go(wasAdmin ? "/" : "/"); toast(T("Logged out.")); } catch (e) { toast(e.message); }
}

function go(path) { history.pushState({}, "", path); route(); }
document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-link]");
  if (a && !e.metaKey && !e.ctrlKey && a.target !== "_blank") { e.preventDefault(); go(a.getAttribute("href")); }
});
window.addEventListener("popstate", route);
$("#menuBtn").onclick = () => { const n = $("#nav"); const o = n.classList.toggle("open"); $("#menuBtn").setAttribute("aria-expanded", o); };

async function ensureRef() {
  if (!S.user) throw new Error(T("Sign in to view services."));
  if (!S.categoriesFull) { S.categories = await api("/categories"); S.categoriesFull = true; }
  if (!S.locations.length) S.locations = await api("/locations");
  if (S.user.role === "customer") await C.loadFav(true);
}
async function ensureApplicationCategories() {
  if (!S.categories.length || S.categoriesFull) {
    S.categories = await api("/provider/application-categories");
    S.categoriesFull = false;
  }
}
const cityOpts = (sel = "", any = T("Any city")) => `<option value="">${any}</option>` + S.locations.map((c) => `<option ${c === sel ? "selected" : ""}>${esc(c)}</option>`).join("");
const catOpts = (sel = "", any = T("All services")) => `<option value="">${any}</option>` + S.categories.map((c) => `<option value="${c.id}" ${String(c.id) === String(sel) ? "selected" : ""}>${esc(c.name)}</option>`).join("");
const cityList = () => `<datalist id="cities">${[...new Set([LOCATION, ...S.locations])].map((c) => `<option value="${esc(c)}">`).join("")}</datalist>`;

/* guard + routing */
const routes = {
  "/": home, "/home": home, "/contact": contactPage, "/cancellation-refunds": policyPage, "/services": services, "/book": book, "/login": () => authPage("customer", "login"), "/signup": () => authPage("customer", "signup"),
  "/dashboard": dashboard, "/provider/login": () => authPage("provider", "login"), "/provider/register": async () => { await ensureApplicationCategories(); await providerApplicationPage(); },
  "/provider/dashboard": providerDash, "/profile": () => C.profilePage(), "/favorites": () => C.favoritesPage(), "/owner-admin": owner, "/schedule": () => SJ.schedulePage(), "/alerts": () => SJ.alertsPage(), "/forgot-password": () => resetPage("customer"), "/provider/forgot-password": () => resetPage("provider"), "/owner-admin/recover": recoverPage, "/rewards": () => R.rewardsPage(), "/rewards-settings": () => R.settingsPage(),
};
const PUBLIC_AUTH_PAGES = new Set(["/login", "/signup", "/provider/login", "/provider/register", "/forgot-password", "/provider/forgot-password", "/owner-admin", "/owner-admin/recover", "/contact", "/cancellation-refunds"]);
function dashboardPath(user = S.user) {
  return user?.role === "admin" ? "/owner-admin" : user?.role === "provider" ? "/provider/dashboard" : "/dashboard";
}
async function route() {
  I.release(); langNote("");
  authRedirecting = false;
  refresher = null; $("#nav").classList.remove("open");
  C.leave(); R.leave();
  const p = location.pathname.replace(/\/+$/, "") || "/";
  const ownerTool = p === "/owner-admin" || p === "/owner-admin/recover" || p === "/rewards-settings" || (p === "/schedule" && S.user?.role === "admin");
  I.setForcedEnglish(ownerTool);
  langNote(ownerTool ? I.TU("Owner tools are shown in English only.") : "");
  renderNav();
  if (!S.user && !PUBLIC_AUTH_PAGES.has(p)) {
    history.replaceState({}, "", "/login");
    document.title = T("Sign in") + " — Sajilo";
    return authPage("customer", "login");
  }
  if (S.user && p === "/") {
    history.replaceState({}, "", dashboardPath());
    return route();
  }
  skeleton();
  const f = routes[p];
  const pageNamesEn = {"/":"Trusted local help in Kalimpong", "/home":"Local help in Kalimpong", "/contact":"Contact us", "/cancellation-refunds":"Cancellation and refunds", "/services":"Find local services", "/book":"Book a service", "/login":"Customer login", "/signup":"Create a customer account", "/dashboard":"My bookings", "/profile":"My profile", "/favorites":"Saved services and providers", "/provider/login":"Provider login", "/provider/register":"Become a provider", "/provider/dashboard":"Assigned jobs", "/owner-admin":"Owner portal", "/schedule":"Schedule", "/alerts":"Alerts", "/rewards":"Rewards and credits", "/rewards-settings":"Referral rewards settings"};
  document.title = T(pageNamesEn[p] || "Page not found") + " — Sajilo";
  if (!f) return show(`<div class="wrap section"><div class="empty"><div class="ico"><i data-lucide="map-pin-off"></i></div><h2>${T("Wrong turn")}</h2><p>${T("This page does not exist.")}</p><a class="btn" href="/" data-link>${T("Back home")}</a></div></div>`);
  try { await f(); } catch (e) { if (!authRedirecting) retry(e.message, route); }
  const hs = location.hash && document.getElementById(location.hash.slice(1));
  if (hs) { hs.scrollIntoView(); hs.focus({ preventScroll: true }); } else { window.scrollTo(0, 0); app.focus({ preventScroll: true }); }
}

/* HOME */
const FAQ = [
  ["How do I book a service?", "Pick a service, choose a date and time, add your address and drop a pin on the map. You can name a preferred provider or let Sajilo match one for you."],
  ["How do bookings get approved?", "The Sajilo owner reviews each request, enters the final price and approves it with a provider who has been approved for that service. Follow the status on My bookings: Pending Quote, Approved, Accepted, Completed or Cancelled."],
  ["What does Owner-approved mean?", "A provider applied on Sajilo and the Sajilo owner reviewed the details they submitted and approved them for one trade. It is not a police, background or identity verification, and it is not a guarantee of workmanship."],
  ["How is the price decided?", "Sajilo reviews your request and shares the final price before payment. You can pay only after that price is approved, using the secure Razorpay link sent for your booking."],
  ["Where do ratings come from?", "Only customers whose booking was marked Completed can rate it. Providers without any such ratings show No reviews yet. Sajilo does not add or edit reviews."],
  ["Can I cancel a booking?", "Yes. From My bookings you can cancel while it is Pending Quote, Pending, Approved or Accepted. Completed or already cancelled bookings cannot be cancelled. Cancelling does not automatically issue a refund."],
  ["What about refunds?", "Refund amounts, fees and timelines are not published. Before paying, and after any cancellation, message the Sajilo team on WhatsApp with your booking reference and payment ID so they can tell you whether a refund applies, how much and when."],
  ["Who can see my details?", "Your name, phone, address and pin are visible to the Sajilo owner and the approved provider assigned to your booking."],
];
const faqHtml = () => `<div class="faq">${FAQ.map(([q, a]) => `<details><summary>${T(q)}</summary><p>${T(a)}</p></details>`).join("")}</div>`;
const howItWorks = () => `<section class="section wrap" id="how" aria-labelledby="how-h"><p class="eyebrow" style="color:var(--red)">${T("Guide")}</p><h2 id="how-h">${T("How Sajilo works")}</h2><ol class="steps"><li><h3>${T("Pick a service")}</h3><p class="muted">${T("Search by trade or name, or tap a category to open the booking form for it.")}</p></li><li><h3>${T("Drop your pin")}</h3><p class="muted">${T("Add your address, time and an exact map pin so the provider can find your door.")}</p></li><li><h3>${T("Review your quote")}</h3><p class="muted">${T("Sajilo reviews your request, approves the final price and sends you a secure Razorpay payment link.")}</p></li><li><h3>${T("Work, then confirm")}</h3><p class="muted">${T("Share your completion code only once the job is done. Then rate the work.")}</p></li></ol></section>`;
const trustRow = () => `<ul class="trust-row" aria-label="${T("What you can rely on")}"><li><i data-lucide="badge-check"></i><span><strong>${T("Owner-approved providers")}</strong> ${T("Reviewed by the Sajilo owner before listing")}</span></li><li><i data-lucide="star"></i><span><strong>${T("Real reviews only")}</strong> ${T("From completed bookings, never added by us")}</span></li><li><i data-lucide="activity"></i><span><strong>${T("Track every booking")}</strong> ${T("Status from request to completion")}</span></li><li><i data-lucide="message-circle"></i><span><strong>${T("Local support")}</strong> ${T("Phone and WhatsApp with a person in Kalimpong")}</span></li></ul>`;
function support() {
  return `${howItWorks()}<section class="section wrap" id="support" tabindex="-1"><div class="support-grid"><div><p class="eyebrow" style="color:var(--red)">${T("Questions")}</p><h2>${T("Frequently asked")}</h2><p class="muted">${T("Still unsure? Talk to the Sajilo team in Kalimpong.")}</p>
  <a class="call-card" href="${TEL}"><span class="ico"><i data-lucide="phone-call"></i></span><span><small>${T("Sajilo help line")}</small><strong>${PH}</strong></span></a>
  <div class="actions"><a class="btn alt sm" href="/contact" data-link><i data-lucide="life-buoy"></i> ${T("Contact us")}</a><a class="btn alt sm" href="/cancellation-refunds" data-link><i data-lucide="file-text"></i> ${T("Cancellation &amp; refunds")}</a></div></div>${faqHtml()}</div></section>`;
}
function catCard(c) {
  return `<div class="cat-cell reveal" data-cat="${c.id}" data-name="${esc(c.name.toLowerCase() + " " + (c.description || "").toLowerCase())}">${C.saveSvcBtn(c)}<a class="card cat-card" href="/book?category_id=${c.id}" data-link data-cat="${c.id}" data-name="${esc(c.name.toLowerCase() + " " + (c.description || "").toLowerCase())}"><div class="ico">${catIco(c)}</div><h3>${esc(c.name)}</h3><p class="muted">${orig(esc(c.description))}</p><span class="avail-hint"><i data-lucide="calendar-search"></i> ${T("Choose a date to check availability")}</span><span class="cat-go">${T("Book this")} <i data-lucide="arrow-right"></i></span></a></div>`;
}
const searchForm = (id, q = "", city = LOCATION) => `<form class="search big" id="${id}" role="search" aria-label="${T("Search services")}"><label class="sr-only" for="${id}q">${T("Service or provider name")}</label><span class="s-ico"><i data-lucide="search"></i></span><input id="${id}q" type="search" value="${esc(q)}" placeholder="${T("Plumber, electrician, a name...")}" autocomplete="off"><label class="sr-only" for="${id}c">${T("Location")}</label><span class="s-ico"><i data-lucide="map-pin"></i></span><input id="${id}c" list="cities" value="${esc(city)}" autocomplete="off">${cityList()}<button class="btn" type="submit">${T("Search")}</button></form>`;
const bindSearch = (id) => { $("#" + id).onsubmit = (e) => { e.preventDefault(); const p = new URLSearchParams(); const q = $("#" + id + "q").value.trim(), c = $("#" + id + "c").value.trim(); if (q) p.set("q", q); if (c) p.set("city", c); go("/services" + (p.toString() ? "?" + p : "")); }; };
const catGrid = () => S.categories.length ? S.categories.map(catCard).join("") : `<div class="empty" style="grid-column:1/-1"><div class="ico"><i data-lucide="layout-grid"></i></div><h3>${T("Services are being set up")}</h3><p>${T("Categories will appear here once the owner adds them. Call the help line meanwhile.")}</p></div>`;
async function home() {
  await ensureRef();
  show(`<section class="hero"><div class="wrap"><p class="eyebrow">Local help in ${LOCATION}</p><h1>${T("The right hands,")}<br><em>${T("one lane away.")}</em></h1>
  <p class="lead">${T("Plumbers, electricians, painters and cleaners from your own town, each approved by the Sajilo owner. Track every booking from request to completion.")}</p>
  ${searchForm("hs")}</div></section>
  <section class="wrap trust-wrap">${trustRow()}</section>
  <section class="section wrap"><h2>${T("What do you need done?")}</h2><p class="muted">${T("Tap a service to request a booking. Sajilo reviews the request and shares the final price before payment.")}</p><div class="grid">${catGrid()}</div></section>
  ${support()}<section class="section wrap"><div class="band"><div><h2>${T("Need to change plans?")}</h2><p style="margin:0;color:#e9dcc3">${T("Read what cancellation does today, and how refunds are handled.")}</p></div><a class="btn gold" href="/cancellation-refunds" data-link>${T("Cancellation &amp; refunds")}</a></div></section>`);
  bindSearch("hs");
}
const waLink = (t) => WA + "?text=" + encodeURIComponent(t);
function contactPage() {
  show(`<div class="wrap page-head"><p class="eyebrow" style="color:var(--red)">${T("Support")}</p><h1 style="font-size:clamp(2rem,5vw,3.2rem)">${T("Contact the Sajilo team")}</h1><p class="muted lead-sm">${T("Real people in Kalimpong, West Bengal. Messages and calls are answered by the team as they are able; this is not an automated or round-the-clock service.")}</p></div>
  <div class="wrap contact-grid">
  <a class="contact-card wa" href="${waLink("Hello Sajilo, I need help. Booking reference (if any): ")}" target="_blank" rel="noopener noreferrer"><span class="ico"><i data-lucide="message-circle"></i></span><span><small>${T("WhatsApp the team directly")}</small><strong>+91 96412 72924</strong><em>${T("Opens WhatsApp. Not an in-app chat.")}</em></span></a>
  <a class="contact-card" href="${TEL}"><span class="ico"><i data-lucide="phone-call"></i></span><span><small>${T("Help line")}</small><strong>${PH}</strong><em>${T("Tap to call.")}</em></span></a>
  <section class="card"><h2 style="font-size:1.4rem">${T("Make it quick to help you")}</h2><ul class="checklist"><li><i data-lucide="hash"></i> ${T("Your booking reference from My bookings")}</li><li><i data-lucide="credit-card"></i> ${T("Razorpay payment ID, for any payment or refund question")}</li><li><i data-lucide="phone"></i> ${T("The mobile number on your account")}</li><li><i data-lucide="map-pin"></i> ${T("Your area in Kalimpong")}</li></ul><p class="muted" style="margin:0">${T("Never share your password with anyone. Share your completion code only with your assigned provider after the job is finished.")}</p></section>
  <section class="card"><h2 style="font-size:1.4rem">${T("What support can do")}</h2><p>${T("Explain a booking status, help with a cancellation, check a payment, or pass a concern to the owner. Support is assistance, not a warranty or guarantee on the work.")}</p><a class="btn alt sm" href="/cancellation-refunds" data-link>${T("Cancellation &amp; refunds")}</a></section></div>`);
}
function policyPage() {
  show(`<div class="wrap page-head"><p class="eyebrow" style="color:var(--red)">${T("Policy")}</p><h1 style="font-size:clamp(2rem,5vw,3.2rem)">${T("Cancellation &amp; refunds")}</h1><p class="muted lead-sm">${T("What Sajilo does today, and what is not yet specified. Read this before paying.")}</p></div>
  <div class="wrap policy">
  <section class="card pol ok"><span class="tag"><i data-lucide="circle-check"></i> ${T("Current behaviour")}</span><h2>${T("Cancelling a booking")}</h2><ul><li>Customers can cancel from <strong>${T("My bookings")}</strong> while a booking is <strong>${T("Pending Quote")}</strong>, <strong>${T("Pending")}</strong>, <strong>${T("Approved")}</strong> or <strong>${T("Accepted")}</strong>.</li><li><strong>${T("Completed")}</strong> and already <strong>${T("Cancelled")}</strong> bookings cannot be cancelled.</li><li>${T("An assigned provider or the Sajilo owner may also cancel a booking; it then shows as Cancelled in your list.")}</li><li><strong>${T("Cancelling does not automatically issue a refund.")}</strong></li></ul></section>
  <section class="card pol warn"><span class="tag"><i data-lucide="circle-help"></i> ${T("Confirm with support")}</span><h2>${T("Refunds, fees and guarantees")}</h2><ul><li>${T("Refund amounts, cancellation fees and refund timelines have not yet been published. Confirm the terms with Sajilo before paying.")}</li><li>${T("Workmanship guarantee or warranty terms have not been published. Do not assume a guarantee; ask the team before booking.")}</li><li>${T("Provider approval is a review by the owner, not a background or identity check.")}</li><li>${T("Help from support is assistance, not a warranty.")}</li></ul></section>
  <section class="card pol"><span class="tag"><i data-lucide="message-circle"></i> ${T("What to do")}</span><h2>${T("Before you pay, or after cancelling")}</h2><p>Message the Sajilo team on WhatsApp with your <strong>booking reference</strong> and, if you have paid, your <strong>Razorpay payment ID</strong>. The team will tell you whether a refund applies, the amount and the timing for your case.</p><div class="actions"><a class="btn" href="${waLink("Hello Sajilo, refund / cancellation question. Booking reference: , Payment ID: ")}" target="_blank" rel="noopener noreferrer"><i data-lucide="message-circle"></i> WhatsApp +91 96412 72924</a><a class="btn alt" href="/contact" data-link>${T("All contact options")}</a></div></section></div>`);
}

/* SERVICES */
async function services() {
  await ensureRef();
  const q = new URLSearchParams(location.search);
  show(`<div class="wrap page-head"><h1 style="font-size:clamp(2rem,5vw,3.2rem)">${T("Services &amp; providers")}</h1><p class="muted">${T("Search owner-approved local tradespeople by service, name or location. Tap a service to book it.")}</p>
  <form class="filters" id="f" role="search"><div><label for="q">${T("Search")}</label><input id="q" type="search" value="${esc(q.get("q") || "")}" placeholder="${T("Service or provider name")}"></div>
  <div><label for="city">${T("Location")}</label><input id="city" list="cities" value="${esc(q.get("city") || "")}" placeholder="${LOCATION}">${cityList()}</div>
  <div><label for="cat">${T("Service")}</label><select id="cat">${catOpts(q.get("category_id"))}</select></div></form>
  <div class="grid" id="cats">${catGrid()}</div><p class="muted" id="catsEmpty" hidden role="status">${T("No service names match this search. Providers matching it are listed below.")}</p></div>
  <div class="wrap section"><h2>${T("Owner-approved providers")}</h2><p class="muted" id="pcount" role="status"></p><div id="plist" class="grid"></div></div>${support()}`);
  let t, seq = 0;
  const filterCats = () => {
    const term = $("#q").value.trim().toLowerCase(), cat = $("#cat").value; let n = 0;
    app.querySelectorAll("#cats .cat-cell").forEach((el) => { const vis = (!cat || el.dataset.cat === cat) && (!term || el.dataset.name.includes(term)); el.hidden = !vis; if (vis) n++; });
    const e = $("#catsEmpty"); if (e) e.hidden = n > 0 || !S.categories.length;
  };
  const load = async () => {
    const my = ++seq; filterCats();
    const p = new URLSearchParams(); const v = (id) => $(id).value.trim();
    if (v("#q")) p.set("q", v("#q")); if (v("#city")) p.set("city", v("#city")); if (v("#cat")) p.set("category_id", v("#cat"));
    history.replaceState({}, "", "/services" + (p.toString() ? "?" + p : ""));
    const box = $("#plist"); box.innerHTML = `<div class="skel"></div>`;
    try {
      const list = await api("/providers?" + p);
      if (my !== seq || !box.isConnected) return;
      $("#pcount").textContent = list.length ? list.length + " provider" + (list.length > 1 ? "s" : "") + " found" : "";
      if (!list.length) {
        const filtered = p.toString();
        box.innerHTML = `<div class="empty" style="grid-column:1/-1"><div class="ico"><i data-lucide="${filtered ? "search-x" : "users-round"}"></i></div><h3>${filtered ? T("No providers match yet") : T("No providers listed yet")}</h3><p>${filtered ? T("Try another city or service, or clear the filters.") : T("We only list real, owner-approved tradespeople. The first approvals will appear here soon. You can still place a booking and our team will find you a match.")}</p><div class="actions" style="justify-content:center"><a class="btn" href="/book" data-link>${T("Book a job")}</a><a class="btn alt" href="/provider/register" data-link>${T("Join as provider")}</a></div></div>`;
       } else box.innerHTML = list.map((x) => `<article class="card prov-card">${C.saveProvBtn(x)}${x.profile_photo ? `<img src="${photoUrl(x.profile_photo)}" alt="${esc(x.name)}" lang="" width="72" height="72" loading="lazy" style="width:72px;height:72px;border-radius:50%;object-fit:cover">` : `<div class="ico">${catIco(S.categories.find((c) => c.id === x.category_id))}</div>`}<h3>${orig(esc(x.name))}</h3><p class="pbadges"><span class="okbadge" title="${T("Approved by the Sajilo owner after reviewing submitted details. Not a background or identity check.")}"><i data-lucide="badge-check"></i> ${T("Owner-approved")}</span>${x.membership_active ? ` <span class="badge s-Completed" style="font-size:.7rem">${T("Member")}</span>` : ""}</p><p class="muted">${orig(esc(x.category_name))} · ${orig(esc(x.city))}<br>${T("{n} years experience", { n: Number(x.experience) })}<br>${Number(x.rating_count) > 0 && x.avg_rating != null ? `<span class="rating"><i data-lucide="star"></i> <strong>${Number(x.avg_rating).toFixed(1)}</strong> / 5</span> ${T("{n} completed-job reviews", { n: Number(x.rating_count) })}` : T("No reviews yet")}</p><p>${orig(esc(x.bio))}</p>${(x.work_photos || []).length ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px">${x.work_photos.map((id) => `<a href="${photoUrl(id)}" target="_blank" rel="noopener"><img src="${photoUrl(id)}" alt="${esc(T("Work by {name}", { name: x.name }))}" lang="" width="64" height="64" loading="lazy" style="width:64px;height:64px;border-radius:8px;object-fit:cover"></a>`).join("")}</div>` : ""}<a class="btn sm" href="/book?provider_id=${x.id}&category_id=${x.category_id}" data-link>${T("Book")} ${orig(esc(x.name.split(" ")[0]))}</a><p class="avail-hint" style="margin:8px 0 0"><i data-lucide="calendar-search"></i> ${T("Choose a date to check availability")}</p></article>`).join("");
    } catch (e) { if (my !== seq || !box.isConnected) return; box.innerHTML = `<div style="grid-column:1/-1">${errBox(e.message)}<button class="btn" id="r2">${T("Retry")}</button></div>`; $("#r2").onclick = load; }
    icons_();
  };
  $("#f").onsubmit = (e) => e.preventDefault();
  $("#f").addEventListener("input", () => { seq++; filterCats(); clearTimeout(t); t = setTimeout(() => $("#f") && load(), 300); });
  load();
}

/* AUTH */
function authPage(role, mode) {
  const prov = role === "provider", signup = mode === "signup";
  const title = prov ? (signup ? T("Apply as a provider") : T("Provider log in")) : signup ? T("Create your account") : T("Welcome back");
  const alt = prov ? (signup ? `Already approved? <a href="/provider/login" data-link>${T("Log in")}</a>` : `New here? <a href="/provider/register" data-link>${T("Apply to join")}</a>`) : signup ? `Have an account? <a href="/login" data-link>${T("Log in")}</a>` : `New to Sajilo? <a href="/signup" data-link>${T("Sign up")}</a>`;
  const extra = prov && signup ? `<div class="row2"><div class="field"><label for="city">${T("Location")}</label><input id="city" list="cities" value="${LOCATION}" required>${cityList()}</div><div class="field"><label for="cat">${T("Your trade")}</label><select id="cat" required>${catOpts("", T("Choose a trade"))}</select></div></div>
  <div class="field"><label for="exp">${T("Years of experience")}</label><input id="exp" type="number" min="0" max="60" required></div><div class="field"><label for="bio">${T("About your work")}</label><textarea id="bio" rows="3"></textarea></div>
  <div class="field"><label for="provider-id-type">${T("Government ID type")}</label><select id="provider-id-type" required><option value="masked_aadhaar">${T("Masked Aadhaar")}</option><option value="government_id">${T("Another government ID")}</option></select></div>
  <div class="field"><label for="provider-id-file">${T("Upload identity document")}</label><input id="provider-id-file" type="file" accept="application/pdf,image/jpeg,image/png" required><small class="muted">${T("PDF, JPEG or PNG, up to 5 MB.")}</small></div>
  <div class="note">${T("Upload a masked Aadhaar only, or choose another government ID. Do not upload Aadhaar OTPs or biometrics. Sajilo admins review this document only for your provider application; this is not a government, police or background check. The file is scheduled for deletion 90 days after approval, rejection or a request for a replacement. Draft applications without an uploaded ID are scheduled for deletion after 24 hours; cleanup can be delayed while the server is asleep.")}</div>
  <label class="check-row"><input id="provider-id-consent" type="checkbox" required> <span>${T("I consent to Sajilo securely storing this document for application review, limited admin access, and deletion under the privacy policy.")} <a href="/privacy-policy" target="_blank" rel="noopener">${T("Privacy Policy")}</a></span></label>` : "";
  show(`<div class="auth card" style="padding:28px"><p class="eyebrow" style="color:var(--red)">${prov ? T("Sajilo for providers") : "Sajilo"}</p><h1 style="font-size:2.2rem">${title}</h1>${prov && signup ? `<div class="note">${T("Applications are reviewed by our team. You can log in once approved.")}</div>` : ""}<div id="msg"></div>
  <form id="af" novalidate>${signup ? `<div class="field"><label for="name">${T("Full name")}</label><input id="name" autocomplete="name" required></div><div class="field"><label for="mobile">${T("Mobile number")}</label><input id="mobile" type="tel" autocomplete="tel" placeholder="98XXXXXXXX" required></div>` : ""}
  ${signup ? `<div class="field"><label for="email">Email${prov ? "" : " (optional)"}</label><input id="email" type="email" autocomplete="email" ${prov ? "required" : ""}></div>` : `<div class="field"><label for="email">${T("Mobile number or email")}</label><input id="email" type="text" autocomplete="username" placeholder="98XXXXXXXX" required></div>`}
  <div class="field"><label for="pw">${T("Password")}</label><input id="pw" type="password" autocomplete="${signup ? "new-password" : "current-password"}" required></div>${extra}
    ${signup && !prov ? R.signupHtml() : ""}${signup ? `<p class="muted">${T("Read our")} <a href="/privacy-policy">${T("Privacy Policy")}</a> ${T("to understand how we use your account and service details.")}</p>` : ""}
    <button class="btn" style="width:100%" type="submit">${signup ? (prov ? T("Submit application") : T("Create account")) : T("Log in")}</button></form>${signup ? "" : `<p style="margin:12px 0 0"><a href="${prov ? "/provider/forgot-password" : "/forgot-password"}" data-link>${T("Forgot password?")}</a></p>${!prov ? `<p style="margin:8px 0 0"><a href="/owner-admin" data-link>${T("Admin login")}</a></p>` : ""}`}<p style="margin-bottom:0">${alt}</p></div>`);
  if (signup && !prov) R.bindSignup();
  $("#af").onsubmit = async (e) => {
    e.preventDefault(); if (busy) return; const v = (i) => ($("#" + i) ? $("#" + i).value.trim() : "");
    const btn = e.submitter; busy = true; btn.disabled = true; $("#msg").innerHTML = "";
    try {
      let body;
      if (signup) { body = { name: v("name"), email: v("email"), mobile: v("mobile"), password: $("#pw").value, role }; if (!prov) Object.assign(body, R.signupBody()); if (prov) Object.assign(body, { city: v("city"), category_id: Number(v("cat")), experience: Number(v("exp")), bio: v("bio") }); }
      else body = { identifier: v("email"), password: $("#pw").value, role };
      if (signup && prov) {
        const file = $("#provider-id-file").files[0];
        if (!$("#provider-id-consent").checked) throw new Error(T("Consent to identity-document review is required."));
        if (!file) throw new Error(T("Upload a government ID to submit your application."));
        if (file.size > 5 * 1024 * 1024) throw new Error(T("Choose a document no larger than 5 MB."));
        if (!["application/pdf", "image/jpeg", "image/png"].includes(file.type)) throw new Error(T("Upload a PDF, JPEG or PNG document."));
        const started = await api("/provider-applications", { method: "POST", body: {
          name: v("name"), email: v("email"), mobile: v("mobile"), password: $("#pw").value,
          category_id: Number(v("cat")), city: v("city"), experience: Number(v("exp")),
          bio: v("bio"), identity_consent: true,
        } });
        sessionStorage.setItem("sajilo.provider.application", started.application_token);
        const upload = await api("/provider-applications/upload-url", { method: "POST", body: {
          application_token: started.application_token, size: file.size, content_type: file.type,
          document_type: $("#provider-id-type").value, identity_consent: true,
        } });
        const stored = await fetch(upload.upload_url, { method: "PUT", headers: { "Content-Type": file.type }, body: file, credentials: "omit" });
        if (!stored.ok) throw new Error(T("Private document upload failed. Please resume your application and try again."));
        await api("/provider-applications/submit", { method: "POST", body: {
          application_token: started.application_token, upload_id: upload.upload_id,
        } });
        return providerApplicationPage();
      }
      const r = await api(signup ? "/auth/register" : "/auth/login", { method: "POST", body });
      await loadSession();
      if (signup && prov) return show(`<div class="auth"><div class="empty"><div class="ico"><i data-lucide="clipboard-check"></i></div><h2>${T("Application submitted")}</h2><p>${esc(TM(r.message || T("Our team will review your details. You will be able to log in once approved.")))}</p><a class="btn" href="/" data-link>${T("Back home")}</a></div></div>`);
      toast(signup ? T("Welcome to Sajilo.") : T("Logged in."));
      go(prov ? "/provider/dashboard" : "/dashboard");
    } catch (er) { const resume = prov && signup && sessionStorage.getItem("sajilo.provider.application") ? `<p><a class="btn alt sm" href="/provider/register" data-link>${T("Resume secure application")}</a></p>` : ""; $("#msg").innerHTML = errBox(er.message) + resume; icons_(); } finally { busy = false; btn.disabled = false; }
  };
}

async function providerApplicationPage() {
  const key = "sajilo.provider.application", applicationToken = sessionStorage.getItem(key);
  if (!applicationToken) return authPage("provider", "signup");
  let current;
  try {
    current = await api("/provider-applications/status", { method: "POST", body: { application_token: applicationToken } });
  } catch (error) {
    show(`<div class="auth card"><h1>${T("Provider application")}</h1><div>${errBox(error.message)}</div><p class="muted">${T("If your application was already withdrawn or the draft expired, start a new application.")}</p><button class="btn" type="button" id="newProviderApplication">${T("Start a new application")}</button></div>`);
    $("#newProviderApplication").onclick = () => { sessionStorage.removeItem(key); authPage("provider", "signup"); };
    return;
  }
  const statusLabels = { draft: T("Draft — document upload needed"), submitted: T("Application submitted for review"), needs_resubmission: T("A replacement document is requested"), approved: T("Application approved"), rejected: T("Application not approved") };
  show(`<div class="auth card" style="padding:28px"><p class="eyebrow">${T("Sajilo for providers")}</p><h1>${T("Provider application")}</h1><p><span class="badge">${statusLabels[current.status] || T("Application status")}</span></p>
    ${current.review_reason ? `<div class="note">${T("Owner review note")}: ${orig(esc(current.review_reason))}</div>` : ""}
    ${current.status === "draft" || current.status === "needs_resubmission" ? `<div id="provider-resubmit"></div>` : ""}
    ${current.status === "submitted" ? `<p class="muted">${T("Your identity document is private and can be reviewed only by Sajilo admins. It is not shared with customers or providers.")}</p><button class="btn danger sm" type="button" id="withdrawProviderApplication">${T("Withdraw application and delete ID")}</button>` : ""}
    ${current.status === "approved" ? `<p class="muted">${T("You can now sign in to the provider portal.")}</p><a class="btn" href="/provider/login" data-link>${T("Provider log in")}</a>` : ""}
    ${current.status === "rejected" ? `<p class="muted">${T("Your uploaded document is scheduled for deletion 90 days after the decision. Contact Sajilo support if you need to request earlier removal.")}</p>` : ""}
    <p><a href="/privacy-policy" target="_blank" rel="noopener">${T("Privacy Policy")}</a></p></div>`);
  if (current.status === "approved") sessionStorage.removeItem(key);
  if (current.status === "draft" || current.status === "needs_resubmission") bindProviderDocumentForm(applicationToken);
  const withdraw = $("#withdrawProviderApplication");
  if (withdraw) withdraw.onclick = async () => {
    if (!confirm(T("Withdraw this provider application and queue its private ID document for deletion?"))) return;
    if (busy) return;
    busy = true; withdraw.disabled = true;
    try {
      const result = await api("/provider-applications/withdraw", { method: "POST", body: { application_token: applicationToken } });
      sessionStorage.removeItem(key);
      show(`<div class="auth card"><h1>${T("Application withdrawn")}</h1><p>${esc(TM(result.message))}</p><button class="btn" type="button" id="newProviderApplication">${T("Apply again")}</button></div>`);
      $("#newProviderApplication").onclick = () => authPage("provider", "signup");
    } catch (error) { toast(error.message); } finally { busy = false; }
  };
}

function bindProviderDocumentForm(applicationToken) {
  const host = $("#provider-resubmit");
  if (!host) return;
  host.innerHTML = `<form id="provider-resubmit-form"><div class="field"><label for="provider-resubmit-type">${T("Government ID type")}</label><select id="provider-resubmit-type"><option value="masked_aadhaar">${T("Masked Aadhaar")}</option><option value="government_id">${T("Another government ID")}</option></select></div>
    <div class="field"><label for="provider-resubmit-file">${T("Upload identity document")}</label><input id="provider-resubmit-file" type="file" accept="application/pdf,image/jpeg,image/png" required><small class="muted">${T("PDF, JPEG or PNG, up to 5 MB.")}</small></div>
    <div class="note">${T("Use masked Aadhaar only. Never upload Aadhaar OTPs or biometrics. Only Sajilo admins can review the document for this application.")}</div>
    <label class="check-row"><input id="provider-resubmit-consent" type="checkbox" required> <span>${T("I consent to private admin review and the stated document retention period.")}</span></label>
    <button class="btn" type="submit">${T("Upload replacement and resubmit")}</button><div id="provider-resubmit-msg" role="status"></div></form>`;
  $("#provider-resubmit-form").onsubmit = async (event) => {
    event.preventDefault();
    if (busy) return;
    const file = $("#provider-resubmit-file").files[0], consent = $("#provider-resubmit-consent").checked;
    if (!consent) return toast(T("Consent to identity-document review is required."));
    if (!file || file.size > 5 * 1024 * 1024 || !["application/pdf", "image/jpeg", "image/png"].includes(file.type)) return toast(T("Choose a PDF, JPEG or PNG document under 5 MB."));
    busy = true;
    const button = event.submitter; button.disabled = true;
    try {
      const upload = await api("/provider-applications/upload-url", { method: "POST", body: {
        application_token: applicationToken, size: file.size, content_type: file.type,
        document_type: $("#provider-resubmit-type").value, identity_consent: true,
      } });
      const response = await fetch(upload.upload_url, { method: "PUT", headers: { "Content-Type": file.type }, body: file, credentials: "omit" });
      if (!response.ok) throw new Error(T("Private document upload failed. Please try again."));
      await api("/provider-applications/submit", { method: "POST", body: { application_token: applicationToken, upload_id: upload.upload_id } });
      await providerApplicationPage();
    } catch (error) {
      const message = $("#provider-resubmit-msg");
      if (message) message.innerHTML = errBox(error.message);
    } finally { busy = false; if (button.isConnected) button.disabled = false; }
  };
}

function resetPage(role) {
  const back = role === "provider" ? "/provider/login" : "/login";
  show(`<div class="auth card" style="padding:28px"><h1 style="font-size:2rem">${T("Reset password")}</h1><div class="note">Enter your mobile number and tap <strong>${T("Send code on WhatsApp")}</strong>. The 6-digit code is valid for 10 minutes. Not received? Message Sajilo admin on WhatsApp: <a href="${WA}" target="_blank" rel="noopener noreferrer">+91 96412 72924</a>.</div><div id="msg"></div>
  <form id="rf"><div class="field"><label for="ri">${T("Mobile number or email")}</label><input id="ri" required autocomplete="username"></div><button type="button" class="btn alt" id="sendcode" style="margin-bottom:14px">${T("Send code on WhatsApp")}</button><div class="field"><label for="rc">${T("Reset code")}</label><input id="rc" inputmode="numeric" maxlength="6" autocomplete="one-time-code" required></div><div class="field"><label for="rp">${T("New password (min 8 characters)")}</label><input id="rp" type="password" autocomplete="new-password" required></div><button class="btn" style="width:100%">${T("Change password")}</button></form><p style="margin-bottom:0"><a href="${back}" data-link>${T("Back to log in")}</a></p></div>`);
  $("#sendcode").onclick = async (e) => {
    const id = $("#ri").value.trim(); if (!id) return toast(T("Enter your mobile number first.")); if (busy) return; busy = true; const b = e.currentTarget; b.disabled = true;
    try { const r = await api("/auth/reset/request", { method: "POST", body: { identifier: id, role } }); $("#msg").innerHTML = `<div class="note">${esc(TM(r.message))}</div>`; $("#rc").focus(); }
    catch (er) { $("#msg").innerHTML = errBox(er.message); icons_(); } finally { busy = false; setTimeout(() => (b.disabled = false), 30000); }
  };
  $("#rf").onsubmit = async (e) => {
    e.preventDefault(); if (busy) return; busy = true; const b = e.submitter; b.disabled = true;
    try { await api("/auth/reset", { method: "POST", body: { identifier: $("#ri").value.trim(), role, code: $("#rc").value.trim(), new_password: $("#rp").value } }); toast(T("Password changed. Please log in.")); go(back); }
    catch (er) { $("#msg").innerHTML = errBox(er.message); icons_(); } finally { busy = false; b.disabled = false; }
  };
}
function recoverPage() {
  show(`<div class="auth card" style="padding:28px"><h1 style="font-size:2rem">Owner password recovery</h1><div class="note">Enter the private recovery key that only the site owner holds, then choose a new password (min 12 characters).</div><div id="msg"></div>
  <form id="rf"><div class="field"><label for="rk">Recovery key</label><input id="rk" type="password" autocomplete="off" required></div><div class="field"><label for="rp">New password</label><input id="rp" type="password" autocomplete="new-password" minlength="12" required></div><button class="btn" style="width:100%">Reset owner password</button></form><p style="margin-bottom:0"><a href="/owner-admin" data-link>Back to owner sign in</a></p></div>`);
  $("#rf").onsubmit = async (e) => {
    e.preventDefault(); if (busy) return; busy = true; const b = e.submitter; b.disabled = true;
    try { await api("/owner/recover", { method: "POST", body: { key: $("#rk").value, new_password: $("#rp").value } }); toast("Owner password updated. Sign in now."); go("/owner-admin"); }
    catch (er) { $("#msg").innerHTML = errBox(er.message); icons_(); } finally { busy = false; b.disabled = false; }
  };
}

/* BOOK */
async function book() {
  if (!S.user || S.user.role !== "customer") {
    return show(`<div class="auth"><div class="empty"><div class="ico"><i data-lucide="lock-keyhole"></i></div><h2>${S.user ? T("Customers only") : T("Log in to book")}</h2><p>${S.user ? T("Booking is for customer accounts.") : T("Create a free customer account so you can track your booking.")}</p>${S.user ? "" : `<div class="actions" style="justify-content:center"><a class="btn" href="/login" data-link id="nl">${T("Log in")}</a><a class="btn alt" href="/signup" data-link>${T("Sign up")}</a></div>`}</div></div>`);
  }
  await ensureRef();
  const q = new URLSearchParams(location.search); let pin = null, marker = null, provs = [];
  let ro = null;
  if (q.get("reorder_id")) {
    ro = await api("/customer/bookings/" + encodeURIComponent(q.get("reorder_id")) + "/reorder");
    // The owner may have changed prices since the directory was loaded.
    q.set("category_id", ro.category_id);
    if (ro.provider_id && ro.provider_available) q.set("provider_id", ro.provider_id); else q.delete("provider_id");
  }
  show(`<div class="wrap page-head"><h1 style="font-size:clamp(2rem,5vw,3.2rem)">${T("Book a job")}</h1><p class="muted">${T("No payment is due now. Sajilo reviews the request and sends the final price before payment.")}</p>
  ${ro ? C.reorderNote(ro) : ""}<form id="bf" class="grid" style="grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));align-items:start" novalidate><div class="card"><div id="msg"></div>
  <div class="field"><label for="cat">${T("Service")}</label><select id="cat" required>${catOpts(q.get("category_id"), T("Choose a service"))}</select><small class="muted" id="pr"></small></div>
  <div class="field"><label for="prov">${T("Preferred provider (optional)")}</label><select id="prov"></select><div id="pe"></div></div>
  <div class="row2"><div class="field"><label for="city">${T("Location")}</label><input id="city" list="cities" value="${LOCATION}" required>${cityList()}</div><div class="field"><label for="phone">${T("Contact phone")}</label><input id="phone" type="tel" value="${esc(S.user.mobile || "")}" required></div></div>
  <div class="field"><label for="wphone">${T("WhatsApp number for booking updates")}</label><input id="wphone" type="tel" value="${esc(S.user.mobile || "")}" placeholder="98XXXXXXXX"><small class="muted">${T("Add the number that can receive WhatsApp messages.")}</small></div>
   <div class="field"><label style="display:flex;gap:10px;align-items:flex-start"><input id="waok" type="checkbox" style="width:auto;margin-top:4px"><span>${T("Yes, message me when this booking request is received and send later status updates.")}</span></label></div>
  <div class="field"><label for="addr">${T("Address / landmark")}</label><input id="addr" required></div>
  <div class="field" id="slotBox"></div>
  <div class="field"><label for="notes">${T("Notes (optional)")}</label><textarea id="notes" rows="3"></textarea></div></div>
  <div class="card"><h3>${T("Pin your location")}</h3><p class="muted" id="mi">Map centred on ${LOCATION}. Click the map or drag the pin to choose your exact address. Nothing is selected until you place the pin.</p>
  <div id="map" class="map" aria-label="${T("Map to choose job location")}"></div><div class="row2" style="margin-top:12px"><div class="field"><label for="lat">${T("Latitude")}</label><input id="lat" inputmode="decimal" placeholder="27.0594"></div><div class="field"><label for="lng">${T("Longitude")}</label><input id="lng" inputmode="decimal" placeholder="88.4695"></div></div><div class="actions"><button type="button" class="btn alt sm" id="setc"><i data-lucide="crosshair"></i> ${T("Set pin from coordinates")}</button></div><div class="actions"><button type="button" class="btn alt sm" id="geo"><i data-lucide="locate-fixed"></i> ${T("Use my location")}</button><span id="ps" class="muted" role="status">${T("No pin placed yet.")}</span></div>
  <p class="muted" id="slotSum" role="status" style="margin:14px 0 0">${T("No time chosen yet.")}</p><button class="btn" style="width:100%;margin-top:8px" type="submit" id="bkSubmit" disabled>${T("Request booking")}</button></div></form></div>`);
  const map = L.map("map").setView([27.0594, 88.4695], 13); maps.push(map);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap contributors" }).addTo(map);
  const setPin = (ll, z) => {
    pin = { lat: ll.lat, lng: ll.lng };
    if (!marker) { marker = L.marker(ll, { draggable: true }).addTo(map); marker.on("dragend", () => setPin(marker.getLatLng())); } else marker.setLatLng(ll);
    $("#lat").value = pin.lat.toFixed(6); $("#lng").value = pin.lng.toFixed(6); $("#ps").textContent = `Pin set: ${pin.lat.toFixed(5)}, ${pin.lng.toFixed(5)}`; if (z) map.setView(ll, 16);
  };
  map.on("click", (e) => setPin(e.latlng));
  $("#setc").onclick = () => { const la = parseFloat($("#lat").value), ln = parseFloat($("#lng").value); if (!isFinite(la) || !isFinite(ln) || la < -90 || la > 90 || ln < -180 || ln > 180) { $("#msg").innerHTML = errBox(T("Enter latitude between -90 and 90 and longitude between -180 and 180.")); icons_(); return; } $("#msg").innerHTML = ""; setPin({ lat: la, lng: ln }, true); };
  $("#geo").onclick = () => {
    if (!navigator.geolocation) return ($("#msg").innerHTML = errBox(T("Your browser does not support geolocation. Click the map instead.")), icons_());
    navigator.geolocation.getCurrentPosition((p) => { $("#msg").innerHTML = ""; setPin({ lat: p.coords.latitude, lng: p.coords.longitude }, true); }, (er) => { $("#msg").innerHTML = errBox(er.code === 1 ? T("Location permission was denied. Allow it in your browser or click the map.") : er.code === 3 ? T("Finding your location timed out. Try again or click the map.") : T("Your location is unavailable. Click the map instead.")); icons_(); }, { enableHighAccuracy: true, timeout: 12000 });
  };
  const picker = SJ.slotPicker($("#slotBox"), {
    getCat: () => $("#cat") ? $("#cat").value : "", getProv: () => $("#prov") ? $("#prov").value : "",
    onChange: (sl) => { const b = $("#bkSubmit"), m = $("#slotSum"); if (!b) return; b.disabled = !sl; if (!sl) { m.textContent = T("No time chosen yet."); return; } m.innerHTML = sl.provider_name ? T("Chosen: {when} IST with {provider}. Not held until you send the request.", { when: esc(fmt(sl.start_at)), provider: orig(esc(sl.provider_name), { noTag: true }) }) : esc(T("Chosen: {when} IST. Not held until you send the request.", { when: fmt(sl.start_at) })); },
  });
  let provSeq = 0;
  let provLoading = false;
  const loadProv = async () => {
    const my = ++provSeq; provLoading = true;
    const ps = $("#prov"); ps.innerHTML = `<option value="" selected>${T("No preference — let Sajilo match")}</option>`; ps.value = ""; ps.disabled = true;
    picker.refresh();
    const c = $("#cat").value, cur = q.get("provider_id"); const cat = S.categories.find((x) => String(x.id) === c);
    $("#pr").textContent = cat ? T("No payment is due now. Sajilo will share the final price after reviewing your request.") : "";
    let perr = "", list = []; try { list = c ? await api("/providers?category_id=" + c) : []; } catch (e) { list = []; perr = e.message; }
    if (my !== provSeq || !$("#prov")) return;
    provLoading = false; $("#prov").disabled = false;
    provs = list;
    const lost = cur && !perr && !provs.some((p) => String(p.id) === cur);
    if (lost || (cur && perr)) q.delete("provider_id");
    $("#pe").innerHTML = (perr ? errBox(T("Could not load providers: {error}", { error: TM(perr) }) + " " + (cur ? T("Your preferred provider could not be confirmed, so this request is set to No preference.") : T("You can still book without a preference."))) : "")
      + (lost ? `<div class="note warn-line" role="status"><i data-lucide="triangle-alert"></i> ${T("Your chosen provider is no longer available for this service. This request is set to No preference; Sajilo will match an owner-approved provider.")}</div>` : ""); icons_();
    $("#prov").innerHTML = `<option value="">${T("No preference — let Sajilo match")}</option>` + provs.map((p) => `<option value="${p.id}" ${String(p.id) === cur ? "selected" : ""}>${esc(p.name)} (${esc(p.city)})</option>`).join("");
    const keep = q.get("provider_id"); $("#prov").value = keep && provs.some((p) => String(p.id) === keep) ? keep : "";
    picker.refresh();
  };
  $("#prov").onchange = () => { $("#prov").value ? q.set("provider_id", $("#prov").value) : q.delete("provider_id"); picker.refresh(); };
  $("#cat").onchange = () => { q.delete("provider_id"); loadProv(); }; loadProv();
  if (ro) {
    if (ro.city) $("#city").value = ro.city;
    if (ro.phone) $("#phone").value = ro.phone;
    $("#addr").value = ro.address || ""; $("#notes").value = ro.notes || "";
    if (isFinite(ro.latitude) && isFinite(ro.longitude) && ro.latitude != null) setPin({ lat: Number(ro.latitude), lng: Number(ro.longitude) }, true);
  }
  $("#bf").onsubmit = async (e) => {
    e.preventDefault(); if (busy) return; const v = (i) => $("#" + i).value.trim();
    const fail = (m) => { $("#msg").innerHTML = errBox(m); icons_(); $("#msg").scrollIntoView({ block: "center" }); };
    if (provLoading) return fail(T("Providers are still loading. Wait a moment, then choose a time."));
    const slot = picker.selected(), provNow = $("#prov").value;
    if (slot && (String(slot.category_id) !== v("cat") || (provNow && slot.provider_id != null && String(slot.provider_id) !== provNow))) { picker.refresh(); return fail(T("Your service or provider changed. Choose a time again.")); }
    if (!v("cat") || !v("city") || !v("phone") || !v("addr")) return fail(T("Please fill in service, city, phone and address."));
    if (!slot) return fail(T("Choose a date, then pick one of the open times."));
    if ($("#waok").checked && !v("wphone")) return fail(T("Enter a WhatsApp number or untick WhatsApp updates."));
    if (!pin) return fail(T("Place the pin on the map so your provider can find you."));
    const btn = e.submitter; busy = true; btn.disabled = true;
    const body = { category_id: Number(v("cat")), address: v("addr"), city: v("city"), phone: v("phone"), whatsapp_phone: v("wphone"), whatsapp_opt_in: $("#waok").checked, slot_id: slot.id, scheduled_at: slot.start_at, latitude: pin.lat, longitude: pin.lng };
    if (v("notes")) body.notes = v("notes"); if (provNow) body.provider_id = Number(provNow); else if (slot.provider_id != null) body.provider_id = Number(slot.provider_id);
    try { const b = await api("/bookings", { method: "POST", body }); toast(T("Booking {reference} submitted. No payment due now.", { reference: b.reference })); go("/dashboard"); } catch (er) { fail(er.message); picker.refresh(); } finally { busy = false; if (btn.isConnected) btn.disabled = !picker.selected(); }
  };
}

/* BOOKING VIEWS */
function bkMeta(b, admin) {
  return `<div class="meta"><span><i data-lucide="calendar"></i> ${esc(fmt(b.scheduled_at))}</span><span><i data-lucide="map-pin"></i> ${esc(b.address)}, ${esc(b.city)}</span>${admin ? `<span><i data-lucide="user"></i> ${esc(b.customer_name)}</span><span><i data-lucide="phone"></i> <a href="tel:${esc(b.phone)}">${esc(b.phone)}</a></span>` : ""}</div>${b.notes ? `<div class="muted">Notes: ${esc(b.notes)}</div>` : ""}`;
}
const bkHead = (b) => `<div class="bk-top"><div><span class="ref">${esc(b.reference)}</span> &middot; <strong>${esc(b.category_name)}</strong></div><span class="badge s-${esc(b.status)}">${esc(T(b.status))}</span></div>${b.price != null || b.payment_status === "Paid" ? `<p class="price" style="margin:4px 0">${b.price != null ? inr(b.price) : ""}${b.payment_status === "Paid" ? ` <span class="badge s-Completed">Paid &middot; ${esc(b.payment_method)}</span>` : ""}</p>` : ""}`;
const shrinkImg = (file, max) => new Promise((resolve, reject) => {
  const url = URL.createObjectURL(file), img = new Image();
  img.onload = () => { const s = Math.min(1, max / Math.max(img.width, img.height)), c = document.createElement("canvas"); c.width = Math.max(1, Math.round(img.width * s)); c.height = Math.max(1, Math.round(img.height * s)); c.getContext("2d").drawImage(img, 0, 0, c.width, c.height); URL.revokeObjectURL(url); c.toBlob((b) => b ? resolve(b) : reject(new Error(T("Could not process this image."))), "image/webp", 0.82); };
  img.onerror = () => { URL.revokeObjectURL(url); reject(new Error(T("Choose a valid PNG, JPEG or WebP image."))); };
  img.src = url;
});
async function putPhoto(kind, file) {
  const blob = await shrinkImg(file, kind === "profile" ? 480 : 900);
  await api("/provider/photos/" + kind, { method: "PUT", rawBody: blob, contentType: blob.type });
}
const photoUrl = (id) => API + "/photos/" + id;
const stars = (n) => "★".repeat(n) + "☆".repeat(5 - n);
const reviewView = (b) => b.rating ? `<div class="muted">${T("Feedback:")} <strong aria-label="${b.rating} out of 5">${stars(b.rating)}</strong>${b.feedback ? " &ldquo;" + orig(esc(b.feedback), { noTag: true }) + "&rdquo;" : ""}</div>` : "";
function poll(fn) { refresher = fn; }
setInterval(() => refresher && !document.hidden && refresher(), 3e4);
setInterval(() => refreshSession(), 5 * 60 * 1000);
window.addEventListener("focus", () => { refreshSession().finally(() => refresher && refresher()); });

const custExtra = (b) => R.breakdown(b, true) + (() => {
  const cancelBtn = ["Pending Quote", "Pending", "Approved", "Accepted"].includes(b.status) ? `<div class="actions" style="margin-top:10px"><button class="btn danger sm" data-cancel="${b.id}">${T("Cancel booking")}</button></div>` : "";
  const canPay = b.payment_status !== "Paid" && b.price_set && ["Approved", "Accepted", "Completed"].includes(b.status);
  const payment = canPay
    ? b.payment_link_status === "created" && b.payment_link_url
      ? `<div class="actions" style="margin-top:10px"><a class="btn gold sm" href="${esc(b.payment_link_url)}" target="_blank" rel="noopener noreferrer"><i data-lucide="wallet"></i> ${T("Pay {price} securely", { price: inr(b.price) })}</a></div>`
      : b.payment_link_status === "paid_conflict"
        ? `<p class="note warn-line" role="status">${T("Razorpay received a payment that needs Sajilo review. Do not pay again.")}</p>`
        : ["cancelled", "expired"].includes(b.payment_link_status)
          ? `<p class="note" role="status">${T("This payment link is no longer active. Contact Sajilo for help.")}</p>`
          : Number(b.price) >= 1
      ? `<div class="actions" style="margin-top:10px"><button class="btn gold sm" data-pay-booking="${b.id}" data-ref="${esc(b.reference)}"><i data-lucide="wallet"></i> Review and pay ${inr(b.price)}</button></div><p class="muted" style="margin:6px 0 0"><small>Refund terms are not published. Ask Sajilo on WhatsApp with reference ${esc(b.reference)} before paying.</small></p>`
      : `<p class="muted" role="status">${T("No online payment is due for this ₹0 booking. Contact Sajilo if the amount is incorrect.")}</p>`
    : "";
  if (b.completion_code && ["Approved", "Accepted"].includes(b.status)) return payment + `<div class="note" style="margin-top:10px">${T("Completion code:")} <strong style="font-size:1.4rem;letter-spacing:.2em">${esc(b.completion_code)}</strong><br><small>${T("Give this code to your provider only after the work is finished. The job is marked complete when they enter it.")}</small></div>` + cancelBtn;
  if (cancelBtn) return payment + cancelBtn;
  if (b.status !== "Completed") return payment;
  if (b.rating) return payment + reviewView(b);
  return payment + `<form class="fb-form" data-fb="${b.id}" style="margin-top:10px"><div class="field"><label for="r${b.id}">${T("How was the work?")}</label><select id="r${b.id}" name="rating" required><option value="">${T("Choose a rating")}</option>${[5, 4, 3, 2, 1].map((n) => `<option value="${n}">${stars(n)} (${n})</option>`).join("")}</select></div><div class="field"><label for="f${b.id}">${T("Comments (optional)")}</label><textarea id="f${b.id}" name="feedback" rows="2" maxlength="1000"></textarea></div><button class="btn sm">${T("Send feedback")}</button></form>`;
})();
async function dashboard() {
  if (!S.user || S.user.role !== "customer") return go("/login");
  let sig = "";
  await ensureRef();
  const draw = async (first) => {
    if (!first && document.querySelector(".dash-find:focus-within,.hist-filters:focus-within")) return;
    let list; try { list = await api("/bookings"); } catch (e) { if (first) throw e; return; }
    const s = JSON.stringify(list); if (s === sig) return; if (!first && document.querySelector(".fb-form:focus-within")) return;
    if (!first && sig) { const tok = C.token(); try { await C.loadFav(true); } catch { /* keep last saved list; bookings still refresh */ } if (!C.alive(tok)) return; }
    sig = s;
    show(`<div class="wrap page-head"><div class="bk-top"><div><h1 style="font-size:clamp(2rem,5vw,3.2rem)">${T("Hello, {name}", { name: esc(S.user.name.split(" ")[0]) })}</h1><p class="muted">${T("Find help nearby, then track your bookings below.")}</p></div><a class="btn" href="/book" data-link><i data-lucide="plus"></i> ${T("New booking")}</a></div>
    <section class="dash-find card" aria-labelledby="find-h"><h2 id="find-h">${T("What do you need done?")}</h2>${searchForm("ds")}<div class="chips" aria-label="Book by service">${S.categories.map((c) => `<a class="chip" href="/book?category_id=${c.id}" data-link><span class="chip-ico">${catIco(c)}</span>${esc(c.name)}</a>`).join("")}</div><p class="muted" style="margin:10px 0 0"><a href="/home" data-link>Browse the full home page</a> &middot; <a href="/services" data-link>All providers</a> &middot; <a href="/cancellation-refunds" data-link>${T("Cancellation &amp; refunds")}</a></p></section>
    ${C.frequentStrip()}
    <h2 style="margin-top:28px">${T("My bookings")}</h2>${trustRow()}
    ${list.length ? C.histFilters(list) : ""}
    <div class="list" style="margin-top:20px">${list.length ? list.map((b) => `<article class="card bk" data-hist="${esc(b.status)}" data-when="${esc(b.scheduled_at)}" data-text="${esc((b.reference + " " + b.category_name + " " + (b.provider_name || "") + " " + b.address).toLowerCase())}">${bkHead(b)}${bkMeta(b)}<div class="muted">${b.provider_name ? "Provider: <strong>" + esc(b.provider_name) + "</strong>" : T("Awaiting provider match")}</div>${custExtra(b)}${C.histActions(b)}</article>`).join("") + `<div class="empty" id="histNone" hidden><div class="ico"><i data-lucide="filter-x"></i></div><h3>${T("No bookings match these filters")}</h3><p>${T("Try another status or show all bookings.")}</p><button class="btn alt sm" type="button" id="histReset">${T("Show all bookings")}</button></div>` : `<div class="empty"><div class="ico"><i data-lucide="calendar-plus"></i></div><h2>${T("No bookings yet")}</h2><p>${T("Book your first job and track it here from request to completion.")}</p><a class="btn" href="/book" data-link>${T("Book a job")}</a></div>`}</div></div>`);
    bindSearch("ds");
    C.bindHist();
    app.querySelectorAll("[data-pay-booking]").forEach((button) => button.onclick = () => {
      R.openPay(button.dataset.payBooking, button.dataset.ref || "", async () => { sig = ""; await draw(false); });
    });
    app.querySelectorAll("[data-cancel]").forEach((bt) => bt.onclick = async () => { if (busy || !confirm(T("Cancel this booking? Cancelling does not automatically issue a refund. If you have paid, contact Sajilo on WhatsApp with your booking reference and payment ID."))) return; busy = true; try { await api("/bookings/" + bt.dataset.cancel + "/cancel", { method: "POST" }); toast(T("Booking cancelled.")); sig = ""; } catch (er) { toast(er.message); } finally { busy = false; draw(false); } });
    app.querySelectorAll("[data-fb]").forEach((f) => f.onsubmit = async (e) => { e.preventDefault(); if (busy) return; const d = Object.fromEntries(new FormData(f)); busy = true; try { await api("/bookings/" + f.dataset.fb + "/feedback", { method: "POST", body: { rating: Number(d.rating), feedback: d.feedback.trim() } }); toast(T("Thank you for your feedback.")); sig = ""; } catch (er) { toast(er.message); } finally { busy = false; draw(false); } });
  };
  await draw(true); poll(() => draw(false));
  const openId = new URLSearchParams(location.search).get("booking_id");
  if (openId) C.openDetail(openId);
}

async function providerDash() {
  if (!S.user || S.user.role !== "provider") return go("/provider/login");
  let sig = "";
  const draw = async (first, force) => {
    let list, me, fees; try { [list, me, fees] = await Promise.all([api("/bookings"), api("/provider/me"), api("/provider/membership")]); } catch (e) { if (first) throw e; return; }
    const s = JSON.stringify([list, me, fees]); if (s === sig) return; if (!first && !force && document.querySelector(".code-in:focus,.bc-form:focus-within,.trk details[open],.trk:focus-within")) return; sig = s;
     show(`<div class="wrap page-head"><h1 style="font-size:clamp(2rem,5vw,3.2rem)">${T("Provider desk")}</h1><p class="muted">${T("Jobs approved by Sajilo and assigned to you, {name}.", { name: orig(esc(S.user.name), { noTag: true }) })}</p>
     ${(() => { const done = list.filter((b) => b.status === "Completed" && b.price != null), gross = done.reduce((t, b) => t + Number(b.price), 0), fee = done.reduce((t, b) => t + Number(b.price) * Number(b.commission_percent || 0) / 100, 0); return `<section class="card" style="margin:16px 0"><h2 style="font-size:1.3rem;margin:0 0 6px">${T("Earnings")}</h2><p style="margin:0">${T("Completed work")} ${inr(gross)} &minus; ${T("Sajilo commission")} ${inr(fee)} = <strong>${inr(gross - fee)}</strong></p><p class="muted" style="margin:6px 0 0">${T("Your commission rate on new jobs: {percent}%.", { percent: Number(me.commission_percent) })}</p></section>`; })()}
    <section class="card" style="margin:16px 0"><h2 style="font-size:1.3rem;margin:0 0 6px">${T("Membership")}</h2>
     <p style="margin:0 0 8px">${me.membership_active ? `<span class="badge s-Completed">${T("Active")}</span> ${T("{plan} plan, valid until {date}.", { plan: T(me.membership_plan === "annual" ? "Annual" : "Monthly"), date: membershipDate(me.membership_expires) })}` : me.membership_expires ? `<span class="badge s-Cancelled">${T("Expired")}</span> ${T("Your membership ended on {date}.", { date: membershipDate(me.membership_expires) })}` : T("You are not a member yet.")}</p>
     ${fees.monthly || fees.annual ? `<p class="muted" style="margin:0 0 10px">${T("Plans: {plans}. Pay securely online or contact Sajilo for cash/UPI.", { plans: [fees.monthly ? T("Monthly {amount}", { amount: inr(fees.monthly) }) : "", fees.annual ? T("Annual {amount}", { amount: inr(fees.annual) }) : ""].filter(Boolean).join(" · ") })}</p>
    <div class="actions">${fees.monthly ? `<button class="btn alt sm" data-pay-membership="monthly">${T("Pay monthly online")}</button>` : ""}${fees.annual ? `<button class="btn alt sm" data-pay-membership="annual">${T("Pay annual online")}</button>` : ""}</div>
    <a class="btn alt sm" target="_blank" rel="noopener noreferrer" href="${WA}?text=${encodeURIComponent("Hello Sajilo, I want to take the provider membership. Name: " + S.user.name)}"><i data-lucide="message-circle"></i> ${T("Ask on WhatsApp")}</a>` : `<p class="muted" style="margin:0">${T("Membership plans will be announced soon.")}</p>`}</section>
    ${C.businessContactForm(me)}
    <section class="card" style="margin:16px 0"><h2 style="font-size:1.3rem;margin:0 0 6px">${T("My photos")}</h2><p class="muted" style="margin:0 0 12px">${T("Customers see your profile photo and up to 6 photos of your work on the Services page.")}</p>
     <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">${me.profile_photo ? `<img src="${photoUrl(me.profile_photo)}" alt="${T("Your profile photo")}" width="72" height="72" style="width:72px;height:72px;border-radius:50%;object-fit:cover">` : ""}<label class="btn alt sm" style="cursor:pointer"><i data-lucide="user-round"></i> ${me.profile_photo ? T("Change profile photo") : T("Add profile photo")}<input type="file" accept="image/png,image/jpeg,image/webp" data-ph="profile" hidden></label>
     <label class="btn alt sm" style="cursor:pointer"><i data-lucide="image-plus"></i> ${T("Add work photo")}<input type="file" accept="image/png,image/jpeg,image/webp" data-ph="work" hidden></label></div>
     ${me.work_photos.length ? `<div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:12px">${me.work_photos.map((id) => `<div><img src="${photoUrl(id)}" alt="${T("Your work photo")}" width="88" height="88" style="width:88px;height:88px;border-radius:8px;object-fit:cover;display:block"><button class="btn danger sm" style="margin-top:4px;width:100%" data-phdel="${id}">${T("Remove")}</button></div>`).join("")}</div>` : ""}</section>${(() => { const done = list.filter((b) => b.status === "Completed"); const sum = done.reduce((t, b) => t + Number(b.price || 0), 0); return `<div class="stats"><div class="stat"><b>${done.length}</b>${T("{n} jobs completed", { n: done.length })}</div><div class="stat"><b>${inr(sum)}</b>${T("Total value")}</div><div class="stat"><b>${list.filter((b) => ["Approved", "Accepted"].includes(b.status)).length}</b>${T("Active jobs")}</div></div>`; })()}<div class="list" style="margin-top:20px">${list.length ? list.map((b) => `<article class="card bk">${bkHead(b)}${bkMeta(b, true)}<div id="m${b.id}" class="map sm" aria-label="${esc(T("Customer location for {reference}", { reference: b.reference }))}"></div>
  <div class="actions"><a class="btn sm" target="_blank" rel="noopener" href="https://www.google.com/maps/dir/?api=1&destination=${b.latitude},${b.longitude}&travelmode=driving"><i data-lucide="navigation"></i> ${T("Get directions")}</a><a class="btn alt sm" target="_blank" rel="noopener" href="https://www.google.com/maps/search/?api=1&query=${b.latitude},${b.longitude}"><i data-lucide="map"></i> ${T("Full map")}</a>
  ${b.status === "Approved" ? `<button class="btn gold sm" data-st="Accepted" data-id="${b.id}">${T("Accept job")}</button>` : ""}${["Approved", "Accepted"].includes(b.status) ? `<button class="btn danger sm" data-st="Cancelled" data-id="${b.id}">${T("Cancel job")}</button>` : ""}${b.status === "Accepted" ? (b.code_issued ? `<label class="sr" for="c${b.id}" style="position:absolute;left:-999px">${T("Customer completion code")}</label><input class="code-in" id="c${b.id}" inputmode="numeric" pattern="[0-9]*" maxlength="6" placeholder="Customer code" autocomplete="off" style="width:140px"><button class="btn gold sm" data-st="Completed" data-id="${b.id}">${T("Mark completed")}</button>` : `<small class="muted">${T("Completion code not issued yet. Ask Sajilo admin.")}</small>`) : ""}</div>${SJ.providerPanel(b)}${reviewView(b)}</article>`).join("") : `<div class="empty"><div class="ico"><i data-lucide="briefcase"></i></div><h2>${T("No assigned jobs")}</h2><p>${T("Jobs assigned by the Sajilo admin appear here. Accept or cancel a booking, then mark accepted jobs complete.")}</p></div>`}</div></div>`);
    list.forEach((b) => { const el = $("#m" + b.id); if (!el) return; const m = L.map(el, { scrollWheelZoom: false }).setView([b.latitude, b.longitude], 15); L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap contributors" }).addTo(m); L.marker([b.latitude, b.longitude]).addTo(m); maps.push(m); });
    SJ.providerSync(list);
    C.bindBusinessContact(() => { sig = ""; return draw(false, true); });
    app.querySelectorAll("[data-pay-membership]").forEach((button) => button.onclick = () => {
      startRazorpayPayment("/payments/membership/order", { plan: button.dataset.payMembership }, async () => { sig = ""; await draw(false); });
    });
    app.querySelectorAll("[data-ph]").forEach((inp) => inp.onchange = async () => { const f = inp.files[0]; if (!f || busy) return; busy = true; try { await putPhoto(inp.dataset.ph, f); toast(T("Photo saved.")); sig = ""; } catch (er) { toast(er.message); } finally { busy = false; draw(false); } });
    app.querySelectorAll("[data-phdel]").forEach((bt) => bt.onclick = async () => { if (busy || !confirm(T("Remove this photo?"))) return; busy = true; try { await api("/provider/photos/" + bt.dataset.phdel, { method: "DELETE" }); sig = ""; } catch (er) { toast(er.message); } finally { busy = false; draw(false); } });
    app.querySelectorAll("[data-st]").forEach((bt) => bt.onclick = async () => {
      if (busy) return;
      if (bt.dataset.st === "Cancelled" && !confirm(T("Cancel this booking? The customer and Sajilo admin will see it as cancelled."))) return;
      const body = { status: bt.dataset.st };
      if (body.status === "Completed") { body.code = ($("#c" + bt.dataset.id).value || "").trim(); if (!/^\d{6}$/.test(body.code)) return toast(T("Enter the 6-digit code from the customer.")); }
      busy = true; bt.disabled = true;
       try { await api("/bookings/" + bt.dataset.id, { method: "PATCH", body }); toast(bt.dataset.st === "Cancelled" ? T("Booking cancelled.") : T("Job {status}.", { status: T(bt.dataset.st) })); sig = ""; }
      catch (e) { toast(e.message); }
      finally { busy = false; draw(false); }
    });
  };
  await draw(true); poll(() => draw(false));
}

/* OWNER */
async function owner() {
  const u = S.user;
  if (!u || u.role !== "admin") {
    return show(`<div class="auth card" style="padding:28px"><p class="eyebrow" style="color:var(--red)">Restricted</p><h1 style="font-size:2rem">Owner sign in</h1><div id="msg"></div><form id="of"><div class="field"><label for="un">Username</label><input id="un" autocomplete="username" required></div><div class="field"><label for="pw">${T("Password")}</label><input id="pw" type="password" autocomplete="current-password" required></div><button class="btn" style="width:100%">${T("Sign in")}</button></form><p style="margin:12px 0 0"><a href="/owner-admin/recover" data-link>${T("Forgot password?")}</a></p></div>`), ($("#of").onsubmit = async (e) => {
      e.preventDefault(); if (busy) return; busy = true; const b = e.submitter; b.disabled = true;
      try { await api("/owner/login", { method: "POST", body: { username: $("#un").value.trim(), password: $("#pw").value } }); await loadSession(); owner(); } catch (er) { $("#msg").innerHTML = errBox(er.message); icons_(); } finally { busy = false; b.disabled = false; }
    });
  }
  if (u.must_change_password) {
    show(`<div class="auth card" style="padding:28px"><h1 style="font-size:2rem">Set a new password</h1><div class="note">You must change the default password before managing Sajilo. Minimum 12 characters.</div><div id="msg"></div><form id="pf"><div class="field"><label for="cp">Current password</label><input id="cp" type="password" autocomplete="current-password" required></div><div class="field"><label for="np">New password</label><input id="np" type="password" minlength="12" autocomplete="new-password" required></div><button class="btn" style="width:100%">Update password</button></form></div>`);
    $("#pf").onsubmit = async (e) => {
      e.preventDefault(); if (busy) return; busy = true; const b = e.submitter; b.disabled = true;
      if ($("#np").value.length < 12) { $("#msg").innerHTML = errBox("New password must be at least 12 characters."); busy = false; b.disabled = false; return icons_(); }
      try { await api("/owner/password", { method: "POST", body: { current_password: $("#cp").value, new_password: $("#np").value } }); await loadSession(); toast("Password updated."); owner(); } catch (er) { $("#msg").innerHTML = errBox(er.message); icons_(); } finally { busy = false; b.disabled = false; }
    };
    return;
  }
  let tab = owner.tab || "bookings", sum, bks, pvs, cus, onlinePayments, fees, comm, waTemplate, waDelivery, newCustomerReset = null, dirty = false, bindRows = () => {}, bindCodes = () => {}, bindPay = () => {}; await ensureRef();
  app.oninput = (e) => { if (e.target.closest("[data-cf],#whatsappTemplateForm") || /^b[sp]\d+$/.test(e.target.id)) dirty = true; };
  app.onchange = app.oninput;
  const fetchAll = async () => { [sum, bks, pvs, cus, onlinePayments, S.categories, fees, comm, waTemplate, waDelivery] = await Promise.all([api("/owner/summary"), api("/bookings"), api("/owner/providers"), api("/owner/customers"), api("/owner/payments"), api("/categories"), api("/owner/membership-fees"), api("/owner/commission"), api("/owner/whatsapp-template"), api("/owner/whatsapp-delivery")]); };
  const ST = ["Pending", "Approved", "Completed", "Cancelled"];
  const bkRow = (b) => {
    const elig = pvs.filter((p) => p.status === "approved" && p.category_id === b.category_id);
    const pendingQuote = b.status === "Pending Quote", locked = b.status === "Completed";
    const creditHeld = Number(b.credit_reserved_paise || 0) > 0, creditSettled = Number(b.credit_paid_paise || 0) > 0;
    const linkLock = b.payment_link_status === "created";
    const priceLock = locked || b.payment_status === "Paid" || creditHeld || linkLock;
    const gatewayPaid = b.payment_status === "Paid" && ["Credits", "Razorpay"].includes(b.payment_method);
    const noReopen = b.status === "Cancelled" && (creditSettled || Number(b.credit_restored_paise || 0) > 0);
    const statusOptions = pendingQuote ? ["Pending Quote", "Cancelled"] : ST.concat(b.status === "Accepted" ? ["Accepted"] : []);
    const paymentAction = pendingQuote ? "" : gatewayPaid
      ? `<br><span class="badge s-Completed" style="margin-top:6px">Paid &middot; ${esc(b.payment_method)}</span>`
      : linkLock
        ? `<br><small class="muted" style="display:inline-block;margin-top:6px">Waiting for payment on Razorpay link</small>`
        : b.payment_link_status === "paid_conflict"
          ? `<br><small class="warn-line">Razorpay payment needs review</small>`
          : b.status !== "Cancelled"
            ? `<br><label class="sr" for="pm${b.id}" style="position:absolute;left:-999px">Payment method</label><select id="pm${b.id}" style="margin-top:6px;width:90px">${["Cash", "UPI", "Other"].map((m) => `<option ${b.payment_method === m ? "selected" : ""}>${m}</option>`).join("")}</select><br><button class="btn ${b.payment_status === "Paid" ? "alt" : "gold"} sm" style="margin-top:4px" data-pay="${b.id}" data-to="${b.payment_status === "Paid" ? "Unpaid" : "Paid"}">${b.payment_status === "Paid" ? "Mark unpaid" : "Mark paid"}</button>`
            : "";
    const linkView = linkLock && b.payment_link_url
      ? `<br><a class="btn alt sm" style="margin-top:6px" target="_blank" rel="noopener noreferrer" href="${esc(b.payment_link_url)}">Open Razorpay link</a>`
      : "";
    const actions = pendingQuote
      ? `<button class="btn gold sm" data-quote="${b.id}" ${elig.length ? "" : "disabled"}>Approve quote &amp; send payment link</button><br><button class="btn danger sm" style="margin-top:5px" data-cancel-quote="${b.id}">Cancel request</button>`
      : locked ? `<span class="muted">Locked</span>` : `<button class="btn sm" data-save="${b.id}">${T("Save")}</button>`;
    return `<tr><td><span class="ref">${esc(b.reference)}</span></td><td><strong>${esc(b.customer_name)}</strong><br><a href="tel:${esc(b.phone)}">${esc(b.phone)}</a></td><td>${esc(b.category_name)}</td><td><label class="sr" for="bpr${b.id}" style="position:absolute;left:-999px">Final price for ${esc(b.reference)}</label><input id="bpr${b.id}" type="number" min="0" max="1000000" step="0.01" style="width:100px" value="${b.price != null ? Number(b.price) : ""}" ${priceLock ? `disabled title="${b.payment_status === "Paid" ? "Paid prices cannot be edited" : creditHeld ? "Credits are on hold for an open checkout" : linkLock ? "A payment link is already active" : "Completed"}"` : ""}>${R.breakdown(b, true)}</td><td>${esc(b.address)}<br>${esc(b.city)}</td><td>${esc(fmt(b.scheduled_at))}</td><td>${esc(b.notes || "-")}</td><td><a target="_blank" rel="noopener" href="https://www.google.com/maps/search/?api=1&query=${b.latitude},${b.longitude}">${Number(b.latitude).toFixed(4)}, ${Number(b.longitude).toFixed(4)}</a></td>
    <td><span class="badge s-${esc(b.status)}">${esc(T(b.status))}</span>${noReopen ? `<br><small class="muted">Credit-settled; create a new request instead of reopening.</small>` : ""}<br><label class="sr" for="bs${b.id}" style="position:absolute;left:-999px">Status for ${esc(b.reference)}</label><select id="bs${b.id}" ${locked || noReopen || pendingQuote ? "disabled" : ""}>${statusOptions.map((s) => `<option ${s === b.status ? "selected" : ""}>${s}</option>`).join("")}</select></td>
    <td><label class="sr" for="bp${b.id}" style="position:absolute;left:-999px">Provider for ${esc(b.reference)}</label><select id="bp${b.id}" ${locked || linkLock ? "disabled" : ""}><option value="">Unassigned</option>${elig.map((p) => `<option value="${p.id}" ${p.id === b.provider_id ? "selected" : ""}>${esc(p.name)} (${esc(p.city)})</option>`).join("")}</select>${!elig.length && !locked ? `<br><small class="muted">No approved provider in this category</small>` : ""}</td>
    <td>${actions}${pendingQuote && !elig.length ? `<br><small class="muted">Approve an eligible provider before quoting.</small>` : ""}${linkView}${["Approved", "Accepted"].includes(b.status) ? `<br><button class="btn alt sm" style="margin-top:6px" data-code="${b.id}">${b.completion_code ? "New code" : "Issue code"}</button>` : ""}${paymentAction}${b.completion_code ? `<br><small>Code: <strong>${esc(b.completion_code)}</strong></small>` : ""}${b.rating ? `<br><small title="${esc(b.feedback || "")}">${stars(b.rating)}${b.feedback ? " " + esc(b.feedback) : ""}</small>` : ""}</td></tr>`;
  };
  const bookingsView = () => {
    if (!bks.length) return `<div class="empty"><div class="ico"><i data-lucide="inbox"></i></div><h3>${T("No bookings yet")}</h3><p>Customer requests will appear here.</p></div>`;
    return `<div class="ofilter"><div><label for="oq">${T("Search bookings")}</label><input id="oq" type="search" value="${esc(owner.q || "")}" placeholder="Reference, customer, phone, city"></div><div><label for="os">${T("Status")}</label><select id="os"><option value="">All statuses</option>${["Pending Quote", "Pending", "Approved", "Accepted", "Completed", "Cancelled"].map((s) => `<option ${owner.s === s ? "selected" : ""}>${s}</option>`).join("")}</select></div><div><label for="od1">Scheduled from</label><input id="od1" type="date" value="${esc(owner.d1 || "")}"></div><div><label for="od2">to</label><input id="od2" type="date" value="${esc(owner.d2 || "")}"></div></div>
    <section class="card trk-owner" id="ownTrack" hidden></section><div class="tbl-wrap" tabindex="0" role="region" aria-label="Bookings table, scroll horizontally"><table class="bt"><caption>${bks.length} booking(s)</caption><thead><tr>${["Reference", "Customer", "Service", "Price (₹)", "Address", "Scheduled", "Notes", "Location", "Status", "Provider", "Action"].map((h) => `<th scope="col">${h}</th>`).join("")}</tr></thead><tbody id="tb"></tbody></table></div><div id="tbe"></div>`;
  };
  const fillRows = () => {
    const q = (owner.q || "").toLowerCase(), s = owner.s || "";
    const d1 = owner.d1 || "", d2 = owner.d2 || "", day = (b) => new Date(b.scheduled_at).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
    const rows = bks.filter((b) => (!s || b.status === s) && (!d1 || day(b) >= d1) && (!d2 || day(b) <= d2) && (!q || [b.reference, b.customer_name, b.phone, b.city, b.address, b.category_name].join(" ").toLowerCase().includes(q)));
    $("#tb").innerHTML = rows.map(bkRow).join(""); $("#tbe").innerHTML = rows.length ? "" : `<p class="muted" style="padding:12px">${T("No bookings match these filters.")}</p>`;
    bindRows(); bindCodes(); bindPay();
  };
  const feeForm = () => `<form class="card" id="feeForm"><h3>Membership fees (&#8377;)</h3><div class="field"><label>Monthly fee<input name="monthly" type="number" min="1" step="1" value="${fees.monthly ?? ""}"></label></div><div class="field"><label>Annual fee<input name="annual" type="number" min="1" step="1" value="${fees.annual ?? ""}"></label></div><p class="muted">Leave blank to hide a plan. Providers can pay online or by cash/UPI; record offline payments using the controls below.</p><button class="btn sm" type="submit">Save fees</button></form><form class="card" id="commForm"><h3>Sajilo commission (%)</h3><div class="field"><label>Default commission on completed jobs<input name="percent" type="number" min="0" max="100" step="0.1" value="${comm.percent}" required></label></div><p class="muted">Applies to jobs completed from now on. Jobs already completed keep their old rate. You can set a different rate for a single provider below.</p><button class="btn sm" type="submit">Save commission</button></form>`;
  const settingsView = () => `<form class="card" id="whatsappTemplateForm"><h2 style="font-size:1.5rem">WhatsApp booking template</h2><p class="muted">Enter the exact approved template name from Meta. The template must already exist in the WhatsApp Business Account connected to Sajilo.</p><div class="field"><label for="whatsapp-template-name">Template name</label><input id="whatsapp-template-name" name="template_name" value="${esc(waTemplate.template_name)}" minlength="1" maxlength="100" pattern="[a-z0-9_]+" autocomplete="off" required><small class="muted">Language: ${esc(waTemplate.language)}. Save the same language in Meta for this template.</small></div><button class="btn sm" type="submit">Save template name</button></form>${deliveryView()}`;
  const paymentsView = () => onlinePayments.length ? `<p class="muted">Latest 100 Razorpay order and quote-link payments. Captured payments that could not be applied are marked for owner review; resolve or refund them in Razorpay Dashboard.</p><div class="tbl-wrap" tabindex="0" role="region" aria-label="Online payments"><table class="bt"><thead><tr><th>${T("Time")}</th><th>Type / reference</th><th>Payer</th><th>Gross</th><th>Credits</th><th>${T("Cash")}</th><th>${T("Status")}</th><th>Razorpay IDs</th></tr></thead><tbody>${onlinePayments.map((p) => `<tr><td>${esc(fmt(new Date(p.created_at * 1000)))}</td><td>${p.kind === "booking" ? `Booking ${esc(p.booking_reference || "")}${p.checkout_type === "payment_link" ? " · Payment Link" : ""}` : `${esc(p.membership_plan)} membership`}</td><td>${esc(p.payer_name)}</td><td>${p.gross_paise != null ? inr(Number(p.gross_paise) / 100) : "&mdash;"}</td><td>${Number(p.credit_paise) > 0 ? "&minus;" + inr(Number(p.credit_paise) / 100) : "&mdash;"}</td><td>${inr(Number(p.amount_paise) / 100)}</td><td><strong>${esc(p.status)}</strong>${p.status === "paid_conflict" ? `<br><small>Owner review required</small>` : ""}</td><td><small style="overflow-wrap:anywhere">${esc(p.razorpay_order_id || (p.checkout_type === "payment_link" ? "Creating payment link" : "Creating order"))}<br>${esc(p.razorpay_payment_id || "")}</small></td></tr>`).join("")}</tbody></table></div>` : `<div class="empty"><div class="ico"><i data-lucide="credit-card"></i></div><h3>No online payments yet</h3><p>Verified Razorpay booking, quote-link and membership payments will appear here.</p></div>`;
  const deliveryView = () => `<section class="card" aria-labelledby="wa-delivery-title"><div class="bk-top"><h2 id="wa-delivery-title" style="font-size:1.5rem">WhatsApp delivery tracking</h2><button class="btn alt sm" id="wa-refresh" type="button">Refresh statuses</button></div>
    <p class="note">${waDelivery.webhook_credentials_configured ? "Webhook secrets and sender IDs are configured. Meta must still verify the callback and subscribe the WABA; the Replit WhatsApp Business connection must also be authorized for outgoing sends." : "Setup required: add WHATSAPP_APP_SECRET and WHATSAPP_WEBHOOK_VERIFY_TOKEN as Replit Secrets; confirm the phone-number ID and WABA ID; then configure the Meta callback."}<br>Callback path: <code>/sajilo-api/whatsapp/webhook</code><br>Last signed Meta webhook: ${waDelivery.last_webhook_received_at ? esc(fmt(new Date(waDelivery.last_webhook_received_at * 1000))) : "Not received yet"}</p>
    <p class="muted"><strong>Accepted is not delivered.</strong> Sent means Meta sent the message; only Delivered or Read confirms receipt. Incoming webhook entries record only message metadata and the sender's last four digits; message bodies are not stored and Sajilo does not automatically reply. Refreshing does not send a message.</p>
    ${waDelivery.messages.length ? `<div class="tbl-wrap" tabindex="0" role="region" aria-label="WhatsApp delivery and incoming message events"><table class="bt"><thead><tr><th>${T("Time")}</th><th>${T("Booking")}</th><th>Direction</th><th>From / to</th><th>${T("Status")}</th><th>Meta error</th><th>Template / type / message ID</th></tr></thead><tbody>${waDelivery.messages.map((m) => `<tr><td>${esc(fmt(new Date(m.updated_at * 1000)))}</td><td>${esc(m.booking_reference || (m.direction === "inbound" ? "Incoming message" : "External / test"))}</td><td>${m.direction === "inbound" ? "Incoming" : "Outgoing"}</td><td>${m.recipient_suffix ? `${m.direction === "inbound" ? "From" : "To"} ••••${esc(m.recipient_suffix)}` : "—"}</td><td><strong>${esc(m.status)}</strong><br><small>${esc(m.source === "webhook" ? "Meta callback" : "App send result")}</small></td><td>${m.error_code ? `<strong>${esc(m.error_code)}</strong><br>` : ""}${esc(m.error_message || "—")}</td><td>${esc(m.direction === "inbound" ? `Incoming ${m.message_type || "message"}` : m.template_name || "Not recorded")}<br><small style="overflow-wrap:anywhere">${esc(m.id.startsWith("wamid.") ? m.id : "")}</small></td></tr>`).join("")}</tbody></table></div>` : `<p class="muted">No tracked WhatsApp events yet. Booking sends, incoming messages and authenticated Meta delivery updates will appear here.</p>`}</section>`;
  const providerIdentityView = (p) => {
    if (!p.application_status) return "";
    const d = p.identity_document, labels = { draft: "Draft — awaiting private ID upload", submitted: "Submitted for owner review", needs_resubmission: "Replacement ID requested", approved: "Provider application approved", rejected: "Provider application rejected" };
    const docLabels = { pending_review: "Awaiting manual owner review", verified: "Reviewed by Sajilo owner (not a government check)", needs_resubmission: "Replacement requested", rejected: "Not accepted" };
    const actions = d ? `<div class="actions"><button class="btn alt sm" data-doc-view="${p.id}">Open private ID</button>${d.status === "pending_review" ? `<button class="btn sm" data-doc-review="verified" data-id="${p.id}">Mark reviewed</button><button class="btn alt sm" data-doc-review="needs_resubmission" data-id="${p.id}">Request replacement</button><button class="btn danger sm" data-doc-review="rejected" data-id="${p.id}">Reject application</button>` : ["needs_resubmission", "verified"].includes(d.status) && p.application_status === "submitted" ? `<button class="btn alt sm" data-doc-review="needs_resubmission" data-id="${p.id}">Request replacement</button><button class="btn danger sm" data-doc-review="rejected" data-id="${p.id}">Reject application</button>` : d.status === "needs_resubmission" ? `<button class="btn danger sm" data-doc-review="rejected" data-id="${p.id}">Reject application</button>` : ""}</div>` : "";
    return `<section class="note" style="margin-top:12px"><strong>Provider ID review:</strong> ${esc(labels[p.application_status] || p.application_status)}<br>
      ${d ? `${T("Document")}: ${d.document_type === "masked_aadhaar" ? "Masked Aadhaar" : "Other government ID"} · ${esc(docLabels[d.status] || d.status)} · ${Math.ceil(Number(d.size_bytes || 0) / 1024)} KB${d.delete_after ? `<br>Scheduled deletion: ${esc(new Date(Number(d.delete_after) * 1000).toLocaleDateString())}` : ""}${d.review_reason ? `<br>Review note: ${esc(d.review_reason)}` : ""}` : "No document metadata available."}
      ${p.application_review_reason && !(d && d.review_reason) ? `<br>Owner note: ${esc(p.application_review_reason)}` : ""}
      <br><small>Manual evidence review only; not Aadhaar/UIDAI authentication or a police/background check. Private access is restricted to the owner and logged.</small>${actions}</section>`;
  };
  const provView = () => feeForm() + (pvs.length ? pvs.map((p) => `<article class="card bk"><div class="bk-top"><strong>${esc(p.name)}</strong><span class="badge s-${esc(p.status)}">${esc(p.status)}</span></div><div class="meta"><span>${esc(p.category_name)}</span><span>${esc(p.city)}</span><span>${Number(p.experience)} yrs</span><span>${esc(p.email)}</span><span>${esc(p.mobile)}</span></div><p style="margin:0">${esc(p.bio)}</p>${providerIdentityView(p)}${[p.profile_photo, ...(p.work_photos || [])].filter(Boolean).length && p.status === "approved" ? `<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">${[p.profile_photo, ...(p.work_photos || [])].filter(Boolean).map((id) => `<div><img src="${photoUrl(id)}" alt="Photo of ${esc(p.name)}" width="64" height="64" loading="lazy" style="width:64px;height:64px;border-radius:8px;object-fit:cover;display:block"><button class="btn danger sm" style="margin-top:3px;width:100%" data-adph="${id}">${T("Remove")}</button></div>`).join("")}</div>` : ""}<p style="margin:8px 0 0"><strong>Membership:</strong> ${p.membership_active ? `Active ${esc(p.membership_plan)} till ${esc(p.membership_expires)}` : p.membership_expires ? `Expired on ${esc(p.membership_expires)}` : "None"}</p>${p.status === "approved" ? `<div class="actions"><label class="sr" for="mm${p.id}" style="position:absolute;left:-999px">Payment method</label><select id="mm${p.id}" style="width:90px"><option>${T("Cash")}</option><option>UPI</option><option>Other</option></select><label class="sr" for="ma${p.id}" style="position:absolute;left:-999px">Custom amount</label><input id="ma${p.id}" type="number" min="0" step="1" placeholder="Custom ₹ (optional)" style="width:130px">${fees.monthly ? `<button class="btn gold sm" data-mem="monthly" data-id="${p.id}">Activate monthly</button>` : ""}${fees.annual ? `<button class="btn gold sm" data-mem="annual" data-id="${p.id}">Activate annual</button>` : ""}</div>` : ""}<div class="actions"><label class="sr" for="pc${p.id}" style="position:absolute;left:-999px">Commission percent</label><input id="pc${p.id}" type="number" min="0" max="100" step="0.1" value="${p.commission_override ?? ""}" placeholder="Default ${comm.percent}%" style="width:120px"><button class="btn alt sm" data-comm="${p.id}">Save commission %</button></div><div class="actions"><button class="btn alt sm" data-reset="${p.id}">Password reset code</button>${p.status !== "approved" ? `<button class="btn sm" data-pv="approved" data-id="${p.id}" ${p.application_status && (p.application_status !== "submitted" || p.identity_document?.status !== "verified") ? `disabled title="Review the applicant's ID document first."` : ""}>Approve</button>` : ""}${p.status !== "rejected" && (!p.application_status || p.application_status === "approved") ? `<button class="btn alt sm" data-pv="rejected" data-id="${p.id}">Reject</button>` : ""}<button class="btn danger sm" data-provider-delete="${p.id}">Delete provider</button></div></article>`).join("") : `<div class="empty"><div class="ico"><i data-lucide="users-round"></i></div><h3>No provider applications</h3><p>Applications from the provider registration page will land here.</p></div>`);
  const catForm = (c = {}) => `<form class="card" data-cf="${c.id || ""}"><h3>${c.id ? "Edit " + esc(c.name) : "Add category"}</h3><div class="field"><label>${T("Name")}<input name="name" value="${esc(c.name || "")}" required></label></div><div class="field"><label>Description<textarea name="description" rows="2" required>${esc(c.description || "")}</textarea></label></div><div class="row2"><div class="field"><label>Icon<select name="icon">${icons.map((i) => `<option ${i === c.icon ? "selected" : ""}>${i}</option>`).join("")}</select></label></div><div class="field"><label>Base price (INR ₹)<input name="base_price" type="number" min="0" step="0.01" value="${c.base_price ?? ""}" required></label></div></div><div class="actions"><button class="btn sm">${c.id ? "Save changes" : "Add category"}</button>${c.id ? `<button type="button" class="btn alt sm" data-cancel>${T("Cancel")}</button>` : ""}</div></form>`;
  const custForm = () => `<form class="card" id="customerForm"><h3>Add customer</h3><p class="muted">A one-time password-reset code will appear after creation. Share it privately so the customer can set a password.</p><div class="row2"><div class="field"><label for="new-customer-name">${T("Full name")}</label><input id="new-customer-name" name="name" minlength="2" maxlength="100" autocomplete="name" required></div><div class="field"><label for="new-customer-mobile">${T("Mobile number")}</label><input id="new-customer-mobile" name="mobile" type="tel" autocomplete="tel" placeholder="98XXXXXXXX" required></div></div><div class="field"><label for="new-customer-email">${T("Email (optional)")}</label><input id="new-customer-email" name="email" type="email" maxlength="254" autocomplete="email"></div><button class="btn sm" type="submit">Add customer</button></form>${newCustomerReset ? `<div class="note" role="status"><strong>${esc(newCustomerReset.name)} ka account ban gaya.</strong><br>One-time reset code: <strong style="font-size:1.4rem;letter-spacing:.2em">${esc(newCustomerReset.code)}</strong><br><small>${newCustomerReset.expires} minutes mein expire hoga. Customer ko privately share karein.</small><div class="actions"><button class="btn alt sm" type="button" data-dismiss-customer-code>Hide code</button></div></div>` : ""}`;
  const custView = () => custForm() + (cus.length ? cus.map((c) => `<article class="card bk"><div class="bk-top"><strong>${esc(c.name)}</strong><span class="badge">${Number(c.booking_count)} booking(s)</span></div><div class="meta">${c.email ? `<span>${esc(c.email)}</span>` : ""}<span>${esc(c.mobile)}</span>${c.last_phone ? `<span>Booking phone: ${esc(c.last_phone)}</span>` : ""}${c.last_address ? `<span>${esc(c.last_address)}</span>` : ""}<span>Joined ${esc((c.created_at || "").slice(0, 10))}</span></div><div class="actions"><button class="btn alt sm" data-reset="${c.id}">Password reset code</button><button class="btn danger sm" data-customer-delete="${c.id}">Delete and anonymize</button></div></article>`).join("") : `<div class="empty"><div class="ico"><i data-lucide="users-round"></i></div><h3>No customers yet</h3><p>Customer sign-ups will appear here with their contact details.</p></div>`);
  const fbView = () => { const r = bks.filter((b) => b.rating); return r.length ? `<p class="muted">Average rating: <strong>${(r.reduce((t, b) => t + b.rating, 0) / r.length).toFixed(1)} / 5</strong> from ${r.length} review(s). Completed work value: <strong>${inr(bks.filter((b) => b.status === "Completed").reduce((t, b) => t + Number(b.price || 0), 0))}</strong></p>` + r.sort((a, b) => (b.feedback_at || "").localeCompare(a.feedback_at || "")).map((b) => `<article class="card bk"><div class="bk-top"><span class="ref">${esc(b.reference)}</span> <strong aria-label="${b.rating} out of 5">${stars(b.rating)}</strong></div><div class="meta"><span>${esc(b.category_name)}</span><span>Customer: ${esc(b.customer_name)}</span><span>Provider: ${esc(b.provider_name || "-")}</span></div>${b.feedback ? `<p style="margin:0">&ldquo;${esc(b.feedback)}&rdquo;</p>` : ""}</article>`).join("") : `<div class="empty"><div class="ico"><i data-lucide="star"></i></div><h3>No feedback yet</h3><p>Customer ratings appear here after completed jobs.</p></div>`; };
  const catView = () => `<div class="grid" style="align-items:start">${catForm()}${S.categories.map((c) => `<div class="card"><div class="ico">${catIco(c)}</div><h3>${esc(c.name)}</h3><p class="muted">${esc(c.description)}</p><p class="price">${inr(c.base_price)} &middot; ${c.provider_count} provider(s)</p><div class="actions"><label class="btn alt sm" style="cursor:pointer"><i data-lucide="image-up"></i> ${c.image_version != null ? "Change" : "Add"} image<input type="file" accept="image/png,image/jpeg,image/webp" data-img="${c.id}" hidden></label>${c.image_version != null ? `<button class="btn alt sm" data-imgdel="${c.id}">Remove image</button>` : ""}<button class="btn alt sm" data-edit="${c.id}"><i data-lucide="pencil"></i> Edit</button><button class="btn danger sm" data-del="${c.id}"><i data-lucide="trash-2"></i> Delete</button></div></div>`).join("")}</div>`;
   const addProvider = () => {
     if (dirty && !confirm("Adding a provider will discard unsaved changes after creation. Continue?")) return;
     const dl = document.createElement("dialog");
     dl.setAttribute("aria-labelledby", "add-provider-title");
     dl.style.cssText = "width:min(560px,calc(100vw - 32px));max-height:90vh;overflow:auto";
     dl.innerHTML = `<h2 id="add-provider-title" style="font-size:1.8rem">Add Provider</h2>
     <p class="muted">Create a provider account. Share the login details privately with the provider.</p>
     <div id="provider-form-error" role="alert"></div>
     <form id="add-provider-form">
       <div class="field"><label for="provider-name">${T("Full name")}</label><input id="provider-name" name="name" minlength="2" maxlength="100" autocomplete="name" required></div>
       <div class="row2"><div class="field"><label for="provider-email">Email / login ID</label><input id="provider-email" name="email" type="email" maxlength="254" autocomplete="off" required></div>
       <div class="field"><label for="provider-mobile">${T("Mobile number")}</label><input id="provider-mobile" name="mobile" type="tel" autocomplete="tel" placeholder="98XXXXXXXX" required></div></div>
       <div class="field"><label for="provider-password">Provider password</label><input id="provider-password" name="password" type="password" minlength="8" maxlength="128" autocomplete="new-password" aria-describedby="provider-password-help" required><small id="provider-password-help" class="muted">At least 8 characters. Do not use your admin password.</small></div>
       <div class="row2"><div class="field"><label for="provider-city">Location / city</label><input id="provider-city" name="city" value="${LOCATION}" minlength="2" maxlength="100" required></div>
       <div class="field"><label for="provider-category">Service category</label><select id="provider-category" name="category_id" required>${catOpts("", "Choose a trade")}</select></div></div>
       <div class="row2"><div class="field"><label for="provider-experience">${T("Years of experience")}</label><input id="provider-experience" name="experience" type="number" min="0" max="60" step="1" value="0" required></div>
       <div class="field"><label for="provider-status">Account status</label><select id="provider-status" name="status"><option value="approved">Approved — ready for jobs</option><option value="pending">Pending — review later</option></select></div></div>
       <div class="field"><label for="provider-bio">About their work (optional)</label><textarea id="provider-bio" name="bio" rows="3" maxlength="1500"></textarea></div>
       <p class="muted">Approved providers appear in the public directory and can sign in. Pending providers cannot sign in until approved.</p>
       <div class="actions"><button class="btn" type="submit">Create Provider</button><button class="btn alt" type="button" id="cancel-add-provider">${T("Cancel")}</button></div>
     </form>`;
     document.body.appendChild(dl);
     dl.addEventListener("close", () => dl.remove(), { once: true });
     $("#cancel-add-provider", dl).onclick = () => dl.close();
     let saving = false;
     dl.addEventListener("cancel", (e) => { if (saving) e.preventDefault(); });
     $("#add-provider-form", dl).onsubmit = async (e) => {
       e.preventDefault(); if (saving || busy) return;
       const d = Object.fromEntries(new FormData(e.currentTarget));
       d.name = d.name.trim(); d.email = d.email.trim(); d.city = d.city.trim();
       d.category_id = Number(d.category_id); d.experience = Number(d.experience);
       const button = e.submitter, cancel = $("#cancel-add-provider", dl);
       saving = busy = true; button.disabled = cancel.disabled = true;
       $("#provider-form-error", dl).textContent = "";
       let created = false;
       try {
         await api("/owner/providers", { method: "POST", body: d }); created = true;
         $("#provider-password", dl).value = "";
         dl.close(); dirty = false; tab = "providers"; await fetchAll(); draw();
         toast("Provider added.");
       } catch (er) {
         if (created) { toast("Provider created. Refresh to load the updated list."); }
         else { $("#provider-form-error", dl).innerHTML = errBox(er.message); }
       } finally {
         saving = busy = false; button.disabled = cancel.disabled = false;
       }
     };
     dl.showModal(); $("#provider-name", dl).focus();
   };
   const draw = () => {
    owner.tab = tab; const tabs = [["bookings", "Bookings"], ["providers", "Providers"], ["customers", "Customers"], ["feedback", "Feedback"], ["payments", "Online payments"], ["categories", "Categories"], ["settings", "Settings"]];
    show(`<div class="wrap page-head"><div class="bk-top"><h1 style="font-size:clamp(2rem,5vw,3rem)">Owner desk</h1><div class="actions" style="margin:0"><a class="btn alt" href="/rewards-settings" data-link><i data-lucide="gift"></i> Referral rewards</a><button class="btn" id="add-provider"><i data-lucide="user-plus"></i> Add Provider</button></div></div><div class="stats">${[["Total bookings", sum.total_bookings], ["Pending", sum.pending_bookings], ["Completed", sum.completed_bookings], ["Providers to review", sum.pending_providers], ["Approved providers", sum.approved_providers], ["Customers", sum.total_customers], ["Commission earned", inr(sum.commission_earned)], ["Booking payments recorded", inr(bks.filter((b) => b.payment_status === "Paid").reduce((t, b) => t + Number(b.price || 0), 0))], ["Cash recorded (bookings)", inr(bks.reduce((t, b) => t + Number(b.cash_paid_paise || 0), 0) / 100)], ["Credits applied", inr(bks.reduce((t, b) => t + Number(b.credit_paid_paise || 0) - Number(b.credit_restored_paise || 0), 0) / 100)], ["Cash refunded", inr(bks.reduce((t, b) => t + Number(b.payment_refunded_paise || 0), 0) / 100)], ["Payment due (completed)", inr(bks.filter((b) => b.status === "Completed" && b.payment_status !== "Paid").reduce((t, b) => t + Number(b.price || 0), 0))]].map(([l, n]) => `<div class="stat"><b>${n}</b>${l}</div>`).join("")}</div>
    <div class="tabs" role="tablist">${tabs.map(([k, l]) => `<button role="tab" aria-selected="${k === tab}" data-tab="${k}">${l}</button>`).join("")}</div><div class="list" id="tv">${tab === "bookings" ? bookingsView() : tab === "providers" ? provView() : tab === "customers" ? custView() : tab === "feedback" ? fbView() : tab === "payments" ? paymentsView() : tab === "categories" ? catView() : settingsView()}</div></div>`);
     $("#add-provider").onclick = addProvider;
     app.querySelectorAll("[data-tab]").forEach((b) => b.onclick = () => { if (dirty && !confirm("Discard unsaved changes?")) return; dirty = false; tab = b.dataset.tab; draw(); });
    const act = async (fn, msg) => { if (busy) return; busy = true; try { await fn(); await fetchAll(); dirty = false; toast(msg); draw(); } catch (e) { toast(e.message); } finally { busy = false; } };
    bindRows = () => {
      app.querySelectorAll("[data-save]").forEach((b) => b.onclick = () => {
        const id = b.dataset.save, bk = bks.find((x) => String(x.id) === id), st = $("#bs" + id).value, pr = $("#bp" + id).value;
        const body = {}, prv = $("#bpr" + id).value;
        if (prv !== "" && Number(prv) !== Number(bk.price)) { if (!(Number(prv) >= 0)) return toast("Enter a valid price."); body.price = Number(prv); }
        if (st !== bk.status && st !== "Accepted") body.status = st;
        if ((pr ? Number(pr) : null) !== bk.provider_id) body.provider_id = pr ? Number(pr) : null;
        if (!Object.keys(body).length) return toast("Nothing changed.");
        act(() => api("/owner/bookings/" + id, { method: "PATCH", body }), "Booking updated.");
      });
      app.querySelectorAll("[data-quote]").forEach((b) => b.onclick = async () => {
        const id = b.dataset.quote, bk = bks.find((x) => String(x.id) === id);
        const price = Number($("#bpr" + id).value), provider = Number($("#bp" + id).value);
        if (!Number.isFinite(price) || price < 1) return toast("Enter a final price of at least ₹1.");
        if (!Number.isInteger(provider) || provider <= 0) return toast("Assign an approved provider before sending the quote.");
        if (!confirm(`Approve ${bk.reference} at ${inr(price)} and create its Razorpay payment link?`)) return;
        if (busy) return;
        busy = true; b.disabled = true;
        try {
          const result = await api("/owner/bookings/" + id + "/quote", { method: "POST", body: { price, provider_id: provider } });
          await fetchAll(); dirty = false;
          toast(result.whatsapp_queued
            ? `Quote approved for ${bk.reference}; payment link created and WhatsApp update queued.`
            : `Quote approved for ${bk.reference}; payment link is in My bookings. WhatsApp notification was not queued because the customer has not opted in.`);
          draw();
        } catch (e) { toast(e.message); }
        finally { busy = false; if (b.isConnected) b.disabled = false; }
      });
      app.querySelectorAll("[data-cancel-quote]").forEach((b) => b.onclick = () => {
        const bk = bks.find((x) => String(x.id) === b.dataset.cancelQuote);
        if (!bk || !confirm(`Cancel quote request ${bk.reference}?`)) return;
        act(() => api("/owner/bookings/" + bk.id, { method: "PATCH", body: { status: "Cancelled" } }), "Quote request cancelled.");
      });
    };
    app.querySelectorAll("[data-reset]").forEach((b) => b.onclick = async () => { if (busy) return; busy = true; try { const r = await api("/owner/users/" + b.dataset.reset + "/reset-code", { method: "POST" }); const card = b.closest("article"); card.querySelector(".reset-note")?.remove(); const n = document.createElement("div"); n.className = "note reset-note"; n.setAttribute("role", "status"); n.innerHTML = `Reset code: <strong style="font-size:1.4rem;letter-spacing:.2em">${esc(r.code)}</strong><br><small>Tell this to the user. Valid for ${r.expires_in_minutes} minutes.</small>`; card.appendChild(n); } catch (e) { toast(e.message); } finally { busy = false; } });
     if ($("#customerForm")) $("#customerForm").onsubmit = async (e) => {
       e.preventDefault(); if (busy) return;
       const form = e.currentTarget, button = form.querySelector("button[type=submit]");
       busy = true; button.disabled = true;
       try {
         const result = await api("/owner/customers", { method: "POST", body: {
           name: form.name.value.trim(), email: form.email.value.trim(), mobile: form.mobile.value.trim(),
         } });
         newCustomerReset = { name: result.name, code: result.reset_code, expires: result.expires_in_minutes };
         dirty = false;
         try { await fetchAll(); }
         catch { draw(); toast("Customer created. Keep the reset code visible and refresh the customer list."); return; }
         draw(); toast("Customer added. Share the reset code privately.");
       } catch (error) { toast(error.message); }
       finally { busy = false; }
     };
     app.querySelector("[data-dismiss-customer-code]")?.addEventListener("click", () => { newCustomerReset = null; draw(); });
     app.querySelectorAll("[data-customer-delete]").forEach((button) => button.onclick = () => {
       const customer = cus.find((c) => String(c.id) === button.dataset.customerDelete);
       if (!customer) return;
       const dialog = document.createElement("dialog");
       dialog.setAttribute("aria-labelledby", "delete-customer-title");
       dialog.innerHTML = `<h3 id="delete-customer-title">Delete ${esc(customer.name)}?</h3><p class="muted">This disables login and removes the customer's contact details, booking phone, address, map pin, notes and feedback. Booking dates, service/status, prices and payment history remain under “Deleted customer”. This cannot be undone. Pending, approved or accepted bookings and an active Razorpay checkout must be resolved first.</p><div class="actions"><button class="btn danger" value="yes">Delete and anonymize</button><button class="btn alt" value="no">${T("Cancel")}</button></div>`;
       document.body.appendChild(dialog); dialog.showModal();
       dialog.querySelectorAll("button").forEach((choice) => choice.onclick = () => {
         const shouldDelete = choice.value === "yes"; dialog.close(); dialog.remove();
         if (shouldDelete) act(
           () => api("/owner/customers/" + customer.id, { method: "DELETE" }),
           "Customer access removed; booking and payment history retained anonymously."
         );
       });
       dialog.addEventListener("cancel", () => dialog.remove(), { once: true });
     });
    app.querySelectorAll("[data-adph]").forEach((b) => b.onclick = () => { if (confirm("Remove this photo?")) act(() => api("/owner/photos/" + b.dataset.adph, { method: "DELETE" }), "Photo removed."); });
    app.querySelectorAll("[data-mem]").forEach((b) => b.onclick = () => { const ca = $("#ma" + b.dataset.id).value, amt = ca !== "" ? Number(ca) : fees[b.dataset.mem]; if (confirm("Record " + b.dataset.mem + " membership payment of " + inr(amt) + " as received?")) act(() => api("/owner/providers/" + b.dataset.id + "/membership", { method: "POST", body: { plan: b.dataset.mem, method: $("#mm" + b.dataset.id).value, amount: ca } }), "Membership activated."); });
    app.querySelectorAll("[data-comm]").forEach((b) => b.onclick = () => act(() => api("/owner/providers/" + b.dataset.comm + "/commission", { method: "PUT", body: { percent: $("#pc" + b.dataset.comm).value } }), "Commission saved."));
    if ($("#commForm")) $("#commForm").onsubmit = (e) => { e.preventDefault(); act(() => api("/owner/commission", { method: "PUT", body: { percent: e.target.percent.value } }), "Commission saved."); };
    if ($("#feeForm")) $("#feeForm").onsubmit = (e) => { e.preventDefault(); const f = e.target; act(() => api("/owner/membership-fees", { method: "PUT", body: { monthly: f.monthly.value, annual: f.annual.value } }), "Fees saved."); };
    if ($("#whatsappTemplateForm")) $("#whatsappTemplateForm").onsubmit = (e) => { e.preventDefault(); act(() => api("/owner/whatsapp-template", { method: "PUT", body: { template_name: e.target.template_name.value.trim() } }), "WhatsApp template name saved."); };
    if ($("#wa-refresh")) $("#wa-refresh").onclick = async () => {
      if (busy) return;
      busy = true; const button = $("#wa-refresh"); button.disabled = true;
      try {
        waDelivery = await api("/owner/whatsapp-delivery");
        // Replace only tracking, preserving an unsaved template-name edit.
        button.closest("section").outerHTML = deliveryView();
        $("#wa-refresh").onclick = button.onclick;
        icons_(); toast("WhatsApp statuses refreshed.");
      } catch (e) { toast(e.message); } finally { busy = false; if (button.isConnected) button.disabled = false; }
    };
    bindPay = () => app.querySelectorAll("[data-pay]").forEach((b) => b.onclick = () => act(() => api("/owner/bookings/" + b.dataset.pay + "/payment", { method: "POST", body: { status: b.dataset.to, method: $("#pm" + b.dataset.pay).value } }), b.dataset.to === "Paid" ? "Marked as paid." : "Marked as unpaid."));
    bindCodes = () => app.querySelectorAll("[data-code]").forEach((b) => b.onclick = () => act(() => api("/owner/bookings/" + b.dataset.code + "/completion-code", { method: "POST" }), "Completion code issued. Tell it to the customer."));
    if (tab === "bookings" && bks.length) { fillRows(); $("#oq").oninput = (e) => { owner.q = e.target.value; fillRows(); }; $("#os").onchange = (e) => { owner.s = e.target.value; fillRows(); }; $("#od1").onchange = (e) => { owner.d1 = e.target.value; fillRows(); }; $("#od2").onchange = (e) => { owner.d2 = e.target.value; fillRows(); }; }
    app.querySelectorAll("[data-pv]").forEach((b) => b.onclick = () => act(() => api("/owner/providers/" + b.dataset.id, { method: "PATCH", body: { status: b.dataset.pv } }), "Provider " + b.dataset.pv + "."));
     app.querySelectorAll("[data-doc-view]").forEach((b) => b.onclick = () => {
       const link = document.createElement("a");
       link.href = API + "/owner/providers/" + encodeURIComponent(b.dataset.docView) + "/identity-document";
       link.target = "_blank"; link.rel = "noopener"; document.body.appendChild(link); link.click(); link.remove();
     });
     app.querySelectorAll("[data-doc-review]").forEach((b) => b.onclick = () => {
       const id = b.dataset.id, decision = b.dataset.docReview;
       const titles = { verified: "Mark document reviewed", needs_resubmission: "Request a replacement ID", rejected: "Reject provider application" };
       const dialog = document.createElement("dialog");
       dialog.setAttribute("aria-labelledby", "provider-review-title");
       dialog.innerHTML = `<form id="provider-review-form"><h2 id="provider-review-title">${titles[decision]}</h2><p class="muted">This is a manual Sajilo review, not government or background verification. Do not enter full ID numbers in the review note.</p><div class="field"><label for="provider-review-reason">Review reason</label><textarea id="provider-review-reason" minlength="5" maxlength="500" required></textarea></div><div class="actions"><button class="btn" type="submit">Save decision</button><button class="btn alt" type="button" data-review-cancel>${T("Cancel")}</button></div><div id="provider-review-error" role="alert"></div></form>`;
       document.body.appendChild(dialog);
       dialog.addEventListener("close", () => dialog.remove(), { once: true });
       dialog.querySelector("[data-review-cancel]").onclick = () => dialog.close();
       dialog.querySelector("#provider-review-form").onsubmit = async (event) => {
         event.preventDefault(); if (busy) return;
         const form = event.currentTarget, submit = event.submitter, reason = $("#provider-review-reason", dialog).value.trim();
         if (reason.length < 5) return toast("Enter a short review reason.");
         busy = true; submit.disabled = true;
         try {
           const result = await api("/owner/providers/" + id + "/identity-review", { method: "POST", body: { decision, reason } });
           dialog.close(); await fetchAll(); dirty = false; draw(); toast(result.message);
         } catch (error) {
           $("#provider-review-error", dialog).innerHTML = errBox(error.message); icons_();
         } finally { busy = false; if (submit.isConnected) submit.disabled = false; }
       };
       dialog.showModal(); $("#provider-review-reason", dialog).focus();
     });
    app.querySelectorAll("[data-provider-delete]").forEach((b) => b.onclick = () => {
      const provider = pvs.find((p) => String(p.id) === b.dataset.providerDelete);
      if (!provider) return;
      const dl = document.createElement("dialog");
      dl.setAttribute("aria-labelledby", "delete-provider-title");
       dl.innerHTML = `<h3 id="delete-provider-title">Delete ${esc(provider.name)}?</h3><p class="muted">This permanently removes the provider's login, profile, photos, membership, application and ID document records. Any private ID file is queued for deletion; limited pseudonymous access-log entries may remain. Existing bookings and the provider name in their history will be kept. Deletion is blocked while Approved or Accepted jobs are assigned; reassign or cancel those first.</p><div class="actions"><button class="btn danger" value="y">Delete provider</button><button class="btn alt" value="n">${T("Cancel")}</button></div>`;
      document.body.appendChild(dl); dl.showModal();
      dl.querySelectorAll("button").forEach((button) => button.onclick = () => {
        const shouldDelete = button.value === "y"; dl.close(); dl.remove();
        if (shouldDelete) act(
          () => api("/owner/providers/" + provider.id, { method: "DELETE" }),
          "Provider deleted. Booking history was retained."
        );
      });
      dl.addEventListener("cancel", () => dl.remove(), { once: true });
    });
    const shrink = (file) => new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file), img = new Image();
      img.onload = () => { const s = Math.min(1, 480 / Math.max(img.width, img.height)), c = document.createElement("canvas"); c.width = Math.max(1, Math.round(img.width * s)); c.height = Math.max(1, Math.round(img.height * s)); c.getContext("2d").drawImage(img, 0, 0, c.width, c.height); URL.revokeObjectURL(url); c.toBlob((b) => b ? resolve(b) : reject(new Error("Could not process this image.")), "image/webp", 0.85); };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("Choose a valid PNG, JPEG or WebP image.")); };
      img.src = url;
    });
    app.querySelectorAll("[data-img]").forEach((inp) => inp.onchange = () => { const f = inp.files[0]; if (!f) return; act(async () => { const blob = await shrink(f); await api("/owner/categories/" + inp.dataset.img + "/image", { method: "PUT", rawBody: blob, contentType: blob.type }); }, "Category image saved."); });
    app.querySelectorAll("[data-imgdel]").forEach((b) => b.onclick = () => act(() => api("/owner/categories/" + b.dataset.imgdel + "/image", { method: "DELETE" }), "Image removed."));
    app.querySelectorAll("[data-cf]").forEach((f) => f.onsubmit = (e) => { e.preventDefault(); const d = Object.fromEntries(new FormData(f)); d.base_price = Number(d.base_price); const id = f.dataset.cf; act(() => api("/owner/categories" + (id ? "/" + id : ""), { method: id ? "PATCH" : "POST", body: d }), id ? "Category saved." : "Category added."); });
    app.querySelectorAll("[data-edit]").forEach((b) => b.onclick = () => { const c = S.categories.find((x) => String(x.id) === b.dataset.edit); b.closest(".card").outerHTML = catForm(c); icons_(); const f = $(`[data-cf="${c.id}"]`); $("input", f).focus(); $("[data-cancel]", f).onclick = draw; f.onsubmit = (e) => { e.preventDefault(); const d = Object.fromEntries(new FormData(f)); d.base_price = Number(d.base_price); act(() => api("/owner/categories/" + c.id, { method: "PATCH", body: d }), "Category saved."); }; });
    app.querySelectorAll("[data-del]").forEach((b) => b.onclick = () => {
      const c = S.categories.find((x) => String(x.id) === b.dataset.del); const dl = document.createElement("dialog");
      dl.innerHTML = `<h3>Delete ${esc(c.name)}?</h3><p class="muted">This cannot be undone. Categories with bookings or providers cannot be deleted.</p><div class="actions"><button class="btn danger" value="y">Delete</button><button class="btn alt" value="n">${T("Cancel")}</button></div>`;
      document.body.appendChild(dl); dl.showModal();
      dl.querySelectorAll("button").forEach((x) => x.onclick = () => { const y = x.value === "y"; dl.close(); dl.remove(); if (y) act(() => api("/owner/categories/" + c.id, { method: "DELETE" }), "Category deleted."); });
      dl.addEventListener("cancel", () => dl.remove());
    });
    SJ.ownerTracking(tab === "bookings" ? $("#ownTrack") : null, bks.filter((b) => b.status === "Accepted"));
    icons_();
  };
  await fetchAll(); draw();
  poll(async () => { if (location.pathname !== "/owner-admin" || busy || dirty || document.querySelector("dialog[open],form:focus-within,input:focus,select:focus,textarea:focus")) return; try { await fetchAll(); draw(); } catch (e) { toast(e.message); } });
}

const SJ = window.SajiloSchedule({ S, API, $, app, esc, fmt, api, toast, icons_, show, go, errBox });
const C = window.SajiloCustomer({
  payBreakdown: (d) => R.breakdown(d), schedule: SJ, S, API, WA, $, app, esc, inr, fmt, catIco, api, toast, icons_, show, go, ensureRef, errBox, shrinkImg, waLink, reviewView, refreshDashboard: () => dashboard(),
  isBusy: () => busy, setBusy: (v) => { busy = v; },
});
const R = window.SajiloReferrals({
  S, $, app, esc, inr, api, toast, icons_, show, go, errBox, pay: startRazorpayPayment,
  isBusy: () => busy, setBusy: (v) => { busy = v; },
});
/* Language switching: never erase typed input, consents or an open payment dialog. */
function langNote(m) {
  let n = $("#langNote");
  if (!m) { if (n) n.remove(); return; }
  if (!n) { n = document.createElement("p"); n.id = "langNote"; n.className = "lang-note wrap"; n.setAttribute("role", "status"); n.setAttribute("data-testid", "text-lang-note"); app.before(n); }
  n.textContent = m; n.setAttribute("lang", I.lang);
}
app.addEventListener("input", () => { formDirty = true; });
app.addEventListener("change", (e) => { if (!e.target.closest("#hs, #oq, [data-lang-switch]")) formDirty = true; });
I.onChange((l) => {
  const dialogOpen = !!document.querySelector("dialog[open]");
  if (formDirty || dialogOpen || busy) {
    // Never redraw: keep typed values, files, consents and any payment step exactly as they are.
    // The held screen and document lang stay truthfully in the language the screen is drawn in.
    const keep = I.held || shownLang;
    if (keep !== l) {
      I.hold(keep);
      langNote(I.TU("Language changed to {to}. This screen stays in {from} until you leave it, so your entries, consent and payment step are kept.", { to: I.NAMES[l], from: I.NAMES[keep] }));
      return;
    }
    // Switched back to the language this screen is drawn in: nothing to redraw.
    I.release(); langNote(""); return;
  }
  I.release();
  const y = window.scrollY; route().then(() => window.scrollTo(0, y));
});
(async () => { try { await loadSession(); } catch (e) { toast(e.message); } route(); })();
})();
