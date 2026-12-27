"""Pydantic schemas for every stage of the pipeline.

Each stage's output is one of these models. The next stage receives the
validated JSON of all earlier stages, which is what keeps the whole
package internally consistent.

Rule for every AI stage: facts the client gave go in the normal fields;
anything the model inferred or estimated must ALSO be listed in
`assumptions_to_verify`, so nothing invented reaches a client binder as fact.
"""
import re
from typing import List, Literal, Optional
from pydantic import BaseModel, Field, model_validator


# ---------- What every AI stage flags for FLS to confirm ----------

class AssumptionFlag(BaseModel):
    """One thing the AI assumed. Written so the owner can answer it in a word."""
    field: str = Field(description="The intake.json field where the answer belongs, or 'FLS research' "
                                   "for things FLS checks itself (benchmarks, vendor prices)")
    question: str = Field(description="One yes/no question the owner can answer quickly")
    suggested_answer: str = Field(default="", description="The answer this plan currently assumes, "
                                                          "as a short fact (e.g. 'Yes, up to 20 miles')")
    if_different: str = Field(default="", description="What in the plan changes if the real answer is different")

    @model_validator(mode="before")
    @classmethod
    def _from_text(cls, v):
        # Older saved files hold plain strings, sometimes tagged "[field] question".
        if isinstance(v, str):
            m = re.match(r"^\s*\[([^\]]+)\]\s*", v)
            return {"field": m.group(1).strip() if m else "", "question": v[m.end():].strip() if m else v.strip()}
        return v

    def __str__(self) -> str:
        return f"[{self.field}] {self.question}"


# ---------- Stage 0a: discovery call (what the client tells you) ----------

class Metric(BaseModel):
    name: str = Field(description="e.g. 'Google reviews', 'monthly booked jobs', 'Instagram followers'")
    current: Optional[str] = Field(default=None, description="Where they are now, if known")
    target: Optional[str] = Field(default=None, description="What they want to see")
    timeframe: Optional[str] = None


class RecentNumbers(BaseModel):
    """What really happened in the last 90 days. Totals, not weekly or monthly averages."""
    leads: Optional[float] = Field(default=None, ge=0, description="New people who got in touch (calls, messages, forms)")
    new_customers: Optional[float] = Field(default=None, ge=0, description="How many of those leads became paying customers")
    jobs: Optional[float] = Field(default=None, ge=0, description="All paid jobs or orders, repeat customers included")
    revenue: Optional[float] = Field(default=None, ge=0, description="Dollars taken in from those jobs")
    ad_spend: Optional[float] = Field(default=None, ge=0, description="Dollars spent on ads")
    as_of: Optional[str] = Field(default=None, description="Date the numbers were given, YYYY-MM-DD")
    not_tracked: List[str] = Field(default=[], description="Numbers the owner said they don't know")


