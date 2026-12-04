const { test } = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../static/app.js"), "utf8");
const fn = source.slice(source.indexOf("async function startRazorpayPayment("), source.indexOf("async function loadSession("));

function setup(order) {
  const events = [], windows = [];
  const context = { busy: false, api: async (url, opts) => {
    events.push(["api", url, opts.body]);
    return order;
  }, loadRazorpayCheckout: async () => events.push(["load"]),
  toast: (message) => events.push(["toast", message]),
  window: { Razorpay: class {
    constructor(options) { this.options = options; windows.push(this); }
    on() {}
    open() { events.push(["open"]); }
  } } };
  vm.createContext(context);
  vm.runInContext(fn + ";this.pay=startRazorpayPayment;", context);
  return { context, events, windows };
}

test("zero cash settles without a gateway script, review or checkout window", async () => {
  const { context, events } = setup({ status: "paid", zero_cash: true, amount: 0, credit_paise: 10000 });
  let settled = 0;
  const result = await context.pay("/payments/bookings/1/order", { use_credits: true }, async () => settled++,
    { review: () => { throw Error("Zero cash must not open a cash review"); } });
  assert.equal(result, "paid");
  assert.equal(settled, 1);
  assert.equal(events.length, 1);
  assert.equal(events[0][2].use_credits, true);
  assert.equal(context.busy, false);
});

test("declining confirmed cash amount never loads or opens Razorpay", async () => {
  const { context, events } = setup({ amount: 5000, credit_paise: 10000 });
  const result = await context.pay("/payments/bookings/1/order", { use_credits: true }, () => {},
    { review: async () => false });
  assert.equal(result, "cancelled");
  assert.equal(events.length, 1);
});

test("cash checkout uses authoritative server cash, not a browser-supplied amount", async () => {
  const { context, events, windows } = setup({ amount: 5000, credit_paise: 10000, gross_paise: 15000,
    key_id: "test_only", currency: "INR", order_id: "order_test" });
  const result = await context.pay("/payments/bookings/1/order", { use_credits: true, amount: 1 }, () => {},
    { review: async (order) => order.amount === 5000 });
  assert.equal(result, "checkout");
  assert.equal(windows[0].options.amount, 5000);
  assert.equal(windows[0].options.order_id, "order_test");
  assert.deepEqual(events.map(e => e[0]), ["api", "load", "open"]);
});
