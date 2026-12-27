"""Événements de recrutement (insight days, journées découverte, webinaires, forums…) des sociétés suivies.

Une fois par jour :
  1. les « offres » qui sont en fait des événements (ex. Houlihan Lokey « Insight Day ») sont reprises ici ;
  2. les pages événements officielles de quelques banques sont lues (données structurées ou lignes datées).
Aucune date n'est inventée : sans date écrite, l'événement est marqué « date à confirmer ».
Si une page bloque le robot, on garde juste son lien.
Résultat : site/events.json
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import scrape as S  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "events.json"
NOW = datetime.now(timezone.utc)

PAGES = [  # pages événements officielles
    ("J.P. Morgan", "https://www.jpmorganchase.com/careers/events"),
    ("Goldman Sachs", "https://www.goldmansachs.com/careers/students/prepare"),
    ("Barclays", "https://search.jobs.barclays/insight-days"),
    ("UBS", "https://www.ubs.com/global/en/careers/early-careers/events.html"),
    ("Citi", "https://jobs.citi.com/early-id"),
    ("Commerzbank", "https://www.commerzbank.de/group/careers/events/"),
    ("IMC", "https://www.imc.com/eu/events"),
]
# pages officielles sans date lisible par le robot (site protégé, ou agenda réservé aux inscrits) : lien seulement
PAGES_LIEN = [
    ("Bloomberg", "https://www.bloomberg.com/professional/solutions/education/trading-challenge/"),
    ("BNP Paribas", "https://careers.cib.bnpparibas/spring-insight/"),
    ("Citadel", "https://www.citadel.com/careers/students"),
    ("Citadel Securities", "https://www.citadelsecurities.com/careers/programs-and-events"),
    ("DWS", "https://www.dws-earlycareers.groupgti.com/#events"),
    ("HSBC", "https://www.hsbc.com/careers/students-and-graduates/events"),
    ("Jane Street", "https://www.janestreet.com/join-jane-street/programs-and-events/"),
    ("Nomura", "https://www.nomura.com/careers/early-careers/insight-programs/"),
    ("Optiver", "https://www.optiver.com/join-us/events/"),
]
# flux d'événements des sites de candidature (Oleeo)
FLUX_TAL = [("Rothschild & Co", "rothschildandco"), ("Evercore", "evercore"), ("Moelis", "moelis-careers"), ("Jefferies", "jefferies")]

ONLINE_RE = re.compile(r"\bvirtual\b|online event|held online|takes place online|\bwebinar|webinaire|en ligne|virtuel|via zoom|via (?:ms |microsoft )?teams|livestream|digital event", re.I)
INPERSON_RE = re.compile(r"in[- ]person|on[- ]site|onsite|in our .{0,30}office|at our .{0,30}office|sur place|en présentiel|présentiel|face[- ]to[- ]face", re.I)
# programmes réservés à un public précis (on ne suppose rien sur toi : ils sont marqués « réservé », à toi de voir)
RESERVED_RE = re.compile(r"\bwomen\b|\bfemale\b|\bfemmes?\b|\bblack\b|hispanic|latin[ox]|\blgbt|\bpride\b|social mobility|mobilité sociale|"
                         r"lower[- ]income|low[- ]income|socio[- ]?economic|first[- ]generation|disabilit|handicap|neurodiver|veterans?\b|"
                         r"military|ethnic minorit|under-?represented|\bhbcu\b|indigenous|aboriginal", re.I)
AUD_RE = re.compile(r"[^.:!?\n]{0,120}\b(?:open to|eligib|graduating|penultimate|undergraduate|students? (?:in|from|of|who)|"
                    r"étudiant|year of study|ouvert aux|destiné aux|for students)[^.\n]{0,200}", re.I)
NOT_ME_RE = re.compile(r"high[- ]school|pre-?university|lycée|year[- ]1[23]\b|school[- ]leavers?|apprenti|\binvitation[- ]only|personally selected|first[- ]and second[- ]year|first[- ]or second[- ]year|1st[- ]year|"
                       r"first[- ]year students?|students? in (?:their|your) first year|a-levels?|sixth form|sophomore|freshm(?:a|e)n|first[- ]year (?:university|undergrad)|"
                       r"first year of (?:university|uni|undergrad|your degree)|\bmba\b|phd only|doctoral|u\.?s\.? (?:citizens?|universit|campus)|enrolled (?:at|in) a u\.?s|"
                       r"graduating (?:in )?(?:2025|2026)\b|veterans?\b", re.I)
ME_RE = re.compile(r"penultimate|all (?:university )?students|students (?:of|from) all|"
                   r"business school|grande[s]? écoles?|master'?s?|bac ?\+ ?[45]|gap year|césure|all degree", re.I)

MONTHS = S.START_MONTHS
_M = "|".join(sorted(MONTHS, key=len, reverse=True))
DATE_RES = [
    (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th|er)?\s+(" + _M + r")\.?,?\s+(20\d\d)\b", re.I), "dmy"),
    (re.compile(r"\b(" + _M + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)\b", re.I), "mdy"),
    (re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](20\d\d)\b"), "dnum"),
    (re.compile(r"\b(\d{1,2})-(" + _M + r")-(\d\d)\b", re.I), "dmy2"),
]


def parse_dates(txt):
    out = []
    for rx, kind in DATE_RES:
        for m in rx.finditer(txt or ""):
            try:
                if kind == "dmy":
                    d = datetime(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
                elif kind == "mdy":
                    d = datetime(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
                elif kind == "dnum":
                    d = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
                else:
                    d = datetime(2000 + int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
            except (ValueError, KeyError):
                continue
            out.append((m.start(), d.strftime("%Y-%m-%d"), m.group(0)))
    return sorted(out)


def reserved(text):
    m = RESERVED_RE.search(text or "")
    return m.group(0) if m else None


def is_online(title, txt):
    if INPERSON_RE.search(title) or INPERSON_RE.search(txt or ""):
        return bool(ONLINE_RE.search(title)) and not INPERSON_RE.search(title)
    return bool(ONLINE_RE.search(title) or ONLINE_RE.search(txt or ""))


def profile_ok(text, title=""):
    if re.search(r"(?i)\bapprenti", title):
        return False
    if reserved(title) or reserved((text or "")[:600]):
        return False  # réservé à un public précis
    no, yes = NOT_ME_RE.search(text or ""), ME_RE.search(text or "")
    if no and yes:
        return None  # signaux contraires : à vérifier
    if no:
        return False
    if yes:
        return True
    return None


def ev_id(*parts):
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


def from_offers(offers):
    evs = []
    for o in offers:
        if o.get("missing") or not (o.get("force") or S.is_event_title(o.get("title", ""))):
            continue
        try:
            desc, full = S.detail_text(o)
        except Exception:
            desc, full = "", ""
        txt = desc or full or ""
        # date de l'événement : une date écrite près de « event / takes place / date / le … », pas la date limite
        date = None
        for pos, iso_, raw in parse_dates(txt):
            ctx = txt[max(0, pos - 70):pos].lower()
            if re.search(r"deadline|apply by|closing|date limite|candidature|posted|publi", ctx):
                continue
            if iso_ >= NOW.strftime("%Y-%m-%d"):
                date = iso_
                break
        aud = AUD_RE.search(txt)
        evs.append({
            "id": ev_id(o["company"], o["url"]), "company": o["company"], "title": o.get("title_fr") or o["title"],
            "date": date, "place": "En ligne" if is_online(o["title"], txt[:4000]) else (o.get("city") or "Lieu à confirmer"),
            "online": is_online(o["title"], txt[:4000]), "deadline": o.get("deadline"),
            "reserved": reserved(o["title"]) or reserved(aud.group(0) if aud else ""),
            "audience": S.clean(aud.group(0))[:240] if aud else None, "url": o["url"], "src": "offre",
            "profile_ok": profile_ok(o["title"] + " " + (aud.group(0) if aud else "") + " " + txt[:4000], o["title"]),
        })
    return evs


def rendered_html(url):
    """Page affichée par JavaScript : on l'ouvre dans un vrai navigateur (Chromium du robot)."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(user_agent=S.UA, locale="en-GB")
        pg.goto(url, wait_until="domcontentloaded", timeout=45000)
        pg.wait_for_timeout(6000)
        for _ in range(4):  # charge la suite des listes
            pg.mouse.wheel(0, 4000)
            pg.wait_for_timeout(800)
        h = pg.content()
        b.close()
    return h


