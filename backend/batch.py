"""Batch analysis: many audio files in one go (typically 40-50, up to a configurable ceiling).

Inputs can be plain audio files, ZIP archives full of audio, ``<name>.txt`` transcripts that sit next
to the audio, or one ``transcripts.csv`` (columns: filename,transcript).

Every file goes through the SAME pipeline as the single-file page (validation -> Stage 1 -> ASR/Stage 2
-> rule engine -> optional PostgreSQL), so batch results are identical to one-by-one analysis. A bad file
never stops the batch: it becomes an ``invalid`` / ``failed`` row with the real reason.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable

from backend import pipeline, runtime_settings
from backend.inference import ModelRegistry, get_registry
from backend.utils import short_error
from backend.validation import ValidationError
from config.settings import ALLOWED_EXTENSIONS, MAX_TRANSCRIPT_CHARS

MAX_BATCH_FILES = 200                 # hard ceiling per batch
MAX_ZIP_MEMBERS = 500                 # entries inspected per archive
MAX_ZIP_TOTAL_BYTES = 1024 ** 3       # 1 GB uncompressed per archive (zip-bomb guard)
MAX_ZIP_RATIO = 200                   # compressed:uncompressed ratio guard
TRANSCRIPT_EXTS = (".txt",)
TABLE_EXTS = (".csv",)
ARCHIVE_EXTS = (".zip",)
UPLOAD_TYPES = [e.lstrip(".") for e in (*ALLOWED_EXTENSIONS, *ARCHIVE_EXTS, *TRANSCRIPT_EXTS, *TABLE_EXTS)]


@dataclass
class BatchItem:
    filename: str
    data: bytes
    transcript: str | None = None
    sha256: str = ""

    def __post_init__(self) -> None:
        if not self.sha256:
            self.sha256 = hashlib.sha256(self.data).hexdigest()


@dataclass
class CollectResult:
    items: list[BatchItem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)       # informational
    problems: list[str] = field(default_factory=list)    # skipped / rejected inputs
    duplicates: list[str] = field(default_factory=list)
    transcripts_matched: int = 0


# --------------------------------------------------------------------------- collecting inputs
def _flat_name(name: str) -> str:
    """Safe basename (no directories) so archive entries cannot escape or collide with paths."""
    base = PurePosixPath(name.replace("\\", "/")).name
    return base.strip() or "audio"


def _decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return data.decode("utf-8", errors="ignore")


def _norm_key(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower())


def parse_transcript_table(data: bytes) -> dict[str, str]:
    """CSV with a filename column and a transcript column (header names are matched loosely)."""
    text = _decode_text(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if not rows:
        return {}
    header = [h.strip().lower() for h in rows[0]]
    fn_names = ("filename", "file", "file_name", "audio", "audio_file", "name")
    tx_names = ("transcript", "text", "transcription", "call_text")
    fi = next((i for i, h in enumerate(header) if h in fn_names), None)
    ti = next((i for i, h in enumerate(header) if h in tx_names), None)
    body = rows[1:]
    if fi is None or ti is None:          # headerless 2-column file
        fi, ti, body = 0, 1, rows
    out: dict[str, str] = {}
    for r in body:
        if len(r) > max(fi, ti) and r[fi].strip() and r[ti].strip():
            out[_norm_key(_flat_name(r[fi]))] = r[ti].strip()
    return out


def _expand_zip(name: str, data: bytes, res: CollectResult) -> list[tuple[str, bytes]]:
    out: list[tuple[str, bytes]] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        res.problems.append(f"{name}: not a valid ZIP archive.")
        return out
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_ZIP_MEMBERS:
            res.problems.append(f"{name}: {len(infos)} entries; only the first {MAX_ZIP_MEMBERS} are read.")
            infos = infos[:MAX_ZIP_MEMBERS]
        total = 0
        for info in infos:
            base = _flat_name(info.filename)
            if base.startswith(".") or "__MACOSX" in info.filename:
                continue
            ext = Path(base).suffix.lower()
            if ext not in (*ALLOWED_EXTENSIONS, *TRANSCRIPT_EXTS, *TABLE_EXTS):
                continue
            if info.compress_size and info.file_size / max(info.compress_size, 1) > MAX_ZIP_RATIO:
                res.problems.append(f"{name}/{base}: suspicious compression ratio - skipped.")
                continue
            total += info.file_size
            if total > MAX_ZIP_TOTAL_BYTES:
                res.problems.append(f"{name}: extracted size limit reached - remaining files skipped.")
                break
            try:
                out.append((base, zf.read(info)))
            except Exception as exc:  # noqa: BLE001 - encrypted / corrupt member
                res.problems.append(f"{name}/{base}: could not be read ({short_error(exc)}).")
    return out


def collect_inputs(uploads: list[tuple[str, bytes]], max_files: int = MAX_BATCH_FILES) -> CollectResult:
    """Turn raw uploads (name, bytes) into analysable items. Pure function: no model, no database."""
    res = CollectResult()
    audio: list[tuple[str, bytes]] = []
    txt_by_name: dict[str, str] = {}
    table: dict[str, str] = {}

    flat: list[tuple[str, bytes]] = []
    for name, data in uploads:
        base = _flat_name(name or "")
        if Path(base).suffix.lower() in ARCHIVE_EXTS:
            expanded = _expand_zip(base, data, res)
            res.notes.append(f"{base}: {sum(1 for n, _ in expanded if Path(n).suffix.lower() in ALLOWED_EXTENSIONS)} "
                             "audio file(s) found inside.")
            flat += expanded
        else:
            flat.append((base, data))

    for name, data in flat:
        ext = Path(name).suffix.lower()
        if ext in ALLOWED_EXTENSIONS:
            audio.append((name, data))
        elif ext in TRANSCRIPT_EXTS:
            txt_by_name[_norm_key(Path(name).stem)] = _decode_text(data).strip()
        elif ext in TABLE_EXTS:
            try:
                table.update(parse_transcript_table(data))
            except Exception as exc:  # noqa: BLE001
                res.problems.append(f"{name}: transcript table could not be parsed ({short_error(exc)}).")
        else:
            res.problems.append(f"{name}: unsupported file type '{ext or 'none'}' - skipped.")

    seen_hash: dict[str, str] = {}
    seen_names: dict[str, int] = {}
    used_keys: set[str] = set()
    for name, data in audio:
        item = BatchItem(filename=name, data=data)
        if item.sha256 in seen_hash:
            res.duplicates.append(f"{name} (same content as {seen_hash[item.sha256]})")
            continue
        if len(res.items) >= max_files:
            res.problems.append(f"{name}: skipped - batch limit of {max_files} files reached.")
            continue
        seen_hash[item.sha256] = name
        n = seen_names.get(name.lower(), 0)
        seen_names[name.lower()] = n + 1
        if n:                                       # same name, different content -> keep both, make unique
            stem, ext = Path(name).stem, Path(name).suffix
            item.filename = f"{stem} ({n + 1}){ext}"
        key_full, key_stem = _norm_key(name), _norm_key(Path(name).stem)
        tx = table.get(key_full) or table.get(key_stem) or txt_by_name.get(key_stem)
        if tx:
            item.transcript = tx[:MAX_TRANSCRIPT_CHARS]
            res.transcripts_matched += 1
            used_keys.update({key_full, key_stem})
        res.items.append(item)

    unused = [k for k in (set(table) | set(txt_by_name)) if k not in used_keys
              and k not in {_norm_key(Path(i.filename).stem) for i in res.items}
              and k not in {_norm_key(i.filename) for i in res.items}]
    if unused:
        res.notes.append(f"{len(unused)} transcript(s) did not match any audio file name: "
                         + ", ".join(sorted(unused)[:5]) + (" …" if len(unused) > 5 else ""))
    return res


# --------------------------------------------------------------------------- running
def _flat_row(filename: str, out: dict | None, *, status: str, error: str | None = None,
              size_bytes: int = 0, elapsed_ms: int = 0) -> dict:
    """Flatten one pipeline result into a chart/table-friendly row."""
    base = {
        "file": filename, "status": status, "error": error, "analysis_id": None, "language": None,
        "duration_s": None, "size_kb": round(size_bytes / 1024, 1) if size_bytes else None,
        "voice_label": None, "p_ai": None, "p_human": None,
        "transcript_source": "none", "transcript_chars": 0, "transcript": None,
        "ml_label": None, "ml_phish_prob": None,
        "rule_score": None, "risk_score": None, "risk_level": "Not assessed",
        "tactic_keys": [], "tactics": [], "highlights": [], "risk_notes": [],
        "processing_ms": elapsed_ms, "warnings": [], "saved": False, "envelope": None,
        "rms": None, "silent_fraction": None,
    }
    if out is None:
        return base
    details = out.get("details") or {}
    pre = details.get("preprocessing") or {}
    rk = out.get("risk") or details.get("risk") or {}
    base.update(
        analysis_id=out.get("analysis_id"), language=out.get("language"),
        duration_s=out.get("duration_seconds"),
        voice_label=out.get("stage1_label"), p_ai=out.get("stage1_prob_ai"), p_human=out.get("stage1_prob_human"),
        transcript_source=details.get("transcript_source", "none"),
        transcript_chars=out.get("transcript_chars", 0), transcript=out.get("transcript_text"),
        ml_label=out.get("stage2_label"), ml_phish_prob=out.get("stage2_prob_phishing"),
        rule_score=rk.get("rule_score"), risk_score=rk.get("score"),
        risk_level=rk.get("level") or "Not assessed",
        tactic_keys=list(rk.get("tactic_keys") or []), tactics=list(rk.get("tactics") or []),
        highlights=list(rk.get("highlights") or []), risk_notes=list(rk.get("notes") or []),
        processing_ms=out.get("processing_ms", elapsed_ms), warnings=list(out.get("warnings") or []),
        saved=bool(out.get("saved")), envelope=pre.get("envelope"), rms=pre.get("rms"),
        silent_fraction=pre.get("silent_fraction"),
    )
    errs = [e for e in (out.get("stage1_error"), out.get("stage2_error")) if e]
    if errs:
        base["error"] = " | ".join(errs)
    base["status"] = {"completed": "completed", "partial": "partial", "failed": "failed"}.get(
        out.get("status"), status)
    return base


def _one(item: BatchItem, language: str, rt, registry, auto_transcribe: bool, persist: bool,
         store_audio: bool, asr, interface: str, user_id: int | None = None) -> dict:
    t0 = time.perf_counter()
    try:
        out = pipeline.analyze_audio(
            item.filename, item.data, language, item.transcript, source="upload", rt=rt, registry=registry,
            persist=persist, auto_transcribe=auto_transcribe, asr=asr, store_audio=store_audio,
            interface=interface, failure_category="other", user_id=user_id)
        row = _flat_row(item.filename, out, status="completed", size_bytes=len(item.data))
        if item.transcript:
            row["transcript_source"] = "user"
        return row
    except ValidationError as exc:
        return _flat_row(item.filename, None, status="invalid", error=str(exc), size_bytes=len(item.data),
                         elapsed_ms=int((time.perf_counter() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001 - one bad file must never stop the batch
        return _flat_row(item.filename, None, status="failed", error=f"{type(exc).__name__}: {short_error(exc)}",
                         size_bytes=len(item.data), elapsed_ms=int((time.perf_counter() - t0) * 1000))


ProgressFn = Callable[[int, int, dict], None]


def run_batch(items: list[BatchItem], language: str = "Hindi", *, rt: runtime_settings.RuntimeSettings | None = None,
              registry: ModelRegistry | None = None, auto_transcribe: bool = False, persist: bool = True,
              store_audio: bool = False, workers: int = 1, asr=None, progress: ProgressFn | None = None,
              interface: str = "ui", user_id: int | None = None) -> list[dict]:
    """Analyse every item and return flat rows in the ORIGINAL order.

    ``progress(done, total, row)`` is called from the calling thread after each file completes, so it is
    safe to update a Streamlit progress bar from it. Speech-to-text is not run in parallel (one model in memory).
    ``user_id`` = the account that owns every record this batch saves.
    """
    if not items:
        return []
    if rt is None:
        rt, _ = runtime_settings.load()
    registry = registry or get_registry()
    registry.ensure_loaded()
    workers = max(1, min(int(workers or 1), 4))
    if auto_transcribe and any(not i.transcript for i in items):
        workers = 1
    total = len(items)
    rows: list[dict | None] = [None] * total
    done = 0

    def finish(idx: int, row: dict) -> None:
        nonlocal done
        rows[idx] = row
        done += 1
        if progress:
            progress(done, total, row)

    if workers == 1:
        for idx, it in enumerate(items):
            finish(idx, _one(it, language, rt, registry, auto_transcribe, persist, store_audio, asr, interface,
                             user_id))
    else:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="vg-batch") as pool:
            futures = {pool.submit(_one, it, language, rt, registry, auto_transcribe, persist, store_audio,
                                   asr, interface, user_id): idx for idx, it in enumerate(items)}
            for fut in as_completed(futures):
                finish(futures[fut], fut.result())
    return [r for r in rows if r is not None]
