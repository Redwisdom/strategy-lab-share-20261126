"""업비트 연동 — 원화를 USDT 로 바꿔 내 바이낸스로 보내기 (앱 서버 crs_api 가 씀)

흐름 (송금 하나 = transfers 한 줄, 서버가 15초마다 한 단계씩 진행)
  1) 케이뱅크 → 업비트 원화 입금 요청 (POST /v1/deposits/krw). 사람이 카카오톡 등으로 승인해야 들어옴
     (업비트에 이미 있는 원화를 쓰면 이 단계는 건너뜀)
  2) 업비트에서 USDT 시장가 매수 (KRW-USDT, 원화 금액으로)
  3) 업비트 → 내 바이낸스 USDT 입금 주소로 출금 (트론 TRC20). 주소는 업비트 웹의 'Open API 출금 허용 주소'에 미리 등록돼 있어야 함
     원화 입금 직후엔 업비트 출금 지연 제도로 막힐 수 있음 → 풀릴 때까지 기다렸다가 자동으로 보냄
  4) 바이낸스 입금 기록에서 도착 확인 → 현물 USDT 로 들어와 매매에 바로 쓸 수 있음

같은 돈이 두 번 나가지 않게: 주문·입금·출금은 보내기 전에 단계를 먼저 저장하고, 응답이 끊기면 다시 보내지 않고
업비트 기록(주문 identifier, 최근 입금·출금)으로 찾아서 이어 감.
"""
import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from decimal import Decimal as D, ROUND_DOWN

BASE = "https://api.upbit.com"
MARKET = "KRW-USDT"
NET = "TRX"            # 업비트 USDT 트론 네트워크 (바이낸스는 TRX)
FEE_RATE = D("0.0005")  # 업비트 원화 마켓 수수료 (주문 금액과 별도로 원화에서 빠짐)
MIN_KRW = 5000          # 업비트 최소 주문 금액
DEPOSIT_WAIT = 30 * 60  # 원화 입금 승인 기다리는 시간
WITHDRAW_WAIT = 4 * 86400   # 출금 지연이 풀리길 기다리는 최대 시간


class UpbitError(Exception):
    def __init__(self, status, name, message):
        super().__init__(f"{status} {name}: {message}")
        self.status, self.name, self.message = status, name, message


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Upbit:
    def __init__(self, access, secret):
        self.access, self.secret = access, secret

    def token(self, params):
        payload = {"access_key": self.access, "nonce": str(uuid.uuid4())}
        if params:
            qs = urllib.parse.unquote(urllib.parse.urlencode(params, doseq=True))
            payload["query_hash"] = hashlib.sha512(qs.encode()).hexdigest()
            payload["query_hash_alg"] = "SHA512"
        msg = b64u(json.dumps({"alg": "HS512", "typ": "JWT"}).encode()) + "." + b64u(json.dumps(payload).encode())
        sig = hmac.new(self.secret.encode(), msg.encode(), hashlib.sha512).digest()
        return msg + "." + b64u(sig)

    # 실제 HTTP (시험 때는 이 함수만 가짜로 바꾼다)
    def http(self, method, url, body, headers):
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raw = e.read().decode(errors="replace")
            try:
                err = json.loads(raw).get("error") or {}
            except ValueError:
                err = {}
            raise UpbitError(e.code, err.get("name") or "", err.get("message") or raw[:200])

    def req(self, method, path, params=None):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        headers = {"Authorization": "Bearer " + self.token(params), "Content-Type": "application/json"}
        url, body = BASE + path, None
        if method == "GET":
            if params:
                url += "?" + urllib.parse.urlencode(params, doseq=True)
        else:
            body = json.dumps(params).encode()
        tries = 3 if method == "GET" else 1   # 주문·입금·출금은 다시 보내지 않음
        for a in range(tries):
            try:
                return self.http(method, url, body, headers)
            except UpbitError as e:
                if method != "GET" or (e.status < 500 and e.status != 429):
                    raise
                last = e
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if method != "GET":
                    raise
                last = e
            time.sleep(1 + a)
            headers["Authorization"] = "Bearer " + self.token(params)
        raise last

    def accounts(self):
        return {a["currency"]: a for a in self.req("GET", "/v1/accounts")}

    def free(self, cur):
        a = self.accounts().get(cur)
        return D(a["balance"]) if a else D(0)

    def coin_addresses(self):
        return self.req("GET", "/v1/withdraws/coin_addresses")

    def chance(self):
        return self.req("GET", "/v1/withdraws/chance", {"currency": "USDT", "net_type": NET})

    def deposit_krw(self, amount, two_factor):
        return self.req("POST", "/v1/deposits/krw", {"amount": str(amount), "two_factor_type": two_factor})

    def deposit(self, uid=None, currency=None):
        return self.req("GET", "/v1/deposit", {"uuid": uid, "currency": currency})

    def buy(self, krw, ident):
        return self.req("POST", "/v1/orders", {"market": MARKET, "side": "bid", "ord_type": "price", "price": str(krw), "identifier": ident})

    def order(self, uid=None, ident=None):
        return self.req("GET", "/v1/order", {"uuid": uid} if uid else {"identifier": ident})

    def withdraw(self, amount, address, tag=None):
        return self.req("POST", "/v1/withdraws/coin", {"currency": "USDT", "net_type": NET, "amount": str(amount),
                                                       "address": address, "secondary_address": tag, "transaction_type": "default"})

    def withdrawal(self, uid=None, currency=None):
        return self.req("GET", "/v1/withdraw", {"uuid": uid, "currency": currency})


