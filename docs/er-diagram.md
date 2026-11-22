# ER diagram

Generated from the live PostgreSQL catalog by `scripts/gen_er_diagram.py`; re-run it after a schema change.
Keys: **PK** primary key, **FK** foreign key, **UK** unique. Lines: `||` exactly one, `|o` zero or one,
`o{` zero or more, `o|` at most one (a UNIQUE foreign key, i.e. a 1:1 relationship).
Tables that appear in several diagrams are drawn in full once and as key-only stubs elsewhere.

How ER constructs became tables:

| ER construct | Example | Implementation |
|---|---|---|
| Strong entity | PROJECT, PROMOTER | table with surrogate `SERIAL` key + natural key `UNIQUE` (`rera_reg_no`, `pan`) |
| Weak entity | QUARTERLY_UPDATE, REG_EXTENSION, RED_FLAG, SCORE_WEIGHT, ML_CONTRIBUTION | composite PK that includes the owner's key, `ON DELETE CASCADE` |
| Multivalued attribute | PROMOTER.phone_no | separate table `promoter_phone` |
| Composite attribute | PROMOTER.address | `street`, `city`, `pincode` columns |
| Derived attribute | is_late, risk_band | `GENERATED ALWAYS AS (...) STORED` columns |
| 1:N relationship | develops, hosts | FK on the N side (`project.promoter_id`) |
| 1:1 relationship | funds via | FK with `UNIQUE` (`escrow_account.project_id`) |
| M:N relationship | requires, measures, watches | junction table with its own attributes (`project_approval.status`) |
| Relationship attribute | requires (status, dates) | columns on the junction table |

## 1. Registration and compliance

```mermaid
erDiagram
    location {
        int location_id PK
        varchar state UK
        varchar district UK
        varchar taluk UK
        varchar locality
        char pincode
    }
    promoter {
        int promoter_id PK
        varchar name
        varchar entity_type
        char pan UK
        varchar cin_llpin
        varchar name_key
        smallint exp_years_total
        smallint exp_years_post_rera
        text street
        varchar city
        char pincode
    }
    promoter_phone {
        int promoter_id PK, FK
        varchar phone_no PK
    }
    project {
        int project_id PK
        varchar rera_reg_no UK
        varchar application_no UK
        int portal_id UK
        varchar name
        varchar project_type
        varchar status
        text status_reason
        date start_date
        date approved_on
        date promised_completion
        date reg_valid_upto
        date completion_applied_on
        int total_units
        numeric est_cost
        numeric land_area_sqm
        text address
        char pincode
        varchar approving_authority
        varchar detail_level
        data_origin data_origin "scraped / derived / synthetic / user"
        int location_id FK
        int promoter_id FK
    }
    project_copromoter {
        int project_id PK, FK
        int promoter_id PK, FK
        numeric share_pct
    }
    escrow_account {
        int account_id PK
        int project_id FK, UK
        varchar bank_name
        varchar branch
        char ifsc
        numeric min_deposit_pct
        bool is_compliant
    }
    reg_extension {
        int project_id PK, FK
        date new_valid_upto PK
        date old_valid_upto
        text reason
        date granted_on
        data_origin data_origin "scraped / derived / synthetic / user"
    }
    litigation {
        int case_id PK
        varchar case_no UK
        varchar court UK
        varchar status
        date filed_on
        int project_id FK
        int promoter_id FK
    }
    approval_type {
        int type_id PK
        varchar name UK
        varchar issuing_authority
        bool is_mandatory
    }
    project_approval {
        int project_id PK, FK
        int type_id PK, FK
        varchar status
        date applied_on
        date granted_on
        date valid_until
        data_origin data_origin "scraped / derived / synthetic / user"
    }
    borrowing {
        int borrowing_id PK
        int project_id FK
        varchar lender_name
        numeric amount_borrowed
        numeric outstanding_amount
        data_origin data_origin "scraped / derived / synthetic / user"
    }
    project ||--o{ borrowing : "has loan"
    project ||--o| escrow_account : "funds via"
    project |o--o{ litigation : "project_id"
    promoter |o--o{ litigation : "promoter_id"
    location ||--o{ project : "hosts"
    promoter ||--o{ project : "develops"
    approval_type ||--o{ project_approval : "type_id"
    project ||--o{ project_approval : "requires"
    project ||--o{ project_copromoter : "co-promotes"
    promoter ||--o{ project_copromoter : "promoter_id"
    promoter ||--o{ promoter_phone : "promoter_id"
    project ||--o{ reg_extension : "project_id"
```

## 2. Quarterly progress, inventory and finances

