"""Build standalone interactive HTML report for Strategy 04 (4 Stochastics Ribbon v6)
comparing Binance Futures (4h), Upbit KRW Spot (4h), and US NASDAQ TQQQ against
S2 (CRS ±50), Hybrid A/C, and Buy & Hold.
"""

from __future__ import annotations

import json
from pathlib import Path

ARTIFACT_DIR = Path(
    "/home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/d4e14da0-7a6a-4020-ac6d-6e3b6a1aa365"
)

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>4 Stochastics Ribbon v6 — 선물 · 현물 · TQQQ 3대 시장 검증 리포트</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
<style>
  :root {
    --bg: #0b1120;
    --panel: #111827;
    --panel2: #1e293b;
    --border: #293548;
    --text: #e2e8f0;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --green: #4ade80;
    --red: #f87171;
    --amber: #fbbf24;
    --purple: #c084fc;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 24px; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans KR", sans-serif;
    line-height: 1.5;
  }
  .wrap { max-width: 1280px; margin: 0 auto; }
  header {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end;
    gap: 16px; border-bottom: 1px solid var(--border); padding-bottom: 18px; margin-bottom: 20px;
  }
  h1 { margin: 0; font-size: 24px; letter-spacing: -0.02em; color: #f8fafc; }
  .sub { color: var(--muted); font-size: 13px; margin-top: 4px; }
  .tabs { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }
  .tab {
    background: var(--panel); border: 1px solid var(--border); color: var(--muted);
    padding: 9px 16px; border-radius: 10px; cursor: pointer; font-size: 13px; font-weight: 600;
    transition: all .15s;
  }
  .tab:hover { border-color: var(--accent); color: var(--text); }
  .tab.active { background: #0ea5e9; border-color: #38bdf8; color: #082f49; }
  .controls {
    display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 16px;
  }
  .pill-group {
    display: inline-flex; background: var(--panel); border: 1px solid var(--border);
    border-radius: 8px; padding: 3px;
  }
  .pill {
    border: none; background: transparent; color: var(--muted); padding: 6px 12px;
    border-radius: 6px; cursor: pointer; font-size: 12px; font-weight: 600;
  }
  .pill.active { background: var(--panel2); color: #f8fafc; }
  .kpis {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 12px; margin-bottom: 18px;
  }
  .kpi {
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px;
  }
  .kpi-label { font-size: 12px; color: var(--muted); margin-bottom: 4px; }
  .kpi-val { font-size: 22px; font-weight: 700; color: #f8fafc; }
  .kpi-sub { font-size: 12px; color: var(--muted); margin-top: 3px; }
  .pos { color: var(--green); }
  .neg { color: var(--red); }
  .warn { color: var(--amber); }
  .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 18px; }
  @media (max-width: 920px) { .grid-2 { grid-template-columns: 1fr; } }
  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: 14px;
    padding: 16px 18px; margin-bottom: 18px;
  }
  .card h2 {
    margin: 0 0 12px 0; font-size: 15px; font-weight: 700; color: #f1f5f9;
    display: flex; justify-content: space-between; align-items: center;
  }
  .chart-box { position: relative; height: 340px; width: 100%; }
  .chart-box-sm { position: relative; height: 270px; width: 100%; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 9px 10px; border-bottom: 1px solid #1e293b; text-align: right; white-space: nowrap; }
  th { color: var(--muted); font-weight: 600; font-size: 12px; background: #0f172a; }
  th:first-child, td:first-child { text-align: left; }
  tr:hover td { background: rgba(56, 189, 248, 0.05); }
  tr.hl td { background: rgba(56, 189, 248, 0.11); font-weight: 600; }
  .badge {
    display: inline-block; padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 700;
    margin-left: 6px;
  }
  .b-best { background: rgba(74, 222, 128, 0.18); color: #4ade80; }
  .b-bench { background: rgba(148, 163, 184, 0.18); color: #cbd5e1; }
  .table-scroll { overflow-x: auto; }
  .note {
    background: #0f172a; border-left: 3px solid var(--accent); padding: 12px 14px;
    border-radius: 8px; font-size: 13px; color: #cbd5e1; margin-top: 10px;
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>4 Stochastics Ribbon v6 (YSLee) — 3대 시장 교차 백테스트</h1>
      <div class="sub">기준 지표: K=676, D3=19 / D2=38 / D1=156 / D4=500 (4시간봉 기본) · 기존 S2(CRS ±50) &amp; 하이브리드 A/C 직접 비교</div>
    </div>
    <div class="sub" id="metaBadge"></div>
  </header>

  <div class="tabs" id="marketTabs">
    <button class="tab active" data-market="futures">1. 바이낸스 선물 Top-20 (4h · 5.9년)</button>
    <button class="tab" data-market="spot">2. 업비트 현물 17종목 (4h · 8.9년)</button>
    <button class="tab" data-market="tqqq">3. 미국 나스닥 TQQQ (11.9년 · 100만원)</button>
  </div>

  <div class="controls" id="controlsRow">
    <div class="pill-group" id="seedToggle">
      <button class="pill active" data-seed="p100">시드 100% 투입</button>
      <button class="pill" data-seed="p50">시드 50% 투입 (섀넌)</button>
    </div>
    <div class="pill-group" id="scaleToggle">
      <button class="pill active" data-scale="log">로그 스케일 (Log)</button>
      <button class="pill" data-scale="linear">선형 스케일 (Linear)</button>
    </div>
  </div>

  <div class="kpis" id="kpiGrid"></div>

  <div class="card">
    <h2><span id="eqTitle">누적 시드 성장 곡선</span></h2>
    <div class="chart-box"><canvas id="eqChart"></canvas></div>
  </div>

  <div class="grid-2">
    <div class="card">
      <h2>최대 낙폭 (Underwater MDD %)</h2>
      <div class="chart-box-sm"><canvas id="ddChart"></canvas></div>
    </div>
    <div class="card">
      <h2>연도별 수익률 비교 (%)</h2>
      <div class="chart-box-sm"><canvas id="yrChart"></canvas></div>
    </div>
  </div>

  <div class="card">
    <h2><span id="tblTitle">전략별 전체 성과 비교표</span></h2>
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>전략 모델</th>
            <th>최종 자산</th>
            <th>누적 수익률</th>
            <th>연복리 (CAGR)</th>
            <th>최대 낙폭 (MDD)</th>
            <th>Sharpe</th>
            <th>Calmar</th>
            <th>거래수</th>
            <th>승률</th>
            <th>손익비 (PF)</th>
          </tr>
        </thead>
        <tbody id="metricsBody"></tbody>
      </table>
    </div>
    <div class="note" id="marketNote"></div>
  </div>

  <div class="card" id="subAssetCard" style="display:none;">
    <h2><span id="subAssetTitle">BTC / ETH 단독 검증 (4h)</span></h2>
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>전략 모델</th>
            <th>BTC 최종</th>
            <th>BTC 수익률</th>
            <th>BTC MDD</th>
            <th>ETH 최종</th>
            <th>ETH 수익률</th>
            <th>ETH MDD</th>
          </tr>
        </thead>
        <tbody id="subAssetBody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>
const DATA = __DATA_JSON__;

const COLORS = {
  m1_ribbon_fast: "#f472b6",
  m2_ribbon_trend: "#38bdf8",
  m3_pullback: "#fbbf24",
  m4_macro_cross: "#4ade80",
  bench_s2_crs50: "#a78bfa",
  bench_hyb_a: "#fb923c",
  bench_hyb_c: "#2dd4bf",
  bh: "#94a3b8",
  m1_orig: "#f472b6",
  m2_orig: "#38bdf8",
  m3_orig: "#fbbf24",
  m4_orig: "#4ade80",
  m1_div2: "#f9a8d4",
  m2_div2: "#60a5fa",
  m3_div2: "#fcd34d",
  m4_div2: "#86efac",
  m2_div6: "#c084fc",
  m4_div6: "#22d3ee"
};

let state = { market: "futures", seed: "p100", scale: "log" };
let eqChart = null, ddChart = null, yrChart = null;

function fmtVal(v, unit) {
  const s = Number(v).toLocaleString("ko-KR", { maximumFractionDigits: 1 });
  return unit === "$" ? "$" + s : s + "만원";
}
function fmtPct(v) {
  const n = Number(v);
  return (n >= 0 ? "+" : "") + n.toFixed(1) + "%";
}

function getActiveView() {
  if (state.market === "futures") {
    return {
      title: "바이낸스 USD-M 선물 Top-20 포트폴리오 (4h · 2021~2026 · 1x 양방향 · 펀딩비 포함)",
      unit: "$",
      init: 1000,
      dates: DATA.dates.bf_59,
      labels: DATA.labels,
      rows: DATA.binance_futures_top20[state.seed],
      plotKeys: ["m2_ribbon_trend", "m4_macro_cross", "m1_ribbon_fast", "m3_pullback", "bench_s2_crs50", "bench_hyb_c", "bh"],
      yrKeys: ["m2_ribbon_trend", "m4_macro_cross", "bench_s2_crs50", "bh"],
      sub: DATA.binance_futures_btc_eth[state.seed],
      subPair: ["BTCUSDT", "ETHUSDT"],
      subUnit: "$",
      subTitle: "바이낸스 선물 BTC / ETH 단독 검증 (4h · 2023~2026 · $100 시작)",
      note: "바이낸스 USD-M 선물 20종목 동일비중(종목당 $50, 총 $1,000), 실제 8시간 펀딩비·테이커 0.04%·슬리피지 3bps·격리마진 MMR 0.4% 반영. 2020-05-01부터 워밍업 완료."
    };
  }
  if (state.market === "spot") {
    return {
      title: "업비트 원화 현물 2017 원년 17종목 포트폴리오 (4h · 2018~2026 · 롱전용)",
      unit: "만",
      init: 1000,
      dates: DATA.dates.up_89,
      labels: DATA.labels,
      rows: DATA.upbit_spot_17[state.seed],
      plotKeys: ["m2_ribbon_trend", "m4_macro_cross", "m1_ribbon_fast", "m3_pullback", "bench_s2_crs50", "bench_hyb_c", "bh"],
      yrKeys: ["m2_ribbon_trend", "m4_macro_cross", "bench_hyb_c", "bh"],
      sub: DATA.upbit_spot_btc_eth[state.seed],
      subPair: ["KRW-BTC", "KRW-ETH"],
      subUnit: "만",
      subTitle: "업비트 현물 BTC / ETH 단독 검증 (4h · 2018~2026 · 100만원 시작)",
      note: "업비트 2017년 원년 상장 17종목 동일비중(총 1,000만원), 현물 롱전용 1x, 편도 수수료 0.05% + 슬리피지 5bps 반영. (4Stoch D4=500은 2017-09 상장 이후 1,176봉 워밍업 완료 시점인 2018-04부터 매매 개시)"
    };
  }
  return {
    title: "미국 나스닥 3배 ETF TQQQ (2015-01-02 ~ 2026-11-25 · 11.9년 · 100만원 · 시드 100%)",
    unit: "만",
    init: 100,
    dates: DATA.dates.tqqq,
    labels: DATA.tqqq_labels,
    rows: DATA.tqqq,
    plotKeys: ["bh", "bench_s2_crs50", "m4_div2", "m2_div2", "m4_orig", "m2_orig", "m4_div6", "bench_hyb_c"],
    yrKeys: ["bh", "bench_s2_crs50", "m4_div2", "m4_orig"],
    sub: null,
    note: "Yahoo Finance 액면분할·배당 수정주가(Total Return) 일봉(2010-02-11 IPO부터 1,231거래일 워밍업 완료), 편도 0.07% + 슬리피지 2bps, 환율 변동 미반영. 일봉 기준 원본(676/500), 미국장 4h 환산(÷2: 338/250), 24h 환산(÷6: 113/83) 동시 검증."
  };
}

function render() {
  const v = getActiveView();
  document.getElementById("seedToggle").style.display = state.market === "tqqq" ? "none" : "inline-flex";
  document.getElementById("metaBadge").textContent = state.market === "tqqq" ? "시드 100% 고정" : (state.seed === "p100" ? "시드 100% 투입" : "시드 50% 투입");
  document.getElementById("eqTitle").textContent = v.title;
  document.getElementById("tblTitle").textContent = "전략별 전체 성과 비교 (" + (v.unit === "$" ? "$1,000 시작" : (v.init.toLocaleString() + "만원 시작")) + ")";
  document.getElementById("marketNote").textContent = v.note;

  // Find best 4Stoch strategy by return and by Calmar
  const stochKeys = Object.keys(v.rows).filter(k => k.startsWith("m"));
  let bestRetKey = stochKeys[0], bestCalKey = stochKeys[0];
  for (const k of stochKeys) {
    if (v.rows[k].return_pct > v.rows[bestRetKey].return_pct) bestRetKey = k;
    if (v.rows[k].calmar > v.rows[bestCalKey].calmar) bestCalKey = k;
  }
  const bRet = v.rows[bestRetKey];
  const bCal = v.rows[bestCalKey];
  const s2 = v.rows["bench_s2_crs50"];
  const bh = v.rows["bh"];

  document.getElementById("kpiGrid").innerHTML = `
    <div class="kpi">
      <div class="kpi-label">4Stoch 최고 수익 모델</div>
      <div class="kpi-val pos">${fmtVal(bRet.final, v.unit)}</div>
      <div class="kpi-sub">${v.labels[bestRetKey]} (${fmtPct(bRet.return_pct)} / MDD ${bRet.mdd_pct.toFixed(1)}%)</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">4Stoch 최고 효율 (Calmar)</div>
      <div class="kpi-val" style="color:#38bdf8">${bCal.calmar.toFixed(2)}</div>
      <div class="kpi-sub">${v.labels[bestCalKey]} (CAGR ${fmtPct(bCal.cagr_pct)} / MDD ${bCal.mdd_pct.toFixed(1)}%)</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">[비교] 기존 S2 (CRS ±50)</div>
      <div class="kpi-val" style="color:#c084fc">${fmtVal(s2.final, v.unit)}</div>
      <div class="kpi-sub">${fmtPct(s2.return_pct)} · MDD ${s2.mdd_pct.toFixed(1)}% · Calmar ${s2.calmar.toFixed(2)}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">[비교] 단순 홀딩 (Buy &amp; Hold)</div>
      <div class="kpi-val">${fmtVal(bh.final, v.unit)}</div>
      <div class="kpi-sub">${fmtPct(bh.return_pct)} · MDD <span class="neg">${bh.mdd_pct.toFixed(1)}%</span> · Calmar ${bh.calmar.toFixed(2)}</div>
    </div>
  `;

  // Equity chart
  if (eqChart) eqChart.destroy();
  eqChart = new Chart(document.getElementById("eqChart"), {
    type: "line",
    data: {
      labels: v.dates,
      datasets: v.plotKeys.filter(k => v.rows[k]).map(k => ({
        label: v.labels[k],
        data: v.rows[k].curve,
        borderColor: COLORS[k] || "#94a3b8",
        borderWidth: (k === bestRetKey || k === "bh") ? 2.5 : 1.7,
        borderDash: k === "bh" ? [5, 4] : (k.startsWith("bench") ? [3, 3] : []),
        pointRadius: 0,
        tension: 0.1
      }))
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { labels: { color: "#cbd5e1", font: { size: 11 } } } },
      scales: {
        x: { ticks: { color: "#94a3b8", maxTicksLimit: 10 }, grid: { color: "rgba(148,163,184,0.08)" } },
        y: {
          type: state.scale,
          ticks: { color: "#94a3b8", callback: val => fmtVal(val, v.unit) },
          grid: { color: "rgba(148,163,184,0.10)" }
        }
      }
    }
  });

  // Drawdown chart
  if (ddChart) ddChart.destroy();
  ddChart = new Chart(document.getElementById("ddChart"), {
    type: "line",
    data: {
      labels: v.dates,
      datasets: v.yrKeys.filter(k => v.rows[k]).map(k => ({
        label: v.labels[k],
        data: v.rows[k].dd,
        borderColor: COLORS[k] || "#94a3b8",
        borderWidth: k === "bh" ? 2 : 1.8,
        borderDash: k === "bh" ? [4, 4] : [],
        pointRadius: 0,
        fill: k === bestCalKey,
        backgroundColor: "rgba(56, 189, 248, 0.10)"
      }))
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { labels: { color: "#cbd5e1", font: { size: 11 } } } },
      scales: {
        x: { ticks: { color: "#94a3b8", maxTicksLimit: 8 }, grid: { color: "rgba(148,163,184,0.08)" } },
        y: { max: 0, ticks: { color: "#94a3b8", callback: val => val + "%" }, grid: { color: "rgba(148,163,184,0.10)" } }
      }
    }
  });

  // Yearly chart
  if (yrChart) yrChart.destroy();
  const years = Object.keys(v.rows.bh.yearly).sort();
  yrChart = new Chart(document.getElementById("yrChart"), {
    type: "bar",
    data: {
      labels: years,
      datasets: v.yrKeys.filter(k => v.rows[k]).map(k => ({
        label: v.labels[k],
        data: years.map(y => v.rows[k].yearly[y] ?? 0),
        backgroundColor: COLORS[k] || "#94a3b8",
        borderRadius: 3
      }))
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { labels: { color: "#cbd5e1", font: { size: 11 } } } },
      scales: {
        x: { ticks: { color: "#94a3b8" }, grid: { display: false } },
        y: { ticks: { color: "#94a3b8", callback: val => val + "%" }, grid: { color: "rgba(148,163,184,0.10)" } }
      }
    }
  });

  // Table
  const order = Object.keys(v.rows);
  document.getElementById("metricsBody").innerHTML = order.map(k => {
    const r = v.rows[k];
    const isBest = k === bestRetKey;
    const isBench = k.startsWith("bench") || k === "bh";
    const badge = isBest ? '<span class="badge b-best">4Stoch 1위</span>' : (isBench ? '<span class="badge b-bench">비교군</span>' : "");
    return `
      <tr class="${isBest ? "hl" : ""}">
        <td>${v.labels[k]}${badge}</td>
        <td>${fmtVal(r.final, v.unit)}</td>
        <td class="${r.return_pct >= 0 ? "pos" : "neg"}">${fmtPct(r.return_pct)}</td>
        <td class="${r.cagr_pct >= 0 ? "pos" : "neg"}">${fmtPct(r.cagr_pct)}</td>
        <td class="neg">${r.mdd_pct.toFixed(1)}%</td>
        <td>${r.sharpe.toFixed(2)}</td>
        <td>${r.calmar.toFixed(2)}</td>
        <td>${r.trades}</td>
        <td>${k === "bh" ? "-" : r.win_rate_pct.toFixed(1) + "%"}</td>
        <td>${k === "bh" ? "-" : r.pf.toFixed(2)}</td>
      </tr>
    `;
  }).join("");

  // Sub-asset BTC/ETH card
  const subCard = document.getElementById("subAssetCard");
  if (v.sub) {
    subCard.style.display = "block";
    document.getElementById("subAssetTitle").textContent = v.subTitle;
    const [a1, a2] = v.subPair;
    document.getElementById("subAssetBody").innerHTML = Object.keys(v.sub[a1]).map(k => {
      const r1 = v.sub[a1][k], r2 = v.sub[a2][k];
      return `
        <tr>
          <td>${v.labels[k]}</td>
          <td>${fmtVal(r1.final, v.subUnit)}</td>
          <td class="${r1.return_pct >= 0 ? "pos" : "neg"}">${fmtPct(r1.return_pct)}</td>
          <td class="neg">${r1.mdd_pct.toFixed(1)}%</td>
          <td>${fmtVal(r2.final, v.subUnit)}</td>
          <td class="${r2.return_pct >= 0 ? "pos" : "neg"}">${fmtPct(r2.return_pct)}</td>
          <td class="neg">${r2.mdd_pct.toFixed(1)}%</td>
        </tr>
      `;
    }).join("");
  } else {
    subCard.style.display = "none";
  }
}

document.querySelectorAll("#marketTabs .tab").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#marketTabs .tab").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    state.market = btn.dataset.market;
    render();
  });
});
document.querySelectorAll("#seedToggle .pill").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#seedToggle .pill").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    state.seed = btn.dataset.seed;
    render();
  });
});
document.querySelectorAll("#scaleToggle .pill").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#scaleToggle .pill").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    state.scale = btn.dataset.scale;
    render();
  });
});

