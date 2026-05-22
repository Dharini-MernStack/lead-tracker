"""
Autonomous Lead Scraper — "Digital Dharini"
Runs in background. Scrapes healthcare startup leads from multiple sources.
Populates the DB. Schedules follow-ups automatically.
Sends macOS notifications.

Sources that actually work without API keys:
1. Google News RSS feeds (no blocking)
2. Hacker News "Show HN" health posts
3. Reddit JSON API (public, no auth)
4. GitHub trending health/medical repos → find the founders
5. DuckDuckGo search (doesn't block like Google)
6. YC Company directory API
"""

import sqlite3
import os
import re
import json
import time
import random
import hashlib
import threading
import logging
import subprocess
from datetime import datetime, timedelta
from urllib.parse import quote_plus, urlparse

import requests
from bs4 import BeautifulSoup

# Use /data for persistent disk on Render, local dir otherwise
if os.path.isdir("/data"):
    DB_PATH = "/data/leads.db"
else:
    DB_PATH = os.path.join(os.path.dirname(__file__), "leads.db")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [AutoDharini] %(message)s",
    datefmt="%H:%M:%S"
)
log = logging.getLogger("scraper")

USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
]

def get_headers():
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

def polite_sleep(lo=2, hi=5):
    time.sleep(random.uniform(lo, hi))

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def fingerprint(name, company):
    raw = f"{name.lower().strip()}|{company.lower().strip()}"
    return hashlib.md5(raw.encode()).hexdigest()

# Junk company names to filter out
JUNK_NAMES = {
    "app", "apps", "github", "go", "i", "the", "using", "my", "a", "an",
    "discord", "techcrunch", "producthunt", "reddit", "google", "amazon",
    "microsoft", "apple", "meta", "linkedin", "twitter", "facebook",
    "chess-notation", "playground", "emergingrepos", "donatetab",
}

def insert_lead(conn, d):
    """Insert a scraped lead if not duplicate. Returns True if inserted."""
    name = d.get("name", "").strip()
    company = d.get("company", "").strip()
    if not name or not company:
        return False

    # Filter out junk company names
    if company.lower().strip() in JUNK_NAMES:
        return False
    if len(company) < 3:
        return False

    fp = fingerprint(name, company)
    if conn.execute("SELECT id FROM leads WHERE fingerprint=?", (fp,)).fetchone():
        return False

    today = datetime.now().strftime("%Y-%m-%d")
    followup = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")

    try:
        conn.execute("""
            INSERT INTO leads (
                name, company, role, email, linkedin, website, location,
                funding_stage, domain, source, status, priority, notes,
                pitch_angle, estimated_value, next_followup, fingerprint,
                scraped, scrape_source, scrape_date
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)
        """, (
            name, company,
            d.get("role", ""), d.get("email", ""),
            d.get("linkedin", ""), d.get("website", ""),
            d.get("location", "US"), d.get("funding_stage", "Unknown"),
            d.get("domain", "Healthcare"), d.get("source", "Auto-Scraper"),
            "Scraped", d.get("priority", "Medium"),
            d.get("notes", ""), d.get("pitch_angle", ""),
            d.get("estimated_value", ""), followup, fp,
            d.get("scrape_source", "unknown"), today
        ))
        conn.commit()
        log.info(f"  ✅ NEW: {company} ({d.get('source','?')})")
        return True
    except Exception as e:
        log.error(f"  Insert error: {e}")
        return False


def guess_location(text):
    t = text.lower()
    if any(w in t for w in ["uae", "dubai", "abu dhabi", "emirates"]):
        return "UAE"
    if any(w in t for w in ["saudi", "riyadh", "ksa", "jeddah"]):
        return "Saudi Arabia"
    if any(w in t for w in [" uk ", "london", "britain", "england"]):
        return "UK"
    if any(w in t for w in ["canada", "toronto", "vancouver"]):
        return "Canada"
    if any(w in t for w in ["india", "bangalore", "mumbai", "delhi", "chennai"]):
        return "India"
    return "US"

def guess_funding(text):
    t = text.lower()
    if "series c" in t or "series d" in t:
        return "Series C+"
    if "series b" in t:
        return "Series B"
    if "series a" in t:
        return "Series A"
    if "seed" in t or "pre-seed" in t:
        return "Seed"
    return "Unknown"


