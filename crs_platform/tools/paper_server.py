"""가상매매 로컬 서버 — 웹페이지 버튼으로 가상 투자를 시작·종료하고, 4시간봉 마감마다 확인해 텔레그램으로 알린다.

실행: 프로젝트 폴더의 "run_paper.bat" 더블클릭 (또는  python tools/paper_server.py)
  → http://127.0.0.1:8770/ 가 열리고, 백테스트 화면의 "가상매매 제어판"에서 시작·종료·상황 받기를 누른다.
  이 서버 창(최소화됨)을 닫으면 확인이 멈춘다. 다시 켜면 그동안 마감된 봉부터 이어서 처리한다.
옵션: --no-browser (브라우저를 열지 않음, PC 켤 때 자동 실행용)

가상 계좌는 두 개를 따로 동시에 돌릴 수 있다: 기존 CRS 탭(crs), 롱숏 탭(ls, 롱 + 인버스).
계산·알림은 tools/paper_trader.py 와 같은 코드를 쓴다. 이 PC(127.0.0.1)에서만 접속된다.
"""
import json
import os
import sys
import threading
import time
import types
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paper_trader as pt  # noqa: E402

PORT = int(os.environ.get("PAPER_PORT") or 8770)   # PAPER_PORT: 시험용 다른 포트
URL = f"http://127.0.0.1:{PORT}/"
def write_startup():
    STARTUP.parent.mkdir(parents=True, exist_ok=True)
    STARTUP.write_text(f'@echo off\r\ncd /d "{pt.ROOT}"\r\nstart "공정의뢰서1" /min "{sys.executable}" tools\\paper_server.py --no-browser\r\n',
                       encoding="cp949", errors="replace")


STARTUP = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "가상매매 서버.bat"

LOCK = threading.RLock()        # 상태 파일을 만지는 작업은 한 번에 하나만
WAKE = threading.Event()        # 시작 직후 등 바로 한 번 확인하고 싶을 때
INFO = {"price": {}, "price_at": None, "next": None, "error": None, "checking": False}   # price: 계좌별 현재가


# ───────── 확인 루프 ─────────
def check_once():
    """진행 중인 가상 계좌(기존 CRS 탭, 롱숏 탭)를 모두 확인한다."""
    with LOCK:
        accts = pt.active_accounts()
        if not accts:
            return
        INFO["checking"] = True
        try:
            for acct in accts:
                st, price, _, _ = pt.step(pt.load_state(acct))
                INFO["price"][acct] = price
            INFO.update(price_at=time.time(), error=None)
        finally:
            INFO["checking"] = False