```mermaid
erDiagram
    quarterly_update {
        int project_id PK, FK
        date quarter_end PK
        date due_date
        date filed_on
        numeric overall_pct_done
        date expected_completion
        bool litigation_disclosed
        bool is_late "derived, generated column"
    }
    inventory_snapshot {
        int project_id PK, FK
        date quarter_end PK, FK
        varchar unit_type PK
        numeric carpet_area_sqm
        int sanctioned_units
        int booked_units
        int sold_units
    }
    financial_progress {
        int project_id PK, FK
        date quarter_end PK, FK
        numeric est_total_cost
        numeric cost_incurred
        numeric amount_collected
        numeric amount_withdrawn
        numeric amount_borrowed
        numeric balance_to_complete
    }
    work_item {
        int item_id PK
        varchar name UK
        varchar category
    }
    work_progress {
        int project_id PK, FK
        date quarter_end PK, FK
        int item_id PK, FK
        numeric pct_done
        bool is_proposed
        date expected_completion
        date actual_completion
    }
    project {
        int project_id PK
    }
    quarterly_update ||--o{ financial_progress : "project_id, quarter_end"
    quarterly_update ||--o{ inventory_snapshot : "project_id, quarter_end"
    project ||--o{ quarterly_update : "project_id"
    quarterly_update ||--o{ work_progress : "project_id, quarter_end"
    work_item ||--o{ work_progress : "measures"
```

## 3. Complaints, scoring and users

```mermaid
erDiagram
    complaint_category {
        int category_id PK
        varchar name UK
        smallint severity_weight
    }
    complaint {
        int complaint_id PK
        varchar complaint_no UK
        int project_id FK
        int promoter_id FK
        text respondent_name
        numeric match_confidence
        varchar portal_status
        data_origin data_origin "scraped / derived / synthetic / user"
        int category_id FK
        text description
        text relief_sought
        date filed_on
        varchar status
        text outcome
        date resolved_on
    }
    score_model {
        int model_id PK
        varchar version UK
        text description
        bool is_active
        timestamptz created_on
    }
    score_weight {
        int model_id PK, FK
        varchar component PK
        numeric weight
    }
    health_score {
        int score_id PK
        int project_id FK
        int model_id FK
        timestamptz computed_on
        numeric approval_score
        numeric delay_score
        numeric sales_score
        numeric complaint_score
        numeric builder_score
        numeric total_score
        varchar risk_band "derived, generated column"
    }
    red_flag {
        int score_id PK, FK
        varchar flag_type PK
        varchar severity
        text detail
    }
    app_user {
        int user_id PK
        varchar name
        varchar email UK
        varchar role
        timestamptz created_on
    }
    watchlist {
        int user_id PK, FK
        int project_id PK, FK
        timestamptz added_on
    }
    notification {
        int notification_id PK
        int user_id FK
        int project_id FK
        text message
        timestamptz created_on
        bool is_read
    }
    project {
        int project_id PK
    }
    promoter {
        int promoter_id PK
    }
    complaint_category |o--o{ complaint : "classifies"
    project |o--o{ complaint : "receives"
    promoter |o--o{ complaint : "promoter_id"
    project ||--o{ health_score : "scored as"
    score_model ||--o{ health_score : "computed with"
    app_user ||--o{ notification : "user_id"
    project ||--o{ notification : "project_id"
    health_score ||--o{ red_flag : "score_id"
    score_model ||--o{ score_weight : "model_id"
    app_user ||--o{ watchlist : "watches"
    project ||--o{ watchlist : "project_id"
```

## 4. AI and ML layer

```mermaid
erDiagram
    source_document {
        int doc_id PK
        int project_id FK
        varchar filename
        varchar doc_type
        text content_text
        char sha256 UK
        text source_url
        int uploaded_by FK
        timestamptz uploaded_on
    }
    ai_processing_run {
        int run_id PK
        varchar task
        int doc_id FK
        int complaint_id FK
        int project_id FK
        varchar model_name
        varchar model_version
        timestamptz started_at
        timestamptz finished_at
        varchar status
        text error_message
        jsonb raw_output
    }
    extraction_staging {
        int staging_id PK
        int run_id FK
        varchar target_entity
        int target_id
        varchar field_name
        text extracted_value
        numeric confidence
        text source_snippet
        text validation_note
        varchar review_status
        int reviewed_by FK
        timestamptz reviewed_on
        timestamptz promoted_on
    }
    ai_summary {
        int summary_id PK
        int project_id FK
        int score_id FK
        int run_id FK
        text summary_text
        timestamptz created_on
    }
    ml_model {
        int model_id PK
        varchar task UK
        varchar version UK
        varchar algorithm
        timestamptz trained_on
        int n_train
        jsonb metrics
        jsonb params
        bool is_active
    }
    ml_prediction {
        int prediction_id PK
        int project_id FK, UK
        int model_id FK, UK
        numeric probability
        bool outcome_known
        bool actual_label
        timestamptz predicted_on
    }
    ml_contribution {
        int prediction_id PK, FK
        varchar feature PK
        text feature_value
        numeric delta
    }
    ml_anomaly {
        int project_id PK, FK
        int model_id PK, FK
        date quarter_end FK
        numeric anomaly_score
        bool is_anomaly
        text reason
    }
    project {
        int project_id PK
    }
    complaint {
        int complaint_id PK
    }
    health_score {
        int score_id PK
    }
    app_user {
        int user_id PK
    }
    quarterly_update {
        int project_id PK
        date quarter_end PK
    }
    complaint |o--o{ ai_processing_run : "complaint_id"
    project |o--o{ ai_processing_run : "project_id"
    source_document |o--o{ ai_processing_run : "doc_id"
    ai_processing_run ||--o{ ai_summary : "run_id"
    health_score |o--o{ ai_summary : "score_id"
    project ||--o{ ai_summary : "project_id"
    ai_processing_run ||--o{ extraction_staging : "run_id"
    app_user |o--o{ extraction_staging : "reviewed_by"
    ml_model ||--o{ ml_anomaly : "model_id"
    project ||--o{ ml_anomaly : "project_id"
    quarterly_update ||--o{ ml_anomaly : "project_id, quarter_end"
    ml_prediction ||--o{ ml_contribution : "prediction_id"
    ml_model ||--o{ ml_prediction : "model_id"
    project ||--o{ ml_prediction : "project_id"
    app_user |o--o{ source_document : "uploaded_by"
    project |o--o{ source_document : "project_id"
```

