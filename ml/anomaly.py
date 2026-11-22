"""Finder 2: unusual quarterly-report financials (unsupervised, Isolation Forest).

No labels needed: it learns what typical QPR numbers look like across all projects that file them
and marks the ~5% furthest from typical. These are early warnings -- things that show up before a
project is late or withdrawn. Each anomaly gets a plain-language reason: the metric furthest from
the median, measured in interquartile ranges (robust to the heavy skew of rupee amounts).

Metrics (latest QPR per project):
    withdrawn_vs_collected   amount withdrawn from the project account / advance collected from buyers
    withdrawn_vs_spent       amount withdrawn / construction cost actually incurred
    spend_vs_progress        (% of estimated cost spent) - (% construction complete)
    schedule_gap             (% of promised time elapsed) - (% construction complete)
    booked_share             units booked / units sanctioned
    progress_per_quarter     % complete gained per quarter across the filed QPRs (stalling)
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from ml.common import df, execute_values, register_model, save_artifact

CONTAMINATION = 0.05
METRICS = ["withdrawn_vs_collected", "withdrawn_vs_spent", "spend_vs_progress", "schedule_gap",
           "booked_share", "progress_per_quarter"]
WORDS = {
    "withdrawn_vs_collected": "withdrawn {v:.2f}x what buyers paid in (typical {m:.2f}x)",
    "withdrawn_vs_spent": "withdrawn {v:.2f}x the construction cost incurred (typical {m:.2f}x)",
    "spend_vs_progress": "spending is {v:+.0f} points vs construction progress (typical {m:+.0f})",
    "schedule_gap": "construction is {v:.0f} points behind the time elapsed (typical {m:.0f})",
    "booked_share": "{v:.0%} of units booked (typical {m:.0%})",
    "progress_per_quarter": "progress of {v:.1f} points per quarter (typical {m:.1f})",
}


def build(conn) -> pd.DataFrame:
    return df(conn, """
        WITH q AS (
            SELECT project_id, quarter_end, overall_pct_done,
                   ROW_NUMBER() OVER (PARTITION BY project_id ORDER BY quarter_end DESC) AS rn,
                   COUNT(*)     OVER (PARTITION BY project_id) AS n_q,
                   FIRST_VALUE(overall_pct_done) OVER (PARTITION BY project_id ORDER BY quarter_end) AS first_pct
            FROM quarterly_update)
        SELECT q.project_id, q.quarter_end,
               f.amount_withdrawn / NULLIF(f.amount_collected, 0)               AS withdrawn_vs_collected,
               f.amount_withdrawn / NULLIF(f.cost_incurred, 0)                  AS withdrawn_vs_spent,
               100 * f.cost_incurred / f.est_total_cost - q.overall_pct_done    AS spend_vs_progress,
               100 * LEAST(1, GREATEST(0, (q.quarter_end - p.start_date)::numeric
                     / NULLIF(p.promised_completion - p.start_date, 0))) - q.overall_pct_done AS schedule_gap,
               (SELECT SUM(booked_units)::numeric / NULLIF(SUM(sanctioned_units), 0)
                  FROM inventory_snapshot i WHERE i.project_id = q.project_id AND i.quarter_end = q.quarter_end)
                                                                                AS booked_share,
               CASE WHEN q.n_q > 1 THEN (q.overall_pct_done - q.first_pct) / (q.n_q - 1) END AS progress_per_quarter
        FROM q JOIN project p USING (project_id)
        LEFT JOIN financial_progress f USING (project_id, quarter_end)
        WHERE q.rn = 1 AND f.project_id IS NOT NULL""")


def run(conn) -> dict:
    d = build(conn)
    x = d[METRICS].astype(float)
    x["withdrawn_vs_collected"] = np.log1p(x["withdrawn_vs_collected"].clip(lower=0))   # tame rupee skew
    x["withdrawn_vs_spent"] = np.log1p(x["withdrawn_vs_spent"].clip(lower=0))
    med = x.median()
    iqr = (x.quantile(0.75) - x.quantile(0.25)).replace(0, 1)
    z = ((x - med) / iqr).fillna(0)            # missing metric = typical, never "anomalous"
    model = IsolationForest(n_estimators=300, contamination=CONTAMINATION, random_state=42).fit(z)
    score = -model.score_samples(z)            # higher = more unusual
    flag = model.predict(z) == -1

    raw_med = d[METRICS].astype(float).median()
    rows = []
    for i, r in enumerate(d.itertuples(index=False)):
        f = z.iloc[i].abs().idxmax()
        v = getattr(r, f)
        reason = WORDS[f].format(v=float(v), m=float(raw_med[f])) if v is not None else f
        rows.append((int(r.project_id), r.quarter_end, round(float(score[i]), 4), bool(flag[i]), reason))

    metrics = {"n_projects": len(d), "n_anomalies": int(flag.sum()), "contamination": CONTAMINATION,
               "medians": {k: round(float(v), 3) for k, v in raw_med.items() if v == v}}
    model_id = register_model(conn, "qpr_anomaly", "IsolationForest (robust-scaled QPR ratios)", len(d), metrics,
                              {"metrics": METRICS, "n_estimators": 300})
    save_artifact("qpr_anomaly", model, metrics)
    execute_values(conn, """INSERT INTO ml_anomaly (project_id, quarter_end, anomaly_score, is_anomaly, reason, model_id)
                            SELECT v.project_id, v.quarter_end::date, v.score::numeric, v.flag, v.reason, %s
                            FROM (VALUES %%s) AS v(project_id, quarter_end, score, flag, reason)""" % model_id, rows)
    return metrics
