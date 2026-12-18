"""웹페이지(crs_web.py) 시험 (바이낸스·텔레그램 없이, 임시 폴더에서).
  python server/test_web.py              시험
  python server/test_web.py --demo 8790  가짜 매매 기록으로 화면만 띄워 보기 (아이디·비밀번호는 임시 폴더의 demo.txt. 승인은 자동)
"""
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from decimal import Decimal as D
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="crs_web_test_"))
os.environ.update(CRS_API_HOME=str(TMP / "api"), CRS_BOTS_HOME=str(TMP / "bots"), CRS_NO_SYSTEMD="1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import crs_api as api  # noqa: E402
import crs_backtest as bt  # noqa: E402
import crs_web as web  # noqa: E402
import live_trader as lt  # noqa: E402

if os.environ.get("CRS_FAKE_DATA") or not bt.coins():   # 시세 파일이 없는 곳(GitHub 점검)에서는 만들어 낸 시세로
    import math
    import random
    _made = {}

    def fake_series(coin):
        if coin not in _made:
            rnd, n, px, rows = random.Random(coin), 11000, 20000.0, []
            t0 = int(time.time() // 14400 - n) * 14400
            for i in range(n):
                o, px = px, px * math.exp(rnd.gauss(0, 0.011) + 0.0035 * math.sin(i / 180))
                rows.append([t0 + i * 14400, o, max(o, px) * 1.003, min(o, px) * 0.997, px, 1.0])
            c, ts = [r[4] for r in rows], [r[0] for r in rows]
            ind = bt.pt.indicators(c, ts=ts)
            _made[coin] = {"key": 0, "rows": rows, "c": c, "ts": ts, "ind": ind, "pos": {}, "crs": {bt.TUNE_DEF["crsLen"]: ind["cr"]}, "fund": []}
        return _made[coin]
    bt.coins, bt.series, bt.usdt_krw = lambda: ["BTC", "ETH", "SOL"], fake_series, lambda: None
    bt.first_ts = lambda coin: fake_series(coin)["ts"][0]
DEMO = int(sys.argv[2]) if sys.argv[1:2] == ["--demo"] else 0
SENT, ORDERS = [], []
api.tg_call = lambda method, params, timeout=20: SENT.append((method, params)) or {"ok": True, "result": []}


class FakeBn:
    """잔고와 가격만 답하는 가짜 바이낸스. 주문을 시도하면 기록해서 시험이 실패하게"""
    def sync_time(self): pass
    def fut_available(self): return 0
    def spot_price(self, s): return D(str(bt.series(s[:-4])["c"][-1])) if s[:-4] in bt.coins() else D("100")
    def fut_position(self, sym): return {"unRealizedProfit": "12.5"}
    def fut_income(self, *a): return D(0)

    def req(self, base, method, path, *a, **k):
        if method != "GET":
            ORDERS.append((method, path))
        return {"balances": [{"asset": "USDT", "free": "512.4", "locked": "0"}, {"asset": "BTC", "free": "0.0123", "locked": "0"}]}

    def __getattr__(self, name):
        return lambda *a, **k: ORDERS.append(name)


lt.client = lambda acc, conf: FakeBn()
api.binance_client = lambda k, s, env: FakeBn()
api.write_private(api.TG_PATH, json.dumps({"token": "x", "admin_chat": "999", "bot_username": "crsbot"}))
api.init_db()
PW = secrets.token_urlsafe(9)   # 시험마다 새로 만드는 임시 비밀번호


def add_user(uid, lid, nick, folder):
    (api.BOTS / folder).mkdir(parents=True, exist_ok=True)
    api.q("INSERT INTO users(id, nickname, status, env, folder, login_id, pw_hash, created) VALUES(?,?,?,?,?,?,?,?)",
          (uid, nick, "active", "demo", folder, lid, api.hash_pw(PW), time.time()))


def buy(qty, coin, px, used): return f"현물 매수 체결 {lt.fnum(D(str(qty)))} {coin} @ 평균 {px:,.2f} (사용 {lt.money(used)}, 남은 {lt.money(0)})"
def sell(qty, coin, px, got): return f"현물 매도 체결 {lt.fnum(D(str(qty)))} {coin} @ 평균 {px:,.2f} (받음 {lt.money(got)})"
def short(qty, coin, px, mg): return f"선물 숏 체결 {lt.fnum(D(str(qty)))} {coin} @ 평균 {px:,.2f} (증거금 {lt.money(mg)}, 격리·1배) · 강제 청산가 {px * 1.98:,.2f}"
def cover(qty, coin, px, back, pnl, fund, fee): return f"선물 숏 청산 {lt.fnum(D(str(qty)))} {coin} @ 평균 {px:,.2f} · 현물로 {lt.money(back)} 회수 (실현손익 {pnl:+,.2f}, 펀딩비 {fund:+,.2f}, 수수료 {fee:+,.2f} USDT)"


def ledger(folder, plan, preset, direction, days, name="U1"):
    """진짜 과거 봉으로 봇 장부·자산 기록을 만든다 (봇이 남기는 문구 그대로). 장부와 별개로 계산한 기대값도 돌려줌"""
    home, slots, want, eqs = api.BOTS / folder, {}, [], {}
    for coin, cap in plan.items():
        s = bt.series(coin)
        pos = bt.pt.positions_dir(s["ind"], preset, direction, s["c"])
        i0 = len(pos) - days * 6
        cash, cur, log = float(cap), None, []
        for i in range(i0, len(pos)):
            px, steps = s["c"][i], []
            prev = cur["side"] if cur else 0
            if pos[i] != prev and (cur or i > i0):
                if cur:
                    if cur["side"] > 0:
                        got = round(cur["qty"] * px * 0.999, 2)
                        steps.append(sell(cur["qty"], coin, px, got))
                    else:
                        pnl = cur["qty"] * (cur["px"] - px)
                        got = round(cur["cost"] + pnl - cur["cost"] * 0.001 + 0.05, 2)
                        steps.append(cover(cur["qty"], coin, px, got, pnl, 0.05, -cur["cost"] * 0.001))
                    want.append((coin, cur["side"], round((got / cur["cost"] - 1) * 100, 2)))
                    cash, cur = got, None
                if pos[i]:
                    used = round(cash, 2)
                    qty = float(f"{used * 0.999 / px:.6f}")
                    steps.append(buy(qty, coin, px, used) if pos[i] > 0 else short(qty, coin, px, used))
                    cur = {"side": pos[i], "qty": qty, "px": px, "cost": used}
                log.append({"bar": s["ts"][i], "target": pos[i], "close": px, "steps": steps})
            eqs[s["ts"][i] + 14400] = eqs.get(s["ts"][i] + 14400, 0) + (cash if not cur else cur["qty"] * px if cur["side"] > 0 else cur["cost"] + cur["qty"] * (cur["px"] - px))
        slots[coin] = {"capital": str(cap), "usdt": "0" if cur else str(cash), "qty": str(cur["qty"]) if cur and cur["side"] > 0 else "0", "pos": cur["side"] if cur else 0,
                       "entry": {"ts": log[-1]["bar"] + 14400, "price": cur["px"]} if cur else None, "log": log, "fut": {"t0": 0, "margin_in": str(cur["cost"]) if cur and cur["side"] < 0 else "0"}}
    home.mkdir(parents=True, exist_ok=True)
    (home / "state.json").write_text(json.dumps({"started": time.time() - days * 86400, "accounts": {name: {"preset": preset, "slots": slots}}}), encoding="utf-8")
    (home / "config.json").write_text(json.dumps({"env": "demo", "accounts": [{"name": name, "preset": preset, "dir": direction, "coins": plan}]}), encoding="utf-8")
    cap = sum(plan.values())
    (home / "equity.jsonl").write_text("\n".join(json.dumps({"t": t, "run": min(eqs), "capital": cap, "equity": round(v, 4)}) for t, v in sorted(eqs.items())) + "\n", encoding="utf-8")
    return want


add_user(1, "minsu", "민수", "live-u1")
add_user(2, "younghee", "영희", "live-u2")
srv = api.ThreadingHTTPServer(("127.0.0.1", DEMO), api.H)
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a): return None


OPEN = urllib.request.build_opener(NoRedirect)


class Browser:
    """쿠키를 기억하는 브라우저 하나"""
    def __init__(self, ua="Mozilla/5.0 (Windows NT 10.0) Chrome/140.0 Safari/537.36"):
        self.ck, self.ua, self.raw = {}, ua, []

    def call(self, method, path, body=None, xcrs=True, headers=None):
        h = {"Content-Type": "application/json", "User-Agent": self.ua, **({"X-CRS": "1"} if xcrs else {}), **(headers or {})}
        if self.ck:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.ck.items())
        req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
        try:
            r = OPEN.open(req)
        except urllib.error.HTTPError as e:
            r = e
        raw = r.read()
        for c in r.headers.get_all("Set-Cookie") or []:
            self.raw.append(c)
            k, v = c.split(";")[0].split("=", 1)
            self.ck[k] = v
            if not v:
                del self.ck[k]
        self.headers = r.headers
        js = r.headers.get_content_type() == "application/json"
        return r.status if hasattr(r, "status") else r.code, (json.loads(raw) if js and raw else raw.decode("utf-8", "replace"))

    def get(self, p, **k): return self.call("GET", p, **k)
    def post(self, p, b=None, **k): return self.call("POST", p, {} if b is None else b, **k)
    def login(self, lid, pw=None): return self.post("/api/web/login", {"login_id": lid, "password": PW if pw is None else pw})


