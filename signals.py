"""
Screener ke rules. Sab rule-based hai (koi guarantee nahi):
- Stock technical score (momentum, day range position, 52W high/low, gap, volume)
- F&O OI buildup (Long buildup / Short buildup / Short covering / Long unwinding)
- Option chain analysis (PCR, Max Pain, Support/Resistance from OI)
- Sab ko news sentiment ke saath jodkar ek "Signal Watchlist"
"""
import math
import pandas as pd


def _f(x, default=0.0):
    try:
        v = float(x)
        return default if math.isnan(v) else v
    except (TypeError, ValueError):
        return default


# ---------------- Stocks ----------------
def stocks_dataframe(rows):
    recs = []
    for r in rows:
        meta = dict(r.get("meta") or {})
        meta.setdefault("companyName", r.get("companyName") or r.get("symbol"))
        meta.setdefault("industry", r.get("industry", ""))
        ltp, hi, lo = _f(r.get("lastPrice")), _f(r.get("dayHigh")), _f(r.get("dayLow"))
        prev, opn = _f(r.get("previousClose")), _f(r.get("open"))
        yh, yl = _f(r.get("yearHigh")), _f(r.get("yearLow"))
        rng = hi - lo
        recs.append({
            "Symbol": r.get("symbol"),
            "Company": meta.get("companyName", r.get("symbol")),
            "Industry": meta.get("industry", ""),
            "LTP": ltp,
            "Chg%": _f(r.get("pChange")),
            "Open": opn,
            "High": hi,
            "Low": lo,
            "PrevClose": prev,
            "Gap%": ((opn - prev) / prev * 100) if prev else 0.0,
            "RangePos": ((ltp - lo) / rng) if rng > 0 else 0.5,  # 1 = day high pe, 0 = day low pe
            "From52WH%": ((ltp - yh) / yh * 100) if yh else 0.0,
            "From52WL%": ((ltp - yl) / yl * 100) if yl else 0.0,
            "Volume": _f(r.get("totalTradedVolume")),
            "Value(Cr)": _f(r.get("totalTradedValue")) / 1e7,
            "30D%": _f(r.get("perChange30d")),
        })
    df = pd.DataFrame(recs)
    if df.empty:
        return df
    # Volume ko universe ke median se compare (relative activity)
    med = df["Value(Cr)"].median() or 1
    df["RelValue"] = df["Value(Cr)"] / med
    return df


def technical_score(row):
    """-5 se +5 ke beech score aur reasons."""
    s, why = 0, []
    chg, pos = row["Chg%"], row["RangePos"]
    if chg >= 2 and pos >= 0.8:
        s += 2; why.append("Strong up move, day high ke paas")
    elif chg >= 1 and pos >= 0.7:
        s += 1; why.append("Positive momentum")
    if chg <= -2 and pos <= 0.2:
        s -= 2; why.append("Strong down move, day low ke paas")
    elif chg <= -1 and pos <= 0.3:
        s -= 1; why.append("Negative momentum")
    if row["From52WH%"] >= -1.5 and chg > 0:
        s += 1; why.append("52-week high ke paas / breakout zone")
    if row["From52WL%"] <= 2 and chg < 0:
        s -= 1; why.append("52-week low ke paas / breakdown zone")
    if row["Gap%"] >= 1 and row["LTP"] > row["Open"]:
        s += 1; why.append("Gap-up aur open se upar")
    if row["Gap%"] <= -1 and row["LTP"] < row["Open"]:
        s -= 1; why.append("Gap-down aur open se neeche")
    if row.get("RelValue", 1) >= 2 and s != 0:
        s += 1 if s > 0 else -1
        why.append("Bhari volume (avg se 2x+)")
    return max(-5, min(5, s)), "; ".join(why)


def add_technical(df):
    if df.empty:
        return df
    res = df.apply(technical_score, axis=1, result_type="expand")
    df["TechScore"], df["TechReason"] = res[0], res[1]
    return df


