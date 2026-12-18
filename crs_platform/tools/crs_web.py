"""CRS 웹페이지 (보기 · 분석 · 시험 전용) — crs_api.py 가 불러 쓴다.

흐름
  1) https://도메인/  → CRS 글자와 아이디·비밀번호만 있는 로그인 화면. 그 밖의 화면·자료는 로그인 전에는 하나도 내주지 않음
  2) 아이디·비밀번호가 맞아도 처음 보는 브라우저면 관리자 텔레그램에 [승인]/[거절]. 승인되면 자동으로 다음 화면으로
     (앱의 새 폰 등록과 같은 규칙). 그 뒤 그 브라우저는 아이디·비밀번호만으로 들어옴
  3) 로그인 뒤 /web/ : 가운데 코인 그래프, 아래 전략 테스터 · 내 매매 · 내 계좌, 오른쪽 관심 코인 · 시험 조건 · 알림 · 내 정보

매매가 안 되는 이유: 웹 세션은 앱 세션과 다른 표(web_sessions)·다른 쿠키(crs_w)를 쓰고, 웹 주소(/api/web/*)에는
봇 시작·정지·금액 설정이 아예 없다. 웹 쿠키로 앱 주소(/api/bot 등)를 불러도 로그인 안 한 것으로 본다.

조건(지표 길이·기준값)을 바꿔 시험하는 것은 관리자가 텔레그램 /owner 번호 로 켠 계정만. 다른 사람에게는 이름만 보인다.
"""
import json
import re
import secrets
import threading
import time
import urllib.parse
from http.cookies import SimpleCookie

A = None   # crs_api 모듈 (bind 로 연결. 직접 import 하면 __main__ 과 따로 두 벌이 생김)

SESSION_TTL = 12 * 3600
BROWSER_TTL = 365 * 86400
TICKET_TTL = 600        # 비밀번호 확인 뒤 승인을 기다리는 시간: 이 안에 승인되면 다시 입력하지 않고 들어옴
MAX_BROWSERS = 5        # 한 사람이 등록해 둘 수 있는 브라우저 (넘으면 오래 안 쓴 것부터 해제)
OWNER_FOLDERS = ["live", "live-testnet"]   # 주인 계정이 볼 수 있는, 앱 밖에서 돌리는 봇 (settings.json 의 owner_folders 로 바꿈)

SCHEMA = """
CREATE TABLE IF NOT EXISTS web_browsers(
  id TEXT PRIMARY KEY, token_hash TEXT UNIQUE, user_id INTEGER, name TEXT, status TEXT,
  created REAL, approved REAL, last_login REAL, ticket_until REAL);
CREATE TABLE IF NOT EXISTS web_sessions(token_hash TEXT PRIMARY KEY, browser_id TEXT, user_id INTEGER, created REAL, expires REAL);
CREATE TABLE IF NOT EXISTS web_users(user_id INTEGER PRIMARY KEY, approved REAL);
"""

_pw_gate = threading.BoundedSemaphore(2)   # 비밀번호 확인(scrypt)은 한 번에 16MB 를 씀: 작은 서버라 동시에 2개까지만
_pw_lock = threading.Lock()
_dummy = {"h": None}
_cache = {}


def bind(mod):
    global A
    A = mod


# ───────── 관리 (텔레그램) ─────────
def drop_sessions(user_id, keep=None):
    A.q("DELETE FROM web_sessions WHERE user_id=? AND token_hash!=?", (user_id, keep or ""))


def toggle_owner(user_id):
    u = A.q("SELECT * FROM users WHERE id=?", (user_id,), one=True)
    if not u:
        return "없는 번호입니다"
    on = not u["is_owner"]
    A.q("UPDATE users SET is_owner=? WHERE id=?", (1 if on else 0, user_id))
    A.audit(user_id, "웹 조건 시험 " + ("켬" if on else "끔"))
    return ("🔬 웹에서 조건을 바꿔 시험할 수 있습니다: " if on else "웹 조건 시험을 껐습니다: ") + A.user_line(u)


