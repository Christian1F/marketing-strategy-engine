"""Run the pipeline for one client folder and build the PDFs.

Usage:
    python run.py clients/<client>           # normal run (usually via: python fls.py <client>)
    python run.py clients/<client> --fresh   # force every AI stage to rebuild

The folder needs intake.json (the discovery call) and a scored
audit_scores.csv (see audit.py). Each stage's output is saved to
output/<client>/ as JSON.

Edit intake.json (or the audit scores), save, and run again: the engine
notices the change, rebuilds the AI stages from the new answers, and makes
fresh PDFs. If nothing changed, it reuses the saved stages (no AI requests).
"""
import hashlib
import json
import sys
from pathlib import Path

from engine import audit as audit_engine
from engine.schemas import (load_intake, AuditResult, IndustryProfile, BusinessProfile,
                            CustomerProfile, StrategyBrief, RevenueSystem)
from engine import stages
from engine import assumptions
from engine import answers
from engine import reality
from engine import playbook as playbook_mod

AI_STAGES = ["1_industry_profile.json", "2_business_profile.json",
             "3_customer_profile.json", "4_strategy_brief.json", "5_revenue_system.json",
             "6_playbook.json"]


def load_or_build(path: Path, model_cls, build):
    """Reuse a saved stage output if it exists; otherwise generate and save it."""
    if path.exists():
        print(f"  reusing {path.name}")
        return model_cls.model_validate_json(path.read_text())
    print(f"  generating {path.name} ...")
    result = build()
    path.write_text(result.model_dump_json(indent=2))
    return result


def fingerprint(client_dir: Path) -> str:
    """A short code that changes whenever intake.json or the audit scores change.
    Spacing and field order in intake.json don't count, only the answers."""
    h = hashlib.sha256()
    from engine.schemas import NON_PLAN_KEYS
    intake = {k: v for k, v in json.loads((client_dir / "intake.json").read_text()).items() if k not in NON_PLAN_KEYS}
    h.update(json.dumps(intake, sort_keys=True).encode())
    from engine.website import facts_hash
    h.update(facts_hash(client_dir).encode())
    for name in ("audit_scores.csv", "audit_priorities.json"):
        f = client_dir / name
        if f.exists():
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


def clear_stale_stages(client_dir: Path, out: Path, fresh: bool):
    """Delete the saved AI stages when the client's answers changed since they were made."""
    stamp = out / "inputs_fingerprint.txt"
    now = fingerprint(client_dir)
    saved = [out / f for f in AI_STAGES if (out / f).exists()]
    changed = not stamp.exists() or stamp.read_text().strip() != now
    if saved and (fresh or changed):
        why = "--fresh" if fresh else "intake.json or audit scores changed since the last run"
        print(f"  {why}: rebuilding all AI stages ({len(AI_STAGES)} AI requests)")
        for f in saved:
            f.unlink()
    elif saved:
        print("  no changes since the last run: reusing saved stages (no AI requests)")
    # Save the stamp now, so a run that stops halfway (daily limit) keeps the
    # stages it finished and only builds the rest next time.
    stamp.write_text(now + "\n")


