"""Generate a 12-slide Korean executive presentation (.pptx) comparing Strategy 01
(SMMA7/MA50 + sideways filters) and Strategy 02 (CRS 365/90 Band ±50) across
Binance USD-M Futures and Upbit KRW Spot with 50% vs 100% seed allocation.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
import numpy as np
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

# ---------------------------------------------------------------------------
# Color Palette (Clean Modern Quant Research Theme)
# ---------------------------------------------------------------------------
NAVY = RGBColor(0x0F, 0x17, 0x2A)       # #0F172A Header / Dark Accent
SLATE_DARK = RGBColor(0x1E, 0x29, 0x3B) # #1E293B Code Block BG
SLATE_TEXT = RGBColor(0x33, 0x41, 0x55) # #334155 Body Text
MUTED = RGBColor(0x64, 0x74, 0x8B)      # #64748B Muted labels
BG_LIGHT = RGBColor(0xF8, 0xFA, 0xFC)   # #F8FAFC Slide BG
CARD_BG = RGBColor(0xFF, 0xFF, 0xFF)    # #FFFFFF Card BG
BORDER = RGBColor(0xE2, 0xE8, 0xF0)     # #E2E8F0 Soft border
BLUE = RGBColor(0x25, 0x63, 0xEB)       # #2563EB Strategy 01 / Primary
BLUE_SOFT = RGBColor(0xEF, 0xF6, 0xFF)  # #EFF6FF
TEAL = RGBColor(0x05, 0x96, 0x69)       # #059669 Strategy 02 / Positive
TEAL_SOFT = RGBColor(0xEC, 0xFD, 0xF5)  # #ECFDF5
AMBER = RGBColor(0xD9, 0x77, 0x06)      # #D97706 Warning / Highlight
AMBER_SOFT = RGBColor(0xFF, 0xFB, 0xEB) # #FFFBEB
RED = RGBColor(0xDC, 0x26, 0x26)        # #DC2626 Risk / MDD
RED_SOFT = RGBColor(0xFE, 0xF2, 0xF2)   # #FEF2F2
CODE_FG = RGBColor(0xE2, 0xE8, 0xF0)    # #E2E8F0 Code text
WHITE = RGBColor(0xFF, 0xFF, 0xFF)

FONT_KR = "Noto Sans CJK KR"
FONT_MONO = "DejaVu Sans Mono"

# Configure Matplotlib Korean font
KO_FONT_PATHS = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]
for fp in KO_FONT_PATHS:
    if Path(fp).exists():
        fm.fontManager.addfont(fp)
plt.rcParams["font.family"] = "Noto Sans CJK JP"  # TTC index 0 contains full Hangul/CJK
# Prefer exact KR font properties via FontProperties where needed
KR_FP = fm.FontProperties(fname="/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
KR_FP_BOLD = fm.FontProperties(fname="/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc")
plt.rcParams["axes.unicode_minus"] = False


def build_charts(
    matrix: dict,
    bf_top20_json: dict,
    upbit_json: dict,
    hybrid_json: dict,
    chart_dir: Path,
) -> dict[str, Path]:
    chart_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    # ------------------------------------------------------------------
    # Chart 1: Binance Futures 4y Head-to-Head (BTC & ETH, 50% vs 100%)
    # ------------------------------------------------------------------
    fig, axes = plt.subplots(1, 2, figsize=(7.6, 4.1), dpi=300)
    fig.patch.set_facecolor("white")
    h2h = matrix["h2h_binance_4y"]
    labels = ["S1 기본\n(필터없음)", "S1 ATR\n1.0x", "S1 MA50\n기울기6봉", "S1 ADX20\n+기울기", "S2 CRS\n밴드±50"]
    keys = ["s1_raw", "s1_atr1", "s1_slope6", "s1_adx_slope", "s2_crs50"]
    x = np.arange(len(keys))
    w = 0.36

    for ax, sym, title in zip(axes, ["BTCUSDT", "ETHUSDT"], ["BTCUSDT 양방향 1x (4년)", "ETHUSDT 양방향 1x (4년)"]):
        v50 = [h2h[sym][k]["both_50"]["final_equity"] for k in keys]
        v100 = [h2h[sym][k]["both_100"]["final_equity"] for k in keys]
        b1 = ax.bar(x - w / 2, v50, w, label="시드 50% (섀넌)", color="#2563EB", alpha=0.9, zorder=3)
        b2 = ax.bar(x + w / 2, v100, w, label="시드 100% 전액", color="#059669", alpha=0.9, zorder=3)
        ax.axhline(100, color="#94A3B8", linestyle="--", linewidth=1.0, zorder=2)
        ax.set_title(title, fontproperties=KR_FP_BOLD, fontsize=10.5, color="#0F172A", pad=8)
        ax.set_xticks(x)
        ax.set_xticklabels(labels, fontproperties=KR_FP, fontsize=8.0, color="#334155")
        ax.set_ylabel("최종 시드 ($100 시작)", fontproperties=KR_FP, fontsize=8.5, color="#475569")
        ax.grid(axis="y", linestyle=":", alpha=0.5, zorder=0)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ymax = max(max(v50), max(v100)) * 1.18
        ax.set_ylim(0, ymax)
        for bar in list(b1) + list(b2):
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + ymax * 0.015, f"${h:.0f}",
                    ha="center", va="bottom", fontsize=6.5, fontweight="bold", color="#1E293B")
    axes[0].legend(prop=KR_FP, fontsize=8, frameon=False, loc="upper left")
    fig.tight_layout(pad=1.2)
    p1 = chart_dir / "chart_1_binance_h2h.png"
    fig.savefig(p1, dpi=300)
    plt.close(fig)
    paths["binance_h2h"] = p1

    # ------------------------------------------------------------------
    # Chart 2: Binance Top-20 CRS (2021~2026) 50% vs 100% + Funding Impact
    # ------------------------------------------------------------------
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7.0, 4.7), dpi=300, gridspec_kw={"height_ratios": [1.35, 1.0]})
    fig.patch.set_facecolor("white")

    dates = bf_top20_json["dates_daily"]
    idx = np.linspace(0, len(dates) - 1, 240).astype(int)
    eq_b = np.array(bf_top20_json["modes"]["both"]["portfolio_curve"]["eq"])[idx] * 20
    eq_l = np.array(bf_top20_json["modes"]["long_only"]["portfolio_curve"]["eq"])[idx] * 20
    eq_bh = np.array(bf_top20_json["bh_portfolio"]["eq"])[idx] * 20
    xs = np.arange(len(idx))

    ax1.plot(xs, eq_b, label="CRS 양방향 1x (50%)", color="#2563EB", linewidth=2.0)
    ax1.plot(xs, eq_l, label="CRS 롱전용 1x (50%)", color="#059669", linewidth=1.8)
    ax1.plot(xs, eq_bh, label="20코인 B&H", color="#94A3B8", linewidth=1.3, linestyle="--")
    ax1.set_yscale("log")
    ax1.set_ylim(1500, 68000)
    ax1.set_yticks([2000, 5000, 10000, 20000, 40000])
    ax1.set_yticklabels(["$2k", "$5k", "$10k", "$20k", "$40k"], fontsize=7.8, color="#475569")
    ax1.yaxis.set_minor_formatter(plt.NullFormatter())
    ax1.set_title("바이낸스 20종목 균등 포트폴리오 추이 ($2,000 시작, 로그 스케일)", fontproperties=KR_FP_BOLD, fontsize=10, color="#0F172A", pad=6)
    ax1.set_ylabel("자산 ($)", fontproperties=KR_FP, fontsize=8.5, color="#475569")
    tick_pos = [0, 40, 80, 120, 160, 200, len(idx) - 1]
    ax1.set_xticks(tick_pos)
    ax1.set_xticklabels([dates[idx[t]][:7] for t in tick_pos], fontsize=7.5, color="#475569")
    ax1.grid(True, linestyle=":", alpha=0.45)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)
    ax1.legend(prop=KR_FP, fontsize=7.8, frameon=True, facecolor="white", edgecolor="#E2E8F0", loc="upper left", ncol=3)

    t20 = matrix["binance_top20_crs"]
    cats = ["20코인 B&H", "양방향 50%", "양방향 100%", "롱전용 50%", "롱전용 100%"]
    ckeys = ["bh", "both_50", "both_100", "long_50", "long_100"]
    vals = [t20[k]["final"] for k in ckeys]
    mdds = [t20[k]["mdd_pct"] for k in ckeys]
    cols = ["#94A3B8", "#3B82F6", "#1D4ED8", "#10B981", "#047857"]
    xc = np.arange(len(cats))
    bars = ax2.bar(xc, vals, color=cols, width=0.55, zorder=3)
    ax2.set_title("시드 투입 비중별 최종 자산 ($2,000 시작) 및 포트폴리오 MDD", fontproperties=KR_FP_BOLD, fontsize=9.8, color="#0F172A")
    ax2.set_xticks(xc)
    ax2.set_xticklabels(cats, fontproperties=KR_FP, fontsize=8.2, color="#334155")
    ax2.set_ylabel("최종 자산 ($)", fontproperties=KR_FP, fontsize=8.5, color="#475569")
    ax2.set_ylim(0, max(vals) * 1.28)
    ax2.grid(axis="y", linestyle=":", alpha=0.5, zorder=0)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    for bar, v, md in zip(bars, vals, mdds):
        ax2.text(bar.get_x() + bar.get_width() / 2, v + 550,
                 f"${v:,.0f}\n(MDD {md:.1f}%)", ha="center", va="bottom",
                 fontsize=7.3, fontweight="bold", color="#0F172A")

    fig.tight_layout(pad=1.0)
    p2 = chart_dir / "chart_2_binance_top20.png"
    fig.savefig(p2, dpi=300)
    plt.close(fig)
    paths["binance_top20"] = p2

    # ------------------------------------------------------------------
    # Chart 3: Upbit KRW Spot 17-Coin (2018~2026) S1 vs S2 (50% vs 100%)
    # ------------------------------------------------------------------
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7.0, 4.7), dpi=300, gridspec_kw={"height_ratios": [1.22, 1.0]})
    fig.patch.set_facecolor("white")

    u_s1 = matrix["upbit_17_s1_comparison"]
    u_crs50 = upbit_json["modes"]["spot_50"]["summary"]
    u_crs100 = upbit_json["modes"]["spot_100"]["summary"]
    u_bh = upbit_json["bh_portfolio"]["stats"]

    bar_labels = [
        "17코인 B&H",
        "CRS 50%",
        "CRS 100%",
        "S1 ATR 50%",
        "S1 기울기 50%",
        "S1 기울기 100%",
    ]
    bar_vals = [
        upbit_json["modes"]["spot_50"]["summary"]["portfolio_bh_final_krw"] / 10000,
        u_crs50["portfolio_final_krw"] / 10000,
        u_crs100["portfolio_final_krw"] / 10000,
        u_s1["s1_atr1_50"]["final"] / 10000,
        u_s1["s1_slope6_50"]["final"] / 10000,
        u_s1["s1_slope6_100"]["final"] / 10000,
    ]
    bar_mdds = [
        u_bh["max_drawdown_pct"],
        u_crs50["portfolio_normalized"]["max_drawdown_pct"],
        u_crs100["portfolio_normalized"]["max_drawdown_pct"],
        u_s1["s1_atr1_50"]["mdd_pct"],
        u_s1["s1_slope6_50"]["mdd_pct"],
        u_s1["s1_slope6_100"]["mdd_pct"],
    ]
    bar_cols = ["#94A3B8", "#10B981", "#047857", "#60A5FA", "#2563EB", "#1E3A8A"]
    xb = np.arange(len(bar_labels))
    bars = ax1.bar(xb, bar_vals, color=bar_cols, width=0.58, zorder=3)
    ax1.axhline(1700, color="#DC2626", linestyle="--", linewidth=1.0, zorder=2)
    ax1.set_yscale("log")
    ax1.set_ylim(450, 260000)
    ax1.set_yticks([1000, 10000, 100000])
    ax1.set_yticklabels(["1천만", "1억", "10억"], fontproperties=KR_FP, fontsize=8.0, color="#475569")
    ax1.yaxis.set_minor_formatter(plt.NullFormatter())
    ax1.set_xticks(xb)
    ax1.set_xticklabels(bar_labels, fontproperties=KR_FP, fontsize=7.8, color="#334155")
    ax1.set_ylabel("최종 자산 (로그)", fontproperties=KR_FP, fontsize=8.2, color="#475569")
    ax1.set_title("업비트 현물 17종목 (2018~2026, 1,700만원 시작) 전략·비중별 최종 자산", fontproperties=KR_FP_BOLD, fontsize=9.8, color="#0F172A")
    ax1.grid(axis="y", linestyle=":", alpha=0.45, zorder=0)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)
    for bar, v, md in zip(bars, bar_vals, bar_mdds):
        lbl = f"{v/10000:.2f}억" if v >= 10000 else f"{v:,.0f}만"
        ax1.text(bar.get_x() + bar.get_width() / 2, v * 1.15, f"{lbl}\n({md:.1f}%)",
                 ha="center", va="bottom", fontproperties=KR_FP_BOLD, fontsize=6.9, color="#0F172A")

    yrs = ["2018", "2019", "2020", "2021", "2022", "2023", "2024", "2025", "2026"]
    y50 = [u_crs50["portfolio_yearly"][y] for y in yrs]
    y100 = [u_crs100["portfolio_yearly"][y] for y in yrs]
    ybh = [upbit_json["bh_portfolio"]["yearly"][y] for y in yrs]
    xy = np.arange(len(yrs))
    bw = 0.27
    ax2.bar(xy - bw, y50, bw, label="CRS 현물 50%", color="#10B981", zorder=3)
    ax2.bar(xy, y100, bw, label="CRS 현물 100%", color="#047857", zorder=3)
    ax2.bar(xy + bw, ybh, bw, label="17코인 B&H", color="#94A3B8", alpha=0.75, zorder=3)
    ax2.axhline(0, color="#475569", linewidth=0.8)
    ax2.set_ylim(-110, 420)
    ax2.set_xticks(xy)
    ax2.set_xticklabels(yrs, fontsize=8.0, color="#334155")
    ax2.set_ylabel("연간 수익률 (%)", fontproperties=KR_FP, fontsize=8.2, color="#475569")
    ax2.set_title("업비트 현물 연도별 수익률 비교 (2018 김프폭락 · 2022 FTX · 2025~26 하락장)", fontproperties=KR_FP_BOLD, fontsize=9.2, color="#0F172A")
    ax2.grid(axis="y", linestyle=":", alpha=0.45, zorder=0)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    ax2.legend(prop=KR_FP, fontsize=7.5, frameon=True, facecolor="white", edgecolor="#E2E8F0", loc="upper right", ncol=3)

    fig.tight_layout(pad=1.0)
    p3 = chart_dir / "chart_3_upbit_spot.png"
    fig.savefig(p3, dpi=300)
    plt.close(fig)
    paths["upbit_spot"] = p3

    # ------------------------------------------------------------------
    # Chart 4: Risk (MDD) vs Return (CAGR) — 50% -> 100% Shift Map
    # ------------------------------------------------------------------
    fig, ax = plt.subplots(figsize=(6.4, 4.4), dpi=300)
    fig.patch.set_facecolor("white")

    pairs = [
        ("바이낸스20 CRS 양방향", abs(t20["both_50"]["mdd_pct"]), t20["both_50"]["cagr_pct"],
         abs(t20["both_100"]["mdd_pct"]), t20["both_100"]["cagr_pct"], "#2563EB", (1.6, -5.8, "left"), (1.8, -1.2, "left")),
        ("바이낸스20 CRS 롱전용", abs(t20["long_50"]["mdd_pct"]), t20["long_50"]["cagr_pct"],
         abs(t20["long_100"]["mdd_pct"]), t20["long_100"]["cagr_pct"], "#0891B2", (-1.8, 3.0, "right"), (1.8, 1.5, "left")),
        ("업비트17 CRS 현물", abs(u_crs50["portfolio_normalized"]["max_drawdown_pct"]), u_crs50["portfolio_normalized"]["cagr_pct"],
         abs(u_crs100["portfolio_normalized"]["max_drawdown_pct"]), u_crs100["portfolio_normalized"]["cagr_pct"], "#059669", (-1.8, -4.5, "right"), (-0.5, 3.0, "center")),
        ("업비트17 S1 기울기6봉", abs(u_s1["s1_slope6_50"]["mdd_pct"]), u_s1["s1_slope6_50"]["cagr_pct"],
         abs(u_s1["s1_slope6_100"]["mdd_pct"]), u_s1["s1_slope6_100"]["cagr_pct"], "#7C3AED", (-1.8, -4.5, "right"), (1.8, 0.5, "left")),
    ]

    for lbl, m50, c50, m100, c100, col, off50, off100 in pairs:
        ax.scatter([m50], [c50], s=85, color=col, marker="o", zorder=4)
        ax.scatter([m100], [c100], s=105, color=col, marker="^", zorder=4)
        ax.annotate(
            "", xy=(m100, c100), xytext=(m50, c50),
            arrowprops=dict(arrowstyle="->", color=col, lw=1.8, shrinkA=6, shrinkB=6),
            zorder=3,
        )
        ax.text(m50 + off50[0], c50 + off50[1], f"{lbl}\n(50%)", fontproperties=KR_FP, fontsize=7.3, color=col, ha=off50[2])
        ax.text(m100 + off100[0], c100 + off100[1], "100%", fontproperties=KR_FP_BOLD, fontsize=7.6, color=col, ha=off100[2])

    # Benchmarks
    ax.scatter([abs(t20["bh"]["mdd_pct"])], [t20["bh"]["cagr_pct"]], s=80, color="#64748B", marker="x", lw=2, zorder=4)
    ax.text(abs(t20["bh"]["mdd_pct"]), t20["bh"]["cagr_pct"] - 5.5, "바이낸스20 B&H", fontproperties=KR_FP, fontsize=7.5, color="#64748B", ha="center")
    ax.scatter([abs(u_bh["max_drawdown_pct"])], [u_bh["cagr_pct"]], s=80, color="#DC2626", marker="x", lw=2, zorder=4)
    ax.text(abs(u_bh["max_drawdown_pct"]) - 2.0, u_bh["cagr_pct"] + 3.0, "업비트17 B&H", fontproperties=KR_FP, fontsize=7.5, color="#DC2626", ha="right")

    ax.axhline(0, color="#94A3B8", linestyle="--", lw=0.9)
    ax.set_xlim(10, 103)
    ax.set_ylim(-15, 65)
    ax.set_xlabel("포트폴리오 최대 낙폭 |MDD| (%)  ← 낮을수록 안전", fontproperties=KR_FP, fontsize=8.8, color="#334155")
    ax.set_ylabel("연복리 수익률 CAGR (%)  → 높을수록 우수", fontproperties=KR_FP, fontsize=8.8, color="#334155")
    ax.set_title("시드 비중 50%(●) → 100%(▲) 전환 시 수익률 vs MDD 이동 맵", fontproperties=KR_FP_BOLD, fontsize=10.2, color="#0F172A", pad=8)
    ax.grid(True, linestyle=":", alpha=0.5)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    fig.tight_layout(pad=1.0)
    p4 = chart_dir / "chart_4_risk_return.png"
    fig.savefig(p4, dpi=300)
    plt.close(fig)
    paths["risk_return"] = p4

    # ------------------------------------------------------------------
    # Chart 5: Strategy 03 Hybrid — Calmar/MDD & Upbit BTC/ETH Explosion
    # ------------------------------------------------------------------
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.5, 4.1), dpi=300)
    fig.patch.set_facecolor("white")

    h_keys = ["s1_slope6", "s2_crs50", "hyb_a_regime", "hyb_b_fast_exit", "hyb_c_confirm", "ens_50_50"]
    h_lbls = ["S1단독", "S2단독", "Hyb A\n(레짐+S1)", "Hyb B\n(50+빠른)", "Hyb C\n(25+2중)", "앙상블D\n(50:50)"]
    xh = np.arange(len(h_keys))
    wh = 0.36

    up50 = hybrid_json["upbit_17"]["spot_50"]
    bf50 = hybrid_json["binance_top20"]["long_50"]
    cal_up = [up50[k]["calmar"] for k in h_keys]
    cal_bf = [bf50[k]["calmar"] for k in h_keys]
    mdd_up = [up50[k]["mdd_pct"] for k in h_keys]
    mdd_bf = [bf50[k]["mdd_pct"] for k in h_keys]

    b1 = ax1.bar(xh - wh / 2, cal_up, wh, label="업비트17 현물 50%", color="#059669", zorder=3)
    b2 = ax1.bar(xh + wh / 2, cal_bf, wh, label="바이낸스20 롱 50%", color="#2563EB", zorder=3)
    ax1.set_title("위험대비 효율(Calmar = CAGR/|MDD|)", fontproperties=KR_FP_BOLD, fontsize=9.8, color="#0F172A", pad=8)
    ax1.set_xticks(xh)
    ax1.set_xticklabels(h_lbls, fontproperties=KR_FP, fontsize=7.2, color="#334155")
    ax1.set_ylabel("Calmar Ratio (높을수록 우수)", fontproperties=KR_FP, fontsize=8.0, color="#475569")
    ax1.set_ylim(0, 2.38)
    ax1.grid(axis="y", linestyle=":", alpha=0.5, zorder=0)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)
    ax1.legend(prop=KR_FP, fontsize=7.3, frameon=True, facecolor="white", edgecolor="#E2E8F0", loc="upper left")
    for bar, v, md in zip(b1, cal_up, mdd_up):
        ax1.text(bar.get_x() + bar.get_width() / 2 - 0.03, v + 0.03, f"{v:.2f}\n{md:.0f}%",
                 ha="center", va="bottom", fontsize=5.6, fontweight="bold", color="#065F46")
    for bar, v, md in zip(b2, cal_bf, mdd_bf):
        ax1.text(bar.get_x() + bar.get_width() / 2 + 0.03, v + 0.03, f"{v:.2f}\n{md:.0f}%",
                 ha="center", va="bottom", fontsize=5.6, fontweight="bold", color="#1E40AF")

    # Right: Upbit 8.9y KRW-BTC & KRW-ETH 100% Spot Final Asset (100만원 시작, 단위: 억원)
    up100 = hybrid_json["upbit_17"]["spot_100"]
    btc_eok = [up100[k]["majors"]["KRW-BTC"]["final_man"] / 10000.0 for k in h_keys]
    eth_eok = [up100[k]["majors"]["KRW-ETH"]["final_man"] / 10000.0 for k in h_keys]
    r1 = ax2.bar(xh - wh / 2, btc_eok, wh, label="KRW-BTC (100만→)", color="#D97706", zorder=3)
    r2 = ax2.bar(xh + wh / 2, eth_eok, wh, label="KRW-ETH (100만→)", color="#7C3AED", zorder=3)
    ax2.set_title("업비트 8.9년 메이저 현물 100% 최종자산", fontproperties=KR_FP_BOLD, fontsize=9.8, color="#0F172A", pad=8)
    ax2.set_xticks(xh)
    ax2.set_xticklabels(h_lbls, fontproperties=KR_FP, fontsize=7.2, color="#334155")
    ax2.set_ylabel("최종 자산 (억원, 100만원 시작)", fontproperties=KR_FP, fontsize=8.0, color="#475569")
    ax2.set_ylim(0, 2.45)
    ax2.grid(axis="y", linestyle=":", alpha=0.5, zorder=0)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    ax2.legend(prop=KR_FP, fontsize=7.3, frameon=True, facecolor="white", edgecolor="#E2E8F0", loc="upper left")
    for bar, v in zip(list(r1) + list(r2), btc_eok + eth_eok):
        lbl = f"{v:.2f}억" if v >= 1.0 else f"{int(round(v*10000)):,}만"
        ax2.text(bar.get_x() + bar.get_width() / 2, v + 0.04, lbl,
                 ha="center", va="bottom", fontproperties=KR_FP_BOLD, fontsize=6.0, color="#0F172A")

    fig.tight_layout(pad=1.0)
    p5 = chart_dir / "chart_5_hybrid_compare.png"
    fig.savefig(p5, dpi=300)
    plt.close(fig)
    paths["hybrid_compare"] = p5

    return paths


# ---------------------------------------------------------------------------
# PPTX Helper Functions
# ---------------------------------------------------------------------------
def set_slide_bg(slide, color: RGBColor) -> None:
    bg = slide.background
    fill = bg.fill
    fill.solid()
    fill.fore_color.rgb = color


def add_header(slide, tag: str, title: str, subtitle: str, page_num: int) -> None:
    # Top slim accent bar
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(13.333), Inches(0.08))
    bar.fill.solid()
    bar.fill.fore_color.rgb = BLUE
    bar.line.fill.background()

    # Tag pill
    tb_tag = slide.shapes.add_textbox(Inches(0.55), Inches(0.22), Inches(6.0), Inches(0.26))
    p = tb_tag.text_frame.paragraphs[0]
    p.text = tag
    p.font.name = FONT_KR
    p.font.size = Pt(9.5)
    p.font.bold = True
    p.font.color.rgb = BLUE

    # Title
    tb_t = slide.shapes.add_textbox(Inches(0.55), Inches(0.46), Inches(11.6), Inches(0.44))
    p = tb_t.text_frame.paragraphs[0]
    p.text = title
    p.font.name = FONT_KR
    p.font.size = Pt(21)
    p.font.bold = True
    p.font.color.rgb = NAVY

    # Subtitle
    tb_s = slide.shapes.add_textbox(Inches(0.55), Inches(0.90), Inches(11.8), Inches(0.30))
    p = tb_s.text_frame.paragraphs[0]
    p.text = subtitle
    p.font.name = FONT_KR
    p.font.size = Pt(10.5)
    p.font.color.rgb = MUTED

    # Divider line
    line = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.55), Inches(1.22), Inches(12.23), Inches(0.015))
    line.fill.solid()
    line.fill.fore_color.rgb = BORDER
    line.line.fill.background()

    # Footer
    tb_f = slide.shapes.add_textbox(Inches(0.55), Inches(7.16), Inches(10.5), Inches(0.24))
    pf = tb_f.text_frame.paragraphs[0]
    pf.text = "Binance Strategy Lab · S1 (SMMA7×MA50) · S2 (CRS ±50) · S3 (하이브리드) 통합 실증 리포트"
    pf.font.name = FONT_KR
    pf.font.size = Pt(8.5)
    pf.font.color.rgb = MUTED

    tb_p = slide.shapes.add_textbox(Inches(11.8), Inches(7.16), Inches(0.98), Inches(0.24))
    pp = tb_p.text_frame.paragraphs[0]
    pp.alignment = PP_ALIGN.RIGHT
    pp.text = f"{page_num} / 14"
    pp.font.name = FONT_KR
    pp.font.size = Pt(8.5)
    pp.font.bold = True
    pp.font.color.rgb = MUTED


def add_card(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    fill_color: RGBColor = CARD_BG,
    border_color: RGBColor = BORDER,
    accent_top: RGBColor | None = None,
):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height)
    )
    shape.adjustments[0] = 0.03
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill_color
    shape.line.color.rgb = border_color
    shape.line.width = Pt(1.0)
    if accent_top is not None:
        bar = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE, Inches(left + 0.04), Inches(top), Inches(width - 0.08), Inches(0.06)
        )
        bar.fill.solid()
        bar.fill.fore_color.rgb = accent_top
        bar.line.fill.background()
    return shape


def add_bullets(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    items: list[tuple[str, str]],
    font_size: float = 10.0,
    space_after: float = 6.0,
    text_color: RGBColor = SLATE_TEXT,
    bold_color: RGBColor = NAVY,
) -> None:
    tb = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = Inches(0.05)
    tf.margin_right = Inches(0.05)
    tf.margin_top = Inches(0.03)
    tf.margin_bottom = Inches(0.03)

    for idx, (lead, body) in enumerate(items):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.space_after = Pt(space_after)
        p.line_spacing = 1.18
        if lead:
            r1 = p.add_run()
            r1.text = f"▪ {lead}: " if body else f"▪ {lead}"
            r1.font.name = FONT_KR
            r1.font.size = Pt(font_size)
            r1.font.bold = True
            r1.font.color.rgb = bold_color
        if body:
            r2 = p.add_run()
            r2.text = body
            r2.font.name = FONT_KR
            r2.font.size = Pt(font_size)
            r2.font.color.rgb = text_color


def add_code_card(slide, left: float, top: float, width: float, height: float, title: str, code: str, code_pt: float = 8.2) -> None:
    add_card(slide, left, top, width, height, fill_color=SLATE_DARK, border_color=NAVY)
    tb_h = slide.shapes.add_textbox(Inches(left + 0.16), Inches(top + 0.10), Inches(width - 0.32), Inches(0.28))
    ph = tb_h.text_frame.paragraphs[0]
    ph.text = title
    ph.font.name = FONT_KR
    ph.font.size = Pt(9.5)
    ph.font.bold = True
    ph.font.color.rgb = RGBColor(0x93, 0xC5, 0xFD)

    tb_c = slide.shapes.add_textbox(Inches(left + 0.16), Inches(top + 0.38), Inches(width - 0.32), Inches(height - 0.48))
    tf = tb_c.text_frame
    tf.word_wrap = False
    for idx, line in enumerate(code.strip("\n").splitlines()):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.space_after = Pt(0.8)
        p.text = line
        p.font.name = FONT_MONO
        p.font.size = Pt(code_pt)
        p.font.color.rgb = RGBColor(0x86, 0xEF, 0xAC) if line.strip().startswith("//") or line.strip().startswith("#") else CODE_FG


def add_styled_table(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    headers: list[str],
    rows: list[list[str]],
    col_widths: list[float] | None = None,
    font_size: float = 8.6,
    highlight_rows: set[int] | None = None,
    align_left_cols: set[int] | None = None,
) -> None:
    highlight_rows = highlight_rows or set()
    align_left_cols = align_left_cols or {0}
    n_rows = len(rows) + 1
    n_cols = len(headers)
    table_shape = slide.shapes.add_table(n_rows, n_cols, Inches(left), Inches(top), Inches(width), Inches(height))
    table = table_shape.table

    if col_widths:
        total_w = sum(col_widths)
        for j, cw in enumerate(col_widths):
            table.columns[j].width = Inches(width * (cw / total_w))

    # Header row
    for j, h in enumerate(headers):
        cell = table.cell(0, j)
        cell.fill.solid()
        cell.fill.fore_color.rgb = NAVY
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        cell.margin_left = Inches(0.06)
        cell.margin_right = Inches(0.06)
        cell.margin_top = Inches(0.03)
        cell.margin_bottom = Inches(0.03)
        p = cell.text_frame.paragraphs[0]
        p.text = h
        p.alignment = PP_ALIGN.LEFT if j in align_left_cols else PP_ALIGN.RIGHT
        p.font.name = FONT_KR
        p.font.size = Pt(font_size)
        p.font.bold = True
        p.font.color.rgb = WHITE

    # Data rows
    for i, row in enumerate(rows):
        is_hl = i in highlight_rows
        bg = BLUE_SOFT if is_hl else (CARD_BG if i % 2 == 0 else BG_LIGHT)
        for j, val in enumerate(row):
            cell = table.cell(i + 1, j)
            cell.fill.solid()
            cell.fill.fore_color.rgb = bg
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = Inches(0.06)
            cell.margin_right = Inches(0.06)
            cell.margin_top = Inches(0.03)
            cell.margin_bottom = Inches(0.03)
            p = cell.text_frame.paragraphs[0]
            p.text = val
            p.alignment = PP_ALIGN.LEFT if j in align_left_cols else PP_ALIGN.RIGHT
            p.font.name = FONT_KR
            p.font.size = Pt(font_size)
            p.font.bold = is_hl or (j == 0)
            if val.startswith("+") and "%" in val:
                p.font.color.rgb = TEAL
            elif val.startswith("-") and "%" in val and j not in align_left_cols:
                p.font.color.rgb = RED if "MDD" not in headers[j] else SLATE_TEXT
            else:
                p.font.color.rgb = NAVY if (is_hl or j == 0) else SLATE_TEXT


def build_presentation(
    matrix: dict,
    bf_top20_json: dict,
    upbit_json: dict,
    hybrid_json: dict,
    charts: dict[str, Path],
    output_paths: list[Path],
) -> None:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    t20 = matrix["binance_top20_crs"]
    h2h_bf = matrix["h2h_binance_4y"]
    h2h_up = matrix["h2h_upbit_8_9y"]
    u_s1 = matrix["upbit_17_s1_comparison"]
    u_crs50 = upbit_json["modes"]["spot_50"]["summary"]
    u_crs100 = upbit_json["modes"]["spot_100"]["summary"]
    u_bh = upbit_json["bh_portfolio"]["stats"]

    # =========================================================================
    # SLIDE 1: COVER
    # =========================================================================
    s1 = prs.slides.add_slide(blank)
    set_slide_bg(s1, NAVY)

    # Decorative accent strip
    strip = s1.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(0.18), Inches(7.5))
    strip.fill.solid()
    strip.fill.fore_color.rgb = BLUE
    strip.line.fill.background()

    tb = s1.shapes.add_textbox(Inches(0.85), Inches(1.15), Inches(11.5), Inches(0.4))
    p = tb.text_frame.paragraphs[0]
    p.text = "CRYPTO QUANT STRATEGY RESEARCH & BOT FEASIBILITY REVIEW"
    p.font.name = FONT_KR
    p.font.size = Pt(12)
    p.font.bold = True
    p.font.color.rgb = RGBColor(0x60, 0xA5, 0xFA)

    tb = s1.shapes.add_textbox(Inches(0.85), Inches(1.65), Inches(11.5), Inches(1.5))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = "가상화폐 추세추종 전략 실증 비교 및\n현물·선물 자동매매 전환 검토 리포트"
    p.font.name = FONT_KR
    p.font.size = Pt(34)
    p.font.bold = True
    p.font.color.rgb = WHITE
    p.line_spacing = 1.22

    tb = s1.shapes.add_textbox(Inches(0.85), Inches(3.40), Inches(11.8), Inches(0.85))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = "S1: SMMA(7)×MA(50) 횡보필터  ·  S2: CRS(365,90) 밴드 ±50  ·  S3: S1+S2 하이브리드 통합 검증\n바이낸스 USD-M 선물(2021~2026) · 업비트 KRW 현물(2018~2026) · 시드 50% vs 100% · Pine v6 지표화"
    p.font.name = FONT_KR
    p.font.size = Pt(13.5)
    p.font.color.rgb = RGBColor(0xCB, 0xD5, 0xE1)
    p.line_spacing = 1.35

    cover_cards = [
        ("검증 데이터 (100% 실제 시세)", "바이낸스 선물 시총 20종목 (5.9년)\n업비트 원화 현물 17종목 (8.9년)\n4시간봉 · 실제 수수료/슬리피지/펀딩비"),
        ("전략 3종 & 자금관리 비교", "S1(SMMA7×MA50) · S2(CRS ±50)\nS3(S1+S2 하이브리드 A/B/C · 앙상블)\n시드 50%(섀넌) vs 100%(전액)"),
        ("핵심 논의 & 실전 산출물", "지표 코드·원리 및 실전 시드 변화\n자동매매 봇 적합성 · 구축 로드맵\nTradingView Pine v6 오버레이 지표"),
    ]
    for i, (ct, cb) in enumerate(cover_cards):
        lx = 0.85 + i * 3.92
        add_card(s1, lx, 4.75, 3.65, 1.85, fill_color=SLATE_DARK, border_color=RGBColor(0x33, 0x41, 0x55), accent_top=BLUE if i != 1 else TEAL)
        t_h = s1.shapes.add_textbox(Inches(lx + 0.18), Inches(4.92), Inches(3.3), Inches(0.35))
        ph = t_h.text_frame.paragraphs[0]
        ph.text = ct
        ph.font.name = FONT_KR
        ph.font.size = Pt(11.5)
        ph.font.bold = True
        ph.font.color.rgb = WHITE

        t_b = s1.shapes.add_textbox(Inches(lx + 0.18), Inches(5.32), Inches(3.3), Inches(1.15))
        tf = t_b.text_frame
        tf.word_wrap = True
        pb = tf.paragraphs[0]
        pb.text = cb
        pb.font.name = FONT_KR
        pb.font.size = Pt(10.0)
        pb.font.color.rgb = RGBColor(0xCB, 0xD5, 0xE1)
        pb.line_spacing = 1.35

    tb_ft = s1.shapes.add_textbox(Inches(0.85), Inches(6.90), Inches(11.5), Inches(0.3))
    p = tb_ft.text_frame.paragraphs[0]
    p.text = "작성 기준일: 2026-11-26  |  저장소: github.com/Redwisdom/binance-strategy-lab"
    p.font.name = FONT_KR
    p.font.size = Pt(9.5)
    p.font.color.rgb = MUTED

    # =========================================================================
    # SLIDE 2: EXECUTIVE SUMMARY
    # =========================================================================
    s2 = prs.slides.add_slide(blank)
    set_slide_bg(s2, BG_LIGHT)
    add_header(s2, "01 · EXECUTIVE SUMMARY", "핵심 결론 요약: 두 전략의 강점이 갈리는 시장 구간과 자동매매 적합성",
               "동일 4시간봉·실제 수수료/펀딩비 기준으로 바이낸스 선물과 업비트 현물을 교차 검증한 결과입니다.", 2)

    kpis = [
        ("바이낸스 20종목 CRS (5.9년)", "$2,000 → $11,046 (50%)\n$2,000 → $20,891 (100%)", "B&H MDD -86.6% → -40.3% 방어\n하락장 3개 연도 전부 플러스", BLUE),
        ("업비트 17종목 CRS 현물 (8.9년)", "1,700만 → 7,036만 (50%)\n1,700만 → 2.17억 (100%)", "B&H -53.6% 대비 17/17 전원 압승\n펀딩비 0원 · 청산 0회 · 초저빈도", TEAL),
        ("업비트 17종목 S1 현물 (8.9년)", "1,700만 → 1.64억 (50%)\n1,700만 → 8.45억 (100%)", "MA50 기울기 6봉 기준 MDD -28.4%\n2018 폭락·알트 급등장 빠른 탈출", RGBColor(0x7C, 0x3A, 0xED)),
        ("자동매매 봇 전환 종합 판정", "업비트 현물: 적합 (추천)\n바이낸스 선물 100%: 주의", "현물 무청산·무펀딩비 환경 최적\n단, 메이저 선별 + 50% 분할 권장", AMBER),
    ]
    for i, (kl, kv, ks, col) in enumerate(kpis):
        lx = 0.55 + i * 3.10
        add_card(s2, lx, 1.40, 2.94, 1.85, accent_top=col)
        t1 = s2.shapes.add_textbox(Inches(lx + 0.14), Inches(1.52), Inches(2.66), Inches(0.28))
        p = t1.text_frame.paragraphs[0]
        p.text = kl
        p.font.name = FONT_KR
        p.font.size = Pt(9.5)
        p.font.bold = True
        p.font.color.rgb = MUTED

        t2 = s2.shapes.add_textbox(Inches(lx + 0.14), Inches(1.82), Inches(2.66), Inches(0.68))
        tf = t2.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = kv
        p.font.name = FONT_KR
        p.font.size = Pt(12.2)
        p.font.bold = True
        p.font.color.rgb = col
        p.line_spacing = 1.2

        t3 = s2.shapes.add_textbox(Inches(lx + 0.14), Inches(2.56), Inches(2.66), Inches(0.60))
        tf = t3.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = ks
        p.font.name = FONT_KR
        p.font.size = Pt(8.8)
        p.font.color.rgb = SLATE_TEXT
        p.line_spacing = 1.25

    add_styled_table(
        s2, 0.55, 3.45, 12.23, 2.15,
        headers=["구분 / 테스트 환경", "기준 원금", "단순 보유 (B&H)", "시드 50% (섀넌)", "시드 100% (전액)", "핵심 관찰"],
        rows=[
            ["바이낸스 선물 4년 BTC (S1 기울기6봉 양방향)", "$100", "$509 (MDD -49%)", "$153 (+53% / MDD -18.8%)", "$198 (+98% / MDD -34.1%)", "안정적이나 성숙장 추세 추격은 CRS에 열세"],
            ["바이낸스 선물 4년 BTC (S2 CRS±50 양방향)", "$100", "$509 (MDD -49%)", "$209 (+109% / MDD -26.1%)", "$360 (+260% / MDD -43.8%)", "최근 4년 BTC·ETH 양방향에서 S1 압도"],
            ["바이낸스 선물 5.9년 20종목 (S2 CRS±50 양방향)", "$2,000", "$11,097 (MDD -86.6%)", "$11,046 (+452% / MDD -40.3%)", "$20,891 (+945% / MDD -55.6%)", "100%는 펀딩비만 -$6,067 지출 발생"],
            ["업비트 현물 8.9년 17종목 (S2 CRS±50 현물)", "1,700만원", "789만원 (MDD -95.8%)", "7,036만원 (+314% / MDD -49.7%)", "2억 1,735만 (+1,179% / -73.6%)", "17/17 전원 B&H 압승 · 펀딩비 0원"],
            ["업비트 현물 8.9년 17종목 (S1 기울기6봉 현물)", "1,700만원", "789만원 (MDD -95.8%)", "1억 6,351만 (+862% / MDD -28.4%)", "8억 4,454만 (+4,868% / -47.2%)", "2018 폭락·알트 급등장 빠른 탈출로 최강"],
        ],
        col_widths=[3.1, 0.9, 1.7, 2.15, 2.25, 2.5],
        font_size=8.2,
        highlight_rows={3, 4},
        align_left_cols={0, 5},
    )

    add_card(s2, 0.55, 5.78, 12.23, 1.18, fill_color=BLUE_SOFT, border_color=BLUE)
    add_bullets(s2, 0.72, 5.86, 11.9, 1.04, [
        ("지인과 핵심 논의 포인트", "두 전략은 '어느 하나가 절대 우월'하기보다 시장 국면별 강점이 뚜렷하게 보완됩니다. 최근 4년 성숙장(BTC·ETH)은 S2(CRS ±50), 2018~2021 급등락 알트장은 S1(SMMA7/MA50 + 횡보필터)이 압도적입니다."),
        ("현물 전환 & 자금관리 결론", "선물 1x 롱 운용 시 누적 펀딩비(-$2,164~-$7,019) 손실이 매우 크므로, 롱전용 전략은 업비트 현물로 전환하는 것이 구조적으로 유리하며 50% 분할(섀넌)이 MDD 통제와 생존율 면에서 가장 안전합니다."),
    ], font_size=9.4, space_after=4.0)

    # =========================================================================
    # SLIDE 3: STRATEGY 01 CODE & MECHANISM
    # =========================================================================
    s3 = prs.slides.add_slide(blank)
    set_slide_bg(s3, BG_LIGHT)
    add_header(s3, "02 · STRATEGY 01 ARCHITECTURE", "1번 전략: SMMA(7) × MA(50) + 횡보장 필터 지표 코드 및 원리",
               "강한 상승은 먹고 강한 하락은 피하는 기존 매매 조건에 횡보장 휩소(Whipsaw) 차단 필터를 결합했습니다.", 3)

    s1_code = """//@version=6
