"""Generate docs/er-diagram.md from the live PostgreSQL catalog (so the diagram never drifts from the schema).

Run:  python scripts/gen_er_diagram.py      (needs the database from docker compose + python -m etl)
"""
from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path

import psycopg2

DSN = os.getenv("DATABASE_URL", "postgresql://rera:rera@localhost:5432/rera_inspector")
OUT = Path(__file__).resolve().parent.parent / "docs" / "er-diagram.md"

GROUPS = {   # title -> (tables drawn in full, tables drawn as a key-only stub for context)
    "1. Registration and compliance": (
        ["location", "promoter", "promoter_phone", "project", "project_copromoter", "escrow_account",
         "reg_extension", "litigation", "approval_type", "project_approval", "borrowing"], []),
    "2. Quarterly progress, inventory and finances": (
        ["quarterly_update", "inventory_snapshot", "financial_progress", "work_item", "work_progress"], ["project"]),
    "3. Complaints, scoring and users": (
        ["complaint_category", "complaint", "score_model", "score_weight", "health_score", "red_flag",
         "app_user", "watchlist", "notification"], ["project", "promoter"]),
    "4. AI and ML layer": (
        ["source_document", "ai_processing_run", "extraction_staging", "ai_summary", "ml_model", "ml_prediction",
         "ml_contribution", "ml_anomaly"], ["project", "complaint", "health_score", "app_user", "quarterly_update"]),
}
VERBS = {   # (child, fk column) -> relationship label from the ER design
    ("project", "promoter_id"): "develops", ("project", "location_id"): "hosts",
    ("project_copromoter", "project_id"): "co-promotes", ("escrow_account", "project_id"): "funds via",
    ("project_approval", "project_id"): "requires", ("borrowing", "project_id"): "has loan",
    ("work_progress", "item_id"): "measures", ("complaint", "project_id"): "receives",
    ("complaint", "category_id"): "classifies", ("health_score", "project_id"): "scored as",
    ("health_score", "model_id"): "computed with", ("watchlist", "user_id"): "watches",
}
TYPES = {"integer": "int", "character varying": "varchar", "character": "char", "numeric": "numeric",
         "date": "date", "boolean": "bool", "text": "text", "timestamp with time zone": "timestamptz",
         "jsonb": "jsonb", "smallint": "smallint"}


