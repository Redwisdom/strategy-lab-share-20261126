"""매매 여러 개 (API 키 하나) 시험: 가짜 바이낸스로 live_trader 를 돌려 매매마다 장부가 맞는지 확인.

가짜 거래소는 실제처럼 같은 코인 선물 숏을 하나로 합치고(단방향·격리), 격리 증거금도 하나로 묶는다.
돈이 새거나(선물 지갑에 남거나) 한 매매가 다른 매매 몫을 가져가지 않는지 본다.

  python server/test_multi.py
"""
import json
import os
import sys
import tempfile
import time
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(tempfile.mkdtemp(prefix="crs_multi_"))
TMP = ROOT / "live-u1"   # 앱 가입자 1번의 봇 폴더
TMP.mkdir()
os.environ.update(LIVE_HOME=str(TMP), CRS_BOTS_HOME=str(ROOT), CRS_API_HOME=str(ROOT / "api"), CRS_NO_SYSTEMD="1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import live_trader as lt  # noqa: E402

_real_time = time.time
time.sleep = lambda *a: None   # 손익 기록 기다림 등은 건너뜀
FAILS = []


def check(name, cond):
    print(("  ok  " if cond else "  XX  ") + name)
    if not cond:
        FAILS.append(name)


class Ex:
    """가짜 거래소 상태 (같은 API 키 = 같은 지갑)"""
    def __init__(self):
        self.spot = {"USDT": D("1000")}
        self.px = {"BTC": D("100000"), "ETH": D("4000")}
        self.w = D("0")   # 선물 지갑 가용
        self.pos = {}     # sym → {"qty": 음수, "entry": 가격, "im": 격리 증거금}
        self.income, self.orders, self.clock = [], {}, 0
        self.fee = D("0.0004")

    def tick(self):   # 거래소 기록 시각 = 실제 시각 (ms, 겹치지 않게)
        self.clock = max(self.clock + 1, int(_real_time() * 1000))
        return self.clock

    def inc(self, sym, typ, v):
        self.income.append({"symbol": sym, "incomeType": typ, "income": str(v), "asset": "USDT", "time": self.tick()})

    def funding(self, coin, rate):
        """숏은 펀딩비율이 +면 받음: 격리 증거금에 더해짐"""
        sym = coin + "USDT"
        p = self.pos.get(sym)
        if p and p["qty"]:
            v = -p["qty"] * self.px[coin] * D(rate)
            p["im"] += v
            self.inc(sym, "FUNDING_FEE", v)

    def risk(self, sym):
        p = self.pos.get(sym) or {"qty": D(0), "entry": D(0), "im": D(0)}
        coin = sym[:-4]
        upnl = p["qty"] * (self.px[coin] - p["entry"]) if p["qty"] else D(0)
        return {"symbol": sym, "positionSide": "BOTH", "positionAmt": str(p["qty"]), "entryPrice": str(p["entry"]),
                "unRealizedProfit": str(upnl), "isolatedMargin": str(p["im"] + upnl if p["qty"] else 0), "isolatedWallet": str(p["im"]), "markPrice": str(self.px[coin]),
                "liquidationPrice": str(p["entry"] * 2)}

    def req(self, base, method, path, params=None, signed=False):
        p = params or {}
        if path in ("/api/v3/time", "/fapi/v1/time"):
            return {"serverTime": time.time() * 1000}
        if path == "/api/v3/account":
            return {"balances": [{"asset": k, "free": str(v), "locked": "0"} for k, v in self.spot.items() if v]}
        if path == "/api/v3/exchangeInfo":
            return {"symbols": [{"filters": [{"filterType": "LOT_SIZE", "stepSize": "0.00001", "minQty": "0.00001"},
                                             {"filterType": "NOTIONAL", "minNotional": "5"}]}]}
        if path in ("/api/v3/ticker/price", "/fapi/v1/ticker/price"):
            return {"price": str(self.px[p["symbol"][:-4]])}
        if path == "/fapi/v1/exchangeInfo":
            return {"symbols": [{"symbol": s + "USDT", "filters": [{"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                                                                     {"filterType": "MIN_NOTIONAL", "notional": "20"}]} for s in self.px]}
        if path == "/fapi/v2/balance":
            return [{"asset": "USDT", "availableBalance": str(self.w)}]
        if method == "GET" and path == "/fapi/v1/multiAssetsMargin":
            return {"multiAssetsMargin": self.__dict__.setdefault("multi", True)}
        if method == "GET" and path == "/fapi/v1/positionSide/dual":
            return {"dualSidePosition": self.__dict__.setdefault("dual", True)}
        if path == "/fapi/v2/positionRisk":
            return [self.risk(p["symbol"])]
        if path == "/fapi/v1/income":
            return [r for r in self.income if r["symbol"] == p["symbol"] and r["time"] >= int(p["startTime"])][:1000]
        if path in ("/api/v3/order", "/fapi/v1/order") and method == "GET":
            o = self.orders.get(p["origClientOrderId"])
            if not o:
                raise lt.ApiError(400, json.dumps({"code": -2013, "msg": "no order"}))
            return o
        if method == "POST":
            return self.post(path, p)
        raise AssertionError(f"모르는 요청 {method} {path}")

    def post(self, path, p):
        if path == "/sapi/v1/asset/transfer":
            a = D(p["amount"])
            if p["type"] == "MAIN_UMFUTURE":
                assert self.spot["USDT"] >= a, "현물 USDT 부족"
                self.spot["USDT"] -= a
                self.w += a
            else:
                assert self.w >= a, f"선물 가용 {self.w} < 이체 {a}"
                self.w -= a
                self.spot["USDT"] += a
            return {"tranId": self.tick()}
        if path == "/fapi/v1/multiAssetsMargin":
            self.multi = p["multiAssetsMargin"] == "true"
            self.mode_changes = getattr(self, "mode_changes", 0) + 1
            return {}
        if path == "/fapi/v1/positionSide/dual":
            self.dual = p["dualSidePosition"] == "true"
            return {}
        if path == "/fapi/v1/marginType" and self.__dict__.setdefault("multi", True):
            raise lt.ApiError(400, json.dumps({"code": -4168, "msg": "Unable to adjust to isolated-margin mode under the Multi-Assets mode."}))
        if path in ("/fapi/v1/marginType", "/fapi/v1/leverage"):
            return {}
        if path == "/fapi/v1/positionMargin":
            sym, a = p["symbol"], D(p["amount"])
            pos = self.pos[sym]
            if p["type"] == 1:
                assert self.w >= a
                self.w -= a
                pos["im"] += a
            else:
                assert pos["im"] - a >= -pos["qty"] * self.px[sym[:-4]] * D("0.5"), "증거금을 너무 많이 뺌"
                pos["im"] -= a
                self.w += a
            return {}
        if path == "/api/v3/order":
            coin = p["symbol"][:-4]
            px = self.px[coin]
            if p["side"] == "BUY":
                quote = D(p["quoteOrderQty"])
                assert self.spot["USDT"] >= quote, "현물 USDT 부족 (매수)"
                qty = (quote / px).quantize(D("0.00001"), rounding="ROUND_DOWN")
                quote = qty * px
                fee = qty * D("0.001")
                self.spot["USDT"] -= quote
                self.spot[coin] = self.spot.get(coin, D(0)) + qty - fee
                fills = [{"commissionAsset": coin, "commission": str(fee)}]
            else:
                qty = D(p["quantity"])
                assert self.spot.get(coin, D(0)) >= qty, "코인 부족 (매도)"
                quote = qty * px
                fee = quote * D("0.001")
                self.spot[coin] -= qty
                self.spot["USDT"] += quote - fee
                fills = [{"commissionAsset": "USDT", "commission": str(fee)}]
            o = {"orderId": self.tick(), "side": p["side"], "status": "FILLED", "executedQty": str(qty), "cummulativeQuoteQty": str(quote), "fills": fills}
            self.orders[p["newClientOrderId"]] = o
            return o
        if path == "/fapi/v1/order":
            sym, coin, q = p["symbol"], p["symbol"][:-4], D(p["quantity"])
            px = self.px[coin]
            pos = self.pos.setdefault(sym, {"qty": D(0), "entry": D(0), "im": D(0)})
            fee = q * px * self.fee
            if p["side"] == "SELL":   # 숏 열기·늘리기: 증거금 1배를 지갑에서 격리로
                need = q * px
                assert self.w >= need + fee, f"선물 가용 부족 {self.w} < {need + fee}"
                tot = -pos["qty"] + q
                pos["entry"] = ((-pos["qty"]) * pos["entry"] + q * px) / tot
                pos["qty"] = -tot
                pos["im"] += need
                self.w -= need + fee
            else:   # 줄이기: 줄인 비율만큼 격리 증거금이 풀리고 손익이 지갑으로
                assert p.get("reduceOnly") == "true" and q <= -pos["qty"]
                rel = pos["im"] * q / (-pos["qty"])
                pnl = q * (pos["entry"] - px)
                pos["im"] -= rel
                pos["qty"] += q
                self.w += rel + pnl - fee
                self.inc(sym, "REALIZED_PNL", pnl)
                if pos["qty"] == 0:
                    self.w += pos["im"]
                    pos["im"] = D(0)
            self.inc(sym, "COMMISSION", -fee)
            o = {"orderId": self.tick(), "status": "FILLED", "executedQty": str(q), "avgPrice": str(px), "clientOrderId": p["newClientOrderId"]}
            self.orders[p["newClientOrderId"]] = o
            # 실제 바이낸스처럼 체결 응답의 평균가가 0 으로 오는 경우 (주문을 다시 조회하면 진짜 값)
            return {**o, "avgPrice": "0.00", "status": "NEW"}
        raise AssertionError(f"모르는 주문 {path}")


EX = Ex()


class FakeBn(lt.Binance):
    def req(self, base, method, path, params=None, signed=False):
        return EX.req(base, method, path, params, signed)


lt.client = lambda acc, conf: FakeBn("k", "s", conf["env"], dry=conf["dry_run"])
SHORT_SEEN = []   # 숏을 열 때마다 장부에 적힌 진입가
_aso = lt.apply_short_open
def _rec_short(bn, coin, s_, r, acc):
    out = _aso(bn, coin, s_, r, acc)
    SHORT_SEEN.append(D(s_["entry"]["price"]))
    return out
lt.apply_short_open = _rec_short
SENT = []
lt.send = lambda text: SENT.append(text)

# 전략 신호: 시험이 정함
SIG = {"bar": 1_800_000_000 // lt.BAR * lt.BAR, "t": {}}


class FakeSig:
    def market(self, coin):
        return None, None, None, float(EX.px[coin])

    def target(self, coin, preset, direction="both"):
        return SIG["t"].get((coin, preset), 0), SIG["bar"], float(EX.px[coin])


lt.Signals = FakeSig


def step(targets=None, **px):
    """새 4시간봉: 가격·신호를 바꾸고 한 번 돌림"""
    SIG["bar"] += lt.BAR
    for k, v in px.items():
        EX.px[k] = D(str(v))
    SIG["t"].update(targets or {})
    SENT.clear()
    lt.cmd_once(None)
    return list(SENT)


def state():
    return json.loads((TMP / "state.json").read_text(encoding="utf-8"))


def slot(name):
    A = state()["accounts"].get(name)
    return next(iter(A["slots"].values())) if A else None


class Args:
    def __init__(self, **k):
        self.__dict__.update(k)


def ledger_usdt():
    return sum(D(s["usdt"]) for A in state()["accounts"].values() for s in A["slots"].values())


# ───────── 시작: 매매 하나 (ETH · S2) ─────────
conf = {"env": "main", "dry_run": False, "user": {"id": 1, "name": "철수"},
        "accounts": [{"name": "U1", "preset": "S2", "dir": "tp", "api_key_enc": "KEY", "api_secret_enc": "SEC", "coins": {"ETH": 100}}]}
(TMP / "config.json").write_text(json.dumps(conf), encoding="utf-8")
lt.client = lambda acc, conf: FakeBn("k", "s", conf["env"], dry=conf["dry_run"])
SIG["t"][("ETH", "S2")] = 1
lt.cmd_start(Args(join=False, force=False))
check("시작: 다음 신호 기다림", slot("U1")["wait_from"] == 1)

print("매매 추가")
lt.cmd_addslot(Args(acct="T1", coin="BTC", preset="A", dir="tp", amount="300"))
lt.cmd_addslot(Args(acct="T2", coin="BTC", preset="B", dir="tp", amount="200"))
check("추가: 설정·장부에 매매 3개", len(json.loads((TMP / "config.json").read_text())["accounts"]) == 3 and len(state()["accounts"]) == 3)
try:
    lt.cmd_addslot(Args(acct="T3", coin="BTC", preset="A", dir="tp", amount="10"))
    check("같은 코인·전략·방향 중복 거절", False)
except SystemExit as e:
    check("같은 코인·전략·방향 중복 거절", "이미" in str(e))
try:
    lt.cmd_addslot(Args(acct="T3", coin="BTC", preset="C", dir="tp", amount="500"))
    check("쓸 수 있는 USDT 보다 많으면 거절", False)
except SystemExit as e:
    check("쓸 수 있는 USDT 보다 많으면 거절 (1000 - 100 - 300 - 200 = 400)", "400.00" in str(e))
eqs = [json.loads(x) for x in (TMP / "equity.jsonl").read_text().splitlines()]
check("자산 기록: 넣은 돈은 flow 로", [e.get("flow") for e in eqs][-2:] == [None, 200.0] and eqs[-1]["capital"] == 600)

print("둘 다 숏 (같은 BTC 숏 하나로 합쳐짐)")
step({("BTC", "A"): -1, ("BTC", "B"): -1, ("ETH", "S2"): 0})   # ETH 는 신호가 바뀌어 기다림 끝 (현금 그대로)
step({("BTC", "A"): -1, ("BTC", "B"): -1})
# 신호가 처음과 같으면 기다리므로, 시작 때(0)와 달라진 지금 들어감
check("멀티에셋·헤지 모드였으면 숏 전에 끄고 진행 (-4168 방지)", EX.multi is False and EX.dual is False and EX.mode_changes == 1)
p = EX.pos["BTCUSDT"]
qa, qb = D(slot("T1")["fut"]["qty"]), D(slot("T2")["fut"]["qty"])
check("숏 수량: 거래소 = 두 매매 합", -p["qty"] == qa + qb and qa > 0 and qb > 0)
EX.funding("BTC", "0.001")
EX.funding("BTC", "0.001")
print("BTC 10% 하락 뒤 A 만 숏 정리")
r = step({("BTC", "A"): 0}, BTC=90000)
a = slot("T1")
check("A 정리: 현금, 숏 없음", a["pos"] == 0 and a["fut"] is None)
want_a = D("300") + qa * (D("100000") - D("90000"))   # 증거금 + 숏 이익 (수수료·펀딩비는 따로)
got_a = D(a["usdt"])
check(f"A 몫 ≈ 300 + 이익 {float(want_a):.2f} (받음 {float(got_a):.2f})", abs(got_a - want_a) < D("2"))
check("A 정리 문구 (웹이 읽는 모양)", any("회수 (실현손익" in x and "펀딩비" in x and "수수료" in x for x in r))
check("B 숏은 그대로", -EX.pos["BTCUSDT"]["qty"] == qb and D(slot("T2")["fut"]["qty"]) == qb)
print("BTC 다시 5% 올라간 뒤 B 정리")
r = step({("BTC", "B"): 0}, BTC=94500)
b = slot("T2")
want_b = D("200") + qb * (D("100000") - D("94500"))
check(f"B 몫 ≈ 200 + 이익 {float(want_b):.2f} (받음 {float(b['usdt']):.2f})", abs(D(b["usdt"]) - want_b) < D("2"))
check("선물 지갑에 남은 돈 없음 (새지 않음)", EX.w < D("0.05") and EX.pos["BTCUSDT"]["qty"] == 0)
check("현물 USDT = 장부 합 + 묶이지 않은 돈 400", abs(EX.spot["USDT"] - ledger_usdt() - D("400")) < D("0.05"))

print("금액 추가")
step({("ETH", "S2"): 1})   # ETH 매수
e0 = slot("U1")
lt.cmd_topup(Args(acct="U1", amount="50"))
e1 = slot("U1")
check("코인 들고 있으면 바로 더 삼, 운용 금액 150", D(e1["capital"]) == 150 and D(e1["qty"]) > D(e0["qty"]) and D(e1["usdt"]) < 1)
check("평균 단가 (수수료 0.1% 포함)", abs(D(e1["entry"]["price"]) / EX.px["ETH"] - 1) < D("0.002"))
lt.cmd_topup(Args(acct="T1", amount="20"))
check("현금 매매에 추가: 현금으로 둠", D(slot("T1")["usdt"]) == D(a["usdt"]) + 20)

print("매매 하나 종료")
SENT.clear()
lt.cmd_slot(Args(acct="U1", do="stop-after"))
check("다음 매도 때 종료 예약 (코인 있음)", slot("U1")["exit_after"] is True)
r = step({("ETH", "S2"): -1})   # 숏 신호 → 팔기만 하고 숏은 안 잡음 → 끝
check("예약한 매매: 팔고 끝냄 (숏 안 잡음)", slot("U1") is None and "ETHUSDT" not in EX.pos and any("매도 후 종료" in x for x in r))
check("설정에서도 빠짐", [x["name"] for x in json.loads((TMP / "config.json").read_text())["accounts"]] == ["T1", "T2"])
lt.cmd_slot(Args(acct="T2", do="hold"))
r = step({("BTC", "B"): 1})
check("일시정지 매매는 주문 안 함", slot("T2")["pos"] == 0 and any("일시정지" in x for x in r))
lt.cmd_slot(Args(acct="T2", do="unhold"))
r = step({("BTC", "A"): -1})
check("다른 매매(A)는 계속 (숏)", slot("T1")["pos"] == -1)
lt.cmd_slot(Args(acct="T1", do="stop-now"))
check("지금 종료: 숏 닫고 장부에서 뺌", slot("T1") is None and EX.pos["BTCUSDT"]["qty"] == 0 and EX.w < D("0.05"))
lt.cmd_slot(Args(acct="T2", do="stop-now"))
check("마지막 매매 종료 → EXITED", not state()["accounts"] and (TMP / "EXITED").exists())
check("남은 돈은 모두 현물 USDT", EX.w < D("0.05") and EX.spot.get("BTC", 0) < D("0.0001") and EX.spot["USDT"] > 900)
closed = state()["closed"]
check("끝낸 매매 기록 4개", [c["name"] for c in closed] == ["U1", "T1", "T2"] or len(closed) == 3)

print("들어간 가격이 다른 숏 둘 (격리 증거금 나누기)")
(TMP / "EXITED").unlink()
(TMP / "state.json").unlink()
conf["accounts"] = [{"name": "U1", "preset": "S2", "dir": "tp", "api_key_enc": "KEY", "api_secret_enc": "SEC", "coins": {"BTC": 300}},
                    {"name": "T5", "preset": "A", "dir": "tp", "api_key_enc": "KEY", "api_secret_enc": "SEC", "coins": {"BTC": 300}}]
(TMP / "config.json").write_text(json.dumps(conf), encoding="utf-8")
SIG["t"].update({("BTC", "S2"): 0, ("BTC", "A"): 0})
EX.px["BTC"] = D("100000")
lt.cmd_start(Args(join=False, force=False))
usdt0 = EX.spot["USDT"]
step({("BTC", "S2"): -1}, BTC=100000)
step({("BTC", "A"): -1}, BTC=80000)
q1, q2 = D(slot("U1")["fut"]["qty"]), D(slot("T5")["fut"]["qty"])
EX.funding("BTC", "0.0005")
EX.px["BTC"] = D("83000")
bn = FakeBn("k", "s", "main")
tot_eq = sum(lt.slot_equity(bn, "BTC", slot(n), EX.px["BTC"]) for n in ("U1", "T5"))
risk = EX.risk("BTCUSDT")
check(f"둘 다 숏일 때 평가 합 = 거래소 선물 전체 ({float(tot_eq):.2f})", abs(tot_eq - (EX.w + EX.pos["BTCUSDT"]["im"] + D(risk["unRealizedProfit"]))) < D("0.3"))
r = step({("BTC", "S2"): 0}, BTC=85000)   # 먼저 들어간 U1 정리 (이익)
w1 = D("300") + q1 * (D("100000") - D("85000"))
check(f"U1 ≈ {float(w1):.2f} (받음 {float(D(slot('U1')['usdt'])):.2f})", abs(D(slot("U1")["usdt"]) - w1) < D("0.5"))
r = step({("BTC", "A"): 0}, BTC=90000)    # 나중에 들어간 T5 정리 (손해)
w2 = D("300") + q2 * (D("80000") - D("90000"))
check(f"T5 ≈ {float(w2):.2f} (받음 {float(D(slot('T5')['usdt'])):.2f})", abs(D(slot("T5")["usdt"]) - w2) < D("0.5"))
check("선물 지갑·포지션 비었음", EX.w < D("0.05") and EX.pos["BTCUSDT"]["qty"] == 0 and abs(EX.pos["BTCUSDT"]["im"]) < D("0.05"))
check("거래소 현물 USDT 변화 = 두 장부 변화 합", abs((EX.spot["USDT"] - usdt0) - (ledger_usdt() - 600)) < D("0.05"))
lt.cmd_slot(Args(acct="U1", do="stop-now"))
lt.cmd_slot(Args(acct="T5", do="stop-now"))

print("장부와 거래소가 다르면 멈춤")
(TMP / "EXITED").unlink()
(TMP / "state.json").unlink()
conf["accounts"] = [{"name": "U1", "preset": "S2", "dir": "tp", "api_key_enc": "KEY", "api_secret_enc": "SEC", "coins": {"BTC": 100}},
                    {"name": "T9", "preset": "A", "dir": "tp", "api_key_enc": "KEY", "api_secret_enc": "SEC", "coins": {"BTC": 100}}]
(TMP / "config.json").write_text(json.dumps(conf), encoding="utf-8")
SIG["t"].update({("BTC", "S2"): 0, ("BTC", "A"): 0})
lt.cmd_start(Args(join=False, force=False))
step({("BTC", "S2"): 1, ("BTC", "A"): 1})
check("둘 다 BTC 현물 보유", slot("U1")["pos"] == 1 and slot("T9")["pos"] == 1)
EX.spot["BTC"] -= D(slot("U1")["qty"]) / 2   # 누가 거래소에서 직접 팔았음
r = step()
check("현물 합이 모자라면 그 코인 매매 둘 다 멈춤", slot("U1")["paused"] and slot("T9")["paused"] and any("장부와 거래소" in x for x in r))

print("앱 서버(crs_api)로: 매매 추가 · 금액 추가 · 매매 하나 일시정지·종료")
import contextlib  # noqa: E402
import io  # noqa: E402
import threading  # noqa: E402
import urllib.request  # noqa: E402
import crs_api as api  # noqa: E402

for f in ("state.json", "EXITED", "config.json", "equity.jsonl"):
    if (TMP / f).exists():
        (TMP / f).unlink()


def run_trader(u, *args, timeout=180):
    """서버가 부르는 live_trader 명령을 같은 프로세스에서 (가짜 거래소 그대로)"""
    out, rc = io.StringIO(), 0
    old = sys.argv
    sys.argv = ["live_trader.py", *args]
    try:
        with contextlib.redirect_stdout(out):
            lt.main()
    except SystemExit as e:
        rc = 0 if e.code in (None, 0) else 1
        if isinstance(e.code, str):
            out.write(e.code)
    finally:
        sys.argv = old
    return rc, out.getvalue().strip()


api.run_trader = run_trader
api.binance_client = lambda k, s_, env: FakeBn("k", "s", "main")
api.tg_call = lambda *a, **k: {"ok": True, "result": []}
api.init_db()
api.crs_crypto.master_key()
api.q("INSERT INTO users(id,uid,nickname,env,status,api_key_enc,api_secret_enc,key_hint,created,folder,login_id,pw_hash,must_change_pw) VALUES(1,?,?,?,?,?,?,?,?,?,?,?,0)",
      ("777", "철수", "main", "active", api.crs_crypto.encrypt("K" * 64), api.crs_crypto.encrypt("S" * 64), "K…K", time.time(), "live-u1", "chulsoo", api.hash_pw("pass-word-1")))
api.q("INSERT INTO devices VALUES('dev1',1,'x','폰','active',0,0,0)")
api.q("INSERT INTO sessions VALUES(?,?,?,?,?)", (api.sha("tok"), "dev1", 1, time.time(), time.time() + 3600))
srv = api.ThreadingHTTPServer(("127.0.0.1", 0), api.H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Content-Type": "application/json", "Cookie": "crs_s=tok", "X-CRS": "1"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


EX.spot = {"USDT": D("500")}
SIG["t"].update({("ETH", "S2"): 0, ("BTC", "A"): 0, ("BTC", "S2"): 0})
check("시작 전: 넣을 수 있는 최대 = 현물 USDT 전부", call("GET", "/api/bot/free") == (200, {"usdt": 500.0}))
plan = lambda c, st_, d, amt: {"action": "add", "plan": {"coin": c, "strategy": st_, "dir": d, "amount": amt}}
st, r = call("POST", "/api/bot", plan("ETH", "S2", "tp", 100))
check(f"첫 매매 = 봇 시작 ({st} {r.get('error', '')})", st == 200 and r["started"] and len(r["trades"]) == 1)
st, r = call("POST", "/api/bot", plan("BTC", "A", "tp", 150))
check("매매 두 개(100+150) 뒤: 최대 250", call("GET", "/api/bot/free") == (200, {"usdt": 250.0}))
check(f"두 번째 매매 추가 ({st} {r.get('error', '')})", st == 200 and len(r["trades"]) == 2 and r["trades"][1]["strategy_name"] == "하이브리드 A")
st, r = call("POST", "/api/bot", plan("BTC", "A", "tp", 20))
check("같은 조건 매매 → 400 (금액 추가 안내)", st == 400 and "금액을 더해" in r["error"])
st, r = call("POST", "/api/bot", plan("BTC", "S2", "long", 300))
check("남은 USDT(250)보다 많이 → 400", st == 400 and "250.00" in r["error"])
tid = r2 = None
st, r = call("GET", "/api/bot")
tid = r["trades"][1]["id"]
st, r = call("POST", "/api/bot", {"action": "topup", "trade": tid, "amount": 50})
check("금액 추가 → 운용 금액 200", st == 200 and next(t for t in r["trades"] if t["id"] == tid)["capital"] == 200)
st, a = call("GET", "/api/account")
check("내 계좌: 매매마다 한 칸 (전략·방향 이름)", st == 200 and [(x["coin"], x["strategy_name"]) for x in a["slots"]] == [("ETH", "S2 단독"), ("BTC", "하이브리드 A")]
      and a["slots"][1]["id"] == tid and a["slots"][0]["dir_name"])
check("매매 일시정지: 재확인 없으면 400", call("POST", "/api/bot", {"action": "pause", "trade": tid})[0] == 400)
st, r = call("POST", "/api/bot", {"action": "pause", "trade": tid, "password": "pass-word-1"})
check("매매 일시정지 (비밀번호)", st == 200 and next(t for t in r["trades"] if t["id"] == tid)["hold"] and not r["paused"])
st, r = call("POST", "/api/bot", {"action": "resume", "trade": tid})
check("매매 다시 켜기", st == 200 and not next(t for t in r["trades"] if t["id"] == tid)["hold"])
step({("BTC", "A"): 1})
st, r = call("POST", "/api/bot", {"action": "stop", "trade": tid, "mode": "after_sell", "password": "pass-word-1"})
check("코인 있는 매매: 다음 매도 때 종료 예약", st == 200 and next(t for t in r["trades"] if t["id"] == tid)["exit_after"])
st, r = call("POST", "/api/bot", {"action": "cancel_exit", "trade": tid})
check("종료 예약 취소", st == 200 and not next(t for t in r["trades"] if t["id"] == tid)["exit_after"])
st, r = call("POST", "/api/bot", {"action": "stop", "trade": tid, "mode": "now", "password": "pass-word-1"})
check("매매 하나 지금 종료 (팔고 빠짐, 봇은 계속)", st == 200 and r["started"] and [t["coin"] for t in r["trades"]] == ["ETH"] and EX.spot.get("BTC", 0) < D("0.00001"))
st, r = call("POST", "/api/bot", {"action": "stop", "trade": r["trades"][0]["id"], "mode": "after_sell", "password": "pass-word-1"})
check("마지막 매매(현금)를 끝내면 봇도 꺼짐", st == 200 and not r["started"])
eqs = [json.loads(x) for x in (TMP / "equity.jsonl").read_text().splitlines()]
perf = api.performance_of(TMP)
check(f"수익률은 넣고 뺀 돈에 흔들리지 않음 (누적 {perf['total_pct']}%, 수수료·못 판 끝수만큼)", -1.5 < perf["total_pct"] < 0)

print("지금 바로 시작 (join)")
for f in ("EXITED",):
    if (TMP / f).exists():
        (TMP / f).unlink()
SIG["t"].update({("ETH", "S2"): 1, ("BTC", "A"): 0})
st, r = call("POST", "/api/bot", {**plan("ETH", "S2", "tp", 100), "join": True})
sl = lambda c: next(x for A in json.loads((TMP / "state.json").read_text(encoding="utf-8"))["accounts"].values() for k, x in A["slots"].items() if k == c)
check(f"지금 바로 + 전략이 매수 중 → 바로 삼 ({st} {r.get('error', '')})", st == 200 and sl("ETH")["pos"] == 1 and D(sl("ETH")["qty"]) > 0)
st, r = call("POST", "/api/bot", {**plan("BTC", "A", "tp", 100), "join": True})
check("지금 바로 + 전략이 현금 → 다음 신호 기다림 (안 삼)", st == 200 and sl("BTC")["pos"] == 0 and sl("BTC")["wait_from"] is None)
SIG["t"].update({("BTC", "S2"): 1})
st, r = call("POST", "/api/bot", plan("BTC", "S2", "long", 100))
check("다음 신호부터 (기본) → 전략이 매수 중이어도 안 삼", st == 200 and sl("BTC") is not None and len(r["trades"]) == 3
      and all(x["pos"] == 0 for A in json.loads((TMP / "state.json").read_text(encoding="utf-8"))["accounts"].values() if A["preset"] == "S2" and "BTC" in A["slots"] for x in A["slots"].values()))
step({})
check("다른 매매는 그 사이 두 번 사지 않음", sl("ETH")["pos"] == 1)

# 증거금을 선물로 옮긴 뒤 숏 주문 전에 오류 → 그 사이 자산을 0 으로 적으면 월별 수익률이 -100% 가 됨
check("숏 진입가는 응답 평균가가 0 이어도 실제 체결가로 적힘", all(D(sl_["entry"]["price"]) > 0 for A_ in json.loads((TMP / "state.json").read_text(encoding="utf-8"))["accounts"].values() for sl_ in A_["slots"].values() if sl_.get("pos") == -1 and sl_.get("entry")) and SHORT_SEEN and min(SHORT_SEEN) > 0)
gap = {"usdt": "0", "qty": "0", "pos": 0, "fut": {"margin_in": "736.37", "t0": 0, "qty": "0", "inc": "0"}}
check("숏을 열기 전 선물로 옮긴 증거금도 자산으로 셈", lt.slot_equity(None, "ETH", gap, 1) == D("736.37"))

print()
print("모두 통과" if not FAILS else f"실패 {len(FAILS)}개: {FAILS}")
sys.exit(1 if FAILS else 0)
