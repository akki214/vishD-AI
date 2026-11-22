# VISHGUARD – Analytics Dashboard

Ye module existing app ke upar add hua hai. **ML models (SVM, TF-IDF + Logistic Regression, Faster-Whisper) bilkul
unchanged hain** – na retrain hue, na replace.

## 1. Run kaise karein (pehli baar)

```powershell
# project folder me, venv activate karke
pip install -r requirements.txt          # koi nayi dependency nahi
# .env kholo (already updated hai) aur ye set karo:
#   (DASHBOARD_PASSWORD / DASHBOARD_ADMIN_PASSWORD ab use nahi hote: login ab PostgreSQL accounts se hota hai,
#    dekho docs/AUTHENTICATION.md. Pehla admin: python -m database.create_admin)
#   API_KEY=...  aur  ADMIN_API_KEY=...   (sirf FastAPI /analytics/* ke liye)
python -m database.init_db               # 2 naye tables banata hai; purana data safe rehta hai
streamlit run app.py                     # sidebar me "Analytics Dashboard"
uvicorn api.main:app --port 8000         # OPTIONAL: API (docs: http://localhost:8000/docs)
python -m pytest                         # 74 tests
```

`init_db` purane saved analyses ko bhi `prediction_history` me copy (back-fill) kar deta hai – dobara chalane par duplicate nahi banta.
Purani recordings controlled storage me nahi thi, isliye un rows me audio "not retained" dikhega.

**Audio save karne ke liye**: Analyze Audio page par *consent checkbox* tick karo. Bina tick ke audio analyse hokar delete ho jata hai
(sirf transcript + predictions save hote hain). Ye jaan-boojhkar default **unticked** hai (voice = personal data).

## 2. Kya-kya add hua

| Cheez | Jagah |
|---|---|
| Dashboard (Overview, Testing History, Model Evaluation, Error Analysis, Reports) | `frontend/pages/analytics*.py` |
| Tables `prediction_history`, `model_evaluations` (+ back-fill) | `database/schema.sql` |
| Saari analytics SQL | `database/analytics_repository.py` |
| Audio storage (unique name, path-traversal guard, secure delete, SHA-256) | `backend/audio_store.py`, folder `audio_storage/` |
| Pipeline → history (har run, failure bhi) | `backend/pipeline.py`, `backend/history_service.py` |
| API `/analytics/*` | `api/analytics.py` |
| Reports (CSV / PDF / JSON) | `backend/analytics_reports.py` |
| Evaluation import + validation | `backend/evaluation.py`, `database/import_evaluation.py` |
| Login (viewer/admin) | `frontend/auth.py` |
| Tests | `tests/test_analytics.py` |

Existing pages same hain. Badlaav: Analyze me consent checkbox; History page ka delete ab recording bhi securely hata deta hai;
Results → Metadata me original audio ka player; Settings sirf admin ko.

## 3. ⚠️ Model evaluation metrics – aapko import karne hain

Project me **koi verified accuracy / F1 / confusion matrix maujood nahi tha** (sirf model configs). Maine koi number invent nahi kiya,
isliye Model Evaluation tab abhi "Not available" dikhata hai. Apne training notebook se:

```python
from sklearn.metrics import confusion_matrix
cm = confusion_matrix(y_test, y_pred, labels=[0, 1]).tolist()   # class 1 = AI-generated (Stage 1) / phishing_like (Stage 2)
print(cm)   # [[TN, FP], [FN, TP]]
```

`models/evaluation/stage1_evaluation_TEMPLATE.json` / `stage2_...` copy karke dataset naam, version, date, sample counts aur `confusion_matrix` bharo, phir:

```powershell
python -m database.import_evaluation models/evaluation/stage1_evaluation.json models/evaluation/stage2_evaluation.json
```

(ya dashboard → Model Evaluation → *Import*, admin login ke saath). Accuracy, balanced accuracy, precision, recall, F1 confusion matrix se
**calculate** hote hain; agar aap khud ke numbers bhi do aur wo matrix se match na karein (±0.005) to import reject ho jata hai.
Stage 2 me validation aur test alag rows/alag cards me rehte hain – kabhi mix nahi hote.
Unfilled template import karne par reject hota hai (test kiya hua).

## 4. Security summary

- Audio kabhi public URL se nahi milta: UI me server-side player, API me authenticated stream (`Cache-Control: no-store`).
- Storage key sirf `YYYY/MM/<test_id>.<ext>` pattern; `..`, absolute path, backslash, symlink sab reject (tests me).
- Delete = DB transaction (history + legacy tables) + audio zeros se overwrite + unlink. SSD/journaling par overwrite guaranteed nahi – sensitive data ke liye disk encryption use karo.
- Roles: viewer (dekhna/sunna) vs admin (download/delete/ground truth/import/settings). Passwords sirf `.env` me, constant-time compare.
- API: key ke bina `/analytics/*` = 503 (fail closed), galat key = 401, admin kaam reader key se = 403.
- CSV me `= + - @` se shuru hone wale cells escape (Excel formula injection). PDF reports me transcript/audio nahi.
- Retention: Settings → audio/record retention days (0 = kabhi nahi). Default ab permanent (0).

## 5. Samajhne wali baatein (honesty notes)

- Dashboard ke "Human-like / Phishing-like" counts = **model ne kya predict kiya**, accuracy nahi. Sahi/galat sirf tab count hota hai jab
  record par verified ground-truth label ho (record detail → *Verified ground truth*). Unlabelled = "unscored".
- `voice_probability` / `phishing_probability` = **predicted class** ki model-estimated probability (uncalibrated). Raw `voice_prob_ai`,
  `phishing_prob_phishing` bhi stored hain.
- "Database errors" tab DB down hone par `logs/error_events.jsonl` se aate hain (kyunki DB me likh hi nahi sakte).
- ASR fail hone par run **partial** count hota hai.

## 6. API quick reference (real output: `docs/api_examples_real_output.txt`)

Header `X-API-Key`. `API_KEY` = reader, `ADMIN_API_KEY` = admin (agar set na ho to API_KEY wale admin hain).

| Endpoint | Access |
|---|---|
| `GET /analytics/overview`, `/predictions`, `/errors` | reader |
| `GET /analytics/history` (page, page_size≤100, date_from/to, voice, phishing, status, search, sort) | reader |
| `GET /analytics/history/{test_id}` | reader |
| `GET /analytics/history/{test_id}/audio` (+ `?download=true`) | reader / admin |
| `DELETE /analytics/history/{test_id}` , `.../audio` | admin |
| `PUT /analytics/history/{test_id}/ground-truth` | admin |
| `GET /analytics/model-evaluation`, `POST` (import) | reader / admin |
| `GET /analytics/export` (CSV, same filters) , `GET /analytics/report?kind=period\|evaluation&fmt=pdf\|csv\|json` | reader |
| `POST /analyze` (naya form field `consent_to_store`) | existing `API_KEY` rules |
