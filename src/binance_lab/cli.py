"""Command-line interface for binance-strategy-lab."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from binance_lab.data import fetch_futures_dataset, load_local_csv
from binance_lab.engine import BacktestConfig, BacktestResult, FuturesBacktester
from binance_lab.report import generate_html_report
from binance_lab.strategies import get_strategy, list_strategies


def _parse_params(param_items: list[str] | None) -> dict[str, Any]:
    parsed: dict[str, Any] = {}
    if not param_items:
        return parsed
    for item in param_items:
        if "=" not in item:
            raise ValueError(f"Invalid --param '{item}'. Expected key=value format.")
        key, raw_val = item.split("=", 1)
        key = key.strip()
        raw_val = raw_val.strip()
        if raw_val.lower() in ("true", "false"):
            parsed[key] = raw_val.lower() == "true"
        else:
            try:
                parsed[key] = int(raw_val)
            except ValueError:
                try:
                    parsed[key] = float(raw_val)
                except ValueError:
                    parsed[key] = raw_val
    return parsed


def _add_common_backtest_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--symbol", default="BTCUSDT", help="Binance USD-M Futures symbol (default: BTCUSDT)")
    parser.add_argument("--interval", default="1h", help="Candle interval: 15m, 1h, 4h, 1d, ... (default: 1h)")
    parser.add_argument("--start", required=False, help="Start date YYYY-MM-DD (required unless --csv is used)")
    parser.add_argument("--end", required=False, help="End date YYYY-MM-DD (required unless --csv is used)")
    parser.add_argument("--csv", default=None, help="Optional local CSV path instead of fetching from Binance Vision")
    parser.add_argument("--cache-dir", default="data_cache", help="Directory for cached market data")
    parser.add_argument("--capital", type=float, default=10_000.0, help="Initial capital in USDT (default: 10000)")
    parser.add_argument("--leverage", type=float, default=3.0, help="Isolated margin leverage (default: 3.0)")
    parser.add_argument("--position-size", type=float, default=0.95, help="Fraction of wallet allocated per entry (0-1)")
    parser.add_argument("--taker-fee", type=float, default=0.0005, help="Taker fee rate (default: 0.0005 = 0.05%%)")
    parser.add_argument("--maker-fee", type=float, default=0.0002, help="Maker fee rate (default: 0.0002 = 0.02%%)")
    parser.add_argument("--use-maker", action="store_true", help="Use maker fee instead of taker fee")
    parser.add_argument("--slippage-bps", type=float, default=2.0, help="Slippage in basis points (default: 2.0)")
    parser.add_argument("--mmr", type=float, default=0.004, help="Maintenance margin rate (default: 0.004 = 0.4%%)")
    parser.add_argument("--no-funding", action="store_true", help="Disable historical funding rate settlements")
    parser.add_argument("--stop-loss", type=float, default=None, help="Optional stop-loss ratio (e.g. 0.02 = 2%%)")
    parser.add_argument("--take-profit", type=float, default=None, help="Optional take-profit ratio (e.g. 0.04 = 4%%)")
    parser.add_argument("--long-only", action="store_true", help="Disable short entries")
    parser.add_argument("--short-only", action="store_true", help="Disable long entries")
    parser.add_argument("--warmup-days", type=int, default=0, help="Extra prior days to fetch for indicator warmup before --start")
    parser.add_argument("--report", default=None, help="Output path for interactive HTML report")


def _build_config(args: argparse.Namespace) -> BacktestConfig:
    if args.long_only and args.short_only:
        raise ValueError("Cannot specify both --long-only and --short-only")
    return BacktestConfig(
        symbol=args.symbol.upper(),
        interval=args.interval,
        initial_capital=args.capital,
        leverage=args.leverage,
        position_size_pct=args.position_size,
        taker_fee=args.taker_fee,
        maker_fee=args.maker_fee,
        use_maker=args.use_maker,
        slippage_bps=args.slippage_bps,
        maintenance_margin_rate=args.mmr,
        enable_funding=not args.no_funding,
        stop_loss_pct=args.stop_loss,
        take_profit_pct=args.take_profit,
        allow_long=not args.short_only,
        allow_short=not args.long_only,
    )


def _load_data(args: argparse.Namespace):
    from datetime import datetime, timedelta

    if args.csv:
        return load_local_csv(args.csv), f"로컬 CSV 사용 ({args.csv})", None
    if not args.start or not args.end:
        raise ValueError("--start and --end are required unless --csv is provided")
    fetch_start = args.start
    eval_start = None
    if getattr(args, "warmup_days", 0) > 0:
        start_dt = datetime.strptime(args.start, "%Y-%m-%d").date()
        fetch_start = (start_dt - timedelta(days=args.warmup_days)).strftime("%Y-%m-%d")
        eval_start = args.start
    df, note = fetch_futures_dataset(
        symbol=args.symbol,
        interval=args.interval,
        start_date=fetch_start,
        end_date=args.end,
        cache_dir=args.cache_dir,
        include_funding=not args.no_funding,
    )
    return df, note, eval_start


def _print_result_summary(res: BacktestResult) -> None:
    m = res.metrics
    cfg = res.config
    print("=" * 72)
    print(f"Strategy : {res.strategy_name}  params={res.strategy_params}")
    print(
        f"Market   : {cfg.symbol} ({cfg.interval}) | "
        f"{res.data_start.strftime('%Y-%m-%d')} ~ {res.data_end.strftime('%Y-%m-%d')} "
        f"({len(res.equity_curve):,} bars)"
    )
    print(
        f"Futures  : {cfg.leverage}x Isolated | Fee={'Maker' if cfg.use_maker else 'Taker'} "
        f"{cfg.fee_rate * 100:.3f}% | Slippage={cfg.slippage_bps} bps | MMR={cfg.maintenance_margin_rate * 100:.2f}%"
    )
    if res.funding_coverage_note:
        print(f"Funding  : {res.funding_coverage_note}")
    print("-" * 72)
    print(f"Initial Capital   : ${m.initial_capital:,.2f}")
    print(f"Final Equity      : ${m.final_equity:,.2f}  ({m.total_return_pct:+.2f}% | B&H 1x: {m.buy_and_hold_return_pct:+.2f}%)")
    print(f"Net Profit        : ${m.net_profit:+,.2f}  (Gross: ${m.gross_trading_pnl:+,.2f} | Fees: -${m.total_fees:,.2f} | Funding: ${m.total_funding_pnl:+,.2f})")
    print(f"Max Drawdown      : -{m.max_drawdown_pct:.2f}% | Sharpe: {m.sharpe_ratio:.2f} | Sortino: {m.sortino_ratio:.2f}")
    pf_str = f"{m.profit_factor:.2f}" if m.profit_factor != float("inf") else "inf"
    print(
        f"Trades            : {m.total_trades} (Long {m.long_trades} / Short {m.short_trades}) | "
        f"Win Rate: {m.win_rate_pct:.1f}% | Profit Factor: {pf_str}"
    )
    print(f"Liquidations      : {m.liquidation_count} | Exposure: {m.exposure_pct:.1f}%")
    print("=" * 72)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="binance-lab",
        description="Binance USD-M Futures Strategy Backtesting Lab",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list-strategies", help="List available built-in strategies")

    fetch_p = sub.add_parser("fetch", help="Download and cache Binance USD-M Futures historical data")
    fetch_p.add_argument("--symbol", default="BTCUSDT")
    fetch_p.add_argument("--interval", default="1h")
    fetch_p.add_argument("--start", required=True)
    fetch_p.add_argument("--end", required=True)
    fetch_p.add_argument("--cache-dir", default="data_cache")
    fetch_p.add_argument("--no-funding", action="store_true")

    run_p = sub.add_parser("run", help="Run a single strategy backtest")
    run_p.add_argument("--strategy", required=True, help="Built-in strategy name or path to custom .py file")
    run_p.add_argument("--param", action="append", default=[], help="Strategy parameter override (key=value)")
    _add_common_backtest_args(run_p)

    cmp_p = sub.add_parser("compare", help="Compare multiple strategies on the same dataset and config")
    cmp_p.add_argument("--strategies", nargs="+", required=True, help="List of strategy names or custom .py paths")
    _add_common_backtest_args(cmp_p)

    args = parser.parse_args(argv)

    if args.command == "list-strategies":
        print("Built-in strategies:")
        for name, desc in list_strategies():
            print(f"  - {name:20s} : {desc}")
        return 0

    if args.command == "fetch":
        df, note = fetch_futures_dataset(
            symbol=args.symbol,
            interval=args.interval,
            start_date=args.start,
            end_date=args.end,
            cache_dir=args.cache_dir,
            include_funding=not args.no_funding,
        )
        print(f"Fetched {len(df):,} bars for {args.symbol.upper()} ({args.interval}). {note}")
        return 0

    if args.command == "run":
        cfg = _build_config(args)
        df, note, eval_start = _load_data(args)
        params = _parse_params(args.param)
        strategy = get_strategy(args.strategy, **params)
        res = FuturesBacktester(cfg).run(df, strategy, funding_coverage_note=note, eval_start=eval_start)
        _print_result_summary(res)

        report_path = args.report or f"reports/{cfg.symbol}_{cfg.interval}_{res.strategy_name}.html"
        saved = generate_html_report(res, report_path)
        print(f"Interactive HTML report saved to: {Path(saved).resolve()}")
        return 0

    if args.command == "compare":
        cfg = _build_config(args)
        df, note, eval_start = _load_data(args)
        bt = FuturesBacktester(cfg)
        results: list[BacktestResult] = []
        for s_ref in args.strategies:
            strat = get_strategy(s_ref)
            res = bt.run(df, strat, funding_coverage_note=note, eval_start=eval_start)
            _print_result_summary(res)
            results.append(res)

        report_path = args.report or f"reports/{cfg.symbol}_{cfg.interval}_comparison.html"
        saved = generate_html_report(
            results,
            report_path,
            title=f"Binance Futures Strategy Comparison — {cfg.symbol} ({cfg.interval}, {cfg.leverage}x)",
        )
        print(f"Interactive comparison report saved to: {Path(saved).resolve()}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