class Intake(BaseModel):
    """Answers from the 30-minute discovery call plus the intake form."""
    business_name: str
    industry: str
    business_model: Literal["local_service", "local_storefront", "restaurant_food", "online_ecommerce",
                            "b2b_services", "professional_services", "nonprofit", "other"] = Field(
        default="other", description="See data/business_models.json")
    sells_to: Literal["consumers", "businesses", "both"] = "consumers"
    geography: Literal["local", "regional", "national", "international"] = Field(
        default="local", description="How far the customers are spread")
    location: str = Field(description="Home base, and the area served (e.g. 'Metro Atlanta' or 'Ships nationwide from Atlanta')")
    services: List[str] = Field(description="Services or products sold")
    price_range: Optional[str] = None
    ideal_customer: str = Field(description="In the client's own words")
    competitors: List[str] = []
    what_makes_you_different: str
    goals_next_12_months: List[str]
    current_channels: List[str] = Field(default=[], description="e.g. Facebook, Google Business, website")

    # Discovery call (binder step 1): goals, revenue target, budget, timeline, decision-maker
    revenue_target: Optional[str] = None
    monthly_marketing_budget: Optional[str] = None
    timeline: Optional[str] = Field(default=None, description="When they need results")
    decision_maker: Optional[str] = None

    # Where they are now vs. what they want to see
    current_numbers: List[Metric] = Field(default=[], description="Baseline numbers they shared")
    last_90_days: Optional[RecentNumbers] = Field(default=None, description="Real totals the plan's rates are checked against")
    results_they_want_to_see: List[str] = Field(default=[], description="In their words: what success looks like")
    biggest_frustration: Optional[str] = None
    what_they_tried_before: List[str] = []

    # Brand as it exists today
    brand_assets: List[str] = Field(default=[], description="Logo, colors, fonts, photos, guidelines they already have")
    brand_personality: Optional[str] = Field(default=None, description="How the owner wants to come across")
    words_or_claims_to_avoid: List[str] = []

    # Industry factors the owner knows firsthand
    busy_seasons: Optional[str] = None
    slow_seasons: Optional[str] = None
    licenses_or_regulations: List[str] = []

    # How the business runs: the plan depends on these, so ask them up front
    service_radius: Optional[str] = Field(default=None, description="How far you travel or ship, and any minimum for far jobs")
    weekly_capacity: Optional[str] = Field(default=None, description="Most jobs or orders per week you can handle now, and with help")
    team: Optional[str] = Field(default=None, description="Who does the work, who answers calls and messages")
    average_sale: Optional[str] = Field(default=None, description="Average ticket or order value")
    insurance: Optional[str] = Field(default=None, description="What it covers (e.g. work at customer homes)")
    payment_terms: Optional[str] = Field(default=None, description="How customers pay; whether you can invoice businesses (net-15/30)")
    tools_in_use: List[str] = Field(default=[], description="Booking, CRM, payments, email tools, and where customer contacts live")
    website: Optional[str] = Field(default=None, description="URL, what it's built on (Wix, WordPress...), who has the login")

    notes: Optional[str] = None


# ---------- Stage 0b: the FLS Growth Audit (scored by you, no AI) ----------

class CategoryScore(BaseModel):
    number: int
    name: str
    part: Literal["A", "B"]
    scope: Literal["fix", "refer_out", "advise"]
    points: int
    max_points: int
    percent: int
    not_applicable: List[str] = Field(default=[], description="Checkpoints scored na (excluded from the max)")
    missing: List[str] = Field(description="Checkpoints scored 0")
    weak: List[str] = Field(description="Checkpoints scored 1")
    notes: List[str] = []
    one_time_projects: List[str] = []
    engagements: List[str] = []
    refer_to: Optional[str] = None


class AuditResult(BaseModel):
    total: int
    max_total: int = Field(description="2 points per checkpoint, minus 2 for every checkpoint scored na")
    percent: int
    not_applicable: int = 0
    local_presence: bool = True
    part_a: int
    part_b: int
    unscored: int
    band_meaning: str
    recommended_package: str
    recommended_also: Optional[str] = None
    proposal_options: List[str]
    addon_candidates: List[str] = Field(description="Eligible One-Time Projects; picked per client in the brief")
    referrals: List[str]
    lowest_three: List[str]
    strongest_three: List[str]
    categories: List[CategoryScore]


# ---------- Stage 1: industry ----------

class SeasonalFactor(BaseModel):
    period: str
    effect: str


class Benchmark(BaseModel):
    kpi: str
    typical_range: str = Field(description="An ESTIMATE; must also appear in assumptions_to_verify")
    why_it_matters: str


class IndustryProfile(BaseModel):
    industry: str
    market_context: str = Field(description="2-3 sentences on how this industry wins customers in this client's market (local, regional, national or online)")
    seasonality: List[SeasonalFactor]
    buying_cycle: str = Field(description="How long and how emotional/urgent the purchase is")
    trust_factors: List[str] = Field(description="What customers need to see before they buy in this industry")
    top_channels: List[str] = Field(description="Channels that typically drive customers in this industry and area")
    marketing_rules_and_risks: List[str] = Field(description="Advertising claims, licensing, review or compliance rules to respect")
    competitor_patterns: List[str] = Field(description="What competitors in this industry usually do, and where they are weak")
    content_opportunities: List[str]
    benchmarks: List[Benchmark]
    assumptions_to_verify: List[AssumptionFlag] = []