# ---------------- F&O OI buildup ----------------
def oi_dataframe(rows, price_chg_map):
    recs = []
    for r in rows:
        sym = r.get("symbol")
        prev = _f(r.get("prevOI"))
        chg_oi = _f(r.get("changeInOI"), _f(r.get("latestOI")) - prev)
        oi_pct = (chg_oi / prev * 100) if prev else _f(r.get("avgInOI"))
        p = price_chg_map.get(sym)
        if p is None:
            buildup = "-"
        elif p >= 0 and chg_oi >= 0:
            buildup = "Long Buildup"
        elif p < 0 and chg_oi >= 0:
            buildup = "Short Buildup"
        elif p >= 0 and chg_oi < 0:
            buildup = "Short Covering"
        else:
            buildup = "Long Unwinding"
        recs.append({
            "Symbol": sym,
            "Price Chg%": p,
            "OI Chg%": round(oi_pct, 2),
            "Latest OI": _f(r.get("latestOI")),
            "Underlying": _f(r.get("underlyingValue")),
            "Buildup": buildup,
        })
    return pd.DataFrame(recs)


BUILDUP_SCORE = {"Long Buildup": 2, "Short Covering": 1, "Long Unwinding": -1, "Short Buildup": -2}


# ---------------- Option chain ----------------
def chain_dataframe(chain):
    recs = []
    for r in chain:
        ce, pe = r["CE"], r["PE"]
        recs.append({
            "CE OI": _f(ce.get("openInterest")),
            "CE ChgOI": _f(ce.get("changeinOpenInterest")),
            "CE Vol": _f(ce.get("totalTradedVolume")),
            "CE IV": _f(ce.get("impliedVolatility")),
            "CE LTP": _f(ce.get("lastPrice")),
            "Strike": r["strike"],
            "PE LTP": _f(pe.get("lastPrice")),
            "PE IV": _f(pe.get("impliedVolatility")),
            "PE Vol": _f(pe.get("totalTradedVolume")),
            "PE ChgOI": _f(pe.get("changeinOpenInterest")),
            "PE OI": _f(pe.get("openInterest")),
        })
    return pd.DataFrame(recs)


def max_pain(df):
    if df.empty:
        return None
    strikes = df["Strike"].values
    best, best_k = None, None
    for k in strikes:
        pain = ((k - df["Strike"]).clip(lower=0) * df["CE OI"]).sum() + \
               ((df["Strike"] - k).clip(lower=0) * df["PE OI"]).sum()
        if best is None or pain < best:
            best, best_k = pain, k
    return float(best_k)


def analyze_chain(df, spot):
    if df.empty or not spot:
        return {}
    step = float(df["Strike"].diff().dropna().mode().iloc[0]) if len(df) > 2 else 50.0
    atm = float(df.iloc[(df["Strike"] - spot).abs().argsort().iloc[0]]["Strike"])
    near = df[(df["Strike"] >= atm - 10 * step) & (df["Strike"] <= atm + 10 * step)]
    tot_ce, tot_pe = df["CE OI"].sum(), df["PE OI"].sum()
    pcr = tot_pe / tot_ce if tot_ce else 0
    chg_pcr = near["PE ChgOI"].sum() / near["CE ChgOI"].sum() if near["CE ChgOI"].sum() > 0 else None
    res = float(near.loc[near["CE OI"].idxmax(), "Strike"]) if not near.empty else None
    sup = float(near.loc[near["PE OI"].idxmax(), "Strike"]) if not near.empty else None
    mp = max_pain(df)

    score, why = 0, []
    if pcr >= 1.2:
        score += 1; why.append(f"PCR {pcr:.2f} (puts zyada likhe gaye = support strong)")
    elif pcr <= 0.7:
        score -= 1; why.append(f"PCR {pcr:.2f} (calls zyada likhe gaye = resistance strong)")
    if chg_pcr is not None:
        if chg_pcr >= 1.3:
            score += 1; why.append(f"Aaj ka Change-in-OI PCR {chg_pcr:.2f} (put writing)")
        elif chg_pcr <= 0.7:
            score -= 1; why.append(f"Aaj ka Change-in-OI PCR {chg_pcr:.2f} (call writing)")
    if mp:
        if spot < mp - step:
            score += 1; why.append(f"Spot max pain ({mp:.0f}) se neeche")
        elif spot > mp + step:
            score -= 1; why.append(f"Spot max pain ({mp:.0f}) se upar")
    if res and sup:
        if (res - spot) < step and res > spot:
            why.append("Spot resistance ke bilkul paas")
        if (spot - sup) < step and sup < spot:
            why.append("Spot support ke bilkul paas")

    bias = "Bullish" if score >= 2 else "Bearish" if score <= -2 else "Sideways / Neutral"
    return {
        "atm": atm, "step": step, "pcr": pcr, "chg_pcr": chg_pcr, "resistance": res,
        "support": sup, "max_pain": mp, "score": score, "bias": bias, "why": why,
    }