def loop():
    failing = False
    while True:
        other = pt.other_runner()
        if other:  # PowerShell 의 run 이 돌고 있으면 그쪽에 맡기고 기다린다 (알림 두 번 방지)
            INFO["error"] = f"다른 창(PID {other})에서 가상매매를 확인하고 있어 이 서버는 기다리는 중입니다. 그 PowerShell 창을 닫으면 이어받습니다."
            WAKE.wait(30)
            WAKE.clear()
            continue
        if INFO["error"] and INFO["error"].startswith("다른 창"):
            INFO["error"] = None
        pt.PID_FILE.write_text(str(os.getpid()))
        try:
            check_once()
            if failing:
                pt.send("✅ 시세 확인이 다시 정상입니다.")
                failing = False
        except BaseException as e:  # 네트워크 오류 등: 5분 뒤 다시 (SystemExit 포함 — 서버는 계속 살아 있어야 함)
            msg = str(e) if isinstance(e, SystemExit) else repr(e)
            INFO["error"] = msg
            pt.log(f"error: {msg}")
            if not failing and pt.active_accounts():
                try:
                    pt.send(f"⚠️ 시세 확인 중 오류가 났습니다. 5분마다 다시 시도합니다.\n{pt.esc(msg)}"[:500])
                except BaseException:
                    pass
                failing = True
            INFO["next"] = time.time() + 300
            WAKE.wait(300)
            WAKE.clear()
            continue
        now = time.time()
        nxt = (int(now) // pt.BAR + 1) * pt.BAR + 60  # 다음 4시간봉 마감 1분 뒤
        accts = pt.active_accounts()
        INFO["next"] = nxt if accts else None
        if accts:
            prices = [f"[{pt.ACCOUNTS[a]}] {pt.fmt_price(pt.load_state(a), INFO['price'][a])}" for a in accts if INFO["price"].get(a)]
            pt.log(f"next check {pt.fmt_time(nxt)} KST" + (" · 현재가 " + " · ".join(prices) if prices else ""))
        WAKE.wait(max(30, nxt - now))
        WAKE.clear()


# ───────── API ─────────
def run_cmd(fn, **kw):
    """paper_trader 의 명령 함수를 실행하고, 화면 출력·오류 문구를 돌려준다."""
    with LOCK:
        try:
            fn(types.SimpleNamespace(**kw))
            return {"ok": True}
        except SystemExit as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def status():
    c = pt.tg_conf()
    out = {"server": True, "telegram": bool(c.get("token") and c.get("chat_id")), "autostart": STARTUP.exists(),
           "other_runner": pt.other_runner(), "checking": INFO["checking"], "next": INFO["next"], "error": INFO["error"],
           "price_at": INFO["price_at"], "papers": {}}
    for acct in pt.active_accounts():
        st = pt.load_state(acct)
        price = INFO["price"].get(acct)
        eq = pt.value(st, price) if price else (st["cash"] if st["pos"] == 0 else st["entry"]["start"])
        wins = sum(1 for t in st["trades"] if t["pnl"] > 0)
        out["papers"][acct] = {"acct": acct, "price": price,
            "preset": st["preset"], "coin": st["coin"], "ex": st["ex"], "dir": st["dir"], "inverse": bool(st.get("inverse")), "capital": st["capital"],
            "started": st["started"], "report_days": st["report_days"], "pos": st["pos"], "wait_from": st.get("wait_from"),
            "entry": st["entry"], "equity": eq, "cum": (eq / st["capital"] - 1) * 100, "trades": len(st["trades"]), "wins": wins,
            "last_bar": st["last_bar"], "head": pt.head(st),
        }
    try:
        out["log"] = pt.LOG.read_text(encoding="utf-8").splitlines()[-6:]
    except Exception:
        out["log"] = []
    return out


def api(path, body):
    if path == "/api/status":
        return status()
    acct = body.get("acct") if body.get("acct") in pt.ACCOUNTS else "crs"
    if path == "/api/start":
        r = run_cmd(pt.cmd_start, acct=acct, preset=str(body["preset"]).upper(), capital=float(body["capital"]), coin=str(body["coin"]).upper(),
                    ex=body["ex"], dir=body["dir"], report_days=float(body.get("report_days") or 3),
                    wait=bool(body.get("wait")), force=bool(body.get("force")))
        if r["ok"]:
            INFO["price"].pop(acct, None)
            INFO["error"] = None
            WAKE.set()
        return r
    if path == "/api/stop":
        r = run_cmd(pt.cmd_stop, acct=acct)
        INFO["price"].pop(acct, None)
        if not pt.active_accounts():
            INFO["next"] = None
        return r
    if path == "/api/report":
        return run_cmd(pt.cmd_status, acct=acct)
    if path == "/api/check":
        WAKE.set()
        return {"ok": True}
    if path == "/api/telegram":
        return run_cmd(pt.cmd_setup, token=(body.get("token") or "").strip() or None, chat=(body.get("chat") or "").strip() or None)
    if path == "/api/autostart":
        try:
            if body.get("on"):
                STARTUP.parent.mkdir(parents=True, exist_ok=True)
                write_startup()
            else:
                STARTUP.unlink(missing_ok=True)
            return {"ok": True, "autostart": STARTUP.exists()}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    if path == "/api/quit":
        threading.Timer(0.3, lambda: os._exit(0)).start()
        return {"ok": True}
    return None


# ───────── HTTP ─────────
STATIC = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8"}


def allowed_origin(origin):
    if not origin:
        return True
    if origin == "null":  # index.html 을 더블클릭해서 연 경우 (file://)
        return True
    host = urlparse(origin).hostname
    return host in ("127.0.0.1", "localhost")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def cors(self):
        o = self.headers.get("Origin")
        if o and allowed_origin(o):
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Vary", "Origin")

    def reply(self, code, data, ctype="application/json; charset=utf-8"):
        b = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.cors()
        self.end_headers()
        self.wfile.write(b)

    def do_OPTIONS(self):
        self.send_response(204 if allowed_origin(self.headers.get("Origin")) else 403)
        self.cors()
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/api/"):
            if not allowed_origin(self.headers.get("Origin")):
                return self.reply(403, {"ok": False, "error": "forbidden"})
            return self.reply(200, api(path, {}) or {"ok": False, "error": "unknown"})
        # 웹페이지·시세 파일·가상매매 사본만 내준다 (토큰이 든 paper/telegram.json 등은 내주지 않음)
        if path in ("/", "/index.html"):
            f = pt.ROOT / "index.html"
        elif path.startswith("/data/") and path.endswith(".js") and "/" not in path[6:]:
            f = pt.DATA / path[6:]
        elif path in ("/paper/state.js", "/paper/state-ls.js"):
            f = pt.STATE_JS if path == "/paper/state.js" else pt.state_js_file("ls")
        else:
            return self.reply(404, b"not found", "text/plain")
        if not f.exists():
            return self.reply(404, b"not found", "text/plain")
        self.reply(200, f.read_bytes(), STATIC.get(f.suffix, "application/octet-stream"))

    def do_POST(self):
        path = urlparse(self.path).path
        if not path.startswith("/api/") or not allowed_origin(self.headers.get("Origin")):
            return self.reply(403, {"ok": False, "error": "forbidden"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            body = {}
        try:
            res = api(path, body)
        except Exception as e:
            res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        self.reply(200 if res is not None else 404, res or {"ok": False, "error": "unknown"})


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    open_browser = "--no-browser" not in sys.argv
    if os.name == "nt":
        os.system("title 공정의뢰서1")   # 창 이름
    try:   # 예전에 만든 자동 시작 파일의 창 이름도 공정의뢰서1 로 바꿔 둔다
        if STARTUP.exists() and '"공정의뢰서1"' not in STARTUP.read_text(encoding="cp949", errors="replace"):
            write_startup()
    except Exception:
        pass
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:  # 이미 켜져 있음 → 페이지만 연다
        print(f"가상매매 서버가 이미 켜져 있습니다: {URL}")
        if open_browser:
            webbrowser.open(URL)
        return
    other = pt.other_runner()
    if other:
        print(f"⚠️ 다른 창(PID {other})에서 가상매매를 확인하고 있습니다. 그 PowerShell 창을 닫으면 이 서버가 이어받습니다.")
    pt.HOME.mkdir(exist_ok=True)
    pt.log(f"server: {URL}")
    threading.Thread(target=loop, daemon=True).start()
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(URL)).start()
    print(f"가상매매 서버가 켜졌습니다: {URL}  (이 창을 닫으면 확인이 멈춥니다)")
    try:
        srv.serve_forever()
    finally:
        try:
            if pt.PID_FILE.read_text() == str(os.getpid()):
                pt.PID_FILE.unlink()
        except Exception:
            pass


if __name__ == "__main__":
    main()