# ---------- Stage 2 ----------

class Offer(BaseModel):
    name: str
    description: str
    price_note: Optional[str] = None


class BusinessProfile(BaseModel):
    business_name: str
    one_line_summary: str
    industry: str
    service_area: str = Field(description="Where customers are: a metro area, a region, nationwide or online")
    offers: List[Offer]
    business_goals: List[str]
    known_competitors: List[str]
    constraints: List[str] = Field(default=[], description="Budget, time, staffing limits stated or implied")
    current_state: str = Field(description="Where the business is now, citing the audit score and its weakest areas")
    assumptions_to_verify: List[AssumptionFlag] = []


# ---------- Stage 3 ----------

class CustomerSegment(BaseModel):
    name: str
    who_they_are: str
    main_problems: List[str]
    buying_triggers: List[str] = Field(description="What makes them look for this service now")
    objections: List[str]
    where_they_look: List[str] = Field(description="Channels and places they search or hang out")


class CustomerProfile(BaseModel):
    primary_segment: CustomerSegment
    secondary_segments: List[CustomerSegment] = []
    assumptions_to_verify: List[AssumptionFlag] = []


# ---------- Stage 4: the strategy brief (the prompt every later stage reads) ----------

class SuccessMetric(BaseModel):
    metric: str
    current: str = Field(description="Baseline from discovery or audit; 'unknown' if not given")
    target: str
    timeframe: str
    source: Literal["client stated", "FLS proposed"]


class Priority(BaseModel):
    rank: int
    action: str
    why: str = Field(description="Cite the audit checkpoint numbers and/or the client goal it serves")
    marketing_layer: Literal["business", "customer", "positioning", "brand", "campaigns",
                             "content", "website", "distribution", "measurement"]
    quick_win: bool = Field(description="True if it can show results in the first 30 days")
    delivered_in: Literal["recommended package", "add-on project", "later phase", "client action", "referral"] = Field(
        description="Where this work happens, based on which audit categories the recommended package covers")


class AddonPick(BaseModel):
    project: str = Field(description="Copy the project name exactly from the eligible list, e.g. 'Lead Magnet project'")
    audit_gap: str = Field(description="The audit checkpoints it fixes, e.g. '#49, #50'")
    client_reason: str = Field(description="Why THIS client needs it now: tie it to their stated goal, number or frustration")
    expected_result: str
    timing: Literal["with package", "after package"] = Field(
        description="'after package' when the budget can't carry it alongside the package")
    start: str = Field(description="When it starts, e.g. 'Day 1', 'Month 3', 'after Foundation ends'")


class Phase(BaseModel):
    name: str = Field(description="e.g. 'Phase 1: Foundation'")
    timeframe: str = Field(description="e.g. 'Months 1-2'")
    work: List[str] = Field(description="Package work, add-ons and client actions done in this phase")
    goals_served: List[str] = Field(description="Copy success_metrics names exactly")
    estimated_monthly_cost: str = Field(description="FLS fees per month only, from the price list")
    ad_spend_monthly: str = Field(default="$0", description="Ad budget paid by the client to Google/Meta in this phase, or '$0'")


class ChannelPlan(BaseModel):
    channel: Literal["CRM", "Lead generation", "SEO", "Paid ads"]
    current_state: str = Field(description="Where it stands now, citing the audit checkpoint scores given")
    recommendation: str = Field(description="What to do, specific to this business model and goals")
    status: Literal["in package", "add-on", "later phase", "not yet"]
    phase: str = Field(description="Which phased_plan phase it lands in, or 'none'")
    monthly_budget: str = Field(description="FLS fee share and/or ad spend for this channel, e.g. 'in package fee' or '$400/mo ad spend'")
    not_yet_reason: Optional[str] = Field(default=None, description="Required when status is 'not yet': why, and what must be true first")