# ============================================================
# SOURCE 1: Google News RSS (no blocking, public feeds)
# ============================================================
def scrape_google_news_rss():
    log.info("📰 Scraping Google News RSS...")
    count = 0
    conn = get_db()

    queries = [
        "healthcare startup funding",
        "digital health startup raises",
        "telehealth startup seed round",
        "health tech startup series A",
        "AI healthcare startup funding",
        "fertility clinic startup",
        "mental health platform raises",
        "patient engagement startup funding",
        "healthcare AI company raises",
        "remote patient monitoring startup",
    ]

    for q in queries:
        try:
            url = f"https://news.google.com/rss/search?q={quote_plus(q)}&hl=en-US&gl=US&ceid=US:en"
            resp = requests.get(url, headers=get_headers(), timeout=15)
            if resp.status_code != 200:
                continue

            soup = BeautifulSoup(resp.text, "xml")
            items = soup.find_all("item")

            for item in items[:8]:
                title = item.find("title")
                desc = item.find("description")
                link = item.find("link")

                title_text = title.get_text(strip=True) if title else ""
                desc_text = desc.get_text(strip=True) if desc else ""
                link_text = link.get_text(strip=True) if link else ""

                # Extract company from funding news patterns
                combined = f"{title_text} {desc_text}"

                patterns = [
                    r"([A-Z][A-Za-z0-9\.\-\s]{2,30}?)\s+(?:raises?|secures?|closes?|lands?|bags?|nets?|gets?)\s+\$?([\d.]+)\s*[MmBb]",
                    r"([A-Z][A-Za-z0-9\.\-\s]{2,30}?)\s+(?:announces?|completes?)\s+(?:seed|Series|funding|round)",
                    r"([A-Z][A-Za-z0-9\.\-\s]{2,30}?),?\s+(?:a|an)\s+(?:health|medical|digital health|telehealth|healthcare)",
                ]

                company = None
                for p in patterns:
                    m = re.search(p, combined)
                    if m:
                        company = m.group(1).strip()
                        break

                if not company or len(company) < 3:
                    continue

                skip = ["The", "This", "How", "Why", "What", "Top", "Best", "New", "Read",
                        "Google", "Amazon", "Microsoft", "Apple", "Meta", "Reuters", "Bloomberg"]
                if company.split()[0] in skip:
                    continue

                value_m = re.search(r"\$([\d.]+)\s*[Mm]", combined)
                est_val = f"Raised ${value_m.group(1)}M" if value_m else ""

                lead = {
                    "name": "Founder (look up on LinkedIn)",
                    "company": company,
                    "role": "Founder/CEO",
                    "website": link_text if link_text.startswith("http") else "",
                    "location": guess_location(combined),
                    "funding_stage": guess_funding(combined),
                    "domain": "Healthcare",
                    "source": "Google News",
                    "priority": "High",
                    "notes": f"📰 {title_text[:250]}",
                    "pitch_angle": f"Recently funded healthcare startup. Lead with Fertilia case study — 109 consultations from AI content in 5 weeks.",
                    "estimated_value": est_val,
                    "scrape_source": "google_news_rss",
                }
                if insert_lead(conn, lead):
                    count += 1

            polite_sleep()
        except Exception as e:
            log.error(f"  RSS error for '{q}': {e}")

    conn.close()
    log.info(f"  Google News RSS: {count} new leads")
    return count


