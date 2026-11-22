-- =====================================================================
-- RERA Inspector : stored functions, triggers and views
-- The numeric health score is computed ONLY here, from explicit rules.
-- =====================================================================
SET search_path TO rera, public;

-- ---------------------------------------------------------------------
-- Helper: clamp a value to [0,100]
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION clamp100(v NUMERIC) RETURNS NUMERIC
LANGUAGE sql IMMUTABLE AS $$ SELECT LEAST(100, GREATEST(0, ROUND(v, 2))) $$;

-- Helper: rupees in Indian units for flag text (114.37 crore, 3.39 lakh)
CREATE OR REPLACE FUNCTION inr_text(v NUMERIC) RETURNS TEXT
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN v IS NULL THEN 'n/a'
                WHEN abs(v) >= 1e7 THEN '₹' || to_char(v / 1e7, 'FM999G990D00') || ' crore'
                WHEN abs(v) >= 1e5 THEN '₹' || to_char(v / 1e5, 'FM990D00') || ' lakh'
                ELSE '₹' || to_char(v, 'FM99G990') END
$$;

-- ---------------------------------------------------------------------
-- Latest health score per project (DISTINCT ON)
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_latest_score AS
SELECT DISTINCT ON (project_id) *
FROM health_score
ORDER BY project_id, computed_on DESC, score_id DESC;

-- ---------------------------------------------------------------------
-- compute_health_score(project_id) -> new score_id
--
-- Component rules (each 0-100), combined with the ACTIVE score_model weights:
--   approval  : share of mandatory approvals that are Granted and not expired
--   delay     : construction progress vs. time elapsed, minus penalties for
--               registration extensions, late QPR filings, missed completion date
-- p_as_of rebuilds the score from evidence known on that date (point-in-time),
-- which is how historical score trends are produced.
--   sales     : (booked + sold) / sanctioned units vs. an elapsed-time target
--   complaint : severity-weighted unresolved complaints per 100 units
--   builder   : promoter's other projects' latest scores, experience,
--               pending litigation and escrow compliance
-- Every red flag raised is stored with the score so it can be audited.
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION compute_health_score(p_project_id INT, p_as_of DATE DEFAULT CURRENT_DATE)
RETURNS INT
LANGUAGE plpgsql AS $$
DECLARE
    p               project%ROWTYPE;
    v_model_id      INT;
    v_wsum          NUMERIC;
    -- approval
    v_mand          INT;
    v_granted       INT;
    v_expired       INT;
    v_pending_names TEXT;
    v_approval      NUMERIC;
    -- delay
    q               quarterly_update%ROWTYPE;
    v_elapsed       NUMERIC := 0;
    v_gap           NUMERIC := 0;
    v_ext_count     INT;
    v_late_count    INT;
    v_delay         NUMERIC;
    -- sales
    v_sanctioned    INT;
    v_taken         INT;
    v_ratio         NUMERIC;
    v_target        NUMERIC;
    v_sales         NUMERIC;
    -- complaints
    v_unres_cnt     INT;
    v_unres_w       NUMERIC;
    v_res_w         NUMERIC;
    v_complaint     NUMERIC;
    -- builder
    v_peer_avg      NUMERIC;
    v_lit_count     INT;
    v_escrow_ok     BOOLEAN;
    v_exp_post      INT;
    v_builder       NUMERIC;
    -- finance
    f               financial_progress%ROWTYPE;
    v_outstanding   NUMERIC;
    -- result
    v_total         NUMERIC;
    v_score_id      INT;
    v_reg_valid     DATE;
    v_completed     BOOLEAN;
    v_stamp         TIMESTAMPTZ;
    -- ML evidence (tables from 04_ml.sql; empty until `python -m ml` has run)
    v_anom          RECORD;
    v_ml            RECORD;
