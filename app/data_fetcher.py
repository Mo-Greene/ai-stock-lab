from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import feedparser
import numpy as np
import pandas as pd
import yfinance as yf

from config import (
    DATA_RETENTION_DAYS,
    DEFAULT_USD_KRW,
    MARKET_INDICES,
    detect_market_and_currency,
)
from db import upsert_price_history


def normalize_ticker(raw_ticker: str) -> tuple[str, str, str, str]:
    """
    Accepts '005930', '005930.KS', 'NVDA', etc.
    Returns (resolved_ticker, display_name, market, currency).
    """
    t = raw_ticker.strip().upper()
    candidates = [t]
    if t.isdigit() and len(t) == 6:
        candidates = [f"{t}.KS", f"{t}.KQ"]

    for cand in candidates:
        try:
            tk = yf.Ticker(cand)
            hist = tk.history(period="5d")
            if hist is not None and not hist.empty:
                info = {}
                try:
                    info = tk.info or {}
                except Exception:
                    info = {}
                name = (
                    info.get("shortName")
                    or info.get("longName")
                    or cand
                )
                market, currency = detect_market_and_currency(cand)
                return cand, str(name), market, currency
        except Exception:
            continue

    raise ValueError(f"종목을 찾을 수 없습니다: {raw_ticker}")


def fetch_usd_krw_rate() -> float:
    try:
        hist = yf.Ticker("USDKRW=X").history(period="5d")
        if hist is not None and not hist.empty:
            val = float(hist["Close"].dropna().iloc[-1])
            if 900 < val < 2500:
                return val
    except Exception:
        pass
    return DEFAULT_USD_KRW


def fetch_ohlcv(ticker: str, period: str = "1y", save_db: bool = True) -> pd.DataFrame:
    tk = yf.Ticker(ticker)
    df = tk.history(period=period, auto_adjust=True)
    if df is None or df.empty:
        return pd.DataFrame()

    df = df.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] for c in df.columns]

    df.index = pd.to_datetime(df.index).tz_localize(None)
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])

    if save_db and not df.empty:
        cutoff = date.today() - timedelta(days=DATA_RETENTION_DAYS)
        rows = [
            (
                ticker,
                idx.date(),
                float(r["Open"]) if pd.notna(r["Open"]) else None,
                float(r["High"]) if pd.notna(r["High"]) else None,
                float(r["Low"]) if pd.notna(r["Low"]) else None,
                float(r["Close"]),
                int(r["Volume"]) if pd.notna(r["Volume"]) else 0,
            )
            for idx, r in df.iterrows()
            if idx.date() >= cutoff
        ]
        try:
            upsert_price_history(ticker, rows)
        except Exception:
            pass

    return df


PERIOD_SLICE_DAYS = {
    "3mo": 92,
    "6mo": 185,
    "1y": 366,
    "2y": 732,
}

PERIOD_WARMUP_FETCH = {
    "3mo": "1y",
    "6mo": "1y",
    "1y": "2y",
    "2y": "3y",
}


def fetch_ohlcv_with_indicators(ticker: str, period: str = "3mo", save_db: bool = True) -> pd.DataFrame:
    """
    Fetches enough warm-up history so SMA60 / RSI14 / Bollinger Bands are fully populated
    from the very first visible candle, then slices to the requested display window.
    Only the latest DATA_RETENTION_DAYS (90 days) are persisted to PostgreSQL.
    """
    fetch_period = PERIOD_WARMUP_FETCH.get(period, period)
    raw = fetch_ohlcv(ticker, period=fetch_period, save_db=save_db)
    if raw.empty:
        return raw
    full_ind = add_technical_indicators(raw)
    slice_days = PERIOD_SLICE_DAYS.get(period)
    if slice_days and not full_ind.empty:
        cutoff = pd.Timestamp(full_ind.index[-1]) - pd.Timedelta(days=slice_days)
        sliced = full_ind[full_ind.index >= cutoff]
        if not sliced.empty:
            return sliced
    return full_ind


