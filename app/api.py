from contextlib import asynccontextmanager
import math
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import pandas as pd
from pydantic import BaseModel

from ai_analyzer import (
    analyze_stock_with_ai,
    get_active_gemini_config,
    test_gemini_connection,
)
from data_fetcher import (
    add_technical_indicators,
    fetch_fundamentals,
    fetch_news,
    fetch_ohlcv,
    fetch_usd_krw_rate,
    normalize_ticker,
    summarize_latest_indicators,
)
from db import (
    add_watchlist_item,
    get_ai_reports,
    get_portfolios,
    get_positions,
    get_snapshots,
    get_trades,
    get_watchlist,
    init_db,
    remove_watchlist_item,
    reset_league,
    set_setting,
)
from scheduler import start_background_scheduler
from simulator import run_backtest, run_league_round

STATIC_DIR = Path(__file__).parent / "static"
scheduler_ref = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global scheduler_ref
    init_db()
    scheduler_ref = start_background_scheduler()
    yield
    if scheduler_ref:
        scheduler_ref.shutdown(wait=False)


app = FastAPI(title="StockLab API", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _clean_num(v: Any) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, 4)
    except Exception:
        return None


def _df_to_chart_series(df: pd.DataFrame) -> dict[str, list[dict[str, Any]]]:
    candles, volumes, sma20, sma60, bb_up, bb_low, rsi = [], [], [], [], [], [], []
    for idx, row in df.iterrows():
        t = idx.strftime("%Y-%m-%d")
        o, h, l, c = _clean_num(row["Open"]), _clean_num(row["High"]), _clean_num(row["Low"]), _clean_num(row["Close"])
        if None in (o, h, l, c):
            continue
        candles.append({"time": t, "open": o, "high": h, "low": l, "close": c})
        vol = _clean_num(row.get("Volume")) or 0
        volumes.append(
            {
                "time": t,
                "value": vol,
                "color": "rgba(240, 68, 82, 0.35)" if c >= o else "rgba(49, 130, 246, 0.35)",
            }
        )
        v_s20 = _clean_num(row.get("SMA20"))
        if v_s20 is not None:
            sma20.append({"time": t, "value": v_s20})
        v_s60 = _clean_num(row.get("SMA60"))
        if v_s60 is not None:
            sma60.append({"time": t, "value": v_s60})
        v_bu = _clean_num(row.get("BB_UPPER"))
        if v_bu is not None:
            bb_up.append({"time": t, "value": v_bu})
        v_bl = _clean_num(row.get("BB_LOWER"))
        if v_bl is not None:
            bb_low.append({"time": t, "value": v_bl})
        v_rsi = _clean_num(row.get("RSI14"))
        if v_rsi is not None:
            rsi.append({"time": t, "value": v_rsi})

    return {
        "candles": candles,
        "volumes": volumes,
        "sma20": sma20,
        "sma60": sma60,
        "bb_upper": bb_up,
        "bb_lower": bb_low,
        "rsi14": rsi,
    }


@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/meta")
def api_meta():
    api_key, model = get_active_gemini_config()
    jobs = []
    if scheduler_ref:
        for j in scheduler_ref.get_jobs():
            jobs.append({"id": j.id, "next_run": str(j.next_run_time) if j.next_run_time else None})
    return {
        "ai_configured": bool(api_key),
        "gemini_model": model,
        "fx_rate": round(fetch_usd_krw_rate(), 2),
        "jobs": jobs,
    }


@app.get("/api/watchlist")
def api_get_watchlist():
    return {"items": get_watchlist(active_only=True)}


class WatchlistAddRequest(BaseModel):
    ticker: str
    name: str = ""


@app.post("/api/watchlist")
def api_add_watchlist(req: WatchlistAddRequest):
    try:
        tk, auto_name, market, currency = normalize_ticker(req.ticker)
        final_name = req.name.strip() or auto_name
        add_watchlist_item(tk, final_name, market, currency)
        return {"ticker": tk, "name": final_name, "market": market, "currency": currency}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/watchlist/{ticker}")
def api_delete_watchlist(ticker: str):
    remove_watchlist_item(ticker)
    return {"deleted": ticker}


