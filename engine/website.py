"""Read a client's website and turn it into facts the engine can trust.

    python fls.py <client>                  # reads the site automatically (refreshes weekly)
    python fls.py <client> --refresh-site   # read it again now

What it does (no AI, just reading the pages like a browser would):
- Opens the home page plus up to 11 more pages on the same site, choosing the ones that
  matter most (services, pricing/packages, about, contact, FAQ, booking, privacy).
- Checks for the things the FLS Growth Audit asks about: click-to-call and email links,
  forms, booking and chat tools, prices, FAQ, privacy page, mobile setup, Google Analytics,
  Meta pixel, Tag Manager, schema markup, social profiles, title/description tags, sitemap.
- Saves it to clients/<client>/website.json: plain-language facts plus short page excerpts.

The audit scoring and every plan stage then read those facts as KNOWN (seen on the site),
so the engine stops guessing about things the website already shows: and stops recommending
things the client already has (like a package ladder with prices).
"""
from __future__ import annotations

import json
import re
import ssl
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) FLS-Growth-Audit/1.0"
MAX_PAGES = 12
REFRESH_DAYS = 7
PRIORITY = ["pricing", "price", "package", "plans", "service", "about", "contact", "faq", "book",
            "schedule", "appointment", "quote", "audit", "menu", "review", "testimonial", "privacy"]
SKIP = re.compile(r"\.(jpg|jpeg|png|gif|webp|svg|pdf|zip|mp4|mov|css|js|ico|xml)$|/wp-admin|/wp-login|/feed|/cart|/checkout|/my-account|#",
                  re.IGNORECASE)

BOOKING = {"Calendly": "calendly.com", "Acuity": "acuityscheduling", "Square Appointments": "squareup.com/appointments",
           "Setmore": "setmore", "Booksy": "booksy", "Vagaro": "vagaro", "LatePoint": "latepoint", "Jobber": "getjobber",
           "Housecall Pro": "housecallpro", "TidyCal": "tidycal", "YouCanBook.me": "youcanbook", "HubSpot meetings": "meetings.hubspot",
           "Mindbody": "mindbody", "OpenTable": "opentable", "Resy": "resy.com", "Fresha": "fresha", "GlossGenius": "glossgenius"}
CHAT = {"Tawk.to": "tawk.to", "Intercom": "intercom", "Drift": "drift.com", "Crisp": "crisp.chat", "LiveChat": "livechatinc",
        "Tidio": "tidio", "HubSpot chat": "js.hs-scripts", "Podium": "podium", "Facebook Messenger": "connect.facebook.net/en_US/sdk/xfbml.customerchat",
        "Birdeye": "birdeye", "GoHighLevel": "leadconnectorhq"}
SOCIAL = {"Instagram": "instagram.com", "Facebook": "facebook.com", "LinkedIn": "linkedin.com", "TikTok": "tiktok.com",
          "YouTube": "youtube.com", "X/Twitter": ("twitter.com", "x.com/"), "Google Maps / Business Profile": ("g.page", "maps.google", "goo.gl/maps", "google.com/maps"),
          "Yelp": "yelp.com", "Nextdoor": "nextdoor.com", "Pinterest": "pinterest.com"}


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.scripts, self.text, self.h1, self.jsonld = [], [], [], [], []
        self.title = ""
        self.meta = {}
        self.forms = 0
        self.inputs = 0
        self._skip = 0
        self._in = None
        self._buf = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
            if tag == "script":
                self.scripts.append(a.get("src") or "")
                if (a.get("type") or "").lower() == "application/ld+json":
                    self._in = "jsonld"
                    self._buf = []
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"].strip())
        elif tag == "form":
            self.forms += 1
        elif tag in ("input", "textarea", "select") and (a.get("type") or "") not in ("hidden", "submit"):
            self.inputs += 1
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key:
                self.meta[key] = a.get("content") or ""
        elif tag == "title":
            self._in = "title"
            self._buf = []
        elif tag == "h1":
            self._in = "h1"
            self._buf = []
        elif tag == "iframe" and a.get("src"):
            self.scripts.append(a["src"])
        elif tag in ("p", "div", "li", "br", "h2", "h3", "h4", "section", "tr"):
            self.text.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg"):
            self._skip = max(0, self._skip - 1)
            if tag == "script" and self._in == "jsonld":
                self.jsonld.append("".join(self._buf))
                self._in = None
        elif tag == "title" and self._in == "title":
            self.title = " ".join("".join(self._buf).split())
            self._in = None
        elif tag == "h1" and self._in == "h1":
            self.h1.append(" ".join("".join(self._buf).split()))
            self._in = None

    def handle_data(self, data):
        if self._in in ("title", "h1", "jsonld"):
            self._buf.append(data)
        if not self._skip:
            self.text.append(data)
        elif self._in != "jsonld":
            self.scripts.append(data[:4000])   # inline script text: tracking tags live here


