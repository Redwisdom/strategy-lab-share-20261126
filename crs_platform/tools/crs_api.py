"""CRS 앱 서버 API — 초대 코드 가입 · 관리자 승인 · 기기 키 로그인 · API 키 암호화 · 사람별 봇 · 텔레그램

흐름
  1) 관리자가 텔레그램 봇에 /invite 이름  → 1회용 초대 코드 (7일)
  2) 앱: 초대 코드 + 별명 + 바이낸스 API 키 + 기기 공개키(폰 보안 저장소에서 만든 EC P-256)  →  POST /api/signup
     서버: 키로 바이낸스 계정 UID 확인(= 아이디), 키는 암호화해 저장, 관리자 텔레그램에 [승인]/[거절]
  3) 승인되면: 앱이 /api/login/challenge 로 받은 값을 지문으로 풀린 기기 키로 서명  →  /api/login  →  세션 (12시간)
     승인 전·거절·다른 폰은 아무것도 받을 수 없음
  4) 로그인 뒤: 내 계좌, 설정(코인별 금액), 봇 시작·일시정지·재개·정리, 알림함(앱 알림), 앱 업데이트
  웹페이지(PC 브라우저, 보기·분석·시험 전용)는 crs_web.py: 로그인·세션이 따로라 매매 API 를 부를 수 없음

실행
  python3 tools/crs_api.py serve [--port 8080]     (서버에서는 systemd crs-api 서비스가 실행. 앞에 Caddy 가 HTTPS)
  python3 tools/crs_api.py telegram [--from-paper] 관리자(승인·오류) 텔레그램 봇 연결 (paper/telegram.json 의 봇을 그대로 쓰거나 새 토큰)
  python3 tools/crs_api.py invite [메모]           초대 코드 만들기 (텔레그램 /invite 와 같음)
  python3 tools/crs_api.py users                   가입자·기기 목록
데이터: <앱>/api/ (crs.db, master.key, telegram.json, releases/) — git 에 올리지 않음
"""
import argparse
import base64
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crs_crypto  # noqa: E402
import crs_upbit  # noqa: E402
import crs_web  # noqa: E402

APP = crs_crypto.APP
API_HOME = crs_crypto.API_HOME
DB_PATH = API_HOME / "crs.db"
TG_PATH = API_HOME / "telegram.json"
SETTINGS_PATH = API_HOME / "settings.json"
RELEASES = API_HOME / "releases"
WEBAPP = APP / "server" / "webapp"
BOTS = Path(os.environ["CRS_BOTS_HOME"]) if os.environ.get("CRS_BOTS_HOME") else APP   # live-u번호 폴더가 생기는 곳 (시험용으로 바꿀 수 있음)
NO_SYSTEMD = bool(os.environ.get("CRS_NO_SYSTEMD")) or os.name == "nt"   # PC 시험: systemctl 을 부르지 않음

SESSION_TTL = 12 * 3600
NOTIFY_TTL = 90 * 86400   # 알림 전용 토큰: 앱이 백그라운드에서 알림함만 읽음 (로그인할 때마다 새로)
CHALLENGE_TTL = 120
INVITE_TTL = 7 * 86400
DEFAULTS = {"preset": "MD", "dir": "both", "coins": ["BTC", "ETH", "XRP", "SOL", "DOGE", "ADA"], "dry_run": False, "max_users": 10}
CODE_ABC = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 헷갈리는 0/O, 1/I 뺌
DB_LOCK = threading.Lock()


def now():
    return time.time()


def settings():
    s = dict(DEFAULTS)
    if SETTINGS_PATH.exists():
        s.update(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
    return s


def write_private(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def log(msg):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def sha(x):
    return hashlib.sha256(x.encode()).hexdigest()


def new_code(n=8):
    c = "".join(secrets.choice(CODE_ABC) for _ in range(n))
    return c[:4] + "-" + c[4:]


# ───────── 아이디·비밀번호 ─────────
ID_RE = re.compile(r"[a-z0-9_]{4,20}")


def norm_id(x):
    return str(x or "").strip().lower()


def check_id_pw(login_id, pw):
    if not ID_RE.fullmatch(login_id):
        raise HttpError(400, "아이디는 영문 소문자·숫자·_ 4~20자로 정해 주세요")
    if not isinstance(pw, str) or not 8 <= len(pw) <= 64:
        raise HttpError(400, "비밀번호는 8~64자로 정해 주세요")


def hash_pw(pw):
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${h.hex()}"


def verify_pw(pw, stored):
    import hmac
    try:
        _, n, r, p_, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p_), dklen=32)
        return hmac.compare_digest(got.hex(), h)
    except Exception:
        return False


PW_FAILS = {}   # 아이디 → [실패 시각...]  5번 틀리면 15분 잠금


# ───────── DB ─────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT UNIQUE, nickname TEXT, env TEXT, status TEXT,
  api_key_enc TEXT, api_secret_enc TEXT, key_hint TEXT, folder TEXT, notify_chat TEXT,
  created REAL, approved REAL);
CREATE TABLE IF NOT EXISTS devices(
  id TEXT PRIMARY KEY, user_id INTEGER, pubkey TEXT, name TEXT, status TEXT,
  created REAL, approved REAL, last_login REAL);