def option_ideas(df, a):
    """Bias ke hisaab se kaunse strikes dekhne layak hain (watch list, advice nahi)."""
    if not a:
        return pd.DataFrame()
    atm, step = a["atm"], a["step"]
    rows = []

    def row(kind, strike, note):
        r = df[df["Strike"] == strike]
        if r.empty:
            return
        r = r.iloc[0]
        rows.append({
            "Type": kind, "Strike": strike,
            "LTP": r[f"{kind} LTP"], "IV": r[f"{kind} IV"],
            "OI": r[f"{kind} OI"], "Chg OI": r[f"{kind} ChgOI"], "Note": note,
        })

    if a["bias"] == "Bullish":
        row("CE", atm, "ATM Call (bullish view)")
        row("CE", atm + step, "1 strike OTM Call")
        row("PE", a["support"], "Support strike - yahan put writing hai")
    elif a["bias"] == "Bearish":
        row("PE", atm, "ATM Put (bearish view)")
        row("PE", atm - step, "1 strike OTM Put")
        row("CE", a["resistance"], "Resistance strike - yahan call writing hai")
    else:
        row("CE", a["resistance"], "Range ka upper end (resistance)")
        row("PE", a["support"], "Range ka lower end (support)")
        row("CE", atm, "ATM Call"); row("PE", atm, "ATM Put")
    return pd.DataFrame(rows)


# ---------------- Combined watchlist ----------------
def combined_watchlist(stocks_df, oi_df, news, fno_symbols, gadj=None):
    if stocks_df.empty:
        return pd.DataFrame()
    news_score, news_head = {}, {}
    for n in news:
        for sym in n.get("symbols", []):
            news_score[sym] = news_score.get(sym, 0) + max(-2, min(2, n["score"]))
            if sym not in news_head and n["sentiment"] != "Neutral":
                news_head[sym] = n["title"]
    oi_map = dict(zip(oi_df["Symbol"], oi_df["Buildup"])) if not oi_df.empty else {}

    out = []
    for _, r in stocks_df.iterrows():
        sym = r["Symbol"]
        ns = max(-3, min(3, news_score.get(sym, 0)))
        bu = oi_map.get(sym, "-")
        gd, gwhy = (gadj or {}).get(sym, (0, ""))
        total = r["TechScore"] + ns + BUILDUP_SCORE.get(bu, 0) + gd
        if total == 0:
            continue
        direction = "Bullish" if total > 0 else "Bearish"
        if total > 0:
            confirm = bool(r["RangePos"] >= 0.6 and r["LTP"] > r["Open"] and r["Chg%"] > 0)
        else:
            confirm = bool(r["RangePos"] <= 0.4 and r["LTP"] < r["Open"] and r["Chg%"] < 0)
        fno = sym in fno_symbols
        if fno:
            inst = "CE (Call) dekh sakte hain" if total > 0 else "PE (Put) dekh sakte hain"
        else:
            inst = "Cash: buy-side watch" if total > 0 else "Cash: avoid / exit watch"
        ref = r["Low"] if total > 0 else r["High"]
        out.append({
            "Symbol": sym, "LTP": r["LTP"], "Chg%": r["Chg%"], "Signal": direction,
            "Total Score": total, "Confirm": confirm, "Tech": r["TechScore"], "News": ns, "OI Buildup": bu,
            "F&O": "Yes" if fno else "No", "Instrument idea": inst,
            "Ref. SL level (day low/high)": ref,
            "Global": gd, "Reasons": "; ".join(x for x in (r["TechReason"], gwhy) if x),
            "Latest news": news_head.get(sym, ""),
        })
    df = pd.DataFrame(out)
    if df.empty:
        return df
    df["abs"] = df["Total Score"].abs()
    return df.sort_values(["abs", "Chg%"], ascending=[False, False]).drop(columns="abs")


