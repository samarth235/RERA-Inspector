# RERA Inspector

A database system for real estate project risk assessment, built for the RVCE DBMS Experiential Learning project (2026-27).

PostgreSQL stores verified project records and computes an explainable 0-100 **project health score** using SQL rules. An AI layer reads project documents and complaint text, but its output goes through validation and human review before anything reaches the verified tables. The AI also writes plain-language explanations of the score. It never sets the score.

> All promoters, projects, registration numbers and complaints in the sample data are **fictional**.

## Stack

| Layer | Technology |
|---|---|
| Database | PostgreSQL 15+ (tested on 16) |
| Backend | Python 3.10+, FastAPI, psycopg2 |
| AI | Claude API (`anthropic` SDK). Falls back to an offline rule-based engine if no API key is set |
| Frontend | HTML, CSS, JavaScript, Chart.js |

## Setup

```bash
# 1. PostgreSQL (macOS / Homebrew)
brew install postgresql@16
brew services start postgresql@16
export PATH="/opt/homebrew/opt/postgresql@16/bin:$PATH"

# 2. Database: schema, functions, reference data, sample data, score history
./scripts/setup_db.sh

# 3. Python environment
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 4. (Optional) enable Claude for the AI features
cp .env.example .env      # then put your ANTHROPIC_API_KEY in .env

# 5. Run
.venv/bin/uvicorn backend.main:app --reload
```

Open http://localhost:8000. Interactive API docs are at http://localhost:8000/docs.

Re-running `./scripts/setup_db.sh` drops and rebuilds the `rera` schema. All your data is reset.

## Project layout

```
db/01_schema.sql         tables, keys, constraints, indexes (3NF)
db/02_logic.sql          compute_health_score(), triggers, views
db/03_reference.sql      approval types, complaint categories, work items, score models, demo users
db/04_sample_data.sql    generated fictional data (do not edit; run the generator)
scripts/generate_sample_data.py
scripts/setup_db.sh
backend/main.py          REST API + serves the frontend
backend/pipeline.py      AI run -> validate -> stage -> review -> promote
backend/ai.py            Claude API calls (structured JSON output) + offline fallback
backend/showcase.py      read-only queries for the SQL Explorer page
frontend/                single-page UI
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

## AI workflow

1. **Upload** a registration certificate, QPR or approval letter (`samples/` has examples). For each field the AI returns a value, a confidence and the exact quote that supports it.
2. **Validate:** the backend checks date formats, PIN codes and allowed values, and compares each value with the existing verified record. A low-confidence or contradictory value gets a note.
3. **Review:** in the AI Workbench, a reviewer approves, corrects or rejects each value.
4. **Promote:** approved values are written to the verified tables in one transaction. This can update an existing project or create a new one. The project is then rescored.
5. **Audit:** every AI call is logged in `ai_processing_run` with the task, model name and version, timestamps, status and raw JSON output.

New complaints work the same way. The AI suggests a category and severity, and the category becomes verified data only after a reviewer approves it.

Risk summaries are built only from verified rows and the rule-based flags. Any risk the model cites that does not match an actual flag is dropped.

To use Claude, set `ANTHROPIC_API_KEY` in `.env`. The default model is `claude-opus-5-5`; you can change it with `RERA_AI_MODEL`. Requests use structured JSON output and server-side refusal fallback. Without a key, a keyword and regex engine runs instead, and every result is labelled `rule-based-fallback`.

## Limitations

- Scanned PDFs need OCR first. The upload rejects PDFs that contain no text.
- The sample data is synthetic. Rule thresholds would need calibration against real RERA data.
- The system flags issues to investigate. It does not guarantee a project is safe and does not replace official verification or professional advice.
