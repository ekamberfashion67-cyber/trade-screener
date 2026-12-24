"""
INDIA STOCK SCREENER (Simple version)
Chalane ke liye: START_SCREENER.bat par double-click
"""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd
import streamlit as st

from nse_client import NSEClient, INDEX_SYMBOLS, fetch_history, fetch_global
import news as newsmod
import signals as sig
import journal as jr
import chartcheck as cc

st.set_page_config(page_title="Trade Screener", page_icon="📈", layout="wide")

st.markdown("""
<style>
.block-container {padding-top: 1.2rem;}
.big {font-size: 1.35rem; font-weight: 700;}
.muted {color: #6b7280; font-size: 0.9rem;}
.green {color: #0a8f3c; font-weight: 700;}
.red {color: #c62828; font-weight: 700;}
.plan td {padding: 2px 10px 2px 0;}
@media (max-width: 640px) {.block-container {padding: 0.6rem 0.6rem;} .big {font-size: 1.15rem;}}
</style>
""", unsafe_allow_html=True)


# ================= Data (cache) =================
@st.cache_resource
def client():
    return NSEClient()


@st.cache_data(ttl=30, show_spinner=False)
def load_indices():
    return client().all_indices()


@st.cache_data(ttl=60, show_spinner=False)
def load_market_open():
    try:
        ms = client().market_status().get("marketState", [])
        cm = next((m for m in ms if m.get("market") == "Capital Market"), {})
        return cm.get("marketStatus", "").lower() == "open", cm.get("tradeDate", "")
    except Exception:
        return False, ""


@st.cache_data(ttl=45, show_spinner=False)
def load_stocks(index_name):
    c = client()
    rows = c.index_stocks(index_name)
    return rows, getattr(c, "last_adv", {})


@st.cache_data(ttl=60, show_spinner=False)
def load_oi():
    try:
        return client().oi_spurts()
    except Exception:
        return []


@st.cache_data(ttl=150, show_spinner=False)
def load_news():
    items = newsmod.fetch_all_news()
    try:
        items += newsmod.announcements_to_news(client().corporate_announcements()[:150])
    except Exception:
        pass
    return items


@st.cache_data(ttl=900, show_spinner=False)
def load_expiries(symbol):
    return client().expiries(symbol)


@st.cache_data(ttl=120, show_spinner=False)
def load_chain(symbol, expiry):
    spot, exp, chain = client().option_chain(symbol, expiry)
    return spot, exp, sig.chain_dataframe(chain)


@st.cache_data(ttl=120, show_spinner=False)
def prefetch_chains(symbols):
    """Kai symbols ki option chain ek saath (parallel) laata hai - bahut tez."""
    c = client()

    def one(sym):
        try:
            exp = sig.pick_expiry(load_expiries(sym))
            if not exp:
                return sym, None
            spot, e, chain = c.option_chain(sym, exp)
            return sym, (spot, e, sig.chain_dataframe(chain))
        except Exception:
            return sym, None

    with ThreadPoolExecutor(max_workers=6) as ex:
        return dict(ex.map(one, symbols))


def chain_for(symbol):
    """Ek symbol ki chain (prefetch me aa chuki ho to turant)."""
    got = prefetch_chains((symbol,)).get(symbol)
    return got if got else (None, None, pd.DataFrame())


def money(x):
    return f"₹{x:,.2f}"


# ================= Sidebar =================
st.sidebar.markdown("## 📈 Trade Screener")
page = st.sidebar.radio(
    "Kya dekhna hai?",
    ["🏠 Aaj ke Trade Setups", "🚀 Breakout + Achi News", "🔍 Stock Check", "📈 NIFTY / BANKNIFTY Options",
     "📒 Mere Calls ka Result", "📰 Market News", "📚 Kaise use karein"],
)
st.sidebar.divider()
universe = st.sidebar.selectbox("Kaunse stocks scan karein?",
                                ["SECURITIES IN F&O", "NIFTY 50", "NIFTY 100", "NIFTY 200", "NIFTY 500"],
                                help="F&O = jin stocks me options milte hain (recommended)")
auto = st.sidebar.toggle("Auto refresh (market khula ho tab)", value=True)
interval = st.sidebar.select_slider("Kitni der me refresh", [30, 60, 120, 300], value=60,
                                    format_func=lambda s: f"{s} sec")
if st.sidebar.button("🔄 Abhi refresh karo"):
    st.cache_data.clear()
st.sidebar.caption("Data: NSE India + Moneycontrol, ET, Mint, Business Standard, Google News")


@st.cache_data(ttl=300, show_spinner=False)
def update_status():
    try:
        import updater
        return updater.local_version(), updater.remote_version()
    except Exception:
        return None, None


_lv, _rv = update_status()
if _lv and _rv and _lv != _rv:
    st.sidebar.warning(f"⬆️ Naya update hai (v{_rv}). Kaali window band karke START file dobara chalaiye.")
elif _lv:
    st.sidebar.caption(f"Version {_lv} • latest")

# ================= Header: market mood =================
is_open, trade_date = load_market_open()
try:
    idx = load_indices()
except Exception:
    idx = []

@st.cache_data(ttl=600, show_spinner=False)
def load_history(symbols):
    return fetch_history(symbols)


@st.cache_data(ttl=300, show_spinner=False)
def load_global():
    return fetch_global()


