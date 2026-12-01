import os, re, time, threading
from concurrent.futures import ThreadPoolExecutor
import requests
import dns.resolver
import store

UA = {"User-Agent": "LucasAgentTeam/1.0 (business lead research)"}
OVERPASS_URLS = ["https://overpass-api.de/api/interpreter",
                 "https://overpass.kumi.systems/api/interpreter",
                 "https://overpass.private.coffee/api/interpreter"]
LOCK = threading.Lock()
STATE = {}

TAGS = {
    "restaurant": [("amenity", "restaurant")], "cafe": [("amenity", "cafe")],
    "dentist": [("amenity", "dentist")], "doctor": [("amenity", "doctors"), ("amenity", "clinic")],
    "clinic": [("amenity", "clinic")], "hospital": [("amenity", "hospital")],
    "pharmacy": [("amenity", "pharmacy")], "school": [("amenity", "school")],
    "gym": [("leisure", "fitness_centre")], "salon": [("shop", "hairdresser"), ("shop", "beauty")],
    "hotel": [("tourism", "hotel")], "bakery": [("shop", "bakery")],
    "car repair": [("shop", "car_repair")], "real estate": [("office", "estate_agent")],
    "lawyer": [("office", "lawyer")], "accountant": [("office", "accountant")],
    "insurance": [("office", "insurance")], "bank": [("amenity", "bank")],
    "supermarket": [("shop", "supermarket")], "clothes": [("shop", "clothes")],
    "electronics": [("shop", "electronics")], "travel agency": [("shop", "travel_agency")],
    "furniture": [("shop", "furniture")], "jewelry": [("shop", "jewelry")],
}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
BAD_EMAIL = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", "sentry", "wixpress",
             "example.", "domain.com", "yourname", "@2x", "filler@", "godaddy.com",
             "noreply", "no-reply", "donotreply", "u003e", "@email.com", "test@test")
SOCIAL = {
    "facebook": re.compile(r'https?://(?:www\.)?facebook\.com/[^\s"\'<>?#]+'),
    "instagram": re.compile(r'https?://(?:www\.)?instagram\.com/[^\s"\'<>?#]+'),
    "linkedin": re.compile(r'https?://(?:[a-z]+\.)?linkedin\.com/(?:company|in)/[^\s"\'<>?#]+'),
}
WA_RE = re.compile(r'(?:wa\.me/|(?:api|web)\.whatsapp\.com/send/?\?[^"\'<>\s]*?phone=|'
                   r'whatsapp://send\?[^"\'<>\s]*?phone=)(?:%2B|\+)?(\d{8,15})', re.I)
COUNTRY = (("pakistan", "92"), ("united states", "1"), ("usa", "1"), ("texas", "1"), ("canada", "1"),
           ("united kingdom", "44"), ("uk", "44"), ("uae", "971"), ("india", "91"))


def reset():
    with LOCK:
        STATE.clear()
        STATE.update(running=False, stop=False, stage="Ready", log=[],
                     counts=dict(checked=0, good=0, written=0, whatsapp=0))


reset()


def log(msg):
    with LOCK:
        STATE["log"].append(time.strftime("%H:%M:%S  ") + msg)
        del STATE["log"][:-200]


def stage(s):
    with LOCK:
        STATE["stage"] = s


def bump(key):
    with LOCK:
        STATE["counts"][key] += 1


def stopped():
    return STATE.get("stop", False)


def wait(seconds):
    end = time.time() + seconds
    while time.time() < end and not stopped():
        time.sleep(1)


# ---------- Phone / WhatsApp helpers ----------
def country_code(location):
    l = (location or "").lower()
    for key, cc in COUNTRY:
        if re.search(r"\b" + key + r"\b", l):
            return cc
    return ""


def normalize_phone(raw, cc=""):
    """Returns digits with country code (the format wa.me needs), or '' if unsure."""
    d = re.sub(r"[^\d+]", "", (raw or "").split(";")[0])
    if not d:
        return ""
    if d.startswith("+"):
        d = d[1:]
    elif d.startswith("00"):
        d = d[2:]
    elif cc == "1":
        d = "1" + d if len(d) == 10 else d
        if not (len(d) == 11 and d.startswith("1")):
            return ""
    elif cc:
        d = cc + d.lstrip("0")
    else:
        return ""
    return d if 8 <= len(d) <= 15 else ""


