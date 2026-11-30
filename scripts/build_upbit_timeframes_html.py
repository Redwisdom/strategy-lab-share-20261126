"""Build standalone interactive HTML dashboard comparing Upbit BTC+ETH Hybrid strategies
across 4 timeframes: 1h vs 4h (baseline) vs 8h vs 1D (plus 4h-equivalent scaled check).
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
<title>업비트 BTC · ETH 타임프레임 비교 (1시간 vs 4시간 vs 8시간 vs 일봉)</title>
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
    border-radius: 9px; padding: 3px; flex-wrap: wrap;
  }
  .pill {
    border: none; background: transparent; color: var(--muted); padding: 7px 13px;
    border-radius: 7px; cursor: pointer; font-size: 12px; font-weight: 600;
  }
  .pill.active { background: #0ea5e9; color: #082f49; }
  .kpis {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(225px, 1fr));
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
  .b-base { background: rgba(56, 189, 248, 0.18); color: #38bdf8; }
  .note { background: #0f172a; border-left: 3px solid var(--accent); padding: 12px 14px; border-radius: 8px; font-size: 13px; color: #cbd5e1; margin-top: 12px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>업비트 현물 BTC · ETH 타임프레임 민감도 비교 (`1h` vs `4h` vs `8h` vs `1D`)</h1>
      <div class="sub">초기 자본 200만원 (KRW-BTC 100만원 + KRW-ETH 100만원) · 롱전용 1x · 업비트 수수료 0.05% + 슬리피지 2bps</div>
    </div>
    <div class="sub" id="statusBadge"></div>
  </header>

  <div class="controls">
    <div class="pill-group" id="stratToggle">
      <button class="pill active" data-strat="hyb_c">하이브리드 C ★</button>
      <button class="pill" data-strat="hyb_a">하이브리드 A</button>
      <button class="pill" data-strat="hyb_b">하이브리드 B</button>
      <button class="pill" data-strat="s2_crs50">S2 단독 (CRS ±50)</button>
      <button class="pill" data-strat="s1_slope6">S1 단독 (SMMA/MA)</button>
    </div>
    <div class="pill-group" id="winToggle">
      <button class="pill active" data-win="w_59y">최근 5.9년 공통 풀워밍업 (2021~2026)</button>
      <button class="pill" data-win="w_89y">전체 8.9년 (2018~2026)</button>
    </div>
    <div class="pill-group" id="seedToggle">
      <button class="pill active" data-seed="p100">시드 100%</button>
      <button class="pill" data-seed="p50">시드 50%</button>
    </div>
    <div class="pill-group" id="scaleToggle">
      <button class="pill active" data-scale="log">로그 스케일</button>
      <button class="pill" data-scale="linear">선형 스케일</button>
    </div>
  </div>

  <div class="kpis" id="kpiGrid"></div>

  <div class="card">
    <h2 id="eqTitle">타임프레임별 합산 시드 성장 곡선 (200만원 시작)</h2>
    <div class="chart-box"><canvas id="eqChart"></canvas></div>
  </div>

  <div class="grid-2">
    <div class="card">
      <h2>타임프레임별 최대 낙폭 (Underwater MDD %)</h2>
      <div class="chart-box-sm"><canvas id="ddChart"></canvas></div>
    </div>
    <div class="card">
      <h2>타임프레임별 연도별 수익률 비교 (%)</h2>
      <div class="chart-box-sm"><canvas id="yrChart"></canvas></div>
    </div>
  </div>

  <div class="card">
    <h2 id="tblTitle">타임프레임별 전체 성과 비교표</h2>
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>타임프레임 (파라미터)</th>
            <th>합계 최종</th>
            <th>합계 수익률</th>
            <th>CAGR</th>
            <th>포트 MDD</th>
            <th>Sharpe</th>
            <th>Calmar</th>
            <th>거래수</th>
            <th>승률</th>
            <th>PF</th>
            <th>수수료 합계</th>
            <th>BTC 최종</th>
            <th>ETH 최종</th>
          </tr>
        </thead>
        <tbody id="metricsBody"></tbody>
      </table>
    </div>
    <div class="note" id="noteBox"></div>
  </div>
</div>

<script>
const DATA = __DATA_JSON__;
const TF_ORDER = ["1h", "4h", "8h", "1d"];
const TF_COLORS = {
  "1h": "#f472b6",
  "4h": "#38bdf8",
  "8h": "#4ade80",
  "1d": "#fbbf24",
  "bh": "#94a3b8"
};
const TF_NAMES = {
  "1h": "1시간봉 (1h · CRS=15일)",
  "4h": "4시간봉 (4h · CRS=61일 · 기존 기준)",
  "8h": "8시간봉 (8h · CRS=122일)",
  "1d": "일봉 (1D · CRS=365일)"
};
let state = { strat: "hyb_c", win: "w_59y", seed: "p100", scale: "log" };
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
  const tfs = w.timeframes;
  const sName = DATA.labels[state.strat];
  document.getElementById("statusBadge").textContent = sName + " · " + w.title + " · " + (state.seed === "p100" ? "시드 100%" : "시드 50%");
  document.getElementById("eqTitle").textContent = sName + " — 타임프레임별 시드 성장 곡선 (" + w.title + ")";
  document.getElementById("tblTitle").textContent = sName + " — 1시간 · 4시간 · 8시간 · 일봉 전체 비교";

  let bestTf = "4h";
  for (const tf of TF_ORDER) {
    if (tfs[tf][state.seed].results[state.strat].return_pct > tfs[bestTf][state.seed].results[state.strat].return_pct) {
      bestTf = tf;
    }
  }

  document.getElementById("kpiGrid").innerHTML = TF_ORDER.map(tf => {
    const r = tfs[tf][state.seed].results[state.strat];
    const isBest = tf === bestTf;
    return `
      <div class="kpi" style="border-color:${isBest ? '#4ade80' : '#293548'}">
        <div class="kpi-label">${TF_NAMES[tf]}${isBest ? ' ★ 1위' : ''}</div>
        <div class="kpi-val" style="color:${TF_COLORS[tf]}">${fmtMan(r.final_man)}</div>
        <div class="kpi-sub">${fmtPct(r.return_pct)} · MDD <span class="neg">${r.mdd_pct.toFixed(1)}%</span> · Calmar ${r.calmar.toFixed(2)} · ${r.trades}회</div>
      </div>
    `;
  }).join("");

  const dates = tfs["4h"][state.seed].dates;
  const bh = tfs["4h"][state.seed].results["bh"];

  if (eqChart) eqChart.destroy();
  eqChart = new Chart(document.getElementById("eqChart"), {
    type: "line",
    data: {
      labels: dates,
      datasets: [
        ...TF_ORDER.map(tf => ({
          label: TF_NAMES[tf],
          data: tfs[tf][state.seed].results[state.strat].curve_man,
          borderColor: TF_COLORS[tf],
          borderWidth: (tf === "4h" || tf === bestTf) ? 2.6 : 1.9,
          pointRadius: 0,
          tension: 0.1
        })),
        {
          label: "단순 홀딩 (Buy & Hold)",
          data: bh.curve_man,
          borderColor: TF_COLORS.bh,
          borderWidth: 1.8,
          borderDash: [5, 4],
          pointRadius: 0
        }
      ]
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
      datasets: [
        ...TF_ORDER.map(tf => ({
          label: tf.toUpperCase(),
          data: tfs[tf][state.seed].results[state.strat].dd_pct,
          borderColor: TF_COLORS[tf],
          borderWidth: tf === "4h" ? 2.2 : 1.7,
          pointRadius: 0
        })),
        {
          label: "B&H",
          data: bh.dd_pct,
          borderColor: TF_COLORS.bh,
          borderWidth: 1.5,
          borderDash: [4, 4],
          pointRadius: 0
        }
      ]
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
  const years = Object.keys(bh.yearly).sort();
  yrChart = new Chart(document.getElementById("yrChart"), {
    type: "bar",
    data: {
      labels: years,
      datasets: [
        ...TF_ORDER.map(tf => ({
          label: tf.toUpperCase(),
          data: years.map(y => tfs[tf][state.seed].results[state.strat].yearly[y] ?? 0),
          backgroundColor: TF_COLORS[tf],
          borderRadius: 3
        })),
        {
          label: "B&H",
          data: years.map(y => bh.yearly[y] ?? 0),
          backgroundColor: "rgba(148,163,184,0.5)",
          borderRadius: 3
        }
      ]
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

  const rowsHtml = [];
  for (const tf of TF_ORDER) {
    const r = tfs[tf][state.seed].results[state.strat];
    const isBest = tf === bestTf;
    const badge = isBest ? '<span class="badge b-best">1위</span>' : (tf === "4h" ? '<span class="badge b-base">기존 기준</span>' : "");
    rowsHtml.push(`
      <tr class="${isBest ? 'hl' : ''}">
        <td>${TF_NAMES[tf]}${badge}</td>
        <td>${fmtMan(r.final_man)}</td>
        <td class="${r.return_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(r.return_pct)}</td>
        <td class="${r.cagr_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(r.cagr_pct)}</td>
        <td class="neg">${r.mdd_pct.toFixed(1)}%</td>
        <td>${r.sharpe.toFixed(2)}</td>
        <td>${r.calmar.toFixed(2)}</td>
        <td>${r.trades}회</td>
        <td>${r.win_rate_pct.toFixed(1)}%</td>
        <td>${r.pf.toFixed(2)}</td>
        <td>${fmtMan(r.fees_man)}</td>
        <td>${fmtMan(r.coins["KRW-BTC"].final_man)}</td>
        <td>${fmtMan(r.coins["KRW-ETH"].final_man)}</td>
      </tr>
    `);
  }
  if (state.strat === "hyb_c") {
    for (const [tf, desc] of [["1h", "1시간봉 — 4h 등가 환산 (CRS 1460/360 · SMMA28/MA200)"], ["8h", "8시간봉 — 4h 등가 환산 (CRS 182/45 · SMMA7/MA50)"], ["1d", "일봉 — 4h 등가 환산 (CRS 61/15 · SMMA7/MA50)"]]) {
      const r = tfs[tf][state.seed].results["hyb_c_scaled"];
      if (!r) continue;
      rowsHtml.push(`
        <tr style="opacity:0.88;">
          <td>[보너스] ${desc}</td>
          <td>${fmtMan(r.final_man)}</td>
          <td class="${r.return_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(r.return_pct)}</td>
          <td class="${r.cagr_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(r.cagr_pct)}</td>
          <td class="neg">${r.mdd_pct.toFixed(1)}%</td>
          <td>${r.sharpe.toFixed(2)}</td>
          <td>${r.calmar.toFixed(2)}</td>
          <td>${r.trades}회</td>
          <td>${r.win_rate_pct.toFixed(1)}%</td>
          <td>${r.pf.toFixed(2)}</td>
          <td>${fmtMan(r.fees_man)}</td>
          <td>${fmtMan(r.coins["KRW-BTC"].final_man)}</td>
          <td>${fmtMan(r.coins["KRW-ETH"].final_man)}</td>
        </tr>
      `);
    }
  }
  rowsHtml.push(`
    <tr style="opacity:0.75;">
      <td>[비교] 단순 홀딩 (Buy &amp; Hold)</td>
      <td>${fmtMan(bh.final_man)}</td>
      <td class="${bh.return_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(bh.return_pct)}</td>
      <td class="${bh.cagr_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(bh.cagr_pct)}</td>
      <td class="neg">${bh.mdd_pct.toFixed(1)}%</td>
      <td>${bh.sharpe.toFixed(2)}</td>
      <td>${bh.calmar.toFixed(2)}</td>
      <td>2회</td><td>-</td><td>-</td><td>0만</td>
      <td>${fmtMan(bh.coins["KRW-BTC"].final_man)}</td>
      <td>${fmtMan(bh.coins["KRW-ETH"].final_man)}</td>
    </tr>
  `);
  document.getElementById("metricsBody").innerHTML = rowsHtml.join("");

  document.getElementById("noteBox").textContent =
    state.win === "w_89y"
      ? "참고: 업비트는 2017-09-25 출범이므로, 일봉(1D) 고정 파라미터 CRS(365,90)는 455일 워밍업이 끝나는 2018-12-24부터 첫 매매를 시작합니다(2018년 현금 대기). 4개 타임프레임의 가장 공정한 1:1 비교는 [최근 5.9년 공통 풀워밍업(2021~2026)] 탭에서 확인하실 수 있습니다."
      : "최근 5.9년(2021-01-01 ~ 2026-11-25) 구간은 1시간봉·4시간봉·8시간봉·일봉 4개 타임프레임 모두 100% 워밍업이 완료된 완전 공정 비교 구간입니다.";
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
bindGroup("stratToggle", "strat", "strat");
bindGroup("winToggle", "win", "win");
bindGroup("seedToggle", "seed", "seed");
bindGroup("scaleToggle", "scale", "scale");
render();
</script>
</body>
</html>
"""


def main() -> None:
    data = json.loads(Path("reports/upbit_timeframes_results.json").read_text(encoding="utf-8"))
    compact = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    html = HTML_TEMPLATE.replace("__DATA_JSON__", compact)

    out_local = Path("reports/upbit_timeframes_btc_eth_report.html")
    out_local.write_text(html, encoding="utf-8")
    print(f"Wrote {out_local} ({len(html):,} bytes)")

    if ARTIFACT_DIR.exists():
        out_art = ARTIFACT_DIR / "upbit_timeframes_btc_eth_report.html"
        out_art.write_text(html, encoding="utf-8")
        print(f"Wrote {out_art} ({len(html):,} bytes)")


if __name__ == "__main__":
    main()