@st.cache_data(ttl=45, show_spinner=False)
def compute(universe, gkey=()):
    """Saari calculation ek baar - page badalne par dobara nahi hoti."""
    raw, adv = load_stocks(universe)
    stocks_df = sig.add_technical(sig.stocks_dataframe(raw))
    if not stocks_df.empty:
        stocks_df = stocks_df[stocks_df["Value(Cr)"] >= 2]
    if universe == "SECURITIES IN F&O":
        fno = {r["symbol"] for r in raw}
    else:
        try:
            fno = {r["symbol"] for r in load_stocks("SECURITIES IN F&O")[0]}
        except Exception:
            fno = set()
    price_map = dict(zip(stocks_df["Symbol"], stocks_df["Chg%"])) if not stocks_df.empty else {}
    oi_df = sig.oi_dataframe(load_oi(), price_map)
    news_items = newsmod.tag_news([dict(n) for n in load_news()], newsmod.build_name_index(raw))
    _g = {k: {"chg": v} for k, v in gkey}
    gadj = {sy: sig.global_adjust(sy, _g) for sy in stocks_df["Symbol"]} if not stocks_df.empty else {}
    wl = sig.combined_watchlist(stocks_df, oi_df, news_items, fno, gadj)
    return stocks_df, adv, fno, oi_df, news_items, wl


try:
    GL = load_global()
except Exception:
    GL = {}
g_score, g_head, g_detail = sig.global_summary(GL)

with st.spinner("NSE se data aa raha hai..."):
    try:
        stocks_df, adv, fno, oi_df, news_items, wl = compute(
            universe, tuple(sorted((k, v["chg"]) for k, v in GL.items())))
    except Exception as e:
        stocks_df, adv, fno = pd.DataFrame(), {}, set()
        oi_df, news_items, wl = pd.DataFrame(), [], pd.DataFrame()
        st.error(f"NSE se stocks ka data nahi mila. 1-2 minute baad '🔄 Abhi refresh karo' dabayein. ({e})")

mood, mood_txt, mood_val = sig.market_mood(idx, adv)
status = "🟢 Market khula hai" if is_open else f"⚫ Market band hai (data: {trade_date})"

st.caption(f"{mood} • {status} • Update: {datetime.now().strftime('%I:%M:%S %p')}")
with st.expander("📊 Index aur US market dekhein (click karein)", expanded=False):
    st.markdown(f"<div class='big'>Aaj ka mood: {mood}</div><div class='muted'>{mood_txt}</div>", unsafe_allow_html=True)
    top = st.columns(4)
    for col, name in zip(top, ["NIFTY 50", "NIFTY BANK", "NIFTY FIN SERVICE", "INDIA VIX"]):
        i = next((x for x in idx if x.get("index") == name), None)
        if i:
            col.metric(name.replace("NIFTY FIN SERVICE", "FINNIFTY"), f"{sig._f(i.get('last')):,.2f}",
                       f"{sig._f(i.get('percentChange')):+.2f}%",
                       delta_color="inverse" if name == "INDIA VIX" else "normal")
    st.markdown(f"**🌍 {g_head}**  \n<span class='muted'>{g_detail}</span>", unsafe_allow_html=True)
    _gc = st.columns(3)
    for _k, _n in enumerate(["S&P 500", "Nasdaq", "Dow", "Brent crude", "USD/INR", "US 10Y yield"]):
        if _n in GL:
            _gc[_k % 3].metric(_n, f"{GL[_n]['last']:,.2f}", f"{GL[_n]['chg']:+.2f}%",
                               delta_color="inverse" if _n in ("USD/INR", "US 10Y yield") else "normal")
    st.caption("Ye pichhle US/global close ke aankde hain. US market India ko aksar gap-up/gap-down se kholta hai. "
               "IT stocks Nasdaq se, oil stocks crude se jude hain.")
st.caption("⚠️ Rule-based signals hain, guarantee ya financial advice nahi. Har trade me stop-loss lagayein aur utna hi paisa "
           "lagayein jitna doobne par fark na pade.")
st.divider()


# ================= Trade lo / mat lo + alternatives =================
now_ist = sig.ist_now()



@st.cache_data(ttl=120, show_spinner=False)
def load_charts(symbols):
    return cc.fetch_intraday(list(symbols) + ["^NSEI"])


_chart_data = {}
nifty_reg = None
if is_open and wl is not None and not wl.empty:
    try:
        _cand = wl[wl["Total Score"].abs() >= 3].copy()
        _cand["_a"] = _cand["Total Score"].abs()
        _syms = tuple(sorted(_cand.sort_values("_a", ascending=False)["Symbol"].head(16)))
        if _syms:
            _chart_data = load_charts(_syms)
            nifty_reg = cc.nifty_regime(_chart_data.get("^NSEI"))
    except Exception:
        _chart_data = {}


def chart_of(sym, bull):
    df = _chart_data.get(sym)
    if df is None:
        return None
    try:
        return cc.read_chart(df, bull, load_history((sym,)).get(sym))
    except Exception:
        return None


def tcall(w, kind="stock"):
    bull = w["Signal"] == "Bullish"
    return sig.trade_call(w["Total Score"], bull, mood_val, w["Chg%"], is_open, now_ist, kind, global_val=g_score,
                          confirm=bool(w["Confirm"]), chart=chart_of(w["Symbol"], bull), nifty_reg=nifty_reg)


def go_alternatives(exclude=None, n=3):
    out = []
    if wl is None or wl.empty:
        return out
    for _, w in wl[wl["Total Score"].abs() >= 3].iterrows():
        if w["Symbol"] == exclude:
            continue
        code, _, _ = tcall(w)
        if code == "GO":
            out.append(w)
        if len(out) >= n:
            break
    return out


def verdict_box(code, label, reasons, exclude=None, swing_hint=True):
    box = {"GO": st.success, "CAREFUL": st.warning, "WAIT": st.warning, "LATER": st.info}[code]
    box(f"**{label}**\n" + "\n".join(f"- {r}" for r in reasons))
    if code in ("CAREFUL", "WAIT"):
        alts = go_alternatives(exclude)
        if alts:
            names = ", ".join(f"**{a['Symbol']}** ({'BUY/CE' if a['Signal'] == 'Bullish' else 'SELL/PE'})" for a in alts)
            st.markdown(f"👉 Ye trade abhi nahi, to in me se koi dekhein: {names}")
        else:
            st.caption("Abhi koi aur setup bhi 'Trade lo' level ka nahi. Na lena bhi ek trade hai.")
    elif code == "LATER" and swing_hint:
        st.caption("Aaj ke badle: **🚀 Breakout + Achi News** page par swing trades (kuch din hold) dekh sakte hain, "
                   "jinki entry kal bhi ho sakti hai.")