def from_page(company, url, render=False):
    html = rendered_html(url) if render else S.fetch_page(url, timeout=20)
    evs = []
    # 1) données structurées schema.org Event
    for blk in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(blk.strip())
        except Exception:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for it in items:
            if isinstance(it, dict) and "Event" in str(it.get("@type", "")):
                loc = it.get("location") or {}
                online = "Online" in str(it.get("eventAttendanceMode", "")) or (isinstance(loc, dict) and loc.get("@type") == "VirtualLocation")
                place = "En ligne" if online else (loc.get("name") if isinstance(loc, dict) else str(loc)) or "Lieu à confirmer"
                evs.append({"id": ev_id(company, it.get("url") or url, it.get("name", "")), "company": company, "title": S.clean(it.get("name", "")),
                            "date": (it.get("startDate") or "")[:10] or None, "place": place, "online": online, "deadline": None,
                            "audience": None, "url": it.get("url") or url, "src": "page", "reserved": reserved(it.get("name", "")),
                            "profile_ok": profile_ok(S.clean(it.get("description", "")), it.get("name", ""))})
    if evs:
        return evs
    lines = S.html_lines(html)
    # 2) date empilée (« FEBRUARY » / « 4 » / « 2027 ») puis titre, horaire, lieu, date limite (J.P. Morgan…)
    MON = r"(?i)^(january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)$"
    stacked = []
    for i in range(len(lines) - 3):
        if re.match(MON, lines[i]) and re.fullmatch(r"\d{1,2}", lines[i + 1]) and re.fullmatch(r"20\d\d", lines[i + 2]):
            ds = parse_dates(f"{lines[i + 1]} {lines[i]} {lines[i + 2]}")
            if not ds:
                continue
            title = lines[i + 3]
            nxt = lines[i + 4:i + 9]
            place = next((x for x in nxt if not re.search(r"\d{1,2}(:\d\d)?\s*(am|pm)|deadline|learn more|^\d", x, re.I) and len(x) > 3), None)
            dl = None
            for x in nxt:
                m = re.search(r"(?i)(?:registration|application)?\s*deadline\s*:?\s*(.+)", x)
                if m:
                    dd = parse_dates(m.group(1) + " " + lines[i + 2]) or parse_dates(m.group(1))
                    if dd:
                        dl = dd[0][1]
                        if dl > ds[0][1]:  # « Jan 15th » avant un événement de février 2027
                            dl = None
                    break
            near = " ".join(nxt)
            if ds[0][1] < NOW.strftime("%Y-%m-%d"):
                continue
            stacked.append({"id": ev_id(company, title, ds[0][1]), "company": company, "title": title, "date": ds[0][1],
                            "place": "En ligne" if is_online(title, near) else (place or "Lieu à confirmer"), "online": is_online(title, near),
                            "deadline": dl, "audience": None, "url": url, "src": "page", "reserved": reserved(title),
                            "profile_ok": profile_ok(title + " " + near, title)})
    if stacked:
        return stacked
    # 3) lignes datées (tableaux d'événements) : titre = ligne précédente
    for i, l in enumerate(lines):
        ds = parse_dates(l)
        if not ds or len(l) > 160 or re.search(r"(?i)\bwe found \d+|deadline|^\d+ (?:results|events)", l):
            continue
        rest = l.replace(ds[0][2], "").strip(" ,.-–:|")
        JUNK = r"(?i)^(learn more|we found|\d+ (results|events)|register|sign up|registration|deadline|apply|date|time|title|description|event link)"
        nxt = next((lines[j] for j in range(i + 1, min(len(lines), i + 3)) if 12 <= len(lines[j]) <= 140 and not parse_dates(lines[j])
                    and not re.match(JUNK, lines[j]) and not re.search(r"(?i)\d{1,2}(:\d\d)?\s*(am|pm)", lines[j])), None)
        prv = next((lines[j] for j in range(i - 1, max(-1, i - 4), -1) if 8 <= len(lines[j]) <= 120 and not parse_dates(lines[j])), None)
        bare = re.sub(r"(?i)learn more|read more|register now|en savoir plus", "", rest).strip(" ,.-–:|")
        if len(bare) < 4 and nxt and (not prv or re.match(JUNK, prv) or bare != rest):
            title = nxt  # date seule sur sa ligne, titre juste en dessous (J.P. Morgan)
            dlm = next((x for x in lines[i + 1:i + 7] if re.search(r"(?i)deadline", x)), None)
        else:
            dlm = None
            title = None
        title = title or (rest if len(rest) >= 25 else next((lines[j] for j in range(i - 1, max(-1, i - 4), -1) if 8 <= len(lines[j]) <= 120 and not parse_dates(lines[j])
                      and not re.match(r"(?i)^(date|time|title|description|event link|sign up|register)", lines[j])), None))
        if not title or re.match(r"(?i)^(we found|registration deadline|\d+ (results|events))", title):
            continue
        near = " ".join(lines[i:i + 4])
        if ds[0][1] < NOW.strftime("%Y-%m-%d"):
            continue
        dl = None
        if dlm:
            m = re.search(r"(?i)deadline\s*:?\s*(.+)", dlm)
            dd = parse_dates(m.group(1) + " " + ds[0][1][:4]) if m else None
            dl = dd[0][1] if dd and dd[0][1] <= ds[0][1] else None
        evs.append({"id": ev_id(company, title, ds[0][1]), "company": company, "title": title, "date": ds[0][1],
                    "place": "En ligne" if is_online(title, near) else next((re.sub(r"\s*\(.*", "", x)[:80] for x in lines[i + 1:i + 7] if len(x) < 140 and x != title
                                                                             and not re.search(r"(?i)deadline|\d\s*[ap]m\b", x) and any(rx.search(x) for _, rx in PAYS_RE)), "Lieu à confirmer"),
                    "online": is_online(title, near),
                    "deadline": dl, "audience": None, "url": url, "src": "page", "reserved": reserved(title),
                    "profile_ok": profile_ok(title + " " + near, title)})
    return evs


