# Scoring, machine learning and AI

Three independent signals, so no single one decides:

| Signal | Question it answers | Where it runs | Can it change the health score? |
|---|---|---|---|
| **Health score** (rules) | Is this project behaving well right now? | `compute_health_score()` in PostgreSQL | it *is* the score |
| **ML estimate** (statistics) | How did projects like this one turn out? | `ml/` (scikit-learn) | no, it only adds red flags |
| **AI** (Gemini) | What does this mean, in plain words? | `backend/ai.py` | no, it only explains |

## 1. Health score

Scored for the 3,251 projects with full portal details. Each component is 0-100; the total is their weighted
average using the active row of `score_model` (weights are data in `score_weight`, so they are versioned and can
be switched from the UI, which rescores everything).

| Component | Weight (v1.0) | Rule |
|---|---|---|
| Approvals | 20% | share of the project's applicable NOCs that are granted; 70 when none are published |
| Delay | 30% | 100 − 1.5 × (expected % − reported %); −10 per extension; −5 per late QPR in the last 4; −25 once the promised date has passed; 70 when no QPR is published |
| Sales | 15% | units booked ÷ sanctioned, against max(30%, 90% × time elapsed); 50 when not published |
| Complaints | 20% | 100 − 4 × (unresolved severity weight + 0.3 × resolved weight) per 100 units |
| Builder record | 15% | builder's other projects' average score (70 if none) + years on K-RERA (max 10) − 10 per disclosed litigation − 20 if no project account on record |

Bands: **Low** risk ≥ 75, **Moderate** ≥ 50, **High** < 50 (a generated column, `risk_band`).
A registration **withdrawn or revoked** by the authority caps the total at 40.

Missing data is scored **neutral, not bad** (70 or 50): older projects predate the portal's QPR module, and
punishing them for that would measure the portal, not the project.

### Red flags

Every rule that fires writes a `red_flag` row with the exact figures, so a score can be audited line by line.
Counts on the latest scores:

| Flag | Count | Flag | Count |
|---|---|---|---|
| No progress report on the portal | 1,385 | Unusual QPR figures (ML) | 94 |
| Similar projects mostly ran into trouble (ML) | 659 | Litigation disclosed | 99 |
| Promised completion has passed | 588 | Registration withdrawn | 59 |
| Registration expired | 476 | Unresolved complaints | 45 |
| Few units booked | 462 | No compliant project account | 7 |
| Withdrew more than was spent | 330 | High borrowing | 6 |
| Progress reports filed late | 323 | Registration revoked | 4 |
| Construction behind schedule | 293 | Extended more than once | 141 |
| Registration expiring soon | 254 | Withdrew more than buyers paid in | 162 |
| Approvals not in force | 252 | | |

Current bands: 1,556 Low, 1,553 Moderate, 142 High.

**Point-in-time.** `compute_health_score(project, as_of)` rebuilds a score from only the evidence known on
`as_of` (extensions granted later are undone, later complaints ignored), which is how score history is produced.

## 2. Machine learning (`python -m ml`)

All three jobs run in one transaction and register a versioned row in `ml_model` (one active per task, enforced by
a partial unique index). The pickled model and its metrics go to MongoDB `ml_artifacts`.

### 2a. Complaint matching (finder)

The portal names the respondent of a complaint in free text ("SKYLARK ITHACA", "M/s Skylark Mansions Pvt Ltd").
Fuzzy matching (rapidfuzz) links it to a project or builder, **tuned for precision**: a wrong link would pin a
complaint on the wrong real builder; a missing link only loses evidence.

