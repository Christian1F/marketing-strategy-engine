"""The FLS Growth Audit, from the terminal.

    python audit.py auto  clients/<client>     the engine scores it from the intake (you review)
    python audit.py score clients/<client>     total it and pick the package (after any edits)
    python audit.py new   clients/<client>     blank score sheet, if you'd rather score by hand

auto writes audit_scores.csv: every checkpoint 0 (missing), 1 (weak), 2 (working) or na,
with a reason and who scored it ("AI (known)", "AI (likely)", "AI (guess)" or "you").
Change any score you disagree with, then run score. Re-running auto never
overwrites a score you changed.
"""
import json
import sys
from pathlib import Path

from engine import audit
from engine.schemas import load_intake


def show_score(client_dir: Path, intake) -> None:
    from engine import autoscore
    try:
        result = audit.score(client_dir)
    except (ValueError, FileNotFoundError) as err:  # a plain message, not a traceback
        sys.exit(str(err))
    text = audit.report_text(result, intake.business_name)

    focus = autoscore.focus_order(result, client_dir)
    if focus and autoscore.load_priorities(client_dir):
        text += "\n\nFocus first (weak AND important for their goals):"
        for i, (c, p, _) in enumerate(focus[:5], 1):
            why = f" - {p['why']}" if p else ""
            weight = p["weight"] if p else "normal"
            text += f"\n  {i}. {c.name} ({c.percent}%, {weight} priority){why}"
        checks = autoscore.guesses_to_check(client_dir)
        if checks:
            text += "\n\nAI guesses worth confirming with the client (most important first):"
            text += "".join(f"\n  - {q}" for q in checks)
    print(text)

    out = Path("output") / client_dir.name
    out.mkdir(parents=True, exist_ok=True)
    (out / "0_audit.json").write_text(result.model_dump_json(indent=2))
    (out / "0_audit_report.txt").write_text(text)
    print(f"\nSaved to {out}/0_audit.json and 0_audit_report.txt")


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("new", "score", "auto"):
        sys.exit(__doc__)
    cmd, client_dir = sys.argv[1], Path(sys.argv[2])
    if not client_dir.is_dir():
        sys.exit(f"No client folder at {client_dir}")
    intake = load_intake(client_dir / "intake.json")   # business_model decides the n/a reminders

    if cmd == "new":
        try:
            path = audit.new_sheet(client_dir)
        except FileExistsError as err:
            sys.exit(str(err))
        print(f"Created {path} - one row per checkpoint to score 0, 1, 2 or na.")
        return

    if cmd == "auto":
        from engine import autoscore
        print(f"Scoring {intake.business_name} from the intake...")
        s = autoscore.run(client_dir)
        print(f"  {s['written']} scored by the AI ({s['guesses']} are guesses to confirm)"
              + (f", {s['kept']} of your own scores kept" if s["kept"] else "") + ".")
        if s["missing"]:
            print(f"  The AI skipped {len(s['missing'])}: score them yourself in the sheet.")
        print(f"  Review or change any row in {s['sheet']}, then run: python audit.py score {client_dir}\n")

    show_score(client_dir, intake)


if __name__ == "__main__":
    main()