def main():
    conn = psycopg2.connect(DSN)
    cur = conn.cursor()
    cur.execute("""SELECT c.table_name, c.column_name, c.data_type, c.domain_name, c.is_nullable = 'YES',
                          c.is_generated = 'ALWAYS'
                   FROM information_schema.columns c JOIN information_schema.tables t USING (table_schema, table_name)
                   WHERE c.table_schema = 'rera' AND t.table_type = 'BASE TABLE'
                   ORDER BY c.table_name, c.ordinal_position""")
    cols = defaultdict(list)
    for t, c, dt, dom, nullable, gen in cur.fetchall():
        cols[t].append((c, dom or TYPES.get(dt, dt.split()[0]), nullable, gen))
    cur.execute("""SELECT tc.table_name, kcu.column_name, tc.constraint_type
                   FROM information_schema.table_constraints tc
                   JOIN information_schema.key_column_usage kcu USING (constraint_schema, constraint_name, table_name)
                   WHERE tc.table_schema = 'rera' AND tc.constraint_type IN ('PRIMARY KEY','UNIQUE')""")
    keys = defaultdict(set)
    single_unique = defaultdict(set)
    uniq_count = defaultdict(lambda: defaultdict(int))
    for t, c, kind in cur.fetchall():
        keys[(t, c)].add("PK" if kind == "PRIMARY KEY" else "UK")
    # FKs: child table/cols -> parent table (composite FKs collapse to one relationship)
    cur.execute("""SELECT con.conname, child.relname, parent.relname,
                          array_agg(att.attname::text ORDER BY k.n) AS cols
                   FROM pg_constraint con
                   JOIN pg_class child ON child.oid = con.conrelid
                   JOIN pg_class parent ON parent.oid = con.confrelid
                   JOIN pg_namespace ns ON ns.oid = con.connamespace
                   CROSS JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS k(attnum, n)
                   JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = k.attnum
                   WHERE con.contype = 'f' AND ns.nspname = 'rera'
                   GROUP BY con.conname, child.relname, parent.relname""")
    fks = cur.fetchall()
    fk_cols = {(child, c) for _, child, _, cs in fks for c in cs}
    # a FK column that alone is UNIQUE (e.g. escrow_account.project_id) is a 1:1 relationship
    cur.execute("""SELECT tc.table_name, array_agg(kcu.column_name::text)
                   FROM information_schema.table_constraints tc
                   JOIN information_schema.key_column_usage kcu USING (constraint_schema, constraint_name, table_name)
                   WHERE tc.table_schema='rera' AND tc.constraint_type='UNIQUE' GROUP BY tc.constraint_name, tc.table_name""")
    for t, cs in cur.fetchall():
        if len(cs) == 1:
            single_unique[t].add(cs[0])
    nullable = {(t, c): n for t, cl in cols.items() for c, _, n, _ in cl}

    out = [HEADER]
    for title, (full, stubs) in GROUPS.items():
        shown = set(full) | set(stubs)
        out += [f"## {title}", "", "```mermaid", "erDiagram"]
        for t in full:
            out.append(f"    {t} {{")
            for c, typ, _, gen in cols[t]:
                marks = [k for k in ("PK", "FK", "UK") if k in keys[(t, c)] | ({"FK"} if (t, c) in fk_cols else set())]
                note = ' "derived, generated column"' if gen else (' "scraped / derived / synthetic / user"'
                                                                   if typ == "data_origin" else "")
                out.append(f"        {typ} {c}{' ' + ', '.join(marks) if marks else ''}{note}")
            out.append("    }")
        for t in stubs:
            pk = [c for c, *_ in cols[t] if "PK" in keys[(t, c)]]
            out.append(f"    {t} {{")
            out += [f"        {next(x[1] for x in cols[t] if x[0] == c)} {c} PK" for c in pk]
            out.append("    }")
        for _, child, parent, cs in sorted(fks, key=lambda f: (f[1], f[2])):
            if child not in full or parent not in shown or child == parent:
                continue
            one_to_one = len(cs) == 1 and cs[0] in single_unique[child]
            optional = any(nullable[(child, c)] for c in cs)
            left = "|o" if optional else "||"
            right = "o|" if one_to_one else "o{"
            label = VERBS.get((child, cs[0]), ", ".join(cs))
            out.append(f'    {parent} {left}--{right} {child} : "{label}"')
        out += ["```", ""]
    out.append(FOOTER)
    OUT.write_text("\n".join(out), encoding="utf-8")
    print(f"wrote {OUT} ({sum(len(v) for v in cols.values())} columns, {len(fks)} foreign keys)")


HEADER = """# ER diagram

Generated from the live PostgreSQL catalog by `scripts/gen_er_diagram.py`; re-run it after a schema change.
Keys: **PK** primary key, **FK** foreign key, **UK** unique. Lines: `||` exactly one, `|o` zero or one,
`o{` zero or more, `o|` at most one (a UNIQUE foreign key, i.e. a 1:1 relationship).
Tables that appear in several diagrams are drawn in full once and as key-only stubs elsewhere.

How ER constructs became tables:

| ER construct | Example | Implementation |
|---|---|---|
| Strong entity | PROJECT, PROMOTER | table with surrogate `SERIAL` key + natural key `UNIQUE` (`rera_reg_no`, `pan`) |
| Weak entity | QUARTERLY_UPDATE, REG_EXTENSION, RED_FLAG, SCORE_WEIGHT, ML_CONTRIBUTION | composite PK that includes the owner's key, `ON DELETE CASCADE` |
| Multivalued attribute | PROMOTER.phone_no | separate table `promoter_phone` |
| Composite attribute | PROMOTER.address | `street`, `city`, `pincode` columns |
| Derived attribute | is_late, risk_band | `GENERATED ALWAYS AS (...) STORED` columns |
| 1:N relationship | develops, hosts | FK on the N side (`project.promoter_id`) |
| 1:1 relationship | funds via | FK with `UNIQUE` (`escrow_account.project_id`) |
| M:N relationship | requires, measures, watches | junction table with its own attributes (`project_approval.status`) |
| Relationship attribute | requires (status, dates) | columns on the junction table |
"""

