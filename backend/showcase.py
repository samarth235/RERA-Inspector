"""Fixed read-only SQL queries shown in the 'SQL Explorer' page to demonstrate DBMS features.

All run on the real Karnataka data. Example projects are picked by query (not hard-coded ids),
so the queries keep working after a rebuild.
"""

# the scored project with the most complaints: a good worked example
EXAMPLE = """(SELECT p.project_id FROM rera.project p
   WHERE p.detail_level = 'full'
   ORDER BY (SELECT COUNT(*) FROM rera.complaint c WHERE c.project_id = p.project_id) DESC, p.project_id
   LIMIT 1)"""

QUERIES = {
    "join_overview": {
        "title": "Riskiest scored projects with builder, location and latest score",
        "feature": "Multi-table JOIN + view",
        "sql": """SELECT p.name, pr.name AS builder, l.taluk || ', ' || l.district AS location,
       ls.total_score, ls.risk_band
FROM rera.project p
JOIN rera.promoter pr ON pr.promoter_id = p.promoter_id
JOIN rera.location l  ON l.location_id  = p.location_id
JOIN rera.v_latest_score ls ON ls.project_id = p.project_id
ORDER BY ls.total_score
LIMIT 25;""",
    },
    "group_having": {
        "title": "Complaint categories: volume, open cases, time to resolve",
        "feature": "GROUP BY + HAVING + aggregate FILTER",
        "sql": """SELECT cc.name AS category, cc.severity_weight,
       COUNT(*) AS total,
       COUNT(*) FILTER (WHERE c.status IN ('Open','Hearing')) AS unresolved,
       ROUND(AVG(c.resolved_on - c.filed_on)) AS avg_days_to_resolve
FROM rera.complaint c
JOIN rera.complaint_category cc USING (category_id)
GROUP BY cc.category_id
HAVING COUNT(*) > 50
ORDER BY total DESC;""",
    },
    "window_lag": {
        "title": "Quarter-on-quarter construction progress (stalled projects first)",
        "feature": "Window function LAG / PARTITION BY",
        "sql": """WITH q AS (
  SELECT p.name, q.quarter_end, q.overall_pct_done,
         q.overall_pct_done - LAG(q.overall_pct_done) OVER w AS progress_this_quarter,
         q.is_late
  FROM rera.quarterly_update q JOIN rera.project p USING (project_id)
  WINDOW w AS (PARTITION BY q.project_id ORDER BY q.quarter_end))
SELECT * FROM q WHERE progress_this_quarter IS NOT NULL
ORDER BY progress_this_quarter, name
LIMIT 40;""",
    },
    "window_rank": {
        "title": "Rank scored projects within each district",
        "feature": "DENSE_RANK / PERCENT_RANK / COUNT OVER",
        "sql": """SELECT district, rank_in_district, scored_in_district, name, total_score, percentile_overall
FROM rera.v_district_ranking
WHERE rank_in_district <= 3
ORDER BY scored_in_district DESC, district, rank_in_district;""",
    },
    "builder_cte": {
        "title": "Builders with the most complaints (CTE + ranking)",
        "feature": "WITH (CTE), RANK, NTILE",
        "sql": """SELECT name, total_projects, completed_projects, troubled_projects, overdue_projects,
       avg_health_score, total_complaints, total_extensions, score_rank, quartile
FROM rera.v_builder_track_record
ORDER BY total_complaints DESC
LIMIT 25;""",
    },
    "correlated": {
        "title": "Projects scoring below their own builder's average",
        "feature": "Correlated subquery",
        "sql": """SELECT o.name, o.promoter_name, o.total_score,
       (SELECT ROUND(AVG(o2.total_score), 1) FROM rera.v_project_overview o2
         WHERE o2.promoter_id = o.promoter_id) AS builder_avg
FROM rera.v_project_overview o
WHERE o.total_score < (SELECT AVG(o2.total_score) - 10 FROM rera.v_project_overview o2
                       WHERE o2.promoter_id = o.promoter_id)
ORDER BY o.total_score;""",
    },
    "not_exists": {
        "title": "Applicable NOCs not yet granted, per project",
        "feature": "NOT EXISTS (anti-join)",
        "sql": """SELECT p.name AS project, at.name AS approval, pa.status, pa.applied_on
FROM rera.project_approval pa
JOIN rera.project p USING (project_id)
JOIN rera.approval_type at USING (type_id)
WHERE NOT EXISTS (SELECT 1 FROM rera.project_approval g
                  WHERE g.project_id = pa.project_id AND g.type_id = pa.type_id AND g.status = 'Granted')
ORDER BY p.name, at.name;""",
    },
    "recursive_extensions": {
        "title": "Registration extension chains (original date -> each extension)",
        "feature": "WITH RECURSIVE",
        "sql": """WITH RECURSIVE chain AS (
  SELECT e.project_id, e.old_valid_upto AS from_date, e.new_valid_upto AS to_date, e.reason, 1 AS step
  FROM rera.reg_extension e
  WHERE NOT EXISTS (SELECT 1 FROM rera.reg_extension x
                    WHERE x.project_id = e.project_id AND x.new_valid_upto = e.old_valid_upto)
  UNION ALL
  SELECT e.project_id, e.old_valid_upto, e.new_valid_upto, e.reason, c.step + 1
  FROM rera.reg_extension e JOIN chain c ON c.project_id = e.project_id AND e.old_valid_upto = c.to_date
)
SELECT p.name, c.step, c.reason, c.from_date, c.to_date, c.to_date - c.from_date AS days_added
FROM chain c JOIN rera.project p USING (project_id)
WHERE c.project_id IN (SELECT project_id FROM chain GROUP BY 1 HAVING MAX(step) >= 3)
ORDER BY p.name, c.step;""",
    },
    "score_breakdown": {
        "title": "How one total score is built from weighted components",
        "feature": "Join with weight table (explainable scoring)",
        "sql": f"""SELECT p.name, sw.component, sw.weight,
       CASE sw.component WHEN 'approval' THEN ls.approval_score WHEN 'delay' THEN ls.delay_score
            WHEN 'sales' THEN ls.sales_score WHEN 'complaint' THEN ls.complaint_score
            ELSE ls.builder_score END AS component_score,
       ROUND(sw.weight * CASE sw.component WHEN 'approval' THEN ls.approval_score WHEN 'delay' THEN ls.delay_score
            WHEN 'sales' THEN ls.sales_score WHEN 'complaint' THEN ls.complaint_score
            ELSE ls.builder_score END, 2) AS contribution,
       ls.total_score
FROM rera.v_latest_score ls
JOIN rera.project p USING (project_id)
JOIN rera.score_weight sw ON sw.model_id = ls.model_id
WHERE p.project_id = {EXAMPLE}
ORDER BY sw.component;""",
    },
    "escrow_check": {
        "title": "Project-account withdrawals vs cost incurred and buyer collections",
        "feature": "LATERAL join + computed columns",
        "sql": """SELECT p.name, f.quarter_end, f.cost_incurred, f.amount_collected, f.amount_withdrawn,
       ROUND(100 * f.amount_withdrawn / NULLIF(f.cost_incurred, 0), 1)    AS withdrawn_pct_of_cost,
       ROUND(100 * f.amount_withdrawn / NULLIF(f.amount_collected, 0), 1) AS withdrawn_pct_of_collected
FROM rera.project p
JOIN LATERAL (SELECT * FROM rera.financial_progress fp WHERE fp.project_id = p.project_id
              ORDER BY quarter_end DESC LIMIT 1) f ON TRUE
ORDER BY withdrawn_pct_of_cost DESC NULLS LAST
LIMIT 25;""",
    },
    "union_timeline": {
        "title": "Unified event timeline for one project",
        "feature": "UNION ALL across entities",
        "sql": f"""SELECT approved_on AS event_date, 'Registered (promised completion ' || promised_completion || ')' AS event
FROM rera.project WHERE project_id = {EXAMPLE}
UNION ALL
SELECT granted_on, reason || ' extension to ' || new_valid_upto FROM rera.reg_extension WHERE project_id = {EXAMPLE}
UNION ALL
SELECT filed_on, 'QPR for ' || quarter_end || ': ' || overall_pct_done || '% done'
FROM rera.quarterly_update WHERE project_id = {EXAMPLE}
UNION ALL
SELECT filed_on, 'Complaint ' || complaint_no || ' (' || status || ')' FROM rera.complaint WHERE project_id = {EXAMPLE}
ORDER BY event_date DESC;""",
    },
    "ml_calibration": {
        "title": "Is the ML model honest? Predicted band vs observed outcome",
        "feature": "GROUP BY over model output + conditional aggregates",
        "sql": """SELECT ml_band,
       COUNT(*)                                           AS projects,
       COUNT(*) FILTER (WHERE outcome_known)              AS outcome_known,
       ROUND(AVG(probability), 3)                         AS avg_predicted,
       ROUND(AVG(actual_label::int) FILTER (WHERE outcome_known), 3) AS observed_distress_rate
FROM rera.v_ml_risk
GROUP BY ml_band
ORDER BY avg_predicted;""",
    },
    "rule_vs_ml": {
        "title": "Where the SQL rules and the ML model disagree",
        "feature": "View joining rule score and model output",
        "sql": """SELECT name, total_score, rule_band, ROUND(probability, 2) AS ml_probability, ml_band
FROM rera.v_rule_vs_ml
WHERE disagrees
ORDER BY rule_band, probability DESC;""",
    },
    "provenance": {
        "title": "Data provenance: scraped vs derived vs user rows",
        "feature": "UNION ALL + DOMAIN type",
        "sql": """SELECT 'project' AS tbl, data_origin, COUNT(*) FROM rera.project GROUP BY 2
UNION ALL SELECT 'reg_extension', data_origin, COUNT(*) FROM rera.reg_extension GROUP BY 2
UNION ALL SELECT 'project_approval', data_origin, COUNT(*) FROM rera.project_approval GROUP BY 2
UNION ALL SELECT 'borrowing', data_origin, COUNT(*) FROM rera.borrowing GROUP BY 2
UNION ALL SELECT 'complaint', data_origin, COUNT(*) FROM rera.complaint GROUP BY 2
ORDER BY 1, 2;""",
    },
    "ai_audit": {
        "title": "AI processing audit trail",
        "feature": "Audit tables + JSONB",
        "sql": """SELECT r.run_id, r.task, r.model_name, r.status, r.started_at,
       COUNT(s.staging_id) AS fields,
       COUNT(*) FILTER (WHERE s.review_status IN ('approved','auto_approved')) AS approved,
       COUNT(*) FILTER (WHERE s.promoted_on IS NOT NULL) AS promoted,
       jsonb_typeof(r.raw_output) AS output_type
FROM rera.ai_processing_run r LEFT JOIN rera.extraction_staging s USING (run_id)
GROUP BY r.run_id ORDER BY r.run_id DESC
LIMIT 50;""",
    },
}
