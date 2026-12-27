"""Pipeline stages. Each stage takes the validated outputs of every earlier
stage and returns one validated model.

Order: audit (scored by you) -> industry -> business -> customer -> strategy brief.
The strategy brief is the "prompt-forming" layer: every later stage
(positioning, brand, pillars, calendar) reads it, so the whole package is
driven by this client's audit, goals and industry, not generic advice.
"""
import json
import re
from pathlib import Path

from .llm import ask_json
from . import audit as audit_engine

PACKAGES = json.loads((Path(__file__).resolve().parent.parent / "data" / "packages.json").read_text())
CHANNELS = json.loads((Path(__file__).resolve().parent.parent / "data" / "core_channels.json").read_text())["channels"]
CORE = list(CHANNELS)


def checkpoint_scores(audit) -> dict[int, str]:
    """Score per checkpoint ('0', '1', '2', 'na') rebuilt from the audit result."""
    from . import audit as audit_engine
    scores = {cp["number"]: "2" for c in audit_engine.CHECKLIST["categories"] for cp in c["checkpoints"]}
    for c in audit.categories:
        for label, val in [(x, "0") for x in c.missing] + [(x, "1") for x in c.weak] + [(x, "na") for x in c.not_applicable]:
            scores[int(label.split()[0][1:])] = val
    return scores


def channel_context(audit, intake) -> str:
    """The four core channels, what each means for this business model, and the
    client's audit scores for each one."""
    from . import audit as audit_engine
    names = {cp["number"]: cp["checkpoint"] for c in audit_engine.CHECKLIST["categories"] for cp in c["checkpoints"]}
    scores = checkpoint_scores(audit)
    scope = audit_engine.package_scope(audit.recommended_package, audit.local_presence)
    lines = ["### Core growth channels (every brief must cover all four)"]
    for ch, info in CHANNELS.items():
        meaning = info["by_model"].get(intake.business_model, info["means"])
        lines.append(f"- {ch}: {meaning}")
        maybe_na = set(audit_engine.MODELS["models"].get(intake.business_model, {}).get("maybe_na", []))
        for n in info["checkpoints"]:
            if scores[n] == "na" or (n in maybe_na and scores[n] == "0"):
                continue
            in_pkg = n in scope["checkpoints"] or audit_engine.category_of(n)["number"] in scope["categories"]
            lines.append(f"    #{n} {names[n]}: score {scores[n]}{' (in recommended package)' if in_pkg else ''}")
    return "\n".join(lines)


def package_context(audit) -> str:
    """Prices and scope, so the AI can judge budget fit and sort priorities."""
    scope = audit_engine.package_scope(audit.recommended_package, audit.local_presence)
    covered = [f"{c.number}. {c.name}" for c in audit.categories if c.number in scope["categories"]]
    extra = [f"#{n}" for n in sorted(scope["checkpoints"])]
    ladder = "\n".join(f"- {t['package']}: {t['price']} ({t['length']}; billing: {t['billing']})"
                        for t in PACKAGES["ladder"])
    return (f"### FLS packages and prices\n{ladder}\n{PACKAGES.get('pricing_rule', '')}\n"
            "Ad spend is paid by the client directly to the platform, on top of FLS fees.\n\n"
            f"### What the recommended package ({audit.recommended_package}) covers\n"
            "Whole audit categories: " + "; ".join(covered) + "\n"
            "Plus these checkpoints: " + (", ".join(extra) or "none") + "\n"
            "Eligible add-on projects (pick 0-3 for this client): " + ("; ".join(audit.addon_candidates) or "none") + "\n"
            "Referrals (outside FLS scope): " + ("; ".join(audit.referrals) or "none"))


from .schemas import (Intake, AuditResult, IndustryProfile, BusinessProfile,
                      CustomerProfile, StrategyBrief, RevenueSystem, ENGINE_STAGES)

from .schemas import AssumptionFlag, Benchmark
from .assumptions import INTAKE_FIELDS, RESEARCH
from . import benchmarks as verified