# ================= Card renderer =
def setup_card(w, srow, with_option=True):
    bull = w["Signal"] == "Bullish"
    p = sig.trade_plan(srow, bull)
    color = "green" if bull else "red"
    arrow = "▲ BUY side" if bull else "▼ SELL side"
    with st.container(border=True):
        st.markdown(
            f"<span class='big'>{w['Symbol']}</span> &nbsp; <span class='{color}'>{arrow}</span> "
            f"&nbsp; {sig.stars(w['Total Score'])}<br>"
            f"<span class='muted'>{srow['Company']}</span><br>"
            f"<b>{money(w['LTP'])}</b> <span class='{color}'>({w['Chg%']:+.2f}%)</span>",
            unsafe_allow_html=True)
        _c, _l, _r = tcall(w)
        verdict_box(_c, _l, _r, exclude=w["Symbol"])
        reasons = [r for r in str(w["Reasons"]).split("; ") if r][:3]
        if w["OI Buildup"] not in ("-", ""):
            reasons.append(f"F&O me {w['OI Buildup']}")
        if w["Latest news"]:
            reasons.append("News: " + w["Latest news"][:90])
        st.markdown("**Kyun?**\n" + "\n".join(f"- {r}" for r in reasons))
        _ch = chart_of(w["Symbol"], bull)
        if _ch:
            with st.expander("📈 Chart padhai — price kahan se kahan ja sakta hai", expanded=_c == "GO"):
                st.markdown("\n".join(f"- {n}" for n in _ch["notes"]))
        if bull:
            entry_txt = f"{money(p['entry'])} ke aas-paas (ya {money(p['trigger'])} todne par)"
        else:
            entry_txt = f"{money(p['entry'])} ke aas-paas (ya {money(p['trigger'])} todne par)"
        st.markdown(
            f"<table class='plan'><tr><td>🎯 Entry</td><td><b>{entry_txt}</b></td></tr>"
            f"<tr><td>🛑 Stop-loss</td><td><b>{money(p['sl'])}</b> ({p['risk_pct']:.1f}% risk)</td></tr>"
            f"<tr><td>✅ Target 1</td><td><b>{money(p['t1'])}</b></td></tr>"
            f"<tr><td>✅ Target 2</td><td><b>{money(p['t2'])}</b></td></tr></table>",
            unsafe_allow_html=True)
        if with_option and w["F&O"] == "Yes":
            spot, exp, cdf = chain_for(w["Symbol"])
            op = sig.option_plan(cdf, spot, bull)
            if op and not op.get("liquid", True):
                st.warning(f"⚠️ {w['Symbol']} ke is option me volume kam / premium bahut sasta hai — kharid-bech ka fark "
                           "(spread) zyada ho sakta hai. Is option se bacho; stock ya futures me dekhein.")
            elif op:
                st.markdown(
                    f"**Option idea:** {w['Symbol']} **{op['strike']:.0f} {op['kind']}** ({exp})  \n"
                    f"Premium ~{money(op['premium'])} • SL {money(op['sl'])} • "
                    f"T1 {money(op['t1'])} • T2 {money(op['t2'])}")
            else:
                st.caption("Option chain abhi nahi mili - broker app me ATM "
                           f"{'CE' if bull else 'PE'} dekhein.")
        elif w["F&O"] != "Yes":
            st.caption("Is stock me options nahi hain - sirf cash/delivery.")


# ================= NIFTY / BANKNIFTY card =================
def index_card(sym, chains):
    irow = next((x for x in idx if x.get("index") == ("NIFTY 50" if sym == "NIFTY" else "NIFTY BANK")), {})
    got = chains.get(sym)
    if not got or got[2].empty:
        with st.container(border=True):
            st.markdown(f"<span class='big'>{sym}</span>", unsafe_allow_html=True)
            st.caption("Option chain abhi nahi mili. 1-2 minute baad refresh karein.")
        return
    spot, exp, cdf = got
    an = sig.analyze_chain(cdf, spot)
    pl = sig.index_trade_plan(an, cdf, spot, irow)
    if not pl:
        return
    side = pl["side"]
    color = "green" if side == "CE" else "red" if side == "PE" else "muted"
    head = {"CE": "🟢 CALL (CE) side", "PE": "🔴 PUT (PE) side", None: "🟡 Abhi WAIT karo"}[side]
    with st.container(border=True):
        st.markdown(
            f"<span class='big'>{sym}</span> &nbsp; <span class='{color}'>{head}</span><br>"
            f"<b>{spot:,.2f}</b> ({pl['chg']:+.2f}%) • Expiry {exp}<br>"
            f"<span class='muted'>Range: <b>{pl['support']:,.0f}</b> (support) – <b>{pl['resistance']:,.0f}</b> "
            f"(resistance) • PCR {pl['pcr']:.2f} • Max Pain {pl['max_pain']:,.0f}</span>",
            unsafe_allow_html=True)
        if side:
            _c, _l, _r = sig.trade_call(pl["total"], side == "CE", mood_val, pl["chg"], is_open, now_ist, "option", global_val=g_score)
        else:
            _c, _l, _r = ("LATER", "🌙 Aaj nahi — agle trading din dekhein", ["Market band hai, signal mile-jule the."]) \
                if not is_open else ("WAIT", f"⏳ {sym} option me abhi trade mat lo",
                                     ["CE/PE dono taraf ke signals barabar hain — range ke bahar nikalne ka wait karein."])
        verdict_box(_c, _l, _r)
        if pl["why"]:
            st.markdown("**Kyun?**\n" + "\n".join(f"- {w}" for w in pl["why"][:4]))
        opt = pl["ce"] if side == "CE" else pl["pe"] if side == "PE" else None
        if opt:
            L = opt["idx"]
            st.markdown(
                f"<table class='plan'><tr><td>🎯 Option</td><td><b>{sym} {opt['strike']:.0f} {opt['kind']}</b> "
                f"(premium ~{money(opt['premium'])})</td></tr>"
                f"<tr><td>🛑 Premium SL</td><td><b>{money(opt['prem_sl'])}</b> (−30%)</td></tr>"
                f"<tr><td>✅ Premium Target</td><td><b>{money(opt['prem_t1'])}</b> / <b>{money(opt['prem_t2'])}</b></td></tr>"
                f"<tr><td>📍 Index SL</td><td><b>{L['sl']:,.0f}</b> (index is level ko tode to nikal jao)</td></tr>"
                f"<tr><td>📍 Index Target</td><td><b>{L['t1']:,.0f}</b> / <b>{L['t2']:,.0f}</b></td></tr></table>",
                unsafe_allow_html=True)
        else:
            st.info("Signals mile-jule hain, isliye abhi trade nahi. Neeche ke levels ka wait karein.")
        up = pl["resistance"]
        dn = pl["support"]
        st.markdown(
            f"**Kab kya?**  \n"
            f"🟢 {sym} **{up:,.0f} ke upar 15 min tike** → CE side dekhein  \n"
            f"🔴 {sym} **{dn:,.0f} ke neeche 15 min tike** → PE side dekhein  \n"
            f"⚪ In dono ke beech → range hai, trade na lena behtar")
        st.caption("Lot size aur exact premium Zerodha Kite me check kar lein. Premium ka SL/target andaza hai.")



