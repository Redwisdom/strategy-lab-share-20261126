// CRS 앱 화면 (서버가 로그인한 기기에만 내줌). 전략 정보 없음: 결과(잔고·포지션·알림)와 봇 조작만.
"use strict";
const $ = id => document.getElementById(id);
const P = {}; let seq = 0;
window.__crs = (id, r) => { const f = P[id]; delete P[id]; if (f) f(r); };
function crs(m, a) {   // 앱(네이티브) 기능: 지문·알림 권한·업데이트 설치
  return new Promise(res => {
    if (!window.CRS) return res({ error: "앱에서만 쓸 수 있습니다" });
    const id = "w" + (++seq); P[id] = res; CRS.call(id, m, JSON.stringify(a || {}));
  });
}
async function api(path, body) {
  const opt = { credentials: "same-origin", headers: { "X-CRS": "1" } };
  if (body !== undefined) { opt.method = "POST"; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch("/api" + path, opt);
  const j = await r.json().catch(() => ({}));
  if (r.status === 403 && j.code === "must_change_pw") { forcePw(true); throw new Error(j.error); }
  if (r.status === 401 || r.status === 403) { crs("lock"); throw new Error(j.error || "로그인이 필요합니다"); }
  if (!r.ok) throw new Error(j.error || "오류 " + r.status);
  return j;
}
const fmt = (x, d = 2) => x == null ? "-" : Number(x).toLocaleString("ko-KR", { minimumFractionDigits: d, maximumFractionDigits: d });
const when = t => new Date(t * 1000).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
function toast(m) { const t = $("toast"); t.textContent = m; t.classList.remove("hide"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hide"), 3000); }
window.crsToast = toast;
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }

let ME = {}, BOT = {}, CUR = "tAccount";

// ───────── 탭 ─────────
function showTab(id) {
  id = { alerts: "tAlerts", bot: "tBot", app: "tApp", settings: "tApp", account: "tAccount", backtest: "tBack" }[id] || id;
  CUR = id;
  for (const s of document.querySelectorAll("main section")) s.classList.toggle("hide", s.id !== id);
  for (const b of document.querySelectorAll("nav button")) b.classList.toggle("on", b.dataset.tab === id);
  $("bBell").classList.toggle("on", id === "tAlerts");
  $("bSet").classList.toggle("on", id === "tApp");
  ({ tAccount: loadAccount, tBot: loadBot, tBack: loadBack, tAlerts: loadAlerts, tApp: loadApp })[id]();
}
window.showTab = showTab;
for (const b of document.querySelectorAll("nav button")) b.onclick = () => showTab(b.dataset.tab);

function botBadge(e, b) {
  e.textContent = b.label || "-";
  e.className = "badge " + ({ "실행 중": "on", "일시정지": "warn", "매도 후 종료 예정": "warn", "꺼짐": "bad" }[b.label] || "");
}

// ───────── 내 계좌 ─────────
// 내 봇의 실제 수익률: 서버가 4시간마다 남긴 기록으로 연도별 · 월별 (연도를 누르면 3×4 월 칸)
let perfOpen = null;
async function loadPerf() {
  let r;
  try { r = await api("/performance"); } catch (e) { $("perfSub").textContent = "수익률을 불러오지 못했습니다"; return; }
  const box = $("perfYears"); box.textContent = "";
  if (!r.points) {
    $("perfSub").textContent = "봇이 돌기 시작하면 4시간마다 기록해서 여기에 보여 줍니다.";
    return;
  }
  const p = v => (v > 0 ? "+" : "") + v.toFixed(2) + "%", sg = v => v > 0 ? "up" : v < 0 ? "down" : "";
  const sub = $("perfSub");
  sub.textContent = new Date(r.since * 1000).toLocaleDateString("ko-KR") + " 시작부터 · 누적 ";
  sub.append(el("b", sg(r.total_pct), p(r.total_pct)));
  const years = [...r.yearly].reverse();
  if (!years.some(y => y[0] === perfOpen)) perfOpen = years[0][0];
  for (const [y, v] of years) {
    const row = el("div", "btY" + (y === perfOpen ? " open" : ""));
    row.append(el("span", "", y + "년"), el("b", sg(v), p(v)));
    row.onclick = () => { perfOpen = perfOpen === y ? "" : y; loadPerf(); };
    box.appendChild(row);
    if (y !== perfOpen) continue;
    const grid = el("div", "btMonths"), ms = Object.fromEntries(r.monthly.filter(m => m[0].startsWith(y + "-")).map(m => [+m[0].slice(5), m[1]]));
    for (let m = 1; m <= 12; m++) {
      const c = el("div", "btM"), v2 = ms[m];
      c.append(el("span", "small", m + "월"), el("b", v2 != null ? sg(v2) : "small", v2 != null ? p(v2) : "-"));
      grid.appendChild(c);
    }
    box.appendChild(grid);
  }
}
async function loadAccount() {
  $("accErr").textContent = "";
  loadUpbit();
  try {
    const a = await api("/account");
    BOT = a.bot;
    botBadge($("botBadge"), a.bot);
    $("bBotMenu").classList.toggle("hide", !a.bot.started || a.slots.length > 0);
    const box = $("slots"); box.innerHTML = "";
    let eq = 0, cap = 0;
    for (const s of a.slots) {
      const d = el("div", "slot");
      const top = el("div", "top");
      top.append(el("span", "coin", s.coin + (s.strategy_name ? " · " + short(s.strategy_name) : "")),
        el("span", s.pnl_pct > 0 ? "up" : s.pnl_pct < 0 ? "down" : "", s.pnl_pct == null ? "-" : (s.pnl_pct > 0 ? "+" : "") + fmt(s.pnl_pct) + "%"));
      d.append(top);
      d.append(el("div", "small", (s.dir_name ? s.dir_name + " · " : "") + s.position + (s.waiting ? " · 다음 신호 기다림" : "")
        + (s.hold ? " · ⏸ 일시정지" : "") + (s.exit_after ? " · 🏁 다음 매도 때 종료" : "") + (s.paused ? " · ⛔ 멈춤(관리자 확인 중)" : "")));
      const basis = s.price_basis === "entry" ? "체결가 " : s.price_basis === "bar" ? new Date(s.price_at * 1000).getHours() + "시 마감가 " : "현재가 ";
      d.append(el("div", "small", "평가 " + fmt(s.equity) + " / 원금 " + fmt(s.capital) + " USDT · " + basis + fmt(s.price) + " · 수수료 뺌"));
      if (a.bot.started) {
        d.classList.add("tap"); d.onclick = () => (s.id ? tradeMenu(s) : botMenu());
        d.append(el("div", "small tapHint", "눌러서 금액 추가 · 일시정지 · 종료 ›"));
      }
      box.append(d);
      if (s.equity != null) { eq += s.equity; cap += s.capital; }
    }
    if (a.slots.length) {
      const pct = cap ? (eq / cap - 1) * 100 : 0;
      $("total").textContent = fmt(eq) + " USDT";
      $("totalSub").textContent = "원금 " + fmt(cap) + " · " + (pct >= 0 ? "+" : "") + fmt(pct) + "%";
      $("totalSub").className = "small " + (pct > 0 ? "up" : pct < 0 ? "down" : "");
    } else {
      $("total").textContent = "시작 전";
      $("totalSub").textContent = "'타임머신'에서 조건을 고르고 '자동매매'에서 시작하세요.";
    }
    const bl = $("balances"); bl.innerHTML = "";
    for (const b of a.spot || []) {
      const li = el("div", "li"); li.append(el("span", "", "현물 " + b.asset), el("b", "", fmt(+b.free + +b.locked, b.asset === "USDT" ? 2 : 6)));
      bl.append(li);
    }
    if (a.futures_usdt != null) { const li = el("div", "li"); li.append(el("span", "", "선물 USDT"), el("b", "", fmt(a.futures_usdt))); bl.append(li); }
    if (a.error) $("accErr").textContent = a.error;
    loadPerf();
  } catch (e) { $("accErr").textContent = e.message; }
}

// ───────── 자동매매 (조건은 타임머신에서 고름) ─────────
async function loadBot() {
  $("botErr").textContent = "";
  if (!BT) loadBack();   // 코인·전략 이름과 환율
  try {
    BOT = await api("/bot");
    botBadge($("botBadge2"), BOT);
    $("botEnv").textContent = (BOT.env === "demo" ? "데모 계정" : "실제 계정") + (BOT.dry_run ? " · 시험 모드(주문 안 냄)" : "");
    const started = BOT.started, n = (BOT.trades || []).length;
    $("bStart").textContent = started ? "매매 추가" : "매매 시작";
    $("botHelp").textContent = started
      ? (BOT.paused ? "일시정지 중: 새 주문을 내지 않습니다. 가지고 있는 코인·포지션은 그대로입니다."
        : BOT.exit_after ? "종료 예약: 전략이 다음에 팔 때(숏이면 숏을 끝낼 때) 정리하고 봇을 끕니다. 그때까지 새로 사지 않습니다."
        : `매매 ${n}개 진행 중 · 4시간마다 봉 마감 직후 확인해 신호가 바뀌면 매매합니다.`)
      : "아직 시작하지 않았습니다.";
    $("actHelp").textContent = started ? "같은 API 키로 매매를 여러 개 함께 돌립니다. 매매마다 돈과 장부가 따로입니다. 금액 추가·일시정지·종료는 '내 계좌'에서 그 매매를 눌러 주세요." : "";
    showPlan();
  } catch (e) { $("botErr").textContent = e.message; }
}
// 매매 조건: 시작 전에는 타임머신에서 고른 것(PICK) → 없으면 저장된 조건, 시작 뒤에는 저장된 조건
let PICK = null;
function savedPlan() {
  const c = Object.entries(BOT.coins || {});
  return c.length === 1 ? { coin: c[0][0], strategy: BOT.strategy, dir: BOT.dir, amount: c[0][1],
    coinName: (BT && BT.coins.find(x => x.code === c[0][0]) || {}).name || c[0][0], strategyName: BOT.strategy_name, dirName: BOT.dir_name } : null;
}
function curPlan() { return PICK || (!BOT.started ? savedPlan() : null); }
function showPlan() {
  const p = curPlan(), started = BOT.started, v = $("planView");
  v.textContent = "";
  if (p) { li(v, "코인", p.coinName); li(v, "전략", p.strategyName); li(v, "방향", p.dirName); }
  $("planHint").textContent = p ? "타임머신에서 다른 조건을 고르면 바뀝니다."
    : "타임머신에서 코인·전략·방향을 하나씩 고른 뒤 '이 조건으로 자동매매'를 눌러 주세요." + (started ? " 지금 매매와 함께 하나 더 돌립니다." : "");
  $("bStart").classList.toggle("hide", !p);
  $("amtBox").classList.toggle("hide", !p);
  planKrw();
  if (p) { planState(p); planFree(); }
}
// 운용 금액: 지금 넣을 수 있는 최대 금액(다른 매매에 묶이지 않은 현물 USDT)을 자동으로 채움. 직접 고치면 그대로 둠
let AMT_TYPED = false, FREE = null;
async function planFree() {
  $("planMax").textContent = "넣을 수 있는 금액 확인 중…";
  try {
    FREE = (await api("/bot/free")).usdt;
    if (!AMT_TYPED) { $("planAmt").value = FREE >= 10 ? FREE : ""; planKrw(); }
    showMax("planMax", "bPlanMax", FREE, 10);
  } catch (e) { FREE = null; $("planMax").textContent = ""; $("bPlanMax").classList.add("hide"); }
}
$("bPlanMax").onclick = () => { if (FREE >= 10) { $("planAmt").value = FREE; AMT_TYPED = false; planKrw(); } };
// 최대액 줄: "최대 123.45 USDT" + [최대로] (다른 매매에 묶이지 않은 현물 USDT)
function showMax(textId, btnId, free, min) {
  const t = $(textId); t.textContent = "";
  if (free >= min) {
    t.append("넣을 수 있는 최대 ", el("b", "", fmt(free) + " USDT"));
  } else t.textContent = `넣을 수 있는 USDT 가 ${fmt(free)} 뿐입니다. 바이낸스 현물 지갑에 USDT 를 ${min} 이상 넣어 주세요.`;
  $(btnId).classList.toggle("hide", !(free >= min));
}
// 언제 들어갈지: 다음 신호부터(기본) · 지금 바로(지금 전략 상태대로). 지금 전략 상태를 함께 보여 줌
let JOIN = false, planSeq = 0, NOWPOS;
const pickWhen = chipGroup($("planWhen"), [["0", "다음 신호부터"], ["1", "지금 바로"]], v => { JOIN = v === "1"; whenText(); });
pickWhen("0");
function whenText() {
  const st = NOWPOS === undefined ? "확인 중…" : NOWPOS === null ? "확인하지 못함" : { 1: "매수(롱) 중", "-1": "숏 중", 0: "현금(쉬는 중)" }[NOWPOS];
  $("planNow").textContent = `지금 이 전략은 ${st}. ` + (JOIN
    ? (NOWPOS === 0 ? "지금은 살 때가 아니라서 다음 매수(또는 숏) 신호 때 들어갑니다."
      : "시작하면 바로 지금 전략 상태대로 들어갑니다 (이미 오른·내린 뒤일 수 있음).")
    : "지금은 사지 않고, 전략 신호가 바뀌는 때부터 따라갑니다.");
}
async function planState(p) {
  const my = ++planSeq; NOWPOS = undefined; whenText();
  try {
    const r = await api("/backtest", { coin: p.coin, strategy: p.strategy, dir: p.dir, days: 3, capital: 100 });
    if (my === planSeq) { NOWPOS = r.open ? r.open.side : 0; whenText(); }
  } catch (e) { if (my === planSeq) { NOWPOS = null; whenText(); } }
}
function planKrw() {
  const v = +$("planAmt").value, k = BT && BT.usdt_krw;
  $("planKrw").textContent = k && v > 0 ? `≈ ${Math.round(v * k).toLocaleString()}원` : "";
}
$("planAmt").oninput = () => { AMT_TYPED = true; planKrw(); };
$("bPlanPick").onclick = () => showTab("tBack");
// 봇 조작 뒤 지금 보고 있는 탭을 새로 그림 (시작은 자동매매 탭, 일시정지·종료는 내 계좌에서)
function reloadCur() {
  const cur = document.querySelector("nav button.on");
  if (cur && cur.dataset.tab === "tAccount") loadAccount(); else loadBot();
}
async function botDo(body, msg) {
  $("botErr").textContent = "";
  for (const b of document.querySelectorAll("#actCard button")) b.disabled = true;
  try { await api("/bot", body); toast(msg); } catch (e) { $("botErr").textContent = e.message; toast(e.message); }
  for (const b of document.querySelectorAll("#actCard button")) b.disabled = false;
  reloadCur();
}

$("bStart").onclick = async () => {
  $("botErr").textContent = "";
  const p = curPlan(), amt = +$("planAmt").value;
  if (!p) { $("botErr").textContent = "먼저 타임머신에서 조건을 골라 주세요."; return; }
  if (!(amt >= 10)) { $("botErr").textContent = "운용 금액을 10 USDT 이상 넣어 주세요."; return; }
  const env = BOT.env === "demo" ? "데모 계정" : "실제 계정 (실제 돈으로 매매합니다)";
  const when = JOIN ? (NOWPOS === 0 ? "지금 전략이 현금이라 다음 매수(또는 숏) 신호 때 들어갑니다." : "지금 바로 전략 상태대로 들어갑니다.") : "다음 매매 신호부터 따라갑니다.";
  if (!confirm(`${BOT.started ? "매매를 하나 더합니다" : "봇을 시작합니다"}.\n${env}\n\n${p.coinName} · ${p.strategyName} · ${p.dirName}\n운용 금액 ${fmt(amt)} USDT\n\n${when}`)) return;
  $("botErr").textContent = ""; $("bStart").disabled = true;
  try {
    await api("/bot", { action: "add", join: JOIN, plan: { coin: p.coin, strategy: p.strategy, dir: p.dir, amount: amt } });
    JOIN = false; pickWhen("0");
    PICK = null; $("planAmt").value = ""; AMT_TYPED = false;
    toast(BOT.started ? "매매를 더했습니다" : "시작했습니다");
  } catch (e) { $("botErr").textContent = e.message; }
  $("bStart").disabled = false;
  loadBot();
};

// 확인 창 (아래에서 올라오는 칸)
function sheet(title, text) {
  $("shTitle").textContent = title; $("shText").textContent = text || "";
  $("shChoices").textContent = ""; $("shErr").textContent = "";
  $("shPw").classList.add("hide"); $("shPwIn").value = "";
  $("shAmt").classList.add("hide"); $("shAmtIn").value = ""; $("shAmtKrw").textContent = "";
  $("shAmtIn").placeholder = "더할 금액 (USDT, 5 이상)"; $("bShAmt").textContent = "더하기";
  $("shAmtMax").textContent = ""; $("bShMax").classList.add("hide"); $("bShMax").onclick = null;
  $("shAmtAdd").classList.add("hide"); $("shAmtAdd").textContent = "";
  $("sheet").classList.remove("hide");
}
const closeSheet = () => $("sheet").classList.add("hide");
// 폰의 뒤로가기 (앱이 부름): 열린 확인 창이 있으면 그것만 닫고 true. 아니면 false → 앱이 '한 번 더 누르면 종료'
window.crsBack = () => { if (!$("sheet").classList.contains("hide")) { closeSheet(); return true; } return false; };
$("bShCancel").onclick = closeSheet;
$("sheet").onclick = e => { if (e.target.id === "sheet") closeSheet(); };

// 중요한 동작은 지문(앱이 이 기기 키로 서명)으로 한 번 더 확인. 지문을 못 쓰면(옛 앱·'비밀번호로') 비밀번호로.
async function guarded(body, okMsg, title, sub, path = "/bot") {
  $("botErr").textContent = "";
  let ch = null;
  try { ch = await api("/confirm/challenge", {}); } catch (e) { $("botErr").textContent = e.message; toast(e.message); return; }
  const r = await crs("confirm", { message: ch.message, title, subtitle: sub });
  if (r.signature) {
    closeSheet();
    const b = Object.assign({}, body, { nonce: ch.nonce, signature: r.signature });
    if (path === "/bot") return botDo(b, okMsg);
    try { await api(path, b); toast(okMsg); } catch (e) { toast(e.message); }
    return reloadCur();
  }
  if (r.code === "cancel") return;
  sheet(title, sub + "\n\n앱 로그인 비밀번호로 한 번 더 확인합니다.");
  $("shPw").classList.remove("hide"); $("shPwIn").focus();
  $("bShPw").onclick = async () => {
    $("shErr").textContent = ""; $("bShPw").disabled = true;
    try {
      await api(path, Object.assign({}, body, { password: $("shPwIn").value }));
      closeSheet(); toast(okMsg); reloadCur();
    } catch (e) { $("shErr").textContent = e.message; $("shPwIn").select(); }
    $("bShPw").disabled = false;
  };
}
$("bShPw").onclick = null;
$("shPwIn").onkeydown = e => { if (e.key === "Enter") $("bShPw").click(); };

function opt(label, desc, cls, fn) {
  const b = el("button", "choice " + cls); b.append(el("b", "", label), el("span", "small", desc)); b.onclick = fn;
  $("shChoices").append(b);
}
// 내 계좌에서 내 봇을 누르면: 일시정지(또는 다시 켜기) · 종료 · 종료 예약 취소
function botMenu() {
  if (!BOT.started) return;
  sheet("내 자동매매", `${BOT.label} · ${BOT.strategy_name} · ${BOT.dir_name}`);
  if (BOT.paused) opt("다시 켜기", "다음 신호부터 다시 주문합니다.", "", () => { closeSheet(); botDo({ action: "resume" }, "다시 켰습니다"); });
  else opt("일시정지", "새 주문을 내지 않습니다. 가지고 있는 코인·포지션은 그대로 둡니다.", "",
    () => guarded({ action: "pause" }, "일시정지했습니다", "일시정지", "새 주문을 내지 않습니다. 가지고 있는 코인·포지션은 그대로 둡니다."));
  if (BOT.exit_after) opt("종료 예약 취소", "다음 매도 후 끄기를 취소하고 평소처럼 계속 매매합니다.", "", () => { closeSheet(); botDo({ action: "cancel_exit" }, "종료 예약을 취소했습니다"); });
  opt("종료 (정리하고 끄기)", "지금 바로 팔고 끄거나, 다음 자동 매도 때 팔고 끕니다.", "danger", stopMenu);
}
$("bBotMenu").onclick = botMenu;
function stopMenu(trade) {
  const t = trade ? { trade } : {}, what = trade ? "이 매매" : "봇", whatO = trade ? "이 매매를" : "봇을";
  const last = !trade || (BOT.trades || []).length <= 1;
  sheet(trade ? "이 매매 끝내기" : "정리하고 끄기", (trade && !last ? "다른 매매는 그대로 계속합니다. " : "") + "어떻게 끝낼지 골라 주세요.");
  opt("지금 바로 정리하고 끝내기", `가진 코인을 지금 시장가로 팔고 선물 숏을 닫은 뒤 ${whatO} 끝냅니다. 돈은 현물 USDT 로 남습니다.`, "danger",
    () => guarded({ ...t, action: "stop", mode: "now" }, "정리하고 끝냈습니다", "지금 바로 정리하고 끝내기", `가진 코인을 지금 시장가로 팔고 숏을 닫은 뒤 ${whatO} 끝냅니다.`));
  opt("다음 자동 매도 때 팔고 끝내기", "전략이 다음에 팔 때(숏이면 숏을 끝낼 때) 정리하고 끝냅니다. 그때까지 새로 사지 않습니다. 지금 가진 게 없으면 바로 끝냅니다.", "",
    () => guarded({ ...t, action: "stop", mode: "after_sell" }, "다음 매도 때 끝내도록 예약했습니다", "다음 매도 후 끝내기", `다음 매도 신호 때 팔고 ${whatO} 끝냅니다.`));
}
// 내 계좌에서 매매 하나를 누르면: 금액 추가 · 일시정지(다시 켜기) · 종료 예약 취소 · 종료
function tradeMenu(s) {
  const t = { trade: s.id };
  sheet(`${s.coin} · ${short(s.strategy_name || "")}`, `${s.dir_name || ""} · 원금 ${fmt(s.capital)} USDT · ${s.position}`);
  opt("금액 추가", "이 매매에 돈을 더 넣습니다. 코인을 들고 있으면 그만큼 바로 더 사고, 현금·숏이면 다음 진입 때 함께 씁니다.", "", () => amountSheet(s));
  if (s.hold) opt("다시 켜기", "다음 신호부터 다시 주문합니다.", "", () => { closeSheet(); botDo({ ...t, action: "resume" }, "다시 켰습니다"); });
  else opt("일시정지", "이 매매만 새 주문을 내지 않습니다. 가지고 있는 코인·포지션은 그대로 둡니다.", "",
    () => guarded({ ...t, action: "pause" }, "일시정지했습니다", "이 매매 일시정지", "새 주문을 내지 않습니다. 가지고 있는 코인·포지션은 그대로 둡니다."));
  if (s.exit_after) opt("종료 예약 취소", "다음 매도 때 끝내기를 취소하고 평소처럼 계속 매매합니다.", "", () => { closeSheet(); botDo({ ...t, action: "cancel_exit" }, "종료 예약을 취소했습니다"); });
  opt("이 매매 끝내기", "지금 바로 팔고 끝내거나, 다음 자동 매도 때 팔고 끝냅니다.", "danger", () => stopMenu(s.id));
}
function amountSheet(s) {
  sheet(`금액 추가 · ${s.coin} · ${short(s.strategy_name || "")}`, "바이낸스 현물 USDT 중 다른 매매에 묶이지 않은 돈에서 더합니다.");
  $("shAmt").classList.remove("hide"); $("shAmtIn").focus();
  let typed = false, free = null;
  const krw = () => { const v = +$("shAmtIn").value, k = BT && BT.usdt_krw; $("shAmtKrw").textContent = k && v > 0 ? `≈ ${Math.round(v * k).toLocaleString()}원` : ""; };
  $("shAmtIn").oninput = () => { typed = true; krw(); };
  $("bShMax").onclick = () => { if (free >= 5) { $("shAmtIn").value = free; typed = false; krw(); } };
  // 지금 더할 수 있는 최대 금액을 채워 둠 (직접 고치면 그대로 둠)
  $("shAmtMax").textContent = "넣을 수 있는 금액 확인 중…";
  api("/bot/free").then(r => {
    free = r.usdt;
    if (!typed && free >= 5) { $("shAmtIn").value = free; krw(); }
    showMax("shAmtMax", "bShMax", free, 5);
  }).catch(() => { $("shAmtMax").textContent = ""; });
  $("bShAmt").onclick = async () => {
    const v = +$("shAmtIn").value;
    if (!(v >= 5)) { $("shErr").textContent = "5 USDT 이상 넣어 주세요."; return; }
    $("shErr").textContent = ""; $("bShAmt").disabled = true;
    try {
      const r = await api("/bot", { action: "topup", trade: s.id, amount: v });
      closeSheet(); toast(r.message || "금액을 더했습니다"); reloadCur();
    } catch (e) { $("shErr").textContent = e.message; }
    $("bShAmt").disabled = false;
  };
}

// ───────── 알림 (오른쪽 위 종 아이콘, 안 본 알림이 있으면 빨간 점) ─────────
const SEEN = "crsAlertsSeen";
function markSeen(items) {
  const t = Math.max(0, ...items.map(i => i.t || 0));
  if (t > +(localStorage.getItem(SEEN) || 0)) localStorage.setItem(SEEN, t);
  $("bellDot").classList.add("hide");
}
async function checkBell() {
  try {
    const r = await api("/notifications?since=" + (+(localStorage.getItem(SEEN) || 0)));
    if ($("bBell").classList.contains("on")) { if (r.items.length) loadAlerts(); return; }
    $("bellDot").classList.toggle("hide", !r.items.length);
  } catch (e) { /* 다음에 다시 */ }
}
$("bBell").onclick = () => showTab("tAlerts");
$("bSet").onclick = () => showTab("tApp");
setInterval(() => { if (!document.hidden) checkBell(); }, 60000);
async function loadAlerts() {
  try {
    const r = await api("/notifications");
    markSeen(r.items);
    const box = $("alerts"); box.innerHTML = "";
    for (const it of r.items) {
      const d = el("div", "alert" + (it.level === "error" ? " error" : ""));
      d.append(el("div", "when", when(it.t)), el("div", "", it.text));
      box.append(d);
    }
    $("alertsEmpty").textContent = r.items.length ? "" : "아직 알림이 없습니다. 매수·매도가 있으면 여기에 쌓입니다.";
  } catch (e) { $("alertsEmpty").textContent = e.message; }
}

// ───────── 앱 ─────────
function setBtn(e, ok, label, fn) {
  e.textContent = ok ? "켜짐 ✓" : label; e.classList.toggle("done", ok); e.onclick = ok ? null : fn;
}
// ───────── 업비트: 원화 → USDT → 내 바이낸스 ─────────
let UPB = null, upTimer = null;
const won = v => Math.floor(+v || 0).toLocaleString() + "원";
async function loadUpbit() {
  try { UPB = await api("/upbit"); } catch (e) { $("upNow").textContent = e.message; return; }
  const box = $("upList"); box.textContent = "";
  const act = UPB.transfers.find(t => t.active);
  if (!UPB.connected) $("upNow").textContent = "설정(톱니바퀴) → 업비트 연동을 먼저 해 주세요. 그다음엔 케이뱅크 원화를 USDT 로 바꿔 바이낸스까지 보냅니다.";
  else if (UPB.error) $("upNow").textContent = UPB.error;
  else $("upNow").textContent = `업비트 원화 ${won(UPB.krw)}` + (UPB.usdt > 0 ? ` · USDT ${fmt(UPB.usdt)}` : "") + (UPB.address_ok ? "" : " · ⚠️ 바이낸스 주소 등록 필요 (설정 → 업비트 연동)");
  for (const t of UPB.transfers.slice(0, 3)) {
    const d = el("div", "li"); d.style.alignItems = "center";
    const got = t.arrived ? ` → ${fmt(t.arrived)} USDT` : t.usdt ? ` → ${fmt(t.usdt)} USDT` : "";
    const left = el("div", ""); left.append(el("div", "", `${won(t.spend || t.krw)}${got}`), el("div", "small", when(t.created)));
    d.append(left, el("span", t.state === "done" ? "up" : t.state === "failed" ? "down" : "", t.waiting ? "출금 지연 기다림" : t.label));
    box.append(d);
    if (t.note && t === UPB.transfers[0] && !t.active) box.append(el("div", "small err", t.note));
  }
  $("bUpSend").disabled = !!act;
  $("bUpSend").textContent = act ? "송금 진행 중 · " + (act.waiting ? "출금 지연 기다림" : act.label) : "원화 보내기";
  clearTimeout(upTimer);
  if (act && CUR === "tAccount") upTimer = setTimeout(loadUpbit, 15000);   // 진행 중이면 15초마다 새로
}
$("bUpSend").onclick = () => {
  if (!UPB || !UPB.connected) { showTab("settings"); return; }
  if (!UPB.address_ok) { toast("설정 → 업비트 연동에서 바이낸스 주소를 먼저 등록해 주세요"); showTab("settings"); return; }
  const two = UPB.two_factor_names[UPB.two_factor] || "2채널";
  sheet("원화 → 바이낸스", "어디 있는 원화를 보낼까요?");
  opt("케이뱅크에서 입금해서", `업비트가 케이뱅크에서 원화를 가져옵니다. 폰에 오는 ${two} 인증을 승인해 주세요. 그다음 USDT 로 바꿔 바이낸스로 보냅니다.`, "", () => sendAmount("bank"));
  opt("업비트에 있는 원화로", `업비트 원화 ${won(UPB.krw)} 중에서 USDT 로 바꿔 바이낸스로 보냅니다.`, "", () => sendAmount("upbit"));
};
function sendAmount(src) {
  const max = src === "upbit" ? Math.floor(UPB.krw / 1.0005) : null;
  sheet(src === "bank" ? "케이뱅크 → 바이낸스" : "업비트 원화 → 바이낸스",
    (src === "upbit" ? `최대 ${won(max)} (업비트 수수료 0.05% 빼고). ` : "") + `최소 ${won(UPB.min_krw)}. 업비트 출금 수수료가 조금 빠집니다. 원화 입금 직후엔 업비트 출금 지연으로 바이낸스 도착이 늦어질 수 있습니다 (풀리면 자동으로 보냄).`);
  $("shAmt").classList.remove("hide");
  $("shAmtIn").placeholder = "보낼 원화 (원)"; $("shAmtIn").min = UPB.min_krw;
  // 금액 버튼: 누를 때마다 보낼 원화에 더함 (업비트 원화로 보낼 땐 최대까지만)
  const add = $("shAmtAdd");
  for (const [n, label] of [[1000, "+1천원"], [10000, "+1만원"], [100000, "+10만원"], [1000000, "+100만원"]]) {
    const b = el("button", "", label);
    b.onclick = () => { let v = Math.floor(+$("shAmtIn").value || 0) + n; if (max !== null) v = Math.min(v, max); $("shAmtIn").value = v; $("shAmtIn").oninput(); };
    add.append(b);
  }
  const clr = el("button", "", "지우기");
  clr.onclick = () => { $("shAmtIn").value = ""; $("shAmtIn").oninput(); };
  add.append(clr);
  add.classList.remove("hide");
  if (max >= UPB.min_krw) {
    $("shAmtMax").textContent = ""; $("shAmtMax").append("최대 ", el("b", "", won(max)));
    $("bShMax").classList.remove("hide"); $("bShMax").onclick = () => { $("shAmtIn").value = max; $("shAmtIn").oninput(); };
  }
  $("shAmtIn").oninput = () => { $("shAmtKrw").textContent = +$("shAmtIn").value > 0 ? won($("shAmtIn").value) : ""; };
  $("shAmtIn").oninput();
  $("bShAmt").textContent = "보내기";
  $("bShAmt").onclick = () => {
    const v = Math.floor(+$("shAmtIn").value);
    if (!(v >= UPB.min_krw)) { $("shErr").textContent = `${won(UPB.min_krw)} 이상 넣어 주세요.`; return; }
    if (max !== null && v > max) { $("shErr").textContent = `업비트 원화로는 ${won(max)}까지 보낼 수 있습니다.`; return; }
    guarded({ source: src, krw: v }, "송금을 시작했습니다. 진행 상황은 알림으로 알려 드립니다", "원화 → 바이낸스 " + won(v),
      "USDT 로 바꿔 내 바이낸스로 보냅니다.", "/upbit/send");
  };
}
// 설정: 업비트 연동
let UP2 = "kakao";
const pick2fa = chipGroup($("up2fa"), [["kakao", "카카오톡"], ["naver", "네이버"], ["hana", "하나인증서"]], v => { UP2 = v; });
async function loadUpSet() {
  $("upErr").textContent = "";
  let s;
  try { s = await api("/upbit"); } catch (e) { $("upSetInfo").textContent = e.message; return; }
  UPB = s;
  pick2fa(s.two_factor);
  $("upSetup").classList.toggle("hide", s.connected && s.address_ok);
  $("upKey").classList.toggle("hide", s.connected); $("upSecret").classList.toggle("hide", s.connected);
  $("bUpSave").textContent = s.connected ? "인증 방법 저장" : "연동하기";
  $("bUpOff").classList.toggle("hide", !s.connected);
  $("upAddr").textContent = s.binance_address ? "내 바이낸스 USDT 주소 (트론 TRC20)\n" + s.binance_address : "바이낸스 입금 주소를 읽지 못했습니다 (바이낸스 API 키 '읽기' 권한 확인).";
  $("bUpCopy").classList.toggle("hide", !s.binance_address);
  $("upSetInfo").textContent = !s.connected ? "아직 연동하지 않았습니다."
    : s.error ? `키 ${s.hint} · ${s.error}`
    : `연동됨 · 키 ${s.hint} · 업비트 원화 ${won(s.krw)}` + (s.address_ok ? " · 바이낸스 주소 등록됨 ✓" : " · ⚠️ 업비트 출금 허용 주소에 아래 바이낸스 주소를 등록해 주세요 (등록 뒤 이 화면을 다시 열면 확인됩니다)");
}
$("bUpCopy").onclick = async () => {
  try { await navigator.clipboard.writeText(UPB.binance_address); toast("주소를 복사했습니다"); } catch (e) { toast("길게 눌러 복사해 주세요"); }
};
$("bUpSave").onclick = async () => {
  $("upErr").textContent = ""; $("bUpSave").disabled = true;
  try {
    await api("/upbit/key", { access_key: $("upKey").value, secret_key: $("upSecret").value, two_factor: UP2 });
    $("upKey").value = ""; $("upSecret").value = "";
    toast(UPB && UPB.connected ? "저장했습니다" : "업비트를 연동했습니다");
    loadUpSet();
  } catch (e) { $("upErr").textContent = e.message; }
  $("bUpSave").disabled = false;
};
$("bUpOff").onclick = async () => {
  if (!confirm("업비트 연동을 해제할까요? 저장한 업비트 키를 지웁니다.")) return;
  try { await api("/upbit/key", { remove: true }); toast("연동을 해제했습니다"); loadUpSet(); } catch (e) { $("upErr").textContent = e.message; }
};

async function loadApp() {
  loadUpSet();
  const s = await crs("state");
  if (!s.error) {
    setBtn($("sNotify"), s.notify_perm, "켜기", () => crs("askNotify").then(() => setTimeout(loadApp, 1500)));
    setBtn($("sBattery"), s.battery_ok, "설정", () => crs("askBattery"));
    setBtn($("sAlarm"), s.exact_alarm, "설정", () => crs("askAlarm"));
    $("nextCheck").textContent = s.next_check ? "다음 알림 확인: " + when(s.next_check / 1000) : (s.notify_token ? "" : "알림 토큰 없음: 다시 로그인하면 켜집니다");
    APK_VER = "설치 파일 v" + s.version + " (" + s.version_code + ") · " + s.device;
  }
  showVersion();
  $("meText").textContent = "아이디 " + (ME.login_id || "-") + " · " + (ME.nickname || "") + " · 바이낸스 UID " + (ME.uid || "") + " · 키 " + (ME.key_hint || "") + " · 이 기기: " + (ME.device || "");
  checkUpdate();
}
// 앱 버전 = 업데이트 내역(changelog.json)의 맨 위. 고칠 때마다 올림. 설치 파일(APK) 버전은 따로 보여 줌
let CHANGELOG = null, APK_VER = "";
async function loadChangelog() {
  if (!CHANGELOG) {
    try { CHANGELOG = await (await fetch("changelog.json", { cache: "no-cache" })).json(); } catch (e) { CHANGELOG = []; }
  }
  return CHANGELOG;
}
async function showVersion() {
  const c = await loadChangelog();
  $("verText").textContent = (c.length ? "현재 v" + c[0].v + (APK_VER ? " · " : "") : "") + APK_VER;
}
$("bChangelog").onclick = async () => {
  const c = await loadChangelog();
  sheet("업데이트 내역", c.length ? "지금 v" + c[0].v : "내역을 불러오지 못했습니다");
  const box = $("shChoices");
  for (const r of c) {
    const d = el("div", "chg");
    d.append(el("div", "chgHead", "v" + r.v + " · " + r.date));
    for (const n of r.notes) d.append(el("div", "small", "· " + n));
    box.append(d);
  }
};
async function checkUpdate() {
  const u = await crs("checkUpdate");
  $("updErr").textContent = "";
  if (u.available) {
    $("bUpdate").classList.remove("hide");
    $("bUpdate").textContent = "업데이트 설치 (v" + u.version_name + ")";
    $("updErr").textContent = u.notes ? "새 버전: " + u.notes : "";
    $("updErr").className = "small";
    $("setDot").classList.remove("hide");   // 설정 톱니에 빨간 점 = 새 버전 있음
    $("updVer").textContent = "v" + u.version_name; $("updNotes").textContent = u.notes || "";
    $("updBanner").classList.remove("hide");
  } else { $("bUpdate").classList.add("hide"); $("updBanner").classList.add("hide"); $("setDot").classList.add("hide"); }
}
async function installUpdate(btn, msg) {
  btn.disabled = true; msg.className = "err"; msg.textContent = "내려받는 중…";
  const r = await crs("installUpdate");
  btn.disabled = false;
  msg.className = r.error ? "err" : "small";
  msg.textContent = r.error || "설치 화면에서 '업데이트'를 눌러 주세요. 설치가 끝나면 앱을 다시 열어 주세요.\n갤럭시에서 막히면: 설정 → 보안 및 개인정보 보호 → 보안 위험 자동 차단 끄기";
}
$("bUpdate").onclick = () => installUpdate($("bUpdate"), $("updErr"));
$("bUpdate2").onclick = () => installUpdate($("bUpdate2"), $("updErr2"));
$("bTest").onclick = async () => { const s = await crs("state"); if (!s.notify_perm) { crs("askNotify"); return; } crs("testNotify"); toast("시험 알림을 보냈습니다"); };
$("bPwOpen").onclick = () => $("pwBox").classList.toggle("hide");
$("bPwSave").onclick = async () => {
  $("pwErr").textContent = "";
  if ($("pwNew").value !== $("pwNew2").value) { $("pwErr").textContent = "새 비밀번호 두 칸이 다릅니다."; return; }
  try {
    await api("/password", { old: $("pwOld").value, new: $("pwNew").value });
    for (const i of ["pwOld", "pwNew", "pwNew2"]) $(i).value = "";
    $("pwBox").classList.add("hide"); toast("비밀번호를 바꿨습니다");
  } catch (e) { $("pwErr").textContent = e.message; }
};
$("bLogout").onclick = () => crs("logout");

window.appResume = () => {
  markSeen();
  if (CUR === "tAlerts") loadAlerts(); else if (CUR === "tApp") loadApp(); else if (CUR === "tAccount") loadAccount();
  checkBell();
};

function forcePw(on) {
  $("forcePw").classList.toggle("hide", !on);
  document.querySelector("main").classList.toggle("hide", on);
  document.querySelector("nav").classList.toggle("hide", on);
}
$("bFpSave").onclick = async () => {
  $("fpErr").textContent = "";
  if ($("fpNew").value !== $("fpNew2").value) { $("fpErr").textContent = "두 칸이 다릅니다."; return; }
  try {
    await api("/password", { new: $("fpNew").value });
    $("fpNew").value = $("fpNew2").value = "";
    toast("새 비밀번호를 정했습니다"); setTimeout(() => location.reload(), 800);
  } catch (e) { $("fpErr").textContent = e.message; }
};

(async () => {
  try {
    ME = await api("/me");
    if (ME.must_change_pw) { forcePw(true); return; }
    $("nick").textContent = ME.nickname;
    $("envBadge").textContent = ME.env === "demo" ? "데모" : "";   // 실제 계정은 표시 안 함
    $("envBadge").className = "badge " + (ME.env === "demo" ? "warn" : "hide");
  } catch (e) { return; }
  showTab(location.hash.slice(1) || "tAccount");
  checkUpdate();
  checkBell();
})();

// ───────── 수익률 (과거 데이터 백테스트: 계산·전략은 서버에만, 여기는 결과만 그림) ─────────
let BT = null;
const ymd = d => new Date(d.getTime() + 9 * 3600e3).toISOString().slice(0, 10);   // 한국 날짜
const kday = t => ymd(new Date(t * 1000));
const pct = x => (x > 0 ? "+" : "") + x.toFixed(2) + "%";
const sign = x => x > 0 ? "pos" : x < 0 ? "neg" : "";
const PERIODS = [["1일", 1], ["1주일", 7], ["1개월", 30], ["3개월", 91], ["6개월", 182], ["1년", 365], ["2년", 730], ["3년", 1095], ["전체", 0]];
const LINE = ["#4f7df0", "#e8710a", "#12a37f", "#a142f4", "#d6336c", "#0b9fc2"];   // 전략마다 선 색
function chipGroup(box, items, onPick, multi = false) {
  box.textContent = "";
  for (const [val, label] of items) {
    const b = document.createElement("button");
    b.textContent = label; b.dataset.v = val;
    b.onclick = () => {
      if (multi) {
        if (b.classList.contains("on") && box.querySelectorAll(".on").length === 1) return;   // 하나는 남김
        b.classList.toggle("on");
        onPick([...box.querySelectorAll(".on")].map(x => x.dataset.v));
      } else { for (const x of box.children) x.classList.toggle("on", x === b); onPick(val); }
    };
    box.appendChild(b);
  }
  return v => { const b = [...box.children].find(x => x.dataset.v === String(v)); b && b.click(); };
}
// '내 매매부터': 고른 코인으로 하고 있는 내 봇이 시작한 날부터 오늘까지 (여러 개면 가장 빠른 날)
const MINE = -2;
const ro = w => { const c = w.charCodeAt(w.length - 1) - 0xAC00, j = c >= 0 && c < 11172 ? c % 28 : 0; return w + (j && j !== 8 ? "으로" : "로"); };   // 받침 따라 으로/로
async function myTrades(coin) {
  if (!BOT || !BOT.trades) try { BOT = await api("/bot"); } catch (e) { return []; }
  return BOT && BOT.started ? (BOT.trades || []).filter(x => x.coin === coin).sort((a, b) => a.since - b.since) : [];
}
async function setMine() {
  const ts = await myTrades(BT.coin), name = BT.coins.find(c => c.code === BT.coin).name, t = ts.length ? ts[0].since : null;
  if (!t) {
    $("btErr").textContent = `${ro(name)} 하고 있는 내 매매가 없습니다. 내 매매 코인을 먼저 골라 주세요.`;
    for (const x of $("btPeriods").children) x.classList.toggle("on", x.dataset.v === String(BT.days));   // 누르기 전 기간 그대로
    return false;
  }
  $("btStart").value = ymd(new Date(t * 1000)); $("btEnd").value = ymd(new Date()); BT.days = MINE;
  BT.mine = { since: t, join: !!ts[0].join, id: ts[0].id };
  // 전략·방향도 내 매매와 같게: 가장 먼저 시작한 매매의 방향, 그 방향으로 이 코인에서 하는 전략들
  const dir = ts[0].dir, strats = [...new Set(ts.filter(x => x.dir === dir).map(x => x.strategy))].filter(c => BT.strategies.some(x => x.code === c));
  if (strats.length) {
    BT.strats = strats;
    for (const x of $("btStrats").children) x.classList.toggle("on", strats.includes(x.dataset.v));
  }
  if (BT.dirs.some(x => x.code === dir)) $("btDir").value = dir;
  return true;
}
function setPeriod(days) {
  const coin = BT.coins.find(c => c.code === BT.coin);
  const end = new Date(), start = days ? new Date(end.getTime() - days * 86400e3) : new Date(coin.from * 1000 + 60 * 86400e3);
  $("btEnd").value = ymd(end); $("btStart").value = ymd(start); BT.days = days;
}
async function loadBack() {
  if (BT) return;
  try {
    BT = await api("/backtest/options");
  } catch (e) { BT = null; $("btErr").textContent = e.message; return; }
  BT.ready = false;
  const pickCoin = chipGroup($("btCoins"), BT.coins.map(c => [c.code, c.name]), async v => {
    BT.coin = v; if (BT.days === 0) setPeriod(0);
    if (BT.days === MINE && !(await setMine())) { BT.days = 0; setPeriod(0); for (const x of $("btPeriods").children) x.classList.toggle("on", x.dataset.v === "0"); BT.note = `${ro(BT.coins.find(c => c.code === v).name)} 하고 있는 내 매매가 없어 전체 기간으로 바꿨습니다.`; runBack(); return; }
    runBack();
  });
  const pickStrat = chipGroup($("btStrats"), BT.strategies.map(s => [s.code, s.name]), v => { BT.strats = v; runBack(); }, true);
  $("btDir").textContent = "";
  for (const d of BT.dirs) $("btDir").add(new Option(d.name, d.code));
  if (BT.dirs.some(d => d.code === "tp")) $("btDir").value = "tp";   // 기본: 롱·숏 + 익절
  const pickPer = chipGroup($("btPeriods"), [...PERIODS.map(([l, d]) => [d, l]), [MINE, "내 매매부터"]], async v => {
    if (+v === MINE) { if (await setMine()) runBack(); return; }
    setPeriod(+v); runBack();
  });
  // 기본: 비트코인 · 하이브리드 A·B·C·S2 단독 · 전체 기간
  pickCoin("BTC");
  for (const c of ["A", "B", "C", "S2"]) if (BT.strategies.some(s => s.code === c)) pickStrat(c);
  if (!BT.strats || !BT.strats.length) pickStrat(BT.strategies[0].code);
  pickPer(0);
  showKrw();
  BT.ready = true; runBack();
  for (const i of ["btStart", "btEnd"]) $(i).onchange = () => { for (const x of $("btPeriods").children) x.classList.remove("on"); BT.days = -1; runBack(); };
  $("btDir").onchange = () => runBack();
  $("btCap").oninput = () => { showKrw(); runBack(700); };   // 금액은 다 칠 때까지 조금 기다렸다가
}
// 시작 금액 원화 환산 (업비트 USDT 시세, 서버가 10분마다 받아 둠)
function showKrw() {
  const v = +$("btCap").value, k = BT && BT.usdt_krw;
  $("btKrw").textContent = k && v > 0 ? `≈ ${Math.round(v * k).toLocaleString()}원 (1 USDT = ${k.toLocaleString()}원)` : "";
}
// 무엇이든 바꾸면 바로 다시 계산 (늦게 온 예전 결과는 버림)
let btSeq = 0, btTimer = null;
function runBack(wait = 0) {
  if (!BT || !BT.ready) return;
  pickState();
  clearTimeout(btTimer);
  btTimer = setTimeout(async () => {
    const my = ++btSeq;
    $("btErr").textContent = BT.note || ""; BT.note = ""; $("btBusy").classList.remove("hide"); $("btOut").classList.add("dim");
    const q = { coin: BT.coin, dir: $("btDir").value, start: $("btStart").value, end: $("btEnd").value, capital: +$("btCap").value };
    if (BT.days === MINE && BT.mine) {   // 내 매매부터: 시작한 시각부터, 시작할 때 고른 대로 (다음 신호부터 / 지금 바로)
      q.days = Math.max((Date.now() / 1000 - BT.mine.since) / 86400, 1 / 24);
      q.wait = !BT.mine.join;
      q.mine = BT.mine.id;   // 서버가 실제 시작 시각·체결가·지금 가격으로 맞춤
    }
    if (BT.days > 0) q.days = BT.days;   // 기간 버튼: 지금부터 거꾸로 N일 (1일 = 최근 24시간)
    try {
      const rs = await Promise.all(BT.strats.map(st => api("/backtest", { ...q, strategy: st })));
      if (my === btSeq) showBack(rs);
    } catch (e) { if (my === btSeq) { $("btErr").textContent = e.message; $("btOut").classList.add("hide"); } }
    if (my === btSeq) { $("btBusy").classList.add("hide"); $("btOut").classList.remove("dim"); }
  }, wait);
}
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
function li(box, k, v, cls) {
  const d = el("div", "li"), b = el("b", cls, v);
  d.append(el("span", "", k), b); box.appendChild(d);
}
function dot(color) { const d = el("span", "lg"); d.style.background = color; return d; }
function pickState() {   // 전략이 하나일 때만 '이 조건으로 자동매매'
  const one = BT && BT.strats && BT.strats.length === 1;
  $("bUsePlan").classList.toggle("hide", !one);
  $("btOneHint").classList.toggle("hide", one);
}
$("bUsePlan").onclick = () => {
  const s = BT.strategies.find(x => x.code === BT.strats[0]), c = BT.coins.find(x => x.code === BT.coin);
  PICK = { coin: BT.coin, coinName: c.name, strategy: s.code, strategyName: s.name, dir: $("btDir").value, dirName: $("btDir").selectedOptions[0].text };
  showTab("tBot");
};
function showBack(rs) {
  const r0 = rs[0];
  $("btOut").classList.remove("hide");
  $("btTitle").textContent = `${r0.coin_name} · ${r0.dir} · ${r0.capital.toLocaleString()} USDT\n${kday(r0.from)} ~ ${kday(r0.to)}`;
  const box = $("btRows"); box.textContent = "";
  const order = rs.map((r, i) => i).sort((a, b) => rs[b].return_pct - rs[a].return_pct);   // 수익률 높은 순
  for (const i of order) {
    const r = rs[i], row = el("div", "btRow");
    const head = el("div", "btHead");
    const name = el("span", "btName"); name.append(dot(LINE[i % LINE.length]), document.createTextNode(r.strategy));
    head.append(name, el("b", "btPct " + sign(r.return_pct), pct(r.return_pct)));
    const sub = [`${r.final.toLocaleString(undefined, { maximumFractionDigits: 2 })} USDT`, `낙폭 ${r.mdd_pct.toFixed(1)}%`];
    if (r.cagr_pct !== null) sub.push(`연 ${pct(r.cagr_pct)}`);
    sub.push(r.trades + "회" + (r.win_rate !== null ? ` · 승률 ${r.win_rate}%` : ""));
    if (r.liquidations) sub.push(`숏 강제 청산 ${r.liquidations}회`);
    if ($("btDir").value === "tp" && !r.tp_applied) sub.push("MACD 전략은 익절 없음");
    sub.push(r.open ? (r.open.side > 0 ? "매수 보유 중" : "숏 보유 중") : "현금");
    row.append(head, el("div", "small", sub.join(" · ")));
    box.appendChild(row);
  }
  EQ.set(rs.map((r, i) => Object.assign(r, { color: LINE[i % LINE.length] })));
  const tabs = $("btTradeTabs");
  tabs.classList.toggle("hide", rs.length < 2);
  const best = order[0];
  chipGroup(tabs, order.map(i => [i, rs[i].strategy]), v => { showPeriods(rs[+v]); PC.show(rs[+v]); })(best);
  if (rs.length < 2) { showPeriods(rs[0]); PC.show(rs[0]); }
}
// 연도별 수익률 목록, 연도를 누르면 그 해 월별 (3×4 칸)
let btOpenYear = null;
function showPeriods(r) {
  const box = $("btYears"); box.textContent = "";
  const years = [...r.yearly].reverse();
  if (!years.some(y => y[0] === btOpenYear)) btOpenYear = years[0][0];
  for (const [y, sv] of years) {
    const row = el("div", "btY" + (y === btOpenYear ? " open" : ""));
    row.append(el("span", "", y + "년"), el("b", sign(sv), pct(sv)));
    row.onclick = () => { btOpenYear = btOpenYear === y ? "" : y; showPeriods(r); };
    box.appendChild(row);
    if (y !== btOpenYear) continue;
    const grid = el("div", "btMonths"), months = Object.fromEntries(r.monthly.filter(m => m[0].startsWith(y + "-")).map(m => [+m[0].slice(5), m]));
    for (let m = 1; m <= 12; m++) {
      const c = el("div", "btM"), v = months[m];
      c.append(el("span", "small", m + "월"), el("b", v ? sign(v[1]) : "small", v ? pct(v[1]) : "-"));
      grid.appendChild(c);
    }
    box.appendChild(grid);
  }
}
// ───────── 그래프 (웹페이지와 같은 TradingView Lightweight Charts) ─────────
const KST = 9 * 3600, DARK = matchMedia("(prefers-color-scheme:dark)");
const cssv = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const CHARTS = [];
function chartOpts() {
  const line = cssv("--line");
  return { layout: { background: { color: cssv("--card") }, textColor: cssv("--ink"), fontSize: 11, fontFamily: "-apple-system,'Noto Sans KR',Roboto,sans-serif" },
    grid: { vertLines: { color: line }, horzLines: { color: line } },
    crosshair: { mode: 0, vertLine: { color: "#787B86", labelBackgroundColor: "#434651" }, horzLine: { color: "#787B86", labelBackgroundColor: "#434651" } },
    rightPriceScale: { borderColor: line }, timeScale: { borderColor: line, timeVisible: true } };
}
function newChart(box, extra = {}) {
  const o = chartOpts();
  const c = LightweightCharts.createChart(box, { ...o, autoSize: true, layout: { ...o.layout, ...extra.layout }, timeScale: { ...o.timeScale, ...extra.timeScale },
    handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },   // 위아래로 끌면 화면이 스크롤되게
    localization: { locale: "ko-KR", timeFormatter: t => new Date(t * 1000).toISOString().slice(0, 16).replace("T", " "), ...extra.localization } });
  CHARTS.push([c, extra.layout || {}]);
  return c;
}
DARK.addEventListener("change", () => { for (const [c, l] of CHARTS) { const o = chartOpts(); Object.assign(o.layout, l); c.applyOptions(o); } PC.redraw(); });
const ymdhm = t => new Date((t + KST) * 1000).toISOString().slice(0, 16).replace("T", " ");
const short = s => s.replace(" (봇이 쓰는 전략)", "");
// 시각 배열에서 t 이하인 마지막 칸 (없으면 0)
const before = (arr, t) => { let lo = 0, hi = arr.length - 1; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (arr[m] <= t) lo = m; else hi = m - 1; } return lo; };
// 가격 그래프와 자산 곡선의 세로선을 같이 움직임. 한쪽이 다른 쪽을 움직이는 동안엔 되돌려 보내지 않음
let linking = false;
const link = (fn) => { if (linking) return; linking = true; try { fn(); } finally { linking = false; } };

