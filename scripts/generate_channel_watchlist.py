"""Generate Telegram-channel-ready watchlist announcement (KR / US / Upbit)."""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path

from bots.s2_scanner.fetchers import Upbit4hFetcher
from bots.s2_scanner.watchlist import load_watchlists

FRIENDLY_KR: dict[str, tuple[str, str]] = {
    "^KS11": ("코스피", "KOSPI"),
    "^KQ11": ("코스닥", "KOSDAQ"),
    "DX-Y.NYB": ("달러인덱스", "DXY"),
    "KRW=X": ("원달러환율", "USDKRW"),
}

US_SECTION_RENAME: dict[str, str] = {
    "주식": "빅테크·반도체·성장주",
    "양자테마": "양자컴퓨팅",
    "로봇": "로봇·헬스케어",
    "항공우주": "항공우주",
    "원전 & 에너지": "원전·에너지",
    "펀드": "ETF·펀드",
    "사장님 추천 미주": "기타 관심주",
}

CORP_RE = re.compile(
    r",?\s*\b("
    r"Inc\.?|Incorporated|Corporation|Corp\.?|Company|Co\.?|Ltd\.?|Limited|"
    r"PLC|P\.L\.C\.|LLC|L\.L\.C\.|S\.A\.|N\.V\.|Holdings?|Group|"
    r"Technologies|Technology|Platforms?"
    r")\b\.?",
    flags=re.IGNORECASE,
)


def _clean_us_name(raw: str, sym: str) -> str:
    s = CORP_RE.sub("", raw or "").strip(" ,.-")
    s = re.sub(r"\s+", " ", s).strip(" ,.-")
    if not s or s.upper() == sym.upper():
        return ""
    return s


def _fetch_us_name(yahoo_symbol: str) -> str:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(yahoo_symbol, safe='')}?interval=1d&range=5d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        meta = data["chart"]["result"][0]["meta"]
        return str(meta.get("shortName") or meta.get("longName") or yahoo_symbol)
    except Exception:
        return yahoo_symbol


def build_notice_markdown(watchlists_dir: Path = Path("watchlists")) -> str:
    kr_cache = json.loads((watchlists_dir / "krx_symbol_map.json").read_text(encoding="utf-8"))
    up_map = Upbit4hFetcher().get_active_markets()

    kr_items = load_watchlists(watchlists_dir, group="kr")
    us_items = load_watchlists(watchlists_dir, group="us")
    up_items = [it for it in load_watchlists(watchlists_dir, group="crypto") if it.api_symbol in up_map]

    # 1. KR
    kr_groups: OrderedDict[str, list[str]] = OrderedDict()
    for it in kr_items:
        sec = it.section or "지수·매크로"
        if it.api_symbol in FRIENDLY_KR:
            name, tk = FRIENDLY_KR[it.api_symbol]
        else:
            name = kr_cache.get(it.api_symbol, {}).get("name", it.api_symbol)
            tk = it.api_symbol
        kr_groups.setdefault(sec, []).append(f"{name}({tk})")

    kr_lines = [f"🇰🇷 국주 스캔 대상 ({len(kr_items)}종목)", "──────────────"]
    for sec, arr in kr_groups.items():
        kr_lines.append(f"▪ {sec} ({len(arr)})")
        kr_lines.append(", ".join(arr))
        kr_lines.append("")
    kr_block = "\n".join(kr_lines).strip()

    # 2. US
    us_groups: OrderedDict[str, list[str]] = OrderedDict()
    for it in us_items:
        sec = US_SECTION_RENAME.get(it.section, it.section or "기타")
        tk = it.ticker if it.source == "yahoo_nse" else it.api_symbol
        raw_name = _fetch_us_name(it.api_symbol)
        cname = _clean_us_name(raw_name, tk)
        label = f"{cname}({tk})" if cname else tk
        us_groups.setdefault(sec, []).append(label)
        time.sleep(0.06)

    us_lines = [f"🇺🇸 미주 스캔 대상 ({len(us_items)}종목)", "──────────────"]
    for sec, arr in us_groups.items():
        us_lines.append(f"▪ {sec} ({len(arr)})")
        us_lines.append(", ".join(arr))
        us_lines.append("")
    us_block = "\n".join(us_lines).strip()

    # 3. Upbit (sorted by Korean name)
    up_pairs = sorted(
        [(up_map[it.api_symbol], it.api_symbol.replace("KRW-", "")) for it in up_items],
        key=lambda x: x[0],
    )
    up_labels = [f"{n}({t})" for n, t in up_pairs]
    up_block = (
        f"🪙 업빗 스캔 대상 ({len(up_labels)}종목, 가나다순)\n"
        f"──────────────\n"
        + ", ".join(up_labels)
    )

    total = len(kr_items) + len(us_items) + len(up_labels)
    fence = "```"
    md = "\n".join(
        [
            f"# 텔레그램 채널 공지용 마켓별 스캔 종목 리스트 (총 {total}종목)",
            "",
            "> 아래 각 시장별 블록은 텔레그램 1회 메시지 한도(4,096자) 이내로 맞춰 작성했습니다.",
            "> **국주 1건 · 미주 1건 · 업빗 1건** 그대로 복사해서 채널에 올리신 뒤 **상단 고정(Pin)** 해두시면 구독자분들이 한눈에 보실 수 있습니다.",
            "",
            "---",
            "",
            f"## 1. 🇰🇷 국주 ({len(kr_items)}종목) — 복사해서 텔레그램에 붙여넣기",
            "",
            f"{fence}text",
            kr_block,
            fence,
            "",
            "---",
            "",
            f"## 2. 🇺🇸 미주 ({len(us_items)}종목) — 복사해서 텔레그램에 붙여넣기",
            "",
            f"{fence}text",
            us_block,
            fence,
            "",
            "---",
            "",
            f"## 3. 🪙 업빗 ({len(up_labels)}종목) — 복사해서 텔레그램에 붙여넣기",
            "",
            f"{fence}text",
            up_block,
            fence,
            "",
        ]
    )
    return md


def main() -> int:
    md = build_notice_markdown()
    out_path = Path("docs/channel_watchlist_notice.md")
    out_path.write_text(md, encoding="utf-8")
    print(f"Wrote {out_path} ({len(md)} chars)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
