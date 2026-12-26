"""Make readable PDFs from a client's pipeline output.

    python report.py clients/<client>

Creates three files in output/<client>/:
  <client>_strategy_brief_INTERNAL.pdf   everything, for you to review
  <client>_strategy_brief_client.pdf     the clean version for the client (no audit or engine wording)
  <client>_FLS_playbook.pdf              the step-by-step work checklist (never share)
"""
import sys
from pathlib import Path

from engine.report import build, build_playbook


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    client_dir = Path(sys.argv[1])
    try:
        internal = build(client_dir, internal=True)
        client = build(client_dir, internal=False)
        book = build_playbook(client_dir)
    except FileNotFoundError as err:
        sys.exit(str(err))
    print(f"Review first:  {internal}")
    print(f"Then share:    {client}")
    if book:
        print(f"FLS checklist: {book}   (never share)")
    print("Open them with:  open " + str(internal.parent))


if __name__ == "__main__":
    main()