// 자산 곡선: 전략마다 한 줄. 10배 넘게 차이 나면 로그 눈금. 손가락을 대면 그 시각 수익률
const EQ = (() => {
  let ch = null, lines = [], rs = [], log = false, times = [], vals = [], datas = []; const at = new Map();
  function show(t) {
    const i = t == null ? rs[0].curve.length - 1 : at.get(t); if (i === undefined) return;
    const c0 = rs[0].curve[i], g = (v, r) => (v / r.capital - 1) * 100;
    const sp = (color, k, v) => { const x = el("span"); x.append(dot(color), document.createTextNode(k + " ")); x.append(el("b", sign(v), pct(v))); return x; };
    $("eqRead").replaceChildren(el("span", "", ymdhm(c0[0]).slice(0, 10)), ...rs.map(r => sp(r.color, short(r.strategy), g(r.curve[i][1], r))));
  }
  return { set(list) {
    rs = list;
    if (!ch) {
      ch = newChart($("eq"), { layout: { attributionLogo: false }, localization: { priceFormatter: v => { const x = log ? 10 ** v : v; return fmt(x, x < 100 ? 2 : 0); } } });
      ch.subscribeCrosshairMove(p => { if (!rs.length) return; show(p.time ?? null); link(() => PC.sync(p.time ?? null)); });
    }
    for (const s of lines) ch.removeSeries(s);
    lines = []; datas = []; at.clear(); rs[0].curve.forEach((c, i) => at.set(c[0] + KST, i));
    const all = rs.flatMap(r => r.curve.map(c => c[1])).map(v => Math.max(v, 0.01));
    log = Math.max(...all) / Math.min(...all) > 10;
    const add = (k, data, o) => {
      const s = ch.addLineSeries({ priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "price", precision: 2, minMove: log ? 0.0001 : 0.01 }, ...o });
      const d = data.map(c => { const v = Math.max(c[k], 0.01); return { time: c[0] + KST, value: log ? Math.log10(v) : v }; });
      s.setData(d); lines.push(s); datas.push(d);
    };
    for (const r of rs) add(1, r.curve, { color: r.color, lineWidth: 2 });
    times = rs[0].curve.map(c => c[0] + KST);
    vals = rs[0].curve.map(c => { const v = Math.max(c[1], 0.01); return log ? Math.log10(v) : v; });
    ch.timeScale().fitContent(); show(null);
  },
  // 가격 그래프와 같은 기간을 보이게: 자산 곡선이 시작하기 전 봉 시각은 빈 칸으로 채움
  align(ts) {
    if (!ch || !lines.length) return;
    lines.forEach((s, j) => { const t0 = datas[j][0].time; s.setData([...ts.filter(t => t < t0).map(t => ({ time: t })), ...datas[j]]); });
    ch.timeScale().fitContent();
  },
  // 가격 그래프에서 고른 시각(그 봉이 끝나는 때)의 자산을 세로선으로 표시
  sync(t) {
    if (!ch || !rs.length) return;
    if (t == null) { ch.clearCrosshairPosition(); show(null); return; }
    const i = before(times, t);
    ch.setCrosshairPosition(vals[i], times[i], lines[0]); show(times[i]);
  } };
})();

