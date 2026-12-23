import hashlib
import shutil
from datetime import datetime
from pathlib import Path
import pandas as pd

SCREENER_ACTIVE = Path("data/screener_stocks.csv")
SCREENER_ARCHIVE = Path("data/screener_archive")
PARQUET_FALLBACK = Path("data/symbol_metadata.parquet")


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize_symbols(s: pd.Series) -> pd.Series:
    return (
        s.astype(str)
        .str.strip()
        .str.upper()
        .str.replace(".NS", "", regex=False)
    )


def _read_screener_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    df["symbol"] = normalize_symbols(df["Instrument"])
    df["sector"] = df["Sector"].astype(str).str.strip()
    return (
        df[["symbol", "sector"]]
        .loc[lambda d: (d["symbol"] != "") & (d["sector"] != "")]
        .drop_duplicates(subset=["symbol"], keep="last")
        .reset_index(drop=True)
    )


def load_sector_metadata(archive_on_change: bool = False) -> tuple[pd.DataFrame, str]:
    archives = (
        sorted(SCREENER_ARCHIVE.glob("screener_*.csv"))
        if SCREENER_ARCHIVE.exists()
        else []
    )

    # 1. Primary: latest screener_stocks.csv
    if SCREENER_ACTIVE.exists() and SCREENER_ACTIVE.stat().st_size > 0:
        if archive_on_change:
            active_hash = _file_sha256(SCREENER_ACTIVE)
            latest_archive = archives[-1] if archives else None
            if latest_archive is None or _file_sha256(latest_archive) != active_hash:
                SCREENER_ARCHIVE.mkdir(parents=True, exist_ok=True)
                stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
                shutil.copy2(SCREENER_ACTIVE, SCREENER_ARCHIVE / f"screener_{stamp}.csv")

        return _read_screener_csv(SCREENER_ACTIVE), f"active:{SCREENER_ACTIVE.name}"

    # 2. Fallback 1: last archived screener CSV
    if archives:
        latest_csv = archives[-1]
        return _read_screener_csv(latest_csv), f"archive:{latest_csv.name}"

    # 3. Fallback 2: existing Parquet cache
    if PARQUET_FALLBACK.exists():
        pq = pd.read_parquet(PARQUET_FALLBACK)
        col = "sector" if "sector" in pq.columns else "industry"
        pq["symbol"] = normalize_symbols(pq["symbol"])
        pq["sector"] = pq[col].astype(str).str.strip()
        out = pq[["symbol", "sector"]].drop_duplicates(subset=["symbol"], keep="last")
        return out, f"parquet:{PARQUET_FALLBACK.name}"

    return pd.DataFrame(columns=["symbol", "sector"]), "none"
