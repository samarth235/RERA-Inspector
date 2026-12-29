# RERA Inspector

A database system that checks Karnataka real-estate projects before a buyer invests, built for the RVCE DBMS
Experiential Learning project (2026-27).

All data is **real**, scraped from the Karnataka RERA portal: 9,136 registered projects, 5,717 builders,
6,941 complaints and 6,074 quarterly progress reports. PostgreSQL stores the verified facts and computes an
explainable 0-100 **health score** with SQL rules; every rule that fires leaves a red flag with its figures.
Machine learning adds a separate **distress estimate** and anomaly checks as evidence, and Gemini explains the
result in plain words. Neither the ML nor the AI ever sets the score.

## Documentation

| Document | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | components, data flow, why PostgreSQL and MongoDB each hold what they hold |
| [docs/er-diagram.md](docs/er-diagram.md) | ER diagrams generated from the live schema, normalisation, constraints, triggers, views |
| [docs/data.md](docs/data.md) | portal sources, loading, provenance, data-quality problems and how they were handled |
| [docs/scoring-and-ml.md](docs/scoring-and-ml.md) | health score rules, the three ML jobs and their evaluation, rule-vs-ML disagreement, AI guards |
| [docs/viva.md](docs/viva.md) | 10-minute demo script and expected questions with answers |
| [docs/screenshots.md](docs/screenshots.md) | 21 screenshots of the main pages, each explained |
| [docs/report-overview.md](docs/report-overview.md) | abstract, objectives, requirements, testing, results, conclusion, references, and a map of the report |

## Stack

| Layer | Technology |
|---|---|
| Database | PostgreSQL 16 (relational, verified facts) + MongoDB 7 (raw pages, documents, AI cache, model artifacts), via Docker |
| Backend | Python 3.10+, FastAPI, psycopg2 |
| AI explainer | Gemini (`gemini-3.8-flash`) on Vertex AI, `google-genai` SDK. Falls back to an offline rule-based engine |
| ML | scikit-learn (HistGradientBoosting, IsolationForest), rapidfuzz |
| Frontend | React 18 + React Router, Vite, Chart.js |

## Setup

Needs Docker and Python 3.10+.

```bash
# 1. Python environment
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip

# 2. PostgreSQL 16 + MongoDB 7, scrape the Karnataka RERA portal, load and score
./scripts/setup_db.sh                             # DETAIL_LIMIT=1000 by default

# 3. Frontend (Node 18+): build once; FastAPI serves frontend/dist
cd frontend && npm install && npm run build && cd ..

# 4. Run
.venv/bin/uvicorn backend.main:app --reload
```