# ============================================================
# SOURCE 2: Hacker News — health/medical Show HN posts
# ============================================================
def scrape_hackernews():
    log.info("🟧 Scraping Hacker News...")
    count = 0
    conn = get_db()

    try:
        # Search HN Algolia API — totally public, no auth needed
        searches = ["health startup", "healthcare AI", "telehealth", "digital health", "medical AI", "patient"]
        for term in searches:
            url = f"https://hn.algolia.com/api/v1/search?query={quote_plus(term)}&tags=show_hn&hitsPerPage=10"
            resp = requests.get(url, timeout=15)
            if resp.status_code != 200:
                continue

            data = resp.json()
            for hit in data.get("hits", []):
                title = hit.get("title", "")
                hn_url = hit.get("url", "")
                author = hit.get("author", "")
                story_text = hit.get("story_text", "") or ""

                if not title:
                    continue

                # Try to get company name from title (Show HN: CompanyName - description)
                show_match = re.match(r"Show HN:\s*(.+?)[\s–\-—]+(.+)", title)
                if show_match:
                    company = show_match.group(1).strip()
                    desc = show_match.group(2).strip()
                else:
                    company = title[:40]
                    desc = ""

                # Get domain from URL
                if hn_url:
                    parsed = urlparse(hn_url)
                    domain_guess = parsed.netloc.replace("www.", "").split(".")[0].title()
                    if len(domain_guess) > 2:
                        company = domain_guess

                lead = {
                    "name": author if author else "Founder (look up)",
                    "company": company,
                    "role": "Founder/Builder",
                    "website": hn_url,
                    "location": "US",
                    "funding_stage": "Unknown",
                    "domain": "Healthcare",
                    "source": "Hacker News",
                    "priority": "Medium",
                    "notes": f"🟧 HN Show: {title}\n\n{desc[:200]}\n\nHN user: {author}",
                    "pitch_angle": "Builder sharing on HN — technical founder, likely needs help scaling. Offer 72-hour prototype.",
                    "scrape_source": "hackernews",
                }
                if insert_lead(conn, lead):
                    count += 1

            polite_sleep(1, 3)

    except Exception as e:
        log.error(f"  HN error: {e}")

    conn.close()
    log.info(f"  Hacker News: {count} new leads")
    return count


# ============================================================
# SOURCE 3: Reddit — healthcare startup discussions
# ============================================================
def scrape_reddit():
    log.info("🔴 Scraping Reddit...")
    count = 0
    conn = get_db()

    subreddits_queries = [
        ("healthIT", "startup"),
        ("startups", "healthcare"),
        ("startups", "health+AI"),
        ("EntrepreneurRideAlong", "health"),
        ("SaaS", "healthcare"),
        ("artificial", "healthcare"),
    ]

    for sub, query in subreddits_queries:
        try:
            url = f"https://www.reddit.com/r/{sub}/search.json?q={quote_plus(query)}&restrict_sr=1&sort=new&limit=10"
            resp = requests.get(url, headers={"User-Agent": "LeadBot/1.0"}, timeout=15)
            if resp.status_code != 200:
                polite_sleep(2, 4)
                continue

            data = resp.json()
            posts = data.get("data", {}).get("children", [])

            for post in posts:
                pd = post.get("data", {})
                title = pd.get("title", "")
                selftext = pd.get("selftext", "")[:300]
                author = pd.get("author", "")
                post_url = pd.get("url", "")
                permalink = f"https://reddit.com{pd.get('permalink', '')}"

                if not title:
                    continue

                # Try to find company name in title
                company = title[:50]
                # Check if it's a launch/promo post
                launch_match = re.search(r"(?:launched?|built|created|introducing|announcing)\s+(.+?)[\.\!\?]", title, re.I)
                if launch_match:
                    company = launch_match.group(1).strip()[:40]

                lead = {
                    "name": f"u/{author}" if author else "Reddit user",
                    "company": company,
                    "role": "Founder/Builder",
                    "website": post_url if post_url and not post_url.startswith("https://www.reddit") else "",
                    "linkedin": "",
                    "location": "US",
                    "funding_stage": "Unknown",
                    "domain": "Healthcare",
                    "source": "Reddit",
                    "priority": "Medium",
                    "notes": f"🔴 r/{sub}: {title}\n\n{selftext[:200]}\n\nLink: {permalink}",
                    "pitch_angle": "Active in health startup communities. Engage on Reddit first, then DM on LinkedIn.",
                    "scrape_source": "reddit",
                }
                if insert_lead(conn, lead):
                    count += 1

            polite_sleep(2, 5)
        except Exception as e:
            log.error(f"  Reddit error r/{sub}: {e}")

    conn.close()
    log.info(f"  Reddit: {count} new leads")
    return count


