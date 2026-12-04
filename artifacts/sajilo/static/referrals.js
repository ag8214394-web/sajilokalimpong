/* Sajilo referral credits: customer rewards page, signup referral block, reviewed booking
   payment (credits + cash), owner rewards settings and finance. Loaded before app.js;
   app.js calls window.SajiloReferrals(core). All money from the server is integer paise. */
window.SajiloReferrals = function (core) {
  const { S, $, app, esc, inr, api, toast, icons_, show, go, errBox } = core;
  let epoch = 0, payDlg = null;
  const token = () => ({ epoch, uid: S.user ? S.user.id : null, path: location.pathname });
  const alive = (t) => t.epoch === epoch && (S.user ? S.user.id : null) === t.uid && location.pathname === t.path;
  const rs = (p) => inr(Number(p || 0) / 100);
  const num = (v) => v != null && v !== "" && isFinite(Number(v));
  const when = (v) => {
    if (v == null || v === "") return "";
    const d = typeof v === "number" ? new Date(v < 1e12 ? v * 1000 : v) : new Date(v);
    return isNaN(d) ? "" : d.toLocaleDateString("en-IN", { dateStyle: "medium", timeZone: "Asia/Kolkata" });
  };
  const MILESTONES = { completed: "Booking completed", completed_paid: "Booking completed and paid" };
  const STATUS_LABEL = { pending: "Pending", credited: "Credited", reversed: "Reversed", ineligible: "Not eligible", expired: "Expired" };
  const cap = (s) => String(s || "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  function ownerTerms(data) { return typeof data?.config?.terms === "string" ? data.config.terms : ""; }

  function leave() {
    if (payDlg) { const d = payDlg; payDlg = null; if (d.open) d.close(); d.remove(); }
  }
  function reset() { epoch++; signup.code = ""; signup.terms = ""; signup.enabled = null; signup.removed = false; signup.program_id = null; leave(); }

  /* ---------- copy / share ---------- */
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch {}
    const ta = document.createElement("textarea"); ta.value = text; ta.setAttribute("readonly", ""); ta.style.cssText = "position:fixed;opacity:0";
    document.body.appendChild(ta); ta.select();
    let ok = false; try { ok = document.execCommand("copy"); } catch {}
    ta.remove(); return ok;
  }

  /* ---------- shared rule summary ---------- */
  function rulesList(c) {
    if (!c) return `<p class="muted" style="margin:0">Sajilo has not published reward rules yet. No rewards are earned until it does.</p>`;
    const r = (k, v) => v ? `<div><dt>${k}</dt><dd>${v}</dd></div>` : "";
    return `<dl class="rw-rules">${r("Reward per qualifying friend", num(c.reward_paise) ? rs(c.reward_paise) + " in booking credits" : "")}${r("Earned when", esc(MILESTONES[c.milestone] || cap(c.milestone)))}${r("Friend's booking must be at least", num(c.qualifying_min_paise) ? rs(c.qualifying_min_paise) : "")}${r("Credits expire after", num(c.expiry_days) ? Number(c.expiry_days) + " days" : "")}${r("Lifetime limit", num(c.max_referrals) ? Number(c.max_referrals) + " friends, up to " + rs(c.earning_cap_paise) : "")}${r("Use credits on bookings from", num(c.redemption_min_paise) ? rs(c.redemption_min_paise) : "")}${r("Credits per booking", num(c.redemption_percent) ? "Up to " + Number(c.redemption_percent) + "% of the price, max " + rs(c.redemption_max_paise) : "")}</dl>`;
  }
  const termsBlock = (terms, open) => terms ? `<details class="rw-terms" ${open ? "open" : ""}><summary><i data-lucide="scroll-text"></i> Programme terms</summary><div class="rw-terms-body">${esc(terms)}</div></details>` : "";

  /* ---------- customer rewards page ---------- */
  async function rewardsPage() {
    if (!S.user || S.user.role !== "customer") return go(S.user ? "/" : "/login");
    const t = token();
    const d = await api("/referrals");
    if (!alive(t)) return;
    renderRewards(d, t);
  }
  // Append a page, skipping rows already shown (keyed by id) so retries never duplicate entries.
  function mergeById(list, more) {
    const seen = new Set(list.map((x) => x.id).filter((x) => x != null));
    more.forEach((x) => { if (x.id == null || !seen.has(x.id)) { list.push(x); if (x.id != null) seen.add(x.id); } });
    return list;
  }
  async function loadMore(d, t, kind, btn) {
    const cur = d[kind + "_next"]; if (cur == null || core.isBusy()) return;
    core.setBusy(true); btn.disabled = true; btn.textContent = "Loading...";
    let r = null;
    try { r = await api("/referrals/" + (kind === "ledger" ? "ledger" : "invitations") + "?before=" + encodeURIComponent(cur)); }
    catch (er) { if (alive(t)) toast(er.message); }
    finally { core.setBusy(false); }
    if (!alive(t)) return;
    if (!r) { if (btn.isConnected) { btn.disabled = false; btn.textContent = "Try loading older again"; } return; }
    const key = kind === "ledger" ? "ledger" : "invitations";
    d[key] = mergeById((d[key] || []).slice(), r[key] || []);
    d[kind + "_next"] = r[kind + "_next"] ?? null;
    const y = window.scrollY; renderRewards(d, t); window.scrollTo(0, y);
    const f = $("#rwMore_" + kind) || $("#rw-" + (kind === "ledger" ? "led" : "fr") + "-h"); if (f) f.focus({ preventScroll: true });
  }
  function renderRewards(d, t) {
    const link = d.invite_path ? location.origin + d.invite_path : "";
    const inv = d.invitations || [], led = d.ledger || [];
    const counts = { pending: 0, credited: 0, reversed: 0, ineligible: 0 };
    inv.forEach((i) => { if (counts[i.status] != null) counts[i.status]++; });
    const state = d.enabled
      ? `<span class="rw-state on"><i data-lucide="circle-check"></i> Programme active</span>`
      : `<span class="rw-state off"><i data-lucide="circle-pause"></i> ${d.config ? "New invitations paused" : "Not open yet"}</span>`;
    const invite = link
      ? `<div class="rw-link"><label for="rwLink">Your invite link</label><div class="rw-copy"><input id="rwLink" value="${esc(link)}" readonly><button class="btn sm" type="button" id="rwCopy"><i data-lucide="copy"></i> Copy</button></div>
         <p class="rw-code">Code <span class="ref">${esc(d.code)}</span></p>
         <div class="actions"><button class="btn gold sm" type="button" id="rwShare"><i data-lucide="share-2"></i> Share</button><a class="btn alt sm" href="https://wa.me/?text=${encodeURIComponent("I book local help in Kalimpong on Sajilo. Sign up with my link: " + link)}" target="_blank" rel="noopener noreferrer"><i data-lucide="message-circle"></i> Send on WhatsApp</a></div>
         ${d.enabled ? "" : `<p class="rw-warn"><i data-lucide="info"></i> New invitations are paused: friends who sign up now are not linked to you. Friends who already joined through your link still earn you their original reward when their booking qualifies.</p>`}</div>`
      : `<div class="rw-link"><p style="margin:0 0 12px">Create a personal link to invite friends and neighbours.${d.enabled ? "" : " New invitations are paused for now; invitations already accepted are still honoured."}</p><button class="btn" type="button" id="rwMake"><i data-lucide="link"></i> Create my invite link</button><div id="rwMakeMsg"></div></div>`;
    const invRows = inv.length ? `<ul class="rw-inv">${inv.map((i, n) => `<li><span class="rw-dot s-${esc(i.status)}" aria-hidden="true"></span><div><strong>${esc(i.label || "Friend " + (inv.length - n))}</strong><small class="muted">${[i.created_at ? "Joined " + when(i.created_at) : "", i.expires_at && i.status === "pending" ? "Must qualify by " + when(i.expires_at) : "", i.reason ? esc(i.reason) : ""].filter(Boolean).join(" &middot; ")}</small></div><span class="badge rw-b-${esc(i.status)}">${esc(STATUS_LABEL[i.status] || cap(i.status))}</span>${num(i.reward_paise) && Number(i.reward_paise) > 0 ? `<span class="rw-amt">${rs(i.reward_paise)}</span>` : ""}</li>`).join("")}</ul>`
      : `<div class="empty slim"><div class="ico"><i data-lucide="users-round"></i></div><h3>No invitations yet</h3><p>When someone signs up with your link and agrees to the referral, they appear here without their name or number.</p></div>`;
    const ledRows = led.length ? `<div class="tbl-wrap" tabindex="0" role="region" aria-label="Credit ledger"><table class="bt rw-led"><thead><tr><th scope="col">Date</th><th scope="col">Entry</th><th scope="col">Reference</th><th scope="col" class="num">Amount</th><th scope="col">Expires</th></tr></thead><tbody>${led.map((l) => { const a = Number(l.amount_paise || 0); return `<tr><td>${esc(when(l.created_at))}</td><td>${esc(l.description || cap(l.kind || l.type))}</td><td><span class="ref">${esc(l.booking_reference || l.reference || "")}</span></td><td class="num ${a < 0 ? "neg" : "pos"}">${a < 0 ? "&minus;" : "+"}${rs(Math.abs(a))}</td><td>${esc(when(l.expires_at)) || "&mdash;"}</td></tr>`; }).join("")}</tbody></table></div><p class="muted rw-fine">Entries are permanent and private to you. Corrections appear as new entries.</p>`
      : `<p class="muted">No credit activity yet. Rewards appear here only after a friend's booking qualifies.</p>`;
    show(`<div class="wrap page-head"><p class="eyebrow" style="color:var(--red)">Refer a neighbour</p><h1 style="font-size:clamp(2rem,5vw,3.2rem)">Rewards</h1><p class="muted lead-sm">Invite people you know to Sajilo. You earn booking credits only when their own booking qualifies under the published rules. Credits are not cash and cannot be withdrawn or transferred.</p></div>
    <div class="wrap rw-grid">
      <section class="rw-wallet" aria-labelledby="rw-bal-h"><p class="eyebrow">Credit balance</p><h2 id="rw-bal-h" class="rw-bal">${rs(d.balance_paise)}</h2>
        <dl class="rw-sub"><div><dt>Held for a payment</dt><dd>${rs(d.reserved_paise)}</dd></div>${Number(d.debt_paise) > 0 ? `<div><dt>Owed from reversed rewards</dt><dd>${rs(d.debt_paise)}</dd></div>` : ""}</dl>
        ${Number(d.debt_paise) > 0 ? `<p class="rw-wallet-note">A reward you already used was later reversed, so future credits will reduce this amount first.</p>` : ""}
        <p class="rw-wallet-note">Use credits when you pay for an approved booking. You choose each time.</p></section>
      <section class="card rw-invite" aria-labelledby="rw-inv-h"><div class="bk-top"><h2 id="rw-inv-h" style="font-size:1.5rem;margin:0">Your invitation</h2>${state}</div>${invite}</section>
      <section class="card rw-how" aria-labelledby="rw-how-h"><h2 id="rw-how-h" style="font-size:1.4rem">How it works</h2>
        <ol class="rw-steps"><li>Share your link. Your friend signs up and agrees to the referral.</li><li>Their booking is completed${d.config && d.config.milestone === "completed_paid" ? " and paid" : ""} and meets the minimum.</li><li>Credits land in your balance. Only you earn; there is no signup bonus.</li></ol>
        ${rulesList(d.config)}${termsBlock(d.terms)}</section>
      <section class="rw-list" aria-labelledby="rw-fr-h"><div class="bk-top"><h2 id="rw-fr-h" tabindex="-1" style="font-size:1.5rem;margin:0">Invitations</h2><span class="muted">${counts.pending} pending &middot; ${counts.credited} credited &middot; ${counts.reversed + counts.ineligible} not rewarded</span></div>${invRows}${d.invitations_next != null ? `<button class="btn alt sm rw-more" type="button" id="rwMore_invitations">Load older invitations</button>` : ""}</section>
      <section class="rw-list" aria-labelledby="rw-led-h"><h2 id="rw-led-h" tabindex="-1" style="font-size:1.5rem">Credit ledger</h2>${ledRows}${d.ledger_next != null ? `<button class="btn alt sm rw-more" type="button" id="rwMore_ledger">Load older entries</button>` : ""}</section>
    </div>`);
    ["ledger", "invitations"].forEach((k) => { const b = $("#rwMore_" + k); if (b) b.onclick = () => loadMore(d, t, k, b); });
    const c = $("#rwCopy"); if (c) c.onclick = async () => { const ok = await copyText(link); toast(ok ? "Invite link copied." : "Copy did not work. Select the link and copy it."); if (!ok) $("#rwLink").select(); };
    const sh = $("#rwShare"); if (sh) sh.onclick = async () => {
      if (navigator.share) { try { await navigator.share({ title: "Sajilo", text: "Book local help in Kalimpong on Sajilo.", url: link }); return; } catch (e) { if (e && e.name === "AbortError") return; } }
      const ok = await copyText(link); toast(ok ? "Sharing is not available here, so the link was copied." : "Select the link and copy it.");
    };
    const mk = $("#rwMake"); if (mk) mk.onclick = async () => {
      if (core.isBusy()) return; core.setBusy(true); mk.disabled = true; $("#rwMakeMsg").innerHTML = "";
      let next = null;
      try { next = await api("/referrals/code", { method: "POST" }); }
      catch (er) { if (alive(t) && $("#rwMakeMsg")) { $("#rwMakeMsg").innerHTML = errBox(er.message); icons_(); } }
      finally { core.setBusy(false); if (mk.isConnected) mk.disabled = false; }
      if (next && alive(t)) { renderRewards(next, t); toast("Your invite link is ready."); }
    };
  }

  /* ---------- signup referral block ---------- */
  const signup = { code: "", terms: "", enabled: null, removed: false, program_id: null };
  function signupHtml() {
    return `<section class="rw-signup" id="rwSignup" aria-labelledby="rws-h"><div class="skel" style="height:44px"></div></section>`;
  }
  function drawSignup(err) {
    const box = $("#rwSignup"); if (!box) return;
    if (!signup.code || signup.removed) {
      box.innerHTML = `<details class="rw-sd" ${err ? "open" : ""}><summary id="rws-h">Have a referral code? <span class="muted">(optional)</span></summary>
        <div class="field" style="margin-top:10px"><label for="rwsCode">Referral code</label><div class="rw-copy"><input id="rwsCode" autocomplete="off" autocapitalize="characters" maxlength="64" spellcheck="false"><button class="btn alt sm" type="button" id="rwsCheck">Check code</button></div></div>${err ? errBox(err) : ""}</details>`;
      $("#rwsCheck").onclick = () => check($("#rwsCode").value.trim());
      $("#rwsCode").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); check($("#rwsCode").value.trim()); } };
      icons_(); return;
    }
    box.innerHTML = `<div class="rw-ticket"><p class="rw-tag"><i data-lucide="ticket"></i> <span id="rws-h">Referral invitation</span></p>
      <p style="margin:0 0 8px">Code <span class="ref">${esc(signup.code)}</span>. The person who invited you earns booking credits only if your booking qualifies. You do not get a signup bonus, and they never see your details here.</p>
      ${signup.enabled === false ? `<p class="rw-warn"><i data-lucide="circle-pause"></i> New referral invitations are paused, so this code may not be accepted. You can remove it and sign up normally.</p>` : ""}
      ${termsBlock(signup.terms)}
      <label class="consent" for="rwsOk"><input id="rwsOk" type="checkbox"><span>I agree to join through this referral under the terms above.</span></label>
      ${err ? errBox(err) : ""}<button class="btn alt sm" type="button" id="rwsRemove"><i data-lucide="x"></i> Remove code and sign up without it</button></div>`;
    $("#rwsRemove").onclick = () => { signup.removed = true; drawSignup(); toast("Referral code removed."); const p = new URLSearchParams(location.search); if (p.has("ref")) { p.delete("ref"); history.replaceState(history.state, "", location.pathname + (p.toString() ? "?" + p : "")); } };
    icons_();
  }
  async function check(code) {
    if (!code) return drawSignup("Enter a code, or leave this empty to sign up without one.");
    const b = $("#rwsCheck"); if (b) b.disabled = true;
    const t = token();
    try {
      const r = await api("/referrals/signup?code=" + encodeURIComponent(code));
      if (!alive(t)) return;
      if (!r.code) throw new Error("That referral code is not valid. Check it, or sign up without one.");
      Object.assign(signup, { code: r.code, terms: r.terms || "", enabled: r.enabled, removed: false, program_id: r.program_id ?? null });
      drawSignup();
    } catch (er) { if (alive(t)) drawSignup(er.message); }
  }
  async function bindSignup() {
    if (!$("#rwSignup")) return;
    const t = token(), ref = new URLSearchParams(location.search).get("ref");
    try {
      const r = await api("/referrals/signup" + (ref ? "?code=" + encodeURIComponent(ref) : ""));
      if (!alive(t)) return;
      Object.assign(signup, { code: r.code || "", terms: r.terms || "", enabled: r.enabled, removed: false, program_id: r.program_id ?? null });
      drawSignup();
    } catch (er) { if (alive(t)) { signup.code = ""; drawSignup(ref ? er.message + " You can sign up without a referral." : ""); } }
  }
  function signupBody() {
    if (!$("#rwSignup")) return {};
    if (signup.code && !signup.removed) {
      if (!$("#rwsOk") || !$("#rwsOk").checked) throw new Error("Tick the referral consent box, or remove the referral code to sign up without it.");
      if (signup.program_id == null) throw new Error("The referral terms could not be confirmed. Remove the code, or reload the page and try again.");
      return { referral_code: signup.code, referral_program_id: signup.program_id, referral_consent: true };
    }
    const typed = $("#rwsCode") ? $("#rwsCode").value.trim() : "";
    if (typed) throw new Error("Press Check code to review the referral terms, or clear the referral code field.");
    return {};
  }

  /* ---------- booking money breakdown ---------- */
  function breakdown(b, compact) {
    const held = Number(b.credit_reserved_paise || 0), used = Number(b.credit_paid_paise || 0), back = Number(b.credit_restored_paise || 0), ref = Number(b.payment_refunded_paise || 0);
    const hasCash = b.cash_paid_paise != null;
    if (!held && !used && !back && !ref && !hasCash) return "";
    const items = [];
    if (b.price != null) items.push(["Booking price", inr(b.price)]);
    if (held) items.push(["Credits on hold for checkout", rs(held)]);
    if (used) items.push(["Credits used", "&minus;" + rs(used)]);
    if (back) items.push(["Credits returned", rs(back)]);
    if (hasCash) items.push(["Cash recorded", rs(b.cash_paid_paise)]);
    else if (b.payment_status === "Paid") items.push(["Cash", "Not itemised on this older record"]);
    if (ref) items.push(["Cash refunded", rs(ref)]);
    return `<dl class="rw-mini${compact ? " compact" : ""}">${items.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>`;
  }

  /* ---------- reviewed booking payment ---------- */
  function openPay(id, reference, afterPaid) {
    leave();
    const dl = document.createElement("dialog"); dl.className = "detail-dlg rw-pay"; dl.setAttribute("aria-labelledby", "rwp-h");
    document.body.appendChild(dl); payDlg = dl; dl.showModal();
    let use = false, seq = 0, quote = null, stage = "quote", resolveReview = null;
    const finish = (v) => { if (resolveReview) { const r = resolveReview; resolveReview = null; r(v); } };
    dl.addEventListener("close", () => { finish(false); if (payDlg === dl) payDlg = null; dl.remove(); });
    dl.addEventListener("click", (e) => { if (e.target === dl || e.target.closest("[data-close]")) dl.close(); });
    const lines = (g, c, cash) => `<dl class="rw-break"><div><dt>Booking price</dt><dd>${rs(g)}</dd></div><div class="cr"><dt>Credits applied</dt><dd>${c > 0 ? "&minus;" + rs(c) : rs(0)}</dd></div><div class="tot"><dt>Cash to pay</dt><dd>${rs(cash)}</dd></div></dl>`;
    const head = `<p class="eyebrow" style="color:var(--red)">Review payment</p><h2 id="rwp-h" style="font-size:1.6rem">Booking <span class="ref">${esc(reference)}</span></h2>`;
    const msg = (m) => { const el = $("#rwpMsg", dl); if (el) { el.innerHTML = m ? errBox(m) : ""; icons_(); } };
    const drawQuote = (loading, err) => {
      const q = quote, avail = q ? Number(q.available_credit_paise || 0) : 0;
      dl.innerHTML = `${head}<div id="rwpMsg">${err ? errBox(err) : ""}</div>
        ${q ? `<div class="rw-q ${loading ? "dim" : ""}" aria-busy="${loading}">${lines(q.gross_paise, Number(q.credit_paise || 0), Number(q.cash_paise || 0))}</div>` : `<div class="skel" style="height:120px"></div>`}
        <label class="rw-toggle ${avail > 0 ? "" : "off"}" for="rwpUse"><input id="rwpUse" type="checkbox" ${use ? "checked" : ""} ${avail > 0 && !loading ? "" : "disabled"}><span><strong>Use my credits</strong><small>${q ? (avail > 0 ? rs(avail) + " available. The current limits decide how much applies." : "You have no credits available for this booking.") : "Checking your balance..."}</small></span></label>
        ${q ? termsBlock(q.terms) : ""}
        <p class="muted rw-fine">Closing here changes nothing. This is a quote. The amount is confirmed when you continue, before any payment window opens. Cancelling does not automatically issue a cash refund.</p>
        <div class="actions"><button class="btn" type="button" id="rwpGo" ${q && !loading ? "" : "disabled"}>Confirm amount</button><button class="btn alt" type="button" data-close>Close</button></div>`;
      icons_();
      const u = $("#rwpUse", dl); if (u) u.onchange = () => { use = u.checked; load(); };
      const g = $("#rwpGo", dl); if (g) g.onclick = confirm;
    };
    const load = async () => {
      const my = ++seq; drawQuote(true);
      try {
        const q = await api("/payments/bookings/" + encodeURIComponent(id) + "/quote?use_credits=" + use);
        if (my !== seq || !dl.isConnected) return;
        quote = q; if (!(Number(q.available_credit_paise) > 0)) use = false; drawQuote(false);
      } catch (er) {
        if (my !== seq || !dl.isConnected) return;
        if (quote) drawQuote(false, er.message);
        else { dl.innerHTML = `${head}${errBox(er.message)}<div class="actions"><button class="btn sm" type="button" id="rwpRetry">Try again</button><button class="btn alt sm" type="button" data-close>Close</button></div>`; icons_(); $("#rwpRetry", dl).onclick = load; }
      }
    };
    const review = (order) => new Promise((resolve) => {
      if (!dl.isConnected) return resolve(false);
      stage = "review"; resolveReview = resolve;
      const changed = quote && (Number(order.amount) !== Number(quote.cash_paise) || Number(order.credit_paise || 0) !== Number(quote.credit_paise || 0));
      dl.innerHTML = `${head}${changed ? `<div class="note" role="status"><i data-lucide="refresh-cw"></i> The amount changed since your quote. This confirmed breakdown is what will be charged.</div>` : `<p class="ok-line" role="status"><i data-lucide="circle-check"></i> Amount confirmed.</p>`}<div id="rwpMsg"></div>
        ${lines(order.gross_paise != null ? order.gross_paise : (quote ? quote.gross_paise : 0), Number(order.credit_paise || 0), Number(order.amount))}
        ${Number(order.credit_paise) > 0 ? `<p class="muted rw-fine">${rs(order.credit_paise)} of credits are held for this booking while you pay. If you close this or do not finish paying, the hold expires within 15 minutes and the unused credits return to your balance.</p>` : ""}
        <div class="actions"><button class="btn gold" type="button" id="rwpPay"><i data-lucide="lock"></i> Pay ${rs(order.amount)} with Razorpay</button><button class="btn alt" type="button" id="rwpBack">Close</button></div>`;
      icons_();
      $("#rwpPay", dl).onclick = () => { finish(true); dl.close(); };
      $("#rwpBack", dl).onclick = () => { dl.close(); if (Number(order.credit_paise) > 0) toast("Not paid. Your held credits return to your balance within 15 minutes."); };
    });
    async function confirm() {
      if (stage !== "quote") return;
      const g = $("#rwpGo", dl); if (g) { g.disabled = true; g.textContent = "Confirming..."; }
      const u = $("#rwpUse", dl); if (u) u.disabled = true;
      stage = "ordering";
      const res = await core.pay("/payments/bookings/" + encodeURIComponent(id) + "/order", { use_credits: use }, async (order) => {
        if (order && order.zero_cash) {
          if (dl.isConnected) {
            dl.innerHTML = `${head}<p class="ok-line" role="status"><i data-lucide="circle-check"></i> Paid in full with credits. No card or UPI payment was needed.</p>${lines(order.gross_paise, Number(order.credit_paise || 0), 0)}<div class="actions"><button class="btn" type="button" data-close>Done</button></div>`;
            icons_();
          }
          toast("Paid with credits.");
        }
        try { await afterPaid(); } catch {}
      }, { review, onError: (m) => { if (dl.isConnected) { stage = "quote"; drawQuote(false, m); } else toast(m); } });
      if (res === "busy" && dl.isConnected) { stage = "quote"; drawQuote(false, "Another action is still running. Try again in a moment."); }
    }
    load();
  }

  /* ---------- owner rewards settings ---------- */
  const STANDARD_TERMS = "Each referral link can bring one new Sajilo customer per signup, and the new customer must agree to the referral when signing up. Only the person who shares the link earns; there is no signup bonus. A reward is earned only after the new customer's booking reaches the published milestone and minimum amount. For the completed and paid milestone, the minimum is checked against the cash paid minus any refunds; for the completed milestone, against the gross booking price. Rewards are booking credits only: they cannot be withdrawn as cash or transferred. Lifetime limits apply to the number of rewarded referrals and the total earned. Rules are never applied retroactively. If a qualifying booking is cancelled or refunded, its reward is invalidated; if that reward was already spent, future credits are reduced by the same amount. Credits used on a booking are returned with their original expiry if the booking is cancelled or the cash part is fully refunded, but not after a partial refund. Cash refunds are never automatic. The redemption limits published at the time of each checkout apply.";
  const F = [
    ["reward_paise", "Reward per qualifying friend", "rupees", "Between ₹1 and ₹10,00,000."],
    ["qualifying_min_paise", "Minimum qualifying booking", "rupees", "₹0 to ₹10,00,000."],
    ["expiry_days", "Credits expire after (days)", "int", "1 to 3650 days."],
    ["max_referrals", "Lifetime rewarded referrals per customer", "int", "1 to 10000."],
    ["earning_cap_paise", "Lifetime earning cap per customer", "rupees", "At least the reward; up to ₹10,00,00,000."],
    ["redemption_min_paise", "Smallest booking where credits can be used", "rupees", "₹0 to ₹10,00,000."],
    ["redemption_max_paise", "Most credits on one booking", "rupees", "₹1 to ₹10,00,000."],
    ["redemption_percent", "Most of a booking's price payable by credits (%)", "int", "1 to 100."],
  ];
  const RANGE = { reward_paise: [100, 1e8], qualifying_min_paise: [0, 1e8], expiry_days: [1, 3650], max_referrals: [1, 10000], earning_cap_paise: [100, 1e10], redemption_min_paise: [0, 1e8], redemption_max_paise: [100, 1e8], redemption_percent: [1, 100] };
  async function settingsPage() {
    if (!S.user || S.user.role !== "admin") return go(S.user ? "/" : "/owner-admin");
    if (S.user.must_change_password) return go("/owner-admin");
    const t = token();
    const d = await api("/owner/referrals");
    if (!alive(t)) return;
    renderSettings(d, t);
  }
  function renderSettings(d, t) {
    const c = d.config || {}, s = d.summary || {}, recent = d.recent || [];
    const val = (k, kind) => num(c[k]) ? (kind === "rupees" ? String(Number(c[k]) / 100) : String(Number(c[k]))) : "";
    const field = ([k, label, kind, hint]) => `<div class="field"><label for="rf_${k}">${label}</label><div class="${kind === "rupees" ? "rw-rupee" : ""}"><input id="rf_${k}" name="${k}" type="number" inputmode="decimal" ${kind === "rupees" ? `step="0.01" min="0"` : `step="1" min="0"`} value="${esc(val(k, kind))}" required></div><small class="muted">${hint}</small></div>`;
    show(`<div class="wrap page-head"><div class="bk-top"><div><p class="eyebrow" style="color:var(--red)">Owner only</p><h1 style="font-size:clamp(2rem,5vw,3rem)">Referral rewards</h1></div><a class="btn alt sm" href="/owner-admin" data-link><i data-lucide="arrow-left"></i> Owner desk</a></div>
      <p class="muted lead-sm">Set the rules customers see before they invite anyone. Every full save publishes a new rule version; pending invitations keep the version they joined under.</p></div>
    <div class="wrap rw-own">
      <section aria-labelledby="rwo-fin"><h2 id="rwo-fin" style="font-size:1.4rem">Credit finance</h2><div class="stats rw-stats">${[["Issued", s.issued_paise, "Rewards credited to customers"], ["Held at checkout", s.reserved_paise, "Reserved by unpaid payments"], ["Spent on bookings", s.spent_paise, "Reduced cash collected"], ["Revoked", s.revoked_paise, "Reversed or expired"]].map(([l, v, h]) => `<div class="stat"><b>${rs(v)}</b>${l}<small class="muted">${h}</small></div>`).join("")}</div></section>
      <section class="card rw-status" aria-labelledby="rwo-st"><div class="bk-top"><h2 id="rwo-st" style="font-size:1.4rem;margin:0">Programme status</h2><span class="rw-state ${d.enabled ? "on" : "off"}"><i data-lucide="${d.enabled ? "circle-check" : "circle-pause"}"></i> ${d.enabled ? "Accepting new referrals" : d.config ? "Paused" : "Not configured"}</span></div>
        <p class="muted" style="margin:8px 0">${d.enabled ? "Pausing stops new referral attributions immediately. Accepted invitations keep their original rules and expiry, and saved redemption limits still apply at checkout." : d.config ? "No new referrals are being attributed. To resume, review the rules below, tick Accept new referrals and save." : "Nothing is live yet. Fill every field, write the terms and save to publish the first version."}</p>
        <div id="rwoPauseMsg"></div>${d.enabled ? `<button class="btn danger sm" type="button" id="rwoPause"><i data-lucide="circle-pause"></i> Pause new referrals</button>` : ""}</section>
      <form class="card rw-form" id="rwoForm" novalidate aria-labelledby="rwo-rules"><h2 id="rwo-rules" style="font-size:1.4rem">Rules ${c.version ? `<span class="count-pill">Version ${esc(c.version)}</span>` : ""}</h2><div id="rwoMsg"></div>
        <div class="field"><label for="rf_milestone">Reward is earned when</label><select id="rf_milestone" name="milestone" required><option value="" ${c.milestone ? "" : "selected"}>Choose a milestone</option><option value="completed" ${c.milestone === "completed" ? "selected" : ""}>Friend's booking is completed (minimum checked on gross price)</option><option value="completed_paid" ${c.milestone === "completed_paid" ? "selected" : ""}>Friend's booking is completed and paid (minimum checked on cash paid minus refunds)</option></select></div>
        <fieldset class="rw-fs"><legend>Earning</legend><div class="row2">${F.slice(0, 5).map(field).join("")}</div></fieldset>
        <fieldset class="rw-fs"><legend>Using credits at checkout</legend><div class="row2">${F.slice(5).map(field).join("")}</div></fieldset>
        <div class="field"><div class="bk-top"><label for="rf_terms">Additional owner terms</label><button class="btn alt sm" type="button" id="rwoStd"><i data-lucide="file-text"></i> Insert standard terms</button></div><textarea id="rf_terms" name="terms" rows="9" minlength="20" maxlength="5000" required>${esc(ownerTerms(d))}</textarea><small class="muted" id="rwoCount"></small></div>
        ${d.config ? `<div><h3 style="font-size:1rem">Currently published policy</h3>${termsBlock(d.terms)}</div>` : ""}
        <label class="consent" for="rf_enabled"><input id="rf_enabled" type="checkbox" ${d.enabled ? "checked" : ""}><span><strong>Accept new referrals</strong> with these rules once saved.</span></label>
        <label class="consent" for="rf_ack"><input id="rf_ack" type="checkbox"><span>I confirm these terms match what Sajilo will honour: credits only, no cash withdrawal or transfer, no signup bonus, lifetime limits, no retroactive awards, and no automatic cash refunds.</span></label>
        <button class="btn" type="submit">Publish new version</button></form>
      <section aria-labelledby="rwo-rec"><h2 id="rwo-rec" style="font-size:1.4rem">Recent credit activity</h2>${recent.length ? `<div class="tbl-wrap" tabindex="0" role="region" aria-label="Recent referral ledger"><table class="bt rw-led"><thead><tr><th scope="col">Date</th><th scope="col">Entry</th><th scope="col">Customer</th><th scope="col">Booking</th><th scope="col" class="num">Amount</th></tr></thead><tbody>${recent.map((r) => { const a = Number(r.amount_paise || 0); return `<tr><td>${esc(when(r.created_at))}</td><td>${esc(r.description || cap(r.kind || r.type || r.status))}</td><td><span class="ref">${esc(r.customer_ref || r.account_ref || (r.customer_id != null ? "#" + r.customer_id : ""))}</span></td><td><span class="ref">${esc(r.booking_reference || r.reference || "")}</span></td><td class="num ${a < 0 ? "neg" : "pos"}">${a < 0 ? "&minus;" : "+"}${rs(Math.abs(a))}</td></tr>`; }).join("")}</tbody></table></div>` : `<div class="empty slim"><div class="ico"><i data-lucide="receipt-text"></i></div><h3>No credit activity yet</h3><p>Rewards, redemptions and reversals will be listed here with anonymous references.</p></div>`}</section>
    </div>`);
    const terms = $("#rf_terms"), count = () => { $("#rwoCount").textContent = terms.value.trim().length + " of 5000 characters (minimum 20)."; };
    terms.oninput = count; count();
    $("#rwoStd").onclick = () => { if (terms.value.trim() && !confirm("Replace the current terms text with the standard terms?")) return; terms.value = STANDARD_TERMS; count(); terms.focus(); };
    const pause = $("#rwoPause");
    if (pause) pause.onclick = async () => {
      if (core.isBusy() || !confirm("Pause new referrals? Existing accepted invitations keep their rules.")) return;
      core.setBusy(true); pause.disabled = true;
      let next = null;
      try { next = await api("/owner/referrals", { method: "PUT", body: { enabled: false } }); }
      catch (er) { if (alive(t)) { $("#rwoPauseMsg").innerHTML = errBox(er.message); icons_(); } }
      finally { core.setBusy(false); if (pause.isConnected) pause.disabled = false; }
      if (next && alive(t)) { toast("New referrals paused."); renderSettings(next.config !== undefined ? next : await api("/owner/referrals"), t); }
    };
    $("#rwoForm").onsubmit = async (e) => {
      e.preventDefault(); if (core.isBusy()) return;
      const fail = (m, el) => { $("#rwoMsg").innerHTML = errBox(m); icons_(); $("#rwoMsg").scrollIntoView({ block: "center" }); if (el) el.focus(); };
      const body = { enabled: $("#rf_enabled").checked, policy_ack: true, milestone: $("#rf_milestone").value, terms: terms.value.trim() };
      if (!body.milestone) return fail("Choose when a reward is earned.", $("#rf_milestone"));
      for (const [k, label, kind] of F) {
        const el = $("#rf_" + k), raw = el.value.trim();
        if (raw === "" || !isFinite(Number(raw))) return fail(label + " is required.", el);
        const v = kind === "rupees" ? Math.round(Number(raw) * 100) : Number(raw);
        if (!Number.isInteger(v)) return fail(label + " must be a whole number.", el);
        const [lo, hi] = RANGE[k];
        if (v < lo || v > hi) return fail(label + ": " + F.find((x) => x[0] === k)[3], el);
        body[k] = v;
      }
      if (body.earning_cap_paise < body.reward_paise) return fail("The lifetime earning cap must be at least the reward.", $("#rf_earning_cap_paise"));
      if (body.terms.length < 20 || body.terms.length > 5000) return fail("Terms must be between 20 and 5000 characters.", terms);
      if (!$("#rf_ack").checked) return fail("Tick the confirmation to publish these rules.", $("#rf_ack"));
      const btn = e.submitter || $("#rwoForm button[type=submit]");
      core.setBusy(true); btn.disabled = true; $("#rwoMsg").innerHTML = "";
      let next = null;
      try { next = await api("/owner/referrals", { method: "PUT", body }); }
      catch (er) { if (alive(t)) fail(er.message); }
      finally { core.setBusy(false); if (btn.isConnected) btn.disabled = false; }
      if (next && alive(t)) { toast(body.enabled ? "Rules published. New referrals are open." : "Rules saved. New referrals stay paused."); renderSettings(next.config !== undefined ? next : await api("/owner/referrals"), t); }
    };
  }

  return { reset, leave, rewardsPage, settingsPage, signupHtml, bindSignup, signupBody, breakdown, openPay };
};
