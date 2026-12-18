// CRS 웹 로그인: 아이디·비밀번호 → (웹에 처음 들어오는 계정이면 관리자 승인 대기) → /web/
"use strict";
const $ = id => document.getElementById(id);
let timer = 0;

async function call(path, body) {
  const r = await fetch("/api/web" + path, { method: "POST", credentials: "same-origin",
    headers: { "X-CRS": "1", "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || "서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요.");
  return j;
}
function waiting(on) {
  $("f").hidden = on; $("wait").hidden = !on;
  clearTimeout(timer);
  if (on) timer = setTimeout(poll, 3000);
}
function handle(r) {
  if (r.status === "ok") { location.replace("/web/"); return; }
  if (r.status === "pending") { waiting(true); return; }
  waiting(false);
  $("err").textContent = r.status === "denied" ? "접속이 허용되지 않았습니다." : "승인 대기 시간이 지났습니다. 다시 로그인해 주세요.";
}
async function poll() {
  try { handle(await call("/login/wait")); } catch (e) { timer = setTimeout(poll, 5000); }   // 잠깐 끊긴 것: 계속 기다림
}
$("f").onsubmit = async ev => {
  ev.preventDefault();
  $("err").textContent = ""; $("go").disabled = true;
  try {
    const r = await call("/login", { login_id: $("id").value.trim(), password: $("pw").value });
    $("pw").value = "";
    handle(r);
  } catch (e) { $("err").textContent = e.message; $("pw").select(); }
  $("go").disabled = false;
};
$("back").onclick = () => { waiting(false); $("err").textContent = ""; $("id").focus(); };
// 다른 사이트의 링크로 들어오면 첫 요청에는 로그인 쿠키가 안 실려 로그인 화면이 나옴 → 이미 로그인돼 있으면 바로 넘어감
fetch("/api/web/me", { credentials: "same-origin" }).then(r => { if (r.ok) location.replace("/web/"); }).catch(() => {});