def from_morgan_stanley():
    """Morgan Stanley publie ses événements étudiants en JSON (la page elle-même refuse le navigateur sans tête)."""
    url = "https://www.morganstanley.com/web/career_services/webapp/service/careerservice/eventdetails.json?category=sg&lang=en"
    d = json.loads(S.fetch_page(url, timeout=25, accept="application/json"))
    out = []
    for x in d.get("eventResults", []):
        title = S.clean(x.get("eventTitle", ""))
        ds = parse_dates(x.get("eventStartDate", ""))
        if not title or not ds:
            continue
        dl = parse_dates(x.get("eventEndDate", ""))
        dl = dl[0][1] if dl and dl[0][1] <= ds[0][1] else None
        fmt = x.get("eventFormat", "") or ""
        online = bool(re.search(r"(?i)virtual", fmt)) and not re.search(r"(?i)in-person", fmt)
        aud = x.get("eventAudience") or None
        desc = S.clean(re.sub(r"<[^>]+>", " ", x.get("eventHtmlDescription") or x.get("eventDescription") or ""))
        ok = profile_ok(desc, title)
        if aud and re.search(r"(?i)pre-university|school|apprentice", aud + " " + title):
            ok = False
        elif ok and aud and re.search(r"(?i)undergraduate", aud) and not re.search(r"(?i)postgraduate|master", aud):
            ok = False  # réservé aux étudiants de licence / bachelor
        addr = re.sub(r"(?i)^\s*(?:location|lieu)\s*[:\-–]\s*", "", S.clean(x.get("eventAddress") or ""))
        if not addr or re.search(r"(?i)\bdate\b|\btime\b", addr) or len(addr) > 70:
            addr = x.get("eventCountry") or "Lieu à confirmer"
        place = "En ligne" if online else addr
        if re.search(r"(?i)in-person and virtual", fmt):
            place = (x.get("eventCountry") or "") + " + en ligne"
        out.append({"id": ev_id("Morgan Stanley", title, ds[0][1]), "company": "Morgan Stanley", "title": title, "date": ds[0][1],
                    "place": place, "online": online, "deadline": dl, "audience": aud,
                    "url": x.get("eventDetailUrl") or "https://www.morganstanley.com/careers/events-aggregate",
                    "src": "page", "reserved": reserved(title) or reserved(desc[:600]), "profile_ok": ok})
    return out


def from_tal(company, host):
    t = S.fetch_page(f"https://{host}.tal.net/vx/candidate/jobboard/vacancy/1/feed", timeout=25, accept="*/*")
    offers = []
    for e in t.split("<entry>")[1:]:
        title = S.clean((re.search(r"<title[^>]*>(.*?)</title>", e, re.S) or [0, ""])[1])
        link = re.search(r'<link[^>]+href="([^"]+)"', e)
        if title and link:
            offers.append({"company": company, "title": title, "url": link.group(1).replace("&amp;", "&").split("?")[0], "force": True})
    return from_offers(offers)


def from_deutsche():
    """Deutsche Bank publie son agenda étudiant en XML ; on ne garde que ce que la banque montre au public."""
    import html as H
    t = S.fetch_page("https://project-ouroboros-p-pub.s3.amazonaws.com/db/feeds/events.xml", timeout=40, accept="*/*")
    out = []
    for e in t.split("<event>")[1:]:
        def g(k):
            m = re.search(rf"<{k}>(.*?)</{k}>", e, re.S)
            return S.clean(H.unescape(m.group(1))) if m else ""
        title = g("event_name")
        if g("shown_externally") != "true" or re.search(r"(?i)interview|auswahltag|superday|dummy|assessment|test event|copy of", title):
            continue
        d, end = g("event_start_date_time")[:10], g("event_end_date_time")[:10]
        desc = S.clean(re.sub(r"<[^>]+>", " ", H.unescape(H.unescape((re.search(r"<external_description>(.*?)</external_description>", e, re.S) or [0, ""])[1]))))
        online = g("event_classification") == "Virtual"
        m = re.search(r"(?i)(?:rsvp|registration|application|anmelde|bewerbungs)\w*[ -]?(?:deadline|schluss|frist)\s*:?\s*(.{0,40})", desc)
        dl = parse_dates(m.group(1)) if m else []
        campus = g("event_classification") == "On Campus"
        a = AUD_RE.search(desc)
        out.append({"id": ev_id("Deutsche Bank", g("event_id")), "company": "Deutsche Bank", "title": re.sub(r"^Deutsche Bank\s*[-–|]\s*", "", title), "date": d,
                    **({"end": end} if end > d else {}), "place": "En ligne" if online else (g("location_location") or "Lieu à confirmer"), "online": online,
                    "country": {"United States": "États-Unis", "United Kingdom": "Royaume-Uni", "Germany": "Allemagne"}.get(g("country"), g("country")),
                    "deadline": dl[0][1] if dl and dl[0][1] <= d else None, "audience": S.clean(a.group(0))[:240] if a else ("Étudiants de l'université qui accueille l'événement" if campus else None),
                    "url": g("signup_link") or "https://careers.db.com/students-graduates/events/", "src": "page", "reserved": reserved(title) or reserved(desc[:600]),
                    "profile_ok": False if campus else profile_ok(title + " " + desc, title), **({"pub": "ecole"} if campus else {"pub": "invitation"} if re.search(r"(?i)invitation[- ]only|personally selected", desc) else {})})
    return out


