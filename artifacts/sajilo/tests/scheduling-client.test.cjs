/* Isolated scheduling client regression tests: no browser, real GPS or network. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const code = fs.readFileSync(path.join(__dirname, "../static/scheduling.js"), "utf8");
const settle = () => new Promise((resolve) => setImmediate(resolve));

function harness({ denySync = false, rejectPoint = false, deferStart = false, unconfirmed = false } = {}) {
  const toasts = [], beacons = [], cleared = [], timers = new Map(), events = {};
  let serial = 0, success, error, resolveStart, watches = 0;
  const button = { disabled: false }, msg = { innerHTML: "" }, consent = { checked: true };
  const panel = { dataset: { trk: "42" }, isConnected: true };
  const doc = {
    hidden: false, addEventListener: (name, callback) => { events[name] = callback; },
    querySelector: () => null, querySelectorAll: () => [panel],
  };
  const location = { pathname: "/provider/dashboard" };
  const api = async (url) => {
    if (url.endsWith("/start")) {
      if (deferStart) await new Promise((resolve) => { resolveStart = resolve; });
      return { sharing: true, state: "waiting" };
    }
    if (rejectPoint) throw new Error("Sharing is not active. Start it explicitly for this accepted job.");
    return unconfirmed ? {} : { sharing: true, state: "live", updated_at: new Date().toISOString() };
  };
  const sandbox = {
    window: { addEventListener: () => {}, SajiloI18n: { T: (s, v) => String(s).replace(/\{(\w+)\}/g, (_m, k) => v?.[k] ?? `{${k}}`), TM: (s) => s, orig: (s) => s,
      locale: () => "en-IN", active: "en", onChange: () => {} } }, document: doc, location, console, Date, URLSearchParams,
    navigator: { geolocation: {
      watchPosition: (ok, bad) => { success = ok; error = bad; watches++; if (denySync) bad({ code: 1 }); return 11; },
      clearWatch: (id) => cleared.push(id),
    } },
    setTimeout: (fn, delay) => { const id = ++serial; timers.set(id, { fn, delay }); return id; },
    clearTimeout: (id) => timers.delete(id),
    fetch: (_url, options) => { beacons.push(JSON.parse(options.body)); return Promise.resolve({ ok: true }); },
  };
  vm.runInNewContext(code, sandbox);
  const core = {
    S: { user: { id: 7, role: "provider" }, csrf: "synthetic-token" }, API: "/sajilo-api", app: {},
    $: (selector) => selector === "input[type=checkbox]" ? consent :
       selector === "[data-msg]" ? msg : selector === "[data-trk-start]" ? button : null,
    esc: String, fmt: String, api, toast: (text) => toasts.push(text), icons_: () => {}, show: () => {},
    errBox: String, go: () => {},
  };
  const schedule = sandbox.window.SajiloSchedule(core);
  schedule.providerSync([{ id: 42, status: "Accepted" }]);
  return { schedule, toasts, beacons, cleared, timers, events, doc, location, consent,
    start: () => button.onclick(),
    point: () => success({ coords: { latitude: 27.06, longitude: 88.47, accuracy: 5 } }),
    deny: () => error({ code: 1 }), watches: () => watches, resolveStart: () => resolveStart() };
}

test("permission denial never claims location was shared and clears even a synchronous watch", async () => {
  const h = harness({ denySync: true });
  await h.start();
  assert.equal(h.watches(), 1);
  assert.deepEqual(h.cleared, [11]);
  assert.equal(h.toasts.length, 0);
  assert.equal(h.beacons[0].state, "denied");
  assert.equal(h.timers.size, 0);
});

test("success is announced only after the first confirmed point; hiding clears the watch", async () => {
  const h = harness();
  await h.start();
  assert.match(h.toasts[0], /Waiting/);
  assert.equal(h.toasts.includes("Location shared with your customer."), false);
  h.point();
  await settle();
  assert.equal(h.toasts.filter((t) => t === "Location shared with your customer.").length, 1);
  h.doc.hidden = true;
  h.events.visibilitychange();
  assert.deepEqual(h.cleared, [11]);
  assert.equal(h.beacons[0].state, "paused");
  assert.equal(h.timers.size, 0);
});

test("full terminal server error clears GPS rather than scheduling endless retries", async () => {
  const h = harness({ rejectPoint: true });
  await h.start();
  h.point();
  await settle();
  assert.deepEqual(h.cleared, [11]);
  assert.equal(h.timers.size, 0);
  assert.match(h.schedule.providerPanel({ id: 42, status: "Accepted" }), /Sharing ended for this job/);
});

test("two-hour deadline stops the watch even without any position callback", async () => {
  const h = harness();
  await h.start();
  const limit = [...h.timers.values()].find((v) => v.delay === 7200000);
  assert.ok(limit);
  limit.fn();
  assert.deepEqual(h.cleared, [11]);
  assert.equal(h.beacons[0].state, "paused");
});

test("late start response after navigation pauses remotely without opening GPS", async () => {
  const h = harness({ deferStart: true });
  const pending = h.start();
  await settle();
  h.location.pathname = "/schedule";
  h.resolveStart();
  await pending;
  assert.equal(h.watches(), 0);
  assert.equal(h.beacons[0].state, "paused");
});

test("no consent means no location watch or optimistic success", async () => {
  const h = harness();
  h.consent.checked = false;
  await h.start();
  assert.equal(h.watches(), 0);
  assert.equal(h.toasts.length, 0);
});

test("a missing server confirmation cannot fabricate a live or successful update", async () => {
  const h = harness({ unconfirmed: true });
  await h.start();
  h.point();
  await settle();
  assert.equal(h.toasts.includes("Location shared with your customer."), false);
  assert.match(h.schedule.providerPanel({ id: 42, status: "Accepted" }), /server did not confirm/);
  assert.match(h.schedule.providerPanel({ id: 42, status: "Accepted" }), /Waiting for location/);
});

test("booking picker defaults to today, offers real time slots, and has no alert signup", async () => {
  const today = new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
  const apiCalls = [];
  let response = {
    date: today, available: true, reason: "", next_available_date: null,
    slots: [{
      id: 9, category_id: 3, provider_id: null, provider_name: null,
      start_at: `${today}T05:30:00.000Z`, end_at: `${today}T06:30:00.000Z`,
      remaining: 1, available: true, reason: "",
    }],
  };
  const dateInput = { value: "" }, list = { innerHTML: "", isConnected: true, querySelectorAll: () => [] };
  let chips = [];
  const root = {
    _html: "",
    set innerHTML(html) {
      this._html = html;
      dateInput.value = html.match(/<input id="sdate"[^>]*value="([^"]*)"/)?.[1] || "";
      chips = [...html.matchAll(/data-day="([^"]+)"/g)].map((match) => ({
        dataset: { day: match[1] }, attributes: {},
        setAttribute(name, value) { this.attributes[name] = value; },
      }));
    },
    get innerHTML() { return this._html; },
    querySelector(selector) { return selector === "#sdate" ? dateInput : selector === "#slotList" ? list : null; },
    querySelectorAll(selector) { return selector === "[data-day]" ? chips : []; },
  };
  const doc = { hidden: false, addEventListener() {}, querySelector() { return null; }, querySelectorAll() { return []; } };
  const win = {
    addEventListener() {},
    SajiloI18n: { T: (text) => text, TM: (text) => text, orig: (text) => text, locale: () => "en-IN" },
  };
  const location = { pathname: "/book" };
  const sandbox = { window: win, document: doc, location, console, Date, URLSearchParams };
  vm.runInNewContext(code, sandbox);
  const core = {
    S: { user: { id: 7, role: "customer" } }, API: "/sajilo-api", app: {},
    $: (selector, scope) => (scope || doc).querySelector(selector),
    esc: String, fmt: String, api: async (url) => { apiCalls.push(url); return response; },
    toast() {}, icons_() {}, show() {}, errBox: String, go() {},
  };
  const schedule = win.SajiloSchedule(core);
  const picker = schedule.slotPicker(root, { getCat: () => "3", getProv: () => "", onChange() {} });

  assert.equal(dateInput.value, today);
  assert.equal(chips[0].attributes["aria-pressed"], "true");
  await picker.refresh();
  assert.match(apiCalls[0], new RegExp(`^/scheduling/slots\\?.*date=${today}`));
  assert.match(list.innerHTML, /name="slot"/);
  assert.doesNotMatch(list.innerHTML, /alert-offer|Turn on alert|alOffer/i);

  response = { date: today, available: false, reason: "", next_available_date: null, slots: [] };
  await picker.refresh();
  assert.match(list.innerHTML, /No other published times are available/);
  assert.doesNotMatch(list.innerHTML, /availability-alerts|alert-offer|Turn on alert/i);
  assert.ok(apiCalls.every((url) => url.startsWith("/scheduling/slots?")));
});
