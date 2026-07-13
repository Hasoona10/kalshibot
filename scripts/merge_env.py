"""Merge sniper settings into .env without overwriting auth keys."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / ".env.example"
ENV = ROOT / ".env"

PRESERVE_PREFIXES = ("KALSHI_",)


def main() -> None:
    example_lines = EXAMPLE.read_text(encoding="utf-8").splitlines()
    example_vars: dict[str, str] = {}
    for line in example_lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        example_vars[key.strip()] = val.strip()

    existing: dict[str, str] = {}
    if ENV.is_file():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            existing[key.strip()] = val.strip()

    merged = dict(example_vars)
    for key, val in existing.items():
        if any(key.startswith(p) for p in PRESERVE_PREFIXES):
            merged[key] = val

    lines = [f"{k}={v}" for k, v in merged.items()]
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Updated {ENV} ({len(lines)} variables, auth preserved)")


if __name__ == "__main__":
    main()
