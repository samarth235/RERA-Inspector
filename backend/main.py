"""RERA Inspector - FastAPI backend.

Run:  uvicorn backend.main:app --reload
"""
from __future__ import annotations

import hashlib
import io
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

import psycopg2  # noqa: E402
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from . import ai, pipeline  # noqa: E402
from .db import cursor, fetch_all, fetch_one  # noqa: E402
from .showcase import QUERIES  # noqa: E402

app = FastAPI(title="RERA Inspector API", version="1.0")
FRONTEND = Path(__file__).resolve().parent.parent / "frontend"


@app.exception_handler(psycopg2.Error)
async def pg_error(_req, exc: psycopg2.Error):
    from fastapi.responses import JSONResponse
    msg = (exc.pgerror or str(exc)).strip().splitlines()[0]
    return JSONResponse(status_code=400, content={"detail": f"Database rejected the change: {msg}"})


def _404(row, what="Resource"):
    if row is None:
        raise HTTPException(404, f"{what} not found")
    return row


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@app.get("/api/stats")
def stats():
    return {
        "totals": fetch_one("""SELECT (SELECT COUNT(*) FROM project) AS projects,
                                      (SELECT COUNT(*) FROM promoter) AS promoters,
                                      (SELECT COUNT(*) FROM complaint WHERE status IN ('Open','Hearing')) AS open_complaints,
                                      (SELECT COUNT(*) FROM extraction_staging WHERE review_status='pending') AS pending_reviews,
                                      (SELECT ROUND(AVG(total_score),1) FROM v_latest_score) AS avg_score"""),
        "bands": fetch_all("SELECT risk_band, COUNT(*) AS n FROM v_latest_score GROUP BY 1"),
        "top_flags": fetch_all("""SELECT flag_type, COUNT(*) AS n FROM red_flag rf
                                  JOIN v_latest_score ls USING (score_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 8"""),
        "by_state": fetch_all("""SELECT state, COUNT(*) AS projects, ROUND(AVG(total_score),1) AS avg_score
                                 FROM v_project_overview GROUP BY 1 ORDER BY 1"""),
        "ai_mode": "claude" if ai.claude_enabled() else "offline",
        "ai_model": ai.MODEL if ai.claude_enabled() else ai.FALLBACK_NAME,
    }


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------
@app.get("/api/projects")
def projects(q: str = "", state: str = "", band: str = "", sort: str = "score_desc"):
    order = {"score_desc": "total_score DESC NULLS LAST", "score_asc": "total_score ASC NULLS LAST",
             "name": "name"}.get(sort, "total_score DESC")
    return fetch_all(f"""SELECT * FROM v_project_overview
                         WHERE (%(q)s = '' OR name ILIKE %(like)s OR promoter_name ILIKE %(like)s
                                OR rera_reg_no ILIKE %(like)s OR locality ILIKE %(like)s)
                           AND (%(state)s = '' OR state = %(state)s)
                           AND (%(band)s = '' OR risk_band = %(band)s)
                         ORDER BY {order}""",
                     {"q": q, "like": f"%{q}%", "state": state, "band": band})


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
        score = one("SELECT * FROM v_latest_score WHERE project_id=%s")
        summary = one("""SELECT s.*, r.model_name, r.model_version FROM ai_summary s
                         JOIN ai_processing_run r USING (run_id)
                         WHERE s.project_id=%s ORDER BY s.created_on DESC LIMIT 1""")
        return {
            "overview": ov,
            "promoter": one("SELECT * FROM promoter WHERE promoter_id=%s", ov["promoter_id"]),
            "phones": [r["phone_no"] for r in many("SELECT phone_no FROM promoter_phone WHERE promoter_id=%s", ov["promoter_id"])],
            "copromoters": many("""SELECT pr.promoter_id, pr.name, cp.share_pct FROM project_copromoter cp
                                   JOIN promoter pr USING (promoter_id) WHERE cp.project_id=%s"""),
            "escrow": one("SELECT * FROM escrow_account WHERE project_id=%s"),
            "score": score,
            "flags": many("""SELECT * FROM red_flag WHERE score_id=%s ORDER BY
                             CASE severity WHEN 'Critical' THEN 1 WHEN 'High' THEN 2 WHEN 'Medium' THEN 3 ELSE 4 END""",
                          score["score_id"]) if score else [],
            "weights": many("""SELECT sw.component, sw.weight, sm.version FROM score_weight sw
                               JOIN health_score hs ON hs.model_id = sw.model_id
                               JOIN score_model sm ON sm.model_id = sw.model_id
                               WHERE hs.score_id=%s""", score["score_id"]) if score else [],
            "approvals": many("""SELECT at.name, at.issuing_authority, at.is_mandatory, pa.status,
                                        pa.applied_on, pa.granted_on, pa.valid_until
                                 FROM approval_type at LEFT JOIN project_approval pa
                                   ON pa.type_id = at.type_id AND pa.project_id = %s
                                 ORDER BY at.is_mandatory DESC, at.type_id"""),
            "extensions": many("SELECT * FROM reg_extension WHERE project_id=%s ORDER BY granted_on"),
            "litigation": many("""SELECT * FROM litigation WHERE project_id=%s
                                  OR promoter_id=(SELECT promoter_id FROM project WHERE project_id=%s)
                                  ORDER BY filed_on DESC""", pid, pid),
            "borrowings": many("SELECT * FROM borrowing WHERE project_id=%s"),
            "qpr": many("SELECT * FROM quarterly_update WHERE project_id=%s ORDER BY quarter_end"),
            "sales": many("SELECT * FROM v_sales_velocity WHERE project_id=%s ORDER BY quarter_end"),
            "inventory": many("""SELECT * FROM inventory_snapshot WHERE project_id=%s AND quarter_end =
                                 (SELECT MAX(quarter_end) FROM inventory_snapshot WHERE project_id=%s)""", pid, pid),
            "finance": one("""SELECT * FROM financial_progress WHERE project_id=%s
                              ORDER BY quarter_end DESC LIMIT 1"""),
            "work": many("""SELECT wi.name, wi.category, wp.pct_done FROM work_progress wp JOIN work_item wi USING (item_id)
                            WHERE wp.project_id=%s AND wp.quarter_end =
                              (SELECT MAX(quarter_end) FROM work_progress WHERE project_id=%s)
                            ORDER BY wi.item_id""", pid, pid),
            "complaints": many("""SELECT c.*, cc.name AS category, cc.severity_weight FROM complaint c
                                  LEFT JOIN complaint_category cc USING (category_id)
                                  WHERE c.project_id=%s ORDER BY c.filed_on DESC"""),
            "rank": one("SELECT * FROM v_state_ranking WHERE project_id=%s"),
            "summary": summary,
            "documents": many("SELECT doc_id, filename, doc_type, uploaded_on FROM source_document WHERE project_id=%s"),
        }