FACT_RULE = f"""Rules for facts:
- Treat the client intake and audit as the only confirmed facts. Everything the
  intake says (including notes and answers marked "owner confirmed") is confirmed:
  use it as fact and never flag it again, even if it is brief or not what you expected.
- You may add industry knowledge and reasonable inferences. Use your best guess in
  the plan and list only the guesses that would CHANGE the plan in
  assumptions_to_verify: at most 3 per stage, most important first. If a wrong guess
  would change nothing in the plan, don't flag it.
- Each assumption has four parts:
  field: the intake field where the answer belongs. Allowed: {", ".join(INTAKE_FIELDS)}.
    Use "notes" if no field fits. Use "{RESEARCH}" only for what FLS checks itself
    (industry benchmarks, vendor prices), never for things the owner knows.
  question: ONE yes/no question the owner can answer in a word, in plain language.
    Example: "Does your insurance cover work at customer homes?"
  suggested_answer: the answer your plan already assumes, as a short fact
    ("Yes, up to 20 miles"). The owner just says yes if it's right.
  if_different: what in the plan changes if the answer is no ("drop the
    'we come to you' ads and lead with office service").
- Skip legal or operational details FLS does not handle unless they limit a
  marketing claim or channel.
- Never invent statistics, awards, certifications, reviews or prices.
- The business owner will read most of what you write. Refer to audit findings only by
  citing checkpoint numbers in parentheses, like (#25, #27). Never write percentages,
  scores, point totals, or the words "audit" or "checkpoint" in sentences; describe what
  is missing or weak in plain words instead ("no booking link on the site", not "website scored 38%")."""


def already_flagged(*models) -> str:
    """Tell a stage what earlier stages already flagged, so it doesn't repeat them."""
    items = [a for m in models for a in m.assumptions_to_verify]
    if not items:
        return ""
    return ("\nAlready flagged by earlier stages (do NOT repeat these or reword them in\n"
            "assumptions_to_verify; only add assumptions that are new):\n" + "\n".join(f"- {a}" for a in items))


def _dump(label: str, model) -> str:
    return f"### {label}\n{model.model_dump_json(indent=2)}"


def audit_summary(audit: AuditResult) -> str:
    """A compact audit view for prompts: scores plus the gaps that matter.
    Sends weak/missing checkpoints only for marketing categories, to keep
    prompts short and focused on what FLS can actually fix."""
    lines = [f"Total {audit.total}/{audit.max_total} ({audit.percent}%): {audit.band_meaning}."
             + (f" {audit.not_applicable} checkpoints marked n/a for this business and excluded." if audit.not_applicable else ""),
             f"Recommended package: {audit.recommended_package}.",
             "Lowest: " + "; ".join(audit.lowest_three),
             "Strongest: " + "; ".join(audit.strongest_three), "", "Categories:"]
    for c in audit.categories:
        if not c.max_points:
            lines.append(f"- {c.number}. {c.name}: n/a for this business")
            continue
        lines.append(f"- {c.number}. {c.name}: {c.percent}% ({c.scope})")
        if c.scope == "fix":
            if c.missing:
                lines.append("    missing: " + "; ".join(c.missing))
            if c.weak:
                lines.append("    weak: " + "; ".join(c.weak))
        for n in c.notes:
            lines.append("    note: " + n)
    focus = f"\n\n{FOCUS_TEXT}" if FOCUS_TEXT else ""
    previous = f"\n\n{PREVIOUS_TEXT}" if PREVIOUS_TEXT else ""
    site = f"\n\n{WEBSITE_TEXT}" if WEBSITE_TEXT else ""
    return "### FLS Growth Audit results\n" + "\n".join(lines) + focus + site + previous


# Set by run.py from audit.py auto: the weak areas that matter most for THIS client's goals.
FOCUS_TEXT = ""
# Set by run.py: the client's last saved plan, so a rebuild changes only what new facts require.
PREVIOUS_TEXT = ""
# Set by run.py: facts read from the client's live website (engine/website.py).
WEBSITE_TEXT = ""


