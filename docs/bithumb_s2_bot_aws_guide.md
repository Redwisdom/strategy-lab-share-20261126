# 빗썸 S2 자동매매 봇 — AWS Lightsail 세팅 및 운영 가이드

## 0. 아키텍처 개요
- **전략**: S2 단독 (`CRS 365/90`, 밴드 `±50`, 0선 청산, 4h 종가 확정 기준)
- **종목 및 비중**: `KRW-BTC` 50% + `KRW-ETH` 50% (독립 가상 지갑, 시드 100% 투입 / 수수료 버퍼 0.5% 유지)
- **모드 전환**: `.env` 파일의 `DRY_RUN=true` (12월 모의 운영) → `DRY_RUN=false` (2027-01-01 실전 전환)
- **기록 및 리포트**: SQLite (`bot_data/bithumb_s2.db`) 일별 스냅샷 + 매일 09:05 KST 텔레그램 일/주/월/연/누적 리포트

---

## 1단계: AWS Lightsail 서버 만들기 (약 10분)

1. [AWS Lightsail 콘솔](https://lightsail.aws.amazon.com/) 로그인
   *(보안을 위해 AWS 계정 루트 2단계 인증(MFA)을 반드시 켜두세요.)*
2. **인스턴스 생성 (Create instance)** 클릭
3. 아래 항목 선택:
   - **리전(Region)**: `서울 (ap-northeast-2)`
   - **플랫폼**: `Linux/Unix`
   - **블루프린트**: `OS 전용 (OS Only)` → **`Ubuntu 24.04 LTS`**
   - **요금제**: `\$5/월 (RAM 512MB)` 또는 **`\$7/월 (RAM 1GB, 추후 주식·단타봇 확장 시 추천)`**
   - **인스턴스 이름**: `trading-bots-seoul`
4. **인스턴스 생성** 클릭 후 1~2분 대기 (`실행 중` 상태 확인)

---

## 2단계: 고정 IP (Static IP) 연결하기 (약 2분)

1. Lightsail 콘솔 상단 **네트워킹 (Networking)** 탭 → **고정 IP 생성 (Create static IP)**
2. 방금 만든 `trading-bots-seoul` 인스턴스에 연결
3. 발급된 **고정 IP 주소** (예: `13.124.xxx.xxx`)를 메모해 둡니다.
   - 이 IP는 서버를 재부팅해도 영구히 바뀌지 않으며, 나중에 빗썸 API 허용 IP에 등록합니다.

---

## 3단계: 원클릭 설치 (약 3분)

1. Lightsail 콘솔에서 `trading-bots-seoul` 클릭 → **브라우저를 사용하여 연결 (Connect using SSH)** 클릭
2. 검은 터미널 창이 열리면 아래 명령어를 붙여넣고 엔터:

```bash
git clone https://github.com/Redwisdom/binance-strategy-lab.git
cd binance-strategy-lab
bash deploy/aws_lightsail_setup.sh
```
*(비공개 저장소이므로 GitHub 로그인 또는 Personal Access Token 입력이 필요합니다.)*

---

## 4단계: `.env` 설정 및 12월 모의 운영(Dry-Run) 시작

1. 설정 파일 열기:
   ```bash
   nano ~/binance-strategy-lab/bots/bithumb_s2/.env
   ```
2. 12월 모의 테스트에서는 아래 2줄만 입력하고 저장(`Ctrl+O` → `Enter` → `Ctrl+X`):
   ```env
   DRY_RUN=true
   ENTER_IF_IN_CYCLE=true
   TELEGRAM_BOT_TOKEN=본인_텔레그램_토큰
   TELEGRAM_CHAT_ID=본인_숫자_ID
   ```
   *(모의 운영 중에는 빗썸 API 키를 비워두어도 됩니다!)*
3. 텔레그램 & 실시간 신호 점검:
   ```bash
   cd ~/binance-strategy-lab
   .venv/bin/python -m bots.bithumb_s2 --test-telegram
   .venv/bin/python -m bots.bithumb_s2 --check-signal
   ```
4. 24시간 상시 가동 시작:
   ```bash
   sudo systemctl start bithumb-s2-bot
   sudo systemctl status bithumb-s2-bot
   ```
5. 텔레그램 채팅방에서 `/status`, `/report`를 눌러 정상 응답이 오는지 확인합니다.

---

## 5단계: 2027-01-01 실전(LIVE) 전환 체크리스트

1. **빗썸 수수료 쿠폰(0.04%) 구매** 및 기존 보유 코인 정리 → 계좌에 원화 `3,000,000원` 준비
2. **빗썸 API 키 발급** (빗썸 웹/앱 → 마이페이지 → API 관리):
   - 허용 IP: 2단계에서 발급받은 **Lightsail 고정 IP** 입력
   - 활성 권한: **자산조회, 주문조회, 주문하기**만 체크 (**출금하기 절대 체크 금지!**)
3. 서버에서 봇 일시 중지 & 12월 모의 DB 백업 후 초기화:
   ```bash
   sudo systemctl stop bithumb-s2-bot
   mv ~/binance-strategy-lab/bot_data/bithumb_s2.db ~/binance-strategy-lab/bot_data/backups/dry_run_2026_12.db
   ```
4. `.env` 수정 (`nano ~/binance-strategy-lab/bots/bithumb_s2/.env`):
   ```env
   DRY_RUN=false
   ENTER_IF_IN_CYCLE=true
   BITHUMB_ACCESS_KEY=발급받은_ACCESS_KEY
   BITHUMB_SECRET_KEY=발급받은_SECRET_KEY
   INITIAL_CAPITAL_KRW=3000000
   ```
5. 실전 가동:
   ```bash
   sudo systemctl start bithumb-s2-bot
   journalctl -u bithumb-s2-bot -f
   ```

---

## 자주 쓰는 운영 명령어

| 목적 | 명령어 |
|---|---|
| 봇 상태 확인 | `sudo systemctl status bithumb-s2-bot` |
| 실시간 로그 보기 | `journalctl -u bithumb-s2-bot -f` |
| 봇 재시작 | `sudo systemctl restart bithumb-s2-bot` |
| 코드 업데이트 후 재시작 | `cd ~/binance-strategy-lab && git pull && sudo systemctl restart bithumb-s2-bot` |