def approve_browser(bid, ok):
    b = A.q("SELECT * FROM web_browsers WHERE id=?", (bid,), one=True)
    if not b:
        return "이미 없는 요청입니다"
    if b["status"] != "pending":
        return f"이미 처리됨 ({b['status']})"
    u = A.q("SELECT * FROM users WHERE id=?", (b["user_id"],), one=True)
    if not ok or not u or u["status"] != "active":
        A.q("UPDATE web_browsers SET status='rejected' WHERE id=?", (bid,))
        A.audit(b["user_id"], f"웹 브라우저 거절 {bid[:8]}")
        return "❌ 거절: 웹 로그인"
    activate(u, bid)
    A.audit(u["id"], f"웹 브라우저 승인 {bid[:8]}")
    return f"✅ 승인: {A.user_line(u)} 웹 로그인 ({A.esc(b['name'])})\n이제 이 계정은 다른 PC·브라우저에서도 승인 없이 들어옵니다"


def activate(u, bid):
    """브라우저를 등록하고, 이 계정을 '웹 승인 받음'으로 기록 (다음부터 다른 브라우저도 바로)"""
    A.q("UPDATE web_browsers SET status='active', approved=?, last_login=? WHERE id=?", (A.now(), A.now(), bid))
    A.q("INSERT OR IGNORE INTO web_users VALUES(?,?)", (u["id"], A.now()))
    old = A.q("SELECT id FROM web_browsers WHERE user_id=? AND status='active' ORDER BY last_login DESC", (u["id"],))[MAX_BROWSERS:]
    for o in old:
        remove_browser(u["id"], o["id"])


def web_approved(u):
    """웹 로그인을 한 번이라도 승인받은 계정 (예전에 승인받아 등록된 브라우저가 있는 계정도 포함)"""
    return bool(A.q("SELECT 1 FROM web_users WHERE user_id=?", (u["id"],), one=True)
                or A.q("SELECT 1 FROM web_browsers WHERE user_id=? AND status='active'", (u["id"],), one=True))


def remove_browser(user_id, bid):
    A.q("DELETE FROM web_sessions WHERE user_id=? AND browser_id=?", (user_id, bid))
    A.q("DELETE FROM web_browsers WHERE user_id=? AND id=?", (user_id, bid))


# ───────── 로그인 ─────────
def cookie_of(h, name):
    try:
        c = SimpleCookie(h.headers.get("Cookie") or "").get(name)
    except Exception:
        return None
    return c.value if c and c.value else None


def set_cookie(name, val, ttl):
    return f"{name}={val}; Path=/; Max-Age={int(ttl)}; HttpOnly; Secure; SameSite=Strict"


def browser_name(ua):
    ua = ua or ""
    os_ = next((n for k, n in (("Windows", "윈도우"), ("Android", "안드로이드"), ("iPhone", "아이폰"), ("iPad", "아이패드"),
                               ("Mac OS", "맥"), ("Linux", "리눅스")) if k in ua), "기기")
    br = next((n for k, n in (("Edg", "엣지"), ("Whale", "웨일"), ("SamsungBrowser", "삼성 인터넷"), ("OPR", "오페라"), ("Firefox", "파이어폭스"),
                              ("Chrome", "크롬"), ("Safari", "사파리")) if k in ua), "브라우저")
    return f"{os_} {br}"


