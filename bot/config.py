from __future__ import annotations

import logging
import os
import warnings
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

DEMO_REST = "https://demo-api.kalshi.co/trade-api/v2"
PROD_REST = "https://api.elections.kalshi.com/trade-api/v2"
DEMO_WS = "wss://external-api-ws.demo.kalshi.co/trade-api/ws/v2"
PROD_WS = "wss://external-api-ws.kalshi.com/trade-api/ws/v2"

RISK_TIMEZONE = ZoneInfo("America/Los_Angeles")


def _bool(name: str, default: str) -> bool:
    return os.getenv(name, default).lower() in ("1", "true", "yes", "on")


def _float(name: str, default: str) -> float:
    return float(os.getenv(name, default))


def _int(name: str, default: str) -> int:
    return int(os.getenv(name, default))


@dataclass(frozen=True)
class Settings:
    # Auth / infra
    api_key_id: str
    private_key_path: Path
    env: str
    series_ticker: str
    scan_interval_seconds: int
    use_brti_websocket: bool
    restart_delay_seconds: int
    state_file: Path
    log_dir: Path

    # Live trading
    live_trading: bool

    # Sizing (fixed $10 profile)
    reserve_cents: int
    order_dollars_cents: int
    balance_pct: float
    use_kelly: bool
    kelly_fraction: float
    min_order_cents: int
    max_order_cents: int

    # BRTI data safety
    require_brti_for_entry: bool
    allow_spot_fallback_trading: bool
    max_brti_age_ms: int

    # Timing windows (seconds remaining)
    mid_entry_start_seconds: int
    mid_entry_end_seconds: int
    late_entry_start_seconds: int
    stop_before_close_seconds: int

    # Net edge thresholds
    mid_min_net_edge: float
    late_min_net_edge: float
    model_edge_weight: float
    uncertainty_buffer: float
    max_slippage: float
    taker_fee_rate: float

    # Order book filters
    max_spread: float
    min_depth_multiple: float
    max_orderbook_age_ms: int
    max_price_move_during_decision: float

    # Entry price / probability bounds
    min_entry_price: float
    max_entry_price: float
    min_model_probability: float
    max_model_probability: float

    # Risk controls
    max_daily_trades: int
    max_consecutive_losses: int
    cooldown_after_loss_minutes: int
    cooldown_after_two_losses_minutes: int
    max_daily_loss_cents: int
    max_weekly_loss_cents: int
    min_minutes_between_trades: int

    # Execution safety
    require_full_fill: bool
    reconcile_positions_on_startup: bool
    reconcile_after_every_order: bool

    # Exit policy (disabled)
    hold_to_settlement: bool
    enable_price_stop_loss: bool
    enable_take_profit: bool
    enable_win_streak_scaling: bool

    @property
    def base_url(self) -> str:
        return DEMO_REST if self.env == "demo" else PROD_REST

    @property
    def ws_url(self) -> str:
        return DEMO_WS if self.env == "demo" else PROD_WS

    @property
    def private_key_pem(self) -> str:
        return self.private_key_path.read_text(encoding="utf-8")


def _warn_deprecated() -> None:
    deprecated = {
        "MIN_EDGE": "MID_MIN_NET_EDGE / LATE_MIN_NET_EDGE",
        "LATE_SNIPE_MIN_EDGE": "LATE_MIN_NET_EDGE",
        "LATE_SNIPE_MINUTES": "LATE_ENTRY_START_SECONDS / MID_ENTRY_END_SECONDS",
    }
    for key, replacement in deprecated.items():
        if os.getenv(key) is not None:
            warnings.warn(
                f"{key} is deprecated and ignored; use {replacement} instead.",
                DeprecationWarning,
                stacklevel=2,
            )


