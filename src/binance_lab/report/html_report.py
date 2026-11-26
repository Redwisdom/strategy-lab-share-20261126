"""Self-contained interactive HTML backtest report generator (no external chart CDNs)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pandas as pd

from binance_lab.engine.models import BacktestResult


def _safe_num(val: float, digits: int = 4) -> float | None:
    if val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
        return None
    return round(float(val), digits)


def _downsample_indices(n: int, max_points: int = 1200) -> list[int]:
    """Uniformly sample indices while preserving first and last points for smooth canvas rendering."""
    if n <= max_points:
        return list(range(n))
    step = (n - 1) / (max_points - 1)
    indices = [round(i * step) for i in range(max_points)]
    indices[0] = 0
    indices[-1] = n - 1
    return sorted(set(indices))


def _compute_monthly_returns(eq_df: pd.DataFrame) -> list[dict[str, Any]]:
    if eq_df.empty:
        return []
    df = eq_df[["open_time", "equity"]].copy()
    df["ym"] = df["open_time"].dt.strftime("%Y-%m")
    grouped = df.groupby("ym", sort=True)["equity"]
    first_eq = grouped.first()
    last_eq = grouped.last()

    rows: list[dict[str, Any]] = []
    prev_end: float | None = None
    for ym in first_eq.index:
        start_val = prev_end if prev_end is not None else float(first_eq.loc[ym])
        end_val = float(last_eq.loc[ym])
        ret_pct = ((end_val / start_val) - 1.0) * 100.0 if start_val > 0 else 0.0
        rows.append({"month": ym, "return_pct": round(ret_pct, 2), "end_equity": round(end_val, 2)})
        prev_end = end_val
    return rows


def _serialize_result(res: BacktestResult, max_chart_points: int = 1200) -> dict[str, Any]:
    eq = res.equity_curve
    m = res.metrics
    cfg = res.config
    idx = _downsample_indices(len(eq), max_points=max_chart_points)
    sub = eq.iloc[idx]

    first_close = float(eq["close"].iloc[0]) if not eq.empty else 1.0
    bh_curve = [
        round(cfg.initial_capital * (float(c) / first_close), 2) if first_close > 0 else cfg.initial_capital
        for c in sub["close"]
    ]

    trades_payload = [
        {
            "id": i + 1,
            "side": t.side,
            "entry_time": t.entry_time.strftime("%Y-%m-%d %H:%M"),
            "exit_time": t.exit_time.strftime("%Y-%m-%d %H:%M"),
            "entry_ts": int(t.entry_time.timestamp() * 1000),
            "exit_ts": int(t.exit_time.timestamp() * 1000),
            "entry_price": round(t.entry_price, 4),
            "exit_price": round(t.exit_price, 4),
            "qty": round(t.qty, 6),
            "leverage": t.leverage,
            "initial_margin": round(t.initial_margin, 2),
            "gross_pnl": round(t.gross_pnl, 2),
            "fees": round(t.fees, 2),
            "funding_pnl": round(t.funding_pnl, 2),
            "net_pnl": round(t.net_pnl, 2),
            "rom_pct": round(t.return_on_margin_pct, 2),
            "exit_reason": t.exit_reason,
            "liq_price": round(t.liquidation_price, 4),
            "bars_held": t.bars_held,
        }
        for i, t in enumerate(res.trades)
    ]

    return {
        "strategy_name": res.strategy_name,
        "strategy_params": res.strategy_params,
        "funding_coverage_note": res.funding_coverage_note,
        "config": {
            "symbol": cfg.symbol,
            "interval": cfg.interval,
            "initial_capital": cfg.initial_capital,
            "leverage": cfg.leverage,
            "position_size_pct": round(cfg.position_size_pct * 100, 1),
            "fee_type": "Maker" if cfg.use_maker else "Taker",
            "fee_pct": round(cfg.fee_rate * 100, 4),
            "slippage_bps": cfg.slippage_bps,
            "mmr_pct": round(cfg.maintenance_margin_rate * 100, 3),
            "enable_funding": cfg.enable_funding,
            "stop_loss_pct": round(cfg.stop_loss_pct * 100, 2) if cfg.stop_loss_pct else None,
            "take_profit_pct": round(cfg.take_profit_pct * 100, 2) if cfg.take_profit_pct else None,
        },
        "period": {
            "start": res.data_start.strftime("%Y-%m-%d %H:%M UTC") if res.data_start is not None else "",
            "end": res.data_end.strftime("%Y-%m-%d %H:%M UTC") if res.data_end is not None else "",
            "bars": len(eq),
        },
        "metrics": {
            "initial_capital": round(m.initial_capital, 2),
            "final_equity": round(m.final_equity, 2),
            "net_profit": round(m.net_profit, 2),
            "total_return_pct": round(m.total_return_pct, 2),
            "buy_and_hold_return_pct": round(m.buy_and_hold_return_pct, 2),
            "cagr_pct": round(m.cagr_pct, 2),
            "max_drawdown_pct": round(m.max_drawdown_pct, 2),
            "sharpe_ratio": _safe_num(m.sharpe_ratio, 2),
            "sortino_ratio": _safe_num(m.sortino_ratio, 2),
            "calmar_ratio": _safe_num(m.calmar_ratio, 2),
            "total_trades": m.total_trades,
            "long_trades": m.long_trades,
            "short_trades": m.short_trades,
            "win_rate_pct": round(m.win_rate_pct, 2),
            "profit_factor": _safe_num(m.profit_factor, 2),
            "avg_trade_pnl": round(m.avg_trade_pnl, 2),
            "avg_win": round(m.avg_win, 2),
            "avg_loss": round(m.avg_loss, 2),
            "best_trade_pnl": round(m.best_trade_pnl, 2),
            "worst_trade_pnl": round(m.worst_trade_pnl, 2),
            "avg_bars_held": round(m.avg_bars_held, 1),
            "total_fees": round(m.total_fees, 2),
            "total_funding_pnl": round(m.total_funding_pnl, 2),
            "gross_trading_pnl": round(m.gross_trading_pnl, 2),
            "liquidation_count": m.liquidation_count,
            "exposure_pct": round(m.exposure_pct, 1),
        },
        "series": {
            "timestamps": [int(t.timestamp() * 1000) for t in sub["open_time"]],
            "labels": [t.strftime("%Y-%m-%d %H:%M") for t in sub["open_time"]],
            "close": [round(float(x), 4) for x in sub["close"]],
            "equity": [round(float(x), 2) for x in sub["equity"]],
            "buy_hold_equity": bh_curve,
            "drawdown_pct": [round(float(x), 2) for x in sub["drawdown_pct"]],
            "position_side": sub["position_side"].tolist(),
        },
        "monthly_returns": _compute_monthly_returns(eq),
        "trades": trades_payload,
    }


STANDALONE_FALLBACK_STYLE = """
  <style>
    :root {
      --background: #0f172a;
      --content: #111827;
      --card: #1e293b;
      --border: #334155;
      --card-border: #334155;
      --foreground: #f1f5f9;
      --muted-foreground: #94a3b8;
      --primary: #3b82f6;
      --primary-foreground: #ffffff;
      --success: #22c55e;
      --warning: #f59e0b;
      --error: #ef4444;
      --chart-1: #3b82f6;
      --chart-2: #22c55e;
      --chart-3: #f59e0b;
      --chart-4: #a855f7;
    }
    @media (prefers-color-scheme: light) {
      :root {
        --background: #f8fafc;
        --content: #ffffff;
        --card: #ffffff;
        --border: #e2e8f0;
        --card-border: #e2e8f0;
        --foreground: #0f172a;
        --muted-foreground: #64748b;
        --primary: #2563eb;
        --primary-foreground: #ffffff;
        --success: #16a34a;
        --warning: #d97706;
        --error: #dc2626;
        --chart-1: #2563eb;
        --chart-2: #16a34a;
        --chart-3: #d97706;
        --chart-4: #9333ea;
      }
    }
  </style>