@app.get("/api/league")
def api_get_league():
    portfolios = get_portfolios()
    snapshots = get_snapshots()
    positions = get_positions()
    trades = get_trades(limit=50)

    # Latest snapshot per portfolio
    latest_by_pf: dict[str, dict[str, Any]] = {}
    series_by_pf: dict[str, list[dict[str, Any]]] = {}
    for s in snapshots:
        pid = s["portfolio_id"]
        d_str = str(s["snap_date"])
        latest_by_pf[pid] = {
            "cash_krw": float(s["cash_krw"]),
            "equity_krw": float(s["equity_krw"]),
            "total_krw": float(s["total_krw"]),
            "return_pct": round(float(s["return_pct"]), 2),
            "snap_date": d_str,
        }
        series_by_pf.setdefault(pid, []).append(
            {"time": d_str, "value": round(float(s["return_pct"]), 2)}
        )

    pos_count: dict[str, int] = {}
    for p in positions:
        pos_count[p["portfolio_id"]] = pos_count.get(p["portfolio_id"], 0) + 1

    pf_cards = []
    for pf in portfolios:
        pid = pf["id"]
        snap = latest_by_pf.get(pid)
        pf_cards.append(
            {
                "id": pid,
                "name": pf["name"],
                "description": pf["description"],
                "initial_cash_krw": float(pf["initial_cash_krw"]),
                "cash_krw": float(pf["cash_krw"]),
                "equity_krw": snap["equity_krw"] if snap else 0.0,
                "total_krw": snap["total_krw"] if snap else float(pf["cash_krw"]),
                "return_pct": snap["return_pct"] if snap else 0.0,
                "position_count": pos_count.get(pid, 0),
                "series": series_by_pf.get(pid, []),
            }
        )

    pf_cards.sort(key=lambda x: x["return_pct"], reverse=True)
    pf_name_map = {p["id"]: p["name"] for p in portfolios}

    clean_positions = [
        {
            "portfolio_id": p["portfolio_id"],
            "portfolio_name": pf_name_map.get(p["portfolio_id"], p["portfolio_id"]),
            "ticker": p["ticker"],
            "stock_name": p["stock_name"],
            "quantity": round(float(p["quantity"]), 4),
            "avg_price": round(float(p["avg_price"]), 2),
            "currency": p["currency"],
        }
        for p in positions
    ]

    clean_trades = [
        {
            "id": t["id"],
            "executed_at": str(t["executed_at"])[:16],
            "portfolio_id": t["portfolio_id"],
            "portfolio_name": t["portfolio_name"],
            "ticker": t["ticker"],
            "stock_name": t["stock_name"],
            "side": t["side"],
            "quantity": round(float(t["quantity"]), 4),
            "price": round(float(t["price"]), 2),
            "currency": t["currency"],
            "amount_krw": round(float(t["amount_krw"]), 0),
            "reason": t["reason"] or "",
        }
        for t in trades
    ]

    return {
        "portfolios": pf_cards,
        "positions": clean_positions,
        "trades": clean_trades,
    }


class LeagueRunRequest(BaseModel):
    run_ai: bool = False


@app.post("/api/league/run")
def api_run_league(req: LeagueRunRequest):
    if req.run_ai:
        api_key, _ = get_active_gemini_config()
        if not api_key:
            raise HTTPException(
                status_code=400,
                detail="Gemini API 키가 설정되지 않았습니다. 설정 탭에서 API 키를 입력해 주세요.",
            )
    try:
        return run_league_round(run_ai=req.run_ai)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/league/reset")
def api_reset_league():
    reset_league()
    return {"status": "reset"}


@app.get("/api/stock/{ticker}")
def api_stock_detail(ticker: str, period: str = Query("1y")):
    try:
        resolved, auto_name, market, currency = normalize_ticker(ticker)
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))

    # Prefer watchlist Korean name if present
    wl = {w["ticker"]: w for w in get_watchlist(active_only=False)}
    display_name = wl[resolved]["name"] if resolved in wl else auto_name

    df = fetch_ohlcv(resolved, period=period, save_db=True)
    if df.empty:
        raise HTTPException(status_code=404, detail=f"시세 데이터가 없습니다: {resolved}")
    df_ind = add_technical_indicators(df)
    indicators = summarize_latest_indicators(df_ind)
    fundamentals = fetch_fundamentals(resolved)
    news = fetch_news(resolved, display_name, limit=8)
    reports = get_ai_reports(ticker=resolved, limit=15)

    curr_px = float(indicators["close"])
    clean_reports = []
    for r in reports:
        px_then = float(r["price_at_analysis"] or 0)
        since_ret = round((curr_px / px_then - 1) * 100, 2) if px_then > 0 else 0.0
        clean_reports.append(
            {
                "id": r["id"],
                "analyzed_at": str(r["analyzed_at"])[:16],
                "action": r["action"],
                "confidence": int(r["confidence"]),
                "score": int(r["score"]),
                "summary": r["summary"],
                "technical_view": r["technical_view"] or "",
                "news_view": r["news_view"] or "",
                "risks": r["risks"] or "",
                "model_name": r["model_name"] or "",
                "price_at_analysis": round(px_then, 2),
                "since_return_pct": since_ret,
            }
        )

    return {
        "ticker": resolved,
        "name": display_name,
        "market": market,
        "currency": currency,
        "indicators": indicators,
        "fundamentals": {k: _clean_num(v) if isinstance(v, (int, float)) else v for k, v in fundamentals.items()},
        "chart": _df_to_chart_series(df_ind),
        "news": news,
        "reports": clean_reports,
    }


