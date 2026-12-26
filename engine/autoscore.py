"""The engine scores the FLS Growth Audit for you (you review it).

    python audit.py auto clients/<client>

1. Reads the client's intake.json (what you collected on the discovery call)
   and the list of files they gave you.
2. Asks the AI to score every checkpoint 0 / 1 / 2 / na, with a one-line reason
   and how sure it is: known (the intake says so), likely, or guess.
3. Ranks the 9 "What we look at" areas (Part A) by how much each matters for
   THIS client's industry and goals: high, normal or low.
4. Writes audit_scores.csv (same sheet as before, plus a "by" column) and
   audit_priorities.json into the client folder.

Your edits always win: re-running only replaces rows the AI scored last time
and you haven't changed. Change any score in audit_scores.csv, then run
python audit.py score clients/<client> to total it.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import List, Literal

from pydantic import BaseModel, Field

from . import audit
from .llm import ask_json

AI_RECORD = ".ai_scores.json"           # what the AI wrote last time (to spot your edits)
PRIORITIES = "audit_priorities.json"
COLUMNS = audit.COLUMNS + ["by"]
WEIGHT = {"high": 3, "normal": 2, "low": 1}

# Contact details never go to the AI; they don't change a score.
from .schemas import NON_PLAN_KEYS as PRIVATE_KEYS  # contact, stage and agreement terms stay off the AI


class CheckpointScore(BaseModel):
    number: int
    score: Literal["0", "1", "2", "na"]
    confidence: Literal["known", "likely", "guess"] = Field(
        description="known = the intake states it; likely = strongly implied; guess = no evidence either way")
    reason: str = Field(description="One short line, specific to this business")


class AreaPriority(BaseModel):
    category: int = Field(description="Category number")
    weight: Literal["high", "normal", "low"]
    why: str = Field(description="One line tying it to this client's industry or goals")


class PartScores(BaseModel):
    scores: List[CheckpointScore]


class PartAScores(PartScores):
    priorities: List[AreaPriority] = Field(description="One entry for each Part A category")


def _client_facts(client_dir: Path) -> str:
    intake = json.loads((client_dir / "intake.json").read_text())
    facts = {k: v for k, v in intake.items() if k not in PRIVATE_KEYS}
    return json.dumps(facts, indent=1, ensure_ascii=False)


def _checklist_text(part: str, maybe_na: set) -> str:
    lines = []
    for cat in audit.CHECKLIST["categories"]:
        if cat["part"] != part:
            continue
        lines.append(f"\n## Category {cat['number']}. {cat['name']}")
        for cp in cat["checkpoints"]:
            hint = "   (often n/a for this business type)" if cp["number"] in maybe_na else ""
            lines.append(f"#{cp['number']} {cp['checkpoint']}{hint}")
    return "\n".join(lines)


def _prompt(part: str, facts: str, model_label: str, maybe_na: set, local: bool) -> str:
    scale = audit.CHECKLIST["scale"]
    ask_priorities = part == "A"
    return f"""You are scoring the FLS Growth Audit for a small business, from the notes of a discovery call.

BUSINESS (from the discovery call):
{facts}

Business type: {model_label}. Local search (Google Business Profile, reviews, map listings) {"applies" if local else "does not apply"}.

SCORING SCALE: 0 = {scale['0']}; 1 = {scale['1']}; 2 = {scale['2']}; na = truly cannot or should not apply to this business.

RULES
- Score EVERY checkpoint below exactly once, using its number.
- Base scores on the notes. If the notes clearly say something exists and works, 2. If it exists but is weak,
  basic or inconsistent, 1. If it's clearly missing, 0.
- When the notes don't mention it: judge what a business with these facts most likely has
  (an owner with no website and no marketing history most likely has no email list, no funnel, no CRM),
  score that, and set confidence to "guess".
- Uploaded files count as evidence that the asset exists (a logo file = a logo exists), not that it's strong.
- The WEBSITE section (if present) was read from their live site: score what it shows as "known"
  (a click-to-call link, prices, an FAQ, a booking tool, GA4...). Something the site clearly lacks
  is "known" missing too. Never guess against what the website shows.
- Use na sparingly: only when the checkpoint makes no sense for this business, never just because it's missing.
- Reasons: one short line each, about THIS business, no filler. For guesses, say what to ask or check.
{'''- PRIORITIES: for each Part A category, say how much it matters for THIS client's industry and goals
  (high / normal / low) and why in one line. Rank by what moves their stated goals, not by how weak it is.
  At least two categories should be high and at least two low.''' if ask_priorities else ''}

