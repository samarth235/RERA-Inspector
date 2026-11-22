# Architecture

RERA Inspector checks Karnataka real-estate projects before a buyer invests. It scrapes the K-RERA portal,
stores verified facts in PostgreSQL, keeps raw and variable-shape data in MongoDB, scores every project with
fixed SQL rules, adds machine-learning evidence, and uses Gemini only to explain.

## Components

```mermaid
flowchart LR
    portal["K-RERA portal<br/>rera.karnataka.gov.in"]
    subgraph scrape["scraper/ (httpx, 1.5 s between requests)"]
        idx["district search<br/>10,137 applications"]
        det["project detail pages<br/>3,251 projects"]
        lists["public lists<br/>completed, Lok Adalat"]
    end
    subgraph mongo["MongoDB 7"]
        raw[("raw_pages<br/>gzipped HTML")]
        pidx[("project_index")]
        docs[("projects<br/>full parsed record")]
        rej[("etl_rejects")]
        cache[("ai_cache")]
        art[("ml_artifacts")]
        act[("activity")]
    end
    subgraph pg["PostgreSQL 16 (schema rera)"]
        facts[("33 tables, 3NF<br/>constraints, triggers")]
        score["compute_health_score()<br/>red flags"]
        mltab[("ml_model / ml_prediction<br/>ml_contribution / ml_anomaly")]
    end
    etl["etl/<br/>parse + load"]
    ml["ml/<br/>match, distress model,<br/>anomaly finder"]
    gem["Gemini 3.8 Flash<br/>Vertex AI"]
    api["FastAPI backend/"]
    ui["React frontend/"]

    portal --> idx & det & lists
    idx --> pidx
    det & lists --> raw
    raw & pidx --> etl
    etl --> facts
    etl --> docs & rej
    facts --> score
    facts --> ml
    ml --> mltab & art
    mltab --> score
    api --> facts & docs & act
    api <--> gem
    gem <--> cache
    ui --> api
```

| Part | Technology | Role |
|---|---|---|
| `scraper/` | httpx, BeautifulSoup, pymongo | polite, resumable crawl of the portal into MongoDB |
| `etl/` | BeautifulSoup/lxml, psycopg2 | parse both portal page layouts, rebuild the PostgreSQL schema, load, score |
| `db/` | PostgreSQL 16 | schema (`01`), stored logic (`02`), reference data (`03`), ML tables (`04`) |
| `ml/` | scikit-learn, rapidfuzz, pandas | complaint matching, distress model, QPR anomaly finder |
| `backend/` | FastAPI, google-genai | REST API, AI pipeline with human review, SQL Explorer |
| `frontend/` | React 18, React Router, Chart.js, Vite | search, project dossier, builders, compare, watchlist, review queue |
| `docker-compose.yml` | Docker | PostgreSQL 16 + MongoDB 7 |

## Why two databases

The rule we followed: **if the data is queried relationally, constrained, or scored, it goes to PostgreSQL;
if it is raw, variable in shape, large, or an append-only log, it goes to MongoDB.**

| Data | Store | Why |
|---|---|---|
| Projects, builders, locations, extensions, approvals | PostgreSQL | many-to-one and many-to-many relationships, joined in almost every query; keys and CHECKs keep them honest |
| Quarterly reports, units, finances, work items | PostgreSQL | weak entities of a project; time-series queries with window functions (`LAG`) |
| Complaints and categories | PostgreSQL | aggregated by category, status and builder; severity feeds the score |
| Health scores and red flags | PostgreSQL | computed by a stored function; history kept for trends (`v_score_history`) |
| ML predictions, factors, anomalies | PostgreSQL | joined to projects and read by the scoring function as evidence |
| AI audit (runs, staged values, summaries) | PostgreSQL | must reference the exact complaint / project; review status is transactional |
| Raw portal pages (gzipped HTML, ~1 MB each) | MongoDB `raw_pages` | large blobs, never queried by field; lets the ETL re-parse without hitting the portal again |
| Full parsed portal record per project | MongoDB `projects` | 40+ sections (towers, professionals, documents, land owners) whose shape differs between the two portal layouts; shown as-is on the project page |
| Rows the portal got wrong | MongoDB `etl_rejects` | each with its reason; a log, not data to join |
| Gemini responses | MongoDB `ai_cache` | key-value cache by prompt hash, and per complaint text |
| Pickled models + metrics | MongoDB `ml_artifacts` | binary blobs with free-form metadata |
| Views and searches | MongoDB `activity` | high-volume append-only log; read with an aggregation pipeline (`$match`, `$group`, `$sort`) for "trending" |

Forcing the portal's variable sections into tables would have meant dozens of sparse tables nobody queries;
forcing scores and relationships into documents would have lost foreign keys, constraints and joins. Each store
does what it is good at, and the link between them is the natural key `rera_reg_no` (MongoDB `projects._id`).

## Data flow for one project

1. `scraper index` finds it in the district search (status, dates, extensions, the portal's internal id).
2. `scraper details` downloads its detail page into `raw_pages`.
3. `etl` parses the page, de-duplicates its builder by PAN, inserts the project, extensions, escrow account,
   quarterly reports, units, work items, NOCs and complaints in one transaction, and writes the full parsed record to
   MongoDB `projects`.
4. `compute_health_score()` scores it and writes its red flags.
5. `ml` links complaints, predicts its distress probability with the top factors, checks its quarterly figures for
   anomalies, and rescores so the ML evidence appears as flags.
6. `backend classify` has Gemini categorise its complaints; confident answers are verified, the rest wait for review.
7. A buyer opens it in the React app; the explanation and answers come from Gemini, grounded only in these records.

## Commands

```bash
docker compose up -d                       # PostgreSQL + MongoDB
python -m scraper lists | index | details  # crawl (resumable)
python -m etl                              # rebuild schema, load, score   (ETL_WORKERS=2 on small machines)
python -m ml                               # match, train, predict, anomalies, rescore
python -m backend classify                 # Gemini complaint categories (cached)
python -m tests.test_api                   # API smoke test
python scripts/gen_er_diagram.py           # regenerate docs/er-diagram.md
```
