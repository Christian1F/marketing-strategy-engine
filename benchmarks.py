"""Record verified benchmarks and software prices once, reuse them for every client.

    python benchmarks.py save clients/<client>   copy this client's AI estimates in as drafts
    python benchmarks.py list                    show what's verified and what's still a draft

Then open data/benchmarks.json, check each draft against a real source (an
industry report, the vendor's pricing page), fix the numbers, fill in "source"
and put today's date in "verified_on". Verified entries replace the AI's
estimates on the next run and drop off the FLS research list.
"""
import json
import sys
from pathlib import Path

from engine.benchmarks import PATH, load
from engine.schemas import load_intake, IndustryProfile, RevenueSystem


def save(client_dir: Path):
    out = Path("output") / client_dir.name
    intake = load_intake(client_dir / "intake.json")
    data = load()
    added = []

    ind_file = out / "1_industry_profile.json"
    if ind_file.exists():
        industry = IndustryProfile.model_validate_json(ind_file.read_text())
        key = intake.industry.lower()
        entry = next((e for e in data["industries"] if key in [m.lower() for m in e.get("match", [])]), None)
        if entry is None:
            entry = {"match": [key], "verified_on": "", "benchmarks": []}
            data["industries"].append(entry)
        if not entry.get("verified_on"):
            have = {b["kpi"].lower() for b in entry["benchmarks"]}
            for b in industry.benchmarks:
                if b.kpi.lower() not in have:
                    entry["benchmarks"].append({"kpi": b.kpi, "typical_range": b.typical_range,
                                                "why_it_matters": b.why_it_matters, "source": ""})
                    added.append(f"benchmark draft: {b.kpi} = {b.typical_range}")

    rev_file = out / "5_revenue_system.json"
    if rev_file.exists():
        system = RevenueSystem.model_validate_json(rev_file.read_text())
        for t in system.tech_stack:
            if not any(k.lower() in t.tool.lower() for k in data["tool_prices"]):
                data["tool_prices"][t.tool] = {"monthly": t.monthly_cost, "plan": "", "verified_on": "", "source": ""}
                added.append(f"price draft: {t.tool} = {t.monthly_cost}")

    PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print("\n".join(added) if added else "Nothing new to add.")
    print(f"\nNext: open {PATH.relative_to(Path.cwd()) if PATH.is_relative_to(Path.cwd()) else PATH}, "
          "check each draft, fill in source and verified_on (e.g. 2026-10-11).")


def show():
    data = load()
    for e in data["industries"]:
        status = f"verified {e['verified_on']}" if e.get("verified_on") else "DRAFT"
        print(f"{', '.join(e.get('match', []))}: {len(e.get('benchmarks', []))} benchmarks ({status})")
    for k, v in data["tool_prices"].items():
        status = f"verified {v['verified_on']}" if v.get("verified_on") else "DRAFT"
        print(f"{k}: {v.get('monthly')} ({status})")
    if not data["industries"] and not data["tool_prices"]:
        print("Empty. Run: python benchmarks.py save clients/<client>")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "save":
        save(Path(sys.argv[2]))
    elif len(sys.argv) == 2 and sys.argv[1] == "list":
        show()
    else:
        sys.exit(__doc__)
