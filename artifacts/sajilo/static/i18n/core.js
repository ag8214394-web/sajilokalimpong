/* Sajilo interface language (English / Hindi / Nepali).
   Manual catalogs only: nothing is ever sent to a translation service.
   Only explicit T() calls and explicitly marked static fragments ([data-i18n]) are localised.
   User- and owner-authored content is never passed through T(). There is no MutationObserver. */
(function () {
  var KEY = "sajilo.lang", LANGS = ["en", "hi", "ne"];
  var NAMES = { en: "English", hi: "हिन्दी", ne: "नेपाली" };
  var FALLBACK = { hi: "[अंग्रेज़ी]", ne: "[अंग्रेजी]" };
  var CAT = Object.create(null), FEATURES = Object.create(null), missing = new Set(), subs = [];
  var lang = "en", forced = false, held = null;
  try { var saved = localStorage.getItem(KEY); if (LANGS.indexOf(saved) >= 0) lang = saved; } catch (e) {}
  document.documentElement.lang = lang;

  function fill(s, v) { return v ? String(s).replace(/\{(\w+)\}/g, function (m, k) { return Object.prototype.hasOwnProperty.call(v, k) ? String(v[k]) : m; }) : String(s); }
  function add(feature, entries) {
    FEATURES[feature] = Object.keys(entries).length;
    Object.keys(entries).forEach(function (k) { CAT[k] = entries[k]; });
  }
  function translateIn(l, key, v) {
    if (l === "en") return fill(key, v);
    var e = CAT[key], t = e ? e[l === "hi" ? 0 : 1] : null;
    if (t == null || t === "") {
      if (!missing.has(key)) { missing.add(key); if (window.console) console.warn("[Sajilo i18n] Missing " + l + " text, showing English:", key); }
      return FALLBACK[l] + " " + fill(key, v);
    }
    return fill(t, v);
  }
  /* UI text in the page language (English while an English-only owner surface is open). */
  function T(key, v) { return translateIn(active(), key, v); }
  /* Text always in the visitor's chosen language, e.g. the notice that owner tools are English-only. */
  function TU(key, v) { return translateIn(lang, key, v); }
  /* A system message from the server: catalogued messages are translated, anything else is marked as English. */
  function TM(msg) { if (msg == null || msg === "") return ""; msg = String(msg); return /[\u0900-\u097F]/.test(msg) ? msg : T(msg); }
  function active() { return held || (forced ? "en" : lang); }
  function locale() { var l = active(); return l === "hi" ? "hi-IN-u-ca-gregory-nu-latn" : l === "ne" ? "ne-IN-u-ca-gregory-nu-latn" : "en-IN"; }
  /* User- or owner-authored text. Caller passes already-escaped HTML. Never translated. */
  function orig(html, opts) {
    if (html == null || html === "") return "";
    var tag = active() !== "en" && !(opts && opts.noTag) ? ' <small class="orig-tag">' + T("original, not translated") + "</small>" : "";
    return '<span class="orig" translate="no" lang="">' + html + "</span>" + tag;
  }
  function applyStatic(root) {
    (root || document).querySelectorAll("[data-i18n]").forEach(function (el) {
      if (el.dataset.i18nSrc == null) el.dataset.i18nSrc = el.getAttribute("data-i18n") || el.textContent.trim();
      el.textContent = T(el.dataset.i18nSrc); el.setAttribute("lang", active());
    });
    (root || document).querySelectorAll("[data-i18n-html]").forEach(function (el) {
      // Catalog HTML is authored in this repository (static fragments), never user content.
      if (el.dataset.i18nSrc == null) el.dataset.i18nSrc = el.getAttribute("data-i18n-html");
      var key = el.dataset.i18nSrc;
      if (el.dataset.i18nEn == null) el.dataset.i18nEn = el.innerHTML;
      // Keep the detailed privacy clauses in their English source until a full,
      // reviewed legal translation exists; never erase them for a missing key.
      if (key.indexOf("privacy.") === 0 && lang !== "en") {
        el.innerHTML = el.dataset.i18nEn; el.setAttribute("lang", "en");
      } else {
        el.innerHTML = active() === "en" ? el.dataset.i18nEn : T(key);
        el.setAttribute("lang", active());
      }
    });
    (root || document).querySelectorAll("[data-i18n-attr]").forEach(function (el) {
      el.getAttribute("data-i18n-attr").split(",").forEach(function (a) {
        a = a.trim(); var store = "data-i18n-orig-" + a;
        if (!el.hasAttribute(store)) el.setAttribute(store, el.getAttribute(a) || "");
       el.setAttribute(a, T(el.getAttribute(store)));
      });
    });
    syncSwitches();
  }
  function syncSwitches() {
    document.querySelectorAll("[data-lang-switch]").forEach(function (box) {
      box.hidden = false;
      box.querySelectorAll("[data-lang]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-lang") === lang)); });
    });
  }
  function setLang(l, persist) {
    if (LANGS.indexOf(l) < 0 || l === lang) { syncSwitches(); return false; }
    lang = l;
    if (persist !== false) { try { localStorage.setItem(KEY, l); } catch (e) {} }
    document.documentElement.lang = held || l;
    subs.forEach(function (f) { try { f(l); } catch (e) { if (window.console) console.error(e); } });
    applyStatic(document);
    return true;
  }
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[data-lang-switch] [data-lang]");
    if (!b) return;
    e.preventDefault();
    setLang(b.getAttribute("data-lang"));
  });
  window.addEventListener("storage", function (e) { if (e.key === KEY && LANGS.indexOf(e.newValue) >= 0) setLang(e.newValue, false); });

  window.SajiloI18n = {
    T: T, TU: TU, TM: TM, add: add, orig: orig, fill: fill, locale: locale, applyStatic: applyStatic, setLang: setLang,
    get lang() { return lang; }, get active() { return active(); }, LANGS: LANGS, NAMES: NAMES, missing: missing, features: FEATURES,
    has: function (key) { return !!CAT[key]; },
    setForcedEnglish: function (on) { forced = !!on; },
    /* Keep the already-rendered screen in the language it was drawn in (an edited form or open
       dialog is never redrawn on a switch). T() and document lang follow the held language until release(). */
    hold: function (l) { if (LANGS.indexOf(l) < 0) return; held = l; document.documentElement.lang = l; },
    release: function () { held = null; document.documentElement.lang = lang; },
    get held() { return held; },
    get forcedEnglish() { return forced; },
    onChange: function (f) { subs.push(f); },
    /* For tests: list catalog keys lacking a translation in either language. */
    audit: function (keys) { return keys.filter(function (k) { var e = CAT[k]; return !e || !e[0] || !e[1]; }); },
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { applyStatic(document); });
})();