class BudgetSplit(BaseModel):
    fls_fees_monthly: str = Field(description="What the client pays FLS per month in the first phase")
    ad_spend_monthly: str = Field(description="Ad budget paid to platforms per month in the first phase, or '$0'")
    total_monthly: str
    client_budget: str = Field(description="Copy the client's stated budget")
    fits: bool
    note: str = Field(description="One or two sentences: does it fit, and if ads are $0, say so and when ads start")


class StrategyBrief(BaseModel):
    where_they_are_now: str = Field(description="3-4 plain-language sentences grounded in what the audit found; cite (#NN), no percentages")
    where_they_want_to_be: str = Field(description="3-4 sentences in the client's own terms")
    success_metrics: List[SuccessMetric]
    priorities: List[Priority] = Field(min_length=3, max_length=8)
    industry_factors_to_apply: List[str]
    brand_guardrails: List[str] = Field(description="Always/never rules for every piece of content")
    budget_and_timeline_fit: str = Field(description="Show the math: package price per month vs. the client's budget, "
                                         "remembering the budget must also cover any ad spend and add-ons. Say plainly if it is tight or does not fit.")
    questions_for_client: List[str] = Field(description="Gaps to close on the next call")
    addon_picks: List[AddonPick] = Field(default=[], max_length=3,
                                         description="0-3 eligible add-ons this client needs; leave empty if none clearly serve their goals")
    core_channels: List[ChannelPlan] = Field(default=[], description="Exactly one entry for each of: CRM, Lead generation, SEO, Paid ads")
    budget_split: Optional[BudgetSplit] = None
    phased_plan: List[Phase] = Field(min_length=1, max_length=4,
                                     description="The order work happens in; every success metric must appear in at least one phase")
    assumptions_to_verify: List[AssumptionFlag] = []

    # Filled in by code from the audit, never by the AI:
    recommended_package: Optional[str] = None
    proposal_options: List[str] = []
    referrals: List[str] = []


# ---------- Stage 5: the revenue system (connected engine, tracking, KPIs, stack) ----------

ENGINE_STAGES = ["Traffic & discovery", "Website & lead capture", "CRM & lead management",
                 "Automation & follow-up", "Conversion & sales", "Retention & reputation",
                 "Measurement (every stage)"]


class EngineStage(BaseModel):
    stage: Literal["Traffic & discovery", "Website & lead capture", "CRM & lead management",
                   "Automation & follow-up", "Conversion & sales", "Retention & reputation",
                   "Measurement (every stage)"]
    current_state: str = Field(description="Where it stands in plain words, citing audit checkpoints as (#NN); no percentages")
    actions: List[str] = Field(description="What gets built or fixed at this stage, specific to this business")
    hands_off_to: str = Field(description="How this stage passes leads/customers to the next one (the connection)")
    phase: str = Field(description="Phase from the strategy brief, or 'not yet'")
    owner: Literal["FLS", "client", "FLS + client", "partner"]


class TrackingItem(BaseModel):
    what: str = Field(description="The event, e.g. 'calls from Google Business Profile', 'booking form submitted'")
    how: str = Field(description="Tool and method, e.g. 'CallRail tracking number on GBP', 'GA4 event via Tag Manager'")
    stage: str = Field(description="Which engine stage it measures")
    answers: str = Field(description="The business question it answers, e.g. 'did this ad produce a paying customer?'")


class KPI(BaseModel):
    metric: str
    area: Literal["Traffic", "Acquisition", "Conversion", "Revenue", "Profitability",
                  "Retention", "Operations", "Reputation"]
    baseline: str = Field(description="Current value from the intake or audit, or 'start tracking'")
    target: str
    review: Literal["weekly", "monthly", "quarterly"]


class PlanRate(BaseModel):
    """A rate the plan depends on, compared in code with the client's last 90 days."""
    kind: Literal["close_rate", "leads_per_month", "average_sale", "cost_per_lead"] = Field(
        description="close_rate = share of all new leads that become paying customers")
    value: str = Field(description="The number the plan uses today, e.g. '30%', '25', '$180'")
    used_for: str = Field(description="What in the plan depends on it")