BEGIN
    SELECT * INTO p FROM project WHERE project_id = p_project_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Project % does not exist', p_project_id;
    END IF;

    SELECT model_id INTO v_model_id FROM score_model WHERE is_active;
    IF v_model_id IS NULL THEN
        RAISE EXCEPTION 'No active score_model';
    END IF;
    SELECT SUM(weight) INTO v_wsum FROM score_weight WHERE model_id = v_model_id;
    IF COALESCE(v_wsum, 0) = 0 THEN
        RAISE EXCEPTION 'Active score_model % has no weights', v_model_id;
    END IF;

    v_stamp := CASE WHEN p_as_of = CURRENT_DATE THEN now()
                    ELSE p_as_of::TIMESTAMPTZ + INTERVAL '12 hours' END;

    -- registration validity as it stood on p_as_of (undo later extensions)
    SELECT COALESCE((SELECT e.old_valid_upto FROM reg_extension e
                      WHERE e.project_id = p_project_id AND e.granted_on > p_as_of
                      ORDER BY e.granted_on LIMIT 1), p.reg_valid_upto)
      INTO v_reg_valid;

    v_completed := (p.completion_applied_on IS NOT NULL AND p.completion_applied_on <= p_as_of)
                   OR EXISTS (SELECT 1 FROM quarterly_update
                               WHERE project_id = p_project_id AND overall_pct_done = 100
                                 AND quarter_end <= p_as_of);

    -- ---------------- approvals ----------------
    SELECT COUNT(*),
           COUNT(*) FILTER (WHERE pa.status IN ('Granted','Expired') AND pa.granted_on <= p_as_of
                            AND (pa.valid_until IS NULL OR pa.valid_until >= p_as_of)),
           COUNT(*) FILTER (WHERE pa.status IN ('Granted','Expired') AND pa.granted_on <= p_as_of
                            AND pa.valid_until < p_as_of),
           string_agg(at.name, ', ' ORDER BY at.name)
               FILTER (WHERE NOT (COALESCE(pa.status IN ('Granted','Expired'), FALSE)
                                  AND pa.granted_on <= p_as_of
                                  AND (pa.valid_until IS NULL OR pa.valid_until >= p_as_of)))
      INTO v_mand, v_granted, v_expired, v_pending_names
      FROM project_approval pa
      JOIN approval_type at ON at.type_id = pa.type_id
     WHERE pa.project_id = p_project_id AND at.is_mandatory;

    -- no NOC disclosure on the portal -> neutral 70 (unknown, not proven bad)
    v_approval := CASE WHEN v_mand = 0 THEN 70 ELSE 100.0 * v_granted / v_mand END;

    -- ---------------- delay ----------------
    SELECT * INTO q FROM quarterly_update
     WHERE project_id = p_project_id AND filed_on <= p_as_of
     ORDER BY quarter_end DESC LIMIT 1;

    SELECT COUNT(*) INTO v_ext_count FROM reg_extension
     WHERE project_id = p_project_id AND granted_on <= p_as_of;
    SELECT COUNT(*) INTO v_late_count FROM (
        SELECT (filed_on IS NULL OR filed_on > p_as_of OR filed_on > due_date) AS late
          FROM quarterly_update
         WHERE project_id = p_project_id AND due_date <= p_as_of
         ORDER BY quarter_end DESC LIMIT 4) last4
     WHERE late;

    IF q.project_id IS NULL THEN
        v_delay := 70;              -- progress unknown: neutral, flagged as low-severity below
    ELSE
        v_elapsed := LEAST(1, GREATEST(0,
                      (q.quarter_end - p.start_date)::NUMERIC
                    / NULLIF(p.promised_completion - p.start_date, 0)));
        v_gap   := v_elapsed * 100 - q.overall_pct_done;          -- +ve = behind schedule
        v_delay := 100 - GREATEST(0, v_gap) * 1.5;
    END IF;
    v_delay := v_delay - 10 * v_ext_count - 5 * v_late_count;
    IF p.promised_completion < p_as_of AND NOT v_completed THEN
        v_delay := v_delay - 25;
    END IF;
    v_delay := clamp100(v_delay);

    -- ---------------- sales ----------------
    SELECT SUM(sanctioned_units), SUM(booked_units + sold_units)
      INTO v_sanctioned, v_taken
      FROM inventory_snapshot
     WHERE project_id = p_project_id
       AND quarter_end = q.quarter_end;

    IF COALESCE(v_sanctioned, 0) = 0 THEN
        v_sales := 50; v_ratio := NULL; v_target := NULL;
    ELSE
        v_ratio  := v_taken::NUMERIC / v_sanctioned;
        v_target := GREATEST(0.30, v_elapsed * 0.9);
        v_sales  := clamp100(100 * v_ratio / v_target);
    END IF;

    -- ---------------- complaints ----------------
    -- a complaint was unresolved on p_as_of if filed by then and not closed by then
    SELECT COUNT(*) FILTER (WHERE c.status IN ('Open','Hearing') OR c.resolved_on > p_as_of),
           COALESCE(SUM(COALESCE(cc.severity_weight, 5))
                    FILTER (WHERE c.status IN ('Open','Hearing') OR c.resolved_on > p_as_of), 0),
           COALESCE(SUM(COALESCE(cc.severity_weight, 5))
                    FILTER (WHERE c.status = 'Resolved' AND COALESCE(c.resolved_on, p_as_of) <= p_as_of), 0)
      INTO v_unres_cnt, v_unres_w, v_res_w
      FROM complaint c LEFT JOIN complaint_category cc USING (category_id)
     WHERE c.project_id = p_project_id AND c.filed_on <= p_as_of;

    -- per 100 units; unknown unit count is treated as 100 units
    v_complaint := clamp100(100 - 4 * (v_unres_w + 0.3 * v_res_w) * 100.0 / COALESCE(p.total_units, 100));

    -- ---------------- builder track record ----------------
    SELECT AVG(ls.total_score) INTO v_peer_avg
      FROM project op
      JOIN LATERAL (SELECT hs.total_score FROM health_score hs
                     WHERE hs.project_id = op.project_id AND hs.computed_on <= v_stamp
                     ORDER BY hs.computed_on DESC, hs.score_id DESC LIMIT 1) ls ON TRUE
     WHERE op.promoter_id = p.promoter_id AND op.project_id <> p_project_id;

    SELECT COUNT(*) INTO v_lit_count FROM litigation
     WHERE filed_on <= p_as_of
       AND status IN ('Pending','Stayed')
       AND (project_id = p_project_id OR promoter_id = p.promoter_id);
    IF COALESCE(q.litigation_disclosed, FALSE) THEN
        v_lit_count := v_lit_count + 1;
    END IF;

    SELECT is_compliant INTO v_escrow_ok FROM escrow_account WHERE project_id = p_project_id;
    SELECT exp_years_post_rera INTO v_exp_post FROM promoter WHERE promoter_id = p.promoter_id;

    v_builder := COALESCE(v_peer_avg, 70)
               + LEAST(10, v_exp_post)
               - 10 * v_lit_count
               - CASE WHEN v_escrow_ok IS DISTINCT FROM TRUE THEN 20 ELSE 0 END;
    v_builder := clamp100(v_builder);

    -- ---------------- weighted total ----------------
    SELECT clamp100(SUM(sw.weight * CASE sw.component
                         WHEN 'approval'  THEN v_approval
                         WHEN 'delay'     THEN v_delay
                         WHEN 'sales'     THEN v_sales
                         WHEN 'complaint' THEN v_complaint
                         WHEN 'builder'   THEN v_builder END) / v_wsum)
      INTO v_total
      FROM score_weight sw WHERE sw.model_id = v_model_id;

    -- a registration withdrawn or revoked by the authority overrides the components:
    -- the project is High risk whatever its other numbers say
    IF p.status IN ('Withdrawn','Revoked') THEN
        v_total := LEAST(v_total, 40);
    END IF;

    INSERT INTO health_score (project_id, model_id, computed_on, approval_score, delay_score, sales_score,
                              complaint_score, builder_score, total_score)
    VALUES (p_project_id, v_model_id, v_stamp, clamp100(v_approval), v_delay, v_sales,
            v_complaint, v_builder, v_total)
    RETURNING score_id INTO v_score_id;

    -- ---------------- red flags (rule-based, traceable) ----------------
    IF v_mand - v_granted > 0 THEN
        INSERT INTO red_flag VALUES (v_score_id, 'PENDING_APPROVAL',
            CASE WHEN v_mand - v_granted >= 2 THEN 'High' ELSE 'Medium' END,
            format('%s of %s mandatory approvals not in force: %s',
                   v_mand - v_granted, v_mand, COALESCE(v_pending_names, 'expired approvals')));
    END IF;

    IF v_expired > 0 THEN
        INSERT INTO red_flag VALUES (v_score_id, 'EXPIRED_APPROVAL', 'High',
            format('%s approval(s) have lapsed past their validity date', v_expired));
    END IF;

    IF p.status IN ('Withdrawn','Revoked') THEN
        INSERT INTO red_flag VALUES (v_score_id, 'REGISTRATION_' || upper(p.status), 'Critical',
            format('Registration %s by the authority%s', lower(p.status),
                   COALESCE(': ' || left(p.status_reason, 200), '')));
    END IF;

    IF q.project_id IS NULL THEN
        INSERT INTO red_flag VALUES (v_score_id, 'NO_QPR_ON_PORTAL', 'Low',
            'No quarterly progress report is published on the portal for this project');
    ELSIF v_gap > 15 THEN
        INSERT INTO red_flag VALUES (v_score_id, 'CONSTRUCTION_DELAY',
            CASE WHEN v_gap > 30 THEN 'High' ELSE 'Medium' END,
            format('Construction %s%% complete vs ~%s%% expected at quarter ending %s',
                   q.overall_pct_done, ROUND(v_elapsed * 100), q.quarter_end));
    END IF;

    IF p.promised_completion < p_as_of AND NOT v_completed THEN
        INSERT INTO red_flag VALUES (v_score_id, 'PAST_PROMISED_COMPLETION', 'Critical',
            format('Promised completion %s has passed; construction not complete',
                   p.promised_completion));
    END IF;

    IF NOT v_completed AND v_reg_valid < p_as_of THEN
        INSERT INTO red_flag VALUES (v_score_id, 'REGISTRATION_EXPIRED', 'Critical',
            format('RERA registration expired on %s', v_reg_valid));
    ELSIF NOT v_completed AND v_reg_valid < p_as_of + 90 THEN
        INSERT INTO red_flag VALUES (v_score_id, 'REGISTRATION_EXPIRING', 'High',
            format('RERA registration valid only until %s', v_reg_valid));
    END IF;

    IF v_ext_count >= 2 THEN
        INSERT INTO red_flag VALUES (v_score_id, 'MULTIPLE_EXTENSIONS', 'Medium',
            format('Registration extended %s times', v_ext_count));
    END IF;

    IF v_late_count >= 2 THEN
        INSERT INTO red_flag VALUES (v_score_id, 'LATE_QPR_FILINGS', 'Medium',
            format('%s of the last 4 quarterly reports were filed late or not at all', v_late_count));
    END IF;

    IF v_ratio IS NOT NULL AND v_ratio < v_target * 0.5 THEN
        INSERT INTO red_flag VALUES (v_score_id, 'LOW_SALES', 'Medium',
            format('Only %s%% of units booked/sold (target ~%s%% at this stage)',
                   ROUND(v_ratio * 100), ROUND(v_target * 100)));
    END IF;

    IF v_unres_cnt >= 3 OR v_unres_w >= 15 THEN
        INSERT INTO red_flag VALUES (v_score_id, 'UNRESOLVED_COMPLAINTS',
            CASE WHEN v_unres_w >= 25 THEN 'High' ELSE 'Medium' END,
            format('%s unresolved complaints (severity weight %s)', v_unres_cnt, v_unres_w));
    END IF;

    IF v_escrow_ok IS DISTINCT FROM TRUE THEN
        INSERT INTO red_flag VALUES (v_score_id, 'ESCROW_NON_COMPLIANT', 'High',
            CASE WHEN v_escrow_ok IS NULL THEN 'No designated RERA escrow account on record'
                 ELSE 'Escrow account reported non-compliant with minimum deposit rule' END);
    END IF;

    IF v_lit_count > 0 THEN
        INSERT INTO red_flag VALUES (v_score_id, 'ACTIVE_LITIGATION',
            CASE WHEN v_lit_count >= 3 THEN 'High' ELSE 'Medium' END,
            format('%s pending case(s) involving the project or its promoter', v_lit_count));
    END IF;

    SELECT * INTO f FROM financial_progress
     WHERE project_id = p_project_id AND quarter_end = q.quarter_end;
    SELECT GREATEST(COALESCE(SUM(outstanding_amount), 0), COALESCE(f.amount_borrowed, 0)) INTO v_outstanding
      FROM borrowing WHERE project_id = p_project_id;

    IF f.project_id IS NOT NULL THEN
        IF v_outstanding > 0.4 * f.est_total_cost THEN
            INSERT INTO red_flag VALUES (v_score_id, 'HIGH_DEBT', 'Medium',
                format('Outstanding loans %s exceed 40%% of estimated cost %s',
                       inr_text(v_outstanding), inr_text(f.est_total_cost)));
        END IF;
        IF f.amount_collected > 0 AND f.amount_withdrawn > f.amount_collected * 1.10 THEN
            INSERT INTO red_flag VALUES (v_score_id, 'WITHDRAWN_EXCEEDS_COLLECTED', 'Medium',
                format('Withdrawn %s from the project account vs %s collected from buyers',
                       inr_text(f.amount_withdrawn), inr_text(f.amount_collected)));
        END IF;
        IF f.amount_withdrawn > f.cost_incurred * 1.05 THEN
            INSERT INTO red_flag VALUES (v_score_id, 'EXCESS_WITHDRAWAL', 'High',
                format('Withdrawn %s from the project account but only %s cost incurred',
                       inr_text(f.amount_withdrawn), inr_text(f.cost_incurred)));
        END IF;
    END IF;

    -- ---------------- ML evidence: flags only, never changes the numeric score ----------------
    SELECT a.reason, a.quarter_end, m.version INTO v_anom
      FROM ml_anomaly a JOIN ml_model m ON m.model_id = a.model_id AND m.is_active
     WHERE a.project_id = p_project_id AND a.is_anomaly AND a.quarter_end <= p_as_of;
    IF FOUND THEN
        INSERT INTO red_flag VALUES (v_score_id, 'QPR_ANOMALY', 'Medium',
            format('Unusual QPR financials (quarter ending %s): %s [anomaly model %s]',
                   v_anom.quarter_end, v_anom.reason, v_anom.version));
    END IF;

    SELECT r.probability, r.version, c.feature INTO v_ml
      FROM v_ml_risk r
      LEFT JOIN ml_prediction mp ON mp.project_id = r.project_id AND mp.model_id = r.model_id
      LEFT JOIN LATERAL (SELECT feature FROM ml_contribution x WHERE x.prediction_id = mp.prediction_id
                          ORDER BY x.delta DESC LIMIT 1) c ON TRUE
     WHERE r.project_id = p_project_id AND r.ml_band = 'High';
    IF FOUND THEN
        INSERT INTO red_flag VALUES (v_score_id, 'ML_HIGH_DISTRESS_RISK', 'Medium',
            format('Model %s puts the chance of distress at %s%% (largest factor: %s)',
                   v_ml.version, ROUND(v_ml.probability * 100), COALESCE(v_ml.feature, 'n/a')));
    END IF;

    RETURN v_score_id;
