"""
NSE India se data lene wala client.
NSE ki website cookies maangti hai, isliye pehle homepage hit karke session banta hai,
phir API calls hoti hain. Agar 401/403 aaye to session dobara banta hai.
"""
import time
from datetime import datetime
from urllib.parse import quote

import requests

BASE = "https://www.nseindia.com"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9,hi;q=0.8",
    "Referer": "https://www.nseindia.com/",
    "Connection": "keep-alive",
}


class NSEClient:
    def __init__(self, timeout=12):
        self.timeout = timeout
        self.session = None
        self._new_session()

    def _new_session(self):
        s = requests.Session()
        s.headers.update(HEADERS)
        self.base = getattr(self, "base", BASE)
        try:
            r = s.get(BASE, timeout=self.timeout)
            # NSE kabhi .com se .in par redirect karta hai - jo final site mile wahi use karo
            final = r.url.split("/")[0:3]
            if len(final) == 3 and "nseindia" in final[2]:
                self.base = "/".join(final)
            s.headers["Referer"] = self.base + "/"
            s.get(self.base + "/option-chain", timeout=self.timeout)
        except requests.RequestException:
            pass
        self.session = s
        self.created = time.time()

    def get(self, path, params=None, retries=3):
        # Har 4 minute me cookies refresh
        if time.time() - self.created > 240:
            self._new_session()
        last_err = None
        for attempt in range(retries):
            try:
                r = self.session.get(self.base + path, params=params, timeout=self.timeout)
                if r.status_code in (401, 403) or not r.text.strip():
                    self._new_session()
                    time.sleep(1 + attempt)
                    continue
                r.raise_for_status()
                return r.json()
            except (requests.RequestException, ValueError) as e:
                last_err = e
                self._new_session()
                time.sleep(1 + attempt)
        raise RuntimeError(f"NSE se data nahi mila ({path}): {last_err}")

    # ---------- Market ----------
    def market_status(self):
        return self.get("/api/marketStatus")

    def all_indices(self):
        return self.get("/api/allIndices").get("data", [])

    def index_stocks(self, index_name="SECURITIES IN F&O"):
        """Kisi bhi index ke saare stocks ke live price (NIFTY 50, NIFTY 200, SECURITIES IN F&O...)."""
        rows = []
        try:
            # Naya NSE endpoint (Dec 2026)
            data = self.get("/api/NextApi/apiClient/marketWatchApi",
                            params={"functionName": "getIndicesData", "symbol": index_name}, retries=2)
            inner = data.get("data", {})
            rows = inner.get("data", []) if isinstance(inner, dict) else inner
            self.last_adv = inner.get("aduCount", {}) if isinstance(inner, dict) else {}
        except RuntimeError:
            pass
        if not rows:
            data = self.get("/api/equity-stockIndices", params={"index": index_name})
            rows = data.get("data", [])
            self.last_adv = data.get("advance", {})
        out = []
        for r in rows:
            if not r.get("symbol") or r.get("symbol") == index_name or r.get("priority") == 1:
                continue
            # companyName kabhi meta ke andar hota hai, kabhi bahar
            meta = r.get("meta") or {}
            r["companyName"] = r.get("companyName") or meta.get("companyName") or r["symbol"]
            r["industry"] = meta.get("industry", "")
            out.append(r)
        return out

    def oi_spurts(self):
        data = self.get("/api/live-analysis-oi-spurts-underlyings")
        return data.get("data", data if isinstance(data, list) else [])

    def corporate_announcements(self):
        data = self.get("/api/corporate-announcements", params={"index": "equities"})
        return data if isinstance(data, list) else data.get("data", [])

    # ---------- Option chain ----------
    def expiries(self, symbol):
        try:
            d = self.get("/api/option-chain-contract-info", params={"symbol": symbol})
            exp = d.get("expiryDates") or []
            if exp:
                return exp
        except RuntimeError:
            pass
        # Purana endpoint fallback
        d = self._old_chain(symbol)
        return d.get("records", {}).get("expiryDates", [])

    def _old_chain(self, symbol):
        is_index = symbol in INDEX_SYMBOLS
        path = "/api/option-chain-indices" if is_index else "/api/option-chain-equities"
        return self.get(path, params={"symbol": symbol})

    def option_chain(self, symbol, expiry=None):
        """Returns (underlying_value, expiry, list of rows {strike, CE:{...}, PE:{...}})."""
        is_index = symbol in INDEX_SYMBOLS
        if expiry is None:
            exps = self.expiries(symbol)
            expiry = exps[0] if exps else None
        rows, under = [], None
        try:
            d = self.get(
                "/api/option-chain-v3",
                params={"type": "Indices" if is_index else "Equity", "symbol": symbol, "expiry": expiry},
            )
            rec = d.get("records", {})
            under = rec.get("underlyingValue")
            rows = rec.get("data", []) or d.get("filtered", {}).get("data", [])
        except RuntimeError:
            rows = []
        if not rows:
            d = self._old_chain(symbol)
            rec = d.get("records", {})
            under = rec.get("underlyingValue")
            rows = [r for r in rec.get("data", []) if r.get("expiryDate") == expiry] or rec.get("data", [])
        out = []
        for r in rows:
            strike = r.get("strikePrice")
            if strike is None:
                continue
            out.append({"strike": float(strike), "CE": r.get("CE") or {}, "PE": r.get("PE") or {}})
        out.sort(key=lambda x: x["strike"])
        return under, expiry, out


