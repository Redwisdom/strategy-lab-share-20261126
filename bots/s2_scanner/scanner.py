"""Multi-market 4h S2 + Hybrid C Watchlist Scanner & Unified Telegram Formatter."""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from bots.bithumb_s2.strategy import (
    S2SignalSnapshot,
    evaluate_hybrid_c_long_only,
    evaluate_s2_long_only,
)
from bots.bithumb_s2.telegram_bot import TelegramNotifier
from bots.s2_scanner.fetchers import (
    Binance4hFetcher,
    Bithumb4hFetcher,
    Upbit4hFetcher,
    Yahoo4hFetcher,
)
from bots.s2_scanner.watchlist import WatchItem, load_watchlists

logger = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")

GROUP_LABELS = {
    "crypto": "업빗 4h",
    "kr": "한국 주식 4h",
    "us": "미국 주식 4h",
    "all": "전 시장 4h",
}

MARKET_SHORT_LABELS = {
    "us": "미주",
    "kr": "국주",
    "crypto": "업빗",
}

STRATEGY_HEADERS = {
    "both": "S2+HybC 스캐너",
    "s2": "S2 스캐너",
    "hybrid_c": "HybC 스캐너",
}

_FRIENDLY_NAME_OVERRIDES = {
    "^KS11": "코스피",
    "^KQ11": "코스닥",
    "DX-Y.NYB": "달러인덱스",
    "KRW=X": "원달러환율",
}

_CORP_SUFFIX_RE = re.compile(
    r",?\s*\b("
    r"Inc\.?|Incorporated|Corporation|Corp\.?|Company|Co\.?|Ltd\.?|Limited|"
    r"PLC|P\.L\.C\.|LLC|L\.L\.C\.|S\.A\.|N\.V\.|Holdings?|Group|Technologies|"
    r"Technology|Platforms?|Systems?|International|Industries|Enterprises?|"
    r"Networks?|Global|Solutions?|Therapeutics?|Pharmaceuticals?|"
    r"Semiconductors?|Communications?|Devices?|Energy|Financial|Services?"
    r")\b\.?",
    flags=re.IGNORECASE,
)


@dataclass
class ScanHit:
    item: WatchItem
    display_name: str
    status: str  # OK | WARMUP | SKIPPED | ERROR
    s2_snap: S2SignalSnapshot | None = None
    hybc_snap: S2SignalSnapshot | None = None
    bar_count: int = 0
    error: str = ""

    @property
    def primary_snap(self) -> S2SignalSnapshot | None:
        return self.s2_snap or self.hybc_snap


def _fmt_price(item: WatchItem, price: float) -> str:
    """Format price with explicit currency/unit symbol."""
    if item.api_symbol in ("^KS11", "^KQ11", "DX-Y.NYB"):
        return f"{price:,.2f}pt"
    if item.api_symbol == "KRW=X":
        return f"{price:,.2f}원"
    if item.source in ("upbit", "bithumb", "yahoo_kr"):
        if price >= 1000:
            return f"{price:,.0f}원"
        if price >= 1:
            return f"{price:,.2f}원"
        return f"{price:.4f}원"
    if item.source == "yahoo_nse":
        return f"₹{price:,.2f}"
    return f"${price:,.2f}"


def _short_ticker(item: WatchItem) -> str:
    if item.api_symbol == "^KS11":
        return "KOSPI"
    if item.api_symbol == "^KQ11":
        return "KOSDAQ"
    if item.api_symbol == "DX-Y.NYB":
        return "DXY"
    if item.api_symbol == "KRW=X":
        return "USDKRW"
    if item.source in ("upbit", "bithumb"):
        return item.api_symbol.replace("KRW-", "")
    if item.source == "yahoo_nse":
        return item.ticker
    return item.api_symbol


