"""Stage 6: the FLS playbook (internal) and the client overview.

Built last, from everything before it:
- playbook: the step-by-step work FLS does for this client, phase by phase, so each
  new client is "run the steps", not "rethink the process".
- overview: the plain-language version for the client: what's working, what's holding
  them back, what's missing, and what happens first. It never mentions the audit,
  scores, checkpoints or the engine. scrub() enforces that in code too.
"""
from __future__ import annotations

import re
import json
from pathlib import Path
from typing import List, Literal

from pydantic import BaseModel, Field

from .llm import ask_json
from .schemas import AssumptionFlag


class PlaybookStep(BaseModel):
    task: str = Field(description="Short imperative, e.g. 'Claim and verify the Google Business Profile'")
    how: str = Field(description="1-3 sentences: exactly how FLS does it for THIS client (tools, settings, wording)")
    owner: Literal["FLS", "client", "FLS + client"]
    deliverable: str = Field(description="What exists when it's done")
    done_when: str = Field(description="A checkable finish line, e.g. 'Profile verified, 10 photos, booking link live'")
    checkpoints: List[int] = Field(default=[], description="Audit checkpoint numbers this step fixes")
    standard: bool = Field(default=False, description="Leave false. FLS standard steps are added by code.")


class PlaybookPhase(BaseModel):
    name: str = Field(description="e.g. 'Weeks 1-2: Set up the basics'")
    weeks: str = Field(description="e.g. 'Weeks 1-2'")
    goal: str = Field(description="One line: what this phase achieves for the client's goals")
    steps: List[PlaybookStep] = Field(min_length=1, max_length=15)


class ClientOverview(BaseModel):
    headline: str = Field(description="One sentence the owner would agree with, about where they are and where this takes them")
    working: List[str] = Field(min_length=1, max_length=4, description="Real strengths to build on")
    holding_back: List[str] = Field(min_length=2, max_length=4, description="What exists but is costing them customers")
    missing: List[str] = Field(min_length=1, max_length=5, description="Pieces they don't have yet that their goals need")
    first_30_days: List[str] = Field(min_length=3, max_length=6, description="What FLS will have done 30 days in, in plain words")
    what_to_expect: str = Field(description="2-3 sentences: realistic results and timing, no promises of specific numbers")
    we_need_from_you: List[str] = Field(min_length=1, max_length=6, description="What the owner must provide or do")


class Playbook(BaseModel):
    phases: List[PlaybookPhase] = Field(min_length=1, max_length=10)
    risks_to_watch: List[str] = Field(default=[], max_length=5, description="What could stall the plan, and the early sign")
    overview: ClientOverview
    assumptions_to_verify: List[AssumptionFlag] = []


# Words that would reveal FLS's process to the client.
_SCRUB = [
    (r"^\s*(?:checkpoints?\s*)?#\d+[^:.]{0,60}:\s*", ""),                                   # "Checkpoint #14: ..."
    (r"\s*\([^()]*\d{1,3}\s*%[^()]*\)", ""),                                                # "(Reputation scored 60%)"
    (r"\b(?:an?\s+|your\s+|the\s+)?(?:FLS Growth\s+)?(?:audit\s+)?score[ds]?\s+(?:of\s+|at\s+)?(?:only\s+|just\s+)?\d{1,3}\s*%\s*", ""),
    (r"\b(?:rated|scored|sits at|is at|at)\s+(?:only\s+|just\s+)?\d{1,3}\s*%", ""),
    (r"\s*\((?:see\s+)?(?:checkpoints?\s*)?#\d+(?:\s*(?:,|and|&|/)\s*#?\d+)*\)", ""),   # (#12, #14)
    (r"\s*(?:checkpoints?\s*)?#\d+(?:\s*(?:,|and|&|/)\s*#?\d+)*", ""),                   # #12, #14
    (r"\s*\(\s*\d{1,3}\s*%\s*\)", ""),
    (r"\s*\(\s*[:;,]?\s*(?:rating|score)\s*\d*\s*\)", ""),
    (r"\s*\(\s*[:;,]\s*\d+\s*\)", ""),                                                         # "(: 1)" left after removing #NN
    (r"\s*[;,:-]?\s*\b(?:scored|score|rated|rating)\s+(?:of\s+)?\d+(?:\s*/\s*\d+)?(?:\s+(?:across|on|in)\s+[\w ]+?)?(?=[.;,)]|$)", ""),   # "; score 0 across most metrics"                                  # "(: score 0)"
    (r"\b(?:a|an)\s+\d{1,3}\s*%\s+(?:audit\s+)?(?:score|rating|review)\b", "an early stage"),     # "a 26% score"
    (r"\b\d{1,3}\s*%\s+(?:audit\s+)?(?:score|rating)\s+in\s+(?:the\s+)?([\w &/]+?)\s+category", r"gaps in \1"),
    (r"[,;]?\s*\b\d{1,3}\s*%\s*(?:audit\s+)?(?:score|rating)\b\s*(?:\(\s*-?\s*\))?", ""),                                                     # (8%)
    (r"\bFLS Growth Audit\b", "our review"),
    (r"\bthe audit\b", "our review"),
    (r"\baudit(?:ed)? scores?\b", "review"),
    (r"\baudits?\b", "review"),
    (r"\bscored\b", "rated"),
    (r"\bscores?\b", "rating"),
    (r"\bcheckpoints?\b", "item"),
    (r"\b(?:the )?(?:AI|strategy) engine\b", "our team"),
    (r"\bthe AI\b", "our team"),
]


