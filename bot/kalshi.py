from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

import requests
from kalshi_python_sync import Configuration, KalshiClient, PortfolioApi

from bot.auth import auth_headers, load_private_key
from bot.config import Settings
from bot.orderbook import OrderBookSnapshot, parse_orderbook


@dataclass
class ActiveMarket:
    ticker: str
    title: str
    strike: float
    open_time: datetime
    close_time: datetime
    yes_ask: float | None
    yes_bid: float | None
    no_ask: float | None
    no_bid: float | None


@dataclass
class OrderResult:
    order_id: str
    client_order_id: str
    status: str
    fill_count: int
    remaining_count: int
    requested_count: int
    average_fill_price: float | None
    raw: dict[str, Any]

    @property
    def is_filled(self) -> bool:
        return self.fill_count > 0

    @property
    def is_full_fill(self) -> bool:
        return self.fill_count == self.requested_count and self.remaining_count == 0

    @property
    def is_unfilled(self) -> bool:
        return self.fill_count == 0

    @property
    def is_partial(self) -> bool:
        return 0 < self.fill_count < self.requested_count or (
            self.fill_count > 0 and self.remaining_count > 0
        )


def _parse_dollars(value: str | float | int | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_ts(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _parse_count(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


class KalshiService:
    def __init__(self, settings: Settings) -> None:
        config = Configuration(host=settings.base_url)
        config.api_key_id = settings.api_key_id
        config.private_key_pem = settings.private_key_pem
        self._client = KalshiClient(config)
        self._portfolio = PortfolioApi(self._client)
        self._settings = settings
        self._series_ticker = settings.series_ticker
        self._private_key = load_private_key(settings.private_key_path)

    def _get_json(self, path: str, params: dict | None = None) -> dict[str, Any]:
        response = requests.get(
            f"{self._settings.base_url}{path}",
            params=params,
            timeout=15,
        )
        response.raise_for_status()
        return response.json()

    def _post_auth_json(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        sign_path = f"/trade-api/v2{path}"
        headers = auth_headers(
            self._settings.api_key_id,
            self._private_key,
            "POST",
            sign_path,
        )
        response = requests.post(
            f"{self._settings.base_url}{path}",
            headers=headers,
            json=payload,
            timeout=15,
        )
        if not response.ok:
            raise RuntimeError(f"Order failed {response.status_code}: {response.text}")
        return response.json()

    def _get_auth_json(self, path: str, params: dict | None = None) -> dict[str, Any]:
        sign_path = f"/trade-api/v2{path}"
        headers = auth_headers(
            self._settings.api_key_id,
            self._private_key,
            "GET",
            sign_path,
        )
        response = requests.get(
            f"{self._settings.base_url}{path}",
            headers=headers,
            params=params,
            timeout=15,
        )
        response.raise_for_status()
        return response.json()

    def get_balance_cents(self) -> int:
        balance = self._portfolio.get_balance()
        return int(balance.balance)

    def _to_active_market(self, m: dict[str, Any]) -> ActiveMarket | None:
        strike = m.get("floor_strike")
        if strike is None:
            strike = _parse_dollars(m.get("floor_strike_dollars"))
        open_time = _parse_ts(m.get("open_time"))
        close_time = _parse_ts(m.get("close_time"))
        if strike is None or open_time is None or close_time is None:
            return None
        return ActiveMarket(
            ticker=m["ticker"],
            title=m.get("title") or "",
            strike=float(strike),
            open_time=open_time,
            close_time=close_time,
            yes_ask=_parse_dollars(m.get("yes_ask_dollars")),
            yes_bid=_parse_dollars(m.get("yes_bid_dollars")),
            no_ask=_parse_dollars(m.get("no_ask_dollars")),
            no_bid=_parse_dollars(m.get("no_bid_dollars")),
        )

    def list_open_btc_markets(self) -> list[ActiveMarket]:
        data = self._get_json(
            "/markets",
            params={
                "series_ticker": self._series_ticker,
                "status": "open",
                "limit": 50,
            },
        )
        markets: list[ActiveMarket] = []
        for m in data.get("markets", []):
            active = self._to_active_market(m)
            if active:
                markets.append(active)
        return markets

    def get_market(self, ticker: str) -> ActiveMarket | None:
        data = self._get_json(f"/markets/{ticker}")
        market = data.get("market")
        if not market:
            return None
        return self._to_active_market(market)

    def get_orderbook(self, ticker: str) -> OrderBookSnapshot:
        data = self._get_json(f"/markets/{ticker}/orderbook")
        return parse_orderbook(ticker, data)

    def get_all_positions(self) -> dict[str, int]:
        data = self._get_auth_json("/portfolio/positions")
        positions: dict[str, int] = {}
        for pos in data.get("market_positions", []):
            ticker = pos.get("ticker")
            if not ticker:
                continue
            fp = pos.get("position_fp") or pos.get("position") or "0"
            positions[ticker] = int(float(fp))
        return positions

    def get_position_for_ticker(self, ticker: str) -> int:
        data = self._get_auth_json("/portfolio/positions", params={"ticker": ticker})
        for pos in data.get("market_positions", []):
            if pos.get("ticker") == ticker:
                fp = pos.get("position_fp") or pos.get("position") or "0"
                return int(float(fp))
        return 0

    def reconcile_positions(self, local_open: dict[str, dict]) -> tuple[bool, str]:
        """Compare local open positions with Kalshi portfolio."""
        remote = self.get_all_positions()
        remote_open = {t: p for t, p in remote.items() if p != 0}

        for ticker, info in local_open.items():
            local_count = int(info.get("contracts", 0))
            remote_count = remote_open.get(ticker, 0)
            if remote_count == 0 and local_count > 0:
                return False, f"local position {ticker} missing on Kalshi"
            if abs(remote_count) != local_count:
                return False, f"position mismatch {ticker}: local={local_count} remote={remote_count}"

        for ticker, remote_count in remote_open.items():
            if ticker not in local_open:
                return False, f"unexpected Kalshi position {ticker}={remote_count}"

        return True, "ok"

    def place_fok_order(
        self,
        *,
        ticker: str,
        side: Literal["yes", "no"],
        price_dollars: float,
        count: int,
        client_order_id: str,
        live_trading: bool,
    ) -> OrderResult:
        if count <= 0:
            raise ValueError("count must be positive")

        if side == "yes":
            book_side = "bid"
            book_price = price_dollars
        else:
            book_side = "ask"
            book_price = max(0.01, min(0.99, 1.0 - price_dollars))

        payload = {
            "ticker": ticker,
            "client_order_id": client_order_id,
            "side": book_side,
            "count": f"{count:.2f}",
            "price": f"{book_price:.4f}",
            "time_in_force": "fill_or_kill",
            "self_trade_prevention_type": "taker_at_cross",
        }

        if not live_trading:
            return OrderResult(
                order_id="paper",
                client_order_id=client_order_id,
                status="paper",
                fill_count=0,
                remaining_count=count,
                requested_count=count,
                average_fill_price=None,
                raw={"paper": True, "payload": payload},
            )

        result = self._post_auth_json("/portfolio/events/orders", payload)
        order = result.get("order") or result
        fill_count = _parse_count(order.get("fill_count") or order.get("filled_count") or 0)
        remaining = _parse_count(order.get("remaining_count") or 0)
        requested = _parse_count(order.get("count") or count)
        avg_fill = _parse_dollars(order.get("average_fill_price_dollars") or order.get("avg_fill_price"))
        return OrderResult(
            order_id=str(order.get("order_id") or ""),
            client_order_id=str(order.get("client_order_id") or client_order_id),
            status=str(order.get("status") or "unknown"),
            fill_count=fill_count,
            remaining_count=remaining,
            requested_count=requested,
            average_fill_price=avg_fill,
            raw=order,
        )

    def place_dollar_order(
        self,
        *,
        ticker: str,
        side: Literal["yes", "no"],
        price_dollars: float,
        max_cost_cents: int,
        client_order_id: str,
    ) -> str:
        """Legacy helper — prefer place_fok_order."""
        price_cents = max(1, int(round(price_dollars * 100)))
        count = max(1, max_cost_cents // price_cents)
        result = self.place_fok_order(
            ticker=ticker,
            side=side,
            price_dollars=price_dollars,
            count=count,
            client_order_id=client_order_id,
            live_trading=True,
        )
        return result.order_id
