import os

DATABASE_URL = os.getenv("DATABASE_URL", "")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL environment variable is required.")
ENV_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
DEFAULT_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

INITIAL_CAPITAL_KRW = 10_000_000.0
DEFAULT_USD_KRW = 1400.0

DEFAULT_WATCHLIST = [
    ("005930.KS", "삼성전자", "KR", "KRW"),
    ("000660.KS", "SK하이닉스", "KR", "KRW"),
    ("035420.KS", "NAVER", "KR", "KRW"),
    ("NVDA", "NVIDIA", "US", "USD"),
    ("AAPL", "Apple", "US", "USD"),
    ("SPY", "S&P 500 ETF", "US", "USD"),
]

DEFAULT_PORTFOLIOS = [
    (
        "ai_analyst",
        "AI 애널리스트",
        "Gemini AI의 종목 분석(매수/매도 의견·신뢰도)을 기반으로 가상 매매",
    ),
    (
        "quant_rule",
        "정량 룰 전략",
        "SMA20>SMA60 정배열 & RSI<65 매수 / 데드크로스·RSI>75·-7% 손절 시 매도",
    ),
    (
        "buy_and_hold",
        "단순 보유 (벤치마크)",
        "관심 종목을 초기 균등 분할 매수 후 계속 보유",
    ),
]


def detect_market_and_currency(ticker: str) -> tuple[str, str]:
    t = ticker.upper().strip()
    if t.endswith(".KS") or t.endswith(".KQ"):
        return "KR", "KRW"
    return "US", "USD"
