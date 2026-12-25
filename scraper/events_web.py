"""Recherche web de la semaine : nouveaux événements étudiants en finance (marchés et finance d'entreprise), monde entier.

Une fois par semaine, quelques recherches publiques (flux RSS de Bing). On ne garde un résultat que si :
  - la page est officielle (site d'une société suivie, ou d'une université pour les concours) ;
  - son titre est bien celui d'un événement ;
  - une date à venir y est écrite.
Tout le reste est jeté. Rien n'est deviné : ce qui manque reste « à confirmer ».
"""
from __future__ import annotations

import re
import time
import urllib.parse
from datetime import timedelta

import yaml

import events as E

S = E.S
ANNEE = (E.NOW + timedelta(days=60)).year
RECHERCHES = [q.format(a=ANNEE) for q in (
    "student trading competition {a} registration university", "investment competition students {a} apply finals", "stock pitch competition {a} students",
    "M&A case competition {a} students registration", "insight day {a} investment bank students London apply", "insight programme {a} global markets sales trading students",
    "spring insight programme {a} asset management", "student event {a} hedge fund trading firm Europe apply", "commodities trading insight event students {a}",
    "bank recruitment event students {a} Paris", "webinar careers investment banking students {a} register", "virtual insight event global markets students {a}",
    "jobdating finance étudiants {a}", "forum recrutement finance étudiants {a} Paris", "webinaire carrières banque de financement étudiants {a}",
    "soirée recrutement salle des marchés étudiants {a}", "journée découverte banque d'investissement étudiants {a}", "concours trading étudiants {a}",
    "Bewerbertag Investmentbanking Studierende {a} Frankfurt", "student insight event private banking Zurich Geneva {a}")]
CONCOURS_RE = re.compile(r"(?i)competition|challenge|concours|trading game|stock pitch")
JETER_RE = re.compile(r"(?i)\b(?:apply for (?:the )?(?:msc|master)|admissions?|news|press release|communiqu[ée]|results|résultats|winners?|recap|blog|podcast|20(?:1\d|2[0-5]))\b")


def domaines():
    d = set()
    for s in yaml.safe_load(S.SOURCES_FILE.read_text(encoding="utf-8"))["sources"]:
        if s.get("domain"):
            d.add((s["domain"].lower(), s["name"]))
        h = urllib.parse.urlparse(s.get("careers", "")).netloc.lower().removeprefix("www.")
        if h.endswith(".tal.net") or (h and not re.search(r"myworkdayjobs|greenhouse|lever\.co|smartrecruiters|ashbyhq|oraclecloud|successfactors|avature|groupgti", h)):
            d.add((h, s["name"]))
    return d


def officiel(url, dom):
    h = urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")
    for x, nom in dom:
        if h == x or h.endswith("." + x):
            return nom
    if re.search(r"\.edu$|\.edu\.[a-z]{2}$|\.ac\.[a-z]{2}$", h):
        return "école"
    return None


def chercher(q):
    x = S.fetch_page("https://www.bing.com/search?format=rss&count=30&q=" + urllib.parse.quote(q), timeout=25, accept="application/rss+xml,*/*")
    return [(S.clean(m[0]), m[1].replace("&amp;", "&").strip()) for m in re.findall(r"<item>.*?<title>(.*?)</title>.*?<link>(.*?)</link>", x, re.S)]


def lire(url, nom, titre_moteur):
    h = S.fetch_page(url, timeout=25)
    m = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', h) or re.search(r"<title[^>]*>(.*?)</title>", h, re.S)
    titre = re.split(r"\s+[|–—]\s+", S.clean(m.group(1)) if m else titre_moteur)[0][:140]
    if nom == "école" and not CONCOURS_RE.search(titre):
        return None
    if not (S.is_event_title(titre) or CONCOURS_RE.search(titre)) or JETER_RE.search(titre):
        return None
    txt = " ".join(S.html_lines(h))[:20000]
    today = E.NOW.strftime("%Y-%m-%d")
    date = deadline = None
    for pos, d, raw in E.parse_dates(txt):
        av = txt[max(0, pos - 70):pos].lower()
        if re.search(r"deadline|apply by|closing|date limite|clos|bewerbungsschluss|until|jusqu", av):
            deadline = deadline or (d if d >= today else None)
        elif d >= today and not re.search(r"graduat|dipl[ôo]m|posted|publi|copyright|updated", av):
            date = date or d
    if not date or (deadline and deadline > date):
        return None
    a = E.AUD_RE.search(txt)
    if nom == "école":
        nom = S.clean((re.search(r'<meta[^>]+property="og:site_name"[^>]+content="([^"]+)"', h) or [0, urllib.parse.urlparse(url).netloc.removeprefix("www.")])[1])
    lieu = next((n for n, rx in E.PAYS_RE if rx.search(titre)), None)
    online = E.is_online(titre, txt[:3000])
    return {"company": nom, "title": titre, "date": date, "deadline": deadline, "place": "En ligne" if online else "Lieu à confirmer", "online": online,
            **({"country": lieu} if lieu else {}), "audience": S.clean(a.group(0))[:240] if a else None, "url": url, "reserved": E.reserved(titre),
            "profile_ok": E.profile_ok(titre + " " + (a.group(0) if a else "") + " " + txt[:3000], titre), "note": "Trouvé par la recherche web de la semaine : vérifie les détails sur la page officielle."}


def main():
    dom, vus, out, n = domaines(), set(), [], 0
    for q in RECHERCHES:
        try:
            res = chercher(q)
        except Exception as e:
            print(f"Recherche « {q} » : {str(e)[:60]}")
            continue
        n += len(res)
        for titre, url in res:
            nom = officiel(url, dom)
            if not nom or url in vus or len(vus) > 120:
                continue
            vus.add(url)
            try:
                e = lire(url, nom, titre)
            except Exception:
                continue
            if e:
                out.append(e)
        time.sleep(2)
    print(f"Recherche web : {n} résultats, {len(vus)} pages officielles lues, {len(out)} événements retenus")
    return out
