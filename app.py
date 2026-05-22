"""
Kalvium Labs — Autonomous Lead Tracker
🤖 "Auto-Dharini" scrapes leads in background
👩 Real Dharini just validates and sends messages

Run: python3 app.py
Open: http://localhost:5050
"""

import sqlite3
import os
import json
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, jsonify, flash

app = Flask(__name__)
app.secret_key = "kalvium-labs-lead-tracker-2026"
app.config['TEMPLATES_AUTO_RELOAD'] = True

# Use /data for persistent disk on Render, local dir otherwise
if os.path.isdir("/data"):
    DB_PATH = "/data/leads.db"
else:
    DB_PATH = os.path.join(os.path.dirname(__file__), "leads.db")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            company TEXT NOT NULL,
            role TEXT DEFAULT '',
            email TEXT DEFAULT '',
            linkedin TEXT DEFAULT '',
            website TEXT DEFAULT '',
            location TEXT DEFAULT '',
            funding_stage TEXT DEFAULT '',
            domain TEXT DEFAULT 'Healthcare',
            source TEXT DEFAULT '',
            status TEXT DEFAULT 'New',
            priority TEXT DEFAULT 'Medium',
            notes TEXT DEFAULT '',
            pitch_angle TEXT DEFAULT '',
            estimated_value TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            next_followup DATE DEFAULT NULL,
            last_contacted DATE DEFAULT NULL,
            fingerprint TEXT DEFAULT '',
            scraped INTEGER DEFAULT 0,
            scrape_source TEXT DEFAULT '',
            scrape_date TEXT DEFAULT '',
            followup_count INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS activities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lead_id INTEGER NOT NULL,
            activity_type TEXT NOT NULL,
            description TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (lead_id) REFERENCES leads(id)
        );

        CREATE TABLE IF NOT EXISTS daily_targets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date DATE NOT NULL UNIQUE,
            new_leads_target INTEGER DEFAULT 10,
            new_leads_actual INTEGER DEFAULT 0,
            followups_target INTEGER DEFAULT 5,
            followups_actual INTEGER DEFAULT 0,
            messages_sent INTEGER DEFAULT 0,
            responses_received INTEGER DEFAULT 0,
            calls_booked INTEGER DEFAULT 0,
            notes TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS scrape_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            leads_found INTEGER DEFAULT 0,
            status TEXT DEFAULT 'ok',
            error TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status);
        CREATE INDEX IF NOT EXISTS idx_leads_followup ON leads(next_followup);
        CREATE INDEX IF NOT EXISTS idx_leads_fingerprint ON leads(fingerprint);
        CREATE INDEX IF NOT EXISTS idx_leads_priority ON leads(priority);
    """)
    conn.commit()
    conn.close()


STATUSES = ["Scraped", "New", "Researched", "Contacted", "Replied", "Call Scheduled", "Proposal Sent", "Won", "Lost", "Not a Fit"]
PRIORITIES = ["Hot", "High", "Medium", "Low"]
SOURCES = [
    "Google News", "Google Search", "Y Combinator", "Product Hunt",
    "Wellfound", "TechCrunch", "LinkedIn Search", "LinkedIn Post Comment",
    "Crunchbase", "Twitter/X", "Reddit", "IndieHackers",
    "Referral", "Website Visitor", "Conference/Event", "Manual", "Other"
]
DOMAINS = [
    "Healthcare", "Fintech", "EdTech", "SaaS", "E-commerce",
    "Real Estate", "Legal Tech", "HR Tech", "Other"
]
FUNDING_STAGES = ["Pre-seed", "Seed", "Series A", "Series B", "Series C+", "Bootstrapped", "Unknown"]
LOCATIONS = ["US", "UAE", "Saudi Arabia", "UK", "Canada", "India", "Other"]


# ============================================================
# DASHBOARD — The command center
# ============================================================
@app.route("/")
def dashboard():
    conn = get_db()
    today = datetime.now().strftime("%Y-%m-%d")
    hour = datetime.now().hour
    greeting = "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"

    # --- APPROVED LEADS (ready to contact) ---
    approved_leads = conn.execute("""
        SELECT * FROM leads WHERE status='New'
        ORDER BY
            CASE priority WHEN 'Hot' THEN 1 WHEN 'High' THEN 2 WHEN 'Medium' THEN 3 ELSE 4 END,
            updated_at DESC
        LIMIT 10
    """).fetchall()

    # --- TODAY'S FRESH SCRAPED LEADS (to validate) ---
    fresh_leads = conn.execute("""
        SELECT * FROM leads WHERE status='Scraped'
        ORDER BY
            CASE priority WHEN 'Hot' THEN 1 WHEN 'High' THEN 2 WHEN 'Medium' THEN 3 ELSE 4 END,
            created_at DESC
        LIMIT 10
    """).fetchall()

    total_unvalidated = conn.execute(
        "SELECT COUNT(*) as c FROM leads WHERE status='Scraped'"
    ).fetchone()["c"]

    # --- TODAY'S FOLLOW-UPS (must act) ---
    followups_due = conn.execute("""
        SELECT * FROM leads
        WHERE next_followup <= ?
        AND status NOT IN ('Won','Lost','Not a Fit','Scraped')
        ORDER BY
            CASE priority WHEN 'Hot' THEN 1 WHEN 'High' THEN 2 WHEN 'Medium' THEN 3 ELSE 4 END,
            next_followup ASC
    """, (today,)).fetchall()

    # --- OVERDUE (missed follow-ups) ---
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    overdue = conn.execute("""
        SELECT * FROM leads
        WHERE next_followup < ?
        AND status NOT IN ('Won','Lost','Not a Fit','Scraped')
        ORDER BY next_followup ASC
    """, (today,)).fetchall()

    # --- PIPELINE STATS ---
    pipeline = {}
    for s in STATUSES:
        row = conn.execute("SELECT COUNT(*) as c FROM leads WHERE status=?", (s,)).fetchone()
        pipeline[s] = row["c"]
    total = conn.execute("SELECT COUNT(*) as c FROM leads").fetchone()["c"]

    # --- HOT LEADS ---
    hot_leads = conn.execute("""
        SELECT * FROM leads
        WHERE priority IN ('Hot','High') AND status NOT IN ('Won','Lost','Not a Fit','Scraped')
        ORDER BY updated_at DESC LIMIT 5
    """).fetchall()

    # --- WAITING FOR REPLY ---
    waiting = conn.execute("""
        SELECT * FROM leads WHERE status='Contacted'
        ORDER BY last_contacted ASC LIMIT 5
    """).fetchall()

    # --- WEEKLY STATS ---
    week_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
    weekly_scraped = conn.execute(
        "SELECT COUNT(*) as c FROM leads WHERE scrape_date >= ?", (week_ago,)
    ).fetchone()["c"]
    weekly_contacted = conn.execute(
        "SELECT COUNT(*) as c FROM leads WHERE last_contacted >= ?", (week_ago,)
    ).fetchone()["c"]
    weekly_replies = conn.execute(
        "SELECT COUNT(*) as c FROM leads WHERE status IN ('Replied','Call Scheduled','Proposal Sent','Won') AND updated_at >= ?",
        (week_ago,)
    ).fetchone()["c"]

    # --- DAILY TARGET ---
    conn.execute("INSERT OR IGNORE INTO daily_targets (date) VALUES (?)", (today,))
    conn.commit()
    daily = conn.execute("SELECT * FROM daily_targets WHERE date=?", (today,)).fetchone()

    # --- RECENT ACTIVITY ---
    recent_activities = conn.execute("""
        SELECT a.*, l.name, l.company FROM activities a
        JOIN leads l ON a.lead_id = l.id
        ORDER BY a.created_at DESC LIMIT 10
    """).fetchall()

    # --- SCRAPER STATUS ---
    last_scrape = conn.execute(
        "SELECT * FROM scrape_logs ORDER BY created_at DESC LIMIT 1"
    ).fetchone()

    conn.close()
    return render_template("dashboard.html",
        greeting=greeting, today=today,
        fresh_leads=fresh_leads, total_unvalidated=total_unvalidated,
        approved_leads=approved_leads,
        followups_due=followups_due, overdue=overdue,
        pipeline=pipeline, total=total, statuses=STATUSES,
        hot_leads=hot_leads, waiting=waiting,
        weekly_scraped=weekly_scraped, weekly_contacted=weekly_contacted,
        weekly_replies=weekly_replies,
        daily=daily, recent_activities=recent_activities,
        last_scrape=last_scrape
    )


# ============================================================
# QUICK ACTIONS — Approve / Reject / Snooze scraped leads
# ============================================================
@app.route("/leads/<int:lead_id>/approve", methods=["POST"])
def approve_lead(lead_id):
    conn = get_db()
    today = datetime.now().strftime("%Y-%m-%d")
    followup_date = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
    conn.execute("""
        UPDATE leads SET
            status='Contacted',
            last_contacted=?,
            next_followup=?,
            followup_count = COALESCE(followup_count, 0) + 1,
            updated_at=CURRENT_TIMESTAMP
        WHERE id=?
    """, (today, followup_date, lead_id))
    conn.execute(
        "INSERT INTO activities (lead_id, activity_type, description) VALUES (?,?,?)",
        (lead_id, "Contacted", "Message sent on LinkedIn — follow-up in 2 days")
    )
    # Update daily tracker — count as today's lead + message sent
    conn.execute("""
        INSERT INTO daily_targets (date, new_leads_actual, messages_sent) VALUES (?, 1, 1)
        ON CONFLICT(date) DO UPDATE SET
            new_leads_actual = new_leads_actual + 1,
            messages_sent = messages_sent + 1
    """, (today,))
    conn.commit()
    conn.close()
    flash(f"✅ Lead contacted! Follow-up scheduled for {followup_date}.", "success")
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/leads/<int:lead_id>/sent", methods=["POST"])
def mark_sent(lead_id):
    """
    THE ONE-CLICK ACTION.
    Scraped lead: approve + mark contacted + log + schedule follow-up.
    Already contacted lead: log follow-up + bump count + reschedule.
    """
    conn = get_db()
    today = datetime.now().strftime("%Y-%m-%d")
    followup_date = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")
    lead = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()

    if not lead:
        flash("Lead not found", "error")
        conn.close()
        return redirect(url_for("dashboard"))

    old_status = lead["status"]
    fu_count = lead["followup_count"] or 0

    # Update the lead
    conn.execute("""
        UPDATE leads SET
            status='Contacted',
            last_contacted=?,
            next_followup=?,
            followup_count=?,
            updated_at=CURRENT_TIMESTAMP
        WHERE id=?
    """, (today, followup_date, fu_count + 1, lead_id))

    # Log what happened
    if old_status == 'Scraped':
        conn.execute(
            "INSERT INTO activities (lead_id, activity_type, description) VALUES (?,?,?)",
            (lead_id, "Approved + Contacted", f"Lead validated & first message sent. Follow-up in 3 days.")
        )
    else:
        conn.execute(
            "INSERT INTO activities (lead_id, activity_type, description) VALUES (?,?,?)",
            (lead_id, "Follow-up Sent", f"Follow-up #{fu_count + 1} sent. Next follow-up in 3 days.")
        )

    # Update daily tracker
    conn.execute("""
        INSERT INTO daily_targets (date, messages_sent) VALUES (?, 1)
        ON CONFLICT(date) DO UPDATE SET messages_sent = messages_sent + 1
    """, (today,))

    conn.commit()
    conn.close()

    if old_status == 'Scraped':
        flash(f"✅ Done! Lead approved + message logged. Follow-up scheduled for {followup_date}", "success")
    else:
        flash(f"✅ Follow-up #{fu_count + 1} logged! Next follow-up: {followup_date}", "success")

    return redirect(request.referrer or url_for("dashboard"))


@app.route("/leads/<int:lead_id>/reject", methods=["POST"])
def reject_lead(lead_id):
    conn = get_db()
    conn.execute(
        "UPDATE leads SET status='Not a Fit', updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (lead_id,)
    )
    conn.commit()
    conn.close()
    flash("Dismissed.", "success")
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/leads/<int:lead_id>/snooze", methods=["POST"])
def snooze_lead(lead_id):
    conn = get_db()
    snooze_to = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")
    conn.execute(
        "UPDATE leads SET next_followup=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (snooze_to, lead_id)
    )
    conn.commit()
    conn.close()
    flash("Snoozed for 3 days.", "success")
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/leads/<int:lead_id>/mark-contacted", methods=["POST"])
def mark_contacted(lead_id):
    conn = get_db()
    today = datetime.now().strftime("%Y-%m-%d")
    followup = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")
    conn.execute("""
        UPDATE leads SET status='Contacted', last_contacted=?, next_followup=?,
        followup_count=followup_count+1, updated_at=CURRENT_TIMESTAMP WHERE id=?
    """, (today, followup, lead_id))
    conn.execute(
        "INSERT INTO activities (lead_id, activity_type, description) VALUES (?,?,?)",
        (lead_id, "Contacted", "First outreach sent")
    )
    # Update daily tracker
    conn.execute("""
        INSERT INTO daily_targets (date, messages_sent) VALUES (?, 1)
        ON CONFLICT(date) DO UPDATE SET messages_sent = messages_sent + 1
    """, (today,))
    conn.commit()
    conn.close()
    flash("✉️ Marked as contacted! Follow-up scheduled in 3 days.", "success")
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/leads/<int:lead_id>/mark-replied", methods=["POST"])
def mark_replied(lead_id):
    conn = get_db()
    today = datetime.now().strftime("%Y-%m-%d")
    followup = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
    conn.execute("""
        UPDATE leads SET status='Replied', next_followup=?, updated_at=CURRENT_TIMESTAMP WHERE id=?
    """, (followup, lead_id))
    conn.execute(
        "INSERT INTO activities (lead_id, activity_type, description) VALUES (?,?,?)",
        (lead_id, "Got Reply", "Lead replied to outreach!")
    )
    conn.execute("""
        INSERT INTO daily_targets (date, responses_received) VALUES (?, 1)
        ON CONFLICT(date) DO UPDATE SET responses_received = responses_received + 1
    """, (today,))
    conn.commit()
    conn.close()
    flash("🎉 They replied! Follow-up scheduled in 2 days.", "success")
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/leads/<int:lead_id>/mark-call", methods=["POST"])
def mark_call_booked(lead_id):
    conn = get_db()
    today = datetime.now().strftime("%Y-%m-%d")
    conn.execute(
        "UPDATE leads SET status='Call Scheduled', updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (lead_id,)
    )
    conn.execute(
        "INSERT INTO activities (lead_id, activity_type, description) VALUES (?,?,?)",
        (lead_id, "Call Booked", "Discovery call scheduled!")
    )
    conn.execute("""
        INSERT INTO daily_targets (date, calls_booked) VALUES (?, 1)
        ON CONFLICT(date) DO UPDATE SET calls_booked = calls_booked + 1
    """, (today,))
    conn.commit()
    conn.close()
    flash("📞 Call booked! 🚀", "success")
    return redirect(request.referrer or url_for("dashboard"))


# ============================================================
# LEADS CRUD
# ============================================================
@app.route("/leads")
def leads_list():
    conn = get_db()
    status_filter = request.args.get("status", "")
    source_filter = request.args.get("source", "")
    domain_filter = request.args.get("domain", "")
    search = request.args.get("q", "")

    query = "SELECT * FROM leads WHERE 1=1"
    params = []

    if status_filter:
        query += " AND status=?"
        params.append(status_filter)
    if source_filter:
        query += " AND source=?"
        params.append(source_filter)
    if domain_filter:
        query += " AND domain=?"
        params.append(domain_filter)
    if search:
        query += " AND (name LIKE ? OR company LIKE ? OR notes LIKE ?)"
        params.extend([f"%{search}%"] * 3)

    query += " ORDER BY CASE priority WHEN 'Hot' THEN 1 WHEN 'High' THEN 2 WHEN 'Medium' THEN 3 ELSE 4 END, updated_at DESC"

    leads = conn.execute(query, params).fetchall()
    conn.close()
    return render_template("leads.html",
        leads=leads, statuses=STATUSES, sources=SOURCES,
        domains=DOMAINS, status_filter=status_filter,
        source_filter=source_filter, domain_filter=domain_filter, search=search
    )


@app.route("/leads/add", methods=["GET", "POST"])
def add_lead():
    if request.method == "POST":
        conn = get_db()
        import hashlib
        name = request.form["name"]
        company = request.form["company"]
        fp = hashlib.md5(f"{name.lower().strip()}|{company.lower().strip()}".encode()).hexdigest()

        conn.execute("""
            INSERT INTO leads (name, company, role, email, linkedin, website, location,
                             funding_stage, domain, source, status, priority, notes,
                             pitch_angle, estimated_value, next_followup, fingerprint)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            name, company,
            request.form.get("role", ""), request.form.get("email", ""),
            request.form.get("linkedin", ""), request.form.get("website", ""),
            request.form.get("location", ""), request.form.get("funding_stage", ""),
            request.form.get("domain", "Healthcare"), request.form.get("source", "Manual"),
            "New", request.form.get("priority", "Medium"),
            request.form.get("notes", ""), request.form.get("pitch_angle", ""),
            request.form.get("estimated_value", ""),
            request.form.get("next_followup") or None, fp
        ))
        today = datetime.now().strftime("%Y-%m-%d")
        conn.execute("""
            INSERT INTO daily_targets (date, new_leads_actual) VALUES (?, 1)
            ON CONFLICT(date) DO UPDATE SET new_leads_actual = new_leads_actual + 1
        """, (today,))
        conn.commit()
        conn.close()
        flash(f"Lead added: {name} @ {company}", "success")
        return redirect(url_for("leads_list"))

    return render_template("add_lead.html",
        sources=SOURCES, domains=DOMAINS, priorities=PRIORITIES,
        funding_stages=FUNDING_STAGES, locations=LOCATIONS
    )