class Tool(BaseModel):
    function: str = Field(description="The job it does, e.g. 'CRM and automation', 'call tracking'")
    tool: str
    why: str
    monthly_cost: str = Field(description="Approximate software cost paid by the client; an ESTIMATE")
    phase: str
    system_of_record: bool = False


class RevenueSystem(BaseModel):
    summary: str = Field(description="2-3 sentences: how this client's engine will work end to end")
    engine: List[EngineStage] = Field(description="Exactly one entry for each of the 7 engine stages, in order")
    weakest_link: str = Field(description="The one stage where leads or customers leak most today, and why (cite audit #NN)")
    qualified_lead: str = Field(description="What counts as a qualified lead for THIS business (cheap leads are not the goal)")
    tracking_plan: List[TrackingItem] = Field(min_length=3)
    kpi_scorecard: List[KPI] = Field(min_length=5, max_length=12)
    tech_stack: List[Tool] = Field(min_length=3, max_length=12)
    stack_monthly_total: str = Field(description="Approximate total software cost per month; an ESTIMATE")
    plan_rates: List[PlanRate] = Field(default=[], description="Every rate the plan's goals or budget depend on, stated or implied")
    assumptions_to_verify: List[AssumptionFlag] = []


# ---------- Stages 6-9 (schemas ready; stage code comes next) ----------

class Positioning(BaseModel):
    competitive_alternatives: List[str] = Field(description="What customers would do if this business didn't exist")
    unique_attributes: List[str]
    value_for_customer: List[str]
    best_fit_customers: str
    market_category: str
    positioning_statement: str
    proof_points: List[str]
    customer_promise: str
    assumptions_to_verify: List[AssumptionFlag] = []


class Brand(BaseModel):
    voice_description: str
    we_are: List[str]
    we_are_not: List[str]
    words_to_use: List[str]
    words_to_avoid: List[str]
    tagline_options: List[str]
    color_direction: Optional[str] = None


class ContentPillar(BaseModel):
    name: str
    purpose: str
    ties_to_positioning: str = Field(description="Which differentiator or promise this pillar supports")
    example_topics: List[str]


class ContentPillars(BaseModel):
    pillars: List[ContentPillar] = Field(min_length=3, max_length=5)


class Post(BaseModel):
    day: int = Field(ge=1, le=30)
    channel: str
    pillar: str = Field(description="Must match a ContentPillar name exactly")
    campaign: str
    hook: str
    body: str
    call_to_action: str


class Calendar30Day(BaseModel):
    campaign_theme: str
    posts: List[Post]


def load_intake(path) -> "Intake":
    """Read intake.json and explain any problem in plain words."""
    from pathlib import Path
    from pydantic import ValidationError
    import sys
    path = Path(path)
    if not path.exists():
        sys.exit(f"No intake file at {path}. Fill in the client on FLS Intake, then run: python pull_clients.py")
    try:
        return Intake.model_validate_json(path.read_text())
    except ValidationError as err:
        lines = [f"Fix these fields in {path}:"]
        for e in err.errors():
            field = ".".join(str(x) for x in e["loc"])
            if e["type"] == "literal_error":
                lines.append(f"  - {field}: must be one of {e['ctx']['expected']}")
            elif e["type"] == "missing":
                lines.append(f"  - {field}: required, add it")
            else:
                lines.append(f"  - {field}: {e['msg']}")
        sys.exit("\n".join(lines))


# Intake fields that never change the marketing plan (contact, stage, agreement terms,
# bookkeeping). They don't trigger rebuilds and are never sent to the AI.
NON_PLAN_KEYS = {"contact_name", "contact_phone", "contact_email", "call_date", "status",
                 "client_slug", "created", "updated", "source", "asset_files",
                 "legal_name", "signer_name", "signer_title", "billing_email", "package_agreed",
                 "addons_agreed", "agreed_price", "payment_schedule", "start_date"}