def build_industry_profile(intake: Intake, audit: AuditResult) -> IndustryProfile:
    prompt = f"""Profile the industry this client competes in, for the market it actually
sells into. Use business_model, sells_to and geography from the intake: a local
service business competes on local search and trust nearby; an online store competes
nationally on search, marketplaces and social; a B2B firm wins through referrals,
LinkedIn and sales relationships. Do not assume a local business unless the intake says so.
Focus on what changes how it should be marketed: seasonality, how fast and
emotional the purchase is, what builds trust, which channels win customers,
advertising or licensing rules, and where typical competitors are weak.
Benchmarks are estimates: give ranges (FLS flags them for research in code).
Use the client's own seasonal and regulatory notes where given.
{verified.prompt_block(intake.industry)}
{FACT_RULE}

{_dump("Client intake", intake)}

{audit_summary(audit)}
"""
    profile = ask_json(prompt, IndustryProfile)
    return finalize_industry(profile, intake)


def finalize_industry(profile: IndustryProfile, intake: Intake) -> IndustryProfile:
    """Use FLS-verified benchmarks when data/benchmarks.json has them; otherwise
    flag each AI estimate for FLS research. Re-applied every run (free)."""
    entry = verified.for_industry(intake.industry)
    profile.assumptions_to_verify = [a for a in profile.assumptions_to_verify
                                     if not (a.field == RESEARCH or "benchmark" in a.question.lower())]
    if entry:
        profile.benchmarks = [Benchmark(kpi=b["kpi"], typical_range=b["typical_range"],
                                        why_it_matters=b.get("why_it_matters", ""))
                              for b in entry["benchmarks"]]
        return profile
    for b in profile.benchmarks:
        profile.assumptions_to_verify.append(AssumptionFlag(
            field=RESEARCH, question=f"Benchmark estimate: {b.kpi} = {b.typical_range}. Verify before showing the client.",
            if_different="Change the scorecard targets that use it"))
    return profile


def build_business_profile(intake: Intake, audit: AuditResult,
                           industry: IndustryProfile) -> BusinessProfile:
    prompt = f"""Turn this client intake into a clean business profile.
current_state must describe where the business is now using the audit:
its score, its strongest areas and its weakest areas, in plain words.
Constraints should include the budget, timeline and staffing limits the client gave.

{FACT_RULE}
{already_flagged(industry)}

{_dump("Client intake", intake)}

{audit_summary(audit)}

{_dump("Industry profile", industry)}
"""
    return ask_json(prompt, BusinessProfile)


def build_customer_profile(intake: Intake, business: BusinessProfile,
                           industry: IndustryProfile) -> CustomerProfile:
    prompt = f"""Define who this business sells to.
The primary segment must be the customer most likely to buy the business's
main offer in the market it sells into (see business_model, sells_to and
geography). If it sells to businesses, describe the buying company AND the person
who decides. Problems, triggers and objections must be specific to this industry
and market, not generic. Use the industry
profile's trust factors and buying cycle. If the client's goals name a
customer type (for example office accounts), include it as a segment.

{FACT_RULE}
{already_flagged(industry, business)}

{_dump("Client intake", intake)}

{_dump("Business profile", business)}

{_dump("Industry profile", industry)}
"""
    return ask_json(prompt, CustomerProfile)


