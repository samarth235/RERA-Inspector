"""Evaluator: probability that a project ends up in distress, from what was known at registration.

Label (observed outcome, from real portal data)
    distress = registration withdrawn/revoked
            OR no completion application within 12 months after the ORIGINAL promised date
            OR at least one complaint against the project
    Projects whose outcome cannot be seen yet (promised date + 12 months still in the future,
    no complaint, not withdrawn) are excluded from training -- they are predicted, not learned from.

Features: only facts known on the project's approval date A (no leakage):
    project type, district, builder entity type, promised duration, registered-after-promise,
    the builder's projects approved before A, how many of those had a visible bad outcome by A,
    complaints against the builder filed before A, market activity in the district in the year before A.
    Extensions, QPR progress, later complaints etc. are deliberately NOT features (they are the outcome).

Model: HistGradientBoostingClassifier (scikit-learn), evaluated two ways:
    * temporal: train on projects approved before 2021, test on 2021+ (how it would have done)
    * 5-fold stratified cross-validation on all labelled projects
    against a logistic-regression baseline.
Explanations: per prediction, each feature is reset to a typical value and the change in
probability is recorded (occlusion). Top 5 go to ml_contribution.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
from sklearn.calibration import calibration_curve
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from ml.common import df, execute_values, register_model, save_artifact

TODAY = date.today()
YEAR = timedelta(days=365)
CATS = ["project_type", "district", "entity_type"]
NUMS = ["promised_months", "registered_after_promise", "prior_projects", "prior_known_outcomes",
        "prior_bad_rate", "prior_complaints", "district_activity_12m"]
FEATURES = CATS + NUMS
LABELS = {  # how each feature is described to users / in red flags
    "project_type": "project type", "district": "district", "entity_type": "builder entity type",
    "promised_months": "promised construction time", "registered_after_promise": "registered after its own deadline",
    "prior_projects": "builder's earlier projects", "prior_known_outcomes": "builder's earlier projects with a known outcome",
    "prior_bad_rate": "builder's past distress rate", "prior_complaints": "complaints against builder before registration",
    "district_activity_12m": "district launches in prior year",
}


# ---------------------------------------------------------------- data
def build_frame(conn) -> pd.DataFrame:
    p = df(conn, """
        SELECT p.project_id, p.promoter_id, p.project_type, l.district, pr.entity_type, p.status,
               p.approved_on, p.promised_completion, p.completion_applied_on,
               EXISTS (SELECT 1 FROM complaint c WHERE c.project_id = p.project_id) AS has_complaint
        FROM project p JOIN location l USING (location_id) JOIN promoter pr USING (promoter_id)""")
    comp = df(conn, """SELECT COALESCE(c.promoter_id, p.promoter_id) AS promoter_id, c.filed_on
                       FROM complaint c LEFT JOIN project p USING (project_id)
                       WHERE COALESCE(c.promoter_id, p.promoter_id) IS NOT NULL""")
    for c in ("approved_on", "promised_completion", "completion_applied_on"):
        p[c] = pd.to_datetime(p[c])
    comp["filed_on"] = pd.to_datetime(comp["filed_on"])
    today = pd.Timestamp(TODAY)

    # ---- outcome label
    wd = p.status.isin(["Withdrawn", "Revoked"])
    deadline = p.promised_completion + pd.Timedelta(days=365)
    slipped = p.completion_applied_on.isna() & (deadline < today) | (p.completion_applied_on > deadline)
    on_time = p.completion_applied_on.notna() & (p.completion_applied_on <= deadline)
    p["label"] = (wd | slipped | p.has_complaint).astype(int)
    p["outcome_known"] = wd | p.has_complaint | slipped | on_time
    # when that outcome became visible (for builder-history features of LATER projects)
    p["bad_visible_on"] = np.where(slipped, np.where(p.completion_applied_on.notna(),
                                   p.completion_applied_on, deadline), pd.NaT)
    p["bad_visible_on"] = pd.to_datetime(p["bad_visible_on"])
    p["good_visible_on"] = np.where(on_time, p.completion_applied_on, pd.NaT)
    p["good_visible_on"] = pd.to_datetime(p["good_visible_on"])

    # ---- registration-time features
    p["promised_months"] = (p.promised_completion - p.approved_on).dt.days / 30.44
    p["registered_after_promise"] = (p.promised_months <= 0).astype(int)
    p["entity_type"] = p.entity_type.fillna("Unknown")
    prior_n, prior_known, prior_bad, prior_c, activity = [], [], [], [], []
    by_prom = {k: g for k, g in p.groupby("promoter_id")}
    comp_by_prom = {k: g.filed_on.values for k, g in comp.groupby("promoter_id")}
    by_dist = {k: np.sort(g.approved_on.values) for k, g in p.groupby("district")}
    for r in p.itertuples():
        g = by_prom[r.promoter_id]
        prior = g[(g.approved_on < r.approved_on) & (g.project_id != r.project_id)]
        bad = (prior.bad_visible_on < r.approved_on).sum()          # bad outcome visible by A
        good = (prior.good_visible_on < r.approved_on).sum()
        prior_n.append(len(prior))
        prior_known.append(bad + good)
        prior_bad.append(bad / (bad + good) if bad + good else np.nan)
        cf = comp_by_prom.get(r.promoter_id)
        prior_c.append(int((cf < np.datetime64(r.approved_on)).sum()) if cf is not None else 0)
        d = by_dist[r.district]
        a = np.datetime64(r.approved_on)
        activity.append(int(np.searchsorted(d, a) - np.searchsorted(d, a - np.timedelta64(365, "D"))))
    p["prior_projects"], p["prior_known_outcomes"], p["prior_bad_rate"] = prior_n, prior_known, prior_bad
    p["prior_complaints"], p["district_activity_12m"] = prior_c, activity
    for c in CATS:
        p[c] = p[c].astype("category")
    return p


# ---------------------------------------------------------------- models
def hgb():
    return HistGradientBoostingClassifier(categorical_features="from_dtype", max_iter=300, learning_rate=0.05,
                                          max_leaf_nodes=15, min_samples_leaf=40, l2_regularization=1.0,
                                          random_state=42)


def baseline():
    pre = ColumnTransformer([("cat", OneHotEncoder(handle_unknown="ignore", min_frequency=20), CATS),
                             ("num", StandardScaler(), NUMS)])
    return make_pipeline(pre, LogisticRegression(max_iter=2000))


def _xy(d):
    x = d[FEATURES].copy()
    return x, d["label"].values


def _base_x(x):   # logistic regression can't take NaN
    x = x.copy()
    x["prior_bad_rate"] = x["prior_bad_rate"].fillna(-1)
    return x


def evaluate(lab: pd.DataFrame) -> dict:
    m = {"n_labelled": int(len(lab)), "base_rate": round(float(lab.label.mean()), 3)}
    tr, te = lab[lab.approved_on < "2021-01-01"], lab[lab.approved_on >= "2021-01-01"]
    xtr, ytr = _xy(tr)
    xte, yte = _xy(te)
    model = hgb().fit(xtr, ytr)
    pt = model.predict_proba(xte)[:, 1]
    b = baseline().fit(_base_x(xtr), ytr)
    m["temporal"] = {"train": "approved 2017-2020", "test": "approved 2021+", "n_train": len(tr), "n_test": len(te),
                     "test_base_rate": round(float(yte.mean()), 3),
                     "auc": round(roc_auc_score(yte, pt), 3), "brier": round(brier_score_loss(yte, pt), 3),
                     "baseline_auc": round(roc_auc_score(yte, b.predict_proba(_base_x(xte))[:, 1]), 3)}
    x, y = _xy(lab)
    cv = StratifiedKFold(5, shuffle=True, random_state=42)
    pc = cross_val_predict(hgb(), x, y, cv=cv, method="predict_proba")[:, 1]
    pb = cross_val_predict(baseline(), _base_x(x), y, cv=cv, method="predict_proba")[:, 1]
    frac, mean = calibration_curve(y, pc, n_bins=5)
    m["cv5"] = {"auc": round(roc_auc_score(y, pc), 3), "brier": round(brier_score_loss(y, pc), 3),
                "baseline_auc": round(roc_auc_score(y, pb), 3),
                "calibration": [{"predicted": round(float(a), 2), "observed": round(float(f), 2)}
                                for a, f in zip(mean, frac)]}
    return m


def explain(model, x: pd.DataFrame, top=5) -> list[list[tuple[str, str, float]]]:
    """Occlusion: set one feature to its typical value, see how the probability moves."""
    base = model.predict_proba(x)[:, 1]
    deltas = {}
    for f in FEATURES:
        x2 = x.copy()
        if f in CATS:
            x2[f] = x[f].mode().iloc[0]
        else:
            x2[f] = np.nan if f == "prior_bad_rate" else x[f].median()
        deltas[f] = base - model.predict_proba(x2)[:, 1]
    out = []
    for i in range(len(x)):
        row = sorted(((f, deltas[f][i]) for f in FEATURES), key=lambda t: -abs(t[1]))[:top]
        out.append([(f, _fmt(x.iloc[i][f]), float(d)) for f, d in row if abs(d) >= 0.005])
    return out


def _fmt(v) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "none"
    if isinstance(v, (float, np.floating)):
        return f"{v:.2f}".rstrip("0").rstrip(".")
    return str(v)


# ---------------------------------------------------------------- job
def run(conn) -> dict:
    data = build_frame(conn)
    lab = data[data.outcome_known]
    metrics = evaluate(lab)
    model = hgb().fit(*_xy(lab))
    params = {"features": FEATURES, "label": "withdrawn/revoked OR >12m late OR any complaint"}
    model_id = register_model(conn, "distress", "HistGradientBoostingClassifier", len(lab), metrics, params)
    save_artifact("distress", model, {"metrics": metrics, **params})

    x = data[FEATURES]
    prob = model.predict_proba(x)[:, 1]
    with conn.cursor() as cur:
        rows = [(int(pid), model_id, round(float(pr), 4), bool(k), bool(l) if k else None)
                for pid, pr, k, l in zip(data.project_id, prob, data.outcome_known, data.label)]
        cur.execute("CREATE TEMP TABLE _pred (project_id int, model_id int, probability numeric, "
                    "outcome_known bool, actual_label bool) ON COMMIT DROP")
        execute_values(conn, "INSERT INTO _pred VALUES %s", rows)
        cur.execute("""INSERT INTO ml_prediction (project_id, model_id, probability, outcome_known, actual_label)
                       SELECT * FROM _pred RETURNING prediction_id, project_id""")
        pred_id = {pid: i for i, pid in cur.fetchall()}
    contrib = []
    for pid, items in zip(data.project_id, explain(model, x)):
        contrib += [(pred_id[int(pid)], LABELS[f], v[:200], round(d, 4)) for f, v, d in items]
    execute_values(conn, "INSERT INTO ml_contribution (prediction_id, feature, feature_value, delta) VALUES %s",
                   contrib)
    metrics["n_predicted"] = len(rows)
    return metrics
