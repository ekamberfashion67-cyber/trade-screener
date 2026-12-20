"""
Market news: kai websites ke RSS feeds + NSE corporate announcements.
Har headline ko simple keyword rules se Bullish / Bearish / Neutral tag kiya jata hai
aur stock ke naam / symbol se match karke us stock se joda jata hai.
"""
import re
import html
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone, timedelta

import requests
from concurrent.futures import ThreadPoolExecutor

IST = timezone(timedelta(hours=5, minutes=30))

RSS_FEEDS = {
    "Moneycontrol - Market Reports": "https://www.moneycontrol.com/rss/marketreports.xml",
    "Moneycontrol - Buzzing Stocks": "https://www.moneycontrol.com/rss/buzzingstocks.xml",
    "Moneycontrol - Business": "https://www.moneycontrol.com/rss/business.xml",
    "ET Markets - Stocks": "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms",
    "ET Markets": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "Livemint - Markets": "https://www.livemint.com/rss/markets",
    "Business Standard - Markets": "https://www.business-standard.com/rss/markets-106.rss",
    "Google News - NSE stocks": "https://news.google.com/rss/search?q=NSE+stock+shares&hl=en-IN&gl=IN&ceid=IN:en",
    "Google News - Nifty": "https://news.google.com/rss/search?q=Nifty+Sensex+today&hl=en-IN&gl=IN&ceid=IN:en",
}

BULLISH = [
    "bags order", "wins order", "order win", "new order", "secures", "contract worth", "record high",
    "all-time high", "rallies", "rally", "surges", "jumps", "soars", "gains", "rises", "climbs",
    "upgrade", "upgraded", "buy rating", "target raised", "outperform", "beats estimate", "beat estimates",
    "profit rises", "profit jumps", "net profit up", "revenue up", "strong results", "robust",
    "buyback", "bonus", "dividend", "stock split", "approval", "approves", "usfda nod", "nod",
    "acquire", "acquisition", "partnership", "expansion", "capacity addition", "breakout", "52-week high",
    "stake buy", "raises stake", "fii buying", "block deal buy",
]
BEARISH = [
    "falls", "fall", "drops", "slumps", "plunges", "tanks", "crashes", "declines", "slides", "sinks",
    "downgrade", "downgraded", "sell rating", "target cut", "underperform", "misses estimate", "miss",
    "loss widens", "net loss", "profit falls", "profit declines", "weak results", "margin pressure",
    "penalty", "fine", "sebi order", "sebi bans", "raid", "probe", "fraud", "default", "resigns",
    "resignation", "pledge", "warning letter", "import alert", "strike", "shutdown", "52-week low",
    "stake sale", "offloads", "block deal sell", "fii selling", "recall",
]


def _clean(text):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def sentiment(text):
    t = " " + text.lower() + " "
    b = sum(1 for w in BULLISH if f" {w}" in t)
    s = sum(1 for w in BEARISH if f" {w}" in t)
    score = b - s
    if score > 0:
        return "Bullish", score
    if score < 0:
        return "Bearish", score
    return "Neutral", 0