def _short_name(hit: ScanHit, ticker: str) -> str:
    if hit.item.api_symbol in _FRIENDLY_NAME_OVERRIDES:
        return _FRIENDLY_NAME_OVERRIDES[hit.item.api_symbol]
    raw = (hit.display_name or "").strip()
    if not raw or raw.upper() == ticker.upper():
        return ""
    # Korean names (KRX / Upbit) are already compact
    if hit.item.source in ("yahoo_kr", "upbit", "bithumb"):
        return raw
    # Strip verbose US corporate suffixes / ETF boilerplate for mobile readability
    cleaned = _CORP_SUFFIX_RE.sub("", raw)
    cleaned = re.sub(r"\s*[-,]\s*$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-")
    if not cleaned or cleaned.upper() == ticker.upper():
        return ""
    if len(cleaned) > 14:
        words = cleaned.split()
        out = words[0]
        for w in words[1:]:
            if len(out) + 1 + len(w) <= 14:
                out = f"{out} {w}"
            else:
                break
        cleaned = out[:14].rstrip()
    return cleaned


def _strategy_badge(s2_flag: bool, hybc_flag: bool, strategy_mode: str) -> str:
    if strategy_mode == "s2":
        return "[S2]"
    if strategy_mode == "hybrid_c":
        return "[HybC]"
    if s2_flag and hybc_flag:
        return "[S2+C]"
    if s2_flag:
        return "[S2]"
    if hybc_flag:
        return "[HybC]"
    return ""


def _fmt_row_html(
    hit: ScanHit,
    *,
    s2_flag: bool,
    hybc_flag: bool,
    strategy_mode: str,
    suffix: str = "",
) -> str:
    """Format a compact 1-line Telegram HTML row: 전략 · 시장 · 종목명 티커 · 현재가."""
    snap = hit.primary_snap
    assert snap is not None
    badge = _strategy_badge(s2_flag, hybc_flag, strategy_mode)
    market_tag = MARKET_SHORT_LABELS.get(hit.item.group, hit.item.group)
    ticker = _short_ticker(hit.item)
    name = _short_name(hit, ticker)
    price_str = _fmt_price(hit.item, snap.close_price)

    # Telegram renders <b><code>TICKER</code></b> in bold accented color (blue/navy tint) + tap-to-copy
    ticker_html = f"<b><code>{html.escape(ticker)}</code></b>"
    if name:
        asset_html = f"{html.escape(name)} {ticker_html}"
    else:
        asset_html = ticker_html

    tail = f" {html.escape(suffix)}" if suffix else ""
    return f"• <b>{html.escape(badge)}</b> {market_tag} | {asset_html} | {html.escape(price_str)}{tail}"


