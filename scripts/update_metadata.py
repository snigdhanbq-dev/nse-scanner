import time
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd
import requests

OHLCV_DIR = Path("data/ohlcv")
META_PATH = Path("data/symbol_metadata.parquet")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    ),
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
}


def get_nse_session() -> requests.Session:
  s = requests.Session()
  s.headers.update(HEADERS)
  s.get("https://www.nseindia.com", timeout=15)
  return s


def fetch_industry(session: requests.Session, symbol: str) -> dict:
  url = f"https://www.nseindia.com/api/quote-equity?symbol={symbol}"
  try:
    r = session.get(url, timeout=15)
    r.raise_for_status()
    info = r.json().get("industryInfo", {})
    return {
        "symbol": symbol,
        "macro": info.get("macro") or "Unclassified",
        "sector": info.get("sector") or "Unclassified",
        "industry": info.get("industry") or "Unclassified",
        "basic_industry": info.get("basicIndustry") or "Unclassified",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
  except Exception:
    return {
        "symbol": symbol,
        "macro": "Unclassified",
        "sector": "Unclassified",
        "industry": "Unclassified",
        "basic_industry": "Unclassified",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def main():
  active_symbols = sorted(p.stem.upper() for p in OHLCV_DIR.glob("*.parquet"))

  if META_PATH.exists():
    meta_df = pd.read_parquet(META_PATH)
    known = set(
        meta_df.loc[meta_df["industry"] != "Unclassified", "symbol"].str.upper()
    )
  else:
    meta_df = pd.DataFrame(
        columns=[
            "symbol",
            "macro",
            "sector",
            "industry",
            "basic_industry",
            "updated_at",
        ]
    )
    known = set()

  missing = [s for s in active_symbols if s not in known]
  if not missing:
    print("All symbols already mapped. Nothing to fetch.")
    return

  print(
      f"Fetching industry metadata for {len(missing)} new/unclassified"
      " symbols..."
  )
  session = get_nse_session()
  new_rows = []
  for sym in missing:
    new_rows.append(fetch_industry(session, sym))
    time.sleep(0.5)

  new_df = pd.DataFrame(new_rows)
  updated = (
      pd.concat([meta_df, new_df], ignore_index=True)
      .drop_duplicates(subset=["symbol"], keep="last")
      .sort_values("symbol")
      .reset_index(drop=True)
  )

  META_PATH.parent.mkdir(parents=True, exist_ok=True)
  updated.to_parquet(META_PATH, index=False)
  print(f"Saved {len(updated)} rows to {META_PATH}")


if __name__ == "__main__":
  main()
