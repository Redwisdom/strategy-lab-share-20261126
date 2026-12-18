"""바이낸스 현물 USDT 마켓 4시간봉을 상장 첫 캔들부터 END(KST)까지 받아 data/binance-<코인>usdt-4h.js 로 저장한다.

실행:  python tools/fetch_binance_4h.py              (BTC ETH XRP SOL DOGE ADA 전부)
       python tools/fetch_binance_4h.py BTC ETH      (일부만)
웹페이지는 이 파일들을 <script>로 읽으므로 index.html을 더블클릭해서 열어도 동작한다.
"""
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

COINS = ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA"]
KST = timezone(timedelta(hours=9))
END = datetime(2026, 12, 1, 0, 0, tzinfo=KST)  # 이 시각 이전에 시작한 캔들까지 (업비트 데이터와 같은 끝)
HOSTS = ["https://data-api.binance.vision", "https://api.binance.com"]
DATA = Path(__file__).resolve().parent.parent / "data"


def get(symbol: str, start_ms: int):
    last = None
    for attempt in range(6):
        host = HOSTS[attempt % len(HOSTS)]
        url = f"{host}/api/v3/klines?symbol={symbol}&interval=4h&limit=1000&startTime={start_ms}"
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except Exception as e:  # 429 등은 잠시 쉬고 재시도
            time.sleep(1 + attempt)
            last = e
    raise last


def fetch(code: str):
    symbol = f"{code}USDT"
    end_ms = int(END.timestamp() * 1000)
    rows, start = [], 0
    while True:
        batch = get(symbol, start)
        batch = [k for k in batch if k[0] < end_ms]
        if not batch:
            break
        for k in batch:
            rows.append([k[0] // 1000, float(k[1]), float(k[2]), float(k[3]), float(k[4])])
        start = batch[-1][0] + 1
        print(f"{code}: {len(rows):>6} candles, newest {datetime.fromtimestamp(batch[-1][0] / 1000, KST):%Y-%m-%d %H:%M} KST", flush=True)
        if len(batch) < 1000:
            break
        time.sleep(0.2)

    out = DATA / f"binance-{code.lower()}usdt-4h.js"
    out.parent.mkdir(parents=True, exist_ok=True)
    first = datetime.fromtimestamp(rows[0][0], KST)
    last = datetime.fromtimestamp(rows[-1][0], KST)
    with out.open("w", encoding="utf-8") as f:
        f.write(f"// 바이낸스 {symbol} 4시간봉 · {first:%Y-%m-%d %H:%M} ~ {last:%Y-%m-%d %H:%M} KST (캔들 시작 시각)\n")
        f.write("// [시작시각(unix초, UTC), 시가, 고가, 저가, 종가] · tools/fetch_binance_4h.py 로 생성\n")
        f.write("window.BINANCE_4H = window.BINANCE_4H || {};\n")
        f.write(f"window.BINANCE_4H[{json.dumps(code)}] = ")
        json.dump(rows, f, separators=(",", ":"))
        f.write(";\n")
    print(f"saved {len(rows)} candles -> {out}  ({first:%Y-%m-%d %H:%M} ~ {last:%Y-%m-%d %H:%M} KST)")


def main():
    codes = [a.upper() for a in sys.argv[1:]] or COINS
    for code in codes:
        fetch(code)


if __name__ == "__main__":
    main()
