"""Smoke test of the API against the live database (docker compose up + python -m etl first).

Run:  python -m tests.test_api
AI runs in offline mode here, so it costs nothing. The test complaint and watchlist entry are removed
at the end; the audited AI runs and the extra score-history rows it creates stay (they are logs).
"""
import os

os.environ["RERA_AI_MODE"] = "offline"

from fastapi.testclient import TestClient  # noqa: E402

from backend.db import fetch_one  # noqa: E402
from backend.main import app  # noqa: E402

c = TestClient(app)


def ok(r, code=200):
    assert r.status_code == code, (r.request.url, r.status_code, r.text[:300])
    return r.json()


def main():
    s = ok(c.get("/api/stats"))
    assert s["totals"]["projects"] > 0 and s["bands"] and s["by_district"]
    assert ok(c.get("/api/districts"))

    page = ok(c.get("/api/projects", params={"scored": True, "sort": "score_asc", "limit": 5}))
    assert page["total"] > 0 and len(page["rows"]) == 5
    assert page["rows"][0]["total_score"] <= page["rows"][-1]["total_score"]
    found = ok(c.get("/api/projects", params={"q": page["rows"][0]["name"][:6]}))
    assert found["total"] >= 1
    assert ok(c.get("/api/projects", params={"ml_band": "High", "limit": 3}))["rows"]
    counts = {r["status"]: r["n"] for r in ok(c.get("/api/projects/status-counts"))}
    assert counts.get("Ongoing", 0) > 0
    gone = ok(c.get("/api/projects", params={"status": "Withdrawn,Revoked", "sort": "newest", "limit": 50}))
    assert gone["total"] == counts.get("Withdrawn", 0) + counts.get("Revoked", 0)
    assert {r["status"] for r in gone["rows"]} <= {"Withdrawn", "Revoked"}
    dates = [r["approved_on"] for r in gone["rows"] if r["approved_on"]]
    assert dates == sorted(dates, reverse=True)
    district = ok(c.get("/api/projects", params={"district": "Mysore", "limit": 1}))
    assert district["total"] > 0 and district["rows"][0]["district"] == "Mysore"

    full = fetch_one("""SELECT p.project_id FROM project p JOIN v_ml_risk USING (project_id)
                        WHERE detail_level='full' AND EXISTS (SELECT 1 FROM quarterly_update q
                        WHERE q.project_id=p.project_id) LIMIT 1""")["project_id"]
    index_only = fetch_one("SELECT project_id FROM project WHERE detail_level='index' LIMIT 1")["project_id"]
    d = ok(c.get(f"/api/projects/{full}"))
    assert d["score"] and d["flags"] is not None and d["ml"]["factors"] and d["qpr"]
    assert d["builder"]["total_projects"] >= 1 and float(d["ml_model"]["cv_auc"]) > 0.5
    di = ok(c.get(f"/api/projects/{index_only}"))
    assert di["score"] is None and di["ml"] is not None
    ok(c.get("/api/projects/999999999"), 404)
    assert ok(c.get(f"/api/projects/{full}/portal-record"))["details"]
    ok(c.post(f"/api/projects/{index_only}/score"), 409)
    assert ok(c.post(f"/api/projects/{full}/score"))["total_score"] is not None
    summ = ok(c.post(f"/api/projects/{index_only}/summary"))          # works without a rule score
    assert summ["model"] == "rule-based-fallback" and summ["summary"]
    assert ok(c.post(f"/api/projects/{full}/ask", json={"question": "Is it late?"}))["can_answer"] is False

    other = ok(c.get("/api/projects", params={"scored": True, "limit": 2}))["rows"]
    assert len(ok(c.get("/api/compare", params={"ids": f"{other[0]['project_id']},{other[1]['project_id']}"}))
               ["projects"]) == 2

    b = ok(c.get("/api/builders", params={"sort": "complaints", "limit": 3}))
    assert b["total"] > 0
    bd = ok(c.get(f"/api/builders/{b['rows'][0]['promoter_id']}"))
    assert bd["projects"] and bd["complaints_by_category"]

    assert ok(c.get("/api/score-models")) and ok(c.get("/api/ml/models"))
    ok(c.get("/api/ml/disagreements"))
    assert ok(c.get("/api/complaint-categories"))
    ok(c.get("/api/review", params={"status": "pending", "limit": 5}))
    ok(c.get("/api/ai/runs"))
    ok(c.get("/api/documents"))
    assert "projects" in ok(c.get("/api/activity/trending"))

    for q in ok(c.get("/api/sql")):
        ok(c.get(f"/api/sql/{q['key']}"))

    # take part: watch + file a complaint (cleaned up afterwards)
    ok(c.post(f"/api/users/1/watchlist/{full}"))
    assert any(w["project_id"] == full for w in ok(c.get("/api/users/1/watchlist")))
    ok(c.delete(f"/api/users/1/watchlist/{full}"))
    cmp = ok(c.post("/api/complaints", json={"project_id": full,
                                             "description": "Possession delayed by two years, no refund offered."}))
    try:
        row = fetch_one("SELECT data_origin, promoter_id FROM complaint WHERE complaint_id=%s", (cmp["complaint_id"],))
        assert row["data_origin"] == "user" and row["promoter_id"] and cmp["classification"]["category"]
    finally:
        fetch_one("DELETE FROM ai_processing_run WHERE complaint_id=%s RETURNING 1", (cmp["complaint_id"],))
        fetch_one("DELETE FROM complaint WHERE complaint_id=%s RETURNING 1", (cmp["complaint_id"],))
        fetch_one("SELECT compute_health_score(%s)", (full,))
    print("API smoke test passed")


if __name__ == "__main__":
    main()
