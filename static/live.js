/* Qodora Astra Trading Desk - LIVE ASSIST mode (v1.2.0)
   Real trades via Jupiter, signed ONLY inside the user's Phantom wallet.
   This code never sees, asks for, or stores a seed phrase / private key.
   Every live trade needs an explicit Phantom approval by the user.
   Pure guard functions are exported for Node tests. */
(function () {
  "use strict";
  var SOL_MINT = "So11111111111111111111111111111111111111112";

  function lamports(sol) { return Math.round(Number(sol) * 1e9); }
  function pctAmount(rawAmount, pct) {
    // rawAmount: integer string (token base units); returns integer string
    var raw = BigInt(rawAmount);
    return (raw * BigInt(Math.round(pct * 100)) / 10000n).toString();
  }
  function validateLiveBuy(o) {
    if (!o.connected) return "Connect Phantom first.";
    if (!o.acknowledged) return "Tick the real-money acknowledgement first.";
    if (o.verdict === "BLOCK") return "Verdict is BLOCK - live buy refused. The desk will not help buy a blocked token.";
    if (!(o.amountSol > 0)) return "Enter an amount in SOL greater than 0.";
    if (o.amountSol > o.maxSol) return "Amount " + o.amountSol + " SOL exceeds your max " + o.maxSol + " SOL per trade (config live_max_sol_per_trade).";
    if (o.balanceSol != null && o.amountSol + 0.01 > o.balanceSol)
      return "Not enough SOL: balance " + o.balanceSol.toFixed(4) + " SOL (keep ~0.01 for fees/rent).";
    if (o.priceImpactPct != null && Math.abs(o.priceImpactPct) > o.maxImpactPct)
      return "Price impact " + Number(o.priceImpactPct).toFixed(2) + "% exceeds max " + o.maxImpactPct + "% - trade refused.";
    return null;
  }
  function validateLiveSell(o) {
    if (!o.connected) return "Connect Phantom first.";
    if (!o.acknowledged) return "Tick the real-money acknowledgement first.";
    if (!o.rawBalance || BigInt(o.rawBalance) <= 0n) return "No token balance found in this wallet for the selected token.";
    if (o.priceImpactPct != null && Math.abs(o.priceImpactPct) > o.maxImpactPct)
      return "Price impact " + Number(o.priceImpactPct).toFixed(2) + "% exceeds max " + o.maxImpactPct + "% - trade refused.";
    return null;
  }
  var api = { SOL_MINT: SOL_MINT, lamports: lamports, pctAmount: pctAmount,
              validateLiveBuy: validateLiveBuy, validateLiveSell: validateLiveSell };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }

  // ---------------- browser wiring ----------------
  var $ = function (id) { return document.getElementById(id); };
  var wallet = null, balanceSol = null;
  function status(msg) { var el = $("liveStatus"); if (el) el.innerHTML = msg; }
  function cfg() { return (window.S && S.config) || {}; }
  function selected() { return typeof sel === "function" ? sel() : null; }

  async function rpc(method, params) {
    var r = await fetch("/api/live/rpc", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ method: method, params: params }) });
    var d = await r.json();
    if (d.error) throw new Error(typeof d.error === "string" ? d.error : JSON.stringify(d.error));
    return d.result;
  }
  async function refreshBalance() {
    if (!wallet) return;
    var res = await rpc("getBalance", [wallet]);
    balanceSol = (res.value || 0) / 1e9;
    $("walletInfo").textContent = wallet.slice(0, 4) + "…" + wallet.slice(-4) +
      " · " + balanceSol.toFixed(4) + " SOL";
  }
  async function connect() {
    var provider = window.phantom && window.phantom.solana ? window.phantom.solana : window.solana;
    if (!provider || !provider.isPhantom) {
      status("Phantom wallet not found. Install Phantom (phantom.app), create/import your wallet THERE, then reload. " +
             "Never type your seed phrase into this page or any other site.");
      return;
    }
    try {
      var resp = await provider.connect();
      wallet = resp.publicKey.toString();
      await refreshBalance();
      status("Phantom connected. Live trades still need your approval in Phantom for every single trade.");
    } catch (e) { status("Connect cancelled/failed: " + (e.message || e)); }
  }
  async function quote(inputMint, outputMint, amountRaw, slippageBps) {
    var u = "/api/live/quote?inputMint=" + encodeURIComponent(inputMint) +
      "&outputMint=" + encodeURIComponent(outputMint) + "&amount=" + amountRaw +
      "&slippageBps=" + slippageBps;
    var r = await fetch(u); var d = await r.json();
    if (!r.ok || d.error) throw new Error(d.error || ("quote failed " + r.status));
    return d;
  }
  async function execute(side) {
    var c = selected();
    if (!c) { status("Select a token first."); return; }
    var ack = $("liveAck").checked;
    var slippageBps = Math.max(10, Math.min(2000, parseInt($("liveSlippage").value || "300", 10)));
    var maxImpact = cfg().live_max_price_impact_pct || 5;
    try {
      status("Getting Jupiter quote…");
      var q, amountSol = null, rawSell = null;
      if (side === "buy") {
        amountSol = parseFloat($("liveAmount").value || "0");
        var pre = validateLiveBuy({ connected: !!wallet, acknowledged: ack, verdict: c.verdict,
          amountSol: amountSol, maxSol: cfg().live_max_sol_per_trade || 0.5,
          balanceSol: balanceSol, priceImpactPct: null, maxImpactPct: maxImpact });
        if (pre) { status("⛔ " + pre); return; }
        if (c.verdict === "WATCH" && !confirm("Verdict is WATCH, not BUY.\n\n$" + c.symbol +
            " consensus " + c.consensus.toFixed(2) + ". Continue with a REAL trade anyway?")) {
          status("Cancelled."); return;
        }
        q = await quote(SOL_MINT, c.mint, lamports(amountSol), slippageBps);
        var err = validateLiveBuy({ connected: !!wallet, acknowledged: ack, verdict: c.verdict,
          amountSol: amountSol, maxSol: cfg().live_max_sol_per_trade || 0.5,
          balanceSol: balanceSol, priceImpactPct: q.priceImpactPct, maxImpactPct: maxImpact });
        if (err) { status("⛔ " + err); return; }
      } else {
        var pct = parseFloat($("liveSellPct").value || "100");
        var accounts = await rpc("getTokenAccountsByOwner",
          [wallet, { mint: c.mint }, { encoding: "jsonParsed" }]);
        var vals = (accounts && accounts.value) || [];
        var raw = vals.reduce(function (sum, a) {
          return sum + BigInt(a.account.data.parsed.info.tokenAmount.amount);
        }, 0n).toString();
        var preS = validateLiveSell({ connected: !!wallet, acknowledged: ack,
          rawBalance: raw, priceImpactPct: null, maxImpactPct: maxImpact });
        if (preS) { status("⛔ " + preS); return; }
        rawSell = pctAmount(raw, pct);
        q = await quote(c.mint, SOL_MINT, rawSell, slippageBps);
        var errS = validateLiveSell({ connected: !!wallet, acknowledged: ack,
          rawBalance: raw, priceImpactPct: q.priceImpactPct, maxImpactPct: maxImpact });
        if (errS) { status("⛔ " + errS); return; }
      }
      var summary = side === "buy"
        ? "REAL TRADE - BUY $" + c.symbol + "\n\nSpend: " + amountSol + " SOL\n" +
          "You receive at least (after slippage): " + q.otherAmountThreshold + " base units\n" +
          "Price impact: " + Number(q.priceImpactPct).toFixed(3) + "%\nVerdict: " + c.verdict +
          " · consensus " + c.consensus.toFixed(2) + "\n\nPhantom will ask you to approve. " +
          "This money can go to zero. Continue?"
        : "REAL TRADE - SELL $" + c.symbol + "\n\nSell raw amount: " + rawSell + "\n" +
          "You receive at least: " + (Number(q.otherAmountThreshold) / 1e9).toFixed(6) + " SOL\n" +
          "Price impact: " + Number(q.priceImpactPct).toFixed(3) + "%\n\n" +
          "Phantom will ask you to approve. Continue?";
      if (!confirm(summary)) { status("Cancelled before signing. No trade sent."); return; }

      status("Building swap transaction…");
      var r = await fetch("/api/live/swap", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ quoteResponse: q, userPublicKey: wallet }) });
      var swap = await r.json();
      if (!r.ok || !swap.swapTransaction) throw new Error(swap.error || "swap build failed");
      if (swap.simulationError) throw new Error("Jupiter simulation failed: " +
        JSON.stringify(swap.simulationError).slice(0, 200));

      var provider = window.phantom && window.phantom.solana ? window.phantom.solana : window.solana;
      var txBytes = Uint8Array.from(atob(swap.swapTransaction), function (ch) { return ch.charCodeAt(0); });
      var tx = solanaWeb3.VersionedTransaction.deserialize(txBytes);
      status("Waiting for your approval in Phantom…");
      var sent = await provider.signAndSendTransaction(tx);
      var signature = sent.signature || sent;
      status("Sent. Confirming… <a target='_blank' rel='noopener' href='https://solscan.io/tx/" +
             signature + "'>view on Solscan ↗</a>");
      var confirmed = false;
      for (var i = 0; i < 30; i++) {
        await new Promise(function (res) { setTimeout(res, 2000); });
        var st = await rpc("getSignatureStatuses", [[signature], { searchTransactionHistory: true }]);
        var v = st && st.value && st.value[0];
        if (v && v.err) throw new Error("Transaction failed on-chain: " + JSON.stringify(v.err));
        if (v && (v.confirmationStatus === "confirmed" || v.confirmationStatus === "finalized")) {
          confirmed = true; break;
        }
      }
      await fetch("/api/live/record", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ side: side, symbol: c.symbol, mint: c.mint,
          signature: signature, amount_sol: amountSol, raw_amount: rawSell,
          verdict: c.verdict, consensus: c.consensus, confirmed: confirmed }) });
      await refreshBalance();
      status((confirmed ? "✅ Confirmed. " : "Sent (confirmation pending - check Solscan). ") +
        side.toUpperCase() + " $" + c.symbol + " · <a target='_blank' rel='noopener' " +
        "href='https://solscan.io/tx/" + signature + "'>" + signature.slice(0, 12) + "… ↗</a>");
      if (typeof refresh === "function") refresh();
    } catch (e) {
      status("❌ " + (e.message || e) + " — if Phantom shows no approval, no trade was sent.");
    }
  }
  document.addEventListener("DOMContentLoaded", function () {
    if ($("connectPhantom")) $("connectPhantom").onclick = connect;
    if ($("liveBuyBtn")) $("liveBuyBtn").onclick = function () { execute("buy"); };
    if ($("liveSellBtn")) $("liveSellBtn").onclick = function () { execute("sell"); };
  });
})();
