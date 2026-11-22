-- =====================================================================
-- RERA Inspector : relational schema (PostgreSQL 15+)
-- Normalised to 3NF. Mirrors ER diagrams 1-3 plus the AI/audit layer.
-- Loaded from the Karnataka RERA portal by etl/ (python -m etl).
-- data_origin: 'scraped' = copied from the portal, 'derived' = computed from scraped
-- values (rule noted in a comment), 'synthetic' = generated, never about a real entity,
-- 'user' = submitted by a user of this application (e.g. a complaint filed here).
-- =====================================================================

SET client_min_messages = warning;
DROP SCHEMA IF EXISTS rera CASCADE;
CREATE SCHEMA rera;
SET search_path TO rera, public;

-- ---------------------------------------------------------------------
-- ER DIAGRAM 1 : Registration and compliance
-- ---------------------------------------------------------------------

CREATE DOMAIN data_origin AS VARCHAR(10) DEFAULT 'scraped'
    CHECK (VALUE IN ('scraped','derived','synthetic','user'));

-- taluk-level location (the portal's finest consistent granularity)
CREATE TABLE location (
    location_id   SERIAL PRIMARY KEY,
    state         VARCHAR(60)  NOT NULL DEFAULT 'Karnataka',
    district      VARCHAR(80)  NOT NULL,
    taluk         VARCHAR(80)  NOT NULL,
    locality      VARCHAR(120),
    pincode       CHAR(6)      CHECK (pincode IS NULL OR pincode ~ '^[1-9][0-9]{5}$'),
    UNIQUE (state, district, taluk)
);

CREATE TABLE promoter (
    promoter_id          SERIAL PRIMARY KEY,
    name                 VARCHAR(250) NOT NULL,
    entity_type          VARCHAR(30)
                         CHECK (entity_type IN ('Company','LLP','Partnership','Proprietorship','Individual',
                                                'Society','Government','Other')),
    pan                  CHAR(10)     UNIQUE CHECK (pan IS NULL OR pan ~ '^[A-Z]{5}[0-9]{4}[A-Z]$'),
    cin_llpin            VARCHAR(60),
    name_key             VARCHAR(250) NOT NULL,   -- normalised name, used to match index-only rows
    exp_years_total      SMALLINT     NOT NULL DEFAULT 0 CHECK (exp_years_total >= 0),
    exp_years_post_rera  SMALLINT     NOT NULL DEFAULT 0 CHECK (exp_years_post_rera >= 0),
    -- composite attribute "address"
    street               TEXT,
    city                 VARCHAR(80),
    pincode              CHAR(6) CHECK (pincode IS NULL OR pincode ~ '^[1-9][0-9]{5}$'),
    CHECK (exp_years_post_rera <= exp_years_total)
);

-- multivalued attribute "phone_no"
CREATE TABLE promoter_phone (
    promoter_id  INT          NOT NULL REFERENCES promoter ON DELETE CASCADE,
    phone_no     VARCHAR(15)  NOT NULL CHECK (phone_no ~ '^\+?[0-9]{10,13}$'),
    PRIMARY KEY (promoter_id, phone_no)
);

CREATE TABLE project (
    project_id           SERIAL PRIMARY KEY,
    rera_reg_no          VARCHAR(60)  NOT NULL UNIQUE,
    application_no       VARCHAR(60)  UNIQUE,               -- NULL for projects added from an uploaded document
    portal_id            INT          UNIQUE,              -- portal's internal id (details page)
    name                 VARCHAR(250) NOT NULL,
    project_type         VARCHAR(20)  NOT NULL
                         CHECK (project_type IN ('Residential','Commercial','Mixed','Plotted')),
    status               VARCHAR(20)  NOT NULL DEFAULT 'Ongoing'
                         CHECK (status IN ('Ongoing','Completed','Lapsed','Revoked','Stalled','Withdrawn','Transferred')),
    status_reason        TEXT,                              -- authority's remark, as published
    start_date           DATE,                              -- NULL: not published (index-only rows)
    approved_on          DATE,
    promised_completion  DATE         NOT NULL,             -- completion date promised at registration
    reg_valid_upto       DATE         NOT NULL,             -- current validity, after extensions
    completion_applied_on DATE,                             -- promoter applied for completion
    total_units          INT          CHECK (total_units > 0),
    est_cost             NUMERIC(16,2) CHECK (est_cost >= 0),
    land_area_sqm        NUMERIC(14,2) CHECK (land_area_sqm >= 0),
    address              TEXT,
    pincode              CHAR(6)      CHECK (pincode IS NULL OR pincode ~ '^[1-9][0-9]{5}$'),
    approving_authority  VARCHAR(200),
    detail_level         VARCHAR(5)   NOT NULL DEFAULT 'index' CHECK (detail_level IN ('index','full')),
    data_origin          data_origin  NOT NULL,
    location_id          INT          NOT NULL REFERENCES location,          -- hosts (N:1, total)
    promoter_id          INT          NOT NULL REFERENCES promoter,          -- develops (N:1, total)
    CHECK (promised_completion > start_date),
    CHECK (reg_valid_upto >= promised_completion)
);

-- co-promotes (M:N between project and additional promoters)
CREATE TABLE project_copromoter (
    project_id   INT NOT NULL REFERENCES project ON DELETE CASCADE,
    promoter_id  INT NOT NULL REFERENCES promoter,
    share_pct    NUMERIC(5,2) CHECK (share_pct BETWEEN 0 AND 100),
    PRIMARY KEY (project_id, promoter_id)
);

-- funds via (1:1, project total) : RERA mandates a separate escrow account
CREATE TABLE escrow_account (
    account_id       SERIAL PRIMARY KEY,
    project_id       INT          NOT NULL UNIQUE REFERENCES project ON DELETE CASCADE,
    bank_name        VARCHAR(100) NOT NULL,
    branch           VARCHAR(100),
    ifsc             CHAR(11)     CHECK (ifsc IS NULL OR ifsc ~ '^[A-Z]{4}0[A-Z0-9]{6}$'),
    min_deposit_pct  NUMERIC(5,2) NOT NULL DEFAULT 70 CHECK (min_deposit_pct BETWEEN 0 AND 100),
    is_compliant     BOOLEAN      NOT NULL DEFAULT TRUE    -- misuse shows up via EXCESS_WITHDRAWAL flags
);

-- weak entity REG_EXTENSION identified by (project, new_valid_upto)
CREATE TABLE reg_extension (
    project_id      INT  NOT NULL REFERENCES project ON DELETE CASCADE,
    new_valid_upto  DATE NOT NULL,
    old_valid_upto  DATE NOT NULL,
    reason          TEXT NOT NULL,                 -- 'COVID-19' / 'Section 6' / 'Further'
    granted_on      DATE NOT NULL,                 -- derived = old_valid_upto when the portal gives no date
    data_origin     data_origin NOT NULL,
    PRIMARY KEY (project_id, new_valid_upto),
    CHECK (new_valid_upto > old_valid_upto)
);

CREATE TABLE litigation (
    case_id      SERIAL PRIMARY KEY,
    case_no      VARCHAR(60)  NOT NULL,
    court        VARCHAR(120) NOT NULL,
    status       VARCHAR(20)  NOT NULL DEFAULT 'Pending'
                 CHECK (status IN ('Pending','Disposed','Stayed','Dismissed')),
    filed_on     DATE NOT NULL,
    project_id   INT  REFERENCES project ON DELETE CASCADE,    -- subject of
    promoter_id  INT  REFERENCES promoter,                     -- party to
    UNIQUE (court, case_no),
    CHECK (project_id IS NOT NULL OR promoter_id IS NOT NULL)
);

CREATE TABLE approval_type (
    type_id            SERIAL PRIMARY KEY,
    name               VARCHAR(150) NOT NULL UNIQUE,
    issuing_authority  VARCHAR(120) NOT NULL,
    is_mandatory       BOOLEAN      NOT NULL DEFAULT TRUE
);

-- requires (M:N with relationship attributes)
CREATE TABLE project_approval (
    project_id   INT  NOT NULL REFERENCES project ON DELETE CASCADE,
    type_id      INT  NOT NULL REFERENCES approval_type,
    status       VARCHAR(20) NOT NULL DEFAULT 'Applied'
                 CHECK (status IN ('Not Applied','Applied','Granted','Rejected','Expired')),
    applied_on   DATE,
    granted_on   DATE,
    valid_until  DATE,
    data_origin  data_origin NOT NULL,             -- granted_on is derived (portal gives application date only)
    PRIMARY KEY (project_id, type_id),
    CHECK (granted_on IS NULL OR applied_on IS NULL OR granted_on >= applied_on),
    CHECK (status <> 'Granted' OR granted_on IS NOT NULL)
);

-- has loan (1:N)
CREATE TABLE borrowing (
    borrowing_id        SERIAL PRIMARY KEY,
    project_id          INT NOT NULL REFERENCES project ON DELETE CASCADE,
    lender_name         VARCHAR(120)  NOT NULL,
    amount_borrowed     NUMERIC(16,2) NOT NULL CHECK (amount_borrowed > 0),
    outstanding_amount  NUMERIC(16,2) NOT NULL CHECK (outstanding_amount >= 0),
    data_origin         data_origin   NOT NULL,
    CHECK (outstanding_amount <= amount_borrowed)
);

-- ---------------------------------------------------------------------
-- ER DIAGRAM 2 : Quarterly progress, inventory and finances
-- ---------------------------------------------------------------------

-- weak entity QUARTERLY_UPDATE identified by (project, quarter_end)
CREATE TABLE quarterly_update (
    project_id           INT  NOT NULL REFERENCES project ON DELETE CASCADE,
    quarter_end          DATE NOT NULL,
    due_date             DATE NOT NULL,
    filed_on             DATE,
    overall_pct_done     NUMERIC(5,2) NOT NULL CHECK (overall_pct_done BETWEEN 0 AND 100),
    expected_completion  DATE,
    litigation_disclosed BOOLEAN NOT NULL DEFAULT FALSE,   -- "Any litigations on the project?" answer
    -- due_date is derived: quarter_end + 15 days (K-RERA filing deadline)
    -- derived attribute is_late
    is_late              BOOLEAN GENERATED ALWAYS AS (filed_on IS NULL OR filed_on > due_date) STORED,
    PRIMARY KEY (project_id, quarter_end),
    CHECK (due_date >= quarter_end)
);

-- weak entity INVENTORY_SNAPSHOT identified by (quarterly update, unit_type)
CREATE TABLE inventory_snapshot (
    project_id        INT  NOT NULL,
    quarter_end       DATE NOT NULL,
    unit_type         VARCHAR(20) NOT NULL,     -- 1BHK, 2BHK, 3BHK, Shop, Plot ...
    carpet_area_sqm   NUMERIC(8,2) CHECK (carpet_area_sqm > 0),
    -- the portal reports "booked" only; sold_units stays 0 for scraped rows
    sanctioned_units  INT NOT NULL CHECK (sanctioned_units >= 0),
    booked_units      INT NOT NULL DEFAULT 0 CHECK (booked_units >= 0),
    sold_units        INT NOT NULL DEFAULT 0 CHECK (sold_units >= 0),
    PRIMARY KEY (project_id, quarter_end, unit_type),
    FOREIGN KEY (project_id, quarter_end) REFERENCES quarterly_update ON DELETE CASCADE,
    CHECK (booked_units + sold_units <= sanctioned_units)
);

-- weak entity FINANCIAL_PROGRESS (1:1 with quarterly update)
CREATE TABLE financial_progress (
    project_id           INT  NOT NULL,
    quarter_end          DATE NOT NULL,
    est_total_cost       NUMERIC(16,2) NOT NULL CHECK (est_total_cost > 0),
    cost_incurred        NUMERIC(16,2) NOT NULL CHECK (cost_incurred >= 0),
    amount_collected     NUMERIC(16,2) CHECK (amount_collected >= 0),  -- advance from buyers
    amount_withdrawn     NUMERIC(16,2) NOT NULL CHECK (amount_withdrawn >= 0),
    amount_borrowed      NUMERIC(16,2) CHECK (amount_borrowed >= 0),
    balance_to_complete  NUMERIC(16,2) NOT NULL CHECK (balance_to_complete >= 0),  -- derived: est - incurred
    PRIMARY KEY (project_id, quarter_end),
    FOREIGN KEY (project_id, quarter_end) REFERENCES quarterly_update ON DELETE CASCADE
);

CREATE TABLE work_item (
    item_id   SERIAL PRIMARY KEY,
    name      VARCHAR(100) NOT NULL UNIQUE,
    category  VARCHAR(40)  NOT NULL CHECK (category IN ('Structure','Services','Amenities','Infrastructure','Finishing'))
);

-- measures (M:N between quarterly update and work item)
CREATE TABLE work_progress (
    project_id           INT  NOT NULL,
    quarter_end          DATE NOT NULL,
    item_id              INT  NOT NULL REFERENCES work_item,
    pct_done             NUMERIC(5,2) NOT NULL CHECK (pct_done BETWEEN 0 AND 100),
    is_proposed          BOOLEAN NOT NULL DEFAULT TRUE,
    expected_completion  DATE,
    actual_completion    DATE,
    PRIMARY KEY (project_id, quarter_end, item_id),
    FOREIGN KEY (project_id, quarter_end) REFERENCES quarterly_update ON DELETE CASCADE
);

-- ---------------------------------------------------------------------
-- ER DIAGRAM 3 : Complaints, health scoring and users
-- ---------------------------------------------------------------------

CREATE TABLE complaint_category (
    category_id      SERIAL PRIMARY KEY,
    name             VARCHAR(60) NOT NULL UNIQUE,
    severity_weight  SMALLINT    NOT NULL CHECK (severity_weight BETWEEN 1 AND 10)
);

CREATE TABLE complaint (
    complaint_id   SERIAL PRIMARY KEY,
    complaint_no   VARCHAR(40) NOT NULL UNIQUE,
    project_id     INT  REFERENCES project ON DELETE CASCADE,     -- receives (NULL = not matched yet)
    promoter_id    INT  REFERENCES promoter ON DELETE CASCADE,    -- against
    respondent_name TEXT,                                         -- as published; used for matching
    match_confidence NUMERIC(4,3) CHECK (match_confidence BETWEEN 0 AND 1),
    portal_status  VARCHAR(60),                                   -- e.g. 'DISPOSED AUTHORITY BENCH5'
    data_origin    data_origin NOT NULL,
    category_id    INT  REFERENCES complaint_category,                   -- classifies (NULL until classified)
    description    TEXT NOT NULL,
    relief_sought  TEXT,
    filed_on       DATE NOT NULL,
    status         VARCHAR(20) NOT NULL DEFAULT 'Open'
                   CHECK (status IN ('Open','Hearing','Resolved','Dismissed','Withdrawn')),
    outcome        TEXT,
    resolved_on    DATE,
    CHECK (resolved_on IS NULL OR resolved_on >= filed_on),
    CHECK (project_id IS NOT NULL OR promoter_id IS NOT NULL OR respondent_name IS NOT NULL)
);

CREATE TABLE score_model (
    model_id    SERIAL PRIMARY KEY,
    version     VARCHAR(20) NOT NULL UNIQUE,
    description TEXT,
    is_active   BOOLEAN NOT NULL DEFAULT FALSE,
    created_on  TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- only one active model at a time
CREATE UNIQUE INDEX one_active_score_model ON score_model (is_active) WHERE is_active;

-- weak entity SCORE_WEIGHT identified by (model, component)
CREATE TABLE score_weight (
    model_id   INT NOT NULL REFERENCES score_model ON DELETE CASCADE,
    component  VARCHAR(20) NOT NULL CHECK (component IN ('approval','delay','sales','complaint','builder')),
    weight     NUMERIC(4,3) NOT NULL CHECK (weight BETWEEN 0 AND 1),
    PRIMARY KEY (model_id, component)
);

CREATE TABLE health_score (
    score_id         SERIAL PRIMARY KEY,
    project_id       INT NOT NULL REFERENCES project ON DELETE CASCADE,   -- scored as
    model_id         INT NOT NULL REFERENCES score_model,                 -- computed with
    computed_on      TIMESTAMPTZ NOT NULL DEFAULT now(),
    approval_score   NUMERIC(5,2) NOT NULL CHECK (approval_score  BETWEEN 0 AND 100),
    delay_score      NUMERIC(5,2) NOT NULL CHECK (delay_score     BETWEEN 0 AND 100),
    sales_score      NUMERIC(5,2) NOT NULL CHECK (sales_score     BETWEEN 0 AND 100),
    complaint_score  NUMERIC(5,2) NOT NULL CHECK (complaint_score BETWEEN 0 AND 100),
    builder_score    NUMERIC(5,2) NOT NULL CHECK (builder_score   BETWEEN 0 AND 100),
    total_score      NUMERIC(5,2) NOT NULL CHECK (total_score     BETWEEN 0 AND 100),
    -- derived attribute risk_band
    risk_band        VARCHAR(10) GENERATED ALWAYS AS (
                        CASE WHEN total_score >= 75 THEN 'Low'
                             WHEN total_score >= 50 THEN 'Moderate'
                             ELSE 'High' END) STORED
);

-- weak entity RED_FLAG identified by (score, flag_type)
CREATE TABLE red_flag (
    score_id   INT NOT NULL REFERENCES health_score ON DELETE CASCADE,
    flag_type  VARCHAR(40) NOT NULL,
    severity   VARCHAR(10) NOT NULL CHECK (severity IN ('Low','Medium','High','Critical')),
    detail     TEXT NOT NULL,
    PRIMARY KEY (score_id, flag_type)
);

CREATE TABLE app_user (
    user_id     SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL,
    email       VARCHAR(150) NOT NULL UNIQUE CHECK (email ~* '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
    role        VARCHAR(20)  NOT NULL DEFAULT 'buyer' CHECK (role IN ('buyer','analyst','reviewer','admin')),
    created_on  TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- watches (M:N)
CREATE TABLE watchlist (
    user_id     INT NOT NULL REFERENCES app_user ON DELETE CASCADE,
    project_id  INT NOT NULL REFERENCES project  ON DELETE CASCADE,
    added_on    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, project_id)
);

CREATE TABLE notification (
    notification_id  SERIAL PRIMARY KEY,
    user_id          INT NOT NULL REFERENCES app_user ON DELETE CASCADE,
    project_id       INT NOT NULL REFERENCES project  ON DELETE CASCADE,
    message          TEXT NOT NULL,
    created_on       TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_read          BOOLEAN NOT NULL DEFAULT FALSE
);

-- ---------------------------------------------------------------------
-- AI LAYER : source documents, processing audit, staging, summaries
-- ---------------------------------------------------------------------

CREATE TABLE source_document (
    doc_id        SERIAL PRIMARY KEY,
    project_id    INT REFERENCES project ON DELETE SET NULL,   -- may be unknown until extraction
    filename      VARCHAR(255) NOT NULL,
    doc_type      VARCHAR(30)  NOT NULL
                  CHECK (doc_type IN ('Registration','QPR','Approval','Brochure','Complaint','Other')),
    content_text  TEXT NOT NULL,
    sha256        CHAR(64) NOT NULL UNIQUE,            -- de-duplicates identical uploads
    source_url    TEXT,
    uploaded_by   INT REFERENCES app_user,
    uploaded_on   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE ai_processing_run (
    run_id         SERIAL PRIMARY KEY,
    task           VARCHAR(30) NOT NULL CHECK (task IN ('extract_fields','classify_complaint','classify_batch','risk_summary','answer_question')),
    doc_id         INT REFERENCES source_document ON DELETE CASCADE,
    complaint_id   INT REFERENCES complaint       ON DELETE CASCADE,
    project_id     INT REFERENCES project         ON DELETE CASCADE,
    model_name     VARCHAR(60) NOT NULL,
    model_version  VARCHAR(30) NOT NULL,
    started_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at    TIMESTAMPTZ,
    status         VARCHAR(12) NOT NULL DEFAULT 'running' CHECK (status IN ('running','succeeded','failed')),
    error_message  TEXT,
    raw_output     JSONB,
    CHECK (finished_at IS NULL OR finished_at >= started_at)
);

-- AI-extracted values wait here until a human reviewer approves them
CREATE TABLE extraction_staging (
    staging_id       SERIAL PRIMARY KEY,
    run_id           INT NOT NULL REFERENCES ai_processing_run ON DELETE CASCADE,
    target_entity    VARCHAR(30) NOT NULL,          -- project / project_approval / complaint ...
    target_id        INT,                           -- row the value is for (batch runs cover many rows)
    field_name       VARCHAR(60) NOT NULL,
    extracted_value  TEXT,
    confidence       NUMERIC(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    source_snippet   TEXT,
    validation_note  TEXT,                          -- format / contradiction checks
    review_status    VARCHAR(15) NOT NULL DEFAULT 'pending'
                     CHECK (review_status IN ('pending','approved','rejected','auto_approved')),
    reviewed_by      INT REFERENCES app_user,
    reviewed_on      TIMESTAMPTZ,
    promoted_on      TIMESTAMPTZ,                   -- when copied into verified tables
    CHECK (promoted_on IS NULL OR review_status IN ('approved','auto_approved'))
);

CREATE TABLE ai_summary (
    summary_id    SERIAL PRIMARY KEY,
    project_id    INT NOT NULL REFERENCES project ON DELETE CASCADE,
    score_id      INT REFERENCES health_score ON DELETE SET NULL,
    run_id        INT NOT NULL REFERENCES ai_processing_run ON DELETE CASCADE,
    summary_text  TEXT NOT NULL,
    created_on    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------
-- INDEXES (FK look-ups and frequent filters)
-- ---------------------------------------------------------------------
CREATE INDEX idx_project_promoter      ON project (promoter_id);
CREATE INDEX idx_project_location      ON project (location_id);
CREATE INDEX idx_project_name_lower    ON project (lower(name));
CREATE INDEX idx_project_status        ON project (status);
CREATE INDEX idx_promoter_name_key     ON promoter (name_key);
CREATE INDEX idx_complaint_promoter    ON complaint (promoter_id);
CREATE INDEX idx_litigation_promoter   ON litigation (promoter_id);
CREATE INDEX idx_litigation_project    ON litigation (project_id);
CREATE INDEX idx_borrowing_project     ON borrowing (project_id);
CREATE INDEX idx_complaint_project     ON complaint (project_id, status);
CREATE INDEX idx_health_project_time   ON health_score (project_id, computed_on DESC);
CREATE INDEX idx_qpr_project_time      ON quarterly_update (project_id, quarter_end DESC);
CREATE INDEX idx_staging_pending       ON extraction_staging (review_status) WHERE review_status = 'pending';
CREATE INDEX idx_notification_user     ON notification (user_id, is_read);