def main():
    args = [a for a in sys.argv[1:] if a != "--fresh"]
    if len(args) != 1:
        sys.exit("Usage: python run.py clients/<client> [--fresh]")
    fresh = "--fresh" in sys.argv[1:]

    client_dir = Path(args[0])
    answers_file = client_dir / "answers.txt"
    # Answers to earlier questions go into intake.json first, so this run uses them.
    load_intake(client_dir / "intake.json")  # friendly error if intake.json is broken
    n = answers.apply(answers_file, client_dir / "intake.json")
    if n:
        print(f"  {n} answer(s) from answers.txt added to intake.json")
    intake = load_intake(client_dir / "intake.json")
    out = Path("output") / client_dir.name
    out.mkdir(parents=True, exist_ok=True)
    print(f"Client: {intake.business_name}")

    # Stage 0: the audit is math, not AI - rescore every run.
    try:
        audit = audit_engine.score(client_dir)
    except (ValueError, FileNotFoundError) as err:  # a plain message, not a traceback
        sys.exit(str(err))
    clear_stale_stages(client_dir, out, fresh)
    stages.FOCUS_TEXT = playbook_mod.focus_text(audit, client_dir)   # from audit.py auto, if run
    from engine import website as website_mod
    stages.WEBSITE_TEXT = website_mod.prompt_block(client_dir, excerpts=3500)   # what their live site shows
    stages.PREVIOUS_TEXT = ""   # every plan is built fresh from today's intake, audit and website
    (out / "0_audit.json").write_text(audit.model_dump_json(indent=2))
    (out / "0_audit_report.txt").write_text(audit_engine.report_text(audit, intake.business_name))
    print(f"  audit: {audit.total}/{audit.max_total} ({audit.percent}%) -> {audit.recommended_package}")
    if audit.unscored:
        print(f"  WARNING: {audit.unscored} audit checkpoints are blank (counted as 0)")

    industry = load_or_build(out / AI_STAGES[0], IndustryProfile,
                             lambda: stages.build_industry_profile(intake, audit))
    industry = stages.finalize_industry(industry, intake)  # verified benchmarks, free
    (out / AI_STAGES[0]).write_text(industry.model_dump_json(indent=2))
    business = load_or_build(out / AI_STAGES[1], BusinessProfile,
                             lambda: stages.build_business_profile(intake, audit, industry))
    customer = load_or_build(out / AI_STAGES[2], CustomerProfile,
                             lambda: stages.build_customer_profile(intake, business, industry))
    brief = load_or_build(out / AI_STAGES[3], StrategyBrief,
                          lambda: stages.build_strategy_brief(intake, audit, industry, business, customer))
    # Re-apply FLS rules (package, add-ons, labels) to a saved brief: free, and
    # picks up rule changes without a new AI call.
    if brief.budget_split is None:
        brief.budget_split = stages.build_budget_split(intake, audit, brief)
    brief = stages.finalize_brief(brief, audit)
    (out / AI_STAGES[3]).write_text(brief.model_dump_json(indent=2))
    system = load_or_build(out / AI_STAGES[4], RevenueSystem,
                           lambda: stages.build_revenue_system(intake, audit, business, customer, brief))
    system = stages.finalize_revenue_system(system, brief)
    system = stages.align_engine(system, brief, audit)
    (out / AI_STAGES[4]).write_text(system.model_dump_json(indent=2))

    book = load_or_build(out / AI_STAGES[5], playbook_mod.Playbook,
                         lambda: playbook_mod.build_playbook(intake, audit, brief, system,
                                                             playbook_mod.scope_text(audit)))
    book = playbook_mod.finalize(book, audit)   # re-applies FLS standard steps (edits show up, no AI)
    (out / AI_STAGES[5]).write_text(book.model_dump_json(indent=2))

    raw = sum(len(m.assumptions_to_verify) for m in (industry, business, customer, brief, system))
    checklist = assumptions.collect(intake, industry, business, customer, brief, system,
                                    cleared=answers.cleared(answers_file),
                                    numbers=reality.questions(intake, system))
    (out / "assumptions_to_verify.txt").write_text(
        assumptions.checklist_text(intake, checklist, str(answers_file)))
    new_q = answers.sync(answers_file, checklist, intake.business_name, client_dir)
    print(f"\nDone. Recommended: {brief.recommended_package}")
    print("Priorities:")
    for pr in brief.priorities:
        print(f"  {pr.rank}. [{pr.delivered_in}] {pr.action}")
    print("Add-ons for this client:" + ("" if brief.addon_picks else " none"))
    for a in brief.addon_picks:
        print(f"  - {a.project} [{a.timing}, {a.start}]: {a.client_reason}")
    print("Core channels:")
    for c in brief.core_channels:
        extra = f" ({c.not_yet_reason})" if c.status == "not yet" else f", {c.phase}"
        print(f"  {c.channel:<16} [{c.status}{extra}] {c.recommendation[:90]}")
    b = brief.budget_split
    print(f"Budget: FLS {b.fls_fees_monthly} + ads {b.ad_spend_monthly} = {b.total_monthly} "
          f"vs client {b.client_budget} -> {'FITS' if b.fits else 'DOES NOT FIT'}")
    print(f"  {b.note}")
    print("Phased plan:")
    for ph in brief.phased_plan:
        print(f"  {ph.name} ({ph.timeframe}, FLS {ph.estimated_monthly_cost} + ads {ph.ad_spend_monthly})")
        print(f"      goals: {', '.join(ph.goals_served)}")
    print("Revenue engine:")
    for st in system.engine:
        print(f"  {st.stage:<28} [{st.phase}, {st.owner}] {'; '.join(st.actions)[:80]}")
    print(f"  Weakest link: {system.weakest_link[:110]}")
    sor = next((t.tool for t in system.tech_stack if t.system_of_record), "none")
    print(f"  System of record: {sor} | {len(system.tracking_plan)} things tracked | "
          f"{len(system.kpi_scorecard)} KPIs | software about {system.stack_monthly_total}/month")
    print("Plan vs. the last 90 days:")
    findings = reality.check(intake, system)
    for f in findings:
        print(f"  [{f.status.upper()}] {f.message} ({f.where})")
    if not findings:
        print("  the plan states no close rate, lead count, average sale or cost per lead to compare")
    for note in reality.data_notes(intake):
        print(f"  NOTE: {note}")
    print("FLS playbook:")
    for ph in book.phases:
        std = sum(1 for x in ph.steps if x.standard)
        print(f"  {ph.name}: {len(ph.steps)} steps ({std} FLS standard, {len(ph.steps) - std} for this client)")
    ask = [a for a in checklist if a.ask and a.field != assumptions.RESEARCH]
    research = [a for a in checklist if a.field == assumptions.RESEARCH]
    print(f"\nAssumptions (merged from {raw} flags): {len(ask)} questions for the client, "
          f"{len(checklist) - len(ask) - len(research)} kept as assumed, {len(research)} for FLS research")
    for fld, items in assumptions.by_field(checklist):
        print(f"  {len(items):>2}  -> intake.json {fld}")
    open_q = sum(1 for e in answers.read(answers_file) if answers.is_open(e))
    print(f"  {new_q} new question(s) added. Unanswered in {answers_file}: {open_q}")
    print(f"  Details: {out}/assumptions_to_verify.txt")
    print(f"Outputs in {out}/")

    # PDFs: rebuilt every run so they always match the latest answers.
    try:
        from engine.report import build
        internal = build(client_dir, internal=True)
        client_pdf = build(client_dir, internal=False)
        from engine.report import build_playbook
        book_pdf = build_playbook(client_dir)
        print(f"\nPDFs updated:\n  review first: {internal}\n  then share:   {client_pdf}")
        if book_pdf:
            print(f"  FLS work checklist (never share): {book_pdf}")
        print(f"  open them with:  open {internal.parent}")
    except Exception as err:  # the strategy files are saved even if the PDF step fails
        print(f"\nPDF step failed ({err}). Run: python report.py {client_dir}")


if __name__ == "__main__":
    main()