END;
$$;

-- Recompute every project (used after seeding / weight changes)
CREATE OR REPLACE FUNCTION recompute_all_scores() RETURNS INT
LANGUAGE plpgsql AS $$
DECLARE r RECORD; n INT := 0;
BEGIN
    FOR r IN SELECT project_id FROM project WHERE detail_level = 'full' ORDER BY project_id LOOP
        PERFORM compute_health_score(r.project_id);
        n := n + 1;
    END LOOP;
    RETURN n;
END;
$$;

-- ---------------------------------------------------------------------
-- TRIGGERS
-- ---------------------------------------------------------------------

-- 1. Registration extension: fill old date, push new validity to project
CREATE OR REPLACE FUNCTION trg_reg_extension_before() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.old_valid_upto IS NULL THEN
        SELECT reg_valid_upto INTO NEW.old_valid_upto FROM project WHERE project_id = NEW.project_id;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION trg_reg_extension_after() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    UPDATE project SET reg_valid_upto = GREATEST(reg_valid_upto, NEW.new_valid_upto)
     WHERE project_id = NEW.project_id;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE TRIGGER reg_extension_fill  BEFORE INSERT ON reg_extension
    FOR EACH ROW EXECUTE FUNCTION trg_reg_extension_before();
CREATE OR REPLACE TRIGGER reg_extension_apply AFTER INSERT ON reg_extension
    FOR EACH ROW EXECUTE FUNCTION trg_reg_extension_after();

