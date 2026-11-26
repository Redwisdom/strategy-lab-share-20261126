"""Inject compact verified JSON payload from top20_crs_band50_results.json into the interactive HTML report."""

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
    p_idx = _sample_indices(len(raw["dates_daily"]), 240)
    c_idx = _sample_indices(len(raw["dates_coin"]), 150)

    coin_curves: dict[str, dict[str, list[float]]] = {}
    for row in raw["modes"]["both"]["coins"]:
        sym = row["symbol"]
        b_eq = raw["modes"]["both"]["coin_series"][sym]["eq"]
        l_eq = raw["modes"]["long_only"]["coin_series"][sym]["eq"]
        bh_eq = raw["modes"]["both"]["coin_series"][sym]["bh"]
        coin_curves[sym] = {
            "both": [round(b_eq[i], 1) for i in c_idx],
            "long": [round(l_eq[i], 1) for i in c_idx],
            "bh": [round(bh_eq[i], 1) for i in c_idx],
        }

    return {
        "meta": raw["meta"],
        "dates_port": [raw["dates_daily"][i] for i in p_idx],
        "port_both": [round(raw["modes"]["both"]["portfolio_curve"]["eq"][i], 2) for i in p_idx],
        "port_long": [round(raw["modes"]["long_only"]["portfolio_curve"]["eq"][i], 2) for i in p_idx],
        "port_bh": [round(raw["bh_portfolio"]["eq"][i], 2) for i in p_idx],
        "dates_coin": [raw["dates_coin"][i] for i in c_idx],
        "coin_curves": coin_curves,
        "bh_portfolio": {
            "stats": raw["bh_portfolio"]["stats"],
            "yearly": raw["bh_portfolio"]["yearly"],
        },
        "modes": {
            mode_key: {
                "summary": raw["modes"][mode_key]["summary"],
                "coins": raw["modes"][mode_key]["coins"],
            }
            for mode_key in ("both", "long_only")
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Inject compact Top-20 CRS JSON into HTML report.")
    parser.add_argument("--json", default="reports/top20_crs_band50_results.json")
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