CHECKPOINTS (Part {part}):
{_checklist_text(part, maybe_na)}
"""


def _read_existing(path: Path) -> dict[int, dict]:
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8-sig") as f:
        return {int(r["number"]): r for r in csv.DictReader(f)}


def run(client_dir: Path) -> dict:
    """Score the client with the AI and write the sheet. Returns a summary dict."""
    intake = json.loads((client_dir / "intake.json").read_text())
    key = intake.get("business_model") or "other"
    model = audit.MODELS["models"].get(key, audit.MODELS["models"]["other"])
    maybe_na = set(model["maybe_na"])
    local = bool(model["local_presence"])
    facts = _client_facts(client_dir)
    from .website import prompt_block
    site = prompt_block(client_dir)
    if site:
        facts += "\n\n" + site

    numbers = {cp["number"]: (cat, cp) for cat in audit.CHECKLIST["categories"] for cp in cat["checkpoints"]}
    ai: dict[int, CheckpointScore] = {}
    priorities: list[AreaPriority] = []
    for part, cls in (("A", PartAScores), ("B", PartScores)):
        print(f"  scoring Part {part} with the AI...")
        result = ask_json(_prompt(part, facts, model["label"], maybe_na, local), cls)
        wanted = {n for n, (cat, _) in numbers.items() if cat["part"] == part}
        for s in result.scores:
            if s.number in wanted:
                ai[s.number] = s
        if part == "A":
            part_a_cats = {c["number"] for c in audit.CHECKLIST["categories"] if c["part"] == "A"}
            priorities = [p for p in result.priorities if p.category in part_a_cats]

    sheet_path = client_dir / audit.SHEET_NAME
    record_path = client_dir / AI_RECORD
    existing = _read_existing(sheet_path)
    last_ai = json.loads(record_path.read_text()) if record_path.exists() else {}

    kept, written, missing = 0, 0, []
    rows = []
    for n, (cat, cp) in numbers.items():
        old = existing.get(n)
        old_score = (old.get("score") or "").strip().lower() if old else ""
        yours = old is not None and old_score != "" and (
            (old.get("by") or "").strip().lower() == "you" or old_score != str(last_ai.get(str(n), "")).lower())
        if yours:
            rows.append([n, f'{cat["number"]}. {cat["name"]}', cp["checkpoint"], old["score"], old.get("notes", ""), "you"])
            kept += 1
            continue
        s = ai.get(n)
        if s is None:
            missing.append(n)
            rows.append([n, f'{cat["number"]}. {cat["name"]}', cp["checkpoint"], "", "AI skipped this one: score it", ""])
            continue
        note = ("AI guess: " if s.confidence == "guess" else "") + s.reason
        rows.append([n, f'{cat["number"]}. {cat["name"]}', cp["checkpoint"], s.score, note, f"AI ({s.confidence})"])
        written += 1

    with sheet_path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        w.writerows(rows)
    record_path.write_text(json.dumps({str(n): s.score for n, s in ai.items()}, indent=0))
    (client_dir / PRIORITIES).write_text(json.dumps([p.model_dump() for p in priorities], indent=2) + "\n")

    guesses = sum(1 for r in rows if r[5] == "AI (guess)")
    return {"written": written, "kept": kept, "missing": missing, "guesses": guesses, "sheet": sheet_path}


def load_priorities(client_dir: Path) -> dict[int, dict]:
    path = client_dir / PRIORITIES
    if not path.exists():
        return {}
    return {p["category"]: p for p in json.loads(path.read_text())}


def focus_order(result, client_dir: Path) -> list[tuple]:
    """Part A areas ranked by (how weak) x (how much it matters for their goals).
    Returns [(category score, priority dict or None, gap points)], biggest gap first."""
    pri = load_priorities(client_dir)
    out = []
    for c in result.categories:
        if c.part != "A" or not c.max_points:
            continue
        p = pri.get(c.number)
        weight = WEIGHT.get(p["weight"], 2) if p else 2
        out.append((c, p, (100 - c.percent) * weight))
    return sorted(out, key=lambda t: -t[2])


def guesses_to_check(client_dir: Path, limit: int = 12) -> list[str]:
    """The AI's guesses in the areas that matter most: the questions to ask next."""
    rows = _read_existing(client_dir / audit.SHEET_NAME)
    pri = load_priorities(client_dir)
    order = {"high": 0, "normal": 1, "low": 2}
    picks = []
    for n, r in rows.items():
        if r.get("by") != "AI (guess)":
            continue
        cat_num = int(r["category"].split(".")[0])
        weight = pri.get(cat_num, {}).get("weight", "normal")
        picks.append((order.get(weight, 1), n, f'#{n} {r["checkpoint"]}: {r["notes"].replace("AI guess: ", "")}'))
    return [p[2] for p in sorted(picks)[:limit]]
