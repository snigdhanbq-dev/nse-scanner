from pathlib import Path
import time
import pandas as pd
import yfinance as yf

OHLCV_DIR = Path("data/ohlcv")
OUT_PATH = Path("data/symbol_metadata.parquet")

# Load existing cache
if OUT_PATH.exists():
    cache_df = pd.read_parquet(OUT_PATH)
    cached_symbols = set(cache_df["symbol"].astype(str).str.upper())
else:
    cache_df = pd.DataFrame(columns=["symbol", "industry"])
    cached_symbols = set()

# Find symbols from your per-stock parquet files
universe = sorted({p.stem.upper().replace(".NS", "") for p in OHLCV_DIR.glob("*.parquet")})
pending = [s for s in universe if s not in cached_symbols]

print(f"Total: {len(universe)} | Already cached: {len(cached_symbols)} | New to fetch: {len(pending)}")

rows = []
for i, sym in enumerate(pending, 1):
    try:
        info = yf.Ticker(f"{sym}.NS").info or {}
        industry = info.get("industry") or "Unknown"
    except Exception:
        industry = "Unknown"

    rows.append({"symbol": sym, "industry": industry})

    # Checkpoint every 50 stocks
    if i % 50 == 0 or i == len(pending):
        new_df = pd.DataFrame(rows)
        cache_df = (
            pd.concat([cache_df, new_df], ignore_index=True)
            .drop_duplicates(subset=["symbol"], keep="last")
        )
        OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        cache_df.to_parquet(OUT_PATH, index=False)
        rows.clear()
        print(f"Saved {i}/{len(pending)} -> {OUT_PATH}")

    time.sleep(0.35)
