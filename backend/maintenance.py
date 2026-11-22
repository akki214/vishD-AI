"""Retention clean-up (explicit, setting-driven; never runs during schema init).

Order matters: prediction_history is processed first (it owns the audio storage keys and securely
deletes the files); the legacy tables are then cleaned for anything still pointing at a file.
"""
from __future__ import annotations

from pathlib import Path

from backend import audio_store
from backend.runtime_settings import RuntimeSettings
from database import analytics_repository, repository


def run_retention(rt: RuntimeSettings) -> dict:
    removed_files = purged = 0
    if rt.audio_retention_days > 0:
        old = analytics_repository.audio_older_than(rt.audio_retention_days)
        for row in old:
            if audio_store.secure_delete(row["audio_storage_key"]):
                removed_files += 1
        analytics_repository.clear_audio_for(r["test_id"] for r in old)
        legacy = repository.stored_files_older_than(rt.audio_retention_days)
        for row in legacy:  # files kept before the analytics module existed
            if row["stored_path"] and Path(row["stored_path"]).is_file():
                Path(row["stored_path"]).unlink(missing_ok=True)
                removed_files += 1
        repository.clear_stored_paths(r["id"] for r in legacy)
    if rt.record_retention_days > 0:
        purged, keys = analytics_repository.purge_older_than(rt.record_retention_days)
        for k in keys:
            if audio_store.secure_delete(k):
                removed_files += 1
        n_legacy, paths = repository.purge_records_older_than(rt.record_retention_days)
        for p in paths:
            Path(p).unlink(missing_ok=True)
        purged = max(purged, n_legacy)
    return {"audio_files_removed": removed_files, "records_deleted": purged}
