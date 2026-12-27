"""answers.txt: the client's answers to the assumption questions.

run.py adds each new question to clients/<client>/answers.txt. You (or the
client) fill in the "answer:" line with yes, no, or the real answer. On the next
run every answered question is written into intake.json as a confirmed fact,
the line turns into "done:", and that question is never asked again.

    [service_radius] Is 20 miles the farthest you'll drive for a job?
      plan assumes: Yes, 20 miles
      if not: we redraw the ad and Google Business service area
      answer: yes
"""
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .assumptions import RESEARCH, field_kind
from . import reality

HEADER = """ANSWERS FOR {name}
Write yes, no, or the real answer after "answer:". Leave it blank if you don't know yet.
  yes = the "plan assumes" line is right and becomes a fact in intake.json.
  no / anything else = your words go into intake.json instead.
Save, then run:  python run.py {client_dir}
Answered questions move into intake.json, turn into "done:" and are never asked again.
This file is updated every run: open questions on top, answered ones below.
"""
ANSWERED = "---------- ALREADY ANSWERED (in intake.json; never asked again) ----------"
YES = {"yes", "y", "yep", "yeah", "correct", "right", "confirmed", "true"}
CATALOGS = ("services", "goals_next_12_months", "competitors", "results_they_want_to_see")
ENTRY = re.compile(r"^\[([^\]]+)\]\s*(.+)$")


@dataclass
class Entry:
    field: str
    question: str
    suggested: str = ""
    answer: str = ""
    done: bool = False
    answer_line: int = -1     # line number of the answer:/done: line
    lines: tuple = ()         # the entry's lines as written, kept when the file is rewritten


def read(path: Path) -> list[Entry]:
    if not path.exists():
        return []
    entries, cur, block = [], None, []
    all_lines = path.read_text().splitlines()
    for i, raw in enumerate(all_lines):
        line = raw.strip()
        m = ENTRY.match(line)
        if m:
            cur = Entry(field=m.group(1).strip(), question=m.group(2).strip())
            entries.append(cur)
            block = [i]
        if cur and line and not line.startswith("-----"):
            cur.lines = tuple(all_lines[block[0]:i + 1])
        if m:
            continue
        if cur and line.lower().startswith("plan assumes:"):
            cur.suggested = line.split(":", 1)[1].strip()
        elif cur and line.lower().startswith("answer:"):
            cur.answer, cur.answer_line = line.split(":", 1)[1].strip(), i
        elif cur and line.lower().startswith("done:"):
            cur.answer, cur.done, cur.answer_line = line.split(":", 1)[1].strip(), True, i
    return entries


def cleared(path: Path) -> list[str]:
    """Questions the owner already answered: never ask them again."""
    return [e.question for e in read(path) if (e.done or e.answer) and not _is_number(e)]


def _is_number(e: Entry) -> bool:
    """A 90-day question: the answer is a number for last_90_days, not a sentence."""
    return e.field.startswith(reality.PREFIX)


def is_open(e: Entry) -> bool:
    """Still needs an answer. A 90-day answer we couldn't read stays open."""
    return not e.done and (not e.answer or _is_number(e))


def _fact(e: Entry) -> str:
    if e.answer.lower().rstrip(".!") in YES:
        fact = re.sub(r"^(yes|yep|yeah)\b[,.:;]?\s*", "", e.suggested, flags=re.I).strip()
        if fact:
            return f"{fact[0].upper()}{fact[1:]} (owner confirmed)"
        return f"{e.question} Owner: yes."
    return f"{e.question} Owner: {e.answer}"


def apply(path: Path, intake_path: Path) -> int:
    """Write new answers into intake.json and mark them done. Returns how many."""
    todo = [e for e in read(path) if e.answer and not e.done]
    if not todo:
        return 0
    data = json.loads(intake_path.read_text())
    unclear = []
    for e in todo:
        if _is_number(e):
            key = e.field[len(reality.PREFIX):]
            kind, value = reality.read_answer(e.answer)
            if kind == "unclear" or key not in reality.QUESTIONS:
                print(f"  couldn't read '{e.answer}' as a 90-day total. Write one number, or don't know: {e.question}")
                unclear.append(e)
                continue
            recent = data.get("last_90_days") or {}
            if kind == "number":
                recent[key] = value
                recent["as_of"] = date.today().isoformat()
            else:
                recent["not_tracked"] = sorted({*recent.get("not_tracked", []), key})
            data["last_90_days"] = recent
            print(f"  answer added to intake.json -> {e.field}: {f'{value:g}' if kind == 'number' else 'not tracked'}")
            continue
        fact = _fact(e)
        # Lists that are catalogs (what they sell, their goals, competitors) shouldn't get
        # sentences mixed in: those answers go to notes.
        kind = field_kind(e.field) if e.field not in (RESEARCH, *CATALOGS) else "other"
        if kind == "list":
            data.setdefault(e.field, [])
            if fact not in data[e.field]:
                data[e.field].append(fact)
            where = e.field
        elif kind == "text" and e.field != "notes":
            old = (data.get(e.field) or "").strip()
            data[e.field] = f"{old} {fact}".strip() if old else fact
            where = e.field
        else:  # numbers table, fixed choices, notes, unknown: notes, with the question for context
            yes = e.answer.lower().rstrip(".!") in YES
            fact = f"{e.question} Owner: {'yes, ' + fact[0].lower() + fact[1:] if yes and e.suggested else e.answer}"
            old = (data.get("notes") or "").strip()
            data["notes"] = f"{old} {fact}".strip() if old else fact
            where = "notes"
        print(f"  answer added to intake.json -> {where}: {fact[:80]}")
    todo = [e for e in todo if e not in unclear]
    if not todo:
        return 0
    intake_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    lines = path.read_text().splitlines()
    stamp = date.today().isoformat()
    for e in todo:
        indent = lines[e.answer_line][: len(lines[e.answer_line]) - len(lines[e.answer_line].lstrip())]
        lines[e.answer_line] = f"{indent}done: {e.answer}   (in intake.json since {stamp})"
    path.write_text("\n".join(lines) + "\n")
    return len(todo)


def sync(path: Path, checklist, client_name: str, client_dir: Path) -> int:
    """Rewrite answers.txt: this run's open questions on top (keeping anything you
    already typed), answered ones below. Returns how many questions are new."""
    old = read(path)
    by_q = {e.question.lower(): e for e in old}
    answered = [e for e in old if not is_open(e)]
    current = [a for a in checklist if a.ask and a.field != RESEARCH and a.text.lower() not in
               {e.question.lower() for e in answered}]
    new = sum(1 for a in current if a.text.lower() not in by_q)
    if not current and not answered and not path.exists():
        return 0
    if path.exists():  # safety copy of the last version, in case anything looks wrong
        backup = Path("output") / client_dir.name / "answers_backup.txt"
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text(path.read_text())
    out = [HEADER.format(name=client_name.upper(), client_dir=client_dir).rstrip("\n")]
    if not current:
        out += ["", "No open questions right now."]
    for a in current:
        out += ["", f"[{a.field}] {a.text}"]
        if a.suggested:
            out.append(f"  plan assumes: {a.suggested}")
        if a.if_different:
            out.append(f"  if not: {a.if_different}")
        typed = by_q.get(a.text.lower())
        out.append(f"  answer: {typed.answer if typed else ''}")
    if answered:
        out += ["", ANSWERED]
        for e in answered:
            out += [""] + list(e.lines)
    path.write_text("\n".join(out) + "\n")
    return new
