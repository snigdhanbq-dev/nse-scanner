import io
from datetime import datetime, timedelta
from pathlib import Path
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

from scripts.sector_source import load_sector_metadata, normalize_symbols

st.set_page_config(
    page_title="🇮🇳 AD EOD DASHBOARD",
    page_icon="🇮🇳",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
        .block-container {
            padding-top: 1.2rem;
            padding-left: 0.75rem;
            padding-right: 0.75rem;
            max-width: 100%;
        }
        div[data-baseweb="tab-list"] {
            flex-wrap: wrap;
            gap: 4px;
        }
        button[data-baseweb="tab"] {
            padding: 6px 10px !important;
            font-size: 12px !important;
        }
        div[data-testid="stDataFrame"] {
            width: 100%;
        }
        div[data-testid="stDataFrame"] > div {
            overflow-x: auto !important;
        }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("🇮🇳 AD EOD DASHBOARD")

with st.expander("⚙️ Customize Filter Settings", expanded=False):
    col1, col2 = st.columns(2)
    with col1:
        min_gain_pct = st.number_input("Min Momentum Gain (%)", min_value=1.0, max_value=100.0, value=15.0, step=1.0)
        lookback_days = st.number_input("Momentum Window (Trading Days)", min_value=2, max_value=30, value=5, step=1)
        up6_min_pct = st.number_input("Daily Move Threshold (%)", min_value=1.0, max_value=25.0, value=6.0, step=0.5)
    with col2:
        min_turnover_cr = st.number_input("Min Avg Traded Value (₹ Cr)", min_value=1.0, max_value=1000.0, value=50.0, step=5.0)
        near_52w_pct = st.number_input("Within % of 52-Week High", min_value=0.5, max_value=25.0, value=5.0, step=0.5)
        min_52w_turnover_cr = st.number_input("Min Turnover for 52W High (₹ Cr)", min_value=0.0, max_value=500.0, value=10.0, step=5.0)
        up6_min_to_cr = st.number_input("Min Daily Trade Value for 6%+ List (₹ Cr)", min_value=1.0, max_value=1000.0, value=50.0, step=5.0)

SLASH = chr(47)
NSE_HOME = "https:" + SLASH * 2 + "www." + "nse" + "india.com"
NIFTY_BASE = "https:" + SLASH * 2 + "www." + "nifty" + "indices.com" + SLASH + "IndexConstituent" + SLASH
NSE_ARCH = "https:" + SLASH * 2 + "nsearchives." + "nse" + "india.com" + SLASH
EQUITY_L_URL = NSE_ARCH + "content" + SLASH + "equities" + SLASH + "EQUITY_L.csv"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "application/json,text/csv,text/html,*/*",
    "Referer": NSE_HOME + SLASH,
}


def _sector_cache_key() -> str:
    parts = []
    for p in (
        Path("data/screener_stocks.csv"),
        Path("screener_stocks.csv"),
        Path("data/symbol_metadata.parquet"),
        Path("data/EQUITY_L.csv"),
    ):
        if p.exists():
            st_ = p.stat()
            parts.append(f"{p}:{st_.st_size}:{st_.st_mtime_ns}")
    archive_dir = Path("data/screener_archive")
    if archive_dir.exists():
        archives = sorted(archive_dir.glob("screener_*.csv"))
        if archives:
            latest = archives[-1]
            st_ = latest.stat()
            parts.append(f"{latest}:{st_.st_size}:{st_.st_mtime_ns}")
    return "|".join(parts) if parts else "empty"


@st.cache_data(show_spinner=False)
def get_screener_fundamentals(cache_key: str) -> tuple[pd.DataFrame, str]:
    for candidate in (Path("data/screener_stocks.csv"), Path("screener_stocks.csv")):
        if candidate.exists():
            df = pd.read_csv(candidate)
            df.columns = [c.strip() for c in df.columns]
            sym_col = "Instrument" if "Instrument" in df.columns else ("SYMBOL" if "SYMBOL" in df.columns else None)
            if sym_col:
                df["SYMBOL"] = normalize_symbols(df[sym_col])
                df["MCAP_CR"] = pd.to_numeric(df.get("Market Cap (Cr)"), errors="coerce")
                df["SNAP_TO_CR"] = pd.to_numeric(df.get("Trade Value (Cr)"), errors="coerce")
                df["SECTOR_SNAP"] = df.get("Sector", "").astype(str).str.strip()
                df = df[df["SYMBOL"] != ""].drop_duplicates(subset=["SYMBOL"], keep="first")
                return df[["SYMBOL", "MCAP_CR", "SNAP_TO_CR", "SECTOR_SNAP"]], str(candidate)

    meta_df, src = load_sector_metadata(archive_on_change=False)
    if meta_df.empty:
        return pd.DataFrame(columns=["SYMBOL", "MCAP_CR", "SNAP_TO_CR", "SECTOR_SNAP"]), src
    out = pd.DataFrame({
        "SYMBOL": normalize_symbols(meta_df["symbol"]),
        "MCAP_CR": pd.to_numeric(meta_df.get("market_cap_cr"), errors="coerce"),
        "SNAP_TO_CR": pd.NA,
        "SECTOR_SNAP": meta_df.get("sector", "").astype(str).str.strip(),
    })
    return out, src


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_nse_equity_list(cache_key: str) -> tuple[pd.DataFrame, str]:
    df_eq = pd.DataFrame()
    source = ""

    try:
        resp = requests.get(EQUITY_L_URL, headers=HEADERS, timeout=12)
        if resp.status_code == 200 and "SYMBOL" in resp.text[:300]:
            df_eq = pd.read_csv(io.StringIO(resp.text))
            source = "NSE EQUITY_L.csv (live)"
    except Exception:
        df_eq = pd.DataFrame()

    if df_eq.empty:
        local_eq = Path("data/EQUITY_L.csv")
        if local_eq.exists():
            df_eq = pd.read_csv(local_eq)
            source = "data/EQUITY_L.csv (local)"

    if df_eq.empty:
        return pd.DataFrame(), "unavailable"

    df_eq.columns = [c.strip().strip('"') for c in df_eq.columns]
    sym_col = next((c for c in df_eq.columns if c.upper() == "SYMBOL"), None)
    name_col = next((c for c in df_eq.columns if "NAME" in c.upper()), None)
    series_col = next((c for c in df_eq.columns if c.upper() == "SERIES"), None)
    date_col = next((c for c in df_eq.columns if "LISTING" in c.upper()), None)

    if not sym_col or not date_col:
        return pd.DataFrame(), source

    out = pd.DataFrame()
    out["SYMBOL"] = normalize_symbols(df_eq[sym_col])
    out["Company Name"] = df_eq[name_col].astype(str).str.strip() if name_col else out["SYMBOL"]
    out["SERIES"] = df_eq[series_col].astype(str).str.strip().str.upper() if series_col else "EQ"
    out["LISTING_DATE"] = pd.to_datetime(df_eq[date_col], errors="coerce")

    out = out[(out["SERIES"] == "EQ") & (out["SYMBOL"] != "") & out["LISTING_DATE"].notna()].copy()
    out = out.drop_duplicates(subset=["SYMBOL"], keep="first")
    return out, source