def scan_items(
    items: list[WatchItem],
    *,
    strategy_mode: str = "both",
    crs_length: int = 365,
    crs_ema_length: int = 90,
    s2_entry_band: float = 50.0,
    hybc_entry_band: float = 25.0,
    exit_level: float = 0.0,
    krx_cache_path: str | Path = "watchlists/krx_symbol_map.json",
    save_krx_cache: bool = False,
) -> list[ScanHit]:
    """Fetch 4h candles once per symbol and evaluate S2 and/or Hybrid C."""
    if strategy_mode not in ("both", "s2", "hybrid_c"):
        raise ValueError(f"Unsupported strategy_mode: {strategy_mode}")

    upbit = Upbit4hFetcher()
    bithumb = Bithumb4hFetcher()
    binance = Binance4hFetcher()
    yahoo = Yahoo4hFetcher(krx_cache_path=krx_cache_path)

    upbit_active: dict[str, str] | None = None
    if any(it.source == "upbit" for it in items):
        try:
            upbit_active = upbit.get_active_markets()
        except Exception as exc:
            logger.warning("Failed to prefetch Upbit active markets: %s", exc)
            upbit_active = None

    min_bars = crs_length + crs_ema_length + 2
    hits: list[ScanHit] = []

    for idx, item in enumerate(items, 1):
        display_name = ""
        try:
            if item.source == "upbit":
                if upbit_active is not None and item.api_symbol not in upbit_active:
                    hits.append(ScanHit(item=item, display_name="", status="SKIPPED", error="미상장/거래종료"))
                    continue
                display_name = (upbit_active or {}).get(item.api_symbol, "")
                df = upbit.get_4h_candles(item.api_symbol, count=600)
            elif item.source == "bithumb":
                df = bithumb.get_4h_candles(item.api_symbol, count=600)
            elif item.source == "binance":
                df = binance.get_4h_candles(item.api_symbol, count=600)
            else:
                df, display_name = yahoo.get_4h_candles(item.api_symbol, item.source)

            bar_count = len(df)
            if bar_count < min_bars:
                hits.append(
                    ScanHit(
                        item=item,
                        display_name=display_name,
                        status="WARMUP",
                        bar_count=bar_count,
                    )
                )
                continue

            s2_snap = (
                evaluate_s2_long_only(
                    item.api_symbol,
                    df,
                    crs_length=crs_length,
                    crs_ema_length=crs_ema_length,
                    entry_band=s2_entry_band,
                    exit_level=exit_level,
                )
                if strategy_mode in ("both", "s2")
                else None
            )
            hybc_snap = (
                evaluate_hybrid_c_long_only(
                    item.api_symbol,
                    df,
                    crs_length=crs_length,
                    crs_ema_length=crs_ema_length,
                    entry_band=hybc_entry_band,
                    exit_level=exit_level,
                )
                if strategy_mode in ("both", "hybrid_c")
                else None
            )

            hits.append(
                ScanHit(
                    item=item,
                    display_name=display_name,
                    status="OK",
                    s2_snap=s2_snap,
                    hybc_snap=hybc_snap,
                    bar_count=bar_count,
                )
            )
        except Exception as exc:
            logger.warning("[%d/%d] %s failed: %s", idx, len(items), item.raw, exc)
            hits.append(ScanHit(item=item, display_name=display_name, status="ERROR", error=str(exc)))

    if save_krx_cache:
        yahoo.save_krx_cache()

    return hits


def chunk_telegram_message(text: str, max_len: int = 3800) -> list[str]:
    """Split a long Telegram report along line boundaries without breaking HTML tags."""
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    buf: list[str] = []
    cur_len = 0
    for line in text.splitlines():
        add_len = len(line) + 1
        if cur_len + add_len > max_len and buf:
            chunks.append("\n".join(buf))
            buf = [line]
            cur_len = len(line)
        else:
            buf.append(line)
            cur_len += add_len
    if buf:
        chunks.append("\n".join(buf))
    return chunks


MARKET_GROUP_ORDER = {
    "kr": 0,
    "us": 1,
    "crypto": 2,
}

MARKET_SECTION_HEADERS = {
    "kr": "🇰🇷 국주",
    "us": "🇺🇸 미주",
    "crypto": "🪙 업빗",
}


def _append_grouped_rows(
    lines: list[str],
    entries: list[tuple[ScanHit, bool, bool]],
    *,
    strategy_mode: str,
    reverse_crs: bool = True,
    with_crs_suffix: bool = False,
    max_items: int | None = None,
    force_subheaders: bool = False,
) -> None:
    """Sort entries by (국주 -> 미주 -> 코인, CRS) and visually group by market."""
    ordered = sorted(
        entries,
        key=lambda t: (
            MARKET_GROUP_ORDER.get(t[0].item.group, 99),
            -(t[0].primary_snap.crs) if reverse_crs else t[0].primary_snap.crs,  # type: ignore[union-attr]
        ),
    )
    if max_items is not None:
        ordered = ordered[:max_items]

    present_groups: list[str] = []
    for h, _, _ in ordered:
        if h.item.group not in present_groups:
            present_groups.append(h.item.group)

    show_subheaders = force_subheaders or len(present_groups) > 1
    for g in present_groups:
        g_entries = [t for t in ordered if t[0].item.group == g]
        if show_subheaders:
            g_title = MARKET_SECTION_HEADERS.get(g, g)
            lines.append(f"<b>{g_title} ({len(g_entries)})</b>")
        for h, s2_f, hc_f in g_entries:
            assert h.primary_snap is not None
            suffix = f"(CRS {h.primary_snap.crs:.0f})" if with_crs_suffix else ""
            lines.append(
                _fmt_row_html(
                    h,
                    s2_flag=s2_f,
                    hybc_flag=hc_f,
                    strategy_mode=strategy_mode,
                    suffix=suffix,
                )
            )


