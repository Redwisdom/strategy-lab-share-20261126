"""업비트 연동 시험: 가짜 업비트·가짜 바이낸스로 원화 → USDT → 바이낸스 송금을 앱 서버(crs_api)째 돌려 봄.

가짜 업비트는 JWT 서명과 query_hash 를 진짜처럼 확인하고, 원화 입금 승인 · 시장가 매수 · 출금 지연 · 출금 허용 주소를 흉내 냄.
같은 돈이 두 번 나가지 않는지(보내다 끊겼을 때) 도 본다.

  python server/test_upbit.py
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(tempfile.mkdtemp(prefix="crs_upbit_"))
(ROOT / "live-u1").mkdir()
os.environ.update(CRS_BOTS_HOME=str(ROOT), CRS_API_HOME=str(ROOT / "api"), CRS_NO_SYSTEMD="1", LIVE_HOME=str(ROOT / "live-u1"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import crs_api as api  # noqa: E402
import crs_upbit as cu  # noqa: E402
import live_trader as lt  # noqa: E402

time.sleep = lambda *a: None
FAILS = []


def check(name, cond):
    print(("  ok  " if cond else "  XX  ") + name)
    if not cond:
        FAILS.append(name)


ACCESS, SECRET = "A" * 40, "S" * 40
BN_ADDR = "TBinanceAddr111111111111111111111"


class FakeUpbit:
    """가짜 업비트 (한 계정)"""
    def __init__(self):
        self.krw, self.usdt, self.price = D("0"), D("0"), D("1400")
        self.addresses = [{"currency": "USDT", "net_type": "TRX", "withdraw_address": BN_ADDR, "exchange_name": "Binance"}]
        self.deposits, self.orders, self.withdraws = {}, {}, {}
        self.can_withdraw, self.fee = True, D("0")
        self.calls, self.drop_next = [], None   # drop_next: 이 경로 POST 는 처리하고 응답만 끊음
        self.approve = True

    def http(self, method, url, body, headers):
        u = urllib.parse.urlsplit(url)
        params = dict(urllib.parse.parse_qsl(u.query)) if method == "GET" else json.loads(body or b"{}")
        # JWT 확인
        tok = headers["Authorization"].split(" ", 1)[1]
        h, p, s = tok.split(".")
        want = base64.urlsafe_b64encode(hmac.new(SECRET.encode(), f"{h}.{p}".encode(), hashlib.sha512).digest()).rstrip(b"=").decode()
        pl = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
        if s != want or pl["access_key"] != ACCESS:
            raise cu.UpbitError(401, "jwt_verification", "bad sig")
        if params:
            qs = urllib.parse.unquote(urllib.parse.urlencode(params))
            if pl.get("query_hash") != hashlib.sha512(qs.encode()).hexdigest():
                raise cu.UpbitError(401, "invalid_query_payload", "bad hash")
        self.calls.append((method, u.path, params))
        r = self.route(method, u.path, params)
        if method == "POST" and self.drop_next == u.path:
            self.drop_next = None
            raise ConnectionError("응답 끊김 (시험)")
        return r

    def route(self, m, path, q):
        if path == "/v1/accounts":
            return [{"currency": "KRW", "balance": str(self.krw), "locked": "0"}, {"currency": "USDT", "balance": str(self.usdt), "locked": "0"}]
        if path == "/v1/withdraws/coin_addresses":
            return self.addresses
        if path == "/v1/deposits/krw":
            uid = f"dep{len(self.deposits)}"
            self.deposits[uid] = {"uuid": uid, "amount": q["amount"], "state": "PROCESSING", "created_at": time.strftime("%Y-%m-%dT%H:%M:%S+09:00")}
            return self.deposits[uid]
        if path == "/v1/deposit":
            if q.get("uuid"):
                return self.deposits[q["uuid"]]
            return list(self.deposits.values())[-1] if self.deposits else None
        if path == "/v1/orders":
            krw = D(q["price"])
            if krw * D("1.0005") > self.krw:
                raise cu.UpbitError(400, "insufficient_funds_bid", "잔고 부족")
            if any(o["identifier"] == q["identifier"] for o in self.orders.values()):
                raise cu.UpbitError(400, "duplicate_identifier", "중복")
            vol = (krw / self.price).quantize(D("0.00000001"))
            self.krw -= krw * D("1.0005")
            self.usdt += vol
            uid = f"ord{len(self.orders)}"
            self.orders[uid] = {"uuid": uid, "identifier": q["identifier"], "state": "cancel", "executed_volume": str(vol),
                                "trades": [{"funds": str(krw), "volume": str(vol)}]}
            return self.orders[uid]
        if path == "/v1/order":
            for o in self.orders.values():
                if o["uuid"] == q.get("uuid") or o["identifier"] == q.get("identifier"):
                    return o
            raise cu.UpbitError(404, "order_not_found", "없음")
        if path == "/v1/withdraws/chance":
            return {"currency": {"withdraw_fee": str(self.fee), "wallet_support": ["deposit", "withdraw"]},
                    "account": {"balance": str(self.usdt)},
                    "withdraw_limit": {"minimum": "1", "fixed": 6, "can_withdraw": self.can_withdraw,
                                       "withdraw_delayed_fiat": "0" if self.can_withdraw else "100000"}}
        if path == "/v1/withdraws/coin":
            if q["address"] not in [a["withdraw_address"] for a in self.addresses]:
                raise cu.UpbitError(400, "invalid_parameter", "주소 미등록")
            amt = D(q["amount"])
            if amt + self.fee > self.usdt:
                raise cu.UpbitError(400, "insufficient_funds_withdraw", "잔고 부족")
            self.usdt -= amt + self.fee
            uid = f"wd{len(self.withdraws)}"
            self.withdraws[uid] = {"uuid": uid, "amount": q["amount"], "state": "PROCESSING", "txid": None,
                                   "created_at": time.strftime("%Y-%m-%dT%H:%M:%S+09:00")}
            BIN.pending.append((uid, amt))
            return self.withdraws[uid]
        if path == "/v1/withdraw":
            if q.get("uuid"):
                return self.withdraws[q["uuid"]]
            return list(self.withdraws.values())[-1] if self.withdraws else None
        raise AssertionError(f"모르는 경로 {m} {path}")

    def tick(self):
        """업비트 쪽 시간 경과: 입금 승인, 출금 완료"""
        for d in self.deposits.values():
            if d["state"] == "PROCESSING" and self.approve:
                d["state"] = "ACCEPTED"
                self.krw += D(d["amount"])
        for w in self.withdraws.values():
            if w["state"] == "PROCESSING":
                w["state"], w["txid"] = "DONE", "tx-" + w["uuid"]


class FakeBinance:
    def __init__(self):
        self.usdt, self.pending, self.hist = D("0"), [], []

    def tick(self):
        for uid, amt in self.pending:
            self.hist.append({"txId": "tx-" + uid, "amount": str(amt), "status": 1, "coin": "USDT"})
            self.usdt += amt
        self.pending = []


UPB, BIN = FakeUpbit(), FakeBinance()
cu.Upbit.http = lambda self, m, url, body, h: UPB.http(m, url, body, h)


class FakeBn(lt.Binance):
    def req(self, base, method, path, params=None, signed=False):
        if path == "/sapi/v1/capital/deposit/address":
            return {"address": BN_ADDR, "tag": "", "coin": "USDT"}
        if path == "/sapi/v1/capital/deposit/hisrec":
            return BIN.hist
        if path == "/api/v3/time" or path == "/fapi/v1/time":
            return {"serverTime": int(time.time() * 1000)}
        if path == "/api/v3/account":
            return {"balances": [{"asset": "USDT", "free": str(BIN.usdt), "locked": "0"}]}
        raise AssertionError(path)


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


def run(n=12):
    """서버 송금 작업을 n 번 돌림 (사이사이 업비트·바이낸스 시간 경과)"""
    for _ in range(n):
        for r in api.q("SELECT id, data FROM transfers"):
            j = json.loads(r["data"])
            if j.get("next_try"):
                j["next_try"] = 0
                api.q("UPDATE transfers SET data=? WHERE id=?", (json.dumps(j), r["id"]))
        api.transfer_tick()
        UPB.tick()
        BIN.tick()


def last():
    r = api.q("SELECT * FROM transfers ORDER BY created DESC LIMIT 1", one=True)
    return r["state"], json.loads(r["data"])


def inbox():
    p = ROOT / "live-u1" / "inbox.jsonl"
    return [json.loads(x)["title"] for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


PW = {"password": "pass-word-1"}
print("연동")
st, r = call("GET", "/api/upbit")
check("처음: 연동 안 됨 · 바이낸스 주소는 보임", st == 200 and not r["connected"] and r["binance_address"] == BN_ADDR)
check("송금: 연동 전엔 400", call("POST", "/api/upbit/send", {"source": "bank", "krw": 100000, **PW})[0] == 400)
check("틀린 키 → 400 (비밀 키 안내)", call("POST", "/api/upbit/key", {"access_key": ACCESS, "secret_key": "X" * 40})[1].get("error", "").find("비밀 키") >= 0)
st, r = call("POST", "/api/upbit/key", {"access_key": ACCESS, "secret_key": SECRET, "two_factor": "kakao"})
check(f"맞는 키 → 연동 ({st} {r.get('error', '')})", st == 200)
u = api.q("SELECT * FROM users WHERE id=1", one=True)
check("키는 암호화해 저장", SECRET not in (u["upbit_secret_enc"] or "") and u["upbit_hint"] == "AAAA…AAAA")
st, r = call("GET", "/api/upbit")
check("연동됨 · 주소 등록 확인", r["connected"] and r["address_ok"] and r["krw"] == 0)

print("케이뱅크 → 업비트 → USDT → 바이낸스")
check("본인 확인 없으면 400", call("POST", "/api/upbit/send", {"source": "bank", "krw": 140000})[0] == 400)
st, r = call("POST", "/api/upbit/send", {"source": "bank", "krw": 140000, **PW})
check(f"송금 시작 ({st} {r.get('error', '')})", st == 200)
check("진행 중엔 하나 더 못 보냄", call("POST", "/api/upbit/send", {"source": "bank", "krw": 10000, **PW})[0] == 409)
run(12)
s, j = last()
check(f"완료: 바이낸스에 도착 ({s} {j.get('note', '')})", s == "done" and D(j["arrived"]) > 99)
check("원화 수수료까지 남김 없이 (업비트 원화 ≥ 0)", UPB.krw >= 0 and BIN.usdt == D(j["arrived"]))
check("입금 요청 1번 · 주문 1번 · 출금 1번", [p for m, p, _ in UPB.calls if m == "POST"] == ["/v1/deposits/krw", "/v1/orders", "/v1/withdraws/coin"])
check("알림: 송금 하나에 결과(도착) 하나만", sum(1 for t in inbox() if t[:2] in ("🚀 ", "🏦 ", "✅ ", "💱 ", "📤 ")) == 0
      and sum(1 for t in inbox() if t.startswith("🎉 ")) == 1 and "1 USDT ≈" in (ROOT / "live-u1" / "inbox.jsonl").read_text(encoding="utf-8"))
st, r = call("GET", "/api/upbit")
check("화면: 최근 송금 완료", r["transfers"][0]["state"] == "done" and not r["transfers"][0]["active"])

print("업비트 원화로 · 출금 지연 · 응답 끊김")
UPB.krw = D("200000")
UPB.can_withdraw = False
UPB.calls.clear()
UPB.drop_next = "/v1/orders"   # 주문은 들어갔는데 응답이 끊김
check("업비트 원화보다 많이 → 400", call("POST", "/api/upbit/send", {"source": "upbit", "krw": 199950, **PW})[0] == 400)
st, r = call("POST", "/api/upbit/send", {"source": "upbit", "krw": 100000, **PW})
check("업비트 원화로 송금 시작", st == 200)
run(6)
s, j = last()
check(f"주문 응답이 끊겨도 다시 주문하지 않고 이어 감 ({s})", sum(1 for m, p, _ in UPB.calls if p == "/v1/orders") == 1 and j.get("usdt"))
check("출금 지연: 기다리는 중 (실패 아님)", s == "withdraw" and j.get("t_wait") and "⏳" in inbox()[-1])
UPB.can_withdraw = True
UPB.drop_next = "/v1/withdraws/coin"   # 출금도 응답 끊김
run(8)
s, j = last()
check(f"지연 풀리면 자동으로 보내고 도착 ({s})", s == "done" and sum(1 for m, p, _ in UPB.calls if p == "/v1/withdraws/coin") == 1)

print("막히는 경우")
UPB.addresses = []
UPB.krw = D("100000")
st, r = call("POST", "/api/upbit/send", {"source": "upbit", "krw": 50000, **PW})
check("바이낸스 주소 미등록 → 400 (등록 안내)", st == 400 and "출금 허용 주소" in r["error"])
UPB.addresses = [{"currency": "USDT", "net_type": "TRX", "withdraw_address": BN_ADDR}]
UPB.approve = False
st, r = call("POST", "/api/upbit/send", {"source": "bank", "krw": 30000, **PW})
run(2)
r0 = api.q("SELECT * FROM transfers ORDER BY created DESC LIMIT 1", one=True)
j = json.loads(r0["data"])
j["t_req"] -= 3600
api.q("UPDATE transfers SET data=? WHERE id=?", (json.dumps(j), r0["id"]))
run(1)
s, j = last()
check("30분 넘게 입금 승인 없음 → 멈춤 (안내)", s == "failed" and "승인" in j["note"])
check("진행 중 송금이 없으면 연동 해제 가능", call("POST", "/api/upbit/key", {"remove": True})[0] == 200
      and not api.q("SELECT upbit_key_enc FROM users WHERE id=1", one=True)[0])

print()
print("모두 통과" if not FAILS else f"실패 {len(FAILS)}개: {FAILS}")
sys.exit(1 if FAILS else 0)
