"""RERA Inspector - FastAPI backend.

Run:  uvicorn backend.main:app --reload

PostgreSQL holds the verified, scored data; MongoDB holds the raw portal record per project,
the AI response cache, model artifacts and the activity log (views / searches).
"""
from __future__ import annotations

import hashlib
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

import psycopg2  # noqa: E402
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from . import ai, pipeline  # noqa: E402
from .db import cursor, fetch_all, fetch_one  # noqa: E402
from .showcase import QUERIES  # noqa: E402

app = FastAPI(title="RERA Inspector API", version="2.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"],
                   allow_headers=["*"])   # Vite dev server
ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend" / "dist" if (ROOT / "frontend" / "dist").exists() else ROOT / "frontend"


@app.exception_handler(psycopg2.Error)
async def pg_error(_req, exc: psycopg2.Error):
    msg = (exc.pgerror or str(exc)).strip().splitlines()[0]
    return JSONResponse(status_code=400, content={"detail": f"Database rejected the change: {msg}"})


def _404(row, what="Resource"):
    if row is None:
        raise HTTPException(404, f"{what} not found")
    return row


# ---------------------------------------------------------------------------
# MongoDB: raw portal records + activity log (non-critical: the API works without it)
# ---------------------------------------------------------------------------
def _mongo():
    from scraper.krera import db
    return db()


def log_activity(kind: str, **doc):
    try:
        _mongo()["activity"].insert_one({"type": kind, "at": datetime.now(timezone.utc), **doc})
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@app.get("/api/stats")
def stats():
    return {
        "totals": fetch_one("""
            SELECT (SELECT COUNT(*) FROM project)                                    AS projects,
                   (SELECT COUNT(*) FROM project WHERE detail_level = 'full')        AS scored_projects,
                   (SELECT COUNT(*) FROM promoter)                                   AS promoters,
                   (SELECT COUNT(*) FROM complaint)                                  AS complaints,
                   (SELECT COUNT(*) FROM complaint WHERE status IN ('Open','Hearing')) AS open_complaints,
                   (SELECT COUNT(*) FROM extraction_staging WHERE review_status='pending') AS pending_reviews,
                   (SELECT ROUND(AVG(total_score),1) FROM v_latest_score)            AS avg_score"""),
        "bands": fetch_all("SELECT risk_band, COUNT(*) AS n FROM v_latest_score GROUP BY 1"),
        "ml_bands": fetch_all("SELECT ml_band, COUNT(*) AS n FROM v_ml_risk GROUP BY 1"),
        "status": fetch_all("SELECT status, COUNT(*) AS n FROM project GROUP BY 1 ORDER BY 2 DESC"),
        "top_flags": fetch_all("""SELECT flag_type, COUNT(*) AS n FROM red_flag rf
                                  JOIN v_latest_score ls USING (score_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 10"""),
        "by_district": fetch_all("""SELECT district, COUNT(*) AS projects, COUNT(total_score) AS scored,
                                           ROUND(AVG(total_score),1) AS avg_score,
                                           COUNT(*) FILTER (WHERE status = 'Ongoing') AS ongoing,
                                           COUNT(*) FILTER (WHERE status = 'Lapsed')  AS lapsed,
                                           COUNT(*) FILTER (WHERE risk_band = 'High') AS high_risk,
                                           COALESCE(SUM(open_complaints), 0)::int     AS open_complaints
                                    FROM v_project_overview GROUP BY 1 ORDER BY 2 DESC"""),
        "complaint_categories": fetch_all("""SELECT COALESCE(cc.name, 'Unclassified') AS category, COUNT(*) AS n
                                             FROM complaint c LEFT JOIN complaint_category cc USING (category_id)
                                             GROUP BY 1 ORDER BY 2 DESC"""),
        "ai_mode": "gemini" if ai.ai_enabled() else "offline",
        "ai_model": ai.engine_name(),
    }


@app.get("/api/districts")
def districts():
    return fetch_all("""SELECT l.district, COUNT(*) AS projects FROM project p JOIN location l USING (location_id)
                        GROUP BY 1 ORDER BY 1""")


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------
PROJECT_SORTS = {
    "score_desc": "o.total_score DESC NULLS LAST", "score_asc": "o.total_score ASC NULLS LAST",
    "ml_desc": "r.probability DESC NULLS LAST", "ml_asc": "r.probability ASC NULLS LAST",
    "name": "o.name", "completion": "o.promised_completion DESC",
    "newest": "o.approved_on DESC NULLS LAST", "oldest": "o.approved_on ASC NULLS LAST",
}