-- 2. Complaint lifecycle: stamp / clear resolved_on automatically
CREATE OR REPLACE FUNCTION trg_complaint_status() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        RETURN NEW;
    END IF;
    IF NEW.status IN ('Resolved','Dismissed','Withdrawn') AND NEW.resolved_on IS NULL THEN
        NEW.resolved_on := CURRENT_DATE;
    ELSIF NEW.status IN ('Open','Hearing') THEN
        NEW.resolved_on := NULL;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE TRIGGER complaint_status_stamp BEFORE INSERT OR UPDATE OF status ON complaint
    FOR EACH ROW EXECUTE FUNCTION trg_complaint_status();

-- 3. Auto re-score when new evidence arrives.
--    Bulk loads can switch it off with:  SET rera.auto_score = 'off';
CREATE OR REPLACE FUNCTION trg_auto_rescore() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    -- only scored projects (full portal details); complaints may be linked to a builder only
    IF COALESCE(current_setting('rera.auto_score', true), 'on') <> 'off'
       AND EXISTS (SELECT 1 FROM project WHERE project_id = NEW.project_id AND detail_level = 'full') THEN
        PERFORM compute_health_score(NEW.project_id);
    END IF;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE TRIGGER rescore_on_qpr AFTER INSERT ON quarterly_update
    FOR EACH ROW EXECUTE FUNCTION trg_auto_rescore();
