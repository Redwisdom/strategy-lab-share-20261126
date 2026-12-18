# 퀀트 매매 전략 교차 검증 공유 아카이브 (`2026-11-26`)

> 본 저장소는 지인과의 **전략 논의 및 클로드(Claude) 교차 검증**을 위해 오늘 진행한 모든 프롬프트·백테스트 코드·결과 리포트·TradingView Pine Script v6·발표 PPT를 한 곳에 정리한 **임시 공개 공유본**입니다.

---

## 1. 클로드(Claude) 교차 검증 — 바로 시작하기

아래 2개 파일을 다운로드하거나 내용을 복사해 클로드 채팅창에 붙여넣으면 전체 논의 내용과 전략 수치를 바로 교차 검증할 수 있습니다.

1. **[`claude_cross_check_package.md`](claude_cross_check_package.md)** — **올인원 브리핑 + 클로드 비판적 교차검증 요청 프롬프트 포함** *(먼저 보시는 것을 추천!)*
2. **[`today_prompts_2026-11-26.txt`](today_prompts_2026-11-26.txt)** — **오늘 진행한 프롬프트 시간순 모음 (1~16번)**
3. **[`docs/presentations/crypto_strategy_review_s1_vs_s2.pptx`](docs/presentations/crypto_strategy_review_s1_vs_s2.pptx)** — **14슬라이드 종합 논의용 PPT 발표 자료**

---

## 2. 검증 전략 4종 및 코드·리포트 목차

| 전략 | 핵심 로직 | Python 전략 코드 | TradingView Pine v6 | 상세 분석 리포트 |
| :--- | :--- | :--- | :--- | :--- |
| **Strategy 01** | `SMMA(7) × MA(50)` + 횡보장 필터(`ATR / MA50기울기 / ADX`) | [`smma_ma_cross.py`](src/binance_lab/strategies/smma_ma_cross.py) | [지표](pinescript/smma7_ma50_sideways_indicator.pine) · [전략](pinescript/smma7_ma50_sideways_strategy.pine) | [`strategy_01_smma7_ma50.md`](docs/strategy_01_smma7_ma50.md) |
| **Strategy 02** | `CRS(365, 90)` 밴드 `±50` 돌파 + `0`선 청산 | [`crs_trend.py`](src/binance_lab/strategies/crs_trend.py) | [통합지표](pinescript/hybrid_crs_smma_indicator.pine) | [바이낸스 선물 20종목](docs/strategy_02_crs_top20.md) · [업비트 현물 17종목](docs/strategy_02_crs_upbit_spot.md) |
| **Strategy 03** | **S1 + S2 하이브리드** (`A: CRS>0+S1`, `B: CRS50+빠른청산`, `C: CRS25+2중청산`) | [`hybrid_crs_smma.py`](src/binance_lab/strategies/hybrid_crs_smma.py) | [지표](pinescript/hybrid_crs_smma_indicator.pine) · [전략](pinescript/hybrid_crs_smma_strategy.pine) | [통합비교](docs/strategy_03_hybrid_s1_s2.md) · [빗썸 현물 100%](docs/strategy_03_bithumb_spot_100.md) |
| **Strategy 04** | **4 Stochastics 리본 (YSLee)** (`K=676, D=19/38/156/500`, M1~M4) | [`four_stoch_ribbon.py`](src/binance_lab/strategies/four_stoch_ribbon.py) | [v6 지표](pinescript/four_stoch_ribbon_indicator.pine) · [v6 전략](pinescript/four_stoch_ribbon_strategy.pine) | [선물·현물·TQQQ 통합비교](docs/strategy_04_four_stoch_ribbon.md) |

### 타 자산군(주식·ETF) 11.9년 교차 검증 (`2015-01-02 ~ 2026-11-25`, `100만원` · 시드 `100%`)
- **코스닥 개별주 우리로(`046970.KQ`)**: [`docs/krx_wooriro_046970_analysis.md`](docs/krx_wooriro_046970_analysis.md) · [`scripts/run_wooriro_backtest.py`](scripts/run_wooriro_backtest.py)
- **미국 나스닥 3배 ETF `TQQQ`**: [`docs/us_tqqq_2015_2026_analysis.md`](docs/us_tqqq_2015_2026_analysis.md) · [`scripts/run_tqqq_backtest.py`](scripts/run_tqqq_backtest.py)

---

## 3. 인터랙티브 HTML 차트 대시보드 (`interactive_reports/`)

다운로드 후 웹 브라우저(Chrome/Safari/Edge)로 여시면 시드 변화 그래프·MDD·연도별 수익률·거래 내역을 인터랙티브하게 확인하실 수 있습니다.

