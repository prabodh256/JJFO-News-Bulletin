"""
JJFO News Bulletin — Scraper v12
Fixes over v11:
  1. Portfolio articles now require company name in title (like competitors)
  2. Date filter rejects articles with unparseable dates (no more silent pass)
  3. relevance_score applied to portfolio articles too
  4. Fixed GRIP/Grip case mismatch in SEARCH_ALIAS
  5. Expanded SEARCH_ALIAS for noisy company names
  6. Fixed "microfinanse" typo
  7. Removed Right Health (duplicate of Wysa)
  8. Better search queries with "India" context for more companies
  9. NAME_VARIANTS for companies whose brand differs from search term
"""

import argparse
import csv
import os
import re
import json
import time
import email.utils
import logging
import smtplib
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, date, timedelta, timezone
from difflib import SequenceMatcher
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", handlers=[logging.StreamHandler()])
log = logging.getLogger(__name__)

BASE_DIR        = Path(__file__).parent
COMPANIES_CSV   = BASE_DIR / "companies.csv"
RECIPIENTS_CSV  = BASE_DIR / "recipients.csv"
COMPETITORS_CSV         = BASE_DIR / "competitors.csv"
COMPETITORS_PENDING_CSV = BASE_DIR / "competitors_pending.csv"
LAST_DISCOVERY   = BASE_DIR / ".last_competitor_discovery"
PREVIEW_HTML     = BASE_DIR / "digest_preview.html"
SENT_ARCHIVE_CSV = BASE_DIR / "sent_archive.csv"
ARCHIVE_FIELDS   = ["date", "company", "title", "link", "source"]

SMTP_HOST   = os.environ.get("SMTP_HOST",   "smtp.gmail.com")
SMTP_PORT   = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER   = os.environ.get("SMTP_USER",   "")
SMTP_PASS   = os.environ.get("SMTP_PASS",   "")
FROM_EMAIL  = os.environ.get("FROM_EMAIL",  SMTP_USER)

# ── SEARCH_ALIAS ──────────────────────────────────────────────────────────────
# Maps company name → Google News search term for better results
SEARCH_ALIAS = {
    "Orange Credit":    "Orange Retail Finance India",
    "Terra":            "Letsterra gaming India",
    "Grip":             "Gripinvest India",
    "GRIP":             "Gripinvest India",          # case variant
    "Rooter":           "Rooter.gg esports India",
    "White Owl":        "White Owl brewery India",
    "Sadhan":           "Sadhan microfinance India",
    "Arata":            "Arata personal care India",
    "WorkIndia":        "WorkIndia jobs platform",
    "NSEIndia":         "NSE India stock exchange",
    "PB Fintech":       "PB Fintech PolicyBazaar",
    "API Holdings":     "API Holdings PharmEasy",
    "PostCard":         "PostCard snacks India",
    "MindHouse":        "MindHouse wellness India",
    "Smaaash":          "Smaaash entertainment India",
    "Nysaa":            "Nysaa retail India",
    "August Jewellery": "Melorra jewellery India",
    "IndigoLearn":      "IndigoLearn CA CMA India",
    "Pico Express":     "Pico Express logistics India",
    "Ondoor Concepts":  "Ondoor grocery India",
    "GigForce":         "GigForce HR India",
    "Credflow":         "Credflow fintech India",
    "Asset Vantage":    "Asset Vantage wealthtech",
    "AssureKit":        "AssureKit insurtech India",
    "Doctalks":         "Doctalks healthtech India",
    "EpayLater":        "EpayLater BNPL India",
    "Grayquest":        "GrayQuest education finance India",
    "RainPlatform":     "Rain earned wage access India",
    "Custiv":           "Custiv manufacturing India",
    "DeepSync":         "DeepSync AI India",
    "Firecompass":      "FireCompass cybersecurity India",
    "Orbitt Space":     "Orbitt Space India",
    "Immunito AI":      "Immunito AI biotech India",
    "Infinite Analytics":"Infinite Analytics India",
    "Lavelle Networks": "Lavelle Networks SD-WAN India",
    "EPlane":           "EPlane Company eVTOL India",
    "AsliPundit":       "AsliPundit fantasy sports India",
    "Astro-Motors":     "Astro-Motors EV India",
    "I-Genetics":       "I-Genetics diagnostics India",
    "Zipsure":          "Zipsure insurance India",
    "Dr. Paws":         "Dr Paws pet care India",
    "PlayShifu":        "PlayShifu AR toys India",
    "Furlenco":         "Furlenco furniture rental India",
    "BombayPlay":       "BombayPlay gaming India",
    "Genius Learning":  "Genius Learning edtech India",
    "Stranger & Sons":  "Stranger and Sons gin India",
}