@app.get("/api/projects/{pid}/history")
def project_history(pid: int):
    return fetch_all("SELECT * FROM v_score_history WHERE project_id=%s ORDER BY computed_on", (pid,))


@app.post("/api/projects/{pid}/score")
def rescore(pid: int):
    _404(fetch_one("SELECT 1 FROM project WHERE project_id=%s", (pid,)), "Project")
    sid = fetch_one("SELECT compute_health_score(%s) AS score_id", (pid,))["score_id"]
    return fetch_one("SELECT * FROM health_score WHERE score_id=%s", (sid,))


@app.post("/api/projects/{pid}/summary")
def ai_summary(pid: int):
    _404(fetch_one("SELECT 1 FROM v_latest_score WHERE project_id=%s", (pid,)), "Scored project")
    try:
        return pipeline.summarise(pid)
    except ai.AIError as e:
        raise HTTPException(502, str(e))


@app.get("/api/compare")
def compare(ids: str = Query(..., description="comma separated project ids")):
    id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()][:4]
    if len(id_list) < 2:
        raise HTTPException(400, "choose at least two projects")
    rows = fetch_all("""SELECT o.*, ls.approval_score, ls.delay_score, ls.sales_score, ls.complaint_score, ls.builder_score,
                               sv.pct_taken, fp.est_total_cost, fp.cost_incurred,
                               (SELECT COUNT(*) FROM reg_extension e WHERE e.project_id = o.project_id) AS extensions,
                               (SELECT string_agg(flag_type, ', ') FROM red_flag rf WHERE rf.score_id = o.score_id) AS flags
                        FROM v_project_overview o
                        JOIN v_latest_score ls USING (project_id)
                        LEFT JOIN LATERAL (SELECT pct_taken FROM v_sales_velocity v WHERE v.project_id = o.project_id
                                           ORDER BY quarter_end DESC LIMIT 1) sv ON TRUE
                        LEFT JOIN LATERAL (SELECT * FROM financial_progress f WHERE f.project_id = o.project_id
                                           ORDER BY quarter_end DESC LIMIT 1) fp ON TRUE
                        WHERE o.project_id = ANY(%s)""", (id_list,))
    history = fetch_all("""SELECT project_id, computed_on, total_score FROM v_score_history
                           WHERE project_id = ANY(%s) ORDER BY computed_on""", (id_list,))
    return {"projects": rows, "history": history}


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------
@app.get("/api/builders")
def builders():
    return fetch_all("SELECT * FROM v_builder_track_record ORDER BY score_rank")