CREATE OR REPLACE TRIGGER rescore_on_complaint AFTER INSERT OR UPDATE OF status, category_id ON complaint
    FOR EACH ROW EXECUTE FUNCTION trg_auto_rescore();
CREATE OR REPLACE TRIGGER rescore_on_approval AFTER INSERT OR UPDATE ON project_approval
    FOR EACH ROW EXECUTE FUNCTION trg_auto_rescore();

-- 4. Notify watchers when a project's score moves >= 5 points or changes band
CREATE OR REPLACE FUNCTION trg_notify_watchers() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE prev RECORD;
BEGIN
    SELECT total_score, risk_band INTO prev
      FROM health_score
     WHERE project_id = NEW.project_id AND score_id <> NEW.score_id
     ORDER BY computed_on DESC, score_id DESC LIMIT 1;

    IF FOUND AND (ABS(NEW.total_score - prev.total_score) >= 5
                  OR NEW.risk_band <> prev.risk_band) THEN
        INSERT INTO notification (user_id, project_id, message)
        SELECT w.user_id, NEW.project_id,
               format('%s: health score changed %s -> %s (%s risk)',
                      p.name, prev.total_score, NEW.total_score, NEW.risk_band)
          FROM watchlist w JOIN project p ON p.project_id = w.project_id
         WHERE w.project_id = NEW.project_id;
    END IF;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE TRIGGER health_score_notify AFTER INSERT ON health_score
    FOR EACH ROW EXECUTE FUNCTION trg_notify_watchers();