# ============================================================
# SOURCE 4: DuckDuckGo (doesn't block like Google)
# ============================================================
def scrape_duckduckgo():
    log.info("🦆 Scraping DuckDuckGo...")
    count = 0
    conn = get_db()

    queries = [
        "healthcare startup founded 2025 funding",
        "digital health company seed round",
        "telehealth startup AI launched",
        "health tech startup UAE Saudi",
        "fertility technology startup",
        "mental health AI platform startup",
        "remote patient monitoring company",
    ]

    for q in queries:
        try:
            url = f"https://html.duckduckgo.com/html/?q={quote_plus(q)}"
            resp = requests.get(url, headers=get_headers(), timeout=15)
            if resp.status_code != 200:
                polite_sleep()
                continue

            soup = BeautifulSoup(resp.text, "html.parser")

            for result in soup.select("div.result, div.links_main"):
                title_el = result.select_one("a.result__a, h2 a")
                snippet_el = result.select_one("a.result__snippet, div.result__snippet")

                if not title_el:
                    continue

                title = title_el.get_text(strip=True)
                href = title_el.get("href", "")
                snippet = snippet_el.get_text(strip=True) if snippet_el else ""

                combined = f"{title} {snippet}"

                # Skip big sites
                skip_domains = ["google.", "linkedin.", "facebook.", "twitter.", "wikipedia.",
                               "youtube.", "forbes.", "bloomberg.", "medium.com", "reddit.com"]
                if any(d in href for d in skip_domains):
                    continue

                if not href.startswith("http"):
                    continue

                # Get company from domain
                parsed = urlparse(href)
                domain_name = parsed.netloc.replace("www.", "").split(".")[0].title()
                if len(domain_name) < 3:
                    continue

                # Check if health-related
                if not re.search(r"health|medical|patient|clinic|telehealth|wellness|pharma|care", combined, re.I):
                    continue

                lead = {
                    "name": "Founder (look up on LinkedIn)",
                    "company": domain_name,
                    "role": "Founder/CEO",
                    "website": href,
                    "location": guess_location(combined),
                    "funding_stage": guess_funding(combined),
                    "domain": "Healthcare",
                    "source": "DuckDuckGo",
                    "priority": "Medium",
                    "notes": f"🦆 Found via: '{q}'\n\n{title}\n{snippet[:200]}",
                    "pitch_angle": "Healthcare startup — explore if they need AI content engine or chatbot.",
                    "scrape_source": "duckduckgo",
                }
                if insert_lead(conn, lead):
                    count += 1

            polite_sleep(3, 6)
        except Exception as e:
            log.error(f"  DDG error: {e}")

    conn.close()
    log.info(f"  DuckDuckGo: {count} new leads")
    return count


# ============================================================
# SOURCE 5: YC Companies API (public JSON endpoint)
# ============================================================
def scrape_yc_api():
    log.info("🟠 Scraping YC companies API...")
    count = 0
    conn = get_db()

    try:
        # YC has a public algolia-powered search
        url = "https://45bwzj1sgc-dsn.algolia.net/1/indexes/YCCompany_production/query"
        headers = {
            "x-algolia-application-id": "45BWZJ1SGC",
            "x-algolia-api-key": "MjBjYjRiMzY0NzdhZWY0NjExY2NhZjYxMGIxYjc2MTAwNWFkNTkwNTc4NjgxYjU0YzFhYTY2ZGEyMmUyYTkxZXJlc3RyaWN0SW5kaWNlcz0lNUIlMjJZQ0NvbXBhbnlfcHJvZHVjdGlvbiUyMiU1RCZ0YWdGaWx0ZXJzPSU1QiUyMiUyMiU1RCZhbmFseXRpY3NUYWdzPSU1QiUyMnljZGMlMjIlNUQ=",
            "Content-Type": "application/json",
        }

        health_queries = ["healthcare", "digital health", "telehealth", "medical", "patient", "clinic", "wellness AI"]

        for hq in health_queries:
            payload = {
                "query": hq,
                "hitsPerPage": 15,
                "page": 0,
            }

            resp = requests.post(url, headers=headers, json=payload, timeout=15)
            if resp.status_code != 200:
                # Fallback: try the website directly
                polite_sleep(1, 2)
                continue

            data = resp.json()
            for hit in data.get("hits", []):
                company_name = hit.get("name", "")
                one_liner = hit.get("one_liner", "")
                city = hit.get("city", "")
                country = hit.get("country", "")
                batch = hit.get("batch", "")
                team_size = hit.get("team_size", 0)
                website = hit.get("website", "") or hit.get("url", "")
                slug = hit.get("slug", "")

                if not company_name:
                    continue

                location = "US"
                loc_text = f"{city} {country}".lower()
                location = guess_location(loc_text)

                yc_url = f"https://www.ycombinator.com/companies/{slug}" if slug else ""

                lead = {
                    "name": "Founder (check YC page)",
                    "company": company_name,
                    "role": "Founder/CEO",
                    "website": website or yc_url,
                    "location": location,
                    "funding_stage": "Seed",
                    "domain": "Healthcare",
                    "source": "Y Combinator",
                    "priority": "High",
                    "notes": f"🟠 YC {batch}: {one_liner}\n\nTeam size: {team_size}\nLocation: {city}, {country}\nYC: {yc_url}",
                    "pitch_angle": "YC healthcare company — they move fast, outsource often. Offer 72-hour prototype or content engine.",
                    "scrape_source": "yc_api",
                }
                if insert_lead(conn, lead):
                    count += 1

            polite_sleep(1, 2)

    except Exception as e:
        log.error(f"  YC API error: {e}")

    conn.close()
    log.info(f"  YC API: {count} new leads")
    return count