def build_strategy_brief(intake: Intake, audit: AuditResult, industry: IndustryProfile,
                         business: BusinessProfile, customer: CustomerProfile) -> StrategyBrief:
    prompt = f"""Write the FLS strategy brief for this client. Every later deliverable
(positioning, brand, content pillars, 30-day calendar) will be built from it.

- where_they_are_now: ground it in what the audit found, in plain words (cite #NN in parentheses).
- where_they_want_to_be: use the client's own goals and results_they_want_to_see.
- success_metrics: one per goal. Use the client's baseline numbers where given
  (source "client stated"); otherwise propose a measurable target (source "FLS proposed")
  and mark current as "unknown" if no baseline exists.
- priorities: 3-8 ranked actions. Each must cite the audit checkpoint numbers
  (as #NN) or the client goal it serves. Rank work inside the recommended package
  first, then your add-on picks. Work outside both is "later phase"; things only the
  owner can do are "client action"; refer-out areas are "referral". Do not rank
  later-phase work above package work unless a client goal makes it urgent, and
  say why. Mark quick wins (results within 30 days).
- addon_picks: choose 0-3 projects ONLY from the eligible list below, and only
  where the project directly serves this client's stated goals, numbers or
  frustration. client_reason must name that goal or frustration. A low score alone
  is not a reason. If none clearly fit, leave the list empty.
  timing: if the package's monthly cost already uses most of the client's budget,
  add-ons are "after package" with a realistic start month. Only use "with package"
  when the budget clearly covers both.
- core_channels: exactly one entry each for CRM, Lead generation, SEO and Paid ads.
  Use the audit scores listed under "Core growth channels". Say plainly where each
  stands and what to do for THIS business model. status "in package" only if its
  main checkpoints are in the recommended package. Use "not yet" only with a
  not_yet_reason (for example: tracking must work before ads, or no ad budget yet),
  and say what must be true first. Every channel must appear in a phase or say "not yet".
- budget_split: separate FLS fees from ad spend for the first phase. The client's
  budget is their TOTAL marketing budget. If ad spend is $0, say so in the note and
  say when ads start. Also fill ad_spend_monthly on every phase.
- phased_plan: 1-4 phases in order (e.g. Foundation, then add-ons, then the next
  package tier). Phase 1 is the recommended package. Every success metric must
  appear in goals_served of at least one phase, so no client goal is left without
  a slot, even if it comes later. Estimate each phase's monthly cost from the price
  list and keep phases within the client's budget unless you say plainly why not.
  The phases must agree with budget_and_timeline_fit and the add-on timing.
- brand_guardrails: always/never rules from the client's brand notes, claims to
  avoid, and the industry's marketing rules.
- budget_and_timeline_fit: using the prices below, convert the recommended package
  to a monthly cost and compare it with the client's budget. The client's budget is
  their TOTAL marketing budget: FLS fees, add-ons and any ad spend all come out of it.
  Show the numbers and say plainly if it is tight or does not fit, and what to offer instead.
- Benchmarks from the industry profile are estimates unless FLS verified them: don't
  promise them to the client as targets.
- questions_for_client: the gaps to close on the next call.
Do not fill recommended_package, proposal_options or referrals; FLS fills those.

{FACT_RULE}
{already_flagged(industry, business, customer)}

{_dump("Client intake", intake)}

{audit_summary(audit)}

{package_context(audit)}

{channel_context(audit, intake)}

{_dump("Industry profile", industry)}

{_dump("Business profile", business)}

{_dump("Customer profile", customer)}
"""
    brief = ask_json(prompt, StrategyBrief)
    if brief.budget_split is None:
        brief.budget_split = build_budget_split(intake, audit, brief)
    return finalize_brief(brief, audit)


def build_budget_split(intake: Intake, audit: AuditResult, brief: StrategyBrief):
    """One small request for just the budget split, when the brief left it out."""
    from .schemas import BudgetSplit
    print("    brief has no budget split; asking for it separately ...")
    ladder = "\n".join(f"- {t['package']}: {t['price']} ({t['billing']})" for t in PACKAGES["ladder"])
    phases = "\n".join(f"- {ph.name} ({ph.timeframe}): FLS {ph.estimated_monthly_cost}, ads {ph.ad_spend_monthly}; "
                       f"work: {'; '.join(ph.work)}" for ph in brief.phased_plan)
    addons = "\n".join(f"- {a.project}: {a.timing}, starts {a.start}" for a in brief.addon_picks) or "- none"
    prompt = f"""Split this client's FIRST-PHASE monthly cost into FLS fees and ad spend.

- fls_fees_monthly: the recommended package per month, PLUS any add-on whose timing is
  "with package" (spread its price over the phase). Use the price list below.
- ad_spend_monthly: money paid directly to Google/Meta in the first phase, or "$0".
- total_monthly = FLS fees + ad spend.
- Write each money field as ONE amount ("$2,000") or ONE range ("$1,750-$2,250"), no other numbers.
- client_budget: copy it exactly from the intake.
- fits: true only if the LOW end of the total is at or under the HIGH end of the budget.
- note: one or two plain sentences. If ads are $0, say so and say when ads start.

Client budget (total marketing budget): {intake.monthly_marketing_budget}
Recommended package: {brief.recommended_package}

### FLS price list
{ladder}
{PACKAGES.get('pricing_rule', '')}

### Phased plan
{phases}

### Add-ons
{addons}
"""
    return ask_json(prompt, BudgetSplit)