# ================= Simple / friendly helpers =================
from datetime import datetime as _dt


def pick_expiry(expiries, min_days=3):
    """Sabse paas wali expiry jisme kam se kam `min_days` din bache hon (time decay se bachne ke liye)."""
    today = _dt.now().date()
    for e in expiries or []:
        try:
            d = _dt.strptime(e, "%d-%b-%Y").date()
        except ValueError:
            continue
        if (d - today).days >= min_days:
            return e
    return expiries[0] if expiries else None


def stars(score):
    a = abs(score)
    return "⭐⭐⭐" if a >= 7 else "⭐⭐" if a >= 4 else "⭐"


def trade_plan(row, bullish):
    """Cash/Futures ke liye entry, stop-loss, target (risk:reward 1:1.5 aur 1:2.5)."""
    ltp, hi, lo = row["LTP"], row["High"], row["Low"]
    if bullish:
        sl = max(lo, ltp * 0.975)
        risk = max(ltp - sl, ltp * 0.008)
        sl = ltp - risk
        return {"entry": ltp, "sl": sl, "t1": ltp + 1.5 * risk, "t2": ltp + 2.5 * risk,
                "trigger": hi, "risk_pct": risk / ltp * 100}
    sl = min(hi, ltp * 1.025)
    risk = max(sl - ltp, ltp * 0.008)
    sl = ltp + risk
    return {"entry": ltp, "sl": sl, "t1": ltp - 1.5 * risk, "t2": ltp - 2.5 * risk,
            "trigger": lo, "risk_pct": risk / ltp * 100}


def option_plan(cdf, spot, bullish):
    """ATM CE (bullish) ya ATM PE (bearish) ka premium plan. SL -30%, T1 +40%, T2 +80%."""
    if cdf is None or cdf.empty or not spot:
        return None
    atm = float(cdf.iloc[(cdf["Strike"] - spot).abs().argsort().iloc[0]]["Strike"])
    kind = "CE" if bullish else "PE"
    r = cdf[cdf["Strike"] == atm].iloc[0]
    prem = r[f"{kind} LTP"]
    if not prem:
        return None
    vol = r[f"{kind} Vol"]
    return {"kind": kind, "strike": atm, "premium": prem, "sl": prem * 0.7,
            "t1": prem * 1.4, "t2": prem * 1.8, "oi": r[f"{kind} OI"], "iv": r[f"{kind} IV"],
            "vol": vol, "liquid": bool(prem >= 5 and vol >= 500)}


def market_mood(indices, adv):
    """NIFTY change + advance/decline se simple mood."""
    n = next((i for i in indices if i.get("index") == "NIFTY 50"), {})
    chg = _f(n.get("percentChange"))
    a, d = _f((adv or {}).get("advances")), _f((adv or {}).get("declines"))
    breadth = a / (a + d) if (a + d) else 0.5
    if chg >= 0.3 and breadth >= 0.52:
        return "🟢 Positive", "Market upar hai aur zyada stocks badh rahe hain. Bullish setups ko preference.", 1
    if chg <= -0.3 and breadth <= 0.48:
        return "🔴 Negative", "Market neeche hai aur zyada stocks gir rahe hain. Bearish setups ko preference, buying me savdhani.", -1
    return "🟡 Mixed / Sideways", "Market ki koi clear direction nahi. Chhota quantity, jaldi profit book.", 0


def verdict(total):
    if total >= 5:
        return "🟢 Strong Bullish", "Upar jaane ke signals mazboot hain"
    if total >= 2:
        return "🟢 Halka Bullish", "Thoda positive, confirmation ka wait karein"
    if total <= -5:
        return "🔴 Strong Bearish", "Neeche jaane ke signals mazboot hain"
    if total <= -2:
        return "🔴 Halka Bearish", "Thoda negative, confirmation ka wait karein"
    return "⚪ Wait karo", "Abhi koi clear signal nahi - trade na lena bhi ek trade hai"


