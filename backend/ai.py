"""AI layer: document field extraction, complaint classification, risk explanations, grounded Q&A.

Uses Google Gemini on Vertex AI (google-genai SDK, structured JSON output) when a GCP project is
configured. Otherwise falls back to a transparent rule-based engine so the system still works
offline. Every result records which engine/model produced it, and nothing produced here is
written to verified tables without passing validation and review.

Responses are cached in MongoDB `ai_cache` (keyed by model + prompt), so rebuilding the
database or re-running a batch never pays for the same call twice.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime

MODEL = os.getenv("RERA_AI_MODEL", "gemini-3.8-flash")
GCP_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "")
GCP_LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "global")
FALLBACK_NAME, FALLBACK_VERSION = "rule-based-fallback", "1.0"


@dataclass
class AIResult:
    data: dict
    model_name: str
    model_version: str


class AIError(RuntimeError):
    pass


def ai_enabled() -> bool:
    if os.getenv("RERA_AI_MODE", "").lower() == "offline":
        return False
    return bool(GCP_PROJECT)


def engine_name() -> str:
    return MODEL if ai_enabled() else FALLBACK_NAME


# ---------------------------------------------------------------------------
# Gemini on Vertex AI
# ---------------------------------------------------------------------------
_client = None


def _cache():
    try:
        from scraper.krera import db
        return db()["ai_cache"]
    except Exception:          # Mongo down: run uncached rather than fail
        return None


def _gemini(system: str, user: str, schema: dict) -> AIResult:
    from google import genai
    from google.genai import errors, types

    key = hashlib.sha256(json.dumps([MODEL, system, user, schema], sort_keys=True).encode()).hexdigest()
    cache = _cache()
    if cache is not None and (hit := cache.find_one({"_id": key})):
        return AIResult(hit["data"], MODEL, hit["model_version"])

    global _client
    if _client is None:
        _client = genai.Client(vertexai=True, project=GCP_PROJECT, location=GCP_LOCATION)
    try:
        resp = _client.models.generate_content(
            model=MODEL, contents=user,
            config=types.GenerateContentConfig(system_instruction=system, temperature=0.2,
                                               response_mime_type="application/json",
                                               response_json_schema=schema))
    except errors.APIError as e:
        if e.code == 429:
            raise AIError("Gemini quota/rate limit reached, retry shortly") from e
        if e.code in (401, 403):
            raise AIError("Vertex AI credentials rejected (run: gcloud auth application-default login)") from e
        raise AIError(f"Gemini API error {e.code}: {e.message}") from e
    except Exception as e:     # network / auth discovery problems
        raise AIError(f"Could not reach Vertex AI: {e}") from e

    cand = (resp.candidates or [None])[0]
    reason = getattr(getattr(cand, "finish_reason", None), "name", "")
    if reason in ("SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "RECITATION"):
        raise AIError(f"The model declined this request ({reason})")
    if reason == "MAX_TOKENS":
        raise AIError("Model output was truncated")
    if not resp.text:
        raise AIError("Model returned no output")
    try:
        data = json.loads(resp.text)
    except json.JSONDecodeError as e:
        raise AIError("Model returned malformed JSON") from e
    version = resp.model_version or "vertex"
    if cache is not None:
        cache.replace_one({"_id": key}, {"_id": key, "data": data, "model": MODEL, "model_version": version,
                                         "created": datetime.now()}, upsert=True)
    return AIResult(data, MODEL, version)


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props)}


_S = {"type": "string"}
_N = {"type": "number"}
_B = {"type": "boolean"}
_FIELD = _obj({"value": _S, "confidence": _N, "snippet": _S})


def _arr(item: dict) -> dict:
    return {"type": "array", "items": item}


EXTRACT_SCHEMA = _obj({
    "document_kind": _S,
    "project": _obj({k: _FIELD for k in (
        "rera_reg_no", "name", "project_type", "start_date", "promised_completion",
        "reg_valid_upto", "total_units", "status")}),
    "promoter": _obj({k: _FIELD for k in ("name", "cin_llpin")}),
    "location": _obj({k: _FIELD for k in ("state", "district", "taluk", "pincode")}),
    "approvals": _arr(_obj({"approval_type": _S, "status": _S, "granted_on": _S, "valid_until": _S,
                            "confidence": _N, "snippet": _S})),
    "quarterly_update": _obj({k: _FIELD for k in ("quarter_end", "overall_pct_done")}),
})

EXTRACT_SYSTEM = """You extract structured facts from Indian real-estate (RERA) project documents.
Rules:
- Extract only what the document states. Never infer or invent values. If a field is absent, return an empty string for value, 0 for confidence and an empty snippet.
- Dates must be ISO format YYYY-MM-DD. total_units and overall_pct_done must be plain numbers.
- project_type is one of Residential, Commercial, Mixed, Plotted. status is one of Ongoing, Completed, Lapsed, Revoked, Stalled, Withdrawn, Transferred.
- Approval status is one of Not Applied, Applied, Granted, Rejected, Expired. Use the approval name as written.
- confidence is your probability (0-1) that the value is correct and stated in the text.
- snippet is the shortest exact quote from the document that supports the value (max 160 characters)."""

CLASSIFY_SYSTEM = """You classify complaints filed by homebuyers with the Karnataka RERA authority.
You get a numbered list of complaint subjects (often short, e.g. "Refund with interest").
For each item choose exactly one category from the list provided and judge severity for the buyer.
Base each judgement only on that item's text. If the text is too vague to tell, choose "Other" with low confidence.
confidence is your probability (0-1) that the category is right. rationale: under 20 words, quoting the decisive words."""

SUMMARY_SCHEMA = _obj({
    "summary": _S,
    "key_risks": _arr(_obj({"flag_type": _S, "explanation": _S})),
    "positives": _arr(_S),
    "questions_to_ask": _arr(_S),
})

SUMMARY_SYSTEM = """You explain a Karnataka real-estate project's risk assessment to a homebuyer in plain language.
You receive verified records scraped from the K-RERA portal, a rule-based health score with red flags, and
(where available) a machine-learning estimate with the factors behind it.
Rules:
- Use only the facts in the provided JSON. Do not add outside knowledge about the builder or project.
- The health score comes from fixed SQL rules; explain it, never change or re-score it. If there is no score,
  say the full portal details for this project are not loaded and rely on the other facts.