CREATE TABLE IF NOT EXISTS invites(code TEXT PRIMARY KEY, memo TEXT, created REAL, expires REAL, used_by INTEGER, used_at REAL);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, device_id TEXT, user_id INTEGER, created REAL, expires REAL);
CREATE TABLE IF NOT EXISTS notify_tokens(token_hash TEXT PRIMARY KEY, device_id TEXT, user_id INTEGER, expires REAL);
CREATE TABLE IF NOT EXISTS challenges(nonce TEXT PRIMARY KEY, device_id TEXT, expires REAL);
CREATE TABLE IF NOT EXISTS audit(t REAL, user_id INTEGER, what TEXT);
CREATE TABLE IF NOT EXISTS invite_requests(id TEXT PRIMARY KEY, name TEXT, ip TEXT, created REAL, status TEXT);
CREATE TABLE IF NOT EXISTS transfers(id TEXT PRIMARY KEY, user_id INTEGER, created REAL, state TEXT, data TEXT);
"""


def db():
    API_HOME.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with DB_LOCK, db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        cols = {r[1] for r in c.execute("PRAGMA table_info(users)")}
        for col, typ in (("login_id", "TEXT"), ("pw_hash", "TEXT"), ("must_change_pw", "INTEGER"), ("pw_temp_until", "REAL"), ("is_owner", "INTEGER"),
                         ("upbit_key_enc", "TEXT"), ("upbit_secret_enc", "TEXT"), ("upbit_hint", "TEXT"), ("upbit_2fa", "TEXT"),
                         ("notify_seen", "REAL")):
            if col not in cols:   # 나중에 추가된 칸: 아이디·비밀번호, 임시 비밀번호(관리자 초기화), 주인(웹에서 조건 시험)
                c.execute(f"ALTER TABLE users ADD COLUMN {col} {typ}")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_login ON users(login_id)")
        c.executescript(crs_web.SCHEMA)
    try:
        os.chmod(DB_PATH, 0o600)
    except OSError:
        pass


def q(sql, args=(), one=False):
    with DB_LOCK, db() as c:
        cur = c.execute(sql, args)
        rows = cur.fetchall()
    return (rows[0] if rows else None) if one else rows


def audit(user_id, what):
    q("INSERT INTO audit VALUES(?,?,?)", (now(), user_id, what))


# ───────── 텔레그램 (관리자 승인 · 사용자 알림 연결) ─────────
def tg_conf():
    return json.loads(TG_PATH.read_text(encoding="utf-8")) if TG_PATH.exists() else {}


def tg_call(method, params, timeout=20):
    import urllib.request
    c = tg_conf()
    if not c.get("token"):
        raise RuntimeError("텔레그램 봇이 연결되지 않았습니다 (crs_api.py telegram)")
    data = urllib.parse.urlencode({k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in params.items()}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{c['token']}/{method}", data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def esc(x):
    return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def tg_send(chat, text, buttons=None):
    p = {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"}
    if buttons:
        p["reply_markup"] = {"inline_keyboard": buttons}
    try:
        return tg_call("sendMessage", p)
    except Exception as e:
        log(f"텔레그램 전송 실패: {e}")


def tg_admin(text, buttons=None):
    c = tg_conf()
    if c.get("admin_chat"):
        return tg_send(c["admin_chat"], text, buttons)
    log("관리자 텔레그램 미연결: " + text)


def backtest_mod():
    """수익률 탭 (서버에서만 계산). 처음 쓸 때 불러옴 (지표 계산 코드가 무거움)"""
    import crs_backtest
    return crs_backtest


def user_line(u):
    lid = u["login_id"] if "login_id" in u.keys() else None
    return f"#{u['id']} {esc(u['nickname'])} [{esc(lid or '-')}] (UID {u['uid']}, {u['env']}, {u['status']})"


def request_approval(user, dev, kind):
    old = q("SELECT name FROM devices WHERE user_id=? AND status='active' AND id!=?", (user["id"], dev["id"]))
    warn = ("\n⚠️ 승인하면 예전 폰은 해제됩니다: " + ", ".join(esc(o["name"]) for o in old)) if old else ""
    tg_admin(f"<b>🔔 {kind} 승인 요청</b>\n{user_line(user)}\n기기: {esc(dev['name'])} ({dev['id'][:8]})\n키: {esc(user['key_hint'])}{warn}",
             [[{"text": "✅ 승인", "callback_data": f"ap:{dev['id']}"}, {"text": "❌ 거절", "callback_data": f"rj:{dev['id']}"}]])


def approve_device(dev_id, ok):
    """관리자 버튼 → 기기(와 처음이면 사용자) 승인/거절. 결과 문장을 돌려줌."""
    d = q("SELECT * FROM devices WHERE id=?", (dev_id,), one=True)
    if not d:
        return "이미 없는 요청입니다"
    if d["status"] != "pending":
        return f"이미 처리됨 ({d['status']})"
    u = q("SELECT * FROM users WHERE id=?", (d["user_id"],), one=True)
    if not ok:
        q("UPDATE devices SET status='rejected' WHERE id=?", (dev_id,))
        if u["status"] == "pending":
            q("UPDATE users SET status='rejected', api_key_enc=NULL, api_secret_enc=NULL WHERE id=?", (u["id"],))
        audit(u["id"], f"거절 {dev_id[:8]}")
        return f"❌ 거절: {user_line(u)}"
    if u["status"] in ("rejected", "disabled"):
        q("UPDATE devices SET status='rejected' WHERE id=?", (dev_id,))
        return f"사용자가 {u['status']} 상태라 승인하지 않았습니다"
    q("UPDATE devices SET status='active', approved=? WHERE id=?", (now(), dev_id))
    # 한 사람 = 폰 한 대: 새 폰을 승인하면 예전 폰은 해제 (로그인·알림 모두 끊김). 봇·매매는 그대로
    old = [r["id"] for r in q("SELECT id FROM devices WHERE user_id=? AND status='active' AND id!=?", (u["id"], dev_id))]
    for o in old:
        q("UPDATE devices SET status='replaced' WHERE id=?", (o,))
        q("DELETE FROM sessions WHERE device_id=?", (o,))
        q("DELETE FROM notify_tokens WHERE device_id=?", (o,))
        audit(u["id"], f"예전 기기 해제 {o[:8]}")
    if u["status"] == "pending":
        folder = f"live-u{u['id']}"
        q("UPDATE users SET status='active', approved=?, folder=? WHERE id=?", (now(), folder, u["id"]))
        u = q("SELECT * FROM users WHERE id=?", (u["id"],), one=True)
        write_bot_config(u)
    audit(u["id"], f"승인 {dev_id[:8]}")
    return f"✅ 승인: {user_line(u)}" + (f"\n예전 폰 {len(old)}대 해제" if old else "")


def tg_handle(up):
    c = tg_conf()
    admin = str(c.get("admin_chat", ""))
    cb = up.get("callback_query")
    if cb:
        chat = str(cb["message"]["chat"]["id"])
        if chat != admin:
            return
        kind, _, dev_id = cb.get("data", "").partition(":")
        if kind in ("iv", "ix"):
            res = answer_invite_request(dev_id, kind == "iv")
        if kind in ("ap", "rj"):
            res = approve_device(dev_id, kind == "ap")
        if kind in ("wa", "wr"):   # 웹페이지 새 브라우저
            res = crs_web.approve_browser(dev_id, kind == "wa")
        if kind in ("ap", "rj", "iv", "ix", "wa", "wr"):
            try:
                tg_call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": res[:150]})
                tg_call("editMessageText", {"chat_id": chat, "message_id": cb["message"]["message_id"],
                                            "text": cb["message"].get("text", "") + "\n\n→ " + res})
            except Exception as e:
                log(f"승인 응답 실패: {e}")
        return
    m = up.get("message")
    if not m or "text" not in m:
        return
    chat, text = str(m["chat"]["id"]), m["text"].strip()
    if chat != admin:
        return
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@")[0]
    if cmd == "/invite":
        code = make_invite(arg.strip())
        tg_send(chat, f"🎟 초대 코드: <code>{code}</code>\n메모: {esc(arg.strip() or '-')} · 7일 동안 1번만 쓸 수 있습니다")
    elif cmd == "/users":
        tg_send(chat, users_text() or "가입자가 없습니다")
    elif cmd in ("/disable", "/enable") and arg.strip().isdigit():
        tg_send(chat, set_user_enabled(int(arg), cmd == "/enable"))
    elif cmd == "/owner" and arg.strip().lstrip("#").isdigit():
        tg_send(chat, crs_web.toggle_owner(int(arg.strip().lstrip("#"))))
    elif cmd == "/reset":
        tg_send(chat, reset_password(arg.strip()))
    else:
        tg_send(chat, "명령: /invite 메모 · /users · /reset 이름(또는 아이디·번호) · /disable 번호 · /enable 번호 · /owner 번호 (웹에서 조건을 바꿔 시험할 수 있는 계정 켜기/끄기)")


def tg_loop(stop):
    off = 0
    while not stop.is_set():
        if not tg_conf().get("token"):
            time.sleep(30)
            continue
        try:
            r = tg_call("getUpdates", {"offset": off, "timeout": 50, "allowed_updates": ["message", "callback_query"]}, timeout=70)
            for up in r.get("result", []):
                off = up["update_id"] + 1
                try:
                    tg_handle(up)
                except Exception:
                    log("텔레그램 처리 오류\n" + traceback.format_exc())
        except Exception as e:
            log(f"텔레그램 받기 실패: {e}")
            time.sleep(15)


def answer_invite_request(req_id, ok):
    r = q("SELECT * FROM invite_requests WHERE id=?", (req_id,), one=True)
    if not r:
        return "없는 요청입니다"
    if r["status"] != "pending":
        return f"이미 처리됨 ({r['status']})"
    if not ok:
        q("UPDATE invite_requests SET status='ignored' WHERE id=?", (req_id,))
        return "무시했습니다"
    code = make_invite(r["name"])
    q("UPDATE invite_requests SET status=? WHERE id=?", ("issued " + code, req_id))
    return f"🎟 코드 {code} (7일, 1번) → {r['name']} 님에게 전해 주세요"


# ───────── 관리 ─────────
def make_invite(memo=""):
    code = new_code()
    q("INSERT INTO invites VALUES(?,?,?,?,NULL,NULL)", (code, memo[:40], now(), now() + INVITE_TTL))
    return code


def users_text():
    out = []
    for u in q("SELECT * FROM users ORDER BY id"):
        devs = q("SELECT * FROM devices WHERE user_id=? ORDER BY created", (u["id"],))
        bot = bot_status(u) if u["folder"] else {}
        out.append(f"{user_line(u)} · 봇 {bot.get('label', '-')}\n" +
                   "\n".join(f"   기기 {d['id'][:8]} {esc(d['name'])} {d['status']}" for d in devs))
    return "\n".join(out)


TEMP_PW_TTL = 24 * 3600


def reset_password(who):
    """관리자: 이름·아이디·번호로 사람을 찾아 임시 비밀번호 (24시간, 로그인 뒤 바로 새 비밀번호를 정해야 함). 매매·봇은 그대로."""
    if not who:
        return "사용법: /reset 이름  (또는 아이디, 번호)"
    w = who.lstrip("#")
    rows = q("SELECT * FROM users WHERE (CAST(id AS TEXT)=? OR lower(login_id)=lower(?) OR nickname=?) AND status!='rejected'", (w, w, w))
    if not rows:
        return f"'{esc(who)}' 와 맞는 가입자가 없습니다. /users 로 확인해 주세요"
    if len(rows) > 1:
        return "여러 명입니다. 번호로 다시: " + " · ".join(f"/reset {u['id']} ({esc(u['nickname'])} [{esc(u['login_id'] or '-')}])" for u in rows)
    u = rows[0]
    if not u["login_id"]:
        return f"{user_line(u)} 은 아이디가 없는 예전 가입자입니다"
    abc = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    tmp = "".join(secrets.choice(abc) for _ in range(4)) + "-" + "".join(secrets.choice(abc) for _ in range(4))
    q("UPDATE users SET pw_hash=?, must_change_pw=1, pw_temp_until=? WHERE id=?", (hash_pw(tmp), now() + TEMP_PW_TTL, u["id"]))
    q("DELETE FROM sessions WHERE user_id=?", (u["id"],))
    crs_web.drop_sessions(u["id"])
    PW_FAILS.pop(u["login_id"], None)
    audit(u["id"], "관리자 비밀번호 초기화")
    return (f"🔑 {user_line(u)}\n아이디: <code>{esc(u['login_id'])}</code>\n임시 비밀번호: <code>{tmp}</code> (24시간)\n"
            "로그인하면 바로 새 비밀번호를 정하게 됩니다. 매매·봇은 그대로입니다.")


def set_user_enabled(uid, on):
    u = q("SELECT * FROM users WHERE id=?", (uid,), one=True)
    if not u:
        return "없는 번호입니다"
    if on:
        if u["status"] != "disabled":
            return f"이미 {u['status']} 상태입니다"
        q("UPDATE users SET status='active' WHERE id=?", (uid,))
    else:
        q("UPDATE users SET status='disabled' WHERE id=?", (uid,))
        q("DELETE FROM sessions WHERE user_id=?", (uid,))
        q("DELETE FROM notify_tokens WHERE user_id=?", (uid,))
        crs_web.drop_sessions(uid)
    audit(uid, "enable" if on else "disable")
    return (f"✅ 다시 접속할 수 있습니다: " if on else "⛔ 접속을 막았습니다 (매매 봇은 그대로 돕니다. 멈추려면 서버에서 ./crs.sh 폴더 off): ") + user_line(u)


# ───────── 바이낸스 ─────────
def binance_client(key, secret, env):
    import live_trader as lt
    return lt.Binance(key, secret, env)


def verify_binance_key(key, secret, env):
    """키로 계정 UID 확인 + 권한 점검. (uid, 경고 목록) 또는 ValueError"""
    import live_trader as lt
    bn = binance_client(key, secret, env)
    try:
        bn.sync_time()
        acct = bn.req("spot", "GET", "/api/v3/account", {"omitZeroBalances": "true"}, signed=True)
    except lt.ApiError as e:
        raise ValueError(f"바이낸스가 키를 거절했습니다: {e.msg}")
    except Exception as e:
        raise ValueError(f"바이낸스에 연결하지 못했습니다: {e}")
    uid = str(acct.get("uid") or "")
    if not uid:
        raise ValueError("계정 UID 를 받지 못했습니다")
    if not acct.get("canTrade"):
        raise ValueError("이 키는 거래 권한이 없습니다 (현물 거래를 켜 주세요)")
    try:
        bn.fut_available()
    except Exception:
        raise ValueError("이 키로 선물 지갑을 볼 수 없습니다 (선물 거래를 켜 주세요)")
    if env == "main":
        r = bn.api_restrictions()
        if r.get("enableWithdrawals"):
            raise ValueError("출금 권한이 켜진 키는 받지 않습니다. 출금을 끄고 다시 시도해 주세요")
        if not r.get("ipRestrict"):
            raise ValueError("IP 제한이 없는 키는 받지 않습니다. 서버 IP 로 제한해 주세요")
        if not r.get("enableFutures"):
            raise ValueError("선물 거래 권한을 켜 주세요")
    return uid


def check_short_ready(u, coin, amount):
    """롱·숏 방향으로 시작하기 전: 현물→선물 이체 권한(Universal Transfer)과 선물 최소 주문 금액 확인.
    문제 있으면 사람이 읽을 문장, 없으면 None. 바이낸스에 연결이 안 되면 확인을 건너뜀 (봇이 그때 다시 알려 줌)."""
    import live_trader as lt
    try:
        bn = binance_client(*user_keys(u), u["env"])
        bn.sync_time()
        if u["env"] == "main" and not bn.api_restrictions().get("permitsUniversalTransfer"):
            return ("롱·숏은 숏을 잡을 때 봇이 현물 USDT 를 선물 지갑으로 옮깁니다.\n"
                    "바이낸스 API 관리 → 이 키의 '제한 편집'에서 'Permits Universal Transfer(유니버설 전송 허용)'를 켜고 저장해 주세요.")
        f = bn.fut_filters(coin + "USDT")
        need = float(f["min_notional"]) / float(lt.SAFETY)
        if float(amount) < need:
            return f"{coin} 선물 숏은 최소 약 {need:.0f} USDT 부터 잡을 수 있습니다. 운용 금액을 늘리거나 '롱만'을 골라 주세요."
    except Exception as e:
        log(f"숏 준비 확인 건너뜀 (user {u['id']}): {e}")
    return None


def free_usdt(u):
    """새 매매에 넣을 수 있는 최대 금액: 바이낸스 현물 USDT 중 돌고 있는 매매 장부에 묶이지 않은 돈 (소수 둘째 자리 내림)"""
    bn = binance_client(*user_keys(u), u["env"])
    bn.sync_time()
    usdt = float(bn.spot_balances().get("USDT", 0))
    p = folder_path(u) / "state.json"
    if p.exists():
        st = json.loads(p.read_text(encoding="utf-8"))
        usdt -= sum(float(s.get("usdt") or 0) for A in st.get("accounts", {}).values() for s in A.get("slots", {}).values())
    return max(0.0, math.floor(usdt * 100) / 100)


def mine_args(u, b):
    """타임머신 '내 매매부터': 내 매매(b["mine"] = 매매 id)의 실제 시작 시각·들어가는 방식·첫 체결가와 지금 가격으로 맞춤"""
    tid = b.get("mine")
    if not tid:
        return {}
    try:
        st = json.loads((folder_path(u) / "state.json").read_text(encoding="utf-8"))
        A = st["accounts"][str(tid)]
        sl = A["slots"][b.get("coin")]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    since = float(sl.get("since") or 0)
    if not since:
        return {}
    out = {"start_ts": since, "wait": not sl.get("join")}
    e = sl.get("entry") or {}
    same = A.get("preset") == b.get("strategy") and A.get("dir", "both") == b.get("dir")   # 같은 조건일 때만 실제 체결가
    if same and sl.get("join") and e.get("price") and float(e["price"]) > 0 and abs(float(e.get("ts") or 0) - since) < 600:
        out["join_price"] = float(e["price"])   # 시작하자마자 들어간 실제 체결가
    try:
        import live_trader as lt
        out["now_price"] = float(lt.Binance("", "", "main").spot_price(b.get("coin") + "USDT"))
    except Exception:
        pass
    return out


MAX_TRADES = 12   # 한 사람이 함께 돌리는 매매 수 (4시간마다 확인 시간이 길어지지 않게)


def plan_of(pl):
    """앱이 보낸 매매 조건 하나: 코인 · 전략 · 방향 · 금액"""
    pl, bt = pl or {}, backtest_mod()
    coin, strat, direction = pl.get("coin"), pl.get("strategy"), pl.get("dir")
    if coin not in settings()["coins"]:
        raise HttpError(400, f"{coin} 는 쓸 수 없는 코인입니다")
    if strat not in bt.STRATS:
        raise HttpError(400, "전략을 하나 골라 주세요")
    if direction not in bt.DIRS:
        raise HttpError(400, "방향을 골라 주세요")
    try:
        amt = round(float(pl.get("amount")), 2)
    except (TypeError, ValueError):
        raise HttpError(400, "금액은 숫자로 넣어 주세요")
    if amt < 10:
        raise HttpError(400, "금액은 10 USDT 이상이어야 합니다")
    return coin, strat, direction, amt


# ───────── 업비트: 원화 → USDT → 내 바이낸스 (crs_upbit) ─────────
TWO_FACTOR = {"kakao": "카카오톡", "naver": "네이버", "hana": "하나인증서"}


def upbit_client(u):
    if not u["upbit_key_enc"]:
        raise HttpError(400, "먼저 설정에서 업비트를 연동해 주세요")
    return crs_upbit.Upbit(crs_crypto.decrypt(u["upbit_key_enc"]), crs_crypto.decrypt(u["upbit_secret_enc"]))


def user_inbox(u, text):
    """앱 알림함에 한 줄 (봇 알림과 같은 inbox.jsonl)"""
    plain = text.strip()
    item = {"t": round(now(), 3), "level": "error" if "⚠️" in plain else "info", "title": plain.split("\n")[0][:80], "text": plain}
    p = folder_path(u)
    p.mkdir(parents=True, exist_ok=True)
    with (p / "inbox.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")


def transfer_view(r):
    j = json.loads(r["data"])
    return {"id": r["id"], "created": r["created"], "state": r["state"], "label": crs_upbit.LABEL.get(r["state"], r["state"]),
            "active": r["state"] in crs_upbit.ACTIVE, "source": j.get("source"), "krw": j.get("krw"), "spend": j.get("spend"),
            "usdt": j.get("usdt"), "amount": j.get("amount"), "fee": j.get("fee"), "arrived": j.get("arrived"),
            "txid": j.get("txid"), "note": j.get("note"), "waiting": bool(j.get("t_wait")) and r["state"] == "withdraw"}


def upbit_status(u):
    """설정 · 보내기 화면: 연동 여부, 업비트 원화·USDT, 내 바이낸스 주소가 출금 허용 주소에 있는지, 최근 송금"""
    rows = q("SELECT * FROM transfers WHERE user_id=? ORDER BY created DESC LIMIT 10", (u["id"],))
    out = {"connected": bool(u["upbit_key_enc"]), "hint": u["upbit_hint"], "two_factor": u["upbit_2fa"] or "kakao",
           "two_factor_names": TWO_FACTOR, "min_krw": crs_upbit.MIN_KRW, "transfers": [transfer_view(r) for r in rows]}
    try:
        bn = binance_client(*user_keys(u), u["env"])
        bn.sync_time()
        out["binance_address"], out["binance_tag"] = crs_upbit.binance_address(bn)
    except Exception as e:
        log(f"바이낸스 입금 주소 못 읽음 (user {u['id']}): {e}")
        out["binance_address"] = None
    if not out["connected"]:
        return out
    try:
        up = upbit_client(u)
        acc = up.accounts()
        out["krw"] = float(acc["KRW"]["balance"]) if "KRW" in acc else 0.0
        out["usdt"] = float(acc["USDT"]["balance"]) if "USDT" in acc else 0.0
        out["address_ok"] = bool(out["binance_address"] and crs_upbit.registered(up, out["binance_address"]))
    except crs_upbit.UpbitError as e:
        out["error"] = upbit_error_text(e)
    except Exception as e:
        log(f"업비트 확인 실패 (user {u['id']}): {e}")
        out["error"] = "업비트에 연결하지 못했습니다. 잠시 뒤 다시 열어 주세요."
    return out


def upbit_error_text(e):
    return {"no_authorization_ip": "업비트 API 키의 허용 IP 에 서버 주소 YOUR_SERVER_IP 을 넣어 주세요.",
            "out_of_scope": "업비트 API 키에 필요한 권한이 없습니다 (자산조회·주문조회·주문하기·입금조회·입금하기·출금조회·출금하기).",
            "invalid_access_key": "업비트 API 키가 맞지 않습니다.", "jwt_verification": "업비트 API 비밀 키가 맞지 않습니다.",
            "expired_access_key": "업비트 API 키 기한이 지났습니다. 새로 만들어 주세요."}.get(e.name, f"업비트 오류: {e.message}")


def upbit_save_key(u, b):
    if b.get("remove"):
        if q("SELECT 1 FROM transfers WHERE user_id=? AND state IN (%s)" % ",".join("?" * len(crs_upbit.ACTIVE)), (u["id"], *crs_upbit.ACTIVE)):
            raise HttpError(409, "진행 중인 송금이 끝난 뒤에 연동을 해제할 수 있습니다")
        q("UPDATE users SET upbit_key_enc=NULL, upbit_secret_enc=NULL, upbit_hint=NULL WHERE id=?", (u["id"],))
        audit(u["id"], "업비트 연동 해제")
        return 200, {"ok": True}
    two = str(b.get("two_factor") or "kakao")
    if two not in TWO_FACTOR:
        raise HttpError(400, "2채널 인증 방법을 골라 주세요")
    key, secret = str(b.get("access_key") or "").strip(), str(b.get("secret_key") or "").strip()
    if not key and not secret and u["upbit_key_enc"]:   # 인증 방법만 바꿈
        q("UPDATE users SET upbit_2fa=? WHERE id=?", (two, u["id"]))
        return 200, {"ok": True}
    if not re.fullmatch(r"[A-Za-z0-9]{20,100}", key) or not re.fullmatch(r"[A-Za-z0-9]{20,100}", secret):
        raise HttpError(400, "업비트 Access Key 와 Secret Key 를 그대로 붙여 넣어 주세요")
    up = crs_upbit.Upbit(key, secret)
    try:   # 자산조회 + 출금조회 권한, 서버 IP 허용 확인
        up.accounts()
        up.coin_addresses()
    except crs_upbit.UpbitError as e:
        raise HttpError(400, upbit_error_text(e))
    except Exception:
        raise HttpError(502, "업비트에 연결하지 못했습니다. 잠시 뒤 다시 해 주세요")
    q("UPDATE users SET upbit_key_enc=?, upbit_secret_enc=?, upbit_hint=?, upbit_2fa=? WHERE id=?",
      (crs_crypto.encrypt(key), crs_crypto.encrypt(secret), key[:4] + "…" + key[-4:], two, u["id"]))
    audit(u["id"], "업비트 연동")
    return 200, {"ok": True}


def upbit_send(u, b):
    """송금 시작: source bank(케이뱅크 → 업비트 입금부터) | upbit(업비트에 있는 원화로)"""
    src = b.get("source")
    if src not in ("bank", "upbit"):
        raise HttpError(400, "어디 있는 원화를 보낼지 골라 주세요")
    try:
        krw = int(float(b.get("krw") or 0))
    except (TypeError, ValueError):
        raise HttpError(400, "금액을 숫자로 넣어 주세요")
    if krw < crs_upbit.MIN_KRW:
        raise HttpError(400, f"{crs_upbit.MIN_KRW:,}원 이상 넣어 주세요")
    if krw > 100_000_000:
        raise HttpError(400, "한 번에 1억 원까지 보낼 수 있습니다")
    if q("SELECT 1 FROM transfers WHERE user_id=? AND state IN (%s)" % ",".join("?" * len(crs_upbit.ACTIVE)), (u["id"], *crs_upbit.ACTIVE)):
        raise HttpError(409, "진행 중인 송금이 있습니다. 끝난 뒤에 다시 보내 주세요")
    st = upbit_status(u)
    if st.get("error"):
        raise HttpError(400, st["error"])
    if not st.get("binance_address"):
        raise HttpError(502, "바이낸스 USDT(트론) 입금 주소를 읽지 못했습니다. 바이낸스 API 키에 '읽기' 권한이 있는지 확인해 주세요")
    if not st.get("address_ok"):
        raise HttpError(400, "업비트 'Open API 출금 허용 주소'에 내 바이낸스 USDT(트론) 주소를 먼저 등록해 주세요 (설정 → 업비트 연동)")
    if src == "upbit" and krw > st["krw"] / (1 + float(crs_upbit.FEE_RATE)) + 1:
        raise HttpError(400, f"업비트 원화가 {int(st['krw']):,}원 뿐입니다 (수수료 0.05% 포함)")
    tid = secrets.token_hex(8)
    j = {"id": tid, "source": src, "krw": krw, "two_factor": u["upbit_2fa"] or "kakao", "state": "deposit" if src == "bank" else "buy"}
    q("INSERT INTO transfers VALUES(?,?,?,?,?)", (tid, u["id"], now(), j["state"], json.dumps(j)))
    audit(u["id"], f"원화 → 바이낸스 송금 {krw}원 ({src})")
    TRANSFER_WAKE.set()
    return 200, {"ok": True, "id": tid}


TRANSFER_WAKE = threading.Event()


TRANSFER_NOTIFY = ("🎉", "⚠️", "⏳")   # 송금 알림: 도착 · 실패 · 출금 지연(기다림)만


def transfer_tick():
    """진행 중인 송금을 모두 한 단계씩"""
    for r in q("SELECT * FROM transfers WHERE state IN (%s)" % ",".join("?" * len(crs_upbit.ACTIVE)), crs_upbit.ACTIVE):
        j = json.loads(r["data"])
        if j.get("next_try", 0) > now():
            continue
        u = q("SELECT * FROM users WHERE id=?", (r["user_id"],), one=True)
        try:
            up = upbit_client(u)
            bn = binance_client(*user_keys(u), u["env"])
            go = False
            for _ in range(6):
                j, msgs, nxt = crs_upbit.step(j, up, bn, now(), go=go)
                j.pop("next_err", None)
                q("UPDATE transfers SET state=?, data=? WHERE id=?", (j["state"], json.dumps(j), r["id"]))
                for m in msgs:
                    if m.startswith(TRANSFER_NOTIFY):   # 알림은 결과만 (중간 단계는 앱의 송금 카드에 보임)
                        user_inbox(u, m)
                if not nxt:
                    break
                go = nxt == "go"   # "go": 보낸다는 표시를 저장했으니 이제 실제로 보냄
        except Exception as e:   # 연결 끊김 등: 잠시 뒤 다시 (보내던 중이면 다음엔 기록에서 찾아 이어 감)
            log(f"송금 {r['id']} 단계 실패 (user {r['user_id']}): {e}")
            j = json.loads(q("SELECT data FROM transfers WHERE id=?", (r["id"],), one=True)["data"])
            j["next_try"] = now() + 60
            q("UPDATE transfers SET data=? WHERE id=?", (json.dumps(j), r["id"]))


def transfer_loop(stop):
    while not stop.is_set():
        try:
            transfer_tick()
        except Exception as e:
            log(f"송금 확인 실패: {e}")
        TRANSFER_WAKE.wait(15)
        TRANSFER_WAKE.clear()


def user_keys(u):
    return crs_crypto.decrypt(u["api_key_enc"]), crs_crypto.decrypt(u["api_secret_enc"])


# ───────── 사람별 매매 봇 (live-u번호 폴더 + systemd crs@폴더) ─────────
def folder_path(u):
    if not u["folder"] or not re.fullmatch(r"live-u\d+", u["folder"]):
        raise ValueError("봇 폴더가 없습니다")
    return BOTS / u["folder"]


def write_bot_config(u, coins=None, preset=None, direction=None):
    """live_trader 가 읽는 config.json (키는 암호문 그대로). None 이면 기존 값 유지."""
    p = folder_path(u)
    conf_p = p / "config.json"
    old = json.loads(conf_p.read_text(encoding="utf-8")) if conf_p.exists() else {}
    s = settings()
    acc_old = (old.get("accounts") or [{}])[0]
    conf = {
        "_설명": "crs_api.py 가 만든 파일입니다. 직접 고치지 마세요 (키는 암호화돼 있음).",
        "env": u["env"],
        "dry_run": old.get("dry_run", s["dry_run"]),
        "user": {"id": u["id"], "name": u["nickname"]},
        "accounts": [{"name": f"U{u['id']}", "preset": preset or acc_old.get("preset", s["preset"]),
                      "dir": direction or acc_old.get("dir", s["dir"]),
                      "api_key_enc": u["api_key_enc"], "api_secret_enc": u["api_secret_enc"],
                      "coins": coins if coins is not None else acc_old.get("coins", {})}],
    }
    write_private(conf_p, json.dumps(conf, ensure_ascii=False, indent=1))
    return conf


def read_bot_config(u):
    p = folder_path(u) / "config.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def systemctl(*args):
    if NO_SYSTEMD:
        return 0, "(시험: systemctl 생략)"
    r = subprocess.run(["sudo", "-n", "systemctl", *args], capture_output=True, text=True, timeout=60)
    return r.returncode, (r.stdout + r.stderr).strip()


def service_active(folder):
    if NO_SYSTEMD:
        return False
    r = subprocess.run(["systemctl", "is-active", f"crs@{folder}"], capture_output=True, text=True, timeout=20)
    return r.stdout.strip() == "active"


def run_trader(u, *args, timeout=180):
    env = dict(os.environ, LIVE_HOME=str(folder_path(u)), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(APP / "tools" / "live_trader.py"), *args], cwd=str(APP), env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    out = (r.stdout + "\n" + r.stderr).strip()
    return r.returncode, out[-800:]


CONFIRM_PREFIX = "crs-confirm:"   # 로그인 서명("crs-login:")과 섞이지 않게


def require_confirm(u, d, b):
    """일시정지·정리하고 끄기 전 본인 재확인: 이 기기 키로 한 지문 서명, 또는 아이디 비밀번호.
    틀리면 400 (401/403 은 앱이 로그아웃으로 보므로 쓰지 않음)."""
    nonce, sig, pw = str(b.get("nonce") or ""), str(b.get("signature") or ""), b.get("password")
    if nonce and sig:
        with DB_LOCK, db() as c:
            ch = c.execute("SELECT * FROM challenges WHERE nonce=?", (nonce,)).fetchone()
            c.execute("DELETE FROM challenges WHERE nonce=?", (nonce,))
        if ch and ch["device_id"] == d["id"] and ch["expires"] >= now() and verify_sig(d["pubkey"], CONFIRM_PREFIX + nonce, sig):
            return "지문"
        raise HttpError(400, "지문 확인에 실패했습니다. 다시 시도해 주세요", {"code": "bad_confirm"})
    if pw is not None:
        lid = u["login_id"] or f"#{u['id']}"
        fails = [t for t in PW_FAILS.get(lid, []) if t > now() - 900]
        if len(fails) >= 5:
            raise HttpError(400, "비밀번호를 여러 번 틀렸습니다. 15분 뒤 다시 시도해 주세요", {"code": "bad_confirm"})
        if not verify_pw(str(pw), u["pw_hash"] or ""):
            PW_FAILS[lid] = fails + [now()]
            raise HttpError(400, "비밀번호가 맞지 않습니다", {"code": "bad_confirm"})
        PW_FAILS.pop(lid, None)
        return "비밀번호"
    raise HttpError(400, "지문이나 비밀번호로 한 번 더 확인해 주세요", {"code": "confirm_required"})


def slots_flat(p):
    """state.json 의 모든 코인이 현금(포지션 없음)이고 처리 중인 주문도 없는지"""
    try:
        st = json.loads((p / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return all(s.get("pos", 0) == 0 and not s.get("pending") and not s.get("dry_pos")
               for A in st.get("accounts", {}).values() for s in A.get("slots", {}).values())


def finish_bot(u, why):
    """봇 끄기 마무리: 서비스 끄고 장부를 보관용 이름으로 옮김 (포지션은 이미 정리된 상태여야 함)"""
    p = folder_path(u)
    systemctl("disable", "--now", f"crs@{u['folder']}")
    if (p / "state.json").exists():
        shutil.move(str(p / "state.json"), str(p / f"state-{time.strftime('%Y%m%d-%H%M%S')}.json"))
    for f in ("STOP", "EXIT_AFTER", "EXITED"):
        try:
            (p / f).unlink()
        except FileNotFoundError:
            pass
    audit(u["id"], why)


def bot_status(u):
    p = folder_path(u)
    if (p / "EXITED").exists():   # 봇이 '다음 매도 후 종료'를 끝냄 → 서비스 끄고 장부 정리
        finish_bot(u, "다음 매도 후 종료 완료")
    started = (p / "state.json").exists()
    paused = (p / "STOP").exists()
    exit_after = started and (p / "EXIT_AFTER").exists()
    active = service_active(u["folder"])
    conf = read_bot_config(u) or {}
    acc = (conf.get("accounts") or [{}])[0]
    coins = acc.get("coins", {})
    label = "시작 전" if not started else ("일시정지" if paused else ("실행 중" if active or NO_SYSTEMD else "꺼짐"))
    if exit_after and not paused:
        label = "매도 후 종료 예정"
    since = {}   # 코인마다 내 매매를 시작한 때 (타임머신 '내 매매부터')
    if started:
        try:
            stj = json.loads((p / "state.json").read_text(encoding="utf-8"))
            for a in (stj.get("accounts") or {}).values():
                for c, sl in (a.get("slots") or {}).items():
                    t = (sl or {}).get("since") or stj.get("started")
                    if t:
                        since[c] = min(since.get(c, t), t)
        except (OSError, ValueError, AttributeError):
            pass
    bt = backtest_mod()
    trades = []   # 매매 여러 개 (API 키 하나): config 의 계정 하나 = 매매 하나
    if started:
        try:
            stj = json.loads((p / "state.json").read_text(encoding="utf-8"))
            for a in conf.get("accounts") or []:
                A = (stj.get("accounts") or {}).get(a["name"])
                for c, sl in ((A or {}).get("slots") or {}).items():
                    trades.append({"id": a["name"], "coin": c, "strategy": a["preset"], "strategy_name": bt.STRATS.get(a["preset"], a["preset"]),
                                   "dir": a.get("dir", "both"), "dir_name": bt.DIRS.get(a.get("dir", "both"), ""), "capital": float(sl["capital"]),
                                   "since": sl.get("since") or stj.get("started"), "join": bool(sl.get("join")), "hold": bool(sl.get("hold")), "exit_after": bool(sl.get("exit_after"))})
        except (OSError, ValueError, KeyError, AttributeError):
            pass
    preset, direction = acc.get("preset", settings()["preset"]), acc.get("dir", settings()["dir"])
    return {"started": started, "paused": paused, "exit_after": exit_after, "service": active, "label": label, "coins": coins, "since": since, "trades": trades,
            "dry_run": conf.get("dry_run", False), "env": u["env"],
            "strategy": preset, "strategy_name": bt.STRATS.get(preset, preset),
            "dir": direction, "dir_name": bt.DIRS.get(direction, direction)}


def performance(u):
    """내 봇의 실제 수익률 (live_trader 가 4시간마다 남긴 equity.jsonl).
    다시 시작해 운용 금액이 바뀌어도 맞도록 기록 사이의 변화율을 곱해 감 (기간 수익률 = 그 기간 변화율의 곱)."""
    return performance_of(folder_path(u))


def performance_of(folder):
    from datetime import datetime, timedelta, timezone
    kst = timezone(timedelta(hours=9))
    p = folder / "equity.jsonl"
    pts = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                it = json.loads(line)
                if it["capital"] > 0:
                    pts.append(it)
            except (ValueError, KeyError, TypeError):
                continue
    pts.sort(key=lambda x: x["t"])
    if not pts:
        return {"points": 0, "monthly": [], "yearly": []}
    month, year, total, prev = {}, {}, 1.0, None
    for it in pts:
        base = it["capital"] if prev is None or prev["run"] != it["run"] else prev["equity"] + it.get("flow", 0)   # flow: 매매 추가·금액 추가(+)·매매 종료(-)
        r = it["equity"] / base if base > 0 else 1.0
        d = datetime.fromtimestamp(it["t"], kst)
        month[d.strftime("%Y-%m")] = month.get(d.strftime("%Y-%m"), 1.0) * r
        year[d.strftime("%Y")] = year.get(d.strftime("%Y"), 1.0) * r
        total *= r
        prev = it
    last = pts[-1]
    pct = lambda x: round((x - 1) * 100, 2)
    return {"points": len(pts), "since": pts[0]["run"] or pts[0]["t"], "updated": last["t"],
            "total_pct": pct(total), "capital": last["capital"], "equity": last["equity"],
            "monthly": [[k, pct(v)] for k, v in sorted(month.items())], "yearly": [[k, pct(v)] for k, v in sorted(year.items())]}


def notifications(u, qs, phone=False):
    """알림함: since(초) 이후 것만, 최근 것부터 최대 100개. next_check: 앱이 다음에 확인할 시각 (4시간봉 마감 + 2분)
    phone: 폰 알림용(알림 토큰). 앱 화면을 보고 있던 동안 생긴 알림은 이미 봤으므로 빼고 줌 (notify_seen = 앱이 마지막으로 '보는 중' 이라고 알린 시각)"""
    try:
        since = float((qs.get("since") or ["0"])[0])
    except ValueError:
        since = 0
    if phone:
        since = max(since, u["notify_seen"] or 0)
    p = folder_path(u) / "inbox.jsonl"
    items = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                it = json.loads(line)
            except ValueError:
                continue
            if it.get("t", 0) > since:
                items.append(it)
    bar = 4 * 3600
    return {"items": items[::-1][:100], "server_time": now(), "next_check": (int(now()) // bar + 1) * bar + 120}


# ───────── HTTP ─────────
class HttpError(Exception):
    def __init__(self, status, msg, extra=None):
        super().__init__(msg)
        self.status, self.msg, self.extra = status, msg, extra or {}


FAILS = {}   # ip → [시각...] (가입·로그인 실패 제한)
FAIL_LOCK = threading.Lock()


def too_many(ip, add=False, limit=20, window=600):
    with FAIL_LOCK:
        t = [x for x in FAILS.get(ip, []) if x > now() - window]
        if add:
            t.append(now())
        FAILS[ip] = t
        return len(t) >= limit


ACCOUNT_CACHE = {}


def change_password(u, b, web_keep=None):
    # 관리자 초기화 뒤에는 지금(임시) 비밀번호 없이 바로 정함 (이미 승인된 기기·브라우저로 들어와 있음)
    if not u["must_change_pw"] and not verify_pw(str(b.get("old", "")), u["pw_hash"] or ""):
        raise HttpError(400, "지금 비밀번호가 맞지 않습니다")
    check_id_pw(u["login_id"], b.get("new"))
    q("UPDATE users SET pw_hash=?, must_change_pw=0, pw_temp_until=NULL WHERE id=?", (hash_pw(b["new"]), u["id"]))
    crs_web.drop_sessions(u["id"], keep=web_keep)   # 웹은 새 비밀번호로 다시 (바꾼 브라우저만 빼고)
    audit(u["id"], "비밀번호 변경")
    return 200, {"ok": True}


def b64d(s):
    return base64.b64decode(s + "=" * (-len(s) % 4), altchars=b"-_") if ("-" in s or "_" in s) else base64.b64decode(s)


def load_pubkey(b64):
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import load_der_public_key
    k = load_der_public_key(b64d(b64))
    if not isinstance(k, ec.EllipticCurvePublicKey) or k.curve.name != "secp256r1":
        raise ValueError("EC P-256 공개키가 아닙니다")
    return k


def verify_sig(pub_b64, msg, sig_b64):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    try:
        load_pubkey(pub_b64).verify(b64d(sig_b64), msg.encode(), ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError):
        return False


def account_view(bn, st_p, env, only=None):
    """바이낸스 잔고 + 봇 장부(state.json)의 코인별 평가. only: 이 이름의 계정만"""
    import live_trader as lt
    out = {"env": env, "time": now()}
    try:
        bn.sync_time()
        acct = bn.req("spot", "GET", "/api/v3/account", {"omitZeroBalances": "true"}, signed=True)
        out["spot"] = [{"asset": b["asset"], "free": b["free"], "locked": b["locked"]} for b in acct["balances"]
                       if float(b["free"]) + float(b["locked"]) > 0 and b["asset"] in ("USDT", *settings()["coins"])]
        out["futures_usdt"] = str(bn.fut_available())
    except Exception as e:
        out["error"] = f"바이낸스 조회 실패: {getattr(e, 'msg', e)}"
    slots = []
    if st_p.exists() and "error" not in out:
        st = json.loads(st_p.read_text(encoding="utf-8"))
        bt = backtest_mod()
        try:
            dirs = {a["name"]: a.get("dir", "both") for a in json.loads((st_p.parent / "config.json").read_text(encoding="utf-8"))["accounts"]}
        except (OSError, ValueError, KeyError):
            dirs = {}
        for name, A in st.get("accounts", {}).items():
            if only is not None and name != only:
                continue
            for coin, s in A["slots"].items():
                bar_end, basis = int(now()) // lt.BAR * lt.BAR, "bar"
                try:
                    eq, price, basis, bar_end = lt.slot_value(bn, coin, s)   # 마감 봉 종가 기준 · 정리 수수료 뺌 (월별 기록과 같은 계산)
                except Exception:
                    price = eq = None
                cap = float(s["capital"])
                d = A.get("dir") or dirs.get(name, "both")
                slots.append({"id": name, "coin": coin, "position": {1: "현물 보유", -1: "선물 숏", 0: "현금"}.get(s["pos"], "?"),
                              "strategy": A.get("preset"), "strategy_name": bt.STRATS.get(A.get("preset"), A.get("preset")),
                              "dir": d, "dir_name": bt.DIRS.get(d, ""), "hold": bool(s.get("hold")), "exit_after": bool(s.get("exit_after")),
                              "capital": cap, "equity": float(eq) if eq is not None else None,
                              "pnl_pct": (float(eq) / cap - 1) * 100 if eq is not None and cap else None,
                              "price": float(price) if price is not None else None, "price_basis": basis, "price_at": bar_end,
                              "paused": bool(s.get("paused")), "waiting": s.get("wait_from") is not None})
    out["slots"] = slots
    return out


class H(BaseHTTPRequestHandler):
    server_version = "crs"
    sys_version = ""

    def log_message(self, fmt, *args):
        log(f"{self.ip()} {fmt % args}")

    def ip(self):
        xff = self.headers.get("X-Forwarded-For")
        if xff and self.client_address[0] in ("127.0.0.1", "::1"):
            return xff.split(",")[-1].strip()
        return self.client_address[0]

    # 응답
    def send_json(self, status, obj, cookies=()):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        for c in cookies:
            self.send_header("Set-Cookie", c)
        self.common_headers()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def common_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 16384:
            raise HttpError(413, "요청이 너무 큽니다")
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            raise HttpError(415, "JSON 으로 보내 주세요")
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            raise HttpError(400, "JSON 형식 오류")

    def session(self):
        tok = None
        a = self.headers.get("Authorization") or ""
        if a.startswith("Bearer "):
            tok = a[7:].strip()
        else:
            for part in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "crs_s":
                    tok = v
        if not tok:
            raise HttpError(401, "로그인이 필요합니다")
        s = q("SELECT * FROM sessions WHERE token_hash=?", (sha(tok),), one=True)
        if not s or s["expires"] < now():
            raise HttpError(401, "로그인이 만료되었습니다")
        u = q("SELECT * FROM users WHERE id=?", (s["user_id"],), one=True)
        d = q("SELECT * FROM devices WHERE id=?", (s["device_id"],), one=True)
        if not u or u["status"] != "active" or not d or d["status"] != "active":
            q("DELETE FROM sessions WHERE token_hash=?", (sha(tok),))
            raise HttpError(403, "접속이 허용되지 않았습니다")
        return u, d

    def notify_user(self):
        """알림 전용 토큰 (지문 없이 백그라운드에서 알림함만 읽음). 기기·사용자가 막히면 바로 무효."""
        t = q("SELECT * FROM notify_tokens WHERE token_hash=?", (sha(self.headers.get("X-Notify", "")),), one=True)
        if not t or t["expires"] < now():
            raise HttpError(401, "알림 토큰이 만료되었습니다")
        u = q("SELECT * FROM users WHERE id=?", (t["user_id"],), one=True)
        d = q("SELECT * FROM devices WHERE id=?", (t["device_id"],), one=True)
        if not u or u["status"] != "active" or not d or d["status"] != "active":
            raise HttpError(403, "접속이 허용되지 않았습니다")
        return u

    def route(self, method):
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/", "/web") or path.startswith(("/web/", "/api/web/")):   # 웹페이지 (보기·시험 전용)
            return crs_web.route(self, method, path)
        if path.startswith("/app/") or path == "/app":
            return self.static(path)
        if not path.startswith("/api/"):
            raise HttpError(404, "없음")
        if method == "POST" and self.headers.get("X-CRS") != "1":   # 다른 사이트에서 보내는 요청 막기
            raise HttpError(403, "잘못된 요청")
        key = (method, path)
        if key == ("GET", "/api/ping"):
            return 200, {"ok": True}
        if key == ("POST", "/api/signup"):
            return self.signup()
        if key == ("POST", "/api/login/challenge"):
            return self.challenge()
        if key == ("POST", "/api/login"):
            return self.login()
        if key == ("POST", "/api/invite/request"):
            return self.invite_request()
        if key == ("POST", "/api/signup/precheck"):
            return self.precheck()
        if key == ("POST", "/api/login/password"):
            return self.password_login()
        if key == ("GET", "/api/notifications") and self.headers.get("X-Notify"):
            return 200, notifications(self.notify_user(), urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query), phone=True)
        u, d = self.session()
        if u["must_change_pw"] and key not in (("GET", "/api/me"), ("POST", "/api/password"), ("POST", "/api/logout")):
            raise HttpError(403, "새 비밀번호를 먼저 정해 주세요", {"code": "must_change_pw"})
        if key == ("GET", "/api/me"):
            return 200, {"id": u["id"], "nickname": u["nickname"], "uid": u["uid"], "env": u["env"], "key_hint": u["key_hint"],
                         "device": d["name"], "login_id": u["login_id"], "coins_allowed": settings()["coins"],
                         "must_change_pw": bool(u["must_change_pw"])}
        if key == ("POST", "/api/logout"):
            q("DELETE FROM sessions WHERE device_id=?", (d["id"],))
            return 200, {"ok": True}
        if key == ("POST", "/api/notifications/seen"):   # 앱 화면을 보고 있음 → 지금까지 알림은 폰 알림으로 다시 띄우지 않음
            q("UPDATE users SET notify_seen=? WHERE id=?", (now(), u["id"]))
            return 200, {"ok": True}
        if key == ("GET", "/api/account"):
            return 200, self.account(u)
        if key == ("GET", "/api/bot"):
            return 200, bot_status(u)
        if key == ("GET", "/api/upbit"):
            return 200, upbit_status(u)
        if key == ("POST", "/api/upbit/key"):
            return upbit_save_key(u, self.body())
        if key == ("POST", "/api/upbit/send"):
            b = self.body()
            how = require_confirm(u, d, b)
            r = upbit_send(u, b)
            audit(u["id"], f"송금 확인: {how}")
            return r
        if key == ("GET", "/api/bot/free"):
            try:
                return 200, {"usdt": free_usdt(u)}
            except Exception as e:
                log(f"남은 USDT 확인 실패 (user {u['id']}): {e}")
                return 502, {"error": "바이낸스에서 잔고를 읽지 못했습니다."}
        if key == ("POST", "/api/password"):
            return change_password(u, self.body())
        if key == ("POST", "/api/settings"):
            return self.save_settings(u)
        if key == ("GET", "/api/notifications"):
            return 200, notifications(u, urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query))
        if key == ("POST", "/api/confirm/challenge"):   # 지문 재확인용 (이 기기 키로 서명)
            nonce = secrets.token_urlsafe(24)
            q("DELETE FROM challenges WHERE expires<?", (now(),))
            q("INSERT INTO challenges VALUES(?,?,?)", (nonce, d["id"], now() + CHALLENGE_TTL))
            return 200, {"nonce": nonce, "message": CONFIRM_PREFIX + nonce}
        if key == ("POST", "/api/bot"):
            return self.bot_action(u, d)
        if key == ("GET", "/api/performance"):
            return 200, performance(u)
        if key == ("GET", "/api/backtest/options"):
            return 200, backtest_mod().options()
        if key == ("POST", "/api/backtest"):
            b = self.body()
            try:   # 곡선 700점, 고른 기간의 거래는 계정과 상관없이 전부 (가격 그래프에 매수·매도 표시)
                return 200, backtest_mod().run(b.get("coin"), b.get("strategy"), b.get("dir"), b.get("start"), b.get("end"), b.get("capital", 1000), b.get("days"),
                                               points=700, all_trades=True, **{"wait": bool(b.get("wait")), **mine_args(u, b)})
            except ValueError as e:
                raise HttpError(400, str(e))
        if key == ("GET", "/api/candles"):   # 타임머신 가격 그래프 (일봉·주봉은 4시간봉을 묶음)
            g = lambda k: (urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get(k) or [""])[0]
            try:
                return 200, backtest_mod().candles(g("coin"), g("tf") or "1d", float(g("from") or 0), float(g("to") or now()))
            except ValueError as e:
                raise HttpError(400, str(e))
        if key == ("GET", "/api/app/latest"):
            p = RELEASES / "latest.json"
            if not p.exists():
                return 200, {"version_code": 0}
            j = json.loads(p.read_text(encoding="utf-8"))
            return 200, {k: j[k] for k in ("version_code", "version_name", "sha256", "size", "notes") if k in j}
        if key == ("GET", "/api/app/apk"):
            return self.apk()
        raise HttpError(404, "없음")

    def handle_any(self, method):
        try:
            res = self.route(method)
            if res:
                st, obj = res[0], res[1]
                self.send_json(st, obj, res[2] if len(res) > 2 else ())
        except HttpError as e:
            self.send_json(e.status, dict({"error": e.msg}, **e.extra))
        except (Exception, SystemExit):   # SystemExit: 시세 파일이 없을 때 등. 연결을 끊지 않고 오류로 답함
            log("오류\n" + traceback.format_exc())
            self.send_json(500, {"error": "서버 오류"})

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    # 초대 코드 요청 (누구나 누를 수 있어 횟수 제한) → 관리자 텔레그램 [코드 발급]/[무시]
    def invite_request(self):
        ip = self.ip()
        name = re.sub(r"\s+", " ", str(self.body().get("name", ""))).strip()[:20]
        if not name:
            raise HttpError(400, "이름을 적어 주세요")
        day = now() - 86400
        if q("SELECT COUNT(*) FROM invite_requests WHERE ip=? AND created>?", (ip, day), one=True)[0] >= 3 \
                or q("SELECT COUNT(*) FROM invite_requests WHERE created>?", (day,), one=True)[0] >= 20:
            raise HttpError(429, "요청이 너무 많습니다. 내일 다시 시도해 주세요")
        rid = secrets.token_urlsafe(9)
        q("INSERT INTO invite_requests VALUES(?,?,?,?,?)", (rid, name, ip, now(), "pending"))
        tg_admin(f"<b>🙋 초대 코드 요청</b>\n이름: {esc(name)}\n접속 위치: {esc(ip)}",
                 [[{"text": "🎟 코드 발급", "callback_data": f"iv:{rid}"}, {"text": "무시", "callback_data": f"ix:{rid}"}]])
        return 200, {"ok": True, "message": "요청을 보냈습니다. 관리자에게 초대 코드를 받아 주세요"}

    def invite_code(self, b):
        code = str(b.get("invite", "")).strip().upper().replace(" ", "")
        if len(code) == 8:
            code = code[:4] + "-" + code[4:]
        inv = q("SELECT * FROM invites WHERE code=?", (code,), one=True)
        if not inv or inv["used_by"] is not None or inv["used_at"] is not None or inv["expires"] < now():
            too_many(self.ip(), add=True)
            raise HttpError(403, "초대 코드가 맞지 않거나 이미 쓰였습니다")
        return code

    def precheck(self):
        """첫 화면: 초대 코드·아이디·비밀번호만 먼저 확인 (가입 화면으로 넘어가기 전)"""
        if too_many(self.ip()):
            raise HttpError(429, "잠시 뒤 다시 시도해 주세요")
        b = self.body()
        self.invite_code(b)
        lid = norm_id(b.get("login_id"))
        check_id_pw(lid, b.get("password"))
        if q("SELECT 1 FROM users WHERE login_id=?", (lid,), one=True):
            raise HttpError(409, "이미 있는 아이디입니다")
        return 200, {"ok": True, "login_id": lid}

    # 아이디·비밀번호 로그인: 새 폰(또는 지문이 바뀐 폰)을 등록 → 관리자 승인 뒤 지문으로 들어옴
    def password_login(self):
        ip = self.ip()
        if too_many(ip):
            raise HttpError(429, "잠시 뒤 다시 시도해 주세요")
        b = self.body()
        lid = norm_id(b.get("login_id"))
        fails = [t for t in PW_FAILS.get(lid, []) if t > now() - 900]
        if len(fails) >= 5:
            raise HttpError(429, "비밀번호를 여러 번 틀려 15분 동안 잠겼습니다")
        u = q("SELECT * FROM users WHERE login_id=?", (lid,), one=True)
        if not u or not verify_pw(str(b.get("password", "")), u["pw_hash"] or ""):
            PW_FAILS[lid] = fails + [now()]
            too_many(ip, add=True)
            raise HttpError(401, "아이디 또는 비밀번호가 맞지 않습니다")
        PW_FAILS.pop(lid, None)
        if u["must_change_pw"] and (u["pw_temp_until"] or 0) < now():
            raise HttpError(401, "임시 비밀번호가 만료되었습니다. 관리자에게 다시 요청해 주세요")
        if u["status"] in ("rejected", "disabled"):
            raise HttpError(403, "접속이 허용되지 않았습니다", {"status": "denied"})
        pub, dname = str(b.get("device_pubkey", "")), str(b.get("device_name", "폰")).strip()[:40]
        try:
            load_pubkey(pub)
        except Exception:
            raise HttpError(400, "기기 키가 올바르지 않습니다")
        dev_id = secrets.token_urlsafe(18)
        q("DELETE FROM devices WHERE user_id=? AND status='pending'", (u["id"],))   # 대기 중인 예전 요청은 새 것으로 바꿈
        q("INSERT INTO devices VALUES(?,?,?,?,?,?,NULL,NULL)", (dev_id, u["id"], pub, dname, "pending", now()))
        audit(u["id"], f"기기 추가 신청(비밀번호) {dev_id[:8]} ip={ip}")
        if u["status"] == "active":
            request_approval(u, {"id": dev_id, "name": dname}, "기기 추가")
        return 200, {"device_id": dev_id, "status": "pending", "nickname": u["nickname"],
                     "message": "이 폰을 등록하려면 관리자 승인이 필요합니다"}

    # 가입
    def signup(self):
        ip = self.ip()
        if too_many(ip):
            raise HttpError(429, "잠시 뒤 다시 시도해 주세요")
        b = self.body()
        code = self.invite_code(b)
        lid, pw = norm_id(b.get("login_id")), b.get("password")
        check_id_pw(lid, pw)
        nick = str(b.get("nickname", "")).strip()[:20]
        env = b.get("env", "main")
        key, secret = str(b.get("api_key", "")).strip(), str(b.get("api_secret", "")).strip()
        pub, dname = str(b.get("device_pubkey", "")), str(b.get("device_name", "폰")).strip()[:40]
        if not nick or env not in ("main", "demo") or not re.fullmatch(r"[A-Za-z0-9]{20,128}", key) \
                or not re.fullmatch(r"[A-Za-z0-9]{20,128}", secret):
            raise HttpError(400, "별명·API 키를 확인해 주세요")
        try:
            load_pubkey(pub)
        except Exception:
            raise HttpError(400, "기기 키가 올바르지 않습니다")
        try:
            uid = verify_binance_key(key, secret, env)
        except ValueError as e:
            too_many(ip, add=True)
            raise HttpError(400, str(e))
        dev_id = secrets.token_urlsafe(18)
        with DB_LOCK, db() as c:   # 초대 코드 사용과 가입을 한 번에 (동시에 두 번 못 쓰게)
            if c.execute("UPDATE invites SET used_at=? WHERE code=? AND used_by IS NULL AND used_at IS NULL", (now(), code)).rowcount != 1:
                raise HttpError(403, "초대 코드가 이미 쓰였습니다")
            u = c.execute("SELECT * FROM users WHERE uid=?", (uid,)).fetchone()
            if u and u["status"] in ("rejected", "disabled"):
                raise HttpError(403, "가입할 수 없는 계정입니다. 관리자에게 문의해 주세요")
            if u:
                raise HttpError(409, f"이 바이낸스 계정은 이미 가입돼 있습니다 (아이디 {u['login_id'] or '-'}). 첫 화면에서 아이디로 로그인해 주세요")
            if c.execute("SELECT 1 FROM users WHERE login_id=?", (lid,)).fetchone():
                raise HttpError(409, "이미 있는 아이디입니다")
            if c.execute("SELECT COUNT(*) FROM users WHERE status IN ('active','pending')").fetchone()[0] >= settings()["max_users"]:
                raise HttpError(403, "가입 인원이 다 찼습니다")
            kind = "새 가입"
            user_id = c.execute("INSERT INTO users(uid,nickname,env,status,api_key_enc,api_secret_enc,key_hint,created,login_id,pw_hash) "
                                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                                (uid, nick, env, "pending", crs_crypto.encrypt(key), crs_crypto.encrypt(secret),
                                 key[:4] + "…" + key[-4:], now(), lid, hash_pw(pw))).lastrowid
            c.execute("UPDATE invites SET used_by=? WHERE code=?", (user_id, code))
            c.execute("INSERT INTO devices VALUES(?,?,?,?,?,?,NULL,NULL)", (dev_id, user_id, pub, dname, "pending", now()))
        user = q("SELECT * FROM users WHERE id=?", (user_id,), one=True)
        audit(user_id, f"{kind} 신청 {dev_id[:8]} ip={ip}")
        request_approval(user, {"id": dev_id, "name": dname}, kind)
        return 200, {"device_id": dev_id, "status": "pending", "message": "관리자 승인을 기다리는 중입니다"}

    def challenge(self):
        if too_many(self.ip()):
            raise HttpError(429, "잠시 뒤 다시 시도해 주세요")
        dev_id = str(self.body().get("device_id", ""))
        nonce = secrets.token_urlsafe(24)
        q("DELETE FROM challenges WHERE expires<?", (now(),))
        q("INSERT INTO challenges VALUES(?,?,?)", (nonce, dev_id, now() + CHALLENGE_TTL))
        return 200, {"nonce": nonce, "message": "crs-login:" + nonce}

    def login(self):
        ip = self.ip()
        if too_many(ip):
            raise HttpError(429, "잠시 뒤 다시 시도해 주세요")
        b = self.body()
        dev_id, nonce, sig = str(b.get("device_id", "")), str(b.get("nonce", "")), str(b.get("signature", ""))
        with DB_LOCK, db() as c:
            ch = c.execute("SELECT * FROM challenges WHERE nonce=?", (nonce,)).fetchone()
            c.execute("DELETE FROM challenges WHERE nonce=?", (nonce,))
        d = q("SELECT * FROM devices WHERE id=?", (dev_id,), one=True)
        if not ch or ch["device_id"] != dev_id or ch["expires"] < now() or not d \
                or not verify_sig(d["pubkey"], "crs-login:" + nonce, sig):
            too_many(ip, add=True)
            raise HttpError(401, "로그인 실패")
        u = q("SELECT * FROM users WHERE id=?", (d["user_id"],), one=True)
        if d["status"] == "pending":
            raise HttpError(403, "관리자 승인을 기다리는 중입니다", {"status": "pending"})
        if d["status"] == "replaced":
            raise HttpError(403, "다른 폰이 승인되어 이 폰은 해제되었습니다.\n이 폰을 다시 쓰려면 '아이디·비밀번호로 다시 등록'을 눌러 주세요.", {"status": "denied"})
        if d["status"] != "active" or u["status"] != "active":
            raise HttpError(403, "접속이 허용되지 않았습니다", {"status": "denied"})
        tok = secrets.token_urlsafe(32)
        q("DELETE FROM sessions WHERE expires<? OR device_id=?", (now(), dev_id))
        q("INSERT INTO sessions VALUES(?,?,?,?,?)", (sha(tok), dev_id, u["id"], now(), now() + SESSION_TTL))
        q("UPDATE devices SET last_login=? WHERE id=?", (now(), dev_id))
        ntok = secrets.token_urlsafe(32)
        q("DELETE FROM notify_tokens WHERE device_id=? OR expires<?", (dev_id, now()))
        q("INSERT INTO notify_tokens VALUES(?,?,?,?)", (sha(ntok), dev_id, u["id"], now() + NOTIFY_TTL))
        cookie = f"crs_s={tok}; Path=/; Max-Age={SESSION_TTL}; HttpOnly; Secure; SameSite=Strict"
        return 200, {"token": tok, "expires_in": SESSION_TTL, "nickname": u["nickname"], "notify_token": ntok,
                     "server_time": now()}, [cookie]

    # 로그인 뒤
    def account(self, u):
        c = ACCOUNT_CACHE.get(u["id"])
        if c and c[0] > now() - 20:
            return c[1]
        key, secret = user_keys(u)
        out = account_view(binance_client(key, secret, u["env"]), folder_path(u) / "state.json", u["env"])
        out["bot"] = bot_status(u)
        ACCOUNT_CACHE[u["id"]] = (now(), out)
        return out

    def save_settings(self, u):
        b = self.body()
        if "plan" in b:   # 타임머신에서 고른 조건 하나: 코인 · 전략 · 방향 · 금액
            if (folder_path(u) / "state.json").exists():
                raise HttpError(409, "봇이 이미 시작돼 조건을 바꿀 수 없습니다. 먼저 '정리하고 끄기'를 해 주세요")
            pl, bt = b["plan"] or {}, backtest_mod()
            coin, strat, direction = pl.get("coin"), pl.get("strategy"), pl.get("dir")
            if coin not in settings()["coins"]:
                raise HttpError(400, f"{coin} 는 쓸 수 없는 코인입니다")
            if strat not in bt.STRATS:
                raise HttpError(400, "전략을 하나 골라 주세요")
            if direction not in bt.DIRS:
                raise HttpError(400, "방향을 골라 주세요")
            try:
                amt = round(float(pl.get("amount")), 2)
            except (TypeError, ValueError):
                raise HttpError(400, "금액은 숫자로 넣어 주세요")
            if amt < 10:
                raise HttpError(400, "금액은 10 USDT 이상이어야 합니다")
            write_bot_config(u, {coin: amt}, strat, direction)
            audit(u["id"], f"조건 {coin} {strat} {direction} {amt}")
        if "coins" in b:
            if (folder_path(u) / "state.json").exists():
                raise HttpError(409, "봇이 이미 시작돼 금액을 바꿀 수 없습니다. 먼저 '정리하고 끄기'를 해 주세요")
            coins = {}
            for k, v in (b["coins"] or {}).items():
                if k not in settings()["coins"]:
                    raise HttpError(400, f"{k} 는 쓸 수 없는 코인입니다")
                try:
                    v = round(float(v), 2)
                except (TypeError, ValueError):
                    raise HttpError(400, "금액은 숫자로 넣어 주세요")
                if v > 0:
                    if v < 10:
                        raise HttpError(400, "코인별 금액은 10 USDT 이상이어야 합니다")
                    coins[k] = v
            write_bot_config(u, coins)
            audit(u["id"], f"금액 {coins}")
        ACCOUNT_CACHE.pop(u["id"], None)
        return 200, bot_status(u)

    def bot_action(self, u, d):
        b = self.body()
        act = b.get("action")
        p = folder_path(u)
        st = bot_status(u)
        ACCOUNT_CACHE.pop(u["id"], None)
        if b.get("trade") or act in ("add", "topup"):
            return self.trade_action(u, d, b, st)
        if act == "start":
            if st["started"]:
                raise HttpError(409, "이미 시작했습니다")
            if not st["coins"]:
                raise HttpError(400, "먼저 설정에서 코인별 금액을 정해 주세요")
            if st["dir"] != "long" and not NO_SYSTEMD:
                for coin, amt in st["coins"].items():
                    why = check_short_ready(u, coin, amt)
                    if why:
                        raise HttpError(400, why)
            rc, out = run_trader(u, "start", *(["--join"] if b.get("join") else []))
            if rc != 0:
                raise HttpError(400, "시작하지 못했습니다: " + out.splitlines()[-1] if out else "시작하지 못했습니다")
            rc, out = systemctl("enable", "--now", f"crs@{u['folder']}")
            audit(u["id"], "봇 시작")
            if rc != 0:
                tg_admin(f"⚠️ {user_line(u)} 봇 서비스 켜기 실패: {esc(out)}")
                raise HttpError(500, "봇 서비스를 켜지 못했습니다 (관리자에게 알림)")
        elif act == "pause":
            how = require_confirm(u, d, b)
            (p / "STOP").write_text("앱에서 일시정지\n", encoding="utf-8")
            audit(u["id"], f"일시정지 ({how} 확인)")
        elif act == "resume":
            try:
                (p / "STOP").unlink()
            except FileNotFoundError:
                pass
            audit(u["id"], "재개")
        elif act == "cancel_exit":   # '다음 매도 후 종료' 예약 취소 → 그대로 계속 매매
            try:
                (p / "EXIT_AFTER").unlink()
            except FileNotFoundError:
                pass
            audit(u["id"], "매도 후 종료 예약 취소")
        elif act == "stop" and b.get("mode") == "after_sell":
            if not st["started"]:
                raise HttpError(409, "시작하지 않았습니다")
            how = require_confirm(u, d, b)
            if slots_flat(p):   # 가진 코인·숏이 없으면 팔 것도 없으니 바로 끔
                finish_bot(u, f"정리하고 끄기 · 포지션 없어 바로 종료 ({how} 확인)")
            else:
                (p / "EXIT_AFTER").write_text("앱에서 다음 매도 후 종료 예약\n", encoding="utf-8")
                try:
                    (p / "STOP").unlink()   # 일시정지 중이면 매도를 못 하므로 풀어 둠
                except FileNotFoundError:
                    pass
                audit(u["id"], f"다음 매도 후 종료 예약 ({how} 확인)")
        elif act == "stop":
            if not st["started"]:
                raise HttpError(409, "시작하지 않았습니다")
            how = require_confirm(u, d, b)
            systemctl("disable", "--now", f"crs@{u['folder']}")
            rc, out = run_trader(u, "flatten", "--all", "--yes")
            if rc != 0:
                tg_admin(f"⛔ {user_line(u)} 정리 실패 (서비스는 꺼짐): {esc(out[-300:])}")
                raise HttpError(500, "정리 중 오류가 났습니다. 관리자가 확인합니다")
            finish_bot(u, f"정리하고 끄기 · 지금 바로 ({how} 확인)")
        else:
            raise HttpError(400, "알 수 없는 동작")
        return 200, bot_status(u)

    def trade_action(self, u, d, b, st):
        """매매 하나씩: add(매매 추가) · topup(금액 추가) · pause/resume · stop(now|after_sell) · cancel_exit"""
        act, p = b.get("action"), folder_path(u)
        if act == "add":
            coin, strat, direction, amt = plan_of(b.get("plan"))
            if any(t["coin"] == coin and t["strategy"] == strat and t["dir"] == direction for t in st["trades"]):
                raise HttpError(400, "같은 코인·전략·방향 매매가 이미 있습니다. 내 계좌에서 그 매매를 눌러 금액을 더해 주세요")
            if len(st["trades"]) >= MAX_TRADES:
                raise HttpError(400, f"매매는 {MAX_TRADES}개까지 함께 돌릴 수 있습니다")
            if direction != "long" and not NO_SYSTEMD:
                why = check_short_ready(u, coin, amt)
                if why:
                    raise HttpError(400, why)
            if not st["started"]:   # 첫 매매 = 봇 시작
                write_bot_config(u, {coin: amt}, strat, direction)
                rc, out = run_trader(u, "start", *(["--join"] if b.get("join") else []))
                if rc != 0:
                    raise HttpError(400, "시작하지 못했습니다: " + (out.splitlines()[-1] if out else ""))
                rc, out = systemctl("enable", "--now", f"crs@{u['folder']}")
                if rc != 0:
                    tg_admin(f"⚠️ {user_line(u)} 봇 서비스 켜기 실패: {esc(out)}")
                    raise HttpError(500, "봇 서비스를 켜지 못했습니다 (관리자에게 알림)")
            else:
                name = "T" + format(int(time.time() * 1000), "x")[-8:]
                rc, out = run_trader(u, "addslot", "--acct", name, "--coin", coin, "--preset", strat, "--dir", direction, "--amount", str(amt),
                                     *(["--join"] if b.get("join") else []))
                if rc != 0:
                    raise HttpError(400, (out.splitlines()[-1] if out else "매매를 더하지 못했습니다"))
            audit(u["id"], f"매매 추가 {coin} {strat} {direction} {amt}" + (" 지금 바로" if b.get("join") else ""))
            return 200, bot_status(u)
        tid = str(b.get("trade") or "")
        t = next((x for x in st["trades"] if x["id"] == tid), None)
        if not t:
            raise HttpError(404, "그 매매를 찾지 못했습니다")
        if act == "topup":
            try:
                amt = round(float(b.get("amount")), 2)
            except (TypeError, ValueError):
                raise HttpError(400, "금액은 숫자로 넣어 주세요")
            if amt < 5:
                raise HttpError(400, "5 USDT 이상 넣어 주세요")
            rc, out = run_trader(u, "topup", "--acct", tid, "--amount", str(amt))
            if rc != 0:
                raise HttpError(400, out.splitlines()[-1] if out else "금액을 더하지 못했습니다")
            audit(u["id"], f"금액 추가 {tid} {amt}")
            return 200, dict(bot_status(u), message=out.splitlines()[-1] if out else "")
        if act == "pause":
            how = require_confirm(u, d, b)
            todo, what = "hold", f"매매 일시정지 {tid} ({how} 확인)"
        elif act == "resume":
            todo, what = "unhold", f"매매 재개 {tid}"
        elif act == "cancel_exit":
            todo, what = "cancel-exit", f"매매 종료 예약 취소 {tid}"
        elif act == "stop":
            how = require_confirm(u, d, b)
            todo = "stop-after" if b.get("mode") == "after_sell" else "stop-now"
            what = f"매매 종료 {tid} {todo} ({how} 확인)"
        else:
            raise HttpError(400, "알 수 없는 동작")
        rc, out = run_trader(u, "slot", "--acct", tid, "--do", todo)
        if rc != 0:
            if todo == "stop-now":
                tg_admin(f"⛔ {user_line(u)} 매매 {esc(tid)} 정리 실패: {esc(out[-300:])}")
            raise HttpError(400, out.splitlines()[-1] if out else "처리하지 못했습니다")
        audit(u["id"], what)
        if (p / "EXITED").exists():   # 마지막 매매를 끝냄 → 봇 끄기
            finish_bot(u, "마지막 매매 종료")
        return 200, bot_status(u)

    def apk(self):
        j = json.loads((RELEASES / "latest.json").read_text(encoding="utf-8"))
        f = RELEASES / Path(j["file"]).name
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.android.package-archive")
        self.send_header("Content-Disposition", f'attachment; filename="{f.name}"')
        self.send_header("Content-Length", str(len(data)))
        self.common_headers()
        self.end_headers()
        self.wfile.write(data)

    def static(self, path):
        """앱 화면(계좌·설정)은 로그인한 기기에만 내줌. 화면에는 전략이 없음."""
        try:
            self.session()
        except HttpError as e:
            raise HttpError(e.status, e.msg)
        rel = path[len("/app"):].lstrip("/") or "index.html"
        f = (WEBAPP / rel).resolve()
        if WEBAPP.resolve() not in f.parents or not f.is_file():
            raise HttpError(404, "없음")
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".svg": "image/svg+xml", ".png": "image/png",
                 ".json": "application/json; charset=utf-8"}.get(f.suffix, "application/octet-stream")
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'")
        self.common_headers()
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


crs_web.bind(sys.modules[__name__])


# ───────── 명령 ─────────
def cmd_serve(a):
    init_db()
    crs_crypto.master_key()
    stop = threading.Event()
    threading.Thread(target=tg_loop, args=(stop,), daemon=True).start()
    threading.Thread(target=transfer_loop, args=(stop,), daemon=True).start()
    srv = ThreadingHTTPServer((a.host, a.port), H)
    log(f"crs-api 시작 http://{a.host}:{a.port}  (데이터 {API_HOME})")
    try:
        srv.serve_forever()
    finally:
        stop.set()


def cmd_telegram(a):
    import getpass
    c = tg_conf()
    if a.from_paper:
        p = json.loads((APP / "paper" / "telegram.json").read_text(encoding="utf-8"))
        c["token"], c["admin_chat"] = p["token"], str(p["chat_id"])
    else:
        tok = getpass.getpass("텔레그램 봇 토큰 (화면에 안 보임): ").strip()
        if tok:
            c["token"] = tok
    write_private(TG_PATH, json.dumps(c, ensure_ascii=False, indent=1))
    me = tg_call("getMe", {})["result"]
    c["bot_username"] = me["username"]
    if not c.get("admin_chat"):
        code = new_code()
        print(f"@{me['username']} 봇에게 텔레그램으로  {code}  를 보내 주세요 (5분 기다림)...")
        off, end = 0, now() + 300
        while now() < end and not c.get("admin_chat"):
            for up in tg_call("getUpdates", {"offset": off, "timeout": 30}, timeout=40).get("result", []):
                off = up["update_id"] + 1
                m = up.get("message") or {}
                if code in (m.get("text") or ""):
                    c["admin_chat"] = str(m["chat"]["id"])
        if not c.get("admin_chat"):
            raise SystemExit("코드를 받지 못했습니다. 다시 실행해 주세요.")
    write_private(TG_PATH, json.dumps(c, ensure_ascii=False, indent=1))
    tg_admin("✅ CRS 앱 서버 관리자 알림이 연결되었습니다.\n명령: /invite 메모 · /users · /disable 번호 · /enable 번호")
    print(f"연결 완료: @{me['username']} (관리자 채팅 연결됨). crs-api 서비스를 다시 시작해 주세요: sudo systemctl restart crs-api")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="CRS 앱 서버 API")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8080)
    s = sub.add_parser("telegram")
    s.add_argument("--from-paper", action="store_true", help="paper/telegram.json 의 봇·채팅을 그대로 씀")
    s = sub.add_parser("invite")
    s.add_argument("memo", nargs="?", default="")
    sub.add_parser("users")
    a = ap.parse_args()
    init_db()
    if a.cmd == "serve":
        cmd_serve(a)
    elif a.cmd == "telegram":
        cmd_telegram(a)
    elif a.cmd == "invite":
        print(f"초대 코드: {make_invite(a.memo)}  (7일, 1번)")
    elif a.cmd == "users":
        print(re.sub(r"</?\w+>", "", users_text() or "가입자가 없습니다").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"))


if __name__ == "__main__":
    main()