# ================= Calls ka record + live result =================
@st.cache_data(ttl=3600, show_spinner=False)
def load_lots():
    return jr.fetch_lots()


def record_and_update():
    """Jo calls (GO / Savdhani) diye, unhe freeze karke journal me rakhta hai aur live price se result update karta hai."""
    today = now_ist.strftime("%Y-%m-%d")
    rows = jr.load()
    changed = False
    lots = load_lots() if is_open else {}
    srows = stocks_df.set_index("Symbol") if not stocks_df.empty else pd.DataFrame()
    if is_open:
        ic = prefetch_chains(("NIFTY", "BANKNIFTY"))
        for sym in ("NIFTY", "BANKNIFTY"):
            got = ic.get(sym)
            if not got or got[2].empty:
                continue
            spot, exp, cdf = got
            irow = next((x for x in idx if x.get("index") == ("NIFTY 50" if sym == "NIFTY" else "NIFTY BANK")), {})
            pl = sig.index_trade_plan(sig.analyze_chain(cdf, spot), cdf, spot, irow)
            if not pl or not pl["side"]:
                continue
            code, _, _ = sig.trade_call(pl["total"], pl["side"] == "CE", mood_val, pl["chg"], is_open, now_ist,
                                        "option", global_val=g_score)
            opt = pl["ce"] if pl["side"] == "CE" else pl["pe"]
            lot, approx = jr.lot_of(sym, lots)
            if code in ("GO", "CAREFUL") and opt and lot:
                changed |= jr.log_call(rows, date=today, symbol=sym, side=pl["side"], kind="index_opt", verdict=code,
                                       entry=opt["premium"], sl=opt["prem_sl"], t1=opt["prem_t1"], t2=opt["prem_t2"],
                                       qty=lot, extra={"strike": opt["strike"], "okind": opt["kind"], "expiry": exp,
                                                       "label": f"{sym} {opt['strike']:.0f} {opt['kind']}", "approx": approx,
                                                       "score": int(pl["total"]), "why": "; ".join(pl["why"])[:200]})
        if wl is not None and not wl.empty and not srows.empty:
            strong = wl[wl["Total Score"].abs() >= 3]
            picks = pd.concat([strong[strong["Signal"] == "Bullish"].head(4), strong[strong["Signal"] == "Bearish"].head(4)])
            need = tuple(sorted(set(w["Symbol"] for _, w in picks.iterrows() if w["F&O"] == "Yes")))
            if need:
                prefetch_chains(need)
            for _, w in picks.iterrows():
                sym, bull = w["Symbol"], w["Signal"] == "Bullish"
                if sym not in srows.index:
                    continue
                done = False
                if w["F&O"] == "Yes":
                    spot, exp, cdf = chain_for(sym)
                    op = sig.option_plan(cdf, spot, bull)
                    lot, approx = jr.lot_of(sym, lots)
                    if op and lot and op.get("liquid", True):
                        code, _, _ = tcall(w, "option")
                        if code in ("GO", "CAREFUL"):
                            changed |= jr.log_call(rows, date=today, symbol=sym, side=op["kind"], kind="stock_opt",
                                                   verdict=code, entry=op["premium"], sl=op["sl"], t1=op["t1"], t2=op["t2"],
                                                   qty=lot, extra={"strike": op["strike"], "okind": op["kind"], "expiry": exp,
                                                                   "label": f"{sym} {op['strike']:.0f} {op['kind']}",
                                                                   "approx": approx, "score": int(w["Total Score"]),
                                                                   "why": str(w["Reasons"])[:200]})
                        done = True
                if not done:
                    code, _, _ = tcall(w)
                    if code in ("GO", "CAREFUL"):
                        p = sig.trade_plan(srows.loc[sym], bull)
                        changed |= jr.log_call(rows, date=today, symbol=sym, side="BUY" if bull else "SELL", kind="stock",
                                               verdict=code, entry=p["entry"], sl=p["sl"], t1=p["t1"], t2=p["t2"],
                                               qty=jr.STOCK_QTY, extra={"label": f"{sym} {'BUY' if bull else 'SELL'}",
                                                      "score": int(w["Total Score"]), "why": str(w["Reasons"])[:200]})
    prices = {}
    if is_open:
        for r in rows:
            if r["status"] != "Open":
                continue
            if r["kind"] == "stock":
                if not srows.empty and r["symbol"] in srows.index:
                    prices[r["id"]] = float(srows.loc[r["symbol"], "LTP"])
            else:
                try:
                    _s, _e, cdf = chain_for(r["symbol"])
                    row = cdf[cdf["Strike"] == r["strike"]]
                    if not row.empty:
                        prices[r["id"]] = float(row.iloc[0][f"{r['okind']} LTP"])
                except Exception:
                    pass
    changed |= jr.update(rows, prices, is_open, today)
    if changed:
        jr.save(rows)


