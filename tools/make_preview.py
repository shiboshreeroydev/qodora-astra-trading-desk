#!/usr/bin/env python3
"""Run a real live scan and render assets/preview.png from that data.
The image mirrors the dashboard layout; every number/token/candle in it
comes from the live DexScreener + GeckoTerminal + RugCheck scan that
just ran. Requires Pillow (preview generation only, not the app itself).
"""
import math, sys
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
W, H = 1600, 1000
BG, PANEL, LINE = (4, 7, 15), (10, 22, 40), (22, 40, 63)
TXT, MUT = (232, 241, 255), (125, 147, 178)
GRN, RED, BLU, AMB, CYN = (46, 230, 168), (255, 93, 115), (59, 130, 246), (255, 176, 32), (56, 225, 255)
COLORS = [(255,210,63),(255,143,171),(56,225,255),(46,230,168),(255,122,69),(139,123,255),(77,163,255),(255,93,115)]
FD = "/usr/share/fonts/truetype/dejavu/"
def font(sz, bold=False, mono=False):
    name = ("DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf") if mono else \
           ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")
    return ImageFont.truetype(FD + name, sz)

def money(v):
    if v >= 1e6: return f"${v/1e6:.2f}M"
    if v >= 1e3: return f"${v/1e3:.1f}K"
    return f"${v:,.2f}"

