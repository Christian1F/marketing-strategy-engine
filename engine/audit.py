"""The FLS Growth Audit: blank score sheets, scoring, and the package
recommendation. No AI here. The audit is scored by a person (you), and the
math follows the rules in the Consulting Binder exactly.
"""
import csv
import json
from pathlib import Path

from .schemas import AuditResult, CategoryScore

DATA = Path(__file__).resolve().parent.parent / "data"
CHECKLIST = json.loads((DATA / "audit_checklist.json").read_text())
PACKAGES = json.loads((DATA / "packages.json").read_text())
MODELS = json.loads((DATA / "business_models.json").read_text())


def _intake(client_dir: Path) -> dict:
    path = client_dir / "intake.json"
    return json.loads(path.read_text()) if path.exists() else {}


def local_presence(intake: dict) -> bool:
    model = MODELS["models"].get(intake.get("business_model") or "other", MODELS["models"]["other"])
    return bool(model["local_presence"])

SHEET_NAME = "audit_scores.csv"
TIER_ORDER = ["Foundation", "Launch", "Growth", "Legacy"]
COLUMNS = ["number", "category", "checkpoint", "score", "notes"]
FULL_MAX = 2 * sum(len(c["checkpoints"]) for c in CHECKLIST["categories"])


def new_sheet(client_dir: Path) -> Path:
    """Write a blank score sheet (one row per checkpoint) into the client's folder."""
    path = client_dir / SHEET_NAME
    if path.exists():
        raise FileExistsError(f"{path} already exists - not overwriting your scores.")
    intake = _intake(client_dir)
    key = intake.get("business_model") or "other"
    model = MODELS["models"].get(key, MODELS["models"]["other"])
    maybe = set(model["maybe_na"])
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for cat in CHECKLIST["categories"]:
            for cp in cat["checkpoints"]:
                hint = f"Often n/a for {key}: score na if it truly doesn't apply" if cp["number"] in maybe else ""
                w.writerow([cp["number"], f'{cat["number"]}. {cat["name"]}', cp["checkpoint"], "", hint])
    return path


def read_sheet(client_dir: Path) -> dict[int, tuple[int | str | None, str]]:
    """Return {checkpoint number: (0/1/2, 'na' or None, notes)}; rejects bad scores."""
    path = client_dir / SHEET_NAME
    if not path.exists():
        raise FileNotFoundError(f"No audit sheet at {path}. Run: python audit.py new {client_dir}")
    scores, problems = {}, []
    with path.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if (row.get("notes") or "").startswith("Often n/a for "):
                row["notes"] = ""
            num = int(row["number"])
            raw = (row.get("score") or "").strip()
            if raw == "":
                scores[num] = (None, row.get("notes", "").strip())
            elif raw in ("0", "1", "2"):
                scores[num] = (int(raw), row.get("notes", "").strip())
            elif raw.lower() in ("na", "n/a"):
                scores[num] = ("na", row.get("notes", "").strip())
            else:
                problems.append(f"#{num}: score must be 0, 1, 2, na or blank (got '{raw}')")
    if problems:
        raise ValueError("Fix these rows in audit_scores.csv:\n  " + "\n  ".join(problems))
    return scores


def package_scope(package: str, has_local_presence: bool = True) -> dict:
    """What a package covers: whole audit categories (its tier and the tiers
    below it) plus any extra checkpoints added in data/packages.json."""
    name = package.split(" (")[0]
    rank = TIER_ORDER.index(name)
    cats = {c["number"] for c in CHECKLIST["categories"]
            if any(e in TIER_ORDER and TIER_ORDER.index(e) <= rank for e in c.get("engagements") or [])}
    extra = set()
    for tier, rule in PACKAGES.get("extra_scope", {}).items():
        if rule.get("applies_if") == "local_presence" and not has_local_presence:
            continue
        if TIER_ORDER.index(tier) <= rank:
            extra.update(rule["checkpoints"])
    return {"categories": cats, "checkpoints": extra}


def category_of(checkpoint: int) -> dict:
    for c in CHECKLIST["categories"]:
        if any(cp["number"] == checkpoint for cp in c["checkpoints"]):
            return c
    raise KeyError(checkpoint)


def _tier_for(total: int, max_total: int) -> dict:
    scaled = round(total * 600 / max_total) if max_total else 0
    for band in PACKAGES["scoring_guide"]:
        if band["min"] <= scaled <= band["max"]:
            return band
    raise ValueError(f"Score {total}/{max_total} is out of range")


def _tier_above(package: str) -> str | None:
    names = [b["package"] for b in PACKAGES["scoring_guide"]]
    i = names.index(package)
    return names[i + 1] if i + 1 < len(names) else None


