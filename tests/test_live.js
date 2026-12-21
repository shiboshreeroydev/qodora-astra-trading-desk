const assert = require("assert");
const live = require("../static/live.js");

assert.strictEqual(live.lamports(0.05), 50000000);
assert.strictEqual(live.pctAmount("1000001", 50), "500000");
assert.strictEqual(live.pctAmount("999", 100), "999");

const base = { connected: true, acknowledged: true, verdict: "BUY",
  amountSol: 0.05, maxSol: 0.5, balanceSol: 1, priceImpactPct: 0.5, maxImpactPct: 5 };
assert.strictEqual(live.validateLiveBuy(base), null);
assert.ok(live.validateLiveBuy({ ...base, verdict: "BLOCK" }).includes("BLOCK"));
assert.ok(live.validateLiveBuy({ ...base, amountSol: 2 }).includes("exceeds"));
assert.ok(live.validateLiveBuy({ ...base, balanceSol: 0.03 }).includes("Not enough"));
assert.ok(live.validateLiveBuy({ ...base, priceImpactPct: 9 }).includes("Price impact"));
assert.ok(live.validateLiveBuy({ ...base, acknowledged: false }).includes("acknowledgement"));
assert.ok(live.validateLiveBuy({ ...base, connected: false }).includes("Phantom"));

assert.strictEqual(live.validateLiveSell({ connected: true, acknowledged: true,
  rawBalance: "123", priceImpactPct: 1, maxImpactPct: 5 }), null);
assert.ok(live.validateLiveSell({ connected: true, acknowledged: true,
  rawBalance: "0", priceImpactPct: 1, maxImpactPct: 5 }).includes("No token balance"));

console.log("live guard tests passed");
