# Viva guide

## Before the viva

```bash
docker compose up -d
.venv/Scripts/python -m tests.test_api          # should print: API smoke test passed
.venv/Scripts/python -m uvicorn backend.main:app --port 8000
```

Open http://localhost:8000. Close other heavy apps; keep one browser window. Have pgAdmin or `psql` ready for
live SQL (`docker compose exec postgres psql -U rera -d rera_inspector`, then `SET search_path=rera;`).

## 10-minute demo

| Time | Show | Say |
|---|---|---|
| 0:00 | Home page | "We check a Karnataka RERA project before a buyer pays. All data is real, scraped from the K-RERA portal: 9,136 projects, 5,717 builders, 6,941 complaints." |
| 1:00 | Projects → **Ongoing** tab, newest first | "These are projects you can still buy into, registered as recently as this week. 2,281 of 2,283 have full portal details." Switch to **Withdrawn or revoked** to show the tabs. |
| 2:00 | Search "Godrej Woodland", open it | Walk down **What the scores look at**: registration and delays, construction, sales and money, complaints, builder record. "Each group says which score uses it." |
| 3:30 | **Two separate scores** | Health score: "five weighted parts; each red flag sits under the part it lowers; the total is 55." ML panel: "a different question: how did projects like this turn out? 78%, and these factors moved it." |
| 5:00 | Click **Explain this project**, then ask "How many complaints are still open?" and "Who is the architect?" | "Gemini only explains, from the records on this page. The second answer: it says the records do not contain it instead of guessing." |
| 6:00 | Search "Prestige King's County" → money chart | "Withdrawn ₹114 crore against ₹3.4 crore paid in by buyers: a rule flag, and the Isolation Forest flagged the same quarter as unusual." |
| 7:00 | **How scoring works** page | Model accuracy, calibration, and the rules-vs-ML disagreement list. |
| 8:00 | **SQL Explorer**: recursive extension chains, district ranking, ML calibration | "Fixed read-only queries on the live data: recursive CTE, window functions, LATERAL, NOT EXISTS." |
| 9:00 | **Review queue** | "1,052 complaint categories the AI was not sure about wait here; approving one writes it to the verified table and rescores." |
| 9:30 | Project page → **Full portal record (from MongoDB)** | "Everything the relational tables leave out, kept as a document." |

Backup if the network or Gemini is down: set `RERA_AI_MODE=offline`; the page labels answers as
`rule-based-fallback` and everything else works.

## Questions to expect

### Database design

**Why both PostgreSQL and MongoDB?**
Relational, constrained, scored data (projects, builders, quarterly reports, complaints, scores) is in PostgreSQL
because it is joined everywhere and needs keys and CHECKs. Raw HTML pages, the full parsed portal record (40+
sections whose shape differs between two portal layouts), the AI cache, model files and the activity log are in
MongoDB: large, variable or append-only, and never joined. Linked by `rera_reg_no`. (docs/architecture.md)

**Is the schema normalised?**
3NF. Repeating data became rows (phones, unit types per quarter, extensions); composite-key tables hold only facts
about the whole key; district/taluk, builder details, complaint severity and scoring weights each live once.
Derived values (`risk_band`, `is_late`) are generated columns, so they cannot go stale. (docs/er-diagram.md)

