"""The monthly cycle: a Monthly Report for the client and a Next Month Plan for FLS.

Each month you fill in "Monthly numbers" on FLS Intake (calls, leads, jobs, reviews,
what FLS did, wins, problems, and where their goal numbers stand). pull_clients.py
brings it to clients/<client>/monthly/YYYY-MM.json. Then, for each month that is new
or changed:

  1. Code builds the numbers: this month vs. last month, and each goal: start -> now -> target.
  2. One AI request writes the review against the plan: what we did, results in plain words,
     wins, next month (client side); on track or not, what to adjust, and next month's
     steps (FLS side). The playbook's steps for the coming weeks are the starting point.
  3. Two PDFs in output/<client>/monthly/:
       <client>_monthly_report_YYYY-MM.pdf   send to the client
       <client>_next_month_plan_YYYY-MM.pdf  FLS only

    python monthly.py clients/<client>            # every month that needs it
    python monthly.py clients/<client> 2026-11    # one month (rebuilds it)
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import List, Literal

from pydantic import BaseModel, Field

from .llm import ask_json

METRICS = [  # (key, label) in report order
    ("calls", "Phone calls"), ("leads", "Other leads"), ("jobs", "Jobs booked / sales"),
    ("revenue", "Revenue"), ("missed_calls", "Missed calls"), ("new_reviews", "New Google reviews"),
    ("rating", "Google rating"), ("profile_views", "Google profile views"),
    ("website_visits", "Website visits"), ("ad_spend", "Ad spend"),
]
LOWER_IS_BETTER = {"missed_calls"}


class NextStep(BaseModel):
    task: str
    how: str = Field(description="1-2 sentences, specific to this client")
    owner: Literal["FLS", "client", "FLS + client"]
    done_when: str


class MonthlyReview(BaseModel):
    # Client-facing (Monthly Report)
    headline: str = Field(description="One plain sentence about the month for the owner")
    what_we_did: List[str] = Field(max_length=6, description="Work FLS finished this month, plain words")
    results: List[str] = Field(max_length=4, description="What the numbers mean, plain words, honest")
    wins: List[str] = Field(default=[], max_length=4)
    next_month: List[str] = Field(min_length=1, max_length=5, description="What FLS will do next month, plain words")
    we_need_from_you: List[str] = Field(default=[], max_length=4)
    # FLS only (Next Month Plan)
    status: Literal["ahead", "on track", "behind"]
    status_why: str = Field(description="One line: why, citing the numbers")
    adjustments: List[str] = Field(default=[], max_length=4, description="Changes to the plan the numbers call for")
    next_month_steps: List[NextStep] = Field(min_length=3, max_length=10)
    risks: List[str] = Field(default=[], max_length=3)


# ---------------------------------------------------------------- data

def months(client_dir: Path) -> list[str]:
    d = client_dir / "monthly"
    return sorted(p.stem for p in d.glob("*.json") if re.fullmatch(r"\d{4}-\d{2}", p.stem)) if d.exists() else []


def load_month(client_dir: Path, month: str) -> dict:
    return json.loads((client_dir / "monthly" / f"{month}.json").read_text())


def num(v) -> float | None:
    """'$1,250' -> 1250.0, '4.9' -> 4.9, '' -> None."""
    if v in (None, ""):
        return None
    m = re.search(r"-?\d[\d,]*\.?\d*", str(v))
    return float(m.group(0).replace(",", "")) if m else None


def fmt(v: float | None, key: str = "") -> str:
    if v is None:
        return "-"
    if key in ("revenue", "ad_spend"):
        return f"${v:,.0f}"
    return f"{v:,.1f}" if key == "rating" or v != int(v) else f"{v:,.0f}"


def metric_rows(this: dict, last: dict | None) -> list[list[str]]:
    """[label, this month, last month, change, 'better'|'worse'|'same'|''] for each metric filled in."""
    rows = []
    for key, label in METRICS:
        a, b = num(this.get(key)), num((last or {}).get(key))
        if a is None and b is None:
            continue
        change, flag = "-", ""
        if a is not None and b is not None:
            d = a - b
            change = ("+" if d > 0 else "") + fmt(d, key) if d else "no change"
            if key == "ad_spend":
                flag = "same"
            else:
                flag = "same" if d == 0 else ("better" if (d < 0) == (key in LOWER_IS_BETTER) else "worse")
        rows.append([label, fmt(a, key), fmt(b, key) if last else "-", change, flag])
    return rows


def goal_rows(intake: dict, this: dict) -> list[list[str]]:
    rows = []
    now = this.get("goal_numbers") or {}
    for g in intake.get("current_numbers") or []:
        name = g.get("name")
        if not name:
            continue
        start, target, cur = num(g.get("current")), num(g.get("target")), num(now.get(name))
        progress = ""
        if None not in (start, target, cur) and target != start:
            pct = max(0, min(100, round(100 * (cur - start) / (target - start))))
            progress = f"{pct}% of the way"
        rows.append([name, g.get("current") or "-", now.get(name) or "-", g.get("target") or "-",
                     g.get("timeframe") or "", progress])
    return rows


def _steps_for_month(playbook: dict, month_no: int) -> list[str]:
    """Playbook steps whose week range falls in a 4-week month window (month 1 = weeks 1-4)."""
    lo, hi = (month_no - 1) * 4 + 1, month_no * 4
    out = []
    for ph in playbook.get("phases", []):
        m = re.search(r"(\d+)\s*[-–to]+\s*(\d+)", ph.get("weeks") or ph.get("name", ""))
        a, b = (int(m.group(1)), int(m.group(2))) if m else (1, 999)
        if a <= hi and b >= lo:
            out += [f"{ph['name']}: {s['task']} ({s['owner']})" for s in ph.get("steps", [])]
    return out


def _load(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


# ---------------------------------------------------------------- review

def build_review(client_dir: Path, out: Path, month: str) -> MonthlyReview:
    intake = _load(client_dir / "intake.json")
    brief = _load(out / "4_strategy_brief.json")
    playbook = _load(out / "6_playbook.json")
    all_months = months(client_dir)
    month_no = all_months.index(month) + 1
    this = load_month(client_dir, month)
    history = [load_month(client_dir, m) for m in all_months[:month_no]]

    hist_lines = []
    for h in history:
        vals = ", ".join(f"{label}: {h[k]}" for k, label in METRICS if h.get(k))
        goals = "; ".join(f"{k}: {v}" for k, v in (h.get("goal_numbers") or {}).items())
        hist_lines.append(f"- {h['month']}: {vals or 'no numbers'}" + (f" | goals: {goals}" if goals else ""))
    goals = "\n".join(f"- {g.get('name')}: started {g.get('current')}, target {g.get('target')} ({g.get('timeframe')})"
                      for g in intake.get("current_numbers") or [] if g.get("name"))
    metrics = "\n".join(f"- {m.get('metric')}: {m.get('current')} -> {m.get('target')} ({m.get('timeframe')})"
                        for m in brief.get("success_metrics", []))
    planned_now = _steps_for_month(playbook, month_no)
    planned_next = _steps_for_month(playbook, month_no + 1)

    prompt = f"""Write month {month_no} of FLS's work for this client: a Monthly Report for the owner and a
