"""CRS 앱 '타임머신' 탭: 서버에서만 계산하는 백테스트.

앱에는 결과 숫자(수익률·MDD·거래 내역·자산 곡선)만 보낸다. 지표 값이나 조건은 보내지 않는다 (전략은 서버에만).
계산은 가상매매(paper_trader.py)와 똑같다: 4시간봉 마감 종가에 사고팔고, 현물 수수료 0.1%,
숏은 선물 1배 (수수료 0.05%, 펀딩비, 강제 청산 포함).
"""
import threading
import time
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))

import paper_trader as pt

EX = "binance"
STRATS = {  # 앱에 보이는 이름 (조건은 안 보임)
    "MD": "MACD 일봉 (봇이 쓰는 전략)",
    "M": "MACD 주봉",
    "A": "하이브리드 A",
    "B": "하이브리드 B",
    "C": "하이브리드 C",
    "S2": "S2 단독",
}
DIRS = {"long": "롱만 (현물)", "both": "롱·숏 (숏은 선물 1배)", "tp": "롱·숏 + 익절"}
MAX_CAPITAL = 1e9
# 웹페이지에서 바꿔 볼 수 있는 조건 (관리자가 허용한 계정만, crs_web.py). 시험 계산에만 쓰고 봇의 조건은 바뀌지 않는다.
TUNE = [
    {"key": "crsLen", "label": "CRS 길이 (4시간봉 수)", "def": 365, "min": 10, "max": 450, "for": "A·B·C·S2"},
    {"key": "crsAvgLen", "label": "CRS 신호선 EMA", "def": 90, "min": 5, "max": 300, "for": "A·B·C·S2"},
    {"key": "smmaLen", "label": "SMMA 길이", "def": 7, "min": 1, "max": 200, "for": "A·B·C"},
    {"key": "maLen", "label": "MA 길이", "def": 50, "min": 2, "max": 400, "for": "A·B·C·익절"},
    {"key": "slopeBars", "label": "MA 기울기 비교 봉 수", "def": 6, "min": 1, "max": 100, "for": "A"},
    {"key": "level50", "label": "진입 기준 CRS ± (B·S2)", "def": 50, "min": 1, "max": 99, "for": "B·S2"},
    {"key": "level25", "label": "진입 기준 CRS ± (C)", "def": 25, "min": 1, "max": 99, "for": "C"},
    {"key": "tpGap", "label": "숏 익절: MA보다 몇 % 아래", "def": 25, "min": 1, "max": 90, "for": "익절"},
    {"key": "macdFast", "label": "MACD 빠른 EMA", "def": 12, "min": 2, "max": 100, "for": "MACD"},
    {"key": "macdSlow", "label": "MACD 느린 EMA", "def": 26, "min": 3, "max": 200, "for": "MACD"},
    {"key": "macdSig", "label": "MACD 시그널", "def": 9, "min": 2, "max": 100, "for": "MACD"},
]
TUNE_DEF = {t["key"]: t["def"] for t in TUNE}
_lock = threading.Lock()
_series = {}  # coin -> {"key", "rows", "c", "ts", "ind", "pos": {}, "fund": None}


apply_tp = pt.apply_tp   # 실전 봇과 같은 함수


def clean_params(params):
    """바꾼 조건 검사 → 전체 값 dict, 기본값과 같으면 None"""
    if not params:
        return None
    if not isinstance(params, dict):
        raise ValueError("조건 형식이 이상합니다")
    out = dict(TUNE_DEF)
    spec = {t["key"]: t for t in TUNE}
    for k, v in params.items():
        t = spec.get(k)
        if not t:
            raise ValueError("없는 조건입니다")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or not t["min"] <= v <= t["max"]:
            raise ValueError(f"{t['label']}: {t['min']} ~ {t['max']} 사이 정수로 넣어 주세요")
        out[k] = int(v)
    if out["macdFast"] >= out["macdSlow"]:
        raise ValueError("MACD 빠른 EMA 는 느린 EMA 보다 짧아야 합니다")
    return None if out == TUNE_DEF else out


