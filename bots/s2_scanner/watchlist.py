"""TradingView Watchlist (.txt) parser and market symbol normalizer."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WatchItem:
    raw: str              # e.g. "NASDAQ:NVDA", "KRX:005930", "UPBIT:BTCKRW"
    exchange: str         # e.g. "NASDAQ", "KRX", "UPBIT"
    ticker: str           # e.g. "NVDA", "005930", "BTCKRW"
    group: str            # "crypto" | "kr" | "us"
    source: str           # "upbit" | "bithumb" | "binance" | "yahoo_kr" | "yahoo_us" | "yahoo_nse" | "yahoo_24h"
    api_symbol: str       # normalized API symbol (e.g. "KRW-BTC", "NVDA", "^KS11", "005930")
    section: str          # TradingView ###section label (empty if none)
    list_name: str        # source filename stem


_SPECIAL_YAHOO_MAP: dict[str, tuple[str, str, str]] = {
    # raw -> (group, source, yahoo_symbol)
    "KRX:KOSPI": ("kr", "yahoo_kr", "^KS11"),
    "KRX:KOSDAQ": ("kr", "yahoo_kr", "^KQ11"),
    "TVC:DXY": ("kr", "yahoo_24h", "DX-Y.NYB"),
    "PEPPERSTONE:USDKRW": ("kr", "yahoo_24h", "KRW=X"),
    "FX_IDC:USDKRW": ("kr", "yahoo_24h", "KRW=X"),
}


def _normalize_item(raw: str, section: str, list_name: str) -> WatchItem | None:
    token = raw.strip()
    if not token or token.startswith("###"):
        return None

    upper = token.upper()
    if upper in _SPECIAL_YAHOO_MAP:
        group, source, ysym = _SPECIAL_YAHOO_MAP[upper]
        ex, tk = upper.split(":", 1)
        return WatchItem(
            raw=upper,
            exchange=ex,
            ticker=tk,
            group=group,
            source=source,
            api_symbol=ysym,
            section=section,
            list_name=list_name,
        )

    if ":" in upper:
        exchange, ticker = upper.split(":", 1)
    else:
        exchange, ticker = "NASDAQ", upper

    # Crypto exchanges
    if exchange == "UPBIT":
        if ticker.endswith("KRW") and len(ticker) > 3:
            api_sym = f"KRW-{ticker[:-3]}"
        elif ticker.startswith("KRW-"):
            api_sym = ticker
        else:
            api_sym = f"KRW-{ticker}"
        return WatchItem(
            raw=upper,
            exchange=exchange,
            ticker=ticker,
            group="crypto",
            source="upbit",
            api_symbol=api_sym,
            section=section,
            list_name=list_name,
        )

    if exchange == "BITHUMB":
        if ticker.endswith("KRW") and len(ticker) > 3:
            api_sym = f"KRW-{ticker[:-3]}"
        elif ticker.startswith("KRW-"):
            api_sym = ticker
        else:
            api_sym = f"KRW-{ticker}"
        return WatchItem(
            raw=upper,
            exchange=exchange,
            ticker=ticker,
            group="crypto",
            source="bithumb",
            api_symbol=api_sym,
            section=section,
            list_name=list_name,
        )

    if exchange == "BINANCE":
        api_sym = ticker.replace(".P", "")
        return WatchItem(
            raw=upper,
            exchange=exchange,
            ticker=ticker,
            group="crypto",
            source="binance",
            api_symbol=api_sym,
            section=section,
            list_name=list_name,
        )

    # Korea stocks (KRX)
    if exchange == "KRX":
        return WatchItem(
            raw=upper,
            exchange=exchange,
            ticker=ticker,
            group="kr",
            source="yahoo_kr",
            api_symbol=ticker,  # resolved dynamically to .KS or .KQ
            section=section,
            list_name=list_name,
        )

    # India NSE (e.g., NSE:CEREBRAINT included in user's US watchlist)
    if exchange == "NSE":
        return WatchItem(
            raw=upper,
            exchange=exchange,
            ticker=ticker,
            group="us",
            source="yahoo_nse",
            api_symbol=f"{ticker}.NS",
            section=section,
            list_name=list_name,
        )

    # US equities / ETFs (NASDAQ, NYSE, AMEX, CAPITALCOM:SOXL, etc.)
    if exchange in ("NASDAQ", "NYSE", "AMEX", "ARCA", "BATS", "CAPITALCOM"):
        yahoo_ticker = ticker.replace(".", "-")
        return WatchItem(
            raw=upper,
            exchange=exchange,
            ticker=ticker,
            group="us",
            source="yahoo_us",
            api_symbol=yahoo_ticker,
            section=section,
            list_name=list_name,
        )

    return None


def parse_watchlist_file(path: str | Path) -> list[WatchItem]:
    """Parse a TradingView exported .txt watchlist preserving ###section labels."""
    p = Path(path)
    text = p.read_text(encoding="utf-8-sig")
    items: list[WatchItem] = []
    seen: set[str] = set()
    current_section = ""

    # TradingView exports comma-separated single line, but also support multi-line lists.
    for line in text.splitlines():
        for part in line.split(","):
            tok = part.strip()
            if not tok:
                continue
            if tok.startswith("###"):
                current_section = tok.lstrip("#").strip()
                continue
            item = _normalize_item(tok, current_section, p.stem)
            if item is None:
                continue
            key = f"{item.source}:{item.api_symbol}"
            if key in seen:
                continue
            seen.add(key)
            items.append(item)
    return items


def load_watchlists(watchlists_dir: str | Path = "watchlists", group: str = "all") -> list[WatchItem]:
    """Load all .txt watchlists from `watchlists_dir`, optionally filtered by group."""
    root = Path(watchlists_dir)
    if not root.exists():
        raise FileNotFoundError(f"Watchlists directory not found: {root}")

    all_items: list[WatchItem] = []
    seen: set[str] = set()
    for txt_file in sorted(root.glob("*.txt")):
        for item in parse_watchlist_file(txt_file):
            if group != "all" and item.group != group:
                continue
            key = f"{item.source}:{item.api_symbol}"
            if key in seen:
                continue
            seen.add(key)
            all_items.append(item)
    return all_items
