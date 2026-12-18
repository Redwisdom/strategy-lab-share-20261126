"""SQLite persistence layer for wallets, trades, daily snapshots, and bot metadata."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class WalletState:
    market: str
    initial_krw: float
    cash_krw: float
    coin_qty: float
    avg_entry_price: float
    position: int  # 0 = FLAT, 1 = LONG
    last_bar_ts: str


@dataclass
class DailySnapshot:
    date_kst: str
    total_equity_krw: float
    cash_krw: float
    btc_value_krw: float
    eth_value_krw: float
    daily_return_pct: float
    cum_return_pct: float
    peak_equity_krw: float
    drawdown_pct: float


class BotStorage:
    """Thread-safe SQLite store for Bithumb S2 bot bookkeeping."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS wallets (
                    market TEXT PRIMARY KEY,
                    initial_krw REAL NOT NULL,
                    cash_krw REAL NOT NULL,
                    coin_qty REAL NOT NULL DEFAULT 0.0,
                    avg_entry_price REAL NOT NULL DEFAULT 0.0,
                    position INTEGER NOT NULL DEFAULT 0,
                    last_bar_ts TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_utc TEXT NOT NULL,
                    date_kst TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    market TEXT NOT NULL,
                    side TEXT NOT NULL,
                    qty REAL NOT NULL,
                    price_krw REAL NOT NULL,
                    krw_amount REAL NOT NULL,
                    fee_krw REAL NOT NULL,
                    realized_pnl_krw REAL,
                    realized_pnl_pct REAL,
                    crs REAL,
                    crs_ema REAL,
                    order_uuid TEXT,
                    note TEXT
                );

                CREATE TABLE IF NOT EXISTS daily_snapshots (
                    date_kst TEXT PRIMARY KEY,
                    total_equity_krw REAL NOT NULL,
                    cash_krw REAL NOT NULL,
                    btc_value_krw REAL NOT NULL,
                    eth_value_krw REAL NOT NULL,
                    daily_return_pct REAL NOT NULL,
                    cum_return_pct REAL NOT NULL,
                    peak_equity_krw REAL NOT NULL,
                    drawdown_pct REAL NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS bot_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    # ------------------------------------------------------------------
    # Key-Value Metadata
    # ------------------------------------------------------------------
    def get_meta(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM bot_meta WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO bot_meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )

    def is_paused(self) -> bool:
        return self.get_meta("paused", "false").lower() == "true"

    def set_paused(self, paused: bool) -> None:
        self.set_meta("paused", "true" if paused else "false")

    # ------------------------------------------------------------------
    # Wallets
    # ------------------------------------------------------------------
    def ensure_wallets(self, markets: tuple[str, ...], weights: dict[str, float], initial_capital_krw: float) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            for market in markets:
                exists = self._conn.execute(
                    "SELECT 1 FROM wallets WHERE market = ?", (market,)
                ).fetchone()
                if not exists:
                    alloc = initial_capital_krw * weights[market]
                    self._conn.execute(
                        """
                        INSERT INTO wallets(market, initial_krw, cash_krw, coin_qty, avg_entry_price, position, last_bar_ts, updated_at)
                        VALUES (?, ?, ?, 0.0, 0.0, 0, '', ?)
                        """,
                        (market, alloc, alloc, now),
                    )
            if not self.get_meta("initial_capital_krw"):
                self.set_meta("initial_capital_krw", f"{initial_capital_krw:.2f}")

    def get_wallet(self, market: str) -> WalletState:
        with self._lock:
            row = self._conn.execute("SELECT * FROM wallets WHERE market = ?", (market,)).fetchone()
            if not row:
                raise KeyError(f"Wallet not initialized for {market}")
            return WalletState(
                market=row["market"],
                initial_krw=float(row["initial_krw"]),
                cash_krw=float(row["cash_krw"]),
                coin_qty=float(row["coin_qty"]),
                avg_entry_price=float(row["avg_entry_price"]),
                position=int(row["position"]),
                last_bar_ts=str(row["last_bar_ts"]),
            )

    def get_all_wallets(self) -> list[WalletState]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM wallets ORDER BY market").fetchall()
            return [
                WalletState(
                    market=r["market"],
                    initial_krw=float(r["initial_krw"]),
                    cash_krw=float(r["cash_krw"]),
                    coin_qty=float(r["coin_qty"]),
                    avg_entry_price=float(r["avg_entry_price"]),
                    position=int(r["position"]),
                    last_bar_ts=str(r["last_bar_ts"]),
                )
                for r in rows
            ]

    def update_wallet(
        self,
        market: str,
        *,
        cash_krw: float,
        coin_qty: float,
        avg_entry_price: float,
        position: int,
        last_bar_ts: str | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            if last_bar_ts is None:
                self._conn.execute(
                    """
                    UPDATE wallets
                    SET cash_krw = ?, coin_qty = ?, avg_entry_price = ?, position = ?, updated_at = ?
                    WHERE market = ?
                    """,
                    (cash_krw, coin_qty, avg_entry_price, position, now, market),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE wallets
                    SET cash_krw = ?, coin_qty = ?, avg_entry_price = ?, position = ?, last_bar_ts = ?, updated_at = ?
                    WHERE market = ?
                    """,
                    (cash_krw, coin_qty, avg_entry_price, position, last_bar_ts, now, market),
                )

    def mark_bar_processed(self, market: str, bar_ts: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE wallets SET last_bar_ts = ?, updated_at = ? WHERE market = ?",
                (bar_ts, now, market),
            )

    # ------------------------------------------------------------------
    # Trades
    # ------------------------------------------------------------------
    def record_trade(
        self,
        *,
        ts_utc: str,
        date_kst: str,
        mode: str,
        market: str,
        side: str,
        qty: float,
        price_krw: float,
        krw_amount: float,
        fee_krw: float,
        realized_pnl_krw: float | None = None,
        realized_pnl_pct: float | None = None,
        crs: float | None = None,
        crs_ema: float | None = None,
        order_uuid: str = "",
        note: str = "",
    ) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO trades(
                    ts_utc, date_kst, mode, market, side, qty, price_krw, krw_amount,
                    fee_krw, realized_pnl_krw, realized_pnl_pct, crs, crs_ema, order_uuid, note
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts_utc,
                    date_kst,
                    mode,
                    market,
                    side,
                    qty,
                    price_krw,
                    krw_amount,
                    fee_krw,
                    realized_pnl_krw,
                    realized_pnl_pct,
                    crs,
                    crs_ema,
                    order_uuid,
                    note,
                ),
            )
            return int(cur.lastrowid)

    def get_trades(self, since_date_kst: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if since_date_kst:
                rows = self._conn.execute(
                    "SELECT * FROM trades WHERE date_kst >= ? ORDER BY id ASC",
                    (since_date_kst,),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM trades ORDER BY id ASC").fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Daily Snapshots
    # ------------------------------------------------------------------
    def upsert_daily_snapshot(
        self,
        *,
        date_kst: str,
        total_equity_krw: float,
        cash_krw: float,
        btc_value_krw: float,
        eth_value_krw: float,
        initial_capital_krw: float,
    ) -> DailySnapshot:
        with self._lock, self._conn:
            prev_row = self._conn.execute(
                "SELECT total_equity_krw FROM daily_snapshots WHERE date_kst < ? ORDER BY date_kst DESC LIMIT 1",
                (date_kst,),
            ).fetchone()
            prev_equity = float(prev_row["total_equity_krw"]) if prev_row else initial_capital_krw

            peak_row = self._conn.execute(
                "SELECT MAX(peak_equity_krw) AS max_peak FROM daily_snapshots WHERE date_kst < ?",
                (date_kst,),
            ).fetchone()
            prev_peak = float(peak_row["max_peak"]) if (peak_row and peak_row["max_peak"] is not None) else initial_capital_krw
            peak_equity = max(prev_peak, initial_capital_krw, total_equity_krw)

            daily_ret = ((total_equity_krw / prev_equity) - 1.0) * 100.0 if prev_equity > 0 else 0.0
            cum_ret = ((total_equity_krw / initial_capital_krw) - 1.0) * 100.0 if initial_capital_krw > 0 else 0.0
            drawdown = ((total_equity_krw / peak_equity) - 1.0) * 100.0 if peak_equity > 0 else 0.0
            now = datetime.now(timezone.utc).isoformat()

            self._conn.execute(
                """
                INSERT INTO daily_snapshots(
                    date_kst, total_equity_krw, cash_krw, btc_value_krw, eth_value_krw,
                    daily_return_pct, cum_return_pct, peak_equity_krw, drawdown_pct, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(date_kst) DO UPDATE SET
                    total_equity_krw = excluded.total_equity_krw,
                    cash_krw = excluded.cash_krw,
                    btc_value_krw = excluded.btc_value_krw,
                    eth_value_krw = excluded.eth_value_krw,
                    daily_return_pct = excluded.daily_return_pct,
                    cum_return_pct = excluded.cum_return_pct,
                    peak_equity_krw = excluded.peak_equity_krw,
                    drawdown_pct = excluded.drawdown_pct,
                    created_at = excluded.created_at
                """,
                (
                    date_kst,
                    total_equity_krw,
                    cash_krw,
                    btc_value_krw,
                    eth_value_krw,
                    daily_ret,
                    cum_ret,
                    peak_equity,
                    drawdown,
                    now,
                ),
            )
            return DailySnapshot(
                date_kst=date_kst,
                total_equity_krw=total_equity_krw,
                cash_krw=cash_krw,
                btc_value_krw=btc_value_krw,
                eth_value_krw=eth_value_krw,
                daily_return_pct=daily_ret,
                cum_return_pct=cum_ret,
                peak_equity_krw=peak_equity,
                drawdown_pct=drawdown,
            )

    def get_snapshots(self) -> list[DailySnapshot]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM daily_snapshots ORDER BY date_kst ASC").fetchall()
            return [
                DailySnapshot(
                    date_kst=r["date_kst"],
                    total_equity_krw=float(r["total_equity_krw"]),
                    cash_krw=float(r["cash_krw"]),
                    btc_value_krw=float(r["btc_value_krw"]),
                    eth_value_krw=float(r["eth_value_krw"]),
                    daily_return_pct=float(r["daily_return_pct"]),
                    cum_return_pct=float(r["cum_return_pct"]),
                    peak_equity_krw=float(r["peak_equity_krw"]),
                    drawdown_pct=float(r["drawdown_pct"]),
                )
                for r in rows
            ]
