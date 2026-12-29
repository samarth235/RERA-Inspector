# How RERA Inspector works

A technical walkthrough, with most of the space given to the scores and the machine learning.
Figures are from the stored models and scores of 22 November 2026 (model version `2026.11.22`) unless marked
otherwise. Re-running `python -m ml` will move them slightly, because more outcomes become visible with time.

---

## 1. The idea in one paragraph

A homebuyer wants to know whether a project is safe to pay into. The application scrapes the Karnataka RERA
portal, stores the facts, and answers three separate questions:

| Signal | Question | Method | Coverage |
|---|---|---|---|
| **Health score** (0-100, higher is better) | How is this project behaving *now*? | fixed rules in a PostgreSQL function | 3,251 projects with full portal details |
| **ML estimate** (0-100%, higher is worse) | How did projects *like this* turn out? | gradient-boosted trees | all 9,136 projects |
| **AI explanation** (text) | What does this mean in plain words? | Gemini | on demand |

The three are never averaged. Only the rules produce the score; ML adds warning flags; Gemini only explains.

## 2. Pipeline

```mermaid
flowchart LR
    A[K-RERA portal] -->|scraper| B[(MongoDB<br/>raw HTML)]
    B -->|etl: parse + load| C[(PostgreSQL<br/>3NF tables)]
    C -->|compute_health_score| D[health_score<br/>+ red_flag]
    C -->|python -m ml| E[ml_prediction<br/>ml_contribution<br/>ml_anomaly]
    E -->|flags only| D
    D --> F[FastAPI]
    E --> F
    F <-->|grounded facts| G[Gemini]
    F --> H[React UI]
```

| Step | Command | What happens |
|---|---|---|
| Crawl | `python -m scraper lists`, `index`, `details` | resumable, 1.5 s between requests; pages stored gzipped in MongoDB |
| Load | `python -m etl` | drops and rebuilds the schema, parses pages, loads in one transaction with a savepoint per project, then scores |
| ML | `python -m ml` | complaint matching → distress model → anomaly finder → rescore, all in one transaction |
| Classify | `python -m backend classify` | Gemini assigns a category to each complaint |
| Serve | `uvicorn backend.main:app`, `npm run dev` | REST API and React UI |

PostgreSQL holds anything that is joined, constrained or scored. MongoDB holds raw pages, the full parsed record,
pickled models, the AI response cache and the view/search log.

---

## 3. The health score

Implemented in one stored function, `compute_health_score(project_id, as_of)` in `db/02_logic.sql`.
No Python and no AI is involved in the number.

### 3.1 Formula

```
total = Σ (weight_i × component_i) / Σ weight_i
```

Weights are rows in `score_weight`, not constants, so a scoring model can be versioned and switched.

| Component | v1.0 (active) | v0.9 (baseline) |
|---|---|---|
| approval | 0.20 | 0.20 |
| delay | 0.30 | 0.20 |
| sales | 0.15 | 0.20 |
| complaint | 0.20 | 0.20 |
| builder | 0.15 | 0.20 |

Every component is clamped to 0-100.

### 3.2 Components

**Approval**

```
approval = 100 × mandatory NOCs granted and unexpired / mandatory NOCs listed
         = 70 if the portal lists none
```

**Delay**, taken from the latest quarterly progress report (QPR):

```
elapsed = clip((quarter_end − start_date) / (promised_completion − start_date), 0, 1)
gap     = elapsed × 100 − reported % complete          (positive = behind)

delay   = 100 − 1.5 × max(0, gap)                      (70 if there is no QPR)
          − 10 × number of registration extensions
          −  5 × late or missing QPRs among the last 4 due
          − 25 if the promised date has passed and the project is not complete
```

**Sales**

```
ratio  = (booked + sold units) / sanctioned units
target = max(0.30, 0.9 × elapsed)
sales  = 100 × ratio / target                          (50 if units are not published)
```

**Complaint**

```
U = Σ severity weight of unresolved complaints
R = Σ severity weight of resolved complaints
complaint = 100 − 4 × (U + 0.3 × R) × 100 / total_units     (unit count 100 if unknown)
```

Severity weights come from `complaint_category`: Title or Land Dispute 10, Possession Delay 9, Refund Not Paid 8,
Deviation from Plan 8, Construction Quality 7, Unfair Payment Demand 6, Amenities 5, Documentation 5,
Maintenance 4, Other 3. A complaint with no category yet counts as 5.

