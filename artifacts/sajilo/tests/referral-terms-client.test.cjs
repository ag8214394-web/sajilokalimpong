const { test } = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../static/referrals.js"), "utf8");
const helper = source.match(/function ownerTerms\(data\) \{[^\n]*\}/);
assert.ok(helper, "Terms editor uses the tested raw-terms accessor");
assert.ok(source.includes("${esc(ownerTerms(d))}</textarea>"), "Actual owner form binds raw, not generated terms");
const ownerTerms = vm.runInNewContext("(" + helper[0] + ")");

test("unconfigured owner terms do not prefill the generated inactive notice", () => {
  assert.equal(ownerTerms({ config: null, terms: "Rewards are inactive." }), "");
});

test("repeated save and rule changes never accumulate generated policy text", () => {
  const raw = "Additional owner terms without fabricated reward numbers.";
  let stored = raw;
  for (let version = 1; version <= 20; version++) {
    const response = { config: { terms: stored, reward_paise: version * 10000 },
      terms: `GENERATED POLICY: earn ₹${version * 100}; new rules for version ${version}. ` + stored };
    stored = ownerTerms(response);
    assert.equal(stored, raw);
    assert.equal(stored.includes("GENERATED POLICY"), false);
    assert.ok(stored.length < 5000);
  }
});
