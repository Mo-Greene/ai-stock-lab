from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from ai_analyzer import analyze_stock_with_ai, get_active_gemini_config
from config import DATA_RETENTION_DAYS
from data_fetcher import (
    add_technical_indicators,
    fetch_ohlcv,
    summarize_latest_indicators,
)
from db import (
    get_latest_ai_report,
    get_price_history_rows,
    get_watchlist,
    purge_old_data,
)


def classify_technical_signal(ind: dict[str, Any]) -> tuple[str, str]:
    """Return (label, tone) based on real technical indicators."""
    rsi = ind.get("rsi14")
    sma5 = ind.get("sma5")
    sma20 = ind.get("sma20")
    sma60 = ind.get("sma60")

    if rsi is not None and rsi <= 30:
        return "과매도", "buy"
    if rsi is not None and rsi >= 70:
        return "과매수", "sell"
    if sma20 is not None and sma60 is not None:
        if sma20 > sma60:
            return "상승 추세", "buy"
        if sma20 < sma60:
            return "하락 추세", "sell"
    if sma5 is not None and sma20 is not None:
        if sma5 > sma20:
            return "단기 강세", "buy"
        if sma5 < sma20:
            return "단기 약세", "sell"
    return "중립", "hold"


def evaluate_stock_scorecard(
    ticker: str,
    name: str,
    ind: dict[str, Any],
    fundamentals: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Computes an objective 5-factor quantitative scorecard (0~100), actionable signals,
    and concise investment check-tips purely from real indicator data.
    """
    fundamentals = fundamentals or {}
    close = ind.get("close")
    sma20 = ind.get("sma20")
    sma60 = ind.get("sma60")
    rsi = ind.get("rsi14")
    macd = ind.get("macd")
    macd_sig = ind.get("macd_signal")
    bb_up = ind.get("bb_upper")
    bb_low = ind.get("bb_lower")
    vol_ratio = ind.get("vol_ratio")
    from_52w = fundamentals.get("from_52w_high_pct")

    checks: list[dict[str, Any]] = []
    tips: list[str] = []
    signals: list[dict[str, Any]] = []
    score = 0

    # 1. Trend (0~25)
    if close and sma20 and sma60:
        if close > sma20 > sma60:
            pts, st, desc = 25, "ok", "현재가 > 20일선 > 60일선 완전 정배열"
            tips.append("중기 상승 추세가 유지 중입니다. 20일선 이탈 여부를 지지선으로 체크하세요.")
        elif close > sma20:
            pts, st, desc = 18, "ok", "단기 20일선 상회 (반등 시도)"
            tips.append("단기 20일선은 회복했으나 60일선 돌파 여부를 추가 확인할 구간입니다.")
        elif sma20 < sma60 and close < sma20:
            pts, st, desc = 6, "warn", "20일선 < 60일선 역배열 하향"
            tips.append("중기 하락 추세 구간입니다. 성급한 진입보다 20일선 안착 후 대응이 안전합니다.")
        else:
            pts, st, desc = 12, "neutral", "이동평균선 혼조 구간"
    else:
        pts, st, desc = 12, "neutral", "추세 데이터 부족"
    score += pts
    checks.append({"factor": "추세", "score": pts, "max": 25, "status": st, "detail": desc})

    # 2. Momentum MACD (0~20)
    if macd is not None and macd_sig is not None:
        if macd > macd_sig and macd > 0:
            pts, st, desc = 20, "ok", "MACD 양(+) 구간 상승 우위"
        elif macd > macd_sig:
            pts, st, desc = 15, "ok", "MACD 시그널 상향 돌파 (반등 시그널)"
            signals.append({
                "ticker": ticker, "name": name, "badge": "모멘텀 반등", "tone": "buy",
                "metric": f"MACD {macd:.1f} > Signal {macd_sig:.1f}",
                "tip": "단기 매수 모멘텀 전환 구간입니다. 거래량 동반 여부를 함께 확인하세요.",
            })
        else:
            pts, st, desc = 7, "warn", "MACD 시그널 하회 (약세 모멘텀)"
    else:
        pts, st, desc = 10, "neutral", "MACD 계산 중"
    score += pts
    checks.append({"factor": "모멘텀", "score": pts, "max": 20, "status": st, "detail": desc})

    # 3. RSI Condition (0~20)
    if rsi is not None:
        if rsi <= 35:
            pts, st, desc = 16, "ok", f"RSI {rsi:.1f} — 단기 과매도 구간"
            tips.append(f"RSI가 {rsi:.1f}로 단기 과매도 영역입니다. 지지선 확인 후 분할 접근을 검토할 구간입니다.")
            signals.append({
                "ticker": ticker, "name": name, "badge": "과매도 관심", "tone": "buy",
                "metric": f"RSI(14) {rsi:.1f}",
                "tip": "단기 낙폭이 커진 과매도 구간입니다. 악재 뉴스 유무를 확인한 뒤 분할 대응이 유효합니다.",
            })
        elif rsi >= 70:
            pts, st, desc = 6, "warn", f"RSI {rsi:.1f} — 단기 과열 주의"
            tips.append(f"RSI가 {rsi:.1f}로 과열권입니다. 추격 매수보다 눌림목 대기가 유리합니다.")
            signals.append({
                "ticker": ticker, "name": name, "badge": "단기 과열", "tone": "sell",
                "metric": f"RSI(14) {rsi:.1f}",
                "tip": "단기 급등으로 차익 실현 매물이 나올 수 있는 구간입니다.",
            })
        elif 45 <= rsi <= 65:
            pts, st, desc = 20, "ok", f"RSI {rsi:.1f} — 건전한 수급 균형"
        else:
            pts, st, desc = 13, "neutral", f"RSI {rsi:.1f} — 약보합 대기 구간"
    else:
        pts, st, desc = 10, "neutral", "RSI 계산 중"
    score += pts
    checks.append({"factor": "과열·침체", "score": pts, "max": 20, "status": st, "detail": desc})

    # 4. Volume Flow (0~20)
    if vol_ratio is not None:
        if vol_ratio >= 1.8:
            pts, st, desc = 18, "ok", f"20일 평균 대비 거래량 {vol_ratio:.2f}배 급증"
            tips.append(f"거래량이 평소 대비 {vol_ratio:.1f}배 터졌습니다. 관련 뉴스와 방향성을 반드시 확인하세요.")
            signals.append({
                "ticker": ticker, "name": name, "badge": "거래량 급증", "tone": "buy" if (ind.get("ret_1d_pct") or 0) >= 0 else "sell",
                "metric": f"거래량 {vol_ratio:.2f}x · 1D {(ind.get('ret_1d_pct') or 0):+.2f}%",
                "tip": "평소보다 큰 거래량이 유입되었습니다. 관계 그래프에서 당일 이슈 뉴스를 확인하세요.",
            })
        elif vol_ratio >= 1.0:
            pts, st, desc = 16, "ok", f"거래량 양호 ({vol_ratio:.2f}x)"
        else:
            pts, st, desc = 10, "neutral", f"거래량 한산 ({vol_ratio:.2f}x)"
    else:
        pts, st, desc = 10, "neutral", "거래량 확인 중"
    score += pts
    checks.append({"factor": "거래량", "score": pts, "max": 20, "status": st, "detail": desc})

    # 5. Price Position (0~15)
    if close and bb_low and bb_up and bb_up > bb_low:
        bb_pos = (close - bb_low) / (bb_up - bb_low)
        if bb_pos <= 0.15:
            pts, st, desc = 13, "ok", "볼린저 하단 근접 (기술적 반등 영역)"
            signals.append({
                "ticker": ticker, "name": name, "badge": "볼린저 하단", "tone": "buy",
                "metric": f"밴드 위치 {bb_pos * 100:.0f}%",
                "tip": "통계적 변동성 하단에 근접했습니다. 반등 캔들 출현 여부를 지켜보세요.",
            })
        elif bb_pos >= 0.9:
            pts, st, desc = 7, "warn", "볼린저 상단 근접 (단기 저항 영역)"
        else:
            pts, st, desc = 14, "ok", f"볼린저 밴드 중단 안정권 ({bb_pos * 100:.0f}%)"
    else:
        pts, st, desc = 9, "neutral", "밴드 위치 계산 중"
    score += pts
    checks.append({"factor": "가격 위치", "score": pts, "max": 15, "status": st, "detail": desc})

    if from_52w is not None and from_52w <= -30.0:
        signals.append({
            "ticker": ticker, "name": name, "badge": "낙폭 과대", "tone": "hold",
            "metric": f"52주 고점 대비 {from_52w:.1f}%",
            "tip": "52주 고점 대비 크게 하락한 구간입니다. 실적·뉴스로 펀더멘털 훼손 여부를 점검하세요.",
        })
    elif from_52w is not None and from_52w >= -3.0:
        signals.append({
            "ticker": ticker, "name": name, "badge": "신고가 근접", "tone": "buy",
            "metric": f"52주 고점 대비 {from_52w:.1f}%",
            "tip": "52주 신고가 돌파를 시도 중입니다. 강한 추세지만 변동성 관리가 필요합니다.",
        })

    if not tips:
        tips.append("특이 과열·과매도 신호 없이 중립 구간입니다. 뉴스와 AI 리포트로 모멘텀을 점검해 보세요.")

    grade = "강세 양호" if score >= 75 else ("중립 관망" if score >= 50 else "약세 주의")
    grade_tone = "buy" if score >= 75 else ("hold" if score >= 50 else "sell")

    return {
        "score": int(score),
        "grade": grade,
        "grade_tone": grade_tone,
        "checks": checks,
        "tips": tips[:3],
        "signals": signals,
    }


def load_cached_df(ticker: str) -> pd.DataFrame:
    rows = get_price_history_rows(ticker, days=DATA_RETENTION_DAYS)
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.set_index("trade_date").rename(
        columns={
            "open": "Open",
            "high": "High",
            "low": "Low",
            "close": "Close",
            "volume": "Volume",
        }
    )
    return add_technical_indicators(df)


def sync_market_data(run_ai: bool = False) -> dict[str, Any]:
    """
    Syncs real OHLCV data (last 90 days saved to PostgreSQL) for all watchlist stocks,
    optionally runs Gemini AI analysis, and purges data older than 90 days.
    """
    watchlist = get_watchlist(active_only=True)
    if not watchlist:
        return {"updated": 0, "ai_ran": 0, "purged": purge_old_data(), "errors": ["관심 종목이 없습니다."]}

    api_key, _ = get_active_gemini_config()
    can_run_ai = run_ai and bool(api_key)
    updated = 0
    ai_ran = 0
    ai_skipped = 0
    errors: list[str] = []
    snapshots: list[dict[str, Any]] = []

    for item in watchlist:
        ticker = item["ticker"]
        name = item["name"]
        try:
            # Fetch 6mo so 60-day SMA is accurate, while save_db=True keeps only latest 90 days in DB
            df = fetch_ohlcv(ticker, period="6mo", save_db=True)
            if df.empty:
                errors.append(f"{ticker}: 시세 데이터 없음")
                continue
            updated += 1
            latest_trade_date = df.index[-1].date()
            df_ind = add_technical_indicators(df)
            ind = summarize_latest_indicators(df_ind)
            snapshots.append(
                {
                    "ticker": ticker,
                    "name": name,
                    "currency": item.get("currency", "KRW"),
                    "date": ind.get("date"),
                    "close": ind.get("close"),
                    "rsi14": ind.get("rsi14"),
                }
            )

            if can_run_ai:
                latest = get_latest_ai_report(ticker)
                already_analyzed_for_trade_day = False
                if latest:
                    if latest.get("trade_date") and latest["trade_date"] >= latest_trade_date:
                        already_analyzed_for_trade_day = True
                    elif latest.get("analyzed_at") and latest["analyzed_at"].date() == date.today():
                        already_analyzed_for_trade_day = True

                if not already_analyzed_for_trade_day:
                    analyze_stock_with_ai(ticker, name, df_with_ind=df_ind)
                    ai_ran += 1
                else:
                    ai_skipped += 1
        except Exception as e:
            errors.append(f"{ticker}: {e}")

    purged = purge_old_data(DATA_RETENTION_DAYS)
    alert_res = {}
    try:
        from alerts import check_and_dispatch_alerts
        alert_res = check_and_dispatch_alerts(snapshots)
    except Exception as e:
        errors.append(f"알림 점검 오류: {e}")

    graph_res = {}
    try:
        from graph_rag import sync_knowledge_graph
        graph_res = sync_knowledge_graph(use_ai=can_run_ai)
    except Exception as e:
        errors.append(f"그래프 동기화 오류: {e}")

    return {
        "updated": updated,
        "ai_ran": ai_ran,
        "ai_skipped": ai_skipped,
        "purged": purged,
        "alerts": alert_res,
        "graph": graph_res,
        "errors": errors,
    }


def run_backtest(
    df: pd.DataFrame,
    strategy: str,
    initial_capital: float = 10_000_000.0,
    fee_pct: float = 0.015,
    stop_loss_pct: float = 0.0,
    take_profit_pct: float = 0.0,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Runs historical backtest on real historical OHLCV data (in-memory, does not bloat DB).
    """
    params = params or {}
    data = add_technical_indicators(df)
    if len(data) < 30:
        raise ValueError("백테스팅을 위한 데이터가 부족합니다 (최소 30거래일 필요).")

    fee_rate = fee_pct / 100.0
    close = data["Close"]

    if strategy == "SMA_CROSS":
        sw = int(params.get("short_window", 20))
        lw = int(params.get("long_window", 60))
        data["STRAT_FAST"] = close.rolling(sw).mean()
        data["STRAT_SLOW"] = close.rolling(lw).mean()
    elif strategy == "BB_REVERSION":
        bw = int(params.get("bb_window", 20))
        bstd = float(params.get("bb_std", 2.0))
        mid = close.rolling(bw).mean()
        std = close.rolling(bw).std()
        data["STRAT_BB_MID"] = mid
        data["STRAT_BB_UP"] = mid + bstd * std
        data["STRAT_BB_LOW"] = mid - bstd * std

    cash = float(initial_capital)
    shares = 0.0
    entry_price = 0.0
    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []

    bh_start_price = float(close.iloc[0])
    bh_shares = (initial_capital * (1 - fee_rate)) / bh_start_price

    months = sorted(set((idx.year, idx.month) for idx in data.index))
    dca_chunk = initial_capital / max(len(months), 1)
    bought_months: set[tuple[int, int]] = set()

    for _, (idx, row) in enumerate(data.iterrows()):
        price = float(row["Close"])
        if price <= 0 or np.isnan(price):
            continue

        if strategy == "MONTHLY_DCA":
            ym = (idx.year, idx.month)
            if ym not in bought_months and cash >= 1.0:
                spend = min(cash, dca_chunk)
                qty = (spend * (1 - fee_rate)) / price
                shares += qty
                cash -= spend
                bought_months.add(ym)
                trades.append(
                    {
                        "date": idx,
                        "side": "BUY",
                        "price": price,
                        "quantity": qty,
                        "pnl_pct": None,
                        "reason": f"{ym[0]}-{ym[1]:02d} 월 적립식 매수",
                    }
                )
        else:
            sold_this_bar = False
            if shares > 0 and entry_price > 0:
                curr_pnl = (price / entry_price - 1) * 100
                sell_reason = None
                if stop_loss_pct > 0 and curr_pnl <= -stop_loss_pct:
                    sell_reason = f"손절 ({curr_pnl:.1f}%)"
                elif take_profit_pct > 0 and curr_pnl >= take_profit_pct:
                    sell_reason = f"익절 (+{curr_pnl:.1f}%)"

                if sell_reason:
                    cash += shares * price * (1 - fee_rate)
                    trades.append(
                        {
                            "date": idx,
                            "side": "SELL",
                            "price": price,
                            "quantity": shares,
                            "pnl_pct": round(curr_pnl, 2),
                            "reason": sell_reason,
                        }
                    )
                    shares = 0.0
                    entry_price = 0.0
                    sold_this_bar = True

            buy_signal = False
            sell_signal = False
            buy_reason = ""
            sell_reason = ""

            if strategy == "SMA_CROSS":
                fast = row.get("STRAT_FAST")
                slow = row.get("STRAT_SLOW")
                if pd.notna(fast) and pd.notna(slow):
                    if fast > slow:
                        buy_signal = True
                        buy_reason = f"골든크로스 (SMA{params.get('short_window', 20)}>{params.get('long_window', 60)})"
                    elif fast < slow:
                        sell_signal = True
                        sell_reason = f"데드크로스 (SMA{params.get('short_window', 20)}<{params.get('long_window', 60)})"
            elif strategy == "RSI_REVERSAL":
                rsi = row.get("RSI14")
                rsi_buy = float(params.get("rsi_buy", 32))
                rsi_sell = float(params.get("rsi_sell", 70))
                if pd.notna(rsi):
                    if rsi <= rsi_buy:
                        buy_signal = True
                        buy_reason = f"RSI 과매도 ({rsi:.1f} <= {rsi_buy:.0f})"
                    elif rsi >= rsi_sell:
                        sell_signal = True
                        sell_reason = f"RSI 과매수 ({rsi:.1f} >= {rsi_sell:.0f})"
            elif strategy == "BB_REVERSION":
                up = row.get("STRAT_BB_UP")
                low = row.get("STRAT_BB_LOW")
                if pd.notna(up) and pd.notna(low):
                    if price <= low:
                        buy_signal = True
                        buy_reason = "볼린저 하단 터치 매수"
                    elif price >= up:
                        sell_signal = True
                        sell_reason = "볼린저 상단 도달 매도"

            if not sold_this_bar:
                if shares == 0 and buy_signal and cash > 0:
                    qty = (cash * (1 - fee_rate)) / price
                    shares = qty
                    entry_price = price
                    cash = 0.0
                    trades.append(
                        {
                            "date": idx,
                            "side": "BUY",
                            "price": price,
                            "quantity": qty,
                            "pnl_pct": None,
                            "reason": buy_reason,
                        }
                    )
                elif shares > 0 and sell_signal:
                    curr_pnl = (price / entry_price - 1) * 100 if entry_price else 0.0
                    cash += shares * price * (1 - fee_rate)
                    trades.append(
                        {
                            "date": idx,
                            "side": "SELL",
                            "price": price,
                            "quantity": shares,
                            "pnl_pct": round(curr_pnl, 2),
                            "reason": sell_reason,
                        }
                    )
                    shares = 0.0
                    entry_price = 0.0

        total_val = cash + shares * price
        bh_val = bh_shares * price
        equity_curve.append(
            {
                "date": idx,
                "strategy_value": total_val,
                "bh_value": bh_val,
                "strategy_ret_pct": (total_val / initial_capital - 1) * 100,
                "bh_ret_pct": (bh_val / initial_capital - 1) * 100,
            }
        )

    eq_df = pd.DataFrame(equity_curve).set_index("date")
    trades_df = pd.DataFrame(trades)

    final_val = float(eq_df["strategy_value"].iloc[-1])
    total_ret = (final_val / initial_capital - 1) * 100
    bh_ret = (float(eq_df["bh_value"].iloc[-1]) / initial_capital - 1) * 100

    days = max((eq_df.index[-1] - eq_df.index[0]).days, 1)
    years = days / 365.25
    cagr = ((final_val / initial_capital) ** (1 / years) - 1) * 100 if years > 0.05 else total_ret

    rolling_max = eq_df["strategy_value"].cummax()
    mdd = float(((eq_df["strategy_value"] / rolling_max - 1) * 100).min())

    daily_ret = eq_df["strategy_value"].pct_change().dropna()
    sharpe = (
        float((daily_ret.mean() / daily_ret.std()) * np.sqrt(252))
        if len(daily_ret) > 2 and daily_ret.std() > 0
        else 0.0
    )

    sell_trades = trades_df[trades_df["side"] == "SELL"] if not trades_df.empty else pd.DataFrame()
    win_rate = float((sell_trades["pnl_pct"] > 0).mean() * 100) if not sell_trades.empty else None

    return {
        "data": data,
        "equity_df": eq_df,
        "trades_df": trades_df,
        "metrics": {
            "final_value": round(final_val, 0),
            "total_return_pct": round(total_ret, 2),
            "bh_return_pct": round(bh_ret, 2),
            "alpha_pct": round(total_ret - bh_ret, 2),
            "cagr_pct": round(cagr, 2),
            "mdd_pct": round(mdd, 2),
            "sharpe": round(sharpe, 2),
            "win_rate_pct": round(win_rate, 1) if win_rate is not None else None,
            "num_trades": int(len(trades_df)),
        },
    }


def compare_all_strategies(
    df: pd.DataFrame,
    initial_capital: float = 10_000_000.0,
    stop_loss_pct: float = 0.0,
    take_profit_pct: float = 0.0,
) -> list[dict[str, Any]]:
    """Runs all 4 built-in strategies + Buy & Hold benchmark and returns a ranked comparison table."""
    specs = [
        ("SMA_CROSS", "이동평균선 교차 (20/60)", {"short_window": 20, "long_window": 60}),
        ("RSI_REVERSAL", "RSI 역추세 (32/70)", {"rsi_buy": 32, "rsi_sell": 70}),
        ("BB_REVERSION", "볼린저밴드 반등 (20, 2σ)", {"bb_window": 20, "bb_std": 2.0}),
        ("MONTHLY_DCA", "월 정액 적립식 (DCA)", {}),
    ]
    rows = []
    bh_ref = None
    for code, label, params in specs:
        res = run_backtest(
            df,
            strategy=code,
            initial_capital=initial_capital,
            fee_pct=0.015,
            stop_loss_pct=stop_loss_pct,
            take_profit_pct=take_profit_pct,
            params=params,
        )
        m = res["metrics"]
        if bh_ref is None:
            eq = res["equity_df"]["bh_value"]
            bh_mdd = float(((eq / eq.cummax() - 1) * 100).min())
            bh_dr = eq.pct_change().dropna()
            bh_sharpe = float((bh_dr.mean() / bh_dr.std()) * np.sqrt(252)) if len(bh_dr) > 2 and bh_dr.std() > 0 else 0.0
            bh_ref = {
                "strategy": "BUY_AND_HOLD",
                "label": "단순 보유 (벤치마크)",
                "total_return_pct": m["bh_return_pct"],
                "alpha_pct": 0.0,
                "mdd_pct": round(bh_mdd, 2),
                "sharpe": round(bh_sharpe, 2),
                "win_rate_pct": None,
                "num_trades": 1,
            }
        rows.append(
            {
                "strategy": code,
                "label": label,
                "total_return_pct": m["total_return_pct"],
                "alpha_pct": m["alpha_pct"],
                "mdd_pct": m["mdd_pct"],
                "sharpe": m["sharpe"],
                "win_rate_pct": m["win_rate_pct"],
                "num_trades": m["num_trades"],
            }
        )
    if bh_ref:
        rows.append(bh_ref)
    rows.sort(key=lambda x: x["total_return_pct"], reverse=True)
    return rows
