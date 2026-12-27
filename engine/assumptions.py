"""Turn what the AI stages flagged into a short checklist the owner can clear fast.

Every AI stage returns assumptions_to_verify as AssumptionFlag objects:
the intake.json field the answer belongs in, a yes/no question, the answer the
plan currently assumes, and what in the plan changes if the answer differs.

This module (no AI, free and repeatable):
- merges the same assumption flagged by several stages in different words,
- files each one under its intake.json field (key words decide when the AI's
  field is missing or wrong),
- drops anything the owner already answered (answers.txt "done:" lines),
- ranks what's left: the top MAX_QUESTIONS go to the client, the rest stay
  assumed (listed for FLS, not asked),
- keeps "FLS research" items (benchmarks, software prices) apart: FLS checks those.
"""
import re
from dataclasses import dataclass, field
from typing import get_args, get_origin, Literal, Union

from .schemas import Intake, AssumptionFlag

RESEARCH = "FLS research"
MAX_QUESTIONS = 7
TAG = re.compile(r"^\s*\[([^\]]+)\]\s*")
INTAKE_FIELDS = [f for f in Intake.model_fields if f not in ("business_name", "last_90_days")]
# last_90_days is filled by its own number questions (reality.py), never by a yes/no question.

# Fallback when the AI's field is missing or not a real intake field: first match wins.
FIELD_HINTS = [
    (RESEARCH, ["benchmark", "software cost", "current price", "pricing before quoting", "industry average",
                "typical range", "eligible for google local services", "lsa eligib", "local services ads in"]),
    ("insurance", ["insurance", "insured", "liability", "coverage"]),
    ("licenses_or_regulations", ["license", "licensing", "zoning", "permit", "ordinance", "regulation",
                                 "hoa", "disposal", "certified", "certification"]),
    ("brand_assets", ["logo", "photos", "wrap", "signage", "magnet", "brand asset"]),
    ("monthly_marketing_budget", ["budget", "ad spend", "afford", "spend per month"]),
    ("weekly_capacity", ["capacity", "per week", "sole operator", "handle more", "availability", "calendar"]),
    ("average_sale", ["average ticket", "ticket size", "order value", "average sale"]),
    ("service_radius", ["radius", "miles", "service area", "zip", "travel", "drive", "ship"]),
    ("payment_terms", ["invoice", "invoicing", "net-", "billing", "flat-fee", "per-incident", "payment"]),
    ("website", ["website", "hosting", "pixel", "squarespace", "wordpress", "wix", "landing page"]),
    ("tools_in_use", ["crm", "contacts", "jobber", "square", "booking", "software", "email automation", "tool"]),
    ("current_channels", ["nextdoor", "facebook", "instagram", "channel", "leads from"]),
    ("current_numbers", ["jobs", "reviews", "close rate", "repeat customers", "baseline"]),
    ("ideal_customer", ["fleet", "segment", "target customer", "commuter", "homeowner", "property manager"]),
    ("price_range", ["price", "pricing", "discount", "cheapest"]),
    ("what_makes_you_different", ["convenience", "positioning", "differentiat", "warranty", "guarantee"]),
    ("busy_seasons", ["season", "spring", "summer", "winter", "holiday"]),
    ("competitors", ["competitor"]),
]


def resolve_field(flag: AssumptionFlag) -> str:
    f = (flag.field or "").strip()
    if f in INTAKE_FIELDS:
        return f
    if f.lower().replace("_", " ") in ("fls research", "research"):
        return RESEARCH
    low = flag.question.lower()
    for fld, words in FIELD_HINTS:
        if any(w in low for w in words):
            return fld
    return "notes"


STOP = set("""a an the and or of to in on for with from by at as is are be been being it its this that these
those your you their they them client clients owner business current currently specific specifically
confirm verify validate check assume assuming ensure clarify whether if can could will would should may
not just only any all more most such e g eg like used use using has have had do does about into than
there here which who what when where how strictly explicitly actually likely sufficient enough
comfortable ability capacity able willing feasible feasibility achievable possible realistic""".split())

