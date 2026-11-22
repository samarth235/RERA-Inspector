"""Load parsed K-RERA data (Mongo rera_raw) into PostgreSQL + the Mongo `projects` document store.

Run:  python -m etl            (rebuilds the rera schema, loads, scores)

Design
  * Rebuild, not upsert: 01/02/03 SQL are re-run, so a load is deterministic and repeatable.
  * One transaction for the whole load; auto-rescore triggers are switched off and every
    full-detail project is scored once at the end.
  * Rows the portal gets wrong (e.g. completion before start) are not forced in: they are
    written to Mongo `etl_rejects` with the reason, and the constraint stays strict.
"""
from __future__ import annotations

import gzip
import os
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime
from pathlib import Path

import psycopg2

from etl import parse as P
from scraper.krera import db as mongo

ROOT = Path(__file__).resolve().parent.parent
DSN = os.getenv("DATABASE_URL", "postgresql://rera:rera@localhost:5432/rera_inspector")
TODAY = date.today()

TYPE_MAP = {"residential/group housing": "Residential", "plotted development": "Plotted",
            "commercial": "Commercial", "mixed development": "Mixed"}
KEEP_STATUS = {"APPROVED", "WITHDRAWN", "REVOKED", "TRANSFERED"}


# ------------------------------------------------------------------ helpers
def name_key(s: str | None) -> str:
    s = (s or "").upper()
    s = re.sub(r"^\s*M\s*/\s*S\.?\s*", "", s)
    s = re.sub(r"\bPRIVATE\b", "PVT", s)
    s = re.sub(r"\bLIMITED\b", "LTD", s)
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def entity_type(t: str | None) -> str | None:
    t = (t or "").lower()
    for k, v in (("llp", "LLP"), ("limited liability", "LLP"), ("company", "Company"),
                 ("partnership", "Partnership"), ("proprietor", "Proprietorship"),
                 ("individual", "Individual"), ("society", "Society"), ("trust", "Society"),
                 ("board", "Government"), ("authority", "Government"), ("corporation", "Government")):
        if k in t:
            return v
    return "Other" if t else None


def pan_ok(p: str | None) -> str | None:
    return p if p and re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", p) else None


def pin_ok(p: str | None) -> str | None:
    m = re.search(r"\b([1-9][0-9]{5})\b", p or "")
    return m[1] if m else None


def complaint_status(portal: str | None) -> str:
    s = (portal or "").upper()
    if "WITHDRAW" in s:
        return "Withdrawn"
    if "DISMISS" in s or "REJECT" in s or "CLOSED" in s:
        return "Dismissed"
    if "DISPOSED" in s:
        return "Resolved"
    if any(w in s for w in ("POSTED", "ENQUIRY", "HEARING")):
        return "Hearing"
    return "Open"


def date_from_cmp(no: str) -> date | None:
    """CMP/201114/0007056 -> 2020-11-14."""
    m = re.match(r"CMP/(\d{2})(\d{2})(\d{2})/", no or "")
    try:
        return date(2000 + int(m[1]), int(m[2]), int(m[3])) if m else None
    except ValueError:
        return None


def _parse_gz(blob: bytes) -> dict | None:
    html = gzip.decompress(blob).decode("utf-8", "replace")
    return P.parse_details(html) if len(html) > 2000 else None   # tiny = empty portal page