# shared WHERE for the project list and its per-status counts (status itself excluded from counts)
PROJECT_FILTER = """
          (%(q)s = '' OR o.name ILIKE %(like)s OR o.promoter_name ILIKE %(like)s
               OR o.rera_reg_no ILIKE %(like)s OR o.taluk ILIKE %(like)s)
          AND (%(district)s = '' OR o.district = %(district)s)
          AND (%(band)s = '' OR o.risk_band = %(band)s)
          AND (%(ml_band)s = '' OR r.ml_band = %(ml_band)s)
          AND (NOT %(scored)s OR o.detail_level = 'full')"""


def _filters(q, district, band, ml_band, scored, status=""):
    return {"q": q.strip(), "like": f"%{q.strip()}%", "district": district, "band": band, "ml_band": ml_band,
            "scored": scored, "statuses": [s for s in status.split(",") if s]}


@app.get("/api/projects")
def projects(q: str = "", district: str = "", status: str = "", band: str = "", ml_band: str = "",
             scored: bool = False, sort: str = "score_desc",
             limit: int = Query(25, ge=1, le=200), offset: int = Query(0, ge=0)):
    order = PROJECT_SORTS.get(sort, PROJECT_SORTS["score_desc"])
    rows = fetch_all(f"""
        SELECT o.project_id, o.rera_reg_no, o.name, o.project_type, o.status, o.detail_level,
               o.district, o.taluk, o.promoter_id, o.promoter_name, o.promised_completion, o.reg_valid_upto,
               o.total_units, o.total_score, o.risk_band, o.flag_count, o.open_complaints, o.pct_done, o.approved_on,
               r.probability AS ml_probability, r.ml_band, COUNT(*) OVER () AS total
        FROM v_project_overview o LEFT JOIN v_ml_risk r USING (project_id)
        WHERE {PROJECT_FILTER}
          AND (cardinality(%(statuses)s::text[]) = 0 OR o.status = ANY(%(statuses)s::text[]))
        ORDER BY {order}, o.project_id
        LIMIT %(limit)s OFFSET %(offset)s""",
        {**_filters(q, district, band, ml_band, scored, status), "limit": limit, "offset": offset})
    if q.strip():
        log_activity("search", q=q.strip()[:100], results=rows[0]["total"] if rows else 0)
    return {"total": rows[0]["total"] if rows else 0, "rows": [{k: v for k, v in r.items() if k != "total"}
                                                              for r in rows]}


@app.get("/api/projects/status-counts")
def project_status_counts(q: str = "", district: str = "", band: str = "", ml_band: str = "", scored: bool = False):
    """Project count per status under the same filters as /api/projects (drives the status tabs)."""
    return fetch_all(f"""SELECT o.status, COUNT(*) AS n, COUNT(o.total_score) AS scored
                         FROM v_project_overview o LEFT JOIN v_ml_risk r USING (project_id)
                         WHERE {PROJECT_FILTER} GROUP BY 1""", _filters(q, district, band, ml_band, scored))


