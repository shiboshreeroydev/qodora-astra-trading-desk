# Qodora Astra Trading Desk v1.1.0 — Paper Trading

![Qodora Astra Trading Desk — live preview](assets/preview.png)

*Preview rendered from a real live scan (22 Dec 2026):
10-agent verdicts on the wheel, 1m candles and wheel.log from live data.
Regenerate anytime with `python3 tools/make_preview.py` (needs Pillow).*

Built from the reference video ("ChatGPT Astra 6.3 Trading Desk": Astra Wheel,
10 agents, 8 fresh Solana memes, BUY / BLOCK / SELL verdicts, candlestick chart,
`tail -f wheel.log`) — rebuilt as a **real-data tool**, not a profit simulation.
Original Qodora branding; no ChatGPT name/logo is used.

## সত্যি কথা আগে (read this first)

ভিডিওতে $30 → $2,792 (93×) এক রাতে দেখানো হয়েছে। এটা **verified না**,
আর এই টুল সেই রেজাল্টের কোনো গ্যারান্টি দেয় না। Fresh Solana memecoin
মিনিটের মধ্যে zero হয়ে যেতে পারে। তাই এই টুল **paper trading only**:

- কোনো wallet connect হয় না, seed phrase / private key কখনো চাওয়া হয় না
- কোনো real trade place হয় না — BUY মানে rules-based paper signal
- Real trade করতে চাইলে নিজের wallet-এ manually, UI-এর Jupiter/DexScreener
  link দিয়ে, নিজের দায়িত্বে
- প্রতিটা paper trade-এ fee (0.25%/side) + slippage (1%/side) কাটা হয়,
  যাতে হিসাবটা ভিডিওর মতো ফাঁপা না হয়

## Real data sources (public API, no key)

| Source | What it feeds |
|---|---|
| DexScreener | latest token profiles/boosts, pair price, liquidity, volume, txns, socials |
| GeckoTerminal | new + trending Solana pools, 1-minute OHLCV candles |
| RugCheck | mint/freeze authority, LP lock %, top holders, risk score, rugged flag |

## The 10 agents

Liquidity · LP Lock/Rug · Authority · Holders · Momentum · Volume ·
Buy Pressure · Freshness · Social/Profile · Risk Shape.
Each scores 0–1 with a written reason; weighted consensus decides
**BUY / WATCH / BLOCK**. Hard BLOCK rules always override the score:
thin liquidity, low volume, mint/freeze authority active, RugCheck score
too high, top-10 holders too concentrated, LP unlocked on thin liquidity,
token dumping right now, heavy sell pressure, pair too old.
**No RugCheck data → never auto-buy** (WATCH at best).

## Paper engine rules (config.json)

- Start $30 (changeable), max 2 open positions, position 10–40% of equity
  by consensus, capped at 2% of pool liquidity, min $5
- Exits: stop-loss −18%, take-profit +60%, trailing stop (activate +25%,
  exit −12% from peak), momentum flip (5m < −15%), time stop 90m
- Daily loss limit −20% → no new buys that day; 30m cooldown per token
- State persists in `data/state.json`; log in `data/wheel.log`;
  trades export to CSV from the UI

## Run (Windows)

1. Python 3.10+ install করো (python.org, "Add to PATH" tick দাও)
2. `RUN-WINDOWS.bat` double-click — doctor check চলবে, browser-এ
   http://127.0.0.1:8765 খুলবে
3. কোনো pip install লাগবে না (standard library only), internet লাগবে data-র জন্য

## Run (any OS / CLI)

```bash
python3 app.py --doctor      # check the 3 live APIs
python3 app.py --scan-once   # one live scan, print ranked table
python3 app.py               # dashboard + auto-scan every 45s
python3 tests/test_engine.py # 15 unit tests (scoring, blocks, PnL, exits)
```

## UI (same layout language as the video)

Header balance/equity + growth + W/L · left stats (scanned/passed/blocked/
consensus/transmitting agent) · rotating Astra Wheel with the top 8 live
tokens (click to inspect) · right verdict + position + all 10 agent bars with
reasons · bottom 1m candlestick chart with EMA9/21, volume and paper
buy/sell markers · `wheel.log` tail · full candidate table · risk settings.

## v1.1.0 — real-world hardening

- **Resilient data layer:** 429 rate-limit backoff (respects Retry-After),
  retries, and stale-cache fallback so one API hiccup never kills the desk;
  per-source health dots (DexScreener / GeckoTerminal / RugCheck) in the UI
- **Stricter BUY gate:** consensus alone is not enough — Momentum and
  Buy Pressure agents must also pass; RugCheck "danger" risks hard-block
- **Better exits:** partial take-profit (+35% sells half, rest rides the
  trailing stop) and a liquidity-drop exit (pool liquidity −50% from entry
  = get out before it vanishes)
- **Signal history:** every verdict change is recorded (last 500) with
  BUY/WATCH/BLOCK counts and CSV export, so you can audit the desk
- **Config validation:** garbage settings are clamped, never crash the app;
  log rotation at 2 MB; friendly port-in-use message; `--open` flag
- **UI:** Rug score + Top10 columns, copy-mint button, optional sound alert
  on a new BUY signal, signals CSV export
- **CI:** GitHub Actions runs compile + 15 unit tests on Ubuntu and
  Windows, Python 3.11 and 3.12

## Troubleshooting

| Problem | Fix |
|---|---|
| `Python was not found` | Install Python 3.10+ from python.org, tick "Add python.exe to PATH", re-run RUN-WINDOWS.bat |
| `Port 8765 is already in use` | Desk is probably already running — open http://127.0.0.1:8765, or run `python app.py --port 8766` |
| Doctor shows an API FAIL | Check internet; public APIs rate-limit briefly — the desk retries and uses cached data, wait a minute |
| No BUY signals | Normal. Hard BLOCK rules are strict on purpose; check the candidate table's block reasons |
| Balance/positions look old | State persists in `data/state.json`; use "Reset paper account" in the UI for a fresh start |

## Honest limits

- Public APIs rate-limit; scan interval default 45s, RugCheck cached 15m.
- RugCheck/DexScreener data can lag or be wrong; always verify manually
  before any real trade.
- Paper fills assume you could trade at the quoted price minus modelled
  slippage — real memecoin fills are often worse.
- This is a research/paper tool, not financial advice.
