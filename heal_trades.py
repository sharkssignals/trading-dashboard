#!/usr/bin/env python3
import json, os, subprocess, urllib.request
from datetime import datetime

BOT_TRADES = "/root/sharks-signal-bot-v3/data/trades.json"
DASHBOARD_DIR = "/root/trading-dashboard"
PUBLIC_FILE = os.path.join(DASHBOARD_DIR, "trades_public.json")
KEEP = ("CLOSED", "SL", "TP1", "TP2", "TP3", "CANCELLED")

def parse_ts(value):
    text = value.replace("Z", "+00:00")
    fmt = "%Y-%m-%dT%H:%M:%S.%f%z" if "." in text else "%Y-%m-%dT%H:%M:%S%z"
    return datetime.strptime(text, fmt)

def align(entry, stop, tps):
    named = [entry, stop] + list(tps or [])
    nums = [float(v) for v in named if isinstance(v, (int, float)) and v > 0]
    if len(nums) < 2:
        return entry, stop, list(tps or [])
    anchor = min(nums)
    def fix(v):
        if not isinstance(v, (int, float)) or v <= 0:
            return v
        p = float(v)
        for _ in range(8):
            if p > anchor * 3:
                p /= 10
            else:
                break
        return p
    return fix(entry), fix(stop), [fix(p) for p in (tps or [])]

def pnl(direction, entry, exit_price, leverage):
    if not entry or not exit_price or not leverage:
        return None
    move = (exit_price - entry) / entry
    if direction == "SHORT":
        move = -move
    return move * leverage * 100

def candle_close(coin, when):
    start = int(when.timestamp() * 1000)
    symbol = f"{coin}USDT"
    urls = [
        f"https://fapi.binance.com/fapi/v1/klines?symbol={symbol}&interval=1m&startTime={start}&limit=1",
        f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval=1m&startTime={start}&limit=1",
    ]
    for url in urls:
        try:
            with urllib.request.urlopen(url, timeout=10) as response:
                rows = json.load(response)
            if rows:
                return float(rows[0][4])
        except Exception:
            continue
    return None

def heal(trade):
    notes = []
    entry, stop, tps = align(trade.get("entry_price"), trade.get("stop_loss"), trade.get("take_profits"))
    if entry != trade.get("entry_price"):
        notes.append(f"entry {trade.get('entry_price')} -> {entry}")
        trade["entry_price"] = entry
    if stop != trade.get("stop_loss"):
        notes.append(f"stop {trade.get('stop_loss')} -> {stop}")
        trade["stop_loss"] = stop
    if tps != trade.get("take_profits"):
        notes.append("targets realigned")
        trade["take_profits"] = tps
    stored = trade.get("pnl_pct")
    lev = trade.get("leverage") or 1
    stop_pnl = pnl(trade.get("direction"), entry, stop, lev)
    used_stop = (
        trade.get("status") == "CANCELLED" and stop_pnl is not None
        and isinstance(stored, (int, float)) and abs(stored - stop_pnl) < 0.05
    )
    absurd = isinstance(stored, (int, float)) and abs(stored) > 300
    if absurd and trade.get("status") == "SL" and stop_pnl is not None:
        trade["pnl_pct"] = round(stop_pnl, 4)
        notes.append(f"pnl {stored} -> {trade['pnl_pct']} from stop")
        return notes
    if (used_stop or absurd) and trade.get("closed_at"):
        try:
            price = candle_close(trade.get("coin"), parse_ts(trade["closed_at"]))
        except Exception:
            price = None
        live = pnl(trade.get("direction"), entry, price, lev)
        if live is not None:
            trade["pnl_pct"] = round(live, 4)
            notes.append(f"pnl {stored} -> {trade['pnl_pct']} at {price}")
    return notes

def main():
    with open(BOT_TRADES) as handle:
        trades = json.load(handle)
    published = {}
    for key, trade in trades.items():
        if trade.get("status") not in KEEP:
            continue
        if trade.get("status") in ("CLOSED", "SL", "CANCELLED") and not trade.get("closed_at"):
            continue
        clean = {k: v for k, v in trade.items() if k != "raw_signal"}
        notes = heal(clean)
        if notes:
            print(key, clean.get("coin"), "; ".join(notes))
        published[key] = clean
    with open(PUBLIC_FILE, "w") as handle:
        json.dump(published, handle, indent=2)
    os.chdir(DASHBOARD_DIR)
    subprocess.run(["git", "add", "trades_public.json"], capture_output=True)
    diff = subprocess.run(["git", "diff", "--cached", "--quiet"])
    if diff.returncode != 0:
        subprocess.run(["git", "commit", "-m", "Update trades"], capture_output=True)
        subprocess.run(["git", "push"], capture_output=True)
        print(f"Pushed {len(published)} trades")
    else:
        print("No changes")

if __name__ == "__main__":
    main()