def scrub(text: str) -> str:
    """Make one piece of text safe for the client's copy."""
    s = str(text or "")
    for pat, rep in _SCRUB:
        s = re.sub(pat, rep, s, flags=re.IGNORECASE)
    s = re.sub(r"\s{2,}", " ", s).replace(" ,", ",").replace(" .", ".").replace("()", "")
    s = s.strip().lstrip(":;,- ").strip()
    return s[:1].upper() + s[1:]


def changed_beyond_citations(before: str, after: str) -> bool:
    """True when scrub() removed more than (#NN) citations: worth a human look."""
    no_cites = re.sub(r"\(?\s*#\d+(?:\s*(?:,|and|&|/)\s*#?\d+)*\s*\)?", "", str(before or ""))
    return re.sub(r"\W", "", no_cites).lower() != re.sub(r"\W", "", str(after or "")).lower()


def leaks(text: str) -> list[str]:
    """What in a piece of text would still give the process away."""
    found = re.findall(r"#\d+|\d{1,3}\s*%|\baudit\w*|\bcheckpoint\w*|\bscore[sd]?\b|\b(?:strategy|AI) engine\b",
                       str(text or ""), flags=re.IGNORECASE)
    return sorted(set(found))


MIN_STEPS = {"Foundation": 12, "Launch": 15, "Growth": 20, "Legacy": 26}

STANDARD_FILE = Path(__file__).resolve().parent.parent / "data" / "playbook_standard.json"
# AI steps that repeat a standard step get dropped (the standard wording wins).
_DUPLICATE = re.compile(r"kick-?off|check-?in|review (?:the )?performance|performance review|weekly (?:report|update|meeting|call)|final review|results review|"
                        r"next[- ]step|next phase|phase planning|baseline|starting numbers|call tracking|"
                        r"lead tracking|install tracking|access checklist|asset collection|claim .*business profile|"
                        r"verify .*business profile", re.IGNORECASE)


def standard_steps(package: str, local: bool) -> dict[str, list[PlaybookStep]]:
    """FLS standard steps for this package, grouped by where they go: first, every, last."""
    out = {"first": [], "every": [], "last": []}
    if not STANDARD_FILE.exists():
        return out
    name = (package or "").split(" (")[0].split(" +")[0]
    for st in json.loads(STANDARD_FILE.read_text())["steps"]:
        if st.get("packages") and name not in st["packages"]:
            continue
        if st.get("applies_if") == "local_presence" and not local:
            continue
        fields = {k: st[k] for k in ("task", "how", "owner", "deliverable", "done_when")}
        out[st.get("phase", "first")].append(PlaybookStep(**fields, standard=True))
    return out


def apply_standard(pb: Playbook, package: str, local: bool) -> Playbook:
    """Put the FLS standard steps in place. Safe to run again: old standard steps are
    replaced, so edits to data/playbook_standard.json show up on the next run."""
    std = standard_steps(package, local)
    if not any(std.values()) or not pb.phases:
        return pb
    for ph in pb.phases:
        ph.steps = [s for s in ph.steps if not s.standard and not _DUPLICATE.search(s.task)]
    pb.phases = [ph for ph in pb.phases if ph.steps] or pb.phases[:1]
    pb.phases[0].steps = [s.model_copy() for s in std["first"]] + pb.phases[0].steps
    for ph in pb.phases:
        ph.steps += [s.model_copy() for s in std["every"]]
    pb.phases[-1].steps += [s.model_copy() for s in std["last"]]
    return pb