def press(kind):   # 관리자가 텔레그램 버튼을 누름
    bid = re.findall(r'"wa:([^"]+)"', json.dumps(SENT))[-1]
    api.tg_handle({"callback_query": {"id": "1", "data": f"{kind}:{bid}", "message": {"chat": {"id": 999}, "message_id": 1, "text": "요청"}}})


if DEMO:
    ledger("live-u1", {"BTC": 300, "ETH": 200}, "S2", "tp", 400)
    ledger("live-testnet", {"BTC": 1000, "SOL": 500}, "MD", "both", 500)
    api.q("UPDATE users SET is_owner=1 WHERE id=1")
    api.tg_admin = lambda text, kb=None: threading.Timer(3, lambda: web.approve_browser(kb[0][0]["callback_data"][3:], True)).start() if kb else None
    (api.BOTS / "live-u1" / "inbox.jsonl").write_text("\n".join(json.dumps({"t": time.time() - d * 86400, "level": lv, "title": s, "text": s}) for d, lv, s in (
        (9, "info", "🟢 매수 · BTC (예시)"), (3, "info", "⚪ 매도 · BTC (예시)"), (1, "error", "⛔ 바이낸스 연결 실패 (예시)"))) + "\n", encoding="utf-8")
    (TMP / "demo.txt").write_text(f"minsu\n{PW}\n", encoding="utf-8")
    Path(os.environ.get("CRS_DEMO_OUT", TMP / "where.txt")).write_text(str(TMP / "demo.txt"), encoding="utf-8")
    print(f"화면 시험: http://localhost:{DEMO}/   아이디·비밀번호: {TMP / 'demo.txt'}", flush=True)
    srv.serve_forever()

