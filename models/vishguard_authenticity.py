from pathlib import Path

import joblib
import librosa
import numpy as np


MODEL_PATH = Path(__file__).resolve().parent / "vishguard_authenticity_svm.joblib"

SAMPLE_RATE = 16000
N_MFCC = 20
MAX_AUDIO_SECONDS = 10

LABELS = {
    0: "human",
    1: "AI-generated",
}


def load_model(model_path=MODEL_PATH):
    """Load the saved scikit-learn pipeline."""
    model_path = Path(model_path)

    if not model_path.is_file():
        raise FileNotFoundError(f"Model file not found: {model_path}")

    return joblib.load(model_path)


def extract_features(audio_path):
    """
    Extract the 40-dimensional MFCC feature vector used in training:
    20 MFCC means followed by 20 MFCC standard deviations.
    """
    audio_path = Path(audio_path)

    if not audio_path.is_file():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    try:
        audio, sr = librosa.load(
            str(audio_path),
            sr=SAMPLE_RATE,
            mono=True,
            duration=MAX_AUDIO_SECONDS,
        )
    except Exception as exc:
        raise ValueError(f"Could not read audio file: {exc}") from exc

    if audio.size == 0:
        raise ValueError("Audio file is empty or contains no readable samples.")

    mfcc = librosa.feature.mfcc(
        y=audio,
        sr=sr,
        n_mfcc=N_MFCC,
    )

    features = np.concatenate([
        np.mean(mfcc, axis=1),
        np.std(mfcc, axis=1),
    ]).astype(np.float32)

    if features.shape != (40,) or not np.isfinite(features).all():
        raise ValueError("Audio feature extraction produced invalid features.")

    return features


def predict_audio(audio_path, model=None, model_path=MODEL_PATH):
    """
    Predict human vs AI-generated audio.

    Returns a dictionary suitable for a backend to convert to JSON.
    Probabilities are model estimates, not guaranteed calibrated confidence.
    """
    if model is None:
        model = load_model(model_path)

    features = extract_features(audio_path).reshape(1, -1)

    prediction = int(model.predict(features)[0])
    probabilities = model.predict_proba(features)[0]

    return {
        "task": "voice_authenticity",
        "predicted_class": prediction,
        "predicted_label": LABELS[prediction],
        "probabilities": {
            "human": float(probabilities[0]),
            "ai_generated": float(probabilities[1]),
        },
        "model_version": "stage1_svm_baseline_20261029",
        "limitations": [
            "Predictions may be unreliable on unseen audio sources or generators.",
            "Probabilities are model estimates and may not be calibrated.",
            "Authenticity prediction does not determine whether content is phishing.",
        ],
    }
