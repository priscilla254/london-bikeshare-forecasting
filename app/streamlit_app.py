"""STUB: dashboard placeholder.

Run with: streamlit run app/streamlit_app.py  (needs the `model` extra)

Planned pages: data collection health (from the quality reports), area
forecast map, backtest results against baselines, and the SIMULATED
experiment. Nothing is shown until those stages exist.
"""

import streamlit as st

st.set_page_config(page_title="London bike-share forecasting", layout="wide")
st.title("London bike-share forecasting")
st.info(
    "Work in progress. Data collection is running; the forecast and the "
    "**simulated** incentive experiment have not been built yet."
)
