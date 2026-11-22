
"""VISHGUARD Stage 2: Experimental transcript-based phishing risk."""

import re
import joblib
from pathlib import Path

VERSION = "stage2_text_baseline_v3"

def load_model(model_path):
    """Load the saved TF-IDF + Logistic Regression pipeline."""
    path = Path(model_path)
    if not path.is_file():
        raise FileNotFoundError(f"Stage 2 model not found: {path}")
    return joblib.load(path)

def normalize_transcript(transcript):
    """Normalize transcript text without removing Hindi characters."""
    if not isinstance(transcript, str) or not transcript.strip():
        raise ValueError("transcript must be a non-empty string")
    return re.sub(r"\s+", " ", transcript.lower()).strip()

def predict_phishing_text(model, transcript):
    """
    Return a prototype phishing-risk prediction from transcript text.

    label 0 = legitimate-like text
    label 1 = phishing-like text

    This is an experimental model, not a guarantee of fraud.
    """
    text = normalize_transcript(transcript)
    probabilities = model.predict_proba([text])[0]
    classes = list(model.classes_)
    phishing_index = classes.index(1)
    legitimate_index = classes.index(0)

    phishing_probability = float(probabilities[phishing_index])
    legitimate_probability = float(probabilities[legitimate_index])
    predicted_label = int(model.predict([text])[0])

    return {
        "model_version": VERSION,
        "predicted_label": predicted_label,
        "predicted_class": (
            "phishing_like" if predicted_label == 1
            else "legitimate_like"
        ),
        "phishing_probability": phishing_probability,
        "legitimate_probability": legitimate_probability,
        "warning": (
            "Experimental result on synthetic training data. "
            "Do not treat this prediction alone as proof of fraud."
        )
    }