CANDIDATS_RE = re.compile(r"(?i)portes ouvertes|concours|sesame|programme grande ecole|programme grande école|master in management|bachelor|nos programmes|admission|candidat|executive|mba")


def from_emlyon():
    """Agenda public d'emlyon : chaque carte est un lien /fr/agenda/… avec son titre et sa date."""
    url = "https://em-lyon.com/fr/agenda"
    h = rendered_html(url)
    parts = re.split(r'(?=<a\b[^>]+href="[^"]*/fr/agenda/[^"/?#]+")', h)
    out = {}
    for p in parts[1:]:
        link = "https://em-lyon.com" + re.search(r'href="[^"]*?(/fr/agenda/[^"/?#]+)', p).group(1)
        lines = [l for l in S.html_lines(p[:6000]) if l]
        txt = " ".join(lines[:14])
        ds = parse_dates(txt)
        title = next((l for l in lines if len(l) >= 14 and not parse_dates(l) and not re.match(r"(?i)campus|en savoir|langue|français|à partir|du |le ", l)), None)
        if not ds or not title or link in out:
            continue
        online = bool(re.search(r"(?i)en ligne|\bonline\b|webinaire", txt))
        place = re.search(r"(?i)campus (?:sur |de |d')?(Lyon|Paris|Shanghai|Casablanca|Bhubaneswar|Mumbai)", txt)
        cand = bool(CANDIDATS_RE.search(title + " " + link))
        out[link] = {"id": ev_id("emlyon", link), "company": "emlyon business school", "title": title[:160], "date": ds[0][1],
                     "place": "En ligne" if online and not place else (place.group(1) + " (campus)" if place else "Lieu à confirmer"), "online": online and not place,
                     "deadline": None, "audience": "Candidats aux programmes emlyon" if cand else None, "url": link, "src": "page", "reserved": None,
                     "profile_ok": False if cand else None, **({"pub": "candidats", "type": "Webinaire" if online else "Portes ouvertes"} if cand else {})}
    return list(out.values())


