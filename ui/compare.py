"""Page "Compare planners" (for product analysis only). Its body is compare_page() in app.py, which app.py hands over in
session state on every run, so this page shares the sidebar inputs and helpers of the travellers' page."""

import streamlit as st

st.session_state["_compare_page"]()
