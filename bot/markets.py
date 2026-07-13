from __future__ import annotations

from datetime import datetime, timezone

from bot.config import Settings
from bot.kalshi import ActiveMarket, KalshiService


def pick_current_market(
    markets: list[ActiveMarket],
    *,
    now: datetime | None = None,
) -> ActiveMarket | None:
    now = now or datetime.now(timezone.utc)
    candidates = [
        m
        for m in markets
        if m.close_time and m.open_time and m.open_time <= now < m.close_time
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda m: m.close_time)


def seconds_to_close(market: ActiveMarket, *, now: datetime | None = None) -> float:
    now = now or datetime.now(timezone.utc)
    return (market.close_time - now).total_seconds()


def minutes_to_close(market: ActiveMarket, *, now: datetime | None = None) -> float:
    return seconds_to_close(market, now=now) / 60


def entry_regime(seconds_remaining: float, settings: Settings) -> str:
    """
    Timing windows (seconds remaining until close):

    > mid_entry_start (180): too_early
    mid_entry_end..mid_entry_start (90..180): mid
    stop_before_close..late_entry_start (40..90): late
    <= stop_before_close (40): final_cutoff
    """
    if seconds_remaining > settings.mid_entry_start_seconds:
        return "too_early"
    if seconds_remaining > settings.mid_entry_end_seconds:
        return "mid"
    if seconds_remaining > settings.stop_before_close_seconds:
        return "late"
    return "final_cutoff"


def is_tradeable_window(market: ActiveMarket, settings: Settings) -> bool:
    remaining = seconds_to_close(market)
    return remaining > settings.stop_before_close_seconds


def discover_tradeable_market(
    kalshi: KalshiService,
    settings: Settings,
) -> ActiveMarket | None:
    markets = kalshi.list_open_btc_markets()
    market = pick_current_market(markets)
    if market is None:
        return None
    if not is_tradeable_window(market, settings):
        return None
    return market
