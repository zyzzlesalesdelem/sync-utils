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
    ("Morgan Stanley", "https://www.morganstanley.com/careers/events-aggregate"),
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
    # 2) lignes datées (tableaux d'événements) : titre = ligne précédente
    lines = S.html_lines(html)
    for i, l in enumerate(lines):
        ds = parse_dates(l)
        if not ds or len(l) > 160:
            continue
        rest = l.replace(ds[0][2], "").strip(" ,.-–:|")
        title = l if len(rest) >= 25 else next((lines[j] for j in range(i - 1, max(-1, i - 4), -1) if 8 <= len(lines[j]) <= 120 and not parse_dates(lines[j])
                      and not re.match(r"(?i)^(date|time|title|description|event link|sign up|register)", lines[j])), None)
        if not title:
            continue
        near = " ".join(lines[i:i + 4])
        if ds[0][1] < NOW.strftime("%Y-%m-%d"):
            continue
        evs.append({"id": ev_id(company, title, ds[0][1]), "company": company, "title": title, "date": ds[0][1],
                    "place": "En ligne" if is_online(title, near) else "Lieu à confirmer", "online": is_online(title, near),
                    "deadline": None, "audience": None, "url": url, "src": "page", "reserved": reserved(title),
                    "profile_ok": profile_ok(title + " " + near, title)})
    return evs


def main():
    prev = {}
    try:
        prev = {e["id"]: e for e in json.loads(OUT.read_text(encoding="utf-8")).get("events", [])}
    except Exception:
        pass
    offers = json.loads((ROOT / "site" / "offers.json").read_text(encoding="utf-8"))["offers"]
    evs = from_offers(offers)
    pages = []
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
    today = NOW.strftime("%Y-%m-%d")
    out, seen = [], set()
    for e in evs:
        if e["id"] in seen or (e.get("date") and e["date"] < today):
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
