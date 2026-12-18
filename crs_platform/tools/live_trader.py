"""바이낸스 실전 자동매매 — 웹페이지 "CRS 하이브리드 백테스트(롱숏)" 탭과 같은 규칙

구성: 전략(프리셋) 하나당 바이낸스 서브 계정 하나. 계정 안에서 BTC·ETH 등 코인마다 따로 굴린다(슬롯).
  · 상승 신호 → 현물 시장가 매수 (슬롯의 USDT 전부)
  · 하락 신호 → 슬롯의 USDT를 USDⓈ-M 선물 지갑으로 옮겨 1배 격리(ISOLATED) 숏 (= 웹페이지의 인버스)
  · 청산 신호 → 현물 매도 / 숏 청산 후 USDT를 현물 지갑으로 되돌림
  · 판단은 4시간봉이 마감된 직후, 마감된 봉 기준 (tools/paper_trader.py 의 지표·전략 계산을 그대로 씀)

설정: live/config.json (python tools/live_trader.py init 으로 틀을 만든 뒤 API 키·금액을 채움)
     API 키는 '거래(현물·선물)'만 켜고 '출금'은 끄고, IP 제한을 걸어 주세요. 이 폴더는 웹 서버가 내주지 않습니다.
안전: config 의 "dry_run": true 이면 주문·이체를 보내지 않고 무엇을 할지만 알림 (처음엔 이것으로 확인)
     live/STOP 파일이 있으면 새 주문을 내지 않음 (pause --all 과 같음)

명령:
  python tools/live_trader.py init                     설정 파일 틀 만들기
  python tools/live_trader.py check [--fix]            키 권한·잔고·선물 설정 확인 (--fix: 단방향·격리·1배로 맞춤)
  python tools/live_trader.py start [--join]           시작 (기본: 다음 신호부터 따라감, --join: 지금 전략 상태로 바로 진입)
  python tools/live_trader.py run                      계속 실행 (4시간봉 마감마다) · run_live.bat 더블클릭과 같음
  python tools/live_trader.py once                     한 번 확인
  python tools/live_trader.py status                   현재 상황 (텔레그램)
  python tools/live_trader.py pause|resume  --acct 이름 [--coin BTC] | --all
  python tools/live_trader.py flatten --acct 이름|--all --yes   포지션을 모두 정리하고 그 슬롯을 멈춤
  python tools/live_trader.py addslot --acct 이름 --coin BTC --preset S2 --dir tp --amount 50   실행 중에 매매 하나 더하기
  python tools/live_trader.py topup --acct 이름 --amount 20          그 매매에 운용 금액 더하기
  python tools/live_trader.py slot --acct 이름 --do stop-now|stop-after|cancel-exit|hold|unhold

매매 여러 개: 앱 가입자는 API 키 하나로 매매(코인+전략) 여러 개를 돌린다. 매매마다 config 의 계정 하나, 장부도 따로.
  같은 키를 쓰는 매매끼리는 현물 잔고와 선물 포지션을 거래소에서 함께 쓰므로 장부 합으로 대조하고,
  같은 코인 선물 숏은 매매마다 수량·증거금·손익(inc)을 따로 적는다 (settle·claim 참고).
"""
import argparse
import hashlib
from contextlib import contextmanager
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, ROUND_DOWN
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paper_trader as pt  # noqa: E402  (지표·전략·시세·텔레그램을 그대로 씀)

LIVE = Path(os.environ["LIVE_HOME"]) if os.environ.get("LIVE_HOME") else pt.ROOT / "live"
CONF = LIVE / "config.json"
STATE = LIVE / "state.json"
LOG = LIVE / "log.txt"
STOP_FILE = LIVE / "STOP"
EXIT_FILE = LIVE / "EXIT_AFTER"   # 앱 '다음 매도 후 종료': 다음 매도 신호 때 팔기만 하고 새로 사지 않음
EXITED_FILE = LIVE / "EXITED"     # 모두 정리됨 → 서버(crs_api)가 서비스를 끄고 장부를 보관
PID_FILE = LIVE / "runner.pid"
LOCK_FILE = LIVE / ".lock"   # 4시간 확인과 앱의 추가·종료 명령이 동시에 장부를 고치지 않게
BAR = pt.BAR
HOSTS = {"main": {"spot": "https://api.binance.com", "fut": "https://fapi.binance.com"},
         "testnet": {"spot": "https://testnet.binance.vision", "fut": "https://testnet.binancefuture.com"},
         "demo": {"spot": "https://demo-api.binance.com", "fut": "https://demo-fapi.binance.com"}}   # 데모 트레이딩 (키 하나로 현물·선물)
SAFETY = Decimal("0.99")   # 선물 숏 수량: 증거금의 99% 만큼 (나머지는 진입 후 격리 증거금에 더함)


def log(msg):
    LIVE.mkdir(parents=True, exist_ok=True)
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def D(x):
    return Decimal(str(x))


def floor_to(x, step):
    """x 를 step 단위로 내림 (Decimal)"""
    x, step = D(x), D(step)
    return (x / step).to_integral_value(rounding=ROUND_DOWN) * step


def fnum(x):
    """주문용 숫자 문자열 (지수 표기·끝의 0 없음)"""
    s = format(D(x).normalize(), "f")
    return s


# ───────── 바이낸스 API ─────────
class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body}")
        self.status = status
        try:
            j = json.loads(body)
        except Exception:
            j = {}
        self.code, self.msg = j.get("code"), j.get("msg", body)


class Binance:
    def __init__(self, key, secret, env="main", fut_key=None, fut_secret=None, dry=False):
        self.keys = {"spot": (key, secret), "fut": (fut_key or key, fut_secret or secret)}
        self.env, self.h, self.dry = env, HOSTS[env], dry
        self.off = {"spot": 0, "fut": 0}

    # 실제 HTTP (시험 때는 이 함수만 가짜로 바꾼다)
    def http(self, method, url, data, headers):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, e.read().decode(errors="replace"))

    def req(self, base, method, path, params=None, signed=False):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        key, secret = self.keys[base]
        if signed:
            params["timestamp"] = int(time.time() * 1000 + self.off[base])
            params["recvWindow"] = 10000
        q = urllib.parse.urlencode(params)
        if signed:
            q += "&signature=" + hmac.new(secret.encode(), q.encode(), hashlib.sha256).hexdigest()
        url, data = self.h[base] + path, None
        if method in ("GET", "DELETE"):
            url += ("?" + q) if q else ""
        else:
            data = q.encode()
        headers = {"X-MBX-APIKEY": key, "Content-Type": "application/x-www-form-urlencoded"}
        tries = 4 if method == "GET" else 1   # 주문·이체는 자동 재시도 안 함 (두 번 나가지 않게)
        for a in range(tries):
            try:
                return self.http(method, url, data, headers)
            except ApiError as e:
                if method != "GET" or e.status < 500 and e.status != 429:
                    raise
                last = e
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if method != "GET":
                    raise
                last = e
            time.sleep(1 + 2 * a)
        raise last

    def write(self, base, path, params, what):
        """주문·이체·설정 변경 (dry_run 이면 보내지 않고 None)"""
        if self.dry:
            log(f"[dry_run] 보내지 않음: {what} {base}{path} {params}")
            return None
        return self.req(base, "POST", path, params, signed=True)

    def sync_time(self):
        for base, path in (("spot", "/api/v3/time"), ("fut", "/fapi/v1/time")):
            t0 = time.time() * 1000
            r = self.req(base, "GET", path)
            self.off[base] = r["serverTime"] - (t0 + time.time() * 1000) / 2

    # 현물
    def spot_balances(self):
        r = self.req("spot", "GET", "/api/v3/account", {"omitZeroBalances": "true"}, signed=True)
        return {b["asset"]: D(b["free"]) for b in r["balances"]}

    def spot_filters(self, symbol):
        info = self.req("spot", "GET", "/api/v3/exchangeInfo", {"symbol": symbol})["symbols"][0]
        f = {x["filterType"]: x for x in info["filters"]}
        mn = f.get("NOTIONAL", f.get("MIN_NOTIONAL", {})).get("minNotional", "5")
        return {"step": D(f["LOT_SIZE"]["stepSize"]), "min_qty": D(f["LOT_SIZE"]["minQty"]), "min_notional": D(mn)}

    def spot_price(self, symbol):
        return D(self.req("spot", "GET", "/api/v3/ticker/price", {"symbol": symbol})["price"])

    def spot_order_query(self, symbol, cid):
        try:
            return self.req("spot", "GET", "/api/v3/order", {"symbol": symbol, "origClientOrderId": cid}, signed=True)
        except ApiError as e:
            if e.code == -2013:   # 주문 없음
                return None
            raise

    def spot_commission(self, symbol, order_id):
        tr = self.req("spot", "GET", "/api/v3/myTrades", {"symbol": symbol, "orderId": order_id}, signed=True)
        out = {}
        for t in tr:
            out[t["commissionAsset"]] = out.get(t["commissionAsset"], D(0)) + D(t["commission"])
        return out

    def api_restrictions(self):
        return self.req("spot", "GET", "/sapi/v1/account/apiRestrictions", {}, signed=True)

    def transfer(self, kind, amount, what):
        """kind: MAIN_UMFUTURE (현물→선물) / UMFUTURE_MAIN (선물→현물). 테스트넷은 지갑이 따로라 이체가 없음."""
        if self.env in ("testnet", "demo"):
            log(f"[{self.env}] 이체 생략: {kind} {amount} USDT ({what})")
            return {"tranId": self.env}
        return self.write("spot", "/sapi/v1/asset/transfer", {"type": kind, "asset": "USDT", "amount": fnum(amount)}, what)

    # 선물
    def fut_filters(self, symbol):
        info = next(s for s in self.req("fut", "GET", "/fapi/v1/exchangeInfo")["symbols"] if s["symbol"] == symbol)
        f = {x["filterType"]: x for x in info["filters"]}
        step = max(D(f["LOT_SIZE"]["stepSize"]), D(f.get("MARKET_LOT_SIZE", f["LOT_SIZE"])["stepSize"]))
        return {"step": step, "min_qty": D(f["LOT_SIZE"]["minQty"]), "min_notional": D(f.get("MIN_NOTIONAL", {}).get("notional", "5"))}

    def fut_price(self, symbol):
        return D(self.req("fut", "GET", "/fapi/v1/ticker/price", {"symbol": symbol})["price"])

    def fut_available(self):
        for b in self.req("fut", "GET", "/fapi/v2/balance", {}, signed=True):
            if b["asset"] == "USDT":
                return D(b["availableBalance"])
        return D(0)

    def fut_position(self, symbol):
        for p in self.req("fut", "GET", "/fapi/v2/positionRisk", {"symbol": symbol}, signed=True):
            if p["symbol"] == symbol and p.get("positionSide", "BOTH") == "BOTH":
                return p
        return {"positionAmt": "0", "entryPrice": "0", "unRealizedProfit": "0", "isolatedMargin": "0", "liquidationPrice": "0"}

    def fut_income_rows(self, symbol, start_ms):
        """start_ms 이후 그 코인의 실현손익·펀딩비·수수료 등 기록 (USDT)"""
        out, start = [], int(start_ms)
        for _ in range(20):
            rows = self.req("fut", "GET", "/fapi/v1/income", {"symbol": symbol, "startTime": start, "limit": 1000}, signed=True)
            out += [r for r in rows if r.get("asset", "USDT") == "USDT"]
            if len(rows) < 1000:
                break
            start = int(rows[-1]["time"]) + 1
        return out

    def fut_income_by_type(self, symbol, start_ms):
        by = {}
        for r in self.fut_income_rows(symbol, start_ms):
            by[r["incomeType"]] = by.get(r["incomeType"], D(0)) + D(r["income"])
        return by

    def fut_income(self, symbol, start_ms):
        return sum(self.fut_income_by_type(symbol, start_ms).values(), D(0))

    def fut_order_query(self, symbol, cid):
        try:
            return self.req("fut", "GET", "/fapi/v1/order", {"symbol": symbol, "origClientOrderId": cid}, signed=True)
        except ApiError as e:
            if e.code == -2013:
                return None
            raise

    def fut_prepare(self, symbol):
        """격리·1배 (이미 그렇게 돼 있으면 바이낸스가 '바꿀 필요 없음' 오류를 주는데 무시).
        멀티에셋 모드면 격리를 못 쓰고(-4168), 헤지 모드면 방향 없는 주문이 거부되므로 먼저 단방향·단일 자산으로 바꿈."""
        if not self.dry:
            if self.req("fut", "GET", "/fapi/v1/positionSide/dual", {}, signed=True).get("dualSidePosition"):
                self.write("fut", "/fapi/v1/positionSide/dual", {"dualSidePosition": "false"}, "선물 단방향 모드로")
            if self.req("fut", "GET", "/fapi/v1/multiAssetsMargin", {}, signed=True).get("multiAssetsMargin"):
                self.write("fut", "/fapi/v1/multiAssetsMargin", {"multiAssetsMargin": "false"}, "선물 멀티에셋 모드 끄기")
        try:
            self.write("fut", "/fapi/v1/marginType", {"symbol": symbol, "marginType": "ISOLATED"}, "격리 마진")
        except ApiError as e:
            if e.code != -4046:
                raise
        self.write("fut", "/fapi/v1/leverage", {"symbol": symbol, "leverage": 1}, "레버리지 1배")


