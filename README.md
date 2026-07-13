# Kalshi BTC 15m Bot

Trades [Kalshi KXBTC15M](https://kalshi.com/markets/kxbtc15m/bitcoin-price-up-down) — **Bitcoin price up/down every 15 minutes**.

## Run (auto-restarts on crash)

```powershell
cd C:\Users\Hasan\kalshi-btc-15m
.\.venv\Scripts\python run.py
```

## What's new

- **Auto-restart** — `run.py` supervises the bot and restarts after crashes
- **Dynamic sizing** — bets `% of balance` minus a cash reserve (not flat $10)
- **Quarter-Kelly cap** — won't oversize when edge is small
- **Real daily P&L** — tracks balance vs start-of-day; stops after `MAX_DAILY_LOSS_DOLLARS`
- **Persistent state** — `data/bot_state.json` survives restarts (no double-betting same window)

## Sizing example (~$20 balance)

| Setting | Value | Effect |
|---------|-------|--------|
| `BALANCE_RESERVE_DOLLARS` | 5 | Always keep $5 untouched |
| `ORDER_BALANCE_PCT` | 0.40 | 40% of ($20 − $5) = $6 max |
| `KELLY_FRACTION` | 0.25 | Kelly may cap lower (~$1.66 on strong edge) |
| `MAX_ORDER_DOLLARS` | 12 | Hard ceiling per trade |

Set `USE_KELLY=false` to always use the full 40% pct sizing.

## Key settings

| Variable | Default | Purpose |
|----------|---------|---------|
| `BALANCE_RESERVE_DOLLARS` | 5 | Buffer so one loss doesn't halt trading |
| `ORDER_BALANCE_PCT` | 0.40 | Fraction of deployable balance per trade |
| `MAX_DAILY_LOSS_DOLLARS` | 8 | Stop trading after this daily drawdown |
| `RESTART_DELAY_SECONDS` | 10 | Pause before auto-restart |
| `MIN_EDGE` | 0.04 | Min fair-vs-ask edge to enter |

**No bot guarantees profit.** Start in demo or with small balance first.