def main():
    cfg = app.load_config(); cfg["auto_paper_trade"] = False  # preview must not trade
    desk = app.Desk(cfg)
    res = desk.scan_once()
    snap = desk.snapshot()
    cands = snap["candidates"]
    if not cands:
        raise SystemExit(f"no candidates from live scan: {res}")
    top = cands[0]
    try:
        candles = app.chart_data(top["pair"])["candles"]
    except Exception:
        candles = []
    print(f"scan {res} top={top['symbol']} {top['verdict']} {top['consensus']} candles={len(candles)}")

    img = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(img)
    def panel(x, y, w, h):
        d.rounded_rectangle([x, y, x + w, y + h], 16, fill=PANEL, outline=LINE, width=1)
    def text(x, y, s, sz=15, col=TXT, bold=False, mono=False, anchor="la"):
        d.text((x, y), str(s), font=font(sz, bold, mono), fill=col, anchor=anchor)

    # header
    text(36, 26, "Qodora Astra", 38, TXT, True)
    tw = d.textlength("Qodora Astra ", font=font(38, True))
    text(36 + tw, 26, "Trading Desk", 38, BLU, True)
    d.rounded_rectangle([36 + tw + 300, 34, 36 + tw + 452, 62], 14, fill=(58, 42, 8), outline=(107, 77, 12))
    text(36 + tw + 376, 39, "PAPER ONLY", 15, AMB, True, anchor="ma")
    text(36, 76, f"Live scan {datetime.now():%d %b %Y %H:%M} · Solana fresh memes · DexScreener + GeckoTerminal + RugCheck", 15, MUT)
    text(W - 36, 20, "PAPER BALANCE", 12, MUT, anchor="ra")
    text(W - 36, 38, money(snap["equity"]), 42, GRN, True, anchor="ra")
    text(W - 36, 88, f"{snap['growth_x']}x from {money(snap['start_balance'])} · {snap['trade_count']} trades · {snap['wins']}W/{snap['losses']}L", 14, MUT, anchor="ra")

    # left stats
    panel(28, 118, 230, 560)
    y = 140
    for label, val, col in [("PAIRS SCANNED", f"{snap['scanned']:,}", TXT),
                            ("PASSED (BUY/WATCH)", snap["passed"], GRN),
                            ("BLOCKED", snap["blocked"], RED),
                            ("CONSENSUS", f"{top['consensus']:.2f}", AMB)]:
        text(48, y, label, 12, MUT); text(48, y + 20, val, 34, col, True); y += 86
    d.rounded_rectangle([48, y, 238, y + 86], 12, outline=(20, 90, 70), width=1)
    best_agent = max(top["agents"], key=lambda a: a["score"])
    text(62, y + 12, "TRANSMITTING", 11, MUT)
    text(62, y + 32, best_agent["name"].upper(), 19, GRN, True)
    text(62, y + 58, best_agent["reason"][:30], 12, MUT)
    text(48, y + 112, "WIN RATE", 12, MUT)
    text(48, y + 132, "—" if snap["win_rate"] is None else f"{snap['win_rate']}%", 30, TXT, True)

    # wheel
    panel(274, 118, 760, 560)
    cx, cy, R = 654, 398, 192
    text(294, 136, "ASTRA WHEEL · 10 AGENTS · FRESH MEMES", 13, MUT)
    for i in range(96):
        a = i / 96 * math.pi * 2
        col = AMB if i % 9 == 0 else RED if i % 5 == 0 else (29, 122, 95)
        d.arc([cx - R, cy - R, cx + R, cy + R], math.degrees(a), math.degrees(a) + 2.6, fill=col, width=8)
    for i in range(10):
        a = i / 10 * math.pi * 2
        px, py = cx + math.cos(a) * (R - 54), cy + math.sin(a) * (R - 54)
        d.ellipse([px - 18, py - 18, px + 18, py + 18], fill=(13, 31, 58), outline=(39, 64, 95))
        text(px, py - 8, str(i + 1), 13, CYN, True, anchor="ma")
    d.ellipse([cx - 64, cy - 64, cx + 64, cy + 64], outline=CYN, width=2)
    text(cx, cy - 34, "Q", 52, TXT, True, anchor="ma")
    text(cx, cy + 30, "ASTRA · 10 AGENTS", 12, MUT, True, anchor="ma")
    for i, t in enumerate(cands[:8]):
        a = i / min(8, len(cands)) * math.pi * 2 - math.pi / 2
        px, py = cx + math.cos(a) * R, cy + math.sin(a) * R
        r = 28 if i == 0 else 24
        d.ellipse([px - r, py - r, px + r, py + r], fill=COLORS[i % 8],
                  outline=(255, 255, 255) if i == 0 else None, width=3)
        text(px, py - 9, t["symbol"][:2].upper(), 15, (8, 17, 32), True, anchor="ma")
        lx, ly = cx + math.cos(a) * (R + 52), cy + math.sin(a) * (R + 52)
        text(lx, ly - 20, "$" + t["symbol"][:14], 14, TXT, True, anchor="ma")
        vc = GRN if t["verdict"] == "BUY" else RED if t["verdict"] == "BLOCK" else AMB
        text(lx, ly + 2, f"{t['verdict']} {t['consensus']:.2f}", 13, vc, True, anchor="ma")

    # right verdict + agents
    panel(1050, 118, 522, 560)
    text(1074, 136, "ASTRA VERDICT", 12, MUT)
    vcol = BLU if top["verdict"] == "BUY" else (91, 35, 48) if top["verdict"] == "BLOCK" else (39, 64, 95)
    d.rounded_rectangle([1074, 160, 1548, 222], 12, fill=vcol)
    text(1311, 172, top["verdict"], 34, TXT, True, anchor="ma")
    text(1074, 234, f"${top['symbol']} · {top['name'][:34]}", 20, TXT, True)
    text(1074, 262, f"{top['dex']} · liq {money(top['liquidity_usd'])} · vol 1h {money(top['volume'].get('h1',0))} · 5m {top['price_change'].get('m5',0):+.1f}%", 14, MUT)
    if top["blocks"]:
        text(1074, 286, "BLOCK: " + top["blocks"][0][:58], 13, RED)
    y = 318
    for a in top["agents"]:
        text(1074, y, a["name"], 13, TXT)
        d.rounded_rectangle([1210, y + 3, 1460, y + 13], 5, fill=(18, 37, 64))
        col = RED if a["score"] < .45 else AMB if a["score"] < .7 else GRN
        d.rounded_rectangle([1210, y + 3, 1210 + 250 * a["score"], y + 13], 5, fill=col)
        text(1474, y, f"{a['score']:.2f}", 13, TXT)
        y += 34
    text(1074, y + 6, "Open paper positions: " + (", ".join(p["symbol"] for p in snap["positions"]) or "flat — waiting for the wheel"), 14, MUT)

    # chart
    panel(28, 694, 1006, 278)
    text(48, 712, f"{top['symbol']}/SOL · 1m · SPOT", 18, TXT, True)
    text(1014, 714, f"{len(candles)} live candles · GeckoTerminal", 13, MUT, anchor="ra")
    if candles:
        x0, y0, x1, y1 = 48, 748, 940, 918
        hi = max(c["h"] for c in candles); lo = min(c["l"] for c in candles); rg = (hi - lo) or hi * .01 or 1
        vmax = max(c["v"] for c in candles) or 1
        bw = (x1 - x0) / len(candles)
        Y = lambda v: y0 + (hi - v) / rg * (y1 - y0)
        for i in range(5):
            v = lo + rg * i / 4; yy = Y(v)
            d.line([x0, yy, x1, yy], fill=LINE)
            text(x1 + 8, yy - 7, f"{v:.3g}", 11, MUT)
        for i, c in enumerate(candles):
            cxp = x0 + i * bw + bw / 2; col = GRN if c["c"] >= c["o"] else RED
            d.line([cxp, Y(c["h"]), cxp, Y(c["l"])], fill=col, width=1)
            d.rectangle([cxp - max(1, bw * .32), Y(max(c["o"], c["c"])),
                         cxp + max(1, bw * .32), max(Y(min(c["o"], c["c"])), Y(max(c["o"], c["c"])) + 1.5)], fill=col)
            vh = c["v"] / vmax * 34
            d.rectangle([cxp - max(1, bw * .32), 956 - vh, cxp + max(1, bw * .32), 956], fill=col)
    else:
        text(48, 790, "No 1m candles returned for this pool yet.", 15, MUT)

    # log
    panel(1050, 694, 522, 278)
    text(1074, 712, "$ tail -f wheel.log", 16, CYN, True, mono=True)
    y = 744
    for line in snap["log"][:5]:
        text(1074, y, f"{line['time']} {line['kind']:6s} ${line['symbol'][:16]}", 13, TXT, mono=True)
        text(1092, y + 18, "↳ " + line["msg"][:52], 12, MUT, mono=True)
        y += 40
    if not snap["log"]:
        text(1074, y, "waiting for first signal…", 13, MUT, mono=True)

    out = ROOT / "assets" / "preview.png"
    out.parent.mkdir(exist_ok=True)
    img.save(out, optimize=True)
    print(f"saved {out} {out.stat().st_size:,} bytes {W}x{H}")

if __name__ == "__main__":
    main()