# ───────── 설정·상태 ─────────
TEMPLATE = {
    "_설명": [
        "env: main(실제), demo(바이낸스 데모 트레이딩 demo.binance.com, 키 하나로 현물·선물) 또는 testnet(옛 테스트넷, 현물·선물 키가 따로라 fut_api_key/fut_api_secret 도 채움)",
        "dry_run: true 면 주문·이체를 보내지 않고 할 일만 알림. 확인이 끝나면 false 로.",
        "accounts: 서브 계정마다 하나. preset = A·C·B·S2·M·MD 중 하나, coins = 코인별로 굴릴 USDT 금액.",
        "API 키는 거래(현물·선물)만 켜고 출금은 끄고, IP 제한을 걸어 주세요. 이 파일은 다른 사람에게 보내지 마세요.",
    ],
    "env": "main",
    "dry_run": True,
    "accounts": [
        {"name": "A", "preset": "A", "api_key": "", "api_secret": "", "coins": {"BTC": 100, "ETH": 100}},
        {"name": "C", "preset": "C", "api_key": "", "api_secret": "", "coins": {"BTC": 100, "ETH": 100}},
        {"name": "B", "preset": "B", "api_key": "", "api_secret": "", "coins": {"BTC": 100, "ETH": 100}},
        {"name": "S2", "preset": "S2", "api_key": "", "api_secret": "", "coins": {"BTC": 100, "ETH": 100}},
    ],
}


def load_conf():
    if not CONF.exists():
        raise SystemExit(f"{CONF} 가 없습니다. 먼저  python tools/live_trader.py init  으로 만든 뒤 API 키와 금액을 채워 주세요.")
    c = json.loads(CONF.read_text(encoding="utf-8"))
    names = set()
    for a in c["accounts"]:
        if a["name"] in names:
            raise SystemExit(f"계정 이름이 겹칩니다: {a['name']}")
        names.add(a["name"])
        if a["preset"] not in pt.PRESETS:
            raise SystemExit(f"[{a['name']}] preset 은 {', '.join(pt.PRESETS)} 중 하나여야 합니다.")
        if a.get("dir", "both") not in pt.DIRECTIONS:
            raise SystemExit(f"[{a['name']}] dir 은 {', '.join(pt.DIRECTIONS)} 중 하나여야 합니다.")
        for coin, amt in a["coins"].items():
            if coin not in pt.COINS:
                raise SystemExit(f"[{a['name']}] 코인 {coin} 은 지원하지 않습니다 ({', '.join(pt.COINS)}).")
            if float(amt) <= 0:
                raise SystemExit(f"[{a['name']}] {coin} 금액이 0 이하입니다.")
    c.setdefault("env", "main")
    if c["env"] not in HOSTS:
        raise SystemExit(f"env 는 {', '.join(HOSTS)} 중 하나여야 합니다.")
    c.setdefault("dry_run", True)
    OPT["user"] = c.get("user")   # 앱 가입자 폴더(live-u번호): 알림은 그 사람 텔레그램으로
    for a in c["accounts"]:
        GID[a["name"]] = gid_of(a)
    return c


GID = {}   # 계정 이름 → 같은 API 키를 쓰는 묶음 (같은 지갑·같은 선물 포지션)


def gid_of(acc):
    k = acc.get("api_key_enc") or acc.get("api_key") or acc["name"]
    return hashlib.sha256(str(k).encode()).hexdigest()[:10]


def save_conf(c):
    tmp = CONF.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(CONF)


@contextmanager
def locked():
    """장부를 고치는 동안 다른 실행(4시간 확인·앱 명령)은 기다림"""
    LIVE.mkdir(parents=True, exist_ok=True)
    f = open(LOCK_FILE, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    time.sleep(0.5)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_UN)
        except OSError:
            pass
        f.close()


def client(acc, conf):
    if acc.get("api_key_enc"):   # 앱으로 가입한 사람: 키를 암호화해 둠 (tools/crs_crypto.py)
        import crs_crypto
        acc = dict(acc, api_key=crs_crypto.decrypt(acc["api_key_enc"]), api_secret=crs_crypto.decrypt(acc["api_secret_enc"]))
    if not acc.get("api_key") or not acc.get("api_secret"):
        raise SystemExit(f"[{acc['name']}] api_key / api_secret 이 비어 있습니다 ({CONF}).")
    return Binance(acc["api_key"], acc["api_secret"], conf["env"], acc.get("fut_api_key"), acc.get("fut_api_secret"), dry=conf["dry_run"])


def load_state():
    if not STATE.exists():
        raise SystemExit("아직 시작하지 않았습니다.  python tools/live_trader.py start  로 시작해 주세요.")
    return json.loads(STATE.read_text(encoding="utf-8"))


def save_state(st):
    LIVE.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE)


OPT = {"user": None}
EQUITY = LIVE / "equity.jsonl"   # 4시간마다 봇 자산 기록 → 앱 '내 계좌'의 월별·연도별 수익률
INBOX = LIVE / "inbox.jsonl"   # 앱 가입자 알림함: 앱이 매매 시각마다 서버에서 가져가 폰 알림으로 띄움


def inbox_add(text):
    import html
    import re
    plain = html.unescape(re.sub(r"</?b>", "", text)).strip()
    level = "error" if any(m in plain for m in ("⛔", "⚠️")) else "info"
    item = {"t": round(time.time(), 3), "level": level, "title": plain.split("\n")[0][:80], "text": plain}
    LIVE.mkdir(parents=True, exist_ok=True)
    with INBOX.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
    lines = INBOX.read_text(encoding="utf-8").splitlines()
    if len(lines) > 1000:   # 최근 500개만 남김
        tmp = INBOX.with_suffix(".tmp")
        tmp.write_text("\n".join(lines[-500:]) + "\n", encoding="utf-8")
        tmp.replace(INBOX)


def send(text):
    u = OPT["user"]
    if not u:
        pt.send("<b>[실전]</b> " + text)
        return
    # 앱 가입자: 본인 알림함(앱 알림)으로. 오류·경고·복구는 관리자 텔레그램에도.
    inbox_add(text)
    if not any(m in text for m in ("⛔", "⚠️", "🔧")):
        return
    import crs_crypto
    tg = crs_crypto.API_HOME / "telegram.json"
    c = json.loads(tg.read_text(encoding="utf-8")) if tg.exists() else {}
    if not c.get("token") or not c.get("admin_chat"):
        return
    for a in range(3):
        try:
            if pt.tg_call(c["token"], "sendMessage", {"chat_id": c["admin_chat"], "parse_mode": "HTML", "disable_web_page_preview": "true",
                                                     "text": f"<b>[{pt.esc(u.get('name', '?'))}]</b> " + text}).get("ok"):
                return
        except Exception as e:
            log(f"관리자 텔레그램 전송 실패({a + 1}): {e}")
        time.sleep(2 + 3 * a)


def money(x):
    return f"{float(x):,.2f} USDT"


def slot_name(acc_name, coin, preset):
    if OPT["user"]:
        return f"{coin} · {pt.PRESETS[preset].split(' (')[0]}"   # 앱 가입자: 전략 이름만 (조건은 숨김)
    return f"{acc_name} · {pt.PRESETS[preset]} · {coin}"


