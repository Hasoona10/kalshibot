from __future__ import annotations

import hashlib
import json
import logging
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from bot.config import RISK_TIMEZONE, Settings

logger = logging.getLogger(__name__)


def _risk_day() -> str:
    return datetime.now(RISK_TIMEZONE).date().isoformat()


def _risk_week() -> str:
    now = datetime.now(RISK_TIMEZONE)
    year, week, _ = now.isocalendar()
    return f"{year}-W{week:02d}"


@dataclass
class BotState:
    risk_day: str = ""
    risk_week: str = ""
    day_start_balance_cents: int = 0
    week_start_balance_cents: int = 0
    trades_today: int = 0
    realized_daily_pnl_cents: int = 0
    realized_weekly_pnl_cents: int = 0
    consecutive_losses: int = 0
    last_trade_at_ms: int | None = None
    cooldown_until_ms: int | None = None
    traded_tickers: list[str] = field(default_factory=list)
    open_positions: dict[str, dict[str, Any]] = field(default_factory=dict)
    accumulated_fees_cents: int = 0
    trading_halted: bool = False
    halt_reason: str | None = None
    pending_client_order_ids: dict[str, str] = field(default_factory=dict)

    # Legacy fields migrated on load
    day: str = ""

    @classmethod
    def load(cls, path: Path) -> BotState:
        if not path.is_file():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            state = cls(
                risk_day=data.get("risk_day") or data.get("day", ""),
                risk_week=data.get("risk_week", ""),
                day_start_balance_cents=int(data.get("day_start_balance_cents", 0)),
                week_start_balance_cents=int(
                    data.get("week_start_balance_cents", data.get("day_start_balance_cents", 0))
                ),
                trades_today=int(data.get("trades_today", 0)),
                realized_daily_pnl_cents=int(data.get("realized_daily_pnl_cents", 0)),
                realized_weekly_pnl_cents=int(data.get("realized_weekly_pnl_cents", 0)),
                consecutive_losses=int(data.get("consecutive_losses", 0)),
                last_trade_at_ms=data.get("last_trade_at_ms"),
                cooldown_until_ms=data.get("cooldown_until_ms"),
                traded_tickers=list(data.get("traded_tickers", [])),
                open_positions=dict(data.get("open_positions", {})),
                accumulated_fees_cents=int(data.get("accumulated_fees_cents", 0)),
                trading_halted=bool(data.get("trading_halted", False)),
                halt_reason=data.get("halt_reason"),
                pending_client_order_ids=dict(data.get("pending_client_order_ids", {})),
                day=data.get("day", ""),
            )
            return state
        except (json.JSONDecodeError, TypeError, ValueError):
            logger.warning("Corrupt state file, starting fresh")
            return cls()

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")


def migrate_state_file(path: Path) -> None:
    if not path.is_file():
        return
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    needs_migration = "risk_day" not in data or "trading_halted" not in data
    if not needs_migration:
        return
    backup = path.with_suffix(".json.bak")
    shutil.copy2(path, backup)
    logger.info("State migration backup: %s", backup)
    state = BotState.load(path)
    state.save(path)


