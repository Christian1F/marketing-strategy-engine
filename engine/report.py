"""Turn a client's pipeline output into branded PDFs.

Two versions from the same files:
- internal: everything, including assumptions to verify, benchmarks and where
  each priority is delivered. For you to review and fix before a client sees it.
- client: the clean strategy brief for the binder.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (CondPageBreak, Flowable, Image, KeepTogether, PageBreak, Paragraph,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

from .assumptions import collect, by_field, current_value, RESEARCH
from .schemas import (RevenueSystem, AuditResult, BusinessProfile, CustomerProfile, IndustryProfile,
                      Intake, StrategyBrief)

ROOT = Path(__file__).resolve().parent.parent
BRAND = json.loads((ROOT / "data" / "fls_brand.json").read_text())
C = BRAND["colors"]

# Brand type: Inter (same as the website). Falls back to Helvetica if the font files are missing.
def _register_fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    f = BRAND.get("fonts", {})
    names = {"light": "FLS-Light", "regular": "FLS", "medium": "FLS-Medium", "bold": "FLS-Bold"}
    try:
        for key, name in names.items():
            pdfmetrics.registerFont(TTFont(name, str(ROOT / f[key])))
        return "FLS", "FLS-Bold", "FLS-Light", "FLS-Medium"
    except Exception:
        return "Helvetica", "Helvetica-Bold", "Helvetica", "Helvetica"


FONT, FONT_B, FONT_L, FONT_M = _register_fonts()
BLACK = colors.HexColor(C["black"])          # ink / dark panels
GREEN = colors.HexColor(C["green"])          # primary accent
GREEN_DK = colors.HexColor(C["green_dark"])
BLUE = colors.HexColor(C["blue"])            # dark shiny blue, secondary accent
BLUE_HI = colors.HexColor(C["blue_light"])
CHROME = colors.HexColor(C["chrome"])
GRAY = colors.HexColor("#5F6673")
LIGHT = colors.HexColor("#EEF8F2")           # green-tinted callout
PANEL = colors.HexColor("#F4F6F8")           # card / zebra background
RULE = colors.HexColor("#DDE1E6")
RED = colors.HexColor("#C0392B")
AMBER = colors.HexColor("#C98A0B")

W, H = letter
MARGIN = 0.75 * inch
BODY_W = W - 2 * MARGIN

S = {
    "h1": ParagraphStyle("h1", fontName=FONT_L, fontSize=21, leading=25, textColor=BLACK, spaceBefore=6, spaceAfter=9, keepWithNext=1),
    "h2": ParagraphStyle("h2", fontName=FONT_B, fontSize=12, leading=16, textColor=BLUE, spaceBefore=12, spaceAfter=5, keepWithNext=1),
    "kicker": ParagraphStyle("kicker", fontName=FONT_B, fontSize=8, leading=10, textColor=GREEN_DK, spaceAfter=2),
    "cardh": ParagraphStyle("cardh", fontName=FONT_B, fontSize=10.5, leading=13, textColor=BLACK, spaceAfter=4),
    "cardb": ParagraphStyle("cardb", fontName=FONT, fontSize=9, leading=12.5, textColor=BLACK, leftIndent=9, bulletIndent=0),
    "check": ParagraphStyle("check", fontName=FONT, fontSize=10, leading=14, spaceAfter=3),
    "box": ParagraphStyle("box", fontName=FONT, fontSize=10, leading=14, spaceAfter=3),
    "body": ParagraphStyle("body", fontName=FONT, fontSize=10, leading=14, textColor=BLACK, alignment=TA_LEFT),
    "small": ParagraphStyle("small", fontName=FONT, fontSize=8.5, leading=11, textColor=GRAY),
    "cell": ParagraphStyle("cell", fontName=FONT, fontSize=9, leading=12, textColor=BLACK),
    "cellb": ParagraphStyle("cellb", fontName=FONT_B, fontSize=9, leading=12, textColor=BLACK),
    "head": ParagraphStyle("head", fontName=FONT_B, fontSize=9, leading=12, textColor=colors.white),
    "bullet": ParagraphStyle("bullet", fontName=FONT, fontSize=10, leading=14, leftIndent=12, bulletIndent=0),
    "callout": ParagraphStyle("callout", fontName=FONT, fontSize=10, leading=14, textColor=BLACK),
}


_CLIENT = False   # True while building the client copy: process words are scrubbed out
CLEANED: list = []  # client-copy passages that had audit wording removed (printed for review)


def t(text) -> str:
    """Escape for reportlab and swap characters the built-in fonts lack.
    In the client copy, words that would reveal the audit/engine are removed first."""
    text = str(text or "")
    if _CLIENT:
        from .playbook import scrub, changed_beyond_citations
        clean = scrub(text)
        if changed_beyond_citations(text, clean):
            CLEANED.append(clean)
        text = clean
    s = escape(text)
    for a, b in {"→": "->", "≥": ">=", "≤": "<=", "✓": "-", "•": "-", "‑": "-"}.items():
        s = s.replace(a, b)
    return s


def P(text, style="body"):
    return Paragraph(t(text), S[style])


def bullets(items, style="bullet"):
    return [Paragraph(t(i), S[style], bulletText="•") for i in items if i]


def table(rows, widths, header=True):
    data = [[c if isinstance(c, Flowable) else P(c, "cell") for c in r] for r in rows]
    if header:
        data[0] = [Paragraph(t(c), S["head"]) if isinstance(c, str) else c for c in rows[0]]
    tbl = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE),
             ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
             ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]
    for i in range(1 if header else 0, len(data)):
        if (i % 2 == 0) == header:
            style.append(("BACKGROUND", (0, i), (-1, i), PANEL))
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), BLACK), ("LINEBELOW", (0, 0), (-1, 0), 2, GREEN)]
    tbl.setStyle(TableStyle(style))
    return tbl


def callout(text, color=None):
    color = color or GREEN
    tbl = Table([[Paragraph(t(text), S["callout"])]], colWidths=[BODY_W])
    tbl.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LIGHT),
                             ("LINEBEFORE", (0, 0), (0, -1), 3, color),
                             ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                             ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    return tbl


class Tick(Flowable):
    """A line of text with a drawn mark in front: a green tick (done/included) or an
    empty box (to do). Drawn as shapes, so it looks right in every PDF viewer."""
    def __init__(self, text, style, mark="tick", color=None, indent=16):
        super().__init__()
        self.para = Paragraph(text, style)
        self.mark, self.color, self.indent = mark, color or GREEN_DK, indent
        self.lead = style.leading
        self.spaceAfter = style.spaceAfter

    def wrap(self, aw, ah):
        w, h = self.para.wrap(aw - self.indent, ah)
        self.width, self.height = aw, h
        return aw, h

    def draw(self):
        c = self.canv
        y = self.height - self.lead + 2.5   # baseline area of the first line
        s = 8
        c.saveState()
        c.setStrokeColor(self.color)
        if self.mark == "tick":
            c.setLineWidth(1.8)
            c.setLineCap(1)
            c.setLineJoin(1)
            p = c.beginPath()
            p.moveTo(1, y + s * 0.5)
            p.lineTo(s * 0.38, y + s * 0.12)
            p.lineTo(s, y + s * 0.95)
            c.drawPath(p, stroke=1, fill=0)
        else:
            c.setLineWidth(1)
            c.roundRect(0.5, y, s, s, 1.5, stroke=1, fill=0)
        c.restoreState()
        self.para.drawOn(c, self.indent, 0)


def tick_list(items, done=True):
    """Ticks for things FLS will deliver; empty boxes for things the reader must do."""
    style = S["check" if done else "box"]
    return [Tick(t(i), style, "tick" if done else "box", GREEN_DK if done else GRAY) for i in items if i]


def cards(columns, width=BODY_W):
    """Side-by-side cards: [(title, items, accent color), ...]."""
    n = len(columns)
    cells = []
    for title, items, color in columns:
        body = [Paragraph(t(title), S["cardh"])] + [Paragraph(t(x), S["cardb"], bulletText="•") for x in items if x]
        cells.append(body)
    tbl = Table([cells], colWidths=[(width - 8 * (n - 1)) / n] * n, spaceBefore=4, spaceAfter=4)
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("TOPPADDING", (0, 0), (-1, -1), 10), ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
             ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10)]
    for i, (_, _, color) in enumerate(columns):
        style += [("BACKGROUND", (i, 0), (i, 0), PANEL), ("LINEABOVE", (i, 0), (i, 0), 3, color)]
    tbl.setStyle(TableStyle(style))
    return tbl


def dark_panel(kicker, title, lines=(), ticks=(), width=BODY_W):
    """A black panel with a green kicker, white title, chrome lines and green ticks (package cards, title blocks)."""
    k = ParagraphStyle("dpk", fontName=FONT_B, fontSize=8, leading=10, textColor=GREEN)
    ti = ParagraphStyle("dpt", fontName=FONT_L, fontSize=19, leading=23, textColor=colors.white, spaceBefore=2)
    li = ParagraphStyle("dpl", fontName=FONT, fontSize=9.5, leading=13, textColor=CHROME)
    tk = ParagraphStyle("dptk", fontName=FONT, fontSize=9.5, leading=13.5, textColor=colors.white, spaceAfter=1)
    body = [Paragraph(t(kicker).upper(), k), Paragraph(t(title), ti)] + [Paragraph(t(x), li) for x in lines if x]
    if ticks:
        body += [Spacer(1, 5)] + [Tick(t(x), tk, "tick", GREEN) for x in ticks if x]
    tbl = Table([[body]], colWidths=[width])
    tbl.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), BLACK),
                             ("LINEBELOW", (0, 0), (-1, -1), 3, GREEN),
                             ("LEFTPADDING", (0, 0), (-1, -1), 16), ("RIGHTPADDING", (0, 0), (-1, -1), 16),
                             ("TOPPADDING", (0, 0), (-1, -1), 13), ("BOTTOMPADDING", (0, 0), (-1, -1), 14)]))
    return tbl


def package_price(package: str) -> str:
    """The starting price for a package, from data/packages.json."""
    name = (package or "").split(" +")[0].strip()
    ladder = json.loads((ROOT / "data" / "packages.json").read_text())["ladder"]
    for tier in ladder:
        if tier["package"] == name:
            return tier["price"]
    return ""


class ScoreBars(Flowable):
    """Horizontal bars, one per audit category, colored by score."""
    def __init__(self, rows, width=BODY_W):
        super().__init__()
        self.rows, self.width = rows, width
        self.row_h = 15
        self.height = self.row_h * len(rows) + 4

    def draw(self):
        c = self.canv
        label_w, pct_w = 2.6 * inch, 0.55 * inch
        bar_w = self.width - label_w - pct_w
        for i, (label, pct, tag) in enumerate(self.rows):
            y = self.height - (i + 1) * self.row_h
            c.setFont(FONT, 8.5)
            c.setFillColor(BLACK)
            c.drawString(0, y + 4, label[:46])
            c.setFillColor(colors.HexColor("#EDEDED"))
            c.rect(label_w, y + 3, bar_w, 8, stroke=0, fill=1)
            if pct is None:
                c.setFillColor(GRAY)
                c.drawString(label_w + bar_w + 6, y + 4, "n/a")
                continue
            c.setFillColor(GREEN if pct >= 65 else AMBER if pct >= 40 else RED)
            c.rect(label_w, y + 3, bar_w * pct / 100, 8, stroke=0, fill=1)
            c.setFillColor(BLACK)
            c.drawRightString(self.width, y + 4, f"{pct}%")
            if tag:
                c.setFillColor(GRAY)
                c.setFont(FONT, 7)
                c.drawString(label_w + 3, y + 4.5, tag)


LOGO = ROOT / BRAND.get("logo_light", BRAND["logo"])   # transparent logo for dark backgrounds


def _draw_logo(canvas, x, y, width, center=False):
    if not LOGO.exists():
        return 0
    from reportlab.lib.utils import ImageReader
    img = ImageReader(str(LOGO))
    iw, ih = img.getSize()
    h = width * ih / iw
    canvas.drawImage(img, x - (width / 2 if center else 0), y, width=width, height=h, mask="auto")
    return h


def _draw_cover(canvas, info):
    """Full-bleed black cover: logo, title, client, recommendation."""
    canvas.saveState()
    canvas.linearGradient(0, H, 0, 0, (BLACK, colors.HexColor("#111827")), extend=False)
    canvas.radialGradient(W * 0.82, H * 0.86, 3.2 * inch, (colors.Color(0.15, 0.28, 0.66, alpha=0.55), colors.Color(0.04, 0.05, 0.07, alpha=0)), extend=False)
    canvas.radialGradient(W * 0.12, H * 0.18, 2.6 * inch, (colors.Color(0.13, 0.7, 0.37, alpha=0.28), colors.Color(0.04, 0.05, 0.07, alpha=0)), extend=False)
    _draw_logo(canvas, W / 2, H - 2.9 * inch, 4.2 * inch, center=True)
    y = H * 0.47
    canvas.setFillColor(GREEN)
    canvas.rect(MARGIN, y + 0.62 * inch, 0.6 * inch, 3, stroke=0, fill=1)
    canvas.setFont(FONT_B, 9)
    canvas.drawString(MARGIN, y + 0.42 * inch, " ".join(info["kicker"].upper()))
    canvas.setFillColor(colors.white)
    canvas.setFont(FONT_L, 32)
    canvas.drawString(MARGIN, y, info["title"])
    canvas.setFillColor(GREEN)
    canvas.setFont(FONT_L, 20)
    canvas.drawString(MARGIN, y - 0.45 * inch, info["client"][:48])
    canvas.setFillColor(CHROME)
    canvas.setFont(FONT, 11)
    canvas.drawString(MARGIN, y - 0.78 * inch, info["sub"][:90])
    canvas.drawString(MARGIN, y - 1.0 * inch, info["date"])
    if info.get("badge"):
        label, value = info["badge"]
        canvas.setFont(FONT_B, 8)
        lw = canvas.stringWidth(label.upper(), FONT_B, 8)
        canvas.setFont(FONT_B, 12)
        vw = canvas.stringWidth(value, FONT_B, 12)
        bw, bh, by = max(lw, vw) + 0.5 * inch, 0.62 * inch, y - 1.95 * inch
        canvas.setStrokeColor(GREEN)
        canvas.setLineWidth(1.2)
        canvas.setFillColor(colors.Color(0.13, 0.7, 0.37, alpha=0.08))
        canvas.roundRect(MARGIN, by, bw, bh, 6, stroke=1, fill=1)
        canvas.setFillColor(GREEN)
        canvas.setFont(FONT_B, 8)
        canvas.drawString(MARGIN + 0.25 * inch, by + bh - 0.22 * inch, label.upper())
        canvas.setFillColor(colors.white)
        canvas.setFont(FONT_B, 12)
        canvas.drawString(MARGIN + 0.25 * inch, by + 0.15 * inch, value)
    if info.get("internal"):
        canvas.setFillColor(RED)
        canvas.rect(0, 1.25 * inch, W, 0.4 * inch, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont(FONT_B, 10)
        canvas.drawCentredString(W / 2, 1.39 * inch, "INTERNAL REVIEW COPY - NOT FOR THE CLIENT")
    canvas.setFillColor(CHROME)
    canvas.setFont(FONT, 8.5)
    canvas.drawString(MARGIN, 0.6 * inch, "Prepared by Five Legacy Solutions")
    canvas.drawRightString(W - MARGIN, 0.6 * inch, f"{BRAND['website']}  |  {BRAND['phone']}")
    canvas.restoreState()


def _page(canvas, doc, client_name, internal, cover=None):
    canvas.saveState()
    if doc.page == 1 and cover:
        canvas.restoreState()
        _draw_cover(canvas, cover)
        return
    band = 0.55 * inch
    canvas.setFillColor(BLACK)
    canvas.rect(0, H - band, W, band, stroke=0, fill=1)
    canvas.saveState()   # blue-to-green rule under the band (clipped to the rule only)
    rule = canvas.beginPath()
    rule.rect(0, H - band - 2.5, W, 2.5)
    canvas.clipPath(rule, stroke=0, fill=0)
    canvas.linearGradient(0, H - band, W, H - band, (BLUE_HI, GREEN), extend=False)
    canvas.restoreState()
    if not _draw_logo(canvas, MARGIN, H - band + 0.16 * inch, 1.55 * inch):
        canvas.setFillColor(colors.white)
        canvas.setFont(FONT_B, 9)
        canvas.drawString(MARGIN, H - 0.34 * inch, "FIVE LEGACY SOLUTIONS")
    canvas.setFillColor(CHROME)
    canvas.setFont(FONT, 9)
    canvas.drawRightString(W - MARGIN, H - 0.34 * inch, client_name)
    canvas.setFillColor(GRAY)
    canvas.setFont(FONT, 8)
    canvas.drawString(MARGIN, 0.45 * inch, "Internal - not for the client" if internal
                      else "Prepared by Five Legacy Solutions  |  fivelegacysolutions.com")
    canvas.setFillColor(GREEN_DK)
    canvas.setFont(FONT_B, 8)
    canvas.drawRightString(W - MARGIN, 0.45 * inch, f"{doc.page}")
    canvas.restoreState()


def _small_logo(path: Path):
    """A 900px copy of the logo so the PDF stays small enough to email."""
    from io import BytesIO
    from PIL import Image as PILImage
    im = PILImage.open(path).convert("RGB")
    im.thumbnail((900, 900))
    buf = BytesIO()
    im.save(buf, "JPEG", quality=88)
    buf.seek(0)
    return buf


def _cover_info(intake: Intake, audit: AuditResult, internal: bool, package: str) -> dict:
    badge = (("Audit and recommendation", f"{audit.percent}% - {package or audit.recommended_package}") if internal
             else ("Our recommendation", package or audit.recommended_package))
    return {"kicker": "Marketing strategy", "title": "Your Growth Plan", "client": intake.business_name,
            "sub": f"{intake.industry}  |  {intake.location}", "date": date.today().strftime("%B %d, %Y"),
            "badge": badge, "internal": internal}


def build(client_dir: Path, internal: bool) -> Path:
    global _CLIENT
    _CLIENT = not internal
    CLEANED.clear()
    try:
        return _build(client_dir, internal)
    finally:
        _CLIENT = False
        if CLEANED:
            seen = list(dict.fromkeys(CLEANED))
            print(f"  client copy: audit wording removed from {len(seen)} passage(s); skim them in the client PDF:")
            for c in seen[:8]:
                print(f"    - {c[:110]}")


def _load_playbook(out_dir: Path):
    from .playbook import Playbook
    f = out_dir / "6_playbook.json"
    return Playbook.model_validate_json(f.read_text()) if f.exists() else None


def _build(client_dir: Path, internal: bool) -> Path:
    out_dir = Path("output") / client_dir.name
    need = {"0_audit.json": AuditResult, "1_industry_profile.json": IndustryProfile,
            "2_business_profile.json": BusinessProfile, "3_customer_profile.json": CustomerProfile,
            "4_strategy_brief.json": StrategyBrief}
    need["5_revenue_system.json"] = RevenueSystem
    missing = [f for f in need if not (out_dir / f).exists()]
    if missing:
        raise FileNotFoundError(f"Run the pipeline first (python run.py {client_dir}). Missing: {', '.join(missing)}")
    audit, industry, business, customer, brief, system = (need[f].model_validate_json((out_dir / f).read_text()) for f in need)
    intake = Intake.model_validate_json((client_dir / "intake.json").read_text())

    book = _load_playbook(out_dir)
    cover = _cover_info(intake, audit, internal, brief.recommended_package)
    story = [Spacer(1, 1), PageBreak()]   # page 1 is the drawn cover

    # 1. Summary
    _n = iter(range(1, 30))
    sec = lambda: next(_n)   # section numbers follow what this copy shows
    story += [P(f"{sec()}. Where you are and where you're going", "h1"),
              P("Where you are now", "h2"), P(brief.where_they_are_now),
              P("Where you want to be", "h2"), P(brief.where_they_want_to_be)]

    # 2. What we found (client) / the audit (internal)
    if not internal and book:
        ov = book.overview
        story += [P(f"{sec()}. What we found", "h1"), callout(ov.headline), Spacer(1, 6),
                  cards([("What's working", ov.working, GREEN),
                         ("What's holding you back", ov.holding_back, AMBER),
                         ("What's missing", ov.missing, BLUE)])]
    elif not internal:
        story += [P(f"{sec()}. What we found", "h1"), P("Strongest areas", "h2")] + bullets(
            [c.name for c in sorted([c for c in audit.categories if c.max_points and c.part == "A"], key=lambda c: -c.percent)[:3]]) + \
            [P("Biggest opportunities", "h2")] + bullets(
            [c.name for c in sorted([c for c in audit.categories if c.max_points and c.part == "A"], key=lambda c: c.percent)[:4]])
    else:
        story += [P(f"{sec()}. Your FLS Growth Audit", "h1"),
                  P(f"Score: {audit.total} of {audit.max_total} points ({audit.percent}%). {audit.band_meaning}."
                    + (f" {audit.not_applicable} checkpoints didn't apply to your business and were left out." if audit.not_applicable else "")),
                  Spacer(1, 6)]
        cats = audit.categories if internal else [c for c in audit.categories if c.part == "A" or c.scope == "fix"]
        rows = [(f"{c.number}. {c.name}", c.percent if c.max_points else None,
                 {"refer_out": "refer out", "advise": "advise"}.get(c.scope, "") if internal else "") for c in cats]
        story += [P("Marketing and growth areas, scored" if not internal else "All categories", "h2"),
                  ScoreBars(rows), Spacer(1, 4),
                  P("Green 65% and up, amber 40-64%, red under 40%.", "small"),
                  P("Strongest areas", "h2")] + bullets(audit.strongest_three) + \
                 [P("Biggest gaps", "h2")] + bullets(
                     [f"{c.number}. {c.name} ({c.percent}%)" for c in
                      sorted([c for c in audit.categories if c.max_points and c.scope == "fix"], key=lambda c: c.percent)[:5]])

    # 3. Goals
    rows = [["Goal", "Now", "Target", "By when"]] + [
        [m.metric, m.current, m.target, m.timeframe] + ([m.source] if internal else []) for m in brief.success_metrics]
    if internal:
        rows[0].append("Source")
    widths = [2.4 * inch, 1.3 * inch, 1.3 * inch, 1.3 * inch] if not internal else \
             [2.0 * inch, 1.1 * inch, 1.1 * inch, 1.2 * inch, 1.1 * inch]
    if internal:   # goal numbers are for FLS staff only (the client sees the plan, not targets)
        goals_head = [Spacer(1, 10), P(f"{sec()}. Your goals and how we'll measure them", "h1")]
        story.append(KeepTogether(goals_head + [table(rows, widths)]))

    # 4. Priorities
    prio_head = [P(f"{sec()}. Priorities", "h1"),
              P("In order. Quick wins can show results in the first 30 days.", "small"), Spacer(1, 4)]
    head = ["#", "What we'll do", "Why it matters", "Quick win"] + (["Delivered in"] if internal else [])
    rows = [head] + [[str(p.rank), Paragraph(t(p.action), S["cellb"]), p.why, "Yes" if p.quick_win else ""]
                     + ([p.delivered_in] if internal else []) for p in brief.priorities]
    widths = [0.3 * inch, 2.2 * inch, 3.3 * inch, 0.7 * inch] if not internal else \
             [0.3 * inch, 1.9 * inch, 2.7 * inch, 0.6 * inch, 1.0 * inch]
    story.append(KeepTogether(prio_head + [table(rows, widths)]))

    # 5. Plan and investment
    first = brief.phased_plan[0] if brief.phased_plan else None
    story += [CondPageBreak(3.5 * inch), P(f"{sec()}. Recommended plan", "h1"),
              dark_panel("Recommended for you", brief.recommended_package or audit.recommended_package,
                         lines=[package_price(brief.recommended_package or audit.recommended_package)],
                         ticks=(first.work[:6] if first else [])),
              Spacer(1, 10)]
    rows = [["Phase", "When", "Work", "Goals served", "FLS / month", "Ads / month"]] + [
        [Paragraph(t(ph.name), S["cellb"]), ph.timeframe,
         Paragraph("<br/>".join("- " + t(w) for w in ph.work), S["cell"]),
         ", ".join(ph.goals_served), ph.estimated_monthly_cost, ph.ad_spend_monthly] for ph in brief.phased_plan]
    story.append(table(rows, [1.1 * inch, 0.8 * inch, 2.1 * inch, 1.2 * inch, 0.9 * inch, 0.9 * inch]))

    # Core growth channels
    if brief.core_channels:
        chan_head = [P("Your four growth channels", "h2"),
                  P("Every FLS plan addresses CRM, lead generation, SEO and paid ads, even when the answer is 'not yet'.", "small"),
                  Spacer(1, 4)]
        rows = [["Channel", "Where you are now", "What we'll do", "When", "Budget"]]
        for c in brief.core_channels:
            when = f"Not yet: {c.not_yet_reason}" if c.status == "not yet" else f"{c.phase} ({c.status})"
            rows.append([Paragraph(t(c.channel), S["cellb"]), c.current_state, c.recommendation, when, c.monthly_budget])
        story.append(KeepTogether(chan_head + [table(rows, [0.9 * inch, 1.8 * inch, 2.1 * inch, 1.2 * inch, 1.0 * inch])]))
    if brief.addon_picks:
        story.append(P("Projects chosen for your goals", "h2"))
        rows = [["Project", "Why you need it", "Expected result", "When"]] + [
            [Paragraph(t(a.project), S["cellb"]), a.client_reason, a.expected_result,
             f"{a.start} ({a.timing})"] for a in brief.addon_picks]
        story.append(table(rows, [1.4 * inch, 2.4 * inch, 1.8 * inch, 1.4 * inch]))
    if brief.budget_split:
        b = brief.budget_split
        story += [P("Monthly investment (first phase)", "h2"),
                  table([["FLS fees", "Ad spend (paid to Google/Meta)", "Total", "Your budget"],
                         [b.fls_fees_monthly, b.ad_spend_monthly, Paragraph(t(b.total_monthly), S["cellb"]), b.client_budget]],
                        [1.5 * inch, 2.2 * inch, 1.4 * inch, 1.9 * inch]),
                  Spacer(1, 4),
                  callout(("Fits your budget. " if b.fits else "Does not fit your budget. ") + b.note,
                          GREEN if b.fits else RED)]
    if book and not internal:
        story += [KeepTogether([P("Your first 30 days", "h2")] + tick_list(book.overview.first_30_days)),
                  P("What to expect", "h2"), P(book.overview.what_to_expect),
                  KeepTogether([P("What we need from you", "h2")] + tick_list(book.overview.we_need_from_you, done=False))]
    story += [P("Budget and timing", "h2"), P(brief.budget_and_timeline_fit),
              P("Your options", "h2")] + bullets(brief.proposal_options)
    if brief.referrals:
        story += [P("Outside marketing: partners we'll introduce", "h2"),
                  P("These areas scored low but need a specialist, not a marketing firm.", "small")] + bullets(brief.referrals)

    # 6. Revenue system
    story += [CondPageBreak(3 * inch), P(f"{sec()}. " + ("Your revenue engine" if internal else "How you'll win and keep customers"), "h1"), P(system.summary),
              Spacer(1, 4), callout(f"Weakest link today: {system.weakest_link}", AMBER), Spacer(1, 6)]
    rows = [["Stage", "Where it stands", "What we'll build", "Hands off to", "When / who"]]
    for st in system.engine:
        rows.append([Paragraph(t(st.stage), S["cellb"]), st.current_state,
                     Paragraph("<br/>".join("- " + t(a) for a in st.actions), S["cell"]),
                     st.hands_off_to, f"{st.phase} ({st.owner})"])
    story.append(table(rows, [1.05 * inch, 1.6 * inch, 2.0 * inch, 1.35 * inch, 1.0 * inch]))
    story += [P("What counts as a qualified lead", "h2"), P(system.qualified_lead),
              KeepTogether([P("How we'll measure every stage", "h2"),
              table([["What we track", "How", "It tells us"]] +
                    [[x.what, x.how, x.answers] for x in system.tracking_plan],
                    [2.0 * inch, 2.4 * inch, 2.6 * inch])])]
    if internal:   # KPI targets are for FLS staff only
        story.append(KeepTogether([P("Your scorecard" if internal else "Numbers we'll track", "h2"),
                  table([["Metric", "Area", "Now", "Target", "Review"]] +
                        [[k.metric, k.area, k.baseline, k.target, k.review] for k in system.kpi_scorecard],
                        [2.3 * inch, 1.1 * inch, 1.3 * inch, 1.4 * inch, 0.9 * inch])]))
    rows = [["Job", "Tool", "Why", "About / month", "When"]] + [
        [Paragraph(t(x.function) + (" <font color='#0677FA'>(system of record)</font>" if x.system_of_record else ""), S["cell"]),
         Paragraph(t(x.tool), S["cellb"]), x.why, x.monthly_cost, x.phase] for x in system.tech_stack]
    story.append(KeepTogether([P("Your connected tools", "h2"),
              P("One system of record holds every customer; each other tool connects to it. "
                f"Software is paid by you directly, about {system.stack_monthly_total} per month (estimate).", "small"),
              table(rows, [1.4 * inch, 1.2 * inch, 2.4 * inch, 1.0 * inch, 1.0 * inch])]))

    # 7. Market and customer
    seg = customer.primary_segment
    story += [CondPageBreak(3 * inch), P(f"{sec()}. Your market and your customer", "h1"),
              P("How your industry wins customers", "h2"), P(industry.market_context),
              P("Who buys from you", "h2"), P(f"{seg.name}: {seg.who_they_are}", "body"), Spacer(1, 4),
              table([["Their problems", "What makes them buy now", "What holds them back"],
                     [Paragraph("<br/>".join("- " + t(x) for x in seg.main_problems), S["cell"]),
                      Paragraph("<br/>".join("- " + t(x) for x in seg.buying_triggers), S["cell"]),
                      Paragraph("<br/>".join("- " + t(x) for x in seg.objections), S["cell"])]],
                    [BODY_W / 3] * 3)]
    if customer.secondary_segments:
        story += [P("Other customer groups", "h2")] + bullets(
            [f"{s.name}: {s.who_they_are}" for s in customer.secondary_segments])
    story += [P("Seasons to plan around", "h2")] + bullets([f"{s.period}: {s.effect}" for s in industry.seasonality])
    story += [P("What customers need to see before they buy", "h2")] + bullets(industry.trust_factors)

    # 7. Brand rules
    story += [P(f"{sec()}. Rules for every piece of marketing", "h1")] + bullets(brief.brand_guardrails) + \
             [P("Industry factors we'll apply", "h2")] + bullets(brief.industry_factors_to_apply)

    # 8. Next conversation
    questions = [q for q in brief.questions_for_client if internal or not q.startswith("FLS to decide")]
    story += [P(f"{sec()}. Questions for our next conversation", "h1")] + bullets(questions)

    # Internal only
    if internal:
        from . import answers as answers_mod, benchmarks as verified, reality
        answers_file = client_dir / "answers.txt"
        checklist = collect(intake, industry, business, customer, brief, system,
                            cleared=answers_mod.cleared(answers_file),
                            numbers=reality.questions(intake, system))
        ask = [a for a in checklist if a.ask and a.field != RESEARCH]
        later = [a for a in checklist if not a.ask and a.field != RESEARCH]
        research = [a for a in checklist if a.field == RESEARCH]
        done = [e for e in answers_mod.read(answers_file) if e.done]
        findings = reality.check(intake, system)
        gaps = sum(f.status == "gap" for f in findings)
        story += [PageBreak(), P("Internal: plan vs. the last 90 days", "h1"),
                  callout(f"{gaps} rate(s) in this plan are better than the business has managed in the last 90 days. "
                          "Settle them with the owner before sharing the plan." if gaps
                          else "No gaps found in the rates that could be compared." if any(f.status != "no data" for f in findings)
                          else "Nothing could be compared yet.", RED if gaps else None)]
        if findings:
            story.append(table([["Result", "What we found", "Where it's used"]] +
                               [[f.status, f.message, f.where] for f in findings],
                               [0.9 * inch, 4.0 * inch, 2.1 * inch]))
        story += bullets(reality.data_notes(intake))
        story += [Spacer(1, 10), P("Internal: assumptions to verify", "h1"),
                  callout(f"{len(ask)} questions for the client. Answer them in clients/{client_dir.name}/answers.txt "
                          "(yes, no, or the real answer) and run python run.py again: answers go into "
                          "intake.json and are never asked again.", RED)]
        if done:
            story.append(P(f"{len(done)} already answered by the owner.", "small"))
        for fld, items in by_field(checklist):
            block = [P(f"intake.json → {fld}", "h2"), P(f"Now: {current_value(intake, fld)}", "small")]
            for a in items:
                extra = ""
                if a.suggested:
                    extra += f"<br/><font color='#2E7D32' size='8.5'>Plan assumes: {t(a.suggested)}</font>"
                if a.if_different:
                    extra += f"<br/><font color='#B3261E' size='8.5'>If not: {t(a.if_different)}</font>"
                block.append(Paragraph(f"{t(a.text)}{extra}", S["bullet"], bulletText="[ ]"))
            story.append(KeepTogether(block))
        if later:
            story.append(KeepTogether([P("Lower impact: kept as assumed, not asked", "h2")] +
                                      bullets([f"{a.text} ({a.field})" for a in later])))
        if research:
            story.append(KeepTogether([P("FLS research", "h2"),
                                       P("Verify, then record in data/benchmarks.json (python benchmarks.py save) "
                                         "so they stop appearing.", "small")] +
                                      bullets([a.text for a in research])))
        if industry.benchmarks:
            label = ("Industry benchmarks (verified)" if verified.for_industry(intake.industry)
                     else "Industry benchmarks (estimates)")
            story.append(KeepTogether([P(label, "h2"),
                      table([["KPI", "Typical range", "Why it matters"]] +
                            [[b.kpi, b.typical_range, b.why_it_matters] for b in industry.benchmarks],
                            [1.8 * inch, 1.5 * inch, 3.7 * inch])]))
        story += [P("Competitor patterns", "h2")] + bullets(industry.competitor_patterns) + \
                 [P("Marketing rules and risks", "h2")] + bullets(industry.marketing_rules_and_risks)

    name = f"{client_dir.name}_strategy_brief_{'INTERNAL' if internal else 'client'}.pdf"
    path = out_dir / name
    doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=0.8 * inch, bottomMargin=0.8 * inch,
                            title=f"Marketing Strategy Brief - {intake.business_name}",
                            author="Five Legacy Solutions")
    page = lambda c, d: _page(c, d, intake.business_name, internal, cover)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return path


def build_playbook(client_dir: Path) -> Path | None:
    """The FLS playbook: the step-by-step checklist the team works from. Internal only."""
    out_dir = Path("output") / client_dir.name
    book = _load_playbook(out_dir)
    if not book:
        return None
    intake = Intake.model_validate_json((client_dir / "intake.json").read_text())
    brief = StrategyBrief.model_validate_json((out_dir / "4_strategy_brief.json").read_text())
    story = [dark_panel("FLS playbook  |  internal", intake.business_name,
                        lines=[f"{intake.industry}  |  {intake.location}  |  {date.today().strftime('%B %d, %Y')}",
                               f"Package: {brief.recommended_package}"]),
             Spacer(1, 8),
             callout("Work the steps in order and tick each one when "
                     "its 'done when' is true. Steps marked CLIENT need the owner. STANDARD steps are the same "
                     "for every client (edit them in data/playbook_standard.json)."),
             Spacer(1, 6)]
    total = sum(len(ph.steps) for ph in book.phases)
    story.append(P(f"{len(book.phases)} phases, {total} steps.", "small"))
    n = 0
    for ph in book.phases:
        story += [P(ph.name, "h1") if n == 0 else P(ph.name, "h1"), P(ph.goal, "small"), Spacer(1, 4)]
        rows = [["", "Step", "Owner", "Deliverable / done when", "Fixes"]]
        for st in ph.steps:
            n += 1
            owner = {"FLS": "FLS", "client": "CLIENT", "FLS + client": "FLS + client"}[st.owner]
            rows.append([
                Tick("", S["cell"], "box", GRAY, indent=0),
                Paragraph(f"<b>{n}. {t(st.task)}</b>"
                          + (" <font color='#6B6B6B' size='7.5'>STANDARD</font>" if st.standard else "")
                          + f"<br/>{t(st.how)}", S["cell"]),
                Paragraph(f"<b>{owner}</b>" if st.owner != "FLS" else owner, S["cell"]),
                Paragraph(f"{t(st.deliverable)}<br/><font color='#1E8449'>Done when: {t(st.done_when)}</font>", S["cell"]),
                ", ".join(f"#{c}" for c in st.checkpoints),
            ])
        story.append(table(rows, [0.3 * inch, 3.0 * inch, 0.75 * inch, 2.15 * inch, 0.8 * inch]))
    if book.risks_to_watch:
        story += [P("Risks to watch", "h2")] + bullets(book.risks_to_watch)
    ov = book.overview
    story += [PageBreak(), P("What the client sees (client overview)", "h1"),
              P("This is the wording in the client brief. Never show the client this playbook.", "small"),
              callout(ov.headline), P("What's working", "h2")] + bullets(ov.working) + \
             [P("What's holding them back", "h2")] + bullets(ov.holding_back) + \
             [P("What's missing", "h2")] + bullets(ov.missing) + \
             [P("First 30 days", "h2")] + bullets(ov.first_30_days) + \
             [P("What to expect", "h2"), P(ov.what_to_expect),
              P("We need from them", "h2")] + bullets(ov.we_need_from_you)

    path = out_dir / f"{client_dir.name}_FLS_playbook.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=0.8 * inch, bottomMargin=0.8 * inch,
                            title=f"FLS Playbook - {intake.business_name}", author="Five Legacy Solutions")
    page = lambda c, d: _page(c, d, intake.business_name, True)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return path


def build_client_update(client_dir: Path, month: str | None = None) -> Path:
    """The Client Update: a short client-facing talking-points PDF.
    What we accomplished, what's next, what we need from you. Built from the month's numbers
    on FLS Intake (What FLS did, Wins) and the playbook's next steps, via the monthly review.
    No audit scores, percentages or checkpoint numbers: those stay in FLS's internal files."""
    global _CLIENT
    from datetime import date as _date
    from .monthly import MonthlyReview, months, run as monthly_run
    ms = months(client_dir)
    if not ms:
        raise FileNotFoundError("No monthly numbers yet. On FLS Intake: client -> Monthly numbers, "
                                "fill in 'What FLS did' and 'Wins', then run again with --update.")
    month = month or ms[-1]
    out_dir = Path("output") / client_dir.name
    review_file = out_dir / "monthly" / f"{month}_review.json"
    if not review_file.exists():
        monthly_run(client_dir, month)
    review = MonthlyReview.model_validate_json(review_file.read_text())
    intake = json.loads((client_dir / "intake.json").read_text())
    name = intake.get("business_name", client_dir.name)

    _CLIENT = True   # scrub any process wording, as in the client brief
    CLEANED.clear()
    try:
        story = [dark_panel("Client update", name, lines=[_date.today().strftime("%B %d, %Y")]),
                 Spacer(1, 10), callout(review.headline), Spacer(1, 4),
                 P("What we accomplished", "h2")] + tick_list(review.what_we_did + review.wins)
        story += [KeepTogether([P("What's next", "h2")] + bullets(review.next_month))]
        if review.we_need_from_you:
            story += [KeepTogether([P("What we need from you", "h2")] + tick_list(review.we_need_from_you, done=False))]
        story += [Spacer(1, 10), P(f"Questions? Reply to any email from us, call or text {BRAND['phone']}, "
                                   f"or email {BRAND['email']}.", "small")]
        path = out_dir / f"{client_dir.name}_client_update_{_date.today().isoformat()}.pdf"
        doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN,
                                topMargin=0.85 * inch, bottomMargin=0.8 * inch,
                                title=f"Client Update - {name}", author="Five Legacy Solutions")
        page = lambda c, d: _page(c, d, name, False)
        doc.build(story, onFirstPage=page, onLaterPages=page)
    finally:
        _CLIENT = False
    return path