@app.get("/api/projects/{pid}")
def project_detail(pid: int):
    with cursor() as cur:
        def one(sql, *a):
            cur.execute(sql, a or (pid,))
            return cur.fetchone()

        def many(sql, *a):
            cur.execute(sql, a or (pid,))
            return cur.fetchall()

        ov = _404(one("SELECT * FROM v_project_overview WHERE project_id=%s"), "Project")
        proj = one("""SELECT application_no, portal_id, status_reason, approved_on, completion_applied_on,
                             est_cost, land_area_sqm, address, approving_authority, data_origin
                      FROM project WHERE project_id=%s""")
        score = one("SELECT * FROM v_latest_score WHERE project_id=%s")
        ml = one("SELECT probability, ml_band, version, outcome_known, actual_label FROM v_ml_risk WHERE project_id=%s")
        result = {
            "overview": {**ov, **proj},
            "promoter": one("""SELECT promoter_id, name, entity_type, pan, cin_llpin, street, city, pincode,
                                      exp_years_post_rera FROM promoter WHERE promoter_id=%s""", ov["promoter_id"]),
            "escrow": one("SELECT bank_name, branch, ifsc, is_compliant FROM escrow_account WHERE project_id=%s"),
            "score": score,
            "flags": many("""SELECT * FROM red_flag WHERE score_id=%s ORDER BY
                             CASE severity WHEN 'Critical' THEN 1 WHEN 'High' THEN 2 WHEN 'Medium' THEN 3 ELSE 4 END""",
                          score["score_id"]) if score else [],
            "weights": many("""SELECT sw.component, sw.weight, sm.version FROM score_weight sw
                               JOIN score_model sm ON sm.model_id = sw.model_id
                               WHERE sw.model_id=%s""", score["model_id"]) if score else [],
            "ml": ml and {
                **ml,
                "factors": many("""SELECT c.feature, c.feature_value, c.delta FROM ml_contribution c
                                   JOIN ml_prediction p USING (prediction_id)
                                   JOIN ml_model m ON m.model_id = p.model_id AND m.is_active AND m.task='distress'
                                   WHERE p.project_id=%s ORDER BY abs(c.delta) DESC"""),
                "anomaly": one("""SELECT a.quarter_end, a.anomaly_score, a.is_anomaly, a.reason FROM ml_anomaly a
                                  JOIN ml_model m ON m.model_id = a.model_id AND m.is_active
                                  WHERE a.project_id=%s"""),
            },
            "approvals": many("""SELECT at.name, pa.status, pa.applied_on, pa.granted_on, pa.data_origin
                                 FROM project_approval pa JOIN approval_type at USING (type_id)
                                 WHERE pa.project_id=%s ORDER BY pa.status, at.name"""),
            "extensions": many("SELECT * FROM reg_extension WHERE project_id=%s ORDER BY new_valid_upto"),
            "qpr": many("""SELECT q.quarter_end, q.due_date, q.filed_on, q.is_late, q.overall_pct_done,
                                  q.litigation_disclosed, f.est_total_cost, f.cost_incurred, f.amount_collected,
                                  f.amount_withdrawn, f.amount_borrowed
                           FROM quarterly_update q LEFT JOIN financial_progress f USING (project_id, quarter_end)
                           WHERE q.project_id=%s ORDER BY q.quarter_end"""),
            "sales": many("SELECT * FROM v_sales_velocity WHERE project_id=%s ORDER BY quarter_end"),
            "inventory": many("""SELECT * FROM inventory_snapshot WHERE project_id=%s AND quarter_end =
                                 (SELECT MAX(quarter_end) FROM inventory_snapshot WHERE project_id=%s)""", pid, pid),
            "work": many("""SELECT wi.name, wi.category, wp.pct_done, wp.expected_completion, wp.actual_completion
                            FROM work_progress wp JOIN work_item wi USING (item_id)
                            WHERE wp.project_id=%s AND wp.quarter_end =
                              (SELECT MAX(quarter_end) FROM work_progress WHERE project_id=%s)
                            ORDER BY wi.category, wi.name""", pid, pid),
            "complaints": many("""SELECT c.complaint_id, c.complaint_no, c.filed_on, c.status, c.portal_status,
                                         c.description, c.relief_sought, c.outcome, c.resolved_on,
                                         c.match_confidence, c.data_origin, cc.name AS category, cc.severity_weight
                                  FROM complaint c LEFT JOIN complaint_category cc USING (category_id)
                                  WHERE c.project_id=%s ORDER BY c.filed_on DESC"""),
            "rank": one("SELECT * FROM v_district_ranking WHERE project_id=%s"),
            # the builder's record, as the scores see it (direct query: the ranking view scans every builder)
            "builder": one("""
                SELECT COUNT(*)                                                         AS total_projects,
                       COUNT(*) FILTER (WHERE p.status = 'Completed')                   AS completed,
                       COUNT(*) FILTER (WHERE p.status = 'Ongoing')                     AS ongoing,
                       COUNT(*) FILTER (WHERE p.status IN ('Lapsed','Withdrawn','Revoked','Stalled')) AS troubled,
                       ROUND(AVG(ls.total_score) FILTER (WHERE p.project_id <> %s), 1)  AS others_avg_score,
                       (SELECT COUNT(*) FROM complaint c LEFT JOIN project cp USING (project_id)
                         WHERE COALESCE(c.promoter_id, cp.promoter_id) = %s)            AS complaints,
                       (SELECT COUNT(*) FROM complaint c LEFT JOIN project cp USING (project_id)
                         WHERE COALESCE(c.promoter_id, cp.promoter_id) = %s
                           AND c.status IN ('Open','Hearing'))                          AS open_complaints
                FROM project p LEFT JOIN v_latest_score ls USING (project_id)
                WHERE p.promoter_id = %s""", pid, ov["promoter_id"], ov["promoter_id"], ov["promoter_id"]),
            "ml_model": fetch_one("""SELECT version, n_train, metrics->'cv5'->>'auc' AS cv_auc,
                                            metrics->'temporal'->>'auc' AS temporal_auc
                                     FROM ml_model WHERE task = 'distress' AND is_active"""),
            "history": many("""SELECT computed_on, total_score, risk_band FROM v_score_history
                               WHERE project_id=%s ORDER BY computed_on"""),
            "summary": one("""SELECT s.summary_text, s.created_on, r.model_name FROM ai_summary s
                              JOIN ai_processing_run r USING (run_id)
                              WHERE s.project_id=%s ORDER BY s.created_on DESC LIMIT 1"""),
            "documents": many("SELECT doc_id, filename, doc_type, uploaded_on FROM source_document WHERE project_id=%s"),
        }
    log_activity("view", project_id=pid)
    return result


