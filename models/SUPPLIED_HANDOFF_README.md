# VISHGUARD Integration Handoff v2

## Included
- Existing Stage 1 voice-authenticity model and module
- Existing Stage 2 transcript phishing-risk model and module
- Integrated prediction module and configuration
- FastAPI adapter and API configuration

## API endpoints
- GET /health
- POST /predict

## Request example
POST /predict
Content-Type: application/json

{
  "audio_path": "/path/to/accessible/audio.wav",
  "transcript": "यह परीक्षण के लिए दिया गया हिंदी ट्रांसक्रिप्ट है।"
}

The audio_path must be accessible to the machine running the API.

## Run locally
Install the required dependencies and the dependencies used by the model modules.
From the directory containing vishguard_api.py, run:

uvicorn vishguard_api:app --host 127.0.0.1 --port 8000

Open http://127.0.0.1:8000/docs for interactive API documentation.

The default host above binds to localhost only. Do not expose this prototype publicly
without authentication, secure audio upload/path validation, request limits, and
deployment security review.

## Interpretation and limitations
The system returns separate voice-authenticity and transcript phishing-risk estimates.
It does not perform speech-to-text. An AI-generated voice is not automatically phishing,
and a human-like voice is not proof of legitimacy.

The models were trained on controlled datasets with source confounds. High test scores
on these datasets must not be interpreted as verified real-world performance.
Do not use these prototype predictions alone for financial or security decisions.