# ---------------------------------------------------------------- monthly cycle

def _month_label(month: str) -> str:
    from datetime import datetime
    return datetime.strptime(month + "-01", "%Y-%m-%d").strftime("%B %Y")


def _activity_chart(client_dir: Path, upto: str):
    """Bars of calls + other leads per month, up to this month."""
    from reportlab.graphics.shapes import Drawing, String
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    from .monthly import months, load_month, num
    ms = [m for m in months(client_dir) if m <= upto][-6:]
    calls = [num(load_month(client_dir, m).get("calls")) or 0 for m in ms]
    leads = [num(load_month(client_dir, m).get("leads")) or 0 for m in ms]
    if not any(calls) and not any(leads):
        return None
    d = Drawing(BODY_W, 150)
    ch = VerticalBarChart()
    ch.x, ch.y, ch.width, ch.height = 30, 25, BODY_W - 140, 110
    ch.data = [calls, leads]
    ch.categoryAxis.categoryNames = [_month_label(m)[:3] + " " + m[2:4] for m in ms]
    ch.categoryAxis.labels.fontName, ch.categoryAxis.labels.fontSize = FONT, 8
    ch.valueAxis.labels.fontName, ch.valueAxis.labels.fontSize = FONT, 8
    ch.valueAxis.valueMin = 0
    ch.valueAxis.gridStrokeColor, ch.valueAxis.visibleGrid = RULE, 1
    ch.bars[0].fillColor, ch.bars[1].fillColor = GREEN, BLUE
    ch.bars.strokeColor = None
    ch.barSpacing, ch.groupSpacing = 2, 10
    d.add(ch)
    for i, (label, col) in enumerate((("Phone calls", GREEN), ("Other leads", BLUE))):
        y = 120 - i * 16
        from reportlab.graphics.shapes import Rect
        d.add(Rect(BODY_W - 100, y, 9, 9, fillColor=col, strokeColor=None))
        d.add(String(BODY_W - 86, y + 1, label, fontName=FONT, fontSize=8.5, fillColor=BLACK))
    return d


