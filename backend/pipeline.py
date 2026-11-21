"""AI processing pipeline: run AI -> validate -> stage -> human review -> promote to verified tables."""
from __future__ import annotations

import json
import re
from datetime import date

from . import ai
from .db import cursor

REVIEW_THRESHOLD = 0.70        # below this an extracted value is flagged as low confidence

PROJECT_COLUMNS = {"rera_reg_no", "name", "project_type", "start_date", "promised_completion",
                   "reg_valid_upto", "total_units", "status"}
DATE_FIELDS = {"start_date", "promised_completion", "reg_valid_upto", "quarter_end", "granted_on", "valid_until"}
ENUMS = {
    "project_type": {"Residential", "Commercial", "Mixed", "Plotted"},
    "status": {"Ongoing", "Completed", "Lapsed", "Revoked", "Stalled"},
}


# ---------------------------------------------------------------------------
# Run bookkeeping (every AI call is audited in ai_processing_run)
# ---------------------------------------------------------------------------
def _start_run(cur, task: str, model: str, **refs) -> int:
    cur.execute("""INSERT INTO ai_processing_run (task, doc_id, complaint_id, project_id, model_name, model_version)
                   VALUES (%s, %s, %s, %s, %s, 'pending') RETURNING run_id""",
                (task, refs.get("doc_id"), refs.get("complaint_id"), refs.get("project_id"), model))
    return cur.fetchone()["run_id"]


def _run_ai(task: str, fn, *args, **refs) -> tuple[int, ai.AIResult]:
    """Record the run, call the AI, store raw output or the error."""
    with cursor() as cur:
        run_id = _start_run(cur, task, ai.MODEL if ai.claude_enabled() else ai.FALLBACK_NAME, **refs)
    try:
        result = fn(*args)
    except Exception as e:   # recorded for audit, then re-raised to the API caller
        with cursor() as cur:
            cur.execute("""UPDATE ai_processing_run SET status='failed', finished_at=now(), error_message=%s
                           WHERE run_id=%s""", (str(e)[:500], run_id))
        raise
    with cursor() as cur:
        cur.execute("""UPDATE ai_processing_run SET status='succeeded', finished_at=now(),
                       model_name=%s, model_version=%s, raw_output=%s WHERE run_id=%s""",
                    (result.model_name, result.model_version, json.dumps(result.data), run_id))
    return run_id, result


# ---------------------------------------------------------------------------
# Validation of extracted values
# ---------------------------------------------------------------------------
def validate(entity: str, field: str, value: str, existing: dict | None) -> tuple[str, str | None]:
    """Return (normalised value, validation note or None)."""
    v = (value or "").strip()
    if not v:
        return v, "empty value"
    if field in DATE_FIELDS:
        iso = ai.to_iso_date(v)
        if not iso:
            return v, "not a valid date"
        v = iso
    if field in ("total_units",):
        if not re.fullmatch(r"\d+", v) or int(v) <= 0:
            return v, "must be a positive whole number"
    if field == "overall_pct_done":
        try:
            if not 0 <= float(v) <= 100:
                return v, "percentage out of range"
        except ValueError:
            return v, "not a number"
    if field == "pincode" and not re.fullmatch(r"[1-9]\d{5}", v):
        return v, "invalid PIN code"
    if field in ENUMS and v.title() not in ENUMS[field]:
        return v, f"must be one of {sorted(ENUMS[field])}"
    if field in ENUMS:
        v = v.title()
    if existing and entity == "project" and field in existing and existing[field] is not None:
        if str(existing[field]) != v:
            return v, f"contradicts verified value '{existing[field]}'"
    return v, None


