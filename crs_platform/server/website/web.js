// CRS 웹페이지: 보기 · 분석 · 시험 전용. 매매를 시키는 기능은 여기에도, 이 화면이 부르는 서버 주소(/api/web)에도 없다.
"use strict";
const $ = id => document.getElementById(id);
const $$ = s => [...document.querySelectorAll(s)];
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
const store = {   // 화면 설정만 이 브라우저에 기억 (창 크기, 밝기, 고른 코인)
  get(k, d) { try { return JSON.parse(localStorage.getItem("crsw." + k)) ?? d; } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem("crsw." + k, JSON.stringify(v)); } catch (e) { /* 저장 못 해도 동작 */ } },
};
async function api(path, body) {
  const opt = { credentials: "same-origin", headers: { "X-CRS": "1" } };
  if (body !== undefined) { opt.method = "POST"; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch("/api/web" + path, opt);
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) { location.replace("/"); throw new Error(j.error || "로그인이 필요합니다"); }
  if (j.code === "must_change_pw") forcePw();
  if (!r.ok) throw new Error(j.error || "서버에 연결하지 못했습니다");
  return j;
}
const fmt = (x, d = 2) => x == null ? "-" : Number(x).toLocaleString("ko-KR", { minimumFractionDigits: d, maximumFractionDigits: d });
const price = (x, d) => x == null ? "-" : fmt(x, d ?? (x >= 100 ? 2 : x >= 1 ? 4 : 5));
const dg = c => (QUOTES.find(q => q.code === c) || {}).digits;   // 코인별 소수 자릿수
const sgn = x => x > 0 ? "+" : x < 0 ? "−" : "";
const pct = (x, d = 2) => x == null ? "-" : sgn(x) + fmt(Math.abs(x), d) + "%";
const usd = x => x == null ? "-" : sgn(x) + fmt(Math.abs(x));
const sign = x => x > 0 ? "up" : x < 0 ? "down" : "";
const KST = 9 * 3600, BAR = 4 * 3600, DAY = 86400;
const iso = t => new Date((t + KST) * 1000).toISOString();   // 화면의 시각은 모두 한국 시간
const day = t => iso(t).slice(0, 10), when = t => iso(t).slice(0, 16).replace("T", " ");
const short = s => s.replace(/ \(.*\)$/, "");
function toast(m) { const t = $("toast"); t.textContent = m; t.hidden = false; clearTimeout(t._h); t._h = setTimeout(() => { t.hidden = true; }, 3000); }
function kv(box, k, v, cls) { const d = el("div"); d.append(el("span", "", k), el("b", cls, v)); box.append(d); }
function table(t, heads, rows) {   // heads: [글자, 왼쪽 정렬?], rows: {cells:[글자 또는 요소], go?, sel?}
  const tr = el("tr"); for (const [h, l] of heads) tr.append(el("th", l ? "l" : "", h));
  const th = el("thead"), tb = el("tbody"); th.append(tr);
  for (const r of rows) {
    const x = el("tr", (r.go ? "go" : "") + (r.sel ? " sel" : ""));
    r.cells.forEach((c, i) => { const td = el("td", heads[i][1] ? "l" : ""); td.append(c instanceof Node ? c : String(c)); x.append(td); });
    if (r.go) { x.tabIndex = 0; x.onclick = r.go; x.onkeydown = e => { if (e.key === "Enter") r.go(); }; }
    tb.append(x);
  }
  t.replaceChildren(th, tb);
}
const col = (v, text) => el("b", sign(v), text);
const two = (a, b) => { const s = el("span", "", a); s.append(el("small", "", b)); return s; };
function metrics(box, items) {   // [이름, 값, 색 기준, 작은 글자]
  box.replaceChildren(...items.map(([k, v, s, sub]) => { const d = el("div"), b = el("b", sign(s), v); if (sub && v !== "-") b.append(el("small", "", sub)); d.append(el("span", "", k), b); return d; }));
}

let ME = {}, SRC = null, BT = null;
let COIN = store.get("coin", "BTC"), TF = store.get("tf", "4h");

// ───────── 밝기 ─────────
const CHARTS = [], NOLOGO = { attributionLogo: false };   // 그래프 도구 출처 표시는 가운데 그래프에 하나
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const isDark = () => (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme:dark)").matches ? "dark" : "light")) === "dark";
function chartOpts() {
  const line = css("--line"), grid = css("--grid");
  return { layout: { background: { color: css("--bg") }, textColor: css("--ink"), fontSize: 11, fontFamily: "-apple-system,BlinkMacSystemFont,'Trebuchet MS',Roboto,'Malgun Gothic',sans-serif" },
    grid: { vertLines: { color: grid }, horzLines: { color: grid } },
    crosshair: { mode: 0, vertLine: { color: "#787B86", labelBackgroundColor: "#434651" }, horzLine: { color: "#787B86", labelBackgroundColor: "#434651" } },
    rightPriceScale: { borderColor: line, minimumWidth: 74 }, timeScale: { borderColor: line, timeVisible: true } };
}
function setTheme(t) {
  if (t) document.documentElement.dataset.theme = t;
  CHARTS.forEach((c, i) => { const o = chartOpts(); if (i) Object.assign(o.layout, NOLOGO); c.applyOptions(o); });
  if (CHARTS.length) G.redraw();
}
setTheme(store.get("theme", null));
$("bTheme").onclick = () => { const t = isDark() ? "light" : "dark"; store.set("theme", t); setTheme(t); };
matchMedia("(prefers-color-scheme:dark)").addEventListener("change", () => setTheme());
function newChart(box, extra = {}) {
  const o = chartOpts();
  const c = LightweightCharts.createChart(box, { ...o, autoSize: true, layout: { ...o.layout, ...extra.layout }, timeScale: { ...o.timeScale, ...extra.timeScale },
    localization: { locale: "ko-KR", timeFormatter: t => iso(t - KST).slice(0, 16).replace("T", " "), ...extra.localization } });
  CHARTS.push(c);
  return c;
}

// ───────── 가운데 그래프 ─────────
const UP = "#089981", DOWN = "#F23645";
const MARK = { in1: ["belowBar", "arrowUp", "#2962FF", "매수", "#7DA7FF"], out1: ["aboveBar", "arrowDown", "#8E24AA", "매도", "#D795E6"],
  "in-1": ["aboveBar", "arrowDown", "#D84315", "숏", "#FFA94D"], "out-1": ["belowBar", "arrowUp", "#8E24AA", "숏 정리", "#D795E6"] };   // 마지막은 어두운 화면용 색