INDEX_SYMBOLS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"}


def now_ist_str():
    return datetime.now().strftime("%d-%b-%Y %H:%M:%S")


# ---------------- Daily chart history (Yahoo Finance, free) ----------------
def fetch_history(symbols, rng="6mo", workers=8, timeout=8):
    """{symbol: DataFrame(open,high,low,close,volume)} - daily candles. Fail hone par symbol skip."""
    import pandas as pd
    from concurrent.futures import ThreadPoolExecutor

    def one(sym):
        try:
            ysym = quote(sym.replace("&", "&"), safe="-") + ".NS"
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{ysym}",
                             params={"range": rng, "interval": "1d"},
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout)
            res = r.json()["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            df = pd.DataFrame({k: q[k] for k in ("open", "high", "low", "close", "volume")})
            df = df.dropna(subset=["close", "high", "low"]).reset_index(drop=True)
            return sym, df
        except Exception:
            return sym, None

    out = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for sym, df in ex.map(one, list(symbols)):
            if df is not None and len(df) >= 40:
                out[sym] = df
    return out


# ---------------- US / Global markets (Yahoo Finance, free) ----------------
GLOBAL_SYMBOLS = {
    "S&P 500": "^GSPC", "Nasdaq": "^IXIC", "Dow": "^DJI", "US VIX": "^VIX",
    "S&P futures": "ES=F", "Nasdaq futures": "NQ=F",
    "Brent crude": "BZ=F", "USD/INR": "INR=X", "US 10Y yield": "^TNX", "Dollar index": "DX-Y.NYB",
    "Nikkei": "^N225", "Hang Seng": "^HSI", "Gold": "GC=F",
}


def fetch_global(timeout=8):
    """{name: {"last":, "chg":}} - pichhle 2 daily closes se change%. Fail hone par us naam ko skip."""
    from concurrent.futures import ThreadPoolExecutor

    def one(item):
        name, ysym = item
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(ysym, safe='')}",
                             params={"range": "5d", "interval": "1d"},
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout)
            c = [x for x in r.json()["chart"]["result"][0]["indicators"]["quote"][0]["close"] if x is not None]
            return name, {"last": float(c[-1]), "chg": (c[-1] / c[-2] - 1) * 100}
        except Exception:
            return name, None

    out = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        for name, v in ex.map(one, list(GLOBAL_SYMBOLS.items())):
            if v:
                out[name] = v
    return out
