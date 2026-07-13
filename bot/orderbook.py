"""Order book parsing and liquidity checks for Kalshi binary markets."""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from typing import Any


ONE = Decimal("1")
CENT = Decimal("0.01")


@dataclass(frozen=True)
class OrderBookSnapshot:
    ticker: str
    yes_bid: Decimal | None
    no_bid: Decimal | None
    yes_ask: Decimal | None
    no_ask: Decimal | None
    yes_spread: Decimal | None
    no_spread: Decimal | None
    yes_depth_at_ask: int
    no_depth_at_ask: int
    fetched_at_ms: int
    raw: dict[str, Any] | None = None

    @property
    def age_ms(self) -> int:
        return max(0, int(time.time() * 1000) - self.fetched_at_ms)


def _to_decimal_dollars(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _best_bid(levels: list[Any]) -> tuple[Decimal | None, int]:
    """Return highest bid price and total size at that price."""
    if not levels:
        return None, 0
    best_price: Decimal | None = None
    depth = 0
    for level in levels:
        if not level or len(level) < 2:
            continue
        price = _to_decimal_dollars(level[0])
        if price is None:
            # Kalshi may return cents as int
            try:
                price = Decimal(str(level[0])) / Decimal("100")
            except Exception:
                continue
        try:
            size = int(float(level[1]))
        except (TypeError, ValueError):
            continue
        if best_price is None or price > best_price:
            best_price = price
            depth = size
        elif price == best_price:
            depth += size
    return best_price, depth


def _depth_at_or_better(levels: list[Any], min_price: Decimal) -> int:
    total = 0
    for level in levels:
        if not level or len(level) < 2:
            continue
        price = _to_decimal_dollars(level[0])
        if price is None:
            try:
                price = Decimal(str(level[0])) / Decimal("100")
            except Exception:
                continue
        if price < min_price:
            continue
        try:
            total += int(float(level[1]))
        except (TypeError, ValueError):
            continue
    return total


def parse_orderbook(ticker: str, data: dict[str, Any]) -> OrderBookSnapshot:
    """
    Derive executable quotes from Kalshi order book.

    YES ask = 1 - best NO bid
    NO ask  = 1 - best YES bid
    """
    book = data.get("orderbook") or data
    yes_levels = book.get("yes") or []
    no_levels = book.get("no") or []

    yes_bid, _ = _best_bid(yes_levels)
    no_bid, no_bid_depth = _best_bid(no_levels)
    _, yes_bid_depth = _best_bid(yes_levels)

    yes_ask = (ONE - no_bid).quantize(CENT, rounding=ROUND_DOWN) if no_bid is not None else None
    no_ask = (ONE - yes_bid).quantize(CENT, rounding=ROUND_DOWN) if yes_bid is not None else None

    yes_spread = None
    no_spread = None
    if yes_bid is not None and yes_ask is not None:
        yes_spread = yes_ask - yes_bid
    if no_bid is not None and no_ask is not None:
        no_spread = no_ask - no_bid

    yes_depth = no_bid_depth if yes_ask is not None else 0
    no_depth = yes_bid_depth if no_ask is not None else 0

    return OrderBookSnapshot(
        ticker=ticker,
        yes_bid=yes_bid,
        no_bid=no_bid,
        yes_ask=yes_ask,
        no_ask=no_ask,
        yes_spread=yes_spread,
        no_spread=no_spread,
        yes_depth_at_ask=yes_depth,
        no_depth_at_ask=no_depth,
        fetched_at_ms=int(time.time() * 1000),
        raw=book,
    )


def market_midpoint_yes(yes_bid: Decimal | None, yes_ask: Decimal | None) -> Decimal | None:
    if yes_bid is None or yes_ask is None:
        return None
    if yes_bid <= 0 or yes_ask <= 0 or yes_bid >= 1 or yes_ask >= 1:
        return None
    if yes_ask < yes_bid:
        return None
    return (yes_bid + yes_ask) / Decimal("2")


def available_depth_for_side(book: OrderBookSnapshot, side: str) -> int:
    side = side.lower()
    if side == "yes":
        return book.yes_depth_at_ask
    return book.no_depth_at_ask


def spread_for_side(book: OrderBookSnapshot, side: str) -> Decimal | None:
    side = side.lower()
    if side == "yes":
        return book.yes_spread
    return book.no_spread


def ask_for_side(book: OrderBookSnapshot, side: str) -> Decimal | None:
    side = side.lower()
    if side == "yes":
        return book.yes_ask
    return book.no_ask
