import os

DATABASE_URL = os.getenv("DATABASE_URL", "")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL environment variable is required.")

ENV_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
DEFAULT_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

# DB retention window (rolling 3 months = 90 days)
DATA_RETENTION_DAYS = int(os.getenv("DATA_RETENTION_DAYS", "90"))
DEFAULT_USD_KRW = 1400.0

DEFAULT_WATCHLIST = [
    ("005930.KS", "삼성전자", "KR", "KRW"),
    ("000660.KS", "SK하이닉스", "KR", "KRW"),
    ("035420.KS", "NAVER", "KR", "KRW"),
    ("NVDA", "NVIDIA", "US", "USD"),
    ("AAPL", "Apple", "US", "USD"),
    ("SPY", "S&P 500 ETF", "US", "USD"),
]

MARKET_INDICES = [
    ("^KS11", "코스피", "KR", "PTS"),
    ("^IXIC", "나스닥", "US", "PTS"),
    ("^GSPC", "S&P 500", "US", "PTS"),
    ("USDKRW=X", "원/달러", "FX", "KRW"),
]


def detect_market_and_currency(ticker: str) -> tuple[str, str]:
    t = ticker.upper().strip()
    if t.endswith(".KS") or t.endswith(".KQ"):
        return "KR", "KRW"
    return "US", "USD"
