# Report overview

The chapters a project report needs that are not covered by the other documents, plus a map of where everything
else is. Figures are from the data loaded on 22 November 2026.

| Report chapter | Where |
|---|---|
| Abstract, introduction, objectives, scope | this document |
| Existing systems, requirements | this document |
| System design: architecture, PostgreSQL vs MongoDB | [architecture.md](architecture.md) |
| Database design: ER diagrams, tables, normalisation, constraints, triggers, views | [er-diagram.md](er-diagram.md) |
| Data collection and loading | [data.md](data.md) |
| Scoring, machine learning, AI | [scoring-and-ml.md](scoring-and-ml.md) |
| Testing | this document |
| Results and screenshots | this document, [screenshots.md](screenshots.md) |
| Conclusion, future work, references | this document |
| Viva preparation | [viva.md](viva.md) |

## Abstract

Homebuyers in Karnataka pay large advances for apartments and plots years before possession. The Karnataka RERA
portal publishes a great deal about every registered project (promised dates, extensions, quarterly progress,
money collected and withdrawn, complaints) but spread across thousands of pages that a buyer cannot compare.
RERA Inspector collects this public data into a database and turns it into an explained risk assessment.

The portal was scraped politely into MongoDB (10,137 applications, 3,251 full project pages) and loaded into a 3NF
PostgreSQL schema of 33 tables with 44 foreign keys and 85 CHECK constraints. A stored function scores every project
0-100 on five weighted components and records each rule that fires as a red flag. A gradient-boosting model
estimates, from facts known on the registration date, how often similar projects ran into trouble (AUC 0.73
cross-validated); an Isolation Forest flags unusual quarterly figures; fuzzy matching links complaints to projects.
Gemini explains the result in plain language using only the stored records. A React application lets a buyer
search projects, see the evidence behind both scores, and follow a builder's track record.

## Introduction

### Problem

* Under the Real Estate (Regulation and Development) Act, 2016, every project must register with the state
  authority and file quarterly progress reports. K-RERA publishes these, but one project's record spans a dozen
  tabs, and there is no way to compare projects or see a builder's history across projects.
* Delays are common: 3,149 projects are past their registration validity without applying for completion, and
  6,941 complaints are on record, most about possession delay and refunds.
* A buyer has no simple, evidence-based answer to "is this project behaving well, and how did similar projects
  turn out?"

### Objectives

1. Collect real project, builder, progress, finance and complaint data for Karnataka from the K-RERA portal.
2. Design a normalised relational database that keeps this data consistent, with provenance for every value that
   is not copied directly from the portal.
3. Compute an explainable health score in the database, where every point lost can be traced to a record.
4. Add machine learning as separate evidence: a distress estimate, anomaly detection and complaint matching,
   evaluated honestly.
5. Use a language model only to explain and classify, never to score, with human review for uncertain output.
6. Present it in a web application a buyer can use.

### Scope

* Karnataka only; public pages of rera.karnataka.gov.in.
* All 9,136 registered projects are loaded; full detail pages for 3,251 (every ongoing, withdrawn, revoked and
  transferred project, and a sample of the rest).
* Decision support, not advice: the application highlights issues to look into and says so on every page.

## Existing systems

| System | What it offers | Gap this project fills |
|---|---|---|
| K-RERA portal | the official, complete record for each project | no comparison, no builder history across projects, no risk view, dates in mixed formats |
| Property listing sites | listings, prices, photos | marketing data supplied by sellers; no regulatory filings, delays or complaints |
| Reading the RERA filings manually | full detail | hours per project; quarterly money figures are hard to interpret |

## Requirements

### Functional

* Search projects by name, builder, RERA number or taluk; filter by district, status, health score band and ML band.
* Show each project's records, health score with breakdown, red flags, ML estimate with factors, timeline, quarterly
  progress and money, complaints and builder record.
* Show each builder's record across all its projects.
* Explain a project in plain language and answer questions from its records only.
* Let users watch projects (notified when the score moves) and report problems.
* Classify complaints automatically, with a review queue for uncertain results.
* Provide read-only SQL queries demonstrating database features.

### Non-functional

* Correctness: constraints reject inconsistent data; derived values are generated columns.
* Explainability: every score component and flag is stored with its figures.
* Repeatability: the database is rebuilt from stored pages by one command; AI responses are cached.
* Courtesy to the portal: 1.5 s between requests; each page fetched once.
* Privacy: complainants' names are not stored.

### Software and hardware

| | Used |
|---|---|
| Databases | PostgreSQL 16, MongoDB 7 (Docker) |
| Backend | Python 3.10+ (tested on 3.15), FastAPI, psycopg2, pymongo |
| Scraping / parsing | httpx, BeautifulSoup, lxml |
| ML | scikit-learn, pandas, rapidfuzz |
| AI | Gemini 3.8 Flash on Vertex AI (google-genai) |
| Frontend | React 18, React Router, Chart.js, Vite (Node 18+) |
| Machine | developed on Windows 11, 16 GB RAM; the ETL can be limited to 2 worker processes on smaller machines |

## Testing