def load_settings() -> Settings:
    _warn_deprecated()
    env = os.getenv("KALSHI_ENV", "prod").lower()
    key_path = Path(os.getenv("KALSHI_PRIVATE_KEY_PATH", "./kalshi_private_key.pem"))

    return Settings(
        api_key_id=os.getenv("KALSHI_API_KEY_ID", ""),
        private_key_path=key_path,
        env=env,
        series_ticker=os.getenv("BTC_SERIES_TICKER", "KXBTC15M"),
        scan_interval_seconds=_int("SCAN_INTERVAL_SECONDS", "5"),
        use_brti_websocket=_bool("USE_BRTI_WEBSOCKET", "true"),
        restart_delay_seconds=_int("RESTART_DELAY_SECONDS", "10"),
        state_file=Path(os.getenv("STATE_FILE", "./data/bot_state.json")),
        log_dir=Path(os.getenv("LOG_DIR", "./data/logs")),
        live_trading=_bool("LIVE_TRADING", "false"),
        reserve_cents=int(_float("BALANCE_RESERVE_DOLLARS", "2") * 100),
        order_dollars_cents=int(_float("ORDER_DOLLARS", "10") * 100),
        balance_pct=_float("ORDER_BALANCE_PCT", "0.40"),
        use_kelly=_bool("USE_KELLY", "false"),
        kelly_fraction=_float("KELLY_FRACTION", "0"),
        min_order_cents=int(_float("MIN_ORDER_DOLLARS", "1") * 100),
        max_order_cents=int(_float("MAX_ORDER_DOLLARS", "10") * 100),
        require_brti_for_entry=_bool("REQUIRE_BRTI_FOR_ENTRY", "true"),
        allow_spot_fallback_trading=_bool("ALLOW_SPOT_FALLBACK_TRADING", "false"),
        max_brti_age_ms=_int("MAX_BRTI_AGE_MS", "1500"),
        mid_entry_start_seconds=_int("MID_ENTRY_START_SECONDS", "180"),
        mid_entry_end_seconds=_int("MID_ENTRY_END_SECONDS", "90"),
        late_entry_start_seconds=_int("LATE_ENTRY_START_SECONDS", "90"),
        stop_before_close_seconds=_int("STOP_BEFORE_CLOSE_SECONDS", "40"),
        mid_min_net_edge=_float("MID_MIN_NET_EDGE", "0.08"),
        late_min_net_edge=_float("LATE_MIN_NET_EDGE", "0.06"),
        model_edge_weight=_float("MODEL_EDGE_WEIGHT", "0.25"),
        uncertainty_buffer=_float("UNCERTAINTY_BUFFER", "0.02"),
        max_slippage=_float("MAX_SLIPPAGE", "0.01"),
        taker_fee_rate=_float("TAKER_FEE_RATE", "0.07"),
        max_spread=_float("MAX_SPREAD", "0.03"),
        min_depth_multiple=_float("MIN_DEPTH_MULTIPLE", "3.0"),
        max_orderbook_age_ms=_int("MAX_ORDERBOOK_AGE_MS", "750"),
        max_price_move_during_decision=_float("MAX_PRICE_MOVE_DURING_DECISION", "0.02"),
        min_entry_price=_float("MIN_ENTRY_PRICE", "0.15"),
        max_entry_price=_float("MAX_ENTRY_PRICE", "0.88"),
        min_model_probability=_float("MIN_MODEL_PROBABILITY", "0.03"),
        max_model_probability=_float("MAX_MODEL_PROBABILITY", "0.97"),
        max_daily_trades=_int("MAX_DAILY_TRADES", "6"),
        max_consecutive_losses=_int("MAX_CONSECUTIVE_LOSSES", "2"),
        cooldown_after_loss_minutes=_int("COOLDOWN_AFTER_LOSS_MINUTES", "30"),
        cooldown_after_two_losses_minutes=_int("COOLDOWN_AFTER_TWO_LOSSES_MINUTES", "180"),
        max_daily_loss_cents=int(_float("MAX_DAILY_LOSS_DOLLARS", "20") * 100),
        max_weekly_loss_cents=int(_float("MAX_WEEKLY_LOSS_DOLLARS", "60") * 100),
        min_minutes_between_trades=_int("MIN_MINUTES_BETWEEN_TRADES", "30"),
        require_full_fill=_bool("REQUIRE_FULL_FILL", "true"),
        reconcile_positions_on_startup=_bool("RECONCILE_POSITIONS_ON_STARTUP", "true"),
        reconcile_after_every_order=_bool("RECONCILE_AFTER_EVERY_ORDER", "true"),
        hold_to_settlement=_bool("HOLD_TO_SETTLEMENT", "true"),
        enable_price_stop_loss=_bool("ENABLE_PRICE_STOP_LOSS", "false"),
        enable_take_profit=_bool("ENABLE_TAKE_PROFIT", "false"),
        enable_win_streak_scaling=_bool("ENABLE_WIN_STREAK_SCALING", "false"),
    )


