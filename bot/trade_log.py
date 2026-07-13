"""Structured JSONL trade logging under data/logs/."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class TradeLogger:
    def __init__(self, log_dir: Path | None = None) -> None:
        self._dir = log_dir or Path("data/logs")
        self._dir.mkdir(parents=True, exist_ok=True)

    def _append(self, filename: str, record: dict[str, Any]) -> None:
        path = self._dir / filename
        payload = {"ts_ms": int(time.time() * 1000), **record}
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, default=str) + "\n")

    def decision(self, record: dict[str, Any]) -> None:
        self._append("decisions.jsonl", record)

    def order(self, record: dict[str, Any]) -> None:
        self._append("orders.jsonl", record)

    def paper_trade(self, record: dict[str, Any]) -> None:
        self._append("paper_trades.jsonl", record)

    def settlement(self, record: dict[str, Any]) -> None:
        self._append("settlements.jsonl", record)

    def error(self, record: dict[str, Any]) -> None:
        self._append("errors.jsonl", record)
