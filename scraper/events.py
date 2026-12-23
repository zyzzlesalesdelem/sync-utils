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
]

ONLINE_RE = re.compile(r"\bvirtual\b|online event|held online|takes place online|\bwebinar|webinaire|en ligne|virtuel|via zoom|via (?:ms |microsoft )?teams|livestream|digital event", re.I)
INPERSON_RE = re.compile(r"in[- ]person|on[- ]site|onsite|in our .{0,30}office|at our .{0,30}office|sur place|en présentiel|présentiel|face[- ]to[- ]face", re.I)
# programmes réservés à un public précis (on ne suppose rien sur toi : ils sont marqués « réservé », à toi de voir)
RESERVED_RE = re.compile(r"\bwomen\b|\bfemale\b|\bfemmes?\b|\bblack\b|hispanic|latin[ox]|\blgbt|\bpride\b|social mobility|mobilité sociale|"
                         r"lower[- ]income|low[- ]income|socio[- ]?economic|first[- ]generation|disabilit|handicap|neurodiver|veterans?\b|"
                         r"military|ethnic minorit|under-?represented|\bhbcu\b|indigenous|aboriginal", re.I)
AUD_RE = re.compile(r"[^.:!?\n]{0,120}\b(?:open to|eligib|graduating|penultimate|undergraduate|students? (?:in|from|of|who)|"
                    r"étudiant|year of study|ouvert aux|destiné aux|for students)[^.\n]{0,200}", re.I)
NOT_ME_RE = re.compile(r"high school|lycée|year 1[23]\b|a-levels?|sixth form|sophomore|freshm(?:a|e)n|first[- ]year (?:university|undergrad)|"
                       r"first year of (?:university|uni|undergrad|your degree)|\bmba\b|phd only|doctoral|u\.?s\.? (?:citizens?|universit|campus)|enrolled (?:at|in) a u\.?s|"
                       r"graduating (?:in )?(?:2025|2026)\b|veterans?\b", re.I)
ME_RE = re.compile(r"penultimate|graduating (?:in |between )?(?:.{0,20})?(?:2028|2029)|all (?:university )?students|students (?:of|from) all|"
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
        if o.get("missing") or not S.is_event_title(o.get("title", "")):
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
                    "place": "En ligne" if is_online(title, near) else "Lieu à confirmer", "online": is_online(title, near),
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
            ok = None  # réservé aux étudiants de licence/bachelor : à vérifier pour un étudiant en Grande École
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
    {"company": "Bank of America", "title": "2027 Spring Insight – Global Markets – London", "date": "2027-04-14", "place": "Londres", "online": False,
     "deadline": "2026-12-06", "audience": "Étudiants (au moins 18 ans)", "profile_ok": None, "reserved": None,
     "url": "https://careers.bankofamerica.com/en-us/students/job-detail/15295/2027-spring-insight-x2013-global-markets-x2013-london-london-united-kingdom",
     "note": "Job ID 15295 (JR-15295). Une journée sur le Global Markets à Londres. Candidatures annoncées jusqu'au 6 décembre 2026 : vérifie sur la page si elles sont encore ouvertes."},
]
OPEN_RE = re.compile(r"(?i)applications?\b.{0,80}\b(?:will )?(?:open|opening)\b|opening of applications|ouverture des candidatures|candidatures (?:ouvrent|ouvriront)|now open")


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
    for m in MANUAL:
        e = dict(m)
        e["id"] = ev_id(e["company"], e["title"], e["date"])
        e["src"] = "manuel"
        evs.append(e)
    for e in evs:  # « Les candidatures ouvrent le… » : ce n'est pas un événement, rangé à part
        e["kind"] = "ouverture" if OPEN_RE.search(e.get("title", "")) else "evenement"
    today = NOW.strftime("%Y-%m-%d")
    out, seen = [], set()
    for e in evs:
        if e["id"] in seen or ((e.get("end") or e.get("date")) and (e.get("end") or e["date"]) < today):
            continue  # les événements passés disparaissent
        if e.get("deadline") and e["deadline"] < today and not e.get("date"):
            continue
        seen.add(e["id"])
        e["first_seen"] = prev.get(e["id"], {}).get("first_seen") or NOW.isoformat(timespec="seconds")
        out.append(e)
    out.sort(key=lambda e: (e.get("date") or "9999", e["company"]))
    OUT.write_text(json.dumps({"updated": NOW.isoformat(timespec="seconds"), "events": out, "pages": pages}, ensure_ascii=False, indent=0),
                   encoding="utf-8")
    print(f"Événements : {len(out)} ; pages lues : {sum(p['ok'] for p in pages)}/{len(pages)}")


if __name__ == "__main__":
    main()
