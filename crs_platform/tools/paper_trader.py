"""CRS(365,90) + SMMA7/MA50 하이브리드 가상 투자 → 텔레그램 알림.

웹페이지 백테스트와 같은 지표·상태 머신(Pine 이식)을 4시간봉이 마감될 때마다 돌려,
포지션이 바뀌면 가상 원금으로 매수/매도하고 텔레그램으로 알린다.
4시간봉이 마감될 때마다 종가·평가 손익·가상 자산과 다음 봉의 매매 기준가를 보낸다.
매수 후 매도까지(또는 매도 후 매수까지) 오래 걸리면 --report-days 일마다 진행 상황을 보낸다.

1) 텔레그램 연결 (한 번만)
   텔레그램에서 @BotFather → /newbot 으로 봇을 만들고 토큰을 받는다. 만든 봇에게 아무 메시지나 하나 보낸 뒤:
     python tools/paper_trader.py setup --token <봇 토큰>
   (채팅 ID를 자동으로 찾아 저장하고 테스트 메시지를 보낸다. 직접 넣으려면 --chat <채팅 ID>)

2) 가상 투자 시작
     python tools/paper_trader.py start --preset C --capital 10000000
     옵션: --acct crs|ls  (가상 계좌: crs = 웹페이지 기존 CRS 탭, ls = 롱숏 탭 · 둘을 따로 동시에 돌릴 수 있음, 기본 crs)
           --coin BTC|ETH|XRP|SOL|DOGE|ADA  --ex upbit|binance  --dir long|both  (ls 는 항상 롱 + 인버스)
           --report-days 3   (진행 상황 알림 간격, 일)
           --wait            (지금 전략이 보유 중이어도 바로 사지 않고 다음 신호부터 따라감)

3) 실행
     python tools/paper_trader.py run      계속 켜 두기: 4시간봉 마감(01·05·09·13·17·21시 KST) 1분 뒤마다 확인
     python tools/paper_trader.py once     한 번만 확인 (작업 스케줄러로 매시간 돌려도 됨)
     python tools/paper_trader.py status   지금 상황을 텔레그램으로 보냄   (롱숏 계좌는 --acct ls)
     python tools/paper_trader.py stop     최종 결과를 보내고 가상 투자를 끝냄 (롱숏 계좌는 --acct ls)
   run·once 는 진행 중인 계좌를 모두 확인한다.
   PC가 꺼져 있던 동안 마감된 봉은 다음 실행 때 순서대로 처리한다(그 봉의 종가로 체결).
   모든 명령에 --dry 를 붙이면 텔레그램 대신 화면에만 출력한다.

검증:  python tools/paper_trader.py check --coin BTC --ex upbit   → 전체 기간 프리셋별 수익률 (웹페이지 백테스트와 같아야 함)
"""
import argparse
import ctypes
import html
import os
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
HOME = Path(os.environ["PAPER_HOME"]) if os.environ.get("PAPER_HOME") else ROOT / "paper"  # PAPER_HOME: 시험용 다른 폴더
# 가상 계좌: crs = 웹페이지 "CRS 하이브리드 백테스트" 탭, ls = "CRS 하이브리드 백테스트(롱숏)" 탭 (롱 + 인버스). 따로 동시에 진행된다.
ACCOUNTS = {"crs": "CRS", "ls": "롱숏"}
STATE = HOME / "state.json"   # crs 계좌 (예전부터 쓰던 파일 이름 그대로)
STATE_JS = HOME / "state.js"  # 웹페이지 백테스트의 "가상매매" 기간이 읽는 사본 (더블클릭으로 열어도 <script>로 읽힘)


def state_file(acct="crs"):
    return STATE if acct == "crs" else HOME / f"state-{acct}.json"


def state_js_file(acct="crs"):
    return STATE_JS if acct == "crs" else HOME / f"state-{acct}.js"


def js_var(acct="crs"):
    return "PAPER_STATE" if acct == "crs" else f"PAPER_STATE_{acct.upper()}"


def active_accounts():
    return [a for a in ACCOUNTS if state_file(a).exists()]


def acct_of(st):
    return st.get("acct") or "crs"
TG_CONF = HOME / "telegram.json"
LOG = HOME / "log.txt"
PID_FILE = HOME / "runner.pid"  # 지금 4시간봉을 확인 중인 실행기 (run 또는 paper_server)
KST = timezone(timedelta(hours=9))
BAR = 4 * 3600  # 4시간봉 (초)

COINS = {  # 이름, 바이낸스 가격 소수 자릿수 (웹페이지 COINS와 같음)
    "BTC": ("비트코인", 2), "ETH": ("이더리움", 2), "XRP": ("리플", 4),
    "SOL": ("솔라나", 2), "DOGE": ("도지코인", 5), "ADA": ("에이다", 4),
}
EXCHANGES = {
    "upbit": {"label": "업비트", "quote": "KRW", "fee": 0.0005},
    "binance": {"label": "바이낸스", "quote": "USDT", "fee": 0.001},
}
PRESETS = {
    "A": "하이브리드 A (CRS>0+S1)",
    "C": "하이브리드 C (CRS25+2중)",
    "B": "하이브리드 B (CRS50+S1)",
    "S2": "S2 단독 (CRS ±50)",
    "M": "MACD 주봉 (12,26,9)",
    "MD": "MACD 일봉 (12,26,9)",
}
# MACD 프리셋: 4시간봉을 주(월요일 00:00 UTC = 09:00 KST 시작)·일(00:00 UTC = 09:00 KST 시작)로 묶은 봉 종가로 MACD(12,26,9),
#   주봉·일봉 마감 봉에서만 판단 (index.html 의 MACD_TF 와 같음)
MACD_W = {"fast": 12, "slow": 26, "sig": 9}
WEEK = 7 * 86400
# per·off: 기간 길이·시작(초) · k: 지표 이름 (마감 여부, MACD, 시그널, 빠른 EMA, 느린 EMA)
MACD_TF = {
    "M": {"per": WEEK, "off": 4 * 86400, "name": "주봉", "k": ("wEnd", "macd", "macdSig", "emaF", "emaS")},
    "MD": {"per": 86400, "off": 0, "name": "일봉", "k": ("dEnd", "dMacd", "dMacdSig", "dEmaF", "dEmaS")},
}


def tf_no(tf, ts):
    return (ts - tf["off"]) // tf["per"]


def is_tf_end(tf, ts, next_ts):  # 봉(시작 ts)이 주·일의 마지막 봉인지
    return tf_no(tf, ts + BAR) != tf_no(tf, ts) or (next_ts is not None and tf_no(tf, next_ts) != tf_no(tf, ts))


def next_tf_close(tf, ts):  # 마지막 마감 봉(시작 ts) 다음부터 보면 이번 주봉·일봉이 마감되는 시각 (초)
    return (tf_no(tf, ts + BAR) + 1) * tf["per"] + tf["off"]


def macd_of(ind, preset):  # (마감 여부, MACD, 시그널, 빠른 EMA, 느린 EMA)
    return tuple(ind[k] for k in MACD_TF[preset]["k"])
PARAMS = {"crsLen": 365, "crsAvgLen": 90, "smmaLen": 7, "maLen": 50, "slopeBars": 6}
BINANCE_HOSTS = ["https://data-api.binance.vision", "https://api.binance.com"]
TG_API = "https://api.telegram.org"