# ---------- 1. Find businesses (OpenStreetMap, free) ----------
def find_candidates(btype, location, limit=400):
    g = requests.get("https://nominatim.openstreetmap.org/search",
                     params={"q": location, "format": "json", "limit": 1},
                     headers=UA, timeout=25).json()
    if not g:
        raise RuntimeError("Location not found: " + location)
    s, n, w, e = g[0]["boundingbox"]
    bb = f"({s},{w},{n},{e})"
    bt = btype.lower().strip()
    pairs = []
    for k, v in TAGS.items():
        if k in bt or bt in k:
            pairs += v
    if pairs:
        parts = "".join(f'nwr["{k}"="{v}"]{bb};' for k, v in dict.fromkeys(pairs))
    else:
        kw = re.sub(r"[^\w ]", "", bt)
        parts = f'nwr["name"~"{kw}",i]{bb};'
    q = f"[out:json][timeout:60];({parts});out center tags {limit};"
    data = None
    for attempt in range(2):
        for url in OVERPASS_URLS:
            try:
                rr = requests.post(url, data={"data": q}, headers=UA, timeout=90)
                if rr.status_code == 200:
                    data = rr.json()
                    break
                log(f"Map server busy ({rr.status_code}), trying another server.")
            except Exception as ex:
                log(f"Map server not responding ({str(ex)[:60]}), trying another server.")
        if data is not None:
            break
        time.sleep(5)
    if data is None:
        raise RuntimeError("The free map servers are busy right now. Please try again in 1-2 minutes.")
    out, seen = [], set()
    for el in data.get("elements", []):
        t = el.get("tags", {})
        name = t.get("name")
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        addr = ", ".join(x for x in [t.get("addr:housenumber"), t.get("addr:street"), t.get("addr:city")] if x)
        c = el.get("center") or el
        if not addr and c.get("lat"):
            addr = f'{c["lat"]:.5f}, {c["lon"]:.5f}'
        site = t.get("website") or t.get("contact:website") or t.get("url") or ""
        if site and not site.startswith("http"):
            site = "http://" + site
        out.append(dict(
            name=name, owner=t.get("owner") or t.get("operator") or "",
            email=(t.get("email") or t.get("contact:email") or "").split(";")[0].strip(),
            phone=t.get("phone") or t.get("contact:phone") or "",
            whatsapp=t.get("contact:whatsapp") or t.get("whatsapp") or "", wa_source="",
            address=addr, website=site,
            facebook=t.get("contact:facebook") or t.get("facebook") or "",
            instagram=t.get("contact:instagram") or t.get("instagram") or "",
            linkedin="", verified=False, note="", status="new", subject="", body=""))
    out.sort(key=lambda l: (not (l["email"] or l["phone"] or l["whatsapp"]), not l["website"]))
    return out


def fetch(url):
    try:
        r = requests.get(url, headers=UA, timeout=8)
        if r.ok:
            return r.text[:400000]
    except Exception:
        pass
    return ""


def clean_email(e):
    """Clean emails glued to nearby website text (e.g. Phone512Emailabc@x.comAddress)."""
    e = (e or "").strip().strip(".,;:()<>[]\"'")
    e = re.sub(r"^.*(?:Email|E-mail|Mail)(?=[a-z0-9][A-Za-z0-9._%+-]*@)", "", e)
    e = re.sub(r"^(?:Phone|Tel|Fax)?[0-9()\-+ ]{6,}(?=[A-Za-z])", "", e)
    e = re.sub(r"(?<=[a-z])(?:Address|Phone|Tel|Fax|Contact|Website|Email)$", "", e)
    return e


def enrich(lead):
    """Looks on the business website for an email, a WhatsApp link and social links."""
    site = lead["website"]
    if not site:
        return
    html = fetch(site)
    for path in ("/contact", "/contact-us"):
        if not lead["email"] and not EMAIL_RE.search(html or ""):
            html += fetch(site.rstrip("/") + path)
    if not lead["email"]:
        dom = re.sub(r"^https?://(www\.)?", "", site).split("/")[0].lower()
        found = [clean_email(m) for m in EMAIL_RE.findall(html)]
        found = [m for m in found if EMAIL_RE.fullmatch(m) and not any(b in m.lower() for b in BAD_EMAIL)]
        found.sort(key=lambda m: dom not in m.lower())
        if found:
            lead["email"] = found[0]
    if not lead["whatsapp"]:
        m = WA_RE.search(html)
        if m:
            lead["whatsapp"], lead["wa_source"] = m.group(1), "found on website"
    for key, rx in SOCIAL.items():
        if not lead[key]:
            for m in rx.findall(html):
                if "sharer" not in m and "plugins" not in m:
                    lead[key] = m
                    break


def verify_email(addr):
    if not EMAIL_RE.fullmatch(addr):
        return False, "invalid email format"
    dom = addr.split("@")[1]
    try:
        dns.resolver.resolve(dom, "MX", lifetime=6)
        return True, "domain accepts mail"
    except Exception:
        try:
            dns.resolver.resolve(dom, "A", lifetime=6)
            return True, "domain exists"
        except Exception:
            return False, "domain cannot receive mail"


def set_status(l):
    if l["verified"]:
        l["status"] = "email verified"
    elif l["whatsapp"]:
        l["status"] = "WhatsApp only (email invalid)" if l["email"] else "WhatsApp only"
    elif l["email"]:
        l["status"] = "invalid email"
    else:
        l["status"] = "no contact info"