@st.cache_data(ttl=86400)
def load_sector_mapping():
    sector_dict = {}
    files = ["ind_nifty500list.csv", "ind_niftytotalmarket_list.csv"]
    for fname in files:
        try:
            r = requests.get(NIFTY_BASE + fname, headers=HEADERS, timeout=10)
            if r.status_code == 200 and "Symbol" in r.text[:200]:
                df_idx = pd.read_csv(io.StringIO(r.text))
                df_idx.columns = [c.strip() for c in df_idx.columns]
                for _, row in df_idx.iterrows():
                    sym = str(row.get("Symbol", "")).strip().upper()
                    ind = str(row.get("Industry", "")).strip()
                    if sym and ind and sym not in sector_dict:
                        sector_dict[sym] = ind
        except Exception:
            continue
    return sector_dict


@st.cache_data(ttl=604800, show_spinner=False)
def fetch_missing_sectors(missing_symbols):
    extra_map = {}
    if not missing_symbols:
        return extra_map
    session = requests.Session()
    session.headers.update(HEADERS)
    try:
        session.get(NSE_HOME, timeout=8)
    except Exception:
        return extra_map

    for sym in missing_symbols[:80]:
        try:
            api_url = NSE_HOME + SLASH + "api" + SLASH + f"quote-equity?symbol={sym}"
            resp = session.get(api_url, timeout=5)
            if resp.status_code == 200:
                data = resp.json()
                ind_info = data.get("industryInfo", {})
                sec = ind_info.get("sector") or ind_info.get("basicIndustry") or ind_info.get("industry")
                if sec:
                    extra_map[sym] = str(sec).strip()
        except Exception:
            continue
    return extra_map


def _normalize_band_value(val) -> str:
    if pd.isna(val):
        return ""
    s = str(val).strip().upper()
    if not s or s in {"NAN", "NONE", "NA", "N/A", "-", "NO BAND", "NOBAND", "NO_BAND"}:
        return "NO BAND"
    digits = "".join(ch for ch in s if ch.isdigit())
    if digits in {"10", "20"}:
        return digits
    if "NO" in s and "BAND" in s:
        return "NO BAND"
    return s


@st.cache_data(ttl=21600, show_spinner=False)
def fetch_nse_bhavcopy_history(calendar_days=90):
    all_dfs = []
    today = datetime.now()

    for i in range(calendar_days):
        dt = today - timedelta(days=i)
        if dt.weekday() >= 5:
            continue

        date_str = dt.strftime("%d%m%Y")
        url = NSE_ARCH + "products" + SLASH + "content" + SLASH + f"sec_bhavdata_full_{date_str}.csv"

        try:
            resp = requests.get(url, headers=HEADERS, timeout=8)
            if resp.status_code == 200 and "SYMBOL" in resp.text[:150]:
                temp_df = pd.read_csv(io.StringIO(resp.text))
                temp_df.columns = [c.strip() for c in temp_df.columns]
                temp_df["SYMBOL"] = temp_df["SYMBOL"].astype(str).str.strip().str.upper()
                temp_df["SERIES"] = temp_df["SERIES"].astype(str).str.strip()

                temp_df = temp_df[temp_df["SERIES"] == "EQ"].copy()
                temp_df["DATE"] = pd.to_datetime(dt.strftime("%Y-%m-%d"))
                temp_df["CLOSE_PRICE"] = pd.to_numeric(temp_df["CLOSE_PRICE"], errors="coerce")
                temp_df["PREV_CLOSE"] = pd.to_numeric(temp_df["PREV_CLOSE"], errors="coerce")
                temp_df["LOW_PRICE"] = pd.to_numeric(temp_df["LOW_PRICE"], errors="coerce")
                temp_df["TURNOVER_CR"] = pd.to_numeric(temp_df["TURNOVER_LACS"], errors="coerce") / 100.0

                band_col = next(
                    (c for c in temp_df.columns if "BAND" in c.upper() or c.upper() in {"PB", "PRICE_BAND"}),
                    None,
                )
                if band_col:
                    temp_df["PRICE_BAND"] = temp_df[band_col].apply(_normalize_band_value)
                else:
                    temp_df["PRICE_BAND"] = ""

                all_dfs.append(
                    temp_df[["SYMBOL", "DATE", "CLOSE_PRICE", "PREV_CLOSE", "LOW_PRICE", "TURNOVER_CR", "PRICE_BAND"]]
                )
        except Exception:
            continue

    if not all_dfs:
        return pd.DataFrame()

    combined = pd.concat(all_dfs, ignore_index=True)
    combined = combined.sort_values(["SYMBOL", "DATE"]).reset_index(drop=True)
    return combined


