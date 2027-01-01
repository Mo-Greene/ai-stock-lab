# STOCKLAB

**실제 국내(코스피·코스닥) · 미국(나스닥·S&P500·ETF) 시장 데이터 기반 주식 인사이트 & 근거 중심 GraphRAG 분석 플랫폼**

개인 홈서버(미니PC) 또는 로컬 Docker 환경에서 24시간 가볍게 운영할 수 있도록 만든 셀프호스팅 주식 리서치 도구입니다.
가상 계좌나 자동 주문 없이 **실제 시장 데이터와 검증된 원문 뉴스 근거**로 종목을 분석하고 전략을 검증하는 데 집중합니다.

---

## 프로젝트 개요 및 핵심 설계 원칙

* **실제 데이터 중심 · 제로 추측**: Yahoo Finance 실제 일봉 시세, 공식 섹터 분류, Google News RSS · Yahoo Finance 실시간 기사만 사용합니다.
* **100% 근거 기반 GraphRAG**: 하드코딩된 종목 관계 없이, **실측 90일 수익률 상관계수 · 공식 섹터 · 원문 기사 ID가 강제 바인딩된 뉴스/AI 추출**만으로 지식 그래프를 구축합니다.
* **DB 최대 3개월(90일) 자동 보존**: 홈서버 디스크와 DB 용량을 깔끔하게 유지하기 위해 최근 90일치 시세·AI 리포트·뉴스 메타데이터(제목+URL)만 보관하고 초과분은 자동 삭제합니다. (백테스팅용 장기 데이터는 메모리에서만 계산)
* **주말·공휴일 자동 대응**: 현지 거래소 시간과 실제 최신 거래일을 대조해 휴장일을 자동 감지하며, 새 거래일이 없는 휴장일에는 스케줄러의 Gemini AI 호출을 자동으로 건너뜁니다.
* **시크릿 제로 노출 & 버전 기반 CI/CD**: 코드와 저장소에는 어떠한 키·비밀번호·서버 IP도 저장하지 않으며, GitHub Actions 시크릿 스캔을 통과한 버전 태그(`v*`)만 Tailscale OAuth(일회성)를 통해 배포합니다.

---

## 화면 미리보기

### 1. 대시보드 — 시장 현황 & 오늘의 주목 시그널
실제 코스피 · 나스닥 · S&P 500 · 원/달러 지수, KR/US 장 상태(개장/마감/휴장일), 90일 시세에서 자동 포착된 **`오늘의 주목 시그널`**(볼린저 하단 · 과매도 · 모멘텀 반등 · 거래량 급증), 관심 종목별 **컨디션 점수(0~100점)**를 한눈에 확인합니다.

![대시보드 화면](docs/screenshots/01-dashboard.png)

### 2. 종목 분석 — TradingView 차트 & 5항목 정량 컨디션 체크
3개월 조회 시에도 워밍업 계산으로 20일선·60일선·볼린저밴드·RSI(14)가 전 구간 끊김 없이 그려집니다.
차트 아래 **`실시간 정량 컨디션 체크`**(추세 · 모멘텀 · 과열/침체 · 거래량 · 가격 위치 5칸 바 + 실전 체크 포인트)와 Gemini AI 애널리스트 리포트, 최근 90일 사후 수익률 추적을 제공합니다.

![종목 분석 화면](docs/screenshots/02-analysis.png)

### 3. 관계 그래프 — 100% 근거 기반 GraphRAG & 연결 뉴스
`Cytoscape.js`로 티커 간 실측 90일 `동반 변동(상관계수)`, `공식 섹터`, `실제 뉴스 이슈` 연결을 시각화합니다.
노드나 연결선을 클릭하면 우측 인스펙터에서 **근거 유형(`실측 통계` · `공식 섹터` · `실제 뉴스` · `AI 인용`)과 직접 연결된 실제 기사 원문**을 바로 확인할 수 있으며, 하단 GraphRAG 질의응답으로 교차 검증할 수 있습니다.

![관계 그래프 화면](docs/screenshots/03-graph.png)

### 4. 과거 백테스팅 — 전략 vs 단순 보유 검증
실제 과거 시세(6개월~5년)에 **이동평균선 교차 · RSI 역추세 · 볼린저밴드 반등 · 월 정액 적립식(DCA)** 전략과 손절/익절·수수료(`0.015%`)를 적용해 단순 보유 대비 수익률, CAGR, 최대낙폭(MDD), 승률, 매매 타점 차트를 검증합니다. *(DB에 저장하지 않고 메모리에서만 계산)*

![백테스팅 화면](docs/screenshots/04-backtest.png)

### 5. 설정 (다크 모드 지원) — Gemini AI · DB 90일 보존 · 관심 종목
우상단 아이콘으로 라이트/다크 모드를 자유롭게 전환할 수 있으며, 관심 종목 관리(국내 6자리 코드 자동 `.KS`/`.KQ` 판별), Gemini API 키 연결 테스트, DB 90일 보존 현황 및 즉시 정리 기능을 제공합니다.

![설정 다크 모드 화면](docs/screenshots/05-settings-dark.png)

---

## 매일 3분 투자 인사이트 활용 동선

