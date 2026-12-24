import io
from datetime import datetime, timedelta
from pathlib import Path
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

from scripts.sector_source import load_sector_metadata, normalize_symbols

st.set_page_config(
    page_title="NSE Pro Momentum & Breadth",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.title("📈 NSE Momentum, Breadth & 52W High")

with st.expander("⚙️ Customize Filter Settings", expanded=False):
    col1, col2 = st.columns(2)
    with col1:
        min_gain_pct = st.number_input("Min Momentum Gain (%)", min_value=1.0, max_value=100.0, value=15.0, step=1.0)
        lookback_days = st.number_input("Momentum Window (Trading Days)", min_value=2, max_value=30, value=5, step=1)
    with col2:
        min_turnover_cr = st.number_input("Min Avg Traded Value (₹ Cr)", min_value=1.0, max_value=1000.0, value=50.0, step=5.0)
        near_52w_pct = st.number_input("Within % of 52-Week High", min_value=0.5, max_value=25.0, value=5.0, step=0.5)
        min_52w_turnover_cr = st.number_input("Min Turnover for 52W High (₹ Cr)", min_value=0.0, max_value=500.0, value=10.0, step=5.0)

SLASH = chr(47)
NSE_HOME = "https:" + SLASH * 2 + "www." + "nse" + "india.com"
NIFTY_BASE = "https:" + SLASH * 2 + "www." + "nifty" + "indices.com" + SLASH + "IndexConstituent" + SLASH
NSE_ARCH = "https:" + SLASH * 2 + "nsearchives." + "nse" + "india.com" + SLASH

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "application/json,text/csv,text/html,*/*",
    "Referer": NSE_HOME + SLASH,
}


