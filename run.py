"""Supervised entry point — auto-restarts the bot on crash."""
from bot.runner import run_supervised

if __name__ == "__main__":
    run_supervised()