def bson(o):
    """dates -> datetimes for Mongo."""
    if isinstance(o, dict):
        return {k: bson(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [bson(v) for v in o]
    if isinstance(o, date) and not isinstance(o, datetime):
        return datetime(o.year, o.month, o.day)
    return o


# ------------------------------------------------------------------ loader
class Loader:
    def __init__(self):
        self.m = mongo()
        self.conn = psycopg2.connect(DSN)
        self.cur = self.conn.cursor()
        self.stats = Counter()
        self.rejects: list[dict] = []
        self.promoter_by_pan: dict[str, int] = {}
        self.promoter_by_key: dict[str, int] = {}
        self.location_ids: dict[tuple, int] = {}
        self.work_items: dict[str, int] = {}
        self.approval_types: dict[str, int] = {}
        self.projects_by_promoter: dict[int, dict[str, int]] = {}
        self.project_by_name: dict[str, list[int]] = {}
        self._created: list[tuple[dict, object]] = []   # cache entries made inside the open savepoint

    def remember(self, cache: dict, key, value):
        cache[key] = value
        self._created.append((cache, key))
        return value

    def savepoint(self, name):
        self._created.clear()
        self.cur.execute(f"SAVEPOINT {name}")

    def release(self, name):
        self._created.clear()
        self.cur.execute(f"RELEASE SAVEPOINT {name}")

    def rollback(self, name):
        # rows inserted since the savepoint are gone, so their cached ids must go too
        for cache, key in reversed(self._created):
            cache.pop(key, None)
        self._created.clear()
        self.cur.execute(f"ROLLBACK TO SAVEPOINT {name}")

    def q(self, sql, args=None):
        self.cur.execute(sql, args)
        return self.cur.fetchone() if self.cur.description else None

    def reject(self, kind, key, reason, row=None):
        self.stats[f"reject_{kind}"] += 1
        self.rejects.append({"kind": kind, "key": key, "reason": reason, "row": bson(row or {}),
                             "at": datetime.now()})

    # ---- schema
    def rebuild_schema(self):
        for f in ("01_schema.sql", "02_logic.sql", "03_reference.sql", "04_ml.sql"):
            self.cur.execute((ROOT / "db" / f).read_text(encoding="utf-8"))
        self.cur.execute("SET search_path TO rera, public; SET rera.auto_score = 'off'")

    # ---- inputs
    def read_inputs(self):
        self.index = [P.parse_index_row(r) for r in self.m.project_index.find()]
        docs = list(self.m.raw_pages.find({"kind": "details"}, {"key": 1, "html_gz": 1}))
        # lxml parsing of ~1MB pages is the slow part; ETL_WORKERS caps processes (RAM) on small machines
        workers = int(os.environ["ETL_WORKERS"]) if os.getenv("ETL_WORKERS") else None
        with ProcessPoolExecutor(max_workers=workers) as ex:
            parsed = ex.map(_parse_gz, [d["html_gz"] for d in docs], chunksize=8)
            self.details = {d["key"]: x for d, x in zip(docs, parsed) if x}
        completed = self._list("completed", "REGISTRATION NO")
        self.completion_applied = {P.clean(r["REGISTRATION NO"]): P.to_date(r.get("Applied for Completion"))
                                   for r in completed}
        self.lokadalat = self._list("lokadalat", "COMPLAINT NO")
        print(f"inputs: {len(self.index)} index rows, {len(self.details)} detail pages, "
              f"{len(completed)} completed, {len(self.lokadalat)} lok-adalat orders")

    def _list(self, kind, col):
        doc = self.m.raw_pages.find_one({"_id": f"{kind}:all"})
        return P.parse_list_table(gzip.decompress(doc["html_gz"]).decode("utf-8", "replace"), col) if doc else []

    # ---- dimension rows
    def promoter(self, name, det: dict | None) -> int:
        key = name_key(name)
        pan = pan_ok((det or {}).get("pan"))
        if pan and pan in self.promoter_by_pan:
            pid = self.promoter_by_pan[pan]
        elif not pan and key in self.promoter_by_key:
            return self.promoter_by_key[key]
        else:
            d = det or {}
            pid = self.q("""INSERT INTO promoter (name, entity_type, pan, cin_llpin, name_key, street, city, pincode)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING promoter_id""",
                         ((d.get("name") or name)[:250], entity_type(d.get("type")), pan,
                          (d.get("cin") or None) and d["cin"][:60], key, d.get("address"),
                          d.get("district"), pin_ok(d.get("pincode"))))[0]
            self.stats["promoters"] += 1
            if pan:
                self.remember(self.promoter_by_pan, pan, pid)
        for k in {key, name_key((det or {}).get("name"))} - {""}:
            if k not in self.promoter_by_key:
                self.remember(self.promoter_by_key, k, pid)
        return pid

    def location(self, district, taluk) -> int:
        k = (re.sub(r"\s+", " ", district or "Unknown").strip(), (taluk or "Unknown").strip().title())
        if k not in self.location_ids:
            self.remember(self.location_ids, k,
                          self.q("INSERT INTO location (district, taluk) VALUES (%s,%s) RETURNING location_id", k)[0])
        return self.location_ids[k]

    def work_item(self, name, category) -> int:
        if name not in self.work_items:
            self.remember(self.work_items, name, self.q("""INSERT INTO work_item (name, category) VALUES (%s,%s)
                ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING item_id""", (name, category))[0])
        return self.work_items[name]

    def approval_type(self, name) -> int:
        name = name[:150]
        if name not in self.approval_types:
            self.remember(self.approval_types, name, self.q("""INSERT INTO approval_type (name, issuing_authority, is_mandatory)
                VALUES (%s, 'As listed in project QPR', TRUE)
                ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING type_id""", (name,))[0])
        return self.approval_types[name]

    # ---- projects
    def load_projects(self):
        # full-detail projects first so their PAN anchors promoter de-duplication
        rows = sorted(self.index, key=lambda r: r["internal_id"] not in self.details)
        for r in rows:
            if r["portal_status"] not in KEEP_STATUS or not r["reg_no"]:
                self.stats["skip_not_registered"] += 1
                continue
            if re.search(r"\b(dummy|test project)\b", r["status_reason"] or "", re.I):
                self.stats["skip_dummy"] += 1
                continue
            det = self.details.get(r["internal_id"])
            self.savepoint("p")
            try:
                self._project(r, det)
                self.release("p")
            except psycopg2.Error as e:
                self.rollback("p")
                self.reject("project", r["ack_no"], e.pgerror or str(e), r)

    def _project(self, r, det):
        pj = (det or {}).get("project", {})
        reg_row = next((e["dates"] for e in (det or {}).get("extension_rows", [])
                        if e["kind"].lower().startswith("at the time")), [])
        promised = r["original_completion"] or (reg_row[1] if len(reg_row) > 1 else None) \
            or pj.get("proposed_completion") or r["proposed_completion"]
        ext_news = [e[2] for e in r["extensions"]]
        valid = max([d for d in [promised, r["proposed_completion"], pj.get("proposed_completion"), *ext_news] if d],
                    default=None)
        if not (promised and valid):
            raise psycopg2.DataError("missing completion date")
        # real start date only comes from the details page; for index-only rows the approval date
        # stands in, unless the project was registered after its promised completion (then unknown)
        start = pj.get("start_date") or r["approved_on"] or r["applied_on"]
        if not det and start and start >= promised:
            start = None
            self.stats["index_registered_after_promise"] += 1
        status = {"WITHDRAWN": "Withdrawn", "REVOKED": "Revoked", "TRANSFERED": "Transferred"}.get(r["portal_status"])
        done_on = self.completion_applied.get(r["reg_no"])
        if not status:
            status = "Completed" if done_on else ("Lapsed" if valid < TODAY else "Ongoing")
        units = sum(i["units"] or 0 for i in (det or {}).get("inventory", [])) or None
        ptype = TYPE_MAP.get((r["portal_type"] or pj.get("type") or "").lower(), "Residential")
        pid = self.promoter(r["promoter"] or "Unknown", (det or {}).get("promoter"))
        loc = self.location(r["district"] or pj.get("district"), r["taluk"] or pj.get("taluk"))

        project_id = self.q("""
            INSERT INTO project (rera_reg_no, application_no, portal_id, name, project_type, status, status_reason,
                start_date, approved_on, promised_completion, reg_valid_upto, completion_applied_on, total_units,
                est_cost, land_area_sqm, address, pincode, approving_authority, detail_level, data_origin,
                location_id, promoter_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'scraped',%s,%s)
            RETURNING project_id""",
            (r["reg_no"], r["ack_no"], r["internal_id"], (r["name"] or pj.get("name") or "Unnamed")[:250], ptype,
             status, r["status_reason"], start, r["approved_on"], promised, valid, done_on, units,
             pj.get("total_cost") or pj.get("est_construction_cost"), pj.get("land_area_sqm"), pj.get("address"),
             pin_ok(pj.get("pincode")), (pj.get("approving_authority") or None) and pj["approving_authority"][:200],
             "full" if det else "index", loc, pid))[0]
        self.stats[f"projects_{'full' if det else 'index'}"] += 1
        self._extensions(project_id, r, det)
        if det:
            self._details(project_id, pid, det)
        # registered only once the project row is safely in (no rollback can undo these)
        nk = name_key(r["name"])
        self.projects_by_promoter.setdefault(pid, {})[nk] = project_id
        self.project_by_name.setdefault(nk, []).append(project_id)

    def _extensions(self, project_id, r, det):
        approved = (det or {}).get("extension", {}).get("approved_on")
        last = max((e[2] for e in r["extensions"]), default=None)
        seen = set()
        for kind, old, new in r["extensions"]:
            if not old or not new or new <= old or new in seen:
                continue
            seen.add(new)
            scraped = bool(approved and new == last)
            self.cur.execute("""INSERT INTO reg_extension (project_id, new_valid_upto, old_valid_upto, reason,
                                granted_on, data_origin) VALUES (%s,%s,%s,%s,%s,%s)""",
                             (project_id, new, old, kind, approved if scraped else old,
                              "scraped" if scraped else "derived"))
            self.stats["extensions"] += 1

    def _details(self, project_id, promoter_id, det):
        e = det["escrow"]
        if e.get("bank"):
            ifsc = (e.get("ifsc") or "").upper().strip()
            self.cur.execute("""INSERT INTO escrow_account (project_id, bank_name, branch, ifsc)
                                VALUES (%s,%s,%s,%s)""",
                             (project_id, e["bank"][:100], (e.get("branch") or "")[:100] or None,
                              ifsc if re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", ifsc) else None))
        carpet = {i["unit_type"]: i.get("carpet_sqm") for i in det["inventory"]}
        seen_q = set()
        for qp in det["qprs"]:
            if qp["pct_done"] is None or qp["quarter_end"] in seen_q:
                continue
            seen_q.add(qp["quarter_end"])
            self._qpr(project_id, qp, det, carpet)
        if det["qprs"]:
            latest = det["qprs"][-1]
            for n in latest["nocs"]:
                if not n["applicable"] or not n["name"]:
                    continue
                st = {"approved": "Granted", "applied": "Applied"}.get((n["status"] or "").lower(), "Not Applied")
                self.cur.execute("""INSERT INTO project_approval (project_id, type_id, status, applied_on, granted_on,
                                    data_origin) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                                 (project_id, self.approval_type(n["name"]), st, n["applied_on"],
                                  (n["applied_on"] or latest["quarter_end"]) if st == "Granted" else None,
                                  "derived" if st == "Granted" else "scraped"))
                self.stats["approvals"] += 1
            if (b := latest["cost"].get("borrowed")) and b > 0:
                self.cur.execute("""INSERT INTO borrowing (project_id, lender_name, amount_borrowed, outstanding_amount,
                                    data_origin) VALUES (%s, 'Disclosed in QPR (lender not named)', %s, %s, 'derived')""",
                                 (project_id, b, b))
        for c in det["complaints_project"]:
            self.complaint(c, project_id, promoter_id, 1.0)
        for c in det["complaints_promoter"]:
            pj = self.projects_by_promoter.get(promoter_id, {}).get(name_key(c["project_name"]))
            self.complaint(c, pj, promoter_id, 1.0 if pj else None)

    def _qpr(self, project_id, qp, det, carpet):
        qe = qp["quarter_end"]
        self.cur.execute("""INSERT INTO quarterly_update (project_id, quarter_end, due_date, filed_on, overall_pct_done,
                            litigation_disclosed) VALUES (%s,%s,%s,%s,%s,%s)""",
                         (project_id, qe, P.qpr_due(qe), qp["filed_on"], min(100, max(0, qp["pct_done"])),
                          qp["litigation"]))
        self.stats["qprs"] += 1
        c = qp["cost"]
        est = c.get("estimated") or det["project"].get("est_construction_cost")
        if est and qp["amount_withdrawn"] is not None:
            inc = c.get("incurred") or 0
            if inc < 0 or qp["amount_withdrawn"] < 0:     # portal data error: drop this row, keep the project
                self.reject("qpr_finance", f"{project_id}:{qe}", "negative cost incurred or withdrawal", qp["cost"])
            else:
                self.cur.execute("""INSERT INTO financial_progress (project_id, quarter_end, est_total_cost, cost_incurred,
                                amount_collected, amount_withdrawn, amount_borrowed, balance_to_complete)
                                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                             (project_id, qe, est, inc, qp["advance_collected"], qp["amount_withdrawn"],
                              c.get("borrowed") if (c.get("borrowed") or 0) >= 0 else None, max(0, est - inc)))
        for i in qp["inventory"]:
            if i["units"] <= 0:
                continue
            self.cur.execute("""INSERT INTO inventory_snapshot (project_id, quarter_end, unit_type, carpet_area_sqm,
                                sanctioned_units, booked_units) VALUES (%s,%s,%s,%s,%s,%s)""",
                             (project_id, qe, i["unit_type"], carpet.get(i["unit_type"]) or None,
                              i["units"], min(i["booked"], i["units"])))
        seen = set()
        for w in qp["work"]:
            iid = self.work_item(w["item"], w["category"])
            if iid in seen or w["pct"] is None:
                continue
            seen.add(iid)
            self.cur.execute("""INSERT INTO work_progress (project_id, quarter_end, item_id, pct_done,
                                expected_completion, actual_completion) VALUES (%s,%s,%s,%s,%s,%s)""",
                             (project_id, qe, iid, min(100, max(0, w["pct"])), w["est_to"], w["actual_to"]))

    # ---- complaints
    def complaint(self, c, project_id, promoter_id, conf):
        no = (c.get("complaint_no") or "").strip()[:40]
        filed = c.get("filed_on") or date_from_cmp(no)
        if not no or not filed:
            return self.reject("complaint", no or "?", "no complaint number or filing date", c)
        self.cur.execute("SAVEPOINT c")
        try:
            self.cur.execute("""
                INSERT INTO complaint (complaint_no, project_id, promoter_id, respondent_name, match_confidence,
                    portal_status, data_origin, description, filed_on, status)
                VALUES (%s,%s,%s,%s,%s,%s,'scraped',%s,%s,%s)
                ON CONFLICT (complaint_no) DO UPDATE SET
                    project_id = COALESCE(complaint.project_id, EXCLUDED.project_id),
                    match_confidence = COALESCE(complaint.match_confidence, EXCLUDED.match_confidence)""",
                (no, project_id, promoter_id, c.get("project_name"), conf if project_id else None,
                 (c.get("status") or "")[:60] or None, c.get("subject") or "Subject not published", filed,
                 complaint_status(c.get("status"))))
            self.cur.execute("RELEASE SAVEPOINT c")
            self.stats["complaints"] += 1
        except psycopg2.Error as e:
            self.cur.execute("ROLLBACK TO SAVEPOINT c")
            self.reject("complaint", no, e.pgerror or str(e), c)

    def load_lokadalat(self):
        """Lok Adalat orders: enrich known complaints, add the rest (exact-name match only;
        fuzzy matching of respondents is the 'finder' model, phase 5)."""
        for r in self.lokadalat:
            no = P.clean(r.get("COMPLAINT NO"))
            if not no:
                continue
            filed = P.to_date(r.get("COMPLAINT DATE")) or date_from_cmp(no)
            ordered = P.to_date(r.get("ORDER DATE"))
            resp = P.clean(r.get("RESPONDENT NAME"))
            cands = self.project_by_name.get(name_key(resp), [])
            pid = cands[0] if len(cands) == 1 else None
            if not filed:
                self.reject("lokadalat", no, "no filing date", r)
                continue
            self.cur.execute("SAVEPOINT l")
            try:
                self.cur.execute("""
                    INSERT INTO complaint (complaint_no, project_id, respondent_name, match_confidence, portal_status,
                        data_origin, description, relief_sought, filed_on, status, outcome, resolved_on)
                    VALUES (%s,%s,%s,%s,'LOK ADALAT','scraped',%s,%s,%s,'Resolved',%s,%s)
                    ON CONFLICT (complaint_no) DO UPDATE SET
                        relief_sought = EXCLUDED.relief_sought, outcome = EXCLUDED.outcome,
                        resolved_on = EXCLUDED.resolved_on, status = 'Resolved'""",
                    (no, pid, resp, 0.9 if pid else None, P.clean(r.get("RELIEF SOUGHT")) or "Not published",
                     P.clean(r.get("RELIEF SOUGHT")), filed, P.clean(r.get("NATURE OF DISPOSAL")),
                     ordered if ordered and ordered >= filed else None))
                self.cur.execute("RELEASE SAVEPOINT l")
                self.stats["lokadalat"] += 1
            except psycopg2.Error as e:
                self.cur.execute("ROLLBACK TO SAVEPOINT l")
                self.reject("lokadalat", no, e.pgerror or str(e), r)

    # ---- derived promoter experience
    def promoter_experience(self):
        self.cur.execute("""
            UPDATE promoter pr SET exp_years_post_rera = x.yrs, exp_years_total = GREATEST(pr.exp_years_total, x.yrs)
            FROM (SELECT promoter_id,
                         LEAST(20, EXTRACT(YEAR FROM age(CURRENT_DATE, MIN(COALESCE(approved_on, start_date)))))::INT AS yrs
                  FROM project GROUP BY promoter_id) x
            WHERE x.promoter_id = pr.promoter_id""")

    # ---- Mongo document store
    def write_mongo(self):
        docs = self.m["projects"]
        docs.delete_many({})
        batch = []
        for r in self.index:
            if r["portal_status"] in KEEP_STATUS and r["reg_no"]:
                batch.append(bson({"_id": r["reg_no"], "index": r, "details": self.details.get(r["internal_id"])}))
        if batch:
            docs.insert_many(batch)
        self.m["etl_rejects"].delete_many({})
        if self.rejects:
            self.m["etl_rejects"].insert_many(self.rejects)

    def run(self):
        self.read_inputs()
        self.rebuild_schema()
        self.load_projects()
        self.load_lokadalat()
        self.promoter_experience()
        self.cur.execute("SELECT recompute_all_scores()")
        self.stats["scored"] = self.cur.fetchone()[0]
        self.conn.commit()
        self.write_mongo()
        for k, v in sorted(self.stats.items()):
            print(f"  {k:24s} {v}")