def build_playbook(intake, audit, brief, system, scope: str) -> Playbook:
    from .stages import FACT_RULE, _dump, audit_summary, _brief_summary
    std = standard_steps(audit.recommended_package, audit.local_presence)
    std_tasks = "\n".join(f"   - {s.task}" for g in ("first", "every", "last") for s in std[g])
    n_std = len(std["first"]) + len(std["last"]) + 3 * len(std["every"])
    min_steps = max(6, MIN_STEPS.get((brief.recommended_package or "Foundation").split(" ")[0], 12) - n_std)
    prompt = f"""Write two things for this client.

1) phases: the FLS PLAYBOOK. The step-by-step work FLS does, in order, for the recommended
   package first (then add-ons if the brief schedules them). This is an internal checklist an
   FLS team member follows without having to think up the process:
   - 3-8 phases named by week range (e.g. "Weeks 1-2: Get found on Google") that fill the whole
     package length; at least {min_steps} steps in total. Small, concrete steps
     (one person, one sitting) beat big vague ones.
   - FLS STANDARD STEPS are added automatically to every playbook. Do NOT write these or
     anything that repeats them; write only the work specific to this client:
{std_tasks}
   - Start with what moves the client's goals fastest (the focus areas below), and anything
     everything else depends on (tracking before ads, a place to send traffic before ads,
     Google Business Profile before local SEO).
   - Each step: a task, exactly how FLS does it for THIS business (tools, settings, wording),
     who owns it, the deliverable, a checkable done_when, and the audit checkpoint numbers it fixes.
   - Owner "client" only for things only the owner can do (logins, photos, approvals, answering calls).
   - Stay inside the package scope below; don't schedule work the brief puts in a later phase.
   - risks_to_watch: what could stall it, with the early warning sign.

2) overview: the CLIENT OVERVIEW, read by the business owner at the proposal meeting.
   - Plain, confident, respectful words a busy owner understands in one read.
   - NEVER mention an audit, scores, percentages, checkpoints, ratings, categories,
     an engine, AI, or how FLS reached its conclusions. Speak as an experienced team
     that looked closely at their business.
   - working: real strengths only (it's fine to name few). holding_back: what exists but costs
     them customers. missing: the pieces their goals need that they don't have.
   - first_30_days must match the first phases of the playbook.
   - what_to_expect: realistic, no guaranteed numbers.

{FACT_RULE}

{_dump("Client intake", intake)}

{audit_summary(audit)}

{scope}

{_brief_summary(brief)}

### Priorities in the brief
""" + "\n".join(f"{p.rank}. [{p.delivered_in}] {p.action}" for p in brief.priorities) + f"""

### Revenue system stages
""" + "\n".join(f"- {st.stage} [{st.phase}, {st.owner}]: {'; '.join(st.actions)}" for st in system.engine)
    pb = ask_json(prompt, Playbook)
    total = sum(len(ph.steps) for ph in pb.phases)
    if total < min_steps:   # too thin to work from: ask once more, saying why
        print(f"    playbook had only {total} steps; asking for the full version")
        try:
            again = ask_json(prompt + f"\n\nYour last playbook had only {total} steps. That is too thin for a team "
                             f"to follow. Write the full version: at least {min_steps} concrete, client-specific steps "
                             "across the whole package length (3 or more phases).", Playbook)
            if sum(len(ph.steps) for ph in again.phases) > total:
                pb = again
        except Exception as err:   # keep the first version rather than stopping the run
            print(f"    second try failed ({type(err).__name__}); keeping the first version")
        total = sum(len(ph.steps) for ph in pb.phases)
        if total < min_steps:
            print(f"    WARNING: only {total} client-specific steps. Delete output/<client>/6_playbook.json "
                  "and run again, or switch LLM_MODEL to a stronger model.")
    return finalize(pb, audit)


def finalize(pb: Playbook, audit=None) -> Playbook:
    """Code rules: FLS standard steps in place, and the client overview must not give away the process."""
    if audit is not None:
        pb = apply_standard(pb, audit.recommended_package, audit.local_presence)
    ov = pb.overview
    cleaned = []

    def clean(x):
        y = scrub(x)
        if changed_beyond_citations(x, y):
            cleaned.append(y)
        return y
    ov.headline = clean(ov.headline)
    ov.what_to_expect = clean(ov.what_to_expect)
    for name in ("working", "holding_back", "missing", "first_30_days", "we_need_from_you"):
        setattr(ov, name, [y for y in (clean(x) for x in getattr(ov, name)) if y])
    if cleaned:
        print(f"    {len(cleaned)} line(s) in the client overview had audit wording removed; reread them:")
        for y in cleaned:
            print(f"      - {y}")
    left = set()
    for text in [ov.headline, ov.what_to_expect, *ov.working, *ov.holding_back, *ov.missing,
                 *ov.first_30_days, *ov.we_need_from_you]:
        left.update(leaks(text))
    if left:
        print(f"    WARNING: client overview still mentions {', '.join(sorted(left))}: check it before sharing")
    return pb


def focus_text(result, client_dir) -> str:
    """The weighted focus areas from audit.py auto, as a prompt block (empty if not run)."""
    from . import autoscore
    if not autoscore.load_priorities(client_dir):
        return ""
    lines = ["### Focus areas (weak AND important for this client's goals, most urgent first)"]
    for c, p, _ in autoscore.focus_order(result, client_dir)[:6]:
        lines.append(f"- {c.number}. {c.name}: {c.percent}%, {p['weight'] if p else 'normal'} priority"
                     + (f" ({p['why']})" if p else ""))
    return "\n".join(lines)


def scope_text(result) -> str:
    from . import audit as audit_engine
    scope = audit_engine.package_scope(result.recommended_package, result.local_presence)
    names = [f"{c.number}. {c.name}" for c in result.categories if c.number in scope["categories"]]
    extra = sorted(scope["checkpoints"])
    return (f"### Package scope: {result.recommended_package}\nCovers: " + "; ".join(names)
            + (f"\nPlus checkpoints: {', '.join('#' + str(n) for n in extra)}" if extra else ""))
