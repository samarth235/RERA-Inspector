# Data: sources, loading and quality

All project, builder and complaint data is real, scraped from the Karnataka RERA portal
(rera.karnataka.gov.in) on 22 November 2026. Nothing negative about a real builder or project is synthesised.

## What the portal publishes and what we took

| Source | How | What we keep |
|---|---|---|
| District search (`POST /projectViewDetails`, all 31 districts) | one request per district | every application: status and the authority's remark, district, taluk, type, approval date, original vs current completion date, COVID / Section 6 / further extension dates, the portal's internal id |
| Project detail page (`POST /projectDetails`) | one request per project, ~1 MB | builder (type, PAN, CIN, address), project cost and land, unit inventory, escrow bank, every quarterly progress report (QPR): % complete, money collected and withdrawn, construction cost, borrowing, units booked per tower, work items with planned and actual dates, NOC status, litigation yes/no; complaints on the project and on the builder |
| Completed-projects list | one page | date the builder applied for completion (3,601 projects) |
| Lok Adalat orders | one page | complaint number, dates, respondent, relief sought, disposal (1,141 orders) |

Coverage after loading:

| | Count |
|---|---|
| Applications indexed | 10,137 |
| Registered projects loaded (rejected applications have no project) | 9,136 |
| Projects with the full detail page | 3,251 (every ongoing, withdrawn, revoked and transferred project + a random sample) |
| Ongoing projects with full details | 2,281 of 2,283 (2 have no detail page on the portal) |
| Builders (de-duplicated, 2,274 by PAN) | 5,717 |
| Quarterly progress reports | 6,074 |
| Work-item progress rows | 205,044 |
| Complaints | 6,941 (5,889 categorised automatically, 1,052 awaiting review) |
| Registration extensions | 3,068 |

## Loading (`python -m etl`)

* **Rebuild, not upsert.** The schema is dropped and recreated from `db/*.sql` and everything is loaded in one
  transaction, so a load is repeatable and the database always matches the code.
* **Two portal layouts.** Applications from 2021 onward use a newer page (different tabs and labels: "Type of
  Firm" vs "Promoter Type", inventory in a table instead of label/value pairs). The parser finds sections by
  their tab label, so both layouts load into the same tables.
* **Builder de-duplication.** Builders are matched first by PAN, then by a normalised name
  (`M/s`, punctuation and "Private Limited" / "Pvt Ltd" removed) for projects without a detail page.
* **Savepoint per project.** A project that breaks a rule is rolled back to its savepoint and logged; the rest of
  the load continues.
* **Scoring happens once at the end**, with the auto-rescore triggers switched off during the bulk load
  (`SET rera.auto_score = 'off'`).

## Provenance

Every table whose values are not all copied from the portal has a `data_origin` column (a PostgreSQL DOMAIN):

| Value | Meaning | Example |
|---|---|---|
| `scraped` | copied from the portal | project dates, complaint numbers |
| `derived` | computed from scraped values; the rule is commented in the schema | 2,814 extension grant dates (the portal publishes only the latest one, so earlier ones use the old deadline); QPR due dates (quarter end + 15 days); approval grant dates |
| `user` | entered in this application | a complaint filed by a user, a project created from an uploaded document after review |
| `synthetic` | generated; reserved for demo users and activity, never for facts about a real builder | none in the current data |

The UI marks derived dates and fuzzy-matched complaint links so a reader can tell them apart.

## Data-quality problems found, and what we did

| Problem | Where | Handling |
|---|---|---|
| Dates written in Devanagari digits (`३१/१२/२०३०`) | public list pages | digits translated before parsing |
| Three date formats (`dd/mm/yyyy`, `dd-mm-yyyy`, ranges `old - new`) | search results, detail pages | one parser for all, with a self-test |
| Status and remark in one field ("REJECTED As per the Hon'ble ...") | search results | split into `status` and `status_reason` |
| Test and dummy entries ("This is a dummy entry") | search results | skipped |
| District spelled with a double space ("Bengaluru  Rural") | search results | whitespace normalised |
| Projects registered after their own promised completion date (629) | index rows | start date left empty rather than invented; this is also an ML feature ("registered after its own deadline") |
| Negative "cost incurred" in 6 quarterly reports | QPRs | only that finance row is dropped and logged to `etl_rejects`; the project still loads |
| Coordinates in many formats, some invalid | detail pages | not used (map feature dropped) |
| Builder PAN missing on old index rows | index | matched by normalised name; PAN fills in when the detail page is loaded |

Rows that break a constraint are never forced in: the constraint stays strict and the row goes to MongoDB
`etl_rejects` with the database's error message.

## What the portal does not give us

| Table | Status | Why |
|---|---|---|
| `litigation` | empty | the portal shows only "Any litigation? Yes/No" (stored on `quarterly_update.litigation_disclosed` and used in the score) plus a PDF list |
| `promoter_phone` | empty | phone numbers are not published |
| `project_copromoter` | empty | land-owner / co-promoter tables exist on newer pages but are not parsed yet |
| `borrowing` | 123 rows, `derived` | only the QPR's "money borrowed" figure; the lender is not named |
| Complainant names | not stored | private individuals; not needed for any score |

## Ethics and load on the portal

* One request every 1.5 seconds, with retries and back-off; a page already stored is never fetched again.
* Only public pages, no login, no CAPTCHA bypass.
* Complainant names are dropped; builder data is public record from a government regulator.