def process(lead, cc=""):
    lead["email"] = clean_email(lead["email"])
    if any(b in lead["email"].lower() for b in BAD_EMAIL):
        lead["email"] = ""
    if lead["whatsapp"]:
        lead["whatsapp"] = normalize_phone(lead["whatsapp"], cc)
        if lead["whatsapp"]:
            lead["wa_source"] = "listed by the business"
    enrich(lead)
    if lead["email"]:
        lead["verified"], lead["note"] = verify_email(lead["email"])
    if not lead["whatsapp"]:
        num = normalize_phone(lead["phone"], cc)
        if num:
            lead["whatsapp"], lead["wa_source"] = num, "from phone number (may not use WhatsApp)"
    set_status(lead)


# ---------- 2. Write the email message (Gemini free tier) ----------
def write_email(lead, p):
    greet = f"Hi {lead['owner']}," if lead["owner"] else f"Hi {lead['name']} team,"
    prompt = (
        f"Write a short, friendly cold email (maximum 90 words) from {p['sender_name']} to "
        f"{lead['name']}, a {p['business_type']} business in {p['location']}.\n"
        f"What we offer: {p['offer']}\n"
        f"Start with exactly this greeting: {greet}\n"
        "Rules: no fake claims, no exaggerated promises, no placeholders, no signature, "
        "one soft call to action (ask them to reply).\n"
        "Output exactly in this format:\nSUBJECT: <under 8 words>\nBODY:\n<email body>")
    subject = body = ""
    key = os.environ.get("GEMINI_API_KEY")
    if key:
        model = os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": key}, timeout=40,
                json={"contents": [{"parts": [{"text": prompt}]}]})
            r.raise_for_status()
            txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            m = re.search(r"SUBJECT:\s*(.+?)\s*BODY:\s*(.+)", txt, re.S)
            if m:
                subject, body = m.group(1).strip(), m.group(2).strip()
        except Exception as ex:
            log(f"Gemini error ({lead['name']}): {str(ex)[:80]}. Using the simple template instead.")
    if not body:
        subject = f"Quick idea for {lead['name']}"
        body = (f"{greet}\n\n{p['offer']}\n\nIf this sounds useful, just reply to this email "
                "and I will share the details.")
    foot = f"\n\n{p['sender_name']}"
    if os.environ.get("SENDER_ADDRESS"):
        foot += "\n" + os.environ["SENDER_ADDRESS"]
    foot += "\n\nIf this is not relevant, reply \"no\" and I will not email you again."
    lead["subject"], lead["body"] = subject, body + foot


# ---------- Main job ----------
def run(p):
    try:
        reset()
        with LOCK:
            STATE.update(running=True)

        # Step 1: find NEW leads (businesses, emails and numbers already saved are skipped)
        if p["leads"] > 0:
            stage("Finding leads")
            log(f"Searching for {p['business_type']} in {p['location']}.")
            cands = find_candidates(p["business_type"], p["location"])
            keys, emails, numbers = store.known()
            fresh = [c for c in cands if store.biz_key(c["name"], c["address"]) not in keys]
            if len(fresh) < len(cands):
                log(f"Skipped {len(cands) - len(fresh)} businesses you already have saved.")
            log(f"Found {len(fresh)} new businesses. Now finding emails and WhatsApp numbers.")

            stage("Finding and verifying contacts")
            cc = country_code(p["location"])
            got, i = 0, 0
            while i < len(fresh) and got < p["leads"] and not stopped():
                chunk = fresh[i:i + 12]
                i += 12
                with ThreadPoolExecutor(8) as ex:
                    list(ex.map(lambda l: process(l, cc), chunk))
                for l in chunk:
                    bump("checked")
                    l["business_type"] = p["business_type"].strip().lower()
                    l["location"] = p["location"]
                    em = l["email"].lower()
                    if em and em in emails:  # this email is already saved: never use it twice
                        l["email"], l["verified"] = "", False
                    elif em:
                        emails.add(em)
                    if l["whatsapp"] and l["whatsapp"] in numbers:
                        l["whatsapp"], l["wa_source"] = "", ""
                    elif l["whatsapp"]:
                        numbers.add(l["whatsapp"])
                    set_status(l)
                    l["id"] = store.add(l)
                    if l["whatsapp"]:
                        bump("whatsapp")
                    if (l["verified"] or l["whatsapp"]) and got < p["leads"]:
                        got += 1
                        bump("good")
            log(f"{got} new leads saved (verified email or WhatsApp number).")

        # Step 2: write messages for saved leads that have a verified email but no message yet
        queue = store.need_email(p["business_type"], p["emails"])
        n = len(queue)
        log(f"Writing {n} email messages.")
        for idx, lead in enumerate(queue):
            if stopped():
                break
            stage(f"Writing email {idx + 1}/{n}")
            write_email(lead, dict(p, location=lead["location"] or p["location"]))
            store.update(lead["id"], subject=lead["subject"], body=lead["body"], status="email written")
            bump("written")
            if idx < n - 1 and os.environ.get("GEMINI_API_KEY"):
                wait(4)  # stays inside the free Gemini rate limit

        stage("Stopped" if stopped() else "Finished")
        log("Job finished." if not stopped() else "Stopped by you.")
    except Exception as ex:
        stage("Error")
        log("Error: " + str(ex)[:200])
    finally:
        with LOCK:
            STATE["running"] = False