## Normalisation (3NF)

* **1NF**: every column is atomic. Repeating data became rows: phone numbers (`promoter_phone`), unit types per
  quarter (`inventory_snapshot`), work items per quarter (`work_progress`), extensions (`reg_extension`).
* **2NF**: tables with composite keys hold only facts about the whole key. `inventory_snapshot`
  (project, quarter, unit type) stores units and bookings for that unit type in that quarter; the quarter's own
  facts (filed date, % complete) live once in `quarterly_update`.
* **3NF**: no non-key column depends on another non-key column. District and taluk are in `location`, not
  repeated per project; builder details are in `promoter`; complaint severity weight is in
  `complaint_category`, not on each complaint; scoring weights are rows in `score_weight`, not constants in code.
* Deliberate, documented exceptions: `health_score.risk_band` and `quarterly_update.is_late` are derived values,
  stored as **generated columns** so they can never disagree with the data they come from;
  `financial_progress.balance_to_complete` is stored as published-derived (est. cost minus cost incurred) and noted
  in the schema.

## Integrity rules enforced by the database

* **Primary, unique and foreign keys** on every table, with `ON DELETE CASCADE` for weak entities and
  `SET NULL` where a parent may disappear (a document's project).
* **CHECK constraints** (85): valid PIN code and PAN formats, IFSC format, percentages 0-100, booked + sold units
  <= sanctioned, completion after start, extension pushes the date forward, complaint resolved after filing,
  approval status `Granted` requires a grant date, at least one of project / builder / respondent on a complaint.
* **Domain** `data_origin` (`scraped`, `derived`, `synthetic`, `user`) used on every table whose values are not all
  copied from the portal.
* **Partial unique indexes**: only one active `score_model`, only one active `ml_model` per task.
* Rows from the portal that break a rule are **not** forced in: the ETL logs them to MongoDB `etl_rejects`.

## Stored logic

| Object | Kind | What it does |
|---|---|---|
| `compute_health_score(project, as_of)` | function | scores a project from the evidence known on any date; writes the score and every red flag |
| `recompute_all_scores()` | function | rescores every project with full portal details |
| `clamp100`, `inr_text` | functions | helpers: clamp to 0-100; rupees as crore / lakh in flag text |
| `reg_extension_fill`, `reg_extension_apply` | triggers | fill the old validity date; push the project's validity forward |
| `complaint_status_stamp` | trigger | stamp / clear `resolved_on` when a complaint's status changes |
| `rescore_on_qpr`, `rescore_on_complaint`, `rescore_on_approval` | triggers | new evidence rescores the project (switchable off for bulk loads) |
| `health_score_notify` | trigger | a score change of 5+ points or a band change notifies watchers |
| `staging_review_stamp` | trigger | timestamps a reviewer's decision on an AI value |
| `v_project_overview`, `v_latest_score` (`DISTINCT ON`) | views | one row per project with its latest score |
| `v_score_history` (`LAG`, moving average) | view | score trend per project |
| `v_builder_track_record` (CTE, `RANK`, `NTILE`) | view | builder record across all projects |
| `v_district_ranking` (`DENSE_RANK`, `PERCENT_RANK`) | view | rank within district |
| `v_sales_velocity` (`LAG`) | view | units booked per quarter |
| `v_ml_risk`, `v_rule_vs_ml` | views | active model's predictions; where rules and ML disagree |
| `v_review_queue` | view | AI values waiting for review, with their source |