# ───────── 전략 신호 ─────────
class Signals:
    """코인별 마감된 봉과 프리셋별 목표 포지션 (한 번 확인할 때마다 새로)"""
    def __init__(self):
        self.mk, self.pos = {}, {}

    def market(self, coin):
        if coin not in self.mk:
            closed, price = pt.market("binance", coin)
            c = [r[4] for r in closed]
            self.mk[coin] = (closed, c, pt.indicators(c, ts=[r[0] for r in closed]), price)
        return self.mk[coin]

    def target(self, coin, preset, direction="both"):
        """direction: both(롱숏, 기본) · long(롱만) · tp(롱숏+익절)"""
        closed, c, ind, price = self.market(coin)
        k = (coin, preset, direction)
        if k not in self.pos:
            self.pos[k] = pt.positions_dir(ind, preset, direction, c)
        return self.pos[k][-1], closed[-1][0], c[-1]


# ───────── 매매 동작 (슬롯 = 계정 안 코인 하나) ─────────
def cid_for(acc, coin, bar_ts, step):
    """주문 번호 (도중에 꺼져도 이 번호로 체결 여부를 찾는다). 시각(ms)을 넣어 겹치지 않게."""
    return f"lt{acc['name'][:6]}{coin}{int(time.time() * 1000)}{step}"[:36]


def enter_long(bn, acc, coin, s, bar_ts, amount=None):
    """amount: 이만큼만 삼 (금액 추가 때). 없으면 슬롯의 USDT 전부"""
    sym = coin + "USDT"
    f = bn.spot_filters(sym)
    amount = floor_to(min(D(s["usdt"]), D(amount)) if amount is not None else D(s["usdt"]), "0.01")
    if amount < f["min_notional"]:
        return f"매수 금액 {money(amount)} 이 최소 주문 금액 {money(f['min_notional'])} 보다 작아 건너뜀"
    cid = cid_for(acc, coin, bar_ts, "L")
    s["pending"] = {"step": "spot_buy", "cid": cid, "t": time.time()}
    save_state(STATE_REF[0])
    r = bn.write("spot", "/api/v3/order", {"symbol": sym, "side": "BUY", "type": "MARKET", "quoteOrderQty": fnum(amount),
                                           "newClientOrderId": cid, "newOrderRespType": "FULL"}, f"{sym} 현물 시장가 매수 {money(amount)}")
    if r is None:
        s["pending"] = None
        return f"[dry_run] 현물 시장가 매수 {money(amount)} (보내지 않음)"
    return apply_spot_fill(bn, coin, s, r, fills=r.get("fills"))


def apply_spot_fill(bn, coin, s, r, fills=None):
    sym = coin + "USDT"
    qty, quote = D(r["executedQty"]), D(r["cummulativeQuoteQty"])
    if fills is not None:
        comm = {}
        for x in fills:
            comm[x["commissionAsset"]] = comm.get(x["commissionAsset"], D(0)) + D(x["commission"])
    else:
        comm = bn.spot_commission(sym, r["orderId"])
    fee_coin, fee_usdt = comm.get(coin, D(0)), comm.get("USDT", D(0))
    other = {k: str(v) for k, v in comm.items() if k not in (coin, "USDT")}
    avg = quote / qty if qty else D(0)
    if r["side"] == "BUY":
        old = s.get("entry") if s["pos"] == 1 and s.get("entry") else None   # 이미 들고 있는데 더 삼 (금액 추가) → 평균 단가
        s["qty"] = str(D(s["qty"]) + qty - fee_coin)
        s["usdt"] = str(D(s["usdt"]) - quote - fee_usdt)
        s["pos"] = 1
        if old:
            cost, q2 = D(old["cost"]) + quote, D(old["qty"]) + qty - fee_coin
            s["entry"] = {"price": str(cost / q2 if q2 else avg), "ts": old["ts"], "cost": str(cost), "qty": str(q2)}
        else:
            s["entry"] = {"price": str(avg), "ts": time.time(), "cost": str(quote), "qty": str(qty - fee_coin)}
        msg = f"현물 매수 체결 {fnum(qty)} {coin} @ 평균 {float(avg):,.2f} (사용 {money(quote)}" + \
              (f", 수수료 {fnum(fee_coin)} {coin}" if fee_coin else "") + (f", 수수료 {other}" if other else "") + ")"
    else:
        got = quote - fee_usdt
        s["qty"] = str(D(s["qty"]) - qty)
        s["usdt"] = str(D(s["usdt"]) + got)
        s["pos"] = 0
        msg = f"현물 매도 체결 {fnum(qty)} {coin} @ 평균 {float(avg):,.2f} (받음 {money(got)}" + \
              (f", 수수료 {money(fee_usdt)}" if fee_usdt else "") + (f", 수수료 {other}" if other else "") + ")"
    s["pending"] = None
    save_state(STATE_REF[0])
    return msg


def exit_long(bn, acc, coin, s, bar_ts):
    sym = coin + "USDT"
    f = bn.spot_filters(sym)
    qty = floor_to(D(s["qty"]), f["step"])
    price = bn.spot_price(sym)
    if qty < f["min_qty"] or qty * price < f["min_notional"]:
        s["pos"] = 0
        save_state(STATE_REF[0])
        return f"팔 수량 {fnum(qty)} {coin} 이 최소 주문 단위보다 작아 그대로 둠"
    cid = cid_for(acc, coin, bar_ts, "X")
    s["pending"] = {"step": "spot_sell", "cid": cid, "t": time.time()}
    save_state(STATE_REF[0])
    r = bn.write("spot", "/api/v3/order", {"symbol": sym, "side": "SELL", "type": "MARKET", "quantity": fnum(qty),
                                           "newClientOrderId": cid, "newOrderRespType": "FULL"}, f"{sym} 현물 시장가 매도 {fnum(qty)}")
    if r is None:
        s["pending"] = None
        return f"[dry_run] 현물 시장가 매도 {fnum(qty)} {coin} (보내지 않음)"
    return apply_spot_fill(bn, coin, s, r, fills=r.get("fills"))


def enter_short(bn, acc, coin, s, bar_ts):
    sym = coin + "USDT"
    f = bn.fut_filters(sym)
    amount = floor_to(D(s["usdt"]), "0.01")
    price = bn.fut_price(sym)
    qty = floor_to(amount * SAFETY / price, f["step"])
    if qty < f["min_qty"] or qty * price < f["min_notional"]:
        return f"숏 금액 {money(amount)} 이 선물 최소 주문보다 작아 건너뜀"
    if bn.dry:
        return f"[dry_run] 현물→선물 {money(amount)} 이체, {sym} 격리·1배, 시장가 숏 {fnum(qty)} {coin} (보내지 않음)"
    settle(bn, STATE_REF[0], acc, coin)   # 이 코인 숏을 같이 쓰는 다른 매매 몫을 먼저 정리
    t0 = int(time.time() * 1000) - 1000
    # 1) 현물 → 선물 이체 (이체 전 잔고를 남겨 두면 도중에 꺼져도 이체 여부를 알 수 있음)
    s["pending"] = {"step": "xfer_in", "amount": str(amount), "t0": t0, "fut_before": str(bn.fut_available())}
    save_state(STATE_REF[0])
    bn.transfer("MAIN_UMFUTURE", amount, f"{sym} 숏 증거금")
    s["usdt"] = str(D(s["usdt"]) - amount)
    s["fut"] = {"margin_in": str(amount), "t0": t0, "qty": "0", "inc": "0"}
    s["pending"] = {"step": "short_open", "cid": cid_for(acc, coin, bar_ts, "S"), "t0": t0}
    save_state(STATE_REF[0])
    # 2) 격리·1배 → 3) 시장가 숏
    bn.fut_prepare(sym)
    r = bn.write("fut", "/fapi/v1/order", {"symbol": sym, "side": "SELL", "type": "MARKET", "quantity": fnum(qty),
                                          "newClientOrderId": s["pending"]["cid"], "newOrderRespType": "RESULT"}, f"{sym} 선물 시장가 숏 {fnum(qty)}")
    return apply_short_open(bn, coin, s, r, acc)


def fut_fill_price(bn, sym, r):
    """선물 주문의 평균 체결가. 바이낸스가 응답에 avgPrice 를 0 으로 주는 때가 있어
    (체결 직후) cumQuote/수량 → 주문 다시 조회 → 포지션 진입가 순으로 채움."""
    avg, qty = D(r.get("avgPrice") or 0), D(r.get("executedQty") or 0)
    if avg <= 0 and qty > 0 and D(r.get("cumQuote") or 0) > 0:
        avg = D(r["cumQuote"]) / qty
    if avg <= 0 and r.get("clientOrderId"):
        for _ in range(3):
            try:
                o = bn.fut_order_query(sym, r["clientOrderId"]) or {}
                avg = D(o.get("avgPrice") or 0)
                if avg <= 0 and D(o.get("executedQty") or 0) > 0 and D(o.get("cumQuote") or 0) > 0:
                    avg = D(o["cumQuote"]) / D(o["executedQty"])
            except Exception as e:
                log(f"{sym} 체결가 조회 실패: {e}")
            if avg > 0:
                break
            time.sleep(0.5)
    return avg