def _dollars(text: str) -> list[float]:
    """All dollar amounts in a string: '$1,500-$2,500' -> [1500.0, 2500.0]; '$2k' -> [2000.0]."""
    out = []
    for num, k in re.findall(r"\$\s?([\d,]+(?:\.\d+)?)\s*(k|K)?", text or ""):
        val = float(num.replace(",", ""))
        out.append(val * 1000 if k else val)
    return out


def check_budget(split) -> None:
    """Do the arithmetic in code, so 'fits' can't be wrong."""
    total, budget = _dollars(split.total_monthly), _dollars(split.client_budget)
    fls, ads = _dollars(split.fls_fees_monthly), _dollars(split.ad_spend_monthly) or [0.0]
    simple = all(len(x) <= 2 for x in (fls, ads, total))   # one amount or one range each
    if simple and fls and total and abs((min(fls) + min(ads)) - min(total)) > 1:
        fixed_low, fixed_high = min(fls) + min(ads), max(fls) + max(ads)
        split.total_monthly = (f"${fixed_low:,.0f}" if fixed_low == fixed_high
                               else f"${fixed_low:,.0f}-${fixed_high:,.0f}")
        print(f"    corrected budget total to {split.total_monthly} (FLS + ads)")
        total = _dollars(split.total_monthly)
    if total and budget:
        fits = min(total) <= max(budget)
        if fits != split.fits:
            print(f"    corrected budget fit: {'fits' if fits else 'does NOT fit'} "
                  f"({split.total_monthly} vs {split.client_budget})")
            split.fits = fits
            if not fits:
                over = min(total) - max(budget)
                split.note = (f"Over budget by at least ${over:,.0f}/month. Offer a smaller first phase, "
                              "move add-ons after the package, or confirm the client can raise the budget.")
            else:
                split.note = f"Fits: {split.total_monthly} against a budget of {split.client_budget}."


def _serves_addon(pr, nums, picks) -> bool:
    """A priority is delivered by an add-on when it cites one of that add-on's
    checkpoints, or clearly describes the same work (2+ shared key words, e.g.
    'B2B office outreach' and a Sales Enablement pick for 'office accounts, B2B pricing')."""
    from .assumptions import _keys
    generic = frozenset({"goal", "project", "plan", "create", "execute", "build", "implement",
                         "directly", "targets", "target", "help", "helps", "client", "customer"})
    p_keys = _keys(f"{pr.action} {pr.why}", generic)
    for pick in picks:
        gap = {int(n) for n in re.findall(r"#?\s?(\d{1,3})", pick.audit_gap) if 1 <= int(n) <= 300}
        if gap & set(nums):
            return True
        a_keys = _keys(f"{pick.project} {pick.client_reason} {pick.expected_result}", generic)
        if len(p_keys & a_keys) >= 2:
            return True
    return False