# ───────── 바이낸스 쪽 (live_trader.Binance 로) ─────────
def binance_address(bn):
    """내 바이낸스 USDT(트론) 입금 주소"""
    r = bn.req("spot", "GET", "/sapi/v1/capital/deposit/address", {"coin": "USDT", "network": "TRX"}, signed=True)
    return r["address"], (r.get("tag") or None)


def binance_arrived(bn, txid, since_ms):
    """그 txid 의 입금이 바이낸스에 들어왔으면 금액, 아니면 None (status 1 성공, 6 입금됐지만 출금 잠김)"""
    rows = bn.req("spot", "GET", "/sapi/v1/capital/deposit/hisrec", {"coin": "USDT", "startTime": int(since_ms)}, signed=True)
    for r in rows:
        if r.get("txId") == txid and int(r.get("status", -1)) in (1, 6):
            return D(str(r["amount"]))
    return None


def registered(up, address):
    """업비트 출금 허용 주소에 이 바이낸스 주소(USDT·트론)가 있는지"""
    for a in up.coin_addresses():
        if a.get("currency") == "USDT" and a.get("net_type") == NET and a.get("withdraw_address") == address:
            return a
    return None


def fmt_krw(v):
    return f"{int(D(v)):,}원"


def fmt_usdt(v):
    return f"{D(v).quantize(D('0.01'), ROUND_DOWN)} USDT"


def ts_of(s):
    """업비트 시각 문자열(KST, +09:00) → 초"""
    from datetime import datetime
    try:
        return datetime.fromisoformat(s).timestamp()
    except (TypeError, ValueError):
        return 0


# ───────── 송금 한 건을 한 단계 진행 ─────────
ACTIVE = ("deposit", "deposit_sent", "depositing", "buy", "buy_sent", "buying", "withdraw", "withdraw_sent", "withdrawing", "arriving")
LABEL = {"deposit": "원화 입금 요청 중", "deposit_sent": "원화 입금 요청 중", "depositing": "원화 입금 승인 기다림 (카카오톡 등)",
         "buy": "USDT 사는 중", "buy_sent": "USDT 사는 중", "buying": "USDT 사는 중",
         "withdraw": "바이낸스로 보내는 중", "withdraw_sent": "바이낸스로 보내는 중", "withdrawing": "바이낸스로 보내는 중 (업비트 출금 처리)",
         "arriving": "바이낸스 도착 기다림", "done": "완료", "failed": "실패", "cancelled": "취소"}


