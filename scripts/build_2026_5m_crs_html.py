"""Build standalone interactive HTML dashboard for 2026 5-Minute CRS Scalping Machine Study
(Current defaults vs IS/OOS validated CRS 5m parameter recommendations across Upbit Spot & Binance Futures).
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
<title>2026년 5분봉 CRS 단타머신 백테스트 및 최적 파라미터 추천</title>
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
  .tabs { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }
  .tab {
    background: var(--panel); border: 1px solid var(--border); color: var(--muted);
    padding: 9px 16px; border-radius: 10px; cursor: pointer; font-size: 13px; font-weight: 600;
  }
  .tab.active { background: #0ea5e9; border-color: #38bdf8; color: #082f49; }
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
  tr.hl td { background: rgba(74, 222, 128, 0.10); font-weight: 600; }
  .badge { display: inline-block; padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 700; margin-left: 6px; }
  .b-best { background: rgba(74, 222, 128, 0.18); color: #4ade80; }
  .b-warn { background: rgba(251, 191, 36, 0.18); color: #fbbf24; }
  .note { background: #0f172a; border-left: 3px solid var(--accent); padding: 12px 14px; border-radius: 8px; font-size: 13px; color: #cbd5e1; margin-top: 12px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>2026년 5분봉 CRS 단타머신 검증 &amp; 최적 파라미터 추천</h1>
      <div class="sub">평가 기간: 2026-01-01 ~ 2026-11-25 (10.8개월) · BTC + ETH 2종목 · In-Sample(1~7월) / Out-of-Sample(8~11월) 이중 검증</div>
    </div>
    <div class="sub" id="statusBadge"></div>
  </header>

  <div class="tabs" id="marketTabs">
    <button class="tab active" data-mkt="upbit">1. 업비트 현물 5분봉 (롱전용 · 0.05%+2bps · 200만원)</button>
    <button class="tab" data-mkt="bf_taker">2. 바이낸스 선물 5분봉 (양방향 Taker 0.05%+2bps · $200)</button>
    <button class="tab" data-mkt="bf_maker">3. 바이낸스 선물 5분봉 (양방향 Maker 0.02%+1bps · $200)</button>
  </div>

  <div class="kpis" id="kpiGrid"></div>

  <div class="card">
    <h2 id="eqTitle">2026년 5분봉 누적 시드 곡선 (현재 기본 세팅 vs 추천 TOP 3 vs 단순 홀딩)</h2>
    <div class="chart-box"><canvas id="eqChart"></canvas></div>
  </div>

  <div class="grid-2">
    <div class="card">
      <h2>최대 낙폭 (Underwater MDD %)</h2>
      <div class="chart-box-sm"><canvas id="ddChart"></canvas></div>
    </div>
    <div class="card">
      <h2>2026년 월별 수익률 비교 (1월 ~ 11월 %)</h2>
      <div class="chart-box-sm"><canvas id="moChart"></canvas></div>
    </div>
  </div>

  <div class="card">
    <h2>Part 1. 현재 지표 세팅값 그대로 5분봉 적용 시 (CRS 365/90 + SMMA7/MA50)</h2>
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>전략 모델</th>
            <th>최종 자산</th>
            <th>2026 수익률</th>
            <th>상반기 IS (1~7월)</th>
            <th>하반기 OOS (8~11월)</th>
            <th>MDD</th>
            <th>Sharpe</th>
            <th>거래수</th>
            <th>승률</th>
            <th>PF</th>
            <th>누적 수수료</th>
          </tr>
        </thead>
        <tbody id="part1Body"></tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <h2>Part 2. 2026년 차트 흐름 기반 CRS 5분봉 단타머신 추천 TOP 10 (IS + OOS 검증)</h2>
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>순위 / 파라미터 조합</th>
            <th>최종 자산</th>
            <th>2026 수익률</th>
            <th>상반기 IS (1~7월)</th>
            <th>하반기 OOS (8~11월)</th>
            <th>MDD</th>
            <th>Sharpe</th>
            <th>Calmar</th>
            <th>거래수</th>
            <th>승률</th>
            <th>PF</th>
            <th>누적 수수료</th>
          </tr>
        </thead>
        <tbody id="part2Body"></tbody>
      </table>
    </div>
    <div class="note" id="noteBox"></div>
  </div>
</div>

<script>
const DATA = __DATA_JSON__;
let curMkt = "upbit";
let eqChart = null, ddChart = null, moChart = null;

function fmtVal(v, unit) {
  const s = Number(v).toLocaleString("ko-KR", { maximumFractionDigits: 1 });
  return unit === "$" ? "$" + s : s + "만원";
}
function fmtPct(v) {
  const n = Number(v);
  return (n >= 0 ? "+" : "") + n.toFixed(1) + "%";
}

function getView() {
  if (curMkt === "upbit") {
    return {
      unit: "만", dates: DATA.dates.upbit, p1: DATA.part1_upbit,
      top: DATA.top_upbit, curves: DATA.top_curves_upbit,
      badge: "업비트 현물 롱전용 1x · 0.05%+2bps · 초기 200만원",
      note: "업비트 현물 5분봉은 편도 0.05% + 슬리피지 2bps(왕복 0.14%) 비용이 매 매매마다 차감되며 숏(공매도)이 불가능합니다. 따라서 5분봉 단타에서는 거래 횟수를 줄이고 확실한 추세(높은 CRS 밴드 또는 1h MTF 거시 필터)만 선별하는 구조가 핵심입니다."
    };
  }
  if (curMkt === "bf_taker") {
    return {
      unit: "$", dates: DATA.dates.binance, p1: DATA.part1_binance_taker,
      top: DATA.top_binance_taker, curves: DATA.top_curves_binance_taker,
      badge: "바이낸스 선물 양방향 1x · Taker 0.05%+2bps · 초기 $200",
      note: "바이낸스 선물 양방향(롱+숏)은 2026년 약세장에서 숏 수익을 낼 수 있으나, 시장가(Taker 0.05%+2bps) 체결 시 5분봉 잦은 매매의 수수료 누적 부담이 매우 큽니다."
    };
  }
  return {
    unit: "$", dates: DATA.dates.binance, p1: DATA.part1_binance_maker,
    top: DATA.top_binance_maker, curves: DATA.top_curves_binance_maker,
    badge: "바이낸스 선물 양방향 1x · Maker 지정가 0.02%+1bps · 초기 $200",
    note: "지정가(Maker 0.02%+1bps) 체결이 가능할 때 5분봉 단타머신의 기대값이 극적으로 개선됩니다. 실전 5분봉 봇을 만든다면 지정가(Post-Only) 주문 설계가 사실상 필수입니다."
  };
}

function render() {
  const v = getView();
  document.getElementById("statusBadge").textContent = v.badge;
  document.getElementById("noteBox").textContent = v.note;

  const hybC = v.p1.hyb_c;
  const s2 = v.p1.s2_crs50;
  const bh = v.p1.bh;
  const best1 = v.top[0];

  document.getElementById("kpiGrid").innerHTML = `
    <div class="kpi">
      <div class="kpi-label">현재 하이브리드 C 그대로 (5분봉)</div>
      <div class="kpi-val ${hybC.return_pct >= 0 ? 'pos' : 'neg'}">${fmtVal(hybC.final, v.unit)}</div>
      <div class="kpi-sub">${fmtPct(hybC.return_pct)} · MDD ${hybC.mdd_pct.toFixed(1)}% · ${hybC.trades}회 (수수료 ${fmtVal(hybC.fees, v.unit)})</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">현재 S2 (CRS±50) 그대로 (5분봉)</div>
      <div class="kpi-val ${s2.return_pct >= 0 ? 'pos' : 'neg'}">${fmtVal(s2.final, v.unit)}</div>
      <div class="kpi-sub">${fmtPct(s2.return_pct)} · MDD ${s2.mdd_pct.toFixed(1)}% · ${s2.trades}회 (수수료 ${fmtVal(s2.fees, v.unit)})</div>
    </div>
    <div class="kpi" style="border-color:#4ade80">
      <div class="kpi-label">추천 1위 단타 세팅 (IS+OOS 검증)</div>
      <div class="kpi-val pos">${fmtVal(best1.final, v.unit)}</div>
      <div class="kpi-sub">${fmtPct(best1.return_pct)} (IS ${fmtPct(best1.is_ret_pct)} / OOS ${fmtPct(best1.oos_ret_pct)}) · MDD ${best1.mdd_pct.toFixed(1)}%</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">2026년 단순 홀딩 (Buy &amp; Hold)</div>
      <div class="kpi-val neg">${fmtVal(bh.final, v.unit)}</div>
      <div class="kpi-sub">${fmtPct(bh.return_pct)} · MDD ${bh.mdd_pct.toFixed(1)}%</div>
    </div>
  `;

  const top3 = v.top.slice(0, 3);
  const topCols = ["#4ade80", "#38bdf8", "#fbbf24"];

  if (eqChart) eqChart.destroy();
  eqChart = new Chart(document.getElementById("eqChart"), {
    type: "line",
    data: {
      labels: v.dates,
      datasets: [
        ...top3.map((t, i) => ({
          label: "추천 #" + (i + 1) + ": " + t.label,
          data: v.curves[t.id].curve,
          borderColor: topCols[i],
          borderWidth: i === 0 ? 2.6 : 1.9,
          pointRadius: 0
        })),
        { label: "현재 하이브리드 C (5m)", data: hybC.curve, borderColor: "#f472b6", borderWidth: 1.8, borderDash: [3, 3], pointRadius: 0 },
        { label: "현재 S2 CRS±50 (5m)", data: s2.curve, borderColor: "#a78bfa", borderWidth: 1.6, borderDash: [3, 3], pointRadius: 0 },
        { label: "단순 홀딩 (B&H)", data: bh.curve, borderColor: "#94a3b8", borderWidth: 1.6, borderDash: [5, 4], pointRadius: 0 }
      ]
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { labels: { color: "#cbd5e1", font: { size: 11 } } } },
      scales: {
        x: { ticks: { color: "#94a3b8", maxTicksLimit: 11 }, grid: { color: "rgba(148,163,184,0.08)" } },
        y: { ticks: { color: "#94a3b8", callback: val => fmtVal(val, v.unit) }, grid: { color: "rgba(148,163,184,0.10)" } }
      }
    }
  });

  if (ddChart) ddChart.destroy();
  ddChart = new Chart(document.getElementById("ddChart"), {
    type: "line",
    data: {
      labels: v.dates,
      datasets: [
        { label: "추천 #1", data: v.curves[top3[0].id].dd, borderColor: "#4ade80", borderWidth: 2.2, pointRadius: 0, fill: true, backgroundColor: "rgba(74,222,128,0.10)" },
        { label: "현재 Hyb C", data: hybC.dd, borderColor: "#f472b6", borderWidth: 1.7, pointRadius: 0 },
        { label: "B&H", data: bh.dd, borderColor: "#94a3b8", borderWidth: 1.5, borderDash: [4, 4], pointRadius: 0 }
      ]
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

  if (moChart) moChart.destroy();
  const months = Object.keys(bh.monthly).sort();
  moChart = new Chart(document.getElementById("moChart"), {
    type: "bar",
    data: {
      labels: months,
      datasets: [
        { label: "추천 #1", data: months.map(m => v.curves[top3[0].id].monthly[m] ?? 0), backgroundColor: "#4ade80", borderRadius: 3 },
        { label: "현재 Hyb C", data: months.map(m => hybC.monthly[m] ?? 0), backgroundColor: "#f472b6", borderRadius: 3 },
        { label: "B&H", data: months.map(m => bh.monthly[m] ?? 0), backgroundColor: "rgba(148,163,184,0.5)", borderRadius: 3 }
      ]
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

  document.getElementById("part1Body").innerHTML = ["bh", "s2_crs50", "hyb_a", "hyb_b", "hyb_c"].map(k => {
    const r = v.p1[k];
    return `
      <tr>
        <td>${DATA.default_labels[k]}</td>
        <td>${fmtVal(r.final, v.unit)}</td>
        <td class="${r.return_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(r.return_pct)}</td>
        <td class="${r.is_ret_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(r.is_ret_pct)}</td>
        <td class="${r.oos_ret_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(r.oos_ret_pct)}</td>
        <td class="neg">${r.mdd_pct.toFixed(1)}%</td>
        <td>${r.sharpe.toFixed(2)}</td>
        <td>${r.trades}회</td>
        <td>${k === 'bh' ? '-' : r.win_rate_pct.toFixed(1) + '%'}</td>
        <td>${k === 'bh' ? '-' : r.pf.toFixed(2)}</td>
        <td>${fmtVal(r.fees, v.unit)}</td>
      </tr>
    `;
  }).join("");

  document.getElementById("part2Body").innerHTML = v.top.slice(0, 10).map((r, idx) => {
    const bothOk = r.is_ret_pct > 0 && r.oos_ret_pct > 0;
    const badge = idx === 0 ? '<span class="badge b-best">추천 1위</span>' : (bothOk ? '<span class="badge b-best">IS+OOS 흑자</span>' : '<span class="badge b-warn">편중 주의</span>');
    return `
      <tr class="${idx < 3 ? 'hl' : ''}">
        <td>${idx + 1}. ${r.label}${badge}</td>
        <td>${fmtVal(r.final, v.unit)}</td>
        <td class="${r.return_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(r.return_pct)}</td>
        <td class="${r.is_ret_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(r.is_ret_pct)}</td>
        <td class="${r.oos_ret_pct >= 0 ? 'pos' : 'neg'}">${fmtPct(r.oos_ret_pct)}</td>
        <td class="neg">${r.mdd_pct.toFixed(1)}%</td>
        <td>${r.sharpe.toFixed(2)}</td>
        <td>${r.calmar.toFixed(2)}</td>
        <td>${r.trades}회</td>
        <td>${r.win_rate_pct.toFixed(1)}%</td>
        <td>${r.pf.toFixed(2)}</td>
        <td>${fmtVal(r.fees, v.unit)}</td>
      </tr>
    `;
  }).join("");
}

document.querySelectorAll("#marketTabs .tab").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#marketTabs .tab").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    curMkt = btn.dataset.mkt;
    render();
  });
});
render();
</script>
</body>
</html>
"""


def main() -> None:
    data = json.loads(Path("reports/crs_2026_5m_scalper.json").read_text(encoding="utf-8"))
    compact = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    html = HTML_TEMPLATE.replace("__DATA_JSON__", compact)

    out_local = Path("reports/crs_2026_5m_scalper_report.html")
    out_local.write_text(html, encoding="utf-8")
    print(f"Wrote {out_local} ({len(html):,} bytes)")

    if ARTIFACT_DIR.exists():
        out_art = ARTIFACT_DIR / "crs_2026_5m_scalper_report.html"
        out_art.write_text(html, encoding="utf-8")
        print(f"Wrote {out_art} ({len(html):,} bytes)")


if __name__ == "__main__":
    main()
