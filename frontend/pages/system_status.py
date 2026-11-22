from __future__ import annotations

import platform
from importlib import metadata

import pandas as pd
import streamlit as st

from backend.utils import fmt_bytes
from config.settings import get_settings
from database import repository
from database.init_db import init_schema
from frontend import components as ui
from frontend import state

PACKAGES = ["streamlit", "SQLAlchemy", "psycopg", "scikit-learn", "joblib", "numpy", "pandas", "librosa",
            "soundfile", "plotly", "reportlab", "faster-whisper"]


def _ver(pkg: str) -> str:
    try:
        return metadata.version(pkg)
    except metadata.PackageNotFoundError:
        return "NOT INSTALLED"


def render() -> None:
    ui.page_header("Database & System Status", "Live connection status, table counts and environment.")
    if st.button("Re-check", icon=":material/refresh:"):
        state.db_status.clear()
    db = state.db_status()

    st.markdown(ui.chip("PostgreSQL connection", db["ok"], "connected" if db["ok"] else "failed")
                + ui.chip("Schema", db["schema_ready"], "ready" if db["schema_ready"] else "missing tables"),
                unsafe_allow_html=True)
    if db["ok"]:
        ui.kv_table([("Server", db["server_version"]), ("Database", db["database"]), ("User", db["user"]),
                     ("Round-trip latency", f"{db['latency_ms']} ms"), ("Database size", fmt_bytes(db["size_bytes"]))])
    else:
        ui.db_error_state(db["error"])

    st.markdown("#### Tables")
    if db["ok"]:
        counts, err = state.safe_db(repository.table_counts, default={})
        rows = [{"Table": t, "Exists": "yes" if db["tables_present"].get(t) else "NO",
                 "Rows": counts.get(t, "—") if db["tables_present"].get(t) else "—"} for t in db["tables_present"]]
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
        if err and db["schema_ready"]:
            st.error(err)
    st.caption("Initialising only runs CREATE … IF NOT EXISTS. It never drops tables or deletes rows.")
    if st.button("Initialise / verify schema", icon=":material/build:", type="primary"):
        try:
            init_schema()
            state.db_status.clear()
            st.success("Schema is ready.")
            st.rerun()
        except Exception as exc:  # noqa: BLE001
            st.error(str(exc))

    st.markdown("#### Environment")
    env = get_settings()
    files = [p for p in env.upload_dir.glob("*") if p.is_file() and p.name != ".gitkeep"]
    ui.kv_table([("Python", platform.python_version()), ("OS", platform.platform()),
                 ("Upload folder", f"{env.upload_dir} · {len(files)} file(s), "
                                   f"{fmt_bytes(sum(p.stat().st_size for p in files))}"),
                 ("Models folder", str(env.models_dir))] + [(p, _ver(p)) for p in PACKAGES])