# ── NAME_VARIANTS ─────────────────────────────────────────────────────────────
# For name-in-title check: what strings count as "this company" in a headline
NAME_VARIANTS = {
    "API Holdings":     ["API Holdings", "PharmEasy"],
    "AU SFB":           ["AU SFB", "AU Small Finance Bank", "AU Bank", "AU"],
    "PB Fintech":       ["PB Fintech", "PolicyBazaar", "PaisaBazaar"],
    "August Jewellery": ["August Jewellery", "Melorra"],
    "NSEIndia":         ["NSEIndia", "NSE", "National Stock Exchange", "NSE India"],
    "Orange Credit":    ["Orange Credit", "Orange Retail Finance"],
    "Terra":            ["Terra", "Letsterra"],
    "GRIP":             ["GRIP", "Grip Invest", "Gripinvest"],
    "Grip":             ["Grip", "Grip Invest", "Gripinvest"],
    "Rooter":           ["Rooter", "Rooter.gg"],
    "White Owl":        ["White Owl"],
    "Right Health":     ["Right Health", "Wysa"],
    "RainPlatform":     ["RainPlatform", "Rain"],
    "EPlane":           ["EPlane", "ePlane", "EPlane Company"],
    "Ondoor Concepts":  ["Ondoor Concepts", "Ondoor"],
    "Dr. Paws":         ["Dr. Paws", "Dr Paws"],
    "Stranger & Sons":  ["Stranger & Sons", "Stranger and Sons"],
}

for _company, _alias in SEARCH_ALIAS.items():
    _variants = NAME_VARIANTS.setdefault(_company, [_company])
    if _company not in _variants:
        _variants.insert(0, _company)
    if _alias not in _variants:
        _variants.append(_alias)

# ── AMBIGUOUS_NAMES ───────────────────────────────────────────────────────────
AMBIGUOUS_NAMES = {
    "Terra", "Grip", "GRIP", "Clear", "Roots", "Leaf", "Wave", "Arc",
    "Nova", "Bolt", "Flux", "Sage", "Peak", "Bloom", "Rise",
    "Volt", "Core", "Axon", "Base", "Edge", "Hive",
}

