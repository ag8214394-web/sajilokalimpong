const { test } = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const root = path.join(__dirname, "..");
const read = (p) => fs.readFileSync(path.join(root, p), "utf8");

function load(lang) {
  const store = { "sajilo.lang": lang };
  const ctx = { console: { warn() {}, error() {} } };
  ctx.window = ctx;
  ctx.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };
  ctx.document = { documentElement: {}, readyState: "complete", addEventListener() {}, querySelectorAll: () => [] };
  ctx.addEventListener = () => {};
  vm.createContext(ctx);
  vm.runInContext(read("static/i18n/core.js"), ctx);
  const keys = [];
  const add = ctx.SajiloI18n.add;
  ctx.SajiloI18n.add = (f, e) => { keys.push(...Object.keys(e)); add(f, e); };
  for (const f of fs.readdirSync(path.join(root, "static/i18n"))) if (f !== "core.js") vm.runInContext(read("static/i18n/" + f), ctx);
  return { I: ctx.SajiloI18n, keys, doc: ctx.document };
}

test("saved language sets document lang", () => {
  const { doc, I } = load("ne");
  assert.equal(doc.documentElement.lang, "ne");
  assert.equal(I.lang, "ne");
});

test("every catalog key has Hindi and Nepali text", () => {
  const { I, keys } = load("hi");
  assert.ok(keys.length > 500);
  assert.deepEqual(I.audit(keys), []);
});

test("unknown system text shows a visible English fallback marker", () => {
  const { I } = load("hi");
  assert.equal(I.T("Some uncatalogued server sentence."), "[अंग्रेज़ी] Some uncatalogued server sentence.");
  const ne = load("ne").I;
  assert.match(ne.TM("Another unknown message"), /^\[अंग्रेजी\] /);
});

test("placeholders fill in translations and English", () => {
  const { I } = load("hi");
  assert.match(I.T("From {price}", { price: "₹500" }), /₹500/);
  assert.equal(load("en").I.T("From {price}", { price: "₹500" }), "From ₹500");
});

test("orig() never translates user content and marks it", () => {
  const { I } = load("hi");
  const html = I.orig("Pending");
  assert.match(html, /<span class="orig" translate="no"[^>]*>Pending<\/span>/);
  assert.equal(I.orig(""), "");
});

test("owner tools force English while chosen language persists", () => {
  const { I } = load("ne");
  I.setForcedEnglish(true);
  assert.equal(I.T("Pending"), "Pending");
  assert.notEqual(I.TU("Owner tools are shown in English only."), "Owner tools are shown in English only.");
  I.setForcedEnglish(false);
  assert.notEqual(I.T("Pending"), "Pending");
});

test("dates use Gregorian IST locale with Latin digits", () => {
  const { I } = load("hi");
  assert.match(I.locale(), /ca-gregory-nu-latn/);
});

test("an edited English screen keeps its truthful lang until navigation releases it", () => {
  const { I, doc } = load("en");
  I.onChange((lang) => { if (lang !== "en") I.hold("en"); });
  I.setLang("hi");
  assert.equal(I.lang, "hi");
  assert.equal(I.active, "en");
  assert.equal(doc.documentElement.lang, "en");
  assert.equal(I.T("Pending"), "Pending");
  I.release();
  assert.equal(doc.documentElement.lang, "hi");
  assert.notEqual(I.T("Pending"), "Pending");
});

test("English-source privacy clauses are preserved and individually marked as English", () => {
  const { I, doc } = load("en");
  const policy = {
    dataset: {}, innerHTML: "<strong>Passwords</strong> stay private and are hashed.",
    attrs: { "data-i18n-html": "privacy.02" },
    getAttribute(k) { return this.attrs[k] ?? null; },
    hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k); },
    setAttribute(k, v) { this.attrs[k] = v; },
  };
  doc.querySelectorAll = (selector) => selector === "[data-i18n-html]" ? [policy] : [];
  I.applyStatic(doc);
  const original = policy.innerHTML;
  I.setLang("ne");
  assert.equal(policy.innerHTML, original);
  assert.equal(policy.getAttribute("lang"), "en");
  assert.equal(doc.documentElement.lang, "ne");
});

test("no automatic translation or DOM walker", () => {
  for (const f of fs.readdirSync(path.join(root, "static/i18n"))) {
    const s = read("static/i18n/" + f);
    assert.ok(!/new MutationObserver|createTreeWalker|translate\.googleapis|fetch\(|XMLHttpRequest/.test(s), f);
  }
});

test("emergency page: server tel links, sources, verified date, no SPA link, no invented numbers", () => {
  const s = read("templates/emergency.html");
  assert.match(s, /href="tel:\{\{ c\.number \}\}"/);
  assert.match(s, /href="tel:\{\{ a\.number \}\}"/);
  assert.match(s, /\{\{ c\.source_url \}\}/);
  assert.match(s, /<time datetime="\{\{ verified_on \}\}"/);
  assert.ok(!s.includes("data-link"));
  assert.ok(!/tel:(112|101)\b/.test(s));
  assert.ok(!s.includes("payment_trust_footer"));
  assert.match(s, /does not dispatch/);
  assert.match(s, /_lang_switch\.html/);
});

test("every surface has the language switch", () => {
  for (const t of ["templates/index.html", "templates/privacy_policy.html", "templates/emergency.html"]) {
    const s = read(t);
    assert.ok(s.includes("_lang_switch.html") && s.includes("_i18n_scripts.html"), t);
  }
});

test("privacy policy clearly discloses sensitive data, purpose, consent and safeguards", () => {
  const policy = read("templates/privacy_policy.html");
  const translations = read("static/i18n/privacy.js");
  for (const phrase of ["GPS and precise location", "dispatch", "Provider government ID, including Aadhaar",
    "manual provider-application review", "Personal profile details", "WhatsApp messages", "separate consent",
    "role-based access", "CSRF checks", "owner/admin", "five minutes", "message body"]) {
    assert.ok(policy.toLowerCase().includes(phrase.toLowerCase()), `missing privacy disclosure: ${phrase}`);
  }
  for (const key of ["privacy.36", "privacy.37", "privacy.38", "privacy.39", "privacy.40", "privacy.41"]) {
    assert.match(policy, new RegExp(`data-i18n-html="${key}"`));
    assert.ok(translations.includes(`"${key}"`), `missing localized privacy summary: ${key}`);
  }
});

test("referral owner-terms accessor and editor binding are unchanged", () => {
  const s = read("static/referrals.js");
  assert.match(s, /function ownerTerms\(data\) \{[^\n]*\}/);
  assert.ok(s.includes("${esc(ownerTerms(d))}</textarea>"));
  assert.match(read("static/app.js"), /async function startRazorpayPayment\(orderPath, orderBody, afterPaid, o/);
});