@app.get("/api/projects/{pid}/portal-record")
def portal_record(pid: int):
    """The full parsed portal record from MongoDB (towers, professionals, documents ... everything
    that is not normalised into PostgreSQL)."""
    reg = _404(fetch_one("SELECT rera_reg_no FROM project WHERE project_id=%s", (pid,)), "Project")["rera_reg_no"]
    doc = _404(_mongo()["projects"].find_one({"_id": reg}), "Portal record")
    return doc


@app.post("/api/projects/{pid}/score")
def rescore(pid: int):
    p = _404(fetch_one("SELECT detail_level FROM project WHERE project_id=%s", (pid,)), "Project")
    if p["detail_level"] != "full":
        raise HTTPException(409, "only projects with full portal details are scored")
    sid = fetch_one("SELECT compute_health_score(%s) AS score_id", (pid,))["score_id"]
    return fetch_one("SELECT * FROM health_score WHERE score_id=%s", (sid,))


@app.post("/api/projects/{pid}/summary")
def ai_summary(pid: int):
    _404(fetch_one("SELECT 1 FROM project WHERE project_id=%s", (pid,)), "Project")
    try:
        return pipeline.summarise(pid)
    except ai.AIError as e:
        raise HTTPException(502, str(e))


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)


@app.post("/api/projects/{pid}/ask")
def ask(pid: int, a: AskIn):
    _404(fetch_one("SELECT 1 FROM project WHERE project_id=%s", (pid,)), "Project")
    try:
        return pipeline.ask(pid, a.question)
    except ai.AIError as e:
        raise HTTPException(502, str(e))


@app.get("/api/compare")
def compare(ids: str = Query(..., description="comma separated project ids")):
    id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()][:4]
    if len(id_list) < 2:
        raise HTTPException(400, "choose at least two projects")
    rows = fetch_all("""SELECT o.*, ls.approval_score, ls.delay_score, ls.sales_score, ls.complaint_score,
                               ls.builder_score, r.probability AS ml_probability, r.ml_band,
                               sv.pct_taken, fp.est_total_cost, fp.cost_incurred, fp.amount_collected,
                               fp.amount_withdrawn,
                               (SELECT COUNT(*) FROM reg_extension e WHERE e.project_id = o.project_id) AS extensions,
                               (SELECT COUNT(*) FROM complaint c WHERE c.project_id = o.project_id) AS complaints,
                               (SELECT string_agg(flag_type, ', ') FROM red_flag rf WHERE rf.score_id = o.score_id) AS flags
                        FROM v_project_overview o
                        LEFT JOIN v_latest_score ls USING (project_id)
                        LEFT JOIN v_ml_risk r USING (project_id)
                        LEFT JOIN LATERAL (SELECT pct_taken FROM v_sales_velocity v WHERE v.project_id = o.project_id
                                           ORDER BY quarter_end DESC LIMIT 1) sv ON TRUE
                        LEFT JOIN LATERAL (SELECT * FROM financial_progress f WHERE f.project_id = o.project_id
                                           ORDER BY quarter_end DESC LIMIT 1) fp ON TRUE
                        WHERE o.project_id = ANY(%s)""", (id_list,))
    return {"projects": rows}


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------
BUILDER_SORTS = {"projects": "total_projects DESC", "complaints": "total_complaints DESC",
                 "score": "avg_health_score DESC NULLS LAST", "troubled": "troubled_projects DESC",
                 "name": "name"}


