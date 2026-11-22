from __future__ import annotations

import streamlit as st

from database import repository
from frontend import components as ui
from frontend import result_view, state


def render() -> None:
    ui.page_header("Results", "Model outputs for the selected analysis.")
    rt, _ = state.get_runtime()
    row = st.session_state.get("last_result")
    if row is None:
        ui.empty_state("No result selected", "Run an analysis, or open one from History.")
        c = st.columns(2)
        c[0].button("Combined Analysis", icon=":material/hub:", type="primary", on_click=state.goto,
                    args=("Combined Analysis",), use_container_width=True)
        c[1].button("Open History", icon=":material/history:", on_click=state.goto, args=("History",),
                    use_container_width=True)
        return
    result_view.render(row, show_raw_json=rt.show_raw_json, key="res")
