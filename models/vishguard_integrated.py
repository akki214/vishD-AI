
"""VISHGUARD combined inference: voice authenticity + transcript risk."""

import importlib.util
from pathlib import Path

VERSION = "vishguard_integrated_v1"

def _load_python_module(module_name, module_path):
    module_path = Path(module_path)
    if not module_path.is_file():
        raise FileNotFoundError(f"Module not found: {module_path}")
    spec = importlib.util.spec_from_file_location(
        module_name, module_path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def load_system(stage1_module_path, stage1_model_path,
                stage2_module_path, stage2_model_path):
    """Load both existing models without retraining or modifying them."""
    stage1 = _load_python_module(
        "vishguard_authenticity", stage1_module_path
    )
    stage2 = _load_python_module(
        "vishguard_stage2", stage2_module_path
    )
    return {
        "stage1_module": stage1,
        "stage1_model": stage1.load_model(stage1_model_path),
        "stage2_module": stage2,
        "stage2_model": stage2.load_model(stage2_model_path),
    }

def predict_call(system, audio_path, transcript):
    """
    Run both models independently.

    audio_path: path to an audio file accepted by Stage 1.
    transcript: text supplied by a trusted speech-to-text component
                or entered for testing.
    """
    audio_path = Path(audio_path)
    if not audio_path.is_file():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    authenticity = system["stage1_module"].predict_audio(
        str(audio_path), system["stage1_model"]
    )
    phishing = system["stage2_module"].predict_phishing_text(
        system["stage2_model"], transcript
    )

    return {
        "system_version": VERSION,
        "voice_authenticity": authenticity,
        "transcript_phishing_risk": phishing,
        "interpretation": (
            "These are separate model estimates. An AI-generated voice "
            "does not automatically mean phishing, and a human-like voice "
            "does not establish legitimacy."
        ),
        "limitations": [
            "Both models were trained on controlled datasets with source confounds.",
            "Stage 2 uses the supplied transcript; it does not perform speech recognition.",
            "Neither prediction independently verifies caller identity or proves fraud.",
            "Do not use these prototype scores as the sole basis for financial or security decisions."
        ]
    }
