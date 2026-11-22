"""Formal model-evaluation results: validation, derivation and import.

Nothing here invents numbers. Metrics are either
  * derived arithmetically from a confusion matrix you supply, or
  * stored exactly as you report them (any metric you leave out stays NULL / "not available").
If you supply both a confusion matrix and reported metrics, they must agree (tolerance 0.005);
otherwise the import is rejected so inconsistent results never reach the dashboard.

Confusion-matrix orientation (same as scikit-learn with labels=[0, 1]):
    rows = actual class, columns = predicted class, in the order of ``class_labels``
    [[TN, FP],
     [FN, TP]]      positive class = class_labels[1]
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

STAGES = {
    1: {"title": "Stage 1 · Voice authenticity (SVM)", "class_labels": ["human", "AI-generated"],
        "positive_label": "AI-generated"},
    2: {"title": "Stage 2 · Transcript phishing (TF-IDF + Logistic Regression)",
        "class_labels": ["legitimate_like", "phishing_like"], "positive_label": "phishing_like"},
}
METRIC_KEYS = ("accuracy", "balanced_accuracy", "precision", "recall", "f1")
TOLERANCE = 0.005


class EvaluationError(ValueError):
    """Import problem; message explains exactly what to fix."""


def _div(a: float, b: float) -> float | None:
    return None if b == 0 else a / b


def validate_confusion_matrix(cm: Any) -> list[list[int]]:
    if (not isinstance(cm, (list, tuple)) or len(cm) != 2
            or any(not isinstance(r, (list, tuple)) or len(r) != 2 for r in cm)):
        raise EvaluationError("confusion_matrix must be a 2x2 list: [[TN, FP], [FN, TP]].")
    out = []
    for r in cm:
        row = []
        for v in r:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 or int(v) != v:
                raise EvaluationError("confusion_matrix values must be non-negative whole numbers.")
            row.append(int(v))
        out.append(row)
    if sum(map(sum, out)) == 0:
        raise EvaluationError("confusion_matrix is all zeros.")
    return out


def metrics_from_confusion(cm: list[list[int]]) -> dict[str, float | None]:
    """Accuracy, balanced accuracy, precision, recall, F1 (+ specificity) for the positive class.
    A metric whose denominator is zero is returned as None (undefined), never as 0."""
    (tn, fp), (fn, tp) = cm
    total = tn + fp + fn + tp
    recall = _div(tp, tp + fn)
    specificity = _div(tn, tn + fp)
    precision = _div(tp, tp + fp)
    f1 = None if precision is None or recall is None or (precision + recall) == 0 \
        else 2 * precision * recall / (precision + recall)
    bal = None if recall is None or specificity is None else (recall + specificity) / 2
    return {"accuracy": _div(tn + tp, total), "balanced_accuracy": bal, "precision": precision,
            "recall": recall, "f1": f1, "specificity": specificity}


def _opt_int(payload: dict, key: str) -> int | None:
    v = payload.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 or int(v) != v:
        raise EvaluationError(f"{key} must be a non-negative whole number or null.")
    return int(v)


def _opt_metric(d: dict, key: str) -> float | None:
    v = d.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
        raise EvaluationError(f"{key} must be a number between 0 and 1 (e.g. 0.9231), or null.")
    return float(v)


def _text(payload: dict, key: str) -> str:
    v = payload.get(key)
    if not isinstance(v, str) or not v.strip():
        raise EvaluationError(f"'{key}' is required (fill it in from your training notebook).")
    return v.strip()[:200]


def parse_import(payload: Any) -> list[dict]:
    """Validate an evaluation payload and return one repository row per split."""
    if not isinstance(payload, dict):
        raise EvaluationError("The evaluation file must be a JSON object.")
    stage = payload.get("stage")
    if stage not in STAGES:
        raise EvaluationError("'stage' must be 1 (voice authenticity) or 2 (transcript phishing).")
    defaults = STAGES[stage]
    labels = payload.get("class_labels") or defaults["class_labels"]
    if (not isinstance(labels, list) or len(labels) != 2
            or not all(isinstance(x, str) and x for x in labels)):
        raise EvaluationError("class_labels must be a list of two names: [negative, positive].")
    positive = payload.get("positive_label") or labels[1]
    if positive != labels[1]:
        raise EvaluationError("positive_label must equal the second entry of class_labels.")

    try:
        evaluated_on = payload.get("evaluated_on")
        if isinstance(evaluated_on, str):
            evaluated_on = datetime.strptime(evaluated_on, "%Y-%m-%d").date()
        if not isinstance(evaluated_on, date):
            raise ValueError
    except ValueError as exc:
        raise EvaluationError("'evaluated_on' is required as YYYY-MM-DD.") from exc

    common = {
        "stage": stage, "model_name": _text(payload, "model_name"),
        "model_version": _text(payload, "model_version"), "dataset_name": _text(payload, "dataset_name"),
        "dataset_version": _text(payload, "dataset_version"), "evaluated_on": evaluated_on,
        "n_train": _opt_int(payload, "n_train"), "n_validation": _opt_int(payload, "n_validation"),
        "n_test": _opt_int(payload, "n_test"), "positive_label": positive, "class_labels": labels,
        "source_note": (payload.get("source_note") or "").strip()[:500] or None,
    }

    splits = payload.get("splits")
    if not isinstance(splits, dict) or not splits:
        raise EvaluationError("'splits' must contain at least one of: test, validation.")
    rows = []
    for name, d in splits.items():
        if name not in ("validation", "test"):
            raise EvaluationError(f"Unknown split '{name}'. Use only 'validation' or 'test'.")
        if not isinstance(d, dict):
            raise EvaluationError(f"splits.{name} must be an object.")
        reported = {k: _opt_metric(d, k) for k in METRIC_KEYS}
        if reported["f1"] is None:
            reported["f1"] = _opt_metric(d, "f1_score")
        cm = validate_confusion_matrix(d["confusion_matrix"]) if d.get("confusion_matrix") is not None else None
        n = _opt_int(d, "n_samples")
        if cm is not None:
            derived = metrics_from_confusion(cm)
            for k in METRIC_KEYS:
                if reported[k] is not None and derived[k] is not None \
                        and abs(reported[k] - derived[k]) > TOLERANCE:
                    raise EvaluationError(
                        f"splits.{name}.{k} = {reported[k]} does not match the confusion matrix "
                        f"(which gives {derived[k]:.4f}). Fix the number or remove it - it will be "
                        "derived from the matrix.")
            total = sum(map(sum, cm))
            if n is not None and n != total:
                raise EvaluationError(f"splits.{name}.n_samples={n} but the confusion matrix sums to {total}.")
            n = total
            origin = "derived_from_confusion_matrix"
            metrics = {k: derived[k] for k in METRIC_KEYS}
        else:
            if n is None or n <= 0:
                raise EvaluationError(f"splits.{name}: provide a confusion_matrix or n_samples (> 0).")
            origin = "reported"
            metrics = reported
        declared = common["n_test"] if name == "test" else common["n_validation"]
        if declared is not None and declared != n:
            raise EvaluationError(
                f"n_{name}={declared} at the top level but splits.{name} covers {n} samples.")
        if all(v is None for v in metrics.values()) and cm is None:
            raise EvaluationError(f"splits.{name} has no metrics and no confusion matrix.")
        rows.append({**common, "eval_split": name, "n_eval_samples": n, "confusion_matrix": cm,
                     "metrics_origin": origin, "accuracy": metrics["accuracy"],
                     "balanced_accuracy": metrics["balanced_accuracy"], "precision_score": metrics["precision"],
                     "recall_score": metrics["recall"], "f1_score": metrics["f1"]})
    return rows


TEMPLATE = {
    "_instructions": ("Fill every null/empty value from YOUR training notebook, then import with: "
                      "python -m database.import_evaluation <this file>. Provide the confusion matrix "
                      "([[TN, FP], [FN, TP]]) and the metrics are derived for you. Delete any split you do not "
                      "have. Do not guess numbers - the importer rejects inconsistent values."),
    "stage": 1, "model_name": "StandardScaler + RBF SVM", "model_version": "stage1_svm_baseline_20261029",
    "dataset_name": None, "dataset_version": None, "evaluated_on": None,
    "n_train": None, "n_validation": None, "n_test": None,
    "class_labels": ["human", "AI-generated"], "positive_label": "AI-generated",
    "source_note": "e.g. Colab notebook name / cell used to compute these numbers",
    "splits": {"test": {"confusion_matrix": None}},
}