def _status_color(flag: str):
    return {"better": GREEN_DK, "worse": RED, "same": GRAY}.get(flag, BLACK)


def build_monthly_report(client_dir: Path, month: str, review) -> Path:
    """The client's Monthly Report: what we did, the numbers, what's next. Shareable."""
    from .monthly import months, load_month, metric_rows, goal_rows
    out_dir = Path("output") / client_dir.name / "monthly"
    intake = json.loads((client_dir / "intake.json").read_text())
    name = intake.get("business_name", client_dir.name)
    ms = months(client_dir)
    i = ms.index(month)
    this, last = load_month(client_dir, month), (load_month(client_dir, ms[i - 1]) if i else None)

    story = [dark_panel(f"Monthly report  |  month {i + 1}", name, lines=[_month_label(month)]),
             Spacer(1, 10), callout(review.headline), Spacer(1, 4)]
    story += [P("What we did this month", "h2")] + tick_list(review.what_we_did)
    rows = metric_rows(this, last)
    if rows:
        data = [["", "This month", "Last month", "Change"]]
        for label, a, b, change, flag in rows:
            data.append([Paragraph(t(label), S["cellb"]), a, b,
                         Paragraph(f"<font color='{'#' + _status_color(flag).hexval()[2:]}'>{t(change)}</font>", S["cell"])])
        story.append(KeepTogether([P("Your numbers", "h2"),
                                   table(data, [2.6 * inch, 1.4 * inch, 1.4 * inch, 1.6 * inch])]))
    chart = _activity_chart(client_dir, month)
    if chart:
        story += [Spacer(1, 6), chart]
    goals = goal_rows(intake, this)
    if goals:
        story.append(KeepTogether([P("Progress toward your goals", "h2"),
                                   table([["Goal", "Started", "Now", "Target", "By", "Progress"]] + goals,
                                         [2.0 * inch, 0.9 * inch, 0.9 * inch, 0.9 * inch, 1.1 * inch, 1.2 * inch])]))
    story += [P("What the numbers say", "h2")] + bullets(review.results)
    if review.wins:
        story += [P("Wins", "h2")] + tick_list(review.wins)
    story += [KeepTogether([P("Next month", "h2")] + bullets(review.next_month))]
    if review.we_need_from_you:
        story += [KeepTogether([P("What we need from you", "h2")] + tick_list(review.we_need_from_you, done=False))]

    path = out_dir / f"{client_dir.name}_monthly_report_{month}.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=0.85 * inch, bottomMargin=0.8 * inch,
                            title=f"Monthly Report {_month_label(month)} - {name}", author="Five Legacy Solutions")
    page = lambda c, d: _page(c, d, name, False)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return path