# ───────── 지표 (index.html 의 Pine 이식과 한 줄씩 같음) ─────────
def compound_risk(c, length):
    n = len(c)
    out = [None] * n
    for i in range(length, n):
        s = c[i]
        total = 0.0
        abs_sum = 0.0
        for k in range(1, length + 1):
            d = s - c[i - k]
            total += d
            abs_sum += abs(d)
        out[i] = (total / abs_sum) * 100 if abs_sum > 0 else 0
    return out


def pine_sma(v, length):
    n = len(v)
    out = [None] * n
    s = 0.0
    cnt = 0
    for i in range(n):
        if v[i] is not None:
            s += v[i]
            cnt += 1
        if i >= length and v[i - length] is not None:
            s -= v[i - length]
            cnt -= 1
        if i >= length - 1 and cnt == length:
            out[i] = s / length
    return out


def pine_smooth(v, length, alpha):
    seed = pine_sma(v, length)
    out = [None] * len(v)
    prev = None
    for i in range(len(v)):
        out[i] = seed[i] if prev is None else (None if v[i] is None else alpha * v[i] + (1 - alpha) * prev)
        prev = out[i]
    return out


def tf_macd(preset, c, ts, W=None):
    """주봉·일봉 MACD: 기간의 마지막 봉에서 그 기간 값으로 바뀌고, 중간 봉은 직전에 마감된 기간의 값을 그대로 가진다 (index.html 과 같음)"""
    tf, n = MACD_TF[preset], len(c)
    w_end = [is_tf_end(tf, ts[i], ts[i + 1] if i + 1 < n else None) for i in range(n)]
    w_idx = [i for i in range(n) if w_end[i]]
    wc = [c[i] for i in w_idx]
    W = W or MACD_W   # 웹 시험(crs_backtest)만 다른 값을 넘김. 봇·알림은 항상 기본값
    f, sl, g = W["fast"], W["slow"], W["sig"]
    ef = pine_smooth(wc, f, 2 / (f + 1))
    es = pine_smooth(wc, sl, 2 / (sl + 1))
    mc = [None if a is None or b is None else a - b for a, b in zip(ef, es)]
    sg = pine_smooth(mc, g, 2 / (g + 1))
    ke, km, ks, kf, kl = tf["k"]
    out = {ke: w_end, km: [None] * n, ks: [None] * n, kf: [None] * n, kl: [None] * n, "ts": list(ts)}
    k = -1
    for i in range(n):
        if k + 1 < len(w_idx) and w_idx[k + 1] == i:
            k += 1
        if k >= 0:
            out[km][i], out[ks][i], out[kf][i], out[kl][i] = mc[k], sg[k], ef[k], es[k]
    return out


def indicators(c, P=PARAMS, ts=None):
    cr = compound_risk(c, P["crsLen"])
    cr_ema = pine_smooth(cr, P["crsAvgLen"], 2 / (P["crsAvgLen"] + 1))
    smma = pine_smooth(c, P["smmaLen"], 1 / P["smmaLen"])
    ma = pine_sma(c, P["maLen"])
    up, dn = [], []
    for i in range(len(c)):
        prev = ma[i - P["slopeBars"]] if i >= P["slopeBars"] else None
        up.append(prev is not None and ma[i] is not None and ma[i] > prev)
        dn.append(prev is not None and ma[i] is not None and ma[i] < prev)
    out = {"cr": cr, "crEma": cr_ema, "smma": smma, "ma": ma, "slopeUp": up, "slopeDn": dn}
    if ts is not None:
        for p in MACD_TF:
            out.update(tf_macd(p, c, ts))
    return out


# 3. State Machine — Pine 코드의 분기를 순서 그대로 옮김 (봉 마감 기준)
def pos_step(pos, r, e, s, m, up, dn, preset, long_only, wk=False, mc=None, sg=None):
    """봉 하나 (positions 와 다음 봉 기준가 계산이 같이 씀)"""
    if preset in MACD_TF:  # 주봉·일봉 마감 봉에서만: MACD > 시그널 → 매수, MACD < 시그널 → 매도(양방향이면 인버스), 같으면 그대로
        if wk and mc is not None and sg is not None:
            t = 1 if mc > sg else -1 if mc < sg else pos
            pos = 0 if t == -1 and long_only else t
        return pos
    is_a, is_c, is_b, is_s2 = preset == "A", preset == "C", preset == "B", preset == "S2"
    if r is not None and e is not None and s is not None and m is not None:
        # Step 1: Exit Rules
        if pos == 1:
            if is_s2:
                exit_long = r <= 0.0
            elif is_c:
                exit_long = (s < m and r < e) or r <= 0.0
            else:
                exit_long = s < m or r <= 0.0
            if exit_long:
                pos = 0
        elif pos == -1:
            if is_s2:
                exit_short = r >= 0.0
            elif is_c:
                exit_short = (s > m and r > e) or r >= 0.0
            else:
                exit_short = s > m or r >= 0.0
            if exit_short:
                pos = 0
        # Step 2: Entry Rules (when Flat)
        if pos == 0:
            if is_a:
                long_cond = s > m and up and r > 0.0
                short_cond = s < m and dn and r < 0.0
            elif is_b:
                long_cond = s > m and r >= 50.0 and r > e
                short_cond = s < m and r <= -50.0 and r < e
            elif is_c:
                long_cond = s > m and r >= 25.0 and r > e
                short_cond = s < m and r <= -25.0 and r < e
            else:
                long_cond = r >= 50.0 and r > e
                short_cond = r <= -50.0 and r < e
            if long_cond:
                pos = 1
            elif short_cond and not long_only:
                pos = -1
    return pos


TP_GAP = 0.25   # 롱숏·익절: index.html 의 TP_GAP 과 같음


def apply_tp(base, ma, close, gap=TP_GAP):
    """익절 (index.html applyTP 와 같음): 인버스 보유 중 종가 ≤ MA × (1 − TP_GAP) 이면 인버스 매도,
    그 뒤엔 원래 전략이 인버스를 끝낼 때까지 다시 인버스 매수하지 않음. MACD 프리셋에는 쓰지 않는다."""
    out, lock = list(base), 0
    for i in range(len(base)):
        if lock and base[i] != lock:
            lock = 0
        a = 0 if lock else base[i]
        if a == -1 and ma[i] is not None and close[i] <= ma[i] * (1 - gap):
            a, lock = 0, -1
        out[i] = a
    return out


DIRECTIONS = ("long", "both", "tp")   # 롱만 · 롱숏 · 롱숏+익절


def positions_dir(ind, preset, direction, close):
    """방향까지 반영한 목표 포지션"""
    p = positions(ind, preset, direction == "long")
    return apply_tp(p, ind["ma"], close) if direction == "tp" and preset not in MACD_TF else p


def positions(ind, preset, long_only):
    cr, cr_ema, smma, ma, slope_up, slope_dn = (ind[k] for k in ("cr", "crEma", "smma", "ma", "slopeUp", "slopeDn"))
    if preset in MACD_TF:
        if "ts" not in ind:
            raise ValueError("MACD 프리셋은 indicators(c, ts=...) 로 봉 시각이 필요합니다")
        w_end, macd, sig = macd_of(ind, preset)[:3]
    else:
        w_end = macd = sig = [None] * len(cr)
    out = [0] * len(cr)
    pos = 0
    for i in range(len(cr)):
        pos = pos_step(pos, cr[i], cr_ema[i], smma[i], ma[i], slope_up[i], slope_dn[i], preset, long_only, w_end[i], macd[i], sig[i])
        out[i] = pos
    return out