# Événements ajoutés à la main (vérifiés sur la page officielle) : gardés tant qu'ils ne sont pas passés
MANUAL = [
    {"company": "emlyon business school", "title": "Careers Forum emlyon 2027", "date": "2027-01-11", "end": "2027-01-14",
     "place": "Lyon (campus) · 14 janv. en ligne", "online": False, "deadline": None, "audience": "Étudiants emlyon (tous programmes)",
     "profile_ok": True, "reserved": None, "url": "https://em-lyon.com/fr/agenda/careers-forum",
     "note": "11 et 12 janv. : journées généralistes à Lyon · 13 janv. : journée Audit et Conseil · 14 janv. : journée tous secteurs en ligne. Inscription sur JobTeaser.",
     "sessions": [["2027-01-11", "2027-01-12", "Journées généralistes", "Campus de Lyon"], ["2027-01-13", "2027-01-13", "Journée Audit et Conseil", "Campus de Lyon"],
                  ["2027-01-14", "2027-01-14", "Journée tous secteurs", "En ligne"]]},
    {"company": "emlyon business school", "title": "Gap Year Jobdating emlyon", "date": "2027-03-09", "place": "Lyon (campus)", "online": False,
     "deadline": None, "audience": "Étudiants emlyon qui cherchent un stage de césure", "profile_ok": True, "reserved": None,
     "url": "https://em-lyon.com/entreprises/employabilite/evenements-recrutement/evenements-recrutement-finance-conseil",
     "note": "Job dating dédié à l'année de césure, 9 mars 2027 de 14 h à 17 h. Inscription sur JobTeaser."},
    # --- ajouts du 25/12/2026, chacun lu sur sa page officielle ---
    {"company": "emlyon business school", "title": "Forum Paris emlyon", "date": "2027-02-02", "place": "Paris (campus)", "type": "Forum / jobdating",
     "audience": "Étudiants emlyon, profils tech et data", "profile_ok": True, "note": "De 14 h à 17 h.", "url": "https://em-lyon.com/fr/entreprises/recruter/evenements/forums"},
    {"company": "emlyon business school", "title": "Working Abroad Jobdating emlyon", "date": "2027-02-10", "place": "En ligne", "online": True, "type": "Forum / jobdating",
     "audience": "Étudiants emlyon qui cherchent une expérience à l'international", "profile_ok": True, "note": "De 7 h à 21 h.", "url": "https://em-lyon.com/fr/entreprises/recruter/evenements/forums"},
    {"company": "emlyon business school", "title": "Semaine de l'apprentissage emlyon", "date": "2027-03-15", "end": "2027-03-18", "place": "Lyon (campus) · 18 mars en ligne", "type": "Forum / jobdating",
     "audience": "Étudiants emlyon qui cherchent un apprentissage", "profile_ok": False, "pub": "apprentis", "note": "15 et 16 mars : coaching · 17 mars : forum sur le campus · 18 mars : jobdating en ligne.",
     "url": "https://em-lyon.com/fr/entreprises/recruter/evenements/forums"},
    {"company": "Euronext", "title": "Euronext Trading Game 2026-2027", "date": "2026-10-05", "end": "2027-04-09", "place": "En ligne", "online": True, "type": "Concours", "country": "",
     "audience": "Étudiants du supérieur en Belgique, France, Grèce, Irlande, Italie, Norvège, Pays-Bas et Portugal", "profile_ok": True,
     "note": "Gratuit, seul ou en équipe de 5 à 7. Gagnants locaux le 16 avril, finales européennes les 28 et 29 avril 2027.", "url": "https://www.euronext.com/en/euronext-trading-game"},
    # --- ajouts du 27/12/2026, chacun lu sur sa page officielle ---
    {"company": "D. E. Shaw", "title": "Insight Programme 2027", "date": "2027-04-08", "place": "Londres", "type": "Insight day", "deadline": "2027-01-04",
     "audience": "Étudiants de licence ou de master d'une université européenne, diplômés en 2029, toutes filières", "profile_ok": None,
     "note": "Une journée. Ouvert seulement si ton diplôme est prévu en 2029.", "url": "https://campus.deshaw.com/"},
    {"company": "Commodity Trading Club", "title": "Commodities Outlook for 2027: Fundamental vs Technicals Perspective", "date": "2027-01-12", "place": "Londres (One Moorgate Place)", "type": "Conférence",
     "audience": "Professionnels du trading et du shipping, non-membres acceptés ; la page ne dit rien sur les étudiants", "profile_ok": None,
     "note": "De 18 h à 21 h. 40 £ pour les non-membres.", "url": "https://www.commoditytrading.club/ourspecialevents"},
    {"company": "Commodity Trading Club", "title": "Commodity New Year Party", "date": "2027-01-14", "place": "Genève (Rooftop 42)", "type": "Autre",
     "audience": "Professionnels du trading et du shipping, non-membres acceptés ; la page ne dit rien sur les étudiants", "profile_ok": None,
     "note": "Soirée de réseau, de 18 h à 22 h. 36 CHF pour les non-membres.", "url": "https://www.commoditytrading.club/ourspecialevents"},
    {"company": "CommodityThursdays", "title": "CommodityThursdays Paris", "date": "2027-02-04", "place": "Paris (lieu à confirmer)", "type": "Autre",
     "audience": "Professionnels du shipping et des matières premières ; la page ne dit rien sur les étudiants", "profile_ok": None,
     "note": "Soirée de réseau, de 18 h à 21 h. Places limitées.", "url": "https://commoditythursdays.com/"},
    {"company": "Commodity Trading Week", "title": "Commodity Trading Week Europe 2027 – Future Leaders Initiative", "date": "2027-05-19", "end": "2027-05-20", "place": "Londres (Stamford Bridge)", "type": "Conférence",
     "audience": "Entrées gratuites pour des étudiants choisis ; critères non précisés", "profile_ok": None,
     "note": "Demander une entrée étudiante aux organisateurs.", "url": "https://europe.commoditytradingweek.com/future-leaders-initiative"},
    {"company": "Optiver", "title": "FutureFocus Quants 2027", "date": "2027-05-10", "end": "2027-05-14", "place": "Amsterdam", "type": "Insight day", "deadline": "2027-02-01",
     "audience": "Étudiants d'une université de l'UE (hors Royaume-Uni et Irlande), diplômés en 2029, toutes formations", "profile_ok": None,
     "url": "https://www.optiver.com/join-us/jobs/trading/amsterdam/futurefocus-quants-2027/"},
    {"company": "IMC", "title": "Launchpad 2027", "date": "2027-04-20", "end": "2027-04-22", "place": "Lieu à confirmer", "country": "", "type": "Insight day",
     "audience": "Étudiants d'une université européenne, deux ans avant leur dernière année (informatique, maths, économétrie, ingénierie ou équivalent)", "profile_ok": None,
     "url": "https://www.imc.com/eu/careers/students-graduates/programs/launchpad"},
    {"company": "IMC", "title": "Accelerate 2027", "date": "2027-05-11", "end": "2027-05-13", "place": "Amsterdam", "type": "Insight day",
     "audience": "Étudiants en avant-dernière ou dernière année d'universités néerlandaises, belges ou allemandes", "profile_ok": False, "pub": "ecole",
     "url": "https://www.imc.com/eu/careers/students-graduates/programs/accelerate"},
    {"company": "BNP Paribas", "title": "Spring Insight 2027 – Global Banking et Global Markets", "when": "Du 5 au 8 ou du 12 au 15 avril 2027", "expire": "2027-06-30", "place": "Londres", "type": "Spring week",
     "audience": "1re année d'université, ou 2e année d'un cursus de 4 ans", "profile_ok": False, "pub": "annee", "note": "Programme de 4 jours. La semaine du 12 avril est celle des filières économie et finance.", "url": "https://careers.bnpparibas.co.uk/jobs/london-2027-spring-insight-global-markets/"},
    {"company": "Rothschild & Co", "title": "UK Global Advisory Spring Insight Programme 2027", "when": "Printemps 2027, date à confirmer", "expire": "2027-06-30", "place": "Londres", "type": "Spring week", "deadline": "2026-11-01",
     "audience": "1re année d'université, ou 2e année d'un cursus de 4 ans", "profile_ok": False, "pub": "annee", "note": "Programme de 4 jours.",
     "url": "https://www.rothschildandco.com/en/careers/students-and-graduates/opportunities/2027-uk-global-advisory-spring-insight-programme/"},
    {"company": "Rothschild & Co", "title": "UK Global Advisory Women's Horizon Insight Programme 2027", "when": "Printemps 2027, date à confirmer", "expire": "2027-06-30", "place": "Londres", "type": "Insight day",
     "audience": "Étudiantes, toutes années et Master", "profile_ok": False, "reserved": "Women", "note": "Programme de 4 jours, candidatures étudiées au fil de l'eau.",
     "url": "https://www.rothschildandco.com/en/careers/students-and-graduates/opportunities/ga2027-uk-global-advisory-womens-horizon-insight-programme-london/"},
    {"company": "Nomura", "title": "Discover Nomura 2027", "date": "2027-04-05", "end": "2027-04-06", "place": "Londres", "type": "Insight day",
     "audience": "Ouvert à tous les candidats selon la page de Nomura (critères précis à confirmer)", "profile_ok": None, "note": "Deux jours, non payés. Candidatures étudiées au fil de l'eau.",
     "url": "https://www.nomura.com/careers/early-careers/insight-programs/"},
    {"company": "Nomura", "title": "Women's Immersion Program 2027", "date": "2027-03-30", "end": "2027-04-09", "place": "Londres", "type": "Insight day", "reserved": "Women",
     "audience": "1re année d'un cursus de 3 ans ou 2e année d'un cursus de 4 ans, diplôme en 2029", "profile_ok": False, "url": "https://www.nomura.com/careers/early-careers/insight-programs/"},
    {"company": "Citadel", "title": "Discover Citadel – EMEA", "when": "Fin mars 2027", "month": "2027-03", "place": "Londres", "type": "Insight day", "deadline": "2027-01-29",
     "audience": "Étudiants undergraduate vivant en Europe, 18 ans ou plus, diplômés entre décembre 2028 et juin 2030", "profile_ok": None,
     "url": "https://www.citadel.com/careers/programs-and-events/discover-citadel/emea-apply/"},
    {"company": "Citadel", "title": "Fixed Income & Macro Central Bank Challenge – Londres", "date": "2027-04-15", "end": "2027-04-17", "place": "Londres", "type": "Concours", "deadline": "2027-01-29",
     "audience": "Étudiants de 1re et 2e année en maths, économie, statistiques, informatique ou autre filière scientifique", "profile_ok": None, "note": "Voyage et logement payés par Citadel.",
     "url": "https://www.citadel.com/careers/programs-and-events/the-fixed-income-macro-central-bank-challenge/"},
    {"company": "Citadel Securities", "title": "EMEA Quant Invitational", "when": "Mi-avril 2027", "month": "2027-04", "place": "Londres", "type": "Concours", "deadline": "2027-02-25",
     "audience": "Étudiants en avant-dernière année vivant en Europe, diplômés entre décembre 2027 et décembre 2028", "profile_ok": None,
     "url": "https://www.citadelsecurities.com/careers/programs-and-events/the-citadel-securities-quant-invitational/apply-emea-quant-invitational/"},
    {"company": "Rotman School of Management", "title": "Rotman International Trading Competition 2027", "date": "2027-02-18", "end": "2027-02-20", "place": "Toronto", "type": "Concours",
     "audience": "Équipes d'étudiants représentant leur université", "profile_ok": None, "note": "Inscription payante, par équipe : à voir avec l'école.", "url": "https://www.rotman.utoronto.ca/faculty-and-research/education-labs/bmo-financial-group-finance-research-and-trading-lab/rotman-international-trading-competition/registration/"},
    {"company": "LUISS · Rotman", "title": "Rotman European Trading Competition 2027", "place": "Rome", "type": "Concours",
     "audience": "Équipes d'écoles et d'universités européennes", "profile_ok": None, "note": "Les inscriptions 2027 ne sont pas encore ouvertes.", "url": "https://retc.luiss.it/registration/"},
    {"company": "CFA Institute", "title": "CFA Institute Research Challenge – finales régionales", "date": "2027-04-06", "end": "2027-04-09", "place": "Lieu à confirmer", "type": "Concours", "country": "",
     "audience": "Équipes de 3 à 5 étudiants inscrites par leur université à l'automne", "profile_ok": None, "note": "Finale mondiale à Singapour la semaine du 10 mai 2027.",
     "url": "https://www.cfainstitute.org/insights/events/research-challenge"},
    {"company": "Kellogg · Morgan Stanley", "title": "Sustainable Investing Challenge 2027", "date": "2027-04-16", "place": "Londres", "type": "Concours", "deadline": "2027-01-17",
     "audience": "Équipes d'étudiants de niveau master (graduate), monde entier", "profile_ok": None, "url": "https://www.sustainableinvestingchallenge.org/"},
    {"company": "ULI · Hines", "title": "ULI Hines Student Competition Europe 2027", "date": "2027-04-20", "place": "Londres", "type": "Concours", "deadline": "2027-02-01",
     "audience": "Équipes de 4 étudiants d'universités ou d'écoles de commerce européennes", "profile_ok": True, "note": "Finance et développement immobilier. Finale le 20 avril.",
     "url": "https://europe.uli.org/programmes/awards-and-competitions/ulihinesstudentcompetition/"},
    {"company": "McGill Investment Club", "title": "Global Stock Pitch Competition 2027", "date": "2027-03-20", "place": "En ligne", "online": True, "type": "Concours", "deadline": "2027-03-11",
     "audience": "Étudiants undergraduate du monde entier, seuls ou en équipe jusqu'à 4", "profile_ok": None,
     "note": "Inscriptions à partir du 8 janvier. La page cite aussi le 27 mars : date à vérifier. Frais de 80 $ CA pour les équipes retenues.", "url": "https://www.mcgillinvestmentclub.ca/global-stock-pitch"},
    {"company": "Georgia State University", "title": "Southeastern Hedge Fund Competition 2027", "date": "2027-04-29", "place": "Atlanta", "type": "Concours", "deadline": "2027-03-05",
     "audience": "Équipes de 1 à 5 étudiants du monde entier, avec un professeur de leur école", "profile_ok": True, "note": "Professeur référent à déclarer avant le 5 février.",
     "url": "https://robinson.gsu.edu/academic-departments/finance/southeastern-hedge-fund-competition/"},
    {"company": "University of Chicago", "title": "UChicago Trading Competition 2027", "date": "2027-04-09", "end": "2027-04-10", "place": "Chicago", "type": "Concours",
     "audience": "Étudiants d'universités américaines", "profile_ok": False, "pub": "ecole", "url": "https://tradingcompetition.uchicago.edu/"},
    {"company": "Jane Street", "title": "Bridge – Institutional Sales and Trading / Strategy and Product", "place": "Londres", "type": "Insight day",
     "audience": "Étudiants en 1re et 2e année d'université", "profile_ok": None, "note": "Une journée. Aucune date publiée : alerte par e-mail possible sur la page.",
     "url": "https://www.janestreet.com/join-jane-street/programs-and-events/bridge/"},
    {"company": "EDHEC", "title": "EDHEC Forum 2027", "date": "2027-01-08", "place": "Paris (Espace Champerret)", "type": "Forum / jobdating", "audience": "Étudiants de l'EDHEC", "profile_ok": False, "pub": "ecole",
     "url": "https://www.edhec.edu/en/agenda/edhec-forum-2027"},
    {"company": "Bank of America", "title": "2027 Spring Insight – Global Markets – London", "date": "2027-04-14", "place": "Londres", "online": False,
     "deadline": "2026-12-06", "audience": "Étudiants (au moins 18 ans)", "profile_ok": None, "reserved": None,
     "url": "https://careers.bankofamerica.com/en-us/students/job-detail/15295/2027-spring-insight-x2013-global-markets-x2013-london-london-united-kingdom",
     "note": "Job ID 15295 (JR-15295). Une journée sur le Global Markets à Londres. Candidatures annoncées jusqu'au 6 décembre 2026."},
]
# Relecture du 25/12/2026, page par page : qui peut s'inscrire. Clé = morceau de l'adresse (et du titre si la page en liste plusieurs).
# « 2029 » : ouvert aux diplômés de 2029 ; l'événement reste signalé comme ouvert, avec la condition écrite.
VERIF = [
    ("tByXeK4dZJwh7lZ", "", {"profile_ok": False, "audience": "Diplômés entre janvier 2026 et juillet 2028, dans les bureaux de Hong Kong"}),
    ("DdjSN5vhipIKMX6DOSB80w", "", {"profile_ok": True, "audience": "Étudiants de toutes les filières", "deadline": "2027-03-21", "note": "En ligne, présentation en allemand."}),
    ("em-lyon.com/fr/agenda/conference", "", {"profile_ok": False, "pub": "candidats", "audience": "Ouvert sur inscription, sans condition écrite ; soirée surtout pensée pour les futurs candidats Executive MBA"}),
    ("jpmorganchase.com/careers/events", "", {"profile_ok": None, "audience": "Événement aux États-Unis ; la page ne dit pas qui peut s'inscrire"}),
    ("rotman-international-trading-competition", "", {"profile_ok": True, "deadline": "2027-01-17", "audience": "Étudiants de licence ou de master, une seule équipe de 4 à 6 par université",
     "note": "En équipe, avec l'école. De 2 000 à 2 400 $ CA par équipe, plus 13 % de taxe."}),
    ("ulihinesstudentcompetition", "", {"profile_ok": None}),  # immobilier : ouvert, mais hors de son sujet
    ("entreprises/recruter/evenements/forums", "Forum Paris", {"profile_ok": None}),  # profils tech et data
    ("retc.luiss.it", "", {"profile_ok": True, "audience": "Équipes d'écoles et d'universités européennes"}),
    ("research-challenge", "", {"profile_ok": False, "audience": "Équipes gagnantes des finales locales de cette année"}),
    ("mcgillinvestmentclub", "", {"profile_ok": False, "audience": "Étudiants undergraduate (licence / bachelor) du monde entier, équipes de 1 à 4", "date": "2027-03-27",
     "note": "Finale en ligne le 27 mars. Inscriptions à partir du 8 janvier."}),
    ("discover-citadel/emea", "", {"profile_ok": False}),
    ("fixed-income-macro-central-bank", "", {"profile_ok": False, "pub": "annee"}),
    ("citadel-securities-quant-invitational", "", {"profile_ok": False}),
    ("nomura.com/careers/early-careers/insight-programs", "Discover Nomura", {"profile_ok": None, "deadline": "2027-01-10", "audience": "Diplôme prévu en 2029"}),
    ("nomura.com/careers/early-careers/insight-programs", "Discover Nomura", {"note": "Deux jours, non payés. Candidatures étudiées au fil de l'eau. Peut mener à un entretien rapide pour le summer 2028. Ouvert seulement si ton diplôme est prévu en 2029.",
     "url": "https://nomuracampus.tal.net/vx/lang-en-GB/mobile-0/appcentre-1/brand-4/candidate/so/pm/1/pl/1/opp/1478-2027-Discover-Nomura-Programme-Insight-Programme/en-GB"}),
    ("fidelityinternational", "Spring Insight", {"profile_ok": False, "pub": "annee", "deadline": "2027-01-31",
     "audience": "1re année d'un cursus de 3 ans ou 2e année d'un cursus de 4 ans, diplôme en 2029"}),
    ("sustainableinvestingchallenge", "", {"profile_ok": True}),
    ("programs/launchpad", "", {"profile_ok": False}),
    ("futurefocus-quants", "", {"profile_ok": None, "note": "Ouvert seulement si ton diplôme est prévu en 2029."}),
    ("imc/jobs/4787218101", "", {"profile_ok": None, "audience": "30 étudiants choisis par IMC ; la page ne donne pas d'autre critère"}),
    ("janestreet.com/join-jane-street/programs-and-events/bridge", "", {"profile_ok": None, "date": "2027-04-01", "end": "2027-04-03", "deadline": "2027-01-03",
     "audience": "1re et 2e année d'université, diplôme en 2029", "note": "Deux parcours à Londres, dont Institutional Sales and Trading. Voyage et logement payés. « 1re et 2e année » vise en principe la licence : à demander à Jane Street."}),
    ("point72/jobs/8974521002", "", {"profile_ok": None, "audience": "Diplôme prévu entre décembre 2028 et juillet 2029", "note": "Ouvert seulement si ton diplôme tombe dans cette période. S'inscrire ne garantit pas d'être invité."}),
    ("ga2027-uk-global-advisory-womens-horizon", "", {"deadline": "2026-11-01"}),
]


