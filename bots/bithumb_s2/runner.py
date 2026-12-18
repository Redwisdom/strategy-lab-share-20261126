"""24/7 Bithumb S2 (CRS 365/90 ±50) Spot Automated Trading Runner."""

from __future__ import annotations

import logging
import signal
import time
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from bots.bithumb_s2.bithumb_api import BithumbAPIError, BithumbClient
from bots.bithumb_s2.config import BotConfig
from bots.bithumb_s2.reports import build_performance_report
from bots.bithumb_s2.storage import BotStorage, WalletState
from bots.bithumb_s2.strategy import S2SignalSnapshot, evaluate_s2_long_only
from bots.bithumb_s2.telegram_bot import TelegramNotifier

logger = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")


def _detect_public_ip(timeout: float = 5.0) -> str:
    try:
        with urllib.request.urlopen("https://api.ipify.org", timeout=timeout) as resp:
            return resp.read().decode("utf-8").strip()
    except Exception:
        return ""


class BithumbS2Runner:
    """Orchestrates 4h S2 signals, order execution, SQLite snapshots, and Telegram commands."""

    def __init__(
        self,
        config: BotConfig,
        *,
        client: BithumbClient | None = None,
        storage: BotStorage | None = None,
        notifier: TelegramNotifier | None = None,
    ) -> None:
        self.config = config
        self.client = client or BithumbClient(
            access_key=config.bithumb_access_key,
            secret_key=config.bithumb_secret_key,
        )
        self.storage = storage or BotStorage(config.db_path)
        self.notifier = notifier or TelegramNotifier(
            bot_token=config.telegram_bot_token,
            chat_id=config.telegram_chat_id,
        )
        self.storage.ensure_wallets(
            markets=config.markets,
            weights=config.weights,
            initial_capital_krw=config.initial_capital_krw,
        )
        self._stop_requested = False
        self._latest_signals: dict[str, S2SignalSnapshot] = {}
        self._last_ip_check_mono = 0.0
        self._last_candle_check_slot = ""

    @property
    def mode_tag(self) -> str:
        return "모의/DRY-RUN" if self.config.dry_run else "실전/LIVE"

    def request_stop(self, *_args: object) -> None:
        self._stop_requested = True

    # ------------------------------------------------------------------
    # Valuation Helpers
    # ------------------------------------------------------------------
    def _get_live_prices(self) -> dict[str, float]:
        try:
            return self.client.get_tickers(self.config.markets)
        except Exception as exc:
            logger.warning("Ticker fetch failed, falling back to cached close: %s", exc)
            return {
                m: self._latest_signals[m].close_price
                for m in self.config.markets
                if m in self._latest_signals
            }

    def compute_portfolio_valuation(self, prices: dict[str, float]) -> dict[str, float]:
        wallets = self.storage.get_all_wallets()
        total_cash = 0.0
        btc_val = 0.0
        eth_val = 0.0
        other_val = 0.0
        for w in wallets:
            total_cash += w.cash_krw
            px = prices.get(w.market, w.avg_entry_price)
            val = w.coin_qty * px
            if w.market == "KRW-BTC":
                btc_val += val
            elif w.market == "KRW-ETH":
                eth_val += val
            else:
                other_val += val
        total_equity = total_cash + btc_val + eth_val + other_val
        return {
            "total_equity_krw": total_equity,
            "cash_krw": total_cash,
            "btc_value_krw": btc_val,
            "eth_value_krw": eth_val,
        }

    # ------------------------------------------------------------------
    # Order Execution (Dry-Run & Live)
    # ------------------------------------------------------------------
    def _execute_buy(
        self,
        wallet: WalletState,
        snap: S2SignalSnapshot,
        live_price: float,
        reason: str,
    ) -> bool:
        spend_krw = wallet.cash_krw * self.config.order_alloc_ratio
        if spend_krw < self.config.min_order_krw:
            logger.warning(
                "%s BUY skipped: available spend %.0f KRW < min %.0f KRW",
                wallet.market,
                spend_krw,
                self.config.min_order_krw,
            )
            return False

        now_utc = datetime.now(timezone.utc)
        now_kst = now_utc.astimezone(KST)

        if self.config.dry_run:
            fill_price = live_price if live_price > 0 else snap.close_price
            fee_krw = spend_krw * self.config.fee_rate
            net_krw = spend_krw - fee_krw
            qty = net_krw / fill_price
            remaining_cash = max(0.0, wallet.cash_krw - spend_krw)
            order_uuid = f"DRY-BUY-{int(now_utc.timestamp())}"
        else:
            order = self.client.place_market_buy(wallet.market, spend_krw, fallback_price=live_price)
            fill_price = order.price
            qty = order.volume
            fee_krw = order.fee_krw or (order.krw_amount * self.config.fee_rate)
            remaining_cash = max(0.0, wallet.cash_krw - (order.krw_amount + fee_krw))
            order_uuid = order.uuid

        self.storage.update_wallet(
            wallet.market,
            cash_krw=remaining_cash,
            coin_qty=qty,
            avg_entry_price=fill_price,
            position=1,
            last_bar_ts=snap.bar_open_time_utc,
        )
        self.storage.record_trade(
            ts_utc=now_utc.isoformat(),
            date_kst=now_kst.date().isoformat(),
            mode="DRY_RUN" if self.config.dry_run else "LIVE",
            market=wallet.market,
            side="BUY",
            qty=qty,
            price_krw=fill_price,
            krw_amount=spend_krw,
            fee_krw=fee_krw,
            crs=snap.crs,
            crs_ema=snap.crs_ema,
            order_uuid=order_uuid,
            note=reason,
        )

        msg = (
            f"[{self.mode_tag}] 매수 체결 ({wallet.market})\n"
            f"• 사유: {reason}\n"
            f"• 체결가: {fill_price:,.0f}원\n"
            f"• 수량: {qty:.8f}\n"
            f"• 투입금: {spend_krw:,.0f}원 (수수료 {fee_krw:,.0f}원)\n"
            f"• CRS({self.config.crs_length}): {snap.crs:.2f} | EMA({self.config.crs_ema_length}): {snap.crs_ema:.2f}"
        )
        logger.info(msg.replace("\n", " | "))
        self.notifier.send(msg)
        return True

    def _execute_sell(
        self,
        wallet: WalletState,
        snap: S2SignalSnapshot | None,
        live_price: float,
        reason: str,
    ) -> bool:
        sell_qty = wallet.coin_qty
        if not self.config.dry_run:
            # Clamp to real exchange balance to avoid rounding/dust rejection
            coin_sym = wallet.market.split("-")[1]
            accounts = self.client.get_accounts()
            avail = accounts.get(coin_sym, {}).get("balance", 0.0)
            sell_qty = min(sell_qty, avail) if sell_qty > 0 else avail

        if sell_qty <= 0:
            self.storage.update_wallet(
                wallet.market,
                cash_krw=wallet.cash_krw,
                coin_qty=0.0,
                avg_entry_price=0.0,
                position=0,
                last_bar_ts=snap.bar_open_time_utc if snap else wallet.last_bar_ts,
            )
            return False

        now_utc = datetime.now(timezone.utc)
        now_kst = now_utc.astimezone(KST)
        cost_basis = wallet.avg_entry_price * sell_qty

        if self.config.dry_run:
            fill_price = live_price if live_price > 0 else (snap.close_price if snap else wallet.avg_entry_price)
            gross_krw = sell_qty * fill_price
            fee_krw = gross_krw * self.config.fee_rate
            proceeds_krw = gross_krw - fee_krw
            order_uuid = f"DRY-SELL-{int(now_utc.timestamp())}"
        else:
            order = self.client.place_market_sell(wallet.market, sell_qty, fallback_price=live_price)
            fill_price = order.price
            gross_krw = order.krw_amount
            fee_krw = order.fee_krw or (gross_krw * self.config.fee_rate)
            proceeds_krw = gross_krw - fee_krw
            order_uuid = order.uuid

        realized_pnl_krw = proceeds_krw - cost_basis
        realized_pnl_pct = ((fill_price / wallet.avg_entry_price) - 1.0) * 100.0 if wallet.avg_entry_price > 0 else 0.0
        new_cash = wallet.cash_krw + proceeds_krw

        self.storage.update_wallet(
            wallet.market,
            cash_krw=new_cash,
            coin_qty=0.0,
            avg_entry_price=0.0,
            position=0,
            last_bar_ts=snap.bar_open_time_utc if snap else wallet.last_bar_ts,
        )
        self.storage.record_trade(
            ts_utc=now_utc.isoformat(),
            date_kst=now_kst.date().isoformat(),
            mode="DRY_RUN" if self.config.dry_run else "LIVE",
            market=wallet.market,
            side="SELL",
            qty=sell_qty,
            price_krw=fill_price,
            krw_amount=gross_krw,
            fee_krw=fee_krw,
            realized_pnl_krw=realized_pnl_krw,
            realized_pnl_pct=realized_pnl_pct,
            crs=snap.crs if snap else None,
            crs_ema=snap.crs_ema if snap else None,
            order_uuid=order_uuid,
            note=reason,
        )

        sign = "+" if realized_pnl_krw >= 0 else ""
        crs_line = (
            f"\n• CRS({self.config.crs_length}): {snap.crs:.2f} | EMA({self.config.crs_ema_length}): {snap.crs_ema:.2f}"
            if snap
            else ""
        )
        msg = (
            f"[{self.mode_tag}] 매도(현금화) 체결 ({wallet.market})\n"
            f"• 사유: {reason}\n"
            f"• 체결가: {fill_price:,.0f}원 (진입가 {wallet.avg_entry_price:,.0f}원)\n"
            f"• 수량: {sell_qty:.8f}\n"
            f"• 실현손익: {sign}{realized_pnl_krw:,.0f}원 ({sign}{realized_pnl_pct:.2f}%)\n"
            f"• 회수 현금: {new_cash:,.0f}원 (수수료 {fee_krw:,.0f}원){crs_line}"
        )
        logger.info(msg.replace("\n", " | "))
        self.notifier.send(msg)
        return True

    # ------------------------------------------------------------------
    # Signal Evaluation Cycle
    # ------------------------------------------------------------------
    def evaluate_all_markets(self, *, is_startup: bool = False) -> dict[str, S2SignalSnapshot]:
        """Fetch latest closed 4h bars for each market and execute S2 transitions."""
        prices = self._get_live_prices()
        paused = self.storage.is_paused()
        snapshots: dict[str, S2SignalSnapshot] = {}

        for market in self.config.markets:
            try:
                df = self.client.get_candles(
                    market,
                    unit_minutes=self.config.candle_unit_minutes,
                    count=self.config.warmup_bars,
                    drop_unclosed=True,
                )
                snap = evaluate_s2_long_only(
                    market,
                    df,
                    crs_length=self.config.crs_length,
                    crs_ema_length=self.config.crs_ema_length,
                    entry_band=self.config.entry_band,
                    exit_level=self.config.exit_level,
                )
                snapshots[market] = snap
                self._latest_signals[market] = snap

                wallet = self.storage.get_wallet(market)
                is_first_run = wallet.last_bar_ts == ""
                if wallet.last_bar_ts == snap.bar_open_time_utc:
                    continue

                live_price = prices.get(market, snap.close_price)

                # Exit is ALWAYS honored even when paused
                if wallet.position == 1 and snap.state == 0:
                    self._execute_sell(wallet, snap, live_price, reason="S2 CRS 0선 이탈 청산")
                elif wallet.position == 0 and not paused:
                    if snap.is_new_long:
                        self._execute_buy(wallet, snap, live_price, reason="S2 CRS +50 돌파 신규 진입")
                    elif is_startup and is_first_run and self.config.enter_if_in_cycle and snap.state == 1:
                        self._execute_buy(wallet, snap, live_price, reason="초기 시작 시 롱 사이클 시장가 진입")
                    else:
                        self.storage.mark_bar_processed(market, snap.bar_open_time_utc)
                else:
                    self.storage.mark_bar_processed(market, snap.bar_open_time_utc)

            except Exception as exc:
                logger.exception("Error evaluating %s", market)
                self.notifier.send(f"[{self.mode_tag}] {market} 4h 봉 평가 오류: {exc}")

        return snapshots

    # ------------------------------------------------------------------
    # Scheduled Snapshots & Reports (09:05 KST)
    # ------------------------------------------------------------------
    def run_daily_snapshot_and_reports(self, now_kst: datetime) -> None:
        today_str = now_kst.date().isoformat()
        if self.storage.get_meta("last_daily_report_date") == today_str:
            return

        prices = self._get_live_prices()
        val = self.compute_portfolio_valuation(prices)
        self.storage.upsert_daily_snapshot(
            date_kst=today_str,
            total_equity_krw=val["total_equity_krw"],
            cash_krw=val["cash_krw"],
            btc_value_krw=val["btc_value_krw"],
            eth_value_krw=val["eth_value_krw"],
            initial_capital_krw=self.config.initial_capital_krw,
        )

        # Build scheduled title(s)
        tags = ["일간 리포트(생존신호)"]
        if now_kst.weekday() == 0:
            tags.append("주간")
        if now_kst.day == 1:
            tags.append("월간")
        if now_kst.month == 1 and now_kst.day == 1:
            tags.append("연간")
        title = " · ".join(tags)

        report_text = build_performance_report(
            self.storage,
            current_equity_krw=val["total_equity_krw"],
            initial_capital_krw=self.config.initial_capital_krw,
            today_kst=now_kst.date(),
            mode_tag=self.mode_tag,
            title=title,
        )
        self.notifier.send(report_text)
        self.storage.set_meta("last_daily_report_date", today_str)

    # ------------------------------------------------------------------
    # Telegram Remote Command Handlers
    # ------------------------------------------------------------------
    def handle_command(self, text: str) -> str:
        parts = text.strip().split()
        cmd = parts[0].split("@")[0].lower()

        if cmd == "/status":
            return self._build_status_message()

        if cmd == "/report":
            prices = self._get_live_prices()
            val = self.compute_portfolio_valuation(prices)
            now_kst = datetime.now(KST)
            return build_performance_report(
                self.storage,
                current_equity_krw=val["total_equity_krw"],
                initial_capital_krw=self.config.initial_capital_krw,
                today_kst=now_kst.date(),
                mode_tag=self.mode_tag,
                title="실시간 수익률 리포트",
            )

        if cmd == "/pause":
            self.storage.set_paused(True)
            return f"[{self.mode_tag}] 신규 진입을 일시정지했습니다. (기존 보유분의 0선 청산은 정상 작동)"

        if cmd == "/resume":
            self.storage.set_paused(False)
            return f"[{self.mode_tag}] 자동매매 신규 진입을 재개했습니다."

        if cmd == "/panic_sell":
            if len(parts) < 2 or parts[1].upper() != "CONFIRM":
                return (
                    f"[{self.mode_tag}] 보유 전량 즉시 시장가 청산을 실행하려면 아래 명령어를 입력하세요:\n"
                    "/panic_sell CONFIRM"
                )
            return self._execute_panic_sell()

        return (
            "지원 명령어:\n"
            "/status - 현재 포지션 및 CRS 상태\n"
            "/report - 일/주/월/연/누적 수익 리포트\n"
            "/pause - 신규 진입 일시정지\n"
            "/resume - 자동매매 재개\n"
            "/panic_sell CONFIRM - 보유 전량 즉시 청산"
        )

    def _build_status_message(self) -> str:
        prices = self._get_live_prices()
        val = self.compute_portfolio_valuation(prices)
        wallets = self.storage.get_all_wallets()
        paused_txt = "일시정지(PAUSED)" if self.storage.is_paused() else "정상 가동(RUNNING)"
        cum_ret = ((val["total_equity_krw"] / self.config.initial_capital_krw) - 1.0) * 100.0

        lines = [
            f"[{self.mode_tag}] 봇 상태: {paused_txt}",
            f"• 총 평가금액: {val['total_equity_krw']:,.0f}원 ({cum_ret:+.2f}%)",
            f"• 보유 현금: {val['cash_krw']:,.0f}원",
            "────────────────────",
        ]
        for w in wallets:
            px = prices.get(w.market, 0.0)
            snap = self._latest_signals.get(w.market)
            pos_txt = "보유(LONG)" if w.position == 1 else "현금대기(FLAT)"
            pnl_txt = ""
            if w.position == 1 and w.avg_entry_price > 0 and px > 0:
                pnl_pct = ((px / w.avg_entry_price) - 1.0) * 100.0
                pnl_txt = f" | 평가 {pnl_pct:+.2f}%"
            crs_txt = f"CRS {snap.crs:.1f} / EMA {snap.crs_ema:.1f}" if snap else "CRS 미조회"
            lines.append(
                f"• {w.market}: {pos_txt}{pnl_txt}\n"
                f"  현재가 {px:,.0f}원 | {crs_txt}"
            )
        return "\n".join(lines)

    def _execute_panic_sell(self) -> str:
        self.storage.set_paused(True)
        prices = self._get_live_prices()
        sold: list[str] = []
        for w in self.storage.get_all_wallets():
            if w.position == 1 or w.coin_qty > 0:
                px = prices.get(w.market, w.avg_entry_price)
                if self._execute_sell(w, self._latest_signals.get(w.market), px, reason="사용자 /panic_sell 긴급 청산"):
                    sold.append(w.market)
        if not sold:
            return f"[{self.mode_tag}] 보유 중인 코인이 없어 청산할 내역이 없습니다. (신규 진입 일시정지됨)"
        return f"[{self.mode_tag}] 긴급 전량 청산 완료: {', '.join(sold)} (신규 진입 일시정지됨)"

    # ------------------------------------------------------------------
    # External IP Monitor
    # ------------------------------------------------------------------
    def _check_public_ip_if_due(self) -> None:
        now_mono = time.monotonic()
        if now_mono - self._last_ip_check_mono < self.config.ip_check_interval_sec:
            return
        self._last_ip_check_mono = now_mono
        ip = _detect_public_ip()
        if not ip:
            return
        prev_ip = self.storage.get_meta("last_public_ip")
        if prev_ip and prev_ip != ip:
            self.notifier.send(
                f"[{self.mode_tag}] 경고: 서버 공인 IP 변경 감지!\n"
                f"• 이전 IP: {prev_ip}\n"
                f"• 현재 IP: {ip}\n"
                "빗썸 API 허용 IP를 즉시 확인하세요."
            )
        self.storage.set_meta("last_public_ip", ip)

    # ------------------------------------------------------------------
    # Main Loop
    # ------------------------------------------------------------------
    def _is_candle_check_due(self, now_kst: datetime) -> bool:
        """Bithumb 4h (240m) candles open/close on KST 00, 04, 08, 12, 16, 20."""
        unit_hours = max(1, self.config.candle_unit_minutes // 60)
        slot_hour = (now_kst.hour // unit_hours) * unit_hours
        slot_key = f"{now_kst.date().isoformat()}T{slot_hour:02d}KST"
        if slot_key == self._last_candle_check_slot:
            return False
        seconds_since_slot = (now_kst.hour - slot_hour) * 3600 + now_kst.minute * 60 + now_kst.second
        if seconds_since_slot >= self.config.candle_close_delay_sec:
            self._last_candle_check_slot = slot_key
            return True
        return False

    def run_forever(self) -> None:
        signal.signal(signal.SIGTERM, self.request_stop)
        signal.signal(signal.SIGINT, self.request_stop)

        pub_ip = _detect_public_ip()
        if pub_ip:
            self.storage.set_meta("last_public_ip", pub_ip)

        self.notifier.send(
            f"[{self.mode_tag}] 빗썸 S2 자동매매 봇 시작\n"
            f"• 종목: {', '.join(self.config.markets)} (4h, CRS {self.config.crs_length}/{self.config.crs_ema_length} ±{self.config.entry_band:.0f})\n"
            f"• 초기 시드: {self.config.initial_capital_krw:,.0f}원 | 진입비중 {self.config.order_alloc_ratio * 100:.1f}%\n"
            f"• 시작 시 롱사이클 즉시진입: {'ON' if self.config.enter_if_in_cycle else 'OFF'}\n"
            f"• 서버 IP: {pub_ip or '확인불가'}"
        )

        # Initial startup check
        self.evaluate_all_markets(is_startup=True)
        now_kst = datetime.now(KST)
        unit_hours = max(1, self.config.candle_unit_minutes // 60)
        slot_hour = (now_kst.hour // unit_hours) * unit_hours
        self._last_candle_check_slot = f"{now_kst.date().isoformat()}T{slot_hour:02d}KST"

        while not self._stop_requested:
            try:
                now_kst = datetime.now(KST)

                if self._is_candle_check_due(now_kst):
                    self.evaluate_all_markets(is_startup=False)

                if (
                    now_kst.hour == self.config.report_hour_kst
                    and now_kst.minute >= self.config.report_minute_kst
                ):
                    self.run_daily_snapshot_and_reports(now_kst)

                self.notifier.poll_commands(self.handle_command)
                self._check_public_ip_if_due()
            except BithumbAPIError as exc:
                logger.error("Bithumb API error in main loop: %s", exc)
            except Exception as exc:
                logger.exception("Unexpected error in main loop: %s", exc)

            time.sleep(self.config.poll_interval_sec)

        self.notifier.send(f"[{self.mode_tag}] 빗썸 S2 봇이 정상 종료되었습니다.")
        self.storage.close()