1. **대시보드 (10초)**: 4대 시장 지수와 **`오늘의 주목 시그널`**에서 당일 특이 종목 확인 → 카드 클릭으로 종목 분석 이동
2. **종목 분석 (1분)**: 캔들차트 + **5항목 정량 컨디션 스코어(0~100)** + 체크 포인트 3줄 점검 → 필요 시 `AI 분석 실행`으로 뉴스·재무 종합 리포트 생성
3. **관계 그래프 (1분)**: 해당 종목과 최근 90일간 동반 변동한 종목, 뉴스로 엮인 테마·기업을 **실제 원문 기사 링크**로 교차 검증
4. **백테스팅 (선택)**: 매수 전 전략의 과거 승률과 최대낙폭(MDD) 확인

---

## 시스템 아키텍처 및 데이터 흐름

```text
[Yahoo Finance (yfinance)] ──► 실제 일봉 시세 · 지수 · 공식 섹터
[Google News RSS / Yahoo]  ──► 실제 최신 뉴스 (제목 + URL 메타데이터)
                                      │
                                      ▼
                     ┌────────────────────────────────┐
                     │   FastAPI + APScheduler (App)  │
                     │  • 지표 워밍업 & 5항목 스코어  │
                     │  • 100% 근거 기반 GraphRAG     │
                     │  • Gemini API (선택 · 출처강제)│
                     │  • 휴장일 감지 & 90일 자동정리 │
                     └───────────────┬────────────────┘
                                     │
                 ┌───────────────────┴───────────────────┐
                 ▼                                       ▼
      [PostgreSQL 16 (90일 보존)]              [Web UI (Light / Dark)]
      • price_history / ai_reports             • TradingView Lightweight Charts
      • kg_nodes / kg_edges / kg_news          • Cytoscape.js GraphRAG Canvas
```

---

## 기술 스택 및 폴더 구조

* **Backend**: Python 3.12, FastAPI, Uvicorn, APScheduler, psycopg (PostgreSQL 16)
* **Data & AI**: yfinance, feedparser (Google News RSS), pandas, numpy, Google GenAI SDK (`gemini-2.5-flash`)
* **Frontend**: Vanilla HTML/CSS/JS, TradingView Lightweight Charts v4, Cytoscape.js v3, Pretendard (`tabular-nums`)
* **Infra & CI/CD**: Docker Compose, Tailscale (Zero-Port Exposure), GitHub Actions

```text
ai-stock-lab/
├── .github/workflows/ci-cd.yml  # 시크릿 스캔 · 문법/빌드 검증(CI) · 버전 태그 배포(CD)
├── Dockerfile
├── docker-compose.yml           # PostgreSQL 16 + FastAPI (환경변수 기반)
├── .env.example                 # 환경변수 템플릿 (실제 .env는 .gitignore 제외)
├── requirements.txt
├── docs/screenshots/            # 실제 화면 캡처 이미지
└── app/
    ├── api.py                   # FastAPI REST API & 정적 SPA 서빙
    ├── config.py                # 환경변수 · 시장 지수 · 90일 보존 정책
    ├── db.py                    # PostgreSQL 스키마 · 지식 그래프 CRUD · 90일 자동 Purge
    ├── data_fetcher.py          # 시세/워밍업 지표/지수/휴장일 감지/뉴스 수집
    ├── ai_analyzer.py           # Gemini 구조화 종목 리포트 생성
    ├── graph_rag.py             # 100% 근거 기반 지식 그래프 구축 · 엣지 인용 · GraphRAG QA
    ├── simulator.py             # 시그널 포착 · 5항목 스코어카드 · 과거 백테스팅
    ├── scheduler.py             # 장 마감 자동 동기화 & 휴장일 AI 스킵 스케줄러
    └── static/
        ├── index.html
        ├── styles.css
        └── app.js
```

---

## 로컬 개발 및 실행 방법

1. 환경변수 템플릿을 복사해 로컬 `.env` 파일을 생성합니다. (`.env`는 `.gitignore`에 의해 Git에서 제외됩니다.)
   ```powershell
   Copy-Item .env.example .env
   ```
2. `.env`의 `POSTGRES_PASSWORD`를 설정한 뒤 Docker Compose로 실행합니다.
   ```powershell
   docker compose up -d --build
   ```
3. 브라우저에서 `http://localhost:8501` 로 접속합니다.

---

## 버전 관리 및 CI/CD 배포 흐름

코드와 저장소에는 어떠한 비밀키·API 키·개인 IP·계정 정보도 포함하지 않습니다.

1. **로컬 개발 및 검증**: 로컬(`http://localhost:8501`)에서 기능과 UI를 먼저 검증
2. **CI (`main` 푸시 / PR)**: 민감 파일(`.env`, `*.key`, `*.pem`) 추적 여부 및 키 패턴 유출 자동 스캔 → Python 문법 체크 → Docker 빌드 테스트
3. **CD (버전 태그 배포)**: 검증된 커밋에 버전 태그를 발행하면 CI 통과 후 Tailscale OAuth(일회성)와 GitHub Secrets로 서버 자동 배포
   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```

### 필요한 GitHub Repository Secrets

| Secret 이름 | 설명 |
| :--- | :--- |
| `TS_OAUTH_CLIENT_ID` | Tailscale OAuth Client ID (`tag:ci` 권한) |
| `TS_OAUTH_SECRET` | Tailscale OAuth Secret |
| `DEPLOY_HOST` | 대상 서버 Tailscale IP |
| `DEPLOY_USER` | 대상 서버 SSH 계정명 |
| `DEPLOY_SSH_KEY` | 배포 전용 Ed25519 개인키 |
| `DEPLOY_PATH` | 서버 배포 경로 |
