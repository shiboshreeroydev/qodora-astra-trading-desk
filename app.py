#!/usr/bin/env python3
"""
Qodora Astra Trading Desk v1.2.0
Real-data Solana fresh-memecoin scanner + 10-agent consensus + PAPER trading.

Data (public, no API key, no wallet, no private key ever):
  - DexScreener   : token profiles / boosts / pairs
  - GeckoTerminal : new + trending Solana pools, 1m OHLCV candles
  - RugCheck      : mint/freeze authority, LP lock, holders, risk score

Paper trading is the default. Optional LIVE ASSIST mode builds a Jupiter
swap that the user signs inside their own Phantom wallet - this tool NEVER
asks for, sees, or stores a seed phrase or private key, and no trade can
happen without the user's explicit Phantom approval.

Python 3.10+ standard library only. No pip install needed.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
DATA = ROOT / "data"
CONFIG_PATH = ROOT / "config.json"
STATE_PATH = DATA / "state.json"
LOG_PATH = DATA / "wheel.log"
VERSION = "1.2.0"

DEFAULT_CONFIG = {
    "starting_balance_usd": 30.0,
    "scan_seconds": 45,
    "auto_paper_trade": True,
    "min_liquidity_usd": 8000.0,
    "min_volume_h1_usd": 3000.0,
    "min_consensus_to_buy": 0.72,
    "max_position_pct": 40.0,
    "min_position_usd": 5.0,
    "max_open_positions": 2,
    "max_position_liquidity_pct": 2.0,
    "stop_loss_pct": -18.0,
    "take_profit_pct": 60.0,
    "trailing_activate_pct": 25.0,
    "trailing_stop_pct": 12.0,
    "time_stop_minutes": 90,
    "daily_loss_limit_pct": -20.0,
    "cooldown_minutes": 30,
    "fee_pct_per_side": 0.25,
    "slippage_pct_per_side": 1.0,
    "max_token_age_hours": 72.0,
    "block_if_mint_authority": True,
    "block_if_freeze_authority": True,
    "max_top10_holder_pct": 55.0,
    "max_rugcheck_score_normalised": 60.0,
    "partial_take_profit_pct": 35.0,
    "partial_take_profit_fraction": 0.5,
    "liquidity_drop_exit_pct": 50.0,
    "min_momentum_agent": 0.45,
    "min_buy_pressure_agent": 0.45,
    "live_max_sol_per_trade": 0.5,
    "live_default_sol": 0.05,
    "live_slippage_bps": 300,
    "live_max_price_impact_pct": 5.0,
    "solana_rpc_url": "https://api.mainnet-beta.solana.com",
    "port": 8765,
}

AGENT_NAMES = [
    "Liquidity", "LP Lock / Rug", "Authority", "Holders", "Momentum",
    "Volume", "Buy Pressure", "Freshness", "Social / Profile", "Risk Shape",
]


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(user, dict):
                cfg.update({k: v for k, v in user.items() if k in DEFAULT_CONFIG})
        except Exception:
            pass
    return validate_config(cfg)


def validate_config(cfg: dict) -> dict:
    """Clamp every numeric setting to a sane range; never crash on bad config."""
    ranges = {
        "starting_balance_usd": (1, 1_000_000), "scan_seconds": (20, 3600),
        "min_liquidity_usd": (0, 10_000_000), "min_volume_h1_usd": (0, 100_000_000),
        "min_consensus_to_buy": (0.5, 0.98), "max_position_pct": (1, 100),
        "min_position_usd": (0.1, 100_000), "max_open_positions": (1, 20),
        "max_position_liquidity_pct": (0.1, 25), "stop_loss_pct": (-95, -1),
        "take_profit_pct": (5, 5000), "trailing_activate_pct": (1, 1000),
        "trailing_stop_pct": (1, 90), "time_stop_minutes": (5, 10080),
        "daily_loss_limit_pct": (-95, -1), "cooldown_minutes": (0, 10080),
        "fee_pct_per_side": (0, 10), "slippage_pct_per_side": (0, 25),
        "max_token_age_hours": (1, 8760), "max_top10_holder_pct": (5, 100),
        "max_rugcheck_score_normalised": (0, 100),
        "partial_take_profit_pct": (5, 5000), "partial_take_profit_fraction": (0.05, 0.95),
        "liquidity_drop_exit_pct": (10, 99), "min_momentum_agent": (0, 1),
        "min_buy_pressure_agent": (0, 1), "port": (1024, 65535),
        "live_max_sol_per_trade": (0.001, 10), "live_default_sol": (0.001, 10),
        "live_slippage_bps": (10, 2000), "live_max_price_impact_pct": (0.1, 50),
    }
    out = dict(cfg)
    for k, (lo, hi) in ranges.items():
        try:
            out[k] = max(lo, min(hi, float(out.get(k, DEFAULT_CONFIG[k]))))
        except (TypeError, ValueError):
            out[k] = DEFAULT_CONFIG[k]
    out["scan_seconds"] = int(out["scan_seconds"]); out["max_open_positions"] = int(out["max_open_positions"])
    out["port"] = int(out["port"])
    rpc = str(out.get("solana_rpc_url") or DEFAULT_CONFIG["solana_rpc_url"])
    out["solana_rpc_url"] = rpc if rpc.startswith("https://") else DEFAULT_CONFIG["solana_rpc_url"]
    for k in ("auto_paper_trade", "block_if_mint_authority", "block_if_freeze_authority"):
        out[k] = bool(out.get(k, DEFAULT_CONFIG[k]))
    return out


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def now_ts() -> float:
    return time.time()


def iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or now_ts(), tz=timezone.utc).isoformat()


def fnum(v, default=0.0) -> float:
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def clamp(x: float, lo=0.0, hi=1.0) -> float:
    return max(lo, min(hi, x))


# ---------------------------------------------------------------- HTTP fetch
_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()
SOURCE_HEALTH: dict[str, dict] = {}


def _source_of(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc
    return {"api.dexscreener.com": "DexScreener",
            "api.geckoterminal.com": "GeckoTerminal",
            "api.rugcheck.xyz": "RugCheck"}.get(host, host)


def fetch_json(url: str, ttl: float = 0, timeout: float = 15.0):
    if ttl > 0:
        with _cache_lock:
            hit = _cache.get(url)
            if hit and now_ts() - hit[0] < ttl:
                return hit[1]
    req = urllib.request.Request(url, headers={
        "User-Agent": f"QodoraAstraTradingDesk/{VERSION}",
        "Accept": "application/json",
    })
    last_err = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
            with _cache_lock:
                _cache[url] = (now_ts(), data)
            SOURCE_HEALTH[_source_of(url)] = {"ok": True, "last_ok_at": now_ts(), "error": ""}
            return data
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code == 429 and attempt < 2:
                wait = min(fnum(e.headers.get("Retry-After"), 2), 6)
                time.sleep(max(wait, 1.5 * (attempt + 1)))
                continue
            break
        except Exception as e:
            last_err = e
            if attempt < 2:
                time.sleep(1.2 * (attempt + 1))
    SOURCE_HEALTH[_source_of(url)] = {"ok": False,
        "last_ok_at": (SOURCE_HEALTH.get(_source_of(url)) or {}).get("last_ok_at"),
        "error": str(last_err)[:160]}
    with _cache_lock:
        hit = _cache.get(url)
        if hit:
            return hit[1]
    raise RuntimeError(f"fetch failed {url.split('?')[0]}: {last_err}")


# ---------------------------------------------------------------- normalise
def norm_gecko_pool(item: dict, source: str) -> dict | None:
    a = item.get("attributes") or {}
    rel = item.get("relationships") or {}
    base_id = ((rel.get("base_token") or {}).get("data") or {}).get("id", "")
    mint = base_id.split("_", 1)[1] if "_" in base_id else ""
    name = a.get("name") or ""
    symbol = name.split("/")[0].strip() if "/" in name else name.strip()
    quote = name.split("/")[1].strip() if "/" in name else ""
    if not mint or not symbol or symbol.upper() in ("SOL", "WSOL", "USDC", "USDT"):
        return None
    pc = a.get("price_change_percentage") or {}
    vol = a.get("volume_usd") or {}
    tx = a.get("transactions") or {}
    created = None
    if a.get("pool_created_at"):
        try:
            created = datetime.fromisoformat(
                a["pool_created_at"].replace("Z", "+00:00")).timestamp()
        except ValueError:
            created = None
    return {
        "mint": mint, "symbol": symbol[:24], "name": symbol, "pair": a.get("address", ""),
        "dex": ((rel.get("dex") or {}).get("data") or {}).get("id", ""),
        "quote": quote, "price_usd": fnum(a.get("base_token_price_usd")),
        "price_native": fnum(a.get("base_token_price_native_currency")),
        "liquidity_usd": fnum(a.get("reserve_in_usd")),
        "fdv": fnum(a.get("fdv_usd")), "mcap": fnum(a.get("market_cap_usd")),
        "volume": {k: fnum(vol.get(k)) for k in ("m5", "m15", "m30", "h1", "h6", "h24")},
        "txns": {k: {"buys": int((tx.get(k) or {}).get("buys") or 0),
                     "sells": int((tx.get(k) or {}).get("sells") or 0)}
                 for k in ("m5", "m15", "m30", "h1", "h6", "h24")},
        "price_change": {k: fnum(pc.get(k)) for k in ("m5", "m15", "m30", "h1", "h6", "h24")},
        "pair_created_at": created, "url": f"https://dexscreener.com/solana/{a.get('address','')}",
        "image": "", "socials": 0, "websites": 0, "source": source,
    }


def norm_dex_pair(p: dict, source: str) -> dict | None:
    base = p.get("baseToken") or {}
    mint, symbol = base.get("address", ""), (base.get("symbol") or "").strip()
    if not mint or not symbol or symbol.upper() in ("SOL", "WSOL", "USDC", "USDT"):
        return None
    if p.get("chainId") != "solana":
        return None
    info = p.get("info") or {}
    vol, tx, pc = p.get("volume") or {}, p.get("txns") or {}, p.get("priceChange") or {}
    created_ms = p.get("pairCreatedAt")
    return {
        "mint": mint, "symbol": symbol[:24], "name": base.get("name") or symbol,
        "pair": p.get("pairAddress", ""), "dex": p.get("dexId", ""),
        "quote": (p.get("quoteToken") or {}).get("symbol", ""),
        "price_usd": fnum(p.get("priceUsd")), "price_native": fnum(p.get("priceNative")),
        "liquidity_usd": fnum((p.get("liquidity") or {}).get("usd")),
        "fdv": fnum(p.get("fdv")), "mcap": fnum(p.get("marketCap")),
        "volume": {"m5": fnum(vol.get("m5")), "m15": 0.0, "m30": 0.0,
                   "h1": fnum(vol.get("h1")), "h6": fnum(vol.get("h6")),
                   "h24": fnum(vol.get("h24"))},
        "txns": {k: {"buys": int((tx.get(k) or {}).get("buys") or 0),
                     "sells": int((tx.get(k) or {}).get("sells") or 0)}
                 for k in ("m5", "h1", "h6", "h24")},
        "price_change": {"m5": fnum(pc.get("m5")), "m15": 0.0, "m30": 0.0,
                         "h1": fnum(pc.get("h1")), "h6": fnum(pc.get("h6")),
                         "h24": fnum(pc.get("h24"))},
        "pair_created_at": (created_ms / 1000.0) if created_ms else None,
        "url": p.get("url") or f"https://dexscreener.com/solana/{p.get('pairAddress','')}",
        "image": info.get("imageUrl", ""),
        "socials": len(info.get("socials") or []),
        "websites": len(info.get("websites") or []),
        "source": source,
    }


def merge_token(old: dict, new: dict) -> dict:
    """Keep the richer record; fill gaps from the other source."""
    rich, poor = (new, old) if (new["socials"] + new["websites"]) >= (old["socials"] + old["websites"]) else (old, new)
    out = dict(rich)
    for k in ("volume", "txns", "price_change"):
        merged = dict(poor.get(k) or {})
        for kk, vv in (rich.get(k) or {}).items():
            if vv:
                merged[kk] = vv
        out[k] = merged
    for k in ("image", "pair", "dex", "url", "name"):
        if not out.get(k):
            out[k] = poor.get(k, "")
    if not out.get("pair_created_at"):
        out["pair_created_at"] = poor.get("pair_created_at")
    # freshest price / liquidity wins
    out["price_usd"] = new["price_usd"] or old["price_usd"]
    out["liquidity_usd"] = new["liquidity_usd"] or old["liquidity_usd"]
    out["source"] = "+".join(sorted(set((old["source"] + "+" + new["source"]).split("+"))))
    return out


# ---------------------------------------------------------------- rugcheck
def rug_summary(report: dict | None) -> dict | None:
    if not report:
        return None
    token = report.get("token") or {}
    markets = report.get("markets") or []
    lp_accounts = set()
    for m in markets:
        for k in ("pubkey", "liquidityA", "liquidityB", "mintLP"):
            if m.get(k):
                lp_accounts.add(m[k])
    holders = []
    for h in report.get("topHolders") or []:
        if h.get("owner") in lp_accounts or h.get("address") in lp_accounts:
            continue  # the LP pool itself is not a whale
        holders.append(fnum(h.get("pct")))
    holders.sort(reverse=True)
    lp_locked = report.get("lpLockedPct")
    if lp_locked is None and markets:
        vals = [fnum((m.get("lp") or {}).get("lpLockedPct")) for m in markets
                if (m.get("lp") or {}).get("lpLockedPct") is not None]
        lp_locked = max(vals) if vals else None
    return {
        "score_normalised": fnum(report.get("score_normalised"), -1),
        "risks": [r.get("name", "") for r in (report.get("risks") or []) if isinstance(r, dict)],
        "danger_risks": [r.get("name", "") for r in (report.get("risks") or [])
                         if isinstance(r, dict) and str(r.get("level", "")).lower() in ("danger", "critical")],
        "mint_authority": bool(report.get("mintAuthority") or token.get("mintAuthority")),
        "freeze_authority": bool(report.get("freezeAuthority") or token.get("freezeAuthority")),
        "lp_locked_pct": (fnum(lp_locked) if lp_locked is not None else None),
        "top1_pct": holders[0] if holders else None,
        "top10_pct": round(sum(holders[:10]), 2) if holders else None,
        "total_holders": report.get("totalHolders"),
        "rugged": bool(report.get("rugged")),
        "url": f"https://rugcheck.xyz/tokens/{report.get('mint','')}",
    }


# ---------------------------------------------------------------- 10 agents
def score_token(t: dict, rug: dict | None, cfg: dict, at: float | None = None) -> dict:
    """Return agents[10] each {name,score 0..1,reason}, consensus, verdict, blocks."""
    at = at or now_ts()
    liq = t["liquidity_usd"]; fdv = t["fdv"] or t["mcap"]
    vol_h1 = (t["volume"] or {}).get("h1", 0); vol_m5 = (t["volume"] or {}).get("m5", 0)
    pc = t["price_change"] or {}; tx = t["txns"] or {}
    m5 = tx.get("m5") or {}; h1 = tx.get("h1") or {}
    buys, sells = m5.get("buys", 0) + h1.get("buys", 0), m5.get("sells", 0) + h1.get("sells", 0)
    age_h = ((at - t["pair_created_at"]) / 3600.0) if t.get("pair_created_at") else None
    agents: list[dict] = []

    def add(name, score, reason):
        agents.append({"name": name, "score": round(clamp(score), 3), "reason": reason})

    # 1 Liquidity depth
    add("Liquidity", math.log10(max(liq, 1)) / 5.5 if liq else 0,
        f"liquidity ${liq:,.0f}")
    # 2 LP lock / rug score
    if rug is None:
        add("LP Lock / Rug", 0.35, "RugCheck unavailable — unknown")
    else:
        s = 1.0 - clamp(rug["score_normalised"] / 100.0) if rug["score_normalised"] >= 0 else 0.5
        if rug["lp_locked_pct"] is not None:
            s = 0.6 * s + 0.4 * clamp(rug["lp_locked_pct"] / 100.0)
            add("LP Lock / Rug", s,
                f"rug score {rug['score_normalised']:.0f}/100 · LP locked {rug['lp_locked_pct']:.0f}%")
        else:
            add("LP Lock / Rug", s, f"rug score {rug['score_normalised']:.0f}/100 · LP lock unknown")
    # 3 Authority
    if rug is None:
        add("Authority", 0.35, "mint/freeze authority unknown")
    else:
        bad = int(rug["mint_authority"]) + int(rug["freeze_authority"])
        add("Authority", 1.0 - 0.5 * bad,
            ("mint+freeze revoked" if bad == 0 else
             ("mint authority ACTIVE" if rug["mint_authority"] else "freeze authority ACTIVE")))
    # 4 Holders
    if rug is None or rug["top10_pct"] is None:
        add("Holders", 0.4, "holder concentration unknown")
    else:
        add("Holders", 1.0 - clamp(rug["top10_pct"] / 80.0),
            f"top10 {rug['top10_pct']:.1f}% · top1 {rug['top1_pct'] or 0:.1f}%"
            + (f" · {rug['total_holders']} holders" if rug["total_holders"] else ""))
    # 5 Momentum (reward steady rise, punish vertical blow-off / dump)
    mom = 0.5 + clamp(pc.get("m5", 0), -30, 30) / 120.0 + clamp(pc.get("h1", 0), -60, 120) / 480.0
    if pc.get("m5", 0) > 60:
        mom -= 0.25
    if pc.get("m5", 0) < -20:
        mom -= 0.2
    add("Momentum", mom, f"5m {pc.get('m5',0):+.1f}% · 1h {pc.get('h1',0):+.1f}%")
    # 6 Volume
    add("Volume", math.log10(max(vol_h1, 1)) / 6.0 if vol_h1 else 0,
        f"vol 1h ${vol_h1:,.0f} · 5m ${vol_m5:,.0f}")
    # 7 Buy pressure
    total = buys + sells
    ratio = buys / total if total else 0.5
    add("Buy Pressure", ratio if total >= 20 else 0.4,
        f"buys {buys} / sells {sells} ({ratio*100:.0f}% buys)")
    # 8 Freshness (sweet spot 15m..24h)
    if age_h is None:
        add("Freshness", 0.4, "pair age unknown")
    elif age_h < 0.25:
        add("Freshness", 0.45, f"age {age_h*60:.0f}m — very new, sniper zone")
    elif age_h <= 24:
        add("Freshness", 0.9, f"age {age_h:.1f}h — fresh window")
    elif age_h <= cfg["max_token_age_hours"]:
        add("Freshness", 0.6, f"age {age_h:.0f}h")
    else:
        add("Freshness", 0.25, f"age {age_h/24:.1f}d — not fresh")
    # 9 Social / profile
    add("Social / Profile", clamp(0.25 + 0.2 * t["socials"] + 0.25 * t["websites"]
                                  + (0.15 if t["image"] else 0)),
        f"{t['socials']} socials · {t['websites']} website(s)")
    # 10 Risk shape: FDV vs liquidity, extreme moves
    shape = 0.8
    if fdv and liq:
        r = fdv / liq
        shape = clamp(1.05 - math.log10(max(r, 1)) / 2.2)
        reason = f"FDV/liq {r:.1f}x"
    else:
        reason = "FDV unknown"
    if abs(pc.get("h1", 0)) > 300:
        shape -= 0.25; reason += " · 1h move extreme"
    add("Risk Shape", shape, reason)

    weights = [1.3, 1.5, 1.4, 1.2, 1.0, 1.0, 1.0, 0.7, 0.6, 1.1]
    consensus = sum(a["score"] * w for a, w in zip(agents, weights)) / sum(weights)

    blocks: list[str] = []
    if liq < cfg["min_liquidity_usd"]:
        blocks.append(f"liquidity ${liq:,.0f} < ${cfg['min_liquidity_usd']:,.0f}")
    if vol_h1 < cfg["min_volume_h1_usd"]:
        blocks.append(f"1h volume ${vol_h1:,.0f} too low")
    if age_h is not None and age_h > cfg["max_token_age_hours"]:
        blocks.append(f"pair {age_h/24:.1f}d old — outside fresh window")
    if rug is not None:
        if rug["rugged"]:
            blocks.append("RugCheck flags token as rugged")
        for risk in rug.get("danger_risks") or []:
            blocks.append(f"RugCheck danger: {risk}")
        if cfg["block_if_mint_authority"] and rug["mint_authority"]:
            blocks.append("mint authority active — supply can inflate")
        if cfg["block_if_freeze_authority"] and rug["freeze_authority"]:
            blocks.append("freeze authority active — wallet can be frozen")
        if rug["score_normalised"] > cfg["max_rugcheck_score_normalised"]:
            blocks.append(f"RugCheck score {rug['score_normalised']:.0f} too risky")
        if rug["top10_pct"] is not None and rug["top10_pct"] > cfg["max_top10_holder_pct"]:
            blocks.append(f"top10 holders {rug['top10_pct']:.0f}% — whale dump risk")
        if rug["lp_locked_pct"] is not None and rug["lp_locked_pct"] < 50 and liq < 50000:
            blocks.append(f"LP only {rug['lp_locked_pct']:.0f}% locked on thin liquidity")
    if pc.get("m5", 0) < -25:
        blocks.append(f"dumping now (5m {pc['m5']:.0f}%)")
    if total >= 30 and ratio < 0.35:
        blocks.append(f"sell pressure ({ratio*100:.0f}% buys)")

    if blocks:
        verdict = "BLOCK"
    elif rug is None:
        verdict = "WATCH"  # never auto-buy without a rug check
    elif (consensus >= cfg["min_consensus_to_buy"]
          and agents[4]["score"] >= cfg["min_momentum_agent"]
          and agents[6]["score"] >= cfg["min_buy_pressure_agent"]):
        verdict = "BUY"
    elif consensus >= 0.58:
        verdict = "WATCH"
    else:
        verdict = "BLOCK"
        blocks.append(f"consensus {consensus:.2f} below watch level")
    return {"agents": agents, "consensus": round(consensus, 3),
            "verdict": verdict, "blocks": blocks, "age_hours": age_h}


# ---------------------------------------------------------------- paper desk
class Desk:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.candidates: list[dict] = []
        self.scanned = 0; self.passed = 0; self.blocked = 0
        self.last_scan_at: float | None = None
        self.last_error = ""
        self.scanning = False
        self.paused = False
        self.log_lines: list[dict] = []
        self._seen_verdict: dict[str, str] = {}
        self.state = self._fresh_state()
        self._load_state()

    def _fresh_state(self) -> dict:
        return {"cash": self.cfg["starting_balance_usd"],
                "start_balance": self.cfg["starting_balance_usd"],
                "positions": {}, "trades": [], "cooldowns": {}, "signals": [],
                "day": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "day_start_equity": self.cfg["starting_balance_usd"],
                "created_at": iso()}

    def _load_state(self):
        if STATE_PATH.exists():
            try:
                s = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                if isinstance(s, dict) and "cash" in s:
                    self.state = {**self._fresh_state(), **s}
            except Exception:
                pass

    def _save_state(self):
        DATA.mkdir(exist_ok=True)
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        tmp.replace(STATE_PATH)

    def log(self, kind: str, symbol: str, msg: str, extra: str = ""):
        line = {"ts": now_ts(), "time": datetime.now().strftime("%H:%M:%S"),
                "kind": kind, "symbol": symbol, "msg": msg, "extra": extra}
        self.log_lines = (self.log_lines + [line])[-300:]
        try:
            DATA.mkdir(exist_ok=True)
            if LOG_PATH.exists() and LOG_PATH.stat().st_size > 2_000_000:
                LOG_PATH.replace(LOG_PATH.with_suffix(".log.1"))
            with LOG_PATH.open("a", encoding="utf-8") as fh:
                fh.write(f"{iso()} {kind:5s} ${symbol} {msg} {extra}\n")
        except OSError:
            pass

    # ----- equity / positions
    def equity(self) -> float:
        total = self.state["cash"]
        for p in self.state["positions"].values():
            total += p["qty"] * p.get("last_price", p["entry_price"])
        return total

    def roll_day(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.state.get("day") != today:
            self.state["day"] = today
            self.state["day_start_equity"] = self.equity()
            self._save_state()

    def daily_loss_hit(self) -> bool:
        start = self.state.get("day_start_equity") or self.state["start_balance"]
        if start <= 0:
            return True
        return (self.equity() / start - 1) * 100 <= self.cfg["daily_loss_limit_pct"]

    def position_size_usd(self, token: dict, consensus: float) -> float:
        eq = self.equity()
        pct = clamp((consensus - 0.60) * 90, 10, self.cfg["max_position_pct"])
        size = eq * pct / 100.0
        size = min(size, token["liquidity_usd"] * self.cfg["max_position_liquidity_pct"] / 100.0,
                   self.state["cash"] * 0.95)
        return round(size, 2)

    def paper_buy(self, token: dict, consensus: float, reason: str,
                  size_usd: float | None = None, manual: bool = False) -> dict:
        with self.lock:
            mint = token["mint"]
            if mint in self.state["positions"]:
                return {"ok": False, "error": "already holding this token"}
            if not manual and len(self.state["positions"]) >= self.cfg["max_open_positions"]:
                return {"ok": False, "error": "max open positions reached"}
            size = size_usd or self.position_size_usd(token, consensus)
            if size < self.cfg["min_position_usd"]:
                return {"ok": False, "error": f"size ${size:.2f} below minimum "
                        f"${self.cfg['min_position_usd']:.0f} (balance/liquidity too small)"}
            if size > self.state["cash"]:
                return {"ok": False, "error": "not enough paper cash"}
            price = token["price_usd"]
            if price <= 0:
                return {"ok": False, "error": "no live price"}
            eff = price * (1 + self.cfg["slippage_pct_per_side"] / 100.0)
            fee = size * self.cfg["fee_pct_per_side"] / 100.0
            qty = (size - fee) / eff
            self.state["cash"] = round(self.state["cash"] - size, 6)
            self.state["positions"][mint] = {
                "mint": mint, "symbol": token["symbol"], "pair": token["pair"],
                "entry_price": eff, "raw_entry_price": price, "qty": qty,
                "cost_usd": size, "peak_price": eff, "last_price": price,
                "opened_at": now_ts(), "consensus": consensus, "reason": reason,
                "url": token["url"], "entry_liquidity_usd": token["liquidity_usd"],
                "last_liquidity_usd": token["liquidity_usd"],
                "price_updated_at": now_ts(), "partial_done": False,
            }
            self._save_state()
            self.log("BUY", token["symbol"], reason, f"size ${size:.2f} @ {eff:.8g}")
            return {"ok": True, "size_usd": size, "price": eff}

    def paper_sell(self, mint: str, reason: str, price: float | None = None,
                   fraction: float = 1.0) -> dict:
        with self.lock:
            pos = self.state["positions"].get(mint)
            if not pos:
                return {"ok": False, "error": "no open position for token"}
            fraction = clamp(fraction, 0.01, 1.0)
            raw = price or pos.get("last_price") or pos["entry_price"]
            eff = raw * (1 - self.cfg["slippage_pct_per_side"] / 100.0)
            sell_qty = pos["qty"] * fraction
            cost_part = pos["cost_usd"] * fraction
            gross = sell_qty * eff
            fee = gross * self.cfg["fee_pct_per_side"] / 100.0
            proceeds = gross - fee
            pnl = proceeds - cost_part
            self.state["cash"] = round(self.state["cash"] + proceeds, 6)
            trade = {"symbol": pos["symbol"], "mint": mint,
                     "entry_price": pos["entry_price"], "exit_price": eff,
                     "cost_usd": round(cost_part, 2), "proceeds_usd": round(proceeds, 2),
                     "fraction": fraction,
                     "pnl_usd": round(pnl, 2),
                     "pnl_pct": round(pnl / cost_part * 100, 2) if cost_part else 0,
                     "opened_at": iso(pos["opened_at"]), "closed_at": iso(),
                     "reason": reason, "entry_reason": pos.get("reason", "")}
            self.state["trades"].append(trade)
            if fraction >= 1.0:
                self.state["cooldowns"][mint] = now_ts() + self.cfg["cooldown_minutes"] * 60
                del self.state["positions"][mint]
            else:
                pos["qty"] -= sell_qty
                pos["cost_usd"] = round(pos["cost_usd"] - cost_part, 6)
                pos["partial_done"] = True
            self._save_state()
            self.log("SELL", pos["symbol"], reason,
                     f"{'+' if pnl >= 0 else ''}${pnl:.2f}")
            return {"ok": True, "pnl_usd": round(pnl, 2), "trade": trade}

    def check_exits(self, by_mint: dict[str, dict]):
        for mint, pos in list(self.state["positions"].items()):
            t = by_mint.get(mint)
            if t and t["price_usd"] > 0:
                pos["last_price"] = t["price_usd"]
                pos["peak_price"] = max(pos["peak_price"], t["price_usd"])
                pos["price_updated_at"] = now_ts()
                pos["last_liquidity_usd"] = t["liquidity_usd"]
            price = pos.get("last_price", pos["entry_price"])
            pnl_pct = (price / pos["entry_price"] - 1) * 100
            peak_pct = (pos["peak_price"] / pos["entry_price"] - 1) * 100
            age_min = (now_ts() - pos["opened_at"]) / 60.0
            reason = None
            entry_liq = pos.get("entry_liquidity_usd") or 0
            if entry_liq and pos.get("last_liquidity_usd", entry_liq) < entry_liq * (1 - self.cfg["liquidity_drop_exit_pct"] / 100.0):
                reason = f"liquidity dropped {100 - pos['last_liquidity_usd']/entry_liq*100:.0f}% from entry - exit before it vanishes"
            elif pnl_pct <= self.cfg["stop_loss_pct"]:
                reason = f"stop loss {pnl_pct:.1f}%"
            elif pnl_pct >= self.cfg["take_profit_pct"]:
                reason = f"take profit {pnl_pct:.1f}%"
            elif (peak_pct >= self.cfg["trailing_activate_pct"]
                  and price <= pos["peak_price"] * (1 - self.cfg["trailing_stop_pct"] / 100.0)):
                reason = f"trailing stop (peak +{peak_pct:.1f}%)"
            elif t and (t["price_change"].get("m5", 0) < -15):
                reason = f"momentum flip 5m {t['price_change']['m5']:.0f}%"
            elif age_min >= self.cfg["time_stop_minutes"] and pnl_pct < 5:
                reason = f"time stop {age_min:.0f}m, pnl {pnl_pct:.1f}%"
            if (not reason and not pos.get("partial_done")
                    and pnl_pct >= self.cfg["partial_take_profit_pct"]):
                self.paper_sell(mint, f"partial take profit {pnl_pct:.1f}% (sold {self.cfg['partial_take_profit_fraction']*100:.0f}%, rest rides trailing stop)",
                                price, fraction=self.cfg["partial_take_profit_fraction"])
            elif reason:
                self.paper_sell(mint, reason, price)
        self._save_state()

    def reset_paper(self, balance: float | None = None):
        with self.lock:
            if balance:
                self.cfg["starting_balance_usd"] = float(balance)
                save_config(self.cfg)
            self.state = self._fresh_state()
            self._seen_verdict.clear()
            self._save_state()
            self.log("RESET", "PAPER", f"paper balance reset to ${self.state['cash']:.2f}")


    # ----- live scan
    def gather_candidates(self) -> tuple[dict[str, dict], list[str]]:
        by_mint: dict[str, dict] = {}
        errors: list[str] = []

        def put(t):
            if not t or t["price_usd"] <= 0:
                return
            by_mint[t["mint"]] = merge_token(by_mint[t["mint"]], t) if t["mint"] in by_mint else t

        for label, url in [
            ("gecko-new", "https://api.geckoterminal.com/api/v2/networks/solana/new_pools?page=1"),
            ("gecko-new2", "https://api.geckoterminal.com/api/v2/networks/solana/new_pools?page=2"),
            ("gecko-trending", "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?page=1"),
        ]:
            try:
                data = fetch_json(url, ttl=20)
                for item in data.get("data") or []:
                    put(norm_gecko_pool(item, label))
            except Exception as e:
                errors.append(str(e))
        mints: list[str] = []
        for url in ("https://api.dexscreener.com/token-profiles/latest/v1",
                    "https://api.dexscreener.com/token-boosts/latest/v1"):
            try:
                for item in fetch_json(url, ttl=30):
                    if item.get("chainId") == "solana" and item.get("tokenAddress"):
                        mints.append(item["tokenAddress"])
            except Exception as e:
                errors.append(str(e))
        mints = list(dict.fromkeys(mints))[:30]
        if mints:
            try:
                data = fetch_json("https://api.dexscreener.com/latest/dex/tokens/"
                                  + ",".join(mints), ttl=15)
                best: dict[str, dict] = {}
                for p in data.get("pairs") or []:
                    t = norm_dex_pair(p, "dexscreener")
                    if t and (t["mint"] not in best
                              or t["liquidity_usd"] > best[t["mint"]]["liquidity_usd"]):
                        best[t["mint"]] = t
                for t in best.values():
                    put(t)
            except Exception as e:
                errors.append(str(e))
        # refresh open-position prices even if they fell off the scanners
        missing = [m for m in self.state["positions"] if m not in by_mint]
        if missing:
            try:
                data = fetch_json("https://api.dexscreener.com/latest/dex/tokens/"
                                  + ",".join(missing[:30]))
                for p in data.get("pairs") or []:
                    put(norm_dex_pair(p, "position-refresh"))
            except Exception as e:
                errors.append(str(e))
        return by_mint, errors

    def scan_once(self) -> dict:
        if self.scanning:
            return {"ok": False, "error": "scan already running"}
        self.scanning = True
        try:
            self.roll_day()
            by_mint, errors = self.gather_candidates()
            self.scanned += len(by_mint)
            # pre-rank without RugCheck, then rug-check the top slice + positions
            prelim = []
            for t in by_mint.values():
                s = score_token(t, None, self.cfg)
                prelim.append((s["consensus"], t))
            prelim.sort(key=lambda x: -x[0])
            shortlist = [t for _, t in prelim[:14]]
            for mint in self.state["positions"]:
                if mint in by_mint and by_mint[mint] not in shortlist:
                    shortlist.append(by_mint[mint])

            def rug_for(t):
                try:
                    rep = fetch_json(f"https://api.rugcheck.xyz/v1/tokens/{t['mint']}/report",
                                     ttl=900, timeout=12)
                    return t["mint"], rug_summary(rep)
                except Exception:
                    return t["mint"], None

            rugs: dict[str, dict | None] = {}
            with ThreadPoolExecutor(max_workers=6) as ex:
                for mint, rug in ex.map(rug_for, shortlist):
                    rugs[mint] = rug

            scored = []
            for t in shortlist:
                rug = rugs.get(t["mint"])
                s = score_token(t, rug, self.cfg)
                row = {**t, "rug": rug, **s,
                       "jupiter_url": f"https://jup.ag/swap/SOL-{t['mint']}",
                       "rugcheck_url": f"https://rugcheck.xyz/tokens/{t['mint']}"}
                scored.append(row)
            scored.sort(key=lambda r: (r["verdict"] != "BUY", -r["consensus"]))
            self.candidates = scored[:24]
            self.passed += sum(1 for r in scored if r["verdict"] in ("BUY", "WATCH"))
            self.blocked += sum(1 for r in scored if r["verdict"] == "BLOCK")
            self.last_scan_at = now_ts()
            self.last_error = "; ".join(errors[:2])

            for r in scored:
                prev = self._seen_verdict.get(r["mint"])
                if prev != r["verdict"]:
                    self._seen_verdict[r["mint"]] = r["verdict"]
                    self.state.setdefault("signals", []).append({
                        "ts": iso(), "symbol": r["symbol"], "mint": r["mint"],
                        "verdict": r["verdict"], "consensus": r["consensus"],
                        "price_usd": r["price_usd"], "liquidity_usd": r["liquidity_usd"],
                        "reason": (r["blocks"][0] if r["blocks"] else
                                   max(r["agents"], key=lambda a: a["score"])["reason"])})
                    self.state["signals"] = self.state["signals"][-500:]
                    self._save_state()
                    if r["verdict"] == "BUY":
                        top = sorted(r["agents"], key=lambda a: -a["score"])[:2]
                        self.log("BUY?", r["symbol"],
                                 " · ".join(a["reason"] for a in top),
                                 f"consensus {r['consensus']:.2f}")
                    elif r["verdict"] == "BLOCK" and r["blocks"]:
                        self.log("BLOCK", r["symbol"], r["blocks"][0], "skip")

            self.check_exits(by_mint)

            if self.cfg["auto_paper_trade"] and not self.paused:
                if self.daily_loss_hit():
                    self.log("STOP", "DESK", "daily loss limit hit — no new buys today")
                else:
                    for r in scored:
                        if r["verdict"] != "BUY":
                            continue
                        if self.state["cooldowns"].get(r["mint"], 0) > now_ts():
                            continue
                        if r["mint"] in self.state["positions"]:
                            continue
                        top = sorted(r["agents"], key=lambda a: -a["score"])[:2]
                        res = self.paper_buy(
                            r, r["consensus"],
                            "auto · " + " · ".join(a["reason"] for a in top))
                        if not res["ok"]:
                            self.log("SKIP", r["symbol"], res["error"])
            return {"ok": True, "scanned": len(by_mint), "shortlist": len(scored),
                    "errors": errors}
        finally:
            self.scanning = False

    def snapshot(self) -> dict:
        trades = self.state["trades"]
        wins = sum(1 for t in trades if t["pnl_usd"] > 0)
        eq = self.equity()
        positions = []
        for p in self.state["positions"].values():
            price = p.get("last_price", p["entry_price"])
            positions.append({**p, "value_usd": round(p["qty"] * price, 2),
                              "pnl_pct": round((price / p["entry_price"] - 1) * 100, 2),
                              "age_min": round((now_ts() - p["opened_at"]) / 60, 1)})
        best = max([t["pnl_usd"] for t in trades], default=0)
        return {
            "version": VERSION, "paper_only": False, "paper_default": True, "live_assist": True, "paused": self.paused,
            "scanning": self.scanning, "last_scan_at": self.last_scan_at,
            "last_error": self.last_error, "config": self.cfg,
            "cash": round(self.state["cash"], 2), "equity": round(eq, 2),
            "start_balance": self.state["start_balance"],
            "growth_x": round(eq / self.state["start_balance"], 3) if self.state["start_balance"] else 0,
            "scanned": self.scanned, "passed": self.passed, "blocked": self.blocked,
            "candidates": self.candidates, "positions": positions,
            "trades": trades[-50:][::-1], "log": self.log_lines[-80:][::-1],
            "wins": wins, "losses": len(trades) - wins, "trade_count": len(trades),
            "win_rate": round(wins / len(trades) * 100, 1) if trades else None,
            "best_trade": best, "daily_loss_hit": self.daily_loss_hit(),
            "source_health": SOURCE_HEALTH,
            "live_trades": self.state.get("live_trades", [])[-30:][::-1],
            "signal_stats": {v: sum(1 for x in self.state.get("signals", []) if x["verdict"] == v)
                             for v in ("BUY", "WATCH", "BLOCK")},
            "agents": AGENT_NAMES,
        }


# ---------------------------------------------------------------- live assist
import re as _re
_B58 = _re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
SOL_MINT = "So11111111111111111111111111111111111111112"
JUPITER = "https://lite-api.jup.ag/swap/v1"
RPC_ALLOWLIST = {"getBalance", "getTokenAccountsByOwner", "getSignatureStatuses",
                 "getLatestBlockhash"}


def _check_mint(mint: str, label: str) -> str:
    if not _B58.match(mint or ""):
        raise ValueError(f"invalid {label}")
    return mint


def jupiter_quote(input_mint: str, output_mint: str, amount: int, slippage_bps: int) -> dict:
    _check_mint(input_mint, "input mint"); _check_mint(output_mint, "output mint")
    amount = int(amount)
    if amount <= 0 or amount > 10**18:
        raise ValueError("invalid amount")
    slippage_bps = max(10, min(2000, int(slippage_bps)))
    q = urllib.parse.urlencode({"inputMint": input_mint, "outputMint": output_mint,
                                "amount": amount, "slippageBps": slippage_bps})
    return fetch_json(f"{JUPITER}/quote?{q}", ttl=0, timeout=25)


def jupiter_swap(quote: dict, user_public_key: str) -> dict:
    _check_mint(user_public_key, "wallet public key")
    if not isinstance(quote, dict) or not quote.get("outAmount"):
        raise ValueError("invalid quote")
    body = json.dumps({"quoteResponse": quote, "userPublicKey": user_public_key,
                       "wrapAndUnwrapSol": True,
                       "dynamicComputeUnitLimit": True}).encode()
    req = urllib.request.Request(f"{JUPITER}/swap", data=body, headers={
        "User-Agent": f"QodoraAstraTradingDesk/{VERSION}",
        "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Jupiter swap failed {e.code}: {e.read().decode()[:200]}")


def solana_rpc(cfg: dict, method: str, params) -> dict:
    if method not in RPC_ALLOWLIST:
        raise ValueError(f"RPC method not allowed: {method}")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                       "params": params or []}).encode()
    req = urllib.request.Request(cfg["solana_rpc_url"], data=body, headers={
        "User-Agent": f"QodoraAstraTradingDesk/{VERSION}",
        "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode())


def chart_data(pool: str) -> dict:
    if not pool or len(pool) > 64 or not pool.isalnum():
        raise ValueError("bad pool address")
    url = (f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{pool}"
           "/ohlcv/minute?aggregate=1&limit=120")
    data = fetch_json(url, ttl=25)
    rows = (((data.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or [])
    candles = [{"t": int(r[0]), "o": r[1], "h": r[2], "l": r[3], "c": r[4], "v": r[5]}
               for r in rows if len(r) >= 6]
    candles.sort(key=lambda c: c["t"])
    return {"pool": pool, "candles": candles}


# ---------------------------------------------------------------- server
DESK: Desk | None = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _send(self, code, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode())

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode() or "{}")
        except Exception:
            return {}

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        try:
            if u.path in ("/", "/index.html"):
                page = (STATIC / "index.html").read_bytes()
                return self._send(200, page, "text/html; charset=utf-8")
            if u.path.startswith("/static/"):
                rel = urllib.parse.unquote(u.path[len("/static/"):])
                target = (STATIC / rel).resolve()
                if STATIC.resolve() not in target.parents or not target.is_file():
                    return self._json({"ok": False, "error": "not found"}, 404)
                ctype = ("text/javascript" if target.suffix == ".js" else
                         "text/html; charset=utf-8" if target.suffix == ".html" else
                         "application/octet-stream")
                return self._send(200, target.read_bytes(), ctype)
            if u.path == "/api/live/quote":
                q = urllib.parse.parse_qs(u.query)
                return self._json(jupiter_quote(
                    (q.get("inputMint") or [""])[0], (q.get("outputMint") or [""])[0],
                    int((q.get("amount") or ["0"])[0]),
                    int((q.get("slippageBps") or ["300"])[0])))
            if u.path == "/api/state":
                return self._json(DESK.snapshot())
            if u.path == "/api/health":
                return self._json({"ok": True, "version": VERSION, "paper_default": True,
                                   "live_assist": True,
                                   "last_scan_at": DESK.last_scan_at,
                                   "candidates": len(DESK.candidates),
                                   "source_health": SOURCE_HEALTH})
            if u.path == "/api/export/signals.csv":
                buf = io.StringIO(); w = csv.writer(buf)
                w.writerow(["ts", "symbol", "mint", "verdict", "consensus",
                            "price_usd", "liquidity_usd", "reason"])
                for x in DESK.state.get("signals", []):
                    w.writerow([x.get(k, "") for k in ("ts", "symbol", "mint", "verdict",
                                "consensus", "price_usd", "liquidity_usd", "reason")])
                return self._send(200, buf.getvalue().encode(), "text/csv")
            if u.path == "/api/chart":
                pool = (urllib.parse.parse_qs(u.query).get("pool") or [""])[0]
                return self._json(chart_data(pool))
            if u.path == "/api/export/trades.csv":
                buf = io.StringIO(); w = csv.writer(buf)
                w.writerow(["symbol", "mint", "entry_price", "exit_price", "cost_usd",
                            "proceeds_usd", "pnl_usd", "pnl_pct", "opened_at",
                            "closed_at", "exit_reason", "entry_reason"])
                for t in DESK.state["trades"]:
                    w.writerow([t[k] for k in ("symbol", "mint", "entry_price", "exit_price",
                                "cost_usd", "proceeds_usd", "pnl_usd", "pnl_pct",
                                "opened_at", "closed_at", "reason", "entry_reason")])
                return self._send(200, buf.getvalue().encode(), "text/csv")
            return self._json({"ok": False, "error": "not found"}, 404)
        except Exception as e:
            return self._json({"ok": False, "error": str(e)}, 500)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        body = self._body()
        try:
            if u.path == "/api/scan":
                return self._json(DESK.scan_once())
            if u.path == "/api/pause":
                DESK.paused = bool(body.get("paused"))
                return self._json({"ok": True, "paused": DESK.paused})
            if u.path == "/api/reset":
                DESK.reset_paper(body.get("balance"))
                return self._json({"ok": True})
            if u.path == "/api/config":
                for k, v in body.items():
                    if k in DEFAULT_CONFIG and k != "port":
                        DESK.cfg[k] = v
                DESK.cfg = validate_config(DESK.cfg)
                save_config(DESK.cfg)
                return self._json({"ok": True, "config": DESK.cfg})
            if u.path == "/api/paper/buy":
                mint = body.get("mint", "")
                row = next((c for c in DESK.candidates if c["mint"] == mint), None)
                if not row:
                    return self._json({"ok": False, "error": "token not in latest scan — scan first"})
                return self._json(DESK.paper_buy(row, row["consensus"], "manual paper buy",
                                                 size_usd=body.get("size_usd"), manual=True))
            if u.path == "/api/live/swap":
                return self._json(jupiter_swap(body.get("quoteResponse") or {},
                                               body.get("userPublicKey", "")))
            if u.path == "/api/live/rpc":
                return self._json(solana_rpc(DESK.cfg, body.get("method", ""),
                                             body.get("params")))
            if u.path == "/api/live/record":
                rec = {k: body.get(k) for k in ("side", "symbol", "mint", "signature",
                       "amount_sol", "raw_amount", "verdict", "consensus", "confirmed")}
                rec["ts"] = iso()
                DESK.state.setdefault("live_trades", []).append(rec)
                DESK.state["live_trades"] = DESK.state["live_trades"][-200:]
                DESK._save_state()
                DESK.log("LIVE", str(rec.get("symbol") or "?"),
                         f"{rec.get('side')} confirmed={rec.get('confirmed')}",
                         str(rec.get("signature") or "")[:16])
                return self._json({"ok": True})
            if u.path == "/api/paper/sell":
                return self._json(DESK.paper_sell(body.get("mint", ""), "manual paper sell"))
            return self._json({"ok": False, "error": "not found"}, 404)
        except Exception as e:
            return self._json({"ok": False, "error": str(e)}, 500)


def scan_loop(desk: Desk):
    while True:
        try:
            if not desk.paused:
                desk.scan_once()
        except Exception as e:
            desk.last_error = str(e)
        time.sleep(max(20, int(desk.cfg["scan_seconds"])))


def doctor() -> int:
    print(f"Qodora Astra Trading Desk v{VERSION} — doctor")
    ok = True
    for name, url in [
        ("DexScreener", "https://api.dexscreener.com/token-profiles/latest/v1"),
        ("GeckoTerminal", "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?page=1"),
        ("RugCheck", "https://api.rugcheck.xyz/v1/tokens/So11111111111111111111111111111111111111112/report/summary"),
    ]:
        try:
            fetch_json(url, timeout=12)
            print(f"  [OK]   {name} reachable")
        except Exception as e:
            ok = False
            print(f"  [FAIL] {name}: {e}")
    try:
        jupiter_quote(SOL_MINT, "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", 10_000_000, 300)
        print("  [OK]   Jupiter quote API reachable (live-assist swaps)")
    except Exception as e:
        ok = False; print(f"  [FAIL] Jupiter: {e}")
    print("  Paper is default. Live assist signs only inside your Phantom wallet;")
    print("  no seed phrase / private key is ever used or requested.")
    return 0 if ok else 1


def main(argv=None) -> int:
    global DESK
    ap = argparse.ArgumentParser(description="Qodora Astra Trading Desk (paper trading)")
    ap.add_argument("--doctor", action="store_true", help="check live data APIs and exit")
    ap.add_argument("--scan-once", action="store_true", help="run one live scan, print table, exit")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-auto-scan", action="store_true")
    ap.add_argument("--open", action="store_true", help="open the dashboard in your browser")
    args = ap.parse_args(argv)
    if args.doctor:
        return doctor()
    cfg = load_config()
    if args.port:
        cfg["port"] = args.port
    DESK = Desk(cfg)
    if args.scan_once:
        res = DESK.scan_once()
        print(f"scan: {res}")
        print(f"{'SYMBOL':<16}{'VERDICT':<8}{'CONS':<7}{'LIQ $':>10}{'VOL1H $':>10}  REASON")
        for c in DESK.candidates:
            reason = c["blocks"][0] if c["blocks"] else max(
                c["agents"], key=lambda a: a["score"])["reason"]
            print(f"{c['symbol'][:15]:<16}{c['verdict']:<8}{c['consensus']:<7.2f}"
                  f"{c['liquidity_usd']:>10,.0f}{c['volume'].get('h1',0):>10,.0f}  {reason}")
        snap = DESK.snapshot()
        print(f"\npaper equity ${snap['equity']:.2f} · cash ${snap['cash']:.2f} · "
              f"positions {len(snap['positions'])} · trades {snap['trade_count']}")
        return 0
    if not args.no_auto_scan:
        threading.Thread(target=scan_loop, args=(DESK,), daemon=True).start()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", int(cfg["port"])), Handler)
    except OSError:
        print(f"[ERROR] Port {cfg['port']} is already in use - the desk may already be running.")
        print(f"Open http://127.0.0.1:{cfg['port']} or run: python app.py --port 8766")
        return 2
    if args.open:
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{cfg['port']}")).start()
    print(f"Qodora Astra Trading Desk v{VERSION} (paper default + Phantom live assist)")
    print(f"Open: http://127.0.0.1:{cfg['port']}")
    print("Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