| What | How | Result |
|---|---|---|
| API | `python -m tests.test_api`: every endpoint against the live database, AI forced offline | passes |
| Parser | `python -m etl.parse` self-checks: Devanagari dates, date ranges, quarter-end dates, unit types, status split | passes |
| Complaint matcher | `python -m ml.match` self-checks on the cases the first version got wrong | passes |
| Data load | all rows that break a constraint are logged to `etl_rejects` | 6 bad finance rows, 0 projects rejected |
| ML | 5-fold cross-validation and a temporal split against a logistic baseline; calibration table | see scoring-and-ml.md |
| Concurrency | 48 parallel API requests on a freshly started server | all succeed |
| UI | main pages opened in Chrome (home, projects, project, builders, builder, review, SQL Explorer, scoring), console checked, tabs, paging and questions exercised | no errors |

Bugs found by testing and fixed (useful for the report's testing chapter):

| Symptom | Cause | Fix |
|---|---|---|
| Page went blank on every route change | `window.scrollTo` returns a Promise in current Chrome; an expression-bodied React effect returned it and React called it as a cleanup | all effects use block bodies; an error boundary contains page crashes |
| "unkeyed connection" on a cold server | two threads created two connection pools at once | locked pool initialisation |
| "connection pool exhausted" under load | 10 connections, up to 40 request threads | requests wait on a semaphore for a free connection |
| `auto_approved` could never be stored | column was `VARCHAR(12)`, the value has 13 characters | widened to 15 |
| Complaints linked to the wrong builder | substring fuzzy matching ("Sree Krishna Developers" → project "KRISHNA") | whole-name matching, phase numbers must agree, distinctive-word comparison for builders |
| AI called the 78% distress estimate a "probability of completion" | the context field was a bare `probability` | renamed `probability_of_trouble` with its meaning; prompt states it is not a completion chance |
| One negative cost figure rejected a whole project | constraint failure inside the project's savepoint | only the bad finance row is dropped and logged |
| Rebuilds re-called Gemini for every complaint | cache keyed per batch of 40 texts | per-text cache, backfilled from the audit trail |

## Results

| | |
|---|---|
| Projects | 9,136 loaded; 3,251 scored; 2,281 of 2,283 ongoing projects scored |
| Health score bands | 1,556 Low, 1,553 Moderate, 142 High |
| Distress model | AUC 0.73 (cross-validated), 0.67 on later projects; High band 90.9% observed distress on held-out projects |
| Anomaly finder | 94 unusual quarterly reports among 1,864 projects |
| Complaints | 6,941; 2,642 linked to a project by matching; 5,889 categorised automatically, 1,052 for review |
| Rules vs ML | 363 strong disagreements, listed for a closer look |
| Typical API response | 50-60 ms for a project search |

Screenshots of every main page, each explained: [screenshots.md](screenshots.md).

## Conclusion

Public regulatory data becomes far more useful once it sits in a well-designed database. Normalisation, keys and
CHECK constraints kept a messy source (two page layouts, three date formats, data-entry errors) consistent; stored
functions and triggers made the risk score explainable and auditable; MongoDB held what did not fit the relational
model. Machine learning added evidence the rules cannot see, such as a builder's history before a project starts,
and the two signals were kept separate so that their disagreements stay visible. The language model was useful
only once it was tightly grounded and its output reviewed.

## Future work

* Calibrate the rule weights against observed outcomes instead of setting them by hand.
* Fetch the remaining ~5,900 completed and lapsed projects' detail pages to extend builder histories.
* Re-scrape on a schedule and use point-in-time scoring to show how each project's risk changed.
* Parse litigation PDFs and co-promoter tables, which the portal publishes only as documents.
* Extend to other states' RERA portals (the schema is not Karnataka-specific apart from the ETL).
* User accounts and authentication (the demo uses fixed users).

## References

1. The Real Estate (Regulation and Development) Act, 2016, Government of India.
2. Karnataka Real Estate (Regulation and Development) Rules, 2017.
3. Karnataka Real Estate Regulatory Authority portal, https://rera.karnataka.gov.in (data accessed November 2026).
4. PostgreSQL 16 documentation, https://www.postgresql.org/docs/16/.
5. MongoDB 7 manual, https://www.mongodb.com/docs/manual/.
6. F. Pedregosa et al., "Scikit-learn: Machine Learning in Python", Journal of Machine Learning Research 12, 2011.
7. F. T. Liu, K. M. Ting, Z.-H. Zhou, "Isolation Forest", IEEE International Conference on Data Mining, 2008.
8. G. Ke et al., "LightGBM: A Highly Efficient Gradient Boosting Decision Tree", NeurIPS 2017 (the histogram-based
   method behind scikit-learn's HistGradientBoostingClassifier).
9. RapidFuzz documentation, https://rapidfuzz.github.io/RapidFuzz/.
10. FastAPI documentation, https://fastapi.tiangolo.com/.
11. React documentation, https://react.dev/.
12. Google Cloud, Gemini on Vertex AI documentation, https://cloud.google.com/vertex-ai/generative-ai/docs.