try:
    record_and_update()
except Exception:
    pass

# ================= Page 1: Setups =================
def index_code(sym, chains):
    """Index card ka verdict code (sorting ke liye)."""
    irow = next((x for x in idx if x.get("index") == ("NIFTY 50" if sym == "NIFTY" else "NIFTY BANK")), {})
    got = chains.get(sym)
    if not got or got[2].empty:
        return "WAIT", 0
    spot, exp, cdf = got
    pl = sig.index_trade_plan(sig.analyze_chain(cdf, spot), cdf, spot, irow)
    if not pl:
        return "WAIT", 0
    if pl["side"]:
        c, _, _ = sig.trade_call(pl["total"], pl["side"] == "CE", mood_val, pl["chg"], is_open, now_ist, "option", global_val=g_score)
        return c, abs(pl["total"])
    return ("LATER" if not is_open else "WAIT"), 0


if page.startswith("🏠"):
    st.header("🏠 Aaj ke Trade Setups")
    st.caption("Sabse upar wo trades jo abhi le sakte hain (✅). Savdhani / abhi mat lo wale neeche hain. "
               "⭐⭐⭐ = sabse strong. Option premium ka plan: SL −30%, Target +40% / +80%.")
    _ic = prefetch_chains(("NIFTY", "BANKNIFTY"))
    items = []   # (code, strength, kind, payload)
    for _sym in ("NIFTY", "BANKNIFTY"):
        _c, _sc = index_code(_sym, _ic)
        items.append((_c, _sc, "index", _sym))
    srows = stocks_df.set_index("Symbol") if not stocks_df.empty else pd.DataFrame()
    if wl.empty:
        st.info("Stocks ka koi strong setup abhi nahi mila. Market khulne ke 15-20 minute baad dobara dekhein.")
    else:
        n_cards = st.radio("Kitne stock setups dikhayein?", [4, 6, 10], horizontal=True, index=0)
        strong = wl[wl["Total Score"].abs() >= 3]
        pool = pd.concat([strong[strong["Signal"] == "Bullish"].head(n_cards),
                          strong[strong["Signal"] == "Bearish"].head(n_cards)])
        _need = tuple(sorted(set(w["Symbol"] for _, w in pool.iterrows() if w["F&O"] == "Yes")))
        if _need:
            prefetch_chains(_need)   # parallel: sab cards ki chain ek saath aa jaati hai
        for _, w in pool.iterrows():
            _c, _, _ = tcall(w)
            items.append((_c, abs(w["Total Score"]), "stock", w))

    def render_items(lst):
        cols = st.columns(2)
        for i, (_c, _sc, kind, pay) in enumerate(lst):
            with cols[i % 2]:
                if kind == "index":
                    index_card(pay, _ic)
                else:
                    setup_card(pay, srows.loc[pay["Symbol"]])

    go_items = sorted([it for it in items if it[0] == "GO"], key=lambda x: -x[1])
    order = {"CAREFUL": 0, "WAIT": 1, "LATER": 2}
    other_items = sorted([it for it in items if it[0] != "GO"], key=lambda x: (order.get(x[0], 3), -x[1]))

    st.subheader(f"✅ Trade lo — abhi le sakte hain ({len(go_items)})")
    if go_items:
        render_items(go_items)
    else:
        st.info("Abhi koi setup 'Trade lo' level ka nahi hai. Na lena bhi ek trade hai - neeche ke setups sirf dekhne ke liye hain.")
    st.divider()
    st.subheader(f"⚠️ Savdhani / ⏳ Abhi mat lo / 🌙 Aaj nahi ({len(other_items)})")
    st.caption("Ye setups abhi lene layak nahi hain. Inme se koi 'Trade lo' ban jaye to upar chala jayega.")
    if other_items:
        render_items(other_items)
    if not wl.empty:
        with st.expander("📋 Saare signals ki list (advanced)"):
            st.dataframe(wl, width="stretch", hide_index=True)