FOOTER = """## Normalisation (3NF)

* **1NF**: every column is atomic. Repeating data became rows: phone numbers (`promoter_phone`), unit types per
  quarter (`inventory_snapshot`), work items per quarter (`work_progress`), extensions (`reg_extension`).
* **2NF**: tables with composite keys hold only facts about the whole key. `inventory_snapshot`
  (project, quarter, unit type) stores units and bookings for that unit type in that quarter; the quarter's own
  facts (filed date, % complete) live once in `quarterly_update`.
* **3NF**: no non-key column depends on another non-key column. District and taluk are in `location`, not
  repeated per project; builder details are in `promoter`; complaint severity weight is in
  `complaint_category`, not on each complaint; scoring weights are rows in `score_weight`, not constants in code.
* Deliberate, documented exceptions: `health_score.risk_band` and `quarterly_update.is_late` are derived values,
  stored as **generated columns** so they can never disagree with the data they come from;
  `financial_progress.balance_to_complete` is stored as published-derived (est. cost minus cost incurred) and noted
  in the schema.

## Integrity rules enforced by the database

* **Primary, unique and foreign keys** on every table, with `ON DELETE CASCADE` for weak entities and
  `SET NULL` where a parent may disappear (a document's project).
* **CHECK constraints** (85): valid PIN code and PAN formats, IFSC format, percentages 0-100, booked + sold units
  <= sanctioned, completion after start, extension pushes the date forward, complaint resolved after filing,
  approval status `Granted` requires a grant date, at least one of project / builder / respondent on a complaint.
* **Domain** `data_origin` (`scraped`, `derived`, `synthetic`, `user`) used on every table whose values are not all
  copied from the portal.
* **Partial unique indexes**: only one active `score_model`, only one active `ml_model` per task.
* Rows from the portal that break a rule are **not** forced in: the ETL logs them to MongoDB `etl_rejects`.

## Stored logic

| Object | Kind | What it does |
|---|---|---|
| `compute_health_score(project, as_of)` | function | scores a project from the evidence known on any date; writes the score and every red flag |
| `recompute_all_scores()` | function | rescores every project with full portal details |
| `clamp100`, `inr_text` | functions | helpers: clamp to 0-100; rupees as crore / lakh in flag text |
| `reg_extension_fill`, `reg_extension_apply` | triggers | fill the old validity date; push the project's validity forward |
| `complaint_status_stamp` | trigger | stamp / clear `resolved_on` when a complaint's status changes |
| `rescore_on_qpr`, `rescore_on_complaint`, `rescore_on_approval` | triggers | new evidence rescores the project (switchable off for bulk loads) |
| `health_score_notify` | trigger | a score change of 5+ points or a band change notifies watchers |
| `staging_review_stamp` | trigger | timestamps a reviewer's decision on an AI value |
| `v_project_overview`, `v_latest_score` (`DISTINCT ON`) | views | one row per project with its latest score |
| `v_score_history` (`LAG`, moving average) | view | score trend per project |
| `v_builder_track_record` (CTE, `RANK`, `NTILE`) | view | builder record across all projects |
| `v_district_ranking` (`DENSE_RANK`, `PERCENT_RANK`) | view | rank within district |
| `v_sales_velocity` (`LAG`) | view | units booked per quarter |
| `v_ml_risk`, `v_rule_vs_ml` | views | active model's predictions; where rules and ML disagree |
| `v_review_queue` | view | AI values waiting for review, with their source |
"""

if __name__ == "__main__":
    main()
