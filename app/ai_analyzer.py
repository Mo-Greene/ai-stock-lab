import json
import re
from typing import Any

from google import genai
from google.genai import types

from config import DEFAULT_GEMINI_MODEL, ENV_GEMINI_API_KEY
from data_fetcher import (
    add_technical_indicators,
    fetch_fundamentals,
    fetch_news,
    fetch_ohlcv,
    summarize_latest_indicators,
)
from db import get_setting, save_ai_report


def get_active_gemini_config() -> tuple[str, str]:
    api_key = get_setting("gemini_api_key", "").strip() or ENV_GEMINI_API_KEY
    model = get_setting("gemini_model", "").strip() or DEFAULT_GEMINI_MODEL
    return api_key, model


def test_gemini_connection(api_key: str, model: str) -> tuple[bool, str]:
    if not api_key:
        return False, "Gemini API 키가 비어 있습니다."
    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=model,
            contents="Respond with only the word OK.",
        )
        text = (resp.text or "").strip()
        return True, f"연결 성공 ({model}): {text[:40]}"
    except Exception as e:
        return False, f"연결 실패: {e}"


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        return json.loads(match.group(0))
    raise ValueError(f"AI 응답에서 JSON을 파싱할 수 없습니다: {text[:200]}")


def analyze_stock_with_ai(
    ticker: str,
    stock_name: str,
    df_with_ind=None,
) -> dict[str, Any]:
    api_key, model_name = get_active_gemini_config()
    if not api_key:
        raise RuntimeError(
            "Gemini API 키가 설정되지 않았습니다. [설정] 탭에서 무료 Gemini API 키를 입력해 주세요."
        )

    if df_with_ind is None or df_with_ind.empty:
        raw_df = fetch_ohlcv(ticker, period="1y", save_db=True)
        df_with_ind = add_technical_indicators(raw_df)

    if df_with_ind.empty:
        raise RuntimeError(f"시세 데이터를 불러오지 못했습니다: {ticker}")

    indicators = summarize_latest_indicators(df_with_ind)
    fundamentals = fetch_fundamentals(ticker)
    news_items = fetch_news(ticker, stock_name, limit=8)

    news_text = "\n".join(
        f"- [{n.get('source', '')}] {n.get('title', '')} ({n.get('published', '')})"
        for n in news_items
    ) or "- 최근 수집된 주요 뉴스 없음"

    prompt = f"""당신은 냉철하고 객관적인 시니어 주식 애널리스트입니다.
아래 제공된 실제 기술적 지표, 펀더멘털 정보, 최신 뉴스를 종합 분석해 가상 투자 시뮬레이션용 리포트를 작성하세요.
과장하지 말고 근거 중심으로 판단하며, 반드시 아래 JSON 형식으로만 응답하세요.

[종목 정보]
- 티커: {ticker}
- 종목명: {stock_name}
- 섹터/산업: {fundamentals.get('sector')} / {fundamentals.get('industry')}
- 통화: {fundamentals.get('currency')}
- PER / Forward PER / PBR: {fundamentals.get('pe_ratio')} / {fundamentals.get('forward_pe')} / {fundamentals.get('pb_ratio')}
- 52주 최고/최저: {fundamentals.get('high_52w')} / {fundamentals.get('low_52w')}

[최신 기술적 지표 ({indicators.get('date')})]
{json.dumps(indicators, ensure_ascii=False, indent=2)}

[최신 뉴스 헤드라인]
{news_text}

[응답 JSON 스키마]
{{
  "action": "BUY" | "HOLD" | "SELL",
  "confidence": 0~100 사이 정수 (판단 확신도),
  "score": -100~100 사이 정수 (-100 매우 부정적, 0 중립, +100 매우 긍정적),
  "summary": "한국어로 핵심 투자 의견 2~3문장 요약",
  "technical_view": "한국어로 추세·이동평균선·RSI·MACD·거래량 해석 2~3문장",
  "news_view": "한국어로 뉴스·펀더멘털 관점 핵심 요약 2~3문장",
  "risks": "한국어로 주의해야 할 리스크 요인 1~2문장"
}}
"""

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.3,
        ),
    )

    parsed = _extract_json(response.text or "")
    action = str(parsed.get("action", "HOLD")).upper().strip()
    if action not in ("BUY", "HOLD", "SELL"):
        action = "HOLD"

    confidence = max(0, min(100, int(parsed.get("confidence", 50))))
    score = max(-100, min(100, int(parsed.get("score", 0))))
    summary = str(parsed.get("summary", "요약 없음")).strip()
    technical_view = str(parsed.get("technical_view", "")).strip()
    news_view = str(parsed.get("news_view", "")).strip()
    risks = str(parsed.get("risks", "")).strip()
    price_now = float(indicators["close"])

    report_id = save_ai_report(
        ticker=ticker,
        action=action,
        confidence=confidence,
        score=score,
        summary=summary,
        technical_view=technical_view,
        news_view=news_view,
        risks=risks,
        model_name=model_name,
        price_at_analysis=price_now,
        raw_json=parsed,
        trade_date=indicators.get("date"),
    )

    return {
        "id": report_id,
        "ticker": ticker,
        "action": action,
        "confidence": confidence,
        "score": score,
        "summary": summary,
        "technical_view": technical_view,
        "news_view": news_view,
        "risks": risks,
        "model_name": model_name,
        "price_at_analysis": price_now,
        "news": news_items,
    }