def build_next_month_plan(client_dir: Path, month: str, review) -> Path:
    """FLS only: on track or not, adjustments, and next month's steps as a checklist."""
    from .monthly import months
    out_dir = Path("output") / client_dir.name / "monthly"
    intake = json.loads((client_dir / "intake.json").read_text())
    name = intake.get("business_name", client_dir.name)
    n = months(client_dir).index(month) + 1
    color = {"ahead": GREEN, "on track": GREEN, "behind": RED}[review.status]
    story = [dark_panel(f"Next month plan  |  internal", name,
                        lines=[f"After {_month_label(month)} (month {n}). Steps for month {n + 1}."]),
             Spacer(1, 10),
             callout(f"Status: {review.status.upper()}. {review.status_why}", color)]
    if review.adjustments:
        story += [P("Adjust the plan", "h2")] + bullets(review.adjustments)
    rows = [["", "Step", "Owner", "Done when"]]
    for k, st in enumerate(review.next_month_steps, 1):
        rows.append([Tick("", S["cell"], "box", GRAY, indent=0),
                     Paragraph(f"<b>{k}. {t(st.task)}</b><br/>{t(st.how)}", S["cell"]),
                     Paragraph(f"<b>{st.owner.upper()}</b>" if st.owner != "FLS" else "FLS", S["cell"]),
                     Paragraph(f"<font color='#15803D'>{t(st.done_when)}</font>", S["cell"])])
    story += [P("Next month's steps", "h2"), table(rows, [0.3 * inch, 3.6 * inch, 0.9 * inch, 2.2 * inch])]
    story += [P("Standing every month", "h2")] + tick_list(
        ["Weekly check-in and report", "Monthly numbers on FLS Intake at month end", "Monthly Report sent to the client"], done=False)
    if review.risks:
        story += [P("Risks to watch", "h2")] + bullets(review.risks)
    path = out_dir / f"{client_dir.name}_next_month_plan_{month}.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=0.85 * inch, bottomMargin=0.8 * inch,
                            title=f"Next Month Plan - {name}", author="Five Legacy Solutions")
    page = lambda c, d: _page(c, d, name, True)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return path


