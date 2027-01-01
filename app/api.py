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
from alerts import (
    check_and_dispatch_alerts,
    get_alert_config,
    send_webhook_message,
)
from config import DATA_RETENTION_DAYS
from data_fetcher import (
    add_technical_indicators,
    fetch_fundamentals,
    fetch_market_indices,
    fetch_news,
    fetch_ohlcv,
    fetch_ohlcv_with_indicators,
    fetch_stock_events,
    fetch_usd_krw_rate,
    get_market_session_status,
    normalize_ticker,
    summarize_latest_indicators,
)
from db import (
    add_watchlist_item,
    get_ai_reports,
    get_all_stock_notes,
    get_db_stats,
    get_latest_ai_report,
    get_recent_alerts,
    get_stock_note,
    get_watchlist,
    init_db,
    purge_old_data,
    remove_watchlist_item,
    set_setting,
    upsert_stock_note,
)
from scheduler import start_background_scheduler
from graph_rag import (
    get_edge_detail,
    get_graph_payload,
    get_node_detail,
    query_graph_rag,
    sync_knowledge_graph,
)
from simulator import (
    classify_technical_signal,
    compare_all_strategies,
    evaluate_stock_scorecard,
    load_cached_df,
    run_backtest,
    sync_market_data,
)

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
        o, h, l, c = (
            _clean_num(row["Open"]),
            _clean_num(row["High"]),
            _clean_num(row["Low"]),
            _clean_num(row["Close"]),
        )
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
        for col, target in [
            ("SMA20", sma20),
            ("SMA60", sma60),
            ("BB_UPPER", bb_up),
            ("BB_LOWER", bb_low),
            ("RSI14", rsi),
        ]:
            val = _clean_num(row.get(col))
            if val is not None:
                target.append({"time": t, "value": val})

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
    alert_cfg = get_alert_config()
    jobs = []
    if scheduler_ref:
        for j in scheduler_ref.get_jobs():
            jobs.append({"id": j.id, "next_run": str(j.next_run_time) if j.next_run_time else None})
    return {
        "ai_configured": bool(api_key),
        "gemini_model": model,
        "alert_enabled": alert_cfg["enabled"],
        "alert_configured": alert_cfg["any_configured"],
        "alert_channels": {
            "discord": alert_cfg["discord_configured"],
            "telegram": alert_cfg["telegram_configured"],
        },
        "alert_rsi_low": alert_cfg["rsi_low"],
        "alert_rsi_high": alert_cfg["rsi_high"],
        "fx_rate": round(fetch_usd_krw_rate(), 2),
        "retention_days": DATA_RETENTION_DAYS,
        "db_stats": get_db_stats(),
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
        fetch_ohlcv(tk, period="6mo", save_db=True)
        return {"ticker": tk, "name": final_name, "market": market, "currency": currency}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/watchlist/{ticker}")
def api_delete_watchlist(ticker: str):
    remove_watchlist_item(ticker)
    return {"deleted": ticker}


@app.get("/api/dashboard")
def api_dashboard():
    indices = fetch_market_indices()
    watchlist = get_watchlist(active_only=True)
    stocks = []
    all_signals = []
    upcoming_events = []

    for item in watchlist:
        ticker = item["ticker"]
        try:
            df_ind = fetch_ohlcv_with_indicators(ticker, period="3mo", save_db=True)
        except Exception:
            df_ind = pd.DataFrame()
        if df_ind.empty:
            df_ind = load_cached_df(ticker)

        ind = summarize_latest_indicators(df_ind) if not df_ind.empty else {}
        sig_label, sig_tone = classify_technical_signal(ind) if ind else ("데이터 없음", "hold")
        latest_ai = get_latest_ai_report(ticker)
        sc = evaluate_stock_scorecard(ticker, item["name"], ind) if ind else {"score": 0, "grade": "-", "grade_tone": "hold", "tips": [], "signals": []}
        all_signals.extend(sc["signals"])
        for ev in fetch_stock_events(ticker):
            if -3 <= ev["d_day"] <= 60:
                upcoming_events.append({**ev, "ticker": ticker, "name": item["name"]})
        spark = [
            round(float(v), 2)
            for v in df_ind["Close"].dropna().tail(20).tolist()
        ] if not df_ind.empty else []

        stocks.append(
            {
                "ticker": ticker,
                "name": item["name"],
                "market": item["market"],
                "currency": item["currency"],
                "date": ind.get("date"),
                "close": ind.get("close"),
                "ret_1d_pct": ind.get("ret_1d_pct"),
                "ret_5d_pct": ind.get("ret_5d_pct"),
                "ret_20d_pct": ind.get("ret_20d_pct"),
                "rsi14": ind.get("rsi14"),
                "vol_ratio": ind.get("vol_ratio"),
                "sparkline": spark,
                "signal_label": sig_label,
                "signal_tone": sig_tone,
                "score": sc["score"],
                "grade": sc["grade"],
                "grade_tone": sc["grade_tone"],
                "tip": sc["tips"][0] if sc["tips"] else "",
                "ai_action": latest_ai["action"] if latest_ai else None,
                "ai_confidence": int(latest_ai["confidence"]) if latest_ai else None,
                "ai_summary": latest_ai["summary"] if latest_ai else None,
                "ai_analyzed_at": str(latest_ai["analyzed_at"])[:16] if latest_ai else None,
            }
        )

    # Fallback: if no extreme signals triggered today, highlight top & lowest condition stocks
    if not all_signals and stocks:
        sorted_s = sorted(stocks, key=lambda x: x.get("score") or 0, reverse=True)
        top_s = sorted_s[0]
        all_signals.append({
            "ticker": top_s["ticker"], "name": top_s["name"], "badge": f"컨디션 1위 ({top_s['score']}점)",
            "tone": top_s["grade_tone"], "metric": f"RSI {top_s['rsi14'] or '-'} · 20D {top_s['ret_20d_pct'] or 0:+.1f}%",
            "tip": top_s["tip"],
        })
        if len(sorted_s) > 1:
            low_s = sorted_s[-1]
            all_signals.append({
                "ticker": low_s["ticker"], "name": low_s["name"], "badge": f"주의 점검 ({low_s['score']}점)",
                "tone": "sell", "metric": f"RSI {low_s['rsi14'] or '-'} · 20D {low_s['ret_20d_pct'] or 0:+.1f}%",
                "tip": low_s["tip"],
            })

    recent_reports = get_ai_reports(limit=15)
    wl_names = {w["ticker"]: w["name"] for w in watchlist}
    clean_reports = [
        {
            "id": r["id"],
            "ticker": r["ticker"],
            "stock_name": wl_names.get(r["ticker"], r["ticker"]),
            "analyzed_at": str(r["analyzed_at"])[:16],
            "action": r["action"],
            "confidence": int(r["confidence"]),
            "score": int(r["score"]),
            "summary": r["summary"],
        }
        for r in recent_reports
    ]

    upcoming_events.sort(key=lambda x: x["d_day"])

    return {
        "indices": indices,
        "market_status": get_market_session_status(indices),
        "signals": all_signals[:4],
        "upcoming_events": upcoming_events[:6],
        "stocks": stocks,
        "recent_reports": clean_reports,
        "db_stats": get_db_stats(),
    }


class SyncRequest(BaseModel):
    run_ai: bool = False


@app.post("/api/sync")
def api_sync(req: SyncRequest):
    if req.run_ai:
        api_key, _ = get_active_gemini_config()
        if not api_key:
            raise HTTPException(
                status_code=400,
                detail="Gemini API 키가 설정되지 않았습니다. 설정 탭에서 API 키를 입력해 주세요.",
            )
    try:
        return sync_market_data(run_ai=req.run_ai)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/db/purge")
def api_db_purge():
    res = purge_old_data(DATA_RETENTION_DAYS)
    return {"purged": res, "db_stats": get_db_stats()}


@app.get("/api/stock/{ticker}")
def api_stock_detail(ticker: str, period: str = Query("3mo")):
    try:
        resolved, auto_name, market, currency = normalize_ticker(ticker)
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))

    wl = {w["ticker"]: w for w in get_watchlist(active_only=False)}
    display_name = wl[resolved]["name"] if resolved in wl else auto_name

    # Keep only latest 90 days in DB; warm up indicators so SMA60/RSI14 render from day 1
    save_flag = resolved in wl
    df_ind = fetch_ohlcv_with_indicators(resolved, period=period, save_db=save_flag)
    if df_ind.empty:
        raise HTTPException(status_code=404, detail=f"시세 데이터가 없습니다: {resolved}")
    indicators = summarize_latest_indicators(df_ind)
    fundamentals = fetch_fundamentals(resolved)
    high_52w = fundamentals.get("high_52w")
    if high_52w and indicators.get("close"):
        fundamentals["from_52w_high_pct"] = round((float(indicators["close"]) / float(high_52w) - 1) * 100, 2)
    else:
        fundamentals["from_52w_high_pct"] = None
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

    scorecard = evaluate_stock_scorecard(resolved, display_name, indicators, fundamentals)
    support_price = _clean_num(df_ind["Low"].tail(60).min()) if not df_ind.empty else None
    resistance_price = _clean_num(df_ind["High"].tail(60).max()) if not df_ind.empty else None
    note_row = get_stock_note(resolved)
    note_out = (
        {
            "target_buy": _clean_num(note_row.get("target_buy")),
            "target_sell": _clean_num(note_row.get("target_sell")),
            "memo": note_row.get("memo") or "",
            "updated_at": str(note_row.get("updated_at"))[:16] if note_row.get("updated_at") else None,
        }
        if note_row
        else {"target_buy": None, "target_sell": None, "memo": "", "updated_at": None}
    )

    return {
        "ticker": resolved,
        "name": display_name,
        "market": market,
        "currency": currency,
        "indicators": indicators,
        "levels": {"support": support_price, "resistance": resistance_price},
        "events": fetch_stock_events(resolved),
        "fundamentals": {k: _clean_num(v) if isinstance(v, (int, float)) else v for k, v in fundamentals.items()},
        "scorecard": scorecard,
        "note": note_out,
        "chart": _df_to_chart_series(df_ind),
        "news": news,
        "reports": clean_reports,
    }