"""


def render_html_report(
    results: list[BacktestResult] | BacktestResult,
    title: str | None = None,
    standalone_fallback_css: bool = True,
) -> str:
    """Render a self-contained interactive HTML backtest dashboard string."""
    result_list = [results] if isinstance(results, BacktestResult) else list(results)
    if not result_list:
        raise ValueError("At least one BacktestResult is required")

    serialized = [_serialize_result(r) for r in result_list]
    first = serialized[0]
    page_title = title or f"Binance Futures Backtest — {first['config']['symbol']} ({first['config']['interval']})"
    payload_json = json.dumps(serialized, ensure_ascii=False).replace("</", "<\\/")
    fallback_css = STANDALONE_FALLBACK_STYLE if standalone_fallback_css else ""

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{page_title}</title>
  <script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>
  {fallback_css}
  <style>
    body {{
      background: var(--background);
      color: var(--foreground);
    }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
    }}
    .tab-btn {{
      transition: all 0.15s ease;
    }}
    .tab-btn.active {{
      background: var(--primary);
      color: var(--primary-foreground);
      border-color: var(--primary);
    }}
    canvas {{
      display: block;
      width: 100%;
    }}
    .tbl-wrap {{
      max-height: 440px;
      overflow-y: auto;
    }}
  </style>
</head>
<body class="antialiased m-0 p-4 md:p-6">
  <div class="max-w-7xl mx-auto space-y-5">
    <!-- Header -->
    <div class="card p-5 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
      <div>
        <div class="flex flex-wrap items-center gap-2">
          <span class="px-2.5 py-0.5 text-xs font-semibold rounded-full border border-[var(--border)] bg-[var(--background)] text-[var(--primary)]">
            BINANCE USD-M FUTURES
          </span>
          <span id="metaSymbol" class="text-xs font-mono text-[var(--muted-foreground)]"></span>
          <span id="metaPeriod" class="text-xs font-mono text-[var(--muted-foreground)]"></span>
        </div>
        <h1 class="text-xl md:text-2xl font-bold mt-2 tracking-tight">{page_title}</h1>
        <p id="metaConfigLine" class="text-xs text-[var(--muted-foreground)] mt-1"></p>
        <p id="metaFundingNote" class="text-xs text-[var(--warning)] mt-1"></p>
      </div>
      <div id="strategyTabs" class="flex flex-wrap gap-2"></div>
    </div>

    <!-- Comparison Banner Table (shown when multiple strategies exist) -->
    <div id="comparisonSection" class="card p-5 hidden">
      <div class="flex items-center justify-between mb-3">
        <h2 class="text-base font-semibold">전략별 성과 비교 (Strategy Comparison)</h2>
        <span class="text-xs text-[var(--muted-foreground)]">행을 클릭하면 해당 전략 상세로 이동합니다</span>
      </div>
      <div class="overflow-x-auto">
        <table class="w-full text-xs text-left border-collapse">
          <thead>
            <tr class="border-b border-[var(--border)] text-[var(--muted-foreground)]">
              <th class="py-2 pr-3">전략</th>
              <th class="py-2 px-3 text-right">최종 자산</th>
              <th class="py-2 px-3 text-right">총 수익률</th>
              <th class="py-2 px-3 text-right">MDD</th>
              <th class="py-2 px-3 text-right">Sharpe</th>
              <th class="py-2 px-3 text-right">거래수</th>
              <th class="py-2 px-3 text-right">승률</th>
              <th class="py-2 px-3 text-right">손익비(PF)</th>
              <th class="py-2 px-3 text-right">수수료</th>
              <th class="py-2 px-3 text-right">펀딩비</th>
              <th class="py-2 pl-3 text-right">청산</th>
            </tr>
          </thead>
          <tbody id="comparisonBody"></tbody>
        </table>
      </div>
    </div>

    <!-- KPI Grid -->
    <div id="kpiGrid" class="grid grid-cols-2 md:grid-cols-4 gap-3"></div>

    <!-- Equity Curve & Drawdown -->
    <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
      <div class="card p-4 lg:col-span-2">
        <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
          <div>
            <h2 class="text-sm font-semibold">수익 곡선 (Equity Curve vs Buy &amp; Hold)</h2>
            <p id="equityTooltip" class="text-xs font-mono text-[var(--muted-foreground)] h-4">차트 위에 마우스를 올려 상세 수치를 확인하세요</p>
          </div>
          <div id="equityLegend" class="flex flex-wrap gap-3 text-xs"></div>
        </div>
        <canvas id="equityCanvas" height="270"></canvas>
      </div>
      <div class="card p-4 flex flex-col justify-between">
        <div>
          <h2 class="text-sm font-semibold mb-1">손익 구성 분해 (PnL Breakdown)</h2>
          <p class="text-xs text-[var(--muted-foreground)] mb-3">매매 총손익, 수수료, 펀딩비가 최종 순수익에 미친 영향</p>
          <canvas id="breakdownCanvas" height="210"></canvas>
        </div>
        <div id="breakdownStats" class="mt-3 pt-3 border-t border-[var(--border)] grid grid-cols-2 gap-2 text-xs"></div>
      </div>
    </div>

    <!-- Drawdown & Monthly Returns -->
    <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
      <div class="card p-4">
        <div class="flex items-center justify-between mb-2">
          <h2 class="text-sm font-semibold">낙폭 (Drawdown %)</h2>
          <span id="ddTooltip" class="text-xs font-mono text-[var(--muted-foreground)]"></span>
        </div>
        <canvas id="ddCanvas" height="190"></canvas>
      </div>
      <div class="card p-4">
        <div class="flex items-center justify-between mb-2">
          <h2 class="text-sm font-semibold">월별 수익률 (Monthly Returns %)</h2>
          <span class="text-xs text-[var(--muted-foreground)]">월말 자산 기준</span>
        </div>
        <canvas id="monthlyCanvas" height="190"></canvas>
      </div>
    </div>

    <!-- Price + Trade Markers -->
    <div class="card p-4">
      <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
        <div>
          <h2 class="text-sm font-semibold">가격 차트 및 진입/청산 타점 (Price &amp; Trade Markers)</h2>
          <p id="priceTooltip" class="text-xs font-mono text-[var(--muted-foreground)] h-4">▲ 롱 진입 · ▼ 숏 진입 · ● 청산 · ✕ 강제청산</p>
        </div>
        <div class="flex items-center gap-1.5 text-xs" id="rangeButtons">
          <button data-range="all" class="px-2.5 py-1 rounded border border-[var(--border)] tab-btn active">전체</button>
          <button data-range="first" class="px-2.5 py-1 rounded border border-[var(--border)] tab-btn">전반 50%</button>
          <button data-range="second" class="px-2.5 py-1 rounded border border-[var(--border)] tab-btn">후반 50%</button>
          <button data-range="last25" class="px-2.5 py-1 rounded border border-[var(--border)] tab-btn">최근 25%</button>
        </div>
      </div>
      <canvas id="priceCanvas" height="260"></canvas>
    </div>

    <!-- Trade History Table -->
    <div class="card p-4">
      <div class="flex flex-wrap items-center justify-between gap-3 mb-3">
        <div>
          <h2 class="text-sm font-semibold">거래 내역 (Trade History)</h2>
          <p id="tradeCountInfo" class="text-xs text-[var(--muted-foreground)]"></p>
        </div>
        <div class="flex flex-wrap items-center gap-2 text-xs">
          <select id="filterSide" class="px-2.5 py-1.5 rounded border border-[var(--border)] bg-[var(--background)] text-[var(--foreground)]">
            <option value="ALL">전체 방향</option>
            <option value="LONG">LONG만</option>
            <option value="SHORT">SHORT만</option>
          </select>
          <select id="filterReason" class="px-2.5 py-1.5 rounded border border-[var(--border)] bg-[var(--background)] text-[var(--foreground)]">
            <option value="ALL">전체 청산 사유</option>
            <option value="SIGNAL">SIGNAL</option>
            <option value="REVERSAL">REVERSAL</option>
            <option value="STOP_LOSS">STOP_LOSS</option>
            <option value="TAKE_PROFIT">TAKE_PROFIT</option>
            <option value="LIQUIDATION">LIQUIDATION</option>
            <option value="END_OF_DATA">END_OF_DATA</option>
          </select>
          <select id="sortTrades" class="px-2.5 py-1.5 rounded border border-[var(--border)] bg-[var(--background)] text-[var(--foreground)]">
            <option value="id_desc">최신순</option>
            <option value="id_asc">오래된순</option>
            <option value="pnl_desc">수익 큰순</option>
            <option value="pnl_asc">손실 큰순</option>
          </select>
        </div>
      </div>
      <div class="tbl-wrap overflow-x-auto">
        <table class="w-full text-xs text-left border-collapse">
          <thead class="sticky top-0 bg-[var(--card)]">
            <tr class="border-b border-[var(--border)] text-[var(--muted-foreground)]">
              <th class="py-2 pr-2">#</th>
              <th class="py-2 px-2">방향</th>
              <th class="py-2 px-2">진입 시각</th>
              <th class="py-2 px-2">청산 시각</th>
              <th class="py-2 px-2 text-right">진입가</th>
              <th class="py-2 px-2 text-right">청산가</th>
              <th class="py-2 px-2 text-right">청산예상가</th>
              <th class="py-2 px-2 text-right">매매손익</th>
              <th class="py-2 px-2 text-right">수수료</th>
              <th class="py-2 px-2 text-right">펀딩비</th>
              <th class="py-2 px-2 text-right">순손익</th>
              <th class="py-2 px-2 text-right">증거금 수익률</th>
              <th class="py-2 pl-2">사유</th>
            </tr>
          </thead>
          <tbody id="tradeBody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <script>
    const RESULTS = {payload_json};
    let activeIdx = 0;
    let priceRangeMode = "all";

    function cssVar(name, fallback) {{
      const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      return v || fallback;
    }}

    function palette() {{
      return {{
        fg: cssVar("--foreground", "#f1f5f9"),
        muted: cssVar("--muted-foreground", "#94a3b8"),
        border: cssVar("--border", "#334155"),
        card: cssVar("--card", "#1e293b"),
        primary: cssVar("--primary", "#3b82f6"),
        success: cssVar("--success", "#22c55e"),
        warning: cssVar("--warning", "#f59e0b"),
        error: cssVar("--error", "#ef4444"),
        series: [
          cssVar("--chart-1", "#3b82f6"),
          cssVar("--chart-2", "#22c55e"),
          cssVar("--chart-3", "#f59e0b"),
          cssVar("--chart-4", "#a855f7"),
        ],
      }};
    }}

    const fmtUSD = (v) => {{
      const sign = v > 0 ? "+" : v < 0 ? "-" : "";
      return sign + "$" + Math.abs(v).toLocaleString("en-US", {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }});
    }};
    const fmtMoney = (v) => "$" + Number(v).toLocaleString("en-US", {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }});
    const fmtPct = (v) => (v > 0 ? "+" : "") + Number(v).toFixed(2) + "%";
    const fmtPrice = (v) => Number(v).toLocaleString("en-US", {{ maximumFractionDigits: 2 }});

    function setupCanvas(canvas) {{
      const dpr = window.devicePixelRatio || 1;
      const rect = canvas.getBoundingClientRect();
      const w = Math.max(300, Math.floor(rect.width));
      const h = parseInt(canvas.getAttribute("height"), 10) || 240;
      canvas.width = w * dpr;
      canvas.height = h * dpr;
      const ctx = canvas.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      return {{ ctx, w, h }};
    }}

    function renderHeaderAndTabs() {{
      const r = RESULTS[activeIdx];
      document.getElementById("metaSymbol").textContent = `${{r.config.symbol}} · ${{r.config.interval}}`;
      document.getElementById("metaPeriod").textContent = `${{r.period.start}} ~ ${{r.period.end}} (${{r.period.bars.toLocaleString()}}봉)`;
      const sltp = [
        r.config.stop_loss_pct ? `SL ${{r.config.stop_loss_pct}}%` : null,
        r.config.take_profit_pct ? `TP ${{r.config.take_profit_pct}}%` : null,
      ].filter(Boolean).join(" / ");
      document.getElementById("metaConfigLine").textContent =
        `초기자본 ${{fmtMoney(r.config.initial_capital)}} · 레버리지 ${{r.config.leverage}}x (격리) · 투입비중 ${{r.config.position_size_pct}}% · ` +
        `수수료 ${{r.config.fee_type}} ${{r.config.fee_pct}}% · 슬리피지 ${{r.config.slippage_bps}} bps · MMR ${{r.config.mmr_pct}}%` +
        (sltp ? ` · ${{sltp}}` : "");
      document.getElementById("metaFundingNote").textContent = r.funding_coverage_note || "";

      const tabs = document.getElementById("strategyTabs");
      tabs.innerHTML = "";
      RESULTS.forEach((item, i) => {{
        const btn = document.createElement("button");
        btn.className = "px-3 py-1.5 rounded-lg border border-[var(--border)] text-xs font-medium tab-btn" + (i === activeIdx ? " active" : "");
        btn.textContent = item.strategy_name;
        btn.onclick = () => {{ activeIdx = i; renderAll(); }};
        tabs.appendChild(btn);
      }});

      const compSec = document.getElementById("comparisonSection");
      if (RESULTS.length > 1) {{
        compSec.classList.remove("hidden");
        const tbody = document.getElementById("comparisonBody");
        tbody.innerHTML = RESULTS.map((item, i) => {{
          const m = item.metrics;
          const retColor = m.total_return_pct >= 0 ? "text-[var(--success)]" : "text-[var(--error)]";
          const rowBg = i === activeIdx ? "bg-[var(--background)] font-semibold" : "hover:bg-[var(--background)]";
          return `<tr data-idx="${{i}}" class="border-b border-[var(--border)] cursor-pointer ${{rowBg}}">
            <td class="py-2 pr-3 font-mono">${{item.strategy_name}}</td>
            <td class="py-2 px-3 text-right font-mono">${{fmtMoney(m.final_equity)}}</td>
            <td class="py-2 px-3 text-right font-mono ${{retColor}}">${{fmtPct(m.total_return_pct)}}</td>
            <td class="py-2 px-3 text-right font-mono text-[var(--error)]">-${{m.max_drawdown_pct.toFixed(2)}}%</td>
            <td class="py-2 px-3 text-right font-mono">${{m.sharpe_ratio ?? "-"}}</td>
            <td class="py-2 px-3 text-right font-mono">${{m.total_trades}}</td>
            <td class="py-2 px-3 text-right font-mono">${{m.win_rate_pct.toFixed(1)}}%</td>
            <td class="py-2 px-3 text-right font-mono">${{m.profit_factor ?? "∞"}}</td>
            <td class="py-2 px-3 text-right font-mono text-[var(--warning)]">-${{m.total_fees.toFixed(2)}}</td>
            <td class="py-2 px-3 text-right font-mono ${{m.total_funding_pnl >= 0 ? "text-[var(--success)]" : "text-[var(--error)]"}}">${{fmtUSD(m.total_funding_pnl)}}</td>
            <td class="py-2 pl-3 text-right font-mono ${{m.liquidation_count > 0 ? "text-[var(--error)] font-bold" : ""}}">${{m.liquidation_count}}</td>
          </tr>`;
        }}).join("");
        tbody.querySelectorAll("tr").forEach((tr) => {{
          tr.onclick = () => {{ activeIdx = Number(tr.dataset.idx); renderAll(); }};
        }});
      }} else {{
        compSec.classList.add("hidden");
      }}
    }}

    function renderKPIs() {{
      const r = RESULTS[activeIdx];
      const m = r.metrics;
      const retCls = m.total_return_pct >= 0 ? "text-[var(--success)]" : "text-[var(--error)]";
      const bhDiff = m.total_return_pct - m.buy_and_hold_return_pct;
      const cards = [
        {{
          label: "최종 자산 / 순수익",
          value: fmtMoney(m.final_equity),
          sub: `${{fmtUSD(m.net_profit)}} (${{fmtPct(m.total_return_pct)}})`,
          subCls: retCls,
        }},
        {{
          label: "Buy & Hold 대비 초과수익",
          value: fmtPct(bhDiff),
          sub: `B&H 1x: ${{fmtPct(m.buy_and_hold_return_pct)}} · CAGR ${{fmtPct(m.cagr_pct)}}`,
          subCls: "text-[var(--muted-foreground)]",
        }},
        {{
          label: "최대 낙폭 (MDD)",
          value: `-${{m.max_drawdown_pct.toFixed(2)}}%`,
          valueCls: "text-[var(--error)]",
          sub: `Sharpe ${{m.sharpe_ratio ?? "-"}} · Sortino ${{m.sortino_ratio ?? "-"}}`,
          subCls: "text-[var(--muted-foreground)]",
        }},
        {{
          label: "승률 / 손익비 (PF)",
          value: `${{m.win_rate_pct.toFixed(1)}}% / ${{m.profit_factor ?? "∞"}}`,
          sub: `총 ${{m.total_trades}}회 (롱 ${{m.long_trades}} · 숏 ${{m.short_trades}})`,
          subCls: "text-[var(--muted-foreground)]",
        }},
        {{
          label: "평균 거래 손익",
          value: fmtUSD(m.avg_trade_pnl),
          valueCls: m.avg_trade_pnl >= 0 ? "text-[var(--success)]" : "text-[var(--error)]",
          sub: `평균익 ${{fmtUSD(m.avg_win)}} · 평균손 ${{fmtUSD(m.avg_loss)}}`,
          subCls: "text-[var(--muted-foreground)]",
        }},
        {{
          label: "총 거래 수수료",
          value: `-${{fmtMoney(m.total_fees)}}`,
          valueCls: "text-[var(--warning)]",
          sub: `매매 총손익(비용전): ${{fmtUSD(m.gross_trading_pnl)}}`,
          subCls: "text-[var(--muted-foreground)]",
        }},
        {{
          label: "누적 펀딩비 손익",
          value: fmtUSD(m.total_funding_pnl),
          valueCls: m.total_funding_pnl >= 0 ? "text-[var(--success)]" : "text-[var(--error)]",
          sub: `포지션 보유 비중 ${{m.exposure_pct}}% · 평균 ${{m.avg_bars_held}}봉`,
          subCls: "text-[var(--muted-foreground)]",
        }},
        {{
          label: "강제청산 횟수",
          value: `${{m.liquidation_count}}회`,
          valueCls: m.liquidation_count > 0 ? "text-[var(--error)]" : "text-[var(--success)]",
          sub: `최고 ${{fmtUSD(m.best_trade_pnl)}} · 최저 ${{fmtUSD(m.worst_trade_pnl)}}`,
          subCls: "text-[var(--muted-foreground)]",
        }},
      ];

      document.getElementById("kpiGrid").innerHTML = cards.map((c) => `
        <div class="card p-3.5">
          <div class="text-xs text-[var(--muted-foreground)]">${{c.label}}</div>
          <div class="text-lg font-bold font-mono mt-1 ${{c.valueCls || ""}}">${{c.value}}</div>
          <div class="text-xs font-mono mt-1 ${{c.subCls || ""}}">${{c.sub}}</div>
        </div>
      `).join("");
    }}

    function drawEquityChart(hoverIdx = null) {{
      const canvas = document.getElementById("equityCanvas");
      const {{ ctx, w, h }} = setupCanvas(canvas);
      const p = palette();
      const pad = {{ l: 64, r: 16, t: 14, b: 28 }};
      const pw = w - pad.l - pad.r;
      const ph = h - pad.t - pad.b;

      const active = RESULTS[activeIdx];
      const seriesList = [];
      if (RESULTS.length > 1) {{
        RESULTS.forEach((item, i) => {{
          seriesList.push({{
            name: item.strategy_name,
            data: item.series.equity,
            color: p.series[i % p.series.length],
            width: i === activeIdx ? 2.5 : 1.4,
            dash: [],
          }});
        }});
      }} else {{
        seriesList.push({{
          name: active.strategy_name,
          data: active.series.equity,
          color: p.primary,
          width: 2.3,
          dash: [],
        }});
      }}
      seriesList.push({{
        name: "Buy & Hold (1x)",
        data: active.series.buy_hold_equity,
        color: p.muted,
        width: 1.4,
        dash: [5, 4],
      }});

      document.getElementById("equityLegend").innerHTML = seriesList.map((s) =>
        `<span class="inline-flex items-center gap-1.5"><span style="display:inline-block;width:10px;height:3px;background:${{s.color}}"></span>${{s.name}}</span>`
      ).join("");

      let minY = Infinity, maxY = -Infinity;
      seriesList.forEach((s) => s.data.forEach((v) => {{ if (v < minY) minY = v; if (v > maxY) maxY = v; }}));
      if (minY === maxY) {{ minY *= 0.95; maxY *= 1.05; }}
      const margin = (maxY - minY) * 0.08;
      minY = Math.max(0, minY - margin);
      maxY = maxY + margin;

      const n = active.series.labels.length;
      const xOf = (i) => pad.l + (n > 1 ? (i / (n - 1)) * pw : 0);
      const yOf = (v) => pad.t + ph - ((v - minY) / (maxY - minY)) * ph;

      // Grid
      ctx.strokeStyle = p.border;
      ctx.lineWidth = 1;
      ctx.fillStyle = p.muted;
      ctx.font = "11px monospace";
      for (let g = 0; g <= 4; g++) {{
        const val = minY + (maxY - minY) * (g / 4);
        const y = yOf(val);
        ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(w - pad.r, y); ctx.stroke();
        ctx.fillText("$" + Math.round(val).toLocaleString(), 6, y + 4);
      }}

      // Initial capital baseline
      const initY = yOf(active.config.initial_capital);
      if (initY >= pad.t && initY <= pad.t + ph) {{
        ctx.save();
        ctx.setLineDash([2, 3]);
        ctx.strokeStyle = p.muted;
        ctx.beginPath(); ctx.moveTo(pad.l, initY); ctx.lineTo(w - pad.r, initY); ctx.stroke();
        ctx.restore();
      }}

      // Lines
      seriesList.forEach((s) => {{
        ctx.save();
        ctx.strokeStyle = s.color;
        ctx.lineWidth = s.width;
        ctx.setLineDash(s.dash);
        ctx.beginPath();
        s.data.forEach((v, i) => {{
          const x = xOf(i), y = yOf(v);
          if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        }});
        ctx.stroke();
        ctx.restore();
      }});

      // X labels
      const xTicks = 5;
      for (let t = 0; t <= xTicks; t++) {{
        const idx = Math.min(n - 1, Math.round((t / xTicks) * (n - 1)));
        const lbl = active.series.labels[idx].slice(0, 10);
        const x = xOf(idx);
        ctx.fillStyle = p.muted;
        ctx.fillText(lbl, Math.min(w - 72, Math.max(pad.l, x - 30)), h - 8);
      }}

      if (hoverIdx !== null && hoverIdx >= 0 && hoverIdx < n) {{
        const hx = xOf(hoverIdx);
        ctx.save();
        ctx.strokeStyle = p.muted;
        ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(hx, pad.t); ctx.lineTo(hx, pad.t + ph); ctx.stroke();
        ctx.restore();

        const eqVal = active.series.equity[hoverIdx];
        const bhVal = active.series.buy_hold_equity[hoverIdx];
        const side = active.series.position_side[hoverIdx];
        document.getElementById("equityTooltip").textContent =
          `${{active.series.labels[hoverIdx]}} | ${{active.strategy_name}}: ${{fmtMoney(eqVal)}} | B&H: ${{fmtMoney(bhVal)}} | 포지션: ${{side}}`;
      }}
    }}

    function drawBreakdownChart() {{
      const canvas = document.getElementById("breakdownCanvas");
      const {{ ctx, w, h }} = setupCanvas(canvas);
      const p = palette();
      const m = RESULTS[activeIdx].metrics;

      const items = [
        {{ label: "매매 총손익", val: m.gross_trading_pnl, color: m.gross_trading_pnl >= 0 ? p.success : p.error }},
        {{ label: "수수료", val: -m.total_fees, color: p.warning }},
        {{ label: "펀딩비", val: m.total_funding_pnl, color: m.total_funding_pnl >= 0 ? p.primary : p.error }},
        {{ label: "최종 순수익", val: m.net_profit, color: m.net_profit >= 0 ? p.success : p.error }},
      ];

      const maxAbs = Math.max(1, ...items.map((x) => Math.abs(x.val)));
      const pad = {{ l: 74, r: 18, t: 14, b: 14 }};
      const pw = w - pad.l - pad.r;
      const zeroX = pad.l + pw / 2;
      const rowH = (h - pad.t - pad.b) / items.length;

      ctx.strokeStyle = p.border;
      ctx.beginPath(); ctx.moveTo(zeroX, pad.t); ctx.lineTo(zeroX, h - pad.b); ctx.stroke();

      items.forEach((it, idx) => {{
        const y = pad.t + idx * rowH + rowH * 0.2;
        const bh = rowH * 0.56;
        const bw = (Math.abs(it.val) / maxAbs) * (pw * 0.45);
        const bx = it.val >= 0 ? zeroX : zeroX - bw;

        ctx.fillStyle = p.muted;
        ctx.font = "11px sans-serif";
        ctx.fillText(it.label, 4, y + bh * 0.72);

        ctx.fillStyle = it.color;
        ctx.fillRect(bx, y, Math.max(2, bw), bh);

        ctx.fillStyle = p.fg;
        ctx.font = "11px monospace";
        const txt = fmtUSD(it.val);
        const tx = it.val >= 0 ? Math.min(w - 68, bx + bw + 5) : Math.max(pad.l, bx - 66);
        ctx.fillText(txt, tx, y + bh * 0.72);
      }});

      document.getElementById("breakdownStats").innerHTML = `
        <div><span class="text-[var(--muted-foreground)]">파라미터:</span> <span class="font-mono">${{JSON.stringify(RESULTS[activeIdx].strategy_params)}}</span></div>
        <div class="text-right"><span class="text-[var(--muted-foreground)]">칼마 비율:</span> <span class="font-mono">${{m.calmar_ratio ?? "-"}}</span></div>
      `;
    }}

    function drawDrawdownChart(hoverIdx = null) {{
      const canvas = document.getElementById("ddCanvas");
      const {{ ctx, w, h }} = setupCanvas(canvas);
      const p = palette();
      const s = RESULTS[activeIdx].series;
      const dd = s.drawdown_pct;
      const pad = {{ l: 50, r: 12, t: 10, b: 24 }};
      const pw = w - pad.l - pad.r;
      const ph = h - pad.t - pad.b;

      const minDD = Math.min(-1, ...dd);
      const n = dd.length;
      const xOf = (i) => pad.l + (n > 1 ? (i / (n - 1)) * pw : 0);
      const yOf = (v) => pad.t + ((0 - v) / (0 - minDD)) * ph;

      ctx.strokeStyle = p.border;
      ctx.fillStyle = p.muted;
      ctx.font = "11px monospace";
      for (let g = 0; g <= 3; g++) {{
        const val = minDD * (g / 3);
        const y = yOf(val);
        ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(w - pad.r, y); ctx.stroke();
        ctx.fillText(val.toFixed(1) + "%", 4, y + 4);
      }}

      ctx.beginPath();
      ctx.moveTo(xOf(0), yOf(0));
      dd.forEach((v, i) => ctx.lineTo(xOf(i), yOf(v)));
      ctx.lineTo(xOf(n - 1), yOf(0));
      ctx.closePath();
      ctx.fillStyle = p.error + "33";
      ctx.fill();

      ctx.beginPath();
      dd.forEach((v, i) => {{ const x = xOf(i), y = yOf(v); if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y); }});
      ctx.strokeStyle = p.error;
      ctx.lineWidth = 1.6;
      ctx.stroke();

      if (hoverIdx !== null && hoverIdx >= 0 && hoverIdx < n) {{
        document.getElementById("ddTooltip").textContent = `${{s.labels[hoverIdx]}} : ${{dd[hoverIdx].toFixed(2)}}%`;
      }}
    }}

    function drawMonthlyChart() {{
      const canvas = document.getElementById("monthlyCanvas");
      const {{ ctx, w, h }} = setupCanvas(canvas);
      const p = palette();
      const rows = RESULTS[activeIdx].monthly_returns;
      const pad = {{ l: 44, r: 12, t: 16, b: 28 }};
      const pw = w - pad.l - pad.r;
      const ph = h - pad.t - pad.b;

      if (!rows.length) return;
      const maxAbs = Math.max(5, ...rows.map((r) => Math.abs(r.return_pct)));
      const zeroY = pad.t + ph / 2;

      ctx.strokeStyle = p.border;
      ctx.beginPath(); ctx.moveTo(pad.l, zeroY); ctx.lineTo(w - pad.r, zeroY); ctx.stroke();
      ctx.fillStyle = p.muted;
      ctx.font = "10px monospace";
      ctx.fillText("+" + maxAbs.toFixed(0) + "%", 4, pad.t + 8);
      ctx.fillText("0%", 18, zeroY + 3);
      ctx.fillText("-" + maxAbs.toFixed(0) + "%", 4, h - pad.b);

      const slot = pw / rows.length;
      const bw = Math.min(38, Math.max(8, slot * 0.62));
      rows.forEach((r, i) => {{
        const cx = pad.l + i * slot + slot / 2;
        const bh = (Math.abs(r.return_pct) / maxAbs) * (ph / 2 - 4);
        const y = r.return_pct >= 0 ? zeroY - bh : zeroY;
        ctx.fillStyle = r.return_pct >= 0 ? p.success : p.error;
        ctx.fillRect(cx - bw / 2, y, bw, Math.max(2, bh));

        ctx.fillStyle = p.fg;
        ctx.font = "10px monospace";
        ctx.textAlign = "center";
        const valY = r.return_pct >= 0 ? Math.max(pad.t + 9, y - 3) : Math.min(h - pad.b - 2, y + bh + 10);
        if (rows.length <= 14) ctx.fillText(r.return_pct.toFixed(1) + "%", cx, valY);
        ctx.fillStyle = p.muted;
        ctx.fillText(r.month.slice(2), cx, h - 8);
      }});
      ctx.textAlign = "left";
    }}

    function getPriceWindow() {{
      const s = RESULTS[activeIdx].series;
      const n = s.labels.length;
      if (priceRangeMode === "first") return [0, Math.max(1, Math.floor(n / 2))];
      if (priceRangeMode === "second") return [Math.floor(n / 2), n - 1];
      if (priceRangeMode === "last25") return [Math.floor(n * 0.75), n - 1];
      return [0, n - 1];
    }}

    function drawPriceChart(hoverRelIdx = null) {{
      const canvas = document.getElementById("priceCanvas");
      const {{ ctx, w, h }} = setupCanvas(canvas);
      const p = palette();
      const r = RESULTS[activeIdx];
      const s = r.series;
      const [startI, endI] = getPriceWindow();
      const sliceClose = s.close.slice(startI, endI + 1);
      const sliceTs = s.timestamps.slice(startI, endI + 1);
      const sliceLbl = s.labels.slice(startI, endI + 1);
      const n = sliceClose.length;
      if (n < 2) return;

      const pad = {{ l: 64, r: 16, t: 16, b: 28 }};
      const pw = w - pad.l - pad.r;
      const ph = h - pad.t - pad.b;

      let minP = Math.min(...sliceClose), maxP = Math.max(...sliceClose);
      const padP = (maxP - minP) * 0.08 || 1;
      minP -= padP; maxP += padP;

      const tMin = sliceTs[0], tMax = sliceTs[n - 1];
      const xOfIdx = (i) => pad.l + (i / (n - 1)) * pw;
      const xOfTs = (ts) => pad.l + ((ts - tMin) / Math.max(1, tMax - tMin)) * pw;
      const yOf = (v) => pad.t + ph - ((v - minP) / (maxP - minP)) * ph;

      // Grid
      ctx.strokeStyle = p.border;
      ctx.fillStyle = p.muted;
      ctx.font = "11px monospace";
      for (let g = 0; g <= 4; g++) {{
        const val = minP + (maxP - minP) * (g / 4);
        const y = yOf(val);
        ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(w - pad.r, y); ctx.stroke();
        ctx.fillText(fmtPrice(val), 6, y + 4);
      }}

      // Price line
      ctx.strokeStyle = p.fg;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      sliceClose.forEach((v, i) => {{ const x = xOfIdx(i), y = yOf(v); if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y); }});
      ctx.stroke();

      // Trade markers
      r.trades.forEach((t) => {{
        if (t.entry_ts >= tMin && t.entry_ts <= tMax) {{
          const x = xOfTs(t.entry_ts), y = yOf(t.entry_price);
          ctx.fillStyle = t.side === "LONG" ? p.success : p.error;
          ctx.beginPath();
          if (t.side === "LONG") {{
            ctx.moveTo(x, y - 5); ctx.lineTo(x - 4.5, y + 4); ctx.lineTo(x + 4.5, y + 4);
          }} else {{
            ctx.moveTo(x, y + 5); ctx.lineTo(x - 4.5, y - 4); ctx.lineTo(x + 4.5, y - 4);
          }}
          ctx.closePath();
          ctx.fill();
        }}
        if (t.exit_ts >= tMin && t.exit_ts <= tMax) {{
          const x = xOfTs(t.exit_ts), y = yOf(t.exit_price);
          if (t.exit_reason === "LIQUIDATION") {{
            ctx.strokeStyle = p.warning;
            ctx.lineWidth = 2.2;
            ctx.beginPath();
            ctx.moveTo(x - 5, y - 5); ctx.lineTo(x + 5, y + 5);
            ctx.moveTo(x + 5, y - 5); ctx.lineTo(x - 5, y + 5);
            ctx.stroke();
          }} else {{
            ctx.fillStyle = p.primary;
            ctx.beginPath(); ctx.arc(x, y, 2.8, 0, Math.PI * 2); ctx.fill();
          }}
        }}
      }});

      for (let t = 0; t <= 5; t++) {{
        const i = Math.min(n - 1, Math.round((t / 5) * (n - 1)));
        ctx.fillStyle = p.muted;
        ctx.fillText(sliceLbl[i].slice(0, 10), Math.min(w - 72, Math.max(pad.l, xOfIdx(i) - 30)), h - 8);
      }}

      if (hoverRelIdx !== null && hoverRelIdx >= 0 && hoverRelIdx < n) {{
        const hx = xOfIdx(hoverRelIdx);
        ctx.save();
        ctx.strokeStyle = p.muted;
        ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(hx, pad.t); ctx.lineTo(hx, pad.t + ph); ctx.stroke();
        ctx.restore();
        document.getElementById("priceTooltip").textContent =
          `${{sliceLbl[hoverRelIdx]}} | 종가: ${{fmtPrice(sliceClose[hoverRelIdx])}} | 포지션: ${{s.position_side[startI + hoverRelIdx]}}`;
      }}
    }}

    function renderTradeTable() {{
      const r = RESULTS[activeIdx];
      const sideF = document.getElementById("filterSide").value;
      const reasonF = document.getElementById("filterReason").value;
      const sortBy = document.getElementById("sortTrades").value;

      let list = r.trades.filter((t) =>
        (sideF === "ALL" || t.side === sideF) &&
        (reasonF === "ALL" || t.exit_reason === reasonF)
      );

      list = [...list].sort((a, b) => {{
        if (sortBy === "id_asc") return a.id - b.id;
        if (sortBy === "pnl_desc") return b.net_pnl - a.net_pnl;
        if (sortBy === "pnl_asc") return a.net_pnl - b.net_pnl;
        return b.id - a.id;
      }});

      document.getElementById("tradeCountInfo").textContent = `표시 ${{list.length}}건 / 전체 ${{r.trades.length}}건`;
      const tbody = document.getElementById("tradeBody");
      if (!list.length) {{
        tbody.innerHTML = `<tr><td colspan="13" class="py-6 text-center text-[var(--muted-foreground)]">조건에 맞는 거래 내역이 없습니다.</td></tr>`;
        return;
      }}

      tbody.innerHTML = list.map((t) => {{
        const sideBadge = t.side === "LONG"
          ? `<span class="px-1.5 py-0.5 rounded text-[11px] font-semibold bg-[var(--success)]/15 text-[var(--success)]">LONG</span>`
          : `<span class="px-1.5 py-0.5 rounded text-[11px] font-semibold bg-[var(--error)]/15 text-[var(--error)]">SHORT</span>`;
        const pnlCls = t.net_pnl >= 0 ? "text-[var(--success)]" : "text-[var(--error)]";
        const reasonCls = t.exit_reason === "LIQUIDATION" ? "text-[var(--error)] font-bold" : "text-[var(--muted-foreground)]";
        return `<tr class="border-b border-[var(--border)]/60 hover:bg-[var(--background)]/60 font-mono">
          <td class="py-1.5 pr-2 text-[var(--muted-foreground)]">${{t.id}}</td>
          <td class="py-1.5 px-2">${{sideBadge}}</td>
          <td class="py-1.5 px-2">${{t.entry_time}}</td>
          <td class="py-1.5 px-2">${{t.exit_time}}</td>
          <td class="py-1.5 px-2 text-right">${{fmtPrice(t.entry_price)}}</td>
          <td class="py-1.5 px-2 text-right">${{fmtPrice(t.exit_price)}}</td>
          <td class="py-1.5 px-2 text-right text-[var(--muted-foreground)]">${{fmtPrice(t.liq_price)}}</td>
          <td class="py-1.5 px-2 text-right">${{fmtUSD(t.gross_pnl)}}</td>
          <td class="py-1.5 px-2 text-right text-[var(--warning)]">-${{t.fees.toFixed(2)}}</td>
          <td class="py-1.5 px-2 text-right ${{t.funding_pnl >= 0 ? "text-[var(--success)]" : "text-[var(--error)]"}}">${{fmtUSD(t.funding_pnl)}}</td>
          <td class="py-1.5 px-2 text-right font-semibold ${{pnlCls}}">${{fmtUSD(t.net_pnl)}}</td>
          <td class="py-1.5 px-2 text-right ${{pnlCls}}">${{fmtPct(t.rom_pct)}}</td>
          <td class="py-1.5 pl-2 ${{reasonCls}}">${{t.exit_reason}}</td>
        </tr>`;
      }}).join("");
    }}

    function bindHover(canvasId, padLeft, padRight, getLength, onHover) {{
      const canvas = document.getElementById(canvasId);
      canvas.addEventListener("mousemove", (e) => {{
        const rect = canvas.getBoundingClientRect();
        const x = e.clientX - rect.left;
        const pw = rect.width - padLeft - padRight;
        const frac = Math.min(1, Math.max(0, (x - padLeft) / Math.max(1, pw)));
        const n = getLength();
        onHover(Math.round(frac * (n - 1)));
      }});
      canvas.addEventListener("mouseleave", () => onHover(null));
    }}

    function renderAll() {{
      renderHeaderAndTabs();
      renderKPIs();
      drawEquityChart();
      drawBreakdownChart();
      drawDrawdownChart();
      drawMonthlyChart();
      drawPriceChart();
      renderTradeTable();
    }}

    document.getElementById("filterSide").onchange = renderTradeTable;
    document.getElementById("filterReason").onchange = renderTradeTable;
    document.getElementById("sortTrades").onchange = renderTradeTable;
    document.querySelectorAll("#rangeButtons button").forEach((btn) => {{
      btn.onclick = () => {{
        priceRangeMode = btn.dataset.range;
        document.querySelectorAll("#rangeButtons button").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        drawPriceChart();
      }};
    }});

    bindHover("equityCanvas", 64, 16, () => RESULTS[activeIdx].series.labels.length, drawEquityChart);
    bindHover("ddCanvas", 50, 12, () => RESULTS[activeIdx].series.labels.length, drawDrawdownChart);
    bindHover("priceCanvas", 64, 16, () => {{
      const [a, b] = getPriceWindow();
      return b - a + 1;
    }}, drawPriceChart);

    window.addEventListener("resize", renderAll);
    window.addEventListener("themechange", renderAll);
    renderAll();
  </script>
</body>
</html>
"""


def generate_html_report(
    results: list[BacktestResult] | BacktestResult,
    output_path: str | Path,
    title: str | None = None,
    standalone_fallback_css: bool = True,
) -> Path:
    """Write interactive HTML report to disk and return its path."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    html = render_html_report(
        results,
        title=title,
        standalone_fallback_css=standalone_fallback_css,
    )
    path.write_text(html, encoding="utf-8")
    return path
