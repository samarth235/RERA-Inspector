"""Karnataka RERA portal scraper -> MongoDB (raw pages + project index).

Raw HTML is stored gzipped in `raw_pages` so phase 2 can re-parse without re-fetching.
Every fetch is resumable: a page already in `raw_pages` is skipped unless refresh=True.

Collections (db `rera_raw`):
  raw_pages      _id "<kind>:<key>", url, params, fetched_at, status, sha256, html_gz
  project_index  _id ack_no, one row per project from the district search (incl. internal_id)
"""
from __future__ import annotations

import gzip
import hashlib
import os
import random
import time
from datetime import datetime, timezone

import httpx
from bs4 import BeautifulSoup
from pymongo import MongoClient, UpdateOne

BASE = "https://rera.karnataka.gov.in"
DELAY_S = float(os.getenv("SCRAPE_DELAY_S", "1.5"))   # polite gap between requests
HEADERS = {"User-Agent": "Mozilla/5.0 (RERA-Inspector academic DBMS project; low-rate research crawler)"}

PUBLIC_LISTS = {   # kind -> GET path; full tables, paginated client-side only
    "master": "/viewAllProjects",                     # autocomplete JS holds every application
    "completed": "/viewAllCompletedProjects",
    "rejected": "/viewAllRejectedProjects",
    "withdrawn": "/viewAllWithdrawnProjects",
    "lokadalat": "/viewAllLokAdalatComplaints",
}

_db = None
_client: httpx.Client | None = None
_last = 0.0


def db():
    global _db
    if _db is None:
        _db = MongoClient(os.getenv("MONGO_URL", "mongodb://localhost:27017"))[os.getenv("MONGO_DB", "rera_raw")]
        _db.project_index.create_index([("district", 1), ("status", 1)])
        _db.project_index.create_index("reg_no")
    return _db


def http() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(base_url=BASE, headers=HEADERS, timeout=180, follow_redirects=True)
    return _client


def _request(method: str, path: str, data: dict | None = None) -> httpx.Response:
    """Rate-limited request with retry + exponential backoff."""
    global _last
    for attempt in range(5):
        wait = DELAY_S - (time.monotonic() - _last)
        if wait > 0:
            time.sleep(wait)
        _last = time.monotonic()
        try:
            r = http().request(method, path, data=data)
            if r.status_code < 500:
                r.raise_for_status()
                return r
        except (httpx.TransportError, httpx.HTTPStatusError) as e:
            if isinstance(e, httpx.HTTPStatusError) and e.response.status_code < 500:
                raise
        time.sleep(2 ** attempt * 3 + random.random())
    raise RuntimeError(f"giving up on {method} {path} {data}")


def fetch(kind: str, key: str, method: str, path: str, data: dict | None = None, refresh: bool = False) -> str:
    """Return page HTML, from Mongo if already fetched, else from the portal (and store it)."""
    _id = f"{kind}:{key}"
    if not refresh and (doc := db().raw_pages.find_one({"_id": _id}, {"html_gz": 1})):
        return gzip.decompress(doc["html_gz"]).decode("utf-8")
    r = _request(method, path, data)
    raw = r.content
    db().raw_pages.replace_one({"_id": _id}, {
        "_id": _id, "kind": kind, "key": key, "url": BASE + path, "method": method, "params": data,
        "fetched_at": datetime.now(timezone.utc), "status": r.status_code,
        "sha256": hashlib.sha256(raw).hexdigest(), "html_gz": gzip.compress(raw),
    }, upsert=True)
    return r.text


def districts() -> list[str]:
    s = BeautifulSoup(fetch("master", "all", "GET", PUBLIC_LISTS["master"]), "lxml")
    return [o["value"] for o in s.select("#projectDist option") if o.get("value") not in (None, "0")]


def fetch_lists(refresh: bool = False) -> None:
    for kind, path in PUBLIC_LISTS.items():
        html = fetch(kind, "all", "GET", path, refresh=refresh)
        print(f"{kind:10s} {len(html) / 1e6:6.1f} MB")