def get_market_session_status(indices: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """
    Determines KR and US market session status (개장 / 장마감 / 주말 휴장 / 공휴일 휴장)
    using local exchange timezone + actual latest trading date from market indices.
    """
    idx_dates = {i["symbol"]: i.get("date") for i in indices}

    def _eval(tz_name: str, open_hm: tuple[int, int], close_hm: tuple[int, int], latest_date_str: str | None):
        now = datetime.now(ZoneInfo(tz_name))
        wd = now.weekday()  # 0=Mon .. 6=Sun
        hm = (now.hour, now.minute)
        today_str = str(now.date())
        short_date = latest_date_str[5:] if latest_date_str and len(latest_date_str) >= 10 else "-"

        if wd >= 5:
            return {"status": "주말 휴장", "tone": "off", "latest_date": short_date}
        if open_hm <= hm <= close_hm:
            if hm >= (open_hm[0] + 1, open_hm[1]) and latest_date_str and latest_date_str < today_str:
                return {"status": "휴장일", "tone": "off", "latest_date": short_date}
            return {"status": "개장 중", "tone": "on", "latest_date": short_date}
        if hm > close_hm and latest_date_str and latest_date_str < today_str:
            return {"status": "휴장일", "tone": "off", "latest_date": short_date}
        return {"status": "장마감", "tone": "off", "latest_date": short_date}

    return {
        "KR": _eval("Asia/Seoul", (9, 0), (15, 30), idx_dates.get("^KS11")),
        "US": _eval("America/New_York", (9, 30), (16, 0), idx_dates.get("^GSPC")),
    }


def fetch_market_indices() -> list[dict[str, Any]]:
    results = []
    for symbol, label, market, unit in MARKET_INDICES:
        val, chg_pct, trade_date = None, None, None
        try:
            hist = yf.Ticker(symbol).history(period="5d")
            if hist is not None and not hist.empty:
                closes = hist["Close"].dropna()
                if len(closes) >= 1:
                    val = round(float(closes.iloc[-1]), 2)
                    trade_date = str(closes.index[-1].date())
                if len(closes) >= 2 and float(closes.iloc[-2]) > 0:
                    chg_pct = round((float(closes.iloc[-1]) / float(closes.iloc[-2]) - 1) * 100, 2)
        except Exception:
            pass
        results.append(
            {
                "symbol": symbol,
                "name": label,
                "market": market,
                "unit": unit,
                "value": val,
                "change_pct": chg_pct,
                "date": trade_date,
            }
        )
    return results


def add_technical_indicators(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df

    out = df.copy()
    close = out["Close"]
    vol = out["Volume"]

    out["SMA5"] = close.rolling(5).mean()
    out["SMA20"] = close.rolling(20).mean()
    out["SMA60"] = close.rolling(60).mean()
    out["SMA120"] = close.rolling(120).mean()

    # RSI(14)
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out["RSI14"] = 100 - (100 / (1 + rs))

    # MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    out["MACD"] = ema12 - ema26
    out["MACD_SIGNAL"] = out["MACD"].ewm(span=9, adjust=False).mean()
    out["MACD_HIST"] = out["MACD"] - out["MACD_SIGNAL"]

    # Bollinger Bands (20, 2)
    std20 = close.rolling(20).std()
    out["BB_MID"] = out["SMA20"]
    out["BB_UPPER"] = out["BB_MID"] + 2 * std20
    out["BB_LOWER"] = out["BB_MID"] - 2 * std20

    # Volume ratio vs 20-day avg
    out["VOL_MA20"] = vol.rolling(20).mean()
    out["VOL_RATIO"] = vol / out["VOL_MA20"].replace(0, np.nan)

    # Daily return %
    out["RET_1D"] = close.pct_change() * 100
    return out


def fetch_fundamentals(ticker: str) -> dict[str, Any]:
    try:
        info = yf.Ticker(ticker).info or {}
    except Exception:
        info = {}

    return {
        "name": info.get("shortName") or info.get("longName") or ticker,
        "sector": info.get("sector") or "-",
        "industry": info.get("industry") or "-",
        "market_cap": info.get("marketCap"),
        "pe_ratio": info.get("trailingPE"),
        "forward_pe": info.get("forwardPE"),
        "pb_ratio": info.get("priceToBook"),
        "dividend_yield": info.get("dividendYield"),
        "high_52w": info.get("fiftyTwoWeekHigh"),
        "low_52w": info.get("fiftyTwoWeekLow"),
        "currency": info.get("currency") or detect_market_and_currency(ticker)[1],
    }


def fetch_news(ticker: str, stock_name: str, limit: int = 8) -> list[dict[str, str]]:
    market, _ = detect_market_and_currency(ticker)
    items: list[dict[str, str]] = []

    # 1. Google News RSS (reliable & free for both KR and US)
    if market == "KR":
        query = quote(f"{stock_name} 주가 OR 실적")
        rss_url = f"https://news.google.com/rss/search?q={query}&hl=ko&gl=KR&ceid=KR:ko"
    else:
        query = quote(f"{ticker} {stock_name} stock")
        rss_url = f"https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"

    try:
        feed = feedparser.parse(rss_url)
        for entry in feed.entries[:limit]:
            items.append(
                {
                    "title": entry.get("title", "").strip(),
                    "published": entry.get("published", ""),
                    "link": entry.get("link", ""),
                    "source": entry.get("source", {}).get("title", "Google News")
                    if isinstance(entry.get("source"), dict)
                    else "Google News",
                }
            )
    except Exception:
        pass

    # 2. Fallback / supplement from yfinance news
    if len(items) < 3:
        try:
            yf_news = yf.Ticker(ticker).news or []
            for n in yf_news[:limit]:
                content = n.get("content", {}) if isinstance(n, dict) else {}
                title = content.get("title") or n.get("title") or ""
                if title:
                    items.append(
                        {
                            "title": title,
                            "published": content.get("pubDate", ""),
                            "link": (content.get("canonicalUrl") or {}).get("url", ""),
                            "source": (content.get("provider") or {}).get("displayName", "Yahoo Finance"),
                        }
                    )
        except Exception:
            pass

    return items[:limit]


def summarize_latest_indicators(df: pd.DataFrame) -> dict[str, Any]:
    if df.empty:
        return {}
    last = df.iloc[-1]
    prev_5 = df["Close"].iloc[-6] if len(df) >= 6 else df["Close"].iloc[0]
    prev_20 = df["Close"].iloc[-21] if len(df) >= 21 else df["Close"].iloc[0]
    close = float(last["Close"])

    def _safe(col):
        v = last.get(col)
        return round(float(v), 2) if pd.notna(v) else None

    return {
        "date": str(df.index[-1].date()),
        "close": round(close, 2),
        "ret_1d_pct": _safe("RET_1D"),
        "ret_5d_pct": round((close / float(prev_5) - 1) * 100, 2) if prev_5 else None,
        "ret_20d_pct": round((close / float(prev_20) - 1) * 100, 2) if prev_20 else None,
        "sma5": _safe("SMA5"),
        "sma20": _safe("SMA20"),
        "sma60": _safe("SMA60"),
        "sma120": _safe("SMA120"),
        "rsi14": _safe("RSI14"),
        "macd": _safe("MACD"),
        "macd_signal": _safe("MACD_SIGNAL"),
        "bb_upper": _safe("BB_UPPER"),
        "bb_lower": _safe("BB_LOWER"),
        "vol_ratio": _safe("VOL_RATIO"),
    }