@app.route("/leads/<int:lead_id>")
def view_lead(lead_id):
    conn = get_db()
    lead = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    activities = conn.execute(
        "SELECT * FROM activities WHERE lead_id=? ORDER BY created_at DESC", (lead_id,)
    ).fetchall()
    conn.close()
    if not lead:
        flash("Lead not found", "error")
        return redirect(url_for("leads_list"))
    return render_template("view_lead.html",
        lead=lead, activities=activities, statuses=STATUSES,
        priorities=PRIORITIES, sources=SOURCES, domains=DOMAINS,
        funding_stages=FUNDING_STAGES, locations=LOCATIONS
    )


@app.route("/leads/<int:lead_id>/update", methods=["POST"])
def update_lead(lead_id):
    conn = get_db()
    old_lead = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()

    conn.execute("""
        UPDATE leads SET name=?, company=?, role=?, email=?, linkedin=?, website=?,
        location=?, funding_stage=?, domain=?, source=?, status=?, priority=?,
        notes=?, pitch_angle=?, estimated_value=?, next_followup=?,
        updated_at=CURRENT_TIMESTAMP
        WHERE id=?
    """, (
        request.form["name"], request.form["company"],
        request.form.get("role", ""), request.form.get("email", ""),
        request.form.get("linkedin", ""), request.form.get("website", ""),
        request.form.get("location", ""), request.form.get("funding_stage", ""),
        request.form.get("domain", ""), request.form.get("source", ""),
        request.form["status"], request.form["priority"],
        request.form.get("notes", ""), request.form.get("pitch_angle", ""),
        request.form.get("estimated_value", ""),
        request.form.get("next_followup") or None,
        lead_id
    ))

    new_status = request.form["status"]
    if old_lead and old_lead["status"] != new_status:
        conn.execute(
            "INSERT INTO activities (lead_id, activity_type, description) VALUES (?,?,?)",
            (lead_id, "Status Change", f"{old_lead['status']} → {new_status}")
        )
        if new_status == "Contacted":
            today = datetime.now().strftime("%Y-%m-%d")
            conn.execute("UPDATE leads SET last_contacted=? WHERE id=?", (today, lead_id))

    conn.commit()
    conn.close()
    flash("Lead updated", "success")
    return redirect(url_for("view_lead", lead_id=lead_id))