-- 5. Staging review: stamp the review time
CREATE OR REPLACE FUNCTION trg_staging_review() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.review_status <> OLD.review_status THEN
        NEW.reviewed_on := now();
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE TRIGGER staging_review_stamp BEFORE UPDATE ON extraction_staging
    FOR EACH ROW EXECUTE FUNCTION trg_staging_review();

-- ---------------------------------------------------------------------
-- VIEWS
-- ---------------------------------------------------------------------

-- Project dashboard row
CREATE OR REPLACE VIEW v_project_overview AS
SELECT p.project_id, p.rera_reg_no, p.name, p.project_type, p.status, p.detail_level,
       p.start_date, p.promised_completion, p.reg_valid_upto, p.total_units,
       l.state, l.district, l.taluk, l.locality, p.pincode,
       pr.promoter_id, pr.name AS promoter_name,
       ls.score_id, ls.total_score, ls.risk_band, ls.computed_on,
       (SELECT COUNT(*) FROM red_flag rf WHERE rf.score_id = ls.score_id)            AS flag_count,
       (SELECT COUNT(*) FROM complaint c
         WHERE c.project_id = p.project_id AND c.status IN ('Open','Hearing'))       AS open_complaints,
       (SELECT q.overall_pct_done FROM quarterly_update q
         WHERE q.project_id = p.project_id ORDER BY q.quarter_end DESC LIMIT 1)       AS pct_done,
       p.approved_on
FROM project p
JOIN location l  ON l.location_id  = p.location_id
JOIN promoter pr ON pr.promoter_id = p.promoter_id
LEFT JOIN v_latest_score ls ON ls.project_id = p.project_id;

