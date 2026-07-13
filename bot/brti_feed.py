from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import requests
import websockets

from bot.auth import auth_headers, load_private_key
from bot.config import Settings

logger = logging.getLogger(__name__)

COINBASE_SPOT = "https://api.coinbase.com/v2/prices/BTC-USD/spot"
KRAKEN_TICKER = "https://api.kraken.com/0/public/Ticker?pair=XBTUSD"


@dataclass
class BrtiState:
    spot: float | None
    avg_60s: float | None
    close_avg_15m: float | None = None
    source: str = "fallback"
    updated_at_ms: int | None = None
    sample_count: int | None = None
    ws_connected: bool = False

    # Back-compat
    @property
    def updated_at(self) -> datetime | None:
        if self.updated_at_ms is None:
            return None
        return datetime.fromtimestamp(self.updated_at_ms / 1000, tz=timezone.utc)


def _now_ms() -> int:
    return int(time.time() * 1000)


def brti_age_ms(brti: BrtiState) -> int | None:
    if brti.updated_at_ms is None:
        return None
    return max(0, _now_ms() - brti.updated_at_ms)


def _is_valid_price(value: float | None) -> bool:
    if value is None:
        return False
    if not math.isfinite(value):
        return False
    return value > 0


def validate_brti_for_entry(brti: BrtiState, settings: Settings) -> tuple[bool, str]:
    if settings.require_brti_for_entry:
        if brti.source != "BRTI":
            if not settings.allow_spot_fallback_trading:
                return False, "SKIP_SPOT_FALLBACK"
        if not brti.ws_connected and brti.source == "BRTI":
            return False, "SKIP_STALE_BRTI"

    if not _is_valid_price(brti.spot) or not _is_valid_price(brti.avg_60s):
        return False, "SKIP_MISSING_BRTI"

    age = brti_age_ms(brti)
    if age is None:
        return False, "SKIP_MISSING_BRTI"
    if age > settings.max_brti_age_ms:
        return False, "SKIP_STALE_BRTI"

    if not _is_valid_price(brti.avg_60s):
        return False, "SKIP_INVALID_BRTI"

    return True, "ok"


def _spot_fallback() -> BrtiState:
    prices: list[float] = []
    try:
        cb = requests.get(COINBASE_SPOT, timeout=8).json()
        prices.append(float(cb["data"]["amount"]))
    except Exception as exc:
        logger.debug("Coinbase fallback failed: %s", exc)
    try:
        kr = requests.get(KRAKEN_TICKER, timeout=8).json()
        pair = next(iter(kr["result"]))
        prices.append(float(kr["result"][pair]["c"][0]))
    except Exception as exc:
        logger.debug("Kraken fallback failed: %s", exc)

    if not prices:
        raise RuntimeError("No BTC spot fallback sources available")

    spot = sum(prices) / len(prices)
    now = _now_ms()
    return BrtiState(
        spot=spot,
        avg_60s=spot,
        source="spot-fallback",
        updated_at_ms=now,
        sample_count=len(prices),
        ws_connected=False,
    )


class BrtiFeed:
    """Background BRTI feed via Kalshi websocket, with REST spot fallback."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._private_key = load_private_key(settings.private_key_path)
        self._state: BrtiState | None = None
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._ws_connected = False

    def start(self) -> None:
        if not self._settings.use_brti_websocket:
            return
        self._thread = threading.Thread(target=self._run, name="brti-feed", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    @property
    def ws_connected(self) -> bool:
        return self._ws_connected

    def get(self) -> BrtiState:
        with self._lock:
            if self._state is not None:
                return self._state
        return _spot_fallback()

    def _set_state(self, state: BrtiState) -> None:
        with self._lock:
            self._state = state

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                asyncio.run(self._listen())
            except Exception:
                self._ws_connected = False
                logger.exception("BRTI websocket disconnected, retrying in 5s")
                time.sleep(5)

    async def _listen(self) -> None:
        headers = auth_headers(
            self._settings.api_key_id,
            self._private_key,
            "GET",
            "/trade-api/ws/v2",
        )
        async with websockets.connect(
            self._settings.ws_url,
            additional_headers=headers,
            ping_interval=20,
        ) as ws:
            self._ws_connected = True
            await ws.send(
                json.dumps(
                    {
                        "id": 1,
                        "cmd": "subscribe",
                        "params": {
                            "channels": ["cfbenchmarks_value"],
                            "index_ids": ["BRTI"],
                        },
                    }
                )
            )
            logger.info("BRTI websocket connected")

            async for raw in ws:
                if self._stop.is_set():
                    break
                data = json.loads(raw)
                if data.get("type") != "cfbenchmarks_value":
                    continue
                msg = data.get("msg", {})
                if msg.get("index_id") != "BRTI":
                    continue

                frame = json.loads(msg["data"])
                spot = float(frame["value"])
                avg_60s = float(msg["avg_60s_data"]["value"])
                close_avg = None
                if "last_60s_windowed_average_15min" in msg:
                    close_avg = float(msg["last_60s_windowed_average_15min"]["value"])

                self._set_state(
                    BrtiState(
                        spot=spot,
                        avg_60s=avg_60s,
                        close_avg_15m=close_avg,
                        source="BRTI",
                        updated_at_ms=_now_ms(),
                        sample_count=1,
                        ws_connected=True,
                    )
                )

        self._ws_connected = False