render();
</script>
</body>
</html>
"""


def main() -> None:
    src = Path("reports/four_stoch_results.json")
    data_str = src.read_text(encoding="utf-8")
    # Strip per_asset from embedded JSON to keep HTML compact and snappy
    data = json.loads(data_str)
    for section in ("binance_futures_top20", "upbit_spot_17"):
        for pk in data[section]:
            for sk in data[section][pk]:
                data[section][pk][sk].pop("per_asset", None)
    for section in ("binance_futures_btc_eth", "upbit_spot_btc_eth"):
        for pk in data[section]:
            for sym in data[section][pk]:
                for sk in data[section][pk][sym]:
                    data[section][pk][sym][sk].pop("per_asset", None)
                    data[section][pk][sym][sk].pop("curve", None)
                    data[section][pk][sym][sk].pop("dd", None)
    for sk in data["tqqq"]:
        data["tqqq"][sk].pop("per_asset", None)

    compact_json = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    html = HTML_TEMPLATE.replace("__DATA_JSON__", compact_json)

    out_local = Path("reports/four_stoch_v6_report.html")
    out_local.write_text(html, encoding="utf-8")
    print(f"Wrote {out_local} ({len(html):,} bytes)")

    if ARTIFACT_DIR.exists():
        out_art = ARTIFACT_DIR / "four_stoch_v6_report.html"
        out_art.write_text(html, encoding="utf-8")
        print(f"Wrote {out_art} ({len(html):,} bytes)")


if __name__ == "__main__":
    main()