def relu(e):
    """Applique la relecture : ce qui est écrit sur la page officielle passe avant la lecture automatique."""
    for cle, titre, champs in VERIF:
        if cle in (e.get("url") or "") and titre.lower() in (e.get("title") or "").lower():
            e.update(champs)
            if champs.get("date"):
                e.pop("month", None)
    if (e.get("company"), (e.get("title") or "")[:22]) == ("Morgan Stanley", "2027 Technology Spring"):
        e["profile_ok"] = False


OPEN_RE = re.compile(r"(?i)applications?\b.{0,80}\b(?:will )?(?:open|opening)\b|opening of applications|ouverture des candidatures|candidatures (?:ouvrent|ouvriront)|now open")


def extra():
    """Événements trouvés par la recherche web de la semaine (scraper/events_extra.json) : page officielle obligatoire."""
    try:
        L = json.loads((ROOT / "scraper" / "events_extra.json").read_text(encoding="utf-8"))
    except Exception:
        return []
    return [e for e in L if e.get("company") and e.get("title") and str(e.get("url", "")).startswith("https://")]


PAYS = [("France", r"\b(?:paris|lyon|lille|nice|marseille|la d[ée]fense|france)\b"), ("Royaume-Uni", r"\b(?:london|londres|glasgow|edinburgh|birmingham|belfast|sheffield|bournemouth|manchester|united kingdom|uk|england|scotland)\b"),
        ("Allemagne", r"\b(?:frankfurt|francfort|berlin|munich|m[üu]nchen|bielefeld|d[üu]sseldorf|hamburg|germany|allemagne|deutschland)\b"),
        ("Pays-Bas", r"\b(?:amsterdam|rotterdam|utrecht|netherlands|pays-bas)\b"), ("Suisse", r"\b(?:zurich|z[üu]rich|geneva|gen[èe]ve|switzerland|suisse|basel)\b"),
        ("Italie", r"\b(?:rome|roma|milan|milano|italy|italie)\b"), ("Espagne", r"\b(?:madrid|barcelon[ae]|spain|espagne)\b"), ("Danemark", r"\b(?:aarhus|copenhag(?:en|ue)|denmark|danemark)\b"),
        ("Suède", r"\b(?:stockholm|sweden|su[èe]de)\b"), ("Irlande", r"\b(?:dublin|ireland|irlande)\b"), ("Luxembourg", r"\bluxembourg\b"), ("Pologne", r"\b(?:warsaw|varsovie|krakow|poland|pologne)\b"),
        ("Canada", r"\b(?:toronto|montr[ée]al|canada|vancouver)\b"), ("Hong Kong", r"\bhong kong\b"), ("Singapour", r"\bsingapou?re?\b"), ("Japon", r"\b(?:tokyo|japan|japon)\b"),
        ("Inde", r"\b(?:mumbai|bengaluru|bangalore|india|inde)\b"), ("Australie", r"\b(?:sydney|melbourne|australia|australie)\b"),
        ("États-Unis", r"\b(?:new york|nyc|chicago|atlanta|boston|houston|columbus|delaware|jersey city|cary|jacksonville|united states|usa|u\.s\.)(?!\w)")]