def finalize_brief(brief: StrategyBrief, audit: AuditResult) -> StrategyBrief:
    """Apply FLS rules the AI must not decide: package, add-on eligibility,
    referrals, and where each priority is delivered."""
    brief.recommended_package = audit.recommended_package + (
        f" + {audit.recommended_also}" if audit.recommended_also else "")
    brief.referrals = audit.referrals

    # Add-ons: keep only picks that match an eligible project for this audit.
    eligible = {c.split(":")[0].strip().lower(): c for c in audit.addon_candidates}
    kept = []
    for pick in brief.addon_picks:
        key = pick.project.split(":")[0].strip().lower()
        if not key.endswith("project"):
            key += " project"
        if key in eligible and all(k.project.lower() != key for k in kept):
            pick.project = eligible[key].split(":")[0].strip()
            kept.append(pick)
        else:
            print(f"    dropped add-on not on the eligible list: {pick.project}")
    brief.addon_picks = kept

    # Where each priority is delivered, from the checkpoints it cites.
    scope = audit_engine.package_scope(audit.recommended_package, audit.local_presence)
    addon_cats = {int(re.search(r":\s*(\d+)\.", c).group(1)) for c in audit.addon_candidates
                  if c.split(":")[0].strip() in {p.project for p in kept}}
    for pr in brief.priorities:
        nums = [int(n) for n in re.findall(r"#\s?(\d{1,3})", pr.why) if 1 <= int(n) <= 300]
        if not nums:
            continue
        cats = [audit_engine.category_of(n) for n in nums]
        if any(n in scope["checkpoints"] or c["number"] in scope["categories"] for n, c in zip(nums, cats)):
            label = "recommended package"
        elif any(c["number"] in addon_cats for c in cats):
            label = "add-on project"
        elif all(c["scope"] == "refer_out" for c in cats):
            label = "referral"
        elif pr.delivered_in == "client action":
            label = "client action"
        elif _serves_addon(pr, nums, kept):
            label = "add-on project"
        else:
            label = "later phase"
        if label != pr.delivered_in:
            print(f"    corrected priority {pr.rank}: {pr.delivered_in} -> {label}")
            pr.delivered_in = label
    order = ["recommended package", "add-on project", "client action", "referral", "later phase"]
    brief.priorities.sort(key=lambda p: (order.index(p.delivered_in), p.rank))
    for i, pr in enumerate(brief.priorities, 1):
        pr.rank = i

    # Three options, binder step 4: entry project (client-specific when possible),
    # the recommended package, and the tier above.
    entry = kept[0].project if kept else (audit.addon_candidates[0].split(":")[0] if audit.addon_candidates else "One-Time project")
    brief.proposal_options = [f"Entry: {entry} (One-Time)"] + audit.proposal_options[1:]
    later = [f"{k.project} ({k.start})" for k in kept if k.timing == "after package"]
    if later:
        brief.proposal_options.append("Phased next steps: " + "; ".join(later))

    # All four core channels must be addressed, once each.
    seen = {}
    for c in brief.core_channels:
        seen.setdefault(c.channel, c)
    brief.core_channels = [seen[ch] for ch in CORE if ch in seen]
    for ch in CORE:
        if ch not in seen:
            q = f"FLS to decide: plan for {ch} (missing from this brief)"
            print(f"    WARNING: core channel missing from the brief: {ch}")
            if q not in brief.questions_for_client:
                brief.questions_for_client.append(q)
    for c in brief.core_channels:
        if c.status == "not yet" and not c.not_yet_reason:
            c.not_yet_reason = "Reason not given; FLS to fill in before sharing."
    if brief.budget_split is not None:
        check_budget(brief.budget_split)

    # Every client goal needs a slot in the plan.
    def norm(t):
        return " ".join(re.findall(r"[a-z0-9]+", t.lower()))
    covered = [norm(g) for ph in brief.phased_plan for g in ph.goals_served]
    missing = [m.metric for m in brief.success_metrics
               if not any(norm(m.metric) in g or g in norm(m.metric) for g in covered if g)]
    for m in missing:
        q = f"FLS to decide: when does the plan address '{m}'?"
        print(f"    WARNING: goal not placed in any phase: {m}")
        if q not in brief.questions_for_client:
            brief.questions_for_client.append(q)
    return brief


ENGINE = json.loads((Path(__file__).resolve().parent.parent / "data" / "revenue_engine.json").read_text())