@app.route("/leads/<int:lead_id>/activity", methods=["POST"])
def add_activity(lead_id):
    conn = get_db()
    activity_type = request.form["activity_type"]
    description = request.form["description"]
    conn.execute(
        "INSERT INTO activities (lead_id, activity_type, description) VALUES (?,?,?)",
        (lead_id, activity_type, description)
    )
    conn.commit()
    conn.close()
    flash(f"Activity logged: {activity_type}", "success")
    return redirect(url_for("view_lead", lead_id=lead_id))


@app.route("/leads/<int:lead_id>/delete", methods=["POST"])
def delete_lead(lead_id):
    conn = get_db()
    conn.execute("DELETE FROM activities WHERE lead_id=?", (lead_id,))
    conn.execute("DELETE FROM leads WHERE id=?", (lead_id,))
    conn.commit()
    conn.close()
    flash("Lead deleted", "success")
    return redirect(url_for("leads_list"))


# ============================================================
# DAILY TRACKER
# ============================================================
@app.route("/daily")
def daily_tracker():
    conn = get_db()
    today = datetime.now().strftime("%Y-%m-%d")
    conn.execute("INSERT OR IGNORE INTO daily_targets (date) VALUES (?)", (today,))
    conn.commit()
    days = conn.execute("SELECT * FROM daily_targets ORDER BY date DESC LIMIT 30").fetchall()
    conn.close()
    return render_template("daily.html", days=days, today=today)


