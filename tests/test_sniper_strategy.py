"""Unit tests for sniper strategy upgrade."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from bot.brti_feed import BrtiState, validate_brti_for_entry
from bot.config import Settings, validate_settings
from bot.fees import estimate_taker_fee_per_contract
from bot.kalshi import ActiveMarket, KalshiService, OrderResult
from bot.markets import entry_regime
from bot.orderbook import OrderBookSnapshot, market_midpoint_yes, parse_orderbook
from bot.pnl import BotState, RiskTracker
from bot.sizing import compute_fixed_order
from bot.strategy import (
    compute_net_edges,
    evaluate_trade_decision,
    select_best_side,
    shrink_probability,
)


def _book(
    yes_bid=0.54,
    no_bid=0.44,
    yes_depth=100,
    no_depth=100,
    age_ms=0,
) -> OrderBookSnapshot:
    snap = parse_orderbook(
        "TEST",
        {"yes": [[yes_bid, yes_depth]], "no": [[no_bid, no_depth]]},
    )
    if age_ms:
        return OrderBookSnapshot(
            ticker=snap.ticker,
            yes_bid=snap.yes_bid,
            no_bid=snap.no_bid,
            yes_ask=snap.yes_ask,
            no_ask=snap.no_ask,
            yes_spread=snap.yes_spread,
            no_spread=snap.no_spread,
            yes_depth_at_ask=snap.yes_depth_at_ask,
            no_depth_at_ask=snap.no_depth_at_ask,
            fetched_at_ms=int(time.time() * 1000) - age_ms,
        )
    return snap


def _brti(**kwargs) -> BrtiState:
    defaults = dict(
        spot=62100.0,
        avg_60s=62100.0,
        source="BRTI",
        updated_at_ms=int(time.time() * 1000),
        ws_connected=True,
    )
    defaults.update(kwargs)
    return BrtiState(**defaults)


# 1. YES/NO ask derivation
def test_yes_no_ask_derivation():
    book = _book(yes_bid=0.60, no_bid=0.35)
    assert float(book.yes_ask) == pytest.approx(0.65)
    assert float(book.no_ask) == pytest.approx(0.40)


# 2. Fee calculations
def test_fee_calculation():
    fee = estimate_taker_fee_per_contract(0.50, taker_fee_rate=0.07)
    assert fee == pytest.approx(0.07 * 0.50 * 0.50)


# 3. Net-edge calculations
def test_net_edge_calculation():
    yes_net, no_net, yes_fee, no_fee = compute_net_edges(
        0.70,
        0.55,
        0.40,
        taker_fee_rate=0.07,
        slippage_buffer=0.01,
        uncertainty_buffer=0.02,
    )
    assert yes_fee > 0
    assert no_fee > 0
    assert yes_net == pytest.approx(0.70 - 0.55 - yes_fee - 0.01 - 0.02)
    assert no_net == pytest.approx(0.30 - 0.40 - no_fee - 0.01 - 0.02)


# 4. Best-side selection
def test_best_side_selection():
    assert select_best_side(0.05, 0.10) == ("no", 0.10)
    assert select_best_side(0.12, 0.08) == ("yes", 0.12)


# 5. Probability shrinkage
def test_probability_shrinkage():
    p = shrink_probability(0.80, 0.50, weight=0.25, min_p=0.03, max_p=0.97)
    assert p == pytest.approx(0.50 + 0.25 * (0.80 - 0.50))


# 6. Probability clamping
def test_probability_clamping():
    low = shrink_probability(0.01, 0.50, weight=1.0, min_p=0.03, max_p=0.97)
    high = shrink_probability(0.99, 0.50, weight=1.0, min_p=0.03, max_p=0.97)
    assert low == 0.03
    assert high == 0.97


# 7. Entry-price filtering
def test_entry_price_filter(settings, market):
    book = _book(yes_bid=0.10, no_bid=0.05, yes_depth=500, no_depth=500)
    decision = evaluate_trade_decision(market, _brti(), book, settings)
    assert decision.skip_reason == "SKIP_ENTRY_PRICE_OUT_OF_RANGE"


# 8. Spread filtering
def test_spread_filter(settings, market):
    book = _book(yes_bid=0.40, no_bid=0.40, yes_depth=500, no_depth=500)
    decision = evaluate_trade_decision(market, _brti(), book, settings)
    assert decision.skip_reason == "SKIP_SPREAD_TOO_WIDE"


# 9. Depth filtering
def test_depth_filter(settings, market):
    market.close_time = datetime.now(timezone.utc) + timedelta(seconds=150)
    settings = Settings(**{**settings.__dict__, "mid_min_net_edge": 0.01})
    book = _book(yes_bid=0.54, no_bid=0.44, yes_depth=1, no_depth=1)
    brti = _brti(spot=62500.0, avg_60s=62500.0)
    decision = evaluate_trade_decision(market, brti, book, settings)
    assert decision.skip_reason == "SKIP_INSUFFICIENT_DEPTH"


# 10. Mid-window edge threshold
def test_mid_window_edge(settings, market):
    market.close_time = datetime.now(timezone.utc) + timedelta(seconds=150)
    book = _book()
    decision = evaluate_trade_decision(market, _brti(spot=62000, avg_60s=62000), book, settings)
    assert decision.regime == "mid"
    assert decision.skip_reason == "SKIP_NET_EDGE_TOO_SMALL"


# 11. Late-window edge threshold
def test_late_window_edge(settings, market):
    market.close_time = datetime.now(timezone.utc) + timedelta(seconds=60)
    book = _book()
    decision = evaluate_trade_decision(market, _brti(spot=62000, avg_60s=62000), book, settings)
    assert decision.regime == "late"


# 12. Final cutoff
def test_final_cutoff(settings, market):
    market.close_time = datetime.now(timezone.utc) + timedelta(seconds=30)
    decision = evaluate_trade_decision(market, _brti(), _book(), settings)
    assert decision.skip_reason == "SKIP_FINAL_CUTOFF"


# 13. Stale BRTI rejection
def test_stale_brti(settings, market):
    stale = _brti(updated_at_ms=int(time.time() * 1000) - 5000)
    decision = evaluate_trade_decision(market, stale, _book(), settings)
    assert decision.skip_reason == "SKIP_STALE_BRTI"


# 14. Spot fallback rejection
def test_spot_fallback_rejection(settings):
    brti = _brti(source="spot-fallback", ws_connected=False)
    ok, reason = validate_brti_for_entry(brti, settings)
    assert not ok
    assert reason == "SKIP_SPOT_FALLBACK"


# 15. Fixed $10 order cap
def test_fixed_ten_dollar_cap():
    spent, count, _ = compute_fixed_order(
        entry_price=0.82,
        order_budget_cents=1000,
        min_order_cents=100,
        max_order_cents=1000,
    )
    assert count == 12
    assert spent == 984
    assert spent <= 1000


# 16. Daily trade limit
def test_daily_trade_limit(settings, tmp_path):
    settings = Settings(**{**settings.__dict__, "state_file": tmp_path / "state.json"})
    tracker = RiskTracker(settings)
    tracker.sync_periods(5000)
    tracker._state.trades_today = 6
    ok, reason = tracker.can_enter(5000)
    assert not ok
    assert "RISK_MAX_DAILY_TRADES" in reason


# 17. Daily loss limit
def test_daily_loss_limit(settings, tmp_path):
    settings = Settings(**{**settings.__dict__, "state_file": tmp_path / "state.json"})
    tracker = RiskTracker(settings)
    tracker.sync_periods(10000)
    tracker._state.day_start_balance_cents = 12500
    ok, reason = tracker.can_enter(10000)
    assert not ok
    assert "RISK_DAILY_LOSS" in reason


# 18. Weekly loss limit
def test_weekly_loss_limit(settings, tmp_path):
    settings = Settings(**{**settings.__dict__, "state_file": tmp_path / "state.json"})
    tracker = RiskTracker(settings)
    tracker.sync_periods(10000)
    tracker._state.week_start_balance_cents = 16500
    ok, reason = tracker.can_enter(10000)
    assert not ok
    assert "RISK_WEEKLY_LOSS" in reason


# 19. Consecutive-loss cooldown
def test_consecutive_loss_cooldown(settings, tmp_path):
    settings = Settings(**{**settings.__dict__, "state_file": tmp_path / "state.json"})
    tracker = RiskTracker(settings)
    tracker.sync_periods(5000)
    tracker._state.consecutive_losses = 2
    ok, reason = tracker.can_enter(5000)
    assert not ok
    assert "RISK_CONSECUTIVE_LOSSES" in reason


# 20. Minimum time between trades
def test_min_time_between_trades(settings, tmp_path):
    settings = Settings(**{**settings.__dict__, "state_file": tmp_path / "state.json"})
    tracker = RiskTracker(settings)
    tracker.sync_periods(5000)
    tracker._state.last_trade_at_ms = int(time.time() * 1000)
    ok, reason = tracker.can_enter(5000)
    assert not ok
    assert "RISK_MIN_TIME_BETWEEN_TRADES" in reason


# 21. Full FOK fill handling
def test_full_fok_fill():
    result = OrderResult(
        order_id="o1",
        client_order_id="c1",
        status="filled",
        fill_count=12,
        remaining_count=0,
        requested_count=12,
        average_fill_price=0.82,
        raw={},
    )
    assert result.is_full_fill
    assert result.is_filled


# 22. Zero-fill handling
def test_zero_fill():
    result = OrderResult(
        order_id="o2",
        client_order_id="c2",
        status="cancelled",
        fill_count=0,
        remaining_count=12,
        requested_count=12,
        average_fill_price=None,
        raw={},
    )
    assert result.is_unfilled
    assert not result.is_filled


# 23. Partial-fill kill switch
def test_partial_fill_kill_switch(settings, tmp_path):
    settings = Settings(**{**settings.__dict__, "state_file": tmp_path / "state.json"})
    tracker = RiskTracker(settings)
    tracker.halt_trading("unexpected partial fill 5/12")
    assert tracker.is_halted


# 24. State persistence across restart
def test_state_persistence(settings, tmp_path):
    path = tmp_path / "state.json"
    settings = Settings(**{**settings.__dict__, "state_file": path})
    t1 = RiskTracker(settings)
    t1.sync_periods(9000)
    t1.record_confirmed_entry(
        ticker="T1",
        side="yes",
        contracts=10,
        price=0.5,
        order_id="1",
        client_order_id="c1",
    )
    t2 = RiskTracker(settings)
    assert t2.state.trades_today == 1
    assert "T1" in t2.traded_tickers


# 25. Duplicate client-order prevention
def test_duplicate_client_order_id(settings, tmp_path):
    settings = Settings(**{**settings.__dict__, "state_file": tmp_path / "state.json"})
    tracker = RiskTracker(settings)
    a = tracker.make_client_order_id("TICK", "yes")
    b = tracker.make_client_order_id("TICK", "yes")
    assert a == b


# 26. LIVE_TRADING=false prevents submission
def test_live_trading_false(settings):
    svc = KalshiService(settings)
    with patch.object(svc, "_post_auth_json") as post:
        result = svc.place_fok_order(
            ticker="T",
            side="yes",
            price_dollars=0.5,
            count=10,
            client_order_id="cid",
            live_trading=False,
        )
        post.assert_not_called()
    assert result.status == "paper"
    assert result.fill_count == 0


def test_market_midpoint():
    mid = market_midpoint_yes(parse_orderbook("T", {"yes": [[0.52, 1]], "no": [[0.43, 1]]}).yes_bid,
                              parse_orderbook("T", {"yes": [[0.52, 1]], "no": [[0.43, 1]]}).yes_ask)
    assert float(mid) == pytest.approx(0.545)


def test_entry_regime_too_early(settings):
    assert entry_regime(200, settings) == "too_early"


def test_config_validation_max_order_dollars(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("KALSHI_API_KEY_ID", "k")
    key = tmp_path / "key.pem"
    key.write_text("dummy", encoding="utf-8")
    monkeypatch.setenv("KALSHI_PRIVATE_KEY_PATH", str(key))
    monkeypatch.setenv("MAX_ORDER_DOLLARS", "12")
    from bot.config import load_settings

    s = load_settings()
    with pytest.raises(ValueError, match="MAX_ORDER_DOLLARS"):
        validate_settings(s)
