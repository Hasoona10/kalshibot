from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from bot.config import Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(
        api_key_id="test-key",
        private_key_path=Path("kalshi_private_key.pem"),
        env="demo",
        series_ticker="KXBTC15M",
        scan_interval_seconds=5,
        use_brti_websocket=False,
        restart_delay_seconds=10,
        state_file=Path("data/test_bot_state.json"),
        log_dir=Path("data/test_logs"),
        live_trading=False,
        reserve_cents=200,
        order_dollars_cents=1000,
        balance_pct=0.4,
        use_kelly=False,
        kelly_fraction=0,
        min_order_cents=100,
        max_order_cents=1000,
        require_brti_for_entry=True,
        allow_spot_fallback_trading=False,
        max_brti_age_ms=1500,
        mid_entry_start_seconds=180,
        mid_entry_end_seconds=90,
        late_entry_start_seconds=90,
        stop_before_close_seconds=40,
        mid_min_net_edge=0.08,
        late_min_net_edge=0.06,
        model_edge_weight=0.25,
        uncertainty_buffer=0.02,
        max_slippage=0.01,
        taker_fee_rate=0.07,
        max_spread=0.03,
        min_depth_multiple=3.0,
        max_orderbook_age_ms=750,
        max_price_move_during_decision=0.02,
        min_entry_price=0.15,
        max_entry_price=0.88,
        min_model_probability=0.03,
        max_model_probability=0.97,
        max_daily_trades=6,
        max_consecutive_losses=2,
        cooldown_after_loss_minutes=30,
        cooldown_after_two_losses_minutes=180,
        max_daily_loss_cents=2000,
        max_weekly_loss_cents=6000,
        min_minutes_between_trades=30,
        require_full_fill=True,
        reconcile_positions_on_startup=True,
        reconcile_after_every_order=True,
        hold_to_settlement=True,
        enable_price_stop_loss=False,
        enable_take_profit=False,
        enable_win_streak_scaling=False,
    )


@pytest.fixture
def market():
    from bot.kalshi import ActiveMarket

    now = datetime.now(timezone.utc)
    return ActiveMarket(
        ticker="KXBTC15M-TEST",
        title="BTC 15m test",
        strike=62000.0,
        open_time=now - timedelta(minutes=10),
        close_time=now + timedelta(seconds=120),
        yes_ask=0.55,
        yes_bid=0.52,
        no_ask=0.48,
        no_bid=0.45,
    )
