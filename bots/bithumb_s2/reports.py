"""Performance report generator (Daily / Weekly / Monthly / Yearly / Cumulative)."""

from __future__ import annotations

from datetime import date, timedelta

from bots.bithumb_s2.storage import BotStorage, DailySnapshot


def _fmt_krw(value: float) -> str:
    return f"{value:,.0f}원"


def _fmt_pct(value: float) -> str:
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.2f}%"


def _equity_at_or_before(
    snapshots: list[DailySnapshot],
    target_date: str,
    fallback_equity: float,
) -> float:
    base = fallback_equity
    for snap in snapshots:
        if snap.date_kst <= target_date:
            base = snap.total_equity_krw
        else:
            break
    return base


def _period_return(current_equity: float, base_equity: float) -> float:
    if base_equity <= 0:
        return 0.0
    return ((current_equity / base_equity) - 1.0) * 100.0


def build_performance_report(
    storage: BotStorage,
    *,
    current_equity_krw: float,
    initial_capital_krw: float,
    today_kst: date,
    mode_tag: str,
    title: str = "수익률 리포트",
) -> str:
    """Build a Telegram-ready summary covering Daily / Weekly / Monthly / Yearly / Cumulative stats."""
    snapshots = storage.get_snapshots()
    trades = storage.get_trades()

    yesterday_str = (today_kst - timedelta(days=1)).isoformat()
    week_ago_str = (today_kst - timedelta(days=7)).isoformat()
    month_start_prev = (today_kst.replace(day=1) - timedelta(days=1)).isoformat()
    year_start_prev = date(today_kst.year - 1, 12, 31).isoformat()

    base_daily = _equity_at_or_before(snapshots, yesterday_str, initial_capital_krw)
    base_weekly = _equity_at_or_before(snapshots, week_ago_str, initial_capital_krw)
    base_monthly = _equity_at_or_before(snapshots, month_start_prev, initial_capital_krw)
    base_yearly = _equity_at_or_before(snapshots, year_start_prev, initial_capital_krw)

    daily_ret = _period_return(current_equity_krw, base_daily)
    weekly_ret = _period_return(current_equity_krw, base_weekly)
    monthly_ret = _period_return(current_equity_krw, base_monthly)
    yearly_ret = _period_return(current_equity_krw, base_yearly)
    cum_ret = _period_return(current_equity_krw, initial_capital_krw)

    peak = max([initial_capital_krw, current_equity_krw] + [s.peak_equity_krw for s in snapshots])
    cur_dd = ((current_equity_krw / peak) - 1.0) * 100.0 if peak > 0 else 0.0
    mdd = min([cur_dd] + [s.drawdown_pct for s in snapshots])

    sells = [t for t in trades if t["side"] == "SELL" and t["realized_pnl_krw"] is not None]
    wins = sum(1 for t in sells if float(t["realized_pnl_krw"]) > 0)
    win_rate = (wins / len(sells) * 100.0) if sells else 0.0
    total_fee = sum(float(t["fee_krw"] or 0.0) for t in trades)

    lines = [
        f"[{mode_tag}] {title} ({today_kst.isoformat()} KST)",
        "────────────────────",
        f"• 초기 원금: {_fmt_krw(initial_capital_krw)}",
        f"• 현재 평가: {_fmt_krw(current_equity_krw)} ({_fmt_pct(cum_ret)})",
        f"• 손익 금액: {_fmt_krw(current_equity_krw - initial_capital_krw)}",
        "────────────────────",
        f"• 일간(1D): {_fmt_pct(daily_ret)}",
        f"• 주간(7D): {_fmt_pct(weekly_ret)}",
        f"• 월간(MTD): {_fmt_pct(monthly_ret)}",
        f"• 연간(YTD): {_fmt_pct(yearly_ret)}",
        f"• 누적(Total): {_fmt_pct(cum_ret)}",
        "────────────────────",
        f"• 현재 낙폭(DD): {cur_dd:.2f}% | 최대낙폭(MDD): {mdd:.2f}%",
        f"• 총 거래: {len(trades)}건 (청산 {len(sells)}건, 승률 {win_rate:.1f}%)",
        f"• 누적 수수료: {_fmt_krw(total_fee)}",
    ]
    return "\n".join(lines)
