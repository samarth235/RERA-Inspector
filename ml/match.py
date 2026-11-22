"""Finder 1: link complaints to the project / promoter they are about.

The portal names the respondent in free text ("SKYLARK ITHACA", "M/s Skylark Mansions Pvt Ltd").
Fuzzy matching (rapidfuzz) tuned for precision -- a wrong link would pin a complaint on the
wrong real builder, a missing link only loses evidence:
  * whole-name similarity (token_sort_ratio), no partial/substring matching
  * phase / number tokens must be identical ("Phase 3" never matches "Phase 1")
  * promoter-scoped first: if the promoter is known, only its own projects are candidates
  * global project matches must also be unambiguous (beat the runner-up by >= MARGIN)
  * company names are compared on their distinctive core, after dropping generic words
    ("MANTRI DEVELOPERS" vs "MANAR DEVELOPERS" -> "MANTRI" vs "MANAR" -> rejected)
match_confidence = score / 100 is stored so the UI can show how sure each link is.
"""
from __future__ import annotations

import re
from collections import defaultdict

from rapidfuzz import fuzz, process

from etl.load import name_key
from ml.common import df, execute_values, register_model

SCOPED_CUTOFF, GLOBAL_CUTOFF, MARGIN, CORE_CUTOFF = 85, 90, 5, 90
GENERIC = set("""M S THE AND OF PVT LTD LIMITED PRIVATE LLP CO COMPANY CORPORATION INDIA DEVELOPERS DEVELOPER
DEVELOPMENTS PROMOTERS PROMOTER BUILDERS CONSTRUCTIONS CONSTRUCTION HOUSING ESTATES ESTATE PROPERTIES
PROJECTS PROJECT INFRA INFRASTRUCTURE INFRASTRUCTURES REALTY REALTORS VENTURES GROUP HOMES SHELTERS""".split())
_ROMAN = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6", "VII": "7", "VIII": "8"}


def numbers(k: str) -> set[str]:
    """Phase / block numbers: digits and roman numerals as standalone tokens."""
    return {_ROMAN.get(t, t) for t in k.split() if t.isdigit() or t in _ROMAN}


def core(k: str) -> str:
    return " ".join(t for t in k.split() if t not in GENERIC)


def best_project(q: str, choices: list[str], cutoff: int) -> list[tuple[str, float]]:
    qn = numbers(q)
    hits = process.extract(q, choices, scorer=fuzz.token_sort_ratio, limit=5, score_cutoff=cutoff)
    return [(c, s) for c, s, _ in hits if numbers(c) == qn]


def run(conn) -> dict:
    projects = df(conn, "SELECT project_id, promoter_id, name FROM project")
    promoters = df(conn, "SELECT promoter_id, name FROM promoter")
    todo = df(conn, """SELECT complaint_id, promoter_id, respondent_name FROM complaint
                       WHERE project_id IS NULL AND respondent_name IS NOT NULL""")

    by_key: dict[str, set[int]] = defaultdict(set)          # project name -> project ids
    by_promoter: dict[int, dict[str, int]] = defaultdict(dict)
    owner = dict(zip(projects.project_id, projects.promoter_id))
    for pid, prid, name in projects.itertuples(index=False):
        k = name_key(name)
        by_key[k].add(pid)
        by_promoter[prid][k] = pid
    keys = list(by_key)
    prom_by_core: dict[str, set[int]] = defaultdict(set)
    for i, n in zip(promoters.promoter_id, promoters.name):
        if (c := core(name_key(n))):
            prom_by_core[c].add(i)
    cores = list(prom_by_core)

    updates, n = [], defaultdict(int)
    for cid, prid, resp in todo.itertuples(index=False):
        q = name_key(resp)
        if not q:
            continue
        if prid == prid and prid is not None:                 # promoter known (not NaN)
            cands = by_promoter.get(int(prid), {})
            hits = best_project(q, list(cands), SCOPED_CUTOFF)
            if hits:
                updates.append((cid, cands[hits[0][0]], int(prid), hits[0][1] / 100))
                n["scoped"] += 1
            else:
                n["scoped_unmatched"] += 1
            continue
        hits = best_project(q, keys, GLOBAL_CUTOFF)
        if hits and len(by_key[hits[0][0]]) == 1 and (len(hits) == 1 or hits[0][1] - hits[1][1] >= MARGIN):
            pid = next(iter(by_key[hits[0][0]]))
            updates.append((cid, pid, owner[pid], hits[0][1] / 100))
            n["global_project"] += 1
            continue
        qc = core(q)                                          # respondent may be the company itself
        hit = process.extractOne(qc, cores, scorer=fuzz.ratio, score_cutoff=CORE_CUTOFF) if qc else None
        if hit and len(prom_by_core[hit[0]]) == 1:
            updates.append((cid, None, next(iter(prom_by_core[hit[0]])), hit[1] / 100))
            n["promoter_only"] += 1
        else:
            n["unmatched"] += 1

    execute_values(conn, """UPDATE complaint c SET project_id = u.project_id::int,
                                promoter_id = COALESCE(c.promoter_id, u.promoter_id::int),
                                match_confidence = u.conf::numeric
                            FROM (VALUES %s) AS u(complaint_id, project_id, promoter_id, conf)
                            WHERE c.complaint_id = u.complaint_id""", updates)
    metrics = {"candidates": len(todo), **n}
    register_model(conn, "entity_match",
                   "rapidfuzz token_sort + number guard (projects), core-name ratio (promoters)",
                   len(todo), metrics, {"scoped_cutoff": SCOPED_CUTOFF, "global_cutoff": GLOBAL_CUTOFF,
                                        "margin": MARGIN, "core_cutoff": CORE_CUTOFF})
    return metrics


if __name__ == "__main__":   # self-check on the cases that went wrong in the first version
    assert numbers(name_key("Tivoli Hills Phase 3")) != numbers(name_key("Tivoli Hills Phase 1"))
    assert numbers(name_key("VRR Golden Enclave Phase II")) == {"2"}
    assert core(name_key("M/s Mantri Developers Pvt Ltd")) == "MANTRI"
    assert fuzz.ratio("MANTRI", "MANAR") < CORE_CUTOFF
    assert fuzz.token_sort_ratio(name_key("Sree Krishna Developers and Promoters"), "KRISHNA") < GLOBAL_CUTOFF
    print("match self-check ok")
