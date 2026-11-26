"""Unit tests for Binance Vision CSV parsing and funding alignment."""

from __future__ import annotations

import pytest

from binance_lab.data.binance_vision import (
    align_funding_to_klines,
    parse_funding_csv,
    parse_klines_csv,
)

SAMPLE_KLINES_WITH_HEADER = """open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore
1790812800000,83576.80,83612.60,83370.00,83460.00,3123.991,1790816399999,260745534.20,90382,1456.66,121574727.72,0
1790816400000,83460.10,83660.80,83436.30,83472.40,2397.463,1790819999999,200269059.43,73727,1204.69,100633360.29,0
1790841600000,83472.30,83629.30,83360.00,83446.30,2724.971,1790845199999,227426889.04,73098,1257.32,104939981.96,0
"""

SAMPLE_KLINES_NO_HEADER = "\n".join(SAMPLE_KLINES_WITH_HEADER.strip().splitlines()[1:])

SAMPLE_FUNDING = """calc_time,funding_interval_hours,last_funding_rate
1790812800001,8,0.00007981
1790841600005,8,0.00004568
"""


def test_parse_klines_with_and_without_header() -> None:
    df1 = parse_klines_csv(SAMPLE_KLINES_WITH_HEADER)
    df2 = parse_klines_csv(SAMPLE_KLINES_NO_HEADER)
    assert len(df1) == 3
    assert len(df2) == 3
    assert df1["close"].tolist() == pytest.approx(df2["close"].tolist())
    assert df1["open_time"].iloc[0] == df2["open_time"].iloc[0]


def test_align_funding_handles_millisecond_offset() -> None:
    klines = parse_klines_csv(SAMPLE_KLINES_WITH_HEADER)
    funding = parse_funding_csv(SAMPLE_FUNDING)
    merged = align_funding_to_klines(klines, funding)

    # Bar 0 contains 1790812800001, bar 1 has none, bar 2 contains 1790841600005
    assert merged["funding_rate"].iloc[0] == pytest.approx(0.00007981)
    assert merged["funding_rate"].iloc[1] == pytest.approx(0.0)
    assert merged["funding_rate"].iloc[2] == pytest.approx(0.00004568)


def test_align_funding_sums_multiple_settlements_in_daily_bar() -> None:
    # Single 24h bar spanning both funding events
    daily_csv = (
        "open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore\n"
        "1790812800000,83576.80,84000.00,83000.00,83446.30,10000.0,1790899199999,835000000.0,100000,5000.0,417500000.0,0\n"
    )
    klines = parse_klines_csv(daily_csv)
    funding = parse_funding_csv(SAMPLE_FUNDING)
    merged = align_funding_to_klines(klines, funding)
    assert merged["funding_rate"].iloc[0] == pytest.approx(0.00007981 + 0.00004568)
