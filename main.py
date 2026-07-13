from __future__ import annotations

import argparse
import sys

from bot.pnl import RiskTracker
from bot.runner import main as run_main


def _clear_halt() -> None:
    from bot.config import load_settings

    settings = load_settings()
    RiskTracker(settings).clear_halt()
    print("Kill switch cleared. Review state before re-enabling live trading.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Kalshi BTC 15m sniper bot")
    parser.add_argument(
        "--clear-halt",
        action="store_true",
        help="Manually clear trading kill switch in bot state",
    )
    args, _ = parser.parse_known_args()
    if args.clear_halt:
        _clear_halt()
        return
    run_main()


if __name__ == "__main__":
    main()
