import random

import streamlit as st

from analyzer import (
    backtest_strategies,
    compute_frequencies,
    load_draws,
    run_uniformity_tests,
    suggest_ticket,
    validate_draws,
)
from config import LOTTERIES
from scraper import run_all

st.set_page_config(page_title="Sri Lanka Lottery Lab", page_icon="🎲", layout="wide")

st.title("Sri Lanka Lottery Lab")
st.caption(
    "Statistical analysis and walk-forward strategy backtesting for NLB & DLB draws. "
    "**Fair draws are independent—outputs are suggested numbers for exploration, not predictions.**"
)

# Sidebar controls
st.sidebar.header("Controls")
options = {cfg["display_name"]: key for key, cfg in LOTTERIES.items()}
selected_name = st.sidebar.selectbox("Select Lottery", list(options.keys()))
lottery_key = options[selected_name]
cfg = LOTTERIES[lottery_key]

st.sidebar.markdown(
    f"**Board:** {cfg['board']}  \n"
    f"**Format:** `{cfg['format_type']}` ({cfg['num_count']} nums, {cfg['min_num']}–{cfg['max_num']})"
)

if st.sidebar.button("Scrape Latest Draws", use_container_width=True):
    with st.spinner("Scraping NLB & DLB..."):
        run_all()
    st.sidebar.success("Database updated!")
    st.rerun()

df = load_draws(lottery_key)
if df.empty:
    st.warning("No draws in SQLite yet. Click **Scrape Latest Draws** in the sidebar.")
    st.stop()

# Section 1: Data Health
report = validate_draws(df, cfg)
c1, c2, c3, c4 = st.columns(4)
c1.metric("Total Draws", report["total"])
c2.metric("Draw Range", report["draw_range"])
c3.metric("Missing Draws", len(report["missing_draws"]))
c4.metric("Invalid Rows", report["invalid_rows"])
st.caption(f"Date coverage: {report['date_range']}")

st.divider()

# Section 2: Suggested Sequences (NOT Predictions)
st.subheader(f"Suggested Numbers — {selected_name}")
st.info("Suggested numbers, **not a prediction**. Every valid combination has the same theoretical odds on a fair draw.")

strat = st.selectbox("Suggestion Strategy", ["Frequency-Weighted", "Hot", "Cold", "Random"])
num_tickets = st.slider("Number of tickets", 1, 10, 5)
if st.button("Generate Suggestions"):
    rng = random.Random()
    for i in range(num_tickets):
        letter, nums = suggest_ticket(df, cfg, strat, rng)
        formatted = "  ".join(f"{n:02d}" if cfg["format_type"] == "pool" else str(n) for n in nums)
        st.markdown(f"**Ticket {i + 1}:** `{letter}` — **{formatted}**")

st.divider()

# Section 3: Frequency Charts
st.subheader("Historical Frequencies")
num_counts, letter_counts = compute_frequencies(df, cfg)
col_a, col_b = st.columns([2, 1])
with col_a:
    st.markdown("**Number Frequency**")
    st.bar_chart(num_counts)
with col_b:
    st.markdown("**Letter Frequency**")
    st.bar_chart(letter_counts)

st.divider()

# Section 4: Uniformity Tests (Chi-Square + FDR)
st.subheader("Randomness Check (Chi-Square + Benjamini–Hochberg FDR)")
u_df = run_uniformity_tests(df, cfg)
st.dataframe(u_df, use_container_width=True, hide_index=True)

st.divider()

# Section 5: Walk-Forward Backtest
st.subheader("Walk-Forward Backtest: Does Any Strategy Beat Random?")
min_hist = st.slider("Minimum history window before testing", 30, max(40, len(df) - 20), min(60, len(df) // 2))
bt_df = backtest_strategies(df, cfg, min_history=min_hist)
if not bt_df.empty:
    st.dataframe(bt_df, use_container_width=True, hide_index=True)
    st.bar_chart(bt_df.set_index("Strategy")["Avg Number Matches"])