- [`interactive_reports/smma7_ma50_sideways_filters_dashboard.html`](interactive_reports/smma7_ma50_sideways_filters_dashboard.html) — Strategy 01 횡보장 필터 비교
- [`interactive_reports/crs_top20_unified_report.html`](interactive_reports/crs_top20_unified_report.html) — Strategy 02 바이낸스 선물 Top-20
- [`interactive_reports/upbit_spot_crs_2018_2026_report.html`](interactive_reports/upbit_spot_crs_2018_2026_report.html) — Strategy 02 업비트 현물 17종목 (8.9년)
- [`interactive_reports/hybrid_s1_s2_report.html`](interactive_reports/hybrid_s1_s2_report.html) — Strategy 03 S1+S2 하이브리드 전 시장 통합
- [`interactive_reports/wooriro_046970_report.html`](interactive_reports/wooriro_046970_report.html) — 코스닥 우리로(`046970`) 11.9년 검증
- [`interactive_reports/tqqq_2015_2026_report.html`](interactive_reports/tqqq_2015_2026_report.html) — 미국 나스닥 `TQQQ` 11.9년 검증
- [`interactive_reports/four_stoch_v6_report.html`](interactive_reports/four_stoch_v6_report.html) — Strategy 04 (`4 Stochastics`) 선물·현물·TQQQ 3대 시장 비교
- [`interactive_reports/upbit_btc_eth_hybrid_report.html`](interactive_reports/upbit_btc_eth_hybrid_report.html) — 업비트 BTC·ETH 하이브리드 상세 비교
- [`interactive_reports/upbit_timeframes_btc_eth_report.html`](interactive_reports/upbit_timeframes_btc_eth_report.html) — 업비트 BTC·ETH 멀티 타임프레임(`1h/4h/8h/1D`) 비교
- [`interactive_reports/crs_2026_5m_scalper_report.html`](interactive_reports/crs_2026_5m_scalper_report.html) — 2026 5분봉 CRS 스캘핑 연구

---

## 4. 자동화 봇 · 4시간봉 멀티마켓 스캐너 · 웹/APK 플랫폼 (최신 업데이트)

- **전 시장 4시간봉 `S2 + 하이브리드 C` 텔레그램 스캐너 (`bots/s2_scanner/`, `watchlists/`)**
  - 대상: 한국 주식/지수(`120`종목) · 미국 주식/ETF(`75`종목) · 업비트 원화(`297`종목) 총 `492`종목
  - 시그널 상태: `🟢 신규 매수` / `🔴 매도 추천` / `🟡 매수 준비` / `🟠 매도 임박` (`국주 → 미주 → 업빗` 그룹 정렬)
  - 가이드 & 종목 목록: [`docs/s2_scanner_guide.md`](docs/s2_scanner_guide.md) · [`docs/channel_watchlist_notice.md`](docs/channel_watchlist_notice.md)
  - GitHub Actions 워크플로우: [`.github/workflows/s2_scanner.yml`](.github/workflows/s2_scanner.yml) · [`.github/workflows/post_watchlist_notice.yml`](.github/workflows/post_watchlist_notice.yml)
- **빗썸 현물 S2 자동매매 봇 (`bots/bithumb_s2/`, `deploy/`)**
  - `CRS(365, 90) ±50` BTC+ETH 50:50 현물 자동매매 봇 및 AWS Lightsail 배포 스크립트
  - 가이드: [`docs/bithumb_s2_bot_aws_guide.md`](docs/bithumb_s2_bot_aws_guide.md)
- **CRS 웹 대시보드 · Android APK · 서버 플랫폼 (`crs_platform/`)**
  - 웹/모바일 UI, 백테스트/모의투자/실매매 API 서버, Android APK 빌드 소스 *(모든 개인키·IP·도메인 제거 완료)*
  - 안내: [`crs_platform/README.md`](crs_platform/README.md) · [`crs_platform/server/README.md`](crs_platform/server/README.md)

---

## 5. 백테스트 엔진 및 직접 재현 방법

- **핵심 시뮬레이션 엔진**: [`src/binance_lab/engine/simulator.py`](src/binance_lab/engine/simulator.py) (`t`봉 종가 시그널 → `t+1`봉 시가 체결, 미래참조 차단, 수수료·슬리피지·펀딩비·격리마진 청산 반영)
- **데이터 수집기**: [`binance_vision.py`](src/binance_lab/data/binance_vision.py) (바이낸스 선물) · [`upbit.py`](src/binance_lab/data/upbit.py) (업비트 현물) · [`bithumb.py`](src/binance_lab/data/bithumb.py) (빗썸 현물)
- **단위 테스트 실행 (`24 passed`)**:
  ```bash
  python3 -m venv .venv && source .venv/bin/activate
  pip install -e ".[dev]"
  pytest
  ```
