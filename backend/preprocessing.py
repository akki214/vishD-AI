"""Signal diagnostics that mirror the supplied Stage 1 front-end (16 kHz mono, first 10 s).

The model's own `extract_features` (20 MFCC means + 20 MFCC std = 40 features) is what
feeds the classifier. This module only adds *diagnostics* (levels, silence, waveform
envelope) used for warnings and charts; it never alters what the model sees.
"""
from __future__ import annotations

import numpy as np

ENVELOPE_POINTS = 200


def analyze_signal(path: str, sample_rate: int = 16000, max_seconds: float = 10.0,
                   total_duration: float | None = None) -> dict:
    out: dict = {"sample_rate_used": sample_rate, "warnings": []}
    try:
        import librosa

        y, _ = librosa.load(path, sr=sample_rate, mono=True, duration=max_seconds)
    except Exception as exc:  # noqa: BLE001
        out["warnings"].append(f"Signal diagnostics unavailable: {str(exc).splitlines()[0][:160]}")
        return out
    if y.size == 0:
        out["warnings"].append("Decoded audio contains no samples.")
        return out

    rms = float(np.sqrt(np.mean(np.square(y))))
    peak = float(np.max(np.abs(y)))
    frame = max(int(0.025 * sample_rate), 1)
    n = (y.size // frame) * frame
    frame_rms = np.sqrt(np.mean(np.square(y[:n].reshape(-1, frame)), axis=1)) if n else np.array([0.0])
    silent = float(np.mean(frame_rms < 0.005))
    clipped = float(np.mean(np.abs(y) >= 0.999))

    bins = np.array_split(np.abs(y), min(ENVELOPE_POINTS, y.size))
    envelope = [round(float(b.max()), 4) for b in bins]

    out.update({
        "analyzed_seconds": round(y.size / sample_rate, 3),
        "rms": round(rms, 5), "peak": round(peak, 4),
        "silent_fraction": round(silent, 3), "clipped_fraction": round(clipped, 5),
        "envelope": envelope,
    })
    if total_duration and total_duration > max_seconds:
        out["warnings"].append(
            f"Stage 1 analyses only the first {max_seconds:g}s of audio "
            f"(this file is {total_duration:.1f}s long).")
    if rms < 0.002:
        out["warnings"].append("Audio is very quiet; features may be unreliable.")
    if silent > 0.7:
        out["warnings"].append(f"{silent:.0%} of the analysed audio is near-silent.")
    if clipped > 0.01:
        out["warnings"].append("Audio shows noticeable clipping/distortion.")
    return out