def check_password(h, lid, pw):
    """맞으면 사용자. 틀린 횟수는 확인하기 전에 먼저 세어, 동시에 여러 번 보내도 5번까지만 (앱 로그인과 같은 15분 잠금)"""
    if A.too_many(h.ip()):
        raise A.HttpError(429, "잠시 뒤 다시 시도해 주세요")
    with _pw_lock:
        fails = [t for t in A.PW_FAILS.get(lid, []) if t > A.now() - 900]
        if len(fails) >= 5:
            raise A.HttpError(429, "비밀번호를 여러 번 틀려 15분 동안 잠겼습니다")
        A.PW_FAILS[lid] = fails + [A.now()]
    A.too_many(h.ip(), add=True)
    u = A.q("SELECT * FROM users WHERE login_id=?", (lid,), one=True) if lid else None
    if not _pw_gate.acquire(timeout=10):
        raise A.HttpError(429, "잠시 뒤 다시 시도해 주세요")
    try:
        if _dummy["h"] is None:
            _dummy["h"] = A.hash_pw(secrets.token_urlsafe(12))
        # 없는 아이디도 같은 시간이 걸리게 (아이디가 있는지 알 수 없게)
        good = A.verify_pw(pw[:200], (u["pw_hash"] if u else None) or _dummy["h"]) and u is not None and bool(u["pw_hash"])
    finally:
        _pw_gate.release()
    if not good:
        raise A.HttpError(401, "아이디 또는 비밀번호가 맞지 않습니다")
    with _pw_lock:
        A.PW_FAILS.pop(lid, None)
    with A.FAIL_LOCK:   # 맞았으면 이번 시도는 실패로 세지 않음
        if A.FAILS.get(h.ip()):
            A.FAILS[h.ip()].pop()
    return u


def start_session(u, bid):
    tok = secrets.token_urlsafe(32)
    A.q("DELETE FROM web_sessions WHERE expires<? OR browser_id=?", (A.now(), bid))
    A.q("INSERT INTO web_sessions VALUES(?,?,?,?,?)", (A.sha(tok), bid, u["id"], A.now(), A.now() + SESSION_TTL))
    A.q("UPDATE web_browsers SET last_login=?, ticket_until=NULL WHERE id=?", (A.now(), bid))
    A.audit(u["id"], f"웹 로그인 {bid[:8]}")
    return 200, {"status": "ok"}, [set_cookie("crs_w", tok, SESSION_TTL)]


def login(h):
    b = h.body()
    u = check_password(h, A.norm_id(b.get("login_id")), str(b.get("password", "")))
    if u["must_change_pw"] and (u["pw_temp_until"] or 0) < A.now():
        raise A.HttpError(401, "임시 비밀번호가 만료되었습니다. 관리자에게 다시 요청해 주세요")
    if u["status"] == "pending":
        raise A.HttpError(403, "가입 승인을 기다리는 중입니다")
    if u["status"] != "active":
        raise A.HttpError(403, "접속이 허용되지 않았습니다")
    tok = cookie_of(h, "crs_b")
    br = A.q("SELECT * FROM web_browsers WHERE token_hash=? AND user_id=?", (A.sha(tok), u["id"]), one=True) if tok else None
    if br and br["status"] == "active":
        return start_session(u, br["id"])
    tok, bid = secrets.token_urlsafe(32), secrets.token_urlsafe(18)
    name = browser_name(h.headers.get("User-Agent"))
    A.q("DELETE FROM web_browsers WHERE user_id=? AND status!='active'", (u["id"],))
    A.q("INSERT INTO web_browsers VALUES(?,?,?,?,?,?,NULL,NULL,?)", (bid, A.sha(tok), u["id"], name, "pending", A.now(), A.now() + TICKET_TTL))
    # 한 번 승인받은 계정 → 새 PC·브라우저도 바로 (관리자에게는 알림만)
    if web_approved(u):
        activate(u, bid)
        A.audit(u["id"], f"웹 새 브라우저 {bid[:8]} ip={h.ip()}")
        A.tg_admin(f"<b>🖥 웹 로그인 (새 브라우저)</b>\n{A.user_line(u)}\n브라우저: {A.esc(name)}\n접속 위치: {A.esc(h.ip())}\n"
                   "한 번 승인받은 계정이라 바로 들어왔습니다 (보기 전용). 본인이 아니면 비밀번호를 바꿔 주세요.")
        _, body, ck = start_session(u, bid)
        return 200, body, [set_cookie("crs_b", tok, BROWSER_TTL)] + ck
    # 처음 웹에 들어오는 계정 → 관리자 승인 (대기 중이던 예전 요청은 새 것으로 바꿈)
    A.audit(u["id"], f"웹 브라우저 승인 요청 {bid[:8]} ip={h.ip()}")
    A.tg_admin(f"<b>🖥 웹 로그인 승인 요청</b>\n{A.user_line(u)}\n브라우저: {A.esc(name)}\n접속 위치: {A.esc(h.ip())}\n보기 전용입니다 (매매 불가). 본인이 아니면 거절하고 비밀번호를 바꿔 주세요.",
               [[{"text": "✅ 승인", "callback_data": f"wa:{bid}"}, {"text": "❌ 거절", "callback_data": f"wr:{bid}"}]])
    return 200, {"status": "pending"}, [set_cookie("crs_b", tok, BROWSER_TTL)]


