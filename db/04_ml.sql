-- =====================================================================
-- RERA Inspector : ML layer (written by `python -m ml`)
--   ml_model         one row per trained model version, with its evaluation metrics
--   ml_prediction    evaluator output: probability of distress per project
--   ml_contribution  why: the features that moved each prediction most (weak entity)
--   ml_anomaly       finder output: unusual QPR financials per project
-- The model never writes health_score; compute_health_score() reads these tables and
-- turns them into red flags, so ML output stays auditable evidence, not a verdict.
-- =====================================================================
SET search_path TO rera, public;

CREATE TABLE ml_model (
    model_id     SERIAL PRIMARY KEY,
    task         VARCHAR(20) NOT NULL CHECK (task IN ('distress','qpr_anomaly','entity_match')),
    version      VARCHAR(40) NOT NULL,
    algorithm    VARCHAR(80) NOT NULL,
    trained_on   TIMESTAMPTZ NOT NULL DEFAULT now(),
    n_train      INT,
    metrics      JSONB,                     -- AUC, Brier, base rate, calibration, split description
    params       JSONB,
    is_active    BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (task, version)
);
-- one active model per task
CREATE UNIQUE INDEX one_active_ml_model ON ml_model (task) WHERE is_active;

CREATE TABLE ml_prediction (
    prediction_id  SERIAL PRIMARY KEY,
    project_id     INT NOT NULL REFERENCES project ON DELETE CASCADE,
    model_id       INT NOT NULL REFERENCES ml_model ON DELETE CASCADE,
    probability    NUMERIC(5,4) NOT NULL CHECK (probability BETWEEN 0 AND 1),
    outcome_known  BOOLEAN NOT NULL,        -- TRUE = the project's real outcome is already observable
    actual_label   BOOLEAN,                 -- the observed outcome, when known
    predicted_on   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (project_id, model_id)
);

-- weak entity: identified by (prediction, feature)
CREATE TABLE ml_contribution (
    prediction_id  INT NOT NULL REFERENCES ml_prediction ON DELETE CASCADE,
    feature        VARCHAR(60) NOT NULL,
    feature_value  TEXT,
    delta          NUMERIC(6,4) NOT NULL,   -- change in probability vs a typical project (+ = riskier)
    PRIMARY KEY (prediction_id, feature)
);

CREATE TABLE ml_anomaly (
    project_id     INT NOT NULL REFERENCES project ON DELETE CASCADE,
    model_id       INT NOT NULL REFERENCES ml_model ON DELETE CASCADE,
    quarter_end    DATE NOT NULL,           -- QPR the features came from
    anomaly_score  NUMERIC(6,4) NOT NULL,   -- higher = more unusual
    is_anomaly     BOOLEAN NOT NULL,
    reason         TEXT NOT NULL,           -- the metric furthest from typical, in words
    PRIMARY KEY (project_id, model_id),
    FOREIGN KEY (project_id, quarter_end) REFERENCES quarterly_update ON DELETE CASCADE
);

CREATE INDEX idx_ml_prediction_project ON ml_prediction (project_id);

-- latest active-model prediction per project
CREATE OR REPLACE VIEW v_ml_risk AS
SELECT p.project_id, p.probability, p.outcome_known, p.actual_label, m.version, m.model_id,
       -- bands chosen on observed outcomes: >= 0.85 -> 98% of known cases were in distress
       CASE WHEN p.probability >= 0.85 THEN 'High'
            WHEN p.probability >= 0.55 THEN 'Moderate' ELSE 'Low' END AS ml_band
FROM ml_prediction p JOIN ml_model m ON m.model_id = p.model_id AND m.is_active AND m.task = 'distress';

-- rule score vs ML: where the two disagree is itself worth a look
CREATE OR REPLACE VIEW v_rule_vs_ml AS
SELECT o.project_id, o.name, o.total_score, o.risk_band AS rule_band, r.probability, r.ml_band,
       (o.risk_band = 'Low' AND r.ml_band = 'High') OR (o.risk_band = 'High' AND r.ml_band = 'Low') AS disagrees
FROM v_project_overview o JOIN v_ml_risk r USING (project_id)
WHERE o.total_score IS NOT NULL;