# Different words for the same thing.
SYNONYMS = {
    "policy": "insurance", "liability": "insurance", "insured": "insurance", "coverage": "insurance", "covers": "insurance",
    "licensing": "license", "licenses": "license", "licensed": "license", "regulations": "license",
    "regulation": "license", "zoning": "license", "permit": "license", "permits": "license", "compliance": "license",
    "municipal": "license",
    "radius": "area", "zip": "area", "codes": "area", "miles": "area", "mile": "area",
    "lsa": "lsa", "local services ads": "lsa",
    "jobber": "scheduling", "square": "scheduling", "booking": "scheduling", "tools": "scheduling",
    "fleets": "fleet", "vehicles": "vehicle", "vans": "vehicle",
    "week": "weekly", "jobs": "job",
    "off-site": "mobile", "offsite": "mobile", "on-site": "mobile", "onsite": "mobile",
}


def _keys(text: str, ignore: frozenset = frozenset()) -> set[str]:
    t = TAG.sub("", text, count=1).lower().replace("local services ads", "lsa")
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)?", t)
    out = set()
    for w in words:
        w = SYNONYMS.get(w, w)
        if w in STOP or w in ignore or len(w) < 3 and not w.isdigit():
            continue
        if w.endswith("s") and len(w) > 4 and not w.endswith("ss"):
            w = SYNONYMS.get(w[:-1], w[:-1])
        if w in ignore:
            continue
        out.add(w)
    return out


@dataclass
@dataclass
class Assumption:
    text: str                      # the question
    sources: list[str] = field(default_factory=list)
    variants: list[str] = field(default_factory=list)
    field: str = "notes"           # intake.json field for the answer, or RESEARCH
    suggested: str = ""            # what the plan assumes now
    if_different: str = ""         # what changes in the plan if not
    ask: bool = True               # False: lower impact, stays assumed


def context_words(*texts: str) -> frozenset:
    """Words true of the whole business (its city, industry, name). They appear in
    many assumptions, so they can't tell two assumptions apart."""
    words = set()
    for t in texts:
        for w in re.findall(r"[a-z0-9]+", (t or "").lower()):
            words.add(SYNONYMS.get(w, w))
    return frozenset(words - {"fleet", "lsa", "insurance", "license", "area", "scheduling"})


def _similar(a: set, b: set, threshold: float = 0.5) -> bool:
    if not a or not b:
        return False
    shared = a & b
    overlap = len(shared) / min(len(a), len(b))
    return (len(shared) >= 2 and overlap >= threshold) or (bool(shared) and overlap == 1 and min(len(a), len(b)) <= 2)


def merge(by_stage: list[tuple[str, list]], threshold: float = 0.5,
          ignore: frozenset = frozenset()) -> list[Assumption]:
    """by_stage: [("Industry", [AssumptionFlag or str, ...]), ...] in pipeline order."""
    items = []
    for stage, lst in by_stage:
        for a in lst:
            flag = a if isinstance(a, AssumptionFlag) else AssumptionFlag.model_validate(a)
            if flag.question.strip():
                items.append((stage, flag, _keys(flag.question, ignore)))
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if _similar(items[i][2], items[j][2], threshold):
                parent[find(j)] = find(i)

    groups: dict[int, list[int]] = {}
    for i in range(len(items)):
        groups.setdefault(find(i), []).append(i)

    merged = []
    for idxs in sorted(groups.values(), key=lambda g: g[0]):
        members = [items[i] for i in idxs]
        # Prefer a version that says what changes in the plan, then the most specific wording.
        best = max(members, key=lambda m: (bool(m[1].if_different), len(m[1].suggested_answer) > 5,
                                           len(m[2]), -members.index(m)))
        sources = []
        for stage, _, _ in members:
            if stage not in sources:
                sources.append(stage)
        fields = [resolve_field(m[1]) for m in members]
        best_field = max(set(fields), key=lambda f: (fields.count(f), f == resolve_field(best[1])))
        merged.append(Assumption(
            text=best[1].question, sources=sources, field=best_field,
            suggested=best[1].suggested_answer or next((m[1].suggested_answer for m in members if m[1].suggested_answer), ""),
            if_different=best[1].if_different or next((m[1].if_different for m in members if m[1].if_different), ""),
            variants=[m[1].question for m in members if m[1].question != best[1].question]))
    return merged