# ================= Page: Breakout + Good news =================
elif page.startswith("🚀"):
    st.header("🚀 Breakout + Achi News")
    st.caption("Daily chart dekh kar: jo stock pichhle 20 din ka high tod chuke hain ya todne wale hain, "
               "aur jinki news achhi hai. Ye swing/delivery trades hain (2-10 din). Guarantee nahi.")
    if stocks_df.empty:
        st.info("Data abhi nahi aaya. Refresh karein.")
    else:
        # --- achhi news map ---
        good = {}
        for n in news_items:
            if n.get("sentiment") == "Bullish":
                for sym in n.get("symbols", []):
                    good.setdefault(sym, n)
        sd = stocks_df.set_index("Symbol")
        cand = stocks_df[(stocks_df["From52WH%"] >= -10) & (stocks_df["Chg%"] >= -0.5) & (stocks_df["Value(Cr)"] >= 5)]
        cand = cand.sort_values("From52WH%", ascending=False).head(40)
        syms = list(dict.fromkeys(list(cand["Symbol"]) + [x for x in good if x in sd.index and sd.loc[x, "Chg%"] >= 0][:15]))
        with st.spinner("Charts check ho rahe hain (pehli baar 10-20 second lagte hain)..."):
            hist = load_history(tuple(sorted(syms)))
        if not hist:
            st.warning("Chart data (Yahoo Finance) abhi nahi mila — internet check karein ya thodi der baad refresh karein.")
        found = []
        for sym, df in hist.items():
            if sym not in sd.index:
                continue
            b = sig.breakout_check(df, float(sd.loc[sym, "LTP"]))
            if b:
                b["sym"] = sym
                b["rank"] = b["score"] + (1.5 if sym in good else 0)
                found.append(b)
        found.sort(key=lambda x: -x["rank"])
        st.subheader("📈 Breakout wale stocks")
        if not found:
            st.info("Abhi koi clear breakout nahi mila. Market me jab stocks apne high ke paas jaate hain tab yahan dikhte hain.")
        n_show = st.radio("Kitne dikhayein?", [4, 8, 12], horizontal=True, index=0)
        cols = st.columns(2)
        for i, b in enumerate(found[:n_show]):
            sym = b["sym"]
            row = sd.loc[sym]
            with cols[i % 2]:
                with st.container(border=True):
                    fire = " 🔥 achhi news bhi" if sym in good else ""
                    st.markdown(
                        f"<span class='big'>{sym}</span> &nbsp; <span class='green'>▲ {b['status']}</span>{fire}<br>"
                        f"<span class='muted'>{row['Company']}</span><br>"
                        f"<b>{money(row['LTP'])}</b> <span class='{'green' if row['Chg%'] >= 0 else 'red'}'>({row['Chg%']:+.2f}%)</span>",
                        unsafe_allow_html=True)
                    _c, _l, _r = sig.trade_call(b["score"], True, mood_val, row["Chg%"], is_open, now_ist, global_val=g_score)
                    verdict_box(_c, _l, _r, exclude=sym, swing_hint=False)
                    if _c == "LATER":
                        st.caption("Ye swing trade hai, isliye neeche ki entry shart agle din bhi kaam karegi.")
                    st.markdown("**Chart me kya dikha?**\n" + "\n".join(f"- {w}" for w in b["why"]))
                    if sym in good:
                        st.markdown(f"**📰 News:** {good[sym]['title'][:140]}")
                    st.markdown(
                        f"<table class='plan'><tr><td>🎯 Entry</td><td><b>{money(b['entry'])}</b> ke upar (volume ke saath)</td></tr>"
                        f"<tr><td>🛑 Stop-loss</td><td><b>{money(b['sl'])}</b> ({b['risk_pct']:.1f}% risk) - daily close is se neeche to nikal jao</td></tr>"
                        f"<tr><td>✅ Target 1</td><td><b>{money(b['t1'])}</b></td></tr>"
                        f"<tr><td>✅ Target 2</td><td><b>{money(b['t2'])}</b></td></tr></table>",
                        unsafe_allow_html=True)
                    st.line_chart(pd.Series(b["closes"], name="Close"), height=110)
                    st.caption("Fake breakout se bachne ke liye: daily close resistance ke upar ho tab hi pakka maanein.")
        st.divider()
        st.subheader("📰 Achi news wale stocks")
        rows = []
        for sym, n in good.items():
            if sym in sd.index:
                r = sd.loc[sym]
                rows.append({"Stock": sym, "Price": r["LTP"], "Aaj %": r["Chg%"], "Tech score": r["TechScore"],
                             "Breakout?": "✅" if any(f["sym"] == sym for f in found) else "",
                             "News": n["title"][:110]})
        if rows:
            ndf = pd.DataFrame(rows).sort_values(["Breakout?", "Tech score", "Aaj %"], ascending=False)
            st.dataframe(ndf, width="stretch", hide_index=True)
            st.caption("Achi news aur chart (Tech score + / Breakout ✅) dono saath ho to setup zyada bharosemand hai. "
                       "Sirf news par kabhi trade na lein - price ne already move kar liya ho sakta hai.")
        else:
            st.info("Abhi tracked stocks me koi clearly achi news nahi mili.")

# ================= Page 2: Stock check =================
elif page.startswith("🔍"):
    st.header("🔍 Stock Check")
    st.caption("Stock ka naam chuniye - uski poori report ek jagah.")
    if stocks_df.empty:
        st.info("Data nahi hai.")
    else:
        opts = sorted(stocks_df["Symbol"] + " — " + stocks_df["Company"])
        pick = st.selectbox("Stock chuniye (type karke search karein)", opts, index=None,
                            placeholder="jaise RELIANCE, TATAMOTORS, SBIN...")
        if pick:
            sym = pick.split(" — ")[0]
            srow = stocks_df.set_index("Symbol").loc[sym]
            wrow = wl[wl["Symbol"] == sym]
            total = int(wrow["Total Score"].iloc[0]) if not wrow.empty else 0
            news_s = int(wrow["News"].iloc[0]) if not wrow.empty else 0
            bu = oi_df.set_index("Symbol")["Buildup"].get(sym, "-") if not oi_df.empty else "-"
            v_title, v_txt = sig.verdict(total)

            a, b = st.columns([1, 1.4])
            with a:
                st.markdown(f"<div class='big'>{sym}</div><div class='muted'>{srow['Company']}</div>",
                            unsafe_allow_html=True)
                st.metric("Abhi ka price", money(srow["LTP"]), f"{srow['Chg%']:+.2f}%")
                st.markdown(f"### {v_title}\n{v_txt}  \n**Total score: {total:+d}** (−10 se +10)")
            with b:
                st.markdown("**Score kaise bana:**")
                st.markdown(
                    f"- 📊 Chart/Price: **{int(srow['TechScore']):+d}** — {srow['TechReason'] or 'koi khaas move nahi'}\n"
                    f"- 📰 News: **{news_s:+d}**\n"
                    f"- 🔥 F&O data: **{bu}**\n"
                    f"- 📅 Aaj ki range: {money(srow['Low'])} – {money(srow['High'])}\n"
                    f"- 📆 Saal ka high se {srow['From52WH%']:+.1f}% • 30 din me {srow['30D%']:+.1f}%")
            if abs(total) >= 2:
                setup_card(wrow.iloc[0], srow, with_option=True)
            if sym in fno:
                spot, exp, cdf = chain_for(sym)
                an = sig.analyze_chain(cdf, spot)
                if an:
                    st.markdown(f"#### Option chain ({exp})")
                    m = st.columns(4)
                    m[0].metric("Support (yahan ruk sakta hai)", f"{an['support']:,.0f}" if an["support"] else "-")
                    m[1].metric("Resistance (yahan ruk sakta hai)", f"{an['resistance']:,.0f}" if an["resistance"] else "-")
                    m[2].metric("PCR", f"{an['pcr']:.2f}")
                    m[3].metric("Option bias", an["bias"])
            st.markdown("#### 📰 Is stock ki news")
            sn = [n for n in news_items if sym in n.get("symbols", [])][:10]
            if not sn:
                st.caption("Abhi koi news nahi mili.")
            for n in sn:
                icon = {"Bullish": "🟢", "Bearish": "🔴"}.get(n["sentiment"], "⚪")
                t = n["time"].strftime("%d-%b %I:%M %p") if n["time"] else ""
                st.markdown(f"{icon} {n['title']}  \n<small>{t} • {n['source']}</small>", unsafe_allow_html=True)