For frontend development run `npm run dev` in `frontend/` (http://localhost:5173, proxies `/api` to :8000).
`python -m tests.test_api` smoke-tests every endpoint against the live database.

The scrape is polite (1.5 s between requests) and resumable: pages already stored in MongoDB are not
fetched again. `python -m etl` alone rebuilds the `rera` schema from what is stored (about 4 minutes).
Re-running it resets all PostgreSQL data.

## Data

All project data is real, from rera.karnataka.gov.in:

| Source | What we keep |
|---|---|
| District search (all 31 districts) | every registered project: status, dates, original vs extended completion, extensions |
| Project details page (3,251: every ongoing, withdrawn, revoked and transferred project, plus a random sample of the rest) | promoter (PAN/CIN), cost, units, escrow bank, quarterly progress reports (QPRs), work items, NOCs, complaints |
| Completed-projects list | completion application date |
| Lok Adalat orders | complaint relief sought and disposal |

`data_origin` on project, extension, approval, borrowing and complaint rows says whether a value was
`scraped` from the portal or `derived` from scraped values (the rule is commented in `db/01_schema.sql`).
Nothing negative about a real builder or project is ever synthesised. Complainant names are not stored.
Rows that break a constraint are not forced in; they go to MongoDB `etl_rejects` with the reason.

Only projects with a full details page (`detail_level = 'full'`) get a rule-based health score.

## Project layout

```
db/01_schema.sql         tables, keys, constraints, indexes (3NF)
db/02_logic.sql          compute_health_score(), triggers, views
db/03_reference.sql      approval types, complaint categories, work items, score models, demo users
scraper/                 K-RERA portal scraper -> MongoDB rera_raw (raw_pages, project_index)
etl/parse.py             portal HTML -> dicts (both portal page layouts)
etl/load.py              dicts -> PostgreSQL (rera schema) + MongoDB projects / etl_rejects
ml/                      complaint matching, distress model, QPR anomaly finder
db/04_ml.sql             ML result tables and views
scripts/setup_db.sh      docker compose up + scrape + load + ML
docker-compose.yml       PostgreSQL 16 + MongoDB 7
backend/main.py          REST API + serves the frontend
backend/pipeline.py      AI run -> validate -> stage -> review -> promote
backend/ai.py            Gemini (Vertex AI) calls with structured JSON output, Mongo cache, offline fallback
backend/showcase.py      read-only queries for the SQL Explorer page
frontend/                React app (src/pages: search, project dossier, builders, compare, watchlist,
                         review queue, SQL Explorer, scoring method)
tests/test_api.py        API smoke test
samples/                 example documents for POST /api/documents
docs/                    architecture, ER diagram, data, scoring and ML, viva guide
scripts/gen_er_diagram.py  regenerates docs/er-diagram.md from the live schema
```

## DBMS features used

- **Schema:** 33 tables in 3NF, 44 foreign keys, 85 CHECK constraints, a `data_origin` DOMAIN, partial unique
  indexes (one active score model; one active ML model per task). See [docs/er-diagram.md](docs/er-diagram.md).
- **Generated columns:** `quarterly_update.is_late`, `health_score.risk_band`.
- **Stored functions:** `compute_health_score(project_id, as_of)` scores from the evidence known on any date;
  `recompute_all_scores()`; helpers `clamp100`, `inr_text`.
- **Triggers (11):** extension pushes the validity date; complaint status stamps `resolved_on`; new QPR, complaint
  or approval rescores the project; a 5-point score change notifies watchers; reviewer decisions are timestamped.
- **Views:** `v_project_overview`, `v_latest_score` (`DISTINCT ON`), `v_score_history` (`LAG`, moving average),
  `v_builder_track_record` (CTE, `RANK`, `NTILE`), `v_district_ranking` (`DENSE_RANK`, `PERCENT_RANK`),
  `v_sales_velocity`, `v_ml_risk`, `v_rule_vs_ml`, `v_review_queue`.
- **Transactions:** the ETL load is one transaction with a savepoint per project; each API request is one
  transaction; promoting reviewed AI values is all-or-nothing.
- **SQL Explorer** page: fixed read-only queries showing joins, `HAVING`, window functions, a recursive CTE,
  correlated subqueries, `NOT EXISTS`, `LATERAL`, `UNION ALL`.
- **MongoDB:** raw pages, the full parsed portal record, ETL rejects, AI cache, model artifacts, and an activity log
  read with an aggregation pipeline.

## Health score

Five components scored 0-100 by rules in `db/02_logic.sql`, combined with the weights of the active
`score_model` (v1.0: approvals 20%, delay 30%, sales 15%, complaints 20%, builder record 15%).
Low risk ≥ 75, Moderate ≥ 50, High < 50; a withdrawn or revoked registration caps the score at 40.
Full rules and red-flag counts: [docs/scoring-and-ml.md](docs/scoring-and-ml.md).

## ML layer (`python -m ml`)

Three jobs, one transaction. Results live in `ml_model`, `ml_prediction`, `ml_contribution` and
`ml_anomaly` (`db/04_ml.sql`); pickled models and metrics go to MongoDB `ml_artifacts`. ML never sets the
health score: `compute_health_score()` turns its output into red flags, so it stays auditable evidence.

| Job | Type | What it does |
|---|---|---|
| Entity match (finder) | fuzzy matching (rapidfuzz) | Links complaints to the project/builder they name. Tuned for precision: whole-name match, phase numbers must agree, builder names compared on their distinctive words. Stores `match_confidence`. |
| Distress model (evaluator) | supervised, HistGradientBoosting | Probability that a project ends up withdrawn/revoked, more than 12 months late, or complained about. Uses only facts known on its approval date. Per-project explanations by occlusion in `ml_contribution`. |
| QPR anomalies (finder) | unsupervised, Isolation Forest | Flags the ~5% of quarterly reports with the most unusual money/progress ratios (e.g. withdrawn far more than buyers paid in, progress going backwards), with the reason in words. |

Evaluation of the distress model (labels are real outcomes, 6,714 projects):

| | AUC | Brier | Logistic baseline AUC |
|---|---|---|---|
| 5-fold cross-validation | 0.72 | 0.19 | 0.69 |
| Temporal: train 2017-2020, test 2021+ | 0.67 | 0.26 | 0.67 |

On the temporal test the boosted model is only level with the logistic baseline, so most of its edge comes
from cross-validation; we report both rather than pick one.
Calibration is close (predicted 0.70 -> observed 0.70). The ML band is High at >= 0.85: on projects held out of
training, 90.9% above that line were in distress (41.5% in the Low band, so Low is not "safe"). `v_rule_vs_ml` lists projects where the
rule score and the model disagree.

## AI workflow

1. **Upload** a registration certificate, QPR or approval letter with `POST /api/documents` (try it at
   http://localhost:8000/docs; `samples/` has examples). For each field the AI returns a value, a confidence and the exact quote that supports it.
2. **Validate:** the backend checks date formats, PIN codes and allowed values, and compares each value with the existing verified record. A low-confidence or contradictory value gets a note.
3. **Review:** a reviewer approves, corrects or rejects each value (`POST /api/review/{id}`; complaint
   categories also in the app's Review queue page).
4. **Promote:** approved values are written to the verified tables in one transaction. This can update an existing project or create a new one. The project is then rescored.
5. **Audit:** every AI call is logged in `ai_processing_run` with the task, model name and version, timestamps, status and raw JSON output.

**Complaint classification** (`python -m backend classify`): the portal publishes complaint subjects but no
category. Gemini classifies each distinct text (batches of 40; identical texts are sent once). Results with
confidence >= 0.85 are stored as `auto_approved` and become verified; the rest wait in the review queue.
Every batch is one audited `ai_processing_run`, and each staged value records the complaint it belongs to
(`extraction_staging.target_id`).

**Risk explanations** are built only from verified rows, the rule-based flags and the ML evidence (probability,
top factors, QPR anomaly). The model must present the ML probability as a statistical estimate, and any risk it
cites that does not match an actual flag is dropped.

**Questions** (`pipeline.ask`): a buyer's question is answered only from the same facts. When the facts do not
contain the answer the model returns `can_answer: false` instead of guessing.

Setup: put `GOOGLE_CLOUD_PROJECT` (and optionally `GOOGLE_CLOUD_LOCATION`, default `global`) in `.env` and run
`gcloud auth application-default login`. The model is `gemini-3.8-flash`, changeable with `RERA_AI_MODEL`.
Responses use structured JSON output and are cached in MongoDB `ai_cache`, so a database rebuild never pays
for the same call twice. Without a GCP project, a keyword and regex engine runs instead, and every result is
labelled `rule-based-fallback`.

## Limitations

- Scanned PDFs need OCR first. The upload rejects PDFs that contain no text.
- Rule weights (v1.0) are set by hand; calibrating them against observed outcomes is the next step.
- The ML label is broad (withdrawn, 12+ months late, or any complaint), so the model leans risky; its High band is
  set strictly at 0.85. On the 2021+ temporal test it is level with a logistic baseline.
- About 5,900 completed and lapsed projects have only their registration entry, not full portal details.
- The portal does not publish litigation case lists, builder phone numbers or lenders, so those tables stay empty
  (litigation Yes/No from progress reports is stored and scored).
- The system flags issues to investigate. It does not guarantee a project is safe and does not replace official verification or professional advice.
