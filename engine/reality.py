"""Compare the plan's rates with what the business really did in the last 90 days.

A plan can add up and still rest on a close rate the owner has never hit. The AI
lists the rates its plan depends on (RevenueSystem.plan_rates) and the scorecard is
scanned too. This module (no AI, free and repeatable) compares them with
intake.json "last_90_days" and flags the hopeful ones. It never changes the plan:
only the owner can say whether a better number is realistic.

When a number is missing it says so and asks the owner, instead of guessing.
"""
import re
from dataclasses import dataclass
from datetime import date

from .assumptions import Assumption

PREFIX = "last_90_days."
TOLERANCE = 0.10       # a rate up to 10% better than the real one is not flagged
SMALL_SAMPLE = 20      # fewer leads than this and the close rate is shaky
STALE_DAYS = 120

LABELS = {"close_rate": "Close rate", "leads_per_month": "Leads per month",
          "average_sale": "Average sale", "cost_per_lead": "Cost per lead"}
NEEDS = {"close_rate": ("leads", "new_customers"), "leads_per_month": ("leads",),
         "average_sale": ("revenue", "jobs"), "cost_per_lead": ("ad_spend", "leads")}
QUESTIONS = {
    "leads": "In the last 90 days, how many new people contacted you (calls, messages, forms)?",
    "new_customers": "In the last 90 days, how many of those new people became paying customers?",
    "jobs": "In the last 90 days, how many paid jobs or orders did you complete in total?",
    "revenue": "In the last 90 days, how much did you take in from those jobs or orders, in dollars?",
    "ad_spend": "In the last 90 days, how much did you spend on ads, in dollars?",
}

# Scorecard metric names we can match safely. Rates with a different starting point
# (website visitors, quotes, qualified leads) are skipped: they aren't comparable.
SKIP = re.compile(r"website|visitor|landing|page|click|quote|estimate|proposal|qualified|repeat|email", re.I)
NAMES = {
    "close_rate": re.compile(r"\b(clos(e|ing)|win|booking) rate\b|\b(leads?|calls?|inquir(y|ies))\b.*\b(become|became|turn|convert\w*|to|into)\b"
                             r".*\b(book\w*|jobs?|customers?|sales?|clients?)\b", re.I),
    "cost_per_lead": re.compile(r"\bcost per (new )?(lead|inquiry)\b|\bCPL\b", re.I),
    "average_sale": re.compile(r"\baverage (sale|ticket|order|job|invoice)( value| size)?\b", re.I),
    "leads_per_month": re.compile(r"\b(leads|inquiries)\b.*\b(per|a|each) month\b|\bmonthly (new )?(leads|inquiries)\b", re.I),
}
NUMBER = r"\d[\d,]*(?:\.\d+)?"


@dataclass
class Finding:
    kind: str
    status: str            # "gap", "stretch goal", "ok" or "no data"
    where: str
    message: str


def parse_value(kind: str, text) -> float | None:
    """The number in '50%', '$30-$40' or '25 a month'. For a range, the end that is
    easiest to reach, so a range is only flagged when all of it is hopeful."""
    text = str(text or "")
    if kind == "close_rate":
        found = re.search(rf"({NUMBER})\s*%?\s*(?:(?:-|–|to)\s*({NUMBER})\s*)?%", text)
    elif kind in ("average_sale", "cost_per_lead"):
        found = re.search(rf"\$\s*({NUMBER})(?:\s*(?:-|–|to)\s*\$?\s*({NUMBER}))?", text)
    else:
        found = None if re.search(r"[%$]", text) else re.search(rf"({NUMBER})(?:\s*(?:-|–|to)\s*({NUMBER}))?", text)
    if not found:
        return None
    values = [float(g.replace(",", "")) for g in found.groups() if g]
    return max(values) if kind == "cost_per_lead" else min(values)


def actuals(intake) -> dict[str, float]:
    """The real rates, only where the numbers behind them exist and make sense."""
    n = intake.last_90_days
    if n is None:
        return {}
    real = {}
    if n.leads and n.new_customers is not None and n.new_customers <= n.leads:
        real["close_rate"] = 100 * n.new_customers / n.leads
    if n.leads is not None:
        real["leads_per_month"] = n.leads / 3
    if n.jobs and n.revenue is not None:
        real["average_sale"] = n.revenue / n.jobs
    if n.leads and n.ad_spend:
        real["cost_per_lead"] = n.ad_spend / n.leads
    return real