// 코인 가격: 캔들 + 고른 전략의 매수·매도·숏 표시 (웹페이지와 같은 모양·색)
const UP = "#089981", DOWN = "#F23645";
const MARK = { in1: ["belowBar", "arrowUp", "#2962FF", "매수", "#7DA7FF"], out1: ["aboveBar", "arrowDown", "#8E24AA", "매도", "#D795E6"],
  "in-1": ["aboveBar", "arrowDown", "#D84315", "숏", "#FFA94D"], "out-1": ["belowBar", "arrowUp", "#8E24AA", "숏 정리", "#D795E6"] };
const TFN = { "4h": "4시간", "1d": "일봉", "1w": "주봉" };
const PC = (() => {
  let ch = null, ser = null, R = null, D = null, tf = null, hover = null, seq = 0;
  const idx = new Map(), price = v => fmt(v, D && D.digits || 2);
  function legend() {
    if (!D || !D.rows.length) return;
    const i = hover == null ? D.rows.length - 1 : hover, r = D.rows[i], prev = D.rows[i - 1], c = prev ? (r[4] / prev[4] - 1) * 100 : 0, up = r[4] >= r[1] ? UP : DOWN;
    const sp = (k, v, color) => { const s = el("span"); if (k) s.append(el("i", "", k)); const b = el("b", "", v); if (color) b.style.color = color; s.append(b); return s; };
    $("pcLg").replaceChildren(el("div", "sym", `${R.coin_name} / USDT · ${TFN[tf]}`),
      el("div", "", ""), sp("시", price(r[1]), up), sp("고", price(r[2]), up), sp("저", price(r[3]), up), sp("종", price(r[4]), up), sp("", pct(c), c >= 0 ? UP : DOWN));
    $("pcLg").children[1].append(el("span", "small", ymdhm(r[0]).slice(0, tf === "4h" ? 16 : 10)));
  }
  function marks() {
    if (!D || !ser) return;
    const dark = DARK.matches, ms = [], near = D.rows.length <= 330;
    const bucket = t => Math.floor((t - 1 - D.off) / D.bar) * D.bar + D.off + KST;
    const add = (t, m) => { const b = bucket(t); if (idx.has(b)) ms.push({ time: b, position: m[0], shape: m[1], color: dark ? m[4] : m[2], text: near ? m[3] : undefined, size: near ? 1.2 : 0.7 }); };
    const ts = R.open ? [{ side: R.open.side, in_ts: R.open.since }, ...R.recent] : R.recent;
    for (const t of ts) { add(t.in_ts, MARK["in" + t.side]); if (t.out_ts) add(t.out_ts, MARK["out" + t.side]); }
    ser.setMarkers(ms.sort((a, b) => a.time - b.time));
    $("pcNote").textContent = `${short(R.strategy)} 매매 표시` + ` (${R.trades}회)` + " · 두 손가락으로 확대, 옆으로 끌어 이동";
  }
  async function load() {
    const my = ++seq;
    const pad = { "4h": 2, "1d": 10, "1w": 70 }[tf] * 86400;
    let d;
    try { d = await api(`/candles?coin=${R.coin}&tf=${tf}&from=${Math.floor(R.from - pad)}&to=${Math.ceil(R.to)}`); } catch (e) { $("pcNote").textContent = e.message; return; }
    if (my !== seq) return;
    D = d; idx.clear(); D.rows.forEach((r, i) => idx.set(r[0] + KST, i));
    if (!ch) {
      ch = newChart($("pc"), { localization: { priceFormatter: v => price(v) } });
      ser = ch.addCandlestickSeries({ upColor: UP, downColor: DOWN, wickUpColor: UP, wickDownColor: DOWN, borderVisible: false });
      ch.subscribeCrosshairMove(p => {
        hover = p.time == null ? null : idx.get(p.time) ?? null; legend();
        link(() => EQ.sync(p.time == null ? null : p.time + D.bar));
      });
    }
    ser.applyOptions({ priceFormat: { type: "price", precision: D.digits, minMove: 1 / 10 ** D.digits } });
    ser.setData(D.rows.map(r => ({ time: r[0] + KST, open: r[1], high: r[2], low: r[3], close: r[4] })));
    const lo = Math.min(...D.rows.map(r => r[3])), hi = Math.max(...D.rows.map(r => r[2]));
    ch.priceScale("right").applyOptions({ mode: hi / lo > 10 ? 1 : 0, scaleMargins: { top: 0.3, bottom: 0.08 } });   // 10배 넘게 움직이면 로그 눈금
    hover = null; marks(); legend();
    ch.timeScale().fitContent();
    EQ.align(D.rows.map(r => r[0] + KST));   // 자산 곡선도 같은 시작 시각부터
  }
  return {
    show(r) {
      const span = (r.to - r.from) / 86400, auto = span <= 31 ? "4h" : span <= 550 ? "1d" : "1w";
      if (!R || R.coin !== r.coin || R.from !== r.from || R.to !== r.to) tf = auto;
      R = r;
      $("pcTitle").textContent = r.coin_name + " 가격";
      chipGroup($("pcTf"), Object.entries(TFN).map(([k, v]) => [k, v]), v => { tf = v; load(); })(tf);
    },
    redraw: () => marks(),
    // 자산 곡선에서 고른 시각이 들어 있는 봉에 세로선
    sync(t) {
      if (!ch || !D || !D.rows.length) return;
      if (t == null) { ch.clearCrosshairPosition(); hover = null; legend(); return; }
      const i = before(D.rows.map(r => r[0] + KST), t - 1), row = D.rows[i];
      ch.setCrosshairPosition(row[4], row[0] + KST, ser); hover = i; legend();
    },
  };
})();