@app.get("/api/builders")
def builders(q: str = "", sort: str = "projects", limit: int = Query(25, ge=1, le=200),
             offset: int = Query(0, ge=0)):
    order = BUILDER_SORTS.get(sort, BUILDER_SORTS["projects"])
    rows = fetch_all(f"""SELECT *, COUNT(*) OVER () AS total FROM v_builder_track_record
                         WHERE %(q)s = '' OR name ILIKE %(like)s
                         ORDER BY {order}, promoter_id LIMIT %(limit)s OFFSET %(offset)s""",
                     {"q": q.strip(), "like": f"%{q.strip()}%", "limit": limit, "offset": offset})
    return {"total": rows[0]["total"] if rows else 0, "rows": [{k: v for k, v in r.items() if k != "total"}
                                                              for r in rows]}


@app.get("/api/builders/{bid}")
def builder_detail(bid: int):
    rec = _404(fetch_one("SELECT * FROM v_builder_track_record WHERE promoter_id=%s", (bid,)), "Promoter")
    return {
        "record": rec,
        "promoter": fetch_one("""SELECT promoter_id, name, entity_type, pan, cin_llpin, street, city, pincode,
                                        exp_years_post_rera FROM promoter WHERE promoter_id=%s""", (bid,)),
        "projects": fetch_all("""SELECT o.project_id, o.name, o.status, o.detail_level, o.district, o.taluk,
                                        o.promised_completion, o.total_score, o.risk_band, o.open_complaints,
                                        r.probability AS ml_probability, r.ml_band
                                 FROM v_project_overview o LEFT JOIN v_ml_risk r USING (project_id)
                                 WHERE o.promoter_id=%s ORDER BY o.promised_completion DESC""", (bid,)),
        "complaints_by_category": fetch_all("""
            SELECT COALESCE(cc.name,'Unclassified') AS category, COUNT(*) AS n,
                   COUNT(*) FILTER (WHERE c.status IN ('Open','Hearing')) AS open
            FROM complaint c LEFT JOIN complaint_category cc USING (category_id)
            LEFT JOIN project p USING (project_id)
            WHERE COALESCE(c.promoter_id, p.promoter_id) = %s GROUP BY 1 ORDER BY 2 DESC""", (bid,)),
    }


# ---------------------------------------------------------------------------
# Scoring models + ML
# ---------------------------------------------------------------------------
@app.get("/api/score-models")
def score_models():
    return fetch_all("""SELECT sm.*, json_object_agg(sw.component, sw.weight) AS weights
                        FROM score_model sm JOIN score_weight sw USING (model_id)
                        GROUP BY sm.model_id ORDER BY sm.model_id""")


@app.post("/api/score-models/{mid}/activate")
def activate_model(mid: int):
    with cursor() as cur:
        cur.execute("SELECT 1 FROM score_model WHERE model_id=%s", (mid,))
        _404(cur.fetchone(), "Score model")
        cur.execute("UPDATE score_model SET is_active = FALSE WHERE is_active")
        cur.execute("UPDATE score_model SET is_active = TRUE WHERE model_id=%s", (mid,))
        cur.execute("SELECT recompute_all_scores() AS n")
        return {"rescored_projects": cur.fetchone()["n"]}


@app.get("/api/ml/models")
def ml_models():
    return fetch_all("SELECT * FROM ml_model ORDER BY task, trained_on DESC")