# ================= NIFTY / BANKNIFTY aaj ka trade =================
def index_trade_plan(an, cdf, spot, irow):
    """Index options ka plan: bias (option chain + index trend), levels, ATM option ka premium plan.
    irow = allIndices ki us index ki row (open/high/low/previousClose/percentChange)."""
    if not an or not spot:
        return None
    hi, lo = _f(irow.get("high")), _f(irow.get("low"))
    chg = _f(irow.get("percentChange"))
    rng = hi - lo
    pos = (spot - lo) / rng if rng > 0 else 0.5
    tscore, twhy = 0, []
    if chg >= 0.4:
        tscore += 1; twhy.append(f"Index aaj {chg:+.2f}% upar")
    elif chg <= -0.4:
        tscore -= 1; twhy.append(f"Index aaj {chg:+.2f}% neeche")
    if pos >= 0.7:
        tscore += 1; twhy.append("Day high ke paas band hua")
    elif pos <= 0.3:
        tscore -= 1; twhy.append("Day low ke paas band hua")
    total = an["score"] + tscore
    side = "CE" if total >= 2 else "PE" if total <= -2 else None
    bullish = side == "CE"
    step = an["step"]
    risk = max(rng * 0.5, spot * 0.003)

    def lvl(up):
        return {"sl": spot - risk if up else spot + risk,
                "t1": spot + 1.5 * risk if up else spot - 1.5 * risk,
                "t2": spot + 2.5 * risk if up else spot - 2.5 * risk}

    def opt(kind):
        r = cdf[cdf["Strike"] == an["atm"]]
        if r.empty:
            return None
        prem = _f(r.iloc[0][f"{kind} LTP"])
        if not prem:
            return None
        L = lvl(kind == "CE")
        # Delta ~0.5 maan kar index move se premium ka andaza
        est = lambda lv: max(prem * 0.1, prem + 0.5 * abs(lv - spot) * (1 if True else -1))
        return {"kind": kind, "strike": an["atm"], "premium": prem, "prem_sl": prem * 0.7,
                "prem_t1": prem * 1.4, "prem_t2": prem * 1.8, "iv": _f(r.iloc[0][f"{kind} IV"]),
                "idx": L}

    return {
        "spot": spot, "side": side, "total": total, "chg": chg,
        "why": an["why"] + twhy, "support": an["support"], "resistance": an["resistance"],
        "max_pain": an["max_pain"], "pcr": an["pcr"], "atm": an["atm"], "bias": an["bias"],
        "ce": opt("CE"), "pe": opt("PE"), "risk_pts": risk,
    }


# ================= Trade lena hai ya nahi (disclaimer) =================
from datetime import timezone as _tz, timedelta as _td


def ist_now():
    return _dt.now(_tz(_td(hours=5, minutes=30)))


