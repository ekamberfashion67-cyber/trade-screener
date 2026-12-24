"""Chart padhai: 5-minute intraday chart (VWAP, opening range) + daily support/resistance se trade ko confirm karta hai.

60 din ke backtest me sabse achha nateeja: stock ka move + VWAP ke us paar + opening range todna + Nifty ke saath.
"""
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import pandas as pd
import requests

H = {"User-Agent": "Mozilla/5.0"}


def _one(sym, timeout=8):
    code = sym if sym.startswith("^") else sym + ".NS"
    try:
        r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(code)}",
                         params={"range": "5d", "interval": "5m"}, headers=H, timeout=timeout)
        res = r.json()["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        df = pd.DataFrame({"t": res["timestamp"], "o": q["open"], "h": q["high"], "l": q["low"],
                           "c": q["close"], "v": q["volume"]}).dropna(subset=["c"])
        ist = pd.to_datetime(df["t"], unit="s") + pd.Timedelta(hours=5, minutes=30)
        df["date"] = ist.dt.strftime("%Y-%m-%d")
        df["m"] = ist.dt.hour * 60 + ist.dt.minute
        df["v"] = df["v"].fillna(0)
        return df
    except Exception:
        return None


def fetch_intraday(symbols, workers=8):
    syms = list(dict.fromkeys(symbols))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        res = list(ex.map(_one, syms))
    return {s: d for s, d in zip(syms, res) if d is not None and not d.empty}


def _day(df):
    today = df["date"].max()
    t = df[df["date"] == today]
    prev = df[df["date"] < today]
    pc = float(prev["c"].iloc[-1]) if len(prev) else None
    return today, t, pc


def nifty_regime(df):
    """+1 / -1 / 0: Nifty din ke open se kitna upar/neeche (0.1% se zyada)."""
    if df is None:
        return None
    today, t, pc = _day(df)
    if len(t) < 3:
        return None
    fo = float(t["c"].iloc[-1]) / float(t["o"].iloc[0]) - 1
    chg = float(t["c"].iloc[-1]) / pc - 1 if pc else 0
    if fo >= 0.001 and chg >= -0.002:
        return 1
    if fo <= -0.001 and chg <= 0.002:
        return -1
    return 0


def read_chart(df, bull, daily=None):
    """Return dict(ok, notes, levels...) ya None (data kam)."""
    if df is None or df.empty:
        return None
    today, t, pc = _day(df)
    if len(t) < 6:
        return None
    P = float(t["c"].iloc[-1])
    hi, lo = float(t["h"].max()), float(t["l"].min())
    vol = float(t["v"].sum())
    tp = (t["h"] + t["l"] + t["c"]) / 3
    vwap = float((tp * t["v"]).sum() / vol) if vol > 0 else P
    orr = t[t["m"] <= 580]
    orh, orl = float(orr["h"].max()), float(orr["l"].min())
    rpos = (P - lo) / (hi - lo) if hi > lo else 0.5
    last = t.tail(6)
    slope_up = float(last["c"].iloc[-1]) > float(last["c"].iloc[0])
    notes, ok = [], True
    if bull:
        if P > vwap:
            notes.append(f"✅ Price VWAP ({vwap:,.2f}) ke upar hai — khareedaar haavi")
        else:
            ok = False; notes.append(f"❌ Price VWAP ({vwap:,.2f}) ke neeche hai — BUY ke liye theek nahi")
        if P > orh:
            notes.append(f"✅ Shuru ke 30 minute ka high ({orh:,.2f}) toot chuka hai")
        else:
            ok = False; notes.append(f"❌ Shuru ke 30 minute ka high ({orh:,.2f}) abhi nahi toota")
        if rpos < 0.7:
            ok = False; notes.append("❌ Price din ke high se kaafi neeche aa chuka hai (momentum kamzor)")
        if not slope_up:
            notes.append("⚠️ Pichhle 30 minute me price upar nahi chadha")
    else:
        if P < vwap:
            notes.append(f"✅ Price VWAP ({vwap:,.2f}) ke neeche hai — bechne wale haavi")
        else:
            ok = False; notes.append(f"❌ Price VWAP ({vwap:,.2f}) ke upar hai — SELL ke liye theek nahi")
        if P < orl:
            notes.append(f"✅ Shuru ke 30 minute ka low ({orl:,.2f}) toot chuka hai")
        else:
            ok = False; notes.append(f"❌ Shuru ke 30 minute ka low ({orl:,.2f}) abhi nahi toota")
        if rpos > 0.3:
            ok = False; notes.append("❌ Price din ke low se kaafi upar aa chuka hai (momentum kamzor)")
        if slope_up:
            notes.append("⚠️ Pichhle 30 minute me price neeche nahi gira")
    sup = res = None
    if daily is not None and len(daily) >= 20:
        res = float(daily["high"].iloc[-20:].max())
        sup = float(daily["low"].iloc[-10:].min())
        if bull:
            if res > P and (res - P) / P < 0.012:
                ok = False
                notes.append(f"❌ Upar 20-din ka high {res:,.2f} sirf {(res-P)/P*100:.1f}% door hai — target se pehle deewar")
            elif res > P:
                notes.append(f"📍 Upar pehli deewar (20-din high): {res:,.2f} ({(res-P)/P*100:.1f}% door)")
            else:
                notes.append(f"🚀 20-din ka high ({res:,.2f}) ke upar — khula aasmaan (breakout zone)")
            notes.append(f"📍 Neeche support (10-din low): {sup:,.2f}")
        else:
            if sup < P and (P - sup) / P < 0.012:
                ok = False
                notes.append(f"❌ Neeche 10-din ka low {sup:,.2f} sirf {(P-sup)/P*100:.1f}% door hai — target se pehle support")
            elif sup < P:
                notes.append(f"📍 Neeche pehla support (10-din low): {sup:,.2f} ({(P-sup)/P*100:.1f}% door)")
            else:
                notes.append(f"🔻 10-din ke low ({sup:,.2f}) ke neeche — breakdown zone")
            notes.append(f"📍 Upar deewar (20-din high): {res:,.2f}")
    return {"ok": ok, "notes": notes, "vwap": vwap, "orh": orh, "orl": orl, "price": P, "support": sup, "resistance": res}