@app.get("/api/builders/{bid}")
def builder_detail(bid: int):
    rec = _404(fetch_one("SELECT * FROM v_builder_track_record WHERE promoter_id=%s", (bid,)), "Promoter")
    return {
        "record": rec,
        "promoter": fetch_one("SELECT * FROM promoter WHERE promoter_id=%s", (bid,)),
        "projects": fetch_all("SELECT * FROM v_project_overview WHERE promoter_id=%s ORDER BY start_date", (bid,)),
        "litigation": fetch_all("SELECT * FROM litigation WHERE promoter_id=%s ORDER BY filed_on DESC", (bid,)),
        "history": fetch_all("""SELECT date_trunc('quarter', computed_on)::date AS quarter,
                                       ROUND(AVG(total_score), 2) AS avg_score
                                FROM health_score hs JOIN project p USING (project_id)
                                WHERE p.promoter_id=%s GROUP BY 1 ORDER BY 1""", (bid,)),
    }


# ---------------------------------------------------------------------------
# Scoring models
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


# ---------------------------------------------------------------------------
# Complaints
# ---------------------------------------------------------------------------
class ComplaintIn(BaseModel):
    project_id: int
    description: str = Field(min_length=20, max_length=5000)
    relief_sought: str | None = None


@app.get("/api/complaint-categories")
def categories():
    return fetch_all("SELECT * FROM complaint_category ORDER BY severity_weight DESC")


@app.post("/api/complaints")
def new_complaint(c: ComplaintIn):
    row = fetch_one("""INSERT INTO complaint (complaint_no, project_id, description, relief_sought, filed_on)
                       SELECT 'CMP/APP/' || to_char(CURRENT_DATE,'YYYY') || '/' ||
                              lpad((COALESCE(MAX(complaint_id),0)+1)::text, 5, '0'),
                              %s, %s, %s, CURRENT_DATE FROM complaint
                       RETURNING complaint_id, complaint_no""", (c.project_id, c.description, c.relief_sought))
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
def review_queue(status: str = "open"):
    """status=open: runs that still have pending rows or approved rows not yet promoted."""
    return fetch_all("""SELECT q.*, p.name AS project_name, c.complaint_no, c.description AS complaint_text
                        FROM v_review_queue q
                        LEFT JOIN project p ON p.project_id = q.project_id
                        LEFT JOIN complaint c ON c.complaint_id = q.complaint_id
                        WHERE (%s = 'all' OR q.review_status = %s
                               OR (%s = 'open' AND q.run_id IN (
                                     SELECT run_id FROM extraction_staging
                                     WHERE review_status = 'pending'
                                        OR (review_status = 'approved' AND promoted_on IS NULL))
                                   AND q.promoted_on IS NULL))
                        ORDER BY q.run_id DESC, q.staging_id""", (status, status, status))


class ReviewIn(BaseModel):
    action: str                         # approve | reject
    value: str | None = None            # reviewer correction
    reviewer_id: int = 3


@app.post("/api/review/{sid}")
def review(sid: int, r: ReviewIn):
    if r.action not in ("approve", "reject"):
        raise HTTPException(400, "action must be approve or reject")
    row = _404(fetch_one("SELECT * FROM extraction_staging WHERE staging_id=%s", (sid,)), "Staging row")
    if row["promoted_on"]:
        raise HTTPException(409, "already promoted to verified data")
    value = row["extracted_value"]
    note = row["validation_note"]
    if r.value is not None and r.value != value:
        value, note = r.value, f"corrected by reviewer (AI said '{row['extracted_value']}')"
    return fetch_one("""UPDATE extraction_staging SET review_status=%s, extracted_value=%s,
                        validation_note=%s, reviewed_by=%s WHERE staging_id=%s RETURNING *""",
                     ("approved" if r.action == "approve" else "rejected", value, note, r.reviewer_id, sid))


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
def ai_runs():
    return fetch_all("""SELECT r.run_id, r.task, r.model_name, r.model_version, r.status, r.started_at,
                               r.finished_at, r.error_message, r.doc_id, r.complaint_id, r.project_id,
                               p.name AS project_name,
                               (SELECT COUNT(*) FROM extraction_staging s WHERE s.run_id = r.run_id) AS fields,
                               (SELECT COUNT(*) FROM extraction_staging s WHERE s.run_id = r.run_id
                                  AND s.review_status='pending') AS pending
                        FROM ai_processing_run r LEFT JOIN project p USING (project_id)
                        ORDER BY r.run_id DESC LIMIT 100""")


# ---------------------------------------------------------------------------
# Watchlist + notifications (demo user 1)
# ---------------------------------------------------------------------------
@app.get("/api/users")
def users():
    return fetch_all("SELECT * FROM app_user ORDER BY user_id")


@app.get("/api/users/{uid}/watchlist")
def watchlist(uid: int):
    return fetch_all("""SELECT o.*, w.added_on FROM watchlist w JOIN v_project_overview o USING (project_id)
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
        rows = cur.fetchall()
        cols = [d.name for d in cur.description]
    return {"columns": cols, "rows": rows}


# ---------------------------------------------------------------------------
# Frontend
# ---------------------------------------------------------------------------
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")