@st.cache_data(ttl=21600, show_spinner=False)
def fetch_nse_52w_high():
    today = datetime.now()
    for i in range(10):
        dt = today - timedelta(days=i)
        if dt.weekday() >= 5:
            continue
        date_str = dt.strftime("%d%m%Y")
        url = NSE_ARCH + "content" + SLASH + f"CM_52_wk_High_low_{date_str}.csv"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=8)
            if resp.status_code == 200 and "SYMBOL" in resp.text[:300]:
                lines = resp.text.splitlines()
                start_idx = next(
                    (idx for idx, line in enumerate(lines) if line.startswith('"SYMBOL"') or line.startswith("SYMBOL")),
                    0,
                )
                df_52 = pd.read_csv(io.StringIO("\n".join(lines[start_idx:])))
                df_52.columns = [c.strip().strip('"') for c in df_52.columns]
                if "SYMBOL" in df_52.columns and "Adjusted_52_Week_High" in df_52.columns:
                    df_52["SYMBOL"] = df_52["SYMBOL"].astype(str).str.strip().str.upper()
                    df_52["SERIES"] = df_52["SERIES"].astype(str).str.strip()
                    df_52 = df_52[df_52["SERIES"] == "EQ"].copy()
                    df_52["52W_HIGH"] = pd.to_numeric(df_52["Adjusted_52_Week_High"], errors="coerce")
                    return df_52[["SYMBOL", "52W_HIGH"]], dt.strftime("%d-%b-%Y")
        except Exception:
            continue
    return pd.DataFrame(), ""


def render_copy_nse_symbols_button(
    symbols: list[str],
    label: str = "📋 Copy NSE:SYMBOL List",
    key_suffix: str = "",
    preserve_order: bool = False,
):
    if not symbols:
        st.caption("No unique symbols to copy.")
        return

    normed = [s for s in normalize_symbols(pd.Series(symbols)).tolist() if s]
    if preserve_order:
        unique_syms = list(dict.fromkeys(normed))
    else:
        unique_syms = sorted(set(normed))

    formatted = ", ".join(f"NSE:{s}" for s in unique_syms)
    safe_js_text = formatted.replace("\\", "\\\\").replace("`", "\\`").replace("$", "\\$")
    safe_suffix = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in key_suffix)
    btn_id = f"copyBtn_{safe_suffix}" if safe_suffix else "copyBtn"
    status_id = f"copyStatus_{safe_suffix}" if safe_suffix else "copyStatus"
    fn_name = f"copySyms_{safe_suffix or 'default'}"

    components.html(
        f"""
        <div style="display:flex; align-items:center; gap:10px; margin:6px 0 10px 0; flex-wrap:wrap;">
            <button id="{btn_id}" onclick="{fn_name}()" style="
                background:#1f6feb; color:#fff; border:none; border-radius:8px;
                padding:8px 14px; font-size:13px; font-weight:600; cursor:pointer;">
                {label} ({len(unique_syms)})
            </button>
            <span id="{status_id}" style="font-size:12px; color:#4caf50;"></span>
        </div>
        <script>
        function {fn_name}() {{
            const txt = `{safe_js_text}`;
            const status = document.getElementById("{status_id}");
            if (navigator.clipboard && navigator.clipboard.writeText) {{
                navigator.clipboard.writeText(txt).then(() => {{
                    status.textContent = "Copied!";
                }}).catch(() => fallbackCopy_{safe_suffix or 'default'}(txt, status));
            }} else {{
                fallbackCopy_{safe_suffix or 'default'}(txt, status);
            }}
        }}
        function fallbackCopy_{safe_suffix or 'default'}(txt, status) {{
            const ta = document.createElement("textarea");
            ta.value = txt;
            document.body.appendChild(ta);
            ta.select();
            try {{
                document.execCommand("copy");
                status.textContent = "Copied!";
            }} catch (e) {{
                status.textContent = "Long-press box below to copy";
            }}
            document.body.removeChild(ta);
        }}
        </script>
        """,
        height=52,
    )
    with st.expander("View / Manual Copy List", expanded=False):
        st.code(formatted, language=None)