-- Score history with change from previous computation (window function LAG)
CREATE OR REPLACE VIEW v_score_history AS
SELECT hs.project_id, hs.score_id, hs.computed_on, hs.total_score, hs.risk_band,
       hs.approval_score, hs.delay_score, hs.sales_score, hs.complaint_score, hs.builder_score,
       hs.total_score - LAG(hs.total_score) OVER w              AS change_from_prev,
       ROW_NUMBER() OVER w                                      AS computation_no,
       ROUND(AVG(hs.total_score) OVER (PARTITION BY hs.project_id ORDER BY hs.computed_on
                                       ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 2) AS moving_avg_3
FROM health_score hs
WINDOW w AS (PARTITION BY hs.project_id ORDER BY hs.computed_on, hs.score_id);

-- Builder track record across all projects, ranked (window functions RANK / NTILE)
CREATE OR REPLACE VIEW v_builder_track_record AS
WITH per_project AS (
    SELECT p.promoter_id, p.project_id, p.status, p.promised_completion, ls.total_score,
           (SELECT COUNT(*) FROM complaint c WHERE c.project_id = p.project_id)       AS complaints,
           (SELECT COUNT(*) FROM reg_extension e WHERE e.project_id = p.project_id)   AS extensions
    FROM project p LEFT JOIN v_latest_score ls ON ls.project_id = p.project_id
),
agg AS (
    SELECT pr.promoter_id, pr.name, pr.entity_type, pr.exp_years_total, pr.exp_years_post_rera,
           COUNT(pp.project_id)                                              AS total_projects,
           COUNT(*) FILTER (WHERE pp.status = 'Completed')                   AS completed_projects,
           COUNT(*) FILTER (WHERE pp.status IN ('Lapsed','Revoked','Stalled','Withdrawn')) AS troubled_projects,
           COUNT(*) FILTER (WHERE pp.status <> 'Completed'
                            AND pp.promised_completion < CURRENT_DATE)       AS overdue_projects,
           ROUND(AVG(pp.total_score), 2)                                     AS avg_health_score,
           MIN(pp.total_score)                                               AS worst_score,
           COALESCE(SUM(pp.complaints), 0)                                   AS total_complaints,
           COALESCE(SUM(pp.extensions), 0)                                   AS total_extensions,
           (SELECT COUNT(*) FROM litigation li
             WHERE li.promoter_id = pr.promoter_id AND li.status IN ('Pending','Stayed')) AS pending_cases
    FROM promoter pr LEFT JOIN per_project pp ON pp.promoter_id = pr.promoter_id
    GROUP BY pr.promoter_id
)
SELECT agg.*,
       RANK()  OVER (ORDER BY avg_health_score DESC NULLS LAST) AS score_rank,
       NTILE(4) OVER (ORDER BY avg_health_score DESC NULLS LAST) AS quartile
FROM agg;

-- Sales velocity per quarter (LAG over inventory totals)
CREATE OR REPLACE VIEW v_sales_velocity AS
WITH q AS (
    SELECT project_id, quarter_end,
           SUM(sanctioned_units)            AS sanctioned,
           SUM(booked_units + sold_units)   AS taken
    FROM inventory_snapshot GROUP BY project_id, quarter_end
)
SELECT q.*,
       ROUND(100.0 * taken / NULLIF(sanctioned, 0), 2)                         AS pct_taken,
       taken - LAG(taken, 1, 0) OVER (PARTITION BY project_id ORDER BY quarter_end) AS units_this_quarter
FROM q;

-- Project rank within its state (window function)
-- Project rank within its district, among scored projects (window functions)
CREATE OR REPLACE VIEW v_district_ranking AS
SELECT o.project_id, o.name, o.district, o.total_score,
       DENSE_RANK() OVER (PARTITION BY o.district ORDER BY o.total_score DESC)        AS rank_in_district,
       COUNT(*)     OVER (PARTITION BY o.district)                                    AS scored_in_district,
       ROUND(PERCENT_RANK() OVER (ORDER BY o.total_score)::NUMERIC * 100, 1)         AS percentile_overall
FROM v_project_overview o
WHERE o.total_score IS NOT NULL;

-- AI review queue
CREATE OR REPLACE VIEW v_review_queue AS
SELECT s.*, r.task, r.model_name, r.model_version, r.started_at,
       r.doc_id, d.filename, d.doc_type,
       CASE WHEN s.target_entity = 'complaint' THEN COALESCE(s.target_id, r.complaint_id) END AS complaint_id,
       COALESCE(r.project_id, d.project_id, c.project_id) AS project_id
FROM extraction_staging s
JOIN ai_processing_run r ON r.run_id = s.run_id
LEFT JOIN source_document d ON d.doc_id = r.doc_id
LEFT JOIN complaint c ON s.target_entity = 'complaint' AND c.complaint_id = COALESCE(s.target_id, r.complaint_id);