def next_pos(c, ind, pos0, x, preset, long_only, P=PARAMS):
    """마감된 봉 c 뒤에 종가 x 인 봉이 하나 더 마감되면 포지션이 어떻게 되는지 (지표를 그 한 봉만 이어서 계산)"""
    n, L = len(c), P["crsLen"]
    if preset in MACD_TF:  # 다음 봉이 주·일의 마지막 봉일 때만 그 종가로 이번 주·일 MACD 를 이어서 계산
        _, _, sig, ef, es = macd_of(ind, preset)
        fP, sP, gP = ef[-1], es[-1], sig[-1]
        if not is_tf_end(MACD_TF[preset], ind["ts"][-1] + BAR, None) or None in (fP, sP, gP):
            return pos0
        aF, aS, aG = (2 / (MACD_W[k] + 1) for k in ("fast", "slow", "sig"))
        mc = aF * x + (1 - aF) * fP - (aS * x + (1 - aS) * sP)
        return pos_step(pos0, None, None, None, None, False, False, preset, long_only, True, mc, aG * mc + (1 - aG) * gP)
    if n < max(L, P["maLen"], P["slopeBars"]) or ind["crEma"][-1] is None or ind["smma"][-1] is None:
        return pos0
    tot = ab = 0.0
    for k in range(1, L + 1):
        d = x - c[n - k]
        tot += d
        ab += abs(d)
    r = (tot / ab) * 100 if ab > 0 else 0
    aE = 2 / (P["crsAvgLen"] + 1)
    e = aE * r + (1 - aE) * ind["crEma"][-1]
    aS = 1 / P["smmaLen"]
    s = aS * x + (1 - aS) * ind["smma"][-1]
    m = (sum(c[n - P["maLen"] + 1:]) + x) / P["maLen"]
    prev = ind["ma"][n - P["slopeBars"]]
    up = prev is not None and m > prev
    dn = prev is not None and m < prev
    return pos_step(pos0, r, e, s, m, up, dn, preset, long_only)


def next_triggers(st, c, ind, pos0):
    """다음 봉 종가가 어디를 넘으면 매매가 나는지: 웹페이지 '다음 봉 매매 조건' 과 같은 계산.
    지금 상태별로 보유 → 매도, 현금 → 매수·인버스(숏) 매수, 인버스 → 인버스 매도"""
    long_only = st["dir"] == "long"
    f = lambda x: next_pos(c, ind, pos0, x, st["preset"], long_only)
    last = c[-1]
    lo, hi = last * 0.5, last * 2

    def edge(level):  # 다음 포지션이 level 이상이 되는 가장 낮은 종가 (범위 안에서 안 바뀌면 None)
        if f(lo) >= level or f(hi) < level:
            return None
        a, b = lo, hi
        for _ in range(60):
            mid = (a + b) / 2
            if f(mid) >= level:
                b = mid
            else:
                a = mid
        return b

    out = []  # (종류, 가격 또는 None, '이상'/'이하')
    if pos0 == 1:
        b2 = edge(1)
        out.append(("sell", b2, "이하") if b2 is not None else ("sell", None, "always" if f(hi) < 1 else "none"))
    elif pos0 == -1:
        b1 = edge(0)
        out.append(("invSell", b1, "이상") if b1 is not None else ("invSell", None, "always" if f(lo) >= 0 else "none"))
    else:
        b2 = edge(1)
        out.append(("buy", b2, "이상") if b2 is not None else ("buy", None, "none"))
        if not long_only:
            b1 = edge(0)
            out.append(("invBuy", b1, "이하") if b1 is not None else ("invBuy", None, "none"))
    return out


# 조건 설명 (알림 문구용; 매매 판단은 위 positions 만 씀)
def macd_checks(preset, ind, i, side):
    _, mcs, sgs, _, _ = macd_of(ind, preset)
    mc, sg, nm = mcs[i], sgs[i], MACD_TF[preset]["name"]
    if mc is None or sg is None:
        return [(f"{nm} MACD 준비 중", False)]
    op = ">" if side == 1 else "<"
    return [(f"{nm} MACD {mc:,.2f} {op} 시그널 {sg:,.2f} (마지막 마감 {nm})", mc > sg if side == 1 else mc < sg)]


def entry_checks(preset, ind, i, side):
    if preset in MACD_TF:
        return macd_checks(preset, ind, i, side)
    r, e, s, m = ind["cr"][i], ind["crEma"][i], ind["smma"][i], ind["ma"][i]
    if None in (r, e, s, m):
        return [("지표 준비 중", False)]
    gt = (lambda a, b: a > b) if side == 1 else (lambda a, b: a < b)
    sm = f"SMMA(7) {'>' if side == 1 else '<'} MA(50)"
    if preset == "A":
        slope = ind["slopeUp"][i] if side == 1 else ind["slopeDn"][i]
        return [(sm, gt(s, m)), (f"MA(50)이 6봉 전보다 {'상승' if side == 1 else '하락'}", slope),
                (f"CRS {r:.1f} {'> 0' if side == 1 else '< 0'}", gt(r, 0.0))]
    lvl = {"B": 50.0, "C": 25.0, "S2": 50.0}[preset]
    band = (f"CRS {r:.1f} ≥ {lvl:g}", r >= lvl) if side == 1 else (f"CRS {r:.1f} ≤ -{lvl:g}", r <= -lvl)
    ema = (f"CRS > 신호선 EMA {e:.1f}" if side == 1 else f"CRS < 신호선 EMA {e:.1f}", gt(r, e))
    return ([] if preset == "S2" else [(sm, gt(s, m))]) + [band, ema]


def exit_rule(preset, side):
    if preset in MACD_TF:
        return f"{MACD_TF[preset]['name']} 마감 때 MACD " + ("< 시그널" if side == 1 else "> 시그널")
    if side == 1:
        return {"S2": "CRS ≤ 0", "C": "(SMMA<MA 그리고 CRS<EMA) 또는 CRS ≤ 0"}.get(preset, "SMMA<MA 또는 CRS ≤ 0")
    return {"S2": "CRS ≥ 0", "C": "(SMMA>MA 그리고 CRS>EMA) 또는 CRS ≥ 0"}.get(preset, "SMMA>MA 또는 CRS ≥ 0")


def exit_checks(preset, ind, i, side):
    if preset in MACD_TF:
        return macd_checks(preset, ind, i, -side)
    r, e, s, m = ind["cr"][i], ind["crEma"][i], ind["smma"][i], ind["ma"][i]
    if side == 1:
        zero = (f"CRS {r:.1f} ≤ 0", r <= 0.0)
        if preset == "S2":
            return [zero]
        if preset == "C":
            return [(f"SMMA<MA 그리고 CRS<EMA {e:.1f}", s < m and r < e), zero]
        return [("SMMA(7) < MA(50)", s < m), zero]
    zero = (f"CRS {r:.1f} ≥ 0", r >= 0.0)
    if preset == "S2":
        return [zero]
    if preset == "C":
        return [(f"SMMA>MA 그리고 CRS>EMA {e:.1f}", s > m and r > e), zero]
    return [("SMMA(7) > MA(50)", s > m), zero]


# ───────── 데이터 ─────────
def http_json(url, tries=5):
    last = None
    for a in range(tries):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "paper-trader"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except Exception as e:  # 429·일시 오류는 잠시 쉬고 재시도
            last = e
            time.sleep(1 + a)
    raise last


def data_file(ex, code):
    return DATA / (f"upbit-krw-{code.lower()}-4h.js" if ex == "upbit" else f"binance-{code.lower()}usdt-4h.js")


