from __future__ import annotations

import argparse
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import pandas as pd
import yfinance as yf

DEFAULT_OUTPUT = Path("data/symbol_metadata.parquet")
COLUMNS = [
    "symbol",
    "yf_ticker",
    "sector",
    "industry",
    "quote_type",
    "status",
    "updated_at",
]


def load_existing_metadata(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=COLUMNS)
    df = pd.read_parquet(path)
    for col in COLUMNS:
        if col not in df.columns:
            df[col] = None
    return df[COLUMNS].drop_duplicates(subset=["symbol"], keep="last").reset_index(drop=True)


def normalize_symbols(symbols: Iterable[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in symbols:
        sym = str(raw).strip().upper()
        if sym.endswith(".NS"):
            sym = sym[:-3]
        if sym and sym not in seen:
            seen.add(sym)
            cleaned.append(sym)
    return cleaned


def discover_symbols_from_parquet_dir(parquet_dir: Path) -> list[str]:
    if not parquet_dir.exists():
        return []
    return normalize_symbols(p.stem for p in parquet_dir.glob("*.parquet"))


def fetch_yf_metadata(symbol: str, suffix: str = ".NS") -> dict:
    ticker_str = f"{symbol}{suffix}"
    now = datetime.now(timezone.utc).isoformat()
    try:
        info = yf.Ticker(ticker_str).info or {}
        sector = info.get("sector") or None
        industry = info.get("industry") or None
        quote_type = info.get("quoteType") or None

        status = "ok" if (sector or industry) else "missing"
        return {
            "symbol": symbol,
            "yf_ticker": ticker_str,
            "sector": sector,
            "industry": industry,
            "quote_type": quote_type,
            "status": status,
            "updated_at": now,
        }
    except Exception:
        return {
            "symbol": symbol,
            "yf_ticker": ticker_str,
            "sector": None,
            "industry": None,
            "quote_type": None,
            "status": "error",
            "updated_at": now,
        }


def save_parquet_atomic(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".parquet.tmp")
    df.sort_values("symbol").reset_index(drop=True).to_parquet(tmp_path, index=False)
    tmp_path.replace(path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Incrementally cache NSE symbol metadata via yfinance.")
    parser.add_argument("--symbols-file", type=Path, help="Optional text/CSV file with one symbol per line (or 'symbol' column).")
    parser.add_argument("--ohlcv-dir", type=Path, default=Path("data/ohlcv"), help="Directory of per-stock Parquet files.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output Parquet cache path.")
    parser.add_argument("--sleep", type=float, default=0.35, help="Delay between yfinance calls in seconds.")
    parser.add_argument("--max-new", type=int, default=0, help="Optional cap per run (0 = no cap).")
    parser.add_argument("--retry-failed", action="store_true", help="Re-check previously 'missing' or 'error' symbols.")
    args = parser.parse_args()

    if args.symbols_file and args.symbols_file.exists():
        if args.symbols_file.suffix.lower() == ".csv":
            src_df = pd.read_csv(args.symbols_file)
            col = "symbol" if "symbol" in src_df.columns else src_df.columns[0]
            universe = normalize_symbols(src_df[col].tolist())
        else:
            universe = normalize_symbols(args.symbols_file.read_text().splitlines())
    else:
        universe = discover_symbols_from_parquet_dir(args.ohlcv_dir)

    existing = load_existing_metadata(args.output)
    existing_map = existing.set_index("symbol").to_dict(orient="index") if not existing.empty else {}

    pending: list[str] = []
    for sym in universe:
        row = existing_map.get(sym)
        if row is None:
            pending.append(sym)
        elif args.retry_failed and row.get("status") in {"missing", "error"}:
            pending.append(sym)

    if args.max_new > 0:
        pending = pending[: args.max_new]

    print(f"Universe: {len(universe)} | Cached: {len(existing)} | To fetch: {len(pending)}")

    if not pending:
        if not existing.empty:
            save_parquet_atomic(existing, args.output)
        print("No new symbols to fetch.")
        return

    new_rows: list[dict] = []
    for i, sym in enumerate(pending, start=1):
        new_rows.append(fetch_yf_metadata(sym))
        if i % 50 == 0 or i == len(pending):
            merged = pd.concat([existing, pd.DataFrame(new_rows)], ignore_index=True)
            merged = merged.drop_duplicates(subset=["symbol"], keep="last")
            save_parquet_atomic(merged, args.output)
            existing = merged
            new_rows.clear()
            print(f"Checkpointed {i}/{len(pending)} symbols to {args.output}")
        time.sleep(args.sleep)

    print(f"Done. Total cached symbols: {len(existing)}")


if __name__ == "__main__":
    main()
