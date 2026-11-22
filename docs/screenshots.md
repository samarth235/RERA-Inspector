# Screenshots

Taken from the running application (http://localhost:8000) on 22 November 2026, on the real Karnataka data.
Each image is 1568 px wide; open it at full size to read the figures. The example projects are
**Godrej Woodland** (an ongoing project with 31 complaints), **Prestige King's County** (unusual withdrawals) and
**Zenith** (a project with only its registration entry loaded).

Not shown, by choice: Compare, Watchlist, SQL Explorer and How scoring works.

## Home

### 1. Search first
![Home page with search box and totals](screenshots/01-home.jpg)

The page opens with what a buyer comes to do: search for a project, builder, RERA number or taluk. Below it, the
size of the data set: 9,136 registered projects, 3,251 of them scored from full portal details, 5,717 builders and
6,941 complaints, all scraped from the K-RERA portal.

### 2. What goes wrong, what buyers complain about
![Most common red flags and complaint categories](screenshots/02-home-insights.jpg)

Left: the red flags raised most often across all scored projects (a `GROUP BY` over `red_flag` joined to each
project's latest score). Right: complaints grouped by the category Gemini assigned; "Unclassified" are the ones still
waiting in the review queue.

### 3. Being looked at, and districts
![Most viewed projects and district summary](screenshots/03-home-activity-districts.jpg)

Left: the most viewed projects this week, computed by a **MongoDB aggregation pipeline** over the activity log
(`$match` → `$group` → `$sort`). Right: projects, scored projects and the average health score per district, from
PostgreSQL.

## Projects list

### 4. Ongoing tab
![Projects list, Ongoing tab](screenshots/04-projects-ongoing.jpg)

Projects are split into status tabs, each with its count under the current filters: Ongoing (default, the ones a
buyer can still buy into), Completed, Past deadline, Withdrawn or revoked, Transferred, All. Sorted by newest
registration first, so projects registered on 20 Nov 2026 are at the top. Every row shows both the rule-based
**health score** and the **ML estimate**, which are separate signals.

### 5. Withdrawn or revoked tab
![Projects list, Withdrawn or revoked tab](screenshots/05-projects-withdrawn.jpg)

The same list on another tab. These registrations were pulled by the authority or withdrawn by the builder, so
their health score is capped at 40 (High risk), and the ML estimate agrees (99%). Filters for district, health score
band, ML band and sort order apply to every tab.

## Project page

### 6. Project header
![Project header](screenshots/06-project-header.jpg)

Name, status, RERA registration number, builder (linked to its page), location, type and number of units, with
options to watch or compare the project.

### 7. What the scores look at
![Key facts behind the scores](screenshots/07-project-key-facts.jpg)

Before any score, the records it is based on, in five groups: registration and delays (the promised date passed
11 months ago), construction (89% complete, reports filed, NOCs granted), sales and money (paid in, withdrawn,
spent), complaints on the project (31 filed, 28 open) and the builder's track record (18 projects, 67 complaints).
The last line of each group says which score uses it.

### 8. Two separate scores
![Health score and ML estimate side by side](screenshots/08-project-two-scores.jpg)

Left, solid panel: the **health score** (55, Moderate) from fixed rules in the database, with its rank in the
district and each of the five weighted parts with what it measures, its score, weight and points. Each red flag sits
under the part it lowers: the missed completion date and the expiring registration are under Delay.
Right, dashed panel: the **ML estimate** (78% of similar past projects ran into trouble) with the factors that moved
it, red up and green down, in plain units ("59 months", "Plotted"), and the model's measured accuracy.

### 9. The rest of the breakdown
![Lower half of the health score breakdown](screenshots/09-project-score-breakdown.jpg)

Complaints score 0 because 28 complaints are unresolved (severity weight 242); the builder record loses points for a
disclosed litigation. The weighted points add up to the total of 55.

### 10. Warnings that do not change the number
![Other warnings including the QPR anomaly](screenshots/10-project-other-warnings.jpg)

Prestige King's County. Some evidence is shown but does not change the score: the **Isolation Forest** found its
latest quarterly report unusual ("withdrawn 33.78x what buyers paid in, typical 0.76x"), and a rule found
₹114.37 crore withdrawn against ₹3.39 crore collected from buyers. Amounts are formatted by the SQL function
`inr_text()`.

### 11. Explanation in plain words
![Gemini explanation of the project](screenshots/11-project-ai-explanation.jpg)

Written by Gemini 3.8 Flash using only this project's records, red flags and ML evidence. It explains the score and
does not set it, presents the ML figure as a share of similar past projects, and ends with concrete questions to
put to the builder or K-RERA.

### 12. Questions answered from the records only
![Grounded questions and answers](screenshots/12-project-ai-questions.jpg)

The first answer gives the open complaints by category and lists the exact facts it used. The second ("Who is the
architect?") is not in the records, so it says so and is marked "not in the records" instead of guessing.

### 13. Timeline
![Project timeline](screenshots/13-project-timeline.jpg)

Registration, construction start, the Section 6 extension, the promised completion date (in red, it has passed) and
each quarterly progress report with its completion percentage, merged in date order up to today.

### 14. Progress and money
![Construction progress and money charts](screenshots/14-project-progress-money.jpg)

From the builder's quarterly reports to K-RERA (Prestige King's County). Left: construction completion by quarter;
it falls from 80% to 73%, which the anomaly finder also noticed. Right: money collected from buyers (green),
withdrawn from the project account (red) and spent on construction (grey) per quarter.

### 15. Complaints, 10 per page
![Complaint list with pagination](screenshots/15-project-complaints.jpg)

Each complaint's filing date and number, text, AI-assigned category and status as published by K-RERA. Ten per
page, newest first ("Showing 1-10 of 31", page 1 of 4). A buyer can also report a problem here; it is stored with
`data_origin = 'user'` and classified.

### 16. Records
![Builder, escrow and registration records](screenshots/16-project-records.jpg)

Builder (PAN, company number, years on K-RERA), the project account (escrow) bank, registration details, cost,
approving authority, address and the status of each applicable NOC.

### 17. Full portal record from MongoDB
![Raw portal record stored in MongoDB](screenshots/17-project-portal-record-mongodb.jpg)

Everything parsed from the portal page, stored as one MongoDB document keyed by the RERA number. It holds the
sections the relational tables leave out (towers, professionals, documents, land owners), whose shape differs
between the portal's two page layouts.

### 18. A project that is not scored
![Index-only project with ML estimate but no health score](screenshots/18-project-not-scored.jpg)

Zenith has only its registration entry loaded, not its full portal details, so the health panel says it is not
scored instead of showing a misleading number. The ML estimate still works, because it only needs
registration-time facts.

## Builders

### 19. Builders list
![Builders sorted by complaints](screenshots/19-builders.jpg)

All 5,717 builders with their record across K-RERA: projects, completed, withdrawn or lapsed, past deadline,
complaints and average health score; here sorted by most complaints. Builders are de-duplicated by PAN.

### 20. Builder page
![Builder detail page](screenshots/20-builder-detail.jpg)

Godrej Properties Ltd: a one-line summary, identity (PAN, company number, address), and every project with its
status, promised date, health score, ML estimate and open complaints. Several projects score Low risk on the rules
but High on the ML estimate: an example of the two signals disagreeing.

## Review queue

### 21. AI suggestions waiting for a person
![Review queue](screenshots/21-review-queue.jpg)

Complaint categories Gemini was not sure about (below 0.85 confidence), least confident first, with its reason. A
reviewer can approve, pick a different category, or reject. Approving writes the category to the verified table in
one transaction; nothing from the AI becomes verified data without high confidence or a reviewer.