def engine_context(audit, intake) -> str:
    """The 7-stage engine with this client's audit scores per stage."""
    from . import audit as audit_engine
    names = {cp["number"]: cp["checkpoint"] for c in audit_engine.CHECKLIST["categories"] for cp in c["checkpoints"]}
    scores = checkpoint_scores(audit)
    maybe_na = set(audit_engine.MODELS["models"].get(intake.business_model, {}).get("maybe_na", []))
    lines = ["### Principles (FLS revenue operations standard)"] + [f"- {x}" for x in ENGINE["principles"]]
    lines += ["", "### The 7-stage revenue engine, with this client's audit scores"]
    for st in ENGINE["stages"]:
        lines.append(f"- {st['name']} ({st['covers']})")
        for n in st["checkpoints"]:
            if scores[n] == "na" or (n in maybe_na and scores[n] == "0"):
                continue
            lines.append(f"    #{n} {names[n]}: score {scores[n]}")
    lines += ["", "### KPI areas (use these area names)"] + [f"- {k}: {v}" for k, v in ENGINE["metric_areas"].items()]
    example = ENGINE["example_stacks"].get(intake.business_model)
    if example:
        lines += ["", f"### Example stack for this business type (a starting point, not a requirement)\n{example}"]
    return "\n".join(lines)


def _brief_summary(brief: StrategyBrief) -> str:
    lines = [f"Recommended package: {brief.recommended_package}"]
    lines += [f"Phase: {ph.name} ({ph.timeframe}); FLS {ph.estimated_monthly_cost}, ads {ph.ad_spend_monthly}; work: {'; '.join(ph.work)}"
              for ph in brief.phased_plan]
    lines += [f"Core channel {c.channel}: {c.status}, {c.phase}. {c.recommendation}" for c in brief.core_channels]
    if brief.budget_split:
        lines.append(f"Budget: {brief.budget_split.total_monthly} per month vs client budget {brief.budget_split.client_budget}")
    lines += [f"Goal: {m.metric}: {m.current} -> {m.target} ({m.timeframe})" for m in brief.success_metrics]
    return "### Strategy brief (already approved; build the system that delivers it)\n" + "\n".join(lines)


def build_revenue_system(intake: Intake, audit: AuditResult, business: BusinessProfile,
                         customer: CustomerProfile, brief: StrategyBrief) -> RevenueSystem:
    prompt = f"""Design this client's revenue system: the connected engine that turns attention
into paying, repeat customers, plus how every stage gets measured.

- engine: exactly one entry for each of the 7 stages, in order. For each, say where it
  stands (cite audit #NN), what gets built, and how it hands leads or customers to the
  next stage. Use the brief's phases; use "not yet" for phase when it isn't scheduled.
- weakest_link: the one stage where leads or customers leak most today.
- qualified_lead: define a qualified lead for THIS business, so the plan optimizes for
  paying customers, not cheap leads.
- tracking_plan: how each active channel and stage gets measured, so FLS can tell
  whether an ad or search produced a call, the call a qualified lead, and the lead a sale.
- kpi_scorecard: 5-12 metrics across the areas listed, including at least one each for
  Acquisition, Conversion and Retention or Reputation. Use the client's baseline numbers
  where given; otherwise "start tracking".
- plan_rates: every close rate, monthly lead count, average sale or cost per lead that the
  goals or budget depend on, even if you only assumed it. Use the client's last_90_days
  numbers when given. Code compares each rate with them, so list the rate you really used.
- tech_stack: one system of record (system_of_record true) and the tools connected to it.
  Each function appears once; no two tools doing the same job. Prefer tools the client
  already uses. Fit the client's budget; software costs are estimates.

{FACT_RULE}

{_dump("Client intake", intake)}

{engine_context(audit, intake)}
{verified.prompt_block(intake.industry)}
{_brief_summary(brief)}

{_dump("Customer profile", customer)}
{already_flagged(business, customer, brief)}
"""
    system = ask_json(prompt, RevenueSystem)
    return finalize_revenue_system(system, brief)