def _stage(cur, run_id: int, entity: str, field: str, value: str, conf: float, snippet: str, note: str | None):
    if conf < REVIEW_THRESHOLD:
        note = "; ".join(x for x in (note, f"low confidence ({conf:.2f})") if x)
    cur.execute("""INSERT INTO extraction_staging
                   (run_id, target_entity, field_name, extracted_value, confidence, source_snippet, validation_note)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (run_id, entity, field, value, max(0, min(1, conf)), snippet, note))


# ---------------------------------------------------------------------------
# 1. Document extraction
# ---------------------------------------------------------------------------
def process_document(doc_id: int) -> dict:
    with cursor() as cur:
        cur.execute("SELECT * FROM source_document WHERE doc_id=%s", (doc_id,))
        doc = cur.fetchone()
    run_id, res = _run_ai("extract_fields", ai.extract_fields, doc["content_text"], doc_id=doc_id,
                          project_id=doc["project_id"])
    data = res.data
    staged = 0
    with cursor() as cur:
        rera_no = data.get("project", {}).get("rera_reg_no", {}).get("value", "").strip()
        existing = None
        if doc["project_id"]:
            cur.execute("SELECT * FROM project WHERE project_id=%s", (doc["project_id"],))
            existing = cur.fetchone()
        elif rera_no:
            cur.execute("SELECT * FROM project WHERE rera_reg_no=%s", (rera_no,))
            existing = cur.fetchone()
            if existing:   # link the document to the matched project
                cur.execute("UPDATE source_document SET project_id=%s WHERE doc_id=%s", (existing["project_id"], doc_id))
                cur.execute("UPDATE ai_processing_run SET project_id=%s WHERE run_id=%s", (existing["project_id"], run_id))
        if existing:
            existing = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in existing.items()}

        for entity in ("project", "promoter", "location", "quarterly_update"):
            for field, f in (data.get(entity) or {}).items():
                if not f or not str(f.get("value", "")).strip():
                    continue
                val, note = validate(entity, field, str(f["value"]), existing)
                _stage(cur, run_id, entity, field, val, float(f.get("confidence", 0)), f.get("snippet", ""), note)
                staged += 1
        for a in data.get("approvals") or []:
            if not a.get("approval_type"):
                continue
            payload = {k: a.get(k, "") for k in ("status", "granted_on", "valid_until")}
            notes = []
            for k in ("granted_on", "valid_until"):
                if payload[k]:
                    iso = ai.to_iso_date(payload[k])
                    payload[k] = iso or payload[k]
                    if not iso:
                        notes.append(f"{k} not a valid date")
            if payload["status"] not in ("Not Applied", "Applied", "Granted", "Rejected", "Expired"):
                notes.append("unknown approval status")
            cur.execute("SELECT name FROM approval_type WHERE name ILIKE %s", (f"%{a['approval_type']}%",))
            match = cur.fetchone()
            if not match:
                notes.append("approval type not in master list")
            _stage(cur, run_id, "project_approval", match["name"] if match else a["approval_type"],
                   json.dumps(payload), float(a.get("confidence", 0)), a.get("snippet", ""),
                   "; ".join(notes) or None)
            staged += 1
    return {"run_id": run_id, "model": res.model_name, "staged_fields": staged,
            "matched_project_id": existing["project_id"] if existing else None}


# ---------------------------------------------------------------------------
# 2. Complaint classification
# ---------------------------------------------------------------------------
def classify(complaint_id: int) -> dict:
    with cursor() as cur:
        cur.execute("SELECT * FROM complaint WHERE complaint_id=%s", (complaint_id,))
        c = cur.fetchone()
        cur.execute("SELECT * FROM complaint_category ORDER BY category_id")
        cats = cur.fetchall()
    run_id, res = _run_ai("classify_complaint", ai.classify_complaint, c["description"], cats,
                          complaint_id=complaint_id, project_id=c["project_id"])
    d = res.data
    known = {x["name"] for x in cats}
    note = None if d["category"] in known else "category not in master list"
    with cursor() as cur:
        _stage(cur, run_id, "complaint", "category", d["category"], float(d.get("confidence", 0)),
               d.get("rationale", ""), note)
        _stage(cur, run_id, "complaint", "ai_severity", d.get("severity", ""), float(d.get("confidence", 0)),
               d.get("rationale", ""), "informational: severity is not stored as verified data")
    return {"run_id": run_id, "model": res.model_name, **d}


# ---------------------------------------------------------------------------
# 3. Risk summary (grounded only in verified data + rule-based flags)
# ---------------------------------------------------------------------------
def build_context(project_id: int) -> dict:
    with cursor() as cur:
        cur.execute("SELECT * FROM v_project_overview WHERE project_id=%s", (project_id,))
        project = cur.fetchone()
        cur.execute("SELECT * FROM v_latest_score WHERE project_id=%s", (project_id,))
        score = cur.fetchone()
        cur.execute("SELECT flag_type, severity, detail FROM red_flag WHERE score_id=%s", (score["score_id"],))
        flags = cur.fetchall()
        cur.execute("""SELECT quarter_end, filed_on, overall_pct_done, expected_completion, is_late
                       FROM quarterly_update WHERE project_id=%s ORDER BY quarter_end DESC LIMIT 1""", (project_id,))
        qpr = cur.fetchone()
        cur.execute("""SELECT COALESCE(cc.name,'Unclassified') AS category, c.status, COUNT(*) AS n
                       FROM complaint c LEFT JOIN complaint_category cc USING (category_id)
                       WHERE c.project_id=%s GROUP BY 1,2 ORDER BY 3 DESC""", (project_id,))
        complaints = cur.fetchall()
        cur.execute("SELECT * FROM v_builder_track_record WHERE promoter_id=%s", (project["promoter_id"],))
        builder = cur.fetchone()
        cur.execute("""SELECT total_score, computed_on::date AS on FROM health_score
                       WHERE project_id=%s ORDER BY computed_on DESC LIMIT 6""", (project_id,))
        trend = cur.fetchall()
    return {"project": project, "score": score, "red_flags": flags, "latest_qpr": qpr,
            "complaints_by_category": complaints, "builder_track_record": builder, "recent_score_trend": trend}


def summarise(project_id: int) -> dict:
    ctx = json.loads(json.dumps(build_context(project_id), default=str))
    run_id, res = _run_ai("risk_summary", ai.risk_summary, ctx, project_id=project_id)
    valid_flags = {f["flag_type"] for f in ctx["red_flags"]}
    res.data["key_risks"] = [r for r in res.data.get("key_risks", []) if r.get("flag_type") in valid_flags]
    with cursor() as cur:
        cur.execute("""INSERT INTO ai_summary (project_id, score_id, run_id, summary_text)
                       VALUES (%s,%s,%s,%s) RETURNING summary_id, created_on""",
                    (project_id, ctx["score"]["score_id"], run_id, json.dumps(res.data)))
        row = cur.fetchone()
    return {"summary_id": row["summary_id"], "created_on": row["created_on"], "run_id": run_id,
            "model": res.model_name, **res.data}


# ---------------------------------------------------------------------------
# 4. Promotion of approved staging rows into verified tables
# ---------------------------------------------------------------------------
class PromotionError(ValueError):
    pass


def promote_run(run_id: int, reviewer_id: int | None) -> dict:
    with cursor() as cur:
        cur.execute("""SELECT r.*, d.project_id AS doc_project FROM ai_processing_run r
                       LEFT JOIN source_document d ON d.doc_id = r.doc_id WHERE r.run_id=%s""", (run_id,))
        run = cur.fetchone()
        if not run:
            raise PromotionError("run not found")
        cur.execute("""SELECT * FROM extraction_staging WHERE run_id=%s AND review_status='approved'
                       AND promoted_on IS NULL""", (run_id,))
        rows = cur.fetchall()
        if not rows:
            raise PromotionError("no approved, unpromoted fields in this run")
        by = {}
        for r in rows:
            by.setdefault(r["target_entity"], {})[r["field_name"]] = r["extracted_value"]
        changes: list[str] = []

        if run["task"] == "classify_complaint":
            cat = by.get("complaint", {}).get("category")
            if not cat:
                raise PromotionError("approve the 'category' field to promote")
            cur.execute("UPDATE complaint SET category_id=(SELECT category_id FROM complaint_category WHERE name=%s) "
                        "WHERE complaint_id=%s", (cat, run["complaint_id"]))
            changes.append(f"complaint {run['complaint_id']} classified as {cat}")
            project_id = run["project_id"]
        else:
            project_id = run["project_id"] or run["doc_project"]
            pf = by.get("project", {})
            if not project_id and pf.get("rera_reg_no"):
                cur.execute("SELECT project_id FROM project WHERE rera_reg_no=%s", (pf["rera_reg_no"],))
                hit = cur.fetchone()
                project_id = hit["project_id"] if hit else None
            if project_id:
                for col, val in pf.items():
                    if col in PROJECT_COLUMNS:
                        cur.execute(f"UPDATE project SET {col}=%s WHERE project_id=%s", (val, project_id))
                        changes.append(f"project.{col} = {val}")
            else:
                project_id = _create_project(cur, pf, by.get("promoter", {}), by.get("location", {}))
                changes.append(f"created project {project_id}")
            cur.execute("UPDATE source_document SET project_id=%s WHERE doc_id=%s AND project_id IS NULL",
                        (project_id, run["doc_id"]))

            for type_name, payload in by.get("project_approval", {}).items():
                p = json.loads(payload)
                cur.execute("SELECT type_id FROM approval_type WHERE name=%s", (type_name,))
                t = cur.fetchone()
                if not t:
                    raise PromotionError(f"unknown approval type '{type_name}' - reject it instead")
                cur.execute("""INSERT INTO project_approval (project_id, type_id, status, granted_on, valid_until)
                               VALUES (%s,%s,%s,%s,%s)
                               ON CONFLICT (project_id, type_id) DO UPDATE
                               SET status=EXCLUDED.status, granted_on=EXCLUDED.granted_on,
                                   valid_until=EXCLUDED.valid_until""",
                            (project_id, t["type_id"], p.get("status") or "Applied",
                             p.get("granted_on") or None, p.get("valid_until") or None))
                changes.append(f"approval {type_name} = {p.get('status')}")

            qf = by.get("quarterly_update", {})
            if qf.get("quarter_end") and qf.get("overall_pct_done"):
                cur.execute("""INSERT INTO quarterly_update (project_id, quarter_end, due_date, filed_on, overall_pct_done)
                               VALUES (%s, %s, %s::date + 15, CURRENT_DATE, %s)
                               ON CONFLICT (project_id, quarter_end) DO UPDATE
                               SET overall_pct_done = EXCLUDED.overall_pct_done""",
                            (project_id, qf["quarter_end"], qf["quarter_end"], qf["overall_pct_done"]))
                changes.append(f"QPR {qf['quarter_end']} progress {qf['overall_pct_done']}%")

        cur.execute("UPDATE extraction_staging SET promoted_on=now(), reviewed_by=COALESCE(reviewed_by,%s) "
                    "WHERE run_id=%s AND review_status='approved' AND promoted_on IS NULL", (reviewer_id, run_id))
        cur.execute("SELECT compute_health_score(%s) AS score_id", (project_id,))
        score_id = cur.fetchone()["score_id"]
    return {"project_id": project_id, "changes": changes, "new_score_id": score_id}


def _create_project(cur, pf: dict, prf: dict, lf: dict) -> int:
    need = {"project": ["rera_reg_no", "name", "project_type", "start_date", "promised_completion", "total_units"],
            "promoter": ["name"], "location": ["state", "district", "locality", "pincode"]}
    have = {"project": pf, "promoter": prf, "location": lf}
    missing = [f"{e}.{f}" for e, fs in need.items() for f in fs if not have[e].get(f)]
    if missing:
        raise PromotionError("cannot create a new project; approve these fields first: " + ", ".join(missing))
    cur.execute("SELECT promoter_id FROM promoter WHERE lower(name)=lower(%s) OR cin_llpin=%s",
                (prf["name"], prf.get("cin_llpin")))
    pr = cur.fetchone()
    if pr:
        promoter_id = pr["promoter_id"]
    else:
        cur.execute("INSERT INTO promoter (name, entity_type, cin_llpin) VALUES (%s,'Company',%s) RETURNING promoter_id",
                    (prf["name"], prf.get("cin_llpin")))
        promoter_id = cur.fetchone()["promoter_id"]
    cur.execute("""INSERT INTO location (state, district, locality, pincode) VALUES (%s,%s,%s,%s)
                   ON CONFLICT (state, district, locality, pincode) DO UPDATE SET state=EXCLUDED.state
                   RETURNING location_id""", (lf["state"], lf["district"], lf["locality"], lf["pincode"]))
    location_id = cur.fetchone()["location_id"]
    cur.execute("""INSERT INTO project (rera_reg_no, name, project_type, status, start_date, promised_completion,
                                        reg_valid_upto, total_units, location_id, promoter_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING project_id""",
                (pf["rera_reg_no"], pf["name"], pf["project_type"], pf.get("status") or "Ongoing",
                 pf["start_date"], pf["promised_completion"], pf.get("reg_valid_upto") or pf["promised_completion"],
                 pf["total_units"], location_id, promoter_id))
    return cur.fetchone()["project_id"]