* whole-name similarity (`token_sort_ratio` ≥ 85 within the builder's own projects, ≥ 90 globally); no substring
  matching (the first version matched "Sree Krishna Developers" to a project called "KRISHNA")
* phase / block numbers must agree ("Tivoli Hills Phase 3" never matches "Phase 1")
* global matches must beat the runner-up by 5 points
* builder names compared on their distinctive words only ("MANTRI DEVELOPERS" vs "MANAR DEVELOPERS" → "MANTRI"
  vs "MANAR" → rejected)

Result: 2,642 complaints linked to a project, 196 to a builder only, 122 left unmatched. `match_confidence` is
stored and shown.

### 2b. Distress model (evaluator, supervised)

**Label** (a real, observed outcome): registration withdrawn or revoked, **or** no completion application within
12 months of the original promised date, **or** at least one complaint. Projects whose outcome is not yet visible
are left out of training and only predicted. 6,714 labelled projects; 66% meet the label.

**Features**, all known on the day the project was registered, so the model cannot see the outcome:

| Feature | Meaning |
|---|---|
| project type, district, builder entity type | categorical |
| promised construction time | months from approval to promised completion |
| registered after its own deadline | registered when the promised date had already passed |
| builder's earlier projects | count approved before this one |
| builder's earlier projects with a known outcome, past distress rate | only outcomes visible **before** this registration |
| complaints against builder before registration | complaints filed before this registration |
| district launches in prior year | market activity |

Deliberately **not** features: extensions, QPR progress, later complaints (they are the outcome).

**Model:** `HistGradientBoostingClassifier` (native categorical support, handles missing values), compared with a
logistic-regression baseline.

| Evaluation | AUC | Brier | Baseline AUC |
|---|---|---|---|
| 5-fold stratified cross-validation | **0.73** | 0.19 | 0.69 |
| Temporal: train on 2017-2020 (3,726), test on 2021+ (2,988) | **0.67** | 0.26 | 0.67 |

On the temporal test the model is level with the baseline: most of its edge shows only in cross-validation. We
report both rather than pick the better one. The temporal test is harder partly because the base rate shifts
(66% overall, 57% in the newer test set: newer projects have had less time to slip).

**Calibration** (cross-validated): predicted 0.13 → observed 0.15, 0.31 → 0.35, 0.52 → 0.54, 0.70 → 0.69,
0.90 → 0.88.

**Bands**, with the distress rate measured on projects held out of training (5-fold cross-validation,
30 December 2026):

| ML band | Probability | Projects | Observed distress rate (held out) |
|---|---|---|---|
| High | ≥ 0.85 | 1,650 | 90.9% |
| Moderate | 0.55 – 0.85 | 4,799 | 69.3% |
| Low | < 0.55 | 2,687 | 41.5% |

The stored predictions for labelled projects come from a model that trained on them, so rates computed from the
database look better than this. Low still means about 4 in 10 were in distress, so it is not "safe".

**Explanations.** For each project every feature is reset to a typical value (median / mode) and the change in
probability is recorded (occlusion). The top 5 go to `ml_contribution` and are shown as factor bars, e.g.
"complaints against builder before registration = 12 (+17 pts)".

### 2c. QPR anomaly finder (unsupervised)

An Isolation Forest learns what normal quarterly figures look like across the 1,864 projects that file them and
flags the 5% furthest from typical (94 projects). Metrics, from the latest QPR:

| Metric | Typical (median) |
|---|---|
| withdrawn ÷ collected from buyers | 0.76 |
| withdrawn ÷ construction cost incurred | 0.20 |
| % of cost spent − % construction complete | −4 points |
| % of time elapsed − % construction complete | −4 points |
| units booked ÷ sanctioned | 42% |
| % complete gained per quarter | 5 points |

Each anomaly gets a reason in words: the metric furthest from the median, measured in interquartile ranges (robust
to the heavy skew of rupee amounts). Example: "withdrawn 33.78x what buyers paid in (typical 0.75x)". These are
early warnings: they show up before a project is late or withdrawn.

### How ML reaches the score

`compute_health_score()` reads the active models' output and adds `ML_HIGH_DISTRESS_RISK` (ML band High) and
`QPR_ANOMALY` flags, under "other warnings". The number itself never changes.

## 3. When the rules and the model disagree

Of 3,251 projects with both, 363 disagree strongly (`v_rule_vs_ml`):

* **Rules Low, ML High (344): early warning.** Example: Nikoo Homes VI Phase 2 scores 98.5 on its filings, but the
  model puts similar projects near 100%, driven by 12 complaints against the builder before this registration and a
  68-month promise. Rules react to what has happened; the model sees the pattern earlier.
* **Rules High, ML Low (19): the present overrides the profile.** Example: R.B. Methre Layout's profile (small
  plotted layout in Bidar) usually turns out fine (12%), but its filings show construction delay and pending
  approvals today (45).

They are kept separate on purpose: averaging "what is happening" with "what usually happens" would hide both, and
each stays explainable on its own. Many "Low vs High" cases come from the broad label (66% base rate), which is why
the High band is set strictly at 0.85.

## 4. AI layer (Gemini 3.8 Flash on Vertex AI)

| Task | Input | Guard |
|---|---|---|
| Complaint classification | complaint subject / relief text | ≥ 0.85 confidence → `auto_approved`; the rest wait in the review queue; every batch is an audited `ai_processing_run` |
| Risk explanation | the project's verified rows, red flags and ML evidence (JSON) | must present ML as a statistical estimate; any risk it cites that is not a real flag is removed |
| Questions | the same facts + the buyer's question | returns `can_answer: false` instead of guessing ("Who is the architect?" → not in the records) |
| Document extraction | uploaded certificate / QPR text | value + confidence + exact quote, validated, staged, reviewed, then promoted in one transaction |

All calls use structured JSON output (a JSON schema per task). Responses are cached in MongoDB `ai_cache` by prompt
hash and, for classification, per complaint text, so rebuilding the database never pays for the same call twice.
Without a GCP project, a transparent keyword/regex engine runs instead and every result says
`rule-based-fallback`.