# ---------------------------------------------------------------- onboarding

def build_welcome_pack(client_dir: Path) -> Path | None:
    """Client-facing Welcome Pack: letter, how we work, first 30 days, access checklist, package."""
    out_dir = Path("output") / client_dir.name
    onb_file = ROOT / "data" / "onboarding.json"
    if not onb_file.exists() or not (out_dir / "4_strategy_brief.json").exists():
        return None
    onb = json.loads(onb_file.read_text())
    intake = json.loads((client_dir / "intake.json").read_text())
    brief = StrategyBrief.model_validate_json((out_dir / "4_strategy_brief.json").read_text())
    book = _load_playbook(out_dir)
    business = intake.get("business_name", client_dir.name)
    first = (intake.get("contact_name") or "").split(" ")[0] or "there"
    package = brief.recommended_package or ""
    fill = lambda s: s.replace("{name}", first).replace("{business}", business).replace("{package}", package)

    letter_style = ParagraphStyle("letter", parent=S["body"], fontSize=11, leading=16.5, spaceAfter=9)
    story = [Spacer(1, 1), PageBreak(), P("Welcome", "h1")]
    story += [Paragraph(t(fill(x))  , letter_style) for x in onb.get("welcome_letter", [])]
    story += [Paragraph(f"<b>{t(onb.get('signoff', 'The FLS team'))}</b>", letter_style), Spacer(1, 6)]
    phase1 = brief.phased_plan[0].work[:6] if brief.phased_plan else []
    story += [dark_panel("Your package", package, lines=[package_price(package)], ticks=phase1), Spacer(1, 4)]
    story += [P("How we'll work together", "h2")] + tick_list(onb.get("how_we_work", []))
    if book:
        story += [KeepTogether([P("Your first 30 days", "h2")] + tick_list(book.overview.first_30_days))]
    need = list(onb.get("access_checklist", []))
    if book:
        need += [x for x in book.overview.we_need_from_you
                 if not any(w in x.lower() for w in ("login", "access", "photo", "logo", "account"))]
    story += [KeepTogether([P("What we need from you", "h2"),
                            P("Send these before or at the kickoff call. The sooner we have them, the sooner things go live.", "small"),
                            Spacer(1, 3)] + tick_list(need, done=False))]

    cover = {"kicker": "Welcome aboard", "title": "Welcome to FLS", "client": business,
             "sub": f"{intake.get('industry', '')}  |  {intake.get('location', '')}",
             "date": date.today().strftime("%B %d, %Y"), "badge": ("Your package", package), "internal": False}
    path = out_dir / f"{client_dir.name}_welcome_pack.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=0.85 * inch, bottomMargin=0.8 * inch,
                            title=f"Welcome to FLS - {business}", author="Five Legacy Solutions")
    page = lambda c, d: _page(c, d, business, False, cover)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return path


