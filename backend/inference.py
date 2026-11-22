"""Model registry: loads the SUPPLIED Stage 1 / Stage 2 artifacts and runs real inference.

Nothing here retrains, rewrites or fakes a model. If an artifact or dependency is
missing, the real error is stored and shown in the UI; no substitute prediction is made.
"""
from __future__ import annotations

import hashlib
import importlib.util
import threading
import warnings
from pathlib import Path

from config.settings import get_settings

STAGE1_MODULE_FILE = "vishguard_authenticity.py"
STAGE1_MODEL_FILE = "vishguard_authenticity_svm.joblib"
STAGE2_MODULE_FILE = "vishguard_stage2.py"
STAGE2_MODEL_FILE = "vishguard_stage2_text_baseline_v3.joblib"


class ModelUnavailable(RuntimeError):
    """A stage cannot run; message is the real reason."""


def _first_line(exc: BaseException) -> str:
    lines = str(exc).strip().splitlines()
    return f"{exc.__class__.__name__}: {lines[0] if lines else ''}"[:300]


def _import_file(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha_short(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


class Stage:
    def __init__(self, key: str, title: str, task: str, module_path: Path, model_path: Path,
                 labels: dict, limitations: list[str], training_note: str):
        self.key, self.title, self.task = key, title, task
        self.module_path, self.model_path = module_path, model_path
        self.labels, self.limitations, self.training_note = labels, limitations, training_note
        self.module = None
        self.model = None
        self.error: str | None = None
        self.notes: list[str] = []

    @property
    def loaded(self) -> bool:
        return self.module is not None and self.model is not None

    def load(self) -> None:
        self.module = self.model = None
        self.error, self.notes = None, []
        try:
            if not self.module_path.is_file():
                raise FileNotFoundError(f"Module file not found: {self.module_path.name}")
            if not self.model_path.is_file():
                raise FileNotFoundError(f"Model artifact not found: {self.model_path.name}")
            module = _import_file(f"vg_{self.key}", self.module_path)
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                model = module.load_model(self.model_path)
            for w in caught:
                orig = getattr(w.message, "original_sklearn_version", None)
                cur = getattr(w.message, "current_sklearn_version", None)
                if orig and cur:
                    note = (f"Artifact was saved with scikit-learn {orig}; installed version is "
                            f"{cur}. Install scikit-learn=={orig} (see requirements.txt) for "
                            "guaranteed-identical behaviour.")
                    if note not in self.notes:
                        self.notes.append(note)
            self.module, self.model = module, model
        except Exception as exc:  # noqa: BLE001 - real error is surfaced
            self.error = _first_line(exc)

    def status(self) -> dict:
        steps = None
        if self.model is not None and hasattr(self.model, "steps"):
            steps = " → ".join(type(s[1]).__name__ for s in self.model.steps)
        return {
            "key": self.key, "title": self.title, "task": self.task,
            "module_file": self.module_path.name, "module_exists": self.module_path.is_file(),
            "model_file": self.model_path.name, "model_exists": self.model_path.is_file(),
            "model_size_bytes": self.model_path.stat().st_size if self.model_path.is_file() else None,
            "sha256_short": _sha_short(self.model_path),
            "loaded": self.loaded, "error": self.error, "notes": list(self.notes),
            "pipeline": steps, "labels": self.labels, "limitations": self.limitations,
            "training_note": self.training_note,
        }


class ModelRegistry:
    def __init__(self, models_dir: Path | None = None):
        d = Path(models_dir or get_settings().models_dir)
        self._lock = threading.Lock()
        self.stage1 = Stage(
            "stage1", "Stage 1 · Voice authenticity", "Human vs AI-generated voice (audio)",
            d / STAGE1_MODULE_FILE, d / STAGE1_MODEL_FILE,
            {"0": "human", "1": "AI-generated"},
            ["Predictions may be unreliable on unseen audio sources or generators.",
             "Probabilities are model estimates and may not be calibrated.",
             "Authenticity prediction does not determine whether content is phishing."],
            "StandardScaler + RBF SVM on 40 MFCC statistics (20 means + 20 std), 16 kHz mono, "
            "first 10 s. Trained on a Hindi dataset with source/generator confounds.")
        self.stage2 = Stage(
            "stage2", "Stage 2 · Transcript phishing risk", "Phishing-like vs legitimate-like text",
            d / STAGE2_MODULE_FILE, d / STAGE2_MODEL_FILE,
            {"0": "legitimate_like", "1": "phishing_like"},
            ["Experimental model trained on synthetic (gTTS-generated) data.",
             "Probability scores are not necessarily calibrated.",
             "Not validated for real-world banking calls; does not prove fraud."],
            "Character n-gram (2–5) TF-IDF + Logistic Regression on transcript text. "
            "Transcript comes from the user or from Faster-Whisper ASR (backend/asr.py).")
        self._loaded_once = False

    def ensure_loaded(self) -> None:
        with self._lock:
            if not self._loaded_once:
                self.stage1.load()
                self.stage2.load()
                self._loaded_once = True

    def reload(self) -> None:
        with self._lock:
            self.stage1.load()
            self.stage2.load()
            self._loaded_once = True

    def status(self) -> list[dict]:
        self.ensure_loaded()
        return [self.stage1.status(), self.stage2.status()]

    # ------------------------------------------------------------ inference
    def audio_front_end(self) -> tuple[int, float]:
        self.ensure_loaded()
        if self.stage1.loaded:
            m = self.stage1.module
            return int(getattr(m, "SAMPLE_RATE", 16000)), float(getattr(m, "MAX_AUDIO_SECONDS", 10))
        return 16000, 10.0

    def run_stage1(self, audio_path: str) -> dict:
        self.ensure_loaded()
        if not self.stage1.loaded:
            raise ModelUnavailable(self.stage1.error or "Stage 1 model is not loaded.")
        m = self.stage1.module
        out = m.predict_audio(str(audio_path), self.stage1.model)
        features = m.extract_features(str(audio_path))
        probs = out["probabilities"]
        return {
            "label": out["predicted_label"], "class": int(out["predicted_class"]),
            "prob_human": float(probs["human"]), "prob_ai": float(probs["ai_generated"]),
            "model_version": out.get("model_version"),
            "limitations": out.get("limitations", []),
            "features": [round(float(x), 5) for x in features],
        }

    def run_stage2(self, transcript: str) -> dict:
        self.ensure_loaded()
        if not self.stage2.loaded:
            raise ModelUnavailable(self.stage2.error or "Stage 2 model is not loaded.")
        out = self.stage2.module.predict_phishing_text(self.stage2.model, transcript)
        return {
            "label": out["predicted_class"], "class": int(out["predicted_label"]),
            "prob_phishing": float(out["phishing_probability"]),
            "prob_legitimate": float(out["legitimate_probability"]),
            "model_version": out.get("model_version"), "warning": out.get("warning"),
        }


_registry: ModelRegistry | None = None
_registry_lock = threading.Lock()


def get_registry() -> ModelRegistry:
    global _registry
    with _registry_lock:
        if _registry is None:
            _registry = ModelRegistry()
        return _registry
