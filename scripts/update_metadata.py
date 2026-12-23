import io
import time
from pathlib import Path
import pandas as pd
import requests
import yfinance as yf

OHLCV_DIR = Path("data/ohlcv")
SYMBOLS_FILE = Path("data/symbols.csv")
OUT_PATH = Path("data/symbol_metadata.parquet")

NSE_EQUITY_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
MAX_NEW_PER_RUN = 150  # Keep GitHub Actions fast and reduce throttling


def load_nse_universe() -> list[str]:
    symbols = set()

    if OHLCV_DIR.exists():
        symbols.update(
            p.stem.upper().replace(".NS", "") for p in OHLCV_DIR.glob("*.parquet")
        )

    if SYMBOLS_FILE.exists():
        sym_df = pd.read_csv(SYMBOLS_FILE)
        col = "SYMBOL" if "SYMBOL" in sym_df.columns else "symbol"
        if col in sym_df.columns:
            symbols.update(
                sym_df[col]
                .astype(str)
                .str.strip()
                .str.upper()
                .str.replace(".NS", "", regex=False)
            )

    try:
        resp = requests.get(
            NSE_EQUITY_URL,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=20,
        )
        resp.raise_for_status()
        eq_df = pd.read_csv(io.StringIO(resp.text))
        eq_df.columns = [c.strip().upper() for c in eq_df.columns]
        if "SERIES" in eq_df.columns:
            eq_df = eq_df[eq_df["SERIES"].astype(str).str.strip() == "EQ"]
        if "SYMBOL" in eq_df.columns:
            symbols.update(eq_df["SYMBOL"].astype(str).str.strip().str.upper())
    except Exception as exc:
        print(f"Warning: could not fetch EQUITY_L.csv ({exc})")

    return sorted(s for s in symbols if s and s != "NAN")


# Load existing cache
if OUT_PATH.exists():
    cache_df = pd.read_parquet(OUT_PATH)[["symbol", "industry"]]
    cached_symbols = set(cache_df["symbol"].astype(str).str.upper())
else:
    cache_df = pd.DataFrame(columns=["symbol", "industry"])
    cached_symbols = set()

universe = load_nse_universe()
pending = [s for s in universe if s not in cached_symbols][:MAX_NEW_PER_RUN]

print(
    f"Universe: {len(universe)} | Cached: {len(cached_symbols)} | Batch to fetch: {len(pending)}"
)

rows = []
for i, sym in enumerate(pending, 1):
    industry = None
    try:
        info = yf.Ticker(f"{sym}.NS").info or {}
        val = info.get("industry")
        if isinstance(val, str) and val.strip():
            industry = val.strip()
    except Exception:
        industry = None

    if industry:
        rows.append({"symbol": sym, "industry": industry})

    if i % 50 == 0 or i == len(pending):
        if rows:
            new_df = pd.DataFrame(rows)
            cache_df = (
                pd.concat([cache_df, new_df], ignore_index=True)
                .drop_duplicates(subset=["symbol"], keep="last")
                .sort_values("symbol")
                .reset_index(drop=True)
            )
            OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
            cache_df.to_parquet(OUT_PATH, index=False)
            rows.clear()
        print(f"Processed {i}/{len(pending)} | Total cached industries: {len(cache_df)}")

    time.sleep(0.5)