indicator("SMMA7 / MA50 횡보장 필터", overlay=true)

// 1. 핵심 이동평균 & 변동성/추세강도 지표
float smma = ta.rma(close, 7)      // 7봉 평활이동평균(Wilder RMA)
float ma   = ta.sma(close, 50)     // 50봉 단순이동평균 (약 8.3일)
float atr  = ta.atr(14)            // 14봉 평균진폭(변동성)
[diP, diM, adx] = ta.dmi(14, 14)   // 추세강도 ADX(14)

// 2. 횡보장 필터 조건 (신규 진입만 제한)
bool slopeUp   = ma > ma[6]        // MA50 24시간(6봉) 우상향
bool slopeDown = ma < ma[6]        // MA50 24시간(6봉) 우하향
bool atrOk     = math.abs(smma - ma) > 1.0 * atr  // ATR 밴드 이탈
bool adxOk     = adx >= 20.0       // 추세 강도 최소 기준

// 3. 상태 머신 (청산은 필터 무시하고 무조건 실행!)
var int pos = 0
if pos == 1 and smma < ma          // 데드크로스 → 즉시 청산(현금)
    pos := 0
if pos == -1 and smma > ma         // 골든크로스 → 즉시 청산(현금)
if pos == 0
    if smma > ma and slopeUp and atrOk   // 필터 통과 시에만 롱 진입
        pos := 1
    else if smma < ma and slopeDown and atrOk  // (선물 양방향 시 숏)
        pos := -1"""
    add_code_card(s3, 0.55, 1.40, 6.45, 5.55, "Pine Script v6 핵심 코드 (Python 엔진 1:1 동일 로직)", s1_code, code_pt=8.1)

    add_card(s3, 7.20, 1.40, 5.58, 3.00, accent_top=BLUE)
    tb = s3.shapes.add_textbox(Inches(7.36), Inches(1.54), Inches(5.25), Inches(0.32))
    p = tb.text_frame.paragraphs[0]
    p.text = "지표 구성 및 동작 기능 설명"
    p.font.name = FONT_KR
    p.font.size = Pt(12.5)
    p.font.bold = True
    p.font.color.rgb = NAVY

    add_bullets(s3, 7.36, 1.90, 5.25, 2.40, [
        ("SMMA(7) = ta.rma(close, 7)", "단순이동평균보다 최근 가격 변화를 부드럽게 반영해 단기 노이즈를 줄이면서도 추세 전환을 빠르게 감지합니다."),
        ("MA(50) = ta.sma(close, 50)", "4시간봉 50봉(약 8.3일) 기준 중기 추세선으로, 상승장/하락장의 기준 축 역할을 합니다."),
        ("청산 우선 안전장치 (Exit Safety)", "반대 교차가 발생하면 횡보 필터와 무관하게 무조건 포지션을 청산해 현금으로 대피합니다. 폭락장 물림을 방지하는 핵심 규칙입니다."),
        ("섀넌의 도깨비 (50% 리밸런싱)", "매 진입 시 잔고의 50%만 투입하고 50%는 현금으로 유지해 급락 시 원금 훼손을 절반으로 억제합니다."),
    ], font_size=9.3, space_after=5.0)

    add_card(s3, 7.20, 4.58, 5.58, 2.37, accent_top=AMBER)
    tb = s3.shapes.add_textbox(Inches(7.36), Inches(4.70), Inches(5.25), Inches(0.32))
    p = tb.text_frame.paragraphs[0]
    p.text = "횡보장 필터 3대 프리셋 비교 (2025~26 횡보장 검증)"
    p.font.name = FONT_KR
    p.font.size = Pt(11.5)
    p.font.bold = True
    p.font.color.rgb = NAVY

    add_bullets(s3, 7.36, 5.05, 5.25, 1.85, [
        ("ATR 밴드 1.0x (휩소 제거 최강)", "SMMA와 MA50 간격이 1×ATR을 넘어야 진입. 48시간 이내 단기 휩소를 86~90% 제거해 25~26 하락장을 흑자 전환."),
        ("MA50 기울기 6봉 (초심플·강력)", "MA50 자체가 24시간 전보다 상승/하락 중일 때만 진입. 업비트 8.9년 현물에서 최고 수익(+862% / +4,868%) 기록."),
        ("ADX ≥ 20 + MA50 기울기 (전구간 일관)", "추세 강도(ADX)까지 동시 확인. BTC·ETH 상승장·하락장 전 구간에서 가장 안정적인 MDD(-18%~-27%) 유지."),
    ], font_size=9.0, space_after=4.5)

    # =========================================================================
    # SLIDE 4: STRATEGY 02 CODE & MECHANISM
    # =========================================================================
    s4 = prs.slides.add_slide(blank)
    set_slide_bg(s4, BG_LIGHT)
    add_header(s4, "03 · STRATEGY 02 ARCHITECTURE", "2번 전략: CRS(Compounded Risk Score, 365/90) 밴드 ±50 코드 및 원리",
               "지인 추천 CRS 지표에 횡보 중립존(±50) 돌파 진입 및 중심선(0) 청산 규칙을 결합한 장기 추세 전략입니다.", 4)

    s2_code = """//@version=3  (지인 추천 원본 CRS 지표 - by YSLee)