def format_scan_messages(
    hits: list[ScanHit],
    *,
    group: str,
    strategy_mode: str = "both",
    now_kst: datetime | None = None,
    include_long_summary: bool = False,
    max_near_items: int = 10,
) -> list[str]:
    """Format unified S2 + Hybrid C scan results into compact Telegram HTML messages."""
    ts_kst = (now_kst or datetime.now(KST)).strftime("%m/%d %H:%M KST")
    label = GROUP_LABELS.get(group, group)
    header_tag = STRATEGY_HEADERS.get(strategy_mode, "S2+HybC 스캐너")

    evaluated = [h for h in hits if h.status == "OK" and h.primary_snap is not None]

    new_entries: list[tuple[ScanHit, bool, bool]] = []
    exits: list[tuple[ScanHit, bool, bool]] = []
    near_entries: list[tuple[ScanHit, bool, bool]] = []
    near_exits: list[tuple[ScanHit, bool, bool]] = []
    active_longs: list[tuple[ScanHit, bool, bool]] = []

    for h in evaluated:
        s2 = h.s2_snap
        hc = h.hybc_snap

        s2_new = bool(s2 and s2.is_new_long)
        hc_new = bool(hc and hc.is_new_long)
        if s2_new or hc_new:
            new_entries.append((h, s2_new, hc_new))

        s2_exit = bool(s2 and s2.is_exit_long)
        hc_exit = bool(hc and hc.is_exit_long)
        if s2_exit or hc_exit:
            exits.append((h, s2_exit, hc_exit))

        s2_near_buy = bool(s2 and s2.state == 0 and 45.0 <= s2.crs < 50.0 and s2.crs > s2.crs_ema)
        hc_near_buy = bool(
            hc
            and hc.state == 0
            and hc.smma is not None
            and hc.ma is not None
            and hc.smma > hc.ma
            and 20.0 <= hc.crs < 25.0
            and hc.crs > hc.crs_ema
        )
        if (s2_near_buy or hc_near_buy) and not (s2_new or hc_new):
            near_entries.append((h, s2_near_buy, hc_near_buy))

        s2_near_exit = bool(s2 and s2.state == 1 and s2.crs <= 10.0)
        hc_near_exit = bool(hc and hc.state == 1 and hc.crs <= 10.0)
        if (s2_near_exit or hc_near_exit) and not (s2_exit or hc_exit):
            near_exits.append((h, s2_near_exit, hc_near_exit))

        s2_hold = bool(s2 and s2.state == 1)
        hc_hold = bool(hc and hc.state == 1)
        if s2_hold or hc_hold:
            active_longs.append((h, s2_hold, hc_hold))

    has_actionable = bool(new_entries or exits or near_entries or near_exits)
    if not has_actionable and not include_long_summary:
        return []

    s2_long_cnt = sum(1 for _, s2_h, _ in active_longs if s2_h)
    hc_long_cnt = sum(1 for _, _, hc_h in active_longs if hc_h)
    if strategy_mode == "both":
        stat_line = f"{len(evaluated)}종목 분석 · 보유 S2:{s2_long_cnt} / HybC:{hc_long_cnt}"
    elif strategy_mode == "s2":
        stat_line = f"{len(evaluated)}종목 분석 · 보유 {s2_long_cnt}"
    else:
        stat_line = f"{len(evaluated)}종목 분석 · 보유 {hc_long_cnt}"

    lines: list[str] = [
        f"<b>[{html.escape(header_tag)}] {html.escape(label)}</b> ({ts_kst})",
        stat_line,
        "──────────────",
    ]

    force_sub = group == "all"

    if new_entries:
        lines.append(f"<b>🟢 신규 매수 ({len(new_entries)})</b>")
        _append_grouped_rows(
            lines,
            new_entries,
            strategy_mode=strategy_mode,
            reverse_crs=True,
            force_subheaders=force_sub,
        )
    else:
        lines.append("🟢 신규 매수: 없음")

    if exits:
        lines.append(f"\n<b>🔴 매도 추천 ({len(exits)})</b>")
        _append_grouped_rows(
            lines,
            exits,
            strategy_mode=strategy_mode,
            reverse_crs=False,
            force_subheaders=force_sub,
        )
    else:
        lines.append("🔴 매도 추천: 없음")

    if near_entries:
        shown_cnt = min(len(near_entries), max_near_items)
        extra = f" 외 {len(near_entries) - shown_cnt}" if len(near_entries) > shown_cnt else ""
        lines.append(f"\n<b>🟡 매수 준비 ({len(near_entries)}{extra})</b>")
        _append_grouped_rows(
            lines,
            near_entries,
            strategy_mode=strategy_mode,
            reverse_crs=True,
            with_crs_suffix=True,
            max_items=max_near_items,
            force_subheaders=force_sub,
        )

    if near_exits:
        shown_cnt = min(len(near_exits), max_near_items)
        extra = f" 외 {len(near_exits) - shown_cnt}" if len(near_exits) > shown_cnt else ""
        lines.append(f"\n<b>🟠 매도 임박 ({len(near_exits)}{extra})</b>")
        _append_grouped_rows(
            lines,
            near_exits,
            strategy_mode=strategy_mode,
            reverse_crs=False,
            with_crs_suffix=True,
            max_items=max_near_items,
            force_subheaders=force_sub,
        )

    if include_long_summary:
        lines.append(f"\n<b>📊 보유 사이클 ({len(active_longs)})</b>")
        if not active_longs:
            lines.append("• 없음 (현금 대기)")
        else:
            _append_grouped_rows(
                lines,
                active_longs,
                strategy_mode=strategy_mode,
                reverse_crs=True,
                force_subheaders=force_sub,
            )

    return chunk_telegram_message("\n".join(lines))