@app.get("/api/ml/disagreements")
def ml_disagreements(limit: int = Query(50, ge=1, le=500)):
    return fetch_all("""SELECT * FROM v_rule_vs_ml WHERE disagrees
                        ORDER BY abs(total_score / 100 - (1 - probability)) DESC LIMIT %s""", (limit,))


# ---------------------------------------------------------------------------
# Complaints (users can file one: data_origin = 'user')
# ---------------------------------------------------------------------------
class ComplaintIn(BaseModel):
    project_id: int
    description: str = Field(min_length=20, max_length=5000)
    relief_sought: str | None = Field(None, max_length=1000)


@app.get("/api/complaint-categories")
def categories():
    return fetch_all("SELECT * FROM complaint_category ORDER BY severity_weight DESC")


@app.post("/api/complaints")
def new_complaint(c: ComplaintIn):
    _404(fetch_one("SELECT 1 FROM project WHERE project_id=%s", (c.project_id,)), "Project")
    row = fetch_one("""INSERT INTO complaint (complaint_no, project_id, promoter_id, description, relief_sought,
                                              filed_on, data_origin)
                       SELECT 'APP/' || to_char(CURRENT_DATE,'YYYY') || '/' ||
                              lpad((COALESCE(MAX(complaint_id),0)+1)::text, 6, '0'),
                              %s, (SELECT promoter_id FROM project WHERE project_id=%s), %s, %s, CURRENT_DATE, 'user'
                       FROM complaint
                       RETURNING complaint_id, complaint_no""",
                    (c.project_id, c.project_id, c.description, c.relief_sought))
    try:
        cls = pipeline.classify(row["complaint_id"])
    except ai.AIError as e:
        cls = {"error": str(e)}
    return {**row, "classification": cls}


@app.post("/api/complaints/{cid}/classify")
def classify(cid: int):
    _404(fetch_one("SELECT 1 FROM complaint WHERE complaint_id=%s", (cid,)), "Complaint")
    try:
        return pipeline.classify(cid)
    except ai.AIError as e:
        raise HTTPException(502, str(e))


class StatusIn(BaseModel):
    status: str
    outcome: str | None = None


@app.patch("/api/complaints/{cid}")
def update_complaint(cid: int, s: StatusIn):
    return _404(fetch_one("""UPDATE complaint SET status=%s, outcome=COALESCE(%s, outcome)
                             WHERE complaint_id=%s RETURNING *""", (s.status, s.outcome, cid)), "Complaint")


# ---------------------------------------------------------------------------
# Documents + AI review workflow
# ---------------------------------------------------------------------------
def _pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(raw))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


@app.post("/api/documents")
async def upload(file: UploadFile = File(...), doc_type: str = Form("Other"),
                 project_id: int | None = Form(None)):
    raw = await file.read()
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(413, "file larger than 10 MB")
    if file.filename.lower().endswith(".pdf"):
        text = _pdf_text(raw)
        if len(text.strip()) < 30:
            raise HTTPException(422, "PDF has no extractable text (scanned image). Run OCR first, then upload the text.")
    else:
        text = raw.decode("utf-8", errors="replace")
    sha = hashlib.sha256(raw).hexdigest()
    dup = fetch_one("SELECT doc_id FROM source_document WHERE sha256=%s", (sha,))
    if dup:
        raise HTTPException(409, f"identical document already uploaded (doc {dup['doc_id']})")
    doc = fetch_one("""INSERT INTO source_document (project_id, filename, doc_type, content_text, sha256)
                       VALUES (%s,%s,%s,%s,%s) RETURNING doc_id""",
                    (project_id, file.filename, doc_type, text, sha))
    try:
        result = pipeline.process_document(doc["doc_id"])
    except ai.AIError as e:
        raise HTTPException(502, f"document stored (doc {doc['doc_id']}) but AI extraction failed: {e}")
    return {"doc_id": doc["doc_id"], **result}


@app.get("/api/documents")
def documents():
    return fetch_all("""SELECT d.doc_id, d.filename, d.doc_type, d.project_id, p.name AS project_name,
                               d.uploaded_on, length(d.content_text) AS chars
                        FROM source_document d LEFT JOIN project p USING (project_id)
                        ORDER BY d.uploaded_on DESC""")


