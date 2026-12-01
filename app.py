import os, io, csv, hmac, threading, time
from datetime import datetime
from functools import wraps
from flask import Flask, request, session, redirect, render_template, jsonify, Response

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import agent
import store

store.init()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

FAILS = {}  # ip -> (count, last_time)


def ip():
    return (request.headers.get("X-Forwarded-For", request.remote_addr) or "").split(",")[0].strip()


def login_required(f):
    @wraps(f)
    def wrap(*a, **k):
        if not session.get("ok"):
            if request.path.startswith("/api"):
                return jsonify(error="Please log in first"), 401
            return redirect("/login")
        return f(*a, **k)
    return wrap


@app.route("/health")
def health():
    return "ok"


@app.route("/login", methods=["GET", "POST"])
def login():
    err = ""
    if request.method == "POST":
        count, last = FAILS.get(ip(), (0, 0))
        if count >= 5 and time.time() - last < 300:
            err = "Too many failed attempts. Try again in 5 minutes."
        else:
            u = os.environ.get("ADMIN_USER", "")
            p = os.environ.get("ADMIN_PASS", "")
            ok = bool(u and p) and hmac.compare_digest(request.form.get("username", ""), u) \
                and hmac.compare_digest(request.form.get("password", ""), p)
            if ok:
                FAILS.pop(ip(), None)
                session["ok"] = True
                return redirect("/")
            FAILS[ip()] = (count + 1, time.time())
            err = "Wrong username or password."
    return render_template("login.html", err=err)


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")


@app.route("/")
@login_required
def home():
    return render_template("dashboard.html", types=sorted(agent.TAGS.keys()))


def num(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


@app.route("/api/start", methods=["POST"])
@login_required
def start():
    if agent.STATE.get("running"):
        return jsonify(error="A job is already running."), 400
    d = request.get_json(force=True, silent=True) or {}
    p = dict(
        business_type=str(d.get("business_type", "")).strip()[:60],
        location=str(d.get("location", "")).strip()[:100],
        leads=num(d.get("leads"), 0, 200, 50),
        emails=num(d.get("emails"), 0, 200, 20),
        sender_name=str(d.get("sender_name", "")).strip()[:60],
        offer=str(d.get("offer", "")).strip()[:600],
    )
    if not (p["business_type"] and p["location"]):
        return jsonify(error="Business type and city are required."), 400
    if p["emails"] > 0 and not (p["sender_name"] and p["offer"]):
        return jsonify(error="Your name and your offer are required to write emails."), 400
    threading.Thread(target=agent.run, args=(p,), daemon=True).start()
    return jsonify(ok=True)


@app.route("/api/stop", methods=["POST"])
@login_required
def stop():
    agent.STATE["stop"] = True
    return jsonify(ok=True)


@app.route("/api/contact", methods=["POST"])
@login_required
def contact():
    d = request.get_json(force=True, silent=True) or {}
    try:
        lead_id = int(d.get("id"))
    except (TypeError, ValueError):
        return jsonify(error="Bad id"), 400
    store.set_contacted(lead_id, bool(d.get("done")))
    return jsonify(ok=True)


@app.route("/api/status")
@login_required
def status():
    with agent.LOCK:
        s = {k: agent.STATE[k] for k in ("running", "stage", "counts")}
        s["log"] = agent.STATE["log"][-40:]
    s["leads"] = store.list_leads(300)
    s["totals"] = store.totals()
    return jsonify(s)


def safe(v):
    """Stops text from the web being run as a formula when the file is opened in Excel."""
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in ("=", "@") else v


@app.route("/download.csv")
@login_required
def download():
    cols = ["name", "owner", "email", "phone", "whatsapp", "wa_source", "address", "website", "facebook",
            "instagram", "linkedin", "verified", "status", "created_at", "sent_at", "subject", "body"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for l in store.all_leads():
        w.writerow([safe(l.get(c)).replace("\n", " ") for c in cols])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=leads.csv"})


XLSX_COLS = [("Business", "name", 30), ("Owner", "owner", 18), ("Email", "email", 30), ("Phone", "phone", 18),
             ("WhatsApp number", "whatsapp", 18), ("WhatsApp link", None, 30), ("WhatsApp source", "wa_source", 28),
             ("Address", "address", 34), ("Website", "website", 30), ("Facebook", "facebook", 30),
             ("Instagram", "instagram", 30), ("LinkedIn", "linkedin", 30), ("Status", "status", 18),
             ("Email subject", "subject", 34), ("Email message", "body", 70),
             ("Contacted at", "sent_at", 19), ("Saved at", "created_at", 19)]


@app.route("/download.xlsx")
@login_required
def download_xlsx():
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = "Leads"
    head_fill = PatternFill("solid", fgColor="0B2545")
    for i, (title, _key, width) in enumerate(XLSX_COLS, start=1):
        c = ws.cell(row=1, column=i, value=title)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = head_fill
        c.alignment = Alignment(vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = width
    for r, l in enumerate(store.all_leads(), start=2):
        for i, (_title, key, _w) in enumerate(XLSX_COLS, start=1):
            if key is None:  # WhatsApp link column
                v = "https://wa.me/" + l["whatsapp"] if l.get("whatsapp") else ""
            else:
                v = l.get(key)
                v = "" if v is None else str(v)
            c = ws.cell(row=r, column=i, value=v)
            c.data_type = "s"  # always plain text, never a formula
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    name = "leads-" + datetime.now().strftime("%Y-%m-%d") + ".xlsx"
    return Response(buf.getvalue(),
                    mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename={name}"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