def apply_short_open(bn, coin, s, r, acc):
    sym = coin + "USDT"
    qty, avg = D(r["executedQty"]), fut_fill_price(bn, coin + "USDT", r)
    if avg <= 0:   # 그래도 모르면 거래소 포지션 진입가 (같은 코인 숏이 하나뿐이면 정확)
        try:
            avg = D(bn.fut_position(sym).get("entryPrice") or 0)
        except Exception as e:
            log(f"{sym} 진입가 조회 실패: {e}")
    s["fut"]["qty"] = str(qty)
    s["fut"].setdefault("inc", "0")
    s["pos"] = -1
    s["entry"] = {"price": str(avg), "ts": time.time(), "base": s["fut"]["margin_in"], "qty": str(qty)}
    s["pending"] = None
    save_state(STATE_REF[0])
    claim(bn, STATE_REF[0], acc, coin, s)   # 이 주문의 수수료는 이 매매 몫
    # 4) 남은 증거금도 격리 증거금에 넣는다 (청산가를 진입가의 약 2배로, 백테스트와 같게).
    #    같은 코인 숏을 여러 매매가 함께 쓰면 격리 증거금도 하나라 모두의 증거금 합 기준.
    extra = ""
    try:
        time.sleep(0.5)
        p = bn.fut_position(sym)
        mine = sum((D(x["fut"]["margin_in"]) for x in shorts_of(STATE_REF[0], acc, coin)), D(0))
        wallet = D(p.get("isolatedWallet") or p["isolatedMargin"])   # isolatedMargin 은 미실현 손익을 포함
        left = floor_to((mine - wallet) * D("0.995"), "0.01")
        avail = bn.fut_available()
        add = min(left, floor_to(avail, "0.01"))
        if add >= D("1"):
            bn.write("fut", "/fapi/v1/positionMargin", {"symbol": sym, "amount": fnum(add), "type": 1}, f"{sym} 격리 증거금 추가")
            p = bn.fut_position(sym)
        extra = f" · 강제 청산가 {float(D(p['liquidationPrice'])):,.2f}"
    except Exception as e:
        log(f"격리 증거금 추가 실패 (숏은 열림): {e}")
    return f"선물 숏 체결 {fnum(qty)} {coin} @ 평균 {float(avg):,.2f} (증거금 {money(s['fut']['margin_in'])}, 격리·1배){extra}"


def exit_short(bn, acc, coin, s, bar_ts, liquidated=False):
    sym = coin + "USDT"
    if bn.dry:
        return f"[dry_run] {sym} 선물 숏 청산(시장가 매수, reduceOnly) 후 선물→현물 이체 (보내지 않음)"
    st = STATE_REF[0]
    settle(bn, st, acc, coin)   # 지금까지의 펀딩비 등을 먼저 나눠 적음
    others = [x for x in shorts_of(st, acc, coin) if x is not s]
    amt = D(bn.fut_position(sym)["positionAmt"])
    before = bn.fut_available()
    msg = ""
    if amt < 0:
        qty = -amt if not others else min(-amt, D(s["fut"]["qty"]))   # 같은 코인 숏이 더 있으면 내 몫만
        cid = cid_for(acc, coin, bar_ts, "C")
        s["pending"] = {"step": "short_close", "cid": cid, "before": str(before), "last": not others,
                        "others": str(sum((D(x["fut"]["qty"]) for x in others), D(0)))}
        save_state(st)
        r = bn.write("fut", "/fapi/v1/order", {"symbol": sym, "side": "BUY", "type": "MARKET", "quantity": fnum(qty),
                                              "reduceOnly": "true", "newClientOrderId": cid, "newOrderRespType": "RESULT"},
                     f"{sym} 선물 숏 청산 {fnum(qty)}")
        done, px = D(r["executedQty"]), fut_fill_price(bn, sym, r)
        msg = f"선물 숏 청산 {fnum(done)} {coin} @ 평균 {float(px):,.2f}"
        rows = claim(bn, st, acc, coin, s, need_pnl=True)   # 이 청산의 손익·수수료는 이 매매 몫
        if others and s.get("entry") and px > 0:
            # 거래소는 합친 숏의 '평균' 진입가로 손익을 매김. 이 매매는 자기 진입가로 계산한 손익을 갖고,
            # 그 차이는 남은 숏들의 몫(나중에 그들이 닫을 때 거래소가 반대로 매김)이므로 수량 비율로 옮겨 적음.
            own = done * (D(s["entry"]["price"]) - px)
            ex = sum((D(x["income"]) for x in rows if x["incomeType"] == "REALIZED_PNL"), D(0))
            adj = own - ex
            if adj:
                add_inc(s, [{"incomeType": "REALIZED_PNL", "income": str(adj)}])
                tot = sum((D(x["fut"]["qty"]) for x in others), D(0))
                for x in others:
                    add_inc(x, [{"incomeType": "REALIZED_PNL", "income": str(-adj)}], D(x["fut"]["qty"]) / tot if tot > 0 else D(1) / len(others))
                save_state(st)
        return msg + " · " + return_margin(bn, acc, coin, s, before=before, last=not others)
    if liquidated:
        msg = "⚠️ 선물 숏이 강제 청산돼 있었습니다"
    return msg + " · " + return_margin(bn, acc, coin, s)


def return_margin(bn, acc, coin, s, before=None, last=True):
    """숏을 닫은 뒤: 이 매매 몫(증거금 + 장부에 적은 손익·펀딩비·수수료 inc)을 현물로 되돌림.
    before: 청산 직전 선물 지갑 가용 잔고. 같은 코인 숏이 남아 있으면(last=False) 거래소가 풀어 준 증거금이
    내 몫과 다를 수 있어, 모자라면 남은 숏의 격리 증거금에서 빼 오고 남으면 다시 넣어 둔다."""
    sym = coin + "USDT"
    if "inc" not in s["fut"]:   # 예전 장부
        s["fut"]["inc"] = "0"
        add_inc(s, bn.fut_income_rows(sym, s["fut"]["t0"]))
    inc = D(s["fut"]["inc"])
    mine = max(D(0), D(s["fut"]["margin_in"]) + inc)
    avail = bn.fut_available()
    back = mine
    if before is not None:
        released = avail - D(before)
        if last:
            back = max(mine, released)   # 마지막 숏: 풀린 돈은 모두 (나눠 적은 끝수 차이도 여기서 정리)
        else:
            # 다른 매매의 남은 돈(가용 잔고)은 건드리지 않고, 이번에 풀린 돈과 내 몫의 차이만 격리 증거금과 주고받음
            try:
                diff = floor_to(mine - released, "0.01")
                if diff >= D("0.01"):    # 덜 풀림 → 남은 숏의 격리 증거금에서 내 몫만큼 빼 옴
                    bn.write("fut", "/fapi/v1/positionMargin", {"symbol": sym, "amount": fnum(diff), "type": 2}, f"{sym} 내 몫 증거금 빼기")
                elif diff <= D("-0.01"):  # 더 풀림 → 남은 숏 몫이므로 다시 격리 증거금으로
                    bn.write("fut", "/fapi/v1/positionMargin", {"symbol": sym, "amount": fnum(-diff), "type": 1}, f"{sym} 남은 숏 증거금 되돌림")
                avail = bn.fut_available()
            except Exception as e:
                log(f"{sym} 증거금 나누기 실패 (가능한 만큼만 회수): {e}")
    back = floor_to(max(D(0), min(back, avail)), "0.01")
    s["pending"] = {"step": "xfer_out", "amount": str(back)}
    save_state(STATE_REF[0])
    if back > 0:
        bn.transfer("UMFUTURE_MAIN", back, f"{sym} 숏 정리 후 증거금 회수")
    by = {k: D(v) for k, v in (s["fut"].get("inc_by") or {}).items()}
    pnl, fund, fee = by.get("pnl", D(0)), by.get("funding", D(0)), by.get("fee", D(0))
    s["usdt"] = str(D(s["usdt"]) + back)
    s["last_short"] = {"margin_in": s["fut"]["margin_in"], "back": str(back), "pnl": str(pnl), "funding": str(fund), "fee": str(fee)}
    s["fut"] = None
    s["pos"] = 0
    s["pending"] = None
    save_state(STATE_REF[0])
    return (f"현물로 {money(back)} 회수 (실현손익 {float(pnl):+,.2f}, 펀딩비 {float(fund):+,.2f}, 수수료 {float(fee):+,.2f} USDT)")


# ───────── 같은 코인 선물 숏을 여러 매매가 함께 쓸 때 ─────────
# 거래소는 한 계정의 같은 코인 숏을 하나로 합쳐 보여 준다. 매매마다 수량(fut.qty)·증거금(margin_in)과
# 그 몫의 손익·펀딩비·수수료(fut.inc)를 따로 적는다. 손익 기록은 커서(fcur)부터 읽어서
#   · 우리 주문 바로 뒤의 기록 → 그 주문을 낸 매매 몫 (claim)
#   · 그 사이에 생긴 기록(펀딩비·강제 청산) → 그때 숏 수량 비율대로 나눔 (settle)
def shorts_of(st, acc, coin):
    """acc 와 같은 API 키를 쓰는 매매들 중 이 코인 숏을 들고 있는 슬롯"""
    g = GID.get(acc["name"])
    return [s for name, A in st["accounts"].items() if GID.get(name) == g
            for c, s in A["slots"].items() if c == coin and s.get("pos") == -1 and s.get("fut")]


def _fkey(acc, coin):
    return f"{GID.get(acc['name'])}:{coin}"


def settle(bn, st, acc, coin):
    if bn.dry:
        return
    sym, key = coin + "USDT", _fkey(acc, coin)
    fc = st.setdefault("fcur", {})
    sh = shorts_of(st, acc, coin)
    if not sh:
        fc[key] = int(time.time() * 1000)
        save_state(st)
        return
    cur = fc.get(key)
    for x in sh:
        if "inc" not in x["fut"]:   # 예전 장부(혼자 숏): 시작부터 지금까지 기록이 모두 이 매매 몫
            x["fut"]["inc"] = "0"
            if len(sh) == 1:
                add_inc(x, bn.fut_income_rows(sym, x["fut"]["t0"]))
            cur = int(time.time() * 1000)
    if cur is None:
        cur = min(int(x["fut"]["t0"]) for x in sh)
    rows = bn.fut_income_rows(sym, cur)
    if rows:
        tot = sum((D(x["fut"]["qty"]) for x in sh), D(0))
        for x in sh:
            add_inc(x, rows, D(x["fut"]["qty"]) / tot if tot > 0 else D(1) / len(sh))
        cur = max(int(r["time"]) for r in rows) + 1
    fc[key] = cur
    save_state(st)


def add_inc(s, rows, share=D(1)):
    """손익 기록을 이 매매 장부에: 합(inc)과 종류별(실현손익·펀딩비·수수료, 알림 문구용)"""
    f = s["fut"]
    by = f.setdefault("inc_by", {})
    for r in rows:
        k = {"FUNDING_FEE": "funding", "COMMISSION": "fee"}.get(r["incomeType"], "pnl")
        v = D(r["income"]) * share
        by[k] = str(D(by.get(k, "0")) + v)
        f["inc"] = str(D(f.get("inc", "0")) + v)