def step(j, up, bn, now=None, go=False):
    """j: 송금 dict (state, krw, two_factor, ...) 를 한 단계 진행. (j, 알릴 문장들, 다음) 을 돌려줌.
    다음: None 끝 · "save" 저장하고 바로 다시 부름 · "go" 저장한 뒤 go=True 로 다시 부름 (그때 실제로 보냄).
    보내기 전 표시(t_sent 등)를 먼저 저장하므로, 표시는 있는데 결과가 없으면 다시 보내지 않고 업비트 기록에서 찾음.
    예외(연결 끊김 등)는 부른 쪽이 잡아 잠시 뒤 다시 부름."""
    now = now or time.time()
    msgs = []
    s = j["state"]

    def fail(why):
        j["state"], j["note"] = "failed", why
        msgs.append(f"⚠️ 원화 → 바이낸스 송금 실패\n{why}")

    if s == "deposit":
        j["state"], j["t_req"] = "deposit_sent", now
        return j, msgs, "save"
    if s == "deposit_sent":
        if not go and not j.get("t_sent"):
            j["t_sent"] = now
            return j, msgs, "go"
        if not go:
            # 보내다 끊겼던 것: 다시 보내지 않고 업비트 최근 원화 입금에서 찾음
            d = up.deposit(currency="KRW")
            if d and D(d["amount"]) == D(j["krw"]) and ts_of(d.get("created_at")) >= j["t_req"] - 60:
                j["deposit_uuid"], j["state"] = d["uuid"], "depositing"
            else:
                fail("업비트 원화 입금 요청이 전해졌는지 확인하지 못했습니다. 업비트 앱에서 입금 내역을 확인해 주세요.")
            return j, msgs, None
        try:
            d = up.deposit_krw(int(j["krw"]), j["two_factor"])
        except UpbitError as e:
            if e.name == "two_factor_auth_required":
                fail("업비트 원화 입금에 2채널 인증(카카오톡·네이버·하나인증서)이 필요합니다. 업비트 앱에서 2채널 인증을 등록해 주세요.")
            else:
                fail(f"업비트가 원화 입금 요청을 거절했습니다: {e.message}")
            return j, msgs, None
        j["deposit_uuid"], j["state"] = d["uuid"], "depositing"
        msgs.append(f"🏦 업비트 원화 입금 요청 {fmt_krw(j['krw'])}\n폰에 온 {dict(kakao='카카오톡', naver='네이버', hana='하나인증서').get(j['two_factor'], '')} 인증을 승인해 주세요.")
        return j, msgs, None
    if s == "depositing":
        d = up.deposit(uid=j["deposit_uuid"])
        st = d.get("state")
        if st == "ACCEPTED":
            j["state"] = "buy"
            msgs.append(f"✅ 업비트에 원화 {fmt_krw(d['amount'])} 입금됨 · USDT 로 바꿉니다")
        elif st in ("CANCELLED", "REJECTED", "REFUNDED", "REFUNDING"):
            fail(f"업비트 원화 입금이 취소·거절됐습니다 ({st}).")
        elif now - j["t_req"] > DEPOSIT_WAIT:
            fail("30분 동안 원화 입금 승인이 없어 기다리기를 멈췄습니다. 나중에 입금되면 '업비트 원화로 보내기'로 이어서 보낼 수 있습니다.")
        return j, msgs, None
    if s == "buy":
        krw_free = up.free("KRW")
        spend = min(D(j["krw"]), (krw_free / (1 + FEE_RATE)).quantize(D(1), ROUND_DOWN))
        if spend < MIN_KRW:
            fail(f"업비트 원화가 {fmt_krw(krw_free)} 뿐이라 USDT 를 살 수 없습니다 (최소 {MIN_KRW:,}원).")
            return j, msgs, None
        j["spend"], j["state"], j["ident"] = str(spend), "buy_sent", f"crs-{j['id']}"
        return j, msgs, "save"
    if s == "buy_sent":
        if not go and not j.get("t_buy"):
            j["t_buy"] = now
            return j, msgs, "go"
        if go:
            try:
                o = up.buy(int(D(j["spend"])), j["ident"])
                j["order_uuid"], j["state"] = o["uuid"], "buying"
            except UpbitError as e:
                fail(f"업비트에서 USDT 를 사지 못했습니다: {e.message}")
            return j, msgs, None
        try:   # 보내다 끊김: identifier 로 찾기
            o = up.order(ident=j["ident"])
            j["order_uuid"], j["state"] = o["uuid"], "buying"
        except UpbitError as e:
            if e.status == 404:
                fail("USDT 주문이 들어갔는지 확인하지 못했습니다. 업비트 앱에서 주문 내역을 확인해 주세요.")
            else:
                raise
        return j, msgs, None
    if s == "buying":
        o = up.order(uid=j["order_uuid"])
        if o["state"] in ("done", "cancel"):
            got = D(o.get("executed_volume") or 0)
            if got <= 0:
                fail("USDT 주문이 체결되지 않았습니다.")
            else:
                funds = sum((D(t["funds"]) for t in o.get("trades") or []), D(0))
                j["usdt"], j["state"] = str(got), "withdraw"
                msgs.append(f"💱 USDT {fmt_usdt(got)} 삼" + (f" (1 USDT ≈ {funds / got:,.0f}원)" if funds else "") + " · 바이낸스로 보냅니다")
        return j, msgs, None
    if s == "withdraw":
        c = up.chance()
        cur, lim, acct = c.get("currency") or {}, c.get("withdraw_limit") or {}, c.get("account") or {}
        fee = D(str(cur.get("withdraw_fee") or 0))
        fixed = int(lim.get("fixed") or 2)
        q = D(1).scaleb(-fixed)
        free = D(str(acct.get("balance") or 0))
        amount = (min(D(j["usdt"]), free - fee)).quantize(q, ROUND_DOWN)
        blocked = "withdraw" not in (cur.get("wallet_support") or ["withdraw"]) or lim.get("can_withdraw") is False
        if blocked:
            j.setdefault("t_wait", now)
            delayed = D(str(lim.get("withdraw_delayed_fiat") or 0))
            if not j.get("told_wait"):
                j["told_wait"] = True
                msgs.append("⏳ 업비트가 지금은 USDT 출금을 막고 있습니다" + (f" (출금 지연 {fmt_krw(delayed)})" if delayed > 0 else "")
                            + ". 풀리면 자동으로 바이낸스로 보냅니다.")
            if now - j["t_wait"] > WITHDRAW_WAIT:
                fail("4일 동안 업비트 출금이 풀리지 않아 멈췄습니다. USDT 는 업비트에 그대로 있습니다.")
            j["next_try"] = now + 15 * 60
            return j, msgs, None
        if amount < D(str(lim.get("minimum") or 0)) or amount <= 0:
            fail(f"보낼 USDT({fmt_usdt(amount)})가 업비트 최소 출금 수량보다 적습니다. USDT 는 업비트에 그대로 있습니다.")
            return j, msgs, None
        address, tag = binance_address(bn)
        if not registered(up, address):
            fail("업비트 'Open API 출금 허용 주소'에 내 바이낸스 USDT(트론) 입금 주소가 없습니다. 설정 → 업비트 연동에서 주소를 확인해 등록해 주세요. USDT 는 업비트에 그대로 있습니다.")
            return j, msgs, None
        j.update(state="withdraw_sent", amount=str(amount), fee=str(fee), address=address, tag=tag, t_wreq=now)
        return j, msgs, "save"
    if s == "withdraw_sent":
        if not go and not j.get("t_wsent"):
            j["t_wsent"] = now
            return j, msgs, "go"
        if go:
            try:
                w = up.withdraw(j["amount"], j["address"], j.get("tag"))
                j["withdraw_uuid"], j["state"] = w["uuid"], "withdrawing"
            except UpbitError as e:
                if e.name == "open_api_withdraw_locked":
                    fail("업비트 'Open API 출금 안심차단'이 켜져 있습니다. 업비트 앱 더보기 → 인증/보안 → Open API 관리에서 꺼 주세요. USDT 는 업비트에 그대로 있습니다.")
                elif e.name == "withdrawal_destination_restricted":
                    fail("업비트가 지금 바이낸스로의 출금을 막고 있습니다. USDT 는 업비트에 그대로 있습니다.")
                elif "delay" in e.name or "limit" in e.name or "insufficient" in e.name:
                    j.update(state="withdraw", t_wsent=None)   # 출금 지연 등: 기다렸다가 다시
                    j.setdefault("t_wait", now)
                    j["next_try"] = now + 15 * 60
                else:
                    fail(f"업비트 출금이 거절됐습니다: {e.message}. USDT 는 업비트에 그대로 있습니다.")
            return j, msgs, None
        w = up.withdrawal(currency="USDT")   # 보내다 끊김: 최근 출금에서 찾기
        if w and D(w["amount"]) == D(j["amount"]) and ts_of(w.get("created_at")) >= j["t_wreq"] - 60:
            j["withdraw_uuid"], j["state"] = w["uuid"], "withdrawing"
        else:
            fail("업비트 출금 요청이 전해졌는지 확인하지 못했습니다. 업비트 앱에서 출금 내역을 확인해 주세요.")
        return j, msgs, None
    if s == "withdrawing":
        w = up.withdrawal(uid=j["withdraw_uuid"])
        st = w.get("state")
        if st == "DONE" and w.get("txid"):
            j["txid"], j["state"] = w["txid"], "arriving"
            msgs.append(f"📤 업비트에서 {fmt_usdt(j['amount'])} 보냄 · 바이낸스 도착을 기다립니다")
        elif st in ("FAILED", "CANCELLED", "REJECTED"):
            fail(f"업비트 출금이 {st} 됐습니다. 업비트 앱에서 확인해 주세요.")
        return j, msgs, None
    if s == "arriving":
        got = binance_arrived(bn, j["txid"], (j["t_wreq"] - 3600) * 1000)
        if got is not None:
            j["state"], j["arrived"], j["t_done"] = "done", str(got), now
            spent = j.get('spend') or j['krw']
            rate = f" (1 USDT ≈ {float(spent) / float(got):,.0f}원)" if float(got or 0) > 0 else ""
            msgs.append(f"🎉 바이낸스에 {fmt_usdt(got)} 도착\n원화 {fmt_krw(spent)} → {fmt_usdt(got)}{rate}. 매매 추가·금액 추가에 바로 쓸 수 있습니다.")
        elif now - j["t_wreq"] > 86400:
            fail(f"업비트에서 보낸 지 하루가 지나도 바이낸스 입금이 확인되지 않습니다 (txid {j['txid']}). 바이낸스 앱 입금 내역을 확인해 주세요.")
        return j, msgs, None
    return j, msgs, None