**Builder record**

```
builder = average latest score of the builder's other projects   (70 if none)
          + min(10, years on K-RERA)
          − 10 × pending litigation items
          − 20 if there is no compliant project (escrow) account
```

### 3.3 Override, bands and missing data

* Registration withdrawn or revoked: `total = min(total, 40)`, whatever the components say.
* Bands (a generated column): **Low** risk ≥ 75, **Moderate** ≥ 50, **High** < 50.
* Missing data scores neutral (70 or 50), not bad. Older projects predate the portal's QPR module, and penalising
  them would measure the portal, not the project.

Current spread: 1,556 Low, 1,553 Moderate, 142 High.

### 3.4 Worked example (project 872, ongoing, 165 units)

| Input | Value |
|---|---|
| Start, promised completion | 4 Feb 2019, 31 Dec 2024 |
| Latest QPR (30 Sep 2026) | 97% complete |
| Extensions | 3 |
| Late filings in last 4 QPRs | 1 |
| Units booked | 89 of 165 |
| Unresolved complaints | 2 Possession Delay (9 each), 1 Payment Demand (6), 1 uncategorised (5), so U = 29 |
| Resolved complaints | 1 Documentation, so R = 5 |
| NOCs listed | none |
| Builder | no other scored project, 7 years on K-RERA, escrow compliant, no litigation |

| Component | Calculation | Score | × weight |
|---|---|---|---|
| approval | no NOCs listed | 70.00 | 14.00 |
| delay | gap = 100 − 97 = 3; 100 − 4.5 − 30 − 5 − 25 | 35.50 | 10.65 |
| sales | (89 / 165) / 0.90 × 100 | 59.93 | 8.99 |
| complaint | 100 − 4 × (29 + 1.5) × 100 / 165 | 26.06 | 5.21 |
| builder | 70 + 7 | 77.00 | 11.55 |
| **total** | | **50.40** (Moderate) | |

### 3.5 Red flags

Each rule that fires writes a `red_flag` row with the exact figures, so a score can be audited line by line.

| Flag | Fires when | Severity |
|---|---|---|
| `PENDING_APPROVAL` | a mandatory NOC is not in force | High if 2 or more, else Medium |
| `EXPIRED_APPROVAL` | a NOC is past its validity | High |
| `REGISTRATION_WITHDRAWN` / `REVOKED` | authority's status | Critical |
| `NO_QPR_ON_PORTAL` | no progress report | Low |
| `CONSTRUCTION_DELAY` | gap > 15 points (High above 30) | Medium / High |
| `PAST_PROMISED_COMPLETION` | date passed, not complete | Critical |
| `REGISTRATION_EXPIRED` / `EXPIRING` | expired, or under 90 days left | Critical / High |
| `MULTIPLE_EXTENSIONS` | 2 or more | Medium |
| `LATE_QPR_FILINGS` | 2 or more of the last 4 | Medium |
| `LOW_SALES` | ratio below half of target | Medium |
| `UNRESOLVED_COMPLAINTS` | 3 or more, or weight ≥ 15 (High from 25) | Medium / High |
| `ESCROW_NON_COMPLIANT` | no compliant account | High |
| `ACTIVE_LITIGATION` | any pending case (High from 3) | Medium / High |
| `HIGH_DEBT` | loans > 40% of estimated cost | Medium |
| `WITHDRAWN_EXCEEDS_COLLECTED` | withdrawn > 110% of collected | Medium |
| `EXCESS_WITHDRAWAL` | withdrawn > 105% of cost incurred | High |
| `QPR_ANOMALY` | ML anomaly finder (section 6) | Medium |
| `ML_HIGH_DISTRESS_RISK` | ML estimate ≥ 85% (section 5) | Medium |

**Flags and the number are not the same thing.** The financial flags (debt, withdrawals) and both ML flags are
warnings shown beside the score; they do not change it. Project 872 above also carries "withdrawn ₹51.66 crore but
only ₹74.44 lakh cost incurred", which is visible to the buyer but not part of 50.40.

### 3.6 Keeping it current

* **Triggers** rescore a project when a QPR, complaint or approval changes. Bulk loads switch this off with
  `SET rera.auto_score = 'off'` and rescore once at the end.
* **Point in time:** `as_of` rebuilds a score from only the evidence known on that date (later extensions are
  undone, later complaints ignored).