def claim(bn, st, acc, coin, s, need_pnl=False):
    """우리 주문 바로 뒤: 커서 이후 기록(이 주문의 수수료·실현손익)을 이 매매 몫으로"""
    if bn.dry:
        return []
    sym, key = coin + "USDT", _fkey(acc, coin)
    fc = st.setdefault("fcur", {})
    cur = fc.get(key) or int(time.time() * 1000) - 60000
    rows = []
    for _ in range(5):
        time.sleep(1.0)   # 손익 기록이 붙을 때까지 잠깐
        rows = bn.fut_income_rows(sym, cur)
        if not need_pnl or any(r["incomeType"] == "REALIZED_PNL" for r in rows):
            break
    if rows:
        add_inc(s, rows)
        fc[key] = max(int(r["time"]) for r in rows) + 1
    save_state(st)
    return rows


def recover(bn, acc, coin, s):
    """지난번에 주문·이체 도중 꺼졌으면 거래소 기록으로 상태를 맞춘다. 맞출 수 없으면 슬롯을 멈춘다."""
    p = s.get("pending")
    if not p:
        return None
    sym = coin + "USDT"
    step = p["step"]
    if step in ("spot_buy", "spot_sell"):
        o = bn.spot_order_query(sym, p["cid"])
        if o is None:
            s["pending"] = None
            save_state(STATE_REF[0])
            return "지난번 현물 주문은 나가지 않았습니다 (다시 판단)"
        if o["status"] in ("NEW", "PARTIALLY_FILLED"):
            s["paused"] = f"현물 주문 {p['cid']} 이 아직 {o['status']} 상태"
            return s["paused"]
        return "지난번 현물 주문 기록을 반영: " + apply_spot_fill(bn, coin, s, o)
    if step == "xfer_in":
        now = bn.fut_available()
        if now - D(p["fut_before"]) >= D(p["amount"]) * D("0.999"):
            s["usdt"] = str(D(s["usdt"]) - D(p["amount"]))
            s["fut"] = {"margin_in": p["amount"], "t0": p["t0"], "qty": "0", "inc": "0"}
            s["pending"] = None
            save_state(STATE_REF[0])
            return f"지난번 선물 이체({money(p['amount'])})는 됐고 숏은 안 열렸습니다 → 증거금을 현물로 되돌립니다: " + return_margin(bn, acc, coin, s)
        s["pending"] = None
        save_state(STATE_REF[0])
        return "지난번 선물 이체는 되지 않았습니다 (다시 판단)"
    if step == "short_open":
        o = bn.fut_order_query(sym, p["cid"])
        if o is None or (o["status"] in ("CANCELED", "EXPIRED", "REJECTED") and D(o["executedQty"]) == 0):
            return "지난번 숏 주문은 체결되지 않았습니다 → 증거금을 현물로 되돌립니다: " + return_margin(bn, acc, coin, s)
        if o["status"] != "FILLED":
            s["paused"] = f"선물 주문 {p['cid']} 이 {o['status']} 상태"
            return s["paused"]
        return "지난번 숏 주문 기록을 반영: " + apply_short_open(bn, coin, s, o, acc)
    if step == "short_close":
        o = bn.fut_order_query(sym, p["cid"])
        if o is None or D(o.get("executedQty") or 0) == 0:
            s["pending"] = None
            save_state(STATE_REF[0])
            return "지난번 숏 청산 주문은 체결되지 않았습니다 (다시 판단)"
        if o["status"] != "FILLED":
            s["paused"] = f"선물 청산 주문 {p['cid']} 이 {o['status']} 상태"
            return s["paused"]
        claim(bn, STATE_REF[0], acc, coin, s)
        return "지난번 숏 청산은 됐습니다: " + return_margin(bn, acc, coin, s, before=D(p["before"]) if p.get("before") else None,
                                                    last=p.get("last", True))
    if step == "xfer_out":
        s["paused"] = f"선물→현물 이체({money(p['amount'])}) 도중 꺼졌습니다. 바이낸스에서 이체 내역을 확인하고 state.json 을 맞춘 뒤 resume 해 주세요."
        return s["paused"]
    s["paused"] = f"알 수 없는 미완료 단계 {step}"
    return s["paused"]


def reconcile(bn, coin, slots, spot_bal):
    """거래소 실제 잔고·포지션과 장부(같은 키로 이 코인을 쓰는 매매 전부의 합)가 맞는지. 안 맞으면 문구"""
    sym = coin + "USDT"
    have = spot_bal.get(coin, D(0))
    need = sum((D(s["qty"]) for s in slots), D(0))
    if need > have * D("1.0001") + D("1e-8"):
        return f"현물 {coin} 잔고 {fnum(have)} 가 장부 {fnum(need)} 보다 적습니다"
    amt = D(bn.fut_position(sym)["positionAmt"])
    sh = [s for s in slots if s["pos"] == -1 and s.get("fut")]
    if sh:
        sq = sum((D(s["fut"]["qty"]) for s in sh), D(0))
        if amt == 0:
            return "LIQ"
        if amt > 0 or abs(amt) < sq * D("0.999"):
            return f"선물 {sym} 포지션 {fnum(amt)} 이 장부 숏 {fnum(sq)} 와 다릅니다"
    elif amt != 0:
        return f"장부에는 숏이 없는데 선물 {sym} 포지션 {fnum(amt)} 이 있습니다"
    return None


SPOT_FEE, FUT_FEE = D("0.001"), D("0.0005")   # 시장가 수수료 (현물 0.1%, 선물 0.05%)


def exit_fee(s, price):
    """지금 이 매매를 정리하면 나갈 수수료 (추정)"""
    if s["pos"] == 1:
        return D(s["qty"]) * D(price) * SPOT_FEE
    if s["pos"] == -1 and s.get("fut"):
        return D(s["fut"].get("qty") or 0) * D(price) * FUT_FEE
    return D(0)


def slot_equity(bn, coin, s, price, mark=None):
    """mark: 숏 평가 가격 (없으면 지금 선물 표시가)"""
    if s["pos"] == -1 and s.get("fut"):
        sym = coin + "USDT"
        try:
            p = bn.fut_position(sym)
            inc = D(s["fut"]["inc"]) if "inc" in s["fut"] else bn.fut_income(sym, s["fut"]["t0"])
            mk = D(mark) if mark is not None else D(p.get("markPrice") or 0)
            if s.get("entry") and D(s["entry"]["price"]) > 0 and mk > 0 and "qty" in s["fut"]:   # 내 진입가 기준 (같은 코인 숏을 여럿이 써도 맞게)
                upnl = D(s["fut"]["qty"]) * (D(s["entry"]["price"]) - mk)
            else:
                tot = abs(D(p.get("positionAmt") or 0))
                upnl = D(p["unRealizedProfit"]) * (min(D(s["fut"]["qty"]) / tot, D(1)) if tot > 0 else D(1))
            return D(s["usdt"]) + D(s["fut"]["margin_in"]) + inc + upnl
        except Exception:
            return None
    if s.get("fut"):   # 증거금을 선물 지갑에 옮겼는데 숏이 아직 안 열림(또는 실패) → 그 돈도 이 매매 몫
        return D(s["usdt"]) + D(s["fut"]["margin_in"]) + D(s["qty"]) * D(price)
    return D(s["usdt"]) + D(s["qty"]) * D(price)


def slot_value(bn, coin, s):
    """앱의 매매 진행과 월별 기록이 함께 쓰는 평가: 마지막으로 마감한 4시간봉 종가(그 봉 뒤에 들어갔으면 체결가) 기준,
    지금 정리하면 나갈 수수료까지 뺌. (평가액, 가격, 기준 bar/entry/now, 봉 마감 시각)"""
    bar_end, basis = int(time.time()) // BAR * BAR, "bar"
    try:
        price = D(bn.req("spot", "GET", "/api/v3/klines", {"symbol": coin + "USDT", "interval": "4h",
                                                           "endTime": bar_end * 1000 - 1, "limit": 1})[-1][4])
    except Exception:
        price, basis = bn.spot_price(coin + "USDT"), "now"
    e = s.get("entry") or {}
    if s["pos"] and float(e.get("ts") or 0) > bar_end and float(e.get("price") or 0) > 0:
        price, basis = D(e["price"]), "entry"
    eq = slot_equity(bn, coin, s, price, mark=price)
    if eq is not None:
        eq -= exit_fee(s, price)
    return eq, price, basis, bar_end


STATE_REF = [None]   # 매매 함수가 바로 저장할 수 있게 지금 상태를 들고 있음


def record_equity(conf, st, final=False):
    """봇 전체 자산(운용 금액 기준)을 equity.jsonl 에 한 줄 남김. run = 시작 시각 (다시 시작하면 새 run).
    하나라도 값을 못 구하면 이번엔 건너뜀. 실패해도 매매에는 영향 없음."""
    try:
        cap = eq = D(0)
        for acc in conf["accounts"]:
            A = st["accounts"].get(acc["name"])
            if not A:
                continue
            bn = client(acc, conf)
            for coin, s in A["slots"].items():
                v = slot_value(bn, coin, s)[0]   # 앱의 매매 진행과 같은 값 (봉 종가 · 정리 수수료 뺌)
                if v is None:
                    return
                cap += D(s["capital"])
                eq += v
        if cap <= 0:
            return
        flow = float(D(st.pop("flow", "0") or "0"))   # 지난 기록 뒤 넣은(+)·뺀(-) 돈: 수익률 계산에서 뺌
        line = json.dumps({"t": round(time.time()), "run": round(st.get("started", 0)), "capital": float(cap),
                           "equity": round(float(eq), 4), **({"flow": round(flow, 4)} if flow else {}), **({"final": True} if final else {})})
        old = EQUITY.read_text(encoding="utf-8").splitlines()[-20000:] if EQUITY.exists() else []
        EQUITY.write_text("\n".join(old + [line]) + "\n", encoding="utf-8")
        save_state(st)
    except Exception as e:
        log(f"자산 기록 건너뜀: {e!r}")