const G = (() => {
  const ch = newChart($("chart"), { timeScale: { rightOffset: 8, barSpacing: 7, minBarSpacing: 0.01 }, localization: { priceFormatter: v => fmt(v, D ? D.digits : 2) } });
  const ser = ch.addCandlestickSeries({ upColor: UP, downColor: DOWN, wickUpColor: UP, wickDownColor: DOWN, borderVisible: false });
  const lo = { lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
  const maS = ch.addLineSeries({ ...lo, color: "#2962FF" }), smS = ch.addLineSeries({ ...lo, color: "#FF9800" });
  const p = newChart($("pane"), { layout: NOLOGO, timeScale: { rightOffset: 8, barSpacing: 7, minBarSpacing: 0.01 }, localization: { priceFormatter: v => fmt(v, Math.abs(v) >= 1000 ? 0 : 2) } });
  const aS = p.addLineSeries({ ...lo, color: "#7E57C2", lastValueVisible: true }), bS = p.addLineSeries({ ...lo, color: "#FF9800" });
  let levels = [];
  // CRS 는 −100~100 으로 고정 (평평한 구간에서도 기준선이 보이게)
  aS.applyOptions({ autoscaleInfoProvider: org => IND && IND.kind === "crs" ? { priceRange: { minValue: -105, maxValue: 105 } } : org() });
  let D = null, rows = [], idx = new Map(), seq = 0, more = false, loading = null, trades = [], markName = "", outs = new Map(), tier = null;
  let IND = null, ind = new Map(), indSeq = 0, showInd = store.get("ind", true), hover = null, ready = false, gap = 0;

  const key = t => Math.floor((t - D.off) / D.bar) * D.bar + D.off;
  const now = () => Date.now() / 1000;
  const cur = () => rows[rows.length - 1];
  function index() { idx = new Map(rows.map((r, i) => [r[0] + KST, i])); }
  const candle = r => ({ time: r[0] + KST, open: r[1], high: r[2], low: r[3], close: r[4] });

  async function load() {   // 코인·시간봉이 바뀜: 최근 것부터 (4시간봉은 왼쪽 끝으로 가면 이어서 받음)
    const my = ++seq;
    const d = await api(`/candles?coin=${COIN}&tf=${TF}&from=${TF === "4h" ? Math.floor(now() - 500 * DAY) : 0}`);
    if (my !== seq) return;
    D = d; rows = d.rows; more = d.more; loading = null; hover = null; IND = null; ind = new Map();
    ser.applyOptions({ priceFormat: { type: "price", precision: d.digits, minMove: 1 / 10 ** d.digits } });
    ready = false; draw(); marks(); recent(); requestAnimationFrame(() => requestAnimationFrame(() => { if (my === seq) ready = true; })); loadInd();
  }
  function draw() { index(); ser.setData(rows.map(candle)); drawInd(); legend(); }
  let late = false;   // 폭이 아직 0 (숨은 탭·접힌 창)이면 폭이 생긴 뒤에 구간을 정함
  ch.timeScale().subscribeSizeChange(w => { if (w && late) { late = false; recent(); } });
  p.timeScale().subscribeSizeChange(w => { if (w && lead === ch) sync(ch, p); });
  function recent() {
    if (!ch.timeScale().width()) { late = true; return; }
    const n = rows.length; ch.timeScale().setVisibleLogicalRange({ from: n - Math.min(n, 170), to: n + 8 });
  }
  async function older(from) {
    if (!more || !D) return;
    if (loading) { await loading; return rows.length && rows[0][0] > from ? older(from) : undefined; }
    const my = seq, first = rows[0][0];
    loading = (async () => {
      const d = await api(`/candles?coin=${COIN}&tf=${TF}&from=${Math.floor(from)}&to=${first - 1}`);
      if (my !== seq) return;
      const r = ch.timeScale().getVisibleLogicalRange();
      rows = d.rows.concat(rows); more = d.more; draw(); marks();
      if (r) ch.timeScale().setVisibleLogicalRange({ from: r.from + d.rows.length, to: r.to + d.rows.length });
      loadInd();
    })();
    try { await loading; } finally { loading = null; }
  }
  // 진행 중인 봉
  function live(bar) {
    if (!D || !bar || !rows.length) return;
    const [t, o, h, l, c] = bar, k = key(t), last = cur();
    if (k < last[0]) return;
    if (k > last[0] + D.bar && gap !== k) { gap = k; load().catch(() => {}); return; }   // 오래 켜 둬서 빈 봉이 생기면 다시 받음
    if (k === last[0]) { if (TF === "4h") rows[rows.length - 1] = [k, o, h, l, c]; else { last[2] = Math.max(last[2], h); last[3] = Math.min(last[3], l); last[4] = c; } }
    else { rows.push([k, o, h, l, c]); idx.set(k + KST, rows.length - 1); aS.update({ time: k + KST }); }
    ser.update(candle(cur()));
    if (hover == null) legend();
  }

  // 지표 (주인 계정, 4시간봉)
  async function loadInd() {
    const on = ME.owner && showInd && TF === "4h" && BT && BT.sel;
    $("paneBox").hidden = !on;
    if (!on) { IND = null; ind = new Map(); drawInd(); legend(); return; }
    const my = ++indSeq, s = seq, from = rows[0][0], q = { coin: COIN, strategy: BT.sel.replace("*", ""), params: BT.sel.endsWith("*") ? params() : null, from };
    let d; try { d = await api("/indicators", q); } catch (e) { return; }
    if (my !== indSeq || s !== seq) return;
    IND = d; ind = new Map(d.rows.map(r => [r[0], r]));
    lead = ch; drawInd(); legend(); sync(ch, p);
  }
  function drawInd() {
    const pick = i => rows.map(r => { const v = ind.get(r[0]); return v && v[i] != null ? { time: r[0] + KST, value: v[i] } : { time: r[0] + KST }; });
    smS.setData(IND && IND.kind === "crs" ? pick(1) : []); maS.setData(IND && IND.kind === "crs" ? pick(2) : []);
    aS.setData(pick(3)); bS.setData(IND ? pick(4) : []);
    for (const l of levels) aS.removePriceLine(l);
    levels = (IND ? (IND.level ? [IND.level, 0, -IND.level] : [0]) : []).map(v => aS.createPriceLine({ price: v, color: "#787B86", lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" }));
  }

  // 매매 표시
  const bucket = t => key(t - 1) + KST;
  function marks() {
    if (!D) return;
    const ms = []; outs = new Map();
    const r = ch.timeScale().getVisibleLogicalRange(), near = !r || r.to - r.from <= 330;
    tier = near;
    const add = (t, m) => { const b = bucket(t); if (idx.has(b)) ms.push({ time: b, position: m[0], shape: m[1], color: isDark() ? m[4] : m[2], text: near ? m[3] : undefined, size: near ? 1.2 : 0.7 }); return b; };
    for (const t of trades) { add(t.in_ts, MARK["in" + t.side]); if (t.out_ts) { const b = add(t.out_ts, MARK["out" + t.side]); outs.set(b, [...(outs.get(b) || []), t]); } }
    ser.setMarkers(ms.sort((a, b) => a.time - b.time));
    legend();
  }
  // 표시할 매매: 위 도구줄에서 고른 전략(sig)이 있으면 그것, 없으면 아래 창(시험·내 매매)이 보낸 것
  let base = [[], ""], sig = null;
  function show([list, name]) { trades = list; markName = name; marks(); }
  function setTrades(list, name) { base = [list, name]; if (!sig) show(base); }
  function setSig(v) { sig = v; show(sig || base); }

  function legend() {
    if (!D || !rows.length) return;
    const i = hover == null ? rows.length - 1 : hover, r = rows[i], prev = rows[i - 1], c = prev ? (r[4] / prev[4] - 1) * 100 : 0, up = r[4] >= r[1] ? "up" : "down";
    const name = (BT && BT.coins.find(x => x.code === COIN) || {}).name || COIN, d = D.digits;
    const sp = (k, v, cls) => { const s = el("span"); if (k) s.append(el("i", "", k)); s.append(el("b", cls || "", v)); return s; };
    $("lgMain").replaceChildren(el("b", "sym", `${name} / USDT · ${TFN[TF]} · 바이낸스`), sp("시", price(r[1], d), up), sp("고", price(r[2], d), up), sp("저", price(r[3], d), up), sp("종", price(r[4], d), up),
      sp("", `${prev ? usd(r[4] - prev[4]) : ""} (${pct(c)})`, sign(c)), ...(hover == null ? [] : [sp("", iso(r[0]).slice(0, D.bar < DAY ? 16 : 10).replace("T", " "))]));
    const v = IND && (ind.get(r[0]) || (hover == null ? IND.rows[IND.rows.length - 1] : null)), n = x => x == null ? "-" : fmt(x, Math.abs(x) >= 1000 ? 0 : 2);
    const tint = (s, c2) => { s.lastChild.style.color = c2; return s; };
    $("lgInd").replaceChildren(...(v && IND.kind === "crs" ? [tint(sp(IND.names[0], price(v[1], d)), "#FF9800"), tint(sp(IND.names[1], price(v[2], d)), css("--acc"))] : []));
    $("paneLg").replaceChildren(...(v ? [tint(sp(IND.names[2], n(v[3])), isDark() ? "#B39DDB" : "#5E35B1"), tint(sp(IND.names[3], n(v[4])), "#FF9800")] : []));
    const box = [];
    if (markName) box.push(el("em", "", markName));
    for (const t of outs.get(r[0] + KST) || []) box.push(sp(t.side > 0 ? "매수 대비" : "숏 대비", pct(t.pnl), sign(t.pnl)));
    $("lgMark").replaceChildren(...box);
  }

  // 두 그래프를 같은 구간·같은 시각으로
  let lead = ch;   // 손댄 쪽이 기준 (지표를 새로 그릴 때 아래 창이 위 그래프를 끌고 가지 않게)
  for (const [box, c] of [[$("chart"), ch], [$("pane"), p]]) for (const ev of ["pointerenter", "pointerdown", "touchstart"]) box.addEventListener(ev, () => { lead = c; }, { passive: true, capture: true });
  let lock = false;
  function sync(from, to) {
    if (lock || from !== lead || $("paneBox").hidden) return;
    const r = from.timeScale().getVisibleLogicalRange();
    if (r) { lock = true; to.timeScale().setVisibleLogicalRange(r); lock = false; }
  }
  ch.timeScale().subscribeVisibleLogicalRangeChange(r => {
    sync(ch, p);
    if (!r || !D) return;
    if ((r.to - r.from <= 330) !== tier) marks();
    if (ready && r.from < 60 && more && !loading) older(rows[0][0] - 500 * DAY).catch(() => {});
  });
  p.timeScale().subscribeVisibleLogicalRangeChange(() => sync(p, ch));
  ch.subscribeCrosshairMove(e => {
    hover = e.time != null && idx.has(e.time) ? idx.get(e.time) : null; legend();
    if (e.sourceEvent === undefined) return;
    if (hover == null || !IND) p.clearCrosshairPosition(); else { const v = ind.get(rows[hover][0]); if (v && v[3] != null) p.setCrosshairPosition(v[3], e.time, aS); }
  });
  p.subscribeCrosshairMove(e => {
    if (e.sourceEvent === undefined) return;
    hover = e.time != null && idx.has(e.time) ? idx.get(e.time) : null; legend();
    if (hover == null) ch.clearCrosshairPosition(); else ch.setCrosshairPosition(rows[hover][4], e.time, ser);
  });

  for (const b of [$("chart"), $("pane")]) b.addEventListener("pointerleave", () => { hover = null; legend(); ch.clearCrosshairPosition(); p.clearCrosshairPosition(); });

  const at = x => { let lo2 = 0, hi = rows.length; while (lo2 < hi) { const m = (lo2 + hi) >> 1; rows[m][0] < x ? lo2 = m + 1 : hi = m; } return lo2; };
  let spanWant = null;   // 폭이 아직 0 이면 폭이 생긴 뒤에
  ch.timeScale().subscribeSizeChange(w => { if (w && spanWant) { const s = spanWant; spanWant = null; span(...s); } });
  async function span(a, b) {   // 시험 기간에 맞춰 그 구간을 꽉 차게
    if (!D || !rows.length) return;
    const my = seq;
    if (rows[0][0] > a) await older(a - D.bar);
    if (my !== seq) return;
    if (!ch.timeScale().width()) { spanWant = [a, b]; late = false; return; }
    lead = ch; ch.timeScale().setVisibleLogicalRange({ from: Math.max(0, at(a) - 1), to: Math.min(rows.length, at(b)) + 2 });
  }
  async function go(t) {   // 그 거래가 가운데 오게
    const a = t.in_ts, b = t.out_ts || now(), pad = Math.max((b - a) * 0.5, D.bar * 40);
    if (rows[0][0] > a - pad) await older(a - pad - 200 * D.bar);
    ch.timeScale().setVisibleLogicalRange({ from: Math.max(0, at(a - pad)), to: Math.min(rows.length + 8, at(b + pad) + 2) });
  }
  return { redraw: () => { marks(); legend(); }, load, live, loadInd, setTrades, setSig, go, span, recent: () => D && recent(), log: on => ch.priceScale("right").applyOptions({ mode: on ? 1 : 0 }),
    toggleInd() { showInd = !showInd; store.set("ind", showInd); loadInd(); return showInd; }, get showInd() { return showInd; } };
})();
const TFN = { "4h": "4시간", "1d": "1일", "1w": "1주" };

function drawTfs() {
  $("tfs").replaceChildren(...Object.entries(TFN).map(([k, n]) => {
    const b = el("button", k === TF ? "on" : "", n); b.setAttribute("aria-pressed", k === TF);
    b.onclick = () => { TF = k; store.set("tf", k); drawTfs(); G.load().catch(e => toast(e.message)); };
    return b;
  }));
  $("bInd").disabled = TF !== "4h"; $("bInd").title = TF === "4h" ? "CRS · 이동평균 표시" : "지표는 4시간봉에서만 보입니다";
}
function toggle(btn, on) { btn.setAttribute("aria-pressed", on); }
$("bLogScale").onclick = () => { const on = !store.get("log", false); store.set("log", on); toggle($("bLogScale"), on); G.log(on); };
$("bInd").onclick = () => toggle($("bInd"), G.toggleInd());
$("bFit").onclick = () => G.recent();

// ───────── 그래프에 전략의 매수·매도 지점 (기본 조건, 처음부터 지금까지) ─────────
let sigSeq = 0;
async function showSig() {
  const s = $("sigStrat").value, d = $("sigDir").value, my = ++sigSeq;
  $("sigDir").hidden = !s; store.set("sig", s); store.set("sigDir", d);
  if (!s) { G.setSig(null); return; }
  const name = short((BT.strategies.find(x => x.code === s) || {}).name || s), dn = short((BT.dirs.find(x => x.code === d) || {}).name || d);
  G.setSig([[], `${name} 매매 지점 불러오는 중`]);
  let r; try { r = await api(`/signals?coin=${COIN}&strategy=${s}&dir=${d}`); } catch (e) { if (my === sigSeq) { G.setSig([[], ""]); toast(e.message); } return; }
  if (my !== sigSeq) return;
  const ts = r.open ? [{ side: r.open.side, in_ts: r.open.since, in: r.open.price, open: true }, ...r.recent] : r.recent;
  G.setSig([ts, `${name} · ${dn} 매매 지점 ${r.trades}회` + (r.open ? (r.open.side > 0 ? " · 지금 매수 보유" : " · 지금 숏 보유") : "")]);
}
function initSig() {
  $("sigStrat").replaceChildren(new Option("전략 매매 지점", ""), ...BT.strategies.map(s => new Option(short(s.name), s.code)));
  $("sigDir").replaceChildren(...BT.dirs.map(d => new Option(short(d.name), d.code)));
  const s = store.get("sig", ""), d = store.get("sigDir", "tp");
  $("sigStrat").value = BT.strategies.some(x => x.code === s) ? s : "";
  $("sigDir").value = BT.dirs.some(x => x.code === d) ? d : (BT.dirs[0] || {}).code;
  $("sigStrat").onchange = $("sigDir").onchange = showSig;
  showSig();
}

// ───────── 코인 고르기 · 관심 코인 ─────────
let QUOTES = [];
function setCoin(c) {
  $("symList").hidden = true; $("symBtn").setAttribute("aria-expanded", "false");
  if (c === COIN) return;
  COIN = c; store.set("coin", c);
  $("symName").textContent = c + "USDT";
  drawWatch(); G.setTrades([], ""); showSig(); G.load().then(pollQuotes).catch(e => toast(e.message));
  if (BT) { if (BT.days === 0) setPeriod(0); run(); }
  if (btab !== "tester") showMine();
}
$("symBtn").onclick = () => {
  const m = $("symList"), open = m.hidden;
  m.replaceChildren(...BT.coins.map(c => { const b = el("button", c.code === COIN ? "on" : ""); b.setAttribute("role", "option"); b.append(el("b", "", c.code + "USDT"), el("span", "mute", c.name)); b.onclick = () => setCoin(c.code); return b; }));
  m.hidden = !open; $("symBtn").setAttribute("aria-expanded", open);
};
document.addEventListener("click", e => { if (!e.target.closest(".pop")) { $("symList").hidden = true; $("symBtn").setAttribute("aria-expanded", "false"); } });
document.addEventListener("keydown", e => { if (e.key === "Escape") $("symList").hidden = true; });
function drawWatch() {
  const hd = el("div", "hd"); hd.append(el("span", "", "코인"), el("span", "", "현재가"), el("span", "", "24시간"));
  $("watch").replaceChildren(hd, ...QUOTES.map(q => {
    const b = el("button", q.code === COIN ? "on" : ""), n = el("span"); n.append(el("b", "", q.code), el("small", "", q.name));
    b.append(n, el("span", "", price(q.price, q.digits)), el("span", sign(q.chg), pct(q.chg))); b.onclick = () => setCoin(q.code); return b;
  }));
  const q = QUOTES.find(x => x.code === COIN); if (!q) return;
  const k = BT && BT.usdt_krw, d = $("detail"), list = el("div", "kv");
  kv(list, "24시간 고가", price(q.high, q.digits)); kv(list, "24시간 저가", price(q.low, q.digits)); if (k) kv(list, "원화로", "약 " + fmt(q.price * k, q.price * k < 100 ? 2 : 0) + "원");
  const mine = ACC && ACC.slots.filter(s => s.coin === COIN) || [];
  for (const s of mine) kv(list, "내 봇", s.position + (s.pnl_pct == null ? "" : " " + pct(s.pnl_pct)), sign(s.pnl_pct));
  d.replaceChildren(el("div", "", `${q.name} / USDT`), el("div", "big", price(q.price, q.digits)), el("div", sign(q.chg), pct(q.chg) + " (24시간)"), list);
  document.title = `${price(q.price, q.digits)} ${q.code} · CRS`;
}
async function pollQuotes() {
  const c = COIN;
  try {
    const r = await api("/quotes?coin=" + c);
    QUOTES = r.quotes; drawWatch(); if (c === COIN) G.live(r.bar);
    $("conn").textContent = "";
  } catch (e) { $("conn").textContent = "현재가 연결 끊김"; }
}
setInterval(() => { if (!document.hidden && BT) pollQuotes(); }, 10000);

// ───────── 오른쪽 창 ─────────
const SIDE = { watch: drawWatch, cond() {}, alerts: loadAlerts, me: loadMe };
const narrow = () => matchMedia("(max-width:860px)").matches;
function openSide(p) {
  for (const s of $$("#side>section")) s.hidden = s.dataset.p !== p;
  for (const b of $$("#rail button")) { b.classList.toggle("on", b.dataset.p === p); b.setAttribute("aria-pressed", b.dataset.p === p); }
  $("side").classList.toggle("shut", !p);
  if (!narrow()) store.set("side", p);
  if (p) SIDE[p]();
}
for (const b of $$("#rail button")) b.onclick = () => openSide(b.classList.contains("on") ? null : b.dataset.p);
$("bCond").onclick = () => openSide("cond");

// ───────── 아래 창 ─────────
let btab = null, ACC = null, TR = null;
function openTab(b) {
  btab = b; store.set("btab", b);
  for (const x of $$("#bTabs button[data-b]")) { x.classList.toggle("on", x.dataset.b === b); x.setAttribute("aria-pressed", x.dataset.b === b); }
  for (const s of ["tester", "trades", "account"]) $("b-" + s).hidden = s !== b;
  $("srcSeg").hidden = b === "tester" || ME.sources.length < 2;
  if (b === "tester") showDetail(); else { showMine(); if (b === "account") loadAccount(); }
}
for (const x of $$("#bTabs button[data-b]")) x.onclick = () => { fold(false); openTab(x.dataset.b); };
function fold(on) { $("bottom").classList.toggle("fold", on); }
$("bFold").onclick = () => fold(!$("bottom").classList.contains("fold"));
(() => {   // 경계를 끌어 크기 조절 (키보드는 위·아래 화살표)
  const b = $("bottom"), s = $("split");
  const size = h => { const max = $("center").clientHeight - 140, v = Math.round(Math.min(Math.max(h, 120), max)); fold(false); b.style.height = v + "px"; return v; };
  const saved = store.get("h", 0); if (saved) b.style.height = `min(${saved}px,70vh)`;
  s.onpointerdown = e => {
    s.setPointerCapture(e.pointerId);
    const y = e.clientY, h = b.offsetHeight; let v = h;
    s.onpointermove = m => { v = size(h + y - m.clientY); };
    s.onpointerup = s.onpointercancel = () => { s.onpointermove = null; store.set("h", v); };
  };
  s.onkeydown = e => { if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); store.set("h", size(b.offsetHeight + (e.key === "ArrowUp" ? 24 : -24))); } };
})();
function drawSrc() {
  $("srcSeg").replaceChildren(...ME.sources.map(s => { const b = el("button", s.id === SRC ? "on" : "", s.label + (s.env === "main" ? " · 실제" : " · 데모")); b.onclick = () => { SRC = s.id; TR = ACC = null; drawSrc(); openTab(btab); }; return b; }));
}
const srcQ = () => SRC ? "?src=" + encodeURIComponent(SRC) : "";

// 내 매매
const sideCell = t => el("span", "", t.side > 0 ? "매수(롱)" : "숏");
async function showMine() {
  const my = SRC;
  $("trErr").textContent = "";
  try { const r = await api("/trades" + srcQ()); if (my !== SRC) return; TR = r; } catch (e) { $("trErr").textContent = e.message; return; }
  if (btab === "tester") return;
  const s = TR.summary;
  metrics($("trTiles"), [["실현 손익", s.closed ? usd(s.pnl_usdt) : "-", s.pnl_usdt, "USDT"], ["끝난 매매", s.closed + "회"], ["보유 중", s.open + "개"], ["승률", s.win_rate == null ? "-" : s.win_rate + "%"],
    ["평균 이익", pct(s.avg_win), s.avg_win], ["평균 손실", pct(s.avg_loss), s.avg_loss], ["가장 좋은 매매", pct(s.best), s.best], ["가장 나쁜 매매", pct(s.worst), s.worst]]);
  table($("trTable"), [["코인", 1], ["방향", 1], ["전략", 1], ["산 때", 0], ["판 때", 0], ["금액 (USDT)", 0], ["수익률", 0], ["손익 (USDT)", 0]], TR.trades.map(t => ({
    sel: t.coin === COIN && t.open,
    cells: [el("b", "", t.coin), sideCell(t), short(t.strategy), two(price(t.in, dg(t.coin)), when(t.in_ts)),
      t.open ? el("b", "", "보유 중") : two(t.out == null ? (t.note || "-") : price(t.out, dg(t.coin)), t.out_ts ? when(t.out_ts) : ""), fmt(t.cost),
      t.open ? "-" : col(t.pnl_pct, pct(t.pnl_pct)), t.open ? "-" : col(t.pnl_usdt, usd(t.pnl_usdt))],
    go: async () => { if (t.coin !== COIN) { COIN = t.coin; store.set("coin", COIN); $("symName").textContent = COIN + "USDT"; await G.load(); pollQuotes(); if (BT.days === 0) setPeriod(0); run(); showMine(); showSig(); } G.go(t); } })));
  $("trTable").hidden = !TR.trades.length;
  $("trEmpty").textContent = TR.trades.length ? "" : "아직 매매 기록이 없습니다. 봇이 사고팔면 여기에 쌓입니다.";
  const mine = TR.trades.filter(t => t.coin === COIN).map(t => ({ ...t, pnl: t.pnl_pct }));
  G.setTrades(mine, mine.length ? "내 매매 표시 중" : `${COIN} 내 매매 없음`);
}

// 내 계좌
async function loadAccount() {
  loadPerf();
  const my = SRC;
  let a; try { a = await api("/account" + srcQ()); } catch (e) { $("accErr").textContent = e.message; return; }
  if (my !== SRC) return;
  ACC = a; $("accErr").textContent = a.error || ""; drawWatch();
  let eq = 0, cap = 0; for (const s of a.slots) if (s.equity != null) { eq += s.equity; cap += s.capital; }
  const p = cap ? (eq / cap - 1) * 100 : null;
  metrics($("acTiles"), [["봇 운용 금액 평가", cap ? fmt(eq) : "-", 0, "USDT"], ["원금 대비", pct(p), p], ["원금", cap ? fmt(cap) : "-"], ["봇", a.bot.label + (a.bot.dry_run ? " (시험 모드)" : "")], ["계정", a.env === "main" ? "실제" : "데모"], ["기준", when(a.time)]]);
  table($("slots"), [["코인", 1], ["상태", 1], ["평가 (USDT)", 0], ["원금 (USDT)", 0], ["수익률", 0], ["현재가", 0]], a.slots.map(s => ({
    cells: [el("b", "", s.coin), s.position + (s.waiting ? " · 다음 신호 기다림" : "") + (s.paused ? " · ⛔ 멈춤(확인 필요)" : ""), fmt(s.equity), fmt(s.capital), col(s.pnl_pct, pct(s.pnl_pct)), price(s.price, dg(s.coin))],
    go: () => setCoin(s.coin) })));
  $("slots").hidden = !a.slots.length;
  const pl = $("plans"); pl.textContent = "";
  for (const x of a.bot.plans) { kv(pl, "전략", x.strategy_name); kv(pl, "방향", x.dir_name); for (const [c, v] of Object.entries(x.coins)) kv(pl, c, fmt(v) + " USDT"); }
  if (!a.bot.plans.length) pl.append(el("p", "mute", "정한 조건이 없습니다."));
  const bl = $("balances"); bl.textContent = "";
  for (const b of a.spot) kv(bl, "현물 " + b.asset, fmt(+b.free + +b.locked, b.asset === "USDT" ? 2 : 6));
  if (a.futures_usdt != null) kv(bl, "선물 USDT", fmt(a.futures_usdt));
}
async function loadPerf() {
  const my = SRC;
  let r; try { r = await api("/performance" + srcQ()); } catch (e) { $("perfSub").textContent = "수익률을 불러오지 못했습니다"; return; }
  if (my !== SRC) return;
  $("perfTable").textContent = "";
  if (!r.points) { $("perfSub").textContent = "봇이 4시간마다 남긴 기록이 쌓이면 여기에 보입니다."; return; }
  $("perfSub").textContent = day(r.since) + " 시작부터 · 누적 "; $("perfSub").append(col(r.total_pct, pct(r.total_pct)));
  periodTable($("perfTable"), r.yearly, r.monthly);
}
setInterval(() => { if (!document.hidden && btab === "account") loadAccount(); }, 60000);
function periodTable(box, yearly, monthly) {   // 연도 × 월
  const t = el("table"), m = Object.fromEntries(monthly.map(x => [x[0], x]));
  const heads = [["연도", 1], ["한 해", 0], ...Array.from({ length: 12 }, (_, i) => [i + 1 + "월", 0])];
  table(t, heads, [...yearly].reverse().map(y => ({ cells: [el("b", "", y[0]), col(y[1], pct(y[1])), 
    ...Array.from({ length: 12 }, (_, i) => { const x = m[y[0] + "-" + String(i + 1).padStart(2, "0")]; if (!x) return el("span", "mute", "-"); return el("span", sign(x[1]), pct(x[1], 1)); })] })));
  box.replaceChildren(t);
}

// ───────── 전략 테스터 ─────────
let btSeq = 0, btTimer = 0, RES = [], sub = "over";
const LINE = ["#4f7df0", "#e8710a", "#12a37f", "#a142f4", "#d6336c", "#0b9fc2"];   // 앱과 같은 전략별 선 색
const PERIODS = [["1개월", 30], ["3개월", 91], ["6개월", 182], ["1년", 365], ["2년", 730], ["3년", 1095], ["5년", 1826], ["전체", 0]];
function initTester() {
  BT.strats = new Set(["A", "B", "C", "S2"].filter(c => BT.strategies.some(s => s.code === c)));
  BT.days = 0; BT.vals = {}; BT.sel = null;
  $("btStrats").replaceChildren(...BT.strategies.map(s => {
    const l = el("label"), i = el("input"); i.type = "checkbox"; i.checked = BT.strats.has(s.code);
    i.onchange = () => { if (!i.checked && BT.strats.size === 1) { i.checked = true; toast("전략은 하나 이상 골라 주세요"); return; } i.checked ? BT.strats.add(s.code) : BT.strats.delete(s.code); drawTune(); run(); };
    l.append(i, short(s.name)); return l;
  }));
  for (const d of BT.dirs) $("btDir").add(new Option(d.name, d.code));
  if (BT.dirs.some(d => d.code === "tp")) $("btDir").value = "tp";
  $("btDir").onchange = () => { drawTune(); run(); };
  const pills = () => $("btPeriods").replaceChildren(...PERIODS.map(([n, d]) => { const b = el("button", d === BT.days ? "on" : "", n); b.onclick = () => { setPeriod(d); pills(); BT.fit = true; run(); }; return b; }));
  for (const i of ["btStart", "btEnd"]) $(i).onchange = () => { BT.days = -1; pills(); BT.fit = true; run(); };
  $("btCap").oninput = () => { krw(); run(700); };
  $("bTuneReset").onclick = () => { BT.vals = {}; drawTune(); run(); };
  $("tuneBox").hidden = !BT.tune;
  $("selRes").onchange = () => { BT.sel = $("selRes").value; drawOver(); showDetail(); G.loadInd(); };
  for (const b of $("subTabs").children) b.onclick = () => openSub(b.dataset.s);
  setPeriod(0); pills(); krw(); drawTune(); openSub("over"); run();
}
function openSub(s) {
  sub = s;
  for (const b of $("subTabs").children) { b.classList.toggle("on", b.dataset.s === s); b.setAttribute("aria-pressed", b.dataset.s === s); }
  for (const x of ["over", "period", "list"]) $("s-" + x).hidden = x !== s;
}
function setPeriod(days) {
  const c = BT.coins.find(x => x.code === COIN) || BT.coins[0], end = Date.now() / 1000;
  $("btEnd").value = day(end); $("btStart").value = day(days ? end - days * DAY : c.from + 60 * DAY); BT.days = days;
}
function krw() {
  const v = +$("btCap").value, k = BT.usdt_krw;
  $("btKrw").textContent = k && v > 0 ? `≈ ${fmt(v * k, 0)}원 (1 USDT = ${k.toLocaleString()}원)` : "";
}
// 고른 전략·방향에 쓰이는 조건만 보여 줌
const used = t => t.for.split("·").some(f => BT.strats.has(f) || (f === "MACD" && (BT.strats.has("M") || BT.strats.has("MD")))
  || (f === "익절" && $("btDir").value === "tp" && ["A", "B", "C", "S2"].some(s => BT.strats.has(s))));
function drawTune() {
  if (!BT.tune) return;
  $("tune").replaceChildren(...BT.tune.filter(used).map(t => {
    const row = el("div", "tune"), lb = el("label", "", t.label), inp = el("input");
    inp.type = "number"; inp.min = t.min; inp.max = t.max; inp.step = 1; inp.id = "tn-" + t.key; lb.htmlFor = inp.id;
    inp.value = BT.vals[t.key] ?? t.def;
    const mark = () => row.classList.toggle("mod", inp.value !== "" && +inp.value !== t.def);
    inp.oninput = () => { if (inp.value === "" || +inp.value === t.def) delete BT.vals[t.key]; else BT.vals[t.key] = +inp.value; mark(); run(700); };
    mark(); row.append(lb, inp, el("span", "mute", `기본 ${t.def} · ${t.for}`)); return row;
  }));
}
function params() {
  if (!BT.tune) return null;
  const o = {}; for (const t of BT.tune) if (used(t) && BT.vals[t.key] != null) o[t.key] = BT.vals[t.key];
  return Object.keys(o).length ? o : null;
}
// 무엇이든 바꾸면 바로 다시 계산 (늦게 온 예전 결과는 버림)
function run(wait = 0) {
  clearTimeout(btTimer);
  const my = ++btSeq;
  btTimer = setTimeout(async () => {
    $("btErr").textContent = ""; $("btBusy").hidden = false;
    const q = { coin: COIN, dir: $("btDir").value, start: $("btStart").value, end: $("btEnd").value, capital: +$("btCap").value };
    if (BT.days > 0) q.days = BT.days;
    const P = params(), codes = BT.strategies.map(s => s.code).filter(c => BT.strats.has(c));
    try {
      const rs = await Promise.all(codes.map(async st => {
        const color = LINE[BT.strategies.findIndex(s => s.code === st) % LINE.length];
        const [base, m] = await Promise.all([api("/backtest", { ...q, strategy: st }), P ? api("/backtest", { ...q, strategy: st, params: P }) : null]);
        const b = { ...base, key: st, color, kind: !P ? "" : m.same_as_default ? "same" : "base" };
        return b.kind === "base" ? [{ ...m, key: st + "*", color, kind: "mod" }, b] : [b];
      }));
      if (my === btSeq) results(rs.flat());
    } catch (e) { if (my === btSeq) $("btErr").textContent = e.message; }
    if (my === btSeq) $("btBusy").hidden = true;
  }, wait);
}
const KIND = { base: "기본", mod: "바꾼 조건", same: "영향 없음" };
const label = r => short(r.strategy) + (r.kind === "mod" || r.kind === "base" ? ` · ${KIND[r.kind]}` : "");
function results(rs) {
  RES = [...rs].sort((a, b) => b.return_pct - a.return_pct);
  if (!RES.some(r => r.key === BT.sel)) {   // 조건을 바꾸면 같은 전략의 '바꾼 조건'을, 되돌리면 기본을 이어서 봄
    const c = (BT.sel || "").replace("*", ""); BT.sel = (RES.find(r => r.key === c) || RES[0]).key;
  }
  if (RES.some(r => r.key === BT.sel + "*") && !BT.keep) BT.sel += "*";
  BT.keep = RES.some(r => r.kind === "mod");
  const r0 = rs[0];
  $("btTitle").textContent = `${r0.coin_name} · ${r0.dir} · ${day(r0.from)} ~ ${day(r0.to)}`;
  $("selRes").replaceChildren(...RES.map(r => new Option(label(r), r.key, false, r.key === BT.sel)));
  EQ.set(rs); drawOver(); showDetail(); G.loadInd();
  if (BT.fit) { BT.fit = false; G.span(r0.from, r0.to); }   // 기간을 바꾸면 코인 그래프도 그 기간으로
}
const picked = () => RES.find(r => r.key === BT.sel);
function drawOver() {
  const r = picked(); if (!r) return;
  metrics($("metrics"), [["순이익", usd(r.final - r.capital), r.final - r.capital, "USDT"], ["수익률", pct(r.return_pct), r.return_pct], ["연 수익률", pct(r.cagr_pct), r.cagr_pct], ["최대 낙폭", pct(r.mdd_pct), r.mdd_pct],
    ["매매 횟수", r.trades + "회"], ["승률", r.win_rate == null ? "-" : r.win_rate + "%"], ["이익 ÷ 손실", r.profit_factor == null ? "-" : fmt(r.profit_factor)]]);
  table($("cmp"), [["비교", 1], ["수익률", 0], ["낙폭", 0], ["매매", 0], ["승률", 0], ["지금", 1]], [...RES.map(x => {
    const n = el("span"), l = el("i", "ln" + (x.kind === "base" ? " dash" : "")); l.style.setProperty("--c", x.color); n.append(l, short(x.strategy)); if (x.kind) n.append(el("span", "tag " + x.kind, KIND[x.kind]));
    return { sel: x.key === BT.sel, go: () => { BT.sel = $("selRes").value = x.key; drawOver(); showDetail(); G.loadInd(); },
      cells: [n, col(x.return_pct, pct(x.return_pct)), pct(x.mdd_pct, 1), x.trades + (x.liquidations ? ` (청산 ${x.liquidations})` : ""), x.win_rate == null ? "-" : x.win_rate + "%", x.open ? (x.open.side > 0 ? "매수 보유" : "숏 보유") : "현금"] };
  })]);
}
function showDetail() {
  const r = picked(); if (!r || btab !== "tester") return;
  periodTable($("s-period"), r.yearly, r.monthly);
  const ts = r.open ? [{ side: r.open.side, in_ts: r.open.since, in: r.open.price, open: true }, ...r.recent] : r.recent;
  $("listNote").textContent = `${label(r)} · 전체 ${r.trades}회` + (r.recent.length < r.trades ? ` 중 최근 ${r.recent.length}회` : "") + " · 줄을 누르면 그래프가 그때로 이동합니다";
  let no = r.trades + (r.open ? 1 : 0);
  table($("btTrades"), [["번호", 1], ["방향", 1], ["산 때", 0], ["판 때", 0], ["기간", 0], ["수익률", 0]], ts.map(t => ({
    cells: [no--, sideCell(t), two(price(t.in, dg(r.coin)), when(t.in_ts)), t.open ? el("b", "", "보유 중") : two(price(t.out, dg(r.coin)), when(t.out_ts)), t.open ? "-" : fmt((t.out_ts - t.in_ts) / DAY, 1) + "일", t.open ? "-" : col(t.pnl, pct(t.pnl))],
    go: () => G.go(t) })));
  G.setTrades(ts, `${label(r)} 시험 매매 표시 중`);
}
// 자산 곡선
const EQ = (() => {
  let ch = null, lines = [], rs = [], log = false; const at = new Map();   // log: 10배 넘게 차이 나면 로그 눈금 (초반 움직임도 보이게)
  function show(t) {
    const i = t == null ? rs[0].curve.length - 1 : at.get(t); if (i === undefined) return;
    const c0 = rs[0].curve[i], sp = (k, v, s) => { const x = el("span", "", k + " "); x.append(el("b", sign(s), v)); return x; }, g = (v, r) => (v / r.capital - 1) * 100;
    $("eqRead").replaceChildren(el("span", "", when(c0[0])), ...rs.filter(r => r.kind !== "base").map(r => sp(short(r.strategy), pct(g(r.curve[i][1], r)), g(r.curve[i][1], r))));
  }
  return { set(list) {
    rs = list;
    if (!ch) { ch = newChart($("eq"), { layout: NOLOGO, localization: { priceFormatter: v => { const x = log ? 10 ** v : v; return fmt(x, x < 100 ? 2 : 0); } } }); ch.subscribeCrosshairMove(p => rs.length && show(p.time ?? null));
      let was = 0; ch.timeScale().subscribeSizeChange(w => { if (!was && w) ch.timeScale().fitContent(); was = w; }); }
    for (const s of lines) ch.removeSeries(s);
    lines = []; at.clear(); rs[0].curve.forEach((c, i) => at.set(c[0] + KST, i));
    const all = rs.flatMap(r => r.curve.map(c => c[1])).map(v => Math.max(v, 0.01));
    const lo = all.reduce((a, b) => Math.min(a, b)), hi = all.reduce((a, b) => Math.max(a, b)); log = hi / lo > 10;
    const add = (k, data, o) => {
      const s = ch.addLineSeries({ priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "price", precision: 2, minMove: log ? 1 : 0.01 }, ...o });
      s.setData(data.map(c => { const v = Math.max(c[k], 0.01); return { time: c[0] + KST, value: log ? Math.log10(v) : v }; })); lines.push(s);
    };
    for (const r of rs) add(1, r.curve, { color: r.color, lineWidth: r.kind === "base" ? 1 : 2, lineStyle: r.kind === "base" ? 2 : 0 });
    ch.timeScale().fitContent(); show(null);
  } };
})();

// ───────── 알림 · 내 정보 ─────────
async function loadAlerts() {
  try {
    const r = await api("/notifications");
    $("alerts").replaceChildren(...r.items.map(it => { const d = el("div", "alert" + (it.level === "error" ? " error" : "")); d.append(el("div", "mute", when(it.t)), el("div", "", it.text)); return d; }));
    $("alertsEmpty").textContent = r.items.length ? "" : "아직 알림이 없습니다. 앱 봇이 사고팔면 여기에 쌓입니다.";
  } catch (e) { $("alertsEmpty").textContent = e.message; }
}
async function loadMe() {
  try { ME = await api("/me"); } catch (e) { return; }
  const m = $("meList"); m.textContent = "";
  kv(m, "이름", ME.nickname); kv(m, "아이디", ME.login_id); kv(m, "이 웹페이지", "보기·시험 전용"); kv(m, "조건 바꿔 시험", ME.owner ? "사용 가능" : "사용 안 함");
  $("browsers").replaceChildren(...ME.browsers.map(x => {
    const d = el("div", "brw"), l = el("div", "", x.name + (x.here ? " (지금 여기)" : "")), b = el("button", "", "해제");
    l.append(el("div", "mute", "마지막 로그인 " + when(x.last_login)));
    b.onclick = async () => {
      if (!confirm(`${x.name} 등록을 해제할까요?` + (x.here ? "\n지금 이 브라우저라 바로 로그아웃됩니다." : ""))) return;
      try { await api("/browsers/remove", { id: x.id }); toast("해제했습니다"); loadMe(); } catch (e) { toast(e.message); }
    };
    d.append(l, b); return d;
  }));
}
async function savePw(body, n1, n2, err) {
  err.textContent = "";
  if (n1.value !== n2.value) { err.textContent = "새 비밀번호 두 칸이 다릅니다."; return false; }
  try { await api("/password", { ...body, new: n1.value }); n1.value = n2.value = ""; toast("비밀번호를 바꿨습니다"); return true; } catch (e) { err.textContent = e.message; return false; }
}
$("pwForm").onsubmit = async e => { e.preventDefault(); if (await savePw({ old: $("pwOld").value }, $("pwNew"), $("pwNew2"), $("pwErr"))) $("pwOld").value = ""; };
$("fpForm").onsubmit = async e => { e.preventDefault(); if (await savePw({}, $("fpNew"), $("fpNew2"), $("fpErr"))) setTimeout(() => location.reload(), 700); };
function forcePw() { $("forcePw").hidden = false; $("app").hidden = true; }
$("bLogout").onclick = $("bLogout2").onclick = async () => { try { await api("/logout", {}); } catch (e) { /* 이미 로그아웃됨 */ } location.replace("/"); };

(async () => {
  try { ME = await api("/me"); } catch (e) { return; }
  if (ME.must_change_pw) { forcePw(); return; }
  $("app").hidden = false; $("nick").textContent = ME.nickname;
  SRC = (ME.sources.find(s => s.started) || ME.sources[0] || {}).id || null;
  drawSrc(); drawTfs(); toggle($("bLogScale"), store.get("log", false)); G.log(store.get("log", false));
  $("bInd").hidden = !ME.owner; toggle($("bInd"), G.showInd);
  try { BT = await api("/backtest/options"); } catch (e) { $("btErr").textContent = e.message; return; }
  if (!BT.coins.some(c => c.code === COIN)) COIN = (BT.coins[0] || {}).code;
  $("symName").textContent = COIN + "USDT";
  initSig();
  openSide(narrow() ? null : store.get("side", "watch"));
  btab = store.get("btab", "tester"); initTester(); openTab(btab);
  G.load().then(pollQuotes).catch(e => toast(e.message));
  if (btab !== "account") api("/account" + srcQ()).then(a => { ACC = a; drawWatch(); }).catch(() => {});
})();
