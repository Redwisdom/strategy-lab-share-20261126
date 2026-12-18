"""업비트 KRW 마켓 4시간봉을 상장 첫 캔들부터 END(KST)까지 받아 data/upbit-krw-<코인>-4h.js 로 저장한다.

실행:  python tools/fetch_upbit_btc_4h.py              (BTC ETH XRP SOL DOGE ADA 전부)
       python tools/fetch_upbit_btc_4h.py BTC ETH      (일부만)
웹페이지는 이 파일들을 <script>로 읽으므로 index.html을 더블클릭해서 열어도 동작한다.
"""
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

COINS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA"]
UNIT = 240  # 분
KST = timezone(timedelta(hours=9))
END = datetime(2026, 12, 1, 0, 0, tzinfo=KST)  # 이 시각 이전에 시작한 캔들까지 (= 2026-11-30 21:00 KST 캔들이 마지막)
DATA = Path(__file__).resolve().parent.parent / "data"


def get(market: str, to_utc: datetime):
    url = (
        f"https://api.upbit.com/v1/candles/minutes/{UNIT}?market={market}&count=200"
        f"&to={to_utc.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    )
    last = None
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.load(r)
        except Exception as e:  # 429 등은 잠시 쉬고 재시도
            time.sleep(1 + attempt)
            last = e
    raise last


def utc_ts(s: str) -> int:
    return int(datetime.strptime(s, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp())


def fetch(code: str):
    market = f"KRW-{code}"
    rows = {}
    to = END.astimezone(timezone.utc)
    while True:
        batch = get(market, to)
        if not batch:
            break
        for c in batch:
            t = utc_ts(c["candle_date_time_utc"])
            rows[t] = [t, c["opening_price"], c["high_price"], c["low_price"], c["trade_price"]]
        oldest = min(utc_ts(c["candle_date_time_utc"]) for c in batch)
        to = datetime.fromtimestamp(oldest, tz=timezone.utc)
        print(f"{code}: {len(rows):>6} candles, oldest {to.astimezone(KST):%Y-%m-%d %H:%M} KST", flush=True)
        time.sleep(0.15)

    data = [rows[k] for k in sorted(rows)]
    out = DATA / f"upbit-krw-{code.lower()}-4h.js"
    out.parent.mkdir(parents=True, exist_ok=True)
    first = datetime.fromtimestamp(data[0][0], KST)
    last = datetime.fromtimestamp(data[-1][0], KST)
    with out.open("w", encoding="utf-8") as f:
        f.write(f"// 업비트 {market} {UNIT}분봉 · {first:%Y-%m-%d %H:%M} ~ {last:%Y-%m-%d %H:%M} KST (캔들 시작 시각)\n")
        f.write("// [시작시각(unix초, UTC), 시가, 고가, 저가, 종가] · tools/fetch_upbit_btc_4h.py 로 생성\n")
        f.write("window.UPBIT_4H = window.UPBIT_4H || {};\n")
        f.write(f"window.UPBIT_4H[{json.dumps(code)}] = ")
        json.dump(data, f, separators=(",", ":"))
        f.write(";\n")
    print(f"saved {len(data)} candles -> {out}  ({first:%Y-%m-%d %H:%M} ~ {last:%Y-%m-%d %H:%M} KST)")


def main():
    codes = [a.upper() for a in sys.argv[1:]] or COINS
    for code in codes:
        fetch(code)


if __name__ == "__main__":
    main()