@app.get("/api/review")
def review_queue(status: str = "pending", task: str = "", limit: int = Query(100, ge=1, le=500)):
    """Staged AI values. status: pending | approved | rejected | auto_approved | all."""
    return fetch_all("""SELECT q.staging_id, q.run_id, q.task, q.target_entity, q.target_id, q.field_name,
                               q.extracted_value, q.confidence, q.source_snippet, q.validation_note,
                               q.review_status, q.promoted_on, q.model_name, q.filename, q.complaint_id,
                               q.project_id, p.name AS project_name, c.complaint_no,
                               COALESCE(NULLIF(c.relief_sought,''), c.description) AS complaint_text
                        FROM v_review_queue q
                        LEFT JOIN project p ON p.project_id = q.project_id
                        LEFT JOIN complaint c ON c.complaint_id = q.complaint_id
                        WHERE (%(s)s = 'all' OR q.review_status = %(s)s)
                          AND (%(t)s = '' OR q.task = %(t)s)
                        ORDER BY q.confidence, q.staging_id LIMIT %(l)s""",
                     {"s": status, "t": task, "l": limit})


class ReviewIn(BaseModel):
    action: str                         # approve | reject
    value: str | None = None            # reviewer correction
    reviewer_id: int = 3


@app.post("/api/review/{sid}")
def review(sid: int, r: ReviewIn):
    """Approve (optionally correcting) or reject one staged value. An approved complaint
    category is promoted straight away; document fields are promoted per run."""
    if r.action not in ("approve", "reject"):
        raise HTTPException(400, "action must be approve or reject")
    row = _404(fetch_one("SELECT * FROM extraction_staging WHERE staging_id=%s", (sid,)), "Staging row")
    if row["promoted_on"]:
        raise HTTPException(409, "already promoted to verified data")
    value, note = row["extracted_value"], row["validation_note"]
    if r.value is not None and r.value != value:
        value, note = r.value, f"corrected by reviewer (AI said '{row['extracted_value']}')"
    with cursor() as cur:
        cur.execute("""UPDATE extraction_staging SET review_status=%s, extracted_value=%s,
                       validation_note=%s, reviewed_by=%s WHERE staging_id=%s RETURNING *""",
                    ("approved" if r.action == "approve" else "rejected", value, note, r.reviewer_id, sid))
        out = cur.fetchone()
        if r.action == "approve" and row["target_entity"] == "complaint" and row["field_name"] == "category":
            cur.execute("""UPDATE complaint SET category_id = (SELECT category_id FROM complaint_category
                           WHERE name=%s) WHERE complaint_id=%s""", (value, row["target_id"]))
            cur.execute("UPDATE extraction_staging SET promoted_on=now() WHERE staging_id=%s RETURNING promoted_on",
                        (sid,))
            out["promoted_on"] = cur.fetchone()["promoted_on"]
    return out


@app.post("/api/review/runs/{run_id}/approve-confident")
def approve_confident(run_id: int, reviewer_id: int = 3):
    rows = fetch_all("""UPDATE extraction_staging SET review_status='approved', reviewed_by=%s
                        WHERE run_id=%s AND review_status='pending' AND validation_note IS NULL
                          AND confidence >= %s RETURNING staging_id""",
                     (reviewer_id, run_id, pipeline.REVIEW_THRESHOLD))
    return {"approved": len(rows)}


@app.post("/api/review/runs/{run_id}/promote")
def promote(run_id: int, reviewer_id: int = 3):
    try:
        return pipeline.promote_run(run_id, reviewer_id)
    except pipeline.PromotionError as e:
        raise HTTPException(400, str(e))


@app.get("/api/ai/runs")
def ai_runs(limit: int = Query(100, ge=1, le=500)):
    return fetch_all("""SELECT r.run_id, r.task, r.model_name, r.model_version, r.status, r.started_at,
                               r.finished_at, r.error_message, r.doc_id, r.complaint_id, r.project_id,
                               p.name AS project_name,
                               (SELECT COUNT(*) FROM extraction_staging s WHERE s.run_id = r.run_id) AS fields,
                               (SELECT COUNT(*) FROM extraction_staging s WHERE s.run_id = r.run_id
                                  AND s.review_status='pending') AS pending
                        FROM ai_processing_run r LEFT JOIN project p USING (project_id)
                        ORDER BY r.run_id DESC LIMIT %s""", (limit,))