def score(client_dir: Path) -> AuditResult:
    sheet = read_sheet(client_dir)
    cats, unscored = [], 0
    for cat in CHECKLIST["categories"]:
        pts, maxp, weak, missing, na, notes = 0, 0, [], [], [], []
        for cp in cat["checkpoints"]:
            s, note = sheet.get(cp["number"], (None, ""))
            label = f'#{cp["number"]} {cp["checkpoint"]}'
            if s == "na":
                na.append(label)
                if note:
                    notes.append(f"{label}: {note}")
                continue
            maxp += 2
            if s is None:
                unscored += 1
            else:
                pts += s
            if s == 0:
                missing.append(label)
            elif s == 1:
                weak.append(label)
            if note:
                notes.append(f"{label}: {note}")
        pct = round(100 * pts / maxp) if maxp else 100
        cats.append(CategoryScore(
            number=cat["number"], name=cat["name"], part=cat["part"], scope=cat["scope"],
            points=pts, max_points=maxp, percent=pct,
            not_applicable=na, missing=missing, weak=weak, notes=notes,
            one_time_projects=cat.get("one_time_projects", []),
            engagements=cat.get("engagements") or [],
            refer_to=cat.get("refer_to"),
        ))

    total = sum(c.points for c in cats)
    max_total = sum(c.max_points for c in cats)
    na_count = sum(len(c.not_applicable) for c in cats)
    part_a = sum(c.points for c in cats if c.part == "A")
    band = _tier_for(total, max_total)
    has_local = local_presence(_intake(client_dir))

    # Binder rule: any category under 50% -> its One-Time Project is ELIGIBLE,
    # unless the recommended package already covers that category. The final
    # picks are made per client in the strategy brief, not here.
    scope = package_scope(band["package"], has_local)
    eligible = []
    for c in sorted(cats, key=lambda c: (c.percent, c.part)):
        if (c.percent < 50 and c.max_points and c.scope == "fix" and c.one_time_projects
                and c.number not in scope["categories"]):
            p = c.one_time_projects[0]
            if not any(x.startswith(p + " project") for x in eligible):
                eligible.append(f"{p} project: {c.number}. {c.name} at {c.percent}%")

    referrals = [f"{c.name} ({c.percent}%) -> refer to {c.refer_to}"
                 for c in cats if c.scope == "refer_out" and c.max_points and c.percent < 50]

    rated = [c for c in cats if c.max_points]
    lowest_three = [f"{c.number}. {c.name} ({c.percent}%)" for c in sorted(rated, key=lambda c: c.percent)[:3]]
    strongest_three = [f"{c.number}. {c.name} ({c.percent}%)" for c in sorted(rated, key=lambda c: -c.percent)[:3]]

    options = [
        "Entry: one add-on project chosen for this client (see the strategy brief)",
        f"Recommended: {band['package']}" + (f" + {band['also']}" if band["also"] else ""),
    ]
    above = _tier_above(band["package"])
    if above:
        options.append(f"Stretch: {above}")

    return AuditResult(
        total=total, max_total=max_total, percent=round(100 * total / max_total) if max_total else 0,
        not_applicable=na_count, local_presence=has_local,
        part_a=part_a, part_b=total - part_a,
        unscored=unscored,
        band_meaning=band["meaning"], recommended_package=band["package"],
        recommended_also=band["also"], proposal_options=options,
        addon_candidates=eligible, referrals=referrals,
        lowest_three=lowest_three, strongest_three=strongest_three,
        categories=cats,
    )


def report_text(r: AuditResult, client_name: str) -> str:
    """A plain-text scorecard you can read in the terminal or paste anywhere."""
    out = [f"FLS Growth Audit: {client_name}", "=" * 48,
           f"Total: {r.total}/{r.max_total} ({r.percent}%)   Part A: {r.part_a}   Part B: {r.part_b}",
           *( [f"{r.not_applicable} checkpoints marked n/a and left out of the max ({FULL_MAX} - {FULL_MAX - r.max_total})."]
              if r.not_applicable else [] ),
           f"Meaning: {r.band_meaning}"]
    if r.unscored:
        out.append(f"WARNING: {r.unscored} checkpoints are blank and counted as 0.")
    out += ["", "Present these three options:"] + [f"  - {o}" for o in r.proposal_options]
    if r.addon_candidates:
        out += ["", "Eligible add-ons (under 50%, not in the package; the strategy brief picks",
                "only the ones that serve this client's goals):"] + [f"  - {a}" for a in r.addon_candidates]
    if r.referrals:
        out += ["", "Refer out:"] + [f"  - {x}" for x in r.referrals]
    out += ["", "Lowest three:   " + "; ".join(r.lowest_three),
            "Strongest three: " + "; ".join(r.strongest_three), "", "By category:"]
    for c in r.categories:
        bar = "#" * (c.percent // 10)
        flag = {"refer_out": " (refer out)", "advise": " (advise)"}.get(c.scope, "")
        if not c.max_points:
            out.append(f"  {c.number:>2}. {c.name:<42} n/a")
            continue
        na_note = f" ({len(c.not_applicable)} n/a)" if c.not_applicable else ""
        out.append(f"  {c.number:>2}. {c.name:<42} {c.points:>2}/{c.max_points:<2} {c.percent:>3}% {bar}{flag}{na_note}")
    return "\n".join(out)