def trade_call(score, bullish, mood_val, chg, is_open, now=None, kind="stock", global_val=0, confirm=True, chart=None, nifty_reg=None):
    """Return (code, label, reasons). code: GO / CAREFUL / WAIT / LATER.
    Sakht rules: 'GO' tabhi jab signal mazboot ho, poora market usi taraf ho, price direction confirm kare
    aur time sahi ho. Ye bhi rule-based hai - guarantee nahi."""
    now = now or ist_now()
    mins = now.hour * 60 + now.minute
    if now.weekday() >= 5 or not is_open:
        return "LATER", "🌙 Aaj nahi — ye plan agle trading din ke liye hai", [
            "Market abhi band hai, naya intraday trade nahi ho sakta.",
            "Kal 10 baje ke baad dekhein ki signal ab bhi wahi hai ya nahi, tabhi entry lein."]
    if mins < 10 * 60:
        return "WAIT", "⏳ Abhi mat lo — 10 baje ke baad dekhein", [
            "Shuru ke 30 minute price bahut hilta hai aur aksar ulta palat jata hai (jhoothe signal).",
            "10 baje tak market ki asli direction clear ho jati hai."]
    if mins >= 14 * 60 + 45:
        return "LATER", "🌙 Aaj naya intraday trade mat lo — kal ke liye rakhein", [
            "Market band hone me kam time bacha hai; naya trade ho to square-off ki jaldi rehti hai.",
            "Option me premium bhi tezi se ghat-ta hai."]
    reasons, bad = [], 0
    if abs(score) < 4:
        bad += 2; reasons.append("Signal kamzor hai (score 4 se kam) — aise trade aksar ulte jaate hain.")
    if mood_val == 0:
        bad += 1; reasons.append("Poore market ki direction clear nahi (mixed) — sirf bahut mazboot setup me hi trade lein.")
    elif (mood_val > 0) != bullish:
        bad += 2; reasons.append("Poora market is trade ke ulta chal raha hai — market ke khilaf trade mat lo.")
    if mood_val == 0 and global_val and ((global_val > 0) != bullish):
        bad += 1; reasons.append("US/global market bhi is trade ke ulta hai.")
    if not confirm:
        bad += 1; reasons.append("Price abhi apni direction ko confirm nahi kar raha (day high/low ya open ke hisaab se).")
    if abs(chg) >= 4:
        bad += 1; reasons.append("Stock pehle hi 4%+ bhaag chuka hai — peechhe bhaagna risky hai.")
    if kind == "option" and mins >= 14 * 60:
        bad += 2; reasons.append("Option me 2 baje ke baad time decay tez hota hai.")
    # --- chart padhai (60-din ke backtest se: VWAP + opening-range + Nifty ke saath = sabse behtar) ---
    if nifty_reg is not None and nifty_reg != 0 and (nifty_reg > 0) != bullish:
        bad += 2; reasons.append("Nifty aaj apne open se is trade ke ulta chal raha hai — backtest me aise trade zyada haare.")
    if chart is not None and not chart.get("ok", True):
        bad += 2
        reasons += [n for n in chart.get("notes", []) if n.startswith("❌")][:3] or ["Chart is trade ko confirm nahi karta."]
    if bad == 0:
        return "GO", "✅ Trade le sakte hain (SL ke saath)", [
            "Signal mazboot hai, poora market isi taraf hai aur price direction confirm kar raha hai.",
            "Phir bhi stop-loss zaroor lagayein."]
    if bad >= 2:
        return "WAIT", "⏳ Abhi trade mat lo", reasons
    return "CAREFUL", "⚠️ Savdhani — sirf bahut chhota quantity, ya na lein", reasons


# ================= Breakout (chart se) =================
def _sma(a, n):
    return float(sum(a[-n:]) / n) if len(a) >= n else None


def breakout_check(df, ltp=None):
    """Daily candles se breakout dhoondho. Return dict ya None."""
    if df is None or len(df) < 50:
        return None
    c, h, l, v = (list(map(float, df[k])) for k in ("close", "high", "low", "volume"))
    last = ltp if ltp else c[-1]
    res = max(h[-21:-1])                      # pichhle 20 din ka high = resistance
    base_lo = min(l[-15:])
    base_range = (max(h[-16:-1]) - base_lo) / max(h[-16:-1]) * 100
    ma20, ma50 = _sma(c, 20), _sma(c, 50)
    avg_vol = _sma(v[:-1], 20) or 1
    vol_ratio = v[-1] / avg_vol if avg_vol else 1
    dist = (last - res) / res * 100          # +ve = resistance ke upar
    trend_up = bool(ma20 and ma50 and last > ma20 > ma50)
    why, sc = [], 0
    if dist > 0.15:
        status = "Breakout ho gaya"
        sc += 3; why.append(f"Pichhle 20 din ka high ₹{res:,.2f} tod diya")
    elif dist >= -2:
        status = "Breakout ke kareeb"
        sc += 2; why.append(f"₹{res:,.2f} (20 din ka high) se sirf {abs(dist):.1f}% neeche")
    else:
        return None
    if trend_up:
        sc += 1; why.append("Trend upar: price 20-DMA aur 50-DMA dono ke upar")
    elif ma20 and last > ma20:
        why.append("Price 20-DMA ke upar")
    else:
        sc -= 1
    if vol_ratio >= 1.5:
        sc += 1; why.append(f"Volume avg se {vol_ratio:.1f}x — dum hai")
    elif vol_ratio < 0.8 and status == "Breakout ho gaya":
        sc -= 1; why.append("Volume kam hai — fake breakout ho sakta hai")
    if base_range <= 8:
        sc += 1; why.append(f"Pehle {base_range:.1f}% ki tang range me ruka tha (tight base)")
    entry = max(res * 1.002, last) if status == "Breakout ho gaya" else res * 1.002
    sl_floor = min(base_lo, ma20 or base_lo)
    sl = max(sl_floor, entry * 0.94)          # risk max ~6%
    sl = min(sl, entry * 0.985)               # kam se kam 1.5%
    risk = entry - sl
    return {"status": status, "score": sc, "res": res, "dist": dist, "vol_ratio": vol_ratio,
            "trend_up": trend_up, "ma20": ma20, "ma50": ma50, "entry": entry, "sl": sl,
            "t1": entry + 1.5 * risk, "t2": entry + 2.5 * risk, "risk_pct": risk / entry * 100,
            "why": why, "closes": c[-60:]}


