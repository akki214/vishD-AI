"""Analytics Dashboard · Model Evaluation (formal results only - never live predictions)."""
from __future__ import annotations

import json
from html import escape

import streamlit as st

from backend import analytics_reports, analytics_service
from backend.evaluation import STAGES, TEMPLATE, EvaluationError, parse_import
from backend.utils import pct
from config.settings import BASE_DIR
from database import analytics_repository as repo
from frontend import auth, state
from frontend import components as ui
from frontend import theme

EMPTY_HELP = (
    "No verified evaluation results have been imported yet, so no metrics are shown - they are never "
    "estimated. Take the confusion matrix from your training notebook, fill the JSON template "
    "(download it below) and import it here or with `python -m database.import_evaluation <file>`."
)


def _cards(r: dict, accent: str) -> None:
    cols = st.columns(6)
    items = [("Accuracy", r["accuracy"]), ("Balanced accuracy", r["balanced_accuracy"]),
             ("Precision", r["precision_score"]), ("Recall", r["recall_score"]), ("F1-score", r["f1_score"])]
    for col, (label, v) in zip(cols, items):
        with col:
            ui.kpi(label, pct(v) if v is not None else "n/a", "", accent)
    with cols[5]:
        ui.kpi("Samples", f"{r['n_eval_samples']:,}", f"{r['eval_split']} split", accent)


def _meta(r: dict) -> None:
    ui.kv_table([
        ("Model", f"{r['model_name']} ({r['model_version']})"),
        ("Dataset", f"{r['dataset_name']} · {r['dataset_version']}"), ("Evaluated on", str(r["evaluated_on"])),
        ("Train / validation / test samples", " / ".join("—" if r[k] is None else f"{r[k]:,}"
                                                         for k in ("n_train", "n_validation", "n_test"))),
        ("Positive class", r["positive_label"]),
        ("Metrics origin", r["metrics_origin"].replace("_", " ")), ("Source", r.get("source_note") or "—")])


def _series(r: dict) -> dict:
    return {"Accuracy": r["accuracy"], "Balanced accuracy": r["balanced_accuracy"], "Precision": r["precision_score"],
            "Recall": r["recall_score"], "F1-score": r["f1_score"]}


def _stage(st_no: int, d: dict) -> None:
    accent = theme.VIOLET if st_no == 1 else theme.ROSE
    st.subheader(d["title"])
    splits = [("test", "Test")] if st_no == 1 else [("validation", "Validation"), ("test", "Test")]
    have = {k: d[k] for k, _ in splits if d[k]}
    if not have:
        ui.empty_state("Not available", "No verified results for this model yet.")
        return
    for key, name in splits:
        r = d[key]
        st.markdown(f"##### {name} results")
        if not r:
            st.caption(f"No {key} results imported - nothing is shown rather than guessing.")
            continue
        _cards(r, accent)
        with st.expander(f"{name}: model, dataset and sample details"):
            _meta(r)
    series = {name: _series(d[k]) for k, name in splits if d[k]}
    st.plotly_chart(ui.metrics_bar_fig(series, f"{'Stage 1' if st_no == 1 else 'Stage 2'} evaluation metrics"),
                    use_container_width=True, key=f"mb_{st_no}")
    cm_cols = st.columns(len(have))
    for col, (key, name) in zip(cm_cols, [(k, n) for k, n in splits if d[k]]):
        r = d[key]
        with col:
            if r.get("confusion_matrix"):
                st.plotly_chart(ui.confusion_matrix_fig(r["confusion_matrix"], r["class_labels"],
                                                        f"Confusion matrix · {name.lower()} set"),
                                use_container_width=True, key=f"cm_{st_no}_{key}")
            else:
                ui.empty_state("No confusion matrix", f"The {key} results were imported without one.")


def _import_panel() -> None:
    with st.expander("Import verified evaluation results" + ("" if auth.is_admin() else " (admin only)")):
        t = st.columns(2)
        for i, stg in enumerate((1, 2)):
            tpl = dict(TEMPLATE) if stg == 1 else json.loads((BASE_DIR / "models" / "evaluation" / "stage2_evaluation_TEMPLATE.json").read_text(encoding="utf-8"))
            t[i].download_button(f"Template · Stage {stg}", json.dumps(tpl, indent=2), f"stage{stg}_evaluation_TEMPLATE.json",
                                 "application/json", key=f"tpl{stg}")
        if not auth.is_admin():
            return
        up = st.file_uploader("Filled evaluation JSON", type=["json"], key="eval_upload")
        if up is not None:
            try:
                rows = parse_import(json.loads(up.getvalue().decode("utf-8")))
            except (EvaluationError, ValueError) as exc:
                st.error(str(exc))
                return
            st.success(f"Valid: {len(rows)} split(s) - "
                       + ", ".join(f"{r['eval_split']} (n={r['n_eval_samples']:,})" for r in rows))
            if st.button("Import", type="primary", key="eval_do"):
                _, err = state.safe_db(lambda: [repo.upsert_evaluation(r) for r in rows])
                st.error(err) if err else (st.toast("Imported"), st.rerun())
        existing, _ = state.safe_db(repo.list_evaluations, default=[])
        if existing:
            st.markdown("**Stored evaluation rows**")
            labels = {r["id"]: f"#{r['id']} · stage {r['stage']} · {r['eval_split']} · {r['model_version']} · {r['dataset_name']} {r['dataset_version']}" for r in existing}
            pick = st.selectbox("Remove a row (e.g. a wrong import)", list(labels), format_func=labels.get, key="eval_del_pick")
            if st.button("Delete selected row", key="eval_del"):
                repo.delete_evaluation(pick)
                st.rerun()


def render(db: dict) -> None:
    ev, err = state.safe_db(analytics_service.model_evaluation)
    if err:
        st.error(err)
        return
    st.info("Formal evaluation results are shown here - separate from live prediction statistics. "
            "Validation and test numbers are never mixed.", icon=":material/science:")
    if not ev["available"]:
        st.warning(EMPTY_HELP, icon=":material/info:")
    for no, d in ev["stages"].items():
        _stage(no, d)
        st.divider()
    _import_panel()
    if ev["available"]:
        c = st.columns(2)
        c[0].download_button("Model evaluation report (PDF)", analytics_reports.evaluation_pdf(ev),
                             "vishguard_model_evaluation.pdf", "application/pdf", icon=":material/picture_as_pdf:", key="ev_pdf")
        c[1].download_button("Model evaluation report (JSON)", analytics_reports.evaluation_json(ev),
                             "vishguard_model_evaluation.json", "application/json", icon=":material/data_object:", key="ev_json")