class StockNoteRequest(BaseModel):
    target_buy: float | None = None
    target_sell: float | None = None
    memo: str = ""


@app.post("/api/stock/{ticker}/note")
def api_save_stock_note(ticker: str, req: StockNoteRequest):
    upsert_stock_note(
        ticker=ticker.strip().upper(),
        memo=req.memo.strip(),
        target_buy=req.target_buy,
        target_sell=req.target_sell,
    )
    return {"saved": True, "ticker": ticker.strip().upper()}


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
        purge_old_data(DATA_RETENTION_DAYS)
        return res
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class BacktestRequest(BaseModel):
    ticker: str
    period: str = "1y"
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
        # Do NOT write long historical backtest data into DB (respect 90-day DB cap)
        raw_df = fetch_ohlcv(resolved, period=req.period, save_db=False)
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

    bt_chart = _df_to_chart_series(res["data"])
    # Include active strategy overlay lines when applicable
    bt_overlays = {}
    if req.strategy == "SMA_CROSS" and "STRAT_FAST" in res["data"].columns:
        bt_overlays["fast"] = [
            {"time": idx.strftime("%Y-%m-%d"), "value": _clean_num(row["STRAT_FAST"])}
            for idx, row in res["data"].iterrows()
            if _clean_num(row["STRAT_FAST"]) is not None
        ]
        bt_overlays["slow"] = [
            {"time": idx.strftime("%Y-%m-%d"), "value": _clean_num(row["STRAT_SLOW"])}
            for idx, row in res["data"].iterrows()
            if _clean_num(row["STRAT_SLOW"]) is not None
        ]
    elif req.strategy == "BB_REVERSION" and "STRAT_BB_UP" in res["data"].columns:
        bt_overlays["bb_up"] = [
            {"time": idx.strftime("%Y-%m-%d"), "value": _clean_num(row["STRAT_BB_UP"])}
            for idx, row in res["data"].iterrows()
            if _clean_num(row["STRAT_BB_UP"]) is not None
        ]
        bt_overlays["bb_low"] = [
            {"time": idx.strftime("%Y-%m-%d"), "value": _clean_num(row["STRAT_BB_LOW"])}
            for idx, row in res["data"].iterrows()
            if _clean_num(row["STRAT_BB_LOW"]) is not None
        ]

    return {
        "ticker": resolved,
        "name": name,
        "market": market,
        "currency": currency,
        "strategy": req.strategy,
        "metrics": res["metrics"],
        "equity_curve": {"strategy": strategy_curve, "benchmark": bh_curve},
        "chart": bt_chart,
        "overlays": bt_overlays,
        "markers": markers,
        "trades": trades_list,
    }


