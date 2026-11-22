"""Parse raw K-RERA portal HTML (from Mongo raw_pages) into plain dicts.

Pure functions, no DB access. Dates come back as datetime.date, numbers as float/int.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from bs4 import BeautifulSoup

_DEVANAGARI = str.maketrans("०१२३४५६७८९", "0123456789")


def clean(s: str | None) -> str | None:
    if s is None:
        return None
    s = re.sub(r"\s+", " ", s.translate(_DEVANAGARI)).strip()
    return s or None


def to_date(s: str | None) -> date | None:
    """dd-mm-yyyy / dd/mm/yyyy (also Devanagari digits); None if unparseable."""
    s = clean(s)
    if not s:
        return None
    m = re.search(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
    if not m:
        return None
    try:
        return date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        return None


def to_num(s: str | None) -> float | None:
    s = clean(s)
    if not s:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", s.replace(",", ""))
    return float(m[0]) if m else None


def date_range(s: str | None) -> tuple[date | None, date | None]:
    """'31-08-2023 - 31-05-2024' -> (old, new); single date -> (None, date)."""
    ds = re.findall(r"\d{1,2}[-/]\d{1,2}[-/]\d{4}", clean(s) or "")
    if len(ds) >= 2:
        return to_date(ds[0]), to_date(ds[1])
    return (None, to_date(ds[0])) if ds else (None, None)


def _t(el) -> str:
    return clean(el.get_text(" ", strip=True)) or "" if el else ""


def kv_pairs(root) -> list[tuple[str, str]]:
    """Portal layout: <div><p class="text-right">Label :</p></div><div>value</div>."""
    out = []
    for p in root.select("p.text-right"):
        label = _t(p).rstrip(" :")
        col = p.find_parent("div")
        nxt = col.find_next_sibling("div") if col else None
        out.append((label, _t(nxt)))
    return out


def kv_first(pairs, label: str) -> str | None:
    for k, v in pairs:
        if k.lower().startswith(label.lower()):
            return v or None
    return None


def table_rows(tbl) -> list[dict]:
    heads = [_t(th) for th in tbl.find_all("th")]
    rows = []
    for tr in tbl.select("tbody tr") or tbl.find_all("tr"):
        tds = tr.find_all("td")
        if tds:
            rows.append({h or f"c{i}": _t(td) for i, (h, td) in enumerate(zip(heads or [""] * len(tds), tds))}
                        if heads else {f"c{i}": _t(td) for i, td in enumerate(tds)})
    return rows


# ---------------------------------------------------------------- index row
STATUS_WORDS = ("APPROVED", "WITHDRAWN", "REVOKED", "TRANSFERED", "REJECTED")


def split_status(s: str | None) -> tuple[str | None, str | None]:
    s = clean(s) or ""
    for w in STATUS_WORDS:
        if s.upper().startswith(w):
            return w, clean(s[len(w):])
    return (s or None), None


def parse_index_row(r: dict) -> dict:
    row = r["row"]
    status, reason = split_status(row.get("STATUS"))
    covid = date_range(row.get("COVID-19 EXTENSION DATE"))
    sec6 = date_range(row.get("SECTION 6 EXTENSION DATE"))
    further = date_range(row.get("FURTHER EXTENSION DATE"))
    return {
        "ack_no": r["_id"], "reg_no": clean(r.get("reg_no")), "internal_id": r.get("internal_id"),
        "name": clean(row.get("PROJECT NAME")), "promoter": clean(row.get("PROMOTER NAME")),
        "portal_status": status, "status_reason": reason,
        "district": clean(r.get("district")), "taluk": clean(r.get("taluk")),
        "portal_type": clean(r.get("project_type")),
        "applied_on": to_date(row.get("APPLIED ON")), "approved_on": to_date(row.get("APPROVED ON")),
        "proposed_completion": to_date(row.get("PROPOSED COMPLETION DATE")),
        "original_completion": to_date(row.get("PROPOSED COMPLETION DATE AT THE TIME OF REGISTRATION")),
        "extensions": [e for e in (
            ("COVID-19", *covid), ("Section 6", *sec6), ("Further", *further)) if e[2]],
    }


# ---------------------------------------------------------------- details page
QPR_SECTIONS = {   # heading prefix -> work_item category
    "Status of Sub Structure": "Structure", "Status of Super Structure": "Structure",
    "Status of Finishing": "Finishing", "Status of Construction of Internal": "Infrastructure",
    "Status of Construction of External": "Infrastructure", "Status of Amenities": "Amenities",
    "Status of Construction of Common": "Services",
}


def quarter_end(label: str) -> date | None:
    """'Q3 ( 2025-26 )' -> 2025-12-31 (Indian FY: Q1 Apr-Jun)."""
    m = re.search(r"Q([1-4])\s*\(\s*(\d{4})\s*-\s*\d{2,4}\s*\)", label)
    if not m:
        return None
    q, fy = int(m[1]), int(m[2])
    return {1: date(fy, 6, 30), 2: date(fy, 9, 30), 3: date(fy, 12, 31), 4: date(fy + 1, 3, 31)}[q]


def _heading_tables(root) -> list[tuple[str, object]]:
    """Each table paired with the nearest preceding h1 text."""
    out = []
    for tbl in root.find_all("table"):
        h = tbl.find_previous(["h1", "h2", "h3"])
        out.append((_t(h), tbl))
    return out


def unit_key(s: str) -> str:
    """'2 BHK Flats' / '2BHK' -> '2BHK'; 'plot' -> 'PLOT'."""
    s = re.sub(r"\s+", "", (s or "").upper())
    m = re.match(r"(\d(?:\.\d)?BHK)", s)
    return m[1] if m else (s[:20] or "OTHER")


def parse_qpr(panel) -> dict | None:
    head = _t(panel.select_one(".panel-heading"))
    qe = quarter_end(head)
    if not qe:
        return None
    m = re.search(r"Submitted on\s*([\d/-]+)", head) or re.search(r"Submitted on\s*([\d/-]+)", _t(panel))
    body = panel.select_one(".panel-body") or panel
    kv = kv_pairs(body)
    pct = None
    for k, v in kv:
        if k.lower().startswith("percentage of completion of project"):
            pct = to_num(v)
    inv: dict[str, dict] = {}
    cost = {"estimated": None, "incurred": 0.0, "borrowed": None}
    work, nocs = [], []
    for h, tbl in _heading_tables(body):
        rows = table_rows(tbl)
        heads = " ".join(rows[0].keys()) if rows else ""
        if "Total No of Units Booked" in heads or "Total Units Booked" in heads:
            for r in rows:
                vals = list(r.values())
                ut = vals[0]
                if ut.lower() in ("total", "overall"):
                    continue
                k = unit_key(ut)
                d = inv.setdefault(k, {"unit_type": k, "units": 0, "booked": 0})
                d["units"] += int(to_num(vals[1]) or 0)
                d["booked"] += int(to_num(vals[2]) or 0)
        elif h.startswith("Status of Construction Cost"):
            for r in rows:
                vals = list(r.values())
                if len(vals) < 4:
                    continue
                part = vals[1].lower()
                if part.startswith("estimated cost of construction"):
                    cost["estimated"] = to_num(vals[2])
                if "borrowed" in part:
                    cost["borrowed"] = to_num(vals[3])
                else:
                    cost["incurred"] += to_num(vals[3]) or 0
        elif h.startswith("Status of Approvals"):
            for r in rows:
                vals = list(r.values())
                if len(vals) >= 5:
                    nocs.append({"name": vals[1], "applicable": vals[2].lower().startswith("y"),
                                 "status": vals[3] or None, "applied_on": to_date(vals[4])})
        else:
            cat = next((c for pfx, c in QPR_SECTIONS.items() if h.startswith(pfx)), None)
            if cat:
                for r in rows:
                    vals = list(r.values())
                    if len(vals) >= 3 and vals[1]:
                        work.append({"item": vals[1][:100], "category": cat, "pct": to_num(vals[2]),
                                     "est_to": to_date(vals[4]) if len(vals) > 4 else None,
                                     "actual_to": to_date(vals[6]) if len(vals) > 6 else None})
    return {
        "quarter_end": qe, "label": clean(re.sub(r"Details.*", "", head)),
        "filed_on": to_date(m[1]) if m else None, "pct_done": pct,
        "advance_collected": to_num(kv_first(kv, "Total advance amount collected")),
        "amount_withdrawn": to_num(kv_first(kv, "Amount withdrawn from the bank")),
        "litigation": (kv_first(kv, "Any litigations") or "").lower().startswith("y"),
        "cost": cost, "inventory": list(inv.values()), "work": work, "nocs": nocs,
    }


def parse_complaints(pane) -> list[dict]:
    out = []
    if not pane:
        return out
    for tbl in pane.find_all("table"):
        for r in table_rows(tbl):
            v = list(r.values())
            if len(v) >= 8 and v[1]:
                # v[2] = complainant (private individual) -> deliberately not kept
                out.append({"complaint_no": v[1], "filed_on": to_date(v[3]), "subject": v[4],
                            "project_name": v[5], "promoter_name": v[6], "status": v[7],
                            "order_by": v[8] if len(v) > 8 else None})
    return out


def kv_any(pairs, *labels: str) -> str | None:
    """First non-empty value for the first matching label (labels tried in order)."""
    for lb in labels:
        if (v := kv_first(pairs, lb)):
            return v
    return None


def parse_details(html: str) -> dict:
    """Handles both portal layouts: pre-2021 (Project tab = #menu1) and newer
    (#menu1 = Land, #menu2 = Project, #menu4 = Bank). Panes are found by tab label."""
    s = BeautifulSoup(html, "lxml")
    pane = lambda i: s.find(id=i)
    by_label = {}
    for a in s.select("ul.nav-tabs a[data-toggle=tab]"):
        by_label.setdefault(_t(a).lower(), pane(a["href"].lstrip("#")))
    home = by_label.get("promoter details")
    proj = by_label.get("project details")
    bank = by_label.get("bank details") or proj
    land = by_label.get("land details")
    ext = pane("extPlan")
    hk = kv_pairs(home) if home else []
    pk = kv_pairs(proj) if proj else []
    ek = kv_pairs(ext) if ext else []
    bk = kv_pairs(bank) if bank else []
    lk = kv_pairs(land) if land else []

    inventory, cur = [], None
    for k, v in pk:                                   # old layout: repeated KV groups
        if k.startswith("Type of Inventory"):
            cur = {"unit_type": unit_key(v), "label": v, "units": None, "carpet_sqm": None}
            inventory.append(cur)
        elif cur and k.startswith("No of Inventory"):
            cur["units"] = int(to_num(v) or 0)
        elif cur and k.startswith("Carpet Area"):
            cur["carpet_sqm"] = to_num(v)
    if not inventory and proj:                        # new layout: inventory / plot tables
        agg: dict[str, dict] = {}
        for tbl in proj.find_all("table"):
            for r in table_rows(tbl):
                if r.get("Type of Inventory"):
                    k, n, a = unit_key(r["Type of Inventory"]), r.get("No. of Inventory"), r.get("Carpet Area (Sq Mtr)")
                elif "Number of Sites" in r:
                    k, n, a = "PLOT", r["Number of Sites"], None
                else:
                    continue
                d = agg.setdefault(k, {"unit_type": k, "label": k, "units": 0, "carpet_sqm": to_num(a)})
                d["units"] += int(to_num(n) or 0)
        inventory = list(agg.values())
    declared_units = to_num(kv_any(pk, "Total Number of Inventories", "Number of Plots"))
    if not inventory and declared_units:
        inventory = [{"unit_type": "PLOT" if kv_first(pk, "Number of Plots") else "UNIT",
                      "label": None, "units": int(declared_units), "carpet_sqm": None}]

    ext_rows = []   # 'At the time of Registration' / 'Covid Extension' / 'Section 6 Extension' ...
    if proj:
        for tbl in proj.find_all("table"):
            for r in table_rows(tbl):
                v = list(r.values())
                if v and re.search(r"registration|extension", v[0], re.I):
                    ext_rows.append({"kind": v[0], "dates": [d for d in map(to_date, v[1:]) if d]})

    qprs = []
    qp = pane("quarter")
    if qp:
        for panel in qp.select("#accordion > div.panel"):
            if (q := parse_qpr(panel)):
                qprs.append(q)

    comp_tab = s.select_one("#completion")
    return {
        "layout": "new" if land else "old",
        "promoter": {
            "type": kv_any(hk, "Promoter Type", "Type of Firm"),
            "name": kv_any(hk, "Promoter Name", "Name"),
            "pan": (kv_first(hk, "PAN") or "").upper() or None,
            "cin": kv_any(hk, "Company Registration No", "LLP", "Registration Number"),
            "address": kv_any(hk, "Promoter Address", "Address"), "district": kv_first(hk, "District"),
            "pincode": kv_first(hk, "PIN Code"),
        },
        "project": {
            "name": kv_first(pk, "Project Name"), "description": kv_first(pk, "Project Description"),
            "type": kv_first(pk, "Project Type"), "status": kv_first(pk, "Project Status"),
            "start_date": to_date(kv_first(pk, "Project Start Date")),
            "proposed_completion": to_date(kv_any(pk, "Proposed Project Completion Date", "Proposed Completion Date")),
            "land_area_sqm": to_num(kv_first(pk, "Total Area Of Land")),
            "est_construction_cost": to_num(kv_any(pk, "Estimated Cost of Construction", "Cost of Layout Development")),
            "land_cost": to_num(kv_first(pk, "Cost of Land")),
            "total_cost": to_num(kv_first(pk, "Total Project Cost")),
            "address": kv_first(pk, "Project Address"), "district": kv_first(pk, "District"),
            "taluk": kv_first(pk, "Taluk"), "pincode": kv_first(pk, "Pin Code"),
            "approving_authority": kv_first(pk, "Approving Authority"),
            "land_litigation": (kv_first(lk, "Is there any Litigations") or "").upper().startswith("Y"),
        },
        "inventory": inventory,
        "escrow": {"bank": kv_first(bk, "Bank Name"), "branch": kv_first(bk, "Branch"),
                   "ifsc": kv_any(bk, "ifscCode", "IFSC Code")},
        "extension_rows": ext_rows,
        "extension": {"applied_on": to_date(kv_first(ek, "Extension Applied On")),
                      "approved_on": to_date(kv_first(ek, "Extension Approved On")),
                      "ext_no": kv_first(ek, "Extension Registration Number")},
        "qprs": sorted(qprs, key=lambda q: q["quarter_end"]),
        "complaints_project": parse_complaints(pane("menu-comp2")),
        "complaints_promoter": parse_complaints(pane("menu-comp")),
        "completion_text": _t(comp_tab)[:300] if comp_tab else None,
    }


# ---------------------------------------------------------------- public lists
def parse_list_table(html: str, must_have: str) -> list[dict]:
    s = BeautifulSoup(html, "lxml")
    for tbl in s.find_all("table"):
        rows = table_rows(tbl)
        if rows and must_have in rows[0]:
            return rows
    return []


def qpr_due(qe: date) -> date:
    """K-RERA: QPR due within 15 days of quarter end (derived, not scraped)."""
    return qe + timedelta(days=15)


if __name__ == "__main__":   # self-check on the tricky converters
    assert to_date("३१/१२/२०३०") == date(2030, 12, 31)
    assert to_date("02-03-2020") == date(2020, 3, 2)
    assert date_range("31-08-2023 - 31-05-2024") == (date(2023, 8, 31), date(2024, 5, 31))
    assert quarter_end("Quarter Q3 ( 2025-26 ) Details") == date(2025, 12, 31)
    assert quarter_end("Q4 ( 2025-26 )") == date(2026, 3, 31)
    assert unit_key("2 BHK Flats") == "2BHK" and unit_key("plot") == "PLOT"
    assert split_status("REJECTED As per order") == ("REJECTED", "As per order")
    assert to_num("82SqMtr") == 82.0
    print("parse self-check ok")
