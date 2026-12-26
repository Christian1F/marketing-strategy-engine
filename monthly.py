"""Monthly Report (client) and Next Month Plan (FLS) from the numbers on FLS Intake.

    python monthly.py clients/<client>            # every month that's new or changed
    python monthly.py clients/<client> 2026-11    # rebuild one month

Usually you don't need this: python fls.py <client> runs it for you.
"""
import sys
from pathlib import Path

from engine import monthly


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    client_dir = Path(sys.argv[1])
    if not (Path("output") / client_dir.name / "6_playbook.json").exists():
        sys.exit(f"Build the plan first: python fls.py {client_dir.name}")
    made = monthly.run(client_dir, sys.argv[2] if len(sys.argv) == 3 else None)
    if not made:
        print("Monthly reports are up to date." if monthly.months(client_dir)
              else "No monthly numbers yet. Add them on FLS Intake: client -> Monthly numbers.")
    for p in made:
        print(("  send to client: " if "monthly_report" in p.name else "  FLS only:       ") + str(p))


if __name__ == "__main__":
    main()
