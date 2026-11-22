# RERA Inspector

A database system for real estate project risk assessment, built for the RVCE DBMS Experiential Learning project (2026-27).

PostgreSQL stores verified project records and computes an explainable 0-100 **project health score** using SQL rules. An AI layer reads project documents and complaint text, but its output goes through validation and human review before anything reaches the verified tables. The AI also writes plain-language explanations of the score. It never sets the score.

> All promoters, projects, registration numbers and complaints in the sample data are **fictional**.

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
| Project details page (2,219: every withdrawn/revoked/transferred project, about half of all ongoing ones, and a random sample) | promoter (PAN/CIN), cost, units, escrow bank, quarterly progress reports (QPRs), work items, NOCs, complaints |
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
backend/ai.py            Claude API calls (structured JSON output) + offline fallback
backend/showcase.py      read-only queries for the SQL Explorer page
frontend/                React app (src/pages: search, project dossier, builders, compare, watchlist,
                         review queue, SQL Explorer, scoring method)
tests/test_api.py        API smoke test
samples/                 example documents to upload in the AI Workbench
```

## How the ER diagrams map to tables

| ER element | Table |
|---|---|
| LOCATION, PROMOTER, PROJECT, APPROVAL_TYPE, BORROWING, LITIGATION | same names |
| PROMOTER.phone_no (multivalued) | `promoter_phone` |
| PROMOTER.address (composite) | `street`, `city`, `pincode` columns |
| develops, hosts (N:1) | FKs `project.promoter_id`, `project.location_id` |
| co-promotes | `project_copromoter` |
| funds via (1:1) | `escrow_account.project_id UNIQUE` |
| REG_EXTENSION (weak) | `reg_extension`, PK (project_id, new_valid_upto) |
| requires (M:N with attributes) | `project_approval` |
| QUARTERLY_UPDATE (weak), is_late (derived) | `quarterly_update`, generated column `is_late` |
| INVENTORY_SNAPSHOT, FINANCIAL_PROGRESS (weak) | composite FK to `quarterly_update` |
| measures (M:N) | `work_progress` |
| SCORE_MODEL, SCORE_WEIGHT (weak) | `score_model`, `score_weight` |
| HEALTH_SCORE, risk_band (derived) | `health_score`, generated column `risk_band` |
| RED_FLAG (weak) | `red_flag`, PK (score_id, flag_type) |
| COMPLAINT, COMPLAINT_CATEGORY, APP_USER, watches | `complaint`, `complaint_category`, `app_user`, `watchlist` |
| Notifications | `notification` |
| AI layer | `source_document`, `ai_processing_run`, `extraction_staging`, `ai_summary` |

## DBMS features used

- **Constraints:** primary keys, composite keys, foreign keys with `ON DELETE` rules, `CHECK`, `UNIQUE`, a partial unique index (only one active score model)
- **Generated columns:** `quarterly_update.is_late`, `health_score.risk_band`
- **Stored functions:** `compute_health_score(project_id, as_of)` rebuilds a score from the evidence known on any date. That is how score history is produced. `recompute_all_scores()` rescores every project.
- **Triggers:**
  - A new registration extension updates the project's validity date.
  - Complaint status changes stamp `resolved_on`.
  - A new quarterly report, complaint or approval change automatically rescores the project.
  - A score change of 5 or more points notifies everyone watching the project.
- **Views:** `v_project_overview`, `v_latest_score` (`DISTINCT ON`), `v_score_history` (`LAG`, moving average), `v_builder_track_record` (CTE, `RANK`, `NTILE`), `v_sales_velocity`, `v_state_ranking` (`DENSE_RANK`, `PERCENT_RANK`), `v_review_queue`
- **Indexes** on foreign keys and frequent filters, including a partial index on pending reviews
- **Transactions:** each API request runs in one transaction. Promoting AI output is all-or-nothing.

The **SQL Explorer** page runs fixed read-only queries that demonstrate joins, `HAVING`, window functions, correlated subqueries, `NOT EXISTS`, `LATERAL` and `UNION ALL`.

## Health score

Each component is scored 0-100 by rules in `db/02_logic.sql`. The components are then combined using the weights of the active `score_model`.

| Component | Rule | Weight in v1.0 |
|---|---|---|
| Approval | Share of mandatory approvals granted and still valid | 20% |
| Delay | 100 − 1.5 × (expected % − reported %); −10 per extension; −5 per late QPR in the last 4; −25 if the promised date has passed | 30% |
| Sales | (booked + sold) ÷ sanctioned units, measured against max(30%, 90% × time elapsed) | 15% |
| Complaint | 100 − 4 × (unresolved severity weight + 0.3 × resolved weight) per 100 units | 20% |
| Builder | Promoter's other projects' average score (70 if none) + post-RERA experience (max 10) − 10 per pending case − 20 if escrow is non-compliant | 15% |

Risk band: **Low** ≥ 75, **Moderate** ≥ 50, **High** < 50.

Every rule that fires also writes a `red_flag` row, so each score can be audited. Examples: `PENDING_APPROVAL`, `CONSTRUCTION_DELAY`, `LOW_SALES`, `UNRESOLVED_COMPLAINTS`, `ESCROW_NON_COMPLIANT`, `EXCESS_WITHDRAWAL`.

## ML layer (`python -m ml`)

Three jobs, one transaction. Results live in `ml_model`, `ml_prediction`, `ml_contribution` and
`ml_anomaly` (`db/04_ml.sql`); pickled models and metrics go to MongoDB `ml_artifacts`. ML never sets the
health score: `compute_health_score()` turns its output into red flags, so it stays auditable evidence.

| Job | Type | What it does |
|---|---|---|
| Entity match (finder) | fuzzy matching (rapidfuzz) | Links complaints to the project/builder they name. Tuned for precision: whole-name match, phase numbers must agree, builder names compared on their distinctive words. Stores `match_confidence`. |
| Distress model (evaluator) | supervised, HistGradientBoosting | Probability that a project ends up withdrawn/revoked, more than 12 months late, or complained about. Uses only facts known on its approval date. Per-project explanations by occlusion in `ml_contribution`. |
| QPR anomalies (finder) | unsupervised, Isolation Forest | Flags the ~5% of quarterly reports with the most unusual money/progress ratios (e.g. withdrawn far more than buyers paid in, progress going backwards), with the reason in words. |

Evaluation of the distress model (labels are real outcomes, 6,684 projects):

| | AUC | Brier | Logistic baseline AUC |
|---|---|---|---|
| 5-fold cross-validation | 0.72 | 0.19 | 0.69 |
| Temporal: train 2017-2020, test 2021+ | 0.68 | 0.26 | 0.67 |

On the temporal test the boosted model is only level with the logistic baseline, so most of its edge comes
from cross-validation; we report both rather than pick one.
Calibration is close (predicted 0.70 -> observed 0.70). The ML band is High at >= 0.85: 97.5% of projects
above that line with a known outcome were in distress. `v_rule_vs_ml` lists projects where the
rule score and the model disagree.

## AI workflow

1. **Upload** a registration certificate, QPR or approval letter (`samples/` has examples). For each field the AI returns a value, a confidence and the exact quote that supports it.
2. **Validate:** the backend checks date formats, PIN codes and allowed values, and compares each value with the existing verified record. A low-confidence or contradictory value gets a note.
3. **Review:** in the AI Workbench, a reviewer approves, corrects or rejects each value.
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
- The sample data is synthetic. Rule thresholds would need calibration against real RERA data.
- The system flags issues to investigate. It does not guarantee a project is safe and does not replace official verification or professional advice.
