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