# ============================================================
# SOURCE 6: Product Hunt API (public GraphQL)
# ============================================================
def scrape_producthunt():
    log.info("🚀 Scraping Product Hunt...")
    count = 0
    conn = get_db()

    # PH has a public-ish search page
    terms = ["healthcare", "health AI", "telehealth", "patient", "medical AI"]

    for term in terms:
        try:
            url = f"https://www.producthunt.com/search?q={quote_plus(term)}"
            resp = requests.get(url, headers=get_headers(), timeout=15)
            if resp.status_code != 200:
                polite_sleep()
                continue

            soup = BeautifulSoup(resp.text, "html.parser")

            # PH renders with JS mostly, but some data is in script tags
            for script in soup.find_all("script", type="application/json"):
                try:
                    data = json.loads(script.string or "{}")
                    # Look through the JSON for product data
                    text = json.dumps(data)
                    # Find product names and taglines
                    products = re.findall(r'"name"\s*:\s*"([^"]+)".*?"tagline"\s*:\s*"([^"]+)"', text)
                    for pname, tagline in products[:5]:
                        if not re.search(r"health|medical|patient|clinic|wellness|care|pharma", f"{pname} {tagline}", re.I):
                            continue
                        lead = {
                            "name": "Maker (research on PH)",
                            "company": pname,
                            "role": "Founder/Maker",
                            "website": f"https://www.producthunt.com/search?q={quote_plus(pname)}",
                            "location": "US",
                            "funding_stage": "Unknown",
                            "domain": "Healthcare",
                            "source": "Product Hunt",
                            "priority": "Medium",
                            "notes": f"🚀 PH: {pname} — {tagline}",
                            "pitch_angle": "Just launched on PH → need growth. Content engine or AI features pitch.",
                            "scrape_source": "producthunt",
                        }
                        if insert_lead(conn, lead):
                            count += 1
                except (json.JSONDecodeError, TypeError):
                    pass

            polite_sleep(2, 4)
        except Exception as e:
            log.error(f"  PH error: {e}")

    conn.close()
    log.info(f"  Product Hunt: {count} new leads")
    return count


# ============================================================
# FOLLOW-UP ENGINE
# ============================================================
def schedule_followups():
    log.info("📅 Scheduling follow-ups...")
    conn = get_db()
    today = datetime.now().strftime("%Y-%m-%d")

    # Contacted leads with past/no followup → schedule 3 days from last contact
    leads = conn.execute("""
        SELECT id, status, last_contacted, next_followup FROM leads
        WHERE status IN ('Contacted', 'Replied')
        AND (next_followup IS NULL OR next_followup < ?)
    """, (today,)).fetchall()

    for lead in leads:
        if lead["last_contacted"]:
            last = datetime.strptime(lead["last_contacted"], "%Y-%m-%d")
            gap = 3 if lead["status"] == "Contacted" else 2
            next_fu = (last + timedelta(days=gap)).strftime("%Y-%m-%d")
            # Don't schedule in the past
            if next_fu < today:
                next_fu = today
            conn.execute("UPDATE leads SET next_followup=? WHERE id=?", (next_fu, lead["id"]))

    conn.commit()
    conn.close()
    log.info("  Follow-ups scheduled ✅")