def tuned_ind(s, strategy, P):
    """바꾼 길이로 계산한 지표"""
    c, n = s["c"], len(s["c"])
    if strategy in pt.MACD_TF:
        return dict(s["ind"], **pt.tf_macd(strategy, c, s["ts"], {"fast": P["macdFast"], "slow": P["macdSlow"], "sig": P["macdSig"]}))
    crs = s["crs"]
    if P["crsLen"] not in crs:   # 가장 오래 걸리는 계산: 최근 몇 개는 남겨 둠
        if len(crs) >= 6:
            crs.pop(next(iter(crs)))
        crs[P["crsLen"]] = pt.compound_risk(c, P["crsLen"])
    cr = crs[P["crsLen"]]
    ema = pt.pine_smooth(cr, P["crsAvgLen"], 2 / (P["crsAvgLen"] + 1))
    ma, sb = pt.pine_sma(c, P["maLen"]), P["slopeBars"]
    up, dn = [False] * n, [False] * n
    for i in range(sb, n):
        if ma[i] is not None and ma[i - sb] is not None:
            up[i], dn[i] = ma[i] > ma[i - sb], ma[i] < ma[i - sb]
    return {"cr": cr, "crEma": ema, "smma": pt.pine_smooth(c, P["smmaLen"], 1 / P["smmaLen"]), "ma": ma, "slopeUp": up, "slopeDn": dn}


def tuned_positions(s, strategy, direction, P):
    """바꾼 조건으로 목표 포지션. 판단(pos_step)은 봇과 같은 코드를 그대로 쓰고 지표 길이·기준값만 바꾼다."""
    ind, long_only = tuned_ind(s, strategy, P), direction == "long"
    if strategy in pt.MACD_TF:
        return pt.positions(ind, strategy, long_only)
    # 진입 기준 ±L: pos_step 의 기준(50 또는 25)에 맞게 CRS·신호선을 같은 비율로 늘림 (0선·대소 비교는 그대로)
    base, level = (25, P["level25"]) if strategy == "C" else (50, P["level50"])
    if strategy != "A" and level != base:
        k = base / level
        ind = dict(ind, **{x: [None if v is None else v * k for v in ind[x]] for x in ("cr", "crEma")})
    p = pt.positions(ind, strategy, long_only)
    return pt.apply_tp(p, ind["ma"], s["c"], P["tpGap"] / 100) if direction == "tp" else p


def by_period(times, eq, hold, capital, fmt):
    """기간(월 '%Y-%m' · 연 '%Y', 한국 시간)마다 [이름, 전략 수익률 %, 그냥 들고 있기 %]. 기간 끝 자산 ÷ 직전 기간 끝 자산."""
    out, pe, ph, key = [], capital, capital, None
    for k, t in enumerate(times):
        kk = datetime.fromtimestamp(t, KST).strftime(fmt)
        if key is not None and kk != key:
            out.append([key, eq[k - 1], hold[k - 1], pe, ph])
            pe, ph = eq[k - 1], hold[k - 1]
        key = kk
    out.append([key, eq[-1], hold[-1], pe, ph])
    return [[k, round((e / b - 1) * 100, 2) if b > 0 else 0.0, round((h / bh - 1) * 100, 2)] for k, e, h, b, bh in out]


def coins():
    return [k for k in pt.COINS if pt.data_file(EX, k).exists()]


