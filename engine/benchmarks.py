"""Verified benchmarks and software prices, researched once and reused.

data/benchmarks.json holds, per industry, KPI ranges FLS has checked against a
real source, plus current software prices. When an entry is verified, the
engine uses it instead of asking the AI to estimate, and the matching
"FLS research" items stop appearing on the checklist.

An entry counts only when "verified_on" has a date. benchmarks.py save copies a
client's AI estimates in as an unverified draft for you to check.
"""
import json
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "data" / "benchmarks.json"


def load() -> dict:
    if not PATH.exists():
        return {"industries": [], "tool_prices": {}}
    data = json.loads(PATH.read_text())
    data.setdefault("industries", [])
    data.setdefault("tool_prices", {})
    return data


def for_industry(industry: str) -> dict | None:
    """The verified entry whose match words appear in the client's industry, if any."""
    text = (industry or "").lower()
    for entry in load()["industries"]:
        if entry.get("verified_on") and any(m.lower() in text for m in entry.get("match", [])):
            return entry
    return None


def tool_price(tool: str) -> dict | None:
    """Verified price for a tool (matched by name, ignoring case and plan names)."""
    name = (tool or "").lower()
    for key, info in load()["tool_prices"].items():
        if info.get("verified_on") and key.lower() in name:
            return info
    return None


def prompt_block(industry: str) -> str:
    """Verified numbers for the AI prompts, or '' if there are none."""
    lines = []
    entry = for_industry(industry)
    if entry:
        lines.append(f"Verified benchmarks for this industry (checked {entry['verified_on']}). "
                     "Use exactly these; do not estimate others:")
        lines += [f"- {b['kpi']}: {b['typical_range']} ({b.get('why_it_matters', '')})" for b in entry["benchmarks"]]
    prices = {k: v for k, v in load()["tool_prices"].items() if v.get("verified_on")}
    if prices:
        lines.append("Verified software prices (use these when you pick these tools):")
        lines += [f"- {k}: {v['monthly']} per month ({v.get('plan', '')})" for k, v in prices.items()]
    return ("\n" + "\n".join(lines) + "\n") if lines else ""