PAYS_RE = [(n, re.compile(rx, re.I)) for n, rx in PAYS]
TYPES = [("Spring week", r"spring (?:week|insight|into)"), ("Concours", r"challenge|competition|concours|hackathon|datathon|trading game|invitational|\bcase\b"),
         ("Forum / jobdating", r"\bforum\b|job ?dating|job fair|career(?:s)? (?:fair|mosaic|forum)|salon"), ("Webinaire", r"webinar|webinaire"),
         ("Soirée de recrutement", r"networking|coffee chat|meet ?up|evening|soir[ée]e|dinner|cocktail|reception|afterwork|morning@"),
         ("Conférence", r"conf[ée]rence|summit|talk|panel|speaker"), ("Insight day", r"insight|discover|open (?:day|house)|bootcamp|immersion|step in|academy|journ[ée]e")]
TYPES_RE = [(n, re.compile(rx, re.I)) for n, rx in TYPES]


def complete(e):
    """Type, pays, mois et public de chaque événement : déduits de ce qui est écrit, jamais inventés."""
    t = e.get("title", "")
    if not e.get("type"):
        e["type"] = next((n for n, rx in TYPES_RE if rx.search(t)), None) or ("Webinaire" if e.get("online") else "Autre")
    t = e["title"] = re.sub(r"\s*\|\s*IMC Trading$", "", t)
    if "country" not in e:
        e["country"] = next((n for n, _ in PAYS if n.lower() in (e.get("place") or "").lower()), None)
    if e["country"] is None:
        e["country"] = next((n for n, rx in PAYS_RE if rx.search(e.get("place") or "")), None) or next((n for n, rx in PAYS_RE if rx.search(t)), "")
    if not e.get("month") and e.get("date"):
        e["month"] = e["date"][:7]
    txt = f"{t} {e.get('audience') or ''}"
    if not e.get("pub"):
        if re.search(r"(?i)apprenti", t):
            e["pub"] = "apprentis"
        elif re.search(r"(?i)year[- ]1[23]\b|pre-?university|high[- ]school|lyc[ée]e|school[- ]leaver|sixth form", txt):
            e["pub"] = "lyceens"
        elif re.search(r"(?i)apprenti", txt):
            e["pub"] = "apprentis"
        elif e.get("reserved"):
            e["pub"] = "reserve"
    if e["type"] == "Spring week" and e.get("profile_ok") and e.get("src") in ("offre", "page"):
        e["profile_ok"] = None  # souvent réservé aux premières années d'université : à vérifier sur la page
    if e.get("pub") in ("lyceens", "apprentis", "ecole", "candidats", "invitation"):
        e["profile_ok"] = False
    return e


