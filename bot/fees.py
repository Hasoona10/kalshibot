"""Kalshi fee estimation.

Kalshi taker fees vary by series and fee schedule. This module isolates the
fee formula so it can be updated without touching strategy logic.
"""

from __future__ import annotations

from decimal import Decimal


def estimate_taker_fee_per_contract(
    price: float | Decimal,
    *,
    taker_fee_rate: float = 0.07,
) -> float:
    """
    Estimated taker fee for one contract at ``price`` (0-1 dollars).

    Initial formula: fee = TAKER_FEE_RATE * price * (1 - price)
    """
    p = Decimal(str(price))
    rate = Decimal(str(taker_fee_rate))
    fee = rate * p * (Decimal("1") - p)
    return float(fee)