# ---------------------------------------------------------------- service agreement

def agreement_ready(intake: dict) -> bool:
    """Make the agreement once the package and price are filled in on FLS Intake."""
    return bool(intake.get("package_agreed") and intake.get("agreed_price"))


def build_agreement(client_dir: Path) -> Path | None:
    """Prefilled Service Agreement with payment terms and signature lines (client-facing)."""
    f = ROOT / "data" / "agreement.json"
    intake = json.loads((client_dir / "intake.json").read_text())
    if not f.exists() or not agreement_ready(intake):
        return None
    ag = json.loads(f.read_text())
    out_dir = Path("output") / client_dir.name
    out_dir.mkdir(parents=True, exist_ok=True)
    business = intake.get("business_name", client_dir.name)
    legal = intake.get("legal_name") or business
    package = intake["package_agreed"]
    start_raw = intake.get("start_date") or ""
    try:
        from datetime import datetime
        start = datetime.strptime(start_raw, "%Y-%m-%d").strftime("%B %d, %Y") if start_raw else "the date both sides sign"
    except ValueError:
        start = start_raw
    addons = intake.get("addons_agreed") or []
    values = {"client": legal, "package": package, "price": intake["agreed_price"],
              "schedule": (intake.get("payment_schedule") or "as invoiced").strip().rstrip("."),
              "start": start, "term": ag.get("terms", {}).get(package, "as agreed"),
              "notice_days": ag.get("notice_days", 30), "approval_days": ag.get("approval_days", 3),
              "late_days": ag.get("late_days", 10), "governing_state": ag.get("governing_state", "Georgia")}
    fill = lambda s: re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), s)

    story = [dark_panel("Service agreement", legal,
                        lines=[f"with {ag.get('provider', 'Five Legacy Solutions')}", f"Prepared {date.today().strftime('%B %d, %Y')}"]),
             Spacer(1, 10)]
    lab = ParagraphStyle("lab", parent=S["cellb"], textColor=GRAY)
    rows = [["Client", legal + (f" (doing business as {business})" if legal != business else "")],
            ["Signer", ", ".join(x for x in (intake.get("signer_name"), intake.get("signer_title")) if x) or "-"],
            ["Billing email", intake.get("billing_email") or "-"],
            ["Package", package], ["Projects / add-ons", "; ".join(addons) if addons else "None"],
            ["Price", intake["agreed_price"]], ["Payment schedule", values["schedule"]],
            ["Start date", start], ["Term", values["term"]],
            ["Not included", "Ad spend and third-party software (paid by the client directly)"]]
    tbl = table([[Paragraph(t(a), lab), Paragraph(t(b), S["cellb"] if a in ("Package", "Price") else S["cell"])] for a, b in rows],
                [1.7 * inch, BODY_W - 1.7 * inch], header=False)
    story += [P("Summary of terms", "h2"), tbl, Spacer(1, 6)]
    num = ParagraphStyle("clause", parent=S["body"], fontSize=9.5, leading=13.5, spaceAfter=7)
    story.append(P("Agreement", "h2"))
    for i, c in enumerate(ag.get("clauses", []), 1):
        story.append(Paragraph(f"<b>{i}. {t(c['title'])}.</b> {t(fill(c['text']))}", num))

    # signatures
    line = "_" * 38
    sig = ParagraphStyle("sig", parent=S["body"], fontSize=9.5, leading=15)
    cell = lambda who, name, title: [Paragraph(f"<b>{t(who)}</b>", S["cellb"]), Spacer(1, 22),
                                     Paragraph(f"{line}<br/>Signature", sig), Spacer(1, 8),
                                     Paragraph(f"Name: {t(name) or line[:26]}<br/>Title: {t(title) or line[:26]}<br/>Date: {line[:26]}", sig)]
    sigs = Table([[cell(legal, intake.get("signer_name") or "", intake.get("signer_title") or ""),
                   cell(ag.get("provider", "Five Legacy Solutions L.L.C."), "", "")]],
                 colWidths=[BODY_W / 2] * 2)
    sigs.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story += [Spacer(1, 6), KeepTogether([P("Signatures", "h2"),
              P("Signing below means both sides agree to the terms above. Electronic signatures count.", "small"),
              Spacer(1, 4), sigs])]

    path = out_dir / f"{client_dir.name}_service_agreement.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=0.85 * inch, bottomMargin=0.8 * inch,
                            title=f"Service Agreement - {legal}", author="Five Legacy Solutions")
    page = lambda c, d: _page(c, d, legal, False)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return path