def plan_rates(system) -> list[tuple[str, float, str, bool]]:
    """(kind, value, where it is used, is it a future target) for every rate in the plan."""
    rates = []
    for r in system.plan_rates:
        value = parse_value(r.kind, r.value)
        if value is None and re.fullmatch(rf"\s*{NUMBER}\s*", r.value):   # a bare "50"
            value = float(r.value.replace(",", ""))
        if value is not None:
            rates.append((r.kind, value, r.used_for, False))
    for k in system.kpi_scorecard:
        kind = next((name for name, rx in NAMES.items() if rx.search(k.metric)), None)
        if not kind or SKIP.search(k.metric):
            continue
        for text, is_target in ((k.baseline, False), (k.target, True)):
            value = parse_value(kind, text)
            if value is not None:
                rates.append((kind, value, f"scorecard: {k.metric}", is_target))
    return rates


def show(kind: str, value: float) -> str:
    if kind == "close_rate":
        return f"{value:.0f}%"
    return f"${value:,.0f}" if kind in ("average_sale", "cost_per_lead") else f"{value:,.0f}"


def _unknown(intake, key: str) -> bool:
    return bool(intake.last_90_days and key in intake.last_90_days.not_tracked)


def check(intake, system) -> list[Finding]:
    real, found = actuals(intake), []
    for kind, value, where, is_target in plan_rates(system):
        label, planned = LABELS[kind], show(kind, value)
        if kind not in real:
            missing = [k for k in NEEDS[kind] if intake.last_90_days is None or getattr(intake.last_90_days, k) is None]
            why = ("the owner doesn't track it, so measure it before relying on this"
                   if missing and all(_unknown(intake, k) for k in missing)
                   else "no 90-day numbers to compare it with yet" if missing
                   else "the 90-day numbers can't give this rate")
            found.append(Finding(kind, "no data", where, f"{label}: the plan uses {planned}, but {why}."))
            continue
        actual = real[kind]
        better = value < actual * (1 - TOLERANCE) if kind == "cost_per_lead" else value > actual * (1 + TOLERANCE)
        seen = show(kind, actual)
        if not better:
            found.append(Finding(kind, "ok", where, f"{label}: the plan uses {planned}; the last 90 days show {seen}."))
        elif is_target:
            found.append(Finding(kind, "stretch goal", where,
                                 f"{label}: the target is {planned}, but the last 90 days show {seen}. "
                                 "Fine as a goal; don't budget on it."))
        else:
            extra = ""
            if kind == "close_rate" and actual:
                extra = f" At the real rate, it needs {value / actual:.1f}x the leads for the same number of customers."
            found.append(Finding(kind, "gap", where, f"{label}: the plan assumes {planned}, but the last 90 days show {seen}.{extra}"))
    return found


def data_notes(intake) -> list[str]:
    """Reasons to be careful with the 90-day numbers themselves."""
    n = intake.last_90_days
    if n is None:
        return []
    notes = []
    if n.leads is not None and n.new_customers is not None and n.new_customers > n.leads:
        notes.append(f"{n.new_customers:g} new customers from {n.leads:g} leads can't be right. Repeat customers may "
                     "be counted in; fix last_90_days in intake.json.")
    elif n.leads and n.leads < SMALL_SAMPLE and n.new_customers is not None:
        notes.append(f"Only {n.leads:g} leads in 90 days: treat the close rate as a rough guide.")
    try:
        age = (date.today() - date.fromisoformat(n.as_of or "")).days
        if age > STALE_DAYS:
            notes.append(f"These numbers are from {n.as_of}. Ask for fresh ones.")
    except ValueError:
        pass
    return notes


def questions(intake, system) -> list[Assumption]:
    """Ask for the numbers behind the plan's rates. Leads and new customers are always
    worth asking for; the rest only when the plan uses a rate that needs them."""
    kinds = {"close_rate"} | {r[0] for r in plan_rates(system)}
    wanted = {k for kind in kinds for k in NEEDS[kind]}
    n = intake.last_90_days
    return [Assumption(text=q, field=PREFIX + key, sources=["90-day check"]) for key, q in QUESTIONS.items()
            if key in wanted and (n is None or getattr(n, key) is None) and not _unknown(intake, key)]


def read_answer(text: str) -> tuple[str, float | None]:
    """('number', 40) for '40', 'about 40' or '$1,200'; ('unknown', None) for "don't know";
    ('unclear', None) for anything else, such as '3 a week', which must not be saved as 3."""
    low = text.strip().lower().rstrip(".!").replace("’", "'")
    if re.fullmatch(r"(i )?(don'?t|do not) (know|track( it| that| this)?)|not sure|no idea|unknown|not tracked|n/?a", low):
        return "unknown", None
    m = re.fullmatch(rf"(?:about|around|roughly|approximately|maybe|~)?\s*\$?\s*({NUMBER})"
                     rf"(?:\s*(?:-|–|to)\s*\$?\s*({NUMBER}))?"
                     r"\s*(?:leads?|people|calls?|customers?|jobs?|orders?|dollars|total|in total)?", low)
    if not m:
        return "unclear", None
    values = [float(g.replace(",", "")) for g in m.groups() if g]
    return "number", sum(values) / len(values)
