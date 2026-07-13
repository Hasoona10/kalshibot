from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from bot.brti_feed import BrtiState, brti_age_ms, validate_brti_for_entry
from bot.config import Settings
from bot.fees import estimate_taker_fee_per_contract
from bot.kalshi import ActiveMarket
from bot.markets import entry_regime, seconds_to_close
from bot.orderbook import (
    OrderBookSnapshot,
    ask_for_side,
    available_depth_for_side,
    market_midpoint_yes,
    spread_for_side,
)
from bot.sizing import compute_fixed_order


@dataclass
class TradeDecision:
    should_trade: bool
    skip_reason: str | None
    selected_side: str | None
    entry_price: float | None
    requested_contracts: int = 0
    order_budget_cents: int = 0

    raw_model_probability: float = 0.0
    market_mid_yes_probability: float | None = None
    conservative_yes_probability: float = 0.0
    yes_ask: float | None = None
    no_ask: float | None = None
    yes_bid: float | None = None
    no_bid: float | None = None
    yes_fee: float = 0.0
    no_fee: float = 0.0
    yes_net_edge: float = 0.0
    no_net_edge: float = 0.0
    spread: float | None = None
    available_depth: int = 0
    seconds_remaining: float = 0.0
    regime: str = ""
    slippage_buffer: float = 0.0
    uncertainty_buffer: float = 0.0
    brti_age_ms: int | None = None
    brti_source: str = ""
    detail: str = ""

    # Back-compat aliases
    @property
    def side(self) -> str | None:
        return self.selected_side

    @property
    def limit_price(self) -> float | None:
        return self.entry_price

    @property
    def fair_prob(self) -> float:
        return self.conservative_yes_probability

    @property
    def edge(self) -> float:
        if self.selected_side == "yes":
            return self.yes_net_edge
        if self.selected_side == "no":
            return self.no_net_edge
        return max(self.yes_net_edge, self.no_net_edge)

    @property
    def reason(self) -> str:
        if self.skip_reason:
            return self.skip_reason
        return self.detail

    def to_log_dict(self) -> dict[str, Any]:
        return {
            "decision_result": "trade" if self.should_trade else "skip",
            "skip_reason": self.skip_reason,
            "selected_side": self.selected_side,
            "selected_price": self.entry_price,
            "requested_contracts": self.requested_contracts,
            "order_budget_cents": self.order_budget_cents,
            "seconds_remaining": self.seconds_remaining,
            "regime": self.regime,
            "raw_model_probability": self.raw_model_probability,
            "market_mid_yes_probability": self.market_mid_yes_probability,
            "conservative_yes_probability": self.conservative_yes_probability,
            "yes_bid": self.yes_bid,
            "yes_ask": self.yes_ask,
            "no_bid": self.no_bid,
            "no_ask": self.no_ask,
            "spread": self.spread,
            "available_depth": self.available_depth,
            "yes_fee": self.yes_fee,
            "no_fee": self.no_fee,
            "slippage_buffer": self.slippage_buffer,
            "uncertainty_buffer": self.uncertainty_buffer,
            "yes_net_edge": self.yes_net_edge,
            "no_net_edge": self.no_net_edge,
            "brti_age_ms": self.brti_age_ms,
            "brti_source": self.brti_source,
            "detail": self.detail,
        }


def _skip(
    reason: str,
    *,
    market: ActiveMarket,
    brti: BrtiState,
    book: OrderBookSnapshot | None = None,
    raw_p: float = 0.0,
    conservative_p: float = 0.0,
    detail: str = "",
) -> TradeDecision:
    remaining = seconds_to_close(market)
    return TradeDecision(
        should_trade=False,
        skip_reason=reason,
        selected_side=None,
        entry_price=None,
        raw_model_probability=raw_p,
        conservative_yes_probability=conservative_p,
        seconds_remaining=remaining,
        brti_age_ms=brti_age_ms(brti),
        brti_source=brti.source,
        yes_bid=float(book.yes_bid) if book and book.yes_bid else None,
        yes_ask=float(book.yes_ask) if book and book.yes_ask else None,
        no_bid=float(book.no_bid) if book and book.no_bid else None,
        no_ask=float(book.no_ask) if book and book.no_ask else None,
        detail=detail or reason,
    )