def process(conf, st, sig, now, only_status=False):
    """같은 API 키 묶음마다: 미완료 복구 → 코인별 장부 대조 → 새로 마감된 봉이면 전략대로 매매 → 끝난 매매 정리"""
    reports = []
    stopped_all = STOP_FILE.exists()
    exiting_all = EXIT_FILE.exists() or EXITED_FILE.exists()   # 끝난 뒤에도 절대 새로 사지 않음
    groups = {}
    for acc in conf["accounts"]:
        if st["accounts"].get(acc["name"]):
            groups.setdefault(GID[acc["name"]], []).append(acc)

    def pause_slot(s, name, why, msg):
        s["paused"] = why
        save_state(st)
        reports.append(msg)

    for accs in groups.values():
        try:
            bn = client(accs[0], conf)
            bn.sync_time()
            spot = bn.spot_balances()
        except Exception as e:
            reports.append(f"⚠️ [{', '.join(a['name'] for a in accs)}] 바이낸스 연결 실패: {e}")
            continue
        items = [(acc, coin, s) for acc in accs for coin, s in st["accounts"][acc["name"]]["slots"].items()]
        # 1) 지난번에 끊긴 주문·이체 복구
        fixed = False
        for acc, coin, s in items:
            name = slot_name(acc["name"], coin, acc["preset"])
            try:
                msg = recover(bn, acc, coin, s)
                if msg:
                    reports.append(f"🔧 {name}: {msg}")
                    fixed = True
            except Exception as e:
                log(f"{name} 복구 오류: {e!r}")
                pause_slot(s, name, f"오류: {e}", f"⛔ {pt.esc(name)}: 처리 중 오류 → 이 매매를 멈춥니다\n{pt.esc(e)}")
        if fixed:
            spot = bn.spot_balances()
        # 2) 코인마다 장부 합 ↔ 거래소 (펀딩비 등은 먼저 숏 비율대로 나눠 적음)
        for coin in sorted({c for _, c, _ in items}):
            mine = [(acc, s) for acc, c, s in items if c == coin]
            try:
                settle(bn, st, mine[0][0], coin)
                bad = reconcile(bn, coin, [s for _, s in mine], spot)
                if bad == "LIQ":
                    for acc, s in mine:
                        if s["pos"] == -1 and s.get("fut"):
                            out = exit_short(bn, acc, coin, s, int(now) // BAR * BAR, liquidated=True)
                            s["wait_from"] = -1   # 강제 청산 뒤엔 숏 신호가 끝날 때까지 다시 들어가지 않음
                            save_state(st)
                            reports.append(f"⚠️ {pt.esc(slot_name(acc['name'], coin, acc['preset']))}: 선물 숏 강제 청산 감지 · {out}")
                elif bad:
                    for acc, s in mine:
                        if not s.get("paused"):
                            name = slot_name(acc["name"], coin, acc["preset"])
                            how = "관리자가 확인 후 다시 켭니다" if OPT["user"] else f"확인 후  python tools/live_trader.py resume --acct {acc['name']} --coin {coin}"
                            pause_slot(s, name, bad, f"⛔ {pt.esc(name)}: 장부와 거래소가 다릅니다 → 이 매매를 멈춥니다\n{pt.esc(bad)}\n{how}")
            except Exception as e:
                log(f"{coin} 대조 오류: {e!r}")
                for acc, s in mine:
                    if not s.get("paused"):
                        name = slot_name(acc["name"], coin, acc["preset"])
                        pause_slot(s, name, f"오류: {e}", f"⛔ {pt.esc(name)}: 처리 중 오류 → 이 매매를 멈춥니다\n{pt.esc(e)}")
        # 3) 매매
        for acc, coin, s in items:
            name = slot_name(acc["name"], coin, acc["preset"])
            try:
                target, bar_ts, close = sig.target(coin, acc["preset"], acc.get("dir", "both"))
                if only_status or s.get("paused") or bar_ts <= s["last_bar"]:
                    continue
                late = now - (bar_ts + BAR) > 3600
                cur = s.get("dry_pos", 0) if bn.dry else s["pos"]   # dry_run: 주문 없이 전략 상태만 따라감
                exiting = exiting_all or s.get("exit_after")
                wait = s.get("wait_from")
                if wait is not None and target == wait:
                    s["last_bar"] = bar_ts
                    save_state(st)
                    continue
                s["wait_from"] = None
                if exiting and target != cur:
                    target = 0   # 종료 예약: 파는 것(현금화)만 하고 새로 사거나 숏을 잡지 않음
                if target == cur:
                    s["last_bar"] = bar_ts
                    save_state(st)
                    continue
                if stopped_all or s.get("hold"):
                    reports.append(f"⏸ {pt.esc(name)}: 일시정지 중이라 주문하지 않음" if OPT["user"]
                                   else f"⏸ {name}: 신호 {cur} → {target} 이지만 일시정지라 주문하지 않음")
                    continue
                steps = []
                if cur == 1:
                    steps.append(exit_long(bn, acc, coin, s, bar_ts))
                elif cur == -1:
                    steps.append(exit_short(bn, acc, coin, s, bar_ts))
                if target == 1:
                    steps.append(enter_long(bn, acc, coin, s, bar_ts))
                elif target == -1:
                    steps.append(enter_short(bn, acc, coin, s, bar_ts))
                if bn.dry:
                    s["dry_pos"] = target
                s["last_bar"] = bar_ts
                s.setdefault("log", []).append({"bar": bar_ts, "target": target, "close": close, "steps": steps})
                s["log"] = s["log"][-200:]
                save_state(st)
                word = {1: "🟢 매수", -1: "🟣 인버스(선물 숏)", 0: "🔴 현금화"}[target] + (" (종료 예약)" if exiting else "")
                reports.append(f"<b>{word}</b> · {pt.esc(name)}\n{pt.fmt_time(bar_ts + BAR)} KST 마감 봉 종가 {close:,.2f}"
                               + (" (늦게 처리)" if late else "") + "\n" + "\n".join("· " + pt.esc(x) for x in steps if x))
            except Exception as e:
                log(f"{name} 오류: {e!r}")
                pause_slot(s, name, f"오류: {e}", f"⛔ {pt.esc(name)}: 처리 중 오류 → 이 매매를 멈춥니다\n{pt.esc(e)}")
    # 4) '다음 매도 후 종료'를 예약한 매매가 현금이 됐으면 그 매매만 끝냄
    if not only_status:
        for acc in list(conf["accounts"]):
            A = st["accounts"].get(acc["name"])
            for coin, s in list((A or {"slots": {}})["slots"].items()):
                if s.get("exit_after") and slot_flat(s, conf):
                    reports.append(f"<b>🏁 매도 후 종료</b> · {pt.esc(slot_name(acc['name'], coin, acc['preset']))}\n"
                                   + remove_slot(conf, st, acc["name"], coin))
        if st["accounts"] == {} and not EXITED_FILE.exists():
            EXITED_FILE.write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "\n", encoding="utf-8")
            reports.append("<b>🏁 모든 매매를 끝냈습니다</b>\n봇을 끕니다.")
    if exiting_all and not only_status and not EXITED_FILE.exists() and all_flat(conf, st):
        EXITED_FILE.write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "\n", encoding="utf-8")
        reports.append("<b>🏁 매도 후 종료</b>\n가지고 있던 포지션을 모두 정리했습니다. 봇을 끕니다.")
    return reports


def slot_flat(s, conf):
    return not s.get("pending") and not s.get("paused") and (s.get("dry_pos", 0) if conf.get("dry_run") else s["pos"]) == 0


def remove_slot(conf, st, name, coin):
    """현금이 된 매매 하나를 장부·설정에서 뺌 (기록은 st['closed'] 에). 그 돈은 현물 USDT 로 남음."""
    A = st["accounts"][name]
    s = A["slots"].pop(coin)
    final = D(s["usdt"])
    st["flow"] = str(D(st.get("flow", "0") or "0") - final)
    acc = next((a for a in conf["accounts"] if a["name"] == name), {})
    st.setdefault("closed", []).append({"name": name, "coin": coin, "preset": A.get("preset"), "dir": acc.get("dir"),
                                        "capital": s["capital"], "final": str(final), "since": s.get("since") or st.get("started"),
                                        "ended": time.time()})
    st["closed"] = st["closed"][-100:]
    if not A["slots"]:
        del st["accounts"][name]
        conf["accounts"] = [a for a in conf["accounts"] if a["name"] != name]
        save_conf(conf)
    save_state(st)
    cap = D(s["capital"])
    return f"{money(final)} 를 현물 USDT 로 남기고 끝냈습니다 (원금 {money(cap)} · {float(final / cap - 1) * 100 if cap else 0:+.2f}%)"


def all_flat(conf, st):
    """모든 코인이 현금이고 처리 중인 주문이 없는지 (dry_run 은 전략 상태 기준)"""
    for acc in conf["accounts"]:
        for s in (st["accounts"].get(acc["name"]) or {"slots": {}})["slots"].values():
            if s.get("pending") or s.get("paused") or (s.get("dry_pos", 0) if conf.get("dry_run") else s["pos"]) != 0:
                return False
    return True


def status_text(conf, st, sig):
    lines = [f"<b>📊 실전 매매 현황</b>" + (" (dry_run)" if conf["dry_run"] else "") + (" · ⏸ live/STOP" if STOP_FILE.exists() else "")]
    tot0 = tot = D(0)
    for acc in conf["accounts"]:
        A = st["accounts"].get(acc["name"])
        if not A:
            continue
        try:
            bn = client(acc, conf)
            bn.sync_time()
        except Exception as e:
            lines.append(f"⚠️ [{acc['name']}] 연결 실패: {e}")
            continue
        for coin, s in A["slots"].items():
            _, _, _, price = sig.market(coin)
            eq = slot_equity(bn, coin, s, price)
            cap = D(s["capital"])
            pos = {1: "현물 보유", -1: "선물 숏", 0: "현금"}[s.get("dry_pos", 0) if conf["dry_run"] else s["pos"]]
            if s.get("wait_from") is not None:
                pos += " (다음 신호 기다림)"
            if s.get("paused"):
                pos += f" ⛔ 멈춤: {s['paused']}"
            tot0 += cap
            if eq is not None:
                tot += eq
                lines.append(f"{pt.esc(slot_name(acc['name'], coin, acc['preset']))}: {pos} · {money(eq)} ({float(eq / cap - 1) * 100:+.2f}%)")
            else:
                lines.append(f"{pt.esc(slot_name(acc['name'], coin, acc['preset']))}: {pos} · 평가 실패")
    if tot0:
        lines.append(f"\n합계 {money(tot)} / 원금 {money(tot0)} ({float(tot / tot0 - 1) * 100:+.2f}%)")
    return "\n".join(lines)