def finalize_revenue_system(system: RevenueSystem, brief: StrategyBrief) -> RevenueSystem:
    """FLS rules for the revenue system, applied in code."""
    # One entry per engine stage, in engine order.
    seen = {}
    for st in system.engine:
        seen.setdefault(st.stage, st)
    system.engine = [seen[n] for n in ENGINE_STAGES if n in seen]
    for n in ENGINE_STAGES:
        if n not in seen:
            print(f"    WARNING: engine stage missing: {n}")

    # Exactly one system of record.
    sor = [t for t in system.tech_stack if t.system_of_record]
    if not sor and system.tech_stack:
        crm = next((t for t in system.tech_stack if "crm" in t.function.lower()), system.tech_stack[0])
        crm.system_of_record = True
        print(f"    no system of record chosen; using {crm.tool}")
    elif len(sor) > 1:
        for t in sor[1:]:
            t.system_of_record = False
        print(f"    more than one system of record; kept {sor[0].tool}")

    # Two tools doing the same job.
    funcs = {}
    for t in system.tech_stack:
        key = t.function.strip().lower()
        if key in funcs:
            print(f"    WARNING: two tools for '{t.function}': {funcs[key]} and {t.tool}")
        funcs.setdefault(key, t.tool)

    # KPI coverage.
    areas = {k.area for k in system.kpi_scorecard}
    for need in [{"Acquisition"}, {"Conversion"}, {"Retention", "Reputation"}]:
        if not areas & need:
            print(f"    WARNING: no KPI for {' or '.join(sorted(need))}")

    # Software prices: use FLS-verified ones, flag the rest for research once.
    system.assumptions_to_verify = [a for a in system.assumptions_to_verify
                                    if not (a.field == RESEARCH and "price" in a.question.lower())
                                    and "software cost" not in a.question.lower()]
    unverified = []
    for t in system.tech_stack:
        price = verified.tool_price(t.tool)
        if price:
            t.monthly_cost = f"{price['monthly']} (verified {price['verified_on']})"
        else:
            unverified.append(f"{t.tool} ({t.monthly_cost})")
    if unverified:
        system.assumptions_to_verify.append(AssumptionFlag(
            field=RESEARCH, question="Confirm current price for: " + "; ".join(unverified) + ".",
            if_different=f"Update the software total (now about {system.stack_monthly_total}/month)"))
    return system


# --- Next to write (same pattern; each reads the strategy brief) ---
# def build_positioning(intake, brief, business, customer, industry) -> Positioning
# def build_brand(intake, brief, business, customer, positioning) -> Brand
# def build_pillars(brief, business, customer, positioning, brand) -> ContentPillars
# def build_calendar(brief, business, customer, positioning, brand, pillars) -> Calendar30Day
# def check_consistency(brief, brand, positioning, pillars, calendar) -> list of problems


def align_engine(system: RevenueSystem, brief: StrategyBrief, audit: AuditResult) -> RevenueSystem:
    """Timing rules the AI sometimes breaks, fixed in code:
    - if ads run in phase 1, measurement (call tracking) must be phase 1 too;
    - work the package already includes (Foundation's review system and missed-call
      text-back for local businesses) can't be 'not yet' or a later phase."""
    if not brief.phased_plan:
        return system
    first = brief.phased_plan[0]
    first_name = first.name
    ads_now = any(v > 0 for v in _dollars(first.ad_spend_monthly))
    by_stage = {st.stage: st for st in system.engine}

    def move(stage: str, why: str):
        st = by_stage.get(stage)
        if st and first_name not in st.phase and not re.search(r"\b(?:phase\s*)?1\b", st.phase, re.I):
            print(f"    moved '{stage}' from '{st.phase}' to '{first_name}': {why}")
            st.phase = first_name

    if ads_now:
        move("Measurement (every stage)", "ads start in phase 1, so tracking must be live first")
    scope = audit_engine.package_scope(audit.recommended_package, audit.local_presence)
    if 27 in scope["checkpoints"]:
        move("Retention & reputation", "the review request system is part of the package")
    if 70 in scope["checkpoints"]:
        move("Automation & follow-up", "missed-call text-back is part of the package")
    return system