# ============================================================
# macOS NOTIFICATION
# ============================================================
def notify(title, message):
    try:
        msg = message.replace('"', '\\"').replace("'", "\\'")
        ttl = title.replace('"', '\\"')
        subprocess.run(
            ["osascript", "-e", f'display notification "{msg}" with title "{ttl}" sound name "Glass"'],
            capture_output=True, timeout=5
        )
    except Exception:
        pass


# ============================================================
# MORNING REMINDER (checks every hour)
# ============================================================
def morning_check():
    now = datetime.now()
    if now.hour == 9 and now.minute < 15:
        conn = get_db()
        today = now.strftime("%Y-%m-%d")
        scraped = conn.execute("SELECT COUNT(*) as c FROM leads WHERE status='Scraped'").fetchone()["c"]
        due = conn.execute(
            "SELECT COUNT(*) as c FROM leads WHERE next_followup<=? AND status NOT IN ('Won','Lost','Not a Fit','Scraped')",
            (today,)
        ).fetchone()["c"]
        conn.close()
        if scraped > 0 or due > 0:
            notify("☀️ Morning — Lead Tracker", f"{scraped} leads to validate, {due} follow-ups due. Open localhost:5050")


# ============================================================
# MAIN CYCLE
# ============================================================
def run_all_scrapers():
    log.info("\n" + "=" * 60)
    log.info("  🤖 AUTO-DHARINI SCRAPE CYCLE STARTING")
    log.info("=" * 60)

    total = 0

    scrapers = [
        ("Google News RSS", scrape_google_news_rss),
        ("YC API", scrape_yc_api),
        ("Hacker News", scrape_hackernews),
        ("Reddit", scrape_reddit),
        ("DuckDuckGo", scrape_duckduckgo),
        ("Product Hunt", scrape_producthunt),
    ]

    conn = get_db()
    for name, fn in scrapers:
        try:
            n = fn()
            total += n
            conn.execute(
                "INSERT INTO scrape_logs (source, leads_found, status) VALUES (?,?,?)",
                (name, n, "ok")
            )
            conn.commit()
        except Exception as e:
            log.error(f"  ❌ {name} failed: {e}")
            conn.execute(
                "INSERT INTO scrape_logs (source, leads_found, status, error) VALUES (?,?,?,?)",
                (name, 0, "error", str(e)[:200])
            )
            conn.commit()

    conn.close()

    schedule_followups()

    # Summary
    conn = get_db()
    today = datetime.now().strftime("%Y-%m-%d")
    total_scraped = conn.execute("SELECT COUNT(*) as c FROM leads WHERE status='Scraped'").fetchone()["c"]
    due = conn.execute(
        "SELECT COUNT(*) as c FROM leads WHERE next_followup<=? AND status NOT IN ('Won','Lost','Not a Fit','Scraped')",
        (today,)
    ).fetchone()["c"]
    conn.close()

    msg = f"🆕 {total} new leads scraped | 📋 {total_scraped} to validate | 🔔 {due} follow-ups"
    log.info(f"\n{'='*60}")
    log.info(f"  📊 CYCLE COMPLETE: {msg}")
    log.info(f"  👉 Open http://localhost:5050")
    log.info(f"{'='*60}\n")

    notify("🤖 Auto-Dharini Done", msg)
    return total


def run_scraper_loop(interval_hours=12):
    log.info(f"🤖 Auto-Dharini starting. Scrapes every {interval_hours}h. First run now...")

    while True:
        try:
            run_all_scrapers()
        except Exception as e:
            log.error(f"Cycle failed: {e}")

        # Hourly morning check
        morning_check()

        log.info(f"💤 Sleeping {interval_hours}h until next cycle...")
        # Sleep in 1-hour chunks so morning_check works
        for _ in range(interval_hours):
            time.sleep(3600)
            morning_check()


def start_background_scraper(interval_hours=12):
    t = threading.Thread(target=run_scraper_loop, args=(interval_hours,), daemon=True)
    t.name = "AutoDharini"
    t.start()
    log.info("🤖 Background scraper thread started")
    return t


if __name__ == "__main__":
    run_all_scrapers()