# ---------------------------------------------------------------------------
# Watchlist + notifications (demo users)
# ---------------------------------------------------------------------------
@app.get("/api/users")
def users():
    return fetch_all("SELECT * FROM app_user ORDER BY user_id")


@app.get("/api/users/{uid}/watchlist")
def watchlist(uid: int):
    return fetch_all("""SELECT o.*, r.probability AS ml_probability, r.ml_band, w.added_on
                        FROM watchlist w JOIN v_project_overview o USING (project_id)
                        LEFT JOIN v_ml_risk r USING (project_id)
                        WHERE w.user_id=%s ORDER BY w.added_on DESC""", (uid,))


@app.post("/api/users/{uid}/watchlist/{pid}")
def watch(uid: int, pid: int):
    fetch_one("INSERT INTO watchlist (user_id, project_id) VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING 1", (uid, pid))
    return {"watching": True}


@app.delete("/api/users/{uid}/watchlist/{pid}")
def unwatch(uid: int, pid: int):
    fetch_one("DELETE FROM watchlist WHERE user_id=%s AND project_id=%s RETURNING 1", (uid, pid))
    return {"watching": False}


@app.get("/api/users/{uid}/notifications")
def notifications(uid: int):
    return fetch_all("SELECT * FROM notification WHERE user_id=%s ORDER BY created_on DESC LIMIT 50", (uid,))


@app.post("/api/users/{uid}/notifications/read")
def mark_read(uid: int):
    fetch_one("UPDATE notification SET is_read=TRUE WHERE user_id=%s AND NOT is_read RETURNING 1", (uid,))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Activity (MongoDB aggregation pipelines)
# ---------------------------------------------------------------------------
@app.get("/api/activity/trending")
def trending(days: int = Query(7, ge=1, le=90), limit: int = Query(10, ge=1, le=50)):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    try:
        act = _mongo()["activity"]
        views = list(act.aggregate([
            {"$match": {"type": "view", "at": {"$gte": since}}},
            {"$group": {"_id": "$project_id", "views": {"$sum": 1}, "last": {"$max": "$at"}}},
            {"$sort": {"views": -1, "last": -1}}, {"$limit": limit}]))
        searches = list(act.aggregate([
            {"$match": {"type": "search", "at": {"$gte": since}}},
            {"$group": {"_id": {"$toLower": "$q"}, "n": {"$sum": 1}}},
            {"$sort": {"n": -1}}, {"$limit": limit}]))
    except Exception:
        return {"projects": [], "searches": [], "note": "activity log unavailable (MongoDB down)"}
    names = {r["project_id"]: r for r in fetch_all(
        """SELECT o.project_id, o.name, o.risk_band, r.ml_band FROM v_project_overview o
           LEFT JOIN v_ml_risk r USING (project_id) WHERE o.project_id = ANY(%s)""",
        ([v["_id"] for v in views],))}
    return {"projects": [{**names[v["_id"]], "views": v["views"]} for v in views if v["_id"] in names],
            "searches": [{"q": s["_id"], "n": s["n"]} for s in searches]}


# ---------------------------------------------------------------------------
# SQL showcase (fixed, read-only queries demonstrating DBMS features)
# ---------------------------------------------------------------------------
@app.get("/api/sql")
def sql_list():
    return [{"key": k, "title": v["title"], "feature": v["feature"], "sql": v["sql"]} for k, v in QUERIES.items()]


@app.get("/api/sql/{key}")
def sql_run(key: str):
    qd = _404(QUERIES.get(key), "Query")
    with cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute(qd["sql"])
        rows = cur.fetchmany(500)
        cols = [d.name for d in cur.description]
    return {"columns": cols, "rows": rows}


# ---------------------------------------------------------------------------
# Frontend (built React app in frontend/dist, served as a single-page app)
# ---------------------------------------------------------------------------
if (FRONTEND / "assets").exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404, "Not found")
    f = (FRONTEND / path).resolve()
    if path and f.is_file() and FRONTEND.resolve() in f.parents:      # no path traversal
        return FileResponse(f)
    # never cache the shell: it names the hashed asset files of the current build
    return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-cache"})