- ml.probability_of_trouble is the share of similar past projects that ran into trouble (withdrawn, over a year
  late, or complained about); higher is worse. It is NOT a chance of completion or success. Present it as a
  statistical estimate from similar projects, with its top factors, never as a prediction about this project.
- Each key risk must reference one of the provided red_flags flag_type values.
- Separate facts from interpretation. Do not give investment advice or say whether to buy.
- Amounts are in Indian rupees; write large amounts in crore (1 crore = 10,000,000).
- summary: 3-5 sentences. questions_to_ask: 3-5 concrete questions for the builder or the RERA authority."""

QA_SCHEMA = _obj({"answer": _S, "facts_used": _arr(_S), "can_answer": _B})

QA_SYSTEM = """You answer a homebuyer's question about one Karnataka real-estate project.
Use ONLY the facts in the provided JSON (scraped from the K-RERA portal, rule-based flags, ML estimates).
- If the JSON does not contain the answer, set can_answer=false and say what is not available; do not guess.
- facts_used: the specific values you relied on, copied as short "field: value" strings.
- Never give investment or legal advice; you may point to the RERA authority or a lawyer.
- Answer in at most 5 sentences, in the language of the question."""


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------
def extract_fields(text: str) -> AIResult:
    if ai_enabled():
        return _gemini(EXTRACT_SYSTEM, f"<document>\n{text}\n</document>", EXTRACT_SCHEMA)
    return AIResult(_fallback_extract(text), FALLBACK_NAME, FALLBACK_VERSION)


def classify_complaint(text: str, categories: list[dict]) -> AIResult:
    res = classify_batch([text], categories)
    return AIResult(res.data["items"][0], res.model_name, res.model_version)


def classify_batch(texts: list[str], categories: list[dict]) -> AIResult:
    """Classify many short complaint texts in one call. Returns {"items": [...]} in input order."""
    names = [c["name"] for c in categories]
    if not ai_enabled():
        return AIResult({"items": [_fallback_classify(t, categories) for t in texts]},
                        FALLBACK_NAME, FALLBACK_VERSION)
    item = _obj({"index": {"type": "integer"}, "category": {"type": "string", "enum": names},
                 "severity": {"type": "string", "enum": ["Low", "Medium", "High", "Critical"]},
                 "confidence": _N, "rationale": _S})
    cat_list = "\n".join(f"- {c['name']} (severity weight {c['severity_weight']})" for c in categories)

    # per-text cache: a text classified before is never sent again, however batches are regrouped
    cache = _cache()
    key = lambda t: hashlib.sha256(json.dumps([MODEL, CLASSIFY_SYSTEM, cat_list, t[:600]]).encode()).hexdigest()
    found = {}
    if cache is not None:
        found = {d["_id"]: d["item"] for d in cache.find({"_id": {"$in": [f"cls:{key(t)}" for t in texts]}})}
    todo = [t for t in texts if f"cls:{key(t)}" not in found]
    version = "cache"
    if todo:
        body = "\n".join(f"{i}. {t[:600]}" for i, t in enumerate(todo))
        res = _gemini(CLASSIFY_SYSTEM, f"Categories:\n{cat_list}\n\nComplaints:\n{body}", _obj({"items": _arr(item)}))
        by_idx = {it.get("index"): it for it in res.data.get("items", [])}
        missing = [i for i in range(len(todo)) if i not in by_idx]
        if missing:
            raise AIError(f"Model skipped {len(missing)} of {len(todo)} complaints")
        version = res.model_version
        for i, t in enumerate(todo):
            found[f"cls:{key(t)}"] = by_idx[i]
            if cache is not None:
                cache.replace_one({"_id": f"cls:{key(t)}"}, {"_id": f"cls:{key(t)}", "item": by_idx[i],
                                  "model": MODEL, "created": datetime.now()}, upsert=True)
    return AIResult({"items": [found[f"cls:{key(t)}"] for t in texts]}, MODEL, version)


def risk_summary(context: dict) -> AIResult:
    if ai_enabled():
        return _gemini(SUMMARY_SYSTEM, json.dumps(context, default=str, indent=1), SUMMARY_SCHEMA)
    return AIResult(_fallback_summary(context), FALLBACK_NAME, FALLBACK_VERSION)


def answer_question(context: dict, question: str) -> AIResult:
    if ai_enabled():
        user = f"<project_facts>\n{json.dumps(context, default=str, indent=1)}\n</project_facts>\n\nQuestion: {question}"
        return _gemini(QA_SYSTEM, user, QA_SCHEMA)
    return AIResult({"answer": "Questions need the Gemini engine; the offline engine can only show the facts "
                               "and red flags on this page.", "facts_used": [], "can_answer": False},
                    FALLBACK_NAME, FALLBACK_VERSION)


# ---------------------------------------------------------------------------
# Rule-based fallback engine (offline, deterministic, explainable)
# ---------------------------------------------------------------------------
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
            "taluk": _field(_find(text, ["Taluk", "Taluka", "Tehsil"]), 0.5),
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


_QUESTIONS = {
    "PENDING_APPROVAL": "Ask for copies of the pending statutory approvals and their expected dates.",
    "EXPIRED_APPROVAL": "Ask whether the lapsed approvals have been renewed, with documentary proof.",
    "CONSTRUCTION_DELAY": "Ask for the revised construction schedule and the reason for the delay.",
    "PAST_PROMISED_COMPLETION": "Ask what compensation is offered for delay under Section 18 of RERA.",
    "REGISTRATION_EXPIRED": "Verify on the K-RERA portal whether an extension application is pending.",
    "REGISTRATION_EXPIRING": "Ask whether a registration extension has been applied for.",
    "REGISTRATION_WITHDRAWN": "Read the authority's order on the K-RERA portal before paying anything.",
    "REGISTRATION_REVOKED": "Read the authority's revocation order and ask how existing buyers are protected.",
    "UNRESOLVED_COMPLAINTS": "Read the pending complaint orders on the K-RERA portal before booking.",
    "ESCROW_NON_COMPLIANT": "Ask for the latest auditor certificate on the 70% project account.",
    "EXCESS_WITHDRAWAL": "Ask for the CA certificate (Form 4) explaining withdrawals above the cost incurred.",
    "WITHDRAWN_EXCEEDS_COLLECTED": "Ask where the money withdrawn beyond buyer collections came from and went.",
    "ACTIVE_LITIGATION": "Ask for the status of pending court cases and whether any stay applies.",
    "LOW_SALES": "Ask how the builder will fund construction given the slow bookings.",
    "HIGH_DEBT": "Ask whether the project land is mortgaged and whether a lender NOC is needed for sale.",
    "QPR_ANOMALY": "Ask the builder to explain the unusual figures in the latest quarterly report.",
    "ML_HIGH_DISTRESS_RISK": "Check the builder's earlier projects and their delivery record on the portal.",
    "NO_QPR_ON_PORTAL": "Ask for the latest quarterly progress report filed with K-RERA.",
}


def _fallback_summary(ctx: dict) -> dict:
    p, s, flags, ml = ctx["project"], ctx.get("score"), ctx["red_flags"], ctx.get("ml") or {}
    if s:
        comp = {k: s[k] for k in ("approval_score", "delay_score", "sales_score", "complaint_score", "builder_score")}
        weakest = min(comp, key=comp.get).replace("_score", "")
        strongest = max(comp, key=comp.get).replace("_score", "")
        head = (f"{p['name']} by {p['promoter_name']} has a rule-based health score of {s['total_score']}/100 "
                f"({s['risk_band']} risk) with {len(flags)} red flag(s). The weakest component is {weakest} "
                f"({comp[weakest + '_score']}) and the strongest is {strongest} ({comp[strongest + '_score']}). ")
    else:
        comp = {}
        head = (f"{p['name']} by {p['promoter_name']} has no rule-based score yet because its full portal "
                f"details are not loaded. ")
    if ml.get("probability_of_trouble") is not None:
        head += (f"The statistical model puts the chance of distress for projects like this at "
                 f"{round(float(ml['probability_of_trouble']) * 100)}% ({ml['ml_band']}). ")
    head += (f"Latest reported construction progress is {ctx['latest_qpr']['overall_pct_done']}%. "
             if ctx.get("latest_qpr") else "No quarterly progress report is on record. ")
    return {
        "summary": head + "This summary was generated by the offline rule-based engine.",
        "key_risks": [{"flag_type": f["flag_type"], "explanation": f"{f['severity']}: {f['detail']}"} for f in flags],
        "positives": [f"{k.replace('_score', '').title()} component scores {v}/100" for k, v in comp.items()
                      if float(v) >= 85],
        "questions_to_ask": [_QUESTIONS[f["flag_type"]] for f in flags if f["flag_type"] in _QUESTIONS][:5]
                            or ["Ask for the latest quarterly progress report and the sanctioned plan."],
    }