* **History:** every computation is a new row; `v_score_history` uses `LAG` for the change since the last one.
* **Watchlist:** a trigger notifies watchers when the score moves 5 points or more, or changes band.
* The builder component reads other projects' latest scores, so it depends slightly on the order projects are
  rescored in.

---

## 4. Machine learning: overview

`python -m ml` runs three jobs. Each registers a row in `ml_model` (a partial unique index allows one active model
per task) and the pickled model goes to MongoDB `ml_artifacts`.

| Job | File | Type | Purpose |
|---|---|---|---|
| Complaint matching | `ml/match.py` | fuzzy string matching (not trained) | link a free-text respondent name to a project or builder |
| Distress model | `ml/evaluator.py` | supervised classification | probability a project ends up in trouble |
| QPR anomaly finder | `ml/anomaly.py` | unsupervised outlier detection | unusual financial figures |

They run in that order because matched complaints feed both the distress label and its features.

---

## 5. The distress model

### 5.1 What it predicts (the label)

```
distress = registration withdrawn or revoked
        OR no completion application within 12 months of the ORIGINAL promised date
        OR at least one complaint against the project
```

A project is used for training only if its outcome is already visible: withdrawn, complained about, late, or
filed on time. The rest are predicted but never learned from.

At training time: **6,714 labelled** of 9,136, of which **66% are positive**. Most positives are lateness; only
about 800 projects have complaints and about 60 were withdrawn or revoked.

### 5.2 Features

Only facts known on the approval date **A** are used, so the model cannot see the outcome.

| Feature | Definition |
|---|---|
| `project_type` | Residential, Commercial, Mixed, Plotted |
| `district` | project district |
| `entity_type` | Company, Partnership, Government, ... or Unknown |
| `promised_months` | (promised completion − A) / 30.44 |
| `registered_after_promise` | 1 if the promised date had already passed at A |
| `prior_projects` | builder's projects approved before A |
| `prior_known_outcomes` | how many of those were visibly late or on time **before A** |
| `prior_bad_rate` | share of those that were late (missing if none) |
| `prior_complaints` | complaints against the builder filed before A |
| `district_activity_12m` | projects approved in the district in the 365 days before A |

Deliberately excluded: extensions, QPR progress and later complaints. They are effects of the outcome, and using
them would be **target leakage**: excellent test scores, useless for a new project.

Note that `prior_bad_rate` counts lateness only, not complaints or withdrawals.

### 5.3 Algorithm

`HistGradientBoostingClassifier` from scikit-learn. It builds many small decision trees one after another, each
correcting the errors of those before it, and adds their outputs to get a log-odds, then a probability.
Numeric features are first bucketed into histograms, which makes split finding fast.

| Parameter | Value | Effect |
|---|---|---|
| `max_iter` | 300 | number of trees |
| `learning_rate` | 0.05 | each tree makes a small correction |
| `max_leaf_nodes` | 15 | shallow trees |
| `min_samples_leaf` | 40 | no rule based on a handful of projects |
| `l2_regularization` | 1.0 | shrinks leaf values |
| `random_state` | 42 | reproducible |

Why this model: it splits on categorical columns directly, accepts missing values (`prior_bad_rate` is often
missing), and captures interactions such as "long promise *and* a particular district".

The **baseline** is logistic regression with one-hot categories (rare levels grouped, `min_frequency=20`),
standardised numbers, and missing `prior_bad_rate` set to −1.

### 5.4 Evaluation

Two tests:

* **5-fold stratified cross-validation:** split into 5 parts keeping the class ratio; train on 4, predict the
  fifth; repeat.
* **Temporal:** train on approvals before 2021, test on 2021 onwards. This is closer to real use.

| Evaluation | AUC | Brier | Baseline AUC |
|---|---|---|---|
| Cross-validation | **0.725** | 0.191 | 0.691 |
| Temporal (train 3,726, test 2,988) | **0.674** | 0.259 | 0.672 |

* **AUC** is the chance that a random troubled project gets a higher probability than a random good one.
  0.5 is a coin toss, 1.0 is perfect. Around 0.7 is a modest, real signal.
* **Brier score** is the mean squared error of the probability. Lower is better.

Honest reading:

* On the temporal test the model is level with logistic regression. Its advantage appears only in
  cross-validation.