# ── GARBAGE patterns ──────────────────────────────────────────────────────────
GARBAGE_PATTERNS = [
    r"valuation shifts? signal", r"moving average", r"price target",
    r"open interest surge", r"analyst (upgrade|downgrade|initiat)",
    r"(buy|sell|hold) rat(ing|ed)", r"is rated (hold|buy|sell)",
    r"zacks (industry|rank|rating)", r"(bullish|bearish) signal",
    r"(technical|momentum) signal",
    r"sells? \\$[\\d,]+ in (shares|stock)",
    r"(buys?|acquires?) \\$[\\d,]+ in (shares|stock)",
    r"stock (drops?|surges?|slides?|rallies?) \\d",
    r"(short interest|short seller)",
    r"\\bIPO\\b.*\\bvaluation\\b",
    r"hides? from (iranian|missile)", r"dollar tree", r"amazon\\.com",
    r"walmart", r"minimalist.*apartment", r"minimalist.*decor",
    r"clear (lens|glasses|eyeglasses|frame)", r"pet probiotics market",
    r"herb oil market", r"yoga industry", r"wellness stipend",
    r"sligo bridge", r"iron ore export",
    r"hedge fund returns? .{0,10}hfr", r"private banking reporting",
    r"shadow banking entit", r"eba consults", r"meituan", r"baemin",
    r"hisense.*tv", r"quantum dot.*tv", r"semiconductor design market",
    r"wit studio.*ai", r"generative ai.*semiconductor",
    r"musicians.{0,20}mental health", r"noah levine.*protocol",
    r"brandpoint platform", r"ess engages mz group",
    r"gst summons", r"caclubindia", r"videography.*advocate",
    r"\\b(malaysia|sarawak|hong kong|china|germany|vzb|latin america)\\b.{0,40}(fund|insurtech|invest)",
    r"mpf equity fund", r"spac merger.*terra quantum",
    # v12 additions
    r"share price (today|target|forecast)",
    r"(52.week|all.time) (high|low)",
    r"market cap (rises?|falls?|drops?)",
    r"dividend (yield|payout|announced)",
    r"quarterly results?.{0,20}(beat|miss|exceed)",
    r"sensex.*nifty.*(open|close|surge|fall)",
    r"nifty.*sensex.*(open|close|surge|fall)",
    r"stock market.*(open|close|today)",
    r"(intraday|swing) trading tip",
]
GARBAGE_RE = re.compile("|".join(GARBAGE_PATTERNS), re.IGNORECASE)

# ── India relevance ───────────────────────────────────────────────────────────
INDIA_TERMS   = re.compile(r"\\b(india[n]?|bengaluru|mumbai|delhi|hyderabad|pune|chennai|startup|rs\\b|crore|lakh|inr|sebi|nse|bse)\\b", re.IGNORECASE)
STARTUP_TERMS = re.compile(r"\\b(raises?|funding|round|seed|series [a-e]|ipo|acqui|merger|launch|expand|partner)\\b", re.IGNORECASE)
FOREIGN_CITY  = re.compile(r"\\b(new york|london|beijing|shanghai|seoul|tokyo|paris|berlin|singapore|dubai|riyadh|hong kong|malaysia|vietnam(?! +(invest|mou|maharashtra)))\\b", re.IGNORECASE)

def relevance_score(title: str) -> int:
    score = 0
    score += 2 if INDIA_TERMS.search(title) else 0
    score += 1 if STARTUP_TERMS.search(title) else 0
    score -= 2 if FOREIGN_CITY.search(title) else 0
    return score

# ── Fuzzy deduplication ───────────────────────────────────────────────────────
def is_duplicate(title: str, seen: list[str], threshold: float = 0.82) -> bool:
    t = title.lower().strip()
    for s in seen:
        if SequenceMatcher(None, t, s).ratio() > threshold:
            return True
    seen.append(t)
    return False

# ── Company name in title check ───────────────────────────────────────────────
def name_in_title(title: str, variants: list[str]) -> bool:
    """Match any variant as a whole word; all-caps variants are case-sensitive."""
    for v in variants:
        flags = 0 if v.isupper() else re.IGNORECASE
        pattern = rf"(?<!\w){re.escape(v)}(?!\w)"
        if re.search(pattern, title, flags):
            return True
    return False

def company_name_in_title(title: str, company_name: str) -> bool:
    """Check if company name (or any known variant) appears in the title."""
    variants = NAME_VARIANTS.get(company_name, [company_name])
    return name_in_title(title, variants)

# ── Google News RSS fetch ─────────────────────────────────────────────────────
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; JJFOBot/1.0)"}