# ───────── 명령 ─────────
def cmd_init(a):
    LIVE.mkdir(parents=True, exist_ok=True)
    if CONF.exists():
        raise SystemExit(f"{CONF} 가 이미 있습니다.")
    CONF.write_text(json.dumps(TEMPLATE, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"만들었습니다: {CONF}\n서브 계정마다 API 키와 코인별 금액을 채운 뒤  python tools/live_trader.py check  로 확인해 주세요.")


def cmd_check(a):
    conf = load_conf()
    sig = Signals()
    ok = True
    print(f"env={conf['env']} dry_run={conf['dry_run']}")
    for acc in conf["accounts"]:
        print(f"\n[{acc['name']}] 프리셋 {acc['preset']} ({pt.PRESETS[acc['preset']]})")
        try:
            bn = client(acc, conf)
            bn.sync_time()
            spot = bn.spot_balances()
        except Exception as e:
            print(f"  ✗ 연결 실패: {e}")
            ok = False
            continue
        if conf["env"] == "main":
            try:
                r = bn.api_restrictions()
                print(f"  API 권한: 현물거래 {r.get('enableSpotAndMarginTrading')} · 선물 {r.get('enableFutures')} · 출금 {r.get('enableWithdrawals')} · IP 제한 {r.get('ipRestrict')}")
                if r.get("enableWithdrawals"):
                    print("  ✗ 출금 권한이 켜져 있습니다. 끄고 다시 확인해 주세요.")
                    ok = False
                if not r.get("enableSpotAndMarginTrading") or not r.get("enableFutures"):
                    print("  ✗ 현물 거래와 선물 권한이 모두 켜져 있어야 합니다.")
                    ok = False
                if not r.get("ipRestrict"):
                    print("  ! IP 제한이 없습니다 (권장: 이 PC의 IP로 제한)")
            except Exception as e:
                print(f"  ! API 권한 확인 실패: {e}")
        need = sum(D(v) for v in acc["coins"].values())
        print(f"  현물 USDT {money(spot.get('USDT', 0))} · 필요 {money(need)}" + ("" if spot.get("USDT", D(0)) >= need else "  ✗ 부족"))
        try:
            dual = bn.req("fut", "GET", "/fapi/v1/positionSide/dual", {}, signed=True)["dualSidePosition"]
            multi = bn.req("fut", "GET", "/fapi/v1/multiAssetsMargin", {}, signed=True)["multiAssetsMargin"]
            print(f"  선물: 헤지 모드 {dual} · 멀티에셋 {multi} · 선물 지갑 USDT {money(bn.fut_available())}")
            if dual or multi:
                if a.fix and not conf["dry_run"]:
                    if dual:
                        bn.write("fut", "/fapi/v1/positionSide/dual", {"dualSidePosition": "false"}, "단방향 모드")
                    if multi:
                        bn.write("fut", "/fapi/v1/multiAssetsMargin", {"multiAssetsMargin": "false"}, "멀티에셋 끄기")
                    print("  → 단방향·단일 자산 모드로 바꿨습니다")
                else:
                    print("  ✗ 선물은 단방향(헤지 모드 끔)·멀티에셋 끔이어야 격리 1배 숏을 씁니다 (--fix 로 바꿀 수 있음, dry_run 은 false 여야 함)")
                    ok = False
            for coin in acc["coins"]:
                p = bn.fut_position(coin + "USDT")
                if D(p["positionAmt"]) != 0:
                    print(f"  ! {coin}USDT 선물 포지션이 이미 있습니다 ({p['positionAmt']}) — 시작 전에 정리해 주세요")
                    ok = False
        except Exception as e:
            print(f"  ✗ 선물 계정 확인 실패 (선물 사용이 켜져 있는지 확인): {e}")
            ok = False
        for coin, amt in acc["coins"].items():
            t, bar_ts, close = sig.target(coin, acc["preset"], acc.get("dir", "both"))
            print(f"  {coin}: {money(amt)} · 지금 전략 상태 {({1: '매수', -1: '인버스(숏)', 0: '현금'})[t]} ({pt.fmt_time(bar_ts + BAR)} 마감 봉 기준)"
                  + (f" · 보유 {spot.get(coin)} {coin} (이 슬롯 몫이 아님)" if spot.get(coin) else ""))
    print("\n" + ("✓ 시작할 수 있습니다." if ok else "✗ 위 문제를 먼저 해결해 주세요."))
    return ok


def cmd_start(a):
    with locked():
        _start(a)


def _start(a):
    conf = load_conf()
    if STATE.exists() and not a.force:
        raise SystemExit(f"이미 시작한 상태가 있습니다 ({STATE}). 새로 시작하려면 먼저 flatten --all 로 정리하고 --force 를 붙여 주세요.")
    sig = Signals()
    st = {"started": time.time(), "env": conf["env"], "accounts": {}}
    for acc in conf["accounts"]:
        bn = client(acc, conf)
        bn.sync_time()
        spot = bn.spot_balances()
        need = sum(D(v) for v in acc["coins"].values())
        if spot.get("USDT", D(0)) < need:
            raise SystemExit(f"[{acc['name']}] 현물 USDT {money(spot.get('USDT', 0))} 가 필요 금액 {money(need)} 보다 적습니다.")
        slots = {}
        for coin, amt in acc["coins"].items():
            t, bar_ts, _ = sig.target(coin, acc["preset"], acc.get("dir", "both"))
            slots[coin] = {"capital": str(D(amt)), "usdt": str(D(amt)), "qty": "0", "pos": 0, "fut": None, "entry": None,
                           "pending": None, "paused": None, "wait_from": None if a.join else t,
                           "last_bar": bar_ts - BAR if a.join else bar_ts, "since": time.time(), "join": bool(a.join)}
        st["accounts"][acc["name"]] = {"preset": acc["preset"], "dir": acc.get("dir", "both"), "slots": slots}
    STATE_REF[0] = st
    save_state(st)
    record_equity(conf, st)
    lines = [f"<b>🚀 실전 매매 시작</b>" + (" (dry_run: 주문 안 보냄)" if conf["dry_run"] else ""),
             "다음 신호부터 따라갑니다 (지금 상태로 바로 들어가지 않음)" if not a.join else "지금 전략 상태로 바로 진입합니다 (현금 상태면 다음 신호부터)"]
    for acc in conf["accounts"]:
        lines.append(("" if OPT["user"] else f"[{pt.esc(acc['name'])}] {pt.esc(pt.PRESETS[acc['preset']])}: ") + ", ".join(f"{c} {money(v)}" for c, v in acc["coins"].items()))
    send("\n".join(lines))
    if a.join:
        _once(a)


def cmd_once(a):
    with locked():
        _once(a)


def _once(a):
    conf = load_conf()
    st = load_state()
    STATE_REF[0] = st
    if EXITED_FILE.exists():   # 이미 다 정리하고 끝냄 → 서버가 서비스를 끌 때까지 아무것도 안 함
        log("once: 종료됨 (EXITED)")
        return
    reports = process(conf, st, Signals(), time.time())
    for r in reports:
        send(r)
    record_equity(conf, st, final=EXITED_FILE.exists())
    log(f"once: {len(reports)}건")


def cmd_status(a):
    with locked():
        _status(a)


def _status(a):
    conf = load_conf()
    st = load_state()
    STATE_REF[0] = st
    sig = Signals()
    for r in process(conf, st, sig, time.time(), only_status=True):
        send(r)
    send(status_text(conf, st, sig))


def cmd_pause(a, on):
    with locked():
        _pause(a, on)


def _pause(a, on):
    st = load_state()
    n = 0
    for name, A in st["accounts"].items():
        if not a.all and name != a.acct:
            continue
        for coin, s in A["slots"].items():
            if a.coin and coin != a.coin:
                continue
            s["paused"] = "직접 멈춤" if on else None
            if not on:
                s["pending"] = None if s.get("pending") and s["pending"].get("step") == "xfer_out" else s.get("pending")
            n += 1
    save_state(st)
    print(f"{n}개 슬롯을 {'멈췄' if on else '다시 켰'}습니다.")


def cmd_flatten(a):
    if not a.yes:
        raise SystemExit("포지션을 정리합니다. 확인하려면 --yes 를 붙여 주세요.")
    with locked():
        _flatten(a)


def _flatten(a):
    conf = load_conf()
    st = load_state()
    STATE_REF[0] = st
    out = []
    for acc in conf["accounts"]:
        if not a.all and acc["name"] != a.acct:
            continue
        A = st["accounts"].get(acc["name"])
        if not A:
            continue
        bn = client(acc, conf)
        bn.sync_time()
        for coin, s in A["slots"].items():
            bar_ts = int(time.time()) // BAR * BAR
            if s["pos"] == 1:
                out.append(f"{acc['name']} {coin}: " + exit_long(bn, acc, coin, s, bar_ts))
            elif s["pos"] == -1:
                out.append(f"{acc['name']} {coin}: " + exit_short(bn, acc, coin, s, bar_ts))
            s["paused"] = "flatten 으로 정리함"
            save_state(st)
    send("<b>🧹 포지션 정리</b>\n" + "\n".join(pt.esc(x) for x in out or ["정리할 포지션 없음"]))
    record_equity(conf, st, final=True)


def free_usdt(bn, st, acc):
    """같은 키의 현물 USDT 중 어느 매매 장부에도 묶이지 않은 돈"""
    g = GID[acc["name"]]
    held = sum((D(s["usdt"]) for n, A in st["accounts"].items() if GID.get(n) == g for s in A["slots"].values()), D(0))
    return bn.spot_balances().get("USDT", D(0)) - held


def cmd_addslot(a):
    """실행 중인 봇에 매매 하나 더 (같은 API 키 · 다음 신호부터)"""
    with locked():
        conf, st = load_conf(), load_state()
        STATE_REF[0] = st
        if not conf["accounts"]:
            raise SystemExit("돌고 있는 매매가 없습니다. 처음 시작으로 해 주세요.")
        if any(x["name"] == a.acct for x in conf["accounts"]) or a.acct in st["accounts"]:
            raise SystemExit(f"이미 있는 이름입니다: {a.acct}")
        if a.preset not in pt.PRESETS or a.dir not in pt.DIRECTIONS or a.coin not in pt.COINS:
            raise SystemExit("코인·전략·방향이 이상합니다.")
        for x in conf["accounts"]:
            if x["preset"] == a.preset and x.get("dir", "both") == a.dir and a.coin in x["coins"]:
                raise SystemExit("같은 코인·전략·방향 매매가 이미 있습니다. 그 매매에 금액을 더해 주세요.")
        amt = D(a.amount)
        if amt <= 0:
            raise SystemExit("금액이 0 이하입니다.")
        base = conf["accounts"][0]
        new = {k: v for k, v in base.items() if k in ("api_key", "api_secret", "api_key_enc", "api_secret_enc", "fut_api_key", "fut_api_secret")}
        new.update({"name": a.acct, "preset": a.preset, "dir": a.dir, "coins": {a.coin: float(amt)}})
        GID[a.acct] = gid_of(new)
        bn = client(new, conf)
        bn.sync_time()
        if not conf["dry_run"]:
            free = free_usdt(bn, st, new)
            if free < amt:
                raise SystemExit(f"쓸 수 있는 현물 USDT 가 {money(max(free, D(0)))} 뿐입니다 (다른 매매 몫은 뺀 금액).")
        record_equity(conf, st)   # 넣기 전 기록 (수익률이 넣은 돈에 흔들리지 않게)
        t, bar_ts, _ = Signals().target(a.coin, a.preset, a.dir)
        a.join = getattr(a, "join", False)
        st["accounts"][a.acct] = {"preset": a.preset, "dir": a.dir, "slots": {a.coin: {
            "capital": str(amt), "usdt": str(amt), "qty": "0", "pos": 0, "fut": None, "entry": None, "pending": None, "paused": None,
            "wait_from": None if a.join else t, "last_bar": bar_ts - BAR if a.join else bar_ts, "since": time.time(), "join": bool(a.join)}}}
        conf["accounts"].append(new)
        save_conf(conf)
        st["flow"] = str(D(st.get("flow", "0") or "0") + amt)
        save_state(st)
        record_equity(conf, st)
        name = slot_name(a.acct, a.coin, a.preset)
        how = ("지금 전략 상태가 현금이라 다음 매수(또는 숏) 신호부터 따라갑니다" if t == 0 else "지금 전략 상태대로 바로 들어갑니다") if a.join \
            else "다음 신호부터 따라갑니다"
        send(f"<b>➕ 매매 추가</b> · {pt.esc(name)}\n운용 금액 {money(amt)} · {how}")
        if a.join and t != 0:   # 지금 바로: 이 매매만 이번 봉으로 한 번 처리 (다른 매매는 이미 처리한 봉이라 그대로)
            for rep in process(conf, st, Signals(), time.time()):
                send(rep)
            record_equity(conf, st)
        print(f"추가: {name} {money(amt)} · {how}")


def _one_slot(conf, st, name):
    A = st["accounts"].get(name)
    acc = next((x for x in conf["accounts"] if x["name"] == name), None)
    if not A or not acc or not A["slots"]:
        raise SystemExit("그 매매를 찾지 못했습니다.")
    coin = next(iter(A["slots"]))
    return acc, coin, A["slots"][coin]


def cmd_topup(a):
    """매매 하나에 운용 금액 더하기: 코인을 들고 있으면 그만큼 바로 더 사고, 현금·숏이면 다음 진입 때 함께 씀"""
    with locked():
        conf, st = load_conf(), load_state()
        STATE_REF[0] = st
        acc, coin, s = _one_slot(conf, st, a.acct)
        amt = D(a.amount)
        if amt <= 0:
            raise SystemExit("금액이 0 이하입니다.")
        if s.get("pending") or s.get("paused"):
            raise SystemExit("이 매매는 지금 처리 중이거나 멈춰 있어 금액을 더할 수 없습니다.")
        bn = client(acc, conf)
        bn.sync_time()
        if not conf["dry_run"]:
            free = free_usdt(bn, st, acc)
            if free < amt:
                raise SystemExit(f"쓸 수 있는 현물 USDT 가 {money(max(free, D(0)))} 뿐입니다 (다른 매매 몫은 뺀 금액).")
        record_equity(conf, st)
        s["capital"] = str(D(s["capital"]) + amt)
        s["usdt"] = str(D(s["usdt"]) + amt)
        st["flow"] = str(D(st.get("flow", "0") or "0") + amt)
        save_state(st)
        cur = s.get("dry_pos", 0) if bn.dry else s["pos"]
        if cur == 1 and not s.get("hold") and not STOP_FILE.exists():
            how = "코인을 들고 있어 바로 더 샀습니다: " + enter_long(bn, acc, coin, s, int(time.time()) // BAR * BAR, amount=amt)
        elif cur == 1:
            how = "일시정지 중이라 현금으로 두었다가 다음 매수 때 함께 씁니다"
        elif cur == -1:
            how = "숏 중이라 현금으로 두었다가 다음 진입 때 함께 씁니다"
        else:
            how = "현금으로 두었다가 다음 매수(또는 숏) 때 함께 씁니다"
        save_state(st)
        record_equity(conf, st)
        name = slot_name(acc["name"], coin, acc["preset"])
        send(f"<b>➕ 금액 추가</b> · {pt.esc(name)}\n{money(amt)} 추가 (운용 금액 {money(s['capital'])})\n· {pt.esc(how)}")
        print(how)


def cmd_slot(a):
    """매매 하나: stop-now(지금 정리하고 끝냄) · stop-after(다음 매도 때 끝냄) · cancel-exit · hold · unhold"""
    with locked():
        conf, st = load_conf(), load_state()
        STATE_REF[0] = st
        acc, coin, s = _one_slot(conf, st, a.acct)
        name = slot_name(acc["name"], coin, acc["preset"])
        if a.do == "hold":
            s["hold"] = True
            out = "일시정지"
        elif a.do == "unhold":
            s.pop("hold", None)
            out = "다시 켬"
        elif a.do == "cancel-exit":
            s.pop("exit_after", None)
            out = "종료 예약 취소"
        elif a.do == "stop-after" and not slot_flat(s, conf):
            s["exit_after"] = True
            s.pop("hold", None)   # 일시정지 중이면 팔지 못하므로 풂
            out = "다음 매도 때 끝내도록 예약"
        elif a.do in ("stop-now", "stop-after"):
            if s.get("pending"):
                raise SystemExit("이 매매는 주문을 처리하는 중입니다. 잠시 뒤 다시 해 주세요.")
            record_equity(conf, st)
            steps = []
            cur = s.get("dry_pos", 0) if conf["dry_run"] else s["pos"]
            if cur != 0:
                bn = client(acc, conf)
                bn.sync_time()
                bar_ts = int(time.time()) // BAR * BAR
                if cur == 1:
                    steps.append(exit_long(bn, acc, coin, s, bar_ts))
                else:
                    steps.append(exit_short(bn, acc, coin, s, bar_ts))
                if conf["dry_run"]:
                    s["dry_pos"] = 0
            s["paused"] = None
            msg = remove_slot(conf, st, acc["name"], coin)
            record_equity(conf, st)
            if not st["accounts"]:
                EXITED_FILE.write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "\n", encoding="utf-8")
            send(f"<b>🏁 매매 종료</b> · {pt.esc(name)}\n" + "\n".join("· " + pt.esc(x) for x in steps + [msg] if x))
            print("끝냄: " + msg)
            return
        else:
            raise SystemExit("알 수 없는 동작")
        save_state(st)
        print(out)


def cmd_run(a):
    LIVE.mkdir(parents=True, exist_ok=True)
    try:
        other = int(PID_FILE.read_text())
        if other != os.getpid() and pt.pid_alive(other):
            raise SystemExit(f"이미 다른 창(PID {other})에서 실전 매매가 돌고 있습니다.")
    except (FileNotFoundError, ValueError):
        pass
    PID_FILE.write_text(str(os.getpid()))
    log("run 시작")
    while True:
        try:
            cmd_once(a)
        except SystemExit:
            raise
        except Exception as e:
            log(f"once 실패: {e!r}")
            try:
                send(f"⚠️ 확인 중 오류: {pt.esc(e)} (다음 확인 때 다시 시도)")
            except Exception:
                pass
        nxt = (int(time.time()) // BAR + 1) * BAR + 15   # 다음 4시간봉 마감 15초 뒤
        while time.time() < nxt:
            time.sleep(min(30, max(1, nxt - time.time())))


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="바이낸스 실전 자동매매 (롱숏 탭 규칙)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    s = sub.add_parser("check")
    s.add_argument("--fix", action="store_true")
    s = sub.add_parser("start")
    s.add_argument("--join", action="store_true", help="지금 전략 상태로 바로 진입")
    s.add_argument("--force", action="store_true")
    sub.add_parser("run")
    sub.add_parser("once")
    sub.add_parser("status")
    for n in ("pause", "resume", "flatten"):
        s = sub.add_parser(n)
        s.add_argument("--acct")
        s.add_argument("--coin", type=str.upper)
        s.add_argument("--all", action="store_true")
        if n == "flatten":
            s.add_argument("--yes", action="store_true")
    s = sub.add_parser("addslot")
    s.add_argument("--acct", required=True)
    s.add_argument("--coin", type=str.upper, required=True)
    s.add_argument("--preset", required=True)
    s.add_argument("--dir", required=True)
    s.add_argument("--amount", required=True)
    s.add_argument("--join", action="store_true", help="지금 전략 상태로 바로 진입")
    s = sub.add_parser("topup")
    s.add_argument("--acct", required=True)
    s.add_argument("--amount", required=True)
    s = sub.add_parser("slot")
    s.add_argument("--acct", required=True)
    s.add_argument("--do", required=True, choices=("stop-now", "stop-after", "cancel-exit", "hold", "unhold"))
    a = ap.parse_args()
    if a.cmd in ("pause", "resume", "flatten") and not a.all and not a.acct:
        raise SystemExit("--acct 이름 또는 --all 이 필요합니다.")
    {"init": cmd_init, "check": cmd_check, "start": cmd_start, "run": cmd_run, "once": cmd_once, "status": cmd_status,
     "pause": lambda a: cmd_pause(a, True), "resume": lambda a: cmd_pause(a, False), "flatten": cmd_flatten,
     "addslot": cmd_addslot, "topup": cmd_topup, "slot": cmd_slot}[a.cmd](a)


if __name__ == "__main__":
    main()
