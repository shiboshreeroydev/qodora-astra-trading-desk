import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app

CFG = dict(app.DEFAULT_CONFIG)
NOW = time.time()

def token(**kw):
    t = {"mint": "Mint111", "symbol": "TEST", "name": "Test", "pair": "Pair111",
         "dex": "pumpswap", "quote": "SOL", "price_usd": 0.001, "price_native": 0.00002,
         "liquidity_usd": 60000, "fdv": 300000, "mcap": 300000,
         "volume": {"m5": 8000, "h1": 60000, "h6": 200000, "h24": 300000},
         "txns": {"m5": {"buys": 80, "sells": 30}, "h1": {"buys": 400, "sells": 200}},
         "price_change": {"m5": 6, "h1": 35, "h6": 80, "h24": 120},
         "pair_created_at": NOW - 3600, "url": "https://dexscreener.com/solana/Pair111",
         "image": "x", "socials": 2, "websites": 1, "source": "test"}
    t.update(kw); return t

GOOD_RUG = {"score_normalised": 5, "risks": [], "mint_authority": False,
            "freeze_authority": False, "lp_locked_pct": 100, "top1_pct": 4,
            "top10_pct": 22, "total_holders": 900, "rugged": False, "url": ""}

def test_good_token_can_buy():
    s = app.score_token(token(), GOOD_RUG, CFG, at=NOW)
    assert len(s["agents"]) == 10 and s["verdict"] == "BUY" and not s["blocks"], s

def test_mint_authority_blocks():
    rug = {**GOOD_RUG, "mint_authority": True}
    s = app.score_token(token(), rug, CFG, at=NOW)
    assert s["verdict"] == "BLOCK" and any("mint authority" in b for b in s["blocks"])

def test_thin_liquidity_blocks():
    s = app.score_token(token(liquidity_usd=900), GOOD_RUG, CFG, at=NOW)
    assert s["verdict"] == "BLOCK"

def test_no_rugcheck_never_auto_buy():
    s = app.score_token(token(), None, CFG, at=NOW)
    assert s["verdict"] in ("WATCH", "BLOCK")

def test_whale_concentration_blocks():
    rug = {**GOOD_RUG, "top10_pct": 78, "top1_pct": 40}
    assert app.score_token(token(), rug, CFG, at=NOW)["verdict"] == "BLOCK"

def test_dump_blocks():
    t = token(price_change={"m5": -40, "h1": -60, "h6": 0, "h24": 0})
    assert app.score_token(t, GOOD_RUG, CFG, at=NOW)["verdict"] == "BLOCK"

def test_rug_summary_excludes_lp_pool():
    rep = {"mint": "M", "score_normalised": 3, "risks": [], "rugged": False,
           "token": {"mintAuthority": None, "freezeAuthority": None},
           "markets": [{"pubkey": "POOL", "liquidityA": "LPA", "liquidityB": "LPB"}],
           "topHolders": [{"owner": "POOL", "address": "A1", "pct": 40},
                          {"owner": "W1", "address": "A2", "pct": 5},
                          {"owner": "W2", "address": "A3", "pct": 3}],
           "totalHolders": 500, "lpLockedPct": 100}
    r = app.rug_summary(rep)
    assert r["top10_pct"] == 8 and r["top1_pct"] == 5, r

def test_paper_trade_pnl_includes_fees_and_slippage(tmp_path=None):
    desk = app.Desk(dict(CFG))
    desk.state = desk._fresh_state()          # $30 paper, isolated from saved state
    desk._save_state = lambda: None           # do not touch disk in tests
    t = token()
    res = desk.paper_buy(t, 0.85, "test", size_usd=10)
    assert res["ok"] and desk.state["cash"] == 20
    # price doubles -> profit must be < 100% because fees+slippage are modelled
    out = desk.paper_sell(t["mint"], "test exit", price=0.002)
    assert out["ok"] and 8 < out["pnl_usd"] < 10, out
    assert desk.state["trades"][0]["pnl_pct"] < 100
    assert desk.equity() > 38

def test_stop_loss_exit():
    desk = app.Desk(dict(CFG)); desk.state = desk._fresh_state(); desk._save_state = lambda: None
    t = token(); assert desk.paper_buy(t, 0.85, "test", size_usd=10)["ok"]
    crashed = token(price_usd=0.0007)  # -30%
    desk.check_exits({t["mint"]: crashed})
    assert not desk.state["positions"] and desk.state["trades"][0]["pnl_usd"] < 0
    assert "stop loss" in desk.state["trades"][0]["reason"]

def test_position_size_capped_by_liquidity():
    desk = app.Desk(dict(CFG)); desk.state = desk._fresh_state(); desk._save_state = lambda: None
    desk.state["cash"] = 100000
    size = desk.position_size_usd(token(liquidity_usd=10000), 0.95)
    assert size <= 200.01  # 2% of liquidity

def test_partial_take_profit_keeps_rest_riding():
    desk = app.Desk(dict(CFG)); desk.state = desk._fresh_state(); desk._save_state = lambda: None
    t = token(); assert desk.paper_buy(t, 0.85, "test", size_usd=10)["ok"]
    desk.check_exits({t["mint"]: token(price_usd=0.00145)})  # +45% > partial TP 35%
    assert t["mint"] in desk.state["positions"], "rest must keep riding"
    assert desk.state["trades"][0]["fraction"] == 0.5
    assert desk.state["positions"][t["mint"]]["partial_done"] is True

def test_liquidity_drop_exits():
    desk = app.Desk(dict(CFG)); desk.state = desk._fresh_state(); desk._save_state = lambda: None
    t = token(); assert desk.paper_buy(t, 0.85, "test", size_usd=10)["ok"]
    desk.check_exits({t["mint"]: token(price_usd=0.001, liquidity_usd=10000)})  # liq -83%
    assert not desk.state["positions"]
    assert "liquidity dropped" in desk.state["trades"][0]["reason"]

def test_weak_momentum_cannot_buy():
    t = token(price_change={"m5": -18, "h1": -30, "h6": 0, "h24": 0},
              txns={"m5": {"buys": 10, "sells": 90}, "h1": {"buys": 50, "sells": 200}})
    s = app.score_token(t, GOOD_RUG, CFG, at=NOW)
    assert s["verdict"] != "BUY", s

def test_danger_risk_blocks():
    rug = {**GOOD_RUG, "danger_risks": ["Transfer fee"]}
    s = app.score_token(token(), rug, CFG, at=NOW)
    assert s["verdict"] == "BLOCK" and any("danger" in b for b in s["blocks"])

def test_config_validation_clamps_garbage():
    cfg = app.validate_config({**CFG, "scan_seconds": 1, "max_position_pct": 9999,
                               "min_consensus_to_buy": "bad", "port": 80})
    assert cfg["scan_seconds"] == 20 and cfg["max_position_pct"] == 100
    assert cfg["min_consensus_to_buy"] == CFG["min_consensus_to_buy"] and cfg["port"] == 1024


def test_live_validation_rejects_garbage():
    for fn in (lambda: app.jupiter_quote("bad mint!", app.SOL_MINT, 1000, 300),
               lambda: app.jupiter_quote(app.SOL_MINT, app.SOL_MINT, 0, 300),
               lambda: app.jupiter_swap({}, "11111111111111111111111111111111"),
               lambda: app.solana_rpc(CFG, "sendTransaction", [])):
        try:
            fn(); raise AssertionError("should have raised")
        except ValueError:
            pass


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn(); print("PASS", fn.__name__)
    print(f"{len(fns)}/{len(fns)} tests passed")