def login_wait(h):
    """승인 기다리는 화면이 몇 초마다 물어봄. 비밀번호를 확인한 지 10분 안이고 승인됐으면 들어옴"""
    tok = cookie_of(h, "crs_b")
    br = A.q("SELECT * FROM web_browsers WHERE token_hash=?", (A.sha(tok),), one=True) if tok else None
    if not br or (br["ticket_until"] or 0) < A.now():
        return 200, {"status": "expired"}
    if br["status"] == "pending":
        return 200, {"status": "pending"}
    u = A.q("SELECT * FROM users WHERE id=?", (br["user_id"],), one=True)
    if br["status"] != "active" or not u or u["status"] != "active":
        return 200, {"status": "denied"}
    return start_session(u, br["id"])


def session(h):
    tok = cookie_of(h, "crs_w")
    s = A.q("SELECT * FROM web_sessions WHERE token_hash=?", (A.sha(tok),), one=True) if tok else None
    if not s or s["expires"] < A.now():
        raise A.HttpError(401, "로그인이 필요합니다")
    u = A.q("SELECT * FROM users WHERE id=?", (s["user_id"],), one=True)
    b = A.q("SELECT * FROM web_browsers WHERE id=?", (s["browser_id"],), one=True)
    if not u or u["status"] != "active" or not b or b["status"] != "active":
        A.q("DELETE FROM web_sessions WHERE token_hash=?", (A.sha(tok),))
        raise A.HttpError(401, "접속이 허용되지 않았습니다")
    return u, b, A.sha(tok)


# ───────── 볼 수 있는 봇 (내 앱 봇 + 주인이면 앱 밖에서 돌리는 봇) ─────────
def sources(u):
    out = []
    if u["folder"]:
        out.append({"id": "app", "label": "앱 봇", "path": A.folder_path(u)})
    if u["is_owner"]:
        for name in A.settings().get("owner_folders", OWNER_FOLDERS):
            if re.fullmatch(r"live[a-z0-9-]*", str(name)) and not re.fullmatch(r"live-u\d+", name) and (A.BOTS / name / "state.json").exists():
                out.append({"id": name, "label": f"서버 봇 {name}", "path": A.BOTS / name})
    for s in out:
        s["conf"] = read_json(s["path"] / "config.json") or {}
        s["env"] = s["conf"].get("env", u["env"])
        s["started"] = (s["path"] / "state.json").exists()
    return out


def pick_source(u, qs):
    ss = sources(u)
    sid = (qs.get("src") or [None])[0]
    s = next((x for x in ss if x["id"] == sid), None) if sid else (next((x for x in ss if x["started"]), None) or (ss[0] if ss else None))
    if not s:
        raise A.HttpError(404, "봇이 없습니다")
    return s


def read_json(p):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def bot_view(src):
    bt = A.backtest_mod()
    paused, active = (src["path"] / "STOP").exists(), A.service_active(src["path"].name)
    label = "시작 전" if not src["started"] else "일시정지" if paused else "실행 중" if active or A.NO_SYSTEMD else "꺼짐"
    plans = [{"coins": a.get("coins", {}), "strategy_name": bt.STRATS.get(a.get("preset"), a.get("preset")),
              "dir_name": bt.DIRS.get(a.get("dir", "both"), "")} for a in src["conf"].get("accounts", [])]
    return {"label": label, "dry_run": bool(src["conf"].get("dry_run")), "plans": [p for p in plans if p["coins"]]}


