"""Saves every lead in a small database file (leads.db) next to the project.

- A business, email or WhatsApp number that is already saved is never collected again.
- Leads stay saved, so a later job can write emails for the leads that have none yet.
- sent_at is used as the "marked as contacted" time (you mark leads done by hand).
"""
import os
import sqlite3
import threading
import time
from contextlib import closing

PATH = os.environ.get("DB_PATH") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "leads.db")
_LOCK = threading.Lock()
FIELDS = ["name", "owner", "email", "phone", "whatsapp", "wa_source", "address", "website", "facebook",
          "instagram", "linkedin", "verified", "status", "note", "subject", "body", "business_type", "location"]
SHOW = "(COALESCE(email,'')!='' OR COALESCE(whatsapp,'')!='')"


def _conn():
    c = sqlite3.connect(PATH, timeout=15)
    c.row_factory = sqlite3.Row
    return c


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def init():
    with _LOCK, closing(_conn()) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, owner TEXT, email TEXT, phone TEXT,
            whatsapp TEXT DEFAULT '', wa_source TEXT DEFAULT '', address TEXT, website TEXT,
            facebook TEXT, instagram TEXT, linkedin TEXT, verified INTEGER DEFAULT 0, status TEXT,
            note TEXT, subject TEXT, body TEXT, business_type TEXT, location TEXT,
            created_at TEXT, sent_at TEXT)""")
        have = {r[1] for r in c.execute("PRAGMA table_info(leads)")}
        for col in ("whatsapp", "wa_source"):  # older database files get the new columns
            if col not in have:
                c.execute(f"ALTER TABLE leads ADD COLUMN {col} TEXT DEFAULT ''")
        c.commit()


def biz_key(name, address):
    return (name or "").strip().lower() + "|" + (address or "").strip().lower()


def known():
    """Returns (business keys, emails, WhatsApp numbers) that are already saved."""
    with _LOCK, closing(_conn()) as c:
        rows = c.execute("SELECT name, address, email, whatsapp FROM leads").fetchall()
    keys = {biz_key(r["name"], r["address"]) for r in rows}
    emails = {r["email"].lower() for r in rows if r["email"]}
    numbers = {r["whatsapp"] for r in rows if r["whatsapp"]}
    return keys, emails, numbers


def add(lead):
    vals = [(1 if lead.get(f) else 0) if f == "verified" else (lead.get(f) or "") for f in FIELDS]
    sql = "INSERT INTO leads (%s, created_at) VALUES (%s)" % (",".join(FIELDS), ",".join("?" * (len(FIELDS) + 1)))
    with _LOCK, closing(_conn()) as c:
        cur = c.execute(sql, vals + [_now()])
        c.commit()
        return cur.lastrowid


def update(lead_id, **fields):
    allowed = {"status", "note", "subject", "body"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if not fields:
        return
    sql = "UPDATE leads SET " + ",".join(k + "=?" for k in fields) + " WHERE id=?"
    with _LOCK, closing(_conn()) as c:
        c.execute(sql, list(fields.values()) + [lead_id])
        c.commit()


def set_contacted(lead_id, done):
    with _LOCK, closing(_conn()) as c:
        if done:
            c.execute("UPDATE leads SET sent_at=?, status='contacted' WHERE id=?", (_now(), lead_id))
        else:
            c.execute("""UPDATE leads SET sent_at=NULL, status=CASE
                WHEN COALESCE(body,'')!='' THEN 'email written'
                WHEN verified=1 THEN 'email verified'
                ELSE 'WhatsApp only' END WHERE id=?""", (lead_id,))
        c.commit()


def need_email(business_type, limit):
    """Leads with a verified email but no written message yet (oldest first)."""
    if limit <= 0:
        return []
    with _LOCK, closing(_conn()) as c:
        rows = c.execute("SELECT * FROM leads WHERE verified=1 AND COALESCE(email,'')!='' "
                         "AND COALESCE(body,'')='' AND lower(business_type)=? ORDER BY id LIMIT ?",
                         ((business_type or "").strip().lower(), limit)).fetchall()
    return [dict(r) for r in rows]


def list_leads(limit=300):
    with _LOCK, closing(_conn()) as c:
        rows = c.execute(f"SELECT * FROM leads WHERE {SHOW} ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def all_leads():
    with _LOCK, closing(_conn()) as c:
        rows = c.execute(f"SELECT * FROM leads WHERE {SHOW} ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def totals():
    with _LOCK, closing(_conn()) as c:
        q = lambda w: c.execute(f"SELECT COUNT(*) FROM leads WHERE {w}").fetchone()[0]
        return dict(saved=q(SHOW), whatsapp=q("COALESCE(whatsapp,'')!=''"),
                    written=q("COALESCE(body,'')!=''"), contacted=q("sent_at IS NOT NULL"))