def _sector_cache_key() -> str:
    parts = []
    for p in (
        Path("data/screener_stocks.csv"),
        Path("data/symbol_metadata.parquet"),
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
def get_screener_sector_map(cache_key: str) -> tuple[dict[str, str], str]:
    df, src = load_sector_metadata(archive_on_change=False)
    if df.empty:
        return {}, src
    return dict(zip(df["symbol"], df["sector"])), src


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
                temp_df["TURNOVER_CR"] = pd.to_numeric(temp_df["TURNOVER_LACS"], errors="coerce") / 100.0

                all_dfs.append(temp_df[["SYMBOL", "DATE", "CLOSE_PRICE", "PREV_CLOSE", "TURNOVER_CR"]])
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


def render_copy_nse_symbols_button(symbols: list[str], label: str = "📋 Copy NSE:SYMBOL List"):
    if not symbols:
        st.caption("No unique symbols to copy.")
        return

    unique_syms = sorted(set(normalize_symbols(pd.Series(symbols)).tolist()))
    unique_syms = [s for s in unique_syms if s]
    formatted = ", ".join(f"NSE:{s}" for s in unique_syms)
    safe_js_text = formatted.replace("\\", "\\\\").replace("`", "\\`").replace("$", "\\$")

    components.html(
        f"""
        <div style="display:flex; align-items:center; gap:10px; margin:6px 0 10px 0; flex-wrap:wrap;">
            <button id="copyBtn" onclick="copySyms()" style="
                background:#1f6feb; color:#fff; border:none; border-radius:8px;
                padding:8px 14px; font-size:13px; font-weight:600; cursor:pointer;">
                {label} ({len(unique_syms)})
            </button>
            <span id="copyStatus" style="font-size:12px; color:#4caf50;"></span>
        </div>
        <script>
        function copySyms() {{
            const txt = `{safe_js_text}`;
            const status = document.getElementById("copyStatus");
            if (navigator.clipboard && navigator.clipboard.writeText) {{
                navigator.clipboard.writeText(txt).then(() => {{
                    status.textContent = "Copied!";
                }}).catch(() => fallbackCopy(txt, status));
            }} else {{
                fallbackCopy(txt, status);
            }}
        }}
        function fallbackCopy(txt, status) {{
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


def compute_stock_rs_sector_ranking(
    df: pd.DataFrame,
    dates: list,
    window_days: int,
    min_stocks: int = 3,
    min_10d_turnover_cr: float = 20.0,
) -> pd.DataFrame:
    if len(dates) <= window_days:
        return pd.DataFrame()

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
        return pd.DataFrame()

    # Stock-first universe percentile RS (0-100, no external benchmark)
    stocks["Ret_%"] = ((stocks["P_END"] - stocks["P_START"]) / stocks["P_START"]) * 100.0
    stocks["Stock_RS_Pct"] = stocks["Ret_%"].rank(pct=True) * 100.0
    stocks["Top10_Hit"] = stocks["Stock_RS_Pct"] >= 90.0
    stocks["Top20_Hit"] = stocks["Stock_RS_Pct"] >= 80.0

    sec = (
        stocks.groupby("Sector", as_index=False)
        .agg(
            Stocks=("SYMBOL", "nunique"),
            Avg_Stock_RS=("Stock_RS_Pct", "mean"),
            Med_Stock_RS=("Stock_RS_Pct", "median"),
            Top20_Pct=("Top20_Hit", lambda s: s.mean() * 100.0),
            Top10_Count=("Top10_Hit", "sum"),
            Med_Ret_Pct=("Ret_%", "median"),
            Avg_10D_TO_Cr=("AVG_10D_TO_CR", "median"),
        )
    )
    sec = sec[sec["Stocks"] >= min_stocks].copy()
    if sec.empty:
        return pd.DataFrame()

    sec["Sector_RS_Score"] = 0.6 * sec["Avg_Stock_RS"] + 0.4 * sec["Top20_Pct"]
    sec = sec.sort_values(
        ["Sector_RS_Score", "Med_Stock_RS", "Top10_Count"],
        ascending=[False, False, False],
    ).reset_index(drop=True)
    sec["Rank"] = sec.index + 1
    return sec


if st.button("🔄 Refresh Data Now"):
    st.cache_data.clear()

with st.spinner("Fetching NSE Bhavcopy, 52W Highs & Sectors..."):
    raw_df = fetch_nse_bhavcopy_history(calendar_days=90)
    screener_map, sector_source = get_screener_sector_map(_sector_cache_key())
    sector_map = dict(load_sector_mapping())
    sector_map.update(screener_map)
    df_52w, date_52w = fetch_nse_52w_high()

if raw_df.empty:
    st.error("Could not fetch NSE archive files right now. NSE may be updating EOD files. Tap Refresh in a few minutes.")
    st.stop()

st.caption(f"Sector source: `{sector_source}` ({len(screener_map)} screener symbols)")

unique_dates = sorted(raw_df["DATE"].unique())
latest_date = unique_dates[-1]
latest_day_df = raw_df[raw_df["DATE"] == latest_date].copy()

latest_day_df["Daily_Chg_%"] = ((latest_day_df["CLOSE_PRICE"] - latest_day_df["PREV_CLOSE"]) / latest_day_df["PREV_CLOSE"]) * 100.0
up_4_count = int((latest_day_df["Daily_Chg_%"] >= 4.0).sum())
down_4_count = int((latest_day_df["Daily_Chg_%"] <= -4.0).sum())
breadth_ratio = round(up_4_count / down_4_count, 2) if down_4_count > 0 else float(up_4_count)

if breadth_ratio < 0.4:
    bg_color = "#4a1212"
    border_color = "#ff4b4b"
    status_label = "🔴 Bearish Breadth (< 0.4)"
elif breadth_ratio > 3.0:
    bg_color = "#0f3d24"
    border_color = "#00c853"
    status_label = "🟢 Bullish Breadth (> 3.0)"
else:
    bg_color = "#262730"
    border_color = "#ffa726"
    status_label = "🟡 Neutral Breadth (0.4 – 3.0)"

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

raw_df["Gain_%"] = raw_df.groupby("SYMBOL")["CLOSE_PRICE"].pct_change(periods=lookback_days) * 100.0
raw_df["Avg_Val_Cr"] = (
    raw_df.groupby("SYMBOL")["TURNOVER_CR"]
    .transform(lambda x: x.rolling(window=lookback_days).mean())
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


def render_momentum_table(trading_days_count, key_prefix, enable_copy_unique=False):
    target_dates = unique_dates[-trading_days_count:]
    sub_df = raw_df[raw_df["DATE"].isin(target_dates)]
    hits = sub_df[
        (sub_df["Gain_%"] >= min_gain_pct) &
        (sub_df["Avg_Val_Cr"] > min_turnover_cr)
    ].copy()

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

    if enable_copy_unique:
        render_copy_nse_symbols_button(hits["SYMBOL"].tolist())

    sec_counts = hits.groupby("Sector")["SYMBOL"].nunique().sort_values(ascending=False)
    st.markdown("**Top Sectors:** " + " | ".join([f"`{s} ({c})`" for s, c in sec_counts.head(6).items()]))

    display_df = hits.sort_values(["DATE", "Gain_%"], ascending=[False, False])[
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
        hide_index=True
    )


tab_1w, tab_1m, tab_rs, tab_weekly_sec, tab_52w, tab_breadth = st.tabs([
    "⚡ 1 Week (15%+)",
    "📅 1 Month (15%+)",
    "📈 RS Sector Rank",
    "📆 Weekly Sectors (2M)",
    "🏔️ Near 52W High",
    "📊 1M Breadth"
])

with tab_1w:
    render_momentum_table(5, "1w", enable_copy_unique=False)

with tab_1m:
    render_momentum_table(22, "1m", enable_copy_unique=True)

with tab_rs:
    st.subheader("📈 1-Week & 1-Month Stock-First RS Sector Ranking")
    c1, c2 = st.columns(2)
    with c1:
        min_sec_stocks = st.slider("Min stocks in sector", 1, 15, 3, key="rs_min_stocks")
    with c2:
        min_10d_turnover = st.number_input(
            "Min 10D avg trade value (₹ Cr)",
            min_value=0.0,
            max_value=500.0,
            value=20.0,
            step=5.0,
            key="rs_min_10d_to",
        )

    rs_1w = compute_stock_rs_sector_ranking(raw_df, unique_dates, 5, min_sec_stocks, min_10d_turnover)
    rs_1m = compute_stock_rs_sector_ranking(raw_df, unique_dates, 22, min_sec_stocks, min_10d_turnover)

    if rs_1w.empty or rs_1m.empty:
        st.info("Not enough liquid stocks match the ₹20 Cr 10D filter for this ranking.")
    else:
        st.caption(
            "Stock-first RS (0–100 percentile within liquidity-filtered EQ pool) • "
            "Sector Score = `0.6 × Avg Stock RS + 0.4 × Top-20% Breadth`."
        )
        merged_rs = pd.merge(
            rs_1w[["Sector", "Rank", "Sector_RS_Score", "Med_Stock_RS", "Top20_Pct", "Stocks"]].rename(
                columns={
                    "Rank": "1W_Rank",
                    "Sector_RS_Score": "1W_Score",
                    "Med_Stock_RS": "1W_Med_RS",
                    "Top20_Pct": "1W_Top20%",
                    "Stocks": "1W_Stocks",
                }
            ),
            rs_1m[["Sector", "Rank", "Sector_RS_Score", "Med_Stock_RS", "Top20_Pct"]].rename(
                columns={
                    "Rank": "1M_Rank",
                    "Sector_RS_Score": "1M_Score",
                    "Med_Stock_RS": "1M_Med_RS",
                    "Top20_Pct": "1M_Top20%",
                }
            ),
            on="Sector",
            how="inner",
        )
        merged_rs["Shift"] = merged_rs["1M_Rank"] - merged_rs["1W_Rank"]
        merged_rs = merged_rs.sort_values(["1W_Rank", "1M_Rank"]).reset_index(drop=True)

        view_mode = st.radio("Chart view", ["1W Sector RS Score", "1M Sector RS Score"], horizontal=True, key="rs_mode")
        chart_col = "1W_Score" if view_mode.startswith("1W") else "1M_Score"
        st.bar_chart(merged_rs.set_index("Sector")[chart_col].head(15))

        st.dataframe(
            merged_rs[
                ["1W_Rank", "1M_Rank", "Shift", "Sector", "1W_Score", "1M_Score", "1W_Med_RS", "1M_Med_RS", "1W_Top20%", "1W_Stocks"]
            ].style.format({
                "Shift": "{:+d}",
                "1W_Score": "{:.1f}",
                "1M_Score": "{:.1f}",
                "1W_Med_RS": "{:.1f}",
                "1M_Med_RS": "{:.1f}",
                "1W_Top20%": "{:.0f}%",
            }),
            use_container_width=True,
            hide_index=True,
        )

with tab_weekly_sec:
    st.subheader("📆 Weekly Top Sectors (Past 2 Months)")
    cutoff_date = latest_date - timedelta(days=63)
    w_df = raw_df[
        (raw_df["DATE"] >= cutoff_date) &
        (raw_df["Gain_%"] >= min_gain_pct) &
        (raw_df["Avg_Val_Cr"] > min_turnover_cr)
    ].copy()

    if w_df.empty:
        st.info("No momentum triggers found in the past 2 months with current filters.")
    else:
        w_df["Week_Start"] = w_df["DATE"].dt.to_period("W-SUN").apply(lambda p: p.start_time)
        w_df["Week_Label"] = w_df["Week_Start"].dt.strftime("%d-%b-%Y")

        week_order = (
            w_df[["Week_Start", "Week_Label"]]
            .drop_duplicates()
            .sort_values("Week_Start", ascending=False)
        )
        week_labels = week_order["Week_Label"].tolist()

        ctrl1, ctrl2 = st.columns([2, 1])
        with ctrl1:
            selected_week = st.selectbox("Select Week", ["All Weeks (Trending)"] + week_labels, key="wk_sel")
        with ctrl2:
            min_wk_stocks = st.number_input("Min Stocks", min_value=1, max_value=20, value=1, step=1, key="wk_min_stocks")

        grouped = (
            w_df.groupby(["Week_Start", "Week_Label", "Sector"])
            .agg(
                Unique_Stocks=("SYMBOL", "nunique"),
                Stocks_List=("SYMBOL", lambda s: ", ".join(sorted(set(s)))),
            )
            .reset_index()
        )
        grouped = grouped[grouped["Unique_Stocks"] >= min_wk_stocks].copy()

        rank_records = []
        for idx, wk in enumerate(week_labels):
            sub = grouped[grouped["Week_Label"] == wk].sort_values(
                ["Unique_Stocks", "Sector"], ascending=[False, True]
            ).reset_index(drop=True)
            for pos, row in sub.iterrows():
                rank_records.append({
                    "Week_Label": wk,
                    "Week_Idx": idx,
                    "Sector": row["Sector"],
                    "Rank": pos + 1,
                    "Unique_Stocks": int(row["Unique_Stocks"]),
                    "Stocks_List": row["Stocks_List"],
                })
        ranked_df = pd.DataFrame(rank_records)

        if ranked_df.empty:
            st.info("No sectors meet the minimum stock count for this filter.")
        else:
            top3_counts = ranked_df[ranked_df["Rank"] <= 3].groupby("Sector").size().to_dict()
            prev_rank_map = {}
            if len(week_labels) >= 2:
                prev_wk = week_labels[1]
                prev_rank_map = (
                    ranked_df[ranked_df["Week_Label"] == prev_wk]
                    .set_index("Sector")["Rank"]
                    .to_dict()
                )

            if selected_week == "All Weeks (Trending)":
                summary_rows = []
                for sec, grp in ranked_df.groupby("Sector"):
                    latest_row = grp.sort_values("Week_Idx").iloc[0]
                    weeks_active = grp["Week_Label"].nunique()
                    total_stock_hits = int(grp["Unique_Stocks"].sum())
                    top3_wk = int(top3_counts.get(sec, 0))
                    prev_rk = prev_rank_map.get(sec)
                    delta_txt = (
                        f"↑{prev_rk - int(latest_row['Rank'])}"
                        if prev_rk is not None and prev_rk > int(latest_row["Rank"])
                        else (f"↓{int(latest_row['Rank']) - prev_rk}" if prev_rk is not None and prev_rk < int(latest_row["Rank"]) else "—")
                    )
                    summary_rows.append({
                        "Sector": sec,
                        "Latest Wk #": int(latest_row["Rank"]),
                        "vs Prev Wk": delta_txt,
                        "Top-3 Wks": top3_wk,
                        "Active Wks": weeks_active,
                        "2M Stock-Wks": total_stock_hits,
                    })
                trend_df = pd.DataFrame(summary_rows).sort_values(
                    ["Top-3 Wks", "2M Stock-Wks", "Latest Wk #"],
                    ascending=[False, False, True],
                )
                st.bar_chart(trend_df.set_index("Sector")["2M Stock-Wks"].head(12))
                st.dataframe(trend_df, use_container_width=True, hide_index=True)

                for wk in week_labels[:4]:
                    wk_sub = ranked_df[ranked_df["Week_Label"] == wk].head(5)
                    with st.expander(f"Week of {wk} — Top 5 Sectors", expanded=(wk == week_labels[0])):
                        for _, r in wk_sub.iterrows():
                            st.markdown(f"**#{int(r['Rank'])} {r['Sector']}** ({int(r['Unique_Stocks'])} stocks): `{r['Stocks_List']}`")
            else:
                wk_sub = ranked_df[ranked_df["Week_Label"] == selected_week].sort_values("Rank")
                st.bar_chart(wk_sub.set_index("Sector")["Unique_Stocks"].head(12))
                st.dataframe(
                    wk_sub[["Rank", "Sector", "Unique_Stocks", "Stocks_List"]].rename(columns={
                        "Rank": "#",
                        "Unique_Stocks": "Unique Stocks",
                        "Stocks_List": "Qualifying Tickers",
                    }),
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