def _fetch(url: str, timeout: int = 15) -> tuple[str, str]:
    """Return (final url, html). Raises on failure."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    try:   # Python from python.org on a Mac often has no certificates; certifi (installed with openai) does
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        if "html" not in (r.headers.get("Content-Type") or "html"):
            raise ValueError("not an HTML page")
        raw = r.read(3_000_000)
        charset = r.headers.get_content_charset() or "utf-8"
        return r.geturl(), raw.decode(charset, errors="replace")


def site_url(intake: dict) -> str | None:
    """Pull the first URL or domain out of the intake's website answer."""
    text = str(intake.get("website") or "")
    m = re.search(r"https?://[^\s,;()]+", text) or re.search(r"\b(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?:/[^\s,;()]*)?", text, re.I)
    if not m:
        return None
    url = m.group(0).rstrip(".")
    return url if url.startswith("http") else "https://" + url


def _rank(link: str) -> int:
    low = link.lower()
    for i, word in enumerate(PRIORITY):
        if word in low:
            return i
    return len(PRIORITY) + low.count("/")


def _clean_text(parts: list[str]) -> str:
    text = "".join(parts)
    lines = [" ".join(l.split()) for l in text.splitlines()]
    return "\n".join(l for l in lines if l)


def read(url: str, max_pages: int = MAX_PAGES) -> dict:
    final, html = _fetch(url)
    host = urllib.parse.urlparse(final).netloc.lower().removeprefix("www.")
    pages, queue, seen = [], [final], set()
    while queue and len(pages) < max_pages:
        u = queue.pop(0)
        key = u.split("#")[0].rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        try:
            got_url, body = (final, html) if not pages else _fetch(u)
        except Exception:
            continue
        p = _Page()
        try:
            p.feed(body)
        except Exception:
            continue
        pages.append({"url": got_url, "p": p, "html": body})
        if len(pages) == 1:   # links from the home page, most useful first
            internal = []
            for href in p.links:
                full = urllib.parse.urljoin(got_url, href)
                parsed = urllib.parse.urlparse(full)
                if parsed.scheme in ("http", "https") and parsed.netloc.lower().removeprefix("www.") == host \
                        and not SKIP.search(parsed.path or "/"):
                    internal.append(full.split("#")[0])
            queue += sorted(set(internal), key=_rank)
    return _summarize(final, host, pages)


def _summarize(url: str, host: str, pages: list[dict]) -> dict:
    allhtml = "\n".join(pg["html"] for pg in pages).lower()
    links = [l for pg in pages for l in pg["p"].links]
    llow = [l.lower() for l in links]
    tel = sorted({l.split(":", 1)[1].strip() for l in links if l.lower().startswith("tel:")})
    sms = any(l.startswith("sms:") for l in llow)
    mail = sorted({l.split(":", 1)[1].split("?")[0] for l in links if l.lower().startswith("mailto:")})
    forms = sum(pg["p"].forms for pg in pages)
    home = pages[0]["p"] if pages else None
    texts = {pg["url"]: _clean_text(pg["p"].text) for pg in pages}
    alltext = "\n".join(texts.values())

    booking = [n for n, k in BOOKING.items() if k in allhtml]
    chat = [n for n, k in CHAT.items() if k in allhtml]
    social = []
    for n, keys in SOCIAL.items():
        keys = keys if isinstance(keys, tuple) else (keys,)
        hit = next((l for l in links if any(k in l.lower() for k in keys)), None)
        if hit:
            social.append(f"{n} ({hit})")
    ga4 = sorted(set(re.findall(r"\bG-[A-Z0-9]{6,12}\b", "\n".join(pg["html"] for pg in pages))))
    gtm = "googletagmanager.com/gtm.js" in allhtml or "gtm-" in allhtml
    pixel = "fbq(" in allhtml or "connect.facebook.net/en_us/fbevents.js" in allhtml
    viewport = bool(home and "viewport" in home.meta)
    schema = sorted({t for pg in pages for blob in pg["p"].jsonld for t in re.findall(r'"@type"\s*:\s*"([^"]+)"', blob)})
    cms = next((n for n, k in (("WordPress", "wp-content"), ("Wix", "wix.com"), ("Squarespace", "squarespace"),
                               ("Shopify", "cdn.shopify"), ("GoDaddy Website Builder", "img1.wsimg"), ("Webflow", "webflow"),
                               ("Weebly", "weebly"), ("Duda", "dudaone")) if k in allhtml), "unknown")
    privacy = any("privacy" in l for l in llow)
    terms = any("terms" in l for l in llow)
    faq = bool(re.search(r"\bfaq\b|frequently asked", alltext, re.I))
    reviews_on_site = bool(re.search(r"testimonial|what (our )?(clients|customers) say|\breviews?\b|★|stars?\b", alltext, re.I))
    guarantee = bool(re.search(r"guarantee|warranty|money[- ]back|satisfaction", alltext, re.I))
    prices = []
    for line in alltext.splitlines():
        if re.search(r"\$\s?\d", line) and len(line) < 220:
            prices.append(line)
    prices = list(dict.fromkeys(prices))[:25]
    years = [int(y) for y in re.findall(r"(?:©|copyright)\s*(?:\d{4}\s*[-–]\s*)?(\d{4})", alltext, re.I)]
    title = home.title if home else ""
    desc = home.meta.get("description", "") if home else ""
    h1 = home.h1[0] if home and home.h1 else ""
    https = url.startswith("https://")

    try:
        _fetch(f"https://{host}/sitemap.xml", timeout=8)
        sitemap = True
    except Exception:
        try:
            _fetch(f"https://{host}/wp-sitemap.xml", timeout=8)
            sitemap = True
        except Exception:
            sitemap = False

    yes = lambda b: "yes" if b else "no"
    facts = [
        f"Website: {url} ({len(pages)} pages read), built on {cms}, {'secure (https)' if https else 'NOT secure (http)'}",
        f"Home page title: \"{title or '(none)'}\"; meta description: {'present' if desc else 'missing'}; main headline (H1): \"{h1 or '(none)'}\"",
        f"Mobile setup (viewport tag): {yes(viewport)}",
        f"Click-to-call phone links: {', '.join(tel) if tel else 'none found'}; click-to-text links: {yes(sms)}",
        f"Email links: {', '.join(mail) if mail else 'none found'}",
        f"Forms on the site: {forms}" + (" (contact/quote/audit forms)" if forms else ""),
        f"Online booking tool: {', '.join(booking) if booking else 'none found'}",
        f"Live chat / chatbot: {', '.join(chat) if chat else 'none found'}",
        f"Prices shown on the site: {'yes' if prices else 'none found'}",
        f"FAQ section or page: {yes(faq)}",
        f"Reviews or testimonials shown: {yes(reviews_on_site)}; guarantee or warranty language: {yes(guarantee)}",
        f"Privacy policy link: {yes(privacy)}; terms link: {yes(terms)}",
        f"Google Analytics 4: {', '.join(ga4) if ga4 else 'not found'}; Google Tag Manager: {yes(gtm)}; Meta pixel: {yes(pixel)}",
        f"Schema markup (structured data): {', '.join(schema) if schema else 'none found'}",
        f"Sitemap: {yes(sitemap)}",
        f"Social profiles linked: {'; '.join(social) if social else 'none found'}",
    ]
    if years:
        facts.append(f"Copyright year in footer: {max(years)}")
    pages_out = []
    for pg in pages:
        p = pg["p"]
        pages_out.append({"url": pg["url"], "title": p.title, "h1": p.h1[:2],
                          "excerpt": texts[pg["url"]][:1500]})
    return {"url": url, "read_on": datetime.now().strftime("%Y-%m-%d %H:%M"), "pages_read": len(pages),
            "facts": facts, "prices_seen": prices, "pages": pages_out}