Next Month Plan for FLS.

Client: {intake.get('business_name')} ({intake.get('industry')}, {intake.get('location')})
Package: {brief.get('recommended_package')}

THEIR GOALS (from the discovery call):
{goals or '(none recorded)'}
PLAN'S SUCCESS METRICS:
{metrics or '(none)'}

NUMBERS BY MONTH (most recent last):
{chr(10).join(hist_lines)}

THIS MONTH ({month}) FROM FLS:
- What FLS did: {this.get('work_done') or '(not filled in)'}
- Wins: {this.get('wins') or '-'}
- Problems or delays: {this.get('problems') or '-'}
- What the client said: {this.get('client_feedback') or '-'}
- Notes for next month: {this.get('notes') or '-'}

PLAYBOOK STEPS SCHEDULED FOR THIS MONTH:
{chr(10).join('- ' + s for s in planned_now) or '- (none scheduled; past the playbook)'}
PLAYBOOK STEPS SCHEDULED FOR NEXT MONTH:
{chr(10).join('- ' + s for s in planned_next) or '- (none scheduled: plan the next stage of growth)'}

Rules:
- Client side (headline, what_we_did, results, wins, next_month, we_need_from_you): plain, confident,
  honest words for a busy owner. Never mention audits, scores, checkpoints, playbooks, AI or engines.
  Don't claim results the numbers don't show; if it's early or numbers are missing, say so simply.
- what_we_did: from "What FLS did" and this month's scheduled steps. Don't invent work.
- status: compare the numbers with their goals and the month we're in (early months are about setup).
- next_month_steps: start from next month's scheduled playbook steps, then adjust for what the numbers,
  problems and notes show. Concrete tasks, owner, and a checkable done_when.
- Never invent numbers."""
    return ask_json(prompt, MonthlyReview)


def _hash(client_dir: Path, out: Path, month: str) -> str:
    h = hashlib.sha256()
    for m in months(client_dir)[: months(client_dir).index(month) + 1]:
        h.update((client_dir / "monthly" / f"{m}.json").read_bytes())
    for f in (out / "6_playbook.json", client_dir / "intake.json"):
        if f.exists():
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


def run(client_dir: Path, only: str | None = None) -> list[Path]:
    """Build reviews and PDFs for every month that is new or changed. Returns the PDF paths."""
    from .playbook import scrub
    from .report import build_monthly_report, build_next_month_plan
    out = Path("output") / client_dir.name
    mdir = out / "monthly"
    mdir.mkdir(parents=True, exist_ok=True)
    todo = [only] if only else months(client_dir)
    made = []
    for month in todo:
        if month not in months(client_dir):
            print(f"  no numbers saved for {month} on FLS Intake")
            continue
        stamp = mdir / f".{month}.hash"
        h = _hash(client_dir, out, month)
        saved = mdir / f"{month}_review.json"
        if not only and stamp.exists() and stamp.read_text().strip() == h and saved.exists():
            continue
        print(f"  writing the {month} review ...")
        review = build_review(client_dir, out, month)
        # client text must not give away the process
        review.headline = scrub(review.headline)
        for name in ("what_we_did", "results", "wins", "next_month", "we_need_from_you"):
            setattr(review, name, [scrub(x) for x in getattr(review, name) if scrub(x)])
        saved.write_text(review.model_dump_json(indent=2))
        stamp.write_text(h + "\n")
        made.append(build_monthly_report(client_dir, month, review))
        made.append(build_next_month_plan(client_dir, month, review))
    return made
