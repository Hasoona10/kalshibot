from __future__ import annotations

import logging
import time

from bot.brti_feed import BrtiFeed, brti_age_ms
from bot.config import Settings, load_settings, print_startup_summary, validate_settings
from bot.kalshi import KalshiService
from bot.markets import discover_tradeable_market, seconds_to_close
from bot.pnl import RiskTracker
from bot.strategy import check_price_moved, evaluate_trade_decision
from bot.trade_log import TradeLogger

logger = logging.getLogger(__name__)


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )


class BotRunner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.kalshi = KalshiService(settings)
        self.brti = BrtiFeed(settings)
        self.risk = RiskTracker(settings)
        self.trade_log = TradeLogger(settings.log_dir)

    def _startup_reconcile(self) -> None:
        if not self.settings.reconcile_positions_on_startup:
            return
        ok, reason = self.kalshi.reconcile_positions(self.risk.state.open_positions)
        if not ok:
            self.risk.halt_trading(f"reconcile failed on startup: {reason}")
        else:
            logger.info("Position reconcile OK")

    def _log_decision(
        self,
        market,
        brti,
        decision,
    ) -> None:
        record = {
            "ticker": market.ticker,
            "strike": market.strike,
            "brti_spot": brti.spot,
            "brti_avg_60s": brti.avg_60s,
            "brti_age_ms": brti_age_ms(brti),
            "data_source": brti.source,
            "live_trading": self.settings.live_trading,
            **decision.to_log_dict(),
        }
        self.trade_log.decision(record)
        logger.info(
            "Decision %s | %s | YES net %.3f NO net %.3f | %s",
            market.ticker,
            decision.skip_reason or "TRADE",
            decision.yes_net_edge,
            decision.no_net_edge,
            decision.detail,
        )

    def _check_settlements(self, balance_cents: int) -> None:
        """Detect closed positions and update loss streak / cooldowns."""
        to_remove: list[str] = []
        for ticker, info in list(self.risk.state.open_positions.items()):
            pos = self.kalshi.get_position_for_ticker(ticker)
            if pos != 0:
                continue
            market = self.kalshi.get_market(ticker)
            if market is None:
                continue
            from datetime import datetime, timezone

            if datetime.now(timezone.utc) < market.close_time:
                continue
            # P&L estimate from entry; exact settlement deferred to balance reconciliation
            side = info.get("side", "yes")
            contracts = int(info.get("contracts", 0))
            price = float(info.get("price", 0))
            cost_cents = int(contracts * price * 100)
            # Unknown outcome without market result — use 0 until manual reconciliation
            pnl_cents = 0
            self.risk.record_settlement(ticker, pnl_cents)
            self.trade_log.settlement(
                {
                    "ticker": ticker,
                    "side": side,
                    "contracts": contracts,
                    "entry_price": price,
                    "cost_cents": cost_cents,
                    "pnl_cents": pnl_cents,
                    "balance_cents": balance_cents,
                }
            )
            to_remove.append(ticker)
        for ticker in to_remove:
            logger.info("Settled position recorded for %s", ticker)

    def run_once(self) -> None:
        balance_cents = self.kalshi.get_balance_cents()
        self.risk.sync_periods(balance_cents)
        self._check_settlements(balance_cents)
        self.risk.log_status(balance_cents)

        if self.risk.is_halted:
            logger.warning("Trading halted: %s", self.risk.halt_reason)
            return

        market = discover_tradeable_market(self.kalshi, self.settings)
        if market is None:
            logger.info("No active KXBTC15M window — waiting for next 15m market")
            return

        remaining = seconds_to_close(market)
        logger.info(
            "Market: %s | strike $%s | %.0fs to close",
            market.ticker,
            f"{market.strike:,.2f}",
            remaining,
        )

        if market.ticker in self.risk.traded_tickers:
            logger.info("Already entered %s — holding to settlement", market.ticker)
            return

        position = self.kalshi.get_position_for_ticker(market.ticker)
        if position != 0:
            logger.info("Open position (%d) in %s — holding", position, market.ticker)
            self.risk.mark_traded(market.ticker)
            return

        brti = self.brti.get()
        if brti.source == "BRTI":
            brti = type(brti)(
                spot=brti.spot,
                avg_60s=brti.avg_60s,
                close_avg_15m=brti.close_avg_15m,
                source=brti.source,
                updated_at_ms=brti.updated_at_ms,
                sample_count=brti.sample_count,
                ws_connected=self.brti.ws_connected,
            )

        book = self.kalshi.get_orderbook(market.ticker)
        decision = evaluate_trade_decision(market, brti, book, self.settings)
        self._log_decision(market, brti, decision)

        if not decision.should_trade:
            return

        ok, risk_reason = self.risk.can_enter(balance_cents)
        if not ok:
            logger.warning("Risk block: %s", risk_reason)
            return

        if decision.entry_price is None or decision.selected_side is None:
            return

        client_order_id = self.risk.make_client_order_id(market.ticker, decision.selected_side)

        if self.settings.live_trading:
            refreshed = self.kalshi.get_orderbook(market.ticker)
            if refreshed.age_ms > self.settings.max_orderbook_age_ms:
                logger.info("Skip: SKIP_STALE_ORDERBOOK on refresh")
                return
            price_ok, move_reason = check_price_moved(
                decision.entry_price,
                refreshed,
                decision.selected_side,
                self.settings.max_price_move_during_decision,
            )
            if not price_ok:
                logger.info("Skip: %s", move_reason)
                return
            current_ask = refreshed.yes_ask if decision.selected_side == "yes" else refreshed.no_ask
            entry_price = float(current_ask) if current_ask else decision.entry_price
        else:
            entry_price = decision.entry_price

        order_result = self.kalshi.place_fok_order(
            ticker=market.ticker,
            side=decision.selected_side,  # type: ignore[arg-type]
            price_dollars=entry_price,
            count=decision.requested_contracts,
            client_order_id=client_order_id,
            live_trading=self.settings.live_trading,
        )

        order_record = {
            "ticker": market.ticker,
            "side": decision.selected_side,
            "price": entry_price,
            "contracts": decision.requested_contracts,
            "live_trading": self.settings.live_trading,
            "order_id": order_result.order_id,
            "client_order_id": order_result.client_order_id,
            "status": order_result.status,
            "fill_count": order_result.fill_count,
            "remaining_count": order_result.remaining_count,
            "requested_count": order_result.requested_count,
            "average_fill_price": order_result.average_fill_price,
        }

        if not self.settings.live_trading:
            self.trade_log.paper_trade(order_record)
            logger.info(
                "PAPER ORDER | BUY %s %s | %d @ $%.4f | id=%s",
                decision.selected_side.upper(),
                market.ticker,
                decision.requested_contracts,
                entry_price,
                client_order_id,
            )
            return

        self.trade_log.order(order_record)

        if order_result.is_unfilled:
            logger.info("FOK unfilled | %s", order_result.order_id)
            return

        if order_result.is_partial:
            self.risk.halt_trading(
                f"unexpected partial fill {order_result.fill_count}/{order_result.requested_count}"
            )
            self.trade_log.error({"event": "partial_fill", **order_record})
            return

        if self.settings.require_full_fill and not order_result.is_full_fill:
            self.risk.halt_trading("incomplete fill when full fill required")
            return

        fee_cents = int(
            (decision.yes_fee if decision.selected_side == "yes" else decision.no_fee)
            * order_result.fill_count
            * 100
        )
        self.risk.record_confirmed_entry(
            ticker=market.ticker,
            side=decision.selected_side,
            contracts=order_result.fill_count,
            price=order_result.average_fill_price or entry_price,
            order_id=order_result.order_id,
            client_order_id=order_result.client_order_id,
            fee_cents=fee_cents,
        )
        logger.info(
            "FILLED | BUY %s %s | %d @ $%.4f | id=%s",
            decision.selected_side.upper(),
            market.ticker,
            order_result.fill_count,
            order_result.average_fill_price or entry_price,
            order_result.order_id,
        )

        if self.settings.reconcile_after_every_order:
            ok, reason = self.kalshi.reconcile_positions(self.risk.state.open_positions)
            if not ok:
                self.risk.halt_trading(f"reconcile failed after order: {reason}")

    def run_forever(self) -> None:
        self.brti.start()
        print_startup_summary(self.settings)
        self._startup_reconcile()
        logger.info(
            "Bot started | $%.2f/trade fixed | live=%s",
            self.settings.order_dollars_cents / 100,
            self.settings.live_trading,
        )
        try:
            while True:
                try:
                    self.run_once()
                except KeyboardInterrupt:
                    raise
                except Exception as exc:
                    logger.exception("Error during scan")
                    self.trade_log.error({"event": "scan_error", "message": str(exc)})
                time.sleep(self.settings.scan_interval_seconds)
        finally:
            self.brti.stop()


def run_supervised() -> None:
    setup_logging()
    settings = load_settings()
    validate_settings(settings)
    print_startup_summary(settings)

    while True:
        try:
            BotRunner(settings).run_forever()
        except KeyboardInterrupt:
            logger.info("Shutting down")
            break
        except Exception:
            logger.exception("Bot crashed — restarting in %ds", settings.restart_delay_seconds)
            time.sleep(settings.restart_delay_seconds)


def main() -> None:
    run_supervised()


if __name__ == "__main__":
    main()