* The temporal Brier of 0.259 is worse than guessing the test set's average rate for every project (0.245).
  The *ranking* carries over to newer projects; the exact percentages drift, because the positive rate falls from
  66% overall to 57% in the newer set.
* The temporal test is not a perfect simulation of 2021: training labels include outcomes observed later.

**Calibration** (cross-validation): of projects given about p, how many were troubled?

| Predicted | 0.13 | 0.31 | 0.52 | 0.70 | 0.90 |
|---|---|---|---|---|---|
| Observed | 0.15 | 0.35 | 0.54 | 0.69 | 0.88 |

### 5.5 Bands

Defined in the view `v_ml_risk`.

| Band | Probability | Projects | Troubled, out of sample | Troubled, in sample |
|---|---|---|---|---|
| High | ≥ 0.85 | 1,650 | **90.9%** | 97.8% |
| Moderate | 0.55 to 0.85 | 4,799 | **69.3%** | 72.7% |
| Low | < 0.55 | 2,687 | **41.5%** | 27.9% |

The final model is fitted on all labelled projects and then predicts those same projects, so the "in sample"
column is optimistic. **Quote the out-of-sample column.** It was measured on 30 December 2026 by 5-fold
cross-validation (6,735 labelled projects by then). Compare with the 66% base rate: High is much worse than
average, but Low still means roughly 4 in 10 ran into trouble, so "Low" is not "safe".

### 5.6 Explaining one prediction (occlusion)

For each feature, replace the project's value with a typical one (median for numbers, most common for categories,
missing for `prior_bad_rate`) and predict again:

```
delta(feature) = p(actual project) − p(project with that feature made typical)
```

Positive means the feature pushes risk up. The five largest with |delta| ≥ 0.005 are stored in
`ml_contribution`. For project 872 (94%):

| Factor | Value | Change |
|---|---|---|
| builder entity type | Company | +22.4 points |
| promised construction time | 69 months | +8.7 points |
| district launches in prior year | 578 | −0.9 points |

Limits: the deltas do not add up to the probability, and features that interact can be under- or over-credited.
It is a lighter alternative to SHAP, not the same thing.

**Which features matter.** How often each appears in a project's top five, and its average size when it does:

| Feature | Appearances | Average \|delta\| |
|---|---|---|
| complaints against builder before registration | 540 | 0.22 |
| builder entity type | 4,598 | 0.15 |
| district | 4,296 | 0.14 |
| project type | 4,033 | 0.13 |
| promised construction time | 7,779 | 0.11 |
| builder's past distress rate | 1,020 | 0.11 |
| district launches in prior year | 7,343 | 0.07 |

### 5.7 A check on `entity_type`

Entity type comes from project detail pages, which were not fetched evenly, and 4,069 of the labelled projects are
"Unknown". To test whether the model leans on this artefact, it was retrained without the feature (30 December
2026): cross-validation AUC 0.723 → 0.713, temporal 0.677 → 0.660. So it helps a little, and the model does not
depend on it. All 196 labelled Government projects are positive, possibly because government bodies do not file
completion applications; treat ML estimates for them with caution.

### 5.8 Known limitations

* **Broad label.** A single complaint and a revoked registration count the same.
* **Uneven visibility.** A complaint makes an outcome known at once, while success is known only after the
  deadline, so recent labelled projects lean positive.
* **Fuzzy links.** Complaint matching errors pass into both labels and features.
* **Profile, not project.** It knows nothing about what is happening on site. That is the health score's job.

---

## 6. The anomaly finder

No labels: it learns what ordinary quarterly figures look like and marks the ones furthest away. It runs on the
latest QPR of each of 1,864 projects that have financial figures.

| Metric | Definition | Median |
|---|---|---|
| `withdrawn_vs_collected` | withdrawn from project account / collected from buyers | 0.76 |
| `withdrawn_vs_spent` | withdrawn / construction cost incurred | 0.20 |
| `spend_vs_progress` | % of cost spent − % complete | −4 |
| `schedule_gap` | % of time elapsed − % complete | −4 |
| `booked_share` | units booked / sanctioned | 0.42 |
| `progress_per_quarter` | % complete gained per quarter | 5 |

Preprocessing:

1. `log(1 + x)` on the two withdrawal ratios, which have very long tails.
2. Robust scaling, `z = (x − median) / IQR`, so extreme values do not distort the scale.
3. A missing metric becomes 0 (typical), so missing data is never "unusual".