def account(src):
    key = str(src["path"])
    c = _cache.get(key)
    if c and c[0] > A.now() - 20:
        return c[1]
    import live_trader as lt
    accs = src["conf"].get("accounts", [])
    out = {"env": src["env"], "time": A.now(), "spot": [], "futures_usdt": None, "slots": []}
    for a in accs:
        try:
            bn = lt.client(a, dict(src["conf"], dry_run=True))   # 읽기만: 주문 함수는 부르지 않고, 불러도 보내지 않게
        except (Exception, SystemExit) as e:
            out["error"] = f"바이낸스 연결 실패: {getattr(e, 'msg', e)}"
            continue
        r = A.account_view(bn, src["path"] / "state.json", src["env"], only=a.get("name"))
        if r.get("error"):
            out["error"] = r["error"]
        out["spot"] += r.get("spot", [])
        if r.get("futures_usdt") is not None:
            out["futures_usdt"] = str(float(out["futures_usdt"] or 0) + float(r["futures_usdt"]))
        out["slots"] += r["slots"]
    out["bot"] = bot_view(src)
    _cache[key] = (A.now(), out)
    return out


# ───────── 내 매매 기록 (봇 장부 state.json 과 정리하고 끈 예전 장부 state-날짜.json 에서) ─────────
N = r"([\d,]+(?:\.\d+)?)"
S = r"([+-][\d,]+(?:\.\d+)?)"
RE_BUY = re.compile(rf"현물 매수 체결 {N} \w+ @ 평균 {N} \(사용 {N} USDT")
RE_SELL = re.compile(rf"현물 매도 체결 {N} \w+ @ 평균 {N} \(받음 {N} USDT")
RE_SHORT = re.compile(rf"선물 숏 체결 {N} \w+ @ 평균 {N} \(증거금 {N} USDT")
RE_COVER = re.compile(rf"선물 숏 청산 {N} \w+ @ 평균 {N}")
RE_BACK = re.compile(rf"현물로 {N} USDT 회수 \(실현손익 {S}, 펀딩비 {S}, 수수료 {S} USDT\)")


def num(x):
    return float(x.replace(",", ""))


def slot_trades(coin, strat, slot, bar, ended=None):
    """코인 하나의 장부 → 거래 목록. 봇은 매번 가진 돈 전부로 사므로, 파는 기록이 없으면(강제 청산·직접 정리)
    그다음 장부 금액으로 손익을 구하고 note 로 표시한다."""
    out, cur = [], None

    def close(t, price, got, note=None, extra=None):
        cur.update(out_ts=t, out=price, got=got, open=False, note=note, **(extra or {}))
        if got is not None and cur["cost"]:
            cur["pnl_usdt"] = round(got - cur["cost"], 2)
            cur["pnl_pct"] = round((got / cur["cost"] - 1) * 100, 2)
        out.append(cur)

    def new(side, t, m):
        return {"coin": coin, "strategy": strat, "side": side, "in_ts": t, "qty": num(m.group(1)), "in": num(m.group(2)), "cost": num(m.group(3)),
                "open": True, "out_ts": None, "out": None, "pnl_usdt": None, "pnl_pct": None, "note": None}

    for rec in slot.get("log", []):
        t = rec["bar"] + bar
        for step in rec.get("steps") or []:
            step = str(step or "")
            if step.startswith("[dry_run]"):
                continue
            m = RE_BUY.search(step) or RE_SHORT.search(step)
            if m:
                if cur:   # 판 기록 없이 새로 들어감 = 그 사이 강제 청산되었거나 복구로 정리됨
                    close(None, None, num(m.group(3)), "장부 금액으로 계산")
                cur = new(1 if "매수" in step else -1, t, m)
                continue
            m = RE_SELL.search(step)
            if m and cur:
                close(t, num(m.group(2)), num(m.group(3)))
                cur = None
                continue
            b, c = RE_BACK.search(step), RE_COVER.search(step)
            if b and cur:
                close(t, num(c.group(2)) if c else None, num(b.group(1)), None if c else "강제 청산", {"funding": num(b.group(3))})
                cur = None
    if cur:
        if slot.get("pos") == cur["side"]:
            e = slot.get("entry") or {}
            cur["in_ts"] = e.get("ts", cur["in_ts"])
            out.append(cur)
        else:
            close(ended, None, float(slot.get("usdt") or 0), "정리하고 끔" if ended else "장부 금액으로 계산")
    return out