def run_scanner(
    *,
    watchlists_dir: str | Path = "watchlists",
    group: str = "all",
    strategy_mode: str = "both",
    telegram_bot_token: str = "",
    telegram_chat_id: str = "",
    include_long_summary: bool = False,
    always_notify: bool = False,
    dry_run: bool = False,
    limit: int | None = None,
    save_krx_cache: bool = False,
) -> list[ScanHit]:
    items = load_watchlists(watchlists_dir, group=group)
    if limit is not None and limit > 0:
        items = items[:limit]

    logger.info("Starting 4h scan: group=%s, strategy=%s, symbols=%d", group, strategy_mode, len(items))
    hits = scan_items(items, strategy_mode=strategy_mode, save_krx_cache=save_krx_cache)
    messages = format_scan_messages(
        hits,
        group=group,
        strategy_mode=strategy_mode,
        include_long_summary=include_long_summary or always_notify,
    )

    if not messages and always_notify:
        ts_kst = datetime.now(KST).strftime("%m/%d %H:%M KST")
        header_tag = STRATEGY_HEADERS.get(strategy_mode, "S2+HybC 스캐너")
        messages = [
            f"<b>[{html.escape(header_tag)}] {html.escape(GROUP_LABELS.get(group, group))}</b> ({ts_kst})\n신규 진입·청산 변동 없음"
        ]

    if dry_run or not (telegram_bot_token and telegram_chat_id):
        for msg in messages:
            print(msg)
            print("-" * 40)
        if not messages:
            print(f"[{strategy_mode}] {group}: 신규 신호 변동 없음 (evaluated={sum(1 for h in hits if h.status == 'OK')})")
    else:
        notifier = TelegramNotifier(telegram_bot_token, telegram_chat_id)
        for msg in messages:
            ok = notifier.send(msg, parse_mode="HTML")
            if not ok:
                logger.error("Failed to send Telegram scanner message")

    return hits
