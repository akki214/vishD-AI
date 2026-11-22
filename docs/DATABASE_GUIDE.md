# VISHGUARD AI — Database guide

PostgreSQL database `vishguard` holds **3 tables**. `database/schema.sql` is the single source of truth;
`python -m database.init_db` applies it with `CREATE … IF NOT EXISTS` only (never drops or deletes).

```
audio_files (1) ────────< (1..n) analysis_results          app_settings (key/value, independent)
 id PK                          id PK
 original_filename              analysis_id  UNIQUE  e.g. VG-20261030-FD6082
 stored_filename UNIQUE         audio_file_id FK → audio_files.id  ON DELETE CASCADE
 stored_path (NULL if deleted)  language, status (completed|partial|failed)
 file_extension, size_bytes     stage1_*  status, label, class, prob_human, prob_ai, model_version, error
 sha256, duration_seconds       stage2_*  status (completed|skipped|failed), label, class,
 sample_rate, channels                    prob_phishing, prob_legitimate, model_version, error
 source (upload|microphone)     transcript_provided, transcript_text, transcript_chars
 uploaded_at                    warnings JSONB, details JSONB (MFCC features, waveform envelope…)
                                processing_ms, demo_mode, created_at
```

* **audio_files** – one row per analysed file (metadata only; the audio itself is deleted after analysis by default).
* **analysis_results** – one row per analysis: both model outputs, status, warnings and details.
* **app_settings** – values saved from the Settings page.

Meaning of the status columns: `stage1_status = failed` ⇒ label/probabilities are `NULL` and `stage1_error` holds the real reason.
`stage2_status = skipped` ⇒ no transcript was given (UI: “Not run — transcript unavailable.”).
CHECK constraints enforce valid labels/statuses and probabilities between 0 and 1.

## Look at the data

**pgAdmin:** Servers → PostgreSQL → Databases → `vishguard` → Schemas → public → Tables → right-click a table → *View/Edit Data → All Rows*.

**psql (PowerShell):**
```powershell
& "C:\Program Files\PostgreSQL\16\bin\psql.exe" -U vishguard_user -d vishguard
```
```sql
\dt                                  -- list tables
\d+ analysis_results                 -- columns, indexes, constraints
SELECT count(*) FROM analysis_results;

-- latest analyses with file info
SELECT r.analysis_id, r.created_at, a.original_filename, r.language, r.status,
       r.stage1_label, round(r.stage1_prob_ai::numeric,3)       AS p_ai,
       r.stage2_label, round(r.stage2_prob_phishing::numeric,3) AS p_phishing
FROM analysis_results r JOIN audio_files a ON a.id = r.audio_file_id
ORDER BY r.created_at DESC LIMIT 10;

-- counts per prediction
SELECT stage1_label, count(*) FROM analysis_results GROUP BY 1;
SELECT coalesce(stage2_label,'not run') AS stage2, count(*) FROM analysis_results GROUP BY 1;

-- warnings and stored MFCC features (JSONB)
SELECT analysis_id, jsonb_array_elements_text(warnings) AS warning FROM analysis_results;
SELECT analysis_id, jsonb_array_length(details->'features') AS n_features FROM analysis_results;  -- 40

-- saved settings
SELECT * FROM app_settings;
```
Backup / restore: `pg_dump -U vishguard_user -d vishguard -f backup.sql` · `psql -U vishguard_user -d vishguard -f backup.sql`.

## Real example captured while testing

The rows below were produced by running this project's real pipeline against a real PostgreSQL 16 server
with a synthetic test tone (not a real call). **Stage 1 shows `failed` only because `librosa` was not
installable in my test sandbox**; on your machine with `requirements.txt` installed, the `stage1_*` columns are filled.
This also demonstrates that failures are stored honestly instead of being replaced by fake predictions.

```
analysis_id      | VG-20261030-FD6082        |  VG-20261030-DE4C28
status           | partial                   |  failed
stage1_status    | failed                    |  failed
stage1_error     | ModuleNotFoundError: No module named 'librosa'  (both)
stage2_status    | completed                 |  skipped
stage2_label     | legitimate_like           |  (NULL)
p_phish          | 0.1880                    |  (NULL)
transcript_chars | 71                        |  0
```
