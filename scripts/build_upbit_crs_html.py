"""Inject compact verified JSON payload from upbit_spot_crs_band50_results.json into the HTML report."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def _sample_indices(length: int, target: int) -> list[int]:
    if length <= target:
        return list(range(length))
    step = (length - 1) / float(target - 1)
    idxs = sorted({int(round(i * step)) for i in range(target)})
    if idxs[-1] != length - 1:
        idxs.append(length - 1)
    return idxs


def build_compact_payload(raw: dict) -> dict:
    p_idx = _sample_indices(len(raw["dates_daily"]), 260)
    c_idx = _sample_indices(len(raw["dates_coin"]), 160)

    coin_curves: dict[str, dict[str, list[float]]] = {}
    for row in raw["modes"]["spot_50"]["coins"]:
        sym = row["symbol"]
        c50 = raw["modes"]["spot_50"]["coin_series"][sym]["eq"]
        c100 = raw["modes"]["spot_100"]["coin_series"][sym]["eq"]
        bh = raw["modes"]["spot_50"]["coin_series"][sym]["bh"]
        coin_curves[sym] = {
            "c50": [round(c50[i], 1) for i in c_idx],
            "c100": [round(c100[i], 1) for i in c_idx],
            "bh": [round(bh[i], 1) for i in c_idx],
        }

    return {
        "meta": raw["meta"],
        "dates_port": [raw["dates_daily"][i] for i in p_idx],
        "port_50": [round(raw["modes"]["spot_50"]["portfolio_curve"]["eq_manwon"][i], 2) for i in p_idx],
        "port_100": [round(raw["modes"]["spot_100"]["portfolio_curve"]["eq_manwon"][i], 2) for i in p_idx],
        "port_bh": [round(raw["bh_portfolio"]["eq_manwon"][i], 2) for i in p_idx],
        "dates_coin": [raw["dates_coin"][i] for i in c_idx],
        "coin_curves": coin_curves,
        "bh_portfolio": {
            "stats": raw["bh_portfolio"]["stats"],
            "yearly": raw["bh_portfolio"]["yearly"],
        },
        "modes": {
            mk: {
                "summary": raw["modes"][mk]["summary"],
                "coins": raw["modes"][mk]["coins"],
            }
            for mk in ("spot_50", "spot_100")
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Inject compact Upbit Spot CRS JSON into HTML report.")
    parser.add_argument("--json", default="reports/upbit_spot_crs_band50_results.json")
    parser.add_argument("--template", required=True)
    parser.add_argument("--outputs", nargs="+", required=True)
    args = parser.parse_args()

    raw = json.loads(Path(args.json).read_text(encoding="utf-8"))
    compact = build_compact_payload(raw)
    json_str = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))

    template_text = Path(args.template).read_text(encoding="utf-8")
    placeholder = "__REPORT_DATA_PLACEHOLDER__"
    if placeholder not in template_text:
        raise RuntimeError(f"Placeholder {placeholder} not found in {args.template}")

    rendered = template_text.replace(placeholder, json_str, 1)
    for out_path in args.outputs:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(rendered, encoding="utf-8")
        print(f"Wrote {p} ({len(rendered):,} bytes)")


if __name__ == "__main__":
    main()