**Isolation Forest** (300 trees) splits the data at random. An unusual point is separated from the rest in fewer
splits, so a short average path means a high anomaly score.

`contamination = 0.05` sets the threshold so that about 5% are flagged (94 projects). This is a choice, not a
discovery: there will always be about 5%. A flag means "look at this", not "fraud"; it can also be a typing error
in the builder's filing.

Each anomaly gets a reason in words from the metric with the largest |z|, for example "withdrawn 69.40x the
construction cost incurred (typical 0.20x)".

---

## 7. Complaint matching

The portal names respondents in free text ("M/s Skylark Mansions Pvt Ltd"). Matching uses `rapidfuzz` and favours
**precision**: a wrong link pins a complaint on the wrong real builder, while a missing link only loses evidence.

1. Normalise: upper case, drop "M/s" and punctuation, "Private Limited" → "PVT LTD".
2. Phase and block numbers must be identical (Roman numerals are converted), so Phase 3 never matches Phase 1.
3. If the builder is known, search only its projects (`token_sort_ratio` ≥ 85).
4. Otherwise search all projects (≥ 90), and require a 5 point lead over the next best.
5. Otherwise try the builder alone, comparing only distinctive words (≥ 90): "MANTRI DEVELOPERS" vs
   "MANAR DEVELOPERS" compares "MANTRI" with "MANAR" and is rejected.

Of 3,610 candidates: 2,642 linked to a project, 196 to a builder only, 649 had a known builder but no confident
project match, 122 stayed unmatched. `match_confidence` is stored and shown in the UI.

---

## 8. Rules against model

`v_rule_vs_ml` lists strong disagreements, 363 of the 3,251 projects that have both.

| Case | Count | Meaning |
|---|---|---|
| Score says Low risk, ML says High | 344 | filings look fine today, but similar projects often ran into trouble |
| Score says High risk, ML says Low | 19 | the profile is ordinary, but this project is in trouble now |

This is why the two are shown side by side. Averaging "what is happening" with "what usually happens" would hide
both.

---

## 9. The AI layer (Gemini)

`backend/ai.py` calls Gemini on Vertex AI (default model `gemini-3.8-flash`, temperature 0.2) and always requests
JSON matching a schema.

| Task | Safeguard |
|---|---|
| Complaint categories (batches of 40 distinct texts) | confidence ≥ 0.85 is auto-approved; the rest go to human review |
| Risk summary | given only database facts; any "risk" that does not match a real red flag is deleted |
| Questions about a project | returns `can_answer: false` when the facts do not contain the answer |
| Document field extraction | value, confidence and quote are validated, staged, reviewed, then promoted |

* **Grounding:** the model receives a JSON context built by `pipeline.build_context` and is told to use nothing
  else.
* The ML number is passed as `probability_of_trouble` with a definition, because a bare "probability" was once
  read as the chance of completion.
* Every call is recorded in `ai_processing_run`. Responses are cached in MongoDB by a SHA-256 of model and prompt.
* Without a Google Cloud project, a keyword and regex engine runs instead, labelled `rule-based-fallback`.

---

## 10. Questions you may be asked

**Why not one ML model for the whole score?** A buyer needs a reason. Every rule point traces to a record; a
learned weight does not. There is also no ground truth for a "health score" to train against.

**Is the model accurate?** It is a modest signal: AUC 0.73 in cross-validation, 0.67 on newer projects. It is used
to raise a warning, not to decide.

**Where do the score weights come from?** They are a judgement that delay and complaints matter most to a buyer.
They are not fitted to data, which is why they are stored as versioned rows.

**How do you prevent leakage?** Features are limited to facts available on the approval date, and builder history
counts only outcomes visible before it.

**What would you improve?** Separate labels for delay, complaints and withdrawal; report band hit rates from
held-out predictions by default; calibrate on recent projects; use SHAP for explanations.

## Where to look in the code

| Topic | File |
|---|---|
| Schema, constraints | `db/01_schema.sql` |
| Score function, triggers, views | `db/02_logic.sql` |
| Weights, severity weights | `db/03_reference.sql` |
| ML tables and bands | `db/04_ml.sql` |
| Distress model | `ml/evaluator.py` |
| Anomaly finder | `ml/anomaly.py` |
| Complaint matching | `ml/match.py` |
| AI prompts and guards | `backend/ai.py`, `backend/pipeline.py` |
