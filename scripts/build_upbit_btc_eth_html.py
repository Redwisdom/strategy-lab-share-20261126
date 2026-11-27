"""Build standalone interactive HTML dashboard for Upbit BTC+ETH Core Hybrid Backtest
with direct apples-to-apples Bithumb BTC+ETH comparison (8.9y & 5.9y, 100% & 50% seed).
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
<title>업비트 현물 BTC · ETH 2대장 하이브리드 백테스트 (vs 빗썸 동일기간 비교)</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
<style>
  :root {
    --bg: #0b1120; --panel: #111827; --panel2: #1e293b; --border: #293548;
    --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8; --green: #4ade80;
    --red: #f87171; --amber: #fbbf24; --purple: #c084fc;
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
    gap: 14px; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 18px;
  }
  h1 { margin: 0; font-size: 23px; color: #f8fafc; }
  .sub { color: var(--muted); font-size: 13px; margin-top: 4px; }
  .controls { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 18px; align-items: center; }
  .pill-group {
    display: inline-flex; background: var(--panel); border: 1px solid var(--border);
    border-radius: 9px; padding: 3px;
  }
  .pill {
    border: none; background: transparent; color: var(--muted); padding: 7px 14px;
    border-radius: 7px; cursor: pointer; font-size: 12px; font-weight: 600;
  }
  .pill.active { background: #0ea5e9; color: #082f49; }
  .kpis {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
    gap: 12px; margin-bottom: 18px;
  }
  .kpi { background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }
  .kpi-label { font-size: 12px; color: var(--muted); margin-bottom: 4px; }
  .kpi-val { font-size: 22px; font-weight: 700; color: #f8fafc; }
  .kpi-sub { font-size: 12px; color: var(--muted); margin-top: 4px; }
  .pos { color: var(--green); }
  .neg { color: var(--red); }
  .card { background: var(--panel); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px; margin-bottom: 18px; }
  .card h2 { margin: 0 0 12px 0; font-size: 15px; color: #f1f5f9; }
  .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 18px; }
  @media (max-width: 920px) { .grid-2 { grid-template-columns: 1fr; } }
  .chart-box { position: relative; height: 340px; width: 100%; }
  .chart-box-sm { position: relative; height: 270px; width: 100%; }
  .table-scroll { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 9px 10px; border-bottom: 1px solid #1e293b; text-align: right; white-space: nowrap; }
  th { color: var(--muted); font-weight: 600; font-size: 12px; background: #0f172a; }
  th:first-child, td:first-child { text-align: left; }
  tr.hl td { background: rgba(56, 189, 248, 0.11); font-weight: 600; }
  .badge { display: inline-block; padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 700; margin-left: 6px; }
  .b-best { background: rgba(74, 222, 128, 0.18); color: #4ade80; }
  .note { background: #0f172a; border-left: 3px solid var(--accent); padding: 12px 14px; border-radius: 8px; font-size: 13px; color: #cbd5e1; margin-top: 12px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>업비트(Upbit) 현물 BTC · ETH 2대장 하이브리드 백테스트</h1>
      <div class="sub">초기 자본 200만원 (KRW-BTC 100만원 + KRW-ETH 100만원) · 4시간봉 · 롱전용 1x · 빗썸 동일기간 직접 비교 포함</div>
    </div>
    <div class="sub" id="statusBadge"></div>
  </header>

  <div class="controls">
    <div class="pill-group" id="winToggle">
      <button class="pill active" data-win="w_89y">전체 8.9년 (2018~2026)</button>
      <button class="pill" data-win="w_59y">최근 5.9년 (2021~2026)</button>
    </div>
    <div class="pill-group" id="seedToggle">
      <button class="pill active" data-seed="p100">시드 100% 투입</button>
      <button class="pill" data-seed="p50">시드 50% 투입</button>
    </div>
    <div class="pill-group" id="exToggle">
      <button class="pill active" data-ex="upbit">업비트 (0.05%+2bps)</button>
      <button class="pill" data-ex="upbit_5bps">업비트 보수적 (0.05%+5bps)</button>
      <button class="pill" data-ex="bithumb">[비교] 빗썸 (0.04%+2bps)</button>
    </div>
    <div class="pill-group" id="scaleToggle">
      <button class="pill active" data-scale="log">로그 스케일</button>
      <button class="pill" data-scale="linear">선형 스케일</button>
    </div>
  </div>

  <div class="kpis" id="kpiGrid"></div>

  <div class="card">
    <h2 id="eqTitle">BTC + ETH 2대장 합산 시드 성장 곡선 (200만원 시작)</h2>
    <div class="chart-box"><canvas id="eqChart"></canvas></div>
  </div>

  <div class="grid-2">
    <div class="card">
      <h2>최대 낙폭 (Underwater MDD %)</h2>
      <div class="chart-box-sm"><canvas id="ddChart"></canvas></div>
    </div>
    <div class="card">
      <h2>연도별 합산 수익률 (%)</h2>
      <div class="chart-box-sm"><canvas id="yrChart"></canvas></div>
    </div>
  </div>

  <div class="card">
    <h2>전략별 전체 성과 비교 (합산 200만원 · BTC 100만원 · ETH 100만원)</h2>
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>전략 모델</th>
            <th>합계 최종</th>
            <th>합계 수익률</th>
            <th>CAGR</th>
            <th>포트 MDD</th>
            <th>Sharpe</th>
            <th>Calmar</th>
            <th>BTC 최종</th>
            <th>BTC MDD</th>
            <th>ETH 최종</th>
            <th>ETH MDD</th>
          </tr>
        </thead>
        <tbody id="metricsBody"></tbody>
      </table>
    </div>
    <div class="note" id="noteBox"></div>
  </div>

  <div class="card">
    <h2>동일 기간 업비트 vs 빗썸 BTC·ETH 직접 비교 (시드 비중 동일)</h2>
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>전략 모델</th>
            <th>업비트 합계 최종</th>
            <th>업비트 수익률</th>
            <th>업비트 MDD</th>
            <th>업비트 Calmar</th>
            <th>빗썸 합계 최종</th>
            <th>빗썸 수익률</th>
            <th>빗썸 MDD</th>
            <th>빗썸 Calmar</th>
          </tr>
        </thead>
        <tbody id="cmpBody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>
const DATA = __DATA_JSON__;
const COLORS = {
  hyb_c: "#38bdf8",
  hyb_b: "#fbbf24",
  hyb_a: "#4ade80",
  ens_50_50: "#f472b6",
  s2_crs50: "#a78bfa",
  s1_slope6: "#fb923c",
  bh: "#94a3b8"
};
let state = { win: "w_89y", seed: "p100", ex: "upbit", scale: "log" };
let eqChart = null, ddChart = null, yrChart = null;

function fmtMan(v) {
  const n = Number(v);
  if (n >= 10000) {
    const eok = Math.floor(n / 10000);
    const rem = Math.round(n % 10000);
    return eok + "억 " + rem.toLocaleString("ko-KR") + "만";
  }
  return n.toLocaleString("ko-KR", { maximumFractionDigits: 1 }) + "만";
}
function fmtPct(v) {
  const n = Number(v);
  return (n >= 0 ? "+" : "") + n.toFixed(1) + "%";
}

function render() {
  const w = DATA.windows[state.win];
  const block = w[state.ex + "_" + state.seed];
  const rows = block.results;
  const dates = block.dates;
  const exName = state.ex === "upbit" ? "업비트 (0.05%+2bps)" : state.ex === "upbit_5bps" ? "업비트 보수적 (0.05%+5bps)" : "빗썸 (0.04%+2bps)";
  document.getElementById("statusBadge").textContent = w.title + " · " + exName + " · " + (state.seed === "p100" ? "시드 100%" : "시드 50%");
  document.getElementById("eqTitle").textContent = exName + " BTC + ETH 2대장 합산 시드 곡선 — " + w.title;

  const stratKeys = ["s1_slope6", "s2_crs50", "hyb_a", "hyb_b", "hyb_c", "ens_50_50"];
  let bestKey = "hyb_c", bestCalKey = "hyb_c";
  for (const k of stratKeys) {
    if (rows[k].return_pct > rows[bestKey].return_pct) bestKey = k;
    if (rows[k].calmar > rows[bestCalKey].calmar) bestCalKey = k;
  }
  const hybC = rows["hyb_c"];
  const hybA = rows["hyb_a"];
  const best = rows[bestKey];
  const bh = rows["bh"];

  document.getElementById("kpiGrid").innerHTML = `
    <div class="kpi">
      <div class="kpi-label">최고 수익 전략 (${DATA.labels[bestKey]})</div>
      <div class="kpi-val pos">${fmtMan(best.final_man)}</div>
      <div class="kpi-sub">${fmtPct(best.return_pct)} · CAGR ${fmtPct(best.cagr_pct)} · MDD ${best.mdd_pct.toFixed(1)}%</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">하이브리드 C (2대장 핵심형)</div>
      <div class="kpi-val" style="color:#38bdf8">${fmtMan(hybC.final_man)}</div>
      <div class="kpi-sub">BTC ${fmtMan(hybC.coins["KRW-BTC"].final_man)} · ETH ${fmtMan(hybC.coins["KRW-ETH"].final_man)} · Calmar ${hybC.calmar.toFixed(2)}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">하이브리드 A (최저 낙폭 방어형)</div>
      <div class="kpi-val" style="color:#4ade80">${fmtMan(hybA.final_man)}</div>
      <div class="kpi-sub">${fmtPct(hybA.return_pct)} · MDD ${hybA.mdd_pct.toFixed(1)}% · Sharpe ${hybA.sharpe.toFixed(2)}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">단순 홀딩 (Buy &amp; Hold)</div>
      <div class="kpi-val">${fmtMan(bh.final_man)}</div>
      <div class="kpi-sub">${fmtPct(bh.return_pct)} · MDD <span class="neg">${bh.mdd_pct.toFixed(1)}%</span> · Calmar ${bh.calmar.toFixed(2)}</div>
    </div>
  `;

  if (eqChart) eqChart.destroy();
  eqChart = new Chart(document.getElementById("eqChart"), {
    type: "line",
    data: {
      labels: dates,
      datasets: ["hyb_c", "hyb_b", "hyb_a", "s2_crs50", "s1_slope6", "ens_50_50", "bh"].map(k => ({
        label: DATA.labels[k],
        data: rows[k].curve_man,
        borderColor: COLORS[k],
        borderWidth: (k === "hyb_c" || k === "bh") ? 2.5 : 1.7,
        borderDash: k === "bh" ? [5, 4] : [],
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
        y: { type: state.scale, ticks: { color: "#94a3b8", callback: v => fmtMan(v) }, grid: { color: "rgba(148,163,184,0.10)" } }
      }
    }
  });

  if (ddChart) ddChart.destroy();
  ddChart = new Chart(document.getElementById("ddChart"), {
    type: "line",
    data: {
      labels: dates,
      datasets: ["hyb_c", "hyb_a", "s2_crs50", "bh"].map(k => ({
        label: DATA.labels[k],
        data: rows[k].dd_pct,
        borderColor: COLORS[k],
        borderWidth: k === "bh" ? 2 : 1.8,
        borderDash: k === "bh" ? [4, 4] : [],
        pointRadius: 0,
        fill: k === "hyb_c",
        backgroundColor: "rgba(56, 189, 248, 0.10)"
      }))
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { labels: { color: "#cbd5e1", font: { size: 11 } } } },
      scales: {
        x: { ticks: { color: "#94a3b8", maxTicksLimit: 8 }, grid: { color: "rgba(148,163,184,0.08)" } },
        y: { max: 0, ticks: { color: "#94a3b8", callback: v => v + "%" }, grid: { color: "rgba(148,163,184,0.10)" } }
      }
    }
  });

  if (yrChart) yrChart.destroy();
  const years = Object.keys(rows.bh.yearly).sort();
  yrChart = new Chart(document.getElementById("yrChart"), {
    type: "bar",
    data: {
      labels: years,
      datasets: ["hyb_c", "hyb_a", "s2_crs50", "bh"].map(k => ({
        label: DATA.labels[k],
        data: years.map(y => rows[k].yearly[y] ?? 0),
        backgroundColor: COLORS[k],
        borderRadius: 3
      }))
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { labels: { color: "#cbd5e1", font: { size: 11 } } } },
      scales: {
        x: { ticks: { color: "#94a3b8" }, grid: { display: false } },
        y: { ticks: { color: "#94a3b8", callback: v => v + "%" }, grid: { color: "rgba(148,163,184,0.10)" } }
      }
    }
  });

  const order = ["bh", "s1_slope6", "s2_crs50", "hyb_a", "hyb_b", "hyb_c", "ens_50_50"];
  document.getElementById("metricsBody").innerHTML = order.map(k => {
    const r = rows[k], b = r.coins["KRW-BTC"], e = r.coins["KRW-ETH"];
    const isBest = k === bestKey;
    return `
      <tr class="${isBest ? "hl" : ""}">
        <td>${DATA.labels[k]}${isBest ? '<span class="badge b-best">1위</span>' : ""}</td>
        <td>${fmtMan(r.final_man)}</td>
        <td class="${r.return_pct >= 0 ? "pos" : "neg"}">${fmtPct(r.return_pct)}</td>
        <td class="${r.cagr_pct >= 0 ? "pos" : "neg"}">${fmtPct(r.cagr_pct)}</td>
        <td class="neg">${r.mdd_pct.toFixed(1)}%</td>
        <td>${r.sharpe.toFixed(2)}</td>
        <td>${r.calmar.toFixed(2)}</td>
        <td>${fmtMan(b.final_man)}</td>
        <td class="neg">${b.mdd_pct.toFixed(1)}%</td>
        <td>${fmtMan(e.final_man)}</td>
        <td class="neg">${e.mdd_pct.toFixed(1)}%</td>
      </tr>
    `;
  }).join("");

  document.getElementById("noteBox").textContent =
    "업비트는 2017-09-25 출범으로 2018-01-01 이전 CRS 455봉 워밍업을 완료했습니다. 빗썸(0.04%) 대비 업비트(0.05%) 수수료 차이와 2018~2021년 국내 거래소별 김프/유동성 차이에 따른 실제 체결가 차이를 반영한 결과입니다.";

  // Upbit vs Bithumb direct comparison table
  const uRows = w["upbit_" + state.seed].results;
  const bRows = w["bithumb_" + state.seed].results;
  document.getElementById("cmpBody").innerHTML = order.map(k => {
    const u = uRows[k], b = bRows[k];
    return `
      <tr class="${k === "hyb_c" ? "hl" : ""}">
        <td>${DATA.labels[k]}</td>
        <td>${fmtMan(u.final_man)}</td>
        <td class="pos">${fmtPct(u.return_pct)}</td>
        <td class="neg">${u.mdd_pct.toFixed(1)}%</td>
        <td>${u.calmar.toFixed(2)}</td>
        <td>${fmtMan(b.final_man)}</td>
        <td class="pos">${fmtPct(b.return_pct)}</td>
        <td class="neg">${b.mdd_pct.toFixed(1)}%</td>
        <td>${b.calmar.toFixed(2)}</td>
      </tr>
    `;
  }).join("");
}

function bindGroup(id, key, attr) {
  document.querySelectorAll("#" + id + " .pill").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#" + id + " .pill").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      state[key] = btn.dataset[attr];
      render();
    });
  });
}
bindGroup("winToggle", "win", "win");
bindGroup("seedToggle", "seed", "seed");
bindGroup("exToggle", "ex", "ex");
bindGroup("scaleToggle", "scale", "scale");
render();
</script>
</body>
</html>
"""


def main() -> None:
    data = json.loads(Path("reports/upbit_btc_eth_results.json").read_text(encoding="utf-8"))
    compact = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    html = HTML_TEMPLATE.replace("__DATA_JSON__", compact)

    out_local = Path("reports/upbit_btc_eth_hybrid_report.html")
    out_local.write_text(html, encoding="utf-8")
    print(f"Wrote {out_local} ({len(html):,} bytes)")

    if ARTIFACT_DIR.exists():
        out_art = ARTIFACT_DIR / "upbit_btc_eth_hybrid_report.html"
        out_art.write_text(html, encoding="utf-8")
        print(f"Wrote {out_art} ({len(html):,} bytes)")


if __name__ == "__main__":
    main()
