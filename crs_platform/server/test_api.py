"""crs_api.py 시험 (네트워크·바이낸스·텔레그램 없이, 임시 폴더에서).  python server/test_api.py"""
import base64
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="crs_api_test_"))
os.environ.update(CRS_API_HOME=str(TMP / "api"), CRS_BOTS_HOME=str(TMP / "bots"), CRS_NO_SYSTEMD="1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import crs_api as api  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402

KEY, SECRET = "K" * 64, "S" * 64
SENT = []
api.tg_call = lambda method, params, timeout=20: SENT.append((method, params)) or {"ok": True, "result": []}
api.verify_binance_key = lambda k, s, env: "777000111" if k == KEY else (_ for _ in ()).throw(ValueError("바이낸스가 키를 거절했습니다"))


class FakeBn:
    def sync_time(self): pass
    def req(self, *a, **k): return {"balances": [{"asset": "USDT", "free": "500", "locked": "0"}, {"asset": "BNB", "free": "1", "locked": "0"}]}
    def fut_available(self): return 0
    def spot_price(self, s): return api.crs_crypto and __import__("decimal").Decimal("100")


api.binance_client = lambda k, s, env: FakeBn()


def fake_trader(u, *args, timeout=180):
    p = api.folder_path(u)
    if args[0] == "start":
        (p / "state.json").write_text(json.dumps({"accounts": {"U1": {"slots": {"BTC": {"capital": "100", "usdt": "100", "qty": "0", "pos": 0}}}}}))
    return 0, "ok"


api.run_trader = fake_trader
api.write_private(api.TG_PATH, json.dumps({"token": "x", "admin_chat": "999", "bot_username": "crsbot"}))
api.init_db()
srv = api.ThreadingHTTPServer(("127.0.0.1", 0), api.H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


def call(method, path, body=None, token=None, xcrs=True):
    h = {"Content-Type": "application/json"}
    if xcrs:
        h["X-CRS"] = "1"
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if r.headers.get_content_type() == "application/json" else raw.decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def b64(x):
    return base64.b64encode(x).decode()


def device():
    k = ec.generate_private_key(ec.SECP256R1())
    pub = k.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return k, b64(pub)


def login(dev_id, k):
    st, ch = call("POST", "/api/login/challenge", {"device_id": dev_id})
    sig = k.sign(ch["message"].encode(), ec.ECDSA(hashes.SHA256()))
    return call("POST", "/api/login", {"device_id": dev_id, "nonce": ch["nonce"], "signature": b64(sig)})


OK = []


def check(name, cond):
    print(("✓ " if cond else "✗ ") + name)
    OK.append(bool(cond))


check("로그인 없이 /api/me → 401", call("GET", "/api/me")[0] == 401)
check("로그인 없이 앱 화면 → 401", call("GET", "/app/")[0] == 401)
k1, pub1 = device()
signup = {"invite": "AAAA-BBBB", "login_id": "chulsoo", "password": "pass-word-1", "nickname": "철수", "env": "demo", "api_key": KEY, "api_secret": SECRET, "device_pubkey": pub1, "device_name": "갤럭시"}
check("없는 초대 코드 → 403", call("POST", "/api/signup", signup)[0] == 403)
# 초대 코드 요청 → 관리자 텔레그램 [코드 발급]
st, r = call("POST", "/api/invite/request", {"name": "철수"})
check("코드 요청 → 관리자에게 버튼", st == 200 and "iv:" in json.dumps(SENT[-1][1]))
rid = json.dumps(SENT[-1][1]).split("iv:")[1].split('"')[0]
api.tg_handle({"callback_query": {"id": "9", "data": "iv:" + rid, "message": {"chat": {"id": 999}, "message_id": 5, "text": "요청"}}})
code = api.q("SELECT code FROM invites WHERE memo='철수'", one=True)[0]
check("[코드 발급] → 초대 코드 생성", bool(code) and code in json.dumps(SENT[-1][1], ensure_ascii=False))
check("같은 요청 두 번 발급 안 됨", "이미 처리됨" in api.answer_invite_request(rid, True))
for _ in range(3):
    call("POST", "/api/invite/request", {"name": "도배"})
check("코드 요청 횟수 제한 → 429", call("POST", "/api/invite/request", {"name": "도배"})[0] == 429)
check("precheck: 짧은 아이디 → 400", call("POST", "/api/signup/precheck", {"invite": code, "login_id": "ab", "password": "pass-word-1"})[0] == 400)
check("precheck: 짧은 비밀번호 → 400", call("POST", "/api/signup/precheck", {"invite": code, "login_id": "chulsoo", "password": "123"})[0] == 400)
check("precheck: 틀린 코드 → 403", call("POST", "/api/signup/precheck", {"invite": "ZZZZ-ZZZZ", "login_id": "chulsoo", "password": "pass-word-1"})[0] == 403)
check("precheck 통과", call("POST", "/api/signup/precheck", {"invite": code, "login_id": "ChulSoo", "password": "pass-word-1"}) == (200, {"ok": True, "login_id": "chulsoo"}))
check("X-CRS 헤더 없는 POST → 403", call("POST", "/api/signup", dict(signup, invite=code), xcrs=False)[0] == 403)
check("잘못된 바이낸스 키 → 400", call("POST", "/api/signup", dict(signup, invite=code, api_key="Z" * 64))[0] == 400)
st, r = call("POST", "/api/signup", dict(signup, invite=code))
check("가입 신청 → 승인 대기", st == 200 and r["status"] == "pending")
dev1 = r["device_id"]
check("관리자에게 승인 버튼 메시지", any(m == "sendMessage" and "ap:" + dev1 in json.dumps(p) for m, p in SENT))
check("같은 초대 코드 다시 → 403", call("POST", "/api/signup", dict(signup, invite=code))[0] == 403)
st, r = login(dev1, k1)
check("승인 전 로그인 → 403 pending", st == 403 and r.get("status") == "pending")
api.tg_handle({"callback_query": {"id": "1", "data": "ap:" + dev1, "message": {"chat": {"id": 12345}, "message_id": 1, "text": ""}}})
check("관리자 아닌 채팅의 승인 버튼은 무시", api.q("SELECT status FROM devices WHERE id=?", (dev1,), one=True)[0] == "pending")
api.tg_handle({"callback_query": {"id": "2", "data": "ap:" + dev1, "message": {"chat": {"id": 999}, "message_id": 1, "text": ""}}})
check("관리자 승인", api.q("SELECT status FROM devices WHERE id=?", (dev1,), one=True)[0] == "active")
k_bad, _ = device()
check("다른 기기 키로 서명 → 401", login(dev1, k_bad)[0] == 401)
st, ch = call("POST", "/api/login/challenge", {"device_id": dev1})
sig = b64(k1.sign(ch["message"].encode(), ec.ECDSA(hashes.SHA256())))
call("POST", "/api/login", {"device_id": dev1, "nonce": ch["nonce"], "signature": sig})
check("같은 서명 재사용 → 401", call("POST", "/api/login", {"device_id": dev1, "nonce": ch["nonce"], "signature": sig})[0] == 401)
st, r = login(dev1, k1)
check("승인 뒤 로그인 → 토큰", st == 200 and r.get("token"))
tok = r["token"]
r_login = r
st, me = call("GET", "/api/me", token=tok)
check("/api/me", st == 200 and me["uid"] == "777000111" and me["nickname"] == "철수")
conf_p = TMP / "bots" / "live-u1" / "config.json"
raw = conf_p.read_text(encoding="utf-8")
check("봇 설정 파일에 키가 평문으로 없음", KEY not in raw and SECRET not in raw and "api_key_enc" in raw)
check("암호문 복호화", api.crs_crypto.decrypt(json.loads(raw)["accounts"][0]["api_key_enc"]) == KEY)
check("DB 에 키가 평문으로 없음", KEY.encode() not in (TMP / "api" / "crs.db").read_bytes())
check("앱 화면 (로그인 뒤) → 200", call("GET", "/app/", token=tok)[0] == 200)
check("폴더 밖 파일 요청 막음", call("GET", "/app/../../tools/crs_api.py", token=tok)[0] in (400, 401, 404))
check("허용 안 된 코인 → 400", call("POST", "/api/settings", {"coins": {"PEPE": 50}}, token=tok)[0] == 400)
check("너무 작은 금액 → 400", call("POST", "/api/settings", {"coins": {"BTC": 5}}, token=tok)[0] == 400)
plan = {"coin": "SOL", "strategy": "A", "dir": "tp", "amount": 50}
check("조건: 없는 전략 → 400", call("POST", "/api/settings", {"plan": dict(plan, strategy="X")}, token=tok)[0] == 400)
check("조건: 없는 방향 → 400", call("POST", "/api/settings", {"plan": dict(plan, dir="x")}, token=tok)[0] == 400)
check("조건: 10 USDT 미만 → 400", call("POST", "/api/settings", {"plan": dict(plan, amount=5)}, token=tok)[0] == 400)
st, r = call("POST", "/api/settings", {"plan": plan}, token=tok)
_acc = json.loads((TMP / "bots" / "live-u1" / "config.json").read_text(encoding="utf-8"))["accounts"][0]
check("타임머신 조건 저장 (코인·전략·방향·금액)", st == 200 and r["coins"] == {"SOL": 50.0} and r["strategy"] == "A" and r["dir"] == "tp"
      and _acc["preset"] == "A" and _acc["dir"] == "tp" and r["dir_name"] == "롱·숏 + 익절")
st, r = call("POST", "/api/settings", {"coins": {"BTC": 100, "ETH": 50}}, token=tok)
check("코인별 금액 저장", st == 200 and r["coins"] == {"BTC": 100.0, "ETH": 50.0} and r["strategy"] == "A")
st, r = call("POST", "/api/bot", {"action": "start"}, token=tok)
check("봇 시작", st == 200 and r["started"])
check("시작 뒤 금액 변경 → 409", call("POST", "/api/settings", {"coins": {"BTC": 10}}, token=tok)[0] == 409)
def confirm_sig(k=k1, tk=tok):   # 앱이 지문으로 하는 것: 서버가 준 값을 기기 키로 서명
    st, ch = call("POST", "/api/confirm/challenge", {}, token=tk)
    return {"nonce": ch["nonce"], "signature": b64(k.sign(ch["message"].encode(), ec.ECDSA(hashes.SHA256())))}
check("일시정지: 재확인 없으면 400", call("POST", "/api/bot", {"action": "pause"}, token=tok)[0] == 400 and not (TMP / "bots" / "live-u1" / "STOP").exists())
check("일시정지: 틀린 비밀번호 → 400 (로그아웃 안 됨)", call("POST", "/api/bot", {"action": "pause", "password": "wrong-pw-1"}, token=tok)[0] == 400)
_c = confirm_sig()
check("일시정지: 다른 기기 키 서명 → 400", call("POST", "/api/bot", dict(_c, action="pause", signature=b64(device()[0].sign(b"x", ec.ECDSA(hashes.SHA256())))), token=tok)[0] == 400)
check("일시정지: 쓴 확인값 재사용 불가", call("POST", "/api/bot", dict(_c, action="pause"), token=tok)[0] == 400)
_c = confirm_sig()
_ch = call("POST", "/api/login/challenge", {"device_id": dev1})[1]
check("로그인 서명으로 재확인 불가", call("POST", "/api/bot", {"action": "pause", "nonce": _c["nonce"],
      "signature": b64(k1.sign(_ch["message"].encode(), ec.ECDSA(hashes.SHA256())))}, token=tok)[0] == 400)
st, r = call("POST", "/api/bot", dict(confirm_sig(), action="pause"), token=tok)
check("일시정지 (지문 서명) → STOP 파일", r["paused"] and (TMP / "bots" / "live-u1" / "STOP").exists())
st, r = call("POST", "/api/bot", {"action": "resume"}, token=tok)
check("재개", not r["paused"])
# 봇 알림 → 알림함 → 앱이 가져감 (오류만 관리자 텔레그램에도)
os.environ["LIVE_HOME"] = str(TMP / "bots" / "live-u1")
import live_trader as lt  # noqa: E402
TG_SENT = []
lt.pt.tg_call = lambda token, method, params: TG_SENT.append(params) or {"ok": True}
lt.OPT["user"] = {"id": 1, "name": "철수"}
lt.send("<b>🟢 매수</b> · BTC\n현물 매수 체결 0.001 BTC &amp; 끝")
__import__("time").sleep(0.05); t_mid = __import__("time").time(); __import__("time").sleep(0.05)
lt.send("⛔ BTC: 처리 중 오류 → 이 슬롯을 멈춥니다")
st, r = call("GET", "/api/notifications", token=tok)
check("알림함: 최근 것부터, HTML 태그 없음", st == 200 and len(r["items"]) == 2 and r["items"][0]["level"] == "error"
      and r["items"][1]["title"] == "🟢 매수 · BTC" and "&amp;" not in r["items"][1]["text"] and r["next_check"] > r["server_time"])
check("알림함: since 이후 것만", [i["level"] for i in call("GET", f"/api/notifications?since={t_mid}", token=tok)[1]["items"]] == ["error"])
ntok = r_login["notify_token"]
st, r = call("GET", "/api/notifications", None, None)
check("알림함: 토큰 없으면 401", st == 401)
req = urllib.request.Request(BASE + "/api/notifications", headers={"X-Notify": ntok})
with urllib.request.urlopen(req) as rr:
    check("알림 전용 토큰으로 알림함 읽기", len(json.loads(rr.read())["items"]) == 2)
req = urllib.request.Request(BASE + "/api/me", headers={"X-Notify": ntok})
try:
    urllib.request.urlopen(req)
    check("알림 토큰으로 다른 API 불가", False)
except urllib.error.HTTPError as e:
    check("알림 토큰으로 다른 API 불가", e.code == 401)
# 앱을 보는 중(보는 중 신호) 이전 알림은 폰 알림(알림 토큰)에서 빠지고, 앱 안의 알림함에는 그대로
check("보는 중 신호", call("POST", "/api/notifications/seen", {}, token=tok)[0] == 200)
with urllib.request.urlopen(urllib.request.Request(BASE + "/api/notifications", headers={"X-Notify": ntok})) as rr:
    check("폰 알림: 앱에서 본 알림은 다시 안 띄움", json.loads(rr.read())["items"] == [])
check("앱 알림함엔 그대로", len(call("GET", "/api/notifications", token=tok)[1]["items"]) == 2)
__import__("time").sleep(0.05); lt.send("🟢 매수 · ETH 나중 알림")
with urllib.request.urlopen(urllib.request.Request(BASE + "/api/notifications", headers={"X-Notify": ntok})) as rr:
    check("폰 알림: 앱을 떠난 뒤 생긴 알림은 띄움", [i["title"] for i in json.loads(rr.read())["items"]] == ["🟢 매수 · ETH 나중 알림"])
check("오류만 관리자 텔레그램으로", len(TG_SENT) == 1 and TG_SENT[0]["chat_id"] == "999" and "철수" in TG_SENT[0]["text"])
st, acc = call("GET", "/api/account", token=tok)
check("내 계좌 (USDT 만, BNB 제외)", st == 200 and [b["asset"] for b in acc["spot"]] == ["USDT"] and acc["slots"][0]["coin"] == "BTC")
check("정리: 재확인 없으면 400", call("POST", "/api/bot", {"action": "stop"}, token=tok)[0] == 400)
# 다음 매도 후 종료: 가진 게 있으면 예약 → 봇이 판 뒤 EXITED → 서버가 마무리
_bot = TMP / "bots" / "live-u1"
_st = json.loads((_bot / "state.json").read_text()); _st["accounts"]["U1"]["slots"]["BTC"]["pos"] = 1
(_bot / "state.json").write_text(json.dumps(_st))
(_bot / "STOP").write_text("x")
st, r = call("POST", "/api/bot", {"action": "stop", "mode": "after_sell", "password": "pass-word-1"}, token=tok)
check("다음 매도 후 종료 예약 (비밀번호) → 일시정지는 풀림", st == 200 and r["started"] and r["exit_after"] and not r["paused"]
      and r["label"] == "매도 후 종료 예정" and (_bot / "EXIT_AFTER").exists())
st, r = call("POST", "/api/bot", {"action": "cancel_exit"}, token=tok)
check("종료 예약 취소", st == 200 and r["started"] and not r["exit_after"])
call("POST", "/api/bot", {"action": "stop", "mode": "after_sell", "password": "pass-word-1"}, token=tok)
(_bot / "EXITED").write_text("x")
st, r = call("GET", "/api/bot", token=tok)
check("봇이 매도 후 끝내면 서버가 마무리 (다시 시작 가능)", st == 200 and not r["started"] and not (_bot / "EXIT_AFTER").exists() and not (_bot / "EXITED").exists())
check("마무리한 장부는 보관", any(_bot.glob("state-*.json")))
call("POST", "/api/bot", {"action": "start"}, token=tok)
st, r = call("POST", "/api/bot", {"action": "stop", "mode": "after_sell", "password": "pass-word-1"}, token=tok)
check("가진 게 없으면 '다음 매도 후'도 바로 종료", st == 200 and not r["started"])
call("POST", "/api/bot", {"action": "start"}, token=tok)
st, r = call("POST", "/api/bot", dict(confirm_sig(), action="stop", mode="now"), token=tok)
check("지금 바로 정리하고 끄기 → 다시 시작 가능 상태", st == 200 and not r["started"])
check("DB 에 비밀번호 평문 없음", b"pass-word-1" not in (TMP / "api" / "crs.db").read_bytes())
code2 = api.make_invite("중복")
check("같은 바이낸스 계정 재가입 → 409", call("POST", "/api/signup", dict(signup, invite=code2, login_id="other1"))[0] == 409)
check("precheck: 있는 아이디 → 409", call("POST", "/api/signup/precheck", {"invite": code2, "login_id": "chulsoo", "password": "pass-word-1"})[0] == 409)
k2, pub2 = device()
pl = {"login_id": "chulsoo", "password": "wrong-pass", "device_pubkey": pub2, "device_name": "새폰"}
check("틀린 비밀번호 → 401", call("POST", "/api/login/password", pl)[0] == 401)
st, r = call("POST", "/api/login/password", dict(pl, password="pass-word-1"))
check("비밀번호 로그인 → 새 기기 승인 대기", st == 200 and r["status"] == "pending" and "ap:" + r["device_id"] in json.dumps(SENT[-1][1]))
dev2 = r["device_id"]
check("새 기기는 승인 전 로그인 불가", login(dev2, k2)[0] == 403)
check("승인 요청에 '예전 폰 해제' 경고", "예전 폰은 해제" in json.dumps(SENT[-1][1], ensure_ascii=False))
res = api.approve_device(dev2, True)
st, r2 = login(dev2, k2)
check("새 기기 승인 뒤 지문 로그인", st == 200)
check("폰 바꾸기: 예전 폰 해제 (세션 끊김·지문 로그인 불가)", "1대 해제" in res
      and call("GET", "/api/me", token=tok)[0] == 401 and login(dev1, k1)[0] == 403)
st, r = call("POST", "/api/password", {"old": "nope", "new": "new-pass-22"}, token=r2["token"])
check("비밀번호 변경: 지금 비밀번호 틀림 → 400", st == 400)
st, r = call("POST", "/api/password", {"old": "pass-word-1", "new": "new-pass-22"}, token=r2["token"])
check("비밀번호 변경", st == 200 and call("POST", "/api/login/password", dict(pl, password="new-pass-22"))[0] == 200)
# 관리자 /reset → 임시 비밀번호 → 로그인 뒤 새 비밀번호 강제
api.tg_handle({"message": {"chat": {"id": 999}, "text": "/reset 철수"}})
msg = json.dumps(SENT[-1][1], ensure_ascii=False)
tmp_pw = msg.split("임시 비밀번호: <code>")[1].split("</code>")[0]
check("/reset 이름 → 아이디·임시 비밀번호", "chulsoo" in msg and len(tmp_pw) == 9)
check("초기화하면 기존 세션 끊김", call("GET", "/api/me", token=r2["token"])[0] == 401)
check("예전 비밀번호 거절", call("POST", "/api/login/password", dict(pl, password="new-pass-22"))[0] == 401)
st, r = login(dev2, k2)
tok3 = r["token"]
check("초기화 뒤 지문 로그인 → 새 비밀번호 필요 표시", call("GET", "/api/me", token=tok3)[1]["must_change_pw"] is True)
st, r = call("GET", "/api/account", token=tok3)
check("새 비밀번호 정하기 전 다른 화면 막힘", st == 403 and r.get("code") == "must_change_pw")
check("임시 비밀번호로 기기 등록 신청 가능", call("POST", "/api/login/password", dict(pl, password=tmp_pw))[0] == 200)
st, r = call("POST", "/api/password", {"new": "brand-new-33"}, token=tok3)
check("새 비밀번호 정하기 (지금 비밀번호 없이)", st == 200 and call("GET", "/api/me", token=tok3)[1]["must_change_pw"] is False)
check("임시 비밀번호는 더 못 씀", call("POST", "/api/login/password", dict(pl, password=tmp_pw))[0] == 401)
check("/reset 없는 이름", "없습니다" in api.reset_password("없는사람"))
api.q("UPDATE users SET must_change_pw=1, pw_temp_until=? WHERE id=1", (time.time() - 1,))
api.q("UPDATE users SET pw_hash=? WHERE id=1", (api.hash_pw("expired-tmp"),))
check("만료된 임시 비밀번호 → 401", call("POST", "/api/login/password", dict(pl, password="expired-tmp"))[0] == 401)
api.q("UPDATE users SET must_change_pw=0, pw_hash=? WHERE id=1", (api.hash_pw("new-pass-22"),))
api.PW_FAILS.clear(); api.FAILS.clear()
for _ in range(5):
    call("POST", "/api/login/password", pl)
check("5번 틀리면 잠금 → 429", call("POST", "/api/login/password", dict(pl, password="new-pass-22"))[0] == 429)
api.PW_FAILS.clear(); api.FAILS.clear()
api.tg_handle({"message": {"chat": {"id": 999}, "text": "/disable 1"}})
check("접속 막기 → 기존 세션 거절", call("GET", "/api/me", token=tok)[0] in (401, 403))
check("막힌 사용자 로그인 → 403", login(dev1, k1)[0] == 403)
req = urllib.request.Request(BASE + "/api/notifications", headers={"X-Notify": ntok})
try:
    urllib.request.urlopen(req)
    check("막힌 사용자 알림 토큰 거절", False)
except urllib.error.HTTPError as e:
    check("막힌 사용자 알림 토큰 거절", e.code in (401, 403))
api.tg_handle({"message": {"chat": {"id": 999}, "text": "/invite 영희"}})
check("텔레그램 /invite → 코드 발급", "초대 코드" in json.dumps(SENT[-1][1], ensure_ascii=False))

# live_trader 가 암호화된 키를 풀어 쓰는지
lt.CONF = TMP / "bots" / "live-u1" / "config.json"
conf = lt.load_conf()
bn = lt.client(conf["accounts"][0], conf)
check("live_trader: 암호 키 복호화 · 앱 사용자 모드", bn.keys["spot"] == (KEY, SECRET) and lt.OPT["user"]["name"] == "철수"
      and lt.slot_name("U1", "BTC", "MD") == "BTC · MACD 일봉")   # 전략 이름만 (조건은 숨김)
check("live_trader: 조건의 전략·방향 읽음", conf["accounts"][0]["preset"] == "A" and conf["accounts"][0]["dir"] == "tp")
# 방향별 목표 포지션: 롱만이면 숏 없음, 익절은 숏을 일찍 끝냄
_c = [100 + (i % 50) - (i // 200) * 30 + (i // 400) * 70 for i in range(1500)]
_ind = lt.pt.indicators(_c, ts=[1600000000 + i * 14400 for i in range(1500)])
_pl, _pb, _pt = (lt.pt.positions_dir(_ind, "S2", d, _c) for d in ("long", "both", "tp"))
check("방향: 롱만은 숏이 없고, 롱숏은 숏이 있음", -1 not in _pl and -1 in _pb)
check("방향: 익절은 롱숏의 숏을 줄이기만 함", all(t == b or (b == -1 and t == 0) for t, b in zip(_pt, _pb)))

# 내 실제 수익률 (equity.jsonl → 월별·연도별, 다시 시작해도 이어서)
_eq = TMP / "bots" / "live-u1" / "equity.jsonl"
_k = lambda y, m, d: time.mktime((y, m, d, 12, 0, 0, 0, 0, -1))
_eq.write_text("\n".join(json.dumps(x) for x in [
    {"t": _k(2026, 11, 20), "run": 1, "capital": 100, "equity": 100},
    {"t": _k(2026, 11, 30), "run": 1, "capital": 100, "equity": 110},          # 11월 +10%
    {"t": _k(2026, 12, 5), "run": 1, "capital": 100, "equity": 121, "final": True},
    {"t": _k(2026, 12, 6), "run": 2, "capital": 200, "equity": 200},          # 다시 시작 (금액 200)
    {"t": _k(2026, 12, 9), "run": 2, "capital": 200, "equity": 220}]) + "\nbad line\n", encoding="utf-8")
api.set_user_enabled(1, True)
st, r = login(dev2, k2)
st, r = call("GET", "/api/performance", token=r["token"])
check("내 수익률: 월별·연도별 (다시 시작해도 이어서 곱함)", st == 200 and r["monthly"] == [["2026-11", 10.0], ["2026-12", 21.0]]
      and r["yearly"] == [["2026", 33.1]] and r["total_pct"] == 33.1 and r["equity"] == 220)
_eq.unlink()
check("내 수익률: 기록 없으면 빈 값", call("GET", "/api/performance", token=r and login(dev2, k2)[1]["token"])[1]["points"] == 0)

# 수익률 탭 (서버 백테스트)
check("백테스트: 로그인 없이 401", call("GET", "/api/backtest/options")[0] == 401)
api.set_user_enabled(1, True)
st, r = login(dev2, k2)
btok = r["token"]
st, r = call("POST", "/api/backtest", {"coin": "NOPE", "strategy": "MD", "dir": "long", "start": "2024-01-01", "end": "2024-06-30"}, token=btok)
check("백테스트: 없는 코인 → 400", st == 400)
import crs_backtest
if crs_backtest.coins():
    st, r = call("POST", "/api/backtest", {"coin": crs_backtest.coins()[0], "strategy": "MD", "dir": "long", "start": "2023-01-01", "end": "2024-01-01"}, token=btok)
    check("백테스트: 결과 숫자만 (지표·조건 없음)", st == 200 and "return_pct" in r and len(r["curve"]) > 10
          and not any(k in json.dumps(r) for k in ("macd", "crEma", "smma", "cr\"")))
    st, r = call("POST", "/api/backtest", {"coin": crs_backtest.coins()[0], "strategy": "A", "dir": "tp", "start": "2023-01-01", "end": "2024-01-01"}, token=btok)
    check("백테스트: 롱·숏 + 익절 · 연도별·월별", st == 200 and r["tp_applied"] is True and r["yearly"][0][0] == "2023" and r["monthly"][0][0].startswith("2023-"))
check("익절 규칙: 숏이 MA×0.75 이하면 정리하고 원래 숏이 끝날 때까지 대기",
      crs_backtest.apply_tp([0, -1, -1, -1, 0, -1], [100] * 6, [100, 90, 70, 90, 100, 90]) == [0, -1, 0, 0, 0, -1])
srv.shutdown()
print(f"\n{sum(OK)}/{len(OK)} 통과  (임시 폴더 {TMP})")
sys.exit(0 if all(OK) else 1)
