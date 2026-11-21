"""Fixed read-only SQL queries shown in the 'SQL Explorer' page to demonstrate DBMS features."""

QUERIES = {
    "join_overview": {
        "title": "Projects with promoter, location and latest score",
        "feature": "Multi-table JOIN + view",
        "sql": """SELECT p.name, pr.name AS promoter, l.locality || ', ' || l.state AS location,
       ls.total_score, ls.risk_band
FROM rera.project p
JOIN rera.promoter pr ON pr.promoter_id = p.promoter_id
JOIN rera.location l  ON l.location_id  = p.location_id
JOIN rera.v_latest_score ls ON ls.project_id = p.project_id
ORDER BY ls.total_score DESC;""",
    },
    "group_having": {
        "title": "Complaint categories with more than 3 unresolved cases",
        "feature": "GROUP BY + HAVING + aggregate FILTER",
        "sql": """SELECT cc.name AS category, cc.severity_weight,
       COUNT(*) AS total,
       COUNT(*) FILTER (WHERE c.status IN ('Open','Hearing')) AS unresolved,
       ROUND(AVG(c.resolved_on - c.filed_on)) AS avg_days_to_resolve
FROM rera.complaint c
JOIN rera.complaint_category cc USING (category_id)
GROUP BY cc.category_id
HAVING COUNT(*) FILTER (WHERE c.status IN ('Open','Hearing')) > 3
ORDER BY unresolved DESC;""",
    },
    "window_lag": {
        "title": "Quarter-on-quarter construction progress",
        "feature": "Window function LAG / PARTITION BY",
        "sql": """SELECT p.name, q.quarter_end, q.overall_pct_done,
       q.overall_pct_done - LAG(q.overall_pct_done) OVER w AS progress_this_quarter,
       q.is_late
FROM rera.quarterly_update q JOIN rera.project p USING (project_id)
WHERE q.quarter_end >= DATE '2025-09-30'
WINDOW w AS (PARTITION BY q.project_id ORDER BY q.quarter_end)
ORDER BY p.name, q.quarter_end;""",
    },
    "window_rank": {
        "title": "Rank projects within each state",
        "feature": "DENSE_RANK / PERCENT_RANK",
        "sql": "SELECT * FROM rera.v_state_ranking ORDER BY state, rank_in_state;",
    },
    "builder_cte": {
        "title": "Builder track record (CTE + ranking)",
        "feature": "WITH (CTE), RANK, NTILE",
        "sql": """SELECT name, total_projects, completed_projects, overdue_projects,
       avg_health_score, total_complaints, pending_cases, score_rank, quartile
FROM rera.v_builder_track_record ORDER BY score_rank;""",
    },
    "correlated": {
        "title": "Projects whose score is below their promoter's average",
        "feature": "Correlated subquery",
        "sql": """SELECT o.name, o.promoter_name, o.total_score
FROM rera.v_project_overview o
WHERE o.total_score < (SELECT AVG(o2.total_score) FROM rera.v_project_overview o2
                       WHERE o2.promoter_id = o.promoter_id)
ORDER BY o.total_score;""",
    },
    "not_exists": {
        "title": "Mandatory approvals missing per project",
        "feature": "CROSS JOIN + NOT EXISTS (relational division style)",
        "sql": """SELECT p.name AS project, at.name AS missing_approval
FROM rera.project p CROSS JOIN rera.approval_type at
WHERE at.is_mandatory
  AND NOT EXISTS (SELECT 1 FROM rera.project_approval pa
                  WHERE pa.project_id = p.project_id AND pa.type_id = at.type_id
                    AND pa.status = 'Granted'
                    AND (pa.valid_until IS NULL OR pa.valid_until >= CURRENT_DATE))
ORDER BY p.name;""",
    },
    "score_breakdown": {
        "title": "How each total score is built from weighted components",
        "feature": "Join with weight table (explainable scoring)",
        "sql": """SELECT p.name, sw.component, sw.weight,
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
WHERE p.project_id IN (1, 6)
ORDER BY p.name, sw.component;""",
    },
    "escrow_check": {
        "title": "Escrow withdrawals vs cost incurred (latest quarter)",
        "feature": "LATERAL join + computed columns",
        "sql": """SELECT p.name, f.quarter_end, f.cost_incurred, f.amount_withdrawn,
       ROUND(100 * f.amount_withdrawn / NULLIF(f.cost_incurred, 0), 1) AS withdrawn_pct_of_cost,
       e.is_compliant
FROM rera.project p
JOIN rera.escrow_account e USING (project_id)
JOIN LATERAL (SELECT * FROM rera.financial_progress fp WHERE fp.project_id = p.project_id
              ORDER BY quarter_end DESC LIMIT 1) f ON TRUE
ORDER BY withdrawn_pct_of_cost DESC;""",
    },
    "union_timeline": {
        "title": "Unified event timeline for a project",
        "feature": "UNION ALL across entities",
        "sql": """SELECT granted_on AS event_date, 'Registration extended to ' || new_valid_upto AS event
FROM rera.reg_extension WHERE project_id = 6
UNION ALL
SELECT filed_on, 'Complaint ' || complaint_no || ' (' || status || ')' FROM rera.complaint WHERE project_id = 6
UNION ALL
SELECT filed_on, 'Case ' || case_no || ' in ' || court FROM rera.litigation WHERE project_id = 6
ORDER BY event_date DESC;""",
    },
    "ai_audit": {
        "title": "AI processing audit trail",
        "feature": "Audit tables + JSONB",
        "sql": """SELECT r.run_id, r.task, r.model_name, r.status, r.started_at,
       COUNT(s.staging_id) AS fields,
       COUNT(*) FILTER (WHERE s.review_status = 'approved') AS approved,
       COUNT(*) FILTER (WHERE s.promoted_on IS NOT NULL) AS promoted,
       jsonb_typeof(r.raw_output) AS output_type
FROM rera.ai_processing_run r LEFT JOIN rera.extraction_staging s USING (run_id)
GROUP BY r.run_id ORDER BY r.run_id DESC;""",
    },
}