def load_base(ex, code):
    f = data_file(ex, code)
    if not f.exists():
        tool = "fetch_upbit_btc_4h.py" if ex == "upbit" else "fetch_binance_4h.py"
        raise SystemExit(f"{f} 가 없습니다. 먼저  python tools/{tool} {code}  로 받아 주세요.")
    m = re.search(r"\]\s*=\s*(\[.*\])\s*;", f.read_text(encoding="utf-8"), re.S)
    return [list(r) for r in json.loads(m.group(1))]


def fetch_after(ex, code, after_ts):
    """after_ts(캔들 시작, unix초) 이후의 4시간봉. 마감 안 된 마지막 봉도 포함 (현재가 용)."""
    rows = {}
    if ex == "upbit":
        to = None
        while True:
            url = f"https://api.upbit.com/v1/candles/minutes/240?market=KRW-{code}&count=200"
            if to:
                url += "&to=" + urllib.parse.quote(to)
            batch = http_json(url)
            if not batch:
                break
            for c in batch:
                t = int(datetime.strptime(c["candle_date_time_utc"], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp())
                if t > after_ts:
                    rows[t] = [t, c["opening_price"], c["high_price"], c["low_price"], c["trade_price"]]
            oldest = min(batch, key=lambda c: c["candle_date_time_utc"])["candle_date_time_utc"]
            if len(batch) < 200 or int(datetime.strptime(oldest, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()) <= after_ts:
                break
            to = oldest + "Z"
            time.sleep(0.15)
    else:
        start = (after_ts + 1) * 1000
        while True:
            batch = None
            for h in BINANCE_HOSTS:
                try:
                    batch = http_json(f"{h}/api/v3/klines?symbol={code}USDT&interval=4h&limit=1000&startTime={start}", tries=3)
                    break
                except Exception as e:
                    err = e
            if batch is None:
                raise err
            for k in batch:
                t = k[0] // 1000
                rows[t] = [t, float(k[1]), float(k[2]), float(k[3]), float(k[4])]
            if len(batch) < 1000:
                break
            start = batch[-1][0] + 1
    return [rows[t] for t in sorted(rows)]


_base_cache = {}


# ───────── 롱숏 계좌 + 바이낸스: 인버스 = USDT-M 무기한 선물 1배 숏 (웹페이지 FUT 와 같음) ─────────
FUT_FEE = 0.0005   # 일반 등급 시장가 수수료 0.05%
FUT_MMR = 0.005    # 유지 증거금률 약 0.5% (강제 청산가 계산용)
_fund_cache = {}


def uses_fut(st):
    return bool(st.get("inverse")) and st["ex"] == "binance"


def load_funding(code):
    """[[정산시각(unix초), 펀딩비], ...] — data/binance-<코인>usdt-funding.js 뒤에 거래소의 최신 펀딩비를 붙인다."""
    f = DATA / f"binance-{code.lower()}usdt-funding.js"
    if code not in _fund_cache:
        rows = []
        if f.exists():
            m = re.search(r"\]\s*=\s*(\[.*\])\s*;", f.read_text(encoding="utf-8"), re.S)
            rows = [list(r) for r in json.loads(m.group(1))]
        else:
            log(f"{f.name} 가 없습니다. python tools/fetch_binance_funding.py {code} 로 받아 주세요 (펀딩비 0으로 계산).")
        _fund_cache[code] = rows
    rows = _fund_cache[code]
    start = rows[-1][0] * 1000 + 1 if rows else int(datetime(2019, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    new = []
    try:
        for _ in range(30):
            b = http_json(f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={code}USDT&startTime={start}&limit=1000", tries=3)
            new += [[int(k["fundingTime"]) // 1000, float(k["fundingRate"])] for k in b]
            if len(b) < 1000:
                break
            start = int(b[-1]["fundingTime"]) + 1
    except Exception as e:
        log(f"펀딩비 받기 실패: {e}")
    return rows + [r for r in new if not rows or r[0] > rows[-1][0]]


def funding_by_bar(code, ts):
    """봉 시작 시각 → 그 봉 안(시작 < 정산 시각 ≤ 마감)에 정산된 펀딩비 합"""
    out = {}
    if not ts:
        return out
    import bisect
    for t, rate in load_funding(code):
        i = bisect.bisect_left(ts, t) - 1
        if i >= 0 and t <= ts[i] + BAR:
            out[ts[i]] = out.get(ts[i], 0.0) + rate
    return out


def fut_bar(st, high, close, rate):
    """선물 숏 보유 중 봉 하나: 고가가 강제 청산가에 닿으면 청산(0), 아니면 그 봉의 펀딩비를 더하거나 뺀다. 청산되면 True."""
    e = st.get("entry")
    if st["pos"] != -1 or not e or not e.get("fut") or e.get("liq"):
        return False
    q = e["units"]
    liq_p = (2 * e["start"] + e["fund"]) / (q * (1 + FUT_MMR))
    if high >= liq_p:
        e["liq"] = True
        e["liq_price"] = liq_p
        return True
    e["fund"] += q * close * rate   # 펀딩비 플러스 → 숏이 받음
    return False


def market(ex, code, now=None):
    """(마감된 봉 목록, 현재가) — 마감된 봉 = 시작 + 4시간 ≤ 지금"""
    now = now or time.time()
    key = (ex, code)
    if key not in _base_cache:
        _base_cache[key] = load_base(ex, code)
    base = _base_cache[key]
    new = fetch_after(ex, code, base[-1][0])
    allc = base + new
    closed = [r for r in allc if r[0] + BAR <= now]
    price = allc[-1][4]
    return closed, price


# ───────── 표시 ─────────
def kst(ts):
    return datetime.fromtimestamp(ts, KST)


def fmt_time(ts):
    return kst(ts).strftime("%Y-%m-%d %H:%M")


def fmt_price(st, p):
    if st["ex"] == "upbit":
        d = 3 if p < 10 else 2 if p < 100 else 1 if p < 1000 else 0
        return f"{p:,.{d}f}원"
    return f"{p:,.{COINS[st['coin']][1]}f} USDT"


def fmt_money(st, v):
    return f"{v:,.0f}원" if st["ex"] == "upbit" else f"{v:,.2f} USDT"


def fmt_pct(x):
    return f"{x:+,.2f}%"


def fmt_dur(sec):
    d, rem = divmod(int(max(sec, 0)), 86400)
    h = rem // 3600
    return f"{d}일 {h}시간" if d else f"{h}시간"


def sname(st, what):
    """숏 쪽 문구. 롱숏 탭(--inverse)에서 시작한 가상 투자는 '인버스'로 부른다."""
    inv = st.get("inverse")
    return {"open": "인버스 매수" if inv else "숏 진입", "close": "인버스 매도" if inv else "숏 청산",
            "hold": "인버스 보유" if inv else "숏", "cond": "인버스 매수 조건" if inv else "숏 조건"}[what]


def head(st):
    name = COINS[st["coin"]][0]
    exl = EXCHANGES[st["ex"]]
    pair = f"KRW-{st['coin']}" if st["ex"] == "upbit" else f"{st['coin']}/USDT"
    side = "롱 전용" if st["dir"] == "long" else ("롱 + 인버스" if st.get("inverse") else "양방향")
    return f"[{ACCOUNTS[acct_of(st)]}] {PRESETS[st['preset']]} · {name} ({exl['label']} {pair}) · {side}"


def esc(x):
    """텔레그램 HTML 모드: 조건 문구의 < > & 를 글자로 (안 하면 'CRS < 0' 때문에 400 Bad Request)"""
    return html.escape(str(x), quote=False)


def checklist(items):
    return "\n".join(f"{'✅' if ok else '⬜'} {esc(t)}" for t, ok in items)


# ───────── 가상 계좌 (웹페이지 simulatePos 와 같은 계산) ─────────
def value(st, price):
    if st["pos"] == 0:
        return st["cash"]
    e = st["entry"]
    if st["pos"] == -1 and e.get("fut"):  # 선물 1배 숏: 증거금 + (진입가 − 현재가) × 수량 + 받은 펀딩비, 강제 청산되면 0
        return 0.0 if e.get("liq") else e["start"] + e["units"] * (e["price"] - price) + e["fund"]
    r = price / e["price"]
    return e["start"] * (r if st["pos"] == 1 else max(0.0, 2 - r))


def leg_fee(st, side):
    return FUT_FEE if side == -1 and uses_fut(st) else EXCHANGES[st["ex"]]["fee"]


def open_pos(st, side, price, ts):
    fee = leg_fee(st, side)
    base = st["cash"]
    start = base * (1 - fee)
    st["entry"] = {"price": price, "ts": ts, "base": base, "start": start, "fee": base * fee, "units": start / price}
    if side == -1 and uses_fut(st):
        st["entry"].update({"fut": True, "fund": 0.0, "liq": False})
    st["pos"] = side
    st["cash"] = 0.0


def close_pos(st, price, ts):
    e = st["entry"]
    fee = FUT_FEE if e.get("fut") else EXCHANGES[st["ex"]]["fee"]
    v = value(st, price)
    cash = v * (1 - fee)
    trade = {"side": st["pos"], "in": e["price"], "in_ts": e["ts"], "out": price, "out_ts": ts,
             "pnl": (cash / e["base"] - 1) * 100, "gain": cash - e["base"], "fee": e["fee"] + v * fee}
    if e.get("fut"):
        trade.update({"funding": e["fund"], "liq": e.get("liq", False), "liq_price": e.get("liq_price")})
    st["trades"].append(trade)
    st["cash"] = cash
    st["pos"] = 0
    st["entry"] = None
    st["flat_since"] = ts
    st["flat_price"] = price
    return trade


def totals(st, price):
    eq = value(st, price)
    wins = sum(1 for t in st["trades"] if t["pnl"] > 0)
    n = len(st["trades"])
    return eq, (eq / st["capital"] - 1) * 100, f"{n}회" + (f" · 승률 {wins / n * 100:.0f}%" if n else "")


# ───────── 텔레그램 ─────────
DRY = bool(os.environ.get("PAPER_DRY"))  # PAPER_DRY=1: 텔레그램 대신 화면에만 (시험용)


def log(msg):
    HOME.mkdir(exist_ok=True)
    line = f"[{datetime.now(KST):%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def tg_conf():
    return json.loads(TG_CONF.read_text(encoding="utf-8")) if TG_CONF.exists() else {}


def tg_call(token, method, params):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"{TG_API}/bot{token}/{method}", data=data)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def send(text):
    if DRY:
        print("─" * 40 + "\n" + re.sub(r"</?b>", "", text) + "\n" + "─" * 40, flush=True)
        return
    c = tg_conf()
    if not c.get("token") or not c.get("chat_id"):
        raise SystemExit("텔레그램이 연결되지 않았습니다.  python tools/paper_trader.py setup --token <봇 토큰>  을 먼저 실행해 주세요.")
    for a in range(4):
        try:
            res = tg_call(c["token"], "sendMessage", {"chat_id": c["chat_id"], "text": text, "parse_mode": "HTML",
                                                       "disable_web_page_preview": "true"})
            if res.get("ok"):
                return
            raise RuntimeError(res)
        except Exception as e:
            last = e
            time.sleep(2 + a * 3)
    raise last


# ───────── 알림 문구 ─────────
def msg_open(st, ind, i, price, ts, late, joined=False):
    e = st["entry"]
    side = st["pos"]
    title = ("🟢 매수" if side == 1 else f"🟣 {sname(st, 'open')}") + (" (시작 시 전략 보유 상태 따라감)" if joined else "")
    when = f"현재가로 체결 ({fmt_time(time.time())} KST)" if joined else f"{fmt_time(ts + BAR)} KST 마감 4시간봉 종가"
    eq, cum, cnt = totals(st, price)
    lines = [f"<b>{title}</b>", esc(head(st)), "",
             f"체결가 <b>{fmt_price(st, e['price'])}</b>  ({when})",
             f"투입 {fmt_money(st, e['base'])} · 수수료 {fmt_money(st, e['fee'])}",
             f"수량 {e['units']:,.8f}".rstrip("0").rstrip(".") + f" {st['coin']}", "",
             "진입 조건", checklist(entry_checks(st["preset"], ind, i, side)),
             f"청산 조건: {esc(exit_rule(st['preset'], side))}", "",
             f"가상 자산 <b>{fmt_money(st, eq)}</b> (누적 {fmt_pct(cum)}) · 거래 {cnt}"]
    if late:
        lines.append(f"\n⚠️ 프로그램이 꺼져 있던 동안 나온 신호를 늦게 처리했습니다 (지금 시세 {fmt_price(st, price)}).")
    return "\n".join(lines)


def msg_close(st, ind, i, t, price, late):
    side = t["side"]
    title = "🔴 매도" if side == 1 else f"🟣 {sname(st, 'close')}"
    eq, cum, cnt = totals(st, price)
    lines = [f"<b>{title}</b>", esc(head(st)), "",
             f"체결가 <b>{fmt_price(st, t['out'])}</b>  ({fmt_time(t['out_ts'])} KST 마감 4시간봉 종가)",
             f"매수가 {fmt_price(st, t['in'])} ({fmt_time(t['in_ts'])}) · 보유 {fmt_dur(t['out_ts'] - t['in_ts'])}",
             f"이번 거래 <b>{fmt_pct(t['pnl'])}</b> ({'+' if t['gain'] >= 0 else '−'}{fmt_money(st, abs(t['gain']))}, 수수료 포함)"]
    if "funding" in t:
        lines.append(f"펀딩비 {'받음 +' if t['funding'] >= 0 else '냄 −'}{fmt_money(st, abs(t['funding']))} (선물 1배 숏, 이번 거래에 포함)")
    if t.get("liq"):
        lines.append(f"⚠️ 보유 중 강제 청산됨 (청산가 {fmt_price(st, t['liq_price'])}) → 이 거래의 원금은 0")
    lines += ["", "청산 신호", checklist(exit_checks(st["preset"], ind, i, side)), "",
             f"가상 자산 <b>{fmt_money(st, st['cash'])}</b> (누적 {fmt_pct((st['cash'] / st['capital'] - 1) * 100)}) · 거래 {cnt}",
             "이제 현금으로 다음 진입 신호를 기다립니다."]
    if late:
        lines.append(f"\n⚠️ 프로그램이 꺼져 있던 동안 나온 신호를 늦게 처리했습니다 (지금 시세 {fmt_price(st, price)}).")
    return "\n".join(lines)


def msg_progress(st, ind, i, price, now, title="⏳ 진행 상황"):
    eq, cum, cnt = totals(st, price)
    lines = [f"<b>{title}</b>", esc(head(st)), ""]
    if st["pos"] != 0:
        e = st["entry"]
        unreal = (eq / e["base"] - 1) * 100
        lines += [f"{'보유' if st['pos'] == 1 else sname(st, 'hold')} 중 · 진입 후 {fmt_dur(now - e['ts'])}",
                  f"현재가 <b>{fmt_price(st, price)}</b> · 진입가 {fmt_price(st, e['price'])}",
                  f"평가 손익 <b>{fmt_pct(unreal)}</b> (수수료 포함)", "",
                  f"청산 조건 ({fmt_time(st['last_bar'] + BAR)} 마감 봉 기준)", checklist(exit_checks(st["preset"], ind, i, st["pos"]))]
    else:
        if st.get("flat_since"):
            ch = (price / st["flat_price"] - 1) * 100
            what = "매도 덕분에 피한 하락" if ch < 0 else "매도 후 오른 폭"
            lines += [f"현금 대기 중 · 매도 후 {fmt_dur(now - st['flat_since'])}",
                      f"현재가 <b>{fmt_price(st, price)}</b> · 매도가 {fmt_price(st, st['flat_price'])} ({what} {fmt_pct(ch)})"]
        else:
            lines += [f"현금 대기 중 · 시작 후 {fmt_dur(now - st['started'])}", f"현재가 <b>{fmt_price(st, price)}</b>"]
        lines += ["", f"매수 조건 ({fmt_time(st['last_bar'] + BAR)} 마감 봉 기준)", checklist(entry_checks(st["preset"], ind, i, 1))]
        if st["dir"] == "both":
            lines += [sname(st, "cond"), checklist(entry_checks(st["preset"], ind, i, -1))]
    lines += ["", f"가상 자산 <b>{fmt_money(st, eq)}</b> (원금 {fmt_money(st, st['capital'])}, 누적 {fmt_pct(cum)}) · 거래 {cnt}"]
    return "\n".join(lines)


def msg_bar(st, closed, c, ind, i, price, now):
    """4시간봉이 마감될 때마다 보내는 갱신 (웹페이지 가상매매 기간이 4시간마다 바뀌는 내용)"""
    bar_end = closed[i][0] + BAR
    eq, cum, cnt = totals(st, price)
    ch = (c[i] / c[i - 1] - 1) * 100 if i > 0 else 0.0
    lines = [f"<b>🕐 {kst(bar_end):%H:%M} 봉 마감</b>", esc(head(st)), "",
             f"종가 <b>{fmt_price(st, c[i])}</b> (직전 봉 {fmt_pct(ch)}) · 현재가 {fmt_price(st, price)}"]
    if st.get("wait_from") is not None:
        lines.append("상태: --wait 로 지금 신호가 끝나기를 기다리는 중 (현금)")
    elif st["pos"] != 0:
        e = st["entry"]
        lines.append(f"상태: {'보유' if st['pos'] == 1 else sname(st, 'hold')} 중 · 진입 후 {fmt_dur(now - e['ts'])} · "
                     f"평가 손익 <b>{fmt_pct((eq / e['base'] - 1) * 100)}</b>")
    else:
        lines.append("상태: 현금 대기 중")
    lines.append(f"가상 자산 <b>{fmt_money(st, eq)}</b> (누적 {fmt_pct(cum)}) · 거래 {cnt}")
    pos0 = st["pos"] if st.get("wait_from") is None else st["wait_from"]
    trig = next_triggers(st, c[:i + 1], {k: v[:i + 1] for k, v in ind.items()}, pos0)
    names = {"sell": "🔴 매도", "buy": "🟢 매수", "invBuy": f"🟣 {sname(st, 'open')}", "invSell": f"🟣 {sname(st, 'close')}"}
    lines += ["", f"다음 봉 ({kst(bar_end + BAR):%H:%M} 마감) 매매 기준" + (" · 전략 기준 (--wait 중이라 따라가지 않음)" if st.get("wait_from") is not None else "")]
    tf = MACD_TF.get(st["preset"])
    if tf and not is_tf_end(tf, closed[i][0] + BAR, None):
        trig = []
        lines.append(f"{tf['name']} 마감 봉이 아니라 매매 판단 없음 · 다음 판단: {kst(next_tf_close(tf, closed[i][0])):%m-%d %H:%M} 마감 봉")
    for kind, px, how in trig:
        if px is not None:
            lines.append(f"{names[kind]}: 종가 {fmt_price(st, px)} {how} (현재가 {fmt_pct((px / price - 1) * 100)})")
        elif how == "always":
            lines.append(f"{names[kind]}: 다음 봉 종가와 상관없이 청산")
        else:
            lines.append(f"{names[kind]}: 현재가 −50% ~ +100% 안에서는 신호 없음")
    return "\n".join(lines)


# ───────── 상태 ─────────
def load_state(acct="crs"):
    f = state_file(acct)
    if not f.exists():
        opt = "" if acct == "crs" else f" --acct {acct}"
        raise SystemExit(f"[{ACCOUNTS[acct]}] 진행 중인 가상 투자가 없습니다.  python tools/paper_trader.py start{opt} --preset C --capital 10000000  으로 시작해 주세요.")
    st = json.loads(f.read_text(encoding="utf-8"))
    st["acct"] = acct
    return st


def save_state(st):
    HOME.mkdir(exist_ok=True)
    f = state_file(acct_of(st))
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: v for k, v in st.items() if k != "_fund"}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)
    write_state_js(st)


def join_price(st):
    """시작할 때 전략이 이미 보유 중이라 현재가로 따라 산 가격 (웹페이지 가상매매 기간이 같은 진입가로 계산하게)"""
    near = lambda t: t is not None and abs(t - st["started"]) < 120
    if st.get("entry") and near(st["entry"]["ts"]):
        return st["entry"]["price"]
    if st.get("trades") and near(st["trades"][0]["in_ts"]):
        return st["trades"][0]["in"]
    return None


def write_state_js(st, ended=None):
    """ended: stop 한 시각. 종료한 가상 투자도 다음 start 전까지 웹페이지에서 계속 볼 수 있게 남긴다."""
    keep = {k: st.get(k) for k in ("acct", "preset", "coin", "ex", "dir", "inverse", "capital", "started", "report_days", "wait")}
    keep.update({"pos": st["pos"], "equity_cash": st["cash"], "entry": st["entry"], "trades": len(st["trades"]),
                 "saved": time.time(), "ended": ended, "join_price": join_price(st),
                 # 실제 체결 기록: 웹페이지 가상매매 기간이 다시 계산하지 않고 이 기록대로 그린다
                 "last_bar": st.get("last_bar"),
                 "fills": [{"side": t["side"], "in": t["in"], "in_ts": t["in_ts"], "out": t["out"], "out_ts": t["out_ts"]}
                           for t in st["trades"]]})
    acct = acct_of(st)
    state_js_file(acct).write_text("// tools/paper_trader.py 가 자동으로 씀 · 웹페이지 백테스트의 '가상매매' 기간용\n"
                                   f"window.{js_var(acct)} = " + json.dumps(keep, ensure_ascii=False) + ";\n", encoding="utf-8")


def evaluate(st, now=None):
    closed, price = market(st["ex"], st["coin"], now)
    c = [r[4] for r in closed]
    ind = indicators(c, ts=[r[0] for r in closed])
    pos = positions(ind, st["preset"], st["dir"] == "long")
    st["_fund"] = funding_by_bar(st["coin"], [r[0] for r in closed]) if uses_fut(st) else {}
    return closed, c, ind, pos, price


def step(st, now=None):
    """마감됐지만 아직 처리 안 한 봉을 순서대로 처리하고, 필요하면 진행 상황을 보낸다."""
    now = now or time.time()
    closed, c, ind, pos, price = evaluate(st, now)
    ts = [r[0] for r in closed]
    todo = [i for i in range(len(ts)) if ts[i] > st["last_bar"]]
    fund = st.pop("_fund", {})
    for i in todo:
        late = now - (ts[i] + BAR) > 3600  # 마감 후 1시간 넘게 지나 처리
        if fut_bar(st, closed[i][2], c[i], fund.get(ts[i], 0.0)):  # 선물 숏: 펀딩비 정산 · 강제 청산
            e = st["entry"]
            send("\n".join([f"<b>⚠️ 인버스(선물 1배 숏) 강제 청산</b>", esc(head(st)), "",
                             f"{fmt_time(ts[i] + BAR)} KST 마감 봉 고가 {fmt_price(st, closed[i][2])} ≥ 청산가 {fmt_price(st, e['liq_price'])}",
                             f"진입가 {fmt_price(st, e['price'])} · 이 거래의 원금 {fmt_money(st, e['base'])} 은 0이 되었습니다.",
                             "전략이 인버스 매도 신호를 낼 때 거래를 마무리합니다."]))
            log(f"[{acct_of(st)}] liquidated @ {e['liq_price']}")
        target = pos[i]
        if st.get("wait_from") is not None:  # --wait: 시작할 때의 전략 상태가 바뀔 때까지 따라가지 않음
            if target == st["wait_from"]:
                st["last_bar"] = ts[i]
                continue
            st["wait_from"] = None
        if target != st["pos"]:
            if st["pos"] != 0:
                t = close_pos(st, c[i], ts[i] + BAR)
                save_bar(st, ts[i])
                send(msg_close(st, ind, i, t, price, late))
                log(f"[{acct_of(st)}] close {t['side']} @ {t['out']} pnl {t['pnl']:.2f}%")
            if target != 0 and st["cash"] > 0:  # 강제 청산으로 원금이 0이 되면 더 거래하지 않는다
                open_pos(st, target, c[i], ts[i] + BAR)
                save_bar(st, ts[i])
                send(msg_open(st, ind, i, price, ts[i], late))
                log(f"[{acct_of(st)}] open {target} @ {c[i]}")
            st["last_report"] = now
        st["last_bar"] = ts[i]
    save_state(st)
    last_i = len(ts) - 1
    if todo and st.get("bar_report", True):  # 4시간봉 마감 갱신 (밀린 봉이 여러 개면 마지막 봉 하나만)
        send(msg_bar(st, closed, c, ind, last_i, price, now))
        log(f"[{acct_of(st)}] bar {fmt_time(ts[last_i] + BAR)} sent")
    since = max(st["last_report"], st["entry"]["ts"] if st["entry"] else st.get("flat_since") or st["started"])
    if now - since >= st["report_days"] * 86400 - 60:
        send(msg_progress(st, ind, last_i, price, now))
        st["last_report"] = now
        save_state(st)
        log(f"[{acct_of(st)}] progress sent")
    return st, price, ind, last_i


def save_bar(st, bar_ts):
    st["last_bar"] = bar_ts
    save_state(st)


# ───────── 실행기 하나만 (PowerShell run 과 가상매매 서버가 겹치면 알림이 두 번 감) ─────────
def pid_alive(pid):
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return code.value == 259  # STILL_ACTIVE


def other_runner():
    try:
        pid = int(PID_FILE.read_text())
    except Exception:
        return None
    return pid if pid != os.getpid() and pid_alive(pid) else None


def claim_runner():
    other = other_runner()
    if other:
        raise SystemExit(f"이미 다른 창(PID {other})에서 가상매매를 확인하고 있습니다. 그 창(PowerShell의 run 또는 가상매매 서버)을 닫은 뒤 다시 실행해 주세요.")
    HOME.mkdir(exist_ok=True)
    PID_FILE.write_text(str(os.getpid()))


# ───────── 명령 ─────────
def cmd_setup(a):
    c = tg_conf()
    if a.token:
        c["token"] = a.token.strip()
    if a.chat:
        c["chat_id"] = a.chat.strip()
    if not c.get("token"):
        raise SystemExit("--token <봇 토큰> 이 필요합니다. 텔레그램 @BotFather 에서 /newbot 으로 만들 수 있습니다.")
    me = tg_call(c["token"], "getMe", {})
    if not me.get("ok"):
        raise SystemExit(f"토큰을 확인해 주세요: {me}")
    if not c.get("chat_id"):
        up = tg_call(c["token"], "getUpdates", {})
        chats = [u[k]["chat"] for u in up.get("result", []) for k in ("message", "channel_post") if k in u]
        if not chats:
            raise SystemExit(f"@{me['result']['username']} 봇에게 텔레그램에서 아무 메시지나 보낸 뒤 다시 실행해 주세요.")
        c["chat_id"] = str(chats[-1]["id"])
    HOME.mkdir(exist_ok=True)
    TG_CONF.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    global DRY
    DRY = False
    send("✅ 가상 투자 알림이 연결되었습니다.")
    print(f"연결 완료: 봇 @{me['result']['username']} → 채팅 {c['chat_id']} (테스트 메시지를 보냈습니다)")


def cmd_start(a):
    acct = getattr(a, "acct", "crs") or "crs"
    if state_file(acct).exists() and not a.force:
        st = load_state(acct)
        raise SystemExit(f"이미 진행 중인 가상 투자가 있습니다: {head(st)}\n끝내려면 stop, 덮어쓰려면 --force 를 붙여 주세요.")
    if acct == "ls":  # 롱숏 탭: 항상 양방향, 숏은 '인버스'로 부른다
        a.dir = "both"
    now = time.time()
    st = {"acct": acct, "preset": a.preset, "coin": a.coin, "ex": a.ex, "dir": a.dir, "capital": a.capital, "cash": float(a.capital),
          "report_days": a.report_days, "started": now, "pos": 0, "entry": None, "trades": [],
          "flat_since": None, "flat_price": None, "last_report": now, "wait_from": None, "wait": bool(a.wait),
          "inverse": acct == "ls"}
    closed, c, ind, pos, price = evaluate(st, now)
    i = len(closed) - 1
    st["last_bar"] = closed[i][0]
    cur = pos[i]
    eq, cum, cnt = totals(st, price)
    lines = ["<b>🚀 가상 투자 시작</b>", esc(head(st)), "",
             f"가상 원금 <b>{fmt_money(st, a.capital)}</b> · 수수료 {EXCHANGES[a.ex]['fee'] * 100:g}% (거래마다)",
             f"현재가 {fmt_price(st, price)} · 마지막 마감 봉 {fmt_time(closed[i][0] + BAR)} KST",
             f"지금 전략 상태: <b>{ {1: '보유(롱)', -1: sname(st, 'hold'), 0: '현금'}[cur] }</b>",
             f"진행 상황 알림: 매매 없이 {a.report_days:g}일이 지날 때마다"]
    if cur != 0 and a.wait:
        st["wait_from"] = cur
        lines.append("\n--wait: 지금 보유 신호는 건너뛰고, 전략이 한 번 청산한 뒤 다음 진입 신호부터 따라갑니다.")
    save_state(st)
    send("\n".join(lines))
    if cur != 0 and not a.wait:
        open_pos(st, cur, price, now)
        save_state(st)
        send(msg_open(st, ind, i, price, closed[i][0], False, joined=True))
    elif cur == 0:
        send(msg_progress(st, ind, i, price, now, title="💤 매수 신호 대기"))
    log(f"start {head(st)} capital {a.capital}")


def cmd_once(a):
    accts = active_accounts()
    if not accts:
        load_state()  # 안내 문구
    for acct in accts:
        step(load_state(acct))


def cmd_run(a):
    if not active_accounts():
        load_state()  # 안내 문구
    claim_runner()
    log("run: " + " / ".join(head(load_state(x)) for x in active_accounts()))
    failing = False
    while True:
        try:
            prices = []
            for acct in active_accounts():  # 실행 중에 다른 창에서 start·stop 한 계좌도 따라간다
                st = load_state(acct)
                st, price, _, _ = step(st)
                prices.append(f"[{ACCOUNTS[acct]}] {fmt_price(st, price)}")
            if failing:
                send("✅ 시세 확인이 다시 정상입니다.")
                failing = False
        except SystemExit:
            raise
        except Exception as e:  # 네트워크 오류 등: 5분 뒤 다시
            log(f"error: {e!r}")
            if not failing:
                try:
                    send(f"⚠️ 시세 확인 중 오류가 났습니다. 5분마다 다시 시도합니다.\n{esc(repr(e))}"[:500])
                except Exception:
                    pass
                failing = True
            time.sleep(300)
            continue
        now = time.time()
        nxt = (int(now) // BAR + 1) * BAR + 60  # 다음 4시간봉 마감 1분 뒤 (01·05·09·13·17·21시 KST)
        log(f"next check {fmt_time(nxt)} KST · 현재가 " + (" · ".join(prices) or "진행 중인 계좌 없음"))
        time.sleep(max(30, nxt - now))


def cmd_status(a):
    st = load_state(a.acct)
    st, price, ind, i = step(st)
    send(msg_progress(st, ind, i, price, time.time(), title="📋 현재 상황"))


def cmd_stop(a):
    st = load_state(a.acct)
    st, price, _, _ = step(st)
    eq, cum, cnt = totals(st, price)
    lines = ["<b>🏁 가상 투자 종료</b>", esc(head(st)), "",
             f"기간 {fmt_time(st['started'])} ~ {fmt_time(time.time())} ({fmt_dur(time.time() - st['started'])})",
             f"원금 {fmt_money(st, st['capital'])} → <b>{fmt_money(st, eq)}</b> ({fmt_pct(cum)})",
             f"거래 {cnt}" + (" · 마지막 포지션은 현재가로 평가" if st["pos"] else "")]
    for t in st["trades"][-10:]:
        lines.append(f"· {fmt_time(t['in_ts'])[:10]} → {fmt_time(t['out_ts'])[:10]}  {fmt_pct(t['pnl'])}")
    send("\n".join(lines))
    arch = HOME / f"state-{'' if a.acct == 'crs' else a.acct + '-'}{datetime.now(KST):%Y%m%d-%H%M}.json"
    state_file(a.acct).replace(arch)
    write_state_js(st, ended=time.time())  # 웹페이지 '가상매매' 기간은 다음 start 전까지 이 종료된 가상 투자를 보여 준다
    print(f"종료했습니다. 기록: {arch}")


def cmd_check(a):
    base = load_base(a.ex, a.coin)
    c = [r[4] for r in base]
    ind = indicators(c, ts=[r[0] for r in base])
    fee = EXCHANGES[a.ex]["fee"]
    inv = getattr(a, "acct", "crs") == "ls"   # 롱숏 계좌: 양방향, 바이낸스면 인버스 = 선물 1배 숏
    if inv:
        a.dir = "both"
    fund = funding_by_bar(a.coin, [r[0] for r in base]) if inv and a.ex == "binance" else {}
    print(f"{a.ex} {a.coin} {fmt_time(base[0][0])} ~ {fmt_time(base[-1][0])} · {len(c)}봉 · 수수료 {fee * 100:g}%"
          + (f" · 인버스 = 선물 1배 숏 (수수료 {FUT_FEE * 100:g}%, 펀딩비 {len(fund)}봉)" if fund else ""))
    for p in PRESETS:
        pos = positions(ind, p, a.dir == "long")
        st = {"ex": a.ex, "pos": 0, "cash": 1.0, "entry": None, "trades": [], "inverse": inv}
        for i, x in enumerate(pos):
            fut_bar(st, base[i][2], c[i], fund.get(base[i][0], 0.0))
            if x != st["pos"]:
                if st["pos"] != 0:
                    close_pos(st, c[i], base[i][0])
                if x != 0 and st["cash"] > 0:
                    open_pos(st, x, c[i], base[i][0])
        print(f"  {p:>2}: {(value(st, c[-1]) - 1) * 100:+,.2f}%  (거래 {len(st['trades']) + (1 if st['pos'] else 0)}회)")
    print(f"  보유: {(c[-1] / c[0] - 1) * 100:+,.2f}%")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="CRS 하이브리드 가상 투자 · 텔레그램 알림")
    ap.add_argument("--dry", action="store_true", help="텔레그램 대신 화면에만 출력")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup", help="텔레그램 봇 연결")
    s.add_argument("--token")
    s.add_argument("--chat")
    s = sub.add_parser("start", help="가상 투자 시작")
    s.add_argument("--preset", required=True, type=str.upper, choices=list(PRESETS))
    s.add_argument("--capital", required=True, type=float, help="가상 원금 (업비트=원, 바이낸스=USDT)")
    s.add_argument("--coin", default="BTC", type=str.upper, choices=list(COINS))
    s.add_argument("--ex", default="upbit", choices=list(EXCHANGES))
    s.add_argument("--dir", default="long", choices=["long", "both"])
    s.add_argument("--report-days", default=3, type=float, help="매매 없이 이 일수가 지날 때마다 진행 상황 알림 (기본 3)")
    s.add_argument("--wait", action="store_true", help="지금 보유 신호는 건너뛰고 다음 신호부터 따라감")
    s.add_argument("--force", action="store_true", help="진행 중인 가상 투자를 덮어씀")
    sub.add_parser("run", help="계속 실행 (4시간봉 마감마다 확인)")
    sub.add_parser("once", help="한 번 확인")
    sub.add_parser("status", help="현재 상황 보내기")
    sub.add_parser("stop", help="종료하고 최종 결과 보내기")
    for name in ("start", "status", "stop"):
        sub.choices[name].add_argument("--acct", default="crs", choices=list(ACCOUNTS),
                                       help="가상 계좌: crs = 기존 CRS 탭, ls = 롱숏 탭 (롱 + 인버스)")
    s = sub.add_parser("check", help="전체 기간 백테스트 (웹페이지와 비교용, --acct ls 면 롱숏 탭 계산)")
    s.add_argument("--coin", default="BTC", type=str.upper, choices=list(COINS))
    s.add_argument("--ex", default="upbit", choices=list(EXCHANGES))
    s.add_argument("--dir", default="long", choices=["long", "both"])
    s.add_argument("--acct", default="crs", choices=list(ACCOUNTS), help="ls = 롱숏 탭 계산 (바이낸스 인버스 = 선물 1배 숏)")
    for name in ("run", "once", "status", "stop", "check", "start", "setup"):
        sub.choices[name].add_argument("--dry", action="store_true", default=argparse.SUPPRESS)
    a = ap.parse_args()
    global DRY
    DRY = a.dry or DRY
    {"setup": cmd_setup, "start": cmd_start, "run": cmd_run, "once": cmd_once,
     "status": cmd_status, "stop": cmd_stop, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