def main():
    prev = {}
    try:
        prev = {e["id"]: e for e in json.loads(OUT.read_text(encoding="utf-8")).get("events", [])}
    except Exception:
        pass
    offers = json.loads((ROOT / "site" / "offers.json").read_text(encoding="utf-8"))["offers"]
    evs = from_offers(offers)
    pages = []
    try:
        got = from_morgan_stanley()
        pages.append({"company": "Morgan Stanley", "url": "https://www.morganstanley.com/careers/events-aggregate", "ok": bool(got), "n": len(got),
                      "how": "données du site", "error": None if got else "aucun événement à venir"})
        evs += got
    except Exception as e:
        pages.append({"company": "Morgan Stanley", "url": "https://www.morganstanley.com/careers/events-aggregate", "ok": False, "n": 0,
                      "error": f"page bloquée ou illisible ({str(e)[:60]})"})
    for company, url in PAGES:
        try:
            got = from_page(company, url)
            how = "page"
            if not got:  # affichée par JavaScript : lecture avec le navigateur
                got = from_page(company, url, render=True)
                how = "navigateur"
            pages.append({"company": company, "url": url, "ok": bool(got), "n": len(got),
                          "how": how, "error": None if got else "page lue (y compris avec le navigateur) mais aucun événement daté à venir"})
            evs += got
        except Exception as e:
            pages.append({"company": company, "url": url, "ok": False, "n": 0, "error": f"page bloquée ou illisible ({str(e)[:60]})"})
    for company, fn, url, args in [("Deutsche Bank", from_deutsche, "https://careers.db.com/students-graduates/events/", ()), ("emlyon business school", from_emlyon, "https://em-lyon.com/fr/agenda", ())] + \
            [(c, from_tal, f"https://{h}.tal.net/vx/candidate/jobboard/vacancy/1/adv/", (c, h)) for c, h in FLUX_TAL]:
        try:
            got = fn(*args)
            pages.append({"company": company, "url": url, "ok": bool(got), "n": len(got), "how": "données du site", "error": None if got else "aucun événement à venir"})
            evs += got
        except Exception as e:
            pages.append({"company": company, "url": url, "ok": False, "n": 0, "error": f"page bloquée ou illisible ({str(e)[:60]})"})
    pages += [{"company": c, "url": u, "ok": False, "n": 0, "how": "lien", "error": "à consulter directement"} for c, u in PAGES_LIEN]
    manual = [{"date": None, "deadline": None, "reserved": None, "online": False, **m} for m in MANUAL + extra()]
    known_urls = {m["url"] for m in manual}
    evs = [e for e in evs if e["url"] not in known_urls]  # la fiche vérifiée à la main passe avant la lecture automatique
    for m in manual:
        e = dict(m)
        e["id"] = ev_id(e["company"], e["title"], e["date"] or e.get("month") or "")
        e["src"] = "manuel"
        evs.append(e)
    for e in evs:  # « Les candidatures ouvrent le… » : ce n'est pas un événement, rangé à part
        complete(e)
        relu(e)
        if e.get("date"):
            e["month"] = e["date"][:7]
        e["kind"] = "ouverture" if OPEN_RE.search(e.get("title", "")) else "evenement"
    today = NOW.strftime("%Y-%m-%d")
    out, seen = [], set()
    for e in evs:
        if e["id"] in seen or ((e.get("end") or e.get("date")) and (e.get("end") or e["date"]) < today):
            continue  # les événements passés disparaissent
        if not e.get("date") and ((e.get("month") or "9") < today[:7] or (e.get("expire") or "9") < today):
            continue
        if e.get("deadline") and e["deadline"] < today and not (e.get("date") or e.get("when")):
            continue
        seen.add(e["id"])
        e["first_seen"] = prev.get(e["id"], {}).get("first_seen") or NOW.isoformat(timespec="seconds")
        out.append(e)
    # inscriptions closes : tout en bas
    out.sort(key=lambda e: (bool(e.get("deadline") and e["deadline"] < today), max(e["date"], today) if e.get("date") else (e["month"] + "-32") if e.get("month") else "9999", e["company"]))
    OUT.write_text(json.dumps({"updated": NOW.isoformat(timespec="seconds"), "events": out, "pages": sorted(pages, key=lambda p: p["company"].lower())}, ensure_ascii=False, indent=0),
                   encoding="utf-8")
    print(f"Événements : {len(out)} ; pages lues : {sum(p['ok'] for p in pages)}/{len(pages)}")


if __name__ == "__main__":
    main()
