# VISHGUARD AI — Voice Phishing Detection Platform

Streamlit dashboard + PostgreSQL storage around your **supplied** models (not retrained, not replaced):

| Stage | Artifact (in `models/`) | Input | Output |
|---|---|---|---|
| 1 · Voice authenticity | `vishguard_authenticity_svm.joblib` + `vishguard_authenticity.py` | audio → 16 kHz mono, first 10 s → **40 features** (20 MFCC means + 20 MFCC std) | `human` / `AI-generated` + model-estimated probabilities |
| 2 · Transcript risk | `vishguard_stage2_text_baseline_v3.joblib` + `vishguard_stage2.py` | transcript text (optional) | `legitimate_like` / `phishing_like` + model-estimated probabilities |

* **NEW · Batch Analysis** — upload 40-50 (up to 200) calls at once (files or a ZIP), get a per-call **phishing risk score**, a triage list, 10+ graphs, automatic findings and CSV / JSON / PDF exports. See `docs/BATCH_ANALYSIS.md`.
* Speech-to-text (Faster-Whisper) is optional. Without any transcript Stage 2 shows **“Not run — transcript unavailable.”** and the call is *Not assessed*. Nothing is fabricated.
* AI-generated voice ≠ phishing, human voice ≠ legitimate. The two results are always shown separately.
* If a model fails to load, the real error is shown and saved; no substitute prediction is made.

## 1. Windows setup (PowerShell + VS Code)

Prerequisites: **Python 3.11 or 3.12** (recommended for `librosa`/`numba` wheels) and **PostgreSQL 15/16** (with pgAdmin) installed.

```powershell
# 1) Open the project folder in VS Code, then a PowerShell terminal (Ctrl+`)
cd C:\path\to\vishguard_ai

# 2) Virtual environment
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
#   If activation is blocked:  Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
#   (cmd.exe users:  .venv\Scripts\activate.bat)

# 3) Dependencies
python -m pip install --upgrade pip
pip install -r requirements.txt

# 4) Configuration
Copy-Item .env.example .env
notepad .env          # set DB_PASSWORD etc. (same values as in step 5)
```

### 5) Create the PostgreSQL database
Edit the password in `database\create_database.sql` first, then:

```powershell
& "C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -f database\create_database.sql
```
(or run the 2–3 SQL lines in pgAdmin → Query Tool). It creates user `vishguard_user`, database `vishguard` and an optional `vishguard_test`.

### 6) Create the tables (safe to repeat — never deletes data)
```powershell
python -m database.init_db
```
Expected: `[OK] Schema + migrations applied. Tables: audio_files, analysis_results, app_settings, ...`
This also creates the account tables (`users`, `auth_sessions`) and adds an owner column to existing
analyses. Old rows are kept and stay visible to administrators only.

### 6b) Create the first administrator (Login / Sign up)
```powershell
python -m database.create_admin
# add --claim-legacy to assign analyses recorded before accounts existed to this administrator
```
You are asked for name, email and a hidden password. Details: `docs/AUTHENTICATION.md`.

### 7) Run the tests
```powershell
python -m pytest -q
# Optional: also run the real-PostgreSQL tests (uses a THROWAWAY database - tables are truncated!)
$env:TEST_DATABASE_URL = "postgresql+psycopg://vishguard_user:YOUR_PASSWORD@localhost:5432/vishguard_test"
python -m pytest -q
```

### 8) Start the app
```powershell
streamlit run app.py
```
Open http://localhost:8501 - you land on the **Login** page; new users use **Create Account**.

## 2. Using the app
1. **Analyze Audio** → choose language → upload WAV/MP3/FLAC/OGG (or record with the microphone) → optionally paste a transcript → **Analyze**.
2. **Results** shows both stages, probabilities (labelled *model estimate*), analysis ID, warnings, metadata, waveform, the 40 MFCC features and downloads (JSON / CSV / PDF).
3. **Batch Analysis** → drop many audio files (or one ZIP; optional `name.txt` / `transcripts.csv` transcripts) → **Analyze N files** → *Graphs · Triage · Call detail · All files · Export*.
4. **History** lists saved records from PostgreSQL: search, filter by date/language/prediction/status, open details, export CSV, delete a record.
5. **Threat Insights**, **Model Center**, **Settings**, **System Status** (live DB connection, table counts, “Initialise schema” button), **About**.

Demo mode (`DEMO_MODE=true` in `.env`, **off by default**) only adds a visibly-labelled sample-transcript loader. Model outputs stay real and such scans are flagged `demo_mode = true` in the database.

## 3. Project layout
```
app.py                    Streamlit entry point + navigation
config/settings.py        .env-driven configuration
backend/                  validation · preprocessing · inference (model registry) · pipeline · reports · retention
                          phishing_rules · risk · batch · batch_analytics · batch_reports  (batch + phishing layer)
database/                 schema.sql · init_db.py · connection.py · repository.py (all SQL, parameterised)
frontend/                 theme (CSS, logo) · components · result_view · pages/ (9 pages)
models/                   YOUR supplied artifacts, unchanged (+ supplied configs / handoff README)
api/main.py               optional FastAPI service sharing the same pipeline + DB
tools/                    generate_demo_calls.py (synthetic demo batch)   demo_data/  (45 synthetic demo calls + transcripts.csv)
tests/                    pytest suite
uploads/  results/        temporary audio (deleted after analysis by default) / reserved for exports
docs/DATABASE_GUIDE.md    how the database looks + useful SQL
```

## 4. Optional FastAPI service
```powershell
pip install -r requirements-api.txt
uvicorn api.main:app --host 127.0.0.1 --port 8000     # docs: http://127.0.0.1:8000/docs
```
`POST /analyze` (multipart `file`, `language`, `transcript`) runs the same pipeline and saves to the same database. `POST /analyze/batch` (multipart `files` = many audio files / ZIPs / transcripts, up to 100 audio files) returns per-file results, a summary and findings. Set `API_KEY` in `.env` to require an `X-API-Key` header. Keep it on localhost unless you add proper auth/TLS.

## 5. Safety & privacy defaults
Extension + real-content signature + decodability + size + duration validation; unique sanitised filenames; parameterised SQL only; transactions; passwords only from `.env`; uploaded audio **deleted after analysis** (Settings → keep); retention clean-up is explicit and setting-driven; schema init never drops/deletes.

## 6. Troubleshooting
| Symptom | Fix |
|---|---|
| `connection refused` / password error on Home | Start the PostgreSQL service; check `DB_*` in `.env`; see **System Status** |
| Tables missing | `python -m database.init_db` or System Status → *Initialise schema* |
| Stage 1 “No module named librosa” | `pip install -r requirements.txt` inside the activated venv |
| scikit-learn version note in Model Center | Keep `scikit-learn==1.6.1` (the version the models were saved with) |
| MP3 cannot be decoded | Use WAV/FLAC, or upgrade `soundfile` (needs libsndfile ≥ 1.1) |
| Microphone widget missing | Needs Streamlit ≥ 1.39 and a browser mic permission (localhost is allowed) |
| Port busy | `streamlit run app.py --server.port 8502` |

## 7. Limitations (please state them in your report/viva)
Both models were trained on controlled datasets with source/generator confounds; Stage 2 used synthetic gTTS Hindi data and is experimental. High test scores are **not** verified real-world performance, and probabilities may be uncalibrated. Do not use the results as the sole basis for financial or security decisions.