def compute_stock_rs_window(
    df: pd.DataFrame,
    dates: list,
    window_days: int,
    min_stocks: int = 1,
    min_10d_turnover_cr: float = 20.0,
    rs_threshold: float = 80.0,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    if len(dates) <= window_days:
        return pd.DataFrame(), pd.DataFrame()

    end_date = dates[-1]
    start_date = dates[-(window_days + 1)]
    liq_dates = dates[-min(10, len(dates)):]

    start_slice = df[df["DATE"] == start_date][["SYMBOL", "CLOSE_PRICE"]].rename(
        columns={"CLOSE_PRICE": "P_START"}
    )
    end_slice = df[df["DATE"] == end_date][["SYMBOL", "Sector", "CLOSE_PRICE"]].rename(
        columns={"CLOSE_PRICE": "P_END"}
    )
    liq_10d = (
        df[df["DATE"].isin(liq_dates)]
        .groupby("SYMBOL", as_index=False)["TURNOVER_CR"]
        .agg(AVG_10D_TO_CR="mean", DAYS_10D="count")
    )

    stocks = (
        end_slice.merge(start_slice, on="SYMBOL", how="inner")
        .merge(liq_10d, on="SYMBOL", how="inner")
    )
    stocks = stocks[
        (stocks["P_START"] > 0)
        & (stocks["P_END"] > 0)
        & (stocks["DAYS_10D"] >= min(5, len(liq_dates)))
    ].copy()

    if min_10d_turnover_cr > 0:
        stocks = stocks[stocks["AVG_10D_TO_CR"] >= min_10d_turnover_cr].copy()
    if stocks.empty:
        return pd.DataFrame(), pd.DataFrame()

    stocks["Ret_%"] = ((stocks["P_END"] - stocks["P_START"]) / stocks["P_START"]) * 100.0
    stocks["Stock_RS_Pct"] = stocks["Ret_%"].rank(pct=True) * 100.0

    rs_stocks = stocks[stocks["Stock_RS_Pct"] >= rs_threshold].copy()
    if rs_stocks.empty:
        return pd.DataFrame(), pd.DataFrame()

    sec = (
        rs_stocks.groupby("Sector", as_index=False)
        .agg(RS80_Count=("SYMBOL", "nunique"))
    )
    sec = sec[sec["RS80_Count"] >= min_stocks].copy()
    if sec.empty:
        return pd.DataFrame(), pd.DataFrame()

    sec = sec.sort_values(["RS80_Count", "Sector"], ascending=[False, True]).reset_index(drop=True)
    sec["Rank"] = sec.index + 1
    return sec, rs_stocks


if st.button("🔄 Refresh Data Now"):
    st.cache_data.clear()

cache_key = _sector_cache_key()

with st.spinner("Fetching NSE Bhavcopy, 52W Highs, EQUITY_L & Sectors..."):
    raw_df = fetch_nse_bhavcopy_history(calendar_days=90)
    fund_df, sector_source = get_screener_fundamentals(cache_key)
    screener_map = (
        dict(zip(fund_df["SYMBOL"], fund_df["SECTOR_SNAP"]))
        if not fund_df.empty and "SECTOR_SNAP" in fund_df.columns
        else {}
    )
    sector_map = dict(load_sector_mapping())
    sector_map.update({k: v for k, v in screener_map.items() if v})
    df_52w, date_52w = fetch_nse_52w_high()
    eq_list_df, eq_source = fetch_nse_equity_list(cache_key)

if raw_df.empty:
    st.error("Could not fetch NSE archive files right now. NSE may be updating EOD files. Tap Refresh in a few minutes.")
    st.stop()

unique_dates = sorted(raw_df["DATE"].unique())
latest_date = unique_dates[-1]
latest_day_df = raw_df[raw_df["DATE"] == latest_date].copy()

latest_day_df["Daily_Chg_%"] = ((latest_day_df["CLOSE_PRICE"] - latest_day_df["PREV_CLOSE"]) / latest_day_df["PREV_CLOSE"]) * 100.0
up_4_count = int((latest_day_df["Daily_Chg_%"] >= 4.0).sum())
down_4_count = int((latest_day_df["Daily_Chg_%"] <= -4.0).sum())
breadth_ratio = round(up_4_count / down_4_count, 2) if down_4_count > 0 else float(up_4_count)

if breadth_ratio < 0.4:
    bg_color, border_color, status_label = "#4a1212", "#ff4b4b", "🔴 Bearish Breadth (< 0.4)"
elif breadth_ratio > 3.0:
    bg_color, border_color, status_label = "#0f3d24", "#00c853", "🟢 Bullish Breadth (> 3.0)"
else:
    bg_color, border_color, status_label = "#262730", "#ffa726", "🟡 Neutral Breadth (0.4 – 3.0)"

st.markdown(
    f"""
    <div style="background-color:{bg_color}; border:2px solid {border_color}; border-radius:12px; padding:14px; margin-bottom:16px;">
        <div style="font-size:13px; color:#cccccc; margin-bottom:4px;">
            Market Breadth ({latest_date.strftime('%d-%b-%Y')}) • <b>{status_label}</b>
        </div>
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
            <div><span style="font-size:13px; color:#aaa;">Up ≥ 4%:</span> <b style="font-size:20px; color:#4caf50;">{up_4_count}</b></div>
            <div><span style="font-size:13px; color:#aaa;">Down ≤ -4%:</span> <b style="font-size:20px; color:#ff5252;">{down_4_count}</b></div>
            <div><span style="font-size:13px; color:#aaa;">Up/Down Ratio:</span> <b style="font-size:22px; color:{border_color};">{breadth_ratio:.2f}</b></div>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

raw_df = raw_df.sort_values(["SYMBOL", "DATE"]).reset_index(drop=True)
raw_df["Gain_%"] = raw_df.groupby("SYMBOL")["CLOSE_PRICE"].pct_change(periods=lookback_days) * 100.0
raw_df["Avg_Val_Cr"] = (
    raw_df.groupby("SYMBOL")["TURNOVER_CR"]
    .transform(lambda x: x.rolling(window=lookback_days).mean())
)
raw_df["EMA_50"] = (
    raw_df.groupby("SYMBOL")["CLOSE_PRICE"]
    .transform(lambda x: x.ewm(span=50, adjust=False).mean())
)

latest_ema_map = (
    raw_df[raw_df["DATE"] == latest_date]
    .set_index("SYMBOL")[["CLOSE_PRICE", "EMA_50"]]
)
latest_ema_map["Dist_EMA50_%"] = (
    (latest_ema_map["CLOSE_PRICE"] - latest_ema_map["EMA_50"]) / latest_ema_map["EMA_50"]
) * 100.0
ema_ok_symbols = set(
    latest_ema_map[
        (latest_ema_map["EMA_50"] > 0) & (latest_ema_map["Dist_EMA50_%"] >= -5.0)
    ].index
)

norm_symbols = normalize_symbols(raw_df["SYMBOL"])
qualifying_syms = raw_df[
    (raw_df["Gain_%"] >= min_gain_pct) & (raw_df["Avg_Val_Cr"] > min_turnover_cr)
]["SYMBOL"].unique().tolist()
missing_syms = [s for s in qualifying_syms if s not in sector_map]
if missing_syms:
    with st.spinner("Resolving sectors for mid/small-cap stocks..."):
        sector_map.update(fetch_missing_sectors(tuple(sorted(missing_syms))))

raw_df["Sector"] = norm_symbols.map(sector_map).fillna("Other / Mid-Smallcap")
raw_df["Date"] = raw_df["DATE"].dt.strftime("%d-%b-%Y")


def render_momentum_table(
    trading_days_count,
    key_prefix,
    enable_copy_unique=False,
    allowed_bands=None,
    min_ema50_dist_pct=None,
):
    target_dates = unique_dates[-min(trading_days_count, len(unique_dates)):]
    sub_df = raw_df[raw_df["DATE"].isin(target_dates)]
    hits = sub_df[
        (sub_df["Gain_%"] >= min_gain_pct) &
        (sub_df["Avg_Val_Cr"] > min_turnover_cr)
    ].copy()

    if allowed_bands is not None and "PRICE_BAND" in hits.columns:
        non_empty_bands = hits["PRICE_BAND"].astype(str).str.strip()
        if (non_empty_bands != "").any():
            hits = hits[hits["PRICE_BAND"].isin(allowed_bands)].copy()

    if min_ema50_dist_pct is not None:
        hits = hits[hits["SYMBOL"].isin(ema_ok_symbols)].copy()

    st.caption(
        f"Showing **{len(hits)}** triggers across **{hits['SYMBOL'].nunique()}** stocks "
        f"({target_dates[0].strftime('%d-%b')} to {target_dates[-1].strftime('%d-%b-%Y')})."
    )

    if hits.empty:
        st.info("No stocks matched the filter criteria in this timeframe.")
        return

    sectors = ["All Sectors"] + sorted(hits["Sector"].unique().tolist())
    sel_sec = st.selectbox("Filter by Sector", sectors, key=f"sec_{key_prefix}")
    if sel_sec != "All Sectors":
        hits = hits[hits["Sector"] == sel_sec]

    hits = hits.sort_values(["DATE", "Gain_%"], ascending=[False, False])

    if enable_copy_unique:
        unique_hits_symbols = list(dict.fromkeys(hits["SYMBOL"].tolist()))
        render_copy_nse_symbols_button(
            unique_hits_symbols,
            key_suffix=key_prefix,
            preserve_order=True,
        )

    sec_counts = hits.groupby("Sector")["SYMBOL"].nunique().sort_values(ascending=False)
    st.markdown("**Top Sectors:** " + " | ".join([f"`{s} ({c})`" for s, c in sec_counts.head(6).items()]))

    display_df = hits[
        ["Date", "SYMBOL", "Sector", "Gain_%", "Avg_Val_Cr", "CLOSE_PRICE"]
    ].rename(columns={
        "SYMBOL": "Stock",
        "Gain_%": f"{lookback_days}D Gain %",
        "Avg_Val_Cr": f"{lookback_days}D Avg Val (Cr)",
        "CLOSE_PRICE": "Close (₹)"
    })
    st.dataframe(
        display_df.style.format({
            f"{lookback_days}D Gain %": "{:.2f}%",
            f"{lookback_days}D Avg Val (Cr)": "₹{:.1f}",
            "Close (₹)": "₹{:.2f}"
        }),
        use_container_width=True,
        hide_index=True,
        column_config={
            "Date": st.column_config.TextColumn(width="small"),
            "Stock": st.column_config.TextColumn(width="small"),
            "Sector": st.column_config.TextColumn(width="medium"),
        },
    )


tab_1w, tab_2m, tab_up6, tab_rs, tab_ipo, tab_52w, tab_breadth = st.tabs([
    "⚡ 1 Week (15%+)",
    "📅 2 Months (15%+)",
    "🚀 Up ≥6% (5D)",
    "📈 RS Sector Rank",
    "🆕 IPO (6M)",
    "🏔️ Near 52W High",
    "📊 1M Breadth"
])

with tab_1w:
    render_momentum_table(5, "1w", enable_copy_unique=False)

with tab_2m:
    render_momentum_table(
        44,
        "2m",
        enable_copy_unique=True,
        allowed_bands={"10", "20", "NO BAND"},
        min_ema50_dist_pct=-5.0,
    )

with tab_up6:
    st.subheader(f"🚀 Up ≥ {up6_min_pct:.1f}% from Prev Close or Day Low (Past 5 Days)")
    st.caption(
        f"Filter: Daily trade value ≥ ₹{up6_min_to_cr:.0f} Cr • "
        f"Close ≥ +{up6_min_pct:.1f}% from **Prev Close** OR **Day Low**."
    )

    last_5_dates = sorted(unique_dates[-5:], reverse=True)
    u6_df = raw_df[raw_df["DATE"].isin(last_5_dates)].copy()

    u6_df["From_Prev_%"] = ((u6_df["CLOSE_PRICE"] - u6_df["PREV_CLOSE"]) / u6_df["PREV_CLOSE"]) * 100.0
    u6_df["From_Low_%"] = ((u6_df["CLOSE_PRICE"] - u6_df["LOW_PRICE"]) / u6_df["LOW_PRICE"]) * 100.0

    u6_hits = u6_df[
        (u6_df["PREV_CLOSE"] > 0)
        & (u6_df["LOW_PRICE"] > 0)
        & (u6_df["TURNOVER_CR"] >= up6_min_to_cr)
        & ((u6_df["From_Prev_%"] >= up6_min_pct) | (u6_df["From_Low_%"] >= up6_min_pct))
    ].copy()

    if u6_hits.empty:
        st.info("No stocks matched the criteria in the past 5 trading days.")
    else:
        u6_sectors = ["All Sectors"] + sorted(u6_hits["Sector"].unique().tolist())
        sel_u6_sec = st.selectbox("Filter by Sector", u6_sectors, key="sec_up6")
        if sel_u6_sec != "All Sectors":
            u6_hits = u6_hits[u6_hits["Sector"] == sel_u6_sec]

        for idx, d in enumerate(last_5_dates):
            day_df = u6_hits[u6_hits["DATE"] == d].sort_values(
                ["From_Prev_%", "From_Low_%"], ascending=[False, False]
            )
            date_lbl = d.strftime("%d-%b-%Y")
            safe_key = f"up6_{d.strftime('%Y%m%d')}"

            with st.expander(f"📅 {date_lbl} — {len(day_df)} stocks", expanded=(idx == 0)):
                if day_df.empty:
                    st.caption("No qualifying stocks on this day.")
                else:
                    render_copy_nse_symbols_button(
                        day_df["SYMBOL"].tolist(),
                        label=f"📋 Copy {date_lbl} List",
                        key_suffix=safe_key,
                    )
                    disp_u6 = day_df[
                        ["SYMBOL", "Sector", "From_Prev_%", "From_Low_%", "TURNOVER_CR", "LOW_PRICE", "PREV_CLOSE", "CLOSE_PRICE"]
                    ].rename(columns={
                        "SYMBOL": "Stock",
                        "From_Prev_%": "From Prev %",
                        "From_Low_%": "From Low %",
                        "TURNOVER_CR": "Turn (Cr)",
                        "LOW_PRICE": "Day Low (₹)",
                        "PREV_CLOSE": "Prev Close (₹)",
                        "CLOSE_PRICE": "Close (₹)",
                    })
                    st.dataframe(
                        disp_u6.style.format({
                            "From Prev %": "{:.2f}%",
                            "From Low %": "{:.2f}%",
                            "Turn (Cr)": "₹{:.1f}",
                            "Day Low (₹)": "₹{:.2f}",
                            "Prev Close (₹)": "₹{:.2f}",
                            "Close (₹)": "₹{:.2f}",
                        }),
                        use_container_width=True,
                        hide_index=True,
                        column_config={
                            "Stock": st.column_config.TextColumn(width="small"),
                            "Sector": st.column_config.TextColumn(width="medium"),
                        },
                    )

with tab_rs:
    st.subheader("📈 1-Week & 1-Month RS ≥ 80 Sector Ranking")
    st.caption(
        "Liquidity gate: ≥ ₹20 Cr 10D avg turnover • Stock RS ≥ 80 percentile (no external benchmark) • "
        "Ranked by count of qualifying stocks per sector."
    )

    rs_1w, stocks_1w = compute_stock_rs_window(raw_df, unique_dates, 5, min_stocks=1, min_10d_turnover_cr=20.0, rs_threshold=80.0)
    rs_1m, stocks_1m = compute_stock_rs_window(raw_df, unique_dates, 22, min_stocks=1, min_10d_turnover_cr=20.0, rs_threshold=80.0)

    if rs_1w.empty or rs_1m.empty:
        st.info("Not enough stocks with RS ≥ 80 and ₹20 Cr 10D avg turnover.")
    else:
        merged_rs = pd.merge(
            rs_1w[["Sector", "Rank", "RS80_Count"]].rename(columns={"Rank": "1W_Rank", "RS80_Count": "1W_RS80"}),
            rs_1m[["Sector", "Rank", "RS80_Count"]].rename(columns={"Rank": "1M_Rank", "RS80_Count": "1M_RS80"}),
            on="Sector",
            how="inner",
        )
        merged_rs["Shift"] = merged_rs["1M_Rank"] - merged_rs["1W_Rank"]
        merged_rs = merged_rs.sort_values(["1W_Rank", "1M_Rank", "Sector"]).reset_index(drop=True)

        st.dataframe(
            merged_rs[["1W_Rank", "1M_Rank", "Shift", "Sector", "1W_RS80", "1M_RS80"]].style.format({
                "Shift": "{:+d}",
            }),
            use_container_width=True,
            hide_index=True,
            column_config={
                "1W_Rank": st.column_config.NumberColumn(width="small"),
                "1M_Rank": st.column_config.NumberColumn(width="small"),
                "Shift": st.column_config.TextColumn(width="small"),
                "Sector": st.column_config.TextColumn(width="medium"),
            },
        )

        st.divider()
        st.subheader("🎯 RS ≥ 80 Stocks — Top 7 1W (incl. Common) + Remaining Top 7 1M")

        if stocks_1w.empty or stocks_1m.empty:
            st.info("No RS ≥ 80 stocks available for the Top-7 sector filter.")
        else:
            top7_1w_sectors = rs_1w.head(7)["Sector"].tolist()
            top7_1m_sectors = rs_1m.head(7)["Sector"].tolist()
            top7_1w_set = set(top7_1w_sectors)
            rem_1m_sectors = [s for s in top7_1m_sectors if s not in top7_1w_set]

            rank_1w_map = dict(zip(rs_1w["Sector"], rs_1w["Rank"]))
            rank_1m_map = dict(zip(rs_1m["Sector"], rs_1m["Rank"]))

            s1w_map = {
                sym: row
                for sym, row in stocks_1w.sort_values("Stock_RS_Pct", ascending=False).groupby("SYMBOL", sort=False).head(1).set_index("SYMBOL").iterrows()
            }
            s1m_map = {
                sym: row
                for sym, row in stocks_1m.sort_values("Stock_RS_Pct", ascending=False).groupby("SYMBOL", sort=False).head(1).set_index("SYMBOL").iterrows()
            }

            ordered_sectors = [("1W Top 7", sec) for sec in top7_1w_sectors] + [
                ("1M Top 7 (Rest)", sec) for sec in rem_1m_sectors
            ]

            combined_rows = []
            ordered_symbols = []
            for bucket, sec in ordered_sectors:
                src_stocks = stocks_1w[stocks_1w["Sector"] == sec] if bucket == "1W Top 7" else stocks_1m[stocks_1m["Sector"] == sec]
                syms = src_stocks.sort_values("Stock_RS_Pct", ascending=False)["SYMBOL"].unique().tolist()
                rk_1w = int(rank_1w_map[sec]) if sec in rank_1w_map else None
                rk_1m = int(rank_1m_map[sec]) if sec in rank_1m_map else None

                for sym in syms:
                    r1w = s1w_map.get(sym)
                    r1m = s1m_map.get(sym)
                    close_val = r1w["P_END"] if r1w is not None else (r1m["P_END"] if r1m is not None else None)
                    to_val = r1w["AVG_10D_TO_CR"] if r1w is not None else (r1m["AVG_10D_TO_CR"] if r1m is not None else None)
                    combined_rows.append({
                        "Bucket": bucket,
                        "Sector": sec,
                        "1W_Rk": rk_1w,
                        "1M_Rk": rk_1m,
                        "Stock": sym,
                        "1W_RS": float(r1w["Stock_RS_Pct"]) if r1w is not None else None,
                        "1M_RS": float(r1m["Stock_RS_Pct"]) if r1m is not None else None,
                        "1W_Ret_%": float(r1w["Ret_%"]) if r1w is not None else None,
                        "1M_Ret_%": float(r1m["Ret_%"]) if r1m is not None else None,
                        "10D Avg TO (Cr)": float(to_val) if to_val is not None else None,
                        "Close (₹)": float(close_val) if close_val is not None else None,
                    })
                    ordered_symbols.append(sym)

            combined_df = pd.DataFrame(combined_rows)

            st.caption(
                f"1W Top 7 (incl. common): `{', '.join(top7_1w_sectors)}` • "
                f"1M Top 7 remaining: `{', '.join(rem_1m_sectors) if rem_1m_sectors else 'None'}` • "
                f"Rows: **{len(combined_df)}**"
            )
            render_copy_nse_symbols_button(
                ordered_symbols,
                label="📋 Copy Combined Top-7 RS≥80 List",
                key_suffix="rs_top7_combined_table",
                preserve_order=True,
            )

            st.dataframe(
                combined_df.style.format({
                    "1W_Rk": "{:.0f}",
                    "1M_Rk": "{:.0f}",
                    "1W_RS": "{:.1f}",
                    "1M_RS": "{:.1f}",
                    "1W_Ret_%": "{:.2f}%",
                    "1M_Ret_%": "{:.2f}%",
                    "10D Avg TO (Cr)": "₹{:.1f}",
                    "Close (₹)": "₹{:.2f}",
                }, na_rep="—"),
                use_container_width=True,
                hide_index=True,
            )

with tab_ipo:
    st.subheader("🆕 IPO Stocks Listed in Last 6 Months (EQUITY_L + Fundamentals)")
    if eq_list_df.empty:
        st.warning("EQUITY_L.csv could not be fetched live and no local `data/EQUITY_L.csv` was found.")
    else:
        f_col1, f_col2, f_col3, f_col4 = st.columns(4)
        with f_col1:
            ipo_days = st.number_input("Listing Lookback (Days)", min_value=30, max_value=365, value=180, step=15, key="ipo_days")
        with f_col2:
            min_mcap_cr = st.number_input("Min Market Cap (₹ Cr)", min_value=0.0, max_value=500000.0, value=500.0, step=50.0, key="ipo_mcap")
        with f_col3:
            min_avg_tv_cr = st.number_input("Min Avg Trade Value (₹ Cr)", min_value=0.0, max_value=1000.0, value=10.0, step=2.0, key="ipo_tv")
        with f_col4:
            grace_days = st.number_input("Pending Cap Grace (Days)", min_value=0, max_value=15, value=5, step=1, key="ipo_grace")

        cutoff_date = latest_date - timedelta(days=int(ipo_days))
        grace_cutoff = latest_date - timedelta(days=int(grace_days))
        recent_ipos = eq_list_df[eq_list_df["LISTING_DATE"] >= cutoff_date].copy()

        liq_10d = (
            raw_df[raw_df["DATE"].isin(unique_dates[-min(10, len(unique_dates)):])]
            .groupby("SYMBOL", as_index=False)["TURNOVER_CR"]
            .mean()
            .rename(columns={"TURNOVER_CR": "AVG_10D_TO_CR"})
        )
        latest_px = latest_day_df[["SYMBOL", "CLOSE_PRICE", "TURNOVER_CR"]].rename(
            columns={"CLOSE_PRICE": "Close (₹)", "TURNOVER_CR": "Latest Turn (Cr)"}
        )

        ipo_merged = (
            recent_ipos.merge(fund_df, on="SYMBOL", how="left")
            .merge(liq_10d, on="SYMBOL", how="left")
            .merge(latest_px, on="SYMBOL", how="left")
        )
        ipo_merged["Avg Trade Value (Cr)"] = ipo_merged["AVG_10D_TO_CR"].fillna(ipo_merged["SNAP_TO_CR"])
        ipo_merged["Sector"] = ipo_merged["SYMBOL"].map(sector_map).fillna("Other / Mid-Smallcap")

        def _cap_status(row):
            mcap = row["MCAP_CR"]
            if pd.isna(mcap):
                return "Missing"
            if mcap <= 0:
                return "Pending / 0 Cr"
            return "OK"

        ipo_merged["Cap Status"] = ipo_merged.apply(_cap_status, axis=1)

        include_missing_mcap = st.checkbox("Include IPOs missing Market Cap data", value=False, key="ipo_inc_mcap")

        has_known_mcap = ipo_merged["MCAP_CR"].notna() & (ipo_merged["MCAP_CR"] > 0)
        is_unpopulated_mcap = ipo_merged["MCAP_CR"].isna() | (ipo_merged["MCAP_CR"] <= 0)
        in_grace_window = ipo_merged["LISTING_DATE"] >= grace_cutoff

        mcap_ok = (
            (has_known_mcap & (ipo_merged["MCAP_CR"] >= min_mcap_cr))
            | (is_unpopulated_mcap & (include_missing_mcap | (grace_days > 0 & in_grace_window)))
        )

        tv_ok = ipo_merged["Avg Trade Value (Cr)"].fillna(0.0) >= min_avg_tv_cr
        ipo_filt = ipo_merged[mcap_ok & tv_ok].sort_values("LISTING_DATE", ascending=False).copy()

        ipo_disp = pd.DataFrame({
            "Stock": ipo_filt["SYMBOL"],
            "Company Name": ipo_filt["Company Name"],
            "Listing Date": ipo_filt["LISTING_DATE"].dt.strftime("%d-%b-%Y"),
            "Sector": ipo_filt["Sector"],
            "Cap Status": ipo_filt["Cap Status"],
            "Market Cap (Cr)": ipo_filt["MCAP_CR"],
            "Avg Trade Value (Cr)": ipo_filt["Avg Trade Value (Cr)"],
            "Close (₹)": ipo_filt["Close (₹)"],
        })

        st.caption(
            f"Since **{cutoff_date.strftime('%d-%b-%Y')}** • "
            f"Matches: **{len(ipo_disp)}** (Known Mcap ≥ ₹{min_mcap_cr:.0f} Cr, "
            f"Pending/Missing grace: {grace_days}d, Avg TV ≥ ₹{min_avg_tv_cr:.0f} Cr)"
        )

        dl_col, cp_col = st.columns([1, 2])
        with dl_col:
            st.download_button(
                label="⬇️ Download IPO CSV",
                data=ipo_disp.to_csv(index=False).encode("utf-8"),
                file_name=f"ad_ipo_6m_{latest_date.strftime('%Y%m%d')}.csv",
                mime="text/csv",
                key="dl_ipo_csv",
            )
        with cp_col:
            render_copy_nse_symbols_button(
                ipo_disp["Stock"].tolist(),
                label="📋 Copy IPO List",
                key_suffix="ipo_6m_list",
                preserve_order=True,
            )

        st.dataframe(
            ipo_disp.style.format({
                "Market Cap (Cr)": "₹{:,.0f}",
                "Avg Trade Value (Cr)": "₹{:.1f}",
                "Close (₹)": "₹{:.2f}",
            }, na_rep="—"),
            use_container_width=True,
            hide_index=True,
        )

with tab_52w:
    if df_52w.empty:
        st.warning("Could not fetch NSE 52-Week High file right now. Try refreshing.")
    if not df_52w.empty:
        merged_52 = pd.merge(latest_day_df, df_52w, on="SYMBOL", how="inner")
        merged_52["Dist_52W_%"] = ((merged_52["52W_HIGH"] - merged_52["CLOSE_PRICE"]) / merged_52["52W_HIGH"]) * 100.0

        near_raw = merged_52[
            (merged_52["Dist_52W_%"] <= near_52w_pct) &
            (merged_52["Dist_52W_%"] >= -1.0) &
            (merged_52["TURNOVER_CR"] >= min_52w_turnover_cr)
        ].copy()

        missing_52 = [s for s in near_raw["SYMBOL"].unique() if s not in sector_map]
        if missing_52:
            sector_map.update(fetch_missing_sectors(tuple(sorted(missing_52))))

        near_raw["Sector"] = normalize_symbols(near_raw["SYMBOL"]).map(sector_map).fillna("Other / Mid-Smallcap")
        near_hits = near_raw.sort_values(["Dist_52W_%", "TURNOVER_CR"], ascending=[True, False])

        st.caption(f"Stocks within **{near_52w_pct}%** of 52W High (as of {date_52w}) with turnover ≥ ₹{min_52w_turnover_cr} Cr: **{len(near_hits)}** stocks.")

        sec_52_list = ["All Sectors"] + sorted(near_hits["Sector"].unique().tolist())
        sel_sec_52 = st.selectbox("Filter 52W High by Sector", sec_52_list, key="sec_52w")
        if sel_sec_52 != "All Sectors":
            near_hits = near_hits[near_hits["Sector"] == sel_sec_52]

        disp_52 = near_hits[
            ["SYMBOL", "Sector", "CLOSE_PRICE", "52W_HIGH", "Dist_52W_%", "TURNOVER_CR"]
        ].rename(columns={
            "SYMBOL": "Stock",
            "CLOSE_PRICE": "Close (₹)",
            "52W_HIGH": "52W High (₹)",
            "Dist_52W_%": "% From High",
            "TURNOVER_CR": "Turnover (Cr)"
        })
        st.dataframe(
            disp_52.style.format({
                "Close (₹)": "₹{:.2f}",
                "52W High (₹)": "₹{:.2f}",
                "% From High": "{:.2f}%",
                "Turnover (Cr)": "₹{:.1f}"
            }),
            use_container_width=True,
            hide_index=True
        )

with tab_breadth:
    st.subheader("📊 Past 1-Month Daily Market Breadth (+/- 4%)")
    breadth_dates = unique_dates[-22:]
    b_df = raw_df[raw_df["DATE"].isin(breadth_dates)].copy()
    b_df["Daily_Chg_%"] = ((b_df["CLOSE_PRICE"] - b_df["PREV_CLOSE"]) / b_df["PREV_CLOSE"]) * 100.0

    daily_stats = []
    for d in sorted(breadth_dates, reverse=True):
        day_slice = b_df[b_df["DATE"] == d]
        up_cnt = int((day_slice["Daily_Chg_%"] >= 4.0).sum())
        dn_cnt = int((day_slice["Daily_Chg_%"] <= -4.0).sum())
        rat = round(up_cnt / dn_cnt, 2) if dn_cnt > 0 else float(up_cnt)
        signal = "🔴 Bearish (<0.4)" if rat < 0.4 else ("🟢 Bullish (>3.0)" if rat > 3.0 else "🟡 Neutral")
        daily_stats.append({
            "Date": d.strftime("%d-%b-%Y"),
            "Up ≥ 4%": up_cnt,
            "Down ≤ -4%": dn_cnt,
            "Ratio": rat,
            "Signal": signal
        })

    breadth_hist_df = pd.DataFrame(daily_stats)

    def color_ratio(val):
        if val < 0.4:
            return "background-color: #4a1212; color: #ff4b4b; font-weight: bold;"
        elif val > 3.0:
            return "background-color: #0f3d24; color: #00c853; font-weight: bold;"
        return "color: #ffa726; font-weight: bold;"

    st.dataframe(
        breadth_hist_df.style
        .format({"Ratio": "{:.2f}"})
        .map(color_ratio, subset=["Ratio"]),
        use_container_width=True,
        hide_index=True
    )
