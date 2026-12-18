"""바이낸스 USDT-M 무기한 선물의 펀딩비 기록을 상장 때부터 받아 data/binance-<코인>usdt-funding.js 로 저장한다.

롱숏 탭(바이낸스)의 인버스 = 선물 1배 숏. 펀딩비는 보통 8시간마다(00·08·16시 UTC) 정산되며,
펀딩비가 플러스면 숏이 받고 마이너스면 숏이 낸다.

실행:  python tools/fetch_binance_funding.py              (BTC ETH XRP SOL DOGE ADA 전부)
       python tools/fetch_binance_funding.py BTC ETH      (일부만)
웹페이지·tools/paper_trader.py 는 이 파일 뒤의 최신 펀딩비를 거래소에서 바로 받아 붙인다.
"""
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

COINS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA"]
KST = timezone(timedelta(hours=9))
START_MS = int(datetime(2019, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)   # 바이낸스 USDT-M 선물은 2019-09 시작
DATA = Path(__file__).resolve().parent.parent / "data"


def get(symbol: str, start_ms: int):
    last = None
    for attempt in range(6):
        url = f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={symbol}&startTime={start_ms}&limit=1000"
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "funding-fetch"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except Exception as e:  # 429 등은 잠시 쉬고 재시도
            time.sleep(1 + attempt)
            last = e
    raise last


def fetch(code: str):
    symbol = f"{code}USDT"
    rows, start = {}, START_MS
    while True:
        batch = get(symbol, start)
        if not batch:
            break
        for k in batch:
            t = int(k["fundingTime"]) // 1000          # 정산 시각 (unix초, 밀리초 끝자리는 버림)
            rows[t] = float(k["fundingRate"])
        start = int(batch[-1]["fundingTime"]) + 1
        print(f"{code}: {len(rows):>6} 건, 최근 {datetime.fromtimestamp(start / 1000, KST):%Y-%m-%d %H:%M} KST", flush=True)
        if len(batch) < 1000:
            break
        time.sleep(0.3)
    out = DATA / f"binance-{code.lower()}usdt-funding.js"
    ts = sorted(rows)
    first, last = datetime.fromtimestamp(ts[0], KST), datetime.fromtimestamp(ts[-1], KST)
    with out.open("w", encoding="utf-8") as f:
        f.write(f"// 바이낸스 {symbol} 무기한 선물 펀딩비 · {first:%Y-%m-%d %H:%M} ~ {last:%Y-%m-%d %H:%M} KST (정산 시각)\n")
        f.write("// [정산시각(unix초, UTC), 펀딩비(0.0001 = 0.01%)] · 플러스면 숏이 받음 · tools/fetch_binance_funding.py 로 생성\n")
        f.write("window.BINANCE_FUND = window.BINANCE_FUND || {};\n")
        f.write(f'window.BINANCE_FUND["{code}"] = ' + json.dumps([[t, rows[t]] for t in ts], separators=(",", ":")) + ";\n")
    print(f"{code}: 저장 {out.name} ({len(ts)}건)")


if __name__ == "__main__":
    for c in [x.upper() for x in sys.argv[1:]] or COINS:
        fetch(c)
