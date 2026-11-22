"""Import VERIFIED model-evaluation results into the model_evaluations table.

Usage:  python -m database.import_evaluation models/evaluation/stage1_evaluation.json [more.json ...]

Fill the JSON from your training notebook (see models/evaluation/*_TEMPLATE.json). The importer
derives accuracy / balanced accuracy / precision / recall / F1 from the confusion matrix and rejects
numbers that contradict it. Nothing is invented: anything you omit stays "not available".
"""
from __future__ import annotations

import json
import sys

from backend.evaluation import EvaluationError, parse_import
from database import analytics_repository
from database.connection import short_error


def import_payload(payload) -> list[int]:
    ids = [analytics_repository.upsert_evaluation(r) for r in parse_import(payload)]
    return ids


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    code = 0
    for path in argv:
        try:
            with open(path, encoding="utf-8") as fh:
                ids = import_payload(json.load(fh))
            print(f"[OK] {path}: imported {len(ids)} evaluation row(s) (ids {ids})")
        except (EvaluationError, json.JSONDecodeError, OSError) as exc:
            print(f"[REJECTED] {path}: {exc}", file=sys.stderr)
            code = 1
        except Exception as exc:  # noqa: BLE001
            print(f"[ERROR] {path}: {short_error(exc)}", file=sys.stderr)
            code = 1
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