// ───────── 당겨서 새로고침: 맨 위에서 아래로 끌면 화면이 따라 내려오고, 충분히 당긴 뒤 놓으면 지금 탭을 새로 불러옴 ─────────
(() => {
  const ind = el("div", "ptr"), spin = el("div", "ptrSpin"), main = document.querySelector("main");
  ind.append(spin); document.body.append(ind);
  const GO = 70, MAX = 120, LOAD = { tAccount: loadAccount, tBot: loadBot, tAlerts: loadAlerts, tApp: loadApp };   // 타임머신은 그래프를 끌어야 해서 뺌
  let y0 = null, d = 0, busy = false;
  const set = (px, anim) => {
    main.style.transition = ind.style.transition = anim ? "transform .25s ease, opacity .25s" : "none";
    main.style.transform = px ? `translateY(${px}px)` : "";
    ind.style.transform = `translateY(${Math.min(px, GO) - 46}px)`;
    ind.style.opacity = Math.min(1, px / GO);
    spin.style.transform = `rotate(${px * 3}deg)`;
  };
  document.addEventListener("touchstart", e => {
    y0 = null;
    if (busy || !LOAD[CUR] || window.scrollY > 0 || e.touches.length > 1 || !$("sheet").classList.contains("hide")) return;
    y0 = e.touches[0].clientY; d = 0;
  }, { passive: true });
  document.addEventListener("touchmove", e => {
    if (y0 === null) return;
    const dy = e.touches[0].clientY - y0;
    if (dy <= 0 || window.scrollY > 0) { if (d) set(0); d = 0; return; }
    d = Math.min(MAX, dy * 0.5);   // 손가락의 절반만큼 따라옴 (당기는 느낌)
    set(d);
    if (e.cancelable) e.preventDefault();
  }, { passive: false });
  const end = async () => {
    if (y0 === null) return;
    y0 = null;
    if (d < GO) { set(0, true); d = 0; return; }
    busy = true; set(GO, true); ind.classList.add("spin");
    try { await LOAD[CUR](); } catch (e) { }
    ind.classList.remove("spin"); set(0, true); d = 0; busy = false;
  };
  document.addEventListener("touchend", end);
  document.addEventListener("touchcancel", end);
})();

// 앱 화면을 보고 있는 동안 생긴 알림은 이미 본 것 → 다음에 앱을 열 때 폰 알림으로 다시 띄우지 않도록 서버에 '보는 중' 을 알림
function markSeen() {
  if (!ME.id) return;
  fetch("/api/notifications/seen", { method: "POST", credentials: "same-origin", headers: { "X-CRS": "1" }, keepalive: true }).catch(() => { });
}
setInterval(() => { if (document.visibilityState === "visible") markSeen(); }, 20000);
document.addEventListener("visibilitychange", markSeen);   // 보이게 될 때 · 떠날 때 (떠나는 순간까지 본 것)