def trades(src):
    bt = A.backtest_mod()
    files = [(p, time.mktime(time.strptime(p.stem[6:], "%Y%m%d-%H%M%S"))) for p in sorted(src["path"].glob("state-*.json"))
             if re.fullmatch(r"state-\d{8}-\d{6}", p.stem)]
    files.append((src["path"] / "state.json", None))
    out = []
    for p, ended in files:
        st = read_json(p) or {}
        for acc in st.get("accounts", {}).values():
            for coin, slot in acc.get("slots", {}).items():
                out += slot_trades(coin, bt.STRATS.get(acc.get("preset"), acc.get("preset")), slot, bt.pt.BAR, ended)
    out.sort(key=lambda t: (t["open"], t["in_ts"]))   # 뒤집으면 보유 중인 것이 맨 위
    done = [t for t in out if not t["open"] and t["pnl_pct"] is not None]
    win, lose = [t for t in done if t["pnl_usdt"] > 0], [t for t in done if t["pnl_usdt"] <= 0]
    avg = lambda x: round(sum(t["pnl_pct"] for t in x) / len(x), 2) if x else None
    return {"trades": out[::-1], "summary": {
        "closed": len(done), "open": sum(t["open"] for t in out), "wins": len(win),
        "win_rate": round(len(win) / len(done) * 100) if done else None, "pnl_usdt": round(sum(t["pnl_usdt"] for t in done), 2),
        "avg_win": avg(win), "avg_loss": avg(lose),
        "best": max((t["pnl_pct"] for t in done), default=None), "worst": min((t["pnl_pct"] for t in done), default=None)}}


# ───────── 주소 ─────────
CSP = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}


def website():
    return A.APP / "server" / "website"


def send_file(h, f):
    if not f.is_file():
        raise A.HttpError(404, "없음")
    data = f.read_bytes()
    h.send_response(200)
    h.send_header("Content-Type", TYPES.get(f.suffix, "application/octet-stream"))
    h.send_header("Cache-Control", "no-cache")
    h.send_header("Content-Security-Policy", CSP)
    h.send_header("X-Robots-Tag", "noindex, nofollow")
    h.common_headers()
    h.send_header("Content-Length", str(len(data)))
    h.end_headers()
    h.wfile.write(data)


def redirect(h, to):
    h.send_response(302)
    h.send_header("Location", to)
    h.send_header("Cache-Control", "no-store")
    h.send_header("Content-Length", "0")
    h.common_headers()
    h.end_headers()


def route(h, method, path):
    if path.startswith("/api/web/"):
        return api(h, method, path[len("/api/web"):])
    if method != "GET":
        raise A.HttpError(405, "없음")
    if path == "/web/login.js":   # 로그인 화면이 쓰는 유일한 공개 파일
        return send_file(h, website() / "login.js")
    try:
        session(h)
    except A.HttpError:
        if path == "/":
            return send_file(h, website() / "login.html")
        if path in ("/web", "/web/"):
            return redirect(h, "/")
        raise
    if path in ("/", "/web"):
        return redirect(h, "/web/")
    name = path[len("/web/"):] or "index.html"
    if not re.fullmatch(r"[a-z0-9._-]+", name) or ".." in name or name == "login.html":
        raise A.HttpError(404, "없음")
    return send_file(h, website() / name)