# ================= Page 3: Index options =================
elif page.startswith("📈"):
    st.header("📈 NIFTY / BANKNIFTY Options")
    sym = st.radio("Index", ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"], horizontal=True)
    try:
        exps = load_expiries(sym)
    except Exception:
        exps = []
    default = sig.pick_expiry(exps)
    exp = st.selectbox("Expiry", exps, index=exps.index(default) if default in exps else 0) if exps else None
    st.caption("Tip: jis expiry me 3 din se kam bache hon, us option ka premium bahut tezi se ghat-ta hai.")
    if exp:
        try:
            spot, _, cdf = load_chain(sym, exp)
            an = sig.analyze_chain(cdf, spot)
        except Exception as e:
            spot, cdf, an = None, pd.DataFrame(), {}
            st.error(f"Option chain nahi mili: {e}")
        if an:
            bull = an["bias"] == "Bullish"
            bear = an["bias"] == "Bearish"
            st.markdown(
                f"<div class='big'>{sym}: {spot:,.2f} &nbsp; → &nbsp; "
                f"{'🟢 Bullish' if bull else '🔴 Bearish' if bear else '🟡 Sideways'}</div>"
                f"<div class='muted'>Expected range: <b>{an['support']:,.0f}</b> (support) se "
                f"<b>{an['resistance']:,.0f}</b> (resistance) • Max Pain {an['max_pain']:,.0f} • PCR {an['pcr']:.2f}</div>",
                unsafe_allow_html=True)
            st.markdown("**Kyun?** " + " • ".join(an["why"]) if an["why"] else "")
            c1, c2 = st.columns(2)
            for col, b_side in ((c1, True), (c2, False)):
                op = sig.option_plan(cdf, spot, b_side)
                if not op:
                    continue
                good = (b_side and not bear) or (not b_side and not bull)
                with col.container(border=True):
                    st.markdown(f"### {'🟢 Upar ke liye' if b_side else '🔴 Neeche ke liye'}: "
                                f"{sym} {op['strike']:.0f} {op['kind']}")
                    st.markdown(
                        f"Premium **{money(op['premium'])}**  \n🛑 SL **{money(op['sl'])}** • "
                        f"✅ T1 **{money(op['t1'])}** • ✅ T2 **{money(op['t2'])}**")
                    if good:
                        st.success("Bias ke saath match karta hai")
                    else:
                        st.error("Bias ke ulta - avoid karein")
            near = cdf[(cdf["Strike"] >= an["atm"] - 8 * an["step"]) & (cdf["Strike"] <= an["atm"] + 8 * an["step"])]
            st.markdown("**Kahan kitne options likhe gaye (OI)** — sabse lamba laal bar = resistance, "
                        "sabse lamba hara bar = support")
            st.bar_chart(near.set_index("Strike")[["CE OI", "PE OI"]], color=["#c62828", "#0a8f3c"])
            with st.expander("Poori option chain (advanced)"):
                st.dataframe(near, width="stretch", hide_index=True)

# ================= Page: Calls ka Result =================
elif page.startswith("📒"):
    st.header("📒 Mere Calls ka Result")
    st.caption("Jo calls screener ne diye (✅ Trade lo / ⚠️ Savdhani), unka result. Entry, SL aur target call dene ke "
               "samay ke hi rehte hain. F&O me **1 lot** aur normal stock me **100 qty** ka profit/loss. "
               "Ye paper result hai, asli trade nahi.")
    rows = jr.load()
    only_go = st.radio("Kaun se calls?", ["Sab calls", "Sirf ✅ Trade lo (GO)"], horizontal=True)
    if only_go.startswith("Sirf"):
        rows = [r for r in rows if r["verdict"] == "GO"]
    if not rows:
        st.info("Abhi koi call record nahi hua. Market ke time (9:15-3:30) app khula rakhein - jaise hi screener "
                "'Trade lo' ya 'Savdhani' call dega, yahan judta jayega.")
    else:
        pn = [jr.pnl(r) for r in rows]
        wins = sum(1 for r, p in zip(rows, pn) if r["status"] != "Open" and p > 0)
        loss = sum(1 for r, p in zip(rows, pn) if r["status"] != "Open" and p < 0)
        opn = sum(1 for r in rows if r["status"] == "Open")
        m = st.columns(5)
        m[0].metric("Total calls", len(rows))
        m[1].metric("Profit me", wins)
        m[2].metric("Loss me", loss)
        m[3].metric("Abhi chal rahe", opn)
        m[4].metric("Kul P&L", f"₹{sum(pn):+,.0f}")
        tbl = pd.DataFrame([{
            "Din": r["date"], "Time": r["time"], "Call": r.get("label", r["symbol"]),
            "Type": f"Stock {r['qty']} qty" if r["kind"] == "stock" else f"Option 1 lot ({r['qty']})",
            "Entry": round(r["entry"], 2), "SL": round(r["sl"], 2), "Target": round(r["t1"], 2),
            "Abhi/Exit": round(r["exit"] if r["exit"] is not None else r["last"], 2),
            "Status": r["status"], "P&L ₹": round(p), "Verdict": "GO" if r["verdict"] == "GO" else "Savdhani",
        } for r, p in zip(reversed(rows), reversed(pn))])
        st.dataframe(tbl, width="stretch", hide_index=True)
        if any(r.get("approx") for r in rows):
            st.caption("⚠️ Kuch calls me lot size andaza hai (NSE se nahi mila). Zerodha me lot size confirm karein.")
        st.download_button("⬇️ Result CSV download karein", tbl.to_csv(index=False).encode("utf-8"),
                           file_name="calls_result.csv", mime="text/csv")
    st.caption("ℹ️ Record aur result tabhi update hote hain jab market time me app ka tab khula ho. "
               "Server restart ya naya update aane par ye list saaf ho sakti hai - isliye CSV download karke rakh lein. "
               "Target = Target 1 maana gaya hai. SL aur target ek hi refresh me dono chhoo lein to SL maana jata hai.")
    with st.expander("🗑️ Saaf karein"):
        if st.checkbox("Haan, poori list delete karni hai") and st.button("Delete karo"):
            jr.save([])
            st.rerun()

# ================= Page 4: News =================
elif page.startswith("📰"):
    st.header("📰 Market News")
    c1, c2 = st.columns([1, 2])
    which = c1.radio("Dikhao", ["Sab", "🟢 Achhi news", "🔴 Buri news"], horizontal=True)
    q = c2.text_input("Search (stock ka naam)", placeholder="jaise Tata, Reliance, SBIN")
    shown = 0
    for n in news_items:
        if which.startswith("🟢") and n["sentiment"] != "Bullish":
            continue
        if which.startswith("🔴") and n["sentiment"] != "Bearish":
            continue
        if q and q.lower() not in (n["title"] + " " + " ".join(n.get("symbols", []))).lower():
            continue
        icon = {"Bullish": "🟢", "Bearish": "🔴"}.get(n["sentiment"], "⚪")
        t = n["time"].strftime("%d-%b %I:%M %p") if n["time"] else ""
        tags = " ".join(f"`{s}`" for s in n.get("symbols", []))
        link = f" — [padhein]({n['link']})" if n.get("link") else ""
        st.markdown(f"{icon} **{n['title']}**{link}  \n<small>{t} • {n['source']}</small> {tags}",
                    unsafe_allow_html=True)
        shown += 1
        if shown >= 150:
            break
    if shown == 0:
        st.info("Koi news nahi mili.")

# ================= Page 5: Help =================
else:
    st.header("📚 Kaise use karein")
    st.markdown("""
**Roz ka simple routine**
1. **9:30 baje ke baad** screener kholiye (pehle 15 minute market bahut hilta hai).
2. Mood aur index dekhne ho to upar "📊 Index aur US market dekhein" par click karein. 🟢 ho to BUY side, 🔴 ho to SELL side setups ko pehle dekhein.
3. **🏠 Aaj ke Trade Setups** me ⭐⭐⭐ wale cards dekhiye.
4. Card me likha **Entry, Stop-loss, Target** note kijiye. Option chahiye to card ka **Option idea** dekhiye.
5. Trade lene se pehle **🔍 Stock Check** me us stock ki news aur support/resistance ek baar dekh lijiye.
6. Trade lete hi broker app me **stop-loss order** laga dijiye.

**Trade lena hai ya nahi?**
Har card ke upar ek box aata hai: ✅ Trade le sakte hain • ⚠️ Savdhani • ⏳ Abhi mat lo • 🌙 Aaj nahi (kal ke liye).
Agar wo trade aaj nahi ho sakta, to usi box me dusre 'Trade lo' setups ke naam dikhte hain.
**🚀 Breakout + Achi News** page chart dekh kar breakout wale stocks aur achi news wale stocks dikhata hai (swing trades).

**Shabdon ka matlab**
- **CE (Call):** price upar jaane par fayda • **PE (Put):** price neeche jaane par fayda
- **ATM strike:** jo strike abhi ke price ke sabse paas ho
- **Stop-loss:** jahan galat saabit hone par nikal jaana hai
- **Support / Resistance:** jahan price girte/chadhte hue aksar ruk jaata hai
- **Long Buildup:** log upar ke liye position bana rahe hain • **Short Buildup:** neeche ke liye
- **PCR:** 1.2 se upar = bullish jhukav, 0.7 se neeche = bearish jhukav

**Mobile par kaise chalayein**
1. Ye screener online chalta hai: mobile ya laptop ke browser me apna screener ka link kholiye. Laptop on rakhna zaroori nahi.
2. Chrome menu (⋮) → **Add to Home screen**. Phone par app jaisa icon ban jayega.
3. Kaafi der koi na khole to app so jata hai - "Wake up" dabane par 30-60 second me chalu hota hai.
4. Screener dekhkar trade **Zerodha Kite app** me khud lein (screener order nahi lagata).

**📒 Mere Calls ka Result**
Screener ne jo calls diye, unka 1 lot (F&O) ya 100 qty (stock) ka paper profit/loss yahan dikhta hai. Market time me app ka tab khula rakhein.

**Zaroori niyam**
- Ek trade me apni kul capital ka 1–2% se zyada risk mat lijiye.
- Option kharidne par premium roz ghat-ta hai — target na aaye to time par nikal jaiye.
- Expiry ke din (aur 1-2 din pehle) options me bahut risk hota hai.
- Pehle 2 hafte **paper trading** kijiye (sirf note kijiye, asli paisa nahi) aur dekhiye signals kitne sahi aate hain.
""")

# ================= Auto refresh =================
if auto and is_open:
    time.sleep(interval)
    st.rerun()
