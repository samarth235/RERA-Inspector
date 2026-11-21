"""Generate db/04_sample_data.sql : a deterministic, FICTIONAL demo data set.

All promoters, projects, registration numbers and complaints below are invented
for demonstration. They do not describe any real company or project.

Usage:  python3 scripts/generate_sample_data.py
"""
from __future__ import annotations

import random
from datetime import date, timedelta
from pathlib import Path

random.seed(42)
TODAY = date(2026, 11, 21)
OUT = Path(__file__).resolve().parent.parent / "db" / "04_sample_data.sql"


def q(v) -> str:
    """SQL literal."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return str(round(v, 2)) if isinstance(v, float) else str(v)
    if isinstance(v, date):
        return f"'{v.isoformat()}'"
    return "'" + str(v).replace("'", "''") + "'"


def row(*vals) -> str:
    return "(" + ", ".join(q(v) for v in vals) + ")"


def quarter_ends(start: date, until: date):
    y, m = start.year, ((start.month - 1) // 3 + 1) * 3
    while True:
        d = date(y, m, 31 if m in (3, 12) else 30)
        if d > until:
            return
        if d >= start:
            yield d
        m += 3
        if m > 12:
            m, y = 3, y + 1


# ---------------------------------------------------------------------------
# Master data
# ---------------------------------------------------------------------------
LOCATIONS = [  # state, district, locality, pincode
    ("Karnataka", "Bengaluru Urban", "Whitefield", "560066"),
    ("Karnataka", "Bengaluru Urban", "Sarjapur Road", "562125"),
    ("Karnataka", "Bengaluru Urban", "Hebbal", "560024"),
    ("Karnataka", "Bengaluru Rural", "Devanahalli", "562110"),
    ("Karnataka", "Bengaluru Urban", "Yelahanka", "560064"),
    ("Karnataka", "Bengaluru Urban", "Electronic City", "560100"),
    ("Karnataka", "Bengaluru Urban", "Bannerghatta Road", "560076"),
    ("Maharashtra", "Pune", "Hinjewadi", "411057"),
    ("Maharashtra", "Pune", "Wakad", "411057"),
    ("Maharashtra", "Thane", "Ghodbunder Road", "400615"),
    ("Telangana", "Rangareddy", "Gachibowli", "500032"),
    ("Telangana", "Rangareddy", "Kondapur", "500084"),
]

PROMOTERS = [  # name, entity, cin, exp_total, exp_post, street, city, pin, phones
    ("Skyline Habitat Developers Pvt Ltd", "Company", "U45200KA2004PTC034511", 22, 9,
     "14 Residency Road", "Bengaluru", "560025", ["+919845000101", "+918041000101"]),
    ("Greenfield Infra LLP", "LLP", "AAB-1234", 12, 8,
     "88 Bellary Road", "Bengaluru", "560024", ["+919845000202"]),
    ("Nandi Crest Builders Pvt Ltd", "Company", "U70102KA2011PTC059876", 14, 6,
     "3rd Cross, Jayanagar", "Bengaluru", "560041", ["+919845000303"]),
    ("Coastal Homes and Estates Pvt Ltd", "Company", "U45400MH2009PTC191234", 17, 9,
     "Eastern Express Highway", "Thane", "400601", ["+919820000404", "+912225000404"]),
    ("Vrindavan Realty", "Partnership", None, 8, 6,
     "Road No 2, Banjara Hills", "Hyderabad", "500034", ["+919849000505"]),
]

# profile -> speed (progress multiplier), sales multiplier, late-filing probability
PROFILES = {
    "good":      dict(speed=1.02, sales=1.05, late=0.05),
    "mid":       dict(speed=0.82, sales=0.75, late=0.25),
    "bad":       dict(speed=0.55, sales=0.45, late=0.60),
    "completed": dict(speed=1.10, sales=1.10, late=0.05),
}

UNIT_MIX = {
    "Residential": [("1BHK", 55, 0.2), ("2BHK", 85, 0.5), ("3BHK", 120, 0.3)],
    "Commercial":  [("Office", 150, 0.7), ("Shop", 40, 0.3)],
    "Plotted":     [("Plot", 150, 1.0)],
    "Mixed":       [("2BHK", 85, 0.6), ("Shop", 40, 0.4)],
}

#  name, promoter#, location#, type, start, promised, units, profile, status
PROJECTS = [
    ("Skyline Aurora Residences", 1, 1, "Residential", date(2022, 4, 1), date(2026, 12, 31), 320, "good", "Ongoing"),
    ("Skyline Meadows", 1, 2, "Residential", date(2019, 7, 1), date(2023, 6, 30), 240, "completed", "Completed"),
    ("Skyline Tech Park One", 1, 8, "Commercial", date(2023, 1, 1), date(2027, 6, 30), 120, "good", "Ongoing"),
    ("Greenfield Lakeview", 2, 3, "Residential", date(2021, 10, 1), date(2025, 12, 31), 410, "mid", "Ongoing"),
    ("Greenfield Orchard Plots", 2, 4, "Plotted", date(2023, 6, 1), date(2026, 6, 30), 180, "mid", "Ongoing"),
    ("Nandi Crest Heights", 3, 5, "Residential", date(2020, 1, 1), date(2023, 12, 31), 360, "bad", "Ongoing"),
    ("Nandi Crest Galleria", 3, 6, "Mixed", date(2022, 1, 1), date(2025, 9, 30), 150, "bad", "Stalled"),
    ("Coastal Bay Towers", 4, 10, "Residential", date(2021, 4, 1), date(2025, 3, 31), 520, "mid", "Ongoing"),
    ("Coastal Serene", 4, 9, "Residential", date(2023, 10, 1), date(2027, 12, 31), 280, "good", "Ongoing"),
    ("Vrindavan Greens", 5, 11, "Residential", date(2022, 7, 1), date(2026, 6, 30), 200, "mid", "Ongoing"),
    ("Vrindavan Courtyard", 5, 12, "Residential", date(2024, 1, 1), date(2028, 3, 31), 160, "good", "Ongoing"),
    ("Greenfield Signature", 2, 7, "Residential", date(2024, 4, 1), date(2028, 6, 30), 300, "good", "Ongoing"),
]

REG_EXTENSIONS = {  # project# -> [(new_valid_upto, reason, granted_on)]
    4: [(date(2026, 12, 31), "Delay in power and water connections from utilities", date(2025, 11, 20))],
    6: [(date(2024, 12, 31), "Force majeure: COVID-19 lockdown and labour shortage", date(2023, 11, 15)),
        (date(2026, 12, 31), "Delay in obtaining revised environmental clearance", date(2024, 12, 10))],
    8: [(date(2026, 3, 31), "Slow-down due to funding constraints", date(2025, 2, 25))],
}

COMPLAINT_TEXT = {
    "Possession Delay": [
        "Possession of my flat was promised by {d} as per the agreement for sale. The builder has not handed over the unit and keeps giving new dates. I request possession with delay interest.",
        "Even after paying 95 percent of the consideration, the promoter has not completed the tower. Work at site has slowed down for months.",
    ],
    "Refund Not Paid": [
        "I cancelled my booking because of the delay and requested a refund of my advance. The promoter has not refunded the amount even after repeated reminders.",
    ],
    "Construction Quality": [
        "There are seepage and cracks in the walls of the completed floors. The quality of plastering and waterproofing is very poor.",
        "Lift installation is incomplete and the staircase railing is unsafe. Concrete work shows visible honeycombing.",
    ],
    "Deviation from Sanctioned Plan": [
        "The promoter has added two extra floors which are not in the sanctioned building plan, and reduced the open space promised in the brochure.",
    ],
    "Amenities Not Provided": [
        "The clubhouse and swimming pool shown in the brochure have not been built. Landscaping work has not started.",
    ],
    "Title or Land Dispute": [
        "A civil suit is pending regarding the ownership of the land on which the project is built. The promoter did not disclose this at the time of booking.",
    ],
    "Unfair Payment Demand": [
        "The builder has demanded an escalation charge of 8 percent which is not part of the agreement for sale, and is threatening to cancel my allotment.",
    ],
    "Maintenance and Handover": [
        "The association has not been handed over the common areas and corpus fund even after a year of occupancy.",
    ],
    "Agreement or Documentation": [
        "The sale deed has not been registered despite full payment. The promoter is delaying execution of the conveyance deed.",
    ],
}

PROFILE_COMPLAINTS = {  # profile -> (count, share still unresolved)
    "good": (2, 0.0), "completed": (3, 0.0), "mid": (6, 0.5), "bad": (12, 0.75),
}

STATE_CODE = {"Karnataka": "KA", "Maharashtra": "MH", "Telangana": "TS"}


def rera_no(state: str, idx: int, start: date) -> str:
    if state == "Karnataka":
        return f"PRM/KA/RERA/1251/{300 + idx}/PR/{start:%y%m%d}/{4000 + idx * 37:06d}"
    if state == "Maharashtra":
        return f"P5{2100 + idx:04d}{30000 + idx * 211:05d}"
    return f"P024{idx:04d}{1000 + idx * 13:04d}"


def main() -> None:
    out: list[str] = [
        "-- AUTO-GENERATED by scripts/generate_sample_data.py -- FICTIONAL DEMO DATA",
        "SET search_path TO rera, public;",
        "SET rera.auto_score = 'off';",
        "BEGIN;",
    ]
    out.append("INSERT INTO location (state, district, locality, pincode) VALUES\n  "
               + ",\n  ".join(row(*l) for l in LOCATIONS) + ";")
    out.append("INSERT INTO promoter (name, entity_type, cin_llpin, exp_years_total, exp_years_post_rera, street, city, pincode) VALUES\n  "
               + ",\n  ".join(row(*p[:8]) for p in PROMOTERS) + ";")
    phones = [row(i + 1, ph) for i, p in enumerate(PROMOTERS) for ph in p[8]]
    out.append("INSERT INTO promoter_phone (promoter_id, phone_no) VALUES\n  " + ",\n  ".join(phones) + ";")

    proj_rows, escrow, approvals, borrow, qpr, inv, fin, work, complaints = [], [], [], [], [], [], [], [], []
    cno = 0
    for i, (name, prom, loc, ptype, start, promised, units, prof, status) in enumerate(PROJECTS, start=1):
        pf = PROFILES[prof]
        state = LOCATIONS[loc - 1][0]
        proj_rows.append(row(rera_no(state, i, start), name, ptype, status, start, promised,
                             promised + timedelta(days=180), units, loc, prom))

        # escrow : Nandi Crest projects are non-compliant
        escrow.append(row(i, random.choice(["State Bank of India", "HDFC Bank", "Canara Bank", "ICICI Bank", "Axis Bank"]),
                          70, prom != 3))

        # approvals (type ids 1-5 mandatory, 6-9 optional)
        for t in range(1, 10):
            applied = start - timedelta(days=420 - t * 40)
            granted = applied + timedelta(days=random.randint(45, 160))
            valid = None
            st = "Granted"
            if t == 4:
                valid = granted + timedelta(days=10 * 365)
            if t in (6, 7, 8) and random.random() < 0.3:
                continue
            if t == 9:  # occupancy certificate only once complete
                if status != "Completed":
                    continue
                applied, granted, valid = promised - timedelta(days=60), promised + timedelta(days=75), None
            if prof == "mid" and t == 5:
                st, granted, valid = "Applied", None, None          # Fire NOC pending
            if prof == "bad" and t == 4:
                valid = date(2025, 1, 15)                           # EC lapsed
                st = "Expired"
            if prof == "bad" and t == 5:
                st, granted, valid = "Applied", None, None
            if name == "Nandi Crest Galleria" and t == 3:
                st, granted, valid = "Rejected", None, None
            approvals.append(row(i, t, st, applied, granted, valid))

        # borrowings
        est_cost = units * random.randint(52, 68) * 100_000.0
        loan = est_cost * (0.55 if prof == "bad" else random.uniform(0.15, 0.35))
        outstanding = loan * (0.95 if prof == "bad" else (0.0 if prof == "completed" else random.uniform(0.3, 0.7)))
        borrow.append(row(i, random.choice(["HDFC Capital", "SBI Realty Finance", "Bajaj Housing Finance", "Tata Capital"]),
                          round(loan, 2), round(outstanding, 2)))

        # quarterly updates
        mix = UNIT_MIX[ptype]
        sanctioned = [max(1, round(units * share)) for _, _, share in mix]
        sanctioned[-1] = units - sum(sanctioned[:-1])
        pct, taken_frac = 0.0, 0.0
        span = (promised - start).days
        stop = min(TODAY - timedelta(days=50), promised + timedelta(days=200)) if status == "Completed" else TODAY - timedelta(days=37)
        for qe in quarter_ends(start + timedelta(days=60), stop):
            elapsed = min(1.0, (qe - start).days / span)
            target = elapsed * 100 * pf["speed"] + random.uniform(-3, 3)
            if prof == "bad" and qe > date(2024, 6, 30):
                target = pct + random.uniform(0, 1.5)              # work has nearly stopped
            pct = round(min(100.0, max(pct, target)), 2)
            if status == "Completed" and qe >= promised:
                pct = 100.0
            due = qe + timedelta(days=15)
            r = random.random()
            if r < pf["late"]:
                filed = due + timedelta(days=random.randint(10, 75))
                if prof == "bad" and qe >= date(2026, 3, 31):
                    filed = None
            else:
                filed = due - timedelta(days=random.randint(0, 10))
            if filed and filed > TODAY:
                filed = None
            exp_comp = promised if pct >= elapsed * 100 - 5 else promised + timedelta(days=int((elapsed * 100 - pct) * 12))
            qpr.append(row(i, qe, due, filed, pct, exp_comp))

            taken_frac = min(0.98, max(taken_frac, (elapsed ** 0.7) * pf["sales"] + random.uniform(-0.02, 0.02)))
            for (ut, area, _), sanc in zip(mix, sanctioned):
                took = int(sanc * taken_frac)
                sold = int(took * 0.7)
                inv.append(row(i, qe, ut, float(area), sanc, took - sold, sold))

            cost = est_cost * pct / 100 * random.uniform(0.95, 1.02)
            withdrawn = cost * (1.18 if prof == "bad" and qe > date(2024, 1, 1) else random.uniform(0.85, 0.98))
            price = est_cost / units * 1.35
            taken_units = int(units * taken_frac)
            collect = {"good": 1.0, "completed": 1.0, "mid": 0.75, "bad": 0.35}[prof]
            receivables = taken_units * price * max(0.05, 1 - pct / 100) * collect
            fin.append(row(i, qe, round(est_cost, 2), round(cost, 2), round(withdrawn, 2),
                           round(receivables, 2), round(max(0.0, est_cost - cost), 2)))

            for item in range(1, 13):
                lo = (item - 1) * 6.5
                item_pct = max(0.0, min(100.0, (pct - lo) / 30 * 100))
                work.append(row(i, qe, item, round(item_pct, 2), item_pct < 100,
                                promised if item_pct < 100 else None))

        # complaints
        n, unresolved_share = PROFILE_COMPLAINTS[prof]
        cats = list(COMPLAINT_TEXT)
        weights = [5, 2, 3, 1, 2, 1, 2, 1, 1] if prof != "completed" else [0, 0, 2, 0, 2, 0, 0, 3, 2]
        for k in range(n):
            cno += 1
            cat = random.choices(cats, weights=weights)[0]
            text = random.choice(COMPLAINT_TEXT[cat]).format(d=promised.strftime("%B %Y"))
            filed = start + timedelta(days=random.randint(365, max(400, (min(TODAY, promised + timedelta(days=500)) - start).days - 30)))
            filed = min(filed, TODAY - timedelta(days=10))
            open_ = k < round(n * unresolved_share)
            stc = random.choice(["Open", "Hearing"]) if open_ else random.choice(["Resolved", "Resolved", "Dismissed"])
            resolved = None if open_ else min(TODAY, filed + timedelta(days=random.randint(60, 300)))
            outcome = None if open_ else ("Order in favour of complainant; promoter directed to comply"
                                          if stc == "Resolved" else "Dismissed for want of evidence")
            cat_id = cats.index(cat) + 1
            # leave the newest open complaints of troubled projects unclassified for the AI demo
            if open_ and prof == "bad" and k < 2:
                cat_id = None
            st_code = STATE_CODE[state]
            complaints.append(row(f"CMP/{st_code}/{filed.year}/{cno:05d}", i, cat_id, text,
                                  "Possession with interest" if "Delay" in cat else "Directions to promoter",
                                  filed, stc, outcome, resolved))

    out.append("INSERT INTO project (rera_reg_no, name, project_type, status, start_date, promised_completion, reg_valid_upto, total_units, location_id, promoter_id) VALUES\n  "
               + ",\n  ".join(proj_rows) + ";")
    out.append("INSERT INTO project_copromoter (project_id, promoter_id, share_pct) VALUES (10, 2, 30.00), (12, 5, 15.00);")
    out.append("INSERT INTO escrow_account (project_id, bank_name, min_deposit_pct, is_compliant) VALUES\n  " + ",\n  ".join(escrow) + ";")
    out.append("INSERT INTO project_approval (project_id, type_id, status, applied_on, granted_on, valid_until) VALUES\n  " + ",\n  ".join(approvals) + ";")
    out.append("INSERT INTO borrowing (project_id, lender_name, amount_borrowed, outstanding_amount) VALUES\n  " + ",\n  ".join(borrow) + ";")
    out.append("INSERT INTO quarterly_update (project_id, quarter_end, due_date, filed_on, overall_pct_done, expected_completion) VALUES\n  " + ",\n  ".join(qpr) + ";")
    out.append("INSERT INTO inventory_snapshot (project_id, quarter_end, unit_type, carpet_area_sqm, sanctioned_units, booked_units, sold_units) VALUES\n  " + ",\n  ".join(inv) + ";")
    out.append("INSERT INTO financial_progress (project_id, quarter_end, est_total_cost, cost_incurred, amount_withdrawn, receivables, balance_to_complete) VALUES\n  " + ",\n  ".join(fin) + ";")
    out.append("INSERT INTO work_progress (project_id, quarter_end, item_id, pct_done, is_proposed, expected_completion) VALUES\n  " + ",\n  ".join(work) + ";")
    out.append("INSERT INTO complaint (complaint_no, project_id, category_id, description, relief_sought, filed_on, status, outcome, resolved_on) VALUES\n  " + ",\n  ".join(complaints) + ";")

    ext = [row(p, nv, r, g) for p, lst in REG_EXTENSIONS.items() for nv, r, g in lst]
    out.append("INSERT INTO reg_extension (project_id, new_valid_upto, reason, granted_on) VALUES\n  " + ",\n  ".join(ext) + ";")

    out.append("""INSERT INTO litigation (case_no, court, status, filed_on, project_id, promoter_id) VALUES
  ('WP 11872/2024', 'High Court of Karnataka', 'Pending', '2024-06-12', 6, 3),
  ('CC 2231/2025', 'National Consumer Disputes Redressal Commission', 'Pending', '2025-03-04', 6, 3),
  ('OS 4410/2025', 'City Civil Court, Bengaluru', 'Pending', '2025-08-19', 7, 3),
  ('WP 9921/2025', 'High Court of Bombay', 'Pending', '2025-05-30', 8, 4),
  ('OS 1187/2022', 'City Civil Court, Bengaluru', 'Disposed', '2022-02-10', 4, 2);""")
    out.append("COMMIT;")

    # point-in-time score history: one score per project per quarter (after QPR due date),
    # computed chronologically so the builder component can use peers' earlier scores
    out.append("""
-- Rebuild score history quarter by quarter, then compute today's score.
DO $$
DECLARE d DATE; r RECORD;
BEGIN
    FOR d IN SELECT generate_series(DATE '2024-04-20', DATE '2026-10-20', INTERVAL '3 months')::DATE LOOP
        FOR r IN SELECT project_id FROM project WHERE start_date + 120 < d ORDER BY project_id LOOP
            PERFORM compute_health_score(r.project_id, d);
        END LOOP;
    END LOOP;
    PERFORM recompute_all_scores();
END $$;

INSERT INTO watchlist (user_id, project_id) VALUES (1, 1), (1, 4), (1, 6), (2, 8);
RESET rera.auto_score;
""")
    OUT.write_text("\n\n".join(out) + "\n")
    print(f"wrote {OUT} ({len(qpr)} QPRs, {len(complaints)} complaints)")


if __name__ == "__main__":
    main()