class BacktestCompareRequest(BaseModel):
    ticker: str
    period: str = "1y"
    initial_capital: float = 10_000_000
    stop_loss_pct: float = 0.0
    take_profit_pct: float = 0.0


@app.post("/api/backtest/compare")
def api_backtest_compare(req: BacktestCompareRequest):
    try:
        resolved, auto_name, market, currency = normalize_ticker(req.ticker)
        wl = {w["ticker"]: w for w in get_watchlist(active_only=False)}
        name = wl[resolved]["name"] if resolved in wl else auto_name
        raw_df = fetch_ohlcv(resolved, period=req.period, save_db=False)
        rows = compare_all_strategies(
            raw_df,
            initial_capital=req.initial_capital,
            stop_loss_pct=req.stop_loss_pct,
            take_profit_pct=req.take_profit_pct,
        )
        return {"ticker": resolved, "name": name, "period": req.period, "rows": rows}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/export/config")
def api_export_config():
    """Exports non-secret user configuration (watchlist + investment notes) as JSON backup."""
    wl = get_watchlist(active_only=False)
    notes = get_all_stock_notes()
    return {
        "watchlist": [
            {"ticker": w["ticker"], "name": w["name"], "market": w["market"], "currency": w["currency"]}
            for w in wl
        ],
        "notes": [
            {
                "ticker": n["ticker"],
                "target_buy": _clean_num(n.get("target_buy")),
                "target_sell": _clean_num(n.get("target_sell")),
                "memo": n.get("memo") or "",
            }
            for n in notes
        ],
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


class AlertSettingsRequest(BaseModel):
    enabled: bool = False
    discord_webhook: str = ""
    telegram_token: str = ""
    telegram_chat_id: str = ""
    rsi_low: float = 30.0
    rsi_high: float = 70.0


@app.post("/api/settings/alerts")
def api_save_alert_settings(req: AlertSettingsRequest):
    set_setting("alert_enabled", "true" if req.enabled else "false")
    if req.discord_webhook.strip():
        set_setting("alert_discord_webhook", req.discord_webhook.strip())
    if req.telegram_token.strip():
        set_setting("alert_telegram_token", req.telegram_token.strip())
    if req.telegram_chat_id.strip():
        set_setting("alert_telegram_chat_id", req.telegram_chat_id.strip())
    set_setting("alert_rsi_low", str(max(5.0, min(50.0, float(req.rsi_low)))))
    set_setting("alert_rsi_high", str(max(50.0, min(95.0, float(req.rsi_high)))))
    return {"saved": True, "enabled": req.enabled}


@app.post("/api/settings/alerts/test")
def api_test_alert_settings(req: AlertSettingsRequest):
    cfg = get_alert_config()
    d_url = req.discord_webhook.strip() or cfg["discord_webhook"]
    tg_tok = req.telegram_token.strip() or cfg["telegram_token"]
    tg_cid = req.telegram_chat_id.strip() or cfg["telegram_chat_id"]
    if not d_url and not (tg_tok and tg_cid):
        return {"ok": False, "message": "Discord 웹훅 URL 또는 Telegram 봇 토큰·채팅 ID를 먼저 입력해 주세요."}
    res = send_webhook_message(
        "[STOCKLAB] 알림 웹훅 연결 테스트가 정상적으로 완료되었습니다.",
        discord_url=d_url,
        tg_token=tg_tok,
        tg_chat_id=tg_cid,
    )
    ok_chs = [k for k, v in res.items() if v.get("ok")]
    if ok_chs:
        return {"ok": True, "message": f"테스트 알림 발송 성공 ({', '.join(ok_chs)})"}
    return {"ok": False, "message": f"발송 실패: {res}"}


@app.get("/api/alerts/recent")
def api_recent_alerts():
    rows = get_recent_alerts(limit=15)
    return {
        "items": [
            {
                "id": r["id"],
                "ticker": r["ticker"],
                "rule_key": r["rule_key"],
                "trade_date": r["trade_date"],
                "message": r["message"],
                "channel": r["channel"],
                "sent_at": str(r["sent_at"])[:16],
            }
            for r in rows
        ]
    }


@app.post("/api/alerts/check")
def api_check_alerts_now():
    watchlist = get_watchlist(active_only=True)
    snapshots = []
    for item in watchlist:
        df_ind = load_cached_df(item["ticker"])
        if df_ind.empty:
            continue
        ind = summarize_latest_indicators(df_ind)
        snapshots.append(
            {
                "ticker": item["ticker"],
                "name": item["name"],
                "currency": item.get("currency", "KRW"),
                "date": ind.get("date"),
                "close": ind.get("close"),
                "rsi14": ind.get("rsi14"),
            }
        )
    return check_and_dispatch_alerts(snapshots)


# ─── GraphRAG Endpoints ───────────────────────────────────────────────────────
@app.get("/api/graph")
def api_get_graph(ticker: str | None = Query(None)):
    try:
        return get_graph_payload(focus_ticker=ticker or None)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/graph/node")
def api_get_graph_node(node_id: str = Query(...)):
    detail = get_node_detail(node_id)
    if not detail["node"]:
        raise HTTPException(status_code=404, detail="노드를 찾을 수 없습니다.")
    return detail


@app.get("/api/graph/edge")
def api_get_graph_edge(source_id: str = Query(...), target_id: str = Query(...)):
    detail = get_edge_detail(source_id, target_id)
    if not detail["source"]:
        raise HTTPException(status_code=404, detail="연결 관계를 찾을 수 없습니다.")
    return detail


class GraphSyncRequest(BaseModel):
    use_ai: bool = False


@app.post("/api/graph/sync")
def api_sync_graph(req: GraphSyncRequest):
    if req.use_ai:
        api_key, _ = get_active_gemini_config()
        if not api_key:
            raise HTTPException(
                status_code=400,
                detail="Gemini API 키가 설정되지 않았습니다. 설정 탭에서 API 키를 입력해 주세요.",
            )
    try:
        return sync_knowledge_graph(use_ai=req.use_ai)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class GraphAskRequest(BaseModel):
    question: str
    focus_ticker: str | None = None


@app.post("/api/graph/ask")
def api_ask_graph(req: GraphAskRequest):
    q = req.question.strip()
    if not q:
        raise HTTPException(status_code=400, detail="질문을 입력해 주세요.")
    try:
        return query_graph_rag(q, focus_ticker=req.focus_ticker or None)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