def estimate_raw_yes_probability(market: ActiveMarket, brti: BrtiState) -> tuple[float, str]:
    strike = market.strike
    minutes_left = seconds_to_close(market) / 60.0

    ref = brti.avg_60s or brti.spot
    if ref is None:
        return 0.5, "missing BRTI reference"

    if brti.close_avg_15m is not None:
        diff = brti.close_avg_15m - strike
        z = diff / 25.0
        prob = 1.0 / (1.0 + math.exp(-z))
        return prob, f"final-minute avg ${brti.close_avg_15m:,.2f} vs strike ${strike:,.2f}"

    diff = ref - strike
    time_weight = max(0.15, 1.0 - minutes_left / 15.0)
    z = (diff / 40.0) * (0.4 + 2.5 * time_weight)
    prob = 1.0 / (1.0 + math.exp(-z))
    return prob, f"BRTI ${ref:,.2f} vs strike ${strike:,.2f} ({minutes_left:.1f}m left)"


def shrink_probability(
    raw_model_p_yes: float,
    market_mid_yes: float,
    *,
    weight: float,
    min_p: float,
    max_p: float,
) -> float:
    conservative = market_mid_yes + weight * (raw_model_p_yes - market_mid_yes)
    conservative = max(min_p, min(max_p, conservative))
    return max(0.0, min(1.0, conservative))


def compute_net_edges(
    conservative_p_yes: float,
    yes_ask: float,
    no_ask: float,
    *,
    taker_fee_rate: float,
    slippage_buffer: float,
    uncertainty_buffer: float,
) -> tuple[float, float, float, float]:
    yes_fee = estimate_taker_fee_per_contract(yes_ask, taker_fee_rate=taker_fee_rate)
    no_fee = estimate_taker_fee_per_contract(no_ask, taker_fee_rate=taker_fee_rate)
    yes_net = (
        conservative_p_yes
        - yes_ask
        - yes_fee
        - slippage_buffer
        - uncertainty_buffer
    )
    no_net = (
        (1.0 - conservative_p_yes)
        - no_ask
        - no_fee
        - slippage_buffer
        - uncertainty_buffer
    )
    return yes_net, no_net, yes_fee, no_fee


def select_best_side(yes_net: float, no_net: float) -> tuple[str, float]:
    candidates = [("yes", yes_net), ("no", no_net)]
    side, edge = max(candidates, key=lambda x: x[1])
    return side, edge


def min_net_edge_for_regime(regime: str, settings: Settings) -> float:
    if regime == "late":
        return settings.late_min_net_edge
    if regime == "mid":
        return settings.mid_min_net_edge
    return 1.0