api.H.log_message = lambda *a: None
threading.Thread(target=srv.serve_forever, daemon=True).start()
OK = []


def check(name, cond):
    print(("✓ " if cond else "✗ ") + name)
    OK.append(bool(cond))


# ───────── 앱에서 초대 코드로 가입한 사람 → 같은 아이디·비밀번호로 웹 로그인 ─────────
import base64  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
api.verify_binance_key = lambda k, s, env: "555000222"
_pub = base64.b64encode(ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
    serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
_app = Browser()
_st, _r = _app.post("/api/signup", {"invite": api.make_invite("웹시험"), "login_id": "Cheolsu77", "password": PW, "nickname": "철수",
                                    "env": "demo", "api_key": "K" * 64, "api_secret": "S" * 64, "device_pubkey": _pub, "device_name": "갤럭시"})
_w = Browser()
_pend = _w.login("cheolsu77")
api.approve_device(_r["device_id"], True)   # 관리자가 앱 가입 승인
_ok = _w.login("cheolsu77")
press("wa")
_in = _w.post("/api/web/login/wait")[1]["status"]
_w2 = Browser()
_w2.ck = {"crs_b": _w.ck["crs_b"]}
check("앱 가입자: 가입 승인 전에는 웹 로그인 불가", _st == 200 and _pend[0] == 403)
check("앱 가입자: 같은 아이디·비밀번호로 웹 로그인 (대소문자 무관)", _ok[1]["status"] == "pending" and _in == "ok"
      and _w.get("/api/web/me")[1]["login_id"] == "cheolsu77" and _w2.login("CHEOLSU77")[1]["status"] == "ok")
check("앱 가입자: 웹에서 자기 봇만 · 같은 브라우저 다시 로그인하면 예전 세션 끝", [s["id"] for s in _w2.get("/api/web/me")[1]["sources"]] == ["app"]
      and _w2.get("/api/web/trades")[0] == 200 and _w.get("/api/web/me")[0] == 401)
SENT.clear()

# ───────── 로그인 전: 로그인 화면 말고는 아무것도 안 나감 ─────────
b = Browser()
st, r = b.get("/")
check("첫 화면: CRS 와 로그인만", st == 200 and "CRS" in r and 'type="password"' in r and not any(w in r for w in ("매매", "전략", "타임머신", "비트코인")))
check("첫 화면 보안 헤더 (다른 사이트에 못 끼움·검색 제외)", "frame-ancestors 'none'" in b.headers["Content-Security-Policy"] and "noindex" in b.headers["X-Robots-Tag"])
st, r = b.get("/web/")
check("로그인 없이 다음 화면 → 로그인으로 돌려보냄", st == 302 and b.headers["Location"] == "/")
files = [f.name for f in web.website().iterdir()]
check("로그인 없이 화면 파일 → 401", all(b.get("/web/" + f)[0] in (401, 404) for f in files if f != "login.js") and b.get("/web/login.js")[0] == 200)
GETS = ["/me", "/account", "/performance", "/trades", "/notifications", "/backtest/options", "/candles?coin=BTC", "/quotes", "/signals?coin=BTC&strategy=S2&dir=tp"]
POSTS = ["/backtest", "/indicators", "/password", "/browsers/remove", "/logout"]
check("로그인 없이 모든 자료 → 401", all(b.get("/api/web" + p)[0] == 401 for p in GETS) and all(b.post("/api/web" + p)[0] == 401 for p in POSTS))

# ───────── 로그인과 승인 ─────────
check("X-CRS 헤더 없는 로그인 → 403", b.call("POST", "/api/web/login", {"login_id": "minsu", "password": PW}, xcrs=False)[0] == 403)
st, r = b.login("minsu", "wrong-pass-1")
st2, r2 = b.login("nobody", "wrong-pass-1")
check("틀린 비밀번호·없는 아이디 → 같은 안내", st == st2 == 401 and r == r2 and not b.ck)
st, r = b.login("minsu")
check("처음 보는 브라우저 → 승인 대기 (세션 없음)", st == 200 and r["status"] == "pending" and "crs_w" not in b.ck and b.get("/api/web/me")[0] == 401)
msg = json.dumps(SENT[-1][1], ensure_ascii=False)
check("관리자 텔레그램에 승인·거절 버튼", "wa:" in msg and "wr:" in msg and "윈도우 크롬" in msg and PW not in msg)
check("승인 전에는 계속 대기", b.post("/api/web/login/wait")[1]["status"] == "pending")
check("다른 브라우저가 기다림을 가로챌 수 없음", Browser().post("/api/web/login/wait")[1]["status"] == "expired")
bid = re.findall(r'"wa:([^"]+)"', json.dumps(SENT))[-1]
api.tg_handle({"callback_query": {"id": "1", "data": "wa:" + bid, "message": {"chat": {"id": 12345}, "message_id": 1, "text": ""}}})
check("관리자 아닌 채팅의 승인은 무시", b.post("/api/web/login/wait")[1]["status"] == "pending")
press("wa")
check("승인되면 자동으로 들어감", b.post("/api/web/login/wait")[1]["status"] == "ok" and b.get("/api/web/me")[1]["nickname"] == "민수")
check("쿠키: 스크립트가 못 읽고 HTTPS·같은 사이트만", all(all(x in c for x in ("HttpOnly", "Secure", "SameSite=Strict")) for c in b.raw))
check("DB 에 쿠키 값이 그대로 없음", not any(v.encode() in f.read_bytes() for f in (TMP / "api").glob("crs.db*") for v in b.ck.values()))
st, r = b.get("/web/")
check("로그인 뒤 다음 화면", st == 200 and "전략 테스터" in r and b.get("/")[0] == 302 and all(b.get("/web/" + f)[0] == 200 for f in files if f not in ("login.html", "index.html")))
check("화면 폴더 밖 파일은 못 봄", all(b.get("/web/" + p)[0] in (400, 404) for p in ("../webapp/app.js", "..%2f..%2ftools%2fcrs_web.py", "..", "login.html", "a/b.js")))
b.post("/api/web/logout")
check("로그아웃", b.get("/api/web/me")[0] == 401 and b.get("/web/")[0] == 302)
n = len(SENT)
check("승인된 브라우저는 다음부터 바로", b.login("minsu")[1]["status"] == "ok" and len(SENT) == n)
b2 = Browser("Mozilla/5.0 (Linux; Android 15) Chrome/140.0 Mobile Safari/537.36")
n = len(SENT)
st, r = b2.login("minsu")
msg = json.dumps(SENT[-1:], ensure_ascii=False)
check("한 번 승인받은 계정: 다른 PC·브라우저도 승인 없이 바로", st == 200 and r["status"] == "ok" and b2.get("/api/web/me")[1]["nickname"] == "민수"
      and len(b.get("/api/web/me")[1]["browsers"]) == 2 and b.get("/api/web/me")[0] == 200)
check("관리자에게는 새 브라우저 알림만 (버튼 없음)", len(SENT) == n + 1 and "새 브라우저" in msg and "wa:" not in msg and "안드로이드" in msg and PW not in msg)
c = Browser()
c.login("younghee"); press("wr")
check("승인받은 적 없는 계정은 그대로 승인 필요 · 거절하면 못 들어감", c.post("/api/web/login/wait")[1]["status"] == "denied" and c.get("/api/web/me")[0] == 401
      and c.login("younghee")[1]["status"] == "pending")
api.q("UPDATE web_browsers SET ticket_until=? WHERE status='pending'", (time.time() - 1,)); press("wa")
check("늦게 승인되면 다시 로그인해야 함", c.post("/api/web/login/wait")[1]["status"] == "expired" and c.login("younghee")[1]["status"] == "ok")
x = Browser(); x.ck = {"crs_b": b.ck["crs_b"]}
check("브라우저 등록만으로는 못 들어감 (비밀번호 필요)", x.get("/api/web/me")[0] == 401 and x.post("/api/web/login/wait")[1]["status"] == "expired")

# ───────── 매매는 어떤 길로도 안 됨 ─────────
(api.BOTS / "live-u1" / "config.json").write_text(json.dumps({"env": "demo", "accounts": [{"name": "U1", "preset": "S2", "dir": "tp", "coins": {"BTC": 300}}]}), encoding="utf-8")
before = {p.name: p.read_bytes() for p in (api.BOTS / "live-u1").iterdir()}
tries = [("POST", "/api/bot", {"action": "start"}), ("POST", "/api/bot", {"action": "stop", "password": PW}), ("POST", "/api/settings", {"coins": {"BTC": 50}}),
         ("POST", "/api/confirm/challenge", {}), ("GET", "/api/me", None), ("GET", "/api/account", None), ("GET", "/app/", None)]
check("웹 로그인으로 앱(매매) 주소를 부르면 401", all(b.call(*t)[0] == 401 for t in tries)
      and all(b.call(*t, headers={"Authorization": "Bearer " + b.ck["crs_w"]})[0] == 401 for t in tries))
check("웹 주소에는 매매·설정 기능이 없음 → 404", all(b.post("/api/web" + p, {"action": "start"})[0] == 404 for p in ("/bot", "/settings", "/start", "/stop", "/order", "/confirm/challenge")))
src = (Path(web.__file__)).read_text(encoding="utf-8")
check("웹 코드에 주문·시작 함수 호출이 없음", not re.search(r"run_trader|enter_long|enter_short|exit_long|exit_short|bot_action|save_settings|market_", src))

# ───────── 내 매매 ─────────
want = ledger("live-u1", {"BTC": 300, "ETH": 200}, "S2", "tp", 500)
st, r = b.get("/api/web/trades")
got = sorted((t["coin"], t["side"], t["pnl_pct"]) for t in r["trades"] if not t["open"])
check(f"내 매매 {len(want)}건: 봇 장부와 수익률이 같음", st == 200 and len(want) > 3 and got == sorted(want) and {1, -1} == {t[1] for t in want})
S = api.BOTS / "live-u1"
L = lambda steps, **kw: {"log": [{"bar": 1700000000 + i * 14400, "target": 0, "close": 1, "steps": x} for i, x in enumerate(steps)], "usdt": "0", "pos": 0, **kw}
w = lambda f, slot: (S / f).write_text(json.dumps({"accounts": {"U1": {"preset": "S2", "slots": {"BTC": slot}}}}), encoding="utf-8")
w("state.json", L([[buy(0.01, "BTC", 30000, 300)], ["[dry_run] 현물 시장가 매도 0.01 BTC (보내지 않음)"]], pos=1))
r = b.get("/api/web/trades")[1]
check("보유 중인 매매 · 시험 모드 기록은 빼고", len(r["trades"]) == 1 and r["trades"][0]["open"] and r["trades"][0]["in"] == 30000 and r["summary"]["closed"] == 0)
w("state-20261201-120000.json", L([[buy(0.01, "BTC", 30000, 300)]], usdt="330"))
r = b.get("/api/web/trades")[1]
check("정리하고 끈 예전 장부도 이어서", r["summary"]["closed"] == 1 and [t for t in r["trades"] if not t["open"]][0]["pnl_pct"] == 10 and r["summary"]["open"] == 1)
w("state.json", L([[short(0.01, "BTC", 30000, 300)], ["⚠️ 선물 숏이 강제 청산돼 있었습니다 · 현물로 5.00 USDT 회수 (실현손익 -294.00, 펀딩비 -1.00, 수수료 +0.00 USDT)"]]))
t = b.get("/api/web/trades")[1]["trades"]
t = [x for x in t if x["side"] == -1][0]
check("숏 강제 청산", t["note"] == "강제 청산" and t["pnl_pct"] == -98.33 and t["out"] is None)
(S / "state-20261201-120000.json").unlink()
ledger("live-u1", {"BTC": 300, "ETH": 200}, "S2", "tp", 500)
web._cache.clear()
st, r = b.get("/api/web/account")
check("내 계좌", st == 200 and all(s["equity"] for s in r["slots"]) and {s["coin"] for s in r["slots"]} == {"BTC", "ETH"} and r["bot"]["plans"][0]["dir_name"] == "롱·숏 + 익절" and not r.get("error"))
check("내 계좌에 API 키·설정 원본이 없음", not re.search(r"api_key|secret|enc", json.dumps(r)))
st, r = b.get("/api/web/performance")
check("내 실제 수익률", st == 200 and r["points"] > 100 and r["monthly"])

# ───────── 남의 것은 못 봄 ─────────
check("다른 사람에게는 자기 봇만", [s["id"] for s in c.get("/api/web/me")[1]["sources"]] == ["app"] and c.get("/api/web/trades")[1]["trades"] == [])
ledger("live-testnet", {"BTC": 1000}, "MD", "both", 300)
check("앱 밖 봇은 주인만", all(x.get("/api/web/trades?src=" + s)[0] == 404 for x in (b, c) for s in ("live-testnet", "live-u1", "../live-u1", "live")))

# ───────── 시험 ─────────
Q = {"coin": "BTC", "strategy": "S2", "dir": "tp", "start": "2023-01-01", "end": "2025-01-01", "capital": 1000}
st, r = b.post("/api/web/backtest", Q)
check("시험 (기본 조건)", st == 200 and len(r["recent"]) <= 30 and r["tuned"] is False)
st, sg = b.get("/api/web/signals?coin=BTC&strategy=S2&dir=tp")
full = bt.run("BTC", "S2", "tp", None, None, days=5000, all_trades=True)
check("그래프 전략 매매 지점: 처음부터 전부 (일반 계정도), 조건 값은 없음", st == 200 and sg["trades"] == len(sg["recent"]) == full["trades"] > 0
      and sg["recent"] == full["recent"] and set(sg) == {"coin", "strategy", "dir", "trades", "open", "recent"})
check("그래프 전략 매매 지점: 이상한 값 → 400", all(b.get("/api/web/signals?" + q)[0] == 400 for q in ("coin=NOPE&strategy=S2&dir=tp", "coin=BTC&strategy=X&dir=tp", "coin=BTC&strategy=S2&dir=up", "")))
check("일반 계정: 조건 바꾸기·지표 → 403, 조건 값도 안 보임", b.post("/api/web/backtest", dict(Q, params={"level50": 40}))[0] == 403
      and b.post("/api/web/indicators", {"coin": "BTC", "strategy": "A"})[0] == 403 and "tune" not in b.get("/api/web/backtest/options")[1])
api.tg_handle({"message": {"chat": {"id": 12345}, "text": "/owner 1"}})
check("관리자 아닌 채팅의 /owner 무시", not b.get("/api/web/me")[1]["owner"])
api.tg_handle({"message": {"chat": {"id": 999}, "text": "/owner 1"}})
me = b.get("/api/web/me")[1]
check("/owner 로 켜면: 조건 바꾸기 + 앱 밖 봇 보기", me["owner"] and [s["id"] for s in me["sources"]] == ["app", "live-testnet"] and "tune" in b.get("/api/web/backtest/options")[1])
check("주인: 앱 밖 봇 매매 보기 (다른 사람 봇은 안 됨)", b.get("/api/web/trades?src=live-testnet")[1]["trades"] and b.get("/api/web/trades?src=live-u2")[0] == 404)
st, r1 = b.post("/api/web/backtest", dict(Q, params={"level50": 40}))
st2, r0 = b.post("/api/web/backtest", Q)
check("조건을 바꾸면 결과가 달라지고, 기본은 그대로", st == st2 == 200 and r1["tuned"] and r1["return_pct"] != r0["return_pct"] and r0["return_pct"] == r["return_pct"] and len(r0["recent"]) == r0["trades"])
check("이상한 조건 값 → 400", all(b.post("/api/web/backtest", dict(Q, params=p))[0] == 400 for p in ({"level50": 9999}, {"nope": 1}, {"maLen": 1.5}, {"maLen": "50"}, {"macdFast": 40, "macdSlow": 20}, [1])))
st, r = b.post("/api/web/indicators", {"coin": "BTC", "strategy": "S2", "from": time.time() - 30 * 86400})
check("그래프 지표 (주인)", st == 200 and len(r["rows"]) > 100 and r["level"] == 50 and len(r["rows"][0]) == 5)
d4, dd = (b.get(f"/api/web/candles?coin=BTC&tf={x}&from=1700000000&to=1705000000")[1]["rows"] for x in ("4h", "1d"))
k = [r for r in d4 if dd[5][0] <= r[0] < dd[5][0] + 86400]
check("일봉 = 4시간봉 6개를 묶은 값", len(k) == 6 and dd[5][1:] == [k[0][1], max(r[2] for r in k), min(r[3] for r in k), k[-1][4]])
check("이상한 코인·시간봉 → 400", b.get("/api/web/candles?coin=NOPE")[0] == 400 and b.get("/api/web/candles?coin=BTC&tf=1m")[0] == 400 and b.get("/api/web/candles?coin=BTC&from=abc")[0] == 400)
check("봇 설정은 시험해도 그대로", json.loads((S / "config.json").read_text(encoding="utf-8"))["accounts"][0]["preset"] == "S2" and not (S / "STOP").exists())

# ───────── 접속 끊기 ─────────
check("비밀번호 변경: 지금 비밀번호가 틀리면 400", b.post("/api/web/password", {"old": "x", "new": "new-pass-22"})[0] == 400)
NEW = secrets.token_urlsafe(9)
check("비밀번호 변경 → 이 브라우저만 유지", b.post("/api/web/password", {"old": PW, "new": NEW})[0] == 200 and b.get("/api/web/me")[0] == 200 and b2.get("/api/web/me")[0] == 401)
bid2 = [x["id"] for x in b.get("/api/web/me")[1]["browsers"] if not x["here"]][0]
b.post("/api/web/browsers/remove", {"id": bid2})
check("브라우저 해제 → 그 브라우저는 끊기고, 다시 로그인하면 (승인받은 계정이라) 바로", b2.get("/api/web/me")[0] == 401
      and bid2 not in [x["id"] for x in b.get("/api/web/me")[1]["browsers"]] and b2.login("minsu", NEW)[1]["status"] == "ok")
mine = [x["id"] for x in b.get("/api/web/me")[1]["browsers"]][0]
c.post("/api/web/browsers/remove", {"id": mine})
check("남의 브라우저는 해제 못 함", b.get("/api/web/me")[0] == 200)
api.tg_handle({"message": {"chat": {"id": 999}, "text": "/reset minsu"}})
check("/reset → 웹도 바로 끊김", b.get("/api/web/me")[0] == 401)
tmp_pw = json.dumps(SENT[-1][1], ensure_ascii=False).split("임시 비밀번호: <code>")[1].split("</code>")[0]
b.login("minsu", tmp_pw)
check("임시 비밀번호로 들어오면 새로 정하기 전까지 다른 화면 막힘", b.get("/api/web/me")[1]["must_change_pw"] and b.get("/api/web/trades")[1].get("code") == "must_change_pw")
check("새 비밀번호 정하기", b.post("/api/web/password", {"new": PW})[0] == 200 and b.get("/api/web/trades")[0] == 200)
api.tg_handle({"message": {"chat": {"id": 999}, "text": "/disable 2"}})
check("/disable → 웹도 바로 끊기고 다시 못 들어옴", c.get("/api/web/me")[0] == 401 and c.login("younghee")[0] == 403)
api.q("UPDATE web_sessions SET expires=?", (time.time() - 1,))
check("12시간 지나면 다시 로그인", b.get("/api/web/me")[0] == 401)
api.PW_FAILS.clear(); api.FAILS.clear()
z, codes = Browser(), []
th = [threading.Thread(target=lambda: codes.append(Browser().login("minsu", "wrong-pass-1")[0])) for _ in range(12)]
[x.start() for x in th]; [x.join() for x in th]
check("동시에 여러 번 틀려도 5번까지만 확인, 그 뒤 잠금", codes.count(401) == 5 and codes.count(429) == 7 and z.login("minsu")[0] == 429)
check("이 모든 동안 바이낸스로 주문을 보낸 적 없음", ORDERS == [])
srv.shutdown()
print(f"\n{sum(OK)}/{len(OK)} 통과  (임시 폴더 {TMP})")
sys.exit(0 if all(OK) else 1)