def _parse_date(s):
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(IST)
    except (TypeError, ValueError):
        pass
    for fmt in ("%d-%b-%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            d = datetime.strptime(s, fmt)
            return d.replace(tzinfo=IST) if d.tzinfo is None else d.astimezone(IST)
        except ValueError:
            continue
    return None


def fetch_feed(name, url, timeout=6):
    items = []
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        root = ET.fromstring(r.content)
    except Exception:
        return items
    for it in root.iter("item"):
        title = _clean(it.findtext("title"))
        if not title:
            continue
        desc = _clean(it.findtext("description"))[:300]
        items.append({
            "time": _parse_date(it.findtext("pubDate")),
            "source": name,
            "title": title,
            "summary": desc,
            "link": (it.findtext("link") or "").strip(),
        })
    return items


def fetch_all_news(feeds=None):
    feeds = feeds or RSS_FEEDS
    out = []
    with ThreadPoolExecutor(max_workers=len(feeds)) as ex:
        for res in ex.map(lambda kv: fetch_feed(*kv), feeds.items()):
            out.extend(res)
    seen, uniq = set(), []
    for n in out:
        key = n["title"].lower()[:90]
        if key in seen:
            continue
        seen.add(key)
        n["sentiment"], n["score"] = sentiment(n["title"] + " " + n["summary"])
        uniq.append(n)
    uniq.sort(key=lambda x: x["time"] or datetime(1970, 1, 1, tzinfo=IST), reverse=True)
    return uniq


def announcements_to_news(ann):
    out = []
    for a in ann or []:
        sym = a.get("symbol", "")
        subj = _clean(a.get("desc") or a.get("subject") or "")
        text = _clean(a.get("attchmntText") or "")[:300]
        title = f"{sym}: {subj}"
        sent, score = sentiment(subj + " " + text)
        out.append({
            "time": _parse_date(a.get("an_dt") or a.get("sort_date")),
            "source": "NSE Announcement",
            "title": title,
            "summary": text,
            "link": a.get("attchmntFile", ""),
            "sentiment": sent,
            "score": score,
            "symbols": [sym] if sym else [],
        })
    return out


# Company naam me se ye shabd hata kar matching karte hain
_STOP = {"limited", "ltd", "ltd.", "india", "industries", "the", "and", "&", "company", "corporation",
         "of", "co", "co.", "bank", "services", "enterprises", "holdings", "finance", "financial"}


ALIASES = {
    "SBIN": ["State Bank", "SBI"], "HDFCBANK": ["HDFC Bank"], "ICICIBANK": ["ICICI Bank"],
    "KOTAKBANK": ["Kotak Mahindra Bank", "Kotak Bank"], "AXISBANK": ["Axis Bank"], "M&M": ["Mahindra & Mahindra", "M&M"],
    "BAJFINANCE": ["Bajaj Finance"], "BAJAJFINSV": ["Bajaj Finserv"], "BAJAJ-AUTO": ["Bajaj Auto"],
    "TATAMOTORS": ["Tata Motors"], "TMPV": ["Tata Motors"], "TATASTEEL": ["Tata Steel"], "TCS": ["TCS"],
    "LT": ["Larsen", "L&T"], "MARUTI": ["Maruti"], "HINDUNILVR": ["HUL", "Hindustan Unilever"],
    "BHARTIARTL": ["Airtel"], "INFY": ["Infosys"], "HCLTECH": ["HCL Tech"], "ADANIENT": ["Adani Enterprises"],
    "ADANIPORTS": ["Adani Ports"], "POWERGRID": ["Power Grid"], "COALINDIA": ["Coal India"], "ONGC": ["ONGC"],
    "NTPC": ["NTPC"], "ITC": ["ITC"], "RELIANCE": ["Reliance Industries", "RIL"], "PAYTM": ["Paytm"],
    "ZOMATO": ["Zomato", "Eternal"], "ETERNAL": ["Zomato", "Eternal"], "POLICYBZR": ["Policybazaar", "PB Fintech"],
}


def build_name_index(stocks):
    """stocks: list of dicts with symbol + companyName. Returns list of (symbol, [regex patterns])."""
    idx = []
    for s in stocks:
        sym = s.get("symbol", "")
        name = (s.get("companyName") or "").strip()
        pats = []
        if len(sym) >= 3:
            pats.append(re.compile(r"\b" + re.escape(sym) + r"\b", re.I if len(sym) > 4 else 0))
        for alias in ALIASES.get(sym, []):
            pats.append(re.compile(r"\b" + re.escape(alias) + r"\b", re.I))
        raw_words = [w for w in re.split(r"[\s,()]+", name) if w]
        if len(raw_words) >= 2 and raw_words[1].lower() not in _STOP:
            # "SUN PHARMACEUTICAL" -> "Sun Pharma..." bhi match ho
            pats.append(re.compile(r"\b" + re.escape(raw_words[0]) + r"\s+" + re.escape(raw_words[1][:5]) + r"\w*", re.I))
        words = [w for w in raw_words if w.lower() not in _STOP]
        if words:
            short = " ".join(words[:2])
            if len(short) >= 4:
                pats.append(re.compile(r"\b" + re.escape(short) + r"\b", re.I))
            if len(words[0]) >= 5:
                pats.append(re.compile(r"\b" + re.escape(words[0]) + r"\b", re.I))
        idx.append((sym, pats))
    return idx


def tag_news(news, name_index):
    for n in news:
        if n.get("symbols"):
            continue
        text = n["title"] + " " + n.get("summary", "")
        hits = [sym for sym, pats in name_index if any(p.search(text) for p in pats)]
        n["symbols"] = hits[:5]
    return news
