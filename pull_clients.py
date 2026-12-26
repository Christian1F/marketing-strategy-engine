"""Copy client folders from FLS Intake (a private WordPress form) to this Mac.

    python pull_clients.py                 # every client
    python pull_clients.py example-home-cleaning     # just one

What it does:
  1. Downloads the server's client folders (intake.json, assets/, history/,
     changes.md) over SSH (key-based login, no passwords in code).
  2. Puts them in clients/<client>/. Files you made here (audit_scores.csv,
     answers, etc.) are never touched.
  3. intake.json is merged: a field changed on the phone/laptop form wins; a field
     you or the engine changed here (for example answers.py) is kept.
  4. Prints what's new and whether each client is ready for the engine.

Real client data stays on this Mac: .gitignore already keeps clients/* off GitHub.
"""
from __future__ import annotations

import filecmp
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
CLIENTS = ROOT / "clients"
INCOMING = CLIENTS / ".incoming"

# Server details come from .env, never from code. Without them the engine works offline.
load_dotenv()
SSH_HOST = os.environ.get("FLS_SSH_HOST", "")
SSH_PORT = os.environ.get("FLS_SSH_PORT", "22")
REMOTE = os.environ.get("FLS_REMOTE", "")

# The engine can't run without these (engine/schemas.py -> Intake).
REQUIRED = {
    "business_name": "Business name",
    "industry": "Industry",
    "location": "Home base and area served",
    "services": "Services or products",
    "ideal_customer": "Ideal customer",
    "what_makes_you_different": "What makes them different",
    "goals_next_12_months": "Goals for the next 12 months",
}
SKIP_NAMES = {".DS_Store", ".htaccess", "index.php"}


def download() -> None:
    if not REMOTE:
        sys.exit("FLS_REMOTE is not set in .env, so there is no server to download from.")
    INCOMING.mkdir(parents=True, exist_ok=True)
    cmd = ["rsync", "-az", "--delete", "--exclude", "removed/"]
    if ":" in REMOTE:
        cmd += ["-e", f"ssh -p {SSH_PORT}"]
    cmd += [REMOTE, str(INCOMING) + "/"]
    print("Downloading from the server...")
    result = subprocess.run(cmd)
    if result.returncode != 0:
        sys.exit("Download failed. Check you're online, then try:  ssh -p " + SSH_PORT + " " + SSH_HOST)


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def merge(base: dict, server: dict, local: dict) -> tuple[dict, list[str]]:
    """Three-way merge. Returns the merged intake and the fields the server changed."""
    merged = dict(local)
    changed = []
    for key in sorted(set(base) | set(server)):
        if server.get(key) != base.get(key):          # changed on the form since the last pull
            if key in server:
                merged[key] = server[key]
            else:
                merged.pop(key, None)
            if key not in ("updated", "asset_files", "brand_assets", "created", "source", "client_slug"):
                changed.append(key)
    return merged, changed


def sync_client(slug: str) -> None:
    src = INCOMING / slug
    dest = CLIENTS / slug
    is_new = not dest.exists()
    dest.mkdir(parents=True, exist_ok=True)

    # Every file except intake.json: copy if new or different.
    new_files = []
    for f in sorted(src.rglob("*")):
        rel = f.relative_to(src)
        if f.is_dir() or f.name in SKIP_NAMES or rel.as_posix() == "intake.json":
            continue
        target = dest / rel
        if not target.exists() or not filecmp.cmp(f, target, shallow=False):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
            if rel.parts[0] == "assets":
                new_files.append(rel.as_posix())

    # intake.json: three-way merge against what we pulled last time.
    server = load(src / "intake.json")
    base_path = dest / ".last_pull" / "intake.json"
    base = load(base_path)
    local = load(dest / "intake.json")
    if not local:
        merged, changed = server, ([] if is_new else list(server))
    else:
        merged, changed = merge(base, server, local)
    (dest / "intake.json").write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
    base_path.parent.mkdir(exist_ok=True)
    base_path.write_text(json.dumps(server, indent=2, ensure_ascii=False) + "\n")

    # Report
    name = merged.get("business_name") or slug
    missing = [label for key, label in REQUIRED.items() if not merged.get(key)]
    head = "NEW " if is_new else ""
    if not is_new and not changed and not new_files:
        print(f"  {name}: no changes")
        return
    print(f"\n  {head}{name}   (clients/{slug})")
    if changed:
        print("    updated: " + ", ".join(changed))
    for f in new_files:
        print("    new file: " + f)
    if missing:
        print("    still needed before the engine can run: " + ", ".join(missing))
    else:
        print(f"    ready:  python fls.py {slug}")


def main() -> None:
    only = sys.argv[1] if len(sys.argv) > 1 else None
    download()
    slugs = sorted(p.name for p in INCOMING.iterdir() if p.is_dir() and not p.name.startswith("."))
    if only:
        slugs = [s for s in slugs if s == only]
        if not slugs:
            sys.exit(f"No client folder called '{only}' on the server.")
    if not slugs:
        print("No clients on the server yet.")
        return
    print(f"{len(slugs)} client(s) on the server:")
    for slug in slugs:
        sync_client(slug)
    print("\nDone. Each client's changes.md lists every save, with dates.")


if __name__ == "__main__":
    main()
