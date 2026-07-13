from __future__ import annotations

import math
from decimal import Decimal, ROUND_DOWN


def compute_fixed_order(
    *,
    entry_price: float,
    order_budget_cents: int,
    min_order_cents: int,
    max_order_cents: int,
) -> tuple[int, int, str]:
    """
    Fixed-dollar sizing with strict $10 cap.

    count = floor(order_budget / entry_price_per_contract)
    Verify count * entry_price_per_contract <= max_order_cents
    """
    if entry_price <= 0 or entry_price >= 1:
        return 0, 0, "invalid entry price"

    price_cents = int(math.floor(entry_price * 100))
    if price_cents <= 0:
        return 0, 0, "entry price rounds to zero cents"

    budget = min(order_budget_cents, max_order_cents)
    count = budget // price_cents
    if count <= 0:
        return 0, 0, f"budget ${budget / 100:.2f} below 1 contract @ ${entry_price:.2f}"

    spent_cents = count * price_cents
    if spent_cents > max_order_cents:
        count = max_order_cents // price_cents
        spent_cents = count * price_cents

    if spent_cents < min_order_cents:
        return 0, 0, f"spend ${spent_cents / 100:.2f} below min ${min_order_cents / 100:.2f}"

    # Decimal verification
    price = Decimal(str(entry_price)).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    spent = price * Decimal(count)
    if float(spent) * 100 > max_order_cents + 0.01:
        count -= 1
        spent_cents = count * price_cents
        if count <= 0:
            return 0, 0, "decimal cap rejected order"

    return spent_cents, count, f"{count} @ ${entry_price:.2f} = ${spent_cents / 100:.2f}"


def kelly_fraction(fair_prob: float, market_price: float) -> float:
    """Full Kelly fraction for a binary contract bought at market_price."""
    if market_price <= 0 or market_price >= 1:
        return 0.0
    b = (1.0 - market_price) / market_price
    q = 1.0 - fair_prob
    if b <= 0:
        return 0.0
    full_kelly = (fair_prob * b - q) / b
    return max(0.0, full_kelly)


def compute_order_cents(
    *,
    balance_cents: int,
    fair_prob: float,
    market_price: float,
    reserve_cents: int,
    fixed_order_cents: int,
    balance_pct: float,
    use_kelly: bool,
    kelly_fraction_mult: float,
    min_order_cents: int,
    max_order_cents: int,
) -> tuple[int, str]:
    """Backward-compatible wrapper — fixed $10 profile only."""
    if fixed_order_cents > 0:
        spent, count, detail = compute_fixed_order(
            entry_price=market_price,
            order_budget_cents=fixed_order_cents,
            min_order_cents=min_order_cents,
            max_order_cents=max_order_cents,
        )
        available = max(0, balance_cents - reserve_cents)
        if spent > available:
            return 0, f"available ${available / 100:.2f} below order ${spent / 100:.2f}"
        if count <= 0:
            return 0, detail
        return spent, detail

    available = max(0, balance_cents - reserve_cents)
    if available < min_order_cents:
        return 0, f"available ${available / 100:.2f} below min order"
    size = min(int(available * balance_pct), max_order_cents, available)
    return size, f"pct=${size / 100:.2f}"