# ================= US / Global market ka asar =================
IT_STOCKS = {"TCS", "INFY", "WIPRO", "HCLTECH", "TECHM", "LTIM", "PERSISTENT", "COFORGE", "MPHASIS", "OFSS",
             "LTTS", "KPITTECH", "TATAELXSI", "CYIENT"}
CRUDE_PRODUCERS = {"ONGC", "OIL", "RELIANCE"}
CRUDE_CONSUMERS = {"BPCL", "IOC", "HINDPETRO", "INDIGO", "ASIANPAINT", "BERGEPAINT", "PIDILITIND"}


def _gchg(g, name):
    return (g.get(name) or {}).get("chg")


def global_summary(g):
    """(score -2..+2, headline, detail). Score US indices + VIX se."""
    if not g:
        return 0, "🌍 US/Global data nahi mila", "Internet ya Yahoo Finance check karein."
    us = [c for c in (_gchg(g, "S&P 500"), _gchg(g, "Nasdaq")) if c is not None]
    avg = sum(us) / len(us) if us else 0
    score = 2 if avg >= 1.5 else 1 if avg >= 0.7 else -2 if avg <= -1.5 else -1 if avg <= -0.7 else 0
    vix, vchg = (g.get("US VIX") or {}).get("last"), _gchg(g, "US VIX")
    if vix is not None and (vix >= 25 or (vchg is not None and vchg >= 12)):
        score -= 1; vtxt = f" • US VIX {vix:.1f} (darr badh raha hai)"
    else:
        vtxt = f" • US VIX {vix:.1f}" if vix is not None else ""
    score = max(-2, min(2, score))
    if score >= 1:
        head = "🟢 US market majboot"
        det = "India me gap-up / positive shuruaat ke chances. IT aur private bank stocks ko support milta hai."
    elif score <= -1:
        head = "🔴 US market kamzor"
        det = "India me gap-down / dabav ke chances. Naye BUY me savdhani, SL tight rakhein."
    else:
        head = "🟡 US market flat / mila-jula"
        det = "Global se koi bada asar nahi, India ke apne signals par chalein."
    return score, f"{head} (S&P/Nasdaq avg {avg:+.2f}%){vtxt}", det


def global_adjust(symbol, g):
    """Stock ke liye global asar: (delta -1/0/+1, reason)."""
    if not g:
        return 0, ""
    nq = _gchg(g, "Nasdaq")
    crude = _gchg(g, "Brent crude")
    if symbol in IT_STOCKS and nq is not None:
        if nq >= 1:
            return 1, f"Global: Nasdaq {nq:+.1f}% (US tech) → IT ko support"
        if nq <= -1:
            return -1, f"Global: Nasdaq {nq:+.1f}% (US tech) → IT par dabav"
    if crude is not None:
        if symbol in CRUDE_PRODUCERS:
            if crude >= 2:
                return 1, f"Global: Crude {crude:+.1f}% → oil producers ko fayda"
            if crude <= -2:
                return -1, f"Global: Crude {crude:+.1f}% → oil producers par dabav"
        if symbol in CRUDE_CONSUMERS:
            if crude >= 2:
                return -1, f"Global: Crude {crude:+.1f}% → cost badhne se dabav"
            if crude <= -2:
                return 1, f"Global: Crude {crude:+.1f}% → cost ghatne se fayda"
    return 0, ""