@app.route("/daily/update", methods=["POST"])
def update_daily():
    conn = get_db()
    date = request.form["date"]
    conn.execute("""
        INSERT INTO daily_targets (date, new_leads_actual, followups_actual, messages_sent, responses_received, calls_booked, notes)
        VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(date) DO UPDATE SET
            new_leads_actual=?, followups_actual=?, messages_sent=?,
            responses_received=?, calls_booked=?, notes=?
    """, (
        date,
        int(request.form.get("new_leads_actual", 0)),
        int(request.form.get("followups_actual", 0)),
        int(request.form.get("messages_sent", 0)),
        int(request.form.get("responses_received", 0)),
        int(request.form.get("calls_booked", 0)),
        request.form.get("notes", ""),
        int(request.form.get("new_leads_actual", 0)),
        int(request.form.get("followups_actual", 0)),
        int(request.form.get("messages_sent", 0)),
        int(request.form.get("responses_received", 0)),
        int(request.form.get("calls_booked", 0)),
        request.form.get("notes", ""),
    ))
    conn.commit()
    conn.close()
    flash("Daily tracker updated", "success")
    return redirect(url_for("daily_tracker"))


@app.route("/prospecting")
def prospecting():
    return render_template("prospecting.html")


# ============================================================
# SCRAPER CONTROL
# ============================================================
@app.route("/scraper/run", methods=["POST"])
def trigger_scrape():
    """Manually trigger a scrape cycle"""
    import threading
    from scraper import run_all_scrapers
    def run():
        try:
            count = run_all_scrapers()
            conn = get_db()
            conn.execute(
                "INSERT INTO scrape_logs (source, leads_found, status) VALUES (?,?,?)",
                ("manual_trigger", count, "ok")
            )
            conn.commit()
            conn.close()
        except Exception as e:
            conn = get_db()
            conn.execute(
                "INSERT INTO scrape_logs (source, leads_found, status, error) VALUES (?,?,?,?)",
                ("manual_trigger", 0, "error", str(e))
            )
            conn.commit()
            conn.close()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    flash("🤖 Auto-Dharini scraping in background! Refresh in 2-3 minutes.", "success")
    return redirect(url_for("dashboard"))


