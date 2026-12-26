"""One command per client: pull from FLS Intake, read the website, score, plan, PDFs.

    python fls.py example-home-cleaning            # the normal run
    python fls.py example-home-cleaning --fresh    # rebuild the plan from scratch (ignores the last plan)
    python fls.py example-home-cleaning --no-pull  # skip downloading from FLS Intake (offline)
    python fls.py example-home-cleaning --rescore  # score the audit again even if the intake is unchanged
    python fls.py example-home-cleaning --welcome  # make the Welcome Pack now (normally: when Stage = Signed client)
    python fls.py example-home-cleaning --refresh-site  # read their website again now (normally weekly)
    python fls.py example-home-cleaning --update   # make the Client Update for the client (accomplished + next)
    python fls.py                               # list clients

Steps:
  1. Pull the client's latest answers and files from FLS Intake (wp-admin).
  2. Read their website (pages, prices, phone links, forms, booking, tracking...) as facts.
  3. Score the audit with the engine when it's new, or the intake or website changed since
     the last scoring. Scores you changed in audit_scores.csv are always kept.
  4. Build the plan fresh from today's intake, audit and website (no earlier plan carried
     over), plus the FLS playbook and the PDFs. Reuses saved work only when nothing changed.
  5. Monthly: for each month of numbers on FLS Intake that's new or changed, make the
     Monthly Report (send to the client) and the Next Month Plan (FLS only).
     With --update: the Client Update (talking points: accomplished, what's next).
  6. Open the client's output folder.
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CLIENTS = ROOT / "clients"
PY = sys.executable
SCORE_STAMP = ".ai_intake_hash"   # which intake the audit was last scored from


def intake_hash(client_dir: Path) -> str:
    from engine.schemas import NON_PLAN_KEYS
    data = {k: v for k, v in json.loads((client_dir / "intake.json").read_text()).items() if k not in NON_PLAN_KEYS}
    from engine.website import facts_hash
    data["_website"] = facts_hash(client_dir)   # a changed website re-scores the audit too
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def list_clients() -> None:
    names = sorted(p.name for p in CLIENTS.iterdir()
                   if p.is_dir() and not p.name.startswith((".", "_")) and (p / "intake.json").exists())
    print("Clients on this Mac:" if names else "No clients yet. Fill one in on FLS Intake, then run: python pull_clients.py")
    for n in names:
        print(f"  python fls.py {n}")


def step(n: int, text: str) -> None:
    print(f"\n[{n}/6] {text}")


def main() -> None:
    import os
    os.chdir(ROOT)   # output/ and clients/ are relative to the engine folder
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    if not args:
        print(__doc__)
        list_clients()
        return
    slug = Path(args[0]).name            # accepts "acme" or "clients/acme"
    client_dir = CLIENTS / slug

    step(1, "Pulling the latest from FLS Intake")
    if "--no-pull" in flags:
        print("  skipped (--no-pull)")
    else:
        r = subprocess.run([PY, str(ROOT / "pull_clients.py"), slug], cwd=ROOT)
        if r.returncode != 0:
            if client_dir.exists():
                print("  Couldn't reach FLS Intake; carrying on with the copy on this Mac.")
            else:
                sys.exit(f"  '{slug}' isn't on FLS Intake or this Mac. Check the name: python fls.py")
    if not (client_dir / "intake.json").exists():
        sys.exit(f"No intake for '{slug}'. Run: python fls.py   (to see client names)")

    step(2, "Reading their website")
    from engine import website
    _, status = website.refresh(client_dir, force="--refresh-site" in flags)
    print(f"  {status}")

    step(3, "Scoring the audit")
    stamp = client_dir / SCORE_STAMP
    now = intake_hash(client_dir)
    sheet = client_dir / "audit_scores.csv"
    if not sheet.exists() or not stamp.exists() or stamp.read_text().strip() != now or "--rescore" in flags:
        why = "first time" if not sheet.exists() else "the intake changed since the last scoring"
        print(f"  {why}: the engine scores it (your own edits in audit_scores.csv are kept)")
        r = subprocess.run([PY, str(ROOT / "audit.py"), "auto", str(client_dir)], cwd=ROOT)
        if r.returncode != 0:
            sys.exit("  Scoring stopped. Fix the message above, then run this again.")
        stamp.write_text(now + "\n")
    else:
        print("  intake unchanged since the last scoring: keeping the scores")

    step(4, "Building the plan, playbook and PDFs")
    cmd = [PY, str(ROOT / "run.py"), str(client_dir)] + (["--fresh"] if "--fresh" in flags else [])
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        sys.exit("  The plan didn't finish. Fix the message above, then run this again (finished steps are kept).")

    intake_now = json.loads((client_dir / "intake.json").read_text())
    from engine.report import build_agreement, agreement_ready
    if agreement_ready(intake_now):
        ag = build_agreement(client_dir)
        if ag:
            print(f"  SERVICE AGREEMENT (send to sign): {ag.resolve().relative_to(ROOT)}")
    elif intake_now.get("status") in ("proposal", "client"):
        print("  No agreement yet: fill in 'Agreement & payment terms' (package + price) on FLS Intake")
    stage = intake_now.get("status")
    if stage == "client" or "--welcome" in flags:
        from engine.report import build_welcome_pack
        pack = build_welcome_pack(client_dir)
        if pack:
            print(f"  WELCOME PACK (send to the client): {pack.resolve().relative_to(ROOT)}")

    step(5, "Monthly reports")
    from engine import monthly
    if not monthly.months(client_dir):
        print("  no monthly numbers yet (FLS Intake: client -> Monthly numbers)")
    else:
        made = monthly.run(client_dir)
        for p in made:
            print(("  send to client: " if "monthly_report" in p.name else "  FLS only:       ") + str(p.resolve().relative_to(ROOT)))
        if not made:
            print("  up to date")
    if "--update" in flags:
        from engine.report import build_client_update
        try:
            upd = build_client_update(client_dir)
            print(f"  CLIENT UPDATE (send to the client): {upd.resolve().relative_to(ROOT)}")
        except FileNotFoundError as err:
            print(f"  {err}")
    answers = client_dir / "answers.txt"
    if answers.exists():
        open_q = sum(1 for line in answers.read_text().splitlines() if line.strip() == "answer:")
        if open_q:
            print(f"  {open_q} unanswered question(s) in {answers.resolve().relative_to(ROOT)}")

    step(6, "Opening the folder")
    out = ROOT / "output" / slug
    if sys.platform == "darwin" and out.exists():
        subprocess.run(["open", str(out)])
    print(f"  {out.resolve().relative_to(ROOT)}/")


if __name__ == "__main__":
    main()