class RiskTracker:
    """Persistent daily/weekly risk controls with kill switch."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._state_path = settings.state_file
        migrate_state_file(self._state_path)
        self._state = BotState.load(self._state_path)

    @property
    def state(self) -> BotState:
        return self._state

    @property
    def traded_tickers(self) -> set[str]:
        return set(self._state.traded_tickers)

    @property
    def is_halted(self) -> bool:
        return self._state.trading_halted

    @property
    def halt_reason(self) -> str | None:
        return self._state.halt_reason

    def halt_trading(self, reason: str) -> None:
        self._state.trading_halted = True
        self._state.halt_reason = reason
        self._state.save(self._state_path)
        logger.error("TRADING HALTED: %s", reason)

    def clear_halt(self) -> None:
        self._state.trading_halted = False
        self._state.halt_reason = None
        self._state.save(self._state_path)
        logger.info("Trading halt cleared manually")

    def sync_periods(self, balance_cents: int) -> None:
        today = _risk_day()
        week = _risk_week()
        changed = False

        if self._state.risk_day != today:
            self._state.risk_day = today
            self._state.day = today
            self._state.day_start_balance_cents = balance_cents
            self._state.trades_today = 0
            self._state.realized_daily_pnl_cents = 0
            changed = True
            logger.info("New risk day %s | start balance $%.2f", today, balance_cents / 100)

        if self._state.risk_week != week:
            self._state.risk_week = week
            self._state.week_start_balance_cents = balance_cents
            self._state.realized_weekly_pnl_cents = 0
            changed = True
            logger.info("New risk week %s | start balance $%.2f", week, balance_cents / 100)

        if self._state.day_start_balance_cents == 0:
            self._state.day_start_balance_cents = balance_cents
            changed = True
        if self._state.week_start_balance_cents == 0:
            self._state.week_start_balance_cents = balance_cents
            changed = True

        if changed:
            self._state.save(self._state_path)

    def daily_pnl_cents(self, balance_cents: int) -> int:
        return balance_cents - self._state.day_start_balance_cents

    def weekly_pnl_cents(self, balance_cents: int) -> int:
        return balance_cents - self._state.week_start_balance_cents

    def daily_loss_cents(self, balance_cents: int) -> int:
        return max(0, -self.daily_pnl_cents(balance_cents))

    def weekly_loss_cents(self, balance_cents: int) -> int:
        return max(0, -self.weekly_pnl_cents(balance_cents))

    def can_enter(self, balance_cents: int) -> tuple[bool, str]:
        self.sync_periods(balance_cents)

        if self._state.trading_halted:
            return False, f"kill switch active: {self._state.halt_reason}"

        if self._state.trades_today >= self._settings.max_daily_trades:
            return False, f"RISK_MAX_DAILY_TRADES ({self._settings.max_daily_trades})"

        loss = self.daily_loss_cents(balance_cents)
        if loss >= self._settings.max_daily_loss_cents:
            return False, f"RISK_DAILY_LOSS (${loss / 100:.2f})"

        wloss = self.weekly_loss_cents(balance_cents)
        if wloss >= self._settings.max_weekly_loss_cents:
            return False, f"RISK_WEEKLY_LOSS (${wloss / 100:.2f})"

        if self._state.consecutive_losses >= self._settings.max_consecutive_losses:
            return False, f"RISK_CONSECUTIVE_LOSSES ({self._state.consecutive_losses})"

        now_ms = int(datetime.now(RISK_TIMEZONE).timestamp() * 1000)
        if self._state.cooldown_until_ms and now_ms < self._state.cooldown_until_ms:
            return False, "RISK_COOLDOWN_ACTIVE"

        if self._state.last_trade_at_ms:
            elapsed_min = (now_ms - self._state.last_trade_at_ms) / 60000
            if elapsed_min < self._settings.min_minutes_between_trades:
                return False, f"RISK_MIN_TIME_BETWEEN_TRADES ({elapsed_min:.0f}m)"

        available = balance_cents - self._settings.reserve_cents
        if available < self._settings.min_order_cents:
            return False, f"balance ${balance_cents / 100:.2f} too low (reserve ${self._settings.reserve_cents / 100:.2f})"

        return True, "ok"

    def mark_traded(self, ticker: str) -> None:
        if ticker not in self._state.traded_tickers:
            self._state.traded_tickers.append(ticker)
            self._state.save(self._state_path)

    def record_confirmed_entry(
        self,
        *,
        ticker: str,
        side: str,
        contracts: int,
        price: float,
        order_id: str,
        client_order_id: str,
        fee_cents: int = 0,
    ) -> None:
        now_ms = int(datetime.now(RISK_TIMEZONE).timestamp() * 1000)
        self._state.trades_today += 1
        if ticker not in self._state.traded_tickers:
            self._state.traded_tickers.append(ticker)
        self._state.last_trade_at_ms = now_ms
        self._state.accumulated_fees_cents += fee_cents
        self._state.open_positions[ticker] = {
            "side": side,
            "contracts": contracts,
            "price": price,
            "order_id": order_id,
            "client_order_id": client_order_id,
            "entered_at_ms": now_ms,
        }
        self._state.pending_client_order_ids.pop(ticker, None)
        self._state.save(self._state_path)

    def record_settlement(self, ticker: str, pnl_cents: int) -> None:
        self._state.open_positions.pop(ticker, None)
        self._state.realized_daily_pnl_cents += pnl_cents
        self._state.realized_weekly_pnl_cents += pnl_cents
        if pnl_cents < 0:
            self._state.consecutive_losses += 1
            minutes = (
                self._settings.cooldown_after_two_losses_minutes
                if self._state.consecutive_losses >= 2
                else self._settings.cooldown_after_loss_minutes
            )
            until = datetime.now(RISK_TIMEZONE) + timedelta(minutes=minutes)
            self._state.cooldown_until_ms = int(until.timestamp() * 1000)
        else:
            self._state.consecutive_losses = 0
        self._state.save(self._state_path)

    def make_client_order_id(self, ticker: str, side: str) -> str:
        if ticker in self._state.pending_client_order_ids:
            return self._state.pending_client_order_ids[ticker]
        digest = hashlib.sha256(f"{ticker}:{side}".encode()).hexdigest()[:16]
        client_id = f"kbtc15m-{digest}"
        self._state.pending_client_order_ids[ticker] = client_id
        self._state.save(self._state_path)
        return client_id

    def log_status(self, balance_cents: int) -> None:
        pnl = self.daily_pnl_cents(balance_cents)
        wpnl = self.weekly_pnl_cents(balance_cents)
        sign = "+" if pnl >= 0 else ""
        wsign = "+" if wpnl >= 0 else ""
        logger.info(
            "Daily P&L: %s$%.2f | Weekly: %s$%.2f | trades %d/%d | losses streak %d | halted=%s",
            sign,
            pnl / 100,
            wsign,
            wpnl / 100,
            self._state.trades_today,
            self._settings.max_daily_trades,
            self._state.consecutive_losses,
            self._state.trading_halted,
        )


# Backward-compatible alias
DailyRiskTracker = RiskTracker