@app.route("/scraper/status")
def scraper_status():
    conn = get_db()
    logs = conn.execute("SELECT * FROM scrape_logs ORDER BY created_at DESC LIMIT 20").fetchall()
    total_scraped = conn.execute("SELECT COUNT(*) as c FROM leads WHERE scraped=1").fetchone()["c"]
    by_source = conn.execute("""
        SELECT scrape_source, COUNT(*) as c FROM leads
        WHERE scraped=1 GROUP BY scrape_source ORDER BY c DESC
    """).fetchall()
    conn.close()
    return render_template("scraper_status.html", logs=logs, total_scraped=total_scraped, by_source=by_source)


# ============================================================
# API
# ============================================================
@app.route("/api/stats")
def api_stats():
    conn = get_db()
    stats = {}
    for s in STATUSES:
        row = conn.execute("SELECT COUNT(*) as c FROM leads WHERE status=?", (s,)).fetchone()
        stats[s] = row["c"]
    stats["total"] = conn.execute("SELECT COUNT(*) as c FROM leads").fetchone()["c"]
    conn.close()
    return jsonify(stats)


# ============================================================
# STARTUP
# ============================================================
if __name__ == "__main__":
    init_db()

    # Start the background scraper
    from scraper import start_background_scraper
    start_background_scraper(interval_hours=12)

    print("\n" + "="*60)
    print("  🚀 Kalvium Labs Lead Tracker")
    print("  🤖 Auto-Dharini scraping in background")
    print("  📍 Open: http://localhost:5050")
    print("="*60 + "\n")

    app.run(host='0.0.0.0', debug=False, port=5050, use_reloader=False)
