"""Calls ka result (paper journal): jo call screener ne diya, uska 1 lot / 100 qty ka profit-loss.

Entry/SL/target call dene ke samay ke freeze rehte hain; baad me live price se check hota hai.
Data server par ek JSON file me rehta hai (app restart/update par saaf ho sakta hai - CSV download kar lein).
"""
import csv
import io
import json
import os
from datetime import datetime, timedelta, timezone

import requests

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "journal_data.json")
STOCK_QTY = 100
# CSV na mile to andaza (broker app me confirm karein)
FALLBACK_LOT = {"NIFTY": 65, "BANKNIFTY": 30}


def fetch_lots(timeout=10):
    """NSE ki F&O lot size file se {SYMBOL: lot}. Fail ho to {}."""
    try:
        r = requests.get("https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv",
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout)
        r.raise_for_status()
        out = {}
        for row in csv.reader(io.StringIO(r.text)):
            if len(row) < 3:
                continue
            sym = row[1].strip().upper()
            for cell in row[2:]:
                cell = cell.strip()
                if cell.isdigit():
                    out[sym] = int(cell)
                    break
        return out
    except Exception:
        return {}


def lot_of(symbol, lots):
    if symbol in lots:
        return lots[symbol], False
    if symbol in FALLBACK_LOT:
        return FALLBACK_LOT[symbol], True
    return None, True


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def save(rows):
    try:
        with open(FILE, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)
        return True
    except Exception:
        return False


def log_call(rows, *, date, symbol, side, kind, verdict, entry, sl, t1, t2, qty, extra=None):
    """Naya call jodta hai (ek din me ek symbol+side ka ek hi). True agar naya juda."""
    if not entry or not qty:
        return False
    cid = f"{date}|{symbol}|{side}|{kind}"
    if any(r["id"] == cid for r in rows):
        return False
    rows.append({
        "id": cid, "date": date, "time": datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%H:%M"), "symbol": symbol, "side": side,
        "kind": kind, "verdict": verdict, "entry": float(entry), "sl": float(sl), "t1": float(t1), "t2": float(t2),
        "qty": int(qty), "last": float(entry), "hi": float(entry), "lo": float(entry),
        "status": "Open", "exit": None, **(extra or {}),
    })
    return True


def direction(r):
    """+1 = price badhne par fayda (BUY stock, ya option khareedna), -1 = SELL stock."""
    return -1 if (r["kind"] == "stock" and r["side"] == "SELL") else 1


def update(rows, prices, is_open, today):
    """prices: {row id: current price}. SL/target hit check, band market par close."""
    changed = False
    for r in rows:
        if r["status"] != "Open":
            continue
        p = prices.get(r["id"])
        if p:
            r["last"] = float(p)
            r["hi"] = max(r["hi"], float(p))
            r["lo"] = min(r["lo"], float(p))
            changed = True
        d = direction(r)
        hit_sl = r["lo"] <= r["sl"] if d > 0 else r["hi"] >= r["sl"]
        hit_t = r["hi"] >= r["t1"] if d > 0 else r["lo"] <= r["t1"]
        if hit_sl:
            r["status"], r["exit"] = "🛑 SL hit", r["sl"]
            changed = True
        elif hit_t:
            r["status"], r["exit"] = "✅ Target hit", r["t1"]
            changed = True
        elif (not is_open) and r["date"] <= today:
            r["status"], r["exit"] = "⚫ Market band", r["last"]
            changed = True
    return changed


def pnl(r):
    px = r["exit"] if r["exit"] is not None else r["last"]
    return direction(r) * (px - r["entry"]) * r["qty"]