def fetch_gnews_rss(query: str, max_results: int = 10) -> list[dict]:
    encoded = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={encoded}&hl=en-IN&gl=IN&ceid=IN:en"
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=15) as resp:
            xml_data = resp.read()
        root = ET.fromstring(xml_data)
        cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
        items = []
        for item in root.findall(".//item")[:max_results]:
            title   = (item.findtext("title") or "").strip()
            link    = (item.findtext("link")  or "").strip()
            source  = (item.findtext("source") or "").strip()
            pubdate = (item.findtext("pubDate") or "").strip()
            if not title:
                continue
            # v12 FIX: Reject articles with missing/unparseable dates
            if not pubdate:
                log.debug(f"  Skipping (no date): {title[:60]}")
                continue
            try:
                pub_dt = email.utils.parsedate_to_datetime(pubdate)
                if pub_dt < cutoff:
                    continue
            except Exception:
                log.debug(f"  Skipping (bad date): {title[:60]}")
                continue  # v12: skip instead of pass-through
            items.append({"title": title, "link": link,
                           "source": source, "pubdate": pubdate})
        return items
    except Exception as e:
        log.warning(f"RSS fetch failed for '{query}': {e}")
        return []

# ── Load CSVs ─────────────────────────────────────────────────────────────────
def load_companies() -> list[dict]:
    companies = []
    with open(COMPANIES_CSV, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            name = row.get("company_name", row.get("name", "")).strip()
            sector = row.get("sector", "").strip()
            if not name:
                continue
            # v12: Skip Right Health (duplicate of Wysa)
            if name == "Right Health":
                continue
            search = SEARCH_ALIAS.get(name, name)
            if name in AMBIGUOUS_NAMES and "India" not in search:
                search += " India startup"
            companies.append({"name": name, "sector": sector, "search": search})
    return companies

def load_competitors() -> list[dict]:
    if not COMPETITORS_CSV.exists():
        return []
    competitors = []
    with open(COMPETITORS_CSV, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            pc  = row.get("portfolio_company", "").strip()
            comp = row.get("competitor", "").strip()
            sec  = row.get("sector", "").strip()
            if pc and comp:
                competitors.append({"portfolio": pc, "competitor": comp, "sector": sec})
    return competitors

def load_recipients() -> list[str]:
    emails = []
    with open(RECIPIENTS_CSV, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            e = row.get("email", "").strip()
            if e:
                emails.append(e)
    return emails

# ── Article filtering ─────────────────────────────────────────────────────────
def is_garbage(title: str) -> bool:
    return bool(GARBAGE_RE.search(title))

def filter_articles(articles: list[dict], company_name: str,
                    seen_titles: list[str]) -> list[dict]:
    """v12: Apply garbage filter + name-in-title + relevance score + dedup."""
    out = []
    for a in articles:
        t = a["title"]
        if is_garbage(t):
            log.debug(f"  GARBAGE: {t[:60]}")
            continue
        # v12 FIX: company name must appear in title
        if not company_name_in_title(t, company_name):
            log.debug(f"  NO-NAME: {t[:60]}")
            continue
        # v12 FIX: apply relevance score to portfolio articles too
        score = relevance_score(t)
        if score < -1:
            log.debug(f"  LOW-REL: {t[:60]} (score={score})")
            continue
        if is_duplicate(t, seen_titles):
            continue
        out.append(a)
    return out

def competitor_name_in_title(title: str, competitor: str) -> bool:
    return name_in_title(title, [competitor])

# ── Monthly competitor discovery (unchanged from v11) ─────────────────────────
def should_run_discovery() -> bool:
    if not LAST_DISCOVERY.exists():
        return True
    try:
        last = date.fromisoformat(LAST_DISCOVERY.read_text().strip())
        today = date.today()
        return (today.year, today.month) != (last.year, last.month)
    except Exception:
        return True

DISCOVERY_SECTORS = [
    "HR Tech India startup", "InsurTech India startup",
    "HealthTech India startup", "EV Mobility India startup",
    "Quick Commerce India startup", "SpaceTech India startup",
    "Digital Lending India startup", "FinTech India startup",
    "EdTech India startup", "AgriTech India startup",
    "Logistics India startup", "GreenTech India startup",
    "B2B SaaS India startup", "Gaming India startup",
    "Mental Health India startup",
]

COMPANY_IN_HEADLINE_RE = re.compile(
    r"^([A-Z][A-Za-z0-9]+([ \\-][A-Za-z0-9]+){0,3})\\s+(raises?|secures?|closes?|bags?|gets?|lands?|announces?)",
    re.MULTILINE
)

def discover_competitors(existing_competitors, portfolio_names):
    log.info("Running monthly competitor discovery...")
    existing_set = {c["competitor"].lower() for c in existing_competitors}
    if COMPETITORS_PENDING_CSV.exists():
        with open(COMPETITORS_PENDING_CSV, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                comp = (row.get("competitor") or "").strip().lower()
                if comp:
                    existing_set.add(comp)
    new_rows = []
    seen_new = set()
    for sector_query in DISCOVERY_SECTORS:
        articles = fetch_gnews_rss(sector_query, max_results=20)
        time.sleep(1)
        for a in articles:
            title = a["title"]
            if is_garbage(title):
                continue
            m = COMPANY_IN_HEADLINE_RE.match(title)
            if not m:
                continue
            candidate = m.group(1).strip()
            if candidate.lower() in {p.lower() for p in portfolio_names}:
                continue
            if candidate.lower() in existing_set:
                continue
            if candidate.lower() in seen_new:
                continue
            if candidate.lower() in {"india", "the", "a", "an", "startup", "company"}:
                continue
            sector = sector_query.replace(" India startup", "").replace(" India", "")
            new_rows.append({
                "portfolio_company": "", "competitor": candidate,
                "sector": sector, "headline": title, "link": a["link"],
                "discovered_on": str(date.today()),
            })
            seen_new.add(candidate.lower())
            log.info(f"  New competitor candidate: {candidate} ({sector})")
    return new_rows

def save_new_competitors(new_rows):
    if not new_rows:
        return
    write_header = not COMPETITORS_PENDING_CSV.exists() or COMPETITORS_PENDING_CSV.stat().st_size == 0
    fieldnames = ["portfolio_company", "competitor", "sector", "headline", "link", "discovered_on"]
    with open(COMPETITORS_PENDING_CSV, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if write_header:
            writer.writeheader()
        for row in new_rows:
            writer.writerow(row)
    log.info(f"Appended {len(new_rows)} new competitor candidates to {COMPETITORS_PENDING_CSV.name}")

def mark_discovery_done():
    LAST_DISCOVERY.write_text(str(date.today()))

# ── Scrape portfolio news ─────────────────────────────────────────────────────
def scrape_portfolio(companies):
    seen_titles = []
    sector_articles = {}
    for co in companies:
        log.info(f"  Fetching: {co['name']} ({co['sector']})")
        articles = fetch_gnews_rss(co["search"], max_results=12)  # v12: increased from 8
        articles = filter_articles(articles, co["name"], seen_titles)
        if not articles:
            continue
        sec = co["sector"] or "General"
        if sec not in sector_articles:
            sector_articles[sec] = []
        for a in articles:
            a["company"] = co["name"]
            sector_articles[sec].append(a)
        time.sleep(0.5)
    return sector_articles

# ── Scrape competitor news ───────────────────────────────────────────────────
def scrape_competitors(competitors):
    seen_titles = []
    results = []
    for comp in competitors:
        name = comp["competitor"]
        search = SEARCH_ALIAS.get(name, name)
        if name in AMBIGUOUS_NAMES and "India" not in search:
            search += " India"
        log.info(f"  Competitor: {name} (vs {comp['portfolio']})")
        articles = fetch_gnews_rss(search, max_results=6)
        for a in articles:
            t = a["title"]
            if is_garbage(t):
                continue
            if not competitor_name_in_title(t, name):
                continue
            if is_duplicate(t, seen_titles):
                continue
            score = relevance_score(t)
            if score < -1:
                continue
            results.append({
                "portfolio": comp["portfolio"], "competitor": name,
                "sector": comp["sector"], "title": t,
                "link": a["link"], "source": a["source"],
            })
        time.sleep(0.5)
    return results

# ── Email rendering ───────────────────────────────────────────────────────────
def render_html(portfolio_sections, competitor_articles, today):
    def article_html(a):
        title = a.get("title", "")
        link  = a.get("link",  "#")
        src   = a.get("source", "")
        co    = a.get("company", "")
        src_str = f" <span style='color:#888;font-size:12px;'>— {src}</span>" if src else ""
        co_str  = f"<span style='background:#e8f4fd;color:#1a73e8;padding:1px 6px;border-radius:3px;font-size:11px;margin-right:6px;'>{co}</span>" if co else ""
        return (
            f"<div style='padding:8px 0;border-bottom:1px solid #f0f0f0;'>"
            f"{co_str}<a href='{link}' style='color:#1a1a1a;text-decoration:none;font-size:14px;'>{title}</a>"
            f"{src_str}</div>"
        )

    portfolio_html = ""
    for sector, articles in sorted(portfolio_sections.items()):
        portfolio_html += (
            f"<h3 style='color:#1a73e8;margin:20px 0 8px;border-left:4px solid #1a73e8;"
            f"padding-left:10px;'>{sector}</h3>"
        )
        for a in articles:
            portfolio_html += article_html(a)

    comp_by_portfolio = {}
    for a in competitor_articles:
        key = f"{a['competitor']} ← {a['portfolio']}"
        comp_by_portfolio.setdefault(key, []).append(a)

    competitor_html = ""
    for key, arts in sorted(comp_by_portfolio.items()):
        competitor_html += (
            f"<div style='margin:12px 0 4px;font-weight:bold;color:#c0392b;font-size:13px;'>"
            f"{key}</div>"
        )
        for a in arts:
            competitor_html += article_html(a)

    total_portfolio = sum(len(v) for v in portfolio_sections.values())
    total_comp = len(competitor_articles)

    return f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"></head>
<body style="font-family:Arial,sans-serif;max-width:800px;margin:0 auto;color:#1a1a1a;padding:20px;">
<div style="background:linear-gradient(135deg,#1a1a2e,#16213e);color:white;padding:24px;border-radius:8px;margin-bottom:24px;">
  <h1 style="margin:0;font-size:24px;">JJFO News Bulletin</h1>
  <p style="margin:4px 0 0;opacity:0.8;">{today} · {total_portfolio} portfolio articles · {total_comp} competitor signals</p>
</div>
<h2 style="border-bottom:2px solid #1a73e8;padding-bottom:6px;">PORTFOLIO NEWS</h2>
{portfolio_html if portfolio_html else "<p style='color:#888;'>No portfolio news today.</p>"}
<h2 style="border-bottom:2px solid #c0392b;padding-bottom:6px;margin-top:32px;">COMPETITOR INTELLIGENCE</h2>
{competitor_html if competitor_html else "<p style='color:#888;'>No competitor news today.</p>"}
<div style="margin-top:32px;padding:12px;background:#f9f9f9;border-radius:6px;font-size:12px;color:#888;">
  Generated by JJFO Scraper v12 · {today}
</div>
</body></html>"""

# ── Send email ────────────────────────────────────────────────────────────────
def send_email(html_body, recipients, today):
    if not SMTP_USER or not SMTP_PASS:
        log.error("SMTP credentials not set. Skipping email.")
        return
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"JJFO News Bulletin — {today}"
    msg["From"]    = FROM_EMAIL
    msg["To"]      = ", ".join(recipients)
    msg.attach(MIMEText(html_body, "html"))
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASS)
            server.sendmail(FROM_EMAIL, recipients, msg.as_string())
        log.info(f"Email sent to {len(recipients)} recipient(s)")
    except Exception as e:
        log.error(f"Email send failed: {e}")
        raise

# ── Sent archive (cross-run deduplication) ─────────────────────────────────────
def load_sent_archive() -> tuple[set[str], list[str]]:
    if not SENT_ARCHIVE_CSV.exists():
        return set(), []
    links: set[str] = set()
    titles: list[str] = []
    with open(SENT_ARCHIVE_CSV, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            link = (row.get("link") or "").strip()
            title = (row.get("title") or "").strip().lower()
            if link:
                links.add(link)
            if title:
                titles.append(title)
    return links, titles

def is_archived(title: str, link: str, archived_links: set[str],
                archived_titles: list[str], threshold: float = 0.82) -> bool:
    clean_link = (link or "").strip()
    if clean_link and clean_link in archived_links:
        return True
    t = (title or "").lower().strip()
    for s in archived_titles:
        if SequenceMatcher(None, t, s).ratio() > threshold:
            return True
    return False

def filter_against_archive(portfolio_sections: dict, competitor_articles: list[dict],
                           archived_links: set[str], archived_titles: list[str],
                           today_iso: str) -> tuple[dict, list[dict], list[dict]]:
    new_rows: list[dict] = []

    filtered_portfolio: dict = {}
    for sec, articles in portfolio_sections.items():
        kept = []
        for a in articles:
            if is_archived(a["title"], a["link"], archived_links, archived_titles):
                continue
            kept.append(a)
            clean_link = a["link"].strip()
            if clean_link:
                archived_links.add(clean_link)
            archived_titles.append(a["title"].lower().strip())
            new_rows.append({
                "date": today_iso,
                "company": a["company"],
                "title": a["title"],
                "link": clean_link,
                "source": a["source"],
            })
        if kept:
            filtered_portfolio[sec] = kept

    filtered_competitors: list[dict] = []
    for a in competitor_articles:
        if is_archived(a["title"], a["link"], archived_links, archived_titles):
            continue
        filtered_competitors.append(a)
        clean_link = a["link"].strip()
        if clean_link:
            archived_links.add(clean_link)
        archived_titles.append(a["title"].lower().strip())
        new_rows.append({
            "date": today_iso,
            "company": a["competitor"],
            "title": a["title"],
            "link": clean_link,
            "source": a["source"],
        })

    return filtered_portfolio, filtered_competitors, new_rows

def append_sent_archive(rows: list[dict]) -> None:
    if not rows:
        return
    write_header = not SENT_ARCHIVE_CSV.exists() or SENT_ARCHIVE_CSV.stat().st_size == 0
    with open(SENT_ARCHIVE_CSV, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=ARCHIVE_FIELDS)
        if write_header:
            writer.writeheader()
        writer.writerows(rows)
    log.info(f"Appended {len(rows)} article(s) to {SENT_ARCHIVE_CSV.name}")

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="JJFO News Bulletin Scraper")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Save digest to digest_preview.html instead of sending email",
    )
    args = parser.parse_args()

    today_str = datetime.now().strftime("%B %d, %Y")
    log.info(f"=== JJFO Scraper v12 — {today_str} ===")
    companies    = load_companies()
    competitors  = load_competitors()
    recipients   = load_recipients()
    portfolio_names = {c["name"] for c in companies}
    log.info(f"Portfolio: {len(companies)} | Competitors: {len(competitors)} | Recipients: {len(recipients)}")

    if should_run_discovery():
        new_comps = discover_competitors(competitors, portfolio_names)
        if new_comps:
            save_new_competitors(new_comps)
        mark_discovery_done()
    else:
        log.info("Competitor discovery already ran this month — skipping.")

    log.info("--- Scraping portfolio companies ---")
    portfolio_sections = scrape_portfolio(companies)
    log.info("--- Scraping competitors ---")
    competitor_articles = scrape_competitors(competitors)

    archived_links, archived_titles = load_sent_archive()
    today_iso = str(date.today())
    portfolio_sections, competitor_articles, new_archive_rows = filter_against_archive(
        portfolio_sections, competitor_articles, archived_links, archived_titles, today_iso
    )
    log.info(f"Portfolio articles (after archive): {sum(len(v) for v in portfolio_sections.values())}")
    log.info(f"Competitor articles (after archive): {len(competitor_articles)}")

    html = render_html(portfolio_sections, competitor_articles, today_str)
    if args.dry_run:
        PREVIEW_HTML.write_text(html, encoding="utf-8")
        log.info(f"Dry run — saved preview to {PREVIEW_HTML}")
    else:
        send_email(html, recipients, today_str)
    append_sent_archive(new_archive_rows)
    log.info("=== Done ===")

if __name__ == "__main__":
    main()