def series(coin):
    """봉·지표 (4시간마다 새로 받음). 처음 한 번은 몇 초 걸림."""
    key = int(time.time() // pt.BAR)
    s = _series.get(coin)
    if s and s["key"] == key:
        return s
    try:
        rows, _ = pt.market(EX, coin)
    except Exception:  # 거래소 연결이 안 되면 받아 둔 데이터만
        rows = pt.load_base(EX, coin)
        rows = [r for r in rows if r[0] + pt.BAR <= time.time()]
    c = [r[4] for r in rows]
    ts = [r[0] for r in rows]
    s = {"key": key, "rows": rows, "c": c, "ts": ts, "ind": pt.indicators(c, ts=ts), "pos": {}, "crs": {}, "fund": None}
    s["crs"][TUNE_DEF["crsLen"]] = s["ind"]["cr"]
    _series[coin] = s
    return s


_fx = {"t": 0, "v": None}


def usdt_krw():
    """업비트 USDT 원화 시세 (10분 캐시, 못 받으면 마지막 값 또는 None)"""
    if time.time() - _fx["t"] > 600:
        try:
            _fx["v"] = float(pt.http_json("https://api.upbit.com/v1/ticker?markets=KRW-USDT", tries=2)[0]["trade_price"])
            _fx["t"] = time.time()
        except Exception:
            _fx["t"] = time.time() - 540   # 1분 뒤 다시 시도
    return _fx["v"]


def first_ts(coin):
    """받아 둔 시세의 첫 봉 시각"""
    return pt.load_base(EX, coin)[0][0]


def options():
    out = []
    for k in coins():
        out.append({"code": k, "name": pt.COINS[k][0], "from": first_ts(k)})
    return {"coins": out, "strategies": [{"code": k, "name": v} for k, v in STRATS.items()],
            "dirs": [{"code": k, "name": v} for k, v in DIRS.items()], "usdt_krw": usdt_krw()}


TFS = {"4h": (pt.BAR, 0), "1d": (86400, 0), "1w": (pt.WEEK, 4 * 86400)}   # 그래프 시간봉: (길이, 시작 기준)


def candles(coin, tf, t0, t1):
    """그래프용 봉 [시작, 시, 고, 저, 종] (마감된 4시간봉을 일봉·주봉으로 묶음). more: 더 오래된 봉이 있는지"""
    if coin not in coins() or tf not in TFS:
        raise ValueError("코인이나 시간봉이 이상합니다")
    with _lock:
        rows = series(coin)["rows"]
    per, off = TFS[tf]
    t0 = (max(0, t0) - off) // per * per + off
    out = []
    for t, o, h, lo, c in (r[:5] for r in rows if t0 <= r[0] <= t1):
        k = (t - off) // per * per + off
        if out and out[-1][0] == k:
            b = out[-1]
            b[2], b[3], b[4] = max(b[2], h), min(b[3], lo), c
        else:
            out.append([k, o, h, lo, c])
    return {"coin": coin, "bar": per, "off": off, "digits": pt.COINS[coin][1], "more": rows[0][0] < t0, "rows": out}


def indicators(coin, strategy, params, t0):
    """그래프에 겹칠 지표 (주인 계정만, 4시간봉). rows: [시작, SMMA, MA, CRS, CRS 신호선] 또는 [시작, 없음, 없음, MACD, 시그널]"""
    if coin not in coins() or strategy not in STRATS:
        raise ValueError("코인이나 전략이 이상합니다")
    P = clean_params(params) or TUNE_DEF
    with _lock:
        s = series(coin)
        ind = tuned_ind(s, strategy, P)
    macd = strategy in pt.MACD_TF
    keys = (None, None, *pt.MACD_TF[strategy]["k"][1:3]) if macd else ("smma", "ma", "cr", "crEma")
    f = lambda k, i: None if k is None or ind[k][i] is None else float(f"{ind[k][i]:.7g}")
    names = ([f"{pt.MACD_TF[strategy]['name']} MACD {P['macdFast']}·{P['macdSlow']}", f"시그널 {P['macdSig']}"] if macd
             else [f"CRS {P['crsLen']}", f"신호선 {P['crsAvgLen']}"])
    level = None if macd or strategy == "A" else P["level25"] if strategy == "C" else P["level50"]
    return {"kind": "macd" if macd else "crs", "names": [f"SMMA {P['smmaLen']}", f"MA {P['maLen']}", *names], "level": level,
            "rows": [[t, *(f(k, i) for k in keys)] for i, t in enumerate(s["ts"]) if t >= t0]}


_quote = {"t": 0, "v": []}
_live = {}


def binance_get(path):
    err = None
    for h in pt.BINANCE_HOSTS:
        try:
            return pt.http_json(h + path, tries=1)
        except Exception as e:
            err = e
    raise err


def quotes(coin=None):
    """관심 코인 현재가·24시간 변화와, 보고 있는 코인의 진행 중인 4시간봉 (몇 초 캐시, 못 받으면 마지막 값)"""
    if time.time() - _quote["t"] > 8:
        _quote["t"] = time.time()
        try:
            syms = "%5B" + ",".join(f"%22{k}USDT%22" for k in coins()) + "%5D"
            got = {r["symbol"][:-4]: r for r in binance_get("/api/v3/ticker/24hr?type=MINI&symbols=" + syms)}
            _quote["v"] = [{"code": k, "name": pt.COINS[k][0], "digits": pt.COINS[k][1], "price": float(got[k]["lastPrice"]), "high": float(got[k]["highPrice"]),
                            "low": float(got[k]["lowPrice"]), "chg": (float(got[k]["lastPrice"]) / float(got[k]["openPrice"]) - 1) * 100} for k in coins() if k in got]
        except Exception:
            pass
    bar = None
    if coin in coins():
        if time.time() - _live.get(coin, (0,))[0] > 8:
            try:
                k = binance_get(f"/api/v3/klines?symbol={coin}USDT&interval=4h&limit=1")[0]
                _live[coin] = (time.time(), [k[0] // 1000, *(float(x) for x in k[1:5])])
            except Exception:
                pass
        bar = _live[coin][1] if coin in _live else None
    return {"quotes": _quote["v"], "bar": bar}


def _day(x, end=False):
    d = datetime.strptime(str(x), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return d.timestamp() + (86400 if end else 0) - 9 * 3600  # 한국 날짜 기준


def run(coin, strategy, direction, start, end, capital=1000.0, days=None, params=None, points=160, all_trades=False, wait=False,
        start_ts=None, join_price=None, now_price=None):
    """params: 바꾼 조건 (None = 봇과 같은 기본 조건). points: 곡선 점 개수. all_trades: 거래 전부 (아니면 최근 30개)
    wait: 실제 봇처럼 시작 때의 신호는 따라 들어가지 않고, 신호가 바뀔 때까지 현금으로 기다림
    내 매매와 똑같이 맞출 때 ('내 매매부터'): start_ts = 실제 시작 시각(초), join_price = 시작하며 바로 들어간 실제 체결가,
    now_price = 지금 가격 (마지막 마감 봉 뒤에 '지금' 점을 하나 더 붙임)"""
    if coin not in coins():
        raise ValueError("코인을 골라 주세요")
    if strategy not in STRATS:
        raise ValueError("전략을 골라 주세요")
    if direction not in DIRS:
        raise ValueError("방향을 골라 주세요")
    P = clean_params(params)
    try:
        capital = float(capital)
    except (TypeError, ValueError):
        raise ValueError("시작 금액이 이상합니다")
    if not 1 <= capital <= MAX_CAPITAL:
        raise ValueError("시작 금액은 1 이상이어야 합니다")
    if start_ts:   # 정확한 시작 시각부터 지금까지
        try:
            t0, t1 = float(start_ts), time.time()
        except (TypeError, ValueError):
            raise ValueError("시작 시각이 이상합니다")
        days = max((t1 - t0) / 86400, 1e-6)
    elif days:   # 최근 N일 (지금부터 거꾸로, 1일 = 최근 24시간)
        try:
            days = float(days)
        except (TypeError, ValueError):
            raise ValueError("기간이 이상합니다")
        if not 0 < days <= 5000:
            raise ValueError("기간이 이상합니다")
        t1 = time.time()
        t0 = t1 - days * 86400
    else:
        try:
            t0, t1 = _day(start), _day(end, True)
        except ValueError:
            raise ValueError("날짜는 2024-01-31 처럼 넣어 주세요")
    if t1 <= t0:
        raise ValueError("끝 날짜가 시작 날짜보다 뒤여야 합니다")
    with _lock:
        s = series(coin)
        long_only = direction == "long"
        pk = (strategy, direction)
        if pk not in s["pos"]:
            s["pos"][pk] = pt.positions_dir(s["ind"], strategy, direction, s["c"])
        pos = s["pos"][pk]
        same = True
        if P:
            base_pos, pos = pos, tuned_positions(s, strategy, direction, P)
            same = pos == base_pos
        if not long_only and s["fund"] is None:
            s["fund"] = pt.funding_by_bar(coin, s["ts"])
        fund = s["fund"] or {}
    rows, c, ts = s["rows"], s["c"], s["ts"]
    idx = [i for i in range(len(ts)) if t0 <= ts[i] + pt.BAR <= t1]  # 이 기간 안에 마감된 봉
    if start_ts and not idx:   # 시작 뒤 아직 마감된 봉이 없음 → 시작 직전 마감 봉만
        idx = [i for i in range(len(ts)) if ts[i] + pt.BAR <= t0][-1:]
    elif days and idx and idx[0] > 0:   # 최근 N일: 시작 시점의 봉(직전 마감 봉)부터 → 1일 = 봉 6개 변화
        idx.insert(0, idx[0] - 1)
    if len(idx) < (1 if start_ts else 2):
        raise ValueError("이 기간에는 데이터가 없습니다")
    i0, i1 = idx[0], idx[-1]
    st = {"ex": EX, "coin": coin, "inverse": not long_only, "cash": capital, "capital": capital,
          "pos": 0, "entry": None, "trades": []}
    eq, liq, joined = [], 0, False
    waiting = pos[i0] if wait else None
    for i in range(i0, i1 + 1):
        if pt.fut_bar(st, rows[i][2], c[i], fund.get(ts[i], 0.0)):
            liq += 1
        target = pos[i]
        if waiting is not None:
            if target == waiting:
                target = st["pos"]
            else:
                waiting = None
        if target != st["pos"]:
            if st["pos"] != 0:
                pt.close_pos(st, c[i], ts[i] + pt.BAR)
            if target != 0 and st["cash"] > 0:
                if i == i0 and start_ts and join_price:   # 시작하며 바로 들어간 실제 체결가·시각
                    pt.open_pos(st, target, float(join_price), float(start_ts))
                    joined = True
                else:
                    pt.open_pos(st, target, c[i], ts[i] + pt.BAR)
        eq.append(pt.value(st, float(join_price) if joined and i == i0 else c[i]))
    fee = pt.EXCHANGES[EX]["fee"]
    hold = [capital * (1 - fee) * c[i] / c[i0] for i in range(i0, i1 + 1)]
    bars = [ts[i] + pt.BAR for i in range(i0, i1 + 1)]   # 곡선 각 점의 시각
    closes, poss = [c[i] for i in range(i0, i1 + 1)], [pos[i] for i in range(i0, i1 + 1)]
    if start_ts:
        bars[0] = max(bars[0], float(start_ts))
        if joined:
            closes[0] = float(join_price)   # 첫 점의 코인 가격 = 실제 체결가
    if now_price and start_ts:   # 마지막 마감 봉 뒤 지금 가격 (실제 내 매매 평가와 같게)
        npx = float(now_price)
        bars.append(time.time()); eq.append(pt.value(st, npx)); hold.append(capital * (1 - fee) * npx / c[i0])
        closes.append(npx); poss.append(st["pos"])
    final = eq[-1]
    peak, mdd = 0.0, 0.0
    for v in eq:
        peak = max(peak, v)
        if peak > 0:
            mdd = min(mdd, v / peak - 1)
    hpeak, hmdd = 0.0, 0.0
    for v in hold:
        hpeak = max(hpeak, v)
        hmdd = min(hmdd, v / hpeak - 1)
    n = len(eq)
    stepn = max(1, n // points)
    pick = list(range(0, n, stepn)) + ([n - 1] if (n - 1) % stepn else [])
    tr = st["trades"]
    wins = sum(1 for t in tr if t["pnl"] > 0)
    days = (bars[-1] - bars[0]) / 86400
    ret = final / capital - 1
    return {
        "coin": coin, "coin_name": pt.COINS[coin][0], "strategy": STRATS[strategy], "dir": DIRS[direction],
        "from": bars[0], "to": bars[-1], "capital": capital, "final": round(final, 2),
        "return_pct": round(ret * 100, 2),
        "cagr_pct": round(((final / capital) ** (365 / days) - 1) * 100, 2) if days >= 360 and final > 0 else None,
        "mdd_pct": round(mdd * 100, 2),
        "hold_return_pct": round((hold[-1] / capital - 1) * 100, 2), "hold_mdd_pct": round(hmdd * 100, 2),
        "tuned": P is not None, "same_as_default": same,
        "trades": len(tr), "win_rate": round(wins / len(tr) * 100) if tr else None,
        "liquidations": liq,
        "profit_factor": round(sum(t["gain"] for t in tr if t["gain"] > 0) / -sum(t["gain"] for t in tr if t["gain"] < 0), 2)
        if any(t["gain"] < 0 for t in tr) else None,
        "tp_applied": direction == "tp" and strategy not in pt.MACD_TF,
        "open": {"side": st["pos"], "since": st["entry"]["ts"], "price": st["entry"]["price"]} if st["pos"] else None,
        # 곡선 점: [시각, 전략 평가액, 그냥 들고 있기, 코인 종가, 그 봉 뒤 포지션(1 롱 · -1 숏 · 0 현금)]
        "curve": [[bars[k], round(eq[k], 2), round(hold[k], 2), closes[k], poss[k]] for k in pick],
        "recent": [{"side": t["side"], "in_ts": t["in_ts"], "out_ts": t["out_ts"], "in": t["in"], "out": t["out"],
                    "pnl": round(t["pnl"], 2)} for t in (tr if all_trades else tr[-30:])][::-1],
        "monthly": by_period(bars, eq, hold, capital, "%Y-%m"),
        "yearly": by_period(bars, eq, hold, capital, "%Y"),
    }
