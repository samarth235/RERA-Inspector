"""AI layer: document field extraction, complaint classification, risk summaries.

Uses the Claude API when credentials are configured (ANTHROPIC_API_KEY).
Otherwise falls back to a transparent rule-based engine so the system still works
offline. Every result records which engine/model produced it, and nothing produced
here is written to verified tables without passing validation and human review.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

MODEL = os.getenv("RERA_AI_MODEL", "claude-opus-5-5")
FALLBACK_NAME, FALLBACK_VERSION = "rule-based-fallback", "1.0"


@dataclass
class AIResult:
    data: dict
    model_name: str
    model_version: str


class AIError(RuntimeError):
    pass


def claude_enabled() -> bool:
    if os.getenv("RERA_AI_MODE", "").lower() == "offline":
        return False
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


# ---------------------------------------------------------------------------
# Claude API
# ---------------------------------------------------------------------------
_client = None


def _claude(system: str, user: str, schema: dict, effort: str) -> AIResult:
    import anthropic

    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    try:
        resp = _client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",                      # re-run on a fallback model if declined
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": effort,
                           "format": {"type": "json_schema", "schema": schema}},
        )
    except anthropic.RateLimitError as e:
        raise AIError("Claude API rate limit reached, retry shortly") from e
    except anthropic.AuthenticationError as e:
        raise AIError("Claude API credentials rejected") from e
    except anthropic.APIStatusError as e:
        raise AIError(f"Claude API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise AIError("Could not reach the Claude API") from e

    if resp.stop_reason == "refusal":
        raise AIError("The model declined this request")
    if resp.stop_reason == "max_tokens":
        raise AIError("Model output was truncated")
    text = next((b.text for b in resp.content if b.type == "text"), None)
    if text is None:
        raise AIError("Model returned no text output")
    return AIResult(json.loads(text), resp.model, "api")


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_S = {"type": "string"}
_N = {"type": "number"}
_FIELD = _obj({"value": _S, "confidence": _N, "snippet": _S})

EXTRACT_SCHEMA = _obj({
    "document_kind": _S,
    "project": _obj({k: _FIELD for k in (
        "rera_reg_no", "name", "project_type", "start_date", "promised_completion",
        "reg_valid_upto", "total_units", "status")}),
    "promoter": _obj({k: _FIELD for k in ("name", "cin_llpin")}),
    "location": _obj({k: _FIELD for k in ("state", "district", "locality", "pincode")}),
    "approvals": {"type": "array", "items": _obj({
        "approval_type": _S, "status": _S, "granted_on": _S, "valid_until": _S,
        "confidence": _N, "snippet": _S})},
    "quarterly_update": _obj({k: _FIELD for k in ("quarter_end", "overall_pct_done")}),
})

EXTRACT_SYSTEM = """You extract structured facts from Indian real-estate (RERA) project documents.
Rules:
- Extract only what the document states. Never infer or invent values. If a field is absent, return an empty string for value, 0 for confidence and an empty snippet.
- Dates must be ISO format YYYY-MM-DD. total_units and overall_pct_done must be plain numbers.
- project_type is one of Residential, Commercial, Mixed, Plotted. status is one of Ongoing, Completed, Lapsed, Revoked, Stalled.
- Approval status is one of Not Applied, Applied, Granted, Rejected, Expired. Use the approval name as written.
- confidence is your probability (0-1) that the value is correct and stated in the text.
- snippet is the shortest exact quote from the document that supports the value (max 160 characters)."""

CLASSIFY_SCHEMA = _obj({"category": _S, "severity": {"type": "string", "enum": ["Low", "Medium", "High", "Critical"]},
                        "confidence": _N, "rationale": _S})

SUMMARY_SCHEMA = _obj({
    "summary": _S,
    "key_risks": {"type": "array", "items": _obj({"flag_type": _S, "explanation": _S})},
    "positives": {"type": "array", "items": _S},
    "questions_to_ask": {"type": "array", "items": _S},
})

SUMMARY_SYSTEM = """You explain a real-estate project's risk assessment to an Indian homebuyer in plain language.
You receive verified database records and a rule-based health score with red flags.
Rules:
- Use only the facts in the provided JSON. Do not add outside knowledge about the promoter or project.
- The numeric score comes from fixed SQL rules; explain it, never change or re-score it.
- Each key risk must reference one of the provided flag_type values.
- Separate facts from interpretation. Do not give investment advice or say whether to buy.
- summary: 3-5 sentences. questions_to_ask: 3-5 concrete questions the buyer should put to the promoter or RERA authority."""


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------
def extract_fields(text: str) -> AIResult:
    if claude_enabled():
        return _claude(EXTRACT_SYSTEM, f"<document>\n{text}\n</document>", EXTRACT_SCHEMA, "medium")
    return AIResult(_fallback_extract(text), FALLBACK_NAME, FALLBACK_VERSION)


def classify_complaint(text: str, categories: list[dict]) -> AIResult:
    names = [c["name"] for c in categories]
    if claude_enabled():
        schema = json.loads(json.dumps(CLASSIFY_SCHEMA))
        schema["properties"]["category"] = {"type": "string", "enum": names}
        system = ("Classify a homebuyer complaint filed with a RERA authority into exactly one category "
                  "and judge its severity for the buyer. Base the judgement only on the complaint text. "
                  "rationale: one sentence quoting the decisive words.")
        cat_list = "\n".join(f"- {c['name']} (severity weight {c['severity_weight']})" for c in categories)
        return _claude(system, f"Categories:\n{cat_list}\n\n<complaint>\n{text}\n</complaint>", schema, "low")
    return AIResult(_fallback_classify(text, categories), FALLBACK_NAME, FALLBACK_VERSION)


def risk_summary(context: dict) -> AIResult:
    if claude_enabled():
        return _claude(SUMMARY_SYSTEM, json.dumps(context, default=str, indent=1), SUMMARY_SCHEMA, "medium")
    return AIResult(_fallback_summary(context), FALLBACK_NAME, FALLBACK_VERSION)


# ---------------------------------------------------------------------------
# Rule-based fallback engine (offline, deterministic, explainable)
# ---------------------------------------------------------------------------
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def to_iso_date(s: str) -> str | None:
    """Normalise common Indian date formats to YYYY-MM-DD."""
    s = s.strip().rstrip(".,")
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


_DATE = r"(\d{4}-\d{2}-\d{2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|\d{1,2}[ -](?:[A-Za-z]{3,9})[ -]\d{4})"


def _find(text: str, labels: list[str], value_re: str = r"([^\n]+)") -> tuple[str, str] | None:
    for lab in labels:
        m = re.search(rf"(?im)^.*?\b{lab}\b\s*[:\-–]?\s*{value_re}", text)
        if m:
            return m.group(1).strip(), m.group(0).strip()[:160]
    return None


def _field(hit: tuple[str, str] | None, conf: float, norm=None) -> dict:
    if not hit:
        return {"value": "", "confidence": 0, "snippet": ""}
    val = norm(hit[0]) if norm else hit[0]
    if val is None:
        return {"value": hit[0], "confidence": 0.3, "snippet": hit[1]}
    return {"value": str(val), "confidence": conf, "snippet": hit[1]}


def _fallback_extract(text: str) -> dict:
    rera = re.search(r"(PRM/[A-Z]{2}/RERA/[\w/]+|P5\d{10}|P02\d{8,10})", text)
    rera_hit = (rera.group(1), text[max(0, rera.start() - 30):rera.end() + 10].strip()) if rera else None
    ptype = re.search(r"\b(Residential|Commercial|Mixed|Plotted)\b", text, re.I)
    # prefer a labelled PIN; otherwise a 6-digit number not inside a registration number
    pin = re.search(r"(?i)\b(?:PIN|PIN ?Code|Pincode|Postal Code)\b\s*[:\-]?\s*([1-9]\d{5})\b", text) \
        or re.search(r"(?<![/\dA-Z])([1-9]\d{5})(?![/\d])", text)
    state = re.search(r"\b(Karnataka|Maharashtra|Telangana|Tamil Nadu|Kerala|Gujarat|Delhi|Haryana|Uttar Pradesh)\b", text)
    units = _find(text, ["Total (?:No\\.? of )?Units", "Number of Units", "Total Apartments"], r"(\d{1,5})")

    approvals = []
    for name in ("Land Conversion", "Building Plan", "Commencement Certificate", "Environmental Clearance",
                 "Fire NOC", "Occupancy Certificate", "Airport", "Water and Sewerage", "Electricity"):
        m = re.search(rf"(?im)^.*{name}.*$", text)
        if not m:
            continue
        line = m.group(0)
        st = next((s for s in ("Not Applied", "Applied", "Granted", "Rejected", "Expired", "Approved", "Pending")
                   if re.search(rf"\b{s}\b", line, re.I)), "")
        st = {"Approved": "Granted", "Pending": "Applied"}.get(st, st)
        dates = re.findall(_DATE, line)
        approvals.append({
            "approval_type": name, "status": st,
            "granted_on": (to_iso_date(dates[0]) or "") if dates and st == "Granted" else "",
            "valid_until": (to_iso_date(dates[1]) or "") if len(dates) > 1 else "",
            "confidence": 0.6 if st else 0.35, "snippet": line.strip()[:160]})

    pct = _find(text, ["Overall (?:Physical )?Progress", "Percentage of Work Done", "Overall % Complete"], r"(\d{1,3}(?:\.\d+)?)\s*%?")
    qend = _find(text, ["Quarter Ending", "Quarter End", "For the quarter ending"], _DATE)
    return {
        "document_kind": "QPR" if pct else "Registration",
        "project": {
            "rera_reg_no": _field(rera_hit, 0.85),
            "name": _field(_find(text, ["Project Name", "Name of the Project"]), 0.7),
            "project_type": _field((ptype.group(1).title(), ptype.group(0)) if ptype else None, 0.55),
            "start_date": _field(_find(text, ["Start Date", "Project Start Date", "Date of Commencement"], _DATE), 0.65, to_iso_date),
            "promised_completion": _field(_find(text, ["Proposed Date of Completion", "Proposed Completion", "Completion Date"], _DATE), 0.65, to_iso_date),
            "reg_valid_upto": _field(_find(text, ["Valid Up ?to", "Registration Valid Till", "Validity"], _DATE), 0.6, to_iso_date),
            "total_units": _field(units, 0.65),
            "status": _field(_find(text, ["Project Status"], r"(Ongoing|Completed|Lapsed|Revoked|Stalled)"), 0.6),
        },
        "promoter": {
            "name": _field(_find(text, ["Promoter Name", "Name of the Promoter", "Promoter"]), 0.6),
            "cin_llpin": _field(_find(text, ["CIN", "LLPIN"], r"([A-Z0-9-]{8,25})"), 0.7),
        },
        "location": {
            "state": _field((state.group(1), state.group(0)) if state else None, 0.6),
            "district": _field(_find(text, ["District"]), 0.6),
            "locality": _field(_find(text, ["Locality", "Village", "Taluk", "Location"]), 0.5),
            "pincode": _field((pin.group(1), text[max(0, pin.start() - 20):pin.end()].strip()) if pin else None, 0.6),
        },
        "approvals": approvals,
        "quarterly_update": {
            "quarter_end": _field(qend, 0.65, to_iso_date),
            "overall_pct_done": _field(pct, 0.65),
        },
    }


_KEYWORDS = {
    "Possession Delay": ["possession", "delay", "handed over", "not completed", "promised by", "slowed"],
    "Refund Not Paid": ["refund", "cancel", "money back", "advance"],
    "Construction Quality": ["crack", "seepage", "leak", "quality", "honeycomb", "unsafe", "plaster"],
    "Deviation from Sanctioned Plan": ["sanctioned plan", "extra floor", "deviation", "open space", "layout changed"],
    "Amenities Not Provided": ["clubhouse", "swimming", "amenit", "gym", "landscap", "park"],
    "Title or Land Dispute": ["title", "ownership", "land dispute", "civil suit", "encumbrance"],
    "Unfair Payment Demand": ["escalation", "extra charge", "demand", "penalty", "interest charged"],
    "Maintenance and Handover": ["maintenance", "association", "corpus", "common area"],
    "Agreement or Documentation": ["sale deed", "agreement", "conveyance", "registration of", "document"],
}


def _fallback_classify(text: str, categories: list[dict]) -> dict:
    low = text.lower()
    scores = {cat: sum(low.count(k) for k in kws) for cat, kws in _KEYWORDS.items()}
    best = max(scores, key=scores.get)
    total = sum(scores.values())
    if total == 0:
        best = "Other"
    weight = next((c["severity_weight"] for c in categories if c["name"] == best), 3)
    severity = "Critical" if weight >= 10 else "High" if weight >= 8 else "Medium" if weight >= 5 else "Low"
    hits = [k for k in _KEYWORDS.get(best, []) if k in low]
    return {"category": best, "severity": severity,
            "confidence": round(0.4 + 0.5 * (scores.get(best, 0) / total), 2) if total else 0.3,
            "rationale": f"Keyword match: {', '.join(hits)}" if hits else "No category keywords found"}


def _fallback_summary(ctx: dict) -> dict:
    p, s, flags = ctx["project"], ctx["score"], ctx["red_flags"]
    comp = {k: s[k] for k in ("approval_score", "delay_score", "sales_score", "complaint_score", "builder_score")}
    weakest = min(comp, key=comp.get).replace("_score", "")
    strongest = max(comp, key=comp.get).replace("_score", "")
    summary = (f"{p['name']} by {p['promoter_name']} has a rule-based health score of {s['total_score']}/100 "
               f"({s['risk_band']} risk) with {len(flags)} red flag(s). "
               f"The weakest component is {weakest} ({comp[weakest + '_score']}) and the strongest is "
               f"{strongest} ({comp[strongest + '_score']}). "
               + (f"Latest reported construction progress is {ctx['latest_qpr']['overall_pct_done']}%. "
                  if ctx.get("latest_qpr") else "No quarterly progress report is on record. ")
               + "This summary was generated by the offline rule-based engine.")
    questions = {
        "PENDING_APPROVAL": "Ask for copies of the pending statutory approvals and their expected dates.",
        "EXPIRED_APPROVAL": "Ask whether the lapsed approvals have been renewed, with documentary proof.",
        "CONSTRUCTION_DELAY": "Ask for the revised construction schedule and the reason for the delay.",
        "PAST_PROMISED_COMPLETION": "Ask what compensation is offered for delay under Section 18 of RERA.",
        "REGISTRATION_EXPIRED": "Verify on the RERA portal whether an extension application is pending.",
        "REGISTRATION_EXPIRING": "Ask whether a registration extension has been applied for.",
        "UNRESOLVED_COMPLAINTS": "Read the pending complaint orders on the RERA portal before booking.",
        "ESCROW_NON_COMPLIANT": "Ask for the latest auditor certificate on the 70% escrow account.",
        "ACTIVE_LITIGATION": "Ask for the status of pending court cases and whether any stay applies.",
        "LOW_SALES": "Ask how the promoter will fund construction given the slow sales.",
        "HIGH_DEBT": "Ask whether the project land is mortgaged and whether a lender NOC is needed for sale.",
        "FUNDING_GAP": "Ask how the remaining construction cost will be funded.",
    }
    return {
        "summary": summary,
        "key_risks": [{"flag_type": f["flag_type"], "explanation": f"{f['severity']}: {f['detail']}"} for f in flags],
        "positives": [f"{k.replace('_score', '').title()} component scores {v}/100" for k, v in comp.items() if float(v) >= 85],
        "questions_to_ask": [questions[f["flag_type"]] for f in flags if f["flag_type"] in questions][:5]
                            or ["Ask for the latest quarterly progress report and the sanctioned plan."],
    }