def collect(intake, industry, business, customer, brief, system=None,
            cleared: list[str] | None = None, numbers: list[Assumption] | None = None) -> list[Assumption]:
    """The checklist: merged, answered ones removed, client questions ranked and capped.
    numbers: the 90-day questions (reality.py). They skip merging, because they are alike
    on purpose, and take the first places under the cap."""
    numbers = numbers or []
    ignore = context_words(intake.location, intake.industry, intake.business_name, business.service_area)
    stages = [("Industry", industry.assumptions_to_verify),
              ("Business", business.assumptions_to_verify),
              ("Customer", customer.assumptions_to_verify),
              ("Brief", brief.assumptions_to_verify)]
    if system is not None:
        stages.append(("Revenue system", system.assumptions_to_verify))
    items = merge(stages, ignore=ignore)

    # Already answered by the owner: never ask again, even if the AI re-flags it.
    done = [_keys(q, ignore) for q in (cleared or [])]
    items = [a for a in items if not any(_similar(_keys(a.text, ignore), d) for d in done)]

    # Rank client questions: plan-changing first, then flagged by more stages.
    client = [a for a in items if a.field != RESEARCH]
    client.sort(key=lambda a: (bool(a.if_different), len(a.sources)), reverse=True)
    for i, a in enumerate(client):
        a.ask = i < MAX_QUESTIONS - len(numbers)
    order = {f: i for i, f in enumerate(INTAKE_FIELDS + [RESEARCH])}
    return numbers + sorted(items, key=lambda a: (not a.ask, order.get(a.field, 99)))


def by_field(checklist: list[Assumption]) -> list[tuple[str, list[Assumption]]]:
    """[(field, [items])] for the questions to ask, in intake order."""
    groups: dict[str, list[Assumption]] = {}
    for a in checklist:
        if a.ask and a.field != RESEARCH:
            groups.setdefault(a.field, []).append(a)
    return list(groups.items())


def current_value(intake, fld: str) -> str:
    """What intake.json says now for this field, short enough to read at a glance."""
    val = getattr(intake, fld, None)
    if val in (None, "", []):
        return "(empty)"
    if isinstance(val, list):
        val = [v.model_dump() if hasattr(v, "model_dump") else v for v in val]
        if val and isinstance(val[0], dict):
            text = "; ".join(f"{v.get('name')}: {v.get('current')} -> {v.get('target')}" for v in val)
        else:
            text = "; ".join(str(v) for v in val)
    else:
        text = str(val)
    return text if len(text) <= 160 else text[:157] + "..."


def field_kind(fld: str) -> str:
    """'list' (list of text), 'text', or 'other' (numbers table, fixed choices): where an answer can go."""
    info = Intake.model_fields.get(fld)
    if info is None:
        return "other"
    ann = info.annotation
    if get_origin(ann) is Union:
        ann = next(a for a in get_args(ann) if a is not type(None))
    if ann is str:
        return "text"
    if get_origin(ann) is list and get_args(ann) == (str,):
        return "list"
    return "other"


def checklist_text(intake, checklist: list[Assumption], answers_file: str) -> str:
    """The assumptions_to_verify.txt file (a read-only view; answers go in answers.txt)."""
    ask = [a for a in checklist if a.ask and a.field != RESEARCH]
    later = [a for a in checklist if not a.ask and a.field != RESEARCH]
    research = [a for a in checklist if a.field == RESEARCH]
    lines = [f"Assumptions to verify: {intake.business_name}",
             f"{len(ask)} questions for the client, {len(later)} lower-impact assumptions kept as-is, "
             f"{len(research)} for FLS to research.", "",
             f"Answer the questions in {answers_file} (yes, no, or the real answer), then run",
             "python run.py again. Answers are written into intake.json for you and never asked again.",
             "This file is rebuilt every run.", ""]
    for fld, items in by_field(checklist):
        lines += ["=" * 72, f"{fld.upper()}   (now: {current_value(intake, fld)})", ""]
        for a in items:
            lines.append(f"[ ] {a.text}")
            if a.suggested:
                lines.append(f"    plan assumes: {a.suggested}")
            if a.if_different:
                lines.append(f"    if not: {a.if_different}")
            lines.append(f"    flagged by: {', '.join(a.sources)}")
        lines.append("")
    if later:
        lines += ["=" * 72, "LOWER IMPACT: kept as assumed, not asked (FLS can confirm in passing)", ""]
        lines += [f"  - {a.text}  ({a.field})" for a in later] + [""]
    if research:
        lines += ["=" * 72, "FLS RESEARCH: check these yourself. Record verified numbers in",
                  "data/benchmarks.json (python benchmarks.py save clients/<client>) and they stop showing up.", ""]
        lines += [f"[ ] {a.text}" for a in research] + [""]
    return "\n".join(lines) + "\n"