def parse_search(html: str) -> list[dict]:
    """Rows of the search-result table, keyed by header; internal_id comes from the details button."""
    s = BeautifulSoup(html, "lxml")
    for tb in s.find_all("table"):
        heads = [th.get_text(" ", strip=True) for th in tb.find_all("th")]
        if "REGISTRATION NO" not in heads:
            continue
        out = []
        for tr in tb.select("tbody tr"):
            tds = tr.find_all("td")
            row = {h: td.get_text(" ", strip=True) for h, td in zip(heads, tds)}
            btn = tr.find(id=True, onclick=lambda v: v and "showFileApplicationPreview" in v)
            row["internal_id"] = btn["id"] if btn else None
            out.append(row)
        return out
    return []


def index_district(district: str, refresh: bool = False) -> int:
    form = dict(project="", firm="", appNo="", regNo="", district=district, subdistrict="", btn1="Search")
    rows = parse_search(fetch("search", district, "POST", "/projectViewDetails", form, refresh))
    now = datetime.now(timezone.utc)
    ops = [UpdateOne({"_id": r["ACKNOWLEDGEMENT NO"]}, {"$set": {
        "reg_no": r.get("REGISTRATION NO") or None, "internal_id": r["internal_id"],
        "district": r.get("DISTRICT"), "taluk": r.get("TALUK"), "status": r.get("STATUS"),
        "project_type": r.get("PROJECT TYPE"), "row": r, "indexed_at": now,
    }}, upsert=True) for r in rows if r.get("ACKNOWLEDGEMENT NO")]
    if ops:
        db().project_index.bulk_write(ops)
    return len(ops)


def index_all(only: str | None = None, refresh: bool = False) -> None:
    for d in ([only] if only else districts()):
        print(f"{d:20s} {index_district(d, refresh):5d} projects")


def fetch_details(district: str | None, limit: int, refresh: bool = False, statuses: list[str] | None = None,
                  ids: list[str] | None = None) -> None:
    """Fetch the full details page for up to `limit` indexed projects.

    Non-'APPROVED' projects (withdrawn, revoked, lapsed...) go first so the ML model gets
    enough distress labels; the rest is a deterministic pseudo-random sample.
    district None = whole state; statuses = status-word prefixes to keep (e.g. WITHDRAWN).
    """
    q: dict = {"internal_id": {"$ne": None}}
    if ids is not None:
        q["internal_id"] = {"$in": ids}
    if district:
        q["district"] = district
    if statuses:
        q["status"] = {"$regex": "^(" + "|".join(statuses) + ")"}
    rows = list(db().project_index.find(q, {"internal_id": 1, "status": 1}))
    rows.sort(key=lambda r: ((r.get("status") or "").startswith("APPROVED"),
                             hashlib.md5(r["_id"].encode()).hexdigest()))
    done = {d["key"] for d in db().raw_pages.find({"kind": "details"}, {"key": 1})}
    todo = rows[:limit]
    for i, r in enumerate(todo, 1):
        cached = r["internal_id"] in done and not refresh
        if not cached:
            fetch("details", r["internal_id"], "POST", "/projectDetails", {"action": r["internal_id"]}, refresh)
        print(f"[{i}/{len(todo)}] {r['_id']} {'cached' if cached else 'fetched'}", flush=True)


def stats() -> None:
    d = db()
    print("raw_pages by kind:", {x["_id"]: x["n"] for x in d.raw_pages.aggregate(
        [{"$group": {"_id": "$kind", "n": {"$sum": 1}}}])})
    print("project_index:", d.project_index.count_documents({}))
    for x in d.project_index.aggregate([{"$group": {"_id": "$district", "n": {"$sum": 1}}}, {"$sort": {"n": -1}}]):
        print(f"  {x['_id']:20s} {x['n']}")