class AnalyzeRequest(BaseModel):
    ticker: str
    name: str = ""


@app.post("/api/stock/analyze")
def api_analyze_stock(req: AnalyzeRequest):
    try:
        resolved, auto_name, _, _ = normalize_ticker(req.ticker)
        wl = {w["ticker"]: w for w in get_watchlist(active_only=False)}
        name = req.name.strip() or (wl[resolved]["name"] if resolved in wl else auto_name)
        res = analyze_stock_with_ai(resolved, name)
        return res
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class BacktestRequest(BaseModel):
    ticker: str
    period: str = "2y"
    initial_capital: float = 10_000_000
    strategy: str = "SMA_CROSS"
    stop_loss_pct: float = 0.0
    take_profit_pct: float = 0.0
    params: dict[str, Any] = {}


@app.post("/api/backtest")
def api_backtest(req: BacktestRequest):
    try:
        resolved, auto_name, market, currency = normalize_ticker(req.ticker)
        wl = {w["ticker"]: w for w in get_watchlist(active_only=False)}
        name = wl[resolved]["name"] if resolved in wl else auto_name
        raw_df = fetch_ohlcv(resolved, period=req.period, save_db=True)
        res = run_backtest(
            raw_df,
            strategy=req.strategy,
            initial_capital=req.initial_capital,
            fee_pct=0.015,
            stop_loss_pct=req.stop_loss_pct,
            take_profit_pct=req.take_profit_pct,
            params=req.params,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    eq_df = res["equity_df"]
    strategy_curve = [
        {"time": idx.strftime("%Y-%m-%d"), "value": _clean_num(row["strategy_ret_pct"]) or 0}
        for idx, row in eq_df.iterrows()
    ]
    bh_curve = [
        {"time": idx.strftime("%Y-%m-%d"), "value": _clean_num(row["bh_ret_pct"]) or 0}
        for idx, row in eq_df.iterrows()
    ]

    trades_list = []
    markers = []
    if not res["trades_df"].empty:
        for _, t in res["trades_df"].iterrows():
            d_str = pd.Timestamp(t["date"]).strftime("%Y-%m-%d")
            side = t["side"]
            trades_list.append(
                {
                    "date": d_str,
                    "side": side,
                    "price": _clean_num(t["price"]),
                    "quantity": _clean_num(t["quantity"]),
                    "pnl_pct": _clean_num(t.get("pnl_pct")),
                    "reason": t["reason"],
                }
            )
            markers.append(
                {
                    "time": d_str,
                    "position": "belowBar" if side == "BUY" else "aboveBar",
                    "color": "#F04452" if side == "BUY" else "#3182F6",
                    "shape": "arrowUp" if side == "BUY" else "arrowDown",
                    "text": "BUY" if side == "BUY" else "SELL",
                }
            )

    return {
        "ticker": resolved,
        "name": name,
        "market": market,
        "currency": currency,
        "metrics": res["metrics"],
        "equity_curve": {"strategy": strategy_curve, "benchmark": bh_curve},
        "chart": _df_to_chart_series(res["data"]),
        "markers": markers,
        "trades": trades_list,
    }


class SettingsSaveRequest(BaseModel):
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"


@app.post("/api/settings/ai")
def api_save_ai_settings(req: SettingsSaveRequest):
    if req.gemini_api_key.strip():
        set_setting("gemini_api_key", req.gemini_api_key.strip())
    if req.gemini_model.strip():
        set_setting("gemini_model", req.gemini_model.strip())
    return {"saved": True, "model": req.gemini_model}


@app.post("/api/settings/ai/test")
def api_test_ai_settings(req: SettingsSaveRequest):
    current_key, current_model = get_active_gemini_config()
    key = req.gemini_api_key.strip() or current_key
    model = req.gemini_model.strip() or current_model
    ok, msg = test_gemini_connection(key, model)
    return {"ok": ok, "message": msg}