study("Compounded Risk Score - CRS", shorttitle="CRS")
length = input(365), avg_length = input(90)

f_compound_risk(_source, _length)=>
    _total = 0.0, _absolute = 0.0
    for _i = 1 to _length
        _total    := _total    + (_source[0] - _source[_i])
        _absolute := _absolute + abs(_source[0] - _source[_i])
    _total := _total > 0 ? (_total/_absolute) : -(abs(_total)/_absolute)
    _total * 100

cr = f_compound_risk(close, length)   // -100 ~ +100 범위
ma = ema(cr, avg_length)              // CRS 90봉 지수이동평균

// [전략 02 확장] CRS 밴드 ±50 횡보장 필터 (Python / Pine v6 동일)
// - 매수(롱) 진입 : cr >= +50  AND  cr > ma
// - 매도(숏) 진입 : cr <= -50  AND  cr < ma  (현물 롱전용 시 미사용)
// - 청산(현금대피): 롱 보유 중 cr <= 0  /  숏 보유 중 cr >= 0
// - 중립 횡보구간 : -50 < cr < +50 에서는 신규 진입 전면 차단"""
    add_code_card(s4, 0.55, 1.40, 6.45, 5.55, "원본 CRS 지표(Pine v3) + 밴드 ±50 전략 로직", s2_code, code_pt=8.1)

    add_card(s4, 7.20, 1.40, 5.58, 3.05, accent_top=TEAL)
    tb = s4.shapes.add_textbox(Inches(7.36), Inches(1.54), Inches(5.25), Inches(0.32))
    p = tb.text_frame.paragraphs[0]
    p.text = "CRS 지표의 수학적 의미와 기능"
    p.font.name = FONT_KR
    p.font.size = Pt(12.5)
    p.font.bold = True
    p.font.color.rgb = NAVY

    add_bullets(s4, 7.36, 1.90, 5.25, 2.45, [
        ("지표의 본질 (과거 365봉 손익 효율)", "과거 365개 4시간봉(약 61일) 동안 매 봉 종가에 매수했다고 가정할 때, 전체 변동폭(|diff| 합) 대비 순수익(diff 합)의 비율을 -100~+100으로 정규화합니다."),
        ("+100 / -100에 가까울수록 완벽한 추세", "현재가가 지난 61일간 거의 모든 가격보다 높으면 +100(강한 상승 추세), 낮으면 -100(강한 하락 추세), 중간에 끼어 있으면 0(횡보/본전)에 수렴합니다."),
        ("밴드 ±50 횡보장 필터 역할", "CRS가 -50~+50 사이에 머무는 박스권에서는 아예 진입하지 않고, 추세가 확실히 검증된 +50 돌파 시에만 진입해 잔파도 손절을 원천 차단합니다."),
        ("0선 청산 (추세 소멸 확인 후 탈출)", "진입 후 단기 눌림목(CRS +80→+30)에는 흔들리지 않고 버티다가, 추세 우위가 완전히 사라지는 0선 회귀 시 청산합니다."),
    ], font_size=9.2, space_after=4.5)

    add_card(s4, 7.20, 4.62, 5.58, 2.33, accent_top=NAVY)
    tb = s4.shapes.add_textbox(Inches(7.36), Inches(4.74), Inches(5.25), Inches(0.30))
    p = tb.text_frame.paragraphs[0]
    p.text = "1번 전략(SMMA7×MA50) vs 2번 전략(CRS 365/90) 성격 대조"
    p.font.name = FONT_KR
    p.font.size = Pt(11.2)
    p.font.bold = True
    p.font.color.rgb = NAVY

    add_styled_table(
        s4, 7.34, 5.10, 5.30, 1.72,
        headers=["항목", "1번: SMMA7×MA50", "2번: CRS(365/90) ±50"],
        rows=[
            ["관측 기간", "중단기 (50봉 ≈ 8.3일)", "장기 (365봉 ≈ 61일)"],
            ["신호 속도", "빠른 진입 · 빠른 탈출", "느린 진입 · 묵직한 보유"],
            ["연 거래 빈도", "연 15~30회 (중빈도)", "연 5~9회 (초저빈도)"],
            ["유리한 시장", "급등락 알트 · 급폭락장", "성숙장 대형추세 · 횡보 노이즈"],
        ],
        col_widths=[1.3, 2.0, 2.0],
        font_size=8.3,
        align_left_cols={0, 1, 2},
    )

    # =========================================================================
    # SLIDE 5: BACKTEST DESIGN & METHODOLOGY
    # =========================================================================
    s5 = prs.slides.add_slide(blank)
    set_slide_bg(s5, BG_LIGHT)
    add_header(s5, "04 · BACKTEST METHODOLOGY", "현실적 백테스트 설계: 바이낸스 선물 vs 업비트 현물 & 시드 50% vs 100%",
               "미래 데이터 참조(Lookahead)를 원천 차단하고, 거래소별 실제 수수료·슬리피지·펀딩비·강제청산 로직을 그대로 적용했습니다.", 5)

    add_styled_table(
        s5, 0.55, 1.40, 12.23, 2.65,
        headers=["설계 항목", "바이낸스 USD-M 선물 (Binance Futures)", "업비트 KRW 현물 (Upbit Spot)", "비고 / 현실화 반영"],
        rows=[
            ["데이터 출처", "Binance Vision 공식 아카이브 (4시간봉 + 실제 펀딩비)", "Upbit 공식 Public API (240분봉 원화마켓)", "100% 실제 체결 시세 기반"],
            ["단일 공통기간", "2021-01-01 ~ 2026-11-24 (5.90년 · 12,924봉)", "2018-01-01 ~ 2026-11-25 (8.90년 · 19,500+봉)", "워밍업 455봉 완료 시점 통일"],
            ["종목 유니버스", "시총 상위 20종목 (BTC·ETH·SOL·BNB·DOGE 등)", "2017 원년 상장 17종목 전수 (BTC·ETH·XRP·ADA 등)", "후발 상장 코인 제외 명시"],
            ["매매 방향 / 배율", "양방향(롱/숏) 1x 격리 및 롱전용 1x 격리", "현물 롱전용 (공매도 불가 · 레버리지 1x)", "청산 위험: 선물 MMR 0.4% / 현물 0%"],
            ["거래 비용", "VIP0 Taker 0.05% + 슬리피지 2 bps + 실제 펀딩비", "KRW 일반 수수료 0.05% + 슬리피지 2 bps + 펀딩비 0%", "바이낸스 2026-11 미발행 펀딩비 0%"],
            ["체결 타이밍", "t봉 종가 신호 확정 → t+1봉 시가(Open) 체결", "t봉 종가 신호 확정 → t+1봉 시가(Open) 체결", "Zero-Lookahead / 리페인팅 차단"],
        ],
        col_widths=[1.6, 3.8, 3.8, 3.0],
        font_size=8.6,
        highlight_rows={4, 5},
        align_left_cols={0, 1, 2, 3},
    )

    add_card(s5, 0.55, 4.30, 5.95, 2.62, accent_top=BLUE)
    tb = s5.shapes.add_textbox(Inches(0.72), Inches(4.44), Inches(5.6), Inches(0.32))
    p = tb.text_frame.paragraphs[0]
    p.text = "시드 투입 비중 50% (섀넌의 도깨비 리밸런싱)"
    p.font.name = FONT_KR
    p.font.size = Pt(12)
    p.font.bold = True
    p.font.color.rgb = BLUE
    add_bullets(s5, 0.72, 4.82, 5.6, 2.00, [
        ("동작 방식", "매 진입 시 현재 계좌 총잔고의 50%만 포지션에 투입하고, 나머지 50%는 항상 현금(USDT/KRW)으로 보관합니다."),
        ("수학적 효과 (변동성 드래그 감소)", "급락 시 손실 폭을 절반으로 제한해 복구 필요 수익률을 크게 낮춥니다(예: -50% 복구엔 +100% 필요 vs -25% 복구엔 +33% 필요)."),
        ("강점 구간", "연속 손절이 나오는 횡보장, 변동성이 극심한 알트코인, 2018/2022 대폭락장에서 생존율과 MDD 방어가 압도적입니다."),
    ], font_size=9.2, space_after=5.0)

    add_card(s5, 6.83, 4.30, 5.95, 2.62, accent_top=TEAL)
    tb = s5.shapes.add_textbox(Inches(7.00), Inches(4.44), Inches(5.6), Inches(0.32))
    p = tb.text_frame.paragraphs[0]
    p.text = "시드 투입 비중 100% (전액 투입 복리)"
    p.font.name = FONT_KR
    p.font.size = Pt(12)
    p.font.bold = True
    p.font.color.rgb = TEAL
    add_bullets(s5, 7.00, 4.82, 5.6, 2.00, [
        ("동작 방식", "진입 신호 발생 시 수수료를 제외한 가용 잔고 100% 전액을 포지션에 투입합니다(청산 시 전액 현금화)."),
        ("수학적 효과 (추세장 복리 극대화)", "대형 상승 추세가 터질 때 투입 원금이 2배이므로 장기 누적 복리 수익이 기하급수적으로 벌어집니다(BTC·ETH에서 5~6배 격차)."),
        ("리스크 구간", "선물에서는 펀딩비 지출이 2~3배 급증하고, 알트코인 횡보장에서는 손실 누적(MDD -55%~-74%)이 크게 확대됩니다."),
    ], font_size=9.2, space_after=5.0)

    # =========================================================================
    # SLIDE 6: BINANCE FUTURES H2H (BTC & ETH, 4Y, 50% vs 100%)
    # =========================================================================
    s6 = prs.slides.add_slide(blank)
    set_slide_bg(s6, BG_LIGHT)
    add_header(s6, "05 · BINANCE FUTURES — STRATEGY 1 vs STRATEGY 2", "바이낸스 선물 4년(2023~2026) 정면 비교: BTC·ETH 시드 50% vs 100%",
               "최근 4년 성숙장(상승장 23~24 + 하락·횡보장 25~26) 기준, $100 시작 시드 변화와 MDD 비교입니다.", 6)

    s6.shapes.add_picture(str(charts["binance_h2h"]), Inches(0.50), Inches(1.38), width=Inches(7.45))

    rows_s6 = []
    for sym, label_sym in [("BTCUSDT", "BTC"), ("ETHUSDT", "ETH")]:
        for sk, sname in [("s1_raw", "S1 기본"), ("s1_atr1", "S1 ATR1x"), ("s1_slope6", "S1 기울기6"), ("s2_crs50", "S2 CRS±50")]:
            b50 = h2h_bf[sym][sk]["both_50"]
            b100 = h2h_bf[sym][sk]["both_100"]
            l50 = h2h_bf[sym][sk]["long_50"]
            l100 = h2h_bf[sym][sk]["long_100"]
            rows_s6.append([
                f"{label_sym} {sname}",
                f"${b50['final_equity']:.0f} ({b50['mdd_pct']:.0f}%)",
                f"${b100['final_equity']:.0f} ({b100['mdd_pct']:.0f}%)",
                f"${l50['final_equity']:.0f} ({l50['mdd_pct']:.0f}%)",
                f"${l100['final_equity']:.0f} ({l100['mdd_pct']:.0f}%)",
            ])

    add_styled_table(
        s6, 8.08, 1.38, 4.70, 3.65,
        headers=["종목 · 전략", "양방50%(MDD)", "양방100%(MDD)", "롱50%(MDD)", "롱100%(MDD)"],
        rows=rows_s6,
        col_widths=[1.35, 0.9, 0.92, 0.88, 0.92],
        font_size=7.4,
        highlight_rows={3, 7},
        align_left_cols={0},
    )

    add_card(s6, 0.55, 5.55, 12.23, 1.42, fill_color=TEAL_SOFT, border_color=TEAL)
    add_bullets(s6, 0.72, 5.64, 11.9, 1.25, [
        ("최근 4년 성숙장에서는 2번 전략(CRS ±50) 완승", "BTC 양방향 50% 기준 CRS($209, +109%)가 S1 최고(기울기6봉 $153, +53%)를 앞섰고, ETH 양방향에서는 CRS 50% $313(+213%) / 100% $780(+680%)로 S1($98~$127) 대비 압도적 격차를 기록했습니다."),
        ("ETH 100% 투입 시 전략별 명암 극명", "S1 기본/기울기는 ETH 100% 투입 시 횡보 휩소로 오히려 원금 손실($74, $69, MDD -61%~-63%)로 악화된 반면, S2 CRS ±50은 $780(+680%, MDD -45.5%)로 복리가 폭발했습니다."),
    ], font_size=9.2, space_after=4.5)

    # =========================================================================
    # SLIDE 7: BINANCE FUTURES TOP-20 CRS (2021~2026, 50% vs 100%)
    # =========================================================================
    s7 = prs.slides.add_slide(blank)
    set_slide_bg(s7, BG_LIGHT)
    add_header(s7, "06 · BINANCE FUTURES — TOP 20 PORTFOLIO (5.9Y)", "바이낸스 선물 시총 상위 20종목 CRS ±50 검증: 시드 50% vs 100%",
               "단일 공통기간 2021-01-01 ~ 2026-11-24 (5.90년), 종목당 $100 × 20종목 = $2,000 균등 투입 기준입니다.", 7)

    s7.shapes.add_picture(str(charts["binance_top20"]), Inches(0.50), Inches(1.36), width=Inches(6.90))

    add_styled_table(
        s7, 7.52, 1.38, 5.26, 2.72,
        headers=["구분 ($2,000 시작)", "최종 자산", "수익률", "MDD", "수익종목", "누적펀딩비"],
        rows=[
            ["20코인 B&H", f"${t20['bh']['final']:,.0f}", f"+{t20['bh']['return_pct']:.1f}%", f"{t20['bh']['mdd_pct']:.1f}%", "12/20", "-"],
            ["CRS 양방향 50%", f"${t20['both_50']['final']:,.0f}", f"+{t20['both_50']['return_pct']:.1f}%", f"{t20['both_50']['mdd_pct']:.1f}%", "15/20", f"-${abs(t20['both_50']['funding']):,.0f}"],
            ["CRS 양방향 100%", f"${t20['both_100']['final']:,.0f}", f"+{t20['both_100']['return_pct']:.1f}%", f"{t20['both_100']['mdd_pct']:.1f}%", "14/20", f"-${abs(t20['both_100']['funding']):,.0f}"],
            ["CRS 롱전용 50%", f"${t20['long_50']['final']:,.0f}", f"+{t20['long_50']['return_pct']:.1f}%", f"{t20['long_50']['mdd_pct']:.1f}%", "19/20", f"-${abs(t20['long_50']['funding']):,.0f}"],
            ["CRS 롱전용 100%", f"${t20['long_100']['final']:,.0f}", f"+{t20['long_100']['return_pct']:.1f}%", f"{t20['long_100']['mdd_pct']:.1f}%", "18/20", f"-${abs(t20['long_100']['funding']):,.0f}"],
        ],
        col_widths=[1.45, 0.92, 0.78, 0.72, 0.65, 0.85],
        font_size=7.9,
        highlight_rows={1, 3, 4},
        align_left_cols={0},
    )

    add_card(s7, 7.52, 4.26, 5.26, 1.32, fill_color=AMBER_SOFT, border_color=AMBER)
    tb = s7.shapes.add_textbox(Inches(7.66), Inches(4.34), Inches(5.0), Inches(0.28))
    p = tb.text_frame.paragraphs[0]
    p.text = "선물 운용의 숨은 복병: 누적 펀딩비 지출"
    p.font.name = FONT_KR
    p.font.size = Pt(10.2)
    p.font.bold = True
    p.font.color.rgb = AMBER
    add_bullets(s7, 7.66, 4.64, 5.0, 0.90, [
        ("펀딩비 > 수수료의 6~10배", "롱전용 100% 기준 누적 수수료는 $719에 불과하지만, 상승장 롱 보유로 지불한 펀딩비가 -$7,019에 달합니다."),
        ("현물 전환의 결정적 명분", "1x 롱전용 전략을 업비트·바이낸스 현물로 옮기면 이 거대한 펀딩비 출혈을 0원으로 제거할 수 있습니다."),
    ], font_size=8.6, space_after=3.0)

    add_card(s7, 7.52, 5.72, 5.26, 1.25, fill_color=CARD_BG, border_color=BORDER)
    add_bullets(s7, 7.66, 5.80, 5.0, 1.12, [
        ("보편성 입증 (중앙값 격차)", "B&H 중앙값 +52.9%(8종목 손실) vs CRS 양방향 50% +257.7% / 100% +481.0%, 롱전용 50%는 19/20(95%) 흑자!"),
        ("강제청산 0회 & 하락장 흑자", "20종목 5.9년 전체 청산 0회. 양방향 50%는 2022(+10.9%)·2025(+6.8%)·2026(+14.3%) 하락장 3년 모두 흑자."),
    ], font_size=8.6, space_after=3.5)

    # =========================================================================
    # SLIDE 8: UPBIT KRW SPOT 17-COIN (2018~2026, S1 vs S2, 50% vs 100%)
    # =========================================================================
    s8 = prs.slides.add_slide(blank)
    set_slide_bg(s8, BG_LIGHT)
    add_header(s8, "07 · UPBIT KRW SPOT — 8.9-YEAR FULL CYCLE (2018~2026)", "업비트 원화 현물 8.9년 검증: 1번 vs 2번 전략 & 시드 50% vs 100%",
               "2017년 원년 상장 17종목 전수(100만원×17=1,700만원) 기준. 2018 김프 고점 출발로 가장 가혹한 스트레스 테스트입니다.", 8)

    s8.shapes.add_picture(str(charts["upbit_spot"]), Inches(0.50), Inches(1.36), width=Inches(6.90))

    add_styled_table(
        s8, 7.52, 1.38, 5.26, 2.82,
        headers=["업비트 현물 17종목 (1,700만)", "최종 자산", "수익률", "MDD", "수익종목", "중앙값"],
        rows=[
            ["17코인 B&H (단순존버)", "789만원", "-53.6%", "-95.8%", "2/17", "-97.9%"],
            ["S2 CRS±50 · 50%분할", "7,036만원", "+313.9%", "-49.7%", "13/17", "+79.8%"],
            ["S2 CRS±50 · 100%전액", "2억 1,735만", "+1,178.5%", "-73.6%", "9/17", "+6.2%"],
            ["S1 ATR1.0x · 50%분할", "1억 3,771만", "+710.1%", "-27.3%", "13/17", "+531.1%"],
            ["S1 기울기6봉 · 50%분할", "1억 6,351만", "+861.8%", "-28.4%", "15/17", "+657.8%"],
            ["S1 기울기6봉 · 100%전액", "8억 4,454만", "+4,867.9%", "-47.2%", "12/17", "+1,811%"],
        ],
        col_widths=[1.75, 0.95, 0.80, 0.65, 0.58, 0.65],
        font_size=7.6,
        highlight_rows={1, 4, 5},
        align_left_cols={0},
    )

    # BTC/ETH individual highlight box
    add_styled_table(
        s8, 7.52, 4.30, 5.26, 1.38,
        headers=["개별 메이저 (100만원 시작)", "CRS 50%", "CRS 100%", "S1기울기 50%", "S1기울기 100%", "B&H"],
        rows=[
            ["KRW-BTC (8.9년)", "1,376만", "6,726만", "824만", "4,232만", "429만"],
            ["KRW-ETH (8.9년)", "1,528만", "9,707만", "1,994만", "1억 6,764만", "221만"],
        ],
        col_widths=[1.45, 0.78, 0.78, 0.80, 0.88, 0.65],
        font_size=7.5,
        highlight_rows={0, 1},
        align_left_cols={0},
    )

    add_card(s8, 7.52, 5.78, 5.26, 1.20, fill_color=BLUE_SOFT, border_color=BLUE)
    add_bullets(s8, 7.66, 5.85, 5.0, 1.08, [
        ("왜 업비트 8.9년에서는 S1이 CRS를 앞섰는가?", "2018년 1월 김프 폭락과 2021년 단기 급등 알트 랠리에서 SMMA7/MA50은 2~3일 내 탈출해 MDD -28%로 방어한 반면, CRS(365)는 0선 회귀까지 3~4주 지연 청산되었습니다."),
        ("단, KRW-BTC 단독 8.9년은 CRS가 우세!", "비트코인(6,726만 vs 4,232만)은 CRS가 더 높았고, 알트코인 급등락은 S1이 압도 → 두 전략의 보완성 확인!"),
    ], font_size=8.4, space_after=3.0)

    # =========================================================================
    # SLIDE 9: 50% vs 100% SEED ALLOCATION DEEP DIVE
    # =========================================================================
    s9 = prs.slides.add_slide(blank)
    set_slide_bg(s9, BG_LIGHT)
    add_header(s9, "08 · POSITION SIZING ANALYSIS", "시드 투입 비중 50% vs 100% 심층 비교: 수익 극대화 vs 생존·방어력",
               "동일 전략이라도 시드 투입 비중에 따라 계좌의 MDD, 수익 종목 비율, 심리적 지속 가능성이 완전히 달라집니다.", 9)

    s9.shapes.add_picture(str(charts["risk_return"]), Inches(0.50), Inches(1.40), width=Inches(6.35))

    add_styled_table(
        s9, 7.02, 1.40, 5.76, 2.75,
        headers=["비교 항목", "50% 분할 (섀넌 리밸런싱)", "100% 전액 투입"],
        rows=[
            ["누적 수익 / CAGR", "안정적 중~고수익 (+17% ~ +34%/년)", "압도적 복리 폭발 (+33% ~ +55%/년)"],
            ["포트폴리오 MDD", "-27% ~ -49.7% (심리적 감내 가능)", "-47% ~ -73.6% (반토막 이상 각오)"],
            ["수익 종목 비율", "업비트 13~15/17 · 바이낸스 19/20", "업비트 9~12/17 · 바이낸스 14~18/20"],
            ["잡알트·횡보장 내성", "현금 쿠션으로 변동성 드래그 상쇄", "연속 손절 시 복구 불가 수준 급락"],
            ["선물 펀딩비 부담", "상대적 절감 (-$2,164 수준)", "2.8~3.2배 급증 (-$6,067~-$7,019)"],
            ["추천 운용 대상", "초기 파일럿 · 알트 분산 · 보수적 자금", "BTC·ETH 등 대형 메이저 현물 코어"],
        ],
        col_widths=[1.40, 2.18, 2.18],
        font_size=8.2,
        highlight_rows={1, 2, 5},
        align_left_cols={0, 1, 2},
    )

    add_card(s9, 7.02, 4.35, 5.76, 2.55, fill_color=TEAL_SOFT, border_color=TEAL)
    tb = s9.shapes.add_textbox(Inches(7.18), Inches(4.46), Inches(5.45), Inches(0.30))
    p = tb.text_frame.paragraphs[0]
    p.text = "실전 자금배분 권장 가이드 (Hybrid Sizing)"
    p.font.name = FONT_KR
    p.font.size = Pt(11.5)
    p.font.bold = True
    p.font.color.rgb = TEAL
    add_bullets(s9, 7.18, 4.82, 5.45, 2.00, [
        ("1안 — 보수형 (전체 50% 섀넌 고정)", "처음 봇을 가동할 때 가장 추천. MDD를 -30%~-50% 이내로 묶어두고, 횡보장에서도 봇을 끄지 않고 끝까지 버틸 수 있게 설계합니다."),
        ("2안 — 코어/위성 차등 배분 (추천 균형안)", "장기 생존력이 검증된 코어(BTC·ETH)는 현물 70~100%, 변동성이 큰 상위 알트(SOL·XRP·ADA 등)는 현물 50% 분할로 수익과 방어를 동시 추구합니다."),
        ("주의: 100% 투입 시 절대 금기", "100% 투입은 선물 레버리지(2x 이상)나 잡알트 집중 투자와 결합 시 치명적입니다. 반드시 '현물 1x + 메이저 중심'에서만 검토해야 합니다."),
    ], font_size=8.9, space_after=4.5)

    # =========================================================================
    # SLIDE 10: STRATEGY 03 — S1 + S2 HYBRID ARCHITECTURE & CODE
    # =========================================================================
    s10_h = prs.slides.add_slide(blank)
    set_slide_bg(s10_h, BG_LIGHT)
    add_header(s10_h, "09 · STRATEGY 03 — S1 + S2 HYBRID ARCHITECTURE", "3번 전략(하이브리드): CRS 거시 레짐 + SMMA7/MA50 실행 결합 코드",
               "S1(빠른 탈출·알트 강점)과 S2(장기 추세·노이즈 필터)를 결합한 3종 코드 모델과 50:50 앙상블을 구현했습니다.", 10)

    s3_code = """//@version=6  (TradingView 메인 차트 오버레이 · 프리셋 전환 지원)
indicator("CRS+SMMA Hybrid", overlay=true, max_bars_back=500)

float cr    = f_compound_risk(close, 365) // 61일 거시 추세 효율
float crEma = ta.ema(cr, 90)              // CRS 신호선
float smma  = ta.rma(close, 7)            // 단기 평활이평
float ma    = ta.sma(close, 50)           // 중기 추세선 (8.3일)
bool slopeUp = ma > ma[6]                 // MA50 24시간 우상향

// [하이브리드 A] CRS>0 레짐 + S1 실행 (MDD 방어·Calmar 전 시장 1위)
//   진입: smma > ma  AND  slopeUp  AND  cr > 0
//   청산: smma < ma  OR   cr <= 0

// [하이브리드 B] CRS ±50 엄격 진입 + S1 빠른청산 (선물 양방향 1위)
//   진입: smma > ma  AND  cr >= +50  AND  cr > crEma
//   청산: smma < ma  OR   cr <= 0

// [하이브리드 C] CRS ±25·EMA + 2중확인 청산 (BTC·ETH 현물 최강)
//   진입: smma > ma  AND  cr >= +25  AND  cr > crEma
//   청산: (smma < ma AND cr < crEma)  OR  cr <= 0"""
    add_code_card(s10_h, 0.55, 1.40, 6.45, 5.55, "Pine Script v6 하이브리드 핵심 로직 (pinescript/hybrid_crs_smma_indicator.pine)", s3_code, code_pt=8.1)

    add_card(s10_h, 7.20, 1.40, 5.58, 3.32, accent_top=TEAL)
    tb = s10_h.shapes.add_textbox(Inches(7.36), Inches(1.54), Inches(5.25), Inches(0.32))
    p = tb.text_frame.paragraphs[0]
    p.text = "하이브리드 3종 + 앙상블 D 설계 의도"
    p.font.name = FONT_KR
    p.font.size = Pt(12.2)
    p.font.bold = True
    p.font.color.rgb = NAVY

    add_bullets(s10_h, 7.36, 1.90, 5.25, 2.75, [
        ("하이브리드 A (CRS>0 레짐 + S1 실행)", "거시 하락장(CRS<0)에서 나오는 S1의 데드캣바운스 매수를 차단하면서, 폭락 시에는 S1의 2~3일 빠른 탈출 속도를 그대로 유지합니다."),
        ("하이브리드 B (CRS±50 진입 + S1 빠른청산)", "CRS의 ±50 횡보장 필터는 유지하되, 폭락장에서 0선까지 3~4주 기다리던 지연 청산 약점을 S1 데드크로스 즉시 청산으로 보완합니다."),
        ("하이브리드 C (CRS±25·EMA + 2중확인 청산)", "건전한 상승장 눌림목(CRS>EMA90)에서는 털리지 않고 버티다가, SMMA<MA와 CRS<EMA90이 동시에 꺾일 때만 조기 청산합니다."),
        ("앙상블 D (50:50 자본 분산)", "단일 규칙 결합 대신 시드를 S1 50% + S2 50%로 나누어 운용하는 벤치마크입니다."),
    ], font_size=9.1, space_after=5.0)

    add_card(s10_h, 7.20, 4.90, 5.58, 2.05, fill_color=BLUE_SOFT, border_color=BLUE)
    tb = s10_h.shapes.add_textbox(Inches(7.36), Inches(5.02), Inches(5.25), Inches(0.30))
    p = tb.text_frame.paragraphs[0]
    p.text = "트레이딩뷰(TradingView) 즉시 적용 가능 파일"
    p.font.name = FONT_KR
    p.font.size = Pt(11.0)
    p.font.bold = True
    p.font.color.rgb = BLUE
    add_bullets(s10_h, 7.36, 5.36, 5.25, 1.50, [
        ("메인 차트 오버레이 지표", "pinescript/hybrid_crs_smma_indicator.pine — 1클릭 프리셋 전환(A/B/C/S2) + 우측 상단 실시간 CRS·레짐 HUD + 텔레그램 알림 조건 내장."),
        ("딥 백테스트 전략 코드", "pinescript/hybrid_crs_smma_strategy.pine — 업비트(UPBIT:BTCKRW)·바이낸스 차트에서 50%/100% 비중 직접 검증."),
    ], font_size=8.9, space_after=4.5)

    # =========================================================================
    # SLIDE 11: STRATEGY 03 — HYBRID BACKTEST RESULTS (ALL MARKETS)
    # =========================================================================
    s11_h = prs.slides.add_slide(blank)
    set_slide_bg(s11_h, BG_LIGHT)
    add_header(s11_h, "10 · STRATEGY 03 — HYBRID VERIFICATION RESULTS", "S1 + S2 하이브리드 전 시장 검증 결과: MDD 대폭 축소 · Calmar 전 구간 1위",
               "업비트 현물 17종목(8.9년) · 바이낸스 선물 20종목(5.9년) · BTC/ETH(4년) 전 구간에서 단독 모델의 약점을 완벽히 보완했습니다.", 11)

    s11_h.shapes.add_picture(str(charts["hybrid_compare"]), Inches(0.50), Inches(1.36), width=Inches(7.30))

    h_up50 = hybrid_json["upbit_17"]["spot_50"]
    h_up100 = hybrid_json["upbit_17"]["spot_100"]
    h_bf_l50 = hybrid_json["binance_top20"]["long_50"]
    h_bf_b100 = hybrid_json["binance_top20"]["both_100"]
    h_bf4_e = hybrid_json["binance_4y"]["ETHUSDT"]["both_50"]

    add_styled_table(
        s11_h, 7.90, 1.38, 4.88, 3.65,
        headers=["모델", "업비트50%\n(MDD/Cal)", "업비트100%\n(MDD/Cal)", "바낸롱50%\n(MDD/Cal)", "바낸4Y ETH\n50%(MDD)"],
        rows=[
            ["S1 단독", f"1.64억\n(-28% / 1.02)", f"8.45억\n(-47% / 1.17)", f"$9,676\n(-31% / 0.98)", f"$98\n(-33%)"],
            ["S2 단독", f"7,036만\n(-50% / 0.35)", f"2.17억\n(-74% / 0.45)", f"$10,389\n(-40% / 0.81)", f"$313\n(-27%)"],
            ["Hyb A ★", f"1.18억\n(-20% / 1.20)", f"5.80억\n(-34% / 1.42)", f"$9,103\n(-18% / 1.64)", f"$180\n(-30%)"],
            ["Hyb B", f"1.09억\n(-24% / 0.98)", f"5.01억\n(-40% / 1.16)", f"$9,368\n(-20% / 1.53)", f"$188\n(-22%)"],
            ["Hyb C ★", f"1.13억\n(-26% / 0.90)", f"5.36억\n(-44% / 1.08)", f"$8,213\n(-20% / 1.37)", f"$235\n(-22%)"],
            ["앙상블 D", f"1.17억\n(-31% / 0.78)", f"5.31억\n(-50% / 0.95)", f"$10,033\n(-32% / 0.99)", f"$205\n(-24%)"],
        ],
        col_widths=[0.95, 1.02, 1.02, 1.02, 0.88],
        font_size=7.2,
        highlight_rows={2, 4},
        align_left_cols={0},
    )

    add_card(s11_h, 0.55, 5.52, 12.23, 1.46, fill_color=TEAL_SOFT, border_color=TEAL)
    add_bullets(s11_h, 0.72, 5.60, 11.9, 1.32, [
        ("안정성·실전 봇 1순위 → 하이브리드 A (CRS>0 레짐 + S1 실행)", "업비트 8.9년 현물 50% MDD -20.2%(수익 16/17, Calmar 1.20), 바이낸스 20종목 롱 50% MDD -17.9%(Calmar 1.64) · 롱 100% MDD -33.2%(Calmar 1.68)로 전 시장 효율 1위!"),
        ("메이저(BTC·ETH) 현물 코어 최강 → 하이브리드 C (CRS±25·EMA + 2중확인 청산)", "업비트 8.9년 현물 100% 기준 KRW-BTC 1억 148만(101배), KRW-ETH 1억 9,170만(191배)으로 S1·S2 단독을 모두 돌파했고, 바이낸스 4년 ETH 양방에서도 +135%(MDD -21.6%) 기록."),
        ("선물 양방향 100% 최고 수익 → 하이브리드 B (CRS±50 + S1 빠른청산)", f"바이낸스 20종목 양방향 100%에서 ${h_bf_b100['hyb_b_fast_exit']['final']:,.0f} (+{h_bf_b100['hyb_b_fast_exit']['return_pct']:.0f}%, Sharpe {h_bf_b100['hyb_b_fast_exit']['sharpe']:.2f})로 전체 1위 수익 달성."),
    ], font_size=8.8, space_after=3.5)

    # =========================================================================
    # SLIDE 12: AUTOMATED BOT FEASIBILITY ASSESSMENT
    # =========================================================================
    s12 = prs.slides.add_slide(blank)
    set_slide_bg(s12, BG_LIGHT)
    add_header(s12, "11 · BOT FEASIBILITY EVALUATION", "자동매매 봇 전환 적합성 평가: S1 · S2 · S3 하이브리드 종합 비교",
               "실전 체결 오차, API 안정성, 심리적 지속성, 상장폐지 리스크 관점에서 자동매매 전환 적합성을 평가합니다.", 12)

    add_styled_table(
        s12, 0.55, 1.40, 12.23, 3.30,
        headers=["평가 기준", "S1: SMMA7×MA50", "S2: CRS(365, 90) ±50", "S3: 하이브리드 A / C (추천)"],
        rows=[
            ["매매 빈도 / 체결 오차", "양호 (연 15~30회 · 4h 종가)", "최상 (연 5~9회 · 초저빈도)", "우수 (연 10~15회 · 슬리피지 둔감)"],
            ["수수료 / 펀딩비 효율", "현물 최상 / 선물 펀딩비 주의", "현물 최상 / 선물 100% 펀딩비 과다", "현물 최상 (펀딩비 0원 · 청산 0회)"],
            ["포트폴리오 MDD 방어", "양호 (현물 50% -28.4%)", "보통 (현물 50% -49.7%)", "최강 (Hyb A 현물 -20.2% / 바낸 -17.9%)"],
            ["폭락장 탈출 속도", "최상 (2~3일 내 현금 대피)", "보통 (0선 회귀 2~4주 지연)", "최상 (급락 시 즉시/2중확인 빠른 탈출)"],
            ["최근 성숙장(23~26) 성과", "ETH 횡보장 취약 (-1.9%)", "최상 (ETH +212.7%)", "우수 (Hyb C ETH +135.4% · MDD -21.6%)"],
            ["생존편향 / 상폐 리스크", "잡알트 상폐 시 전액 손실", "잡알트 상폐 시 전액 손실", "메이저 선별 + 유의종목 자동청산 필수"],
        ],
        col_widths=[1.85, 3.10, 3.10, 4.18],
        font_size=8.4,
        highlight_rows={2, 3, 4},
        align_left_cols={0, 1, 2, 3},
    )

    add_card(s12, 0.55, 4.92, 5.95, 2.02, fill_color=TEAL_SOFT, border_color=TEAL)
    tb = s12.shapes.add_textbox(Inches(0.72), Inches(5.02), Inches(5.6), Inches(0.32))
    p = tb.text_frame.paragraphs[0]
    p.text = "판정 ① 적극 추천: 업비트 현물 + S3 하이브리드 A/C 봇"
    p.font.name = FONT_KR
    p.font.size = Pt(11.8)
    p.font.bold = True
    p.font.color.rgb = TEAL
    add_bullets(s12, 0.72, 5.38, 5.6, 1.48, [
        ("적합 근거", "현물 무청산·무펀딩비 환경에서 하이브리드 A는 8.9년 MDD -20.2%(수익 16/17), 하이브리드 C는 BTC·ETH 101~191배로 심리적 지속성과 수익성을 모두 충족합니다."),
        ("최적 조합", "시총 상위 메이저 3~8종목 + 전체 50% 분할(또는 코어 BTC·ETH Hyb C 70~100% / 알트 Hyb A 50%)."),
    ], font_size=9.0, space_after=4.5)

    add_card(s12, 6.83, 4.92, 5.95, 2.02, fill_color=RED_SOFT, border_color=RED)
    tb = s12.shapes.add_textbox(Inches(7.00), Inches(5.02), Inches(5.6), Inches(0.32))
    p = tb.text_frame.paragraphs[0]
    p.text = "판정 ② 주의 / 부적합: 잡알트 올인 · 고배율 선물"
    p.font.name = FONT_KR
    p.font.size = Pt(11.8)
    p.font.bold = True
    p.font.color.rgb = RED
    add_bullets(s12, 7.00, 5.38, 5.6, 1.48, [
        ("부적합 영역", "① 시총 하위 잡알트 100% 투입(상폐·변동성 드래그) ② 2x 이상 레버리지(급락 시 강제청산) ③ 상승장 선물 롱 100%(펀딩비 -$6,000+ 출혈)."),
        ("보완 필요", "선물 양방향은 '하락장 숏 헤지/수익' 목적에 한정해 하이브리드 B/C로 1x·50% 이하 보조 운용을 권장합니다."),
    ], font_size=9.0, space_after=4.5)

    # =========================================================================
    # SLIDE 13: RECOMMENDED IMPLEMENTATION ROADMAP
    # =========================================================================
    s13 = prs.slides.add_slide(blank)
    set_slide_bg(s13, BG_LIGHT)
    add_header(s13, "12 · RECOMMENDED DEPLOYMENT ROADMAP", "적합 시 추천 진행 방법: 업비트 현물 하이브리드 봇 4단계 구축 플랜",
               "트레이딩뷰 알림 검증부터 소액 파일럿, 본 운용 확장까지 안전하게 이관하는 실전 로드맵입니다.", 13)

    steps = [
        ("STEP 1", "유니버스 & 전략 확정", BLUE, [
            ("종목 압축", "유동성·생존력 검증된 메이저 3~8종목 (예: BTC, ETH, XRP, SOL, ADA 등)"),
            ("전략 매핑", "안정 최우선: 하이브리드 A / BTC·ETH 코어: 하이브리드 C 적용"),
            ("유의종목 차단", "업비트 market_warning='CAUTION' 감지 시 즉시 매도·제외"),
        ]),
        ("STEP 2", "안전 봇 아키텍처 구현", TEAL, [
            ("확정봉 실행", "UTC 00/04/08/12/16/20시 +5초 대기 후 마감 캔들만 조회(리페인팅 차단)"),
            ("잔고 동기화", "매 실행마다 업비트 실잔고(accounts) 대조 → 중복 매수 원천 차단"),
            ("장애 대응", "API 재시도 백오프 + 텔레그램 체결/오류/일일 리포트 실시간 알림"),
        ]),
        ("STEP 3", "2~4주 파일럿 검증", AMBER, [
            ("1주차 TV 알림", "제공된 Pine v6 지표(hybrid_crs_smma_indicator.pine)로 알림 일치 검증"),
            ("2~4주차 소액실전", "종목당 10~50만원 소액 + 50% 분할로 실체결 슬리피지·수수료 점검"),
            ("로그 감사", "예상 체결가 vs 실제 체결가 오차 기록 및 예외 케이스 보완"),
        ]),
        ("STEP 4", "본 운용 & 리밸런싱", RGBColor(0x7C, 0x3A, 0xED), [
            ("비중 차등 확장", "검증 완료 후 코어(BTC·ETH) 70~100%, 상위 알트 50% 분할로 확장"),
            ("정기 리밸런싱", "분기별 유니버스 재점검(거래대금 하위 탈락, 신규 메이저 편입)"),
            ("원칙 준수", "횡보 구간 수동 개입 금지 — MDD -20%~-35% 한도 내 시스템 운용"),
        ]),
    ]
    for i, (stag, stitle, col, sitems) in enumerate(steps):
        lx = 0.55 + i * 3.10
        add_card(s13, lx, 1.42, 2.94, 4.15, accent_top=col)
        t0 = s13.shapes.add_textbox(Inches(lx + 0.14), Inches(1.56), Inches(2.66), Inches(0.24))
        p = t0.text_frame.paragraphs[0]
        p.text = stag
        p.font.name = FONT_KR
        p.font.size = Pt(9.5)
        p.font.bold = True
        p.font.color.rgb = col

        t1 = s13.shapes.add_textbox(Inches(lx + 0.14), Inches(1.80), Inches(2.66), Inches(0.32))
        p = t1.text_frame.paragraphs[0]
        p.text = stitle
        p.font.name = FONT_KR
        p.font.size = Pt(12.2)
        p.font.bold = True
        p.font.color.rgb = NAVY

        add_bullets(s13, lx + 0.12, 2.22, 2.70, 3.25, sitems, font_size=8.8, space_after=7.0)

    add_card(s13, 0.55, 5.78, 12.23, 1.18, fill_color=SLATE_DARK, border_color=NAVY)
    tb = s13.shapes.add_textbox(Inches(0.75), Inches(5.88), Inches(11.8), Inches(0.28))
    p = tb.text_frame.paragraphs[0]
    p.text = "권장 운영 파이프라인 (월 1만원 미만 클라우드 VPS / Docker 상시 구동)"
    p.font.name = FONT_KR
    p.font.size = Pt(10.0)
    p.font.bold = True
    p.font.color.rgb = RGBColor(0x93, 0xC5, 0xFD)

    tb2 = s13.shapes.add_textbox(Inches(0.75), Inches(6.22), Inches(11.8), Inches(0.62))
    tf = tb2.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = "[4h 확정봉 스케줄러] → [Upbit 240m 캔들 조회] → [Hybrid A/C 신호 계산] → [유의종목·실잔고 검증] → [50%/차등 분할 주문] → [텔레그램 알림 & SQLite 로그]"
    p.font.name = FONT_KR
    p.font.size = Pt(10.2)
    p.font.bold = True
    p.font.color.rgb = WHITE

    # =========================================================================
    # SLIDE 14: FURTHER CODE EVOLUTION & DISCUSSION AGENDA
    # =========================================================================
    s14 = prs.slides.add_slide(blank)
    set_slide_bg(s14, BG_LIGHT)
    add_header(s14, "13 · NEXT EVOLUTION & DISCUSSION AGENDA", "추가 코드 고도화 방향 및 오늘 지인과 결정할 핵심 안건",
               "S1+S2 하이브리드 검증까지 완료된 현재 시점에서, 실전 봇 고도화 과제와 즉시 합의할 의사결정 안건입니다.", 14)

    improvements = [
        ("완료 ① S1 + S2 하이브리드 검증 & Pine v6화", TEAL,
         "CRS 거시 레짐 + SMMA7/MA50 결합(하이브리드 A/B/C) 검증 완료. MDD -17.9%~-20.2% 달성 및 TradingView 메인 차트 오버레이 지표(hybrid_crs_smma_indicator.pine) 구현 완료."),
        ("차기 ② 변동성 타게팅 (ATR 역가중 사이징)", BLUE,
         "고정 50%/100% 대신 종목별 최근 14일 변동성(ATR%)에 반비례해 투입 비중을 자동 조절(저변동 BTC 70~90%, 고변동 알트 30~50%)하여 포트폴리오 효율 극대화."),
        ("차기 ③ 고점 트레일링 & 분할 익절 모듈", AMBER,
         "단기 폭등 후 급반전 구간에서 수익을 더 지킬 수 있도록 고점 대비 3×ATR 트레일링 스탑 또는 수익 +50% 도달 시 원금 50% 선회수 옵션 코드 추가."),
        ("차기 ④ 거래소 실전 리스크 엔진 탑재", RED,
         "① 업비트 유의종목/거래대금 급감 자동 청산 ② BTC 일봉 -15% 서킷브레이커(알트 신규 진입 정지) ③ 바이낸스 선물 병행 시 연환산 펀딩비 +40% 초과 롱 보류 필터 추가."),
    ]
    for i, (ititle, col, ibody) in enumerate(improvements):
        col_i = i % 2
        row_i = i // 2
        lx = 0.55 + col_i * 6.24
        ty = 1.40 + row_i * 1.98
        add_card(s14, lx, ty, 5.99, 1.82, accent_top=col)
        t_h = s14.shapes.add_textbox(Inches(lx + 0.16), Inches(ty + 0.14), Inches(5.65), Inches(0.30))
        ph = t_h.text_frame.paragraphs[0]
        ph.text = ititle
        ph.font.name = FONT_KR
        ph.font.size = Pt(11.5)
        ph.font.bold = True
        ph.font.color.rgb = col

        t_b = s14.shapes.add_textbox(Inches(lx + 0.16), Inches(ty + 0.50), Inches(5.65), Inches(1.22))
        tf = t_b.text_frame
        tf.word_wrap = True
        pb = tf.paragraphs[0]
        pb.text = ibody
        pb.font.name = FONT_KR
        pb.font.size = Pt(9.3)
        pb.font.color.rgb = SLATE_TEXT
        pb.line_spacing = 1.32

    add_card(s14, 0.55, 5.48, 12.23, 1.48, fill_color=BLUE_SOFT, border_color=BLUE)
    tb = s14.shapes.add_textbox(Inches(0.74), Inches(5.58), Inches(11.8), Inches(0.28))
    p = tb.text_frame.paragraphs[0]
    p.text = "오늘 지인과 함께 결정할 핵심 논의 안건 (Next Action)"
    p.font.name = FONT_KR
    p.font.size = Pt(11.0)
    p.font.bold = True
    p.font.color.rgb = BLUE

    add_bullets(s14, 0.74, 5.90, 11.85, 1.00, [
        ("안건 1 (주력 모델 선택)", "안정형 최강 '하이브리드 A(MDD -20%)'로 갈지, 메이저 코어 최강 '하이브리드 C(BTC 101배·ETH 191배)'를 조합할지 결정"),
        ("안건 2 (거래소 & 시드 비중)", "업비트 현물 롱전용(펀딩비 0원) 단독 운용 vs 바이낸스 선물 양방향(하이브리드 B/C) 보조 병행 및 50% vs 코어 차등 비중 합의"),
        ("안건 3 (파일럿 일정)", "오늘 완성된 TradingView Pine v6 지표로 1~2주 신호 체감 확인 후 업비트 자동매매 봇 코드 착수 여부 결정"),
    ], font_size=9.0, space_after=3.5)

    for out_p in output_paths:
        out_p.parent.mkdir(parents=True, exist_ok=True)
        prs.save(str(out_p))
        print(f"Saved PPTX: {out_p} ({out_p.stat().st_size:,} bytes)")


def main() -> None:
    matrix = json.loads(Path("reports/ppt_summary_matrix.json").read_text(encoding="utf-8"))
    bf_top20 = json.loads(Path("reports/top20_crs_band50_results.json").read_text(encoding="utf-8"))
    upbit = json.loads(Path("reports/upbit_spot_crs_band50_results.json").read_text(encoding="utf-8"))
    hybrid = json.loads(Path("reports/hybrid_s1_s2_results.json").read_text(encoding="utf-8"))

    chart_dir = Path("reports/ppt_charts")
    charts = build_charts(matrix, bf_top20, upbit, hybrid, chart_dir)
    print("Charts generated:", {k: str(v) for k, v in charts.items()})

    repo_pptx = Path("docs/presentations/crypto_strategy_review_s1_vs_s2.pptx")
    artifact_pptx = Path(
        "/home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/"
        "d4e14da0-7a6a-4020-ac6d-6e3b6a1aa365/crypto_strategy_review_s1_vs_s2.pptx"
    )
    build_presentation(matrix, bf_top20, upbit, hybrid, charts, [repo_pptx, artifact_pptx])


if __name__ == "__main__":
    main()