def evaluate_trade_decision(
    market: ActiveMarket,
    brti: BrtiState,
    book: OrderBookSnapshot,
    settings: Settings,
) -> TradeDecision:
    remaining = seconds_to_close(market)
    regime = entry_regime(remaining, settings)

    if regime == "too_early":
        return _skip("SKIP_TOO_EARLY", market=market, brti=brti, book=book)
    if regime == "final_cutoff":
        return _skip("SKIP_FINAL_CUTOFF", market=market, brti=brti, book=book)

    brti_ok, brti_reason = validate_brti_for_entry(brti, settings)
    if not brti_ok:
        return _skip(brti_reason, market=market, brti=brti, book=book)

    if book.age_ms > settings.max_orderbook_age_ms:
        return _skip("SKIP_STALE_ORDERBOOK", market=market, brti=brti, book=book)

    mid = market_midpoint_yes(book.yes_bid, book.yes_ask)
    if mid is None:
        return _skip("SKIP_INVALID_MARKET_MID", market=market, brti=brti, book=book)

    raw_p, detail = estimate_raw_yes_probability(market, brti)
    conservative_p = shrink_probability(
        raw_p,
        float(mid),
        weight=settings.model_edge_weight,
        min_p=settings.min_model_probability,
        max_p=settings.max_model_probability,
    )

    if book.yes_ask is None or book.no_ask is None:
        return _skip(
            "SKIP_INVALID_MARKET_MID",
            market=market,
            brti=brti,
            book=book,
            raw_p=raw_p,
            conservative_p=conservative_p,
        )

    yes_ask = float(book.yes_ask)
    no_ask = float(book.no_ask)
    yes_net, no_net, yes_fee, no_fee = compute_net_edges(
        conservative_p,
        yes_ask,
        no_ask,
        taker_fee_rate=settings.taker_fee_rate,
        slippage_buffer=settings.max_slippage,
        uncertainty_buffer=settings.uncertainty_buffer,
    )

    selected_side, best_edge = select_best_side(yes_net, no_net)
    min_edge = min_net_edge_for_regime(regime, settings)
    selected_ask = ask_for_side(book, selected_side)
    selected_price = float(selected_ask) if selected_ask is not None else None

    decision = TradeDecision(
        should_trade=False,
        skip_reason=None,
        selected_side=selected_side,
        entry_price=selected_price,
        raw_model_probability=raw_p,
        market_mid_yes_probability=float(mid),
        conservative_yes_probability=conservative_p,
        yes_ask=yes_ask,
        no_ask=no_ask,
        yes_bid=float(book.yes_bid) if book.yes_bid else None,
        no_bid=float(book.no_bid) if book.no_bid else None,
        yes_fee=yes_fee,
        no_fee=no_fee,
        yes_net_edge=yes_net,
        no_net_edge=no_net,
        seconds_remaining=remaining,
        regime=regime,
        slippage_buffer=settings.max_slippage,
        uncertainty_buffer=settings.uncertainty_buffer,
        brti_age_ms=brti_age_ms(brti),
        brti_source=brti.source,
        detail=detail,
    )

    entry_price = decision.entry_price
    if entry_price is None:
        decision.skip_reason = "SKIP_INVALID_MARKET_MID"
        return decision

    if entry_price < settings.min_entry_price or entry_price > settings.max_entry_price:
        decision.skip_reason = "SKIP_ENTRY_PRICE_OUT_OF_RANGE"
        return decision

    spread_val = spread_for_side(book, selected_side)
    if spread_val is None:
        decision.skip_reason = "SKIP_SPREAD_TOO_WIDE"
        return decision
    decision.spread = float(spread_val)
    if float(spread_val) > settings.max_spread:
        decision.skip_reason = "SKIP_SPREAD_TOO_WIDE"
        return decision

    if best_edge < min_edge:
        decision.skip_reason = "SKIP_NET_EDGE_TOO_SMALL"
        decision.detail = f"{detail} | best {selected_side.upper()} net {best_edge:.3f} < {min_edge:.3f}"
        return decision

    order_cents, contracts, size_detail = compute_fixed_order(
        entry_price=entry_price,
        order_budget_cents=settings.order_dollars_cents,
        min_order_cents=settings.min_order_cents,
        max_order_cents=settings.max_order_cents,
    )
    decision.order_budget_cents = order_cents
    decision.requested_contracts = contracts
    if contracts <= 0:
        decision.skip_reason = "SKIP_INSUFFICIENT_DEPTH"
        decision.detail = size_detail
        return decision

    depth = available_depth_for_side(book, selected_side)
    decision.available_depth = depth
    required_depth = int(math.ceil(contracts * settings.min_depth_multiple))
    if depth < required_depth:
        decision.skip_reason = "SKIP_INSUFFICIENT_DEPTH"
        decision.detail = f"depth {depth} < required {required_depth}"
        return decision

    decision.should_trade = True
    decision.detail = (
        f"{detail} | {selected_side.upper()} net {best_edge:.3f} ({regime}) | {size_detail}"
    )
    return decision


def check_price_moved(
    original_price: float,
    refreshed_book: OrderBookSnapshot,
    side: str,
    max_move: float,
) -> tuple[bool, str | None]:
    new_ask = ask_for_side(refreshed_book, side)
    if new_ask is None:
        return False, "SKIP_INVALID_MARKET_MID"
    moved = float(new_ask) - original_price
    if moved > max_move:
        return False, "SKIP_PRICE_MOVED"
    return True, None


# Backward-compatible alias
def evaluate_strike_edge(
    market: ActiveMarket,
    brti: BrtiState,
    settings: Settings,
    book: OrderBookSnapshot | None = None,
) -> TradeDecision:
    if book is None:
        from bot.orderbook import parse_orderbook

        book = parse_orderbook(
            market.ticker,
            {
                "yes": [[market.yes_bid, 100]] if market.yes_bid else [],
                "no": [[market.no_bid, 100]] if market.no_bid else [],
            },
        )
    return evaluate_trade_decision(market, brti, book, settings)