def api(h, method, path):
    if method == "POST" and h.headers.get("X-CRS") != "1":   # 다른 사이트에서 보내는 요청 막기
        raise A.HttpError(403, "잘못된 요청")
    key = (method, path)
    if key == ("POST", "/login"):
        return login(h)
    if key == ("POST", "/login/wait"):
        return login_wait(h)
    u, br, tok = session(h)
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(h.path).query)
    if key == ("POST", "/logout"):
        A.q("DELETE FROM web_sessions WHERE token_hash=?", (tok,))
        return 200, {"ok": True}, [set_cookie("crs_w", "", 0)]
    if key == ("GET", "/me"):
        return 200, {"nickname": u["nickname"], "login_id": u["login_id"], "must_change_pw": bool(u["must_change_pw"]), "owner": bool(u["is_owner"]),
                     "sources": [{k: s[k] for k in ("id", "label", "env", "started")} for s in sources(u)],
                     "browsers": [{"id": b["id"], "name": b["name"], "last_login": b["last_login"], "here": b["id"] == br["id"]}
                                  for b in A.q("SELECT * FROM web_browsers WHERE user_id=? AND status='active' ORDER BY last_login DESC", (u["id"],))]}
    if key == ("POST", "/password"):
        return A.change_password(u, h.body(), web_keep=tok)
    if u["must_change_pw"]:
        raise A.HttpError(403, "새 비밀번호를 먼저 정해 주세요", {"code": "must_change_pw"})
    if key == ("POST", "/browsers/remove"):
        remove_browser(u["id"], str(h.body().get("id", "")))
        return 200, {"ok": True}
    if key == ("GET", "/account"):
        return 200, account(pick_source(u, qs))
    if key == ("GET", "/performance"):
        return 200, A.performance_of(pick_source(u, qs)["path"])
    if key == ("GET", "/trades"):
        return 200, trades(pick_source(u, qs))
    if key == ("GET", "/notifications"):
        return 200, A.notifications(u, qs) if u["folder"] else {"items": []}
    bt = A.backtest_mod()
    if key == ("GET", "/backtest/options"):
        return 200, dict(bt.options(), **({"tune": bt.TUNE} if u["is_owner"] else {}))
    try:
        if key == ("GET", "/candles"):
            g = lambda k: (qs.get(k) or [""])[0]
            return 200, bt.candles(g("coin"), g("tf") or "4h", float(g("from") or 0), float(g("to") or A.now()))
        if key == ("GET", "/quotes"):
            return 200, bt.quotes((qs.get("coin") or [None])[0])
        if key == ("POST", "/indicators"):
            if not u["is_owner"]:
                raise A.HttpError(403, "지표를 볼 수 없는 계정입니다", {"code": "not_owner"})
            b = h.body()
            return 200, bt.indicators(b.get("coin"), b.get("strategy"), b.get("params"), float(b.get("from") or 0))
        if key == ("GET", "/signals"):   # 그래프에 표시할 전략의 매수·매도 지점 (기본 조건, 처음부터 지금까지 전부)
            g = lambda k: (qs.get(k) or [""])[0]
            r = bt.run(g("coin"), g("strategy"), g("dir"), None, None, days=5000, points=2, all_trades=True)
            return 200, {k: r[k] for k in ("coin", "strategy", "dir", "trades", "open", "recent")}
        if key == ("POST", "/backtest"):
            b = h.body()
            if b.get("params") and not u["is_owner"]:
                raise A.HttpError(403, "조건을 바꿔 시험할 수 없는 계정입니다", {"code": "not_owner"})
            return 200, bt.run(b.get("coin"), b.get("strategy"), b.get("dir"), b.get("start"), b.get("end"), b.get("capital", 1000), b.get("days"),
                               params=b.get("params"), points=700, all_trades=bool(u["is_owner"]))
    except ValueError as e:
        raise A.HttpError(400, str(e))
    raise A.HttpError(404, "없음")