**Surrogate or natural keys?**
Both: `SERIAL` surrogate keys for joins, natural keys kept `UNIQUE` (`rera_reg_no`, `application_no`, `pan`,
`complaint_no`). Weak entities use composite keys including the owner's key, e.g. `quarterly_update(project_id,
quarter_end)`.

**Show a weak entity / M:N / 1:1.**
Weak: `quarterly_update`, `reg_extension`, `red_flag`, `ml_contribution`. M:N with attributes: `project_approval`
(status, dates), `work_progress`, `watchlist`. 1:1: `escrow_account.project_id UNIQUE`.

**What do the triggers do?**
New quarterly report / complaint / approval → rescore the project; extension → push the validity date forward;
complaint status change → stamp `resolved_on`; score moves 5+ points → notify watchers; reviewer decision → timestamp.
Bulk loads switch rescoring off with a session setting and score once at the end.

**Where are transactions used?**
The whole ETL load is one transaction with a savepoint per project, so a bad project rolls back alone. Each API
request is one transaction. Promoting reviewed AI values is all-or-nothing.

**Indexes?**
66: every foreign key used in joins, `(project_id, quarter_end DESC)` for latest-QPR lookups, `(project_id,
computed_on DESC)` for latest score, a partial index on pending reviews, and partial unique indexes so only one
score model / one ML model per task is active.

**Concurrency problem you hit?**
On a cold server the page fires ~5 API calls at once; two threads created two connection pools and returned a
connection to the wrong one. Fixed with a locked (double-checked) pool initialisation, plus a semaphore so
requests wait for a free connection instead of failing when all 10 are busy. Tested with 48 parallel requests.

**How do you handle bad data from the portal?**
Constraints stay strict; a row that breaks one is logged to MongoDB `etl_rejects` with the error, not forced in.
Six quarterly reports had negative costs: only those finance rows were dropped. (docs/data.md)

**Which values are not from the portal?**
The `data_origin` domain on each such table: `scraped`, `derived` (rule documented in the schema), `user`,
`synthetic`. No negative fact about a real builder is synthesised.

### Scoring and ML

**Why do the health score and the ML estimate sometimes disagree?**
They answer different questions. The health score: is this project behaving well *now*, from its own filings. The
ML: how did *similar* projects turn out, from facts known on registration day. 363 of 3,251 disagree strongly.
Rules Low / ML High (344) is an early warning, e.g. Nikoo Homes VI Phase 2 scores 98.5 but its builder had 12
complaints before this project. Rules High / ML Low (19): the profile looked safe but the filings show trouble now,
e.g. R.B. Methre Layout. They are kept separate on purpose; averaging them would hide both.

**Why so many Low vs High?**
The label is broad (withdrawn, or 12+ months late, or any complaint), so 66% of past projects meet it and the model
leans risky. That is why the High band starts at 0.85, where 90.9% of held-out projects really were in distress.

**Which should a buyer trust?**
The health score for today's status; the ML for what usually happens with this kind of project and builder. When
they disagree, that is the project to look into.

**How good is the model? Could it be cheating?**
AUC 0.73 cross-validated, 0.67 when trained on 2017-2020 and tested on 2021+ (level with logistic regression on
that test; we report both). It only uses facts known on the approval date: builder history counts only outcomes
visible before that date, and extensions or later complaints are not features.

**Why gradient boosting? Why also unsupervised?**
Boosting handles mixed categorical/numeric features and missing values natively and gives calibrated probabilities
here. The supervised model needs outcomes, which arrive late; the Isolation Forest needs none and flags unusual
quarterly figures early (94 projects).

**Are the rule weights justified?**
They are a documented v1.0, stored as data (`score_weight`), versioned, switchable from the UI with a full rescore.
Calibrating them against observed outcomes is the natural next step.

**What does the AI actually do? Can it hallucinate a risk?**
It only explains and classifies. Explanations come from the project's verified rows; any risk not matching a real
red flag is removed; questions it cannot answer from the records get `can_answer: false`. Complaint categories
below 0.85 confidence wait for a human. Every call is audited in `ai_processing_run`.

### Data and ethics

**Is scraping allowed?**
Public pages of a government regulator, no login or CAPTCHA, one request every 1.5 s, each page fetched once and
stored. Complainant names are not stored.

**Why do some tables have no rows?**
`litigation`, `promoter_phone`, `project_copromoter`: the portal does not publish that data in a usable form
(litigation is only a Yes/No, which we do store and score). They stay in the design for when it does.

**Limitations?**
Rule weights not yet calibrated; the ML label is broad; about 7,000 completed/lapsed projects have only index data;
QPR history on the portal starts recently; scanned PDFs need OCR before upload.
