"""주식/ETF 일봉을 Yahoo Finance에서 받을 수 있는 첫날부터 마감된 마지막 거래일까지 받아 저장한다.
  미국주식: data/us-<티커>-1d.js     → window.US_1D[티커]       (예: TQQQ)
  국내주식: data/kr-<종목코드>-1d.js → window.KR_1D[종목코드]   (6자리 코스피 종목코드 → Yahoo <코드>.KS)

실행:  python tools/fetch_yahoo_1d.py                  (TQQQ 005930 000660 전부)
       python tools/fetch_yahoo_1d.py TQQQ 005930      (일부만)
가격은 액면분할을 반영한 값(Yahoo 기본)이다. 배당은 반영하지 않는다.
웹페이지는 이 파일을 <script>로 읽으므로 index.html을 더블클릭해서 열어도 동작한다.
업비트·바이낸스와 달리 웹페이지가 최신 봉을 직접 받지 않으니, 최신으로 보려면 이 스크립트를 다시 실행한다.
"""
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

SYMBOLS = ["TQQQ", "005930", "000660"]   # TQQQ, 삼성전자, SK하이닉스
KST = timezone(timedelta(hours=9))
SESSION = int(6.5 * 3600)  # 정규장 길이(초): 미국 09:30~16:00 ET, 한국 09:00~15:30 KST 모두 6.5시간
HOSTS = ["https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com"]
DATA = Path(__file__).resolve().parent.parent / "data"


def get(symbol: str):
    now = int(time.time())
    last = None
    for attempt in range(6):
        host = HOSTS[attempt % len(HOSTS)]
        url = f"{host}/v8/finance/chart/{symbol}?period1=0&period2={now}&interval=1d&includePrePost=false"
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)["chart"]["result"][0]
        except Exception as e:  # 429 등은 잠시 쉬고 재시도
            time.sleep(1 + attempt)
            last = e
    raise last


def fetch(symbol: str):
    kr = symbol.isdigit() and len(symbol) == 6
    res = get(symbol + ".KS" if kr else symbol)
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    now = time.time()
    rows = []
    for i, t in enumerate(ts):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c) or min(o, h, l, c) <= 0:   # 빈 봉·0원 봉(거래 정지일 등)은 버린다
            continue
        if t + SESSION > now:  # 아직 마감 전인 오늘 봉은 뺀다
            continue
        if rows and rows[-1][0] // 86400 == t // 86400:   # 같은 날 봉이 두 번 오면 뒤의 것으로
            rows.pop()
        rows.append([t, round(o), round(h), round(l), round(c)] if kr else [t, round(o, 4), round(h, 4), round(l, 4), round(c, 4)])

    mk = "kr" if kr else "us"
    var = f"{mk.upper()}_1D"
    out = DATA / f"{mk}-{symbol.lower()}-1d.js"
    out.parent.mkdir(parents=True, exist_ok=True)
    first = datetime.fromtimestamp(rows[0][0], KST)
    last = datetime.fromtimestamp(rows[-1][0], KST)
    with out.open("w", encoding="utf-8") as f:
        f.write(f"// Yahoo Finance {symbol}{'.KS' if kr else ''} 일봉 · {first:%Y-%m-%d} ~ {last:%Y-%m-%d} (정규장, 액면분할 반영)\n")
        f.write(f"// [시작시각(unix초, UTC · {'09:00 KST' if kr else '09:30 ET'} 개장), 시가, 고가, 저가, 종가] · tools/fetch_yahoo_1d.py 로 생성\n")
        f.write(f"window.{var} = window.{var} || {{}};\n")
        f.write(f"window.{var}[{json.dumps(symbol)}] = ")
        json.dump(rows, f, separators=(",", ":"))
        f.write(";\n")
    print(f"saved {len(rows)} candles -> {out}  ({first:%Y-%m-%d} ~ {last:%Y-%m-%d})")


def main():
    for symbol in [a.upper() for a in sys.argv[1:]] or SYMBOLS:
        fetch(symbol)


if __name__ == "__main__":
    main()