# ---------------------------------------------------------------- cache + prompt text

def load(client_dir: Path) -> dict:
    f = client_dir / "website.json"
    try:
        return json.loads(f.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def refresh(client_dir: Path, force: bool = False) -> tuple[dict, str]:
    """Read the site when it's new, stale, the URL changed, or force. Returns (data, status line)."""
    intake = json.loads((client_dir / "intake.json").read_text())
    url = site_url(intake)
    old = load(client_dir)
    if not url:
        return old, "no website in the intake: skipped"
    norm = lambda u: (u or "").split("://")[-1].removeprefix("www.").rstrip("/").lower()
    fresh = bool(old) and norm(old.get("url")) == norm(url)
    if old and fresh and not force:
        try:
            age = datetime.now() - datetime.strptime(old["read_on"], "%Y-%m-%d %H:%M")
            if age < timedelta(days=REFRESH_DAYS):
                return old, f"using the read from {old['read_on']} (use --refresh-site to read it again)"
        except (KeyError, ValueError):
            pass
    try:
        data = read(url)
    except Exception as err:
        return old, f"couldn't open {url} ({type(err).__name__}); " + ("keeping the last read" if old else "skipped")
    (client_dir / "website.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return data, f"read {data['pages_read']} pages from {data['url']}"


def facts_hash(client_dir: Path) -> str:
    """Changes when what the site shows changes (not when it was read)."""
    d = load(client_dir)
    return json.dumps([d.get("facts", []), d.get("prices_seen", [])], sort_keys=True) if d else ""


def prompt_block(client_dir: Path, excerpts: int = 6000) -> str:
    """Website facts for the AI, marked as KNOWN evidence."""
    d = load(client_dir)
    if not d:
        return ""
    lines = [f"### Their website, read by FLS on {d.get('read_on')} (treat as KNOWN: this is what the live site shows)"]
    lines += [f"- {f}" for f in d.get("facts", [])]
    if d.get("prices_seen"):
        lines.append("Prices and offers as written on the site:")
        lines += [f"  - {p}" for p in d["prices_seen"][:15]]
    lines.append("Page excerpts:")
    budget = excerpts
    for pg in d.get("pages", []):
        chunk = pg.get("excerpt", "")[: max(0, min(900, budget))]
        if not chunk:
            break
        lines.append(f"[{pg['url']}] {pg.get('title', '')}\n{chunk}")
        budget -= len(chunk)
    lines.append("Use these as facts. Don't recommend building something the site already has; "
                 "recommend improving it if it's weak. Say 'the website shows...' rather than guessing.")
    return "\n".join(lines)