def validate_settings(settings: Settings) -> None:
    if not settings.api_key_id:
        raise ValueError("KALSHI_API_KEY_ID is required")
    if not settings.private_key_path.is_file():
        raise FileNotFoundError(
            f"Private key not found at {settings.private_key_path}. "
            "Download it from Kalshi → Settings → API and save as kalshi_private_key.pem"
        )
    if settings.env not in ("demo", "prod"):
        raise ValueError("KALSHI_ENV must be 'demo' or 'prod'")

    if not 0 < settings.min_entry_price < 1:
        raise ValueError("MIN_ENTRY_PRICE must be between 0 and 1")
    if not 0 < settings.max_entry_price < 1:
        raise ValueError("MAX_ENTRY_PRICE must be below 1")
    if settings.min_entry_price >= settings.max_entry_price:
        raise ValueError("MIN_ENTRY_PRICE must be below MAX_ENTRY_PRICE")

    for name, val in (
        ("MID_MIN_NET_EDGE", settings.mid_min_net_edge),
        ("LATE_MIN_NET_EDGE", settings.late_min_net_edge),
    ):
        if not 0 <= val <= 1:
            raise ValueError(f"{name} must be between 0 and 1")

    if settings.late_min_net_edge < 0.06:
        raise ValueError("LATE_MIN_NET_EDGE must be at least 0.06")

    if settings.order_dollars_cents > settings.max_order_cents:
        raise ValueError("ORDER_DOLLARS must not exceed MAX_ORDER_DOLLARS")
    if settings.max_order_cents != 1000:
        raise ValueError("MAX_ORDER_DOLLARS must remain 10 for this profile")

    if settings.stop_before_close_seconds >= settings.late_entry_start_seconds:
        raise ValueError("STOP_BEFORE_CLOSE_SECONDS must be lower than LATE_ENTRY_START_SECONDS")
    if settings.mid_entry_end_seconds != settings.late_entry_start_seconds:
        raise ValueError("MID_ENTRY_END_SECONDS must equal LATE_ENTRY_START_SECONDS")

    if not 0 <= settings.model_edge_weight <= 1:
        raise ValueError("MODEL_EDGE_WEIGHT must be between 0 and 1")

    if settings.max_daily_loss_cents <= 0 or settings.max_weekly_loss_cents <= 0:
        raise ValueError("MAX_DAILY_LOSS_DOLLARS and MAX_WEEKLY_LOSS_DOLLARS must be positive")

    for name, val in (
        ("MAX_BRTI_AGE_MS", settings.max_brti_age_ms),
        ("MAX_ORDERBOOK_AGE_MS", settings.max_orderbook_age_ms),
        ("SCAN_INTERVAL_SECONDS", settings.scan_interval_seconds),
        ("MIN_MINUTES_BETWEEN_TRADES", settings.min_minutes_between_trades),
    ):
        if val <= 0:
            raise ValueError(f"{name} must be positive")

    if settings.use_kelly and settings.kelly_fraction > 0:
        raise ValueError("USE_KELLY must remain false for fixed-$10 sniper profile")
    if settings.enable_win_streak_scaling:
        raise ValueError("ENABLE_WIN_STREAK_SCALING must remain false")


def print_startup_summary(settings: Settings) -> None:
    if settings.live_trading:
        print("=" * 50)
        print("WARNING: LIVE KALSHI TRADING IS ENABLED")
        print(f"MAX ORDER: ${settings.max_order_cents / 100:.0f}")
        print("=" * 50)
    else:
        print("=" * 50)
        print("PAPER MODE: LIVE_TRADING=false (no orders submitted)")
        print("=" * 50)

    logger.info(
        "Strategy | env=%s series=%s live=%s order=$%.2f mid_edge=%.2f late_edge=%.2f "
        "windows=%ds/%ds/%ds risk_day=%s",
        settings.env,
        settings.series_ticker,
        settings.live_trading,
        settings.order_dollars_cents / 100,
        settings.mid_min_net_edge,
        settings.late_min_net_edge,
        settings.mid_entry_start_seconds,
        settings.mid_entry_end_seconds,
        settings.stop_before_close_seconds,
        "America/Los_Angeles",
    )
