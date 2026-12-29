"""Récupère les offres de stage sur les sites carrières et met à jour site/offers.json.

Lancement :  python scraper/scrape.py                # toutes les sociétés
             python scraper/scrape.py "Jane Street"  # une seule (pour tester)
"""
from __future__ import annotations
import html as _html

import asyncio
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.error
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = ROOT / "scraper" / "sources.yaml"
OFFERS_FILE = ROOT / "site" / "offers.json"
UA = "Mozilla/5.0 (compatible; StageRadar/1.0; suivi personnel d'offres de stage)"
MISSING_RUNS_BEFORE_REMOVAL = 3
KNOWN_SEED = json.loads((Path(__file__).parent / "known_seed.json").read_text(encoding="utf-8")) if (Path(__file__).parent / "known_seed.json").exists() else {}  # offres retirées avant que le robot ne garde leur date d'origine
LIFE = {}
NOW = datetime.now(timezone.utc)
# passage complet (sites ouverts dans un navigateur) seulement 3 fois par jour, sinon passage rapide (API)
FULL = os.environ.get("FULL", "1") == "1"
# lancement manuel (« Run workflow » après une modification) : on relit TOUTES les annonces d'un coup, pour voir le résultat tout de suite
MANUAL = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
# LOCAL=1 : lancé depuis le Mac de Mathis pour les sites qui bloquent les serveurs (marqués local: true)
LOCAL = os.environ.get("LOCAL") == "1"
LOCAL_FILE_NAME = "offers_local.json"
LOCAL_MAX_AGE_H = 36
DATE_CHECKS_PER_RUN = 80
PAGE_INFO_PER_RUN = 120

# ============================================================ classification

INTERN_RE = re.compile(
    r"\b(intern|interns|internship|internships|stages?|stagiaires?|trainee|summer analyst|summer associate|"
    r"summer|off[- ]?cycle|praktikum|praktikant|c[ée]sure|gap year|placement|working student|werkstudent|"
    r"alternance|alternant|apprenti|apprentice|v\.?i\.?e\.?|insight|spring week|fin d.[ée]tudes)\b", re.I)
NOT_INTERN_RE = re.compile(r"\b(senior|vice president|\bvp\b|director|managing director|head of|lead|principal)\b", re.I)

PROGRAMMES = [
    ("Fin d'études", r"fin d.[ée]tudes|end[- ]of[- ]studies|final[- ]year internship|graduation internship"),
    ("Césure", r"c[ée]sure|gap year"),
    ("Working student", r"working student|werkstudent"),
    ("Spring", r"spring (week|insight|internship|program)|insight (week|program|day)"),
    ("Summer Associate", r"summer associate"),
    ("Summer Analyst", r"summer (analyst|intern|internship)|internship program(me)?|\bsummer\b"),
    ("Off-cycle", r"off[- ]?cycle|seasonal"),
    ("Placement", r"placement|industrial year|sandwich"),
    ("Alternance", r"alternan|apprenti|apprentice|work[- ]study"),
    ("VIE", r"\bv\.?i\.?e\.?\b|volontariat international|international volunteer"),
    ("Stage", r"intern|stage|stagiaire|trainee|praktik|c[ée]sure|gap year|working student|werkstudent"),
]
PROGRAMMES_RE = [(n, re.compile(rx, re.I)) for n, rx in PROGRAMMES]

STRUCT_RX = (r"\bstructur(?:ing|er|ers|eur|euse|eurs)\b|\bstructuration\b(?! des outils)|structured (?:products?|finance|credit|solutions|rates|equity)|"
             r"produits structur")
DIVISIONS = [
    ("Quant / Strats", r"\bquant|\bstrats?\b|quantitative|algorithmic|financial engineering|ing[ée]nierie financi"),
    ("Structuration", STRUCT_RX),
    ("Capital Markets", r"capital markets|\becm\b|\bdcm\b|syndicat|origination|leveraged finance|acquisition finance"),
    ("Markets / S&T", r"\bsales\b|trading|trader|\bmarkets?\b|salle des march|market mak|\bs&t\b|ficc|equities|"
                      r"fixed income|\brates\b|\bfx\b|forex|commodit|derivatives|d[ée]riv[ée]s|broking|broker|vente"),
    ("Research", r"research|recherche|economist|[ée]conomiste|strategist"),
    ("M&A", r"\bm&a\b|mergers|fusions|acquisitions|transaction services|corporate finance|financial advisory|restructuring|valuation"),
    ("Banque d’affaires", r"investment bank|banque d.affaires|\bibd\b|coverage|advisory|corporate banking analyst"),
    ("Private equity", r"private equity|capital[- ]investissement|venture|\blbo\b|growth equity|private (debt|credit|markets)|infrastructure invest|buyout"),
    ("Wealth / AM", r"asset manag|gestion d.actifs|portfolio|wealth|patrimoine|private bank|investment manag|fund|investment solutions|\bopcvm\b"),
    ("Crédit / Corporate banking", r"credit analys|corporate banking|financement|lending|trade finance|project finance|real estate finance"),
    ("ALM / Trésorerie", r"\balm\b|treasury|tr[ée]sorerie|liquidity|funding"),
    ("Compliance / KYC", r"compliance|\bkyc\b|\baml\b|conformit|financial crime"),
]
DIVISIONS_RE = [(n, re.compile(rx, re.I)) for n, rx in DIVISIONS]

# Poste précis (plus fin que la division), lu dans l'intitulé, puis la catégorie, puis la page de l'offre.
ROLES = [
    ("Sales & Trading", r"sales\s*(&|and|et|/)\s*trading|s&t\b|sales[- ]trader"),
    ("Structuration", STRUCT_RX),
    ("Sales", r"\bsales\b|\bvente\b|coverage|client solutions|distribution|relationship manag|business development|origination"),
    ("Trading", r"trading|trader|market[- ]?mak|(?:electronic|algo(?:rithmic)?|equity|fx|futures|program|cash) execution|execution (?:trad|desk|services|sales)|\bdesk\b|salle des march"),
    ("Quant / Strats", r"\bquant|\bstrats?\b|quantitative|algorithmic|financial engineering|ing[ée]nierie financi"),
    ("Recherche", r"research|recherche|economist|[ée]conomiste|strategist|analyste? financier|sell[- ]side|equity analyst|analyste actions|midcap|small[- ]?cap"),
    ("M&A / Advisory", r"\bm&a\b|mergers|fusions|corporate finance|financial advisory|restructuring|\bibd\b|investment banking|banque d.affaires|advisory"),
    ("Marchés de capitaux", r"capital markets|\becm\b|\bdcm\b|syndicat|leveraged finance|acquisition finance|debt capital|equity capital"),
    ("Private equity / Dette privée", r"private equity|capital[- ]investissement|venture|\blbo\b|growth equity|private (debt|credit|markets)|buyout|infrastructure invest"),
    ("Gestion d'actifs", r"asset manag|gestion d.actifs|portfolio manag|gestion de portefeuille|investment manag|fund manag|\bopcvm\b|multi[- ]asset"),
    ("Banque privée / Wealth", r"wealth|patrimoine|private bank|banque priv[ée]e|banquier priv[ée]"),
    ("Financement / Crédit", r"credit analys|analyste cr[ée]dit|corporate banking|financement|lending|trade finance|project finance|real estate finance|\bcredit\b"),
    ("Risques", r"\brisk|risque"),
    ("Conformité / KYC", r"compliance|\bkyc\b|\baml\b|conformit|financial crime"),
    ("Middle / Back office", r"operations|op[ée]rations|middle office|back office|settlement|onboarding|collateral|depositar[íi]a|d[ée]positaire|depositary"),
    ("Tech / Data", r"software|engineer|developer|d[ée]veloppeu|\bdata\b|technolog|cyber|machine learning|\bai\b|\bit\b|informatique"),
    ("Finance / Contrôle", r"audit|accounting|comptab|controll|contr[ôo]le de gestion|product control|finance team|\bfp&a\b|tax|fiscal"),
    ("RH / Communication", r"\bhr\b|human resources|ressources humaines|recruit|talent|marketing|communication"),
]
ROLES_RE = [(n, re.compile(rx, re.I)) for n, rx in ROLES]
EVENT_RE = re.compile(r"insight (?:day|days|week|evening|event|programme|program|series)|spring (?:week|insight)|discovery (?:day|days|program(?:me)?|event)|"
                      r"open (?:day|house)|journ[ée]e (?:d[ée]couverte|portes ouvertes)|webinar|webinaire|\bforum\b|info(?:rmation)? session|"
                      r"networking breakfast|masterclass|career (?:catalyst|connects?|insights?)|early insights?|possibilities (?:series|summit)|opportunity summit|"
                      r"\bbootcamp\b|women in finance day|meet [a-z]+ (?:day|event)|recruitment event|networking (?:event|night|evening)|campus event|coffee chat", re.I)
EVENT_JOB_RE = re.compile(r"\b(?:associate|analyst|manager|officer|coordinator|specialist|engineer|developer|assistant|administrator|"
                          r"executive|director|lead|stagiaire|intern(?!ship insight))\b(?!.*\b(?:insight|discovery|spring week|open day)\b)", re.I)


def is_event_title(t):
    """Événement (journée découverte, webinaire…) et non un poste qui s'occupe d'événements (« Event Webinars Associate »)."""
    if re.search(r"(?i)\bUK (?:Horizon|Pioneer)\b.*Work Experience Programme", t or ""):  # Rothschild : 3 jours, réservés aux élèves de terminale (year 13)
        return True
    return bool(EVENT_RE.search(t or "")) and not (EVENT_JOB_RE.search(t or "") and not re.search(
        r"(?i)insight|discovery|spring week|open day|journ[ée]e|possibilities|summit|coffee chat|networking event", t or ""))


MARKET_ROLES = {"Sales", "Sales & Trading", "Sales probable", "Trading", "Structuration", "Quant / Strats", "Recherche"}
IB_TITLE_RE = re.compile(r"investment banking|capital solutions|m&a|mergers|coverage|corporate finance|\becm\b|\bdcm\b|leveraged finance", re.I)
RETAIL_RE = re.compile(r"client[eè]le (?:des )?(?:particuliers?|professionnels?)|banque de d[ée]tail|retail banking|\bagences?\b|guichet|"
                       r"conseiller (?:bancaire|d.accueil|accueil|client)|charg[ée]e? d.accueil|teller|personal banker|branch", re.I)
NEVER_FO_RE = re.compile(r"\baml\b|anti[- ]money|money laundering|\bkyc\b|know your customer|\bkyd\b|compliance|conformit[ée]|financial crime|"
                         r"\bfcc\b|sanctions|\bhr\b|\bhrcs\b|human resources|ressources humaines|\brh\b|talent acquisition|recruit(?:ing|ment)|"
                         r"payroll|people (?:team|operations)|personalabteilung|personalwesen|\baudit\b|\bauditor|audit interne|internal audit|"
                         r"revisi[oó]n|interne revision|inspection g[ée]n[ée]rale|corporate audit|revisione interna", re.I)
CA_RETAIL_RE = re.compile(r"client advisor|financial (?:planner|advisor)|business banking|business markets|branch|personal banking|"
                          r"small business|commercial banking (?:associate|account)|mortgage|teller", re.I)
NOT_FO_RE = re.compile(RETAIL_RE.pattern + r"|transfer agent|fund servic|fund administration|fund accounting|custody|custodian|"
                       r"settlement|reconciliation|middle[- ]office|back[- ]office|loan servic|kyc|onboarding|digital transformation|innovation strateg|"
                       r"transformation digitale|strat[ée]gie (?:d[’']innovation|digitale)", re.I)
FO_ROLES = {"Sales & Trading", "Sales probable", "Structuration", "Sales", "Trading", "Quant / Strats", "Recherche", "M&A / Advisory",
            "Marchés de capitaux", "Private equity / Dette privée", "Gestion d'actifs", "Banque privée / Wealth", "Financement / Crédit"}

START_MONTHS = {"jan": 1, "janv": 1, "january": 1, "janvier": 1, "feb": 2, "fev": 2, "fév": 2, "february": 2, "février": 2, "fevrier": 2,
          "mar": 3, "march": 3, "mars": 3, "apr": 4, "avr": 4, "april": 4, "avril": 4, "may": 5, "mai": 5,
          "jun": 6, "june": 6, "juin": 6, "jul": 7, "july": 7, "juil": 7, "juillet": 7, "aug": 8, "august": 8, "août": 8, "aout": 8,
          "sep": 9, "sept": 9, "september": 9, "septembre": 9, "oct": 10, "october": 10, "octobre": 10,
          "nov": 11, "november": 11, "novembre": 11, "dec": 12, "déc": 12, "december": 12, "décembre": 12, "decembre": 12,
          "januar": 1, "jänner": 1, "februar": 2, "märz": 3, "maerz": 3, "juni": 6, "juli": 7, "oktober": 10, "dezember": 12,
          "gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "maggio": 5, "giugno": 6, "luglio": 7, "agosto": 8, "settembre": 9,
          "ottobre": 10, "dicembre": 12, "enero": 1, "febrero": 2, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
          "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
_MON = "|".join(sorted(START_MONTHS, key=len, reverse=True))
_CTX = (r"(?:start(?:ing|s)?(?: date)?|date de d[ée]but|d[ée]but(?: du stage| de stage)?|d[ée]marrage|[àa] partir d[eu]|dès|"
        r"from|commen[cç]ant|commenc(?:e|es|ed|ing)|commencement|beginning|begins?|kicks? off|intake|prise de poste|disponibilit[ée]|joining|anticipated start|"
        r"\bab\b|beginn|eintritt(?:sdatum)?|starttermin|startdatum|ersten arbeitstages|einstieg|"
        r"inizio|a partire da|fecha de inicio|incorporaci[óo]n|a partir de)")
START_CTX_RE = re.compile(_CTX + r"[^.\n<]{0,35}?\b(" + _MON + r")\.?(?:\s*[-–/àa]\s*(?:" + _MON + r")\.?)?\s*(?:20)?(2[5-9])\b", re.I)
START_NUM_RE = re.compile(_CTX + r"[^.\n<]{0,20}?\b(?:\d{1,2}[/.-])?(0?[1-9]|1[0-2])[/.-](20(?:2[5-9]))\b", re.I)
START_ISO_RE = re.compile(_CTX + r"[^.\n<]{0,20}?\b(20(?:2[5-9]))[/.-](0?[1-9]|1[0-2])(?:[/.-]\d{1,2})?\b", re.I)
START_NOYEAR_RE = re.compile(r"(?:start(?:ing)? (?:date|in|on|from)|date de d[ée]but|d[ée]but (?:du |de )?stage|[àa] partir d[eu]|dès (?:le mois d[e'] ?)?|"
                             r"commenc(?:e|es|ing) (?:in|on)|stage (?:de \d+ mois )?(?:en|d[èe]s|à partir de)|\bab\b|beginn(?: im| ab)?|starting)\s*:?\s*(?:le |du |début |early |mid[- ]|fin |end of )?(" + _MON + r")\b(?!\.?\s*(?:20)?\d)", re.I)
ASAP_RE = re.compile(r"(?:start|d[ée]but|d[ée]marrage|beginn|disponib)[^.\n<]{0,30}?(as soon as possible|asap|d[èe]s que possible|imm[ée]diat|immediately|ab sofort|au plus t[ôo]t)", re.I)
MONTH_RANGE_RE = re.compile(r"\b(" + _MON + r")\.?\s*(?:-|–|/|to|à|au|until|bis)\s*(?:" + _MON + r")\.?\s+(20(?:2[5-9]))\b", re.I)
MONTH_YEAR_RE = re.compile(r"\b(" + _MON + r")\.?\s+(20(?:2[5-9]))\b", re.I)
SEASON_RE = re.compile(r"\b(summer|été|ete|spring|printemps|fall|autumn|automne|winter|hiver)\s*(?:de\s*)?(?:20)?(2[5-9])\b|\b20(2[5-9])\s*(summer|spring|fall|autumn|winter)\b", re.I)
SEASON_MONTH = {"summer": 6, "été": 6, "ete": 6, "spring": 3, "printemps": 3, "fall": 9, "autumn": 9, "automne": 9, "winter": 1, "hiver": 1}


def find_start(text: str, title_only=False, ref=None) -> str:
    """Mois de début du stage (AAAA-MM) si l'offre l'indique ; « asap » si elle dit dès que possible."""
    if not text:
        return ""
    if not title_only:
        m = START_CTX_RE.search(text)
        if m:
            return f"20{m.group(2)}-{START_MONTHS[m.group(1).lower().rstrip('.')]:02d}"
        m = START_NUM_RE.search(text)
        if m:
            return f"{m.group(2)}-{int(m.group(1)):02d}"
        m = START_ISO_RE.search(text)  # « Start date 2027/01/15 » (Société Générale en anglais)
        if m:
            return f"{m.group(1)}-{int(m.group(2)):02d}"
        if ref:  # « à partir de janvier » sans année : le prochain janvier après la date de repérage
            m = START_NOYEAR_RE.search(text)
            if m:
                mon = START_MONTHS[m.group(1).lower().rstrip(".")]
                y = ref.year + (1 if mon < ref.month - 1 else 0)
                return f"{y}-{mon:02d}"
            if ASAP_RE.search(text):
                return "asap"
    else:
        m = MONTH_RANGE_RE.search(text) or MONTH_YEAR_RE.search(text)
        if m:
            return f"{m.group(2)}-{START_MONTHS[m.group(1).lower()]:02d}"
    m = SEASON_RE.search(text)
    if m:
        season = (m.group(1) or m.group(4)).lower()
        yy = m.group(2) or m.group(3)
        return f"20{yy}-{SEASON_MONTH[season]:02d}"
    return ""


RANGE_ANY_RE = re.compile(r"\b(" + _MON + r")\.?\s*(?:-|–|/|à|au|to|until|bis|through)\s*(?:" + _MON + r")\.?(?:\s+(20(?:2[5-9])))?", re.I)
YEAR_AHEAD_RE = re.compile(r"\b20(2[5-9])\b")


SKILLS = [
    ("Excel", r"\bexcel\b"), ("VBA", r"\bvba\b"), ("Python", r"\bpython\b"), ("SQL", r"\bsql\b"), ("PowerPoint", r"powerpoint"),
    ("Bloomberg", r"bloomberg"), ("Refinitiv / Reuters", r"refinitiv|reuters|eikon"), ("Programmation (autre)", r"\bc\+\+|\bjava\b|\bmatlab\b|\bc#"),
    ("Produits dérivés", r"d[ée]riv[ée]s|derivatives|options\b|swaps?\b|futures\b"), ("Produits structurés", r"structured products|produits structur"),
    ("Taux / Fixed income", r"fixed income|\brates\b|\btaux\b|obligat|\bbonds?\b"), ("Change (FX)", r"\bfx\b|forex|foreign exchange|\bchange\b"),
    ("Crédit", r"\bcredit\b|\bcr[ée]dit\b"), ("Actions", r"\bequit(?:y|ies)\b|\bactions\b"), ("Matières premières", r"commodit|mati[èe]res premi[èe]res|energy trading"),
    ("Pricing / valorisation", r"pricing|valuation|valorisation"), ("Modélisation financière", r"financial model|mod[ée]lisation financi"),
    ("CFA", r"\bcfa\b"), ("AMF", r"\bamf\b"),
    ("Anglais", r"english|anglais"), ("Allemand", r"german|allemand|deutsch"), ("Italien", r"italian|italien"), ("Espagnol", r"spanish|espagnol"),
    ("Arabe", r"arabic|arabe"), ("Chinois", r"chinese|mandarin|chinois"), ("Japonais", r"japanese|japonais"), ("Néerlandais", r"dutch|n[ée]erlandais"),
    ("Relation client", r"client[- ]facing|relation client|relationnel|interpersonal|client relationship"),
    ("Communication / pitch", r"communication skills|communication|pitch|pr[ée]sentation"), ("Négociation", r"n[ée]gociation|negotiat"),
    ("Résistance au stress", r"pressure|stress|fast[- ]paced|r[ée]activit"), ("Rigueur / précision", r"rigueur|rigoureu|attention to detail|detail[- ]oriented"),
    ("Esprit d'équipe", r"team ?player|teamwork|esprit d.[ée]quipe|travail en [ée]quipe"), ("Proactivité / autonomie", r"proactiv|autonom|self[- ]starter|initiative"),
    ("Analyse / chiffres", r"analytical|analytique|numerical|quantitative skills|esprit d.analyse"),
]
SKILLS_RE = [(n, re.compile(rx, re.I)) for n, rx in SKILLS]


RANGE_END_RE = re.compile(r"\b(?:" + _MON + r")\.?\s*(?:-|–|/|to|à|au|until|bis|through)\s*(" + _MON + r")\.?\s+(20(?:2[5-9]))\b", re.I)


def range_ends(text: str) -> set:
    """Mois de FIN des périodes (« January to June 2027 » → juin), qui ne doivent jamais être pris pour un début."""
    return {f"{m.group(2)}-{START_MONTHS[m.group(1).lower().rstrip('.')]:02d}" for m in RANGE_END_RE.finditer(text or "")}


def all_starts(text: str) -> list:
    """Toutes les périodes proposées (« janvier-juin ET juillet-décembre 2027 ») : le premier mois de chaque intervalle."""
    out = []
    for m in RANGE_ANY_RE.finditer(text or ""):
        y = m.group(2)
        if not y:
            ya = YEAR_AHEAD_RE.search(text, m.end(), m.end() + 80)
            if not ya:
                continue
            y = "20" + ya.group(1)
        out.append(f"{y}-{START_MONTHS[m.group(1).lower().rstrip('.')]:02d}")
    return sorted(set(out))


def find_role(*texts) -> str:
    for t in texts:
        r = first(ROLES_RE, t or "")
        if r:
            return r
    return ""
NON_FRONT = {"Compliance / KYC", "ALM / Trésorerie"}

CITIES = {
    "Paris": r"paris|la d[ée]fense|puteaux|charenton|montrouge|courbevoie|rueil|neuilly|levallois",
    "Londres": r"london|londres", "New York": r"new york|\bnyc\b|jersey city", "Genève": r"geneva|gen[èe]ve|nyon",
    "Zurich": r"z[uü]rich", "Francfort": r"frankfurt|francfort", "Milan": r"milan", "Madrid": r"madrid",
    "Luxembourg": r"luxembourg", "Bruxelles": r"brussels|bruxelles", "Amsterdam": r"amsterdam", "Lyon": r"\blyon\b",
    "Monaco": r"monaco", "Dubaï": r"duba[iï]", "Singapour": r"singapore|singapour", "Hong Kong": r"hong kong",
    "Tokyo": r"tokyo", "Chicago": r"chicago", "Boston": r"boston", "San Francisco": r"san francisco",
    "Lisbonne": r"lisbon|lisbonne", "Houston": r"houston", "Toronto": r"toronto", "Sydney": r"sydney",
    "Mumbai": r"mumbai", "Sao Paulo": r"s[ãa]o paulo", "Miami": r"miami", "Dublin": r"dublin", "Stockholm": r"stockholm",
    "Munich": r"munich|m[üu]nchen", "Austin": r"austin", "Shanghai": r"shanghai", "Abou Dhabi": r"abu dhabi",
}
# Île-de-France → « Paris », et beaucoup plus de villes reconnues (le reste du champ « lieu » est souvent du bruit)
CITIES["Paris"] += (r"|garenne|nanterre|boulogne|montreuil|saint[- ]denis|fontenay|issy|saint[- ]ouen|clichy|ivry|gentilly|arcueil|"
                    r"vincennes|saint[- ]cloud|suresnes|malakoff|pantin|bagnolet|noisy|[ée]vry|guyancourt|massy|versailles|cergy|"
                    r"cr[ée]teil|stains|villejuif|9e arrondissement|arrondissement|[iî]le[- ]de[- ]france|montigny|saint[- ]quentin|"
                    r"rueil|nogent|charenton|bobigny|asni[èe]res|colombes|saint[- ]maur|kremlin|vanves|meudon|s[èe]vres|chatillon|ch[âa]tillon")
CITIES["Londres"] += r"|bromley|canary wharf|croydon|\bldn\b"
CITIES["Hong Kong"] += r"|\bhkg\b"
CITIES["Singapour"] += r"|\bsgp\b"
CITIES["Amsterdam"] += r"|\bams\b"
CITIES["New York"] += r"|brooklyn|manhattan|purchase, ny|madison ave"
CITIES["Mumbai"] += r"|bombay"
CITIES["Boston"] += r"|quincy|cambridge, ma|burlington,? (?:ma\b|massachusetts)"
CITIES["Genève"] += r"|lancy|carouge"
CITIES["Zurich"] += r"|zug|baar"
CITIES.update({
    "Montpellier": r"montpellier|lattes|p[ée]rols", "Marseille": r"marseille|aix[- ]en[- ]provence", "Nice": r"\bnice\b|sophia|mougins|valbonne",
    "Lille": r"\blille\b|croix|roubaix|marcq|villeneuve[- ]d.ascq|douai", "Toulouse": r"toulouse|lab[èe]ge|balma|blagnac",
    "Bordeaux": r"bordeaux|m[ée]rignac|haillan|cenon|gradignan|pessac", "Nantes": r"nantes|herblain|orvault|rez[ée]",
    "Strasbourg": r"strasbourg", "Rennes": r"rennes|saint[- ]gr[ée]goire|c[ée]sson", "Rouen": r"rouen|bois[- ]guillaume|mont[- ]saint[- ]aignan",
    "Grenoble": r"grenoble", "Metz": r"\bmetz\b", "Nancy": r"\bnancy\b", "Caen": r"\bcaen\b", "Tours": r"\btours\b", "Orléans": r"orl[ée]ans",
    "Dijon": r"dijon", "Saint-Étienne": r"saint[- ][ée]tienne", "Reims": r"\breims\b", "Clermont-Ferrand": r"clermont",
    "Berlin": r"berlin", "Hambourg": r"hamburg|hambourg", "Düsseldorf": r"d[üu]sseldorf", "Cologne": r"cologne|k[öo]ln",
    "Stuttgart": r"stuttgart", "Mayence": r"mainz|mayence", "Bonn": r"\bbonn\b", "Wiesbaden": r"wiesbaden", "Wuppertal": r"wuppertal", "Nuremberg": r"nuremberg|n[üu]rnberg",
    "Vienne (Autriche)": r"vienna|\bwien\b", "Varsovie": r"warsaw|warszawa|varsovie", "Cracovie": r"krak[óo]w|cracovie",
    "Poznań": r"pozna[ńn]", "Prague": r"prague|praha", "Bratislava": r"bratislava", "Budapest": r"budapest", "Bucarest": r"bucharest|bucarest",
    "Sofia": r"\bsofia\b", "Kiev": r"kyiv|kiev", "Rome": r"\brome\b|\broma\b", "Turin": r"\bturin\b|\btorino\b", "Bologne": r"bologna|bologne",
    "Florence": r"florence|firenze|scandicci", "Barcelone": r"barcelona|barcelone", "Porto": r"\bporto\b", "Bilbao": r"bilbao",
    "Copenhague": r"copenhagen|copenhague", "Oslo": r"\boslo\b", "Helsinki": r"helsinki", "Anvers": r"antwerp|anvers|turnhout|\bmol\b",
    "Rotterdam": r"rotterdam", "La Haye": r"the hague|den haag", "Utrecht": r"utrecht", "Édimbourg": r"edinburgh|[ée]dimbourg",
    "Manchester": r"manchester", "Birmingham": r"birmingham", "Glasgow": r"glasgow", "Chester": r"chester", "Leeds": r"\bleeds\b",
    "Montréal": r"montr[ée]al", "Vancouver": r"vancouver", "Calgary": r"calgary", "Ottawa": r"ottawa|gatineau",
    "Mexico": r"mexico city|ciudad de m[ée]xico", "Santiago": r"santiago", "Bogota": r"bogot[áa]", "Buenos Aires": r"buenos aires",
    "Tel Aviv": r"tel aviv", "Doha": r"\bdoha\b", "Riyad": r"riyadh|riyad", "Bangalore": r"bangalore|bengaluru",
    "New Delhi": r"delhi|gurugram|gurgaon|noida", "Chennai": r"chennai", "Pune": r"\bpune\b", "Séoul": r"seoul|s[ée]oul",
    "Taipei": r"taipei", "Pékin": r"beijing|p[ée]kin", "Shenzhen": r"shenzhen", "Hangzhou": r"hangzhou", "Tianjin": r"tianjin",
    "Manille": r"manila|manille", "Kuala Lumpur": r"kuala lumpur", "Jakarta": r"jakarta", "Bangkok": r"bangkok", "Melbourne": r"melbourne",
    "Los Angeles": r"los angeles|newport beach|irvine|santa monica|pasadena", "Washington": r"washington|\bd\.?c\.?\b|arlington|bethesda",
    "Dallas": r"dallas|irving|plano", "Atlanta": r"atlanta", "Charlotte": r"charlotte", "Philadelphie": r"philadelphia",
    "Denver": r"denver", "Seattle": r"seattle", "Greenwich / Stamford": r"greenwich|stamford", "Princeton": r"princeton",
    "Baie de San Francisco": r"menlo park|palo alto|san mateo|berkeley|oakland|san jose", "Columbus": r"columbus", "Nashville": r"nashville",
    "Minneapolis": r"minneapolis", "Pittsburgh": r"pittsburgh", "Salt Lake City": r"salt lake", "Jersey (îles)": r"st\.? helier",
    "Abidjan": r"abidjan", "Casablanca": r"casablanca", "Alger": r"alger|algiers|bab ezzouar", "Le Caire": r"cairo|le caire",
    "Johannesburg": r"johannesburg", "Colombo": r"colombo",
    "Bâle": r"\bbasel\b(?!\s*(?:i{2,3}|iv|[234]\b))|\bbâle\b", "Lugano": r"lugano", "Lausanne": r"lausanne|renens", "Berne": r"\bbern\b|\bberne\b",
    "Bienne": r"\bbiel\b|\bbienne\b", "Schaffhouse": r"schaffhausen|schaffhouse", "Chiasso": r"chiasso", "Wrocław": r"wroc[łl]aw",
    "Belgrade": r"belgrade|beograd", "Hyderabad": r"hyderabad",
    "Münster": r"m[üu]nster\b", "Abbotsford": r"abbotsford", "Lima": r"\blima\b", "Mexico": r"\bmexico city\b|ciudad de m[ée]xico|\bcdmx\b",
    "Kingston": r"\bkingston\b", "Tunis": r"\btunis\b", "Baden-Baden": r"baden[- ]baden", "Halifax": r"\bhalifax\b",
    "Hanovre": r"hannover|hanovre", "Sarrebruck": r"saarbr[üu]c?ken|sarrebruck", "Rottweil": r"rottweil", "Augsbourg": r"augsburg|augsbourg",
    "Essen": r"\bessen\b(?!tial)", "Mannheim": r"mannheim", "Nuremberg": r"n[üu]rnberg|nuremberg", "Brême": r"\bbremen\b|brême",
})
CITIES["Zurich"] += r"|opfikon|altstetten|wallisellen|[–-]\s*zh\b"
CITIES["Manille"] += r"|taguig|makati|\bbgc\b"
CITIES["New York"] += r"|weehawken"
NOT_PLACE_RE = re.compile(r"\(m/w/d\)|\(w/m/d\)|\bintern|stage|stagiaire|praktik|werkstudent|trainee|summer|program|analyst|"
                          r"published|offre du|locations?\b|expand_more|internship|engineer|operations|human resources|banking|"
                          r"criterion|\brisk\b|compliance|controlling|\baudit\b|treasury|mandatory|full-|hybrid|on-site|referendar|\bcdi\b|\bcdd\b|\d{4}|business|equity|derivat|global|marketing|office|werks|corp\b|governance|team|domaine|activit|wealth|velocity|\bgbm\b|management|investment|human|branch|^off$", re.I)
COUNTRY_RE = re.compile(r"\s+(germany|united kingdom|uk|usa|united states|france|switzerland|china|czech republic|bulgaria|poland|"
                        r"italy|spain|india|japan|canada|belgium|netherlands|ireland|luxembourg|singapore|brazil)\s*$", re.I)


def wd_city(url):
    if "myworkdayjobs.com" not in url or "/job/" not in url:
        return None
    seg = urllib.parse.unquote(url.split("/job/")[1].split("/")[0])
    code = re.match(r"[A-Z]{2,4}-(?=[A-ZÀ-Ý][a-zà-ÿ])(.+)", seg)  # ING : « KQB-Amsterdam---Herengracht », « CDR-Amsterdam---Cedar » = code du bureau, puis la ville
    if code:
        debut = code.group(1).replace("-", " ")
        hit = next((n for n, rx in CITIES_RE for mm in [rx.search(debut)] if mm and mm.start() == 0), None)
        if hit:
            return hit
    m = re.match(r"((?:[A-ZÀ-Ý'.]{2,}-)*[A-ZÀ-Ý'.]{2,})-[A-Z][a-zà-ÿ]", seg)
    if not m:
        return None
    raw = m.group(1)
    hit = first(CITIES_RE, raw.replace("-", " "))
    return hit or "-".join(w.capitalize() for w in raw.split("-"))


def garde_ville(o, avant=None):
    """Une ville connue n'est jamais remplacée par « Non précisée » : ville lue dans la page, sinon celle du passage précédent."""
    if o.get("city") in (None, "", "Non précisée"):
        c = next((x for x in (o.get("page_city"), (avant or {}).get("city")) if x in CITIES), None)
        if c:
            o["city"] = c


def norm_city(location, title):
    """Ville lisible : d'abord les villes connues, sinon le début du champ « lieu » nettoyé ; jamais un bout d'intitulé."""
    loc = clean((location or "").replace("\u200b", ""))
    hit = first(CITIES_RE, title) or first(CITIES_RE, loc)  # « … | Paris | … » dans l'intitulé fait foi
    if hit:
        return hit
    if re.match(r"^\s*\d+\s+(locations|lieux|sites)", loc, re.I):
        return "Plusieurs villes"
    loc = re.sub(r"^(?:stage|cdi|cdd|offre du moment|alternance)\s+", "", loc, flags=re.I)
    m = re.match(r"[A-ZÀ-Ýa-zà-ÿ'’.]+(?:-[A-ZÀ-Ýa-zà-ÿ'’.]+)+(?=\s*(?:$|[,;|/(–:]| - ))", loc)  # « Bois-le-Duc », « Gujan-Mestras » : nom composé gardé entier
    if m and (re.search(r"-(?:l[eao]s?|l[èe]s|sur|sous|en|du|de|des|d|aux?|et|am|an|der|im|op|on|upon|y|del?|den|het)-", m.group(), re.I)
              or re.match(r"(?i)(?:saint|sainte|sankt|san|sant|santa|mont|villeneuve|neuilly|bad|baden|den|la|le|les|baie|bourg|pont|val)-", m.group())
              or re.search(r"(?i)france|belgi|canada|qu[ée]bec|suisse|pays-bas|netherlands", loc[m.end():])) and not COUNTRY_RE.search(" " + m.group().split("-")[-1]):
        return "-".join(w if w.islower() else w.capitalize() if w.isupper() else w for w in m.group().split("-"))
    part = re.split(r"[,;|/(\-–:]| - ", loc)[0].strip()
    part = COUNTRY_RE.sub("", part).strip()
    if len(part) < 3 or NOT_PLACE_RE.search(part) or len(part) > 28 or len(part.split()) > 3 or re.search(r"\d", part):
        return "Non précisée"
    return part.title() if part.isupper() or part.islower() else part
CITIES_RE = [(n, re.compile(rx, re.I)) for n, rx in CITIES.items()]
_Z = {
    "Europe": "Paris Londres Genève Zurich Francfort Milan Madrid Luxembourg Bruxelles Amsterdam Lyon Monaco Lisbonne Dublin Stockholm Munich "
              "Montpellier Marseille Nice Lille Toulouse Bordeaux Nantes Strasbourg Rennes Rouen Grenoble Metz Nancy Caen Tours Orléans Dijon "
              "Saint-Étienne Reims Clermont-Ferrand Berlin Hambourg Düsseldorf Cologne Stuttgart Mayence Bonn Wiesbaden Wuppertal Nuremberg "
              "Varsovie Cracovie Poznań Prague Bratislava Budapest Bucarest Sofia Kiev Rome Turin Bologne Florence Barcelone Porto Bilbao "
              "Copenhague Oslo Helsinki Anvers Rotterdam Utrecht Édimbourg Manchester Birmingham Glasgow Chester Leeds "
              "Bâle Lugano Lausanne Berne Bienne Schaffhouse Chiasso Wrocław Belgrade Münster Baden-Baden Hanovre Sarrebruck Rottweil Augsbourg Essen Mannheim Nuremberg Brême",
    "Amérique du Nord": "New York Chicago Boston Toronto Houston Miami Austin Montréal Vancouver Calgary Ottawa Washington Dallas Atlanta Charlotte "
                        "Philadelphie Denver Seattle Princeton Columbus Nashville Minneapolis Pittsburgh Abbotsford Halifax",
    "Asie-Pacifique": "Singapour Tokyo Sydney Mumbai Shanghai Bangalore Chennai Pune Séoul Taipei Pékin Shenzhen Hangzhou Tianjin Manille Jakarta "
                      "Bangkok Melbourne Colombo Hyderabad",
    "Moyen-Orient et Afrique": "Dubaï Doha Riyad Tel Aviv Abidjan Casablanca Alger Johannesburg Tunis",
    "Amérique latine": "Sao Paulo Mexico Santiago Bogota Lima Kingston",
}
ZONE_OF = {c: z for z, cs in _Z.items() for c in cs.split()}
ZONE_OF.update({"Hong Kong": "Asie-Pacifique", "San Francisco": "Amérique du Nord", "Los Angeles": "Amérique du Nord",
                "New Delhi": "Asie-Pacifique", "Kuala Lumpur": "Asie-Pacifique", "Abou Dhabi": "Moyen-Orient et Afrique",
                "Le Caire": "Moyen-Orient et Afrique", "Buenos Aires": "Amérique latine", "Salt Lake City": "Amérique du Nord",
                "Greenwich / Stamford": "Amérique du Nord", "Baie de San Francisco": "Amérique du Nord", "Jersey (îles)": "Europe",
                "La Haye": "Europe", "Vienne (Autriche)": "Europe", "Vienne": "Europe", "New York": "Amérique du Nord", "Sao Paulo": "Amérique latine",
                "Mexico": "Amérique latine", "Tel Aviv": "Moyen-Orient et Afrique", "Saint-Étienne": "Europe", "Clermont-Ferrand": "Europe"})
COUNTRY_ZONE = [(re.compile(rx, re.I), z) for rx, z in (
    (r"france|germany|deutschland|united kingdom|\buk\b|england|ireland|spain|españa|italy|italia|switzerland|suisse|netherlands|belgium|"
     r"luxembourg|portugal|poland|austria|sweden|norway|denmark|finland|czech|hungary|romania|greece|slovakia|bulgaria|ukraine|monaco", "Europe"),
    (r"united states|\busa?\b|canada|\b(ny|nj|ma|ca|tx|il|fl|ct|nc|ga|wa|co|pa|oh)\b", "Amérique du Nord"),
    (r"china|japan|india|singapore|hong kong|australia|korea|corée|taiwan|malaysia|indonesia|philippines|thailand|vietnam|new zealand", "Asie-Pacifique"),
    (r"united arab emirates|\buae\b|qatar|saudi|israel|bahrain|kuwait|egypt|south africa|morocco|nigeria|kenya", "Moyen-Orient et Afrique"),
    (r"br[ae][sz]il|brésil|mexico|mexique|argentin[ae]|chil[ei]\b|colombi[ae]|peru|pérou", "Amérique latine"))]


_VOLATILE_Q = re.compile(r"([?&])(?:page|frmSiteId|utm_[a-z]+|src|source|ref)=[^&#]*&?", re.I)


def offer_id(url):
    """Identifiant stable d'une offre : on ignore les paramètres d'adresse qui changent d'un passage à l'autre
    (ex. Oddo « ?page=12 » → « ?page=13 »), sinon l'offre masquée / lue / en favori reviendrait comme nouvelle."""
    u = _VOLATILE_Q.sub(r"\1", url).rstrip("?&")
    u = u.replace("talentview.io/jobs/", "talentview.io/en/jobs/")  # même identifiant qu'avant le changement d'adresse (Tikehau)
    return hashlib.sha1(u.encode()).hexdigest()[:12]


def lieu_sg(title, loc):
    """Carte Société Générale : « [date] intitulé Internship ville, région, pays [Hybrid] ». Sans ville, le texte des cartes suivantes
    suivait (ex. « … Trainee in Korea » placé à Hong Kong) : on s'arrête à la carte de l'offre."""
    i = (loc or "").find(title)
    reste = (loc or "")[i + len(title):] if i >= 0 else (loc or "")
    m = re.match(r"\s*(?:Internship|Stage)\s+(.*)", reste, re.S)
    if not m:
        return ""
    lieu = m.group(1)
    if re.search(r"\bInternship\b", lieu):  # plusieurs cartes : le lieu n'est sûr que s'il commence le texte
        lieu = re.split(r"\bInternship\b", lieu)[0]
        m = re.match(r"[A-ZÀ-Ý][\w'’. -]{1,40}(?:, [\w'’. -]{2,40}){1,2}(?= (?:Hybrid|Remote|On-site|Published)|$)|Hong Kong|Singapore|Monaco|Luxembourg", lieu)
        lieu = m.group() if m else ""
    return re.sub(r"\s+(?:Hybrid|Remote|On-site)\b.*$", "", lieu, flags=re.S).strip()


# Classement sales tranché le 27/12/2026 après lecture des annonces : (société, intitulé, poste, métier, niveau sales)
_FO, _MO = "Front office", "Middle / Back office"
CLASSEMENT_RELU = [(co, re.compile(rx, re.I), role, metier, niv) for co, rx, role, metier, niv in (
    ("Société Générale", r"sales credit management", "Finance / Contrôle", "Risques / Contrôle", None),  # contrôle des marges et du P&L
    # « Fixed income », « equity », « global markets » relus un par un le 29/12 : ces mots seuls ne disent pas le métier
    ("Morgan Stanley", r"fixed income off-cycle.*copenhagen", "Sales & Trading", _FO, "sales"),  # programme Sales & Trading, desk « Nordic Sales »
    ("Jefferies", r"fixed income off-cycle.*dubai", "Sales & Trading", _FO, "sales"),  # « Business unit : Sales and Trading », avec les sales, le trading et l'EMTN
    ("BNP Paribas", r"equity settlements", "Middle / Back office", _MO, None),
    ("Société Générale", r"equity financing trade support", "Middle / Back office", _MO, None),
    ("Natixis", r"fo controls on equity and fixed income", "Risques", "Risques / Contrôle", None),  # contrôle de 1er niveau du front office
    ("Euronext", r"equity listing", "Marchés de capitaux", _FO, None),
    ("Tikehau Capital", r"^internship - fixed income", "Gestion d'actifs", _FO, None),  # outils Python et suivi des fonds
    ("BPCE", r"investissements fixed income", "Gestion d'actifs", _FO, None),  # études quantitatives sur des fonds
    ("Schroders", r"fixed income product", "Gestion d'actifs", _FO, None),
    ("Lazard", r"assistant de gestion fixed income", "Gestion d'actifs", _FO, None),
    ("Citadel", r"^equities - citadel associate", "Gestion d'actifs", _FO, None),
    # Structuration et Trading relus un par un le 28/12
    ("Ardian", r"legal-structuration", "Autre", "Autre", None),
    ("BNP Paribas", r"commercial & administrative officer", "Banque privée / Wealth", _FO, None),
    ("BNP Paribas", r"asset finance & securitization", "Financement / Crédit", _FO, None),
    ("ABN AMRO", r"large client desk", "Banque privée / Wealth", _FO, None),
    ("UBS", r"^ca - intern", "Finance / Contrôle", "Risques / Contrôle", None),
    ("UBS", r"asset servicing", "Middle / Back office", _MO, None),
    ("Virtu", r"trading operations", "Middle / Back office", _MO, None),
    ("Jane Street", r"trading desk operations", "Middle / Back office", _MO, None),
    ("Five Rings", r"trading operations", "Middle / Back office", _MO, None),
    ("Commerzbank", r"application operations", "Tech / Data", "Tech / Data", None),
    ("Engie", r"market analyst", "Recherche", _FO, None),
    ("Millennium", r"sector specialist", "Autre", _FO, None),
    ("UniCredit", r"corporate investment products", "Marchés de capitaux", _FO, None),
    ("UniCredit", r"im bereich markets", "Sales probable", _FO, "probable"),
    ("Standard Chartered", r"^markets intern", "Sales probable", _FO, "probable"),
    ("Mizuho", r"summer internship program, equities", "Sales probable", _FO, "probable"),
    ("TP ICAP", r"global broking", "Sales probable", _FO, "probable"),
    ("BNP Paribas", r"ccco securities services", "Autre", "Autre", None),
    ("BNP Paribas", r"structured finance portfolio", "Financement / Crédit", _FO, None),
    ("SMBC", r"structured finance|cash management", "Financement / Crédit", _FO, None),
    ("Morgan Stanley", r"\d{4} finance internship", "Finance / Contrôle", "Risques / Contrôle", None),
    ("Goldman Sachs", r"quantitative strats", "Quant / Strats", _FO, None),
    ("Louis Dreyfus Company", r"merchandising intern", "Trading", _FO, None),
    ("UniCredit", r"equity & brokerage sales", "Sales", _FO, "sales"),
    ("Deutsche Bank (étudiants)", r"fixed income & currencies", "Sales & Trading", _FO, "sales"),
    ("Deutsche Bank (étudiants)", r"investment bank coverage", "M&A / Advisory", _FO, None),
    ("Deutsche Bank", r"international lending sales", "Sales", _FO, "sales"),
    ("BlackRock", r"sales (?:&|and) relationship management", "Sales", _FO, "sales"),
    ("Oddo BHF", r"advisory & sales", "Sales", _FO, "sales"),
    ("Candriam", r"client relationship support", "Sales", _FO, "sales"),
    ("HSBC", r"(?:assistant|asst) manager sales and distribution", "Sales", _FO, "sales"),
    ("Evercore", r"capital formation", "M&A / Advisory", _FO, None),
    ("Tikehau Capital", r"capital formation", "Private equity / Dette privée", _FO, None),
    ("BNP Paribas", r"sales support corporate|chief sales officer|ifitalia", "Autre", "Autre", None),
    ("BNP Paribas", r"sales support officer|client services? (?:intern|professional)", "Middle / Back office", _MO, None),
    ("BNP Paribas", r"coo - transformation global markets|cost office global markets", "Autre", _MO, None),
    ("BNP Paribas", r"global markets product marketing", "Marchés de capitaux", _FO, None),
    ("Oddo BHF", r"product development & client solutions", "Banque privée / Wealth", _FO, None),
    ("Oddo BHF", r"client & business development", "Autre", "Autre", None),
    ("Commerzbank", r"sales management germany", "Autre", "Autre", None),
    ("Natixis", r"client relationship management officer|primary distribution fees", "Middle / Back office", _MO, None),
    ("Natixis", r"assistant relationship manager|charg[ée] d.affaires coverage", "Financement / Crédit", _FO, None),
    ("ING", r"client services uk", "Middle / Back office", _MO, None),
    ("ING", r"relationship management", "Financement / Crédit", _FO, None),
    ("HSBC", r"client relationship (?:support|management apprentice)|client service - global payments", "Middle / Back office", _MO, None),
    ("HSBC", r"coverage asset managers", "Financement / Crédit", _FO, None),
    ("Société Générale", r"charg[ée] de relation client|coverage / relationship management", None, _MO, None),
    ("UniCredit", r"equity & derivatives brokerage trading", "Trading", _FO, None),
    ("Jefferies", r"sales & trading quantitative", "Quant / Strats", _FO, None),
    ("TD", r"global markets credit", "Risques", "Risques / Contrôle", None),
    ("Euronext", r"business development", "Marchés de capitaux", _FO, None),
    ("UniCredit", r"client relationship management|account master data", "Autre", "Autre", None),
    ("Lazard", r"business development de la gestion priv", "Banque privée / Wealth", _FO, None),
    ("Macquarie", r"coverage and solutions", "M&A / Advisory", _FO, None),
    ("UBS", r"client service team", "Banque privée / Wealth", _FO, None),
    ("Fidelity International", r"client relationship intern", "Middle / Back office", _MO, None),
    ("Cargill", r"grain origination", "Trading", _FO, None),
)]


_MOT_LANGUE = {"Allemand": r"german|deutsch|allemand", "Italien": r"italian|italien", "Espagnol": r"spanish|espagnol|espa[ñn]ol", "Néerlandais": r"dutch|n[ée]erlandais"}
_VILLE_LANGUE = {"Milan": "Italien", "Madrid": "Espagnol", "Francfort": "Allemand", "Munich": "Allemand", "Amsterdam": "Néerlandais"}


def nettoie_fiches(offers):
    """Sur les fiches déjà enregistrées : retire les phrases de présentation de la société et complète la langue exigée, écrite dans le profil."""
    for o in offers:
        cle = lambda: hashlib.sha1(json.dumps([o.get("missions") or [], o.get("profil") or [], GLOSSARY_V], ensure_ascii=False).encode()).hexdigest()[:10]
        if any(SEC_JUNK.search(l) for k in ("missions", "profil") for l in o.get(k) or []):
            sync = o.get("sec_tr") == cle()
            for k in ("missions", "profil"):
                src, fr = o.get(k) or [], o.get(k + "_fr") or []
                ok = [i for i, l in enumerate(src) if not SEC_JUNK.search(l)]
                if len(ok) == len(src):
                    continue
                o[k] = [src[i] for i in ok]
                if len(fr) == len(src):
                    o[k + "_fr"] = [fr[i] for i in ok]
                for kk in (k, k + "_fr"):
                    if not o.get(kk):
                        o.pop(kk, None)
            if sync:
                o["sec_tr"] = cle()
        if o.get("company") == "Jane Street" and o.get("langs") == ["Espagnol"]:
            o.pop("langs")  # annonce relue le 27/12 : l'espagnol, l'italien, l'allemand… y sont « a plus »
        prof = o.get("profil") or []
        exig, cite = statut_langues(prof, o.get("city"), o.get("title"))
        ecrite = max(_STOP, key=lambda k: len(re.findall(_STOP[k], " ".join(prof + (o.get("missions") or [])), re.I)))  # annonce rédigée dans cette langue : elle reste exigée
        txt_ = " ".join(prof + (o.get("missions") or []))
        ecrite = ecrite if len(re.findall(_STOP[ecrite], txt_, re.I)) > max(3, 1.5 * len(re.findall(_STOP_REF, txt_, re.I))) else ""
        old = o.get("langs") or []
        langs_ = [k for k in old if k not in cite or k == ecrite]
        langs_ += [k for k in exig if k not in langs_]
        if langs_:
            o["langs"] = langs_[:3]
        else:
            o.pop("langs", None)
        if o.get("skills") and any(_LANG_COND.search(l) for l in prof):
            autres = "\n".join(l for l in prof if not _LANG_COND.search(l))
            o["skills"] = [k for k in o["skills"] if k not in _LANGS or re.search(rf"(?i)\b(?:{_LANGS[k]})\b", autres)]
        if "/job/210816694" in (o.get("url") or ""):
            o["visa"] = "droit"  # annonce relue le 28/12 : « you must be authorized to work in the U.S. »
        lignes = [c for l in (o.get("profil") or []) + (o.get("missions") or []) if not _LANG_COND.search(l) for c in re.split(r"(?<=[.;])\s+", l) if not _NON_SOC.search(c)]
        if not o.get("langs"):
            out = [k for k, rx in _LANGS.items() if re.search(rf"(?i)\b(?:{rx})[- ]speak(?:er|ing)\b", o.get("title") or "")]
            for l in lignes:
                if re.search(r"(?i)\bor\b|\bou\b|\boder\b", l) and re.search(r"(?i)french|fran[çc]ais|franz", l):
                    continue
                for k, rx in _MOT_LANGUE.items():
                    if k not in out and re.search(rf"(?i)\b(?:{rx})\b.{{0,40}}\b(?:mandatory|required|essential)\b|\b(?:fluent|fluency|proficient)\b.{{0,40}}\b(?:{rx})\b", l):
                        out.append(k)
                k = _VILLE_LANGUE.get(o.get("city"))
                if k and k not in out and re.search(r"(?i)\bfluen\w+\b.{0,30}\blocal language\b", l):
                    out.append(k)
            if out:
                o["langs"] = out[:3]


def marque_fermees_et_copies(offers):
    """« closed » : la date limite écrite dans l'annonce est passée, même si la page reste en ligne.
    « dup_of » : copie exacte publiée deux fois par BNP Paribas (même adresse à un numéro près, même numéro d'annonce, même texte :
    29 paires comparées le 27/12). Rien n'est supprimé : le site les range dans « Écartées », sauf si l'offre est suivie."""
    today = NOW.strftime("%Y-%m-%d")
    vues = {}
    for o in sorted(offers, key=lambda o: (o.get("first_seen") or "", o["id"])):
        o.pop("closed", None); o.pop("dup_of", None)
        if o.get("missing"):
            continue
        if o.get("gone410") or (o.get("deadline") and o["deadline"] < today):
            o["closed"] = True
        if o.get("company") == "BNP Paribas":
            cle = (o.get("title"), o.get("city"), re.sub(r"-\d+$", "", o["url"].rstrip("/").split("/")[-1]), json.dumps(o.get("missions")),
                   json.dumps(o.get("profil")), o.get("start"), o.get("duration"), (o.get("published") or "")[:10])
            if cle in vues:
                o["dup_of"] = vues[cle]
            else:
                vues[cle] = o["id"]


def marque_pas_stage(o):
    """Poste de sales qui n'est pas un stage : gardé dans la liste avec une étiquette, jamais notifié. « Trainee » seul ne suffit pas : contrat ou durée lus."""
    t = o.get("title", "")
    lab = None
    if o.get("sales_level"):
        if re.search(r"\bV\.?\s?I\.?\s?E\b", t):
            lab = "VIE"
        elif re.search(r"(?i)\bapprenti|alternan(?:ce|t)", t):
            lab = "apprentissage"
        elif re.search(r"(?i)new analyst|full[- ]time (?:analyst|associate)", t):
            lab = "emploi"
        elif o.get("contrat_lu"):
            lab = o["contrat_lu"]
        elif re.search(r"(?i)\btrainee\b", t) and not re.search(r"(?i)intern|stage", t) and (o.get("dur_m") or 0) >= 18:
            lab = f"contrat de {int(o['dur_m'])} mois"
    if lab:
        o["pas_stage"], o["no_notif"] = lab, 1
    else:
        o.pop("pas_stage", None)


_GS_FICHES = {
    "ficc": (["General announcement: the tasks of the team are not detailed", "Division: buying and selling financial products for clients, with a global sales force", "Training, then work on real responsibilities"],
             ["Annonce générale : les missions exactes de l'équipe ne sont pas détaillées", "Division : achat et vente de produits financiers pour les clients, avec une force de vente mondiale", "Formation, puis travail sur de vraies responsabilités"]),
    "am": (["General announcement: the tasks of the team are not detailed", "Division: client relationships and investment solutions for clients", "Training, then work on real responsibilities"],
           ["Annonce générale : les missions exactes de l'équipe ne sont pas détaillées", "Division : relation avec les clients et solutions d'investissement", "Formation, puis travail sur de vraies responsabilités"])}


def fiche_goldman(o):
    """Goldman publie le même texte général pour tous ses stages (pages relues le 28/12) : on le dit, sans inventer de missions."""
    if o.get("company") == "Goldman Sachs" and o.get("sales_level") and re.search(r"(?i)off[- ]?cycle|summer", o.get("title", "")):
        en, fr = _GS_FICHES["am" if re.search(r"(?i)asset management", o["title"]) else "ficc"]
        o["missions"], o["missions_fr"] = list(en), list(fr)
        if not o.get("start"):
            o["start_note"] = "Ni date ni durée dans l'annonce : elles dépendent de l'école. 4 candidatures au maximum par an."


# « Structuration » ou « Trading » lus dans le texte de la page : l'intitulé passe avant, un mot isolé ne suffit jamais (relu le 28/12)
_PAGE_TITRE_OK = re.compile(STRUCT_RX + r"|\btrad(?:ing|er|ers)\b|market[- ]?mak", re.I)
_PAGE_PREUVE = {
    "Structuration": re.compile(r"(?i)structur(?:ing|er|ation|e) (?:of |de |des |les |new |complex )?(?:structured |derivative |investment )?(?:products|solutions|payoffs?|d[ée]riv|notes)|(?:design|develop|concevoir)\w* .{0,30}(?:structured|derivative|produits structur)|price .{0,20}(?:structured|derivative)|assist\w* (?:the )?structurers?"),
    "Trading": re.compile(r"(?i)(?:manage|gérer|gestion d\w+) .{0,20}(?:trading book|book de trading|position)|execut\w+ (?:trades|orders)|market[- ]making|develop\w* .{0,20}trading strateg|assist\w* (?:the )?traders|n[ée]goci\w+ (?:des |de )?contrats|négocier des contrats|negotiat\w+ (?:customer )?contracts")}
_PAGE_TITRES = [(re.compile(rx, re.I), role, metier) for rx, role, metier in (
    (r"\bios\b|architecte entreprise|projets digitaux|ux/product|infrastructure internship|software|application operations|m[ée]thodes et qualit", "Tech / Data", "Tech / Data"),
    (r"juridique|\blegal\b|rechts", "Autre", "Autre"),
    (r"market intelligence|kommunikation|communication", "RH / Communication", "Autre"),
    (r"training office", "RH / Communication", "Conformité / RH / Audit"),
    (r"regulatory reporting|reporting|balance sheet|performance monitoring|international finance|^finance intern|canadian banking - finance|metrics", "Finance / Contrôle", "Risques / Contrôle"),
    (r"home banking|corporate action|asset servicing|wholesale operation|\bgwo\b|filiales et participations|gestion des cr[ée]dits|comit[ée]s de cr[ée]dit|international markets trainee", "Middle / Back office", "Middle / Back office"),
    (r"real estate debt|infrastructure debt|dette priv[ée]e|infrastructure transactions|real assets transactions|climate-tech|natural capital|growth partners|five arrows|secondaries", "Private equity / Dette privée", "Front office"),
    (r"commercial banking|bancaires commerciaux|large corporate|client[èe]le entreprises|asset finance|transaction banking|transaction services|financing solutions|export financing|subsidiary banking|fmcg infra|consultant sectoriel", "Financement / Crédit", "Front office"),
    (r"^banking (?:analyst|associate|off cycle)|public finance|fund opinions", "M&A / Advisory", "Front office"),
    (r"responsible investing|product management|operational due diligence|\baccount (?:analyst|manager)|real estate working student|fixed income off-cycle", "Gestion d'actifs", "Front office"),
    (r"private bank|banque priv|commercial & administrative officer", "Banque privée / Wealth", "Front office"),
    (r"buyer|actuarial|payment product|firm management|central services|strateg\w+ (?:partnership|& ceo)|charg[ée]\S* de missions|vocational|apprentice hiring|summer student|channel performance|sustainability|explore nomura|\bseo\b", "Autre", "Autre"))]


def role_page(o):
    role = o.get("role")
    if o.get("role_src") != "page" or role not in _PAGE_PREUVE or o.get("sales_level") or _PAGE_TITRE_OK.search(o.get("title", "")):
        return
    t = o.get("title", "")
    for rx, r2, metier in _PAGE_TITRES:
        if rx.search(t):
            o["role"], o["metier"], o["front_office"] = r2, metier, metier == "Front office"
            return
    if not _PAGE_PREUVE[role].search(" . ".join(o.get("missions") or [])):
        o["role"] = "Autre"  # intitulé vague : on garde l'offre en front office, sans lui inventer un métier


def classement_relu(o):
    for co, rx, role, metier, niv in CLASSEMENT_RELU:
        if o.get("company") == co and rx.search(o.get("title", "")):
            if role is None:  # Société Générale : appels d'offres d'un côté, clients entreprises de l'autre
                role, metier = ("Financement / Crédit", _FO) if re.search(r"(?i)coverage", o["title"]) else ("Middle / Back office", _MO)
            o["role"], o["metier"], o["front_office"], o["sales_level"] = role, metier, metier == _FO, niv
            if metier == _FO:
                o.pop("excluded", None)
            return


def regles_titre(o):
    """Corrections de classement qui tiennent à l'intitulé (retours du 25/12). Les corrections faites à la main passent après."""
    t, co = o.get("title", ""), o.get("company")

    def poser(role, metier):
        o["role"], o["metier"], o["front_office"] = role, metier, metier == "Front office"
        if metier != "Front office":
            o["sales_level"] = None
    if co == "Evercore" and re.search(r"(?i)digital infrastructure|generalist|internship programme \(frankfurt|investment banking|advisory", t):
        poser("M&A / Advisory", "Front office")
        o["sales_level"] = None
    if re.search(r"(?i)depositar[íi]a|d[ée]positaire|depositary", t):
        poser("Middle / Back office", "Middle / Back office")
    if co == "TotalEnergies Trading":
        for rx, role, metier in ((r"digital|innovation|\bdata\b", "Tech / Data", "Tech / Data"), (r"regulatory|reporting", "Finance / Contrôle", "Risques / Contrôle"),
                                 (r"trade support|middle office|back office", "Middle / Back office", "Middle / Back office"), (r"coordinator|engagement", "Autre", "Autre")):
            if re.search(rx, t, re.I):
                poser(role, metier)
                break
    if co == "Ardian" and not re.search(r"(?i)\bit\b|\bdata\b|legal|juridique|compliance|audit|sustainab|\bsales\b|corporate finance|capital markets", t):
        if re.search(r"(?i)fund finance", t):  # comptabilité et reporting des fonds
            poser("Finance / Contrôle", "Risques / Contrôle")
        elif re.search(r"(?i)secondaries|infrastructure|expansion|buyout|private equity|customized solutions|investor (?:relations|solutions)", t):
            poser("Private equity / Dette privée", "Front office")
    if co in ("UniCredit", "Deutsche Bank (étudiants)") or (co == "BNP Paribas" and re.search(r"CEO Office", t)):
        for rx, role, metier in (
                (r"rechtsabteilung|rechtsbereich|\blegal\b|corporate history|group governance|start lab|buddy unicredit|ceo office|\bcao\b|management consulting|immobiliengutachter|merchant acquiring|investment bank . central", "Autre", "Autre"),
                (r"kommunikation|communications", "RH / Communication", "Autre"),
                (r"digital & information|digital security", "Tech / Data", "Tech / Data"),
                (r"finance / (?:balance|performance)|chief financial office", "Finance / Contrôle", "Risques / Contrôle"),
                (r"account & master data", "Middle / Back office", "Middle / Back office"),
                (r"privatkundenbank", "Autre", "Banque de détail"),
                (r"firmenkunden|large corporates\b(?!.*coverage)|in der corporate bank", "Financement / Crédit", "Front office")):
            if re.search(rx, t, re.I):
                poser(role, metier)
                break
    if co == "PJT Partners" and re.search(r"(?i)camberview", t):
        poser("M&A / Advisory", "Front office")
        o["sales_level"] = None
    if co in LECTURE_SOC and re.search(r"(?i)\blegal\b|\btax\b|apprenti/", t):
        poser("Finance / Contrôle" if re.search(r"(?i)\btax\b", t) else "Autre", "Autre")
    if co == "Société Générale":
        if re.search(r"(?i)gouvernance|secr[ée]tariat g[ée]n[ée]ral|business management office", t):
            poser("Autre", "Autre")
        elif re.search(r"(?i)contr[ôo]leur permanent|contr[ôo]le permanent|market financial control|validation de mod[èe]les|market risk|risques? (?:de march|op[ée]rationnel)", t):
            poser("Finance / Contrôle" if re.search(r"(?i)financial control", t) else "Risques", "Risques / Contrôle")
        elif re.search(r"(?i)^trainee .*support for ", t):
            poser("Middle / Back office", "Middle / Back office")
        elif re.search(r"(?i)credit advisory", t):
            o["role"] = "Financement / Crédit"
        elif re.search(r"(?i)banquier (?:priv[ée]|patrimonial)", t):
            poser("Banque privée / Wealth", "Front office")
        if re.fullmatch(r"(?i)trainee|intern", t.strip()):  # intitulé vide de sens : poste lu à la main dans l'annonce
            for cle, role in (("trainee-2298", "Sales"), ("trainee-1993", "Marchés de capitaux"), ("intern-567", "Trading")):
                if cle in o["url"]:
                    poser(role, "Front office")
                    if role == "Sales":
                        o["sales_level"] = "sales"
            if "trainee-716" in o["url"]:
                poser("Finance / Contrôle", "Autre")
        if re.search(r"(?i)\bkorea\b", t):  # la page ne donne pas de ville, seulement l'entité coréenne
            o["city"] = "Séoul" if re.search(r"(?i)^hr trainee", t) else "Corée du Sud"
            o.pop("page_city", None)


def zone_of(o):
    """Zone géographique de l'offre (filtre « Zone » du site ; par défaut le site montre le monde entier)."""
    z = ZONE_OF.get((o.get("city") or "").split(" ou ")[0])
    if z:
        return z
    txt = f"{o.get('city', '')} {o.get('loc_raw', '')} {o.get('title', '')}"
    return next((z for rx, z in COUNTRY_ZONE if rx.search(txt)), "Non précisée")


VISA_YES = re.compile(r"visa sponsorship (is )?(available|provided|offered)|(we|will|can) (will |can )?sponsor (your |a )?(work )?visa|"
                      r"sponsorship (is )?available|relocation and visa|prise en charge (du|de votre) visa|visa (support|assistance)", re.I)
VISA_NO = re.compile(r"authori[sz]ation to work in (?:the )?(?:u\.?s|u\.?k|united|eu\b)|(?:must|need to|required to) (?:already |also )?be (?:legally )?(?:authori[sz]ed|eligible) to work in|"
                     r"(must|need to|required to|should) (already )?(have|hold|possess|obtain) (the |a |full |valid )?(legal )?(right|authori[sz]ation|eligibility) to work|"
                     r"valid (work|resident|residence) permit|right to work in|without (the need for )?(visa |employer )?sponsorship|"
                     r"(not|unable to|cannot|won't|will not) (be able to )?(offer|provide|support)? ?(visa )?sponsor|no visa sponsorship|"
                     r"autoris[ée]s? [àa] travailler|autorisation de travail|titre de s[ée]jour|permis de travail|arbeitserlaubnis|"
                     r"(eu|eea) (citizen|national|work permit)", re.I)


def visa_status(desc):
    """« visa » si l'annonce dit prendre en charge le visa, « droit » si elle exige déjà le droit de travailler dans le pays."""
    if VISA_YES.search(desc or ""):
        return "visa"
    if VISA_NO.search(desc or ""):
        return "droit"
    return ""
YEAR_RE = re.compile(r"\b(202[5-9]|2030)\b")


def clean(t: str) -> str:
    t = re.sub(r"<[^>]+>", " ", t or "")
    t = _html.unescape(_html.unescape(t)).replace("\xa0", " ")  # « &#x2013; », « S&#xE3;o » (Citi) → « – », « São »
    t = re.sub(r"\s+", " ", t).strip()
    return re.sub(r"(?i)^job posting title\s*:?\s*", "", t)


def first(regexes, text):
    for name, rx in regexes:
        if rx.search(text):
            return name
    return ""


def classify(title: str, extra: str, location: str) -> dict:
    text = f"{title} {extra}"
    programme = first(PROGRAMMES_RE, title) or first(PROGRAMMES_RE, extra)
    division = first(DIVISIONS_RE, title) or first(DIVISIONS_RE, extra)
    year = ""
    m = YEAR_RE.search(title)
    if m:
        year = m.group(1)
    city = norm_city(location, title)
    role = find_role(title, extra)
    fo = (bool(division) and division not in NON_FRONT) or role in FO_ROLES
    if fo:
        metier = "Front office"
    elif re.search(r"software|engineer|developer|d[ée]veloppeur|\bdata\b|\bit\b|technolog|cyber|machine learning|\bai\b", title, re.I):
        metier = "Tech / Data"
    elif re.search(r"risk|risque|audit|compliance|conformit|control|contr[ôo]le|\bkyc\b|\baml\b", title, re.I):
        metier = "Risques / Contrôle"
    elif re.search(r"operations|op[ée]rations|middle|back office|settlement|onboarding", title, re.I):
        metier = "Middle / Back office"
    else:
        metier = "Autre"
    ls = read_start(title, extra, "") or {}
    start = ls.get("start", "")
    return {"programme": programme or "Stage", "division": division, "year": year, "city": city,
            "front_office": fo, "metier": metier, "role": role or "Autre", "start": start, "ls": ls or None}


PORTAIL_RE = re.compile(r"applicant portal|executive referrals?|talent (?:community|network|pool)$", re.I)  # portails de candidature, pas des offres
PUPIL_RE = re.compile(r"sch[üu]ler|stage d.observation|stage de (?:3e|troisi[èe]me|seconde)|coll[ée]gien|lyc[ée]en", re.I)


# Preuve qu'une offre est un stage, une alternance, un VIE ou un job étudiant : intitulé, type de contrat ou texte de l'annonce
STAGE_TITLE_RE = re.compile(
    r"(?i)\bintern(?:s|ships?|e|es)?\b|\binterns?hip|\bstages?\b|\bstagi?aires?\b|\bstage[ur]|\bstagist|altern(?:an|ie)|apprenti|\bappr\.|(?-i:\bV\.?\s?I\.?\s?E\b)|"
    r"\bbec(?:a|as|ario|aria|arios)\b|pr[áa]cticas|praktik|werkstud|werksstud|student|[ée]tudiant|studium|tiroc|est[áa]gi|\bsummer\b|off[- ]?cycle|placement|co-?op\b|"
    r"spring (?:week|insight)|\binsight|ausbildung|azubi|dual(?:es)? stud|c[ée]sure|gap year|starp|sta[żz](?:yst)?|стаж|\bSTA\b|rechtsreferendar|aprendiz|jovem|industrial trainee")
STAGE_TYPE_RE = re.compile(r"(?i)^(?:stage|interns?(?:hip)?|vie|alternance|apprenti\w*|job [ée]tudiant|student|working student|trainee / internship)\b")
JOB_TYPE_RE = re.compile(r"(?i)^(?:cdi|cdd|graduate programme|zero hours|permanent)\b")
STAGE_TEXT_RE = re.compile(
    r"(?i)\b(?:this|our|the|your|an?|paid|\d+[- ]?months?|month|weeks?|summer|winter|cycle|full[- ]time|academic|curricular)[\s-]+(?:\w+[ -]+){0,2}?(?:internship|industrial placement|work placement)s?\b"
    r"(?!\W{0,2}(?:experience|or (?:work|job|relevant|professional)|exp\b))|\bas an? (?:\w+ ){0,2}intern\b|\binternship (?:program(?:me)?|position|contract|period|duration|will|is|offer|opportunit)|"
    r"\b(?:interns? will|the intern|our interns?)\b|intern and apprentice|job (?:type|family|sub type):? ?intern|traineeship contract|"
    r"\b(?:ce|ton|votre|notre|du|le|ces) stages?\b(?! pr[ée]c)|\bstage de (?:\d|fin|six|quatre|trois)|recherch\w+ (?:un|son|votre)?\s?stag|\bstagiaires?\b|contrat (?:d['’])?(?:en )?(?:alternance|apprentissage)|"
    r"(?-i:\bV\.?I\.?E\b)|volontariat international|apprenticeship|\bapprentices? (?:will|engaged)|\bco-?op (?:term|student|program)|"
    r"\b(?:das|dein|deines|ihr|ihres|unser|pflicht|im) ?praktik(?:um|ums)\b|werkstudent\w*|working student|contratto:? stage|tirocinio (?:curr|extra|di)|\bbecari[oa]\b|"
    r"pr[áa]cticas (?:profesionales|en|remun|acad)|contrato de aprendi")
STAGE_TEXT_NO = re.compile(r"(?i)previous|prior|relevant|completed|\bpast\b|earlier|similar|former|[ée]ventuel|premi[èe]re?|pr[ée]c[ée]dent|convert|returning|a plus")


def contract_type(src, extra):
    """Type de contrat donné par la liste du site : « stage », « emploi » ou None."""
    if src.get("type_first"):  # BNP : la carte commence par « Stage », « CDI », « CDD »…
        x = clean(extra or "")
        x = re.sub(r"^(?:.{0,180}?\s)??(?=(?:CDI|CDD|Stage|VIE|Alternance|Job étudiant|Graduate Programme|Zero Hours)\b)", "", x, count=1)
        return "stage" if STAGE_TYPE_RE.match(x) else "emploi" if JOB_TYPE_RE.match(x) else None
    if src.get("all_internships"):  # liste filtrée « stage » par le site lui-même
        return "stage"
    if src.get("extra_fields") and re.search(r"(?i)\binternship\b", extra or ""):  # Jane Street : « Summer Internship »
        return "stage"
    return None


def stage_text(text, html=""):
    """L'annonce confirme-t-elle un stage ? True / False (emploi, ou rien d'écrit)."""
    et = re.findall(r'employmentType"\s*:\s*\[?\s*"([^"]+)', html or "")
    if any(STAGE_TYPE_RE.match(x) for x in et):
        return True
    if any(JOB_TYPE_RE.match(x) for x in et):
        return False
    for m in STAGE_TEXT_RE.finditer(text or ""):
        if not STAGE_TEXT_NO.search(text[max(0, m.start() - 40):m.end()]):
            return True
    return False


CONVERTS_RE = re.compile(r"(?i)\bconverts? only\b|\bintern converts?\b")  # Citi « Full-Time Analyst (2026 Summer Intern Converts Only) » : une embauche


def confirm_stage(o):
    """Marque « unconf » les offres que rien ne confirme comme stage : ni affichées, ni notifiées (page « Écartées »)."""
    ok = not CONVERTS_RE.search(o.get("title") or "") and (bool(STAGE_TITLE_RE.search(o.get("title") or "")) or o.get("ct") == "stage" or bool((o.get("rd") or {}).get("i")) or is_event_title(o.get("title") or ""))
    if ok:
        o.pop("unconf", None)
    else:
        o["unconf"] = True


def is_internship(title: str, extra: str, all_internships: bool) -> bool:
    if PUPIL_RE.search(title):
        return False
    if NOT_INTERN_RE.search(title) and not re.search(r"intern|stage|summer", title, re.I):
        return False
    return all_internships or bool(INTERN_RE.search(title) or EXTRA_INTERN_RE.search(extra))


EXTRA_INTERN_RE = re.compile(r"\b(intern|interns|internship|internships|stages?|stagiaires?|trainee|alternance|v\.?i\.?e\.?)\b", re.I)


MONTHS = {"jan": 1, "janv": 1, "feb": 2, "fev": 2, "févr": 2, "mar": 3, "mars": 3, "apr": 4, "avr": 4, "may": 5, "mai": 5,
          "jun": 6, "juin": 6, "jul": 7, "juil": 7, "aug": 8, "aou": 8, "août": 8, "sep": 9, "sept": 9, "oct": 10,
          "nov": 11, "dec": 12, "déc": 12}


def find_date(text: str):
    """Cherche une date de publication écrite sur la page (ex. 'Posted Nov. 20, 2026', '20/11/2026', 'il y a 3 jours')."""
    t = (text or "").lower()
    m = re.search(r"(?:il y a|posted|publi[ée]e?)?\s*(\d{1,2})\s*(jours?|days?|heures?|hours?)\s*(?:ago)?", t)
    if m and re.search(r"il y a|ago|posted|publi", t[max(0, m.start() - 12):m.end() + 5]):
        n = int(m.group(1))
        return iso(NOW - (timedelta(hours=n) if m.group(2).startswith(("h", "heure")) else timedelta(days=n)))
    if re.search(r"posted today|aujourd.hui|today", t):
        return iso(NOW)
    if re.search(r"yesterday|hier", t):
        return iso(NOW - timedelta(days=1))
    m = re.search(r"\b(20\d\d)-(\d\d)-(\d\d)\b", t)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.search(r"\b(\d{1,2})[/.](\d{1,2})[/.](20\d\d)\b", t)
        if m:
            d, mo, y = map(int, m.groups())
            if mo > 12:  # format américain mois/jour
                d, mo = mo, d
        else:
            m = re.search(r"\b([a-zéû]{3,5})\.?\s+(\d{1,2}),?\s+(20\d\d)\b", t) or re.search(r"\b(\d{1,2})\s+([a-zéû]{3,5})\.?\s+(20\d\d)\b", t)
            if not m:
                return None
            a1, a2, y = m.groups()
            mon, d = (a1, a2) if a1[0].isalpha() else (a2, a1)
            mo = MONTHS.get(mon[:4].rstrip(".")) or MONTHS.get(mon[:3])
            if not mo:
                return None
            d, y = int(d), int(y)
    try:
        dt = datetime(int(y), int(mo), int(d), 12, tzinfo=timezone.utc)
    except ValueError:
        return None
    return iso(dt) if NOW - timedelta(days=400) < dt <= NOW + timedelta(days=1) else None


def get_path(obj, path):
    for k in (path or "").split("."):
        if obj is None or not k:
            return obj
        obj = obj[int(k)] if isinstance(obj, list) else obj.get(k)
    return obj


def http_json(url, data=None, timeout=40, retries=3, headers=None):
    import time
    body = json.dumps(data).encode() if data is not None else None
    for attempt in range(5):
        req = urllib.request.Request(url, data=body, headers={
            "User-Agent": UA, "Accept": "application/json", **({"Content-Type": "application/json"} if body else {}), **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and attempt < retries:
                time.sleep(4 * (attempt + 1))  # le site demande de ralentir : on attend puis on réessaie
                continue
            raise


NO_PUB_DATE = {"Jane Street"}  # sites dont la seule date est une date de mise à jour : on n'invente pas de date de publication
DATE_KEYS = re.compile(r'"(?:datePosted|datePublished|postedDate|posted_date|publicationDate|publishedDate|PostedDate|postingDate|releasedDate|createdAt|created_at)"\s*:\s*"([^"]{8,30})"')
META_DATE = re.compile(r'<meta[^>]+(?:property|name|itemprop)="(?:article:published_time|datePosted|date|DC.date.issued)"[^>]+content="([^"]{8,30})"', re.I)
DATE_CONTEXT = re.compile(r"(?:posted|publi[ée]e?|date de publication|posting date|date publi|mise en ligne|published|ver[öo]ffentlicht)[^\n<]{0,40}", re.I)


def parse_any_date(v: str):
    v = (v or "").strip()
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return iso(dt) if NOW - timedelta(days=500) < dt <= NOW + timedelta(days=1) else None
    except ValueError:
        return find_date(v)


def date_from_html(html: str):
    """Date de publication d'une page d'offre : données structurées (JobPosting) puis texte 'Publiée le …'."""
    if "careers.societegenerale.com" in html:  # la date écrite dans l'annonce, pas celle de la mise à jour du site
        m = re.search(r'publication_date"[^>]*data-value="(20\d\d-\d\d-\d\d)', html)
        if m:
            return m.group(1) + "T12:00:00+00:00"
        m = re.search(r"(?:Date de publication|Publication date)\W+(\d{1,4})/(\d{1,2})/(\d{1,4})", re.sub(r"<[^>]+>", " ", html))
        if m:
            a, b, c = m.groups()
            return (f"{a}-{b:0>2}-{c:0>2}" if len(a) == 4 else f"{c}-{b:0>2}-{a:0>2}") + "T12:00:00+00:00"
        return None
    for rx in (DATE_KEYS, META_DATE):
        for m in rx.finditer(html):
            d = parse_any_date(m.group(1))
            if d:
                return d
    text = re.sub(r"<[^>]+>", " ", html)
    for m in DATE_CONTEXT.finditer(text):
        snippet = m.group(0)
        if not re.search(r"\d", snippet):  # "Postulez dès aujourd'hui" n'est pas une date de publication
            continue
        d = find_date(snippet)
        if d:
            return d
    return None


_PAGE_CACHE = {}


def fetch_page(url, timeout=15, accept="text/html,application/xhtml+xml"):
    if url in _PAGE_CACHE:
        return _PAGE_CACHE[url]
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = r.read(3_000_000).decode("utf-8", "ignore")
    _PAGE_CACHE[url] = out
    return out


_DESC_HTML = {}
_H_MISS = re.compile(r"^(?:your |vos |key |main |the |principales |votre )?(?:role description|roles? and responsibilities|key accountabilities|"
                     r"what you(?:'|’)ll be doing|your tasks|deine aufgaben|ihre aufgaben|le tue attivit[àa]|responsabilit[àa]|missions?|responsibilities|key responsibilities|responsabilit[ée]s|"
                     r"what you(?:'|’| wi)ll do|what you will be doing|your role|the role|le poste|role description|t[âa]ches|aufgaben|ihre aufgaben|"
                     r"day[- ]to[- ]day|description du poste|descriptif du poste|in this role|as an? .{0,30}intern.{0,20} you will|"
                     r"what you will (?:learn|work on)|your responsibilities|the chance to make an impact|vos missions principales|job description|the opportunity)\b", re.I)
_H_PROF = re.compile(r"^(?:votre |your |candidate |ideal |le |the |required |basic |preferred |minimum )?(?:profil(?:e)?(?: recherch[ée])?|"
                     r"qualifications?|requirements|what we(?:'|’)re looking for|who we(?:'|’)re looking for|what we look for|skills(?: and experience)?|comp[ée]tences|"
                     r"ihr profil|who you are|about you|what you(?:'|’)ll need|what you bring|you have|experience|education|"
                     r"skills required|qualit[ée]s requises|ce que nous recherchons|vous [êe]tes)\b", re.I)


def html_lines(h):
    h = re.sub(r"(?is)<(script|style|nav|header|footer|noscript|svg)[^>]*>.*?</\1>", " ", h or "")
    h = re.sub(r"(?i)<\s*(?:br|/p|/li|/h\d|/div|/tr|/ul|/ol|p|li|h\d|div|ul|ol|tr)\b[^>]*>", "\n", h)
    h = re.sub(r"(?i)<(strong|b)\b[^>]*>", "\n", h)
    h = re.sub(r"<[^>]+>", " ", h)
    h = _html.unescape(_html.unescape(h)).replace("\xa0", " ")
    out = []
    for l in h.split("\n"):
        l = re.sub(r"\s+", " ", l).strip(" •·-–—*▪●◦\t:")
        if l:
            out.append(l)
    return out


SEC_JUNK = re.compile(r"^cerca per parola chiave|^posizioni global|^digital, tech & data management$|^audit, risk, compliance & legal$|^lending, finance, accounting|\{\{|^das deutsche bank praktikum|^ort: |^individuell planbar|we love hearing from anyone|^with [\d,]+ investment professionals|strives to provide outstanding|navigate an increasingly complex world|we can make a great impact for our client|involved in the following areas\W*$|^desirable qualities include\W*$|open to people with disabilities|will be responsible for the following activities\W*$|^we look for .{0,40}candidates who\W*$|your summer will be shaped|you(?:[’\']|’)?ll spend your days|working students, interns|requirements listed above|see above and/or contact|eeo policy|know your rights|\}\}|application limit|recommended jobs|application status|return to |close job|job share|apply now|sign in|"
                      r"cookie|privacy|share this|save job|back to (?:search|results)|view all jobs|similar jobs|log ?in|create (?:an )?alert", re.I)
SEC_BLURB = re.compile(r"since (?:18|19|20)\d\d|known as|global leader|leading (?:global|international|provider|investment)|"
                       r"we(?:'re|’re| are) (?:looking|a |an |one|proud|committed|a global)|driven by|people worldwide|countries (?:around|across)|"
                       r"founded in|internships? (?:are|is) (?:a|an) (?:great|unique|excellent)|on-the-job training|you will receive|"
                       r"nous sommes|leader (?:mondial|européen)|depuis (?:18|19)\d\d|equal opportunit|diversity|inclusi|benefits|avantages|"
                       r"interested in working|not sure where to start|looking for an intern|(?:join|rejoindre) (?:our|notre)|"
                       r"opportunity to experience|chance to get a feel|about (?:us|the (?:firm|company|division))|promote (?:tp icap|tullett|icap|the (?:group|firm|company))|promouvoir|you(?:'|’)ll achieve more at|some careers open more doors|\b(?:est|sont) (?:la|le|l[’']|une?|l[’']une?) (?:des |du )?(?:branche|banque|filiale|leader|acteur|premi[eè]re?|principale?s?|groupe)|"
                       r"\b(?:is|are) (?:the|a|one of the) (?:leading |global |corporate |investment |largest |world[’']?s? )*(?:bank|branch|division|arm|provider|leader|firm|group)\b|^vous souhaitez|^vous (?:avez envie|aimez|êtes passionn|recherchez un stage)|^envie de|"
                       r"^(?:tu|vous) veux|^you want to|^do you want|^are you (?:looking|interested|passionate|curious|eager)|^looking for an? (?:internship|opportunity|exciting)|"
                       r"^want to|^interested in (?:a|an|joining)|^ready to|^pr[êe]t(?:e)? à|^(?:si|if) (?:vous|you) |^du hast lust|^lust auf|^bist du|^suchst du|^möchtest du|^#\w|^(?:you are joining|you will join|join our|vous rejoindrez|vous rejoignez|rejoignez)\b|^(?:l[’']équipe|the team|our team|notre équipe|cette équipe)\b|^[\w’' -]{3,40} team$|"
                       r"a pour principales missions|provides? coverage across|"
                       r"(?:are|is) organi[sz]ed (?:geographically|by|around)|receive training|real responsibilities alongside|all figures are sourced", re.I)
SEC_DATE = re.compile(r"\b(?:january|february|march|april|may|june|july|august|september|october|november|december|janvier|février|mars|avril|"
                      r"mai|juin|juillet|août|septembre|octobre|novembre|décembre)\b.{0,25}\b20\d\d\b|start dates?|date de début|"
                      r"dates? de (?:démarrage|début)|^durée|^duration", re.I)
SEC_HEAD = re.compile(r"(?:overview|duration|responsibilities|competencies|requirements|qualifications|profile|description|"
                      r"education|skills|experience|about you|programme|program)$", re.I)


# condition d'études ou langue demandée : gardée même si la ligne est courte ou contient une date (« graduating in June 2028 », « Vous maîtrisez l'allemand »)
SEC_COND = re.compile(r"(?i)\b(?:graduat(?:e|ing|ion)|penultimate|final[- ]year|pre-final|avant-derni[èe]re ann[ée]e|derni[èe]re ann[ée]e|ann[ée]e de c[ée]sure|gap year|c[ée]sure)\b|"
                      r"\b(?:fluen\w+|proficien\w+|native|ma[îi]tris\w+|courant|parlez|command|kenntnisse|flie(?:ß|ss)end|verhandlungssicher\w*|spoken|written|langues?|languages?|anglais courant)\b.{0,60}"
                      r"\b(?:english|anglais|englisch\w*|german|allemand|deutsch\w*|french|fran[çc]ais|italian|italien|spanish|espagnol|dutch|n[ée]erlandais|mandarin|cantonese|chinois|chinese|japanese|korean|portuguese|arabic)\b")


def clean_section(lst):
    """Garde seulement les vraies tâches / critères (pas la présentation de la société, les intertitres, les dates, les menus).
    5 lignes au plus ; moins de 2 lignes fiables = rien."""
    out = []
    for l in lst or []:
        l = re.sub(r"\s+", " ", l).strip(" •·-–—*▪●◦:;")
        words = l.split()
        cond = SEC_COND.search(l) and not re.search(r"(?i)start dates?|date de d[ée]but|\bapply\b|graduate (?:program|scheme|role)", l)
        if len(l) < (12 if cond else 20) or SEC_JUNK.search(l) or (not cond and (SEC_BLURB.search(l) or SEC_DATE.search(l))) or re.search(r"(?i)\s(?:à|de|to|in|on|for|um|zu|les suivantes|following)$", l):
            continue
        if len(words) <= 5 and not re.search(r"[.,;:!?]", l) and ((SEC_HEAD.search(l) and len(words) <= 3) or all(w[:1].isupper() for w in words if w.isalpha())):
            continue  # intertitre
        if l not in out:
            out.append(l)
    while len(out) > 5:  # plus de 5 lignes : les conditions (études, langue) passent avant le reste, dans l'ordre de l'annonce
        k = next((i for i in range(len(out) - 1, -1, -1) if not SEC_COND.search(out[i])), len(out) - 1)
        out.pop(k)
    return out if len(out) >= 2 else []


_K_MISS = re.compile(r"responsibilit|accountabilit|\bmissions?\b|\btasks?\b|t[âa]ches|aufgaben|attivit[àa]|what you(?:'|’|\s?wi)ll (?:do|be doing)|"
                     r"what you will do|what will you do|day[- ]to[- ]day|your role|the role|role overview|job purpose|make an impact|vos activit|le poste|"
                     r"in this (?:role|position)|as an? .{0,30}(?:intern|analyst|trainee).{0,20}you will|you will:|ce que vous ferez", re.I)
_K_PROF = re.compile(r"qualification|requirement|competenc|comp[ée]tences|\bprofil|\bskills\b|looking for|recherchons|about you|who you are|"
                     r"you(?:'|’)ll need|you bring|you have|\bessential\b|\bdesired\b|nice to have|education|experience required|"
                     r"qualit[ée]s|ihr profil|dein profil|il tuo profilo|requisiti|what we need|ideal candidate|candidat id[ée]al|eligibility|"
                     r"must[- ]haves?|nice[- ]to[- ]have|assessment criteria|crit[èe]res", re.I)


# Intertitres relevés le 27/12 dans les annonces de BNP Paribas, UBS, Macquarie, MUFG, UniCredit, Jane Street, Bunge, Oddo BHF…
_X_STOP = re.compile(r"(?i)^(?:plus qu.un poste|more than a (?:job|position)|pourquoi nous (?:choisir|rejoindre)|why (?:choose|join)|porque se juntar|por que |das bieten wir|benefits: |cosa (?:ti )?offriamo|chi siamo|wer wir sind|ihre verg[üu]tung|nossa presen|what does our|compensation|what you(?:[’']ll| will) get\b(?! to\b)|"
                     r"your team\b|your program|our business areas|who we are|inclusion at|what (?:you )?can (?:you )?expect\W*$|what we offer|we offer|ce que nous offrons|les informations pratiques|jane street is an|base salary|"
                     r"über uns|beschreibung des unternehmens|remote working|diversity and|streams\W*$|for\W*$|ready to make|our presence|start date|press space or enter)")
_X_MISS = re.compile(r"(?i)^(?:.{0,30}main activities\b.{0,8}$|principais atribui|.{0,40}das erwartet dich(?: bei uns)?\W*$|deine? (?:bereichsspezifischen )?aufgaben\W*$|your day.to.day will include|di cosa ti occuperai|haupt(?:t[äa]tigkeiten|aufgaben)|as a (?:participant|sales intern),? you will\W*$|"
                     r"you(?:[’']|’)?ll get to\W*$|what role will you play|about the (?:position|role)\W*$|main acc\w*ilit|what will you do|cosa farai|que har[áa]s|o que (?:você )?far[áa]|"
                     r".{0,250}(?:following|daily|these) (?:daily )?(?:activities|tasks|responsibilities)\W*$|.{0,120}(?:alle|le) seguenti attivit[àa]\W*$|.{0,200}missions suivantes\W*$)")
_X_PROF = re.compile(r"(?i)^(?:deine qualifikationen\W*$|dein profil\W*$|et si c.?[ée]tait vous|(?:and )?(?:what )?if it (?:was|were) you|profile required|requisitos|requisiti|profilo ricercato|das erwarten wir|.{0,40}das bringst du mit|who can apply|your expertise|what you offer\W*$|anforderungsprofil|what you will need|"
                     r"we(?:[’']|’)?re looking for a candidate who|profile and skills|what we look for in|.{0,40}candidates? (?:will have|must)\W*$|we(?:[’\']|’)?re looking for .{0,30}who are\W*$|to be considered\b.{0,50}you (?:will|must)\W*$|you should be\W*$|cosa cerchiamo|il tuo profilo)")


def _phrases(l):
    """Un long paragraphe devient une phrase par ligne (sinon il était ignoré en entier)."""
    if len(l) <= 260:
        return [l]
    return [x.strip() for x in re.split(r"(?<=[.;])\s+(?=[A-ZÀ-Ý])", l) if x.strip()]


def _head(l, strict, loose):
    if len(l) <= 160 and re.search(r"(?i)(?:main tasks|your tasks|tasks|responsibilities|missions) (?:are|include|will be)\s*:?$|you will\s*:$|"
                                   r"vos (?:principales )?missions (?:sont|seront)\s*:?$|we are looking for\s*:?$", l):
        return bool(loose.search(l))  # « In collaboration with your tutor, your main tasks are: » (Natixis)
    if len(l) > 70:
        return False
    if strict.match(l):
        return True
    w = l.split()
    if len(w) > 7 or re.search(r"[.!;]$", l) or not loose.search(l):
        return False
    if len(w) <= 4 and l[:1].isupper() and loose.search(l) and re.search(r"(?i)responsibilit|accountabilit|requirements?\b|qualifications?\b|eligibility|"
                                                     r"must[- ]haves?|nice[- ]to[- ]have|assessment criteria|missions?\b|profil", l):
        return True  # « Principal responsibilities », « Core responsibilities », « Eligibility », « Must-haves » (HSBC)
    caps = sum(1 for x in w if x[:1].isupper()) >= max(2, len(w) * 0.6)
    return l.endswith(":") or (l.endswith("?") and len(w) <= 6) or caps or l.isupper() or (len(w) <= 5 and loose.search(l).start() <= 12 and not loose.search(l).start() > 0 and len(w) <= 2)


def sections(h):
    """Missions et profil demandé, lus sous les intertitres de l'annonce (« Vos missions », « Responsibilities », « Profil »…)."""
    return {k: clean_section(v) for k, v in sections_brut(h).items()}


def langs_fiche(h):
    """Langue exigée dans les parties « missions » et « profil » : une langue « appréciée » ou au choix ne compte pas."""
    out = []
    for l in (x for v in sections_brut(h).values() for x in v):
        for c in re.split(r"(?<=[.;])\s+", l):
            if _NON_SOC.search(c) or re.search(r"(?i)\bor\b|\bou\b|\boder\b", c) and re.search(r"(?i)french|fran[çc]ais|franz", c):
                continue
            ks = find_langs(c, "")
            if re.search(r"(?i)kenntnisse\b.{0,60}\bdeutsch\b|\bdeutsch\w*\b.{0,30}kenntnisse", c) and "Allemand" not in ks:
                ks.append("Allemand")
            out += [k for k in ks if k not in out]
    return out[:3]


def sections_brut(h):
    # un mot en gras au milieu d'une puce ne coupe pas la phrase (« Vous maîtrisez <strong>l'allemand</strong> »)
    h = re.sub(r"(?is)<li\b[^>]*>.*?</li>", lambda m: re.sub(r"(?i)</?(?:strong|b)\b[^>]*>", "", m.group(0)), h or "")
    lines = [p for l in html_lines(h) for p in _phrases(l)]
    res, cur = {"missions": [], "profil": []}, None
    for l in lines:
        short = len(l) <= 70
        if re.match(r"(?i)press space or enter", l):
            continue
        if short and _X_STOP.match(l):
            cur = None; continue
        if _X_PROF.match(l) and len(l) <= 90:
            cur = "profil"; continue
        if _X_MISS.match(l) and not (cur == "profil" and re.search(r"(?i)about the", l)):
            cur = "missions"; continue
        if _head(l, _H_MISS, _K_MISS) and not (cur == "profil" and _K_PROF.search(l)):
            cur = "missions"; continue
        if _head(l, _H_PROF, _K_PROF):
            cur = "profil"; continue
        if short and re.search(r"(?i)\bbenefits?\b|was wir (?:dir |ihnen )?bieten|wir bieten|unser angebot|what we offer|ce que nous offrons|nous offrons|lust auf", l):
            cur = None; continue
        if short and (l.endswith("?") or re.match(r"(?i)^(about|à propos|why|pourquoi|our|nos|benefits|avantages|what we offer|we offer|how to apply|"
                                                  r"apply(?! as| for a)|postuler|location|lieu|contract|type de contrat|salary|rémunération|equal|diversity|additional information|"
                                                  r"informations? compl[ée]mentaires?|business descriptor|issued by|note:|disclaimer|submitting your application)\b", l)):
            cur = None; continue
        if cur and 18 <= len(l) <= 480 and len(res[cur]) < 12:
            if l not in res[cur]:
                res[cur].append(l if len(l) <= 220 else l[:220].rsplit(" ", 1)[0] + "…")
    return res


# Sociétés ajoutées le 25/12 : intertitres propres à leurs annonces (missions, profil, et ce qui ne doit être pris ni dans l'un ni dans l'autre)
LECTURE_SOC = {"Bloomberg", "BBVA", "Rabobank", "Schroders", "Allianz GI", "DWS", "Pictet", "Evercore", "Moelis", "PJT Partners", "CIBC", "Vontobel"}
FICHE_SOC = {"Bloomberg", "BBVA", "Rabobank", "Schroders", "Allianz GI", "DWS"}
_S_MISS = re.compile(r"(?i)^(?:what you(?:[’']ll| will)? do\b|what you will be doing|as our dws intern\b.*you(?: will|[’']ll)\W*$|as (?:our|an?) .{0,60}intern\b.{0,60}you(?: will|[’']ll)\W*$|we(?:[’']ll| will) trust you to\W*$|"
                     r"(?:your |key |main |primary )?responsibilities\b.{0,30}$|your (?:tasks|role)\W*$|you and your job\W*$|as a financial analyst intern, you will.*|what will you (?:learn and )?do\b.*|at a glance\W*$|what you[’']ll (?:be )?do(?:ing)?\W*$|"
                     r"(?:tus |las |principales )?funciones\b.*|qu[ée] har[áa]s\W*$|¿qu[ée] har[áa]s.*|tareas\b.{0,40}$|responsabilidades\b.{0,30}$|(?:the|your) role\W*$|you will\W*$|job description\W*$|wat ga je doen.*|dit ga je doen.*|jouw rol\W*$|"
                     r".{0,60}(?:tasks|responsibilities) (?:will )?include\W*$|what you[’']ll get up to\W*$|als praktikant.{0,70}wirst du\W*$|jij en je functie\W*$|das erwartet dich.{0,20}$|throughout the programme you will\W*$|what you[’']ll be doing\W*$|as our dws\W*$|investment real estate intern, you will\W*$|what[’']s the role\W*$|.{0,40}(?:as an? |the )?(?:dws )?intern,? you will\W*$)")
_S_PROF = re.compile(r"(?i)^(?:what you bring\b|.{0,60}(?:teams?|team is|we) (?:are|is|re|[’']re) looking for\W*$|.{0,30}looking for\W*$|you(?:[’']ll| will)? need to have\W*$|you[’']ll need.*|what we(?:[’']re| are)? look(?:ing)? for\W*$|eligibility\W*$|"
                     r"your profile\W*$|you have\W*$|skills(?:,? (?:and |knowledge|experience|qualifications).{0,40})?\W*$|qualifications\b.{0,30}$|requirements\W*$|who you are\W*$|about you\W*$|you and your talent\W*$|you[’']ll need to have\W*$|"
                     r"¿?qu[ée] buscamos.*|requisitos\b.{0,40}$|¿?cu[áa]les son los requisitos\W*$|perfil\W*$|tu perfil\W*$|(?:the )?ideal candidate\W*$|jouw profiel\W*$|wie ben jij.*|dit ben jij.*|dit breng je mee.*|knowledge, experience and qualifications\W*$|we(?:[’']d| would) love to see\W*$|"
                     r"what are we looking for\W*$|the knowledge, experience and qualifications you need.*|the knowledge, experience and qualifications that will help.*|to be considered for .{0,60}you must have\W*$|what do you bring\W*$|das bringst du mit\W*$|required skills and capabilities\W*$|what you[’']ll be like\W*$|(?:the )?knowledge, (?:qualifications and experience|experience and qualifications) (?:you|we).{0,25}$|must[- ]haves?\W*$|met jouw talenten\W*$|das team sucht.*|.{0,60}team (?:is looking|sucht)\b.{0,40}$)")
_S_STOP = re.compile(r"(?i)^(?:what we offer|we offer|our offer|ai (?:&|and) future skills|our application process|application process|our commitment|about (?:dws|allianz|bloomberg|rabobank|bbva|schroders|the (?:team|dws internship|job))|"
                     r"how to apply|good to know|to support our recruiters|skills that will be acquired|does this sound like you|why bloomberg|discover what makes|start date|apply by|apply now|back to|¿te interesa|¿qu[ée] te ofrecemos|"
                     r"¿qu[ée] aprender|ubicaci[óo]n|skills$|benefits|your benefits|you can expect|compensation|salary|what(?:[’']s| is) in it for you|who we[’']re looking for.{40,}|wat (?:bieden|krijg)|solliciteren|a good match|questions about|location\W*$|"
                     r"we are an equal|we[’']re an equal|equal opportunit|the base|about us|our (?:shared )?(?:future|culture|values)|contract\W*$|contacts?\W*$|further information|we recognise|we.{0,10}schroders|private wealth coverage germany|xtrackers sales strategy|"
                     r"digital distribution$|ccd wholesale|if this sounds like you|come as you are|together we|you and the application|more about|selection procedure|please note|resumes must|our commitment to you|laten we elkaar|dit is wat|samen bereiken|ki (?:&|und) zukunft|das bieten wir|¿?qu[ée] (?:te )?ofrecemos|¿?qu[ée] aprender[áa]s|seguro que tienes|⚠|nota:|mit der abgabe|über schroders|the team\W*$|the right to live|¿?te interesa|this internship provides|if you want to begin|unser bewerbung|unser engagement|what you[’']ll learn|internship overview|goed om te weten|what[’']s it like|what is bloomberg|about the .{0,40}team\W*$)")


def ld_description(html):
    """Texte complet de l'annonce donné par la page aux moteurs de recherche (JobPosting)."""
    for m in re.finditer(r"(?is)<script[^>]*ld\+json[^>]*>(.*?)</script>", html or ""):
        try:
            j = json.loads(m.group(1), strict=False)
        except Exception:
            continue
        for x in (j if isinstance(j, list) else j.get("@graph", [j]) if isinstance(j, dict) else []):
            if isinstance(x, dict) and x.get("@type") == "JobPosting" and x.get("description"):
                return _html.unescape(x["description"])
    return ""


def fiche_soc(html, company):
    """Missions et vrais critères, pour les sociétés du 25/12. Rien de trouvé = rien d'affiché."""
    mis, pro, eli, cur = [], [], [], None
    if company == "BBVA":  # le gras est au milieu des phrases : on ne coupe pas dessus
        html = re.sub(r"(?i)</?(?:strong|b|em|i|span)\b[^>]*>", "", html or "")
    lim = 700 if company == "BBVA" else 170
    for l in html_lines(html):
        l = re.sub(r"^[^\w¿(«\"']+", "", l.replace("\u200d", "").strip())
        if not l:
            continue
        if _S_STOP.search(l) or (company == "Schroders" and re.match(r"(?i)who we(?:[’']re| are) looking for", l)):
            cur = None
            continue
        if len(l) < lim and _S_PROF.search(l):
            cur = eli if re.match(r"(?i)eligibility", l) else pro
            continue
        if len(l) < lim and _S_MISS.search(l):
            cur = mis
            continue
        if company == "BBVA" and cur and cur[-1][-1:] not in ".:;!?":  # phrase coupée par un mot en gras
            cur[-1] = re.sub(r"\s+([.,;)])", r"\1", (cur[-1] + " " + l))[:400]
            continue
        if cur is not None and len(l) >= 12 and not SEC_JUNK.search(l) and not re.match(r"(?i)eligibility based on", l):
            cur.append(l[:400])
    def net(L):
        out = []
        for l in L:
            l = re.sub(r"\s+", " ", l).strip(" •·-–—*▪●◦:;")
            if l and l not in out:
                out.append(l)
        return out
    mis, pro, eli = net(mis), net(pro), net(eli)
    if not mis:  # missions écrites en une phrase (« You'll gain hands on reporting experience, conduct… »)
        txt = " ".join(html_lines(html))
        mis = net(re.findall(r"(?<=[.!?] )(?:You[’']ll|You will) (?:gain|work|support|help|conduct|assist|learn)\b[^.!?]{40,380}[.!?]", txt)[:3])
        mis = [re.sub(r"^You(?:[’']ll| will) (\w)", lambda m: m.group(1).upper(), x) for x in mis]
    if eli:  # DWS : langue et diplôme demandés d'abord, puis les compétences
        lang = [l for l in eli + pro if re.search(r"(?i)\b(?:german|french|english|italian|language)\b", l)][:1]
        dipl = [l for l in eli if re.search(r"(?i)student|graduat|degree|bachelor|master|gap year|work experience", l)][:2]
        pro = lang + dipl + [l for l in pro if l not in lang + dipl]
    return {"missions": mis[:5], "profil": pro[:5]}


def detail_soc(o):
    """(texte complet, HTML) de l'annonce pour les sites des sociétés du 25/12 ; None si le site n'a pas de lecture à part."""
    url, u = o["url"], urllib.parse.urlparse(o["url"])
    if u.netloc.endswith("oraclecloud.com") and o.get("company") == "Schroders":
        m = re.search(r"/sites/([^/]+)/job/([^/?#]+)", u.path)
        j = http_json(f"https://{u.netloc}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true&finder=ById;Id=%22{m.group(2)}%22,siteNumber={m.group(1)}")["items"][0]
        h = (j.get("ExternalDescriptionStr") or "")
        for k, t in (("ExternalResponsibilitiesStr", "Responsibilities"), ("ExternalQualificationsStr", "Qualifications")):
            if j.get(k):
                h += f"<h3>{t}</h3>{j[k]}"
        return h
    if re.search(r"careers\.allianz\.com|rabobank\.jobs", u.netloc):
        return ld_description(fetch_page(url))
    if re.search(r"bloomberg\.avature\.net|groupgti\.com", u.netloc):
        h = fetch_page(url)
        h = re.sub(r"(?is)<(script|style|nav|header|footer|noscript|svg)[^>]*>.*?</\1>", " ", h)
        i = re.search(r"(?i)>\s*description(?: &amp;| &| and)?(?: requirements)?\s*<", h)
        return h[i.start() + 1:] if i else h
    return None


def _boards():
    try:
        import yaml
        L = yaml.safe_load((Path(__file__).resolve().parent / "sources.yaml").read_text(encoding="utf-8"))["sources"]
        return {x["name"]: x["board"] for x in L if x.get("type") == "greenhouse" and x.get("board")}
    except Exception:
        return {}


GH_BOARDS = _boards()
FICHE_V = 4  # à augmenter pour relire les annonces front office (3 : conditions d'études et de langue gardées)


def detail_text(o):
    """(texte de l'annonce, texte complet de la page) — passe par l'API du site quand la page est vide sans JavaScript
    (Workday, Eightfold, sites WordPress BPCE / Natixis)."""
    url = o["url"]
    u = urllib.parse.urlparse(url)
    if "myworkdayjobs.com" in u.netloc:
        parts = [x for x in u.path.split("/") if x]
        if parts and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", parts[0]):
            parts = parts[1:]
        tenant = u.netloc.split(".")[0]
        api = f"https://{u.netloc}/wday/cxs/{tenant}/{parts[0]}/" + "/".join(parts[1:])
        j = json.loads(fetch_page(api, accept="application/json")).get("jobPostingInfo", {})
        _DESC_HTML[url] = j.get("jobDescription", "")
        t = clean(j.get("jobDescription", ""))
        return t, t
    m = re.search(r"/careers/job/(\d+)", u.path)
    if m and ("careers" in u.netloc or u.netloc.endswith("eightfold.ai")) and not u.netloc.endswith("workday.com"):
        dom = {"mlp.eightfold.ai": "mlp.com"}.get(u.netloc) or ".".join(u.netloc.split(".")[-2:])
        j = json.loads(fetch_page(f"https://{u.netloc}/api/apply/v2/jobs/{m.group(1)}?domain={dom}", accept="application/json"))
        _DESC_HTML[url] = j.get("job_description", "")
        t = clean(j.get("job_description", ""))
        return t, t
    if u.netloc.endswith(".talentview.io") and "/jobs/" in u.path:  # Talentview (Tikehau) : l'annonce est en JSON
        slug = u.path.split("/jobs/")[1].split("/")[0]
        api = f"https://api.talentview.io/funnel/v2/companies/{u.netloc.split('.')[0]}/campaigns/{slug}"
        j, errs = None, []
        for ua in (UA, "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"):
            req = urllib.request.Request(api, headers={"User-Agent": ua, "Accept": "application/json, text/plain, */*", "Origin": f"https://{u.netloc}",
                                                       "Referer": f"https://{u.netloc}/", "Accept-Language": "en"})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    j = json.load(r)
                break
            except urllib.error.HTTPError as e:
                errs.append(f"{e.code} {e.read(120).decode('utf-8', 'ignore')}")
        if j is None:
            raise RuntimeError("talentview " + " | ".join(errs) + " " + api[-60:])
        mo = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
        extra = ""
        if j.get("job_start"):
            y, m = j["job_start"][:4], int(j["job_start"][5:7])
            extra += f"<p>Start date: {mo[m - 1]} {y}</p>"
        if j.get("contract_duration") and str(j.get("contract_duration_unit", "")).startswith("month"):
            extra += f"<p>Duration: {j['contract_duration']} months</p>"
        html = f"<h3>Missions</h3>{j.get('description') or ''}<h3>Profile</h3>{j.get('profile') or ''}"
        _DESC_HTML[url] = html
        t = clean(re.sub(r"<[^>]+>", " ", extra + html))
        return t, t
    m = re.search(r"/sites/([^/]+)/job/(\w+)", u.path)
    if m and u.netloc.endswith("oraclecloud.com"):  # Oracle (Lazard, J.P. Morgan…) : l'annonce est en JSON
        q = urllib.parse.quote(f'ById;Id="{m.group(2)}",siteNumber={m.group(1)}', safe=";=,")
        it = json.loads(fetch_page(f"https://{u.netloc}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true&finder={q}",
                                   accept="application/json")).get("items") or []
        if it:
            it = it[0]
            h = (it.get("ExternalDescriptionStr") or "") + "".join(
                f"<h3>{t}</h3>{it[k]}" for k, t in (("ExternalResponsibilitiesStr", "Responsibilities"), ("ExternalQualificationsStr", "Qualifications")) if it.get(k))
            if len(h) > 200:
                _DESC_HTML[url] = h
                t = "\n".join(html_lines(h))[:30000]
                return t, t
    m = re.search(r"gh_jid=(\d+)", u.query) or re.search(r"greenhouse\.io/[^/]+/jobs/(\d+)", url)
    b = GH_BOARDS.get(o.get("company"))
    if m and b:  # Greenhouse : beaucoup de sociétés affichent l'annonce dans un cadre que la page ne contient pas
        j = json.loads(fetch_page(f"https://boards-api.greenhouse.io/v1/boards/{b}/jobs/{m.group(1)}", accept="application/json"))
        h = _html.unescape(j.get("content") or "")
        if len(h) > 200:
            _DESC_HTML[url] = h
            t = "\n".join(html_lines(h))[:30000]
            return t, t
    m = re.search(r"jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{36})", url, re.I)
    if m:
        for j in json.loads(fetch_page(f"https://api.ashbyhq.com/posting-api/job-board/{m.group(1)}", accept="application/json")).get("jobs", []):
            if j.get("id") == m.group(2) and j.get("descriptionHtml"):
                _DESC_HTML[url] = j["descriptionHtml"]
                t = "\n".join(html_lines(j["descriptionHtml"]))[:30000]
                return t, t
    if u.netloc == "jobs.ubs.com":  # UBS : l'annonce est codée dans la page, rubrique par rubrique (« Your role », « Your expertise »…)
        raw = _html.unescape(fetch_page(url))
        dec = lambda x: json.loads('"' + x + '"')
        h = "".join(f"<h3>{dec(a)}</h3><p>{dec(b)}</p>" for a, b in dict.fromkeys(
            re.findall(r'"QuestionName":"((?:[^"\\]|\\.)*)","AnswerValue":"((?:[^"\\]|\\.)*)"', raw)) if len(b) > 1)
        if len(h) > 600:
            _DESC_HTML[url] = h
            t = "\n".join(html_lines(h))[:30000]
            return t, t
    if u.netloc in ("recrutement.bpce.fr", "recrutement.natixis.com"):
        slug = [x for x in u.path.split("/") if x][-1]
        lang = "en" if u.path.startswith("/en/") else "fr"
        ids = json.loads(fetch_page(f"https://{u.netloc}/wp-json/wp/v2/job?slug={slug}&_fields=id", accept="application/json"))
        if ids:
            j = json.loads(fetch_page(f"https://{u.netloc}/wp-json/bpce/v1/posts/?_uid=job-{ids[0]['id']}&lang={lang}", accept="application/json"))
            c = j.get("content", {})
            mt = (c.get("main") or {}).get("text") if isinstance(c.get("main"), dict) else None
            if mt:
                _DESC_HTML[url] = mt  # le texte HTML de l'annonce (intertitres « What you will be doing »…)
            t = clean(json.dumps(c.get("main", c), ensure_ascii=False).replace("\\n", " "))
            return t[:20000], t[:20000]
    if o.get("company") in LECTURE_SOC:  # annonce entière (les langues demandées sont souvent tout en bas)
        h = detail_soc(o)
        if h:
            _DESC_HTML[url] = h
            t = "\n".join(html_lines(h))[:30000]
            return t, t
    html = fetch_page(url)
    body = re.sub(r"(?is)<(script|style|nav|header|footer|noscript)[^>]*>.*?</\1>", " ", html)
    return page_text(html, o.get("title", "")), clean(body)[:30000]


def start_from_detail(o, desc, full):
    ref = None
    try:
        ref = datetime.fromisoformat(o.get("first_seen") or o.get("published") or iso(NOW))
    except Exception:
        ref = NOW
    st = find_start(desc, ref=ref)
    if not st or st == "asap":
        st2 = find_start(full, ref=ref)
        if st2 and st2 != "asap":
            st = st2
        st = st or st2
    if not st:  # dernier recours : « Summer 2027 » écrit dans l'annonce elle-même
        m = SEASON_RE.search(desc or "")
        if m:
            st = f"20{m.group(2) or m.group(3)}-{SEASON_MONTH[(m.group(1) or m.group(4)).lower()]:02d}"
    return st


# --- durée du stage et langue exigée (lues dans l'annonce)
_NUMW = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
         "twelve": 12, "un": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "douze": 12,
         "sechs": 6, "zwölf": 12, "sei": 6, "dodici": 12, "seis": 6, "doce": 12}
_NUM = r"(\d{1,2}|" + "|".join(sorted(_NUMW, key=len, reverse=True)) + r")"
DUR_RE = re.compile(r"(?<![\d/.,€$£])\b" + _NUM + r"\s*(?:(?:-|–|to|à|a|or|ou|bis|al)\s*" + _NUM + r"\s*)?[- ]?"
                    r"(mois|months?|monate?n?|mesi|meses|maanden|weeks?|semaines|wochen|settimane|semanas)\b", re.I)
DUR_BAD_BEFORE = re.compile(r"(within|after|every|last|past|over the|tous les|après|dans les|depuis|ago|il y a|prochains|next|first|"
                            r"premiers|notice|préavis|probation|période d.essai|minimum|at least|au moins|mindestens|plus de|more than|up to)\W*$", re.I)
DUR_BAD_AFTER = re.compile(r"^\W*(?:of |d.|de )?(?:professional |relevant |prior |work |previous )?(?:exp[ée]rience|berufserfahrung|esperienza|experiencia|"
                           r"ago|after|post|following|before|prior|notice)", re.I)


def find_duration(*texts):
    """(libellé, mois) : « 6 mois », « 4-6 mois », « 10 sem. »… pris dans le titre en priorité, puis dans l'annonce."""
    for t in texts:
        for m in DUR_RE.finditer(t or ""):
            if DUR_BAD_BEFORE.search(t[max(0, m.start() - 25):m.start()]) or DUR_BAD_AFTER.search(t[m.end():m.end() + 30]):
                continue
            a = m.group(1).lower()
            a = int(a) if a.isdigit() else _NUMW.get(a)
            b = m.group(2)
            b = (int(b) if b.isdigit() else _NUMW.get(b.lower())) if b else None
            unit = m.group(3).lower()
            weeks = unit.startswith(("week", "semaine", "woche", "settiman", "semana"))
            hi = b or a
            if not a or (b and b < a):
                continue
            if weeks:
                if not 2 <= hi <= 26:
                    continue
                return (f"{a}-{b} sem." if b else f"{a} sem."), round(hi / 4.33, 1)
            if not 1 <= hi <= 24:
                continue
            return (f"{a}-{b} mois" if b else f"{a} mois"), float(hi)
    return "", None


# ============================================================ début et durée du stage : lecture de toute l'annonce
# Tout ce qui est renvoyé est écrit dans l'annonce ; une période (« Q1 2027 ») reste une période, sans mois inventé.
DATES_V = 2
ONE_OFFER = ("greenhouse.io", "altays-progiciels.com", "lever.co", "point72.com", "euronext.com", "recruitment.macquarie.com", "jobs.ubs.com", "optiver.com", "jefferies.tal.net", "careers.bankofamerica.com")  # la page ne contient que cette annonce : tout le texte compte
_ML = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
_MF = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"]
_MM = dict(START_MONTHS, **{"sett": 9, "gen": 1, "ene": 1, "ago": 8, "dic": 12, "januari": 1, "februari": 2, "maart": 3, "mei": 5, "augustus": 8, "september": 9,
                            "okt": 10, "dez": 12, "mrz": 3, "mär": 3, "septembre": 9, "styczeń": 1, "marca": 3, "lipiec": 7, "lipca": 7})
_M = r"(?:" + "|".join(sorted(map(re.escape, _MM), key=len, reverse=True)) + r")(?![a-zà-ÿ])\.?"
_Y = r"(?:20(?:2[4-9])|['’]2[4-9])"
_D = r"(?:(?:\d{1,2}|1er)(?:st|nd|rd|th|er|\.)?\s*(?:of |de |di )?)"
_WDAY = r"(?:(?:mon|tues?|wednes|thurs?|fri|satur|sun)(?:day)?,?\s*)"
_SEP = r"(\s*(?:-|–|—|/|,|&|\+|\bto\b|\btill?\b|\buntil\b|\bthrough\b|\bthru\b|\bau?\b|\bà\b|\bjusqu['’](?:au|à|en)(?: fin)?|\bbis(?: ende| zum)?\b|\band\b|\bet\b|\bund\b|\bor\b|\bou\b|\boder\b|\bal?\b|\bo\b|\be\b|\by\b|\bhasta\b|\bfino a\b|\btot\b)\s*(?:the |mid[- ]|end of |late |early |fin |le |au |zum |ende )?)"
MONTHS_RE = re.compile(r"\b(" + _D + r")?(" + _M + r")(?:\s+(\d{1,2})(?:st|nd|rd|th)?\b(?!\s*(?:mois|months|%|€)))?(?:,?\s*(?:de |del |of )?(" + _Y + r"))?"
                       r"(?:" + _SEP + _WDAY + r"?(" + _D + r")?(" + _M + r")(?:\s+(\d{1,2})(?:st|nd|rd|th)?\b)?(?:,?\s*(?:de |del |of )?(" + _Y + r"))?)?", re.I)
ISO_RE = re.compile(r"(?<![\d/.-])(20(?:2[4-9]))[-/](0[1-9]|1[0-2])(?:[-/](0[1-9]|[12]\d|3[01]))?(?![\d/])")
DMY_RE = re.compile(r"(?<![\d/.-])(\d{1,2})([./-])(\d{1,2})\2(20(?:2[4-9]))(?!\d)")
MY_RE = re.compile(r"(?<![\d/.-])(0?[1-9]|1[0-2])[./](20(?:2[4-9]))(?!\d)")
_ORD = {1: r"(?:1(?:st|er|re|ère|\.|º|°)?|first|premier|première|primo|prima|primer|primera|erste[sn]?|i\.?)",
        2: r"(?:2(?:nd|e|ème|nde|\.|º|°)?|second|deuxième|secondo|seconda|segundo|segunda|zweite[sn]?|ii\.?)",
        3: r"(?:3(?:rd|e|ème|\.|º|°)?|third|troisième|terzo|tercer|dritte[sn]?|iii\.?)", 4: r"(?:4(?:th|e|ème|\.|º|°)?|fourth|quatrième|quarto|cuarto|vierte[sn]?|iv\.?)"}
_OF = r"\s*(?:of |de |del |d['’]|/|,|-)?\s*(?:the (?:year )?)?"
_PER = []  # (regex, libellé, 1er mois, nb de mois)
for _q in range(1, 5):
    _PER.append((r"\b(?:[qt]\s?%d|%s[\s-]*(?:quarter|trimestre|quartal|kwartaal))" % (_q, _ORD[_q]), "T%d {y}" % _q, 3 * _q - 2, 3))
for _q in (1, 2):
    _PER.append((r"\b(?:[hs]\s?%d|%s[\s-]*(?:half|semestre|halbjahr|semester))" % (_q, _ORD[_q]), "S%d {y}" % _q, 6 * _q - 5, 6))
_PER += [(r"\b(?:early|d[ée]but|beginning of|start of|anfang|inizio|principios de|begin)", "Début {y}", 1, 3),
         (r"\b(?:mid|middle of|mi|milieu|mitte|met[àa]|mediados de|medio)", "Mi-{y}", 5, 3),
         (r"\b(?:late|fin|end of|ende|fine|finales de|eind)", "Fin {y}", 10, 3),
         (r"\b(?:spring|printemps|fr[üu]hjahr|fr[üu]hling|primavera)", "Printemps {y}", 3, 3),
         (r"\b(?:summer|[ée]t[ée]|sommer|estate|estivo|verano|zomer)", "Été {y}", 6, 3),
         (r"\b(?:autumn|fall|automne|herbst|autunno|oto[ñn]o|herfst)", "Automne {y}", 9, 3),
         (r"\b(?:winter|hiver|inverno|invierno)", "Hiver {y}", 1, 3),
         (r"\b(?:rentr[ée]e|back[- ]to[- ]school)(?: de)?(?: septembre)?", "Rentrée {y}", 9, 2)]
PERIOD_RES = [(re.compile(rx + _OF + r"(" + _Y + r")(?!\d)", re.I), lab, m, n) for rx, lab, m, n in _PER]
PERIOD_RES += [(re.compile(r"(?<!\d)(" + _Y + r")[\s/|-]*" + rx + r"\b(?!\s*20\d)", re.I), lab, m, n) for rx, lab, m, n in _PER[:6] + _PER[9:13]]
_SW = r"(spring|printemps|summer|[ée]t[ée]|autumn|fall|automne|winter|hiver)"
SEASONS_RE = re.compile(r"\b" + _SW + r"\s*(?:and|&|or|et|ou|/)\s*" + _SW + r"\s*(" + _Y + r")(?!\d)", re.I)
WINTER2_RE = re.compile(r"\b(?:winter|hiver)\s*(20\d\d)\s*[/-]\s*(?:20)?(\d\d)\b", re.I)
QLIST_RE = re.compile(r"\b([qts])\s?([1-4])\s*(-|–|to|or|ou|and|et|/|&|,|à)\s*[qts]?\s?([1-4])\s*(?:of |de |,|/)?\s*(" + _Y + r")|(?<!\d)(" + _Y + r")\s*([qts])\s?([1-4])\s*(-|–|to|or|ou|and|et|/|&|,|à)\s*[qts]?\s?([1-4])\b", re.I)
ASAP2_RE = re.compile(r"\b(?:as soon as possible|asap|a\.s\.a\.p|d[èe]s que possible|imm[ée]diate(?:ment|ly)?|imm[ée]diat|ab sofort|sofort|schnellstm[öo]glich|n[äa]chstm[öo]glich\w*|au plus (?:t[ôo]t|vite)|"
                      r"il prima possibile|lo antes posible|inmediat[ao]|zo snel mogelijk|per direct)\b", re.I)

START_LAB = re.compile(r"(?:date (?:de |du )?(?:d[ée]but|d[ée]marrage|prise de (?:poste|fonction)s?)(?: (?:souhait[ée]e|pr[ée]vue|estim[ée]e|du (?:stage|contrat|poste)|de stage))*|d[ée]but (?:du |de |de la )?(?:stage|contrat|mission|poste)|"
                       r"(?:expected |anticipated |desired |planned |proposed |earliest |target |internship |contract |employment |job |position )*(?:start(?:ing)?|commencement|joining) (?:date|time|period|month)s?|\bstart ?date|"
                       r"starttermin|startdatum|eintritts?(?:datum|termin)|arbeitsbeginn|fr[üu]hester beginn|\bbeginn\b|\bzeitraum\b|einsatz(?:zeitraum|beginn)|data (?:di )?inizio|decorrenza|fecha de (?:inicio|incorporaci[óo]n)|"
                       r"p[ée]riode (?:de stage|du stage|souhait[ée]e)|internship (?:period|dates)|program(?:me)? dates|dates? (?:du|de) stage|\bterm(?=\s*:)|\bintakes?)\s*(?:\([^)]{0,40}\))?\s*(?:is|are|est|:|-|–|=|\?)?\s*", re.I)
START_CTX = re.compile(r"(?:\bstart(?:ing|s)?\b|\bbegin(?:ning|s)?\b|\bcommenc\w+|\bkicks? off\b|\bavailable\b|\bavailability\b|\bjoin(?:ing)?\b(?: us)?|\brun(?:s|ning)?\b|\btakes? place\b|\btaking place\b|\bfrom\b|\bbetween\b|\bd[ée]but\w*|\bd[ée]marr\w+|[àa] partir d\w+|"
                       r"[àa] compter d\w+|\bd[èe]s\b|\bdisponib\w+|\bpourvoir\b|\bentre\b|\bpour (?:le mois de |la )?|\bstage (?:de|en)\b|\bab\b|\bbeginn\w*|\bstarte\w*|\bzum\b|\bstarttermin\b|\binizio\b|\ba partire d\w+|\bdecorrenza\b|\bdesde\b|\bincorporaci[óo]n|"
                       r"\ba partir de\b|\bvanaf\b|\bfor (?:the )?(?:period |a |our |an )?|\bin\b|\bduring\b)[^.;!?\n]{0,45}$", re.I)
CTX_WEAK = re.compile(r"^(?:from|between|entre|for|in|during|pour|join|run|available|availab|ab|zum|stage|d[èe]s|desde)\b", re.I)
ADJ = re.compile(r"(?:\bab|\bvanaf|[àa] partir d(?:e|u)(?: mois d[e']? ?)?|[àa] compter d(?:e|u)|\bd[èe]s|\bstarting(?: in| on| from)?|\bcommencing(?: in| on)?|\bbeginning(?: in| on)?|a partire da|a partir de|desde)(?: (?:le|the|dem|early|mid|late))?\s*$", re.I)
ADJ_FROM = re.compile(r"\b(?:from|starting|[àa] partir d\w+|d[èe]s)\s*$", re.I)
INTERN_NEAR = re.compile(r"intern|dur[ée]e|duration|\bstage\b|\bstagiaire|placement|off[- ]?cycle|praktik|tirocinio|pr[áa]cticas|werkstudent|working student|co-?op\b|program|trainee|apprenti|alternance|\bV\.?I\.?E\b|\bstart|intake|\bposition\b|\brole\b|contrat", re.I)
START_AFTER = re.compile(r"^[\s,)-]*(?:start\b|intake|internship|off[- ]?cycle|cohort|session|placement|stage\b|co-?op|programme?\b|praktikum|availab|for (?:a |\d))", re.I)
DATE_TRAP = re.compile(r"graduat(?!e program)|dipl[ôo]m|degree|bachelor|abschluss|laurea|expected completion|class of|completing (?:your|a)|finish(?:ing)? (?:your|a)|enrol|inscri|studying|penultimate|final year|"
                       r"\bappl(?:y|ic|ied)|bewerb|candidat(?:ure|er|ez)|postul|deadline|clos(?:e|ing|es)\b|date limite|expir|open(?:s|ing)? (?:on|in|for|date)|posted|publi[ée]|publication|posting|updated|mise [àa] jour|recruit(?:ment|ing) (?:process|will)|interview|entretien|"
                       r"since|depuis|founded|fond[ée]|established|as of|au 31|revenue|assets|aum|results|r[ée]sultats|ranked|award|prix|class[ée]|full[- ]time (?:offer|role|position|analyst|opportunit|employment)|permanent|return offer|assessment|"
                       r"eligib|work authori|visa|copyright|©|policy|regulation|effective|salary|r[ée]mun[ée]r|fiscal|salon|event|webinar|forum|holiday|cong[ée]|born|\bn[ée]e? en|end date|date de fin|enddatum", re.I)
RANGE_WORDS = re.compile(r"-|–|—|\bto\b|till?|until|through|thru|\bau?\b|\bà\b|jusqu|bis|\bal?\b|hasta|fino|tot", re.I)


def _yy(y):
    return int(y) if len(y) == 4 else 2000 + int(y[-2:])


def _add(y, m, n):
    k = y * 12 + m - 1 + n
    return k // 12, k % 12 + 1


def _ym(y, m):
    return f"{y}-{m:02d}"


def _span(y, m, n):
    return [_ym(*_add(y, m, i)) for i in range(n)]


def _date_tokens(t, title_year=None, us=False, in_title=False):
    """Toutes les dates écrites : {a, b, months (mois de début possibles), label (période), dur, day}."""
    out, used = [], []

    def free(a, b):
        return all(b <= x or a >= y for x, y in used)

    def put(a, b, **k):
        if free(a, b):
            used.append((a, b))
            out.append(dict(a=a, b=b, **k))
    mdy = any(int(m.group(3)) > 12 for m in DMY_RE.finditer(t) if m.group(2) == "/")
    dmy = any(int(m.group(1)) > 12 for m in DMY_RE.finditer(t) if m.group(2) == "/")
    for m in QLIST_RE.finditer(t):
        g = m.groups()
        k, a, sp, b, y = (g[0], g[1], g[2], g[3], g[4]) if g[0] else (g[6], g[7], g[8], g[9], g[5])
        y, a, b = _yy(y), int(a), int(b)
        half = k.lower() == "s"
        n, c = (6, "S") if half else (3, "T")
        if b <= a or (half and b > 2):
            continue
        rng = re.search(r"-|–|to|à", sp)
        put(m.start(), m.end(), multi=[(f"{c}{q} {y} ({_ML[n * q - n]}–{_ML[n * q - 1]})", _span(y, n * q - n + 1, n)) for q in (range(a, b + 1) if rng else (a, b))], months=_span(y, n * a - n + 1, n), label=f"{c}{a} {y}")
    for m in SEASONS_RE.finditer(t):  # « spring and summer 2027 »
        y = _yy(m.group(3))
        ms = []
        for w in (m.group(1), m.group(2)):
            hit = next(((lab, m0, n) for rx, lab, m0, n in _PER[9:13] if re.fullmatch(rx, w, re.I)), None)
            if hit:
                ms.append((f"{hit[0].format(y=y)} ({_ML[hit[1] - 1]}–{_ML[hit[1] + hit[2] - 2]})", _span(y, hit[1], hit[2])))
        if len(ms) == 2:
            put(m.start(), m.end(), multi=ms, months=ms[0][1], label=ms[0][0], field=bool(re.search(r"(?i)(?:available|open|opportunit\w+)\W+(?:\w+\W+){0,3}$", t[max(0, m.start() - 40):m.start()])))
    for m in WINTER2_RE.finditer(t):
        y = int(m.group(1))
        put(m.start(), m.end(), months=_span(y, 12, 3), label=f"Hiver {y}-{(y + 1) % 100:02d} (déc.–févr.)")
    for m in ISO_RE.finditer(t):
        put(m.start(), m.end(), months=[f"{m.group(1)}-{m.group(2)}"], day=m.group(3))
    for m in DMY_RE.finditer(t):
        a, b, y = int(m.group(1)), int(m.group(3)), int(m.group(4))
        if b > 12 and a <= 12:
            a, b = b, a
        elif m.group(2) == "/" and mdy and not dmy and a <= 12:
            a, b = b, a
        elif m.group(2) == "/" and us and not dmy and a <= 12 and a != b:
            used.append((m.start(), m.end()))
            continue  # 01/07 : jour ou mois ? on ne devine pas (États-Unis, Canada)
        if 1 <= b <= 12 and 1 <= a <= 31:
            put(m.start(), m.end(), months=[_ym(y, b)], day=a)
    for rx, lab, m0, n in PERIOD_RES:
        for m in rx.finditer(t):
            y = _yy(m.group(1))
            put(m.start(), m.end(), months=_span(y, m0, n), label=f"{lab.format(y=y)} ({_ML[m0 - 1]}–{_ML[m0 + n - 2]})", season=n == 3 and "T" not in lab[:1] and "S" not in lab[:1])
    for m in MONTHS_RE.finditer(t):
        d1, m1, d1b, y1, sep, d2, m2, d2b, y2 = m.groups()
        k1 = _MM[m1.lower().rstrip(".")]
        if m2:
            k2 = _MM[m2.lower().rstrip(".")]
            if not y2 and not y1:
                ya = re.search(r"\b20(2[4-9])\b", t[m.end():m.end() + 80])
                yy2 = 2000 + int(ya.group(1)) if ya else title_year
                if not yy2 and RANGE_WORDS.search(sep) and re.search(r"(?i)internship\W{0,3}$", t[max(0, m.start() - 14):m.start()]):
                    yy2 = NOW.year if k1 >= NOW.month - 3 else NOW.year + 1  # « Summer Internship May-August » : le prochain été
                    put(m.start(), m.end(), months=[_ym(yy2, k1)], range=(k2 - k1) % 12 + 1, end=_ym(*_add(yy2, k1, (k2 - k1) % 12)), field=True)
                    continue
                if not yy2:
                    continue
                Y1 = Y2 = yy2
                noyear = not ya
            else:
                noyear = False
                Y2 = _yy(y2) if y2 else (_yy(y1) + (1 if k2 < k1 else 0))
                Y1 = _yy(y1) if y1 else (Y2 - (1 if k1 > k2 else 0))
            rng = RANGE_WORDS.search(sep) and not re.search(r"\b(?:and|et|und|or|ou|oder)\b|/|,|&|\+", sep, re.I)
            n = (Y2 * 12 + k2) - (Y1 * 12 + k1) + 1
            if rng and 1 < n <= 24:
                D1, D2 = re.match(r"\d+", d1 or d1b or ""), re.match(r"\d+", d2 or d2b or "")
                put(m.start(), m.end(), months=[_ym(Y1, k1)], range=n, end=_ym(Y2, k2), days=(int(D1.group()), int(D2.group())) if D1 and D2 else None, noyear=noyear)
            elif rng and n == 1:
                put(m.start(), m.end(), months=[_ym(Y1, k1)])
            elif not rng:
                put(m.start(), m.end(), months=sorted({_ym(Y1, k1), _ym(Y2, k2)}), alt=True, noyear=noyear)
            continue
        if not y1 and title_year and in_title and (len(m1) > 3 or m1[0].isupper()):
            put(m.start(), m.end(), months=[_ym(title_year, k1)])
            continue
        if not y1:
            continue
        if len(m1) <= 3 and m1.islower():  # « mar », « mai » en milieu de phrase
            if m1.lower() not in ("mai", "mei"):
                continue
        put(m.start(), m.end(), months=[_ym(_yy(y1), k1)], day=d1 or d1b)
    if in_title and title_year:  # « 2027 Off-Cycle – Zurich (Q3) »
        for m in re.finditer(r"\b([QT])([1-4])\b", t):
            q = int(m.group(2))
            put(m.start(), m.end(), months=_span(title_year, 3 * q - 2, 3), label=f"T{q} {title_year} ({_ML[3 * q - 3]}–{_ML[3 * q - 1]})")
    for m in MY_RE.finditer(t):
        put(m.start(), m.end(), months=[f"{m.group(2)}-{int(m.group(1)):02d}"])
    return sorted(out, key=lambda x: x["a"])


def _trap(l, r_):
    """Date de diplôme, de clôture, de publication… : pas un début. « applications for an internship from January 2027 » en est un."""
    m = re.search(r"(?i)\bavailable (?:to|from|for)\b[^.;]{0,50}$", l)
    l = l[m.start():] if m else l[-75:]
    if DATE_TRAP.search(r_[:28]):
        return True
    return any(not (re.match(r"(?i)appl|candidat", m.group(0)) and re.search(r"(?i)\bintern|\bstage", l[m.end():]) and ADJ_FROM.search(l)) for m in DATE_TRAP.finditer(l))


def _sentence(t, a, b, back=110, fwd=70):
    l, r = t[max(0, a - back):a], t[b:b + fwd]
    cut = [m.end() for m in re.finditer(r"[.;!?•·]\s+(?=[A-ZÀ-Ý])|\n|[…\"]", l)]
    c2 = re.search(r"[.;!?•·]\s+(?=[A-ZÀ-Ý])|\n|[…\"]", r)
    return l[cut[-1]:] if cut else l, r[:c2.start()] if c2 else r


def _merge_starts(toks):
    """Plusieurs dates retenues → (start, starts, start_p, start_m, durée tirée d'une période « de… à… »)."""
    singles, periods, months, dur, inside = [], [], [], None, set()
    now_m = _ym(NOW.year, NOW.month)
    fut = [k for k in toks if (k["multi"][-1][1] if k.get("multi") else k["months"])[-1] >= now_m]
    toks = fut or toks  # ancienne phrase oubliée dans l'annonce (« July or August 2026 ») à côté des dates à venir : ignorée
    for k in toks:
        if k.get("range") and not k.get("window"):
            singles.append(k["months"][0]); months += k["months"]
            if k.get("days"):
                y1, m1 = map(int, k["months"][0].split("-")); y2, m2 = map(int, k["end"].split("-"))
                try:
                    dd = (datetime(y2, m2, min(k["days"][1], 28)) - datetime(y1, m1, min(k["days"][0], 28))).days
                except ValueError:
                    dd = k["range"] * 30
                w = max(1, round(dd / 7))
                dur = dur or ((f"{w} sem.", round(w / 4.33, 1)) if w <= 14 else (f"{round(dd / 30.4)} mois", float(round(dd / 30.4))))
            else:
                dur = dur or (f"{k['range']} mois", float(k["range"]))
        elif k.get("window"):
            y, m = map(int, k["months"][0].split("-"))
            sp = _span(y, m, k["range"]); y2, m2 = map(int, sp[-1].split("-"))
            periods.append((sp[0], f"{_MF[m - 1]}{'' if y == y2 else ' ' + str(y)} à {_MF[m2 - 1].lower()} {y2}")); months += sp; inside |= set(sp)
        elif k.get("multi"):
            for lab, ms in k["multi"]:
                periods.append((ms[0], lab)); months += ms; inside |= set(ms)
        elif k.get("label"):
            periods.append((k["months"][0], k["label"])); months += k["months"]; inside |= set(k["months"])
        else:
            singles += k["months"]; months += k["months"]
    singles, months, periods = sorted(set(singles)), sorted(set(months)), sorted(set(periods))
    if periods and singles:  # une période et un mois précis qui tombe dedans : le mois précis suffit
        if all(s in inside for s in singles):
            periods, months = [], singles
    if not months:
        return None
    r = {"start": months[0], "starts": singles if len(singles) > 1 and not periods else None, "start_p": None, "start_m": None}
    if periods:
        r["start_p"] = [lab for _, lab in sorted([(s, f"{_MF[int(s[5:]) - 1]} {s[:4]}") for s in singles] + periods)]
        r["start_m"] = months
    r["dur"] = dur
    return r


def read_start(title, desc, full="", ref=None, us=False):
    """Début du stage lu dans le titre, puis les champs « Date de début », puis le texte. None si rien d'écrit."""
    ref = ref or NOW
    # « mention your availability period (e.g. from May 2026 to October 2026) » : un exemple n'est pas une date de début
    desc, full = (re.sub(r"(?i)\((?:e\.? ?g\.?|for example|par ex\w*\.?|bijv\w*\.?|z\. ?b\.?)[^()]{0,120}\)", " ", x or "") for x in (desc, full))
    lo, hi = _ym(*_add(ref.year, ref.month, -13)), _ym(*_add(ref.year, ref.month, 20))
    ty = [int(y) for y in re.findall(r"(?<!\d)(20[2-3]\d)(?!\d)", title or "")]
    ty1 = ty[0] if len(set(ty)) == 1 else None

    def ok(k):
        return all(lo <= x <= hi or (ty and int(x[:4]) in ty) for x in k["months"][:1])
    # 1) titre
    tk = _date_tokens(title or "", ty1, us, True)
    if not tk and ty1:
        s = re.search(r"(?i)\b(summer|spring|autumn|fall|winter|été|printemps|automne|hiver)\b", title)
        if s and not re.search(r"(?i)spring (?:week|insight)", title):
            tk = _date_tokens(f"{s.group(1)} {ty1}")
    if any(k.get("season") for k in tk):  # « 2027 Summer Analyst » : l'annonce peut donner le mois exact
        tk_season, tk = tk, [k for k in tk if not k.get("season")]
    else:
        tk_season = []
    if tk:
        r = _merge_starts(tk)
        if r:
            return dict(r, src="title")
    # 2) champs à part, partout dans la page
    for t in (desc or "", full or ""):
        got, asap = [], False
        for m in START_LAB.finditer(t):
            v = t[m.end():m.end() + 75]
            ks = [k for k in _date_tokens(v, ty1, us) if k["a"] <= 32 and not k.get("noyear") and ok(k)]
            lab = m.group(0)
            if ks and not DATE_TRAP.search(v[:ks[0]["a"]]) and not re.search(r"(?i)(?:post(?:ing|ed)|application|publi\w*)\s*$", t[max(0, m.start() - 14):m.start()]):
                ks = [ks[0]] + [k for k, p in zip(ks[1:], ks) if re.fullmatch(r"(?i)\s*(?:or|ou|oder|and|et|und|/|,|&|o|e|)\s*", v[p["b"]:k["a"]] or "x")]
                for k in ks:
                    if k.get("range") and k["range"] <= 4 and not re.search(r"(?i)period|période|zeitraum|dates|term", lab) and not k.get("days"):
                        k["window"] = True
                got += ks
            elif ASAP2_RE.search(v[:45]):
                asap = True
        if got:
            r = _merge_starts(got[:4])
            if r:
                return dict(r, src="page")
        if asap:
            return {"start": "asap", "starts": None, "start_p": None, "start_m": None, "dur": None, "src": "page"}
    # 3) phrases de l'annonce, puis (seulement « à partir de… », « start… ») le reste de la page
    for t, strict in ((desc or "", False), ((full or "")[:20000], True)):
        got, prev = [], None
        for k in _date_tokens(t, ty1, us):
            if not ok(k):
                prev = None
                continue
            l, r_ = _sentence(t, k["a"], k["b"])
            if _trap(l, r_):
                prev = None
                continue
            c = START_CTX.search(l)
            strong = bool(ADJ.search(l) or (c and not CTX_WEAK.search(c.group(0))))
            near = INTERN_NEAR.search(l[-70:]) or INTERN_NEAR.search(r_[:45])
            good = strong or k.get("field") or (not strict and ((c and near) or START_AFTER.search(r_) or (k.get("range") and near)))
            if not good and prev is not None and k["a"] - prev <= 22 and not re.search(r"[.;!?\n]", t[prev:k["a"]]):
                good = True  # « un en mars 2027, deux en juillet 2027 et un en septembre 2027 »
                strong = got[-1][0]
            if not good or (k.get("noyear") and not near) or (strict and k.get("season")):
                prev = None
                continue
            if k.get("range") and k["range"] <= 4 and not k.get("days") and (ADJ.search(l) or re.search(r"(?i)\b(?:between|entre)\s*$|\bstart(?:ing|s)?\b[^,]{0,25}$|d[ée]but\w*[^,]{0,20}$", l)):
                k["window"] = True
            if k.get("alt") and re.search(r"(?i)\b(?:between|entre|zwischen)\s*$", l):
                y, m = map(int, k["months"][0].split("-")); y2, m2 = map(int, k["months"][-1].split("-"))
                k.update(window=True, range=(y2 * 12 + m2) - (y * 12 + m) + 1, months=k["months"][:1])
            got.append((strong, k))
            prev = k["b"]
        if any(not k.get("noyear") for _, k in got):
            got = [(x, k) for x, k in got if not k.get("noyear")]  # une date complète l'emporte sur un mois sans année
        if got:
            sure = [k for s, k in got if s] or [k for _, k in got]
            if len({x for k in sure for x in k["months"]}) > 9:
                sure = sure[:3]
            r = _merge_starts(sure[:5])
            if r:
                return dict(r, src="page")
    t, asap = desc or "", False
    if tk_season:
        r = _merge_starts(tk_season)
        return dict(r, src="title")
    for m in ASAP2_RE.finditer(t):
        l, r_ = _sentence(t, m.start(), m.end(), 60, 40)
        if re.search(r"(?i)\bstart|\bbeg[iu]n|d[ée]but|d[ée]marr|pourvoir|disponib|availab|join|eintritt|inizio|incorpora|\bab\b|looking|seek|recherch|suchen", l + m.group(0)) and not re.search(r"(?i)appl|candidat|contact|reply|respon|bewerb|inform|notif|report", l[-45:] + r_[:15]):
            asap = True
            break
    if not asap and re.search(r"(?i)(?:\bstart|\bbeginn|eintritt|zeitraum)\w*\W{1,3}(?:\w+ ){0,3}(?:ab )?sofort|\bab sofort\b|d[èe]s que possible", (full or "")[:20000]):
        asap = True
    m = START_NOYEAR_RE.search(t) or re.search(r"(?i)\b(?:in|from) (" + _MON + r")\b(?= or later| onwards)", t)
    if m:  # « à partir de janvier » sans année : le prochain janvier
        l, r_ = _sentence(t, m.start(), m.end(), 60, 30)
        mon = START_MONTHS[m.group(1).lower().rstrip(".")]
        if len(m.group(1)) > 3 and not re.match(r"\s*[/-]?\s*\w*\.?\s*20\d\d", t[m.end():]) and not DATE_TRAP.search(l) and not DATE_TRAP.search(r_):
            y = ty1 or ref.year + (1 if mon < ref.month else 0)
            if _ym(y, mon) < _ym(NOW.year, NOW.month):
                return None  # mois sans année, déjà passé depuis la publication : on ne devine pas l'année
            return {"start": _ym(y, mon), "starts": None, "start_p": None, "start_m": None, "dur": None, "src": "page"}
    if asap:
        return {"start": "asap", "starts": None, "start_p": None, "start_m": None, "dur": None, "src": "page"}
    return None


_NW = dict(_NUMW, **{"drei": 3, "vier": 4, "fünf": 5, "tre": 3, "quattro": 4, "cinque": 5, "tres": 3, "cuatro": 4, "cinco": 5, "neun": 9, "nove": 9, "nueve": 9, "zwei": 2, "due": 2, "dos": 2,
                     "eighteen": 18, "onze": 11, "zehn": 10, "diez": 10, "dieci": 10, "ein": 1, "eine": 1, "une": 1, "an": 1, "a": 1, "zes": 6, "drie": 3})
_N2 = r"(\d{1,2}|" + "|".join(sorted((k for k in _NW if k not in ("a", "an")), key=len, reverse=True)) + r")"
DUR2_RE = re.compile(r"(?<![\d/.,€$£'’])(?<!\w)" + _N2 + r"(?:\s*\(\s*\d{1,2}\s*\))?\s*(?:(?:-|–|—|/|to|à|a|or|ou|bis|al|oder|and|et|tot)\s*(?:months?\s*|mois\s*)?" + _N2 + r"(?:\s*\(\s*\d{1,2}\s*\))?\s*)?[-–\s]?"
                     r"(mois|months?|mths?|monat(?:e|en|s|ige?[snr]?|iges)?|mesi|mes(?:es)?|maand(?:en)?|weeks?|semaines?|wochen|w[öo]chige?[snr]?|settimane|semanas|weken|"
                     r"ans?|ann[ée]es?|years?|jahre?s?|ann[oi]|a[ñn]os?)(?![a-zà-ÿ])", re.I)
DUR_LAB = re.compile(r"(?:dur[ée]e|\bduration|\blength\b|vertragsdauer|\bdauer|befrist\w*|laufzeit|durata|duraci[óo]n|\bduur\b|looptijd|contract (?:term|type|length)|\bterm\b|type de contrat|nature du contrat)[^.;\n\d]{0,45}$", re.I)
DUR_GOOD = re.compile(r"intern|\bstage|stagiaire|placement|off[- ]?cycle|praktik|tirocinio|\bstage\b|pr[áa]cticas|werkstudent|co-?op\b|program|trainee|apprenti|alternance|\bV\.?I\.?E\b|contra[ct]t?|fixed[- ]term|\bcdd\b|assignment|mission|period of|p[ée]riode de|zeitraum|"
                      r"full[- ]time|temps plein|vollzeit|availab|disponib|verf[üu]gbar|commit|\bover\b|\bf[üu]r\b|20\d\d\W{0,4}$|time ?frame|journey|engagement|course of|throughout|during|spend|approximately|environ\b|\bterm\b|typically|g[ée]n[ée]ralement|[àa] partir|[àa] compter|starting|\bfor\b|pendant|\blast(?:s|ing)?\b|\brole\b|paid|r[ée]mun[ée]r|\bjob\b|opportunity", re.I)
DUR_TRAP_B = re.compile(r"\b(?:within(?: an?| the)?|entro|innerhalb(?: von)?|(?<!no )(?<!not )less|no more than|maximum|maximal|h[öo]chstens|l[äa]nger als|after|every|(?<!will )(?<!will typically )(?<!to )(?<!may )(?<!can )(?<!usually )last|past|tous les|apr[èe]s|dans les|depuis|il y a|prochains?|next|first|premi[eè]re?s?|ersten|notice|pr[ée]avis|probation\w*|p[ée]riode d.essai|probezeit|plus de|more than|over|"
                        r"previous|prior|recent|under|less than|moins de|anciennet[ée]|aged?|[âa]g[ée]e?s? de|exp[ée]rience\w*(?: (?!across|during|over|throughout|through|in|sur|pendant|for)\w+){0,3}|up to|jusqu.[àa]|rotat\w+(?: \w+){0,3}|each|chaque|graduated?(?: \w+){0,3}|returning|remaining|"
                        r"une premi[èe]re exp\w+(?: \w+){0,4}|erfahrung\w*(?: \w+){0,3}|bac ?\+|third|second|final|year)\W*$", re.I)
DUR_TRAP_A = re.compile(r"^[\s\-–,(]*(?:\+\W*)?(?:(?:of|d['’](?=\w)|de|di|an|von|full[- ]time|professional|relevant|prior|work|previous|hands[- ]on|similar|minimum|practical|related|working|or more|ou plus|in|intensive|classroom)\b\W*){0,4}(?:exp[ée]rience|berufserfahrung|erfahrung|esperienza|experiencia|"
                        r"ago|after|post|following|before|prior|notice|probation|old|rotation|training|onboarding|orientation|induction|bootcamp|course\b|paid (?:leave|holiday|vacation)|vacation|leave|in advance|avant|warranty|history|in business|of (?:university|college|study|studies|education|bachelor)|"
                        r"d['’][ée]tudes?|consecutive|leaders|d['’]exp|validity|from (?:the )?(?:date|graduat)|anniversary|post\b|dal cons|zur[üu]ck|stem\b)", re.I)
DIPLOME_RE = re.compile(r"(?i)^[\s\-–,(]*(?:full[- ]time |accelerated |university |graduate |undergraduate |post-?graduate |de |d['’])*(?:master|bachelor|licence|mba\b|ph\.? ?d|doctora|degree|diploma|college|law school|studium|undergrad)|^\W*(?:ending|ended)\b")
DUR_NOISE = re.compile(r"probation|p[ée]riode d['’]essai|probezeit|pr[ée]avis|notice period|parental|maternity|paternit|vacation|visa|work authori|permit|graduat(?:e|ed|ing|ion) (?:within|in the)|pension|401|insurance|benefits|avantages|cong[ée]s|\bOPT\b|cookie|browser|navigateur|preferenza|consent", re.I)


def read_duration(title, desc, full="", start=None):
    """(libellé, mois) écrit dans le titre, un champ « Durée », le texte, ou les dates de début et de fin ; sinon ("", None)."""
    best = None
    for src, t in (("title", title or ""), ("desc", desc or ""), ("full", full or "")):
        for m in DUR2_RE.finditer(t):
            a, b, unit = m.group(1).lower(), m.group(2), m.group(3).lower()
            before, after = t[max(0, m.start() - 60):m.start()], t[m.end():m.end() + 60]
            lab = bool(DUR_LAB.search(before))
            if src == "full" and not lab:
                continue
            a = int(a) if a.isdigit() else _NW.get(a)
            b = (int(b) if b.isdigit() else _NW.get(b.lower())) if b else None
            if not a or (b and b <= a) or DUR_TRAP_A.search(after) or (DUR_TRAP_B.search(before) and not lab):
                if not (lab and a and not DUR_TRAP_A.search(after)):
                    continue
                if b and b <= a:
                    b = None
            hi = b or a
            sb, sa = _sentence(t, m.start(), m.end(), 80, 60)
            if src != "title" and (DUR_NOISE.search(sb[-50:]) or DUR_NOISE.search(sa[:22])):
                continue
            week = unit[0] in "w" or unit.startswith(("sem", "sett"))
            year = unit.startswith(("an", "year", "jahr", "añ"))
            if year and not (lab or re.search(r"(?i)(?:intern|stage|contra|V\.?I\.?E|placement|program|trainee|apprenti|alternance|cdd|assignment)", sa[:30]) or (src == "title")):
                continue
            if DIPLOME_RE.match(t[m.end():m.end() + 60]):  # « 2-year Master's degree program » : durée des études, pas du stage
                continue
            if (week and not 1 <= hi <= 52) or (year and hi > 3) or (not week and not year and not 1 <= hi <= 36):
                continue
            minimum = re.search(r"(?i)(?:minimum|min\.?|at least|no less than|not less than|au moins|mindestens|almeno|al menos|minimale?)(?: (?:of|de|period of|duration of|dur[ée]e de|di|von))?\W*$", before) or re.match(r"(?i)\W*(?:minimum|min\b|au moins|or (?:more|longer)|ou plus|\+)", after)
            good = DUR_GOOD.search(sb[-55:]) or DUR_GOOD.search(sa[:45])
            if minimum and not (good or lab):
                continue
            sc = (8 if src == "title" else 0) + (6 if lab else 0) + (3 if good else 0) + (1 if b else 0)
            if re.search(r"(?i)\bstudents?\b|étudi", sa[:20]):
                sc -= 1
            if sc < 3:
                continue
            if week:
                r = (f"{a}-{b} sem." if b else f"{a} sem."), round(hi / 4.33, 1)
            elif year:
                r = (f"{a * 12}-{b * 12} mois" if b else f"{a * 12} mois"), float(hi * 12)
            else:
                r = (f"{a}-{b} mois" if b else f"{a} mois"), float(hi)
            if minimum and not b:
                r = (r[0] + " minimum", r[1])
            if best is None or sc > best[0]:
                best = (sc, r)
    if best:
        return best[1]
    return tuple(start["dur"]) if start and start.get("dur") else ("", None)
# ============================================================ fin lecture début / durée

_LANGS = {"Allemand": r"german|deutsch|allemand|tedesco|alem[áa]n", "Italien": r"italian|italiano|italien|italienisch",
          "Espagnol": r"spanish|espa[ñn]ol|castellano|espagnol|spanisch|spagnolo", "Néerlandais": r"dutch|nederlands|n[ée]erlandais|niederländisch|flemish",
          "Portugais": r"portuguese|portugu[êe]s|portugais", "Polonais": r"polish|polski|polonais", "Japonais": r"japanese|japonais",
          "Chinois": r"mandarin|chinese|chinois|cantonese|cantonais", "Arabe": r"arabic|arabe", "Russe": r"russian|russe",
          "Coréen": r"korean|coréen", "Suédois": r"swedish|suédois", "Norvégien": r"norwegian", "Danois": r"danish|danois",
          "Tchèque": r"czech|tchèque", "Turc": r"turkish|turc", "Grec": r"greek|grec", "Hongrois": r"hungarian|hongrois", "Roumain": r"romanian|roumain",
          "Hébreu": r"hebrew|hébreu", "Hindi": r"hindi", "Indonésien": r"bahasa(?: indonesia)?|indonesian", "Langue nordique": r"nordic language|scandinavian language"}
_LVL = (r"fluent|fluency|fluently|proficien\w*|native|mother tongue|business[- ]level|working knowledge|excellent|strong|very good|good command|"
        r"command of|ma[îi]tris(?:e[rz]?|ant)|parlez|courant|bilingue|parfaite?|excellente?|bonne|niveau|C1|C2|sehr gute|gute|flie(?:ß|ss)end|verhandlungssicher|"
        r"ottim[ao]|buon[ao]|dominio|nivel|perfect|full professional")
_REQ = (r"required|is required|essential|mandatory|a must|must|needed|necessary|speaker|speaking|native|fluent|courant|exig[ée]e?|requise?|"
        r"obligatoire|indispensable|imp[ée]ratif|C1|C2|kenntnisse|flie(?:ß|ss)end|zwingend|erforderlich|richiest[ao]|imprescindible|obligatorio|"
        r"vereist|wymagan\w*")
_NOTMKT = (r"(?!\W+(?:and \w+ )?(?:markets?|clients?|customers?|bank|banks|economy|team|desk|office|entit|subsidiar|branch|region|stock|equit|"
           r"bonds?|government|companies|corporates?|investors?|institutions?|real estate|retail|speaking market|business|sector))")
_PLUS = re.compile(r"plus|advantage|avantage|atout|souhait|appréci|nice to have|preferred|desirable|wünschenswert|vorteil|gradit|valorable|bonus|ideally|idéalement|would be", re.I)
_LANG_RE = {k: (re.compile(r"\b(?:" + _LVL + r")\b\W+(?:[\w'’-]+\W+){0,4}?(?:in |en |of |de |d['’]|l['’])?(?:" + v + r")\b" + _NOTMKT, re.I),
                re.compile(r"\b(?:" + v + r")(?:-?\w{0,12})?\b\W+(?:[\w'’-]+\W+){0,3}?(?:" + _REQ + r")\b(?!\W+(?:markets?|clients?|customers?|countries|region|area))", re.I),
                re.compile(r"\b(?:" + v + r")(?:kenntnisse|sprachkenntnisse)\b", re.I)) for k, v in _LANGS.items()}
_STOP = {"Allemand": r"\b(und|der|die|das|mit|für|wir|sie|eine?n?|ist|bei|von|auf)\b",
         "Italien": r"\b(il|della|delle|degli|per|che|con|una?|sono|nel|alla)\b",
         "Espagnol": r"\b(el|los|las|del|para|que|con|una?|por|y|en el)\b",
         "Néerlandais": r"\b(het|een|van|voor|met|wij|zijn|bij|naar|ook)\b",
         "Polonais": r"\b(i|w|z|na|do|się|oraz|jest|dla|nie)\b"}
_STOP_REF = r"\b(the|and|of|to|with|for|you|our|in|le|la|les|des|et|du|vous|nous|pour|une?)\b"


def annonce_en(t, k):
    """L'annonce est-elle écrite entièrement dans cette langue ?"""
    n = len(re.findall(_STOP[k], t or "", re.I))
    return n > 25 and n > 1.5 * len(re.findall(_STOP_REF, t or "", re.I))


# « LatAm applicants only: Fluency in Spanish and/or Portuguese » : la langue ne vaut que pour une partie des candidats
_LANG_COND = re.compile(r"(?i)\b(?:latam|latin america\w*|brazil\w*|[\w/&-]+)\s+(?:applicants?|candidates?|applications?|roles?|positions?)\s+only\s*[:–-]\s*[^\n(]{0,160}(?:\([^)\n]{0,300}\))?")


def sans_langue_conditionnelle(t):
    return _LANG_COND.sub(" ", t or "")


# ---- lecture phrase par phrase : langue exigée, appréciée, au choix, ou demandée à une partie des candidats seulement
_L_OPT = re.compile(r"(?i)\bplus\b|advantage|beneficial|favou?rabl|\basset\b|desirable|preferred|preferab|nice to have|ideally|differential|not (?:required|a must|a prerequisite|mandatory)|optional|"
                    r"welcome to apply|all levels|appreciated|\bbonus\b|would be (?:useful|helpful)|\batouts?\b|appréci|souhait|idéalement|von vorteil|w[üu]nschenswert|idealerweise|gradit|valorable|se valora|preferibil|\bpr[ée]\b|een pré")
_L_CUE = re.compile(r"(?i)\b(?:fluen\w*|proficien\w*|native|mother tongue|bilingu\w*|command|spoken|speak\w*|written|verbal|oral|languages?|language skills|mandatory|required|essential|(?:professional|advanced|intermediate|business|good|excellent|"
                    r"very good|strong) (?:level|knowledge|skills)?|professional|[abc][12]|ma[îi]tris\w*|courant\w*|parle[zr]?|langues?|kenntnisse|\w+kenntnisse|flie(?:ß|ss)end\w*|verhandlungssicher\w*|wort und schrift|muttersprach\w*|"
                    r"madrelingua|fluente|ottim[ao]|conoscenza|dominio|nivel|nativo|idiomas?|beheersing|vloeiend)\b")
_L_NOT = (r"(?!\W+(?:(?:and|or|et|&) [\w-]+ )?(?:or international|universit|college|educational|institution|market|client|customer|investor|bank|econom|team|desk|coverage|office|entit|subsidiar|branch|region|stock|equit|bond|gaap|law|"
          r"government|compan|corporate|real estate|retail|business|sector|speaking (?:market|client|region)|private equity|domestic|citizen|national))")
_L_RX = {k: re.compile(r"\b(?:" + v + r")(?:-|kenntnisse|sprachkenntnisse|sprachige\w*)?(?!\w)" + _L_NOT, re.I) for k, v in _LANGS.items()}
_L_EN = r"(?:english|anglais|englisch\w*|inglese|ingl[ée]s|engels\w*)"
_L_COND = re.compile(r"(?i)\b(?:applicants?|candidates?|applications?|roles?|positions?) only\b|\bfor (?:the )?(?:applicants|candidates|applications|roles|positions) (?:applying|based|in|to|for)\b|\bif (?:you are |you're )?applying (?:to|for)\b")
_L_VILLE = {"Milan": "Italien", "Rome": "Italien", "Madrid": "Espagnol", "Mexico": "Espagnol", "Francfort": "Allemand", "Munich": "Allemand", "Berlin": "Allemand", "Hambourg": "Allemand", "Düsseldorf": "Allemand", "Vienne": "Allemand",
            "Zurich": "Allemand", "Amsterdam": "Néerlandais", "Tokyo": "Japonais", "Séoul": "Coréen", "Sao Paulo": "Portugais", "Lisbonne": "Portugais", "Varsovie": "Polonais", "Shanghai": "Chinois", "Pékin": "Chinois"}


def _l_dans(t):
    """Langues citées dans ce morceau (« polish » sans majuscule est un verbe)."""
    return [k for k, rx in _L_RX.items() if any(m.group(0)[0].isupper() or not m.group(0).startswith("polish") for m in rx.finditer(t))]


def statut_langues(lignes, city="", title=""):
    """(exigées, seulement citées) : « exigées » = demandées à tous les candidats ; « citées » = appréciées, au choix avec le français ou l'anglais, ou réservées à d'autres candidats."""
    exig, cite = [], []
    for l in lignes:
        l = re.sub(r"\(((?:and|et|und|e|y|&) [^()]*)\)", r"\1", l or "")  # « English (and Italian) »
        for ph0 in re.split(r"(?<=[.;?!])\s+|\n|;", l):
            if not _l_dans(ph0):
                continue
            ph = re.sub(r"\([^()]*\)?", " ", ph0)  # les parenthèses précisent (niveau, liste) : elles n'exigent rien
            cite += [k for k in _l_dans(ph0) if k not in cite and k not in _l_dans(ph)]
            cond = bool(_L_COND.search(ph))
            morceaux = re.split(r"\s*[,(]\s*|\s+(?:while|whereas|mais|but|sowie eine?)\s+", ph)
            opt = [bool(_L_OPT.search(m)) for m in morceaux]
            if any(opt):
                i = opt.index(True)
                for j in range(i, len(morceaux)):  # tout ce qui suit « desirable in French, Italian… »
                    opt[j] = True
                if not any(_l_dans(m) for m in morceaux[i:]) and not re.search(r"(?i)\b(?:additional|other|further|multiple|autres?|weitere\w*)\b", " ".join(morceaux[i:])):
                    opt = [True] * len(morceaux)  # « German proficiency, a plus »
                for j in range(i - 1, -1, -1):  # « French, Italian, Spanish… are a plus » : la liste qui précède
                    m = morceaux[j]
                    if re.match(r"(?i)(?:with|additional|further|other|any other|such as|knowledge of|additionally)\b", m) or not _L_CUE.search(m) and len(m.split()) <= 4:
                        opt[j] = True
                    else:
                        break
            sur = " , ".join(m for m, x in zip(morceaux, opt) if not x)
            req = []
            if _l_dans(sur):
                paire = re.search(r"(?i)\b" + _L_EN + r"(?:\W+(?:\w+\W+){0,1}?)(?:and|et|und|e|y|en|&)\b|\b(?:and|et|und|e|y|en|&)\W+(?:\w+\W+)?" + _L_EN, sur)
                choix = re.search(r"(?i)\beither\b", sur) or re.search(r"(?i)\b(?:or|ou|oder)\b", sur) and (
                    re.search(r"(?i)french|fran[çc]ais|franz", sur) or re.search(r"(?i)" + _L_EN + r" (?:and/|et/|und/)?(?:or|ou|oder)\b|\b(?:or|ou|oder) " + _L_EN, sur))
                if (paire or _L_CUE.search(sur)) and not choix:
                    req = _l_dans(sur)
            if cond:
                req = [k for k in req if _L_VILLE.get(city) == k or k in _l_dans(title or "")]
            exig += [k for k in req if k not in exig]
            cite += [k for k in _l_dans(ph) if k not in req and k not in cite]
    return exig, [k for k in cite if k not in exig]


def find_langs(desc, title=""):
    """Langues (hors anglais / français) que l'annonce exige ; une annonce entièrement en allemand compte comme « allemand requis »."""
    t = sans_langue_conditionnelle(desc)
    out = []
    for k, (a, b, c) in _LANG_RE.items():
        for m in list(a.finditer(t)) + list(b.finditer(t)) + list(c.finditer(t)):
            if not _PLUS.search(t[m.end():m.end() + 45]) and not _PLUS.search(t[max(0, m.start() - 20):m.start()]):
                out.append(k)
                break
    if len(t) > 400:
        ref = len(re.findall(_STOP_REF, t, re.I))
        best = max(_STOP, key=lambda k: len(re.findall(_STOP[k], t, re.I)))
        n = len(re.findall(_STOP[best], t, re.I))
        if n > 25 and n > 1.5 * ref and best not in out:
            out.insert(0, best)
    return out[:3]


_LVL_SOC = re.compile(r"(?i)\b(?:fluen\w+|intermediate|advanced|upper|proficien\w*|native|command|excellent|very good|good|strong|written|spoken|mother tongue|speaker|b1|b2|c1|c2|fließend\w*|flie(?:ß|ss)end\w*|kenntnisse|"
                      r"courant|ma[îi]trise|bilingue|beheersing|uitstekende|dominio|nivel|flu[ie]d\w*|fluente|madrelingua)\b")
_NON_SOC = re.compile(r"(?i)\bplus\b|advantage|beneficial|not required|preferred|desirable|nice to have|\basset\b|\bideally\b|optional|von vorteil|w[üu]nschenswert|\bor equivalent\b|appreciated|un atout|valorar|se valora|\bbonus\b")


def langs_soc(text):
    """Langue vraiment exigée, lue dans l'annonce entière (sociétés du 25/12) : une langue « appréciée » ne compte pas."""
    out = []
    lignes = [l for l in sans_langue_conditionnelle(text).split("\n") if len(l) < 600]
    for l in lignes:
        if re.search(r"(?i)\bor\b|\beither\b", l) and re.search(r"(?i)\bfrench\b", l):
            continue  # « either French, Spanish, Italian… » : le français suffit
        for c in re.split(r"(?<=[.;])\s+|,\s+(?=with|german|french|italian|spanish|dutch|and (?:any|additional))", l, flags=re.I):
            c_ = re.sub(r"(?i)deutschkenntnisse", "deutsch kenntnisse", c)
            if not _LVL_SOC.search(c_) or _NON_SOC.search(c_):
                continue
            hits = [k for k, v in _LANGS.items() if re.search(r"\b(?:" + v + r")\b", c_, re.I)]
            if re.search(r"(?i)\bor\b|\beither\b|\bou\b", c_) and re.search(r"(?i)french|fran[çc]ais|english,? or", c_):
                continue  # « French, Spanish, Italian… » au choix : le français suffit
            if len(c_) > 260 and not re.search(r"(?i)language|langue|sprach|taal|idioma", c_):
                continue
            out += [k for k in hits if k not in out]
    return out[:3]


LECT_V = 3  # à augmenter pour relire toutes les annonces des sociétés de LECTURE_SOC
START_CHECKS_PER_RUN = 500
DETAIL_VERSION = 9  # 3 : plusieurs dates de début ; 4 : visa / droit de travail, fin de période ≠ début
START_VERSION = 5  # 5 : « will commence in January 2027 »


NON_FO_TITLE_RE = re.compile(r"ing[ée]nieu|engineer|maintenance|g[ée]otech|hydro|juriste|\blegal\b|\bqfs\b|quality|food safety|\behs\b|\bhse\b|"
                             r"safety|operator|construction|exploitation|\bcad\b|\bcfd\b|m[ée]canique|[ée]lectri|production|usine|"
                             r"supply chain|logisti|\bachats?\b|procurement|purchas|informatique|d[ée]veloppeu|developer|software|"
                             r"ressources humaines|\bhr\b|marketing|communication|biogaz|thermique|g[ée]nie civil|haute tension", re.I)
FO_TITLE_RE = re.compile(STRUCT_RX + r"|\bsales\b|trading|trader|\bquant|research|recherche|\bm&a\b|portfolio|asset manag|merchandis|origination|\bmarkets?\b", re.I)


def fix_roles(offers):
    """Corrige les postes déduits à tort de la page (texte commun à toutes les offres d'une société) ou d'un intitulé hors finance."""
    from collections import Counter, defaultdict
    by = defaultdict(list)
    for o in offers:
        if o.get("role_src") == "page" or (o.get("page_role") and o.get("role") == o.get("page_role")):
            by[o["company"]].append(o)
    suspect = set()
    for co, lst in by.items():  # la même « lecture de page » pour presque toutes les offres : c'est le gabarit du site
        if (len(lst) >= 6 and Counter(o["role"] for o in lst).most_common(1)[0][1] >= 0.7 * len(lst)
                and sum(1 for o in lst if NON_FO_TITLE_RE.search(o.get("title", ""))) >= 3):
            suspect.update(id(o) for o in lst)
    fixed = 0
    for o in offers:
        t = o.get("title", "")
        bad_title = NON_FO_TITLE_RE.search(t) and not FO_TITLE_RE.search(t)
        from_page = o.get("role_src") == "page" or (o.get("page_role") and o.get("role") == o.get("page_role"))
        if from_page and o.get("structure") == "Commodities" and not FO_TITLE_RE.search(t):
            suspect.add(id(o))  # énergéticiens / négociants : la page parle de marchés partout, seul l'intitulé fait foi
        if id(o) in suspect or (bad_title and (o.get("role") in FO_ROLES or o.get("front_office") or o.get("sales_page"))):
            c = classify(t, "", o.get("city", ""))
            o.pop("page_role", None); o.pop("role_src", None)
            o["page_checked"] = 1
            o["role"], o["front_office"], o["metier"], o["division"] = c["role"], c["front_office"], c["metier"], c["division"]
            if bad_title:
                o.pop("sales_page", None)
                if o.get("ai"):
                    o["ai"]["sales"] = False
            fixed += 1
    offers[:] = [o for o in offers if not PUPIL_RE.search(o.get("title", "")) and not PORTAIL_RE.search(o.get("title", ""))]
    if fixed:
        print(f"Postes corrigés : {fixed}")


def first_ref(o):
    try:
        return datetime.fromisoformat(o.get("published") or o.get("first_seen") or iso(NOW))
    except Exception:
        return NOW


def job_fields(html):
    """Champs structurés de la page (données JobPosting)."""
    m = re.search(r'"jobStartDate"\s*:\s*"(20\d\d-\d\d(?:-\d\d)?)', html or "")
    return f"\nStart date: {m.group(1)}" if m else ""


def page_no_links(html):
    """Texte de la page sans les liens : les « offres similaires » en bas de page ont leurs propres dates."""
    body = re.sub(r"(?is)<(script|style|nav|header|footer|noscript|a|select|form)\b[^>]*>.*?</\1>", " ", html)
    return clean(body)[:30000]


def _label_months(lab):
    """Mois couverts par un libellé affiché (« T3 2027 (juil.–sept.) », « Juillet 2027 », « Juin à août 2027 »)."""
    y = re.search(r"20\d\d", lab)
    m = re.search(r"\((\S+)–(\S+)\)", lab)
    if y and m and m.group(1) in _ML and m.group(2) in _ML:
        a, b = _ML.index(m.group(1)) + 1, _ML.index(m.group(2)) + 1
        return _span(int(y.group()), a, b - a + 1) if b >= a else []
    f = [i + 1 for i, n in enumerate(_MF) if re.search(rf"(?i)\b{n}\b", lab)]
    return _span(int(y.group()), f[0], f[-1] - f[0] + 1) if y and f else []


def apply_dates(o):
    """Début et durée affichés : l'annonce relue d'abord, puis la liste du site, puis le titre. Rien n'est deviné."""
    rd, ls = o.get("rd"), o.get("ls")
    if not rd:
        if not ls:
            ls = read_start(o.get("title", ""), "", "", first_ref(o))
        if not ls and o.get("page_start"):
            return  # pas encore relue : on garde l'ancienne lecture
    s_ = (rd or {}).get("s")
    if ls and (not s_ or s_["start"] == "asap" or (s_.get("start_p") and "Été" in str(s_["start_p"]) and not ls.get("start_p"))) and not (s_ and ls["start"] == "asap"):
        s_ = ls
    for k in ("start", "starts", "start_p", "start_m", "start_src", "page_start", "start_doubt"):
        o.pop(k, None)
    o["start"] = ""
    if s_:
        o.update({k: s_[k] for k in ("start", "starts", "start_p", "start_m") if s_.get(k)})
        if o.get("start_m") and any(x.startswith("Été ") for x in o.get("start_p") or []):
            autres = {x for lab in o["start_p"] if not lab.startswith("Été ") for x in _label_months(lab)}
            o["start_m"] = [x for x in o["start_m"] if x[5:] not in ("07", "08") or x in autres]
        o["start_src"] = "title" if s_.get("src") == "title" else "liste" if s_ is ls else "page"
    if ((rd or {}).get("d") or ["", None])[1] in (12.0, 24.0, 36.0):  # lecture déjà enregistrée : même contrôle sur le profil
        an = int(rd["d"][1] // 12)
        L_ = [l for l in (o.get("profil") or []) + (o.get("missions") or [])]
        rx = re.compile(rf"(?i)\b(?:{an}|{['one', 'two', 'three'][an - 1]})[- ]years?(?P<s>.*)")
        if any(DIPLOME_RE.match(m["s"]) for l in L_ for m in [rx.search(l)] if m) and rd["d"][0] == f"{an * 12} mois":
            rd["d"] = ["", None]
    d = (rd or {}).get("d") or list(read_duration(o.get("title", ""), "", "", s_ if s_ and s_.get("dur") else None))
    if not d[0] and s_ and s_ is ls and s_.get("dur"):
        d = s_["dur"]  # « June-September » dans la liste du site : 4 mois
    if rd or not o.get("duration") or o.get("dur_est"):
        for k in ("duration", "dur_m", "dur_est"):
            o.pop(k, None)
        if d and d[0]:
            o["duration"], o["dur_m"] = d


def start_months(o):
    """Mois où le stage peut commencer (une période « T1 2027 » couvre janvier, février et mars)."""
    return [x for x in (o.get("start_m") or o.get("starts") or [o.get("start")]) if x]


NIV_AVANT = {}  # classement sales au passage précédent : les annonces sales sont relues d'abord


async def refine_starts(offers):
    """Relit l'annonce (via l'API du site si besoin) des offres sans date de début, pour l'afficher sur les cartes."""
    for o in offers:  # durée écrite dans le titre (« Stage 6 mois ») : sans ouvrir la page
        if "ls" not in o and o.get("start") and not o.get("start_src"):  # offres enregistrées avant : début venu de la liste du site
            o["ls"] = None if str(o["start"]).endswith("-06") and str(o.get("programme") or "").startswith("Summer") else \
                {"start": o["start"], "starts": o.get("starts"), "start_p": None, "start_m": None, "dur": None, "src": "liste"}
        if o.get("city") == "Turin" and re.search(r"(?i)restructuring", o.get("title", "")) and not re.search(r"(?i)\bturin\b|torino", o.get("title", "") + o["url"]):
            o["city"] = "Non précisée"
            o.pop("page_city", None); o.pop("city_checked", None)
        if "429" in (o.get("detail_err") or "") or ("403" in (o.get("detail_err") or "") and o.get("company") == "Rabobank"):
            o["start_fail"] = 0  # le site demandait de ralentir : ce n'est pas une annonce illisible
        tc = first(CITIES_RE, o.get("title", ""))
        if tc and o.get("city") != tc:  # ville écrite dans l'intitulé (ex. Goldman « 2027 | EMEA | Paris | … »)
            o["city"] = tc
        elif wd_city(o["url"]):  # Workday RBC/BMO : « /job/BAIE-COMEAU-Quebec-Canada/… » → Baie-Comeau
            o["city"] = wd_city(o["url"])
        elif o.get("city") not in CITIES and o.get("city") not in ("Non précisée", "Plusieurs villes"):
            o["city"] = norm_city(o.get("city") or "", o.get("title", ""))  # aussi pour les offres venues du Mac
        if o.get("city") in ("Non précisée", "", None):  # ville écrite dans l'adresse de l'offre (Oddo « …-munster-2914773 », Scotiabank « /job/Houston-… »)
            path = urllib.parse.unquote(urllib.parse.urlparse(o["url"]).path)
            slug = re.sub(r"[-_/+]+", " ", path)
            uc = first(CITIES_RE, slug)
            if not uc and "scotiabank.com" in o["url"]:
                m = re.search(r"/job/([A-Za-zÀ-ÿ' .]+?)(?:-|%2C|,)", o["url"])
                if m and not re.search(r"(?i)^(intern|summer|wealth|global|co op|student|analyst|associate|investment)", m.group(1)):
                    uc = m.group(1).replace("-", " ").strip().title()
            if uc:
                o["city"] = uc
        if o.get("page_city"):  # ville lue dans la page : revérifiée avec les règles actuelles
            pc = norm_city(re.sub(r"(?i)\s+(?:country|state|province|region|postal|zip)\b.*$", "", o["page_city"]), "")
            if pc in ("Non précisée", "Plusieurs villes"):
                o.pop("page_city"); o.pop("city_checked", None)
            else:
                o["page_city"] = pc
                if o.get("city") in ("Non précisée", "Plusieurs villes", "") or re.search(r"(?i)\s(?:country|state|province|region)$", o.get("city") or ""):
                    o["city"] = pc
    try:  # lectures déjà faites à la main pour les sites lents
        seed = json.loads((Path(__file__).parent / "rd_seed.json").read_text(encoding="utf-8"))
    except Exception:
        seed = {}
    for o in offers:
        if not o.get("rd") and o["id"] in seed:
            o["rd"] = seed[o["id"]]
    today_s = NOW.strftime("%Y-%m-%d")
    for o in offers:  # annonce illisible 3 fois : un nouvel essai par jour (site lent ou bloqué un moment)
        if o.get("start_fail", 0) >= 3 and o.get("fail_retry") != today_s and not o.get("missing"):
            o["start_fail"], o["fail_retry"] = 2, today_s
    todo = [o for o in offers if not o.get("missing") and o.get("start_fail", 0) < 3
            and ((not o.get("start") and o.get("start_v", 0) < START_VERSION) or o.get("detail_v", 0) < DETAIL_VERSION or (o.get("rd") or {}).get("v", 0) < DATES_V
                 or (o.get("company") in LECTURE_SOC and o.get("lect_v", 0) < LECT_V)
                 or (".tal.net/" in o["url"] and not o.get("dl_v"))
                 or (o.get("fiche_v", 0) < FICHE_V and (o.get("front_office") or o.get("sales_level")))
                 or ("i" not in (o.get("rd") or {}) and (not o.get("start") or (not STAGE_TITLE_RE.search(o.get("title") or "") and o.get("ct") != "stage")))
                 or (o.get("city") == "Non précisée" and o.get("city_checked", 0) < 2))]
    niv = lambda o: o.get("sales_level") or NIV_AVANT.get(o["id"])
    rang = lambda o: 0 if niv(o) == "sales" else 1 if niv(o) else 2 if o.get("front_office") else 3
    todo.sort(key=lambda o: (rang(o), o.get("first_seen", "")))
    todo = todo[:700 if MANUAL else START_CHECKS_PER_RUN]
    wd = [o for o in todo if "myworkdayjobs" in o["url"]]  # Workday n'accepte qu'environ 4 lectures par minute : 24 par passage, jamais lues d'abord
    import random
    random.shuffle(wd)
    wd.sort(key=lambda o: (rang(o) > 1, not (o.get("company") in FICHE_SOC and o.get("lect_v", 0) < LECT_V), bool(o.get("rd")), not o.get("front_office")))
    skip = {id(o) for o in wd[24:]}
    todo = [o for o in todo if id(o) not in skip]
    sem, slow, slow_ko = asyncio.Semaphore(16), asyncio.Semaphore(1), [0]
    rabo = asyncio.Semaphore(1)
    found = 0

    async def one(o):
        nonlocal found
        is_wd = "myworkdayjobs" in o["url"]
        lent = o.get("company") == "Rabobank"
        async with (slow if is_wd else rabo if lent else sem):
            if lent:
                await asyncio.sleep(3)
            if is_wd and slow_ko[0] >= 8:
                return  # 8 refus de suite : on reprendra au prochain passage
            try:
                if is_wd:
                    await asyncio.sleep(9)
                desc, full = await asyncio.wait_for(asyncio.to_thread(detail_text, o), 25)
                slow_ko[0] = 0 if is_wd else slow_ko[0]
            except Exception as e:
                if "429" in str(e):
                    slow_ko[0] += 1
                    o["detail_err"] = "HTTPError HTTP Error 429: trop de lectures, réessai au prochain passage"
                    return
                o["start_fail"] = o.get("start_fail", 0) + 1
                if getattr(e, "code", None) == 410:  # « Gone » : la société a retiré l'annonce
                    o["gone410"] = 1
                o["detail_err"] = (type(e).__name__ + " " + str(e))[:140]  # cause gardée dans les données pour le diagnostic
                return
            o.pop("detail_err", None)
            o["start_v"], o["detail_v"] = START_VERSION, DETAIL_VERSION
            o["fiche_v"] = FICHE_V
            if ".tal.net/" in o["url"] and re.search(r"(?i)this opportunity is closed to applications", full or desc or ""):
                o["gone410"] = 1  # page encore en ligne, mais candidatures closes
            if ".tal.net/" in o["url"]:
                o["dl_v"] = 1
            if o.get("company") == "Macquarie":  # la ville est la ligne qui précède « Job ID » (« Geneva » venait d'un menu du site)
                L_ = html_lines(_PAGE_CACHE.get(o["url"], ""))
                k_ = next((n for n, x in enumerate(L_) if re.match(r"Job ID\b", x)), 0)
                if k_ and norm_city(L_[k_ - 1], "") not in ("Non précisée", ""):
                    o["city"] = o["page_city"] = norm_city(L_[k_ - 1], "")
            if o.get("company") in LECTURE_SOC:
                o["lect_v"] = LECT_V
            if o.get("city") == "Non précisée":  # ville lue dans la page (données structurées ou « Location : … »)
                o["city_checked"] = 2
                html = _PAGE_CACHE.get(o["url"], "")
                c = "Non précisée"
                for rx in (r'"addressLocality"\s*:\s*"([^"]{2,60})"', r"Lieu du poste\s*:?\s*\n?\s*([A-ZÀ-Ý][\w' .-]{2,40})",
                           r"(?:Arbeitsort|Standort|City|Ville|Location|Work location|Office location)\s*:?\s*\n?\s*([A-ZÀ-Ý][\w' .-]{2,40})",
                           r"(?:Lieu|Localisation|Luogo|Ubicaci[óo]n)\s*:?\s*\n?\s*([A-ZÀ-Ý][\w' .-]{2,40})"):
                    m = re.search(rx, html if rx.startswith('"') else (full or ""))
                    if m:
                        c = norm_city(re.sub(r"(?i)\s+(?:country|state|province|region|postal|zip|address|department|job)\b.*$", "", m.group(1)), "")
                        if c not in ("Non précisée", "Plusieurs villes"):
                            break
                if c in ("Non précisée", "Plusieurs villes"):  # sinon : villes citées dans le haut de l'annonce
                    top = re.split(r"(?i)\n\s*(?:about us|à propos|about macquarie|über uns|who we are)", (full or desc or ""))[0][:4000]
                    hits = sorted((mm.start(), n) for n, rx in CITIES_RE for mm in [rx.search(top)] if mm)
                    names = list(dict.fromkeys(n for _, n in hits))
                    c = names[0] if len(names) == 1 else (" ou ".join(names[:2]) if len(names) == 2 else "Non précisée")
                if c not in ("Non précisée", "Plusieurs villes"):
                    o["city"] = o["page_city"] = c
            if desc or full:
                raw = _PAGE_CACHE.get(o["url"], "")
                full_ = (page_no_links(raw) if raw else (full or "")) + job_fields(raw)
                desc_ = f"{desc}\n{full_}" if any(h in o["url"] for h in ONE_OFFER) else desc
                st_ = read_start(o.get("title", ""), desc_, full_, first_ref(o), zone_of(o) == "Amérique du Nord")
                o["rd"] = {"v": DATES_V, "s": st_, "d": list(read_duration(o.get("title", ""), desc_, full_, st_)),
                           "i": stage_text(f"{desc}\n{full_}", raw)}
                found += bool(st_)
                if not o.get("deadline") or ".tal.net/" in o["url"]:
                    dl = find_deadline(desc or "", full or "", (_PAGE_CACHE.get(o["url"], "") if ".tal.net/" in o["url"] else "") or _DESC_HTML.get(o["url"]) or _PAGE_CACHE.get(o["url"], ""))
                    if dl:
                        o["deadline"], o["deadline_src"] = dl
                langs = find_langs(desc, o.get("title", ""))
                # « Spanish is a plus » : une langue citée seulement comme un atout n'est pas exigée
                langs = [k for k in langs if k not in _MOT_LANGUE or not (ph := [c for l in (desc or "").split("\n") for c in re.split(r"(?<=[.;])\s+", l) if re.search(rf"(?i)\b(?:{_MOT_LANGUE[k]})\b", c)])
                         or not all(_NON_SOC.search(c) for c in ph)]
                if not langs and o.get("company") not in LECTURE_SOC:  # exigence écrite dans la partie « profil », absente du résumé de la page (UBS)
                    langs = langs_fiche(_DESC_HTML.get(o["url"]) or _PAGE_CACHE.get(o["url"], ""))
                if o.get("company") in LECTURE_SOC:
                    ent = "\n".join(html_lines(_DESC_HTML.get(o["url"]) or _PAGE_CACHE.get(o["url"], ""))) or full or desc
                    langs = list(dict.fromkeys(langs_soc(ent) + [k for k in find_langs(ent, o.get("title", "")) if k in ("Allemand", "Italien", "Espagnol", "Néerlandais", "Polonais") and annonce_en(ent, k)]))[:3]
                ex_, ci_ = statut_langues((desc or "").split("\n"), o.get("city"), o.get("title"))
                langs = [k for k in langs if k not in ci_ or k in _STOP and annonce_en(desc, k)]  # appréciée, au choix ou réservée à d'autres candidats : pas exigée
                if langs:
                    o["langs"] = langs
                else:
                    o.pop("langs", None)
            try:  # missions et profil demandé, pour la fiche
                src_ = _DESC_HTML.get(o["url"]) or _PAGE_CACHE.get(o["url"], "")
                sec = fiche_soc(src_, o.get("company")) if o.get("company") in FICHE_SOC else sections(src_)
                for k in ("missions", "profil"):
                    if sec[k]:
                        o[k] = sec[k]
                    elif len(src_) > 1500 and not sec["missions" if k == "profil" else "profil"] and o.get(k):
                        pass  # page changée ou à moitié chargée : on garde la fiche déjà lue
                    else:
                        o.pop(k, None)
            except Exception:
                pass
            if desc:  # compétences demandées dans l'annonce (pour savoir quoi travailler / mettre en avant)
                o["skills"] = [n for n, rx in SKILLS_RE if rx.search(desc)]
                # desk lu dans la partie « poste » seulement, pas dans la présentation générale de la banque/division
                core = re.split(r"(?i)\n\s*(?:about the (?:division|firm|team|company)|about us|about goldman|who we are|our company|à propos|qui sommes|über uns|we offer|benefits)\b", desc)[0]
                dd = find_desks(core)
                if dd and len(dd) <= 3:
                    o["desk_desc"] = dd
                else:
                    o.pop("desk_desc", None)
                v = visa_status(desc)
                if v:
                    o["visa"] = v
                else:
                    o.pop("visa", None)
            if desc and not o.get("sales_checked") and not is_true_sales(o.get("title", "")) \
                    and SALES_CANDIDATE_TITLE.search(o.get("title", "")) and not SALES_EXCLUDE_TITLE.search(o.get("title", "")):
                o["sales_checked"] = 1
                if sales_from_text(desc):
                    o["sales_page"] = True
    await asyncio.gather(*(one(o) for o in todo))
    for o in offers:
        apply_dates(o)
    print(f"Annonces relues : {len(todo)} — dates de début trouvées : {found} — durées connues : "
          f"{sum(1 for o in offers if o.get('duration'))} — langue exigée : {sum(1 for o in offers if o.get('langs'))}")


PAGE_DESC_RE = re.compile(r'"description"\s*:\s*"((?:[^"\\]|\\.){80,})"')


def page_text(html: str, title: str) -> str:
    """Texte utile d'une page d'offre : description structurée (JobPosting), sinon le texte qui suit l'intitulé."""
    m = PAGE_DESC_RE.search(html)
    if m:
        try:
            return clean(json.loads('"' + m.group(1) + '"'))[:8000]
        except Exception:
            return clean(m.group(1))[:8000]
    body = re.sub(r"(?is)<(script|style|nav|header|footer)[^>]*>.*?</\1>", " ", html)
    text = clean(body)
    i = text.lower().find((title or "")[:40].lower())
    return text[i:i + 6000] if i >= 0 else text[:6000]


def apply_page_info(o):
    """Recopie ce qu'on a lu sur la page de l'offre (poste, date de début) quand l'intitulé ne suffisait pas."""
    if (o.get("company") == "Société Générale" or o.get("company") in LECTURE_SOC) and o.get("page_role"):
        if o.get("role_src") == "page":  # « structurer la documentation » n'est pas de la structuration
            c = classify(o.get("title", ""), "", o.get("city", ""))
            o["role"], o["front_office"], o["metier"] = c["role"], c["front_office"], c["metier"]
        o.pop("page_role", None); o.pop("role_src", None)
    if o.get("page_role") and o.get("role") in (None, "", "Autre"):
        o["role"], o["role_src"] = o["page_role"], "page"
        if o["page_role"] in FO_ROLES:
            o["front_office"], o["metier"] = True, "Front office"
    if o.get("page_start") and not o.get("start"):
        o["start"], o["start_src"] = o["page_start"], "page"


async def enrich_dates(offers):
    """Ouvre la page de quelques dizaines d'offres par passage pour y lire : la date de publication si elle manque,
    le poste quand l'intitulé est flou, et la date de début du stage."""
    for o in offers:  # correction : anciennes dates lues à tort ("aujourd'hui" dans le texte de la page)
        if o.get("date_tries") and o.get("published") and not o.get("date_src") and o.get("baseline"):
            o["published"], o["date_tries"] = None, 0
        if o.get("company") == "Société Générale" and ((o.get("published") or "")[:16] == "2026-12-24T00:00" or (o.get("baseline") and "in Korea" in o.get("title", "") and not o.get("sg_date"))):
            o["published"], o["date_tries"], o["sg_date"] = None, 0, 1  # date de mise à jour du site prise pour la date de publication (25/12)
        if "role" not in o or "start" not in o:  # offres enregistrées avant l'ajout du poste / de la date de début
            c = classify(o.get("title", ""), "", o.get("city", ""))
            o.setdefault("role", c["role"])
            o.setdefault("start", c["start"])
            if c["front_office"] and not o.get("front_office"):
                o["front_office"], o["metier"] = True, "Front office"
        apply_page_info(o)
    need_date = [o for o in offers if not o.get("published") and o.get("date_tries", 0) < 2 and not o.get("missing")]
    need_date = sorted(need_date, key=lambda o: (o.get("date_tries", 0), o.get("baseline", False)))[:DATE_CHECKS_PER_RUN]
    picked = {id(o) for o in need_date}
    need_info = [o for o in offers if id(o) not in picked and not o.get("page_checked") and not o.get("missing")
                 and (o.get("role") in (None, "", "Autre") or not o.get("start"))]
    need_info.sort(key=lambda o: (not o.get("front_office"), o.get("first_seen", "")), reverse=False)
    todo = need_date + need_info[:PAGE_INFO_PER_RUN]
    sem = asyncio.Semaphore(8)
    found = infos = 0

    async def one(o):
        nonlocal found, infos
        async with sem:
            try:
                html = await asyncio.wait_for(asyncio.to_thread(fetch_page, o["url"]), 20)
            except Exception:
                html = None
            if id(o) in picked:
                o["date_tries"] = o.get("date_tries", 0) + 1
            if not html:
                if id(o) not in picked:
                    o["page_checked"] = 1
                return
            if not o.get("published") and o.get("company") not in NO_PUB_DATE:
                d = date_from_html(html)
                if d:
                    o["published"], o["date_src"], found = d, "page", found + 1
            if not o.get("page_checked"):
                txt = page_text(html, o.get("title", ""))
                r, st = find_role(txt), find_start(txt)
                if r:
                    o["page_role"] = r
                if st:
                    o["page_start"] = st
                o["page_checked"] = 1
                if r or st:
                    infos += 1
                apply_page_info(o)
    await asyncio.gather(*(one(o) for o in todo))
    print(f"Pages d'offres ouvertes : {len(todo)} — dates retrouvées : {found}, poste/début précisés : {infos}")


def iso(dt) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")

# ============================================================ connecteurs API (sans navigateur)

GENERIC_LINK = re.compile(r"^(learn more|read more|en savoir plus|voir l.offre|view( job| details| more)?|show more|voir plus|apply( now)?|postuler|details|d.tails|more|plus)$", re.I)


def fetch_greenhouse(src, cfg):
    out = []
    jobs = []
    for board in src.get("boards", [src.get("board")]):
        jobs += http_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true").get("jobs", [])
    for j in jobs:
        depts = " ".join(d.get("name", "") for d in j.get("departments", []))
        out.append({"title": j["title"], "url": j["absolute_url"], "location": (j.get("location") or {}).get("name", ""),
                    "extra": depts, "published": j.get("first_published") or j.get("updated_at")})
    return out


def fetch_lever(src, cfg):
    out = []
    for j in http_json(f"https://api.lever.co/v0/postings/{src['board']}?mode=json"):
        c = j.get("categories", {})
        out.append({"title": j["text"], "url": j["hostedUrl"], "location": c.get("location", ""),
                    "extra": f"{c.get('commitment','')} {c.get('team','')}",
                    "published": iso(datetime.fromtimestamp(j["createdAt"] / 1000, timezone.utc)) if j.get("createdAt") else None})
    return out


def fetch_smartrecruiters(src, cfg):
    out = {}
    for kw in src.get("keywords", [""]):
        offset = 0
        q = f"&q={urllib.parse.quote(kw)}" if kw else ""
        while offset < 1000:
            d = http_json(f"https://api.smartrecruiters.com/v1/companies/{src['board']}/postings?limit=100&offset={offset}{q}")
            for j in d.get("content", []):
                loc = j.get("location") or {}
                url = f"https://jobs.smartrecruiters.com/{src['board']}/{j['id']}"
                out[url] = {"title": j["name"], "url": url, "location": f"{loc.get('city','')}, {loc.get('country','')}",
                            "extra": (j.get("typeOfEmployment") or {}).get("label", ""), "published": j.get("releasedDate")}
            offset += 100
            if offset >= d.get("totalFound", 0):
                break
    return list(out.values())


def fetch_ashby(src, cfg):
    d = http_json(f"https://api.ashbyhq.com/posting-api/job-board/{src['board']}")
    return [{"title": j["title"], "url": j["jobUrl"], "location": j.get("location", ""),
             "extra": f"{j.get('employmentType','')} {j.get('department','')}", "published": j.get("publishedAt")}
            for j in d.get("jobs", [])]


def fetch_atom(src, cfg):
    import xml.etree.ElementTree as ET
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for url in src["urls"]:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        root = ET.fromstring(urllib.request.urlopen(req, timeout=40).read())
        for e in root.findall("a:entry", ns):
            link = e.find("a:link[@rel='alternate']", ns)
            href = (link.get("href") if link is not None else e.findtext("a:id", "", ns)).split("?")[0]
            out.append({"title": e.findtext("a:title", "", ns), "url": href, "location": e.findtext("a:title", "", ns),
                        "extra": "", "published": e.findtext("a:published", None, ns)})
    return out


def fetch_rss(src, cfg):
    """Flux RSS public d'une page carrière (ex. Teamtailor : https://<société>.teamtailor.com/jobs.rss)."""
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    out = []
    for url in src["urls"]:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        root = ET.fromstring(urllib.request.urlopen(req, timeout=40).read())
        for it in root.iter("item"):
            pub = None
            try:
                pub = iso(parsedate_to_datetime(it.findtext("pubDate", "")))
            except Exception:
                pass
            out.append({"title": it.findtext("title", ""), "url": (it.findtext("link", "") or "").strip(),
                        "location": "", "extra": re.sub(r"<[^>]+>", " ", it.findtext("description", ""))[:600],
                        "published": pub})
    return out


def html_urls(src):
    """Adresses à lire : urls, plus pages suivantes si offset_param (ex. jobOffset=0, 9, 18…) ou page_param (p=2, 3…)."""
    for url in src["urls"]:
        yield url
        sep = "&" if "?" in url else "?"
        if src.get("offset_param"):
            for n in range(1, src.get("max_pages", 10)):
                yield f"{url}{sep}{src['offset_param']}={n * src['offset_step']}"
        elif src.get("page_param"):
            for n in range(2, src.get("max_pages", 10) + 1):
                yield f"{url}{sep}{src['page_param']}={n}"


def fetch_html(src, cfg):
    """Pages HTML classiques (sans JavaScript) : on lit les liens directement."""
    pattern = re.compile(src["link_pattern"], re.I)
    import time
    found = {}
    stop_base = None
    rates = vides = 0
    for url in html_urls(src):
        param = src.get("offset_param") or src.get("page_param")
        base = re.sub(rf"[?&]{param}=\d+$", "", url) if param else url
        if base == stop_base:
            continue
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
                                                   "Accept": "text/html,application/xhtml+xml"})
        html = None
        for essai in range(3):
            try:
                html = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "ignore")
                break
            except Exception as e:
                if getattr(e, "code", None) in (403, 404) or essai == 2:
                    if url in src["urls"] and not found:
                        raise
                    break
                time.sleep(3 * (essai + 1))
        if html is None:  # page illisible après 3 essais : on lit la suite, et on note que la liste est incomplète
            src["_partiel"] = True
            rates += 1
            if rates >= 3:
                stop_base = base
            continue
        if re.search(r"(?i)>\s*0\s+(?:results?|jobs?)\b", html):
            src["_zero"] = True  # le site répond et annonce lui-même « 0 résultat » : pas une panne
        before, liens = len(found), 0
        for m in re.finditer(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.S | re.I):
            href = urllib.parse.urljoin(url, m.group(1).replace("&amp;", "&")).split("#")[0]
            pu = urllib.parse.urlparse(href)
            if not pattern.search(pu.path + ("?" + pu.query if src.get("match_query") else "")):
                continue
            liens += 1
            inner = m.group(2)
            h = re.search(r"<h[1-6][^>]*>(.*?)</h[1-6]>", inner, re.S | re.I)
            text = clean(inner)
            title = clean(h.group(1)) if h else text
            if len(title) < 4 or GENERIC_LINK.match(title):
                continue
            prev = found.get(href)
            if prev is None or len(title) < len(prev["title"]):
                found[href] = {"title": title[:180], "url": href, "location": text, "extra": text, "published": None}
        # fin de la liste : page sans aucune offre, ou deux pages de suite sans nouvelle offre (l'ordre du site bouge entre deux pages)
        vides = vides + 1 if len(found) == before else 0
        if not liens or vides >= 2:
            stop_base, vides = base, 0
    return list(found.values())


def workday_posted(text):
    t = (text or "").lower()
    if "today" in t:
        return iso(NOW)
    if "yesterday" in t:
        return iso(NOW - timedelta(days=1))
    m = re.search(r"(\d+)\+? days", t)
    return iso(NOW - timedelta(days=int(m.group(1)))) if m else None


def sans_doublon(src, res):
    """Même offre publiée sur deux sites Workday de la société (CIBC : campus et search) : on garde la première."""
    if not src.get("dedupe"):
        return res
    vus, out = set(), []
    for r in res:
        k = re.search(r"_([A-Za-z]*-?\d{4,})(?:-\d{1,2})?$", r["url"])
        k = k.group(1) if k else r["url"]
        if k not in vus:
            vus.add(k)
            out.append(r)
    return out


def fetch_workday(src, cfg):
    if src.get("urls"):  # plusieurs sites Workday pour une même société (ex. Mizuho Amériques + Europe/Asie)
        out = []
        for url in src["urls"]:
            out += fetch_workday({**src, "urls": None, "url": url}, cfg)
        return sans_doublon(src, out)
    u = urllib.parse.urlparse(src["url"])
    tenant = u.netloc.split(".")[0]
    site = [p for p in u.path.split("/") if p and not re.match(r"^[a-z]{2}-[A-Z]{2}$", p)][0]
    api = f"https://{u.netloc}/wday/cxs/{tenant}/{site}/jobs"
    out = {}
    for kw in src.get("keywords", ["intern", "summer analyst", "stage"]):
        offset = 0
        while offset < 100:
            data = http_json(api, {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": kw}, retries=src.get("_retries", 3))
            posts = data.get("jobPostings", [])
            for j in posts:
                url = f"https://{u.netloc}/en-US/{site}{j['externalPath']}"
                out[url] = {"title": j["title"], "url": url, "location": j.get("locationsText", ""),
                            "extra": "", "published": workday_posted(j.get("postedOn")),
                            "pub30": "30+" in (j.get("postedOn") or ""), "pub_rel": True}
            offset += 20
            if len(posts) < 20 or offset >= data.get("total", 0):
                break
            __import__("time").sleep(1)
    return list(out.values())


def fetch_oracle_hcm(src, cfg):
    out = {}
    for kw in src.get("keywords", cfg["keywords"]):
        kwpart = f",keyword={kw}" if kw else ""
        finder = f"findReqs;siteNumber={src['site_number']}{kwpart},limit=200,sortBy=POSTING_DATES_DESC"
        if src.get("paginate"):  # certains sites ne donnent que 25 offres par appel : on lit toutes les pages
            finder = finder.replace("limit=200", "limit=25,offset=0")
        for page in range(40):
            data = http_json(f"{src['host']}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
                             f"&expand=requisitionList&finder={urllib.parse.quote(finder, safe=';=,')}")
            got = 0
            for block in data.get("items", []):
                for j in block.get("requisitionList", []):
                    got += 1
                    url = f"{src['host']}/hcmUI/CandidateExperience/en/sites/{src['site_number']}/job/{j['Id']}"
                    out[url] = {"title": j.get("Title", ""), "url": url, "location": j.get("PrimaryLocation", ""),
                                "extra": "", "published": j.get("PostedDate")}
            if not src.get("paginate") or got < 25:
                break
            finder = finder.replace(f"offset={page * 25},", f"offset={(page + 1) * 25},")
    return list(out.values())

# ============================================================ connecteurs navigateur (Playwright)

LOAD_MORE = re.compile(r"(load|show|see|view) more|voir plus|afficher plus|plus d.offres|more (jobs|results)", re.I)
COOKIE = re.compile(r"^(accept|accepter|tout accepter|accept all|j.accepte|i agree|refuser|reject all|decline all|tout refuser|continuer sans accepter|ok)$", re.I)


async def prepare_page(page):
    try:
        for b in await page.get_by_role("button").all():
            if COOKIE.match((await b.inner_text(timeout=500)).strip()):
                await b.click(timeout=1500)
                break
    except Exception:
        pass
    for _ in range(14):
        await page.mouse.wheel(0, 8000)
        await page.wait_for_timeout(900)
        clicked = False
        try:
            for b in await page.get_by_role("button").all():
                if LOAD_MORE.search((await b.inner_text(timeout=500)).strip()) and await b.is_visible():
                    await b.click(timeout=2000)
                    await page.wait_for_timeout(1500)
                    clicked = True
                    break
        except Exception:
            pass
        if not clicked:
            break


CHALLENGE = re.compile(r"^(un instant|just a moment|one moment|vérification|checking)", re.I)
DENIED = re.compile(r"access denied|forbidden|request blocked|attention required", re.I)


class Blocked(Exception):
    pass


async def settle(page, name):
    """Si le site affiche une page d'attente ("Un instant…"), on attend qu'elle passe d'elle-même, comme
    un navigateur normal (max 20 s). Si le site refuse l'accès, on s'arrête : on ne contourne pas."""
    for _ in range(10):
        title = (await page.title()) or ""
        if not CHALLENGE.search(title.strip()):
            break
        await page.wait_for_timeout(2000)
    title = (await page.title()) or ""
    if "community.workday.com" in page.url:
        raise RuntimeError("adresse Workday introuvable (à corriger dans sources.yaml)")
    if re.search(r"maintenance|page d.attente|fermeture", title, re.I):
        txt = ""
        try:
            txt = re.sub(r"\s+", " ", await page.inner_text("body"))
        except Exception:
            pass
        m = re.search(r"(?:jusqu.au|au)\s+(\d{1,2}(?:er)?\s+\w+\s+20\d\d)", txt, re.I) or re.search(r"dès le\s+(\d{1,2}(?:er)?\s+\w+\s+20\d\d)", txt, re.I)
        when = f" (réouverture annoncée : {m.group(1)})" if m else " (maintenance annoncée par la banque)"
        raise Blocked("site de recrutement fermé par la société" + when + " : rien à scraper pour l'instant")
    if DENIED.search(title) or CHALLENGE.search(title.strip()):
        raise Blocked(f"site protégé contre les robots ({title.strip()[:40]}) : à consulter directement")




AGO_RE = re.compile(r"(?:posted )?(?:\d+\+? (?:minute|hour|day|week|month)s? ago|today|yesterday)", re.I)


def ago_title(title, text):
    """Certains sites (Vontobel) mettent « 4 days ago » en titre de carte : le vrai titre est le texte qui précède."""
    if AGO_RE.fullmatch(title or ""):
        real = clean(AGO_RE.split(clean(text), maxsplit=1)[0])
        return (real or title), workday_posted(title)
    return title, None


async def fetch_links(ctx, src, cfg):
    pattern = re.compile(src["link_pattern"], re.I)
    found = {}
    empty = 0
    urls = list(src["urls"])
    if src.get("pages"):  # liste paginée : on ajoute &page=2, 3, …
        urls += [f"{urls[0]}&page={n}" for n in range(2, src["pages"] + 1)]
    total, lus, essais = None, {}, {}  # total annoncé par le site : on relit les pages incomplètes au lieu d'arrêter la liste
    i = -1
    while True:
        i += 1
        if i >= len(urls):
            if not total or len(found) >= total:
                break
            par = src.get("par_page", 10)
            utiles = urls[:-(-total // par)]
            redo = [u for k, u in enumerate(utiles) if essais.get(u, 0) < 3 and lus.get(u, 0) < (par if k < len(utiles) - 1 else total - par * (len(utiles) - 1))]
            if not redo:
                if len(found) < 0.97 * total:
                    src["_partiel"] = True
                break
            urls = urls + redo  # nouvelle lecture des seules pages incomplètes
        url = urls[i]
        essais[url] = essais.get(url, 0) + 1
        if total and i < len(src["urls"]) - 1 + src.get("pages", 0) and i >= -(-total // src.get("par_page", 10)):
            continue  # au-delà de la dernière page
        if empty >= 2 and not total:  # deux pages vides de suite : la liste est finie (ou le site refuse), on arrête
            break
        matched = False
        page = await ctx.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(3500)
            if src.get("pages") and url != urls[0] and "page=" not in page.url:
                break  # après la dernière page, BNP renvoie vers la liste complète sans le filtre « Stage » : on s'arrête
            await settle(page, src["name"])
            await prepare_page(page)
            if re.search(r"application est en cours de maintenance|site (?:est )?en (?:cours de )?maintenance", await page.inner_text("body"), re.I):
                src["_maint"] = True  # ex. CIC / Crédit Mutuel : la page d'offres affiche « en cours de maintenance »
            anchors = await page.eval_on_selector_all("a[href]", """els => els.map(a => {
                const h = a.querySelector('h1,h2,h3,h4,h5,[class*="title" i]');
                const box = a.closest('li,article,tr,[class*="card" i],[class*="job" i],[class*="result" i]') || a;
                let card = a;
                for (let i = 0; i < 6 && card.parentElement; i++) {
                    card = card.parentElement;
                    if ((card.innerText || '').trim().length > (a.innerText || '').trim().length + 12) break;
                }
                return {href: a.href, heading: h ? h.innerText : '', tattr: a.getAttribute('title') || '', text: a.innerText, around: box.innerText, card: card.innerText};
            })""")
            for a in anchors:
                href = a["href"].split("#")[0]
                pu = urllib.parse.urlparse(href)
                if not pattern.search(pu.path + ("?" + pu.query if src.get("match_query") else "")):
                    continue
                title = clean(a["heading"]) or clean((a["text"] or "").split("\n")[0])
                ta = re.sub(r"^(voir le d[ée]tail de l.offre|view (job|offer|details?)|en savoir plus sur)\s*:?\s*", "", clean(a.get("tattr") or ""), flags=re.I)
                if ta and (not title or GENERIC_LINK.match(title) or len(title) < 4):
                    title = ta
                if GENERIC_LINK.match(title or ""):
                    # lien du type "En savoir plus" : on prend la 1re ligne de la carte autour
                    title = clean((a["card"] or "").split("\n")[0])
                title, pub_ago = ago_title(title, a["text"])
                if len(title) < 4 or GENERIC_LINK.match(title):
                    continue
                around = clean(a["around"] if len(clean(a["around"])) > len(title) + 5 else a["card"])[:400]
                prev = found.get(href)
                if prev is None or len(title) < len(prev["title"]):
                    found[href] = {"title": title[:180], "url": href, "location": around, "extra": around, "published": pub_ago}
            if src.get("total_re"):
                m_ = re.search(src["total_re"], await page.inner_text("body"), re.I)
                if m_:
                    total = max(total or 0, int(re.sub(r"\D", "", m_.group(1)) or 0)) or None
                lus[url] = max(lus.get(url, 0), len({a["href"].split("#")[0] for a in anchors if pattern.search(urllib.parse.urlparse(a["href"]).path)}))
            matched = any(pattern.search(urllib.parse.urlparse(a["href"]).path + ("?" + urllib.parse.urlparse(a["href"]).query if src.get("match_query") else "")) for a in anchors)
            if not matched:
                body = clean(await page.inner_text("body"))[:160]
                print(f"    [diag] {src['name']}: 0 lien d'offre sur {url[:80]} | titre={await page.title()!r} | {len(anchors)} liens | {body!r}")
        except Blocked:
            raise
        except Exception as e:
            print(f"    [diag] {src['name']}: erreur sur {url[:80]} : {str(e)[:120]}")
            if not found and url == urls[0] and len(urls) == 1:
                raise
        finally:
            await page.close()
        empty = empty + 1 if not matched else 0
    return list(found.values())


async def fetch_intercept(ctx, src, cfg):
    rx = re.compile(src["response_pattern"])
    payloads = []

    async def on_response(resp):
        if rx.search(resp.url):
            try:
                payloads.append(await resp.json())
            except Exception:
                pass

    for url in src["urls"]:
        page = await ctx.new_page()
        page.on("response", on_response)
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(3000)
            await settle(page, src["name"])
            await page.wait_for_timeout(2000)
            await prepare_page(page)
            await page.wait_for_timeout(1500)
        finally:
            await page.close()
    found = {}
    for data in payloads:
        for it in get_path(data, src["items_path"]) or []:
            title, link = clean(str(get_path(it, src["title_field"]) or "")), get_path(it, src["link_field"])
            if title and link:
                link = urllib.parse.urljoin(src.get("link_base", ""), link)
                loc = clean(str(get_path(it, src.get("location_field")) or ""))
                found[link] = {"title": title, "url": link, "location": loc, "extra": json.dumps(it)[:300], "published": None}
    return list(found.values())


def fetch_eightfold(src, cfg):
    """Portails Eightfold (ex. HSBC) : API publique de recherche, avec la date de création de l'offre."""
    out = {}
    for kw in src.get("keywords", ["intern", "internship", "summer analyst", "stage"]):
        start = 0
        while start < 200:
            q = urllib.parse.urlencode({"domain": src["domain_param"], "query": kw, "start": start, "num": 10, "sort_by": "timestamp"})
            data = http_json(f"{src['host']}/api/apply/v2/jobs?{q}")
            pos = data.get("positions", []) or []
            for j in pos:
                url = j.get("canonicalPositionUrl") or f"{src['host']}/careers/job/{j['id']}"
                ts = j.get("t_create") or j.get("t_update")
                out[url] = {"title": j.get("name", ""), "url": url, "location": j.get("location", ""),
                            "extra": j.get("department") or "",
                            "published": iso(datetime.fromtimestamp(ts, timezone.utc)) if ts else None}
            start += 10
            if len(pos) < 10 or start >= (data.get("count") or 0):
                break
    return list(out.values())


def fetch_json_get(src, cfg):
    """Liste d'offres publiée en JSON par le site lui-même (ex. Bank of America campus)."""
    tpl = src.get("link_template")
    out = {}
    items = []
    apis = src["api"] if isinstance(src["api"], list) else [src["api"]]
    for k, api in enumerate(apis):
        try:
            items += get_path(http_json(api, headers=src.get("headers")), src["items_path"]) or []
        except Exception:
            if k == 0 or not items:  # la 1re page doit répondre ; une page en trop (404) marque juste la fin de la liste
                raise
            break
    for j in items:
        title, link = clean(str(get_path(j, src["title_field"]) or "")), get_path(j, src["link_field"])
        if not (title and link):
            continue
        if tpl:  # lien construit à partir de plusieurs champs, ex. « /vacancy/{id}/{slug} »
            link = tpl.format(**{k: get_path(j, k) for k in re.findall(r"\{(\w+)\}", tpl)})
        link = urllib.parse.urljoin(src.get("link_base", ""), link)
        pub, raw = None, get_path(j, src.get("date_field"))
        if raw and src.get("date_format"):
            try:
                pub = iso(datetime.strptime(str(raw), src["date_format"]).replace(hour=12, tzinfo=timezone.utc))
            except ValueError:
                pub = None
        loc = " ".join(str(get_path(j, f) or "") for f in src.get("location_fields", []))
        extra = " ".join(str(get_path(j, f) or "") for f in src.get("extra_fields", []))  # ex. « Summer Internship » (Jane Street)
        out[link] = {"title": title, "url": link, "location": loc, "extra": extra, "published": pub or (parse_any_date(str(raw)) if raw else None)}
    return list(out.values())


def fetch_talentbrew(src, cfg):
    """Sites carrière « TalentBrew » (Citi, Barclays…) : la recherche renvoie toutes les offres d'un coup en JSON."""
    out = {}
    for kw in src.get("keywords", ["internship", "intern", "off-cycle", "summer", "placement", "trainee"]):
        url = (src["host"] + "/search-jobs/results?ActiveFacetID=0&CurrentPage=1&RecordsPerPage=1000&Distance=50&RadiusUnitType=0"
               "&Keywords=" + urllib.parse.quote(kw) + "&Location=&ShowRadius=False&IsPagination=False&FacetType=0"
               "&SearchResultsModuleName=Search+Results&SearchFiltersModuleName=Search+Filters&SortCriteria=0&SortDirection=0&SearchType=5&ResultsType=0")
        req = urllib.request.Request(url, headers={"User-Agent": UA, "X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=40) as r:
            html = json.load(r).get("results", "")
        for li in re.split(r'(?=<a[^>]+href="/job/)', html):  # Citi : <li>, Barclays : <div> — on découpe sur chaque lien d'offre
            m = re.search(r'href="(/job/[^"]+)"[^>]*>\s*(.*?)\s*</a>', li, re.S)
            if not m:
                continue
            loc = re.search(r'job-location[^>]*>(.*?)<', li, re.S)
            link = urllib.parse.urljoin(src["host"], m.group(1))
            out[link] = {"title": clean(re.sub(r"<[^>]+>", " ", m.group(2))), "url": link,
                         "location": clean(loc.group(1)) if loc else "", "extra": "", "published": None}
    return list(out.values())


def fetch_json_post(src, cfg):
    """Liste d'offres renvoyée par l'API de recherche du site (requête POST), ex. Commerzbank, BPCE."""
    data = http_json(src["api"], src["body"])
    ex_field, ex_rx = src.get("exclude_field"), re.compile(src["exclude_pattern"]) if src.get("exclude_pattern") else None
    out = {}
    for j in get_path(data, src["items_path"]) or []:
        title, link = clean(str(get_path(j, src["title_field"]) or "")), get_path(j, src["link_field"])
        if not (title and link):
            continue
        if ex_rx and ex_rx.search(str(get_path(j, ex_field) or "")):
            continue
        link = urllib.parse.urljoin(src.get("link_base", ""), str(link))
        raw = get_path(j, src.get("date_field"))
        loc = " ".join(str(get_path(j, f) or "") for f in src.get("location_fields", []))
        extra = " ".join(str(get_path(j, f) or "") for f in src.get("extra_fields", []))
        out[link] = {"title": title, "url": link, "location": loc, "extra": extra, "published": parse_any_date(str(raw)) if raw else None}
    return list(out.values())


def fetch_phenom(src, cfg):
    """Sites carrières Phenom (ex. Franklin Templeton) : la page de résultats contient les offres en JSON (phApp.ddo)."""
    out = {}
    for kw in src.get("keywords", ["intern", "internship", "stage"]):
        for start in range(0, 200, 10):
            html = fetch_page(f"{src['base']}/search-results?keywords={urllib.parse.quote(kw)}&from={start}&s=1", timeout=40)
            i = html.find("phApp.ddo = ")
            if i < 0:
                raise RuntimeError("page Phenom sans données (phApp.ddo)")
            ddo, _ = json.JSONDecoder().raw_decode(html[i + len("phApp.ddo = "):])
            res = ddo.get("eagerLoadRefineSearch") or {}
            jobs = (res.get("data") or {}).get("jobs") or []
            for j in jobs:
                slug = re.sub(r"[^A-Za-z0-9]+", "-", j.get("title", "")).strip("-")
                url = f"{src['base']}/job/{j.get('jobId') or j.get('reqId')}/{slug}"
                out[url] = {"title": j.get("title", ""), "url": url, "location": j.get("location") or j.get("cityStateCountry", ""),
                            "extra": " ".join(j.get("multi_category") or []) + " " + (j.get("type") or ""),
                            "published": parse_any_date(j.get("postedDate") or "")}
            if len(jobs) < 10 or start + 10 >= (res.get("totalHits") or 0):
                break
    return list(out.values())


def fetch_successfactors(src, cfg):
    """Sites SAP SuccessFactors récents (ex. ENGIE) : jeton lu sur la page de recherche, puis API de recherche."""
    import http.cookiejar
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    host, locale = src["host"].rstrip("/"), src.get("locale", "fr_FR")
    html = opener.open(urllib.request.Request(f"{host}/search/?q=&locale={locale}", headers={"User-Agent": UA}), timeout=40).read().decode("utf-8", "ignore")
    m = re.search(r'var CSRFToken\s*=\s*"([^"]+)"', html)
    if not m:
        raise RuntimeError("jeton SuccessFactors introuvable")
    out = {}
    for kw in src.get("keywords", ["stage", "intern"]):
        for page in range(src.get("max_pages", 8)):
            body = {"locale": locale, "pageNumber": page, "sortBy": "date", "keywords": kw, "location": "", "facetFilters": {},
                    "brand": "", "skills": [], "categoryId": 0, "alertId": "", "rcmCandidateId": ""}
            req = urllib.request.Request(f"{host}/services/recruiting/v1/jobs", data=json.dumps(body).encode(), method="POST",
                                         headers={"User-Agent": UA, "Content-Type": "application/json", "Accept": "application/json",
                                                  "X-CSRF-Token": m.group(1)})
            d = json.load(opener.open(req, timeout=40))
            res = d.get("jobSearchResult") or []
            for r in res:
                j = r.get("response") or {}
                url = f"{host}/job/{j.get('urlTitle')}/{j.get('id')}-{locale}"
                pub = None
                try:
                    pub = iso(datetime.strptime(j.get("unifiedStandardStart", ""), "%d/%m/%Y").replace(hour=12, tzinfo=timezone.utc))
                except ValueError:
                    pass
                out[url] = {"title": clean(j.get("unifiedStandardTitle", "")), "url": url,
                            "location": " ".join(j.get("jobLocationShort") or []),
                            "extra": " ".join((j.get("filter8") or []) + (j.get("cust_job_Family") or [])), "published": pub}
            if len(res) < 10 or (page + 1) * 10 >= (d.get("totalJobs") or 0):
                break
    return list(out.values())


def fetch_sf_xml(src, cfg):
    """Ancien site SuccessFactors (career?company=…) : la société publie toute sa liste en XML."""
    import xml.etree.ElementTree as ET
    out = []
    for url in src["urls"]:
        root = ET.fromstring(fetch_page(url, timeout=60, accept="*/*").encode("utf-8"))
        for j in root.iter("Job"):
            f = {re.sub(r"[^a-z]", "", c.tag.lower()): clean(re.sub(r"<[^>]+>", " ", c.text or "")) for c in j}
            rid = f.get("reqid") or f.get("jobreqid") or ""
            lab = {}  # champs « label / value » du site : City, Country, Activity area…
            for box in j.iter():
                if box.find("label") is not None and box.find("value") is not None:
                    lab[clean(box.findtext("label") or "").lower()] = clean(box.findtext("value") or "")
            if not (f.get("jobtitle") and rid):
                continue
            base = url.split("?")[0]
            company = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("company", [""])[0]
            out.append({"title": f["jobtitle"], "url": f"{base}?career_ns=job_listing&company={company}&navBarLevel=JOB_SEARCH&rcm_site_locale=en_GB&career_job_req_id={rid}",
                        "location": ", ".join(x for x in (lab.get("city"), lab.get("country")) if x), "extra": (lab.get("activity area", "") + " " + f.get("jobdescription", ""))[:600],
                        "published": parse_any_date(f.get("posteddate") or f.get("dateposted") or "")})
    return out


def fetch_phenom_unit(src, cfg):
    """Site Phenom d'un groupe (Allianz) : seulement les offres d'une de ses sociétés (filtre « unit » du site)."""
    out = {}
    u = urllib.parse.urlparse(src["base"])
    country, lang = u.path.strip("/").split("/")[:2]
    for start in range(0, 1000, 50):
        d = http_json(f"{u.scheme}://{u.netloc}/widgets", data={
            "lang": f"{lang}_{country}", "deviceType": "desktop", "country": country, "pageName": "search-results", "ddoKey": "refineSearch",
            "sortBy": "", "subsearch": "", "from": start, "jobs": True, "counts": True, "all_fields": ["unit"], "size": 50, "clearAll": False,
            "jdsource": "facets", "isSliderEnable": False, "pageId": "page1", "siteType": "external", "keywords": "", "global": True,
            "selected_fields": {"unit": [src["unit"]]}, "locationData": {}})
        res = d.get("refineSearch") or {}
        jobs = [j for j in (res.get("data") or {}).get("jobs") or []]
        for j in jobs:
            if j.get("unit") != src["unit"]:
                continue
            slug = re.sub(r"[^A-Za-z0-9]+", "-", j.get("title", "")).strip("-")
            url = f"{src['base']}/job/{j.get('jobId') or j.get('reqId')}/{slug}"
            out[url] = {"title": j.get("title", ""), "url": url, "location": j.get("location") or j.get("cityStateCountry", ""),
                        "extra": " ".join(j.get("multi_category") or []) + " " + (j.get("jobLevel") or ""), "published": parse_any_date(j.get("postedDate") or "")}
        if len(jobs) < 50 or start + 50 >= (res.get("totalHits") or 0):
            break
    return list(out.values())


API = {"sf_xml": fetch_sf_xml, "phenom_unit": fetch_phenom_unit, "talentbrew": fetch_talentbrew, "rss": fetch_rss, "json_post": fetch_json_post, "phenom": fetch_phenom, "successfactors": fetch_successfactors, "json_get": fetch_json_get, "eightfold": fetch_eightfold, "greenhouse": fetch_greenhouse, "lever": fetch_lever, "workday": fetch_workday, "oracle_hcm": fetch_oracle_hcm,
       "smartrecruiters": fetch_smartrecruiters, "ashby": fetch_ashby, "atom": fetch_atom, "html": fetch_html}
async def fetch_workday_browser(ctx, src, cfg):
    """Workday refuse les appels directs depuis GitHub (erreur 429) : on ouvre la page carrière comme
    un visiteur, avec une recherche, et on lit les offres que la page charge elle-même."""
    if src.get("urls"):
        out = []
        for url in src["urls"]:
            out += await fetch_workday_browser(ctx, {**src, "urls": None, "url": url}, cfg)
        return sans_doublon(src, out)
    try:  # d'abord l'API directe (rapide) ; si Workday la refuse, on passe par la page
        res = await asyncio.to_thread(fetch_workday, {**src, "_retries": 0, "keywords": src.get("keywords", ["intern", "stage"])}, cfg)
        if res:
            return res
    except Exception:
        pass
    u = urllib.parse.urlparse(src["url"])
    base = f"https://{u.netloc}{u.path.rstrip('/')}"
    site = [p for p in u.path.split("/") if p and not re.match(r"^[a-z]{2}-[A-Z]{2}$", p)][0]
    out = {}

    async def on_response(resp):
        if "/wday/cxs/" in resp.url and resp.url.endswith("/jobs"):
            try:
                data = await resp.json()
            except Exception:
                return
            for j in data.get("jobPostings", []) or []:
                url = f"https://{u.netloc}/en-US/{site}{j.get('externalPath', '')}"
                out[url] = {"title": j.get("title", ""), "url": url, "location": j.get("locationsText", ""),
                            "extra": "", "published": workday_posted(j.get("postedOn")),
                            "pub30": "30+" in (j.get("postedOn") or ""), "pub_rel": True}

    for kw in src.get("browser_keywords", ["intern"]):
        page = await ctx.new_page()
        page.on("response", on_response)
        try:
            await page.goto(f"{base}?q={urllib.parse.quote(kw)}", wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(3000)
            await settle(page, src["name"])
            await page.wait_for_timeout(4000)
            for _ in range(3):  # pages suivantes de résultats
                nxt = page.locator('button[aria-label="next"]')
                if await nxt.count() == 0 or not await nxt.first.is_enabled():
                    break
                await nxt.first.click(timeout=3000)
                await page.wait_for_timeout(2500)
            if not out:
                print(f"    [diag] {src['name']}: rien de chargé | titre={await page.title()!r}")
        except (Blocked, RuntimeError):
            raise
        except Exception as e:
            print(f"    [diag] {src['name']}: {str(e)[:120]}")
        finally:
            await page.close()
    return list(out.values())


async def fetch_brassring(ctx, src, cfg):
    """Sites Kenexa BrassRing (ex. UBS) : on ouvre le tableau d'offres, on lance la recherche vide (= toutes les
    offres du tableau), puis on lit les liens d'offres page après page."""
    found = {}
    for url in src["urls"]:
        page = await ctx.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(4000)
            await settle(page, src["name"])
            for label in ("Decline all", "Tout refuser", "Reject all"):
                b = page.get_by_role("button", name=label)
                if await b.count():
                    await b.first.click(timeout=2000)
                    break
            await page.locator("#clearResumeJobsBtn").first.click(timeout=5000)
            await page.wait_for_timeout(4000)
            for _ in range(src.get("max_pages", 8)):
                cards = await page.eval_on_selector_all('a[href*="JobDetails"]', """els => els.map(a => {
                    const li = a.closest('li') || a.parentElement;
                    return {href: a.href, title: a.innerText, card: li ? li.innerText : ''};
                })""")
                for c in cards:
                    title = clean(c["title"])
                    if len(title) >= 4:
                        lines = [clean(x) for x in (c["card"] or "").split("\n") if clean(x)]
                        found[c["href"]] = {"title": title[:180], "url": c["href"], "location": " ".join(lines[1:3]),
                                            "extra": " ".join(lines[1:5])[:400], "published": None}
                nxt = page.locator("#showMoreJobs")
                if await nxt.count() == 0 or not await nxt.first.is_visible():
                    break
                await nxt.first.click(timeout=3000)
                await page.wait_for_timeout(3000)
        except Blocked:
            raise
        except Exception as e:
            print(f"    [diag] {src['name']}: {str(e)[:120]}")
        finally:
            await page.close()
    if src.get("detail_city"):  # la liste ne donne que le pays : on lit « City » dans la page des stages
        try:  # villes déjà connues : inutile de rouvrir ces pages (sinon le passage dépasse le temps permis)
            known = {o["url"]: o["city"] for o in json.loads(OFFERS_FILE.read_text(encoding="utf-8"))["offers"]
                     if o.get("company") == src["name"] and o.get("city") not in (None, "", "Non précisée")}
        except Exception:
            known = {}
        todo = [v for v in found.values() if is_internship(v["title"], v.get("extra", ""), False)]
        for v in todo:
            if v["url"] in known:
                v["location"] = known[v["url"]].split(" ou ")[0]
                if " ou " in known[v["url"]]:
                    v["city"] = known[v["url"]]
        todo = [v for v in todo if v["url"] not in known][:60]
        page = await ctx.new_page()
        try:
            for v in todo:
                try:
                    await page.goto(v["url"], wait_until="domcontentloaded", timeout=20000)
                    await page.wait_for_timeout(1800)
                    txt = await page.inner_text("body")
                    m = re.search(r"\n\s*(?:City|Ville|Ort|Stadt|Città|Arbeitsort)\s*\n+\s*([^\n]{2,60})", txt)
                    if m:
                        v["location"] = clean(m.group(1))
                        continue
                    # pas de champ « Ville » (ex. Pologne) : villes citées dans l'annonce, hors « À propos de nous »
                    i0 = txt.find(v["title"][:25])
                    body = txt[i0:] if i0 >= 0 else txt
                    body = re.split(r"\n\s*(?:About us|À propos de nous|A propos de nous|Über uns|Chi siamo|Why join us)\s*\n", txt)[0]
                    hits = []
                    for n, rx in CITIES_RE:
                        mm = rx.search(body)
                        if mm and n not in hits:
                            hits.append((mm.start(), n))
                    names = [n for _, n in sorted(hits)]
                    if names:
                        v["location"] = names[0]
                        v["city"] = " ou ".join(names) if len(names) <= 2 else "Plusieurs villes"
                except Exception:
                    continue
        finally:
            await page.close()
    return list(found.values())


BROWSER = {"brassring": fetch_brassring, "links": fetch_links, "intercept": fetch_intercept, "workday": fetch_workday_browser}

# ============================================================ main


async def run() -> int:
    cfg = yaml.safe_load(SOURCES_FILE.read_text(encoding="utf-8"))
    sources = cfg["sources"]
    only = set(sys.argv[1:])
    if only:
        sources = [s for s in sources if s["name"] in only]

    local_file = OFFERS_FILE.parent / LOCAL_FILE_NAME
    local_names = {s["name"] for s in sources if s.get("local")}
    all_local = [s["name"] for s in cfg["sources"] if s.get("local")]
    if LOCAL:
        sources = [s for s in sources if s.get("local")]
    else:
        # offres récupérées par le Mac (si elles ont moins de 36 h) : on ne retente pas ces sites depuis GitHub
        try:
            loc = json.loads(local_file.read_text(encoding="utf-8"))
        except Exception:
            loc = {}
        # chaque site lu par le Mac a sa propre heure de vérification : on garde ses offres tant qu'elle a moins de 36 h
        local_ok = {st["company"] for st in loc.get("status", []) if st.get("ok") and st.get("checked", loc.get("updated"))
                    and NOW - datetime.fromisoformat(st.get("checked") or loc["updated"]) < timedelta(hours=LOCAL_MAX_AGE_H)}
        sources = [s for s in sources if s["name"] not in local_ok]

    prev = json.loads(OFFERS_FILE.read_text(encoding="utf-8")) if OFFERS_FILE.exists() else {}
    old = {o["id"]: o for o in prev.get("offers", [])}
    niv_avant = {k: v.get("sales_level") for k, v in old.items()}  # classement au passage précédent
    NIV_AVANT.update(niv_avant)
    alias = {}  # identifiant stable -> identifiant déjà connu (on garde celui que tu as déjà vu, masqué, lu…)
    for o in sorted(old.values(), key=lambda o: (not o.get("missing"), o.get("first_seen") or "")):
        alias[offer_id(o["url"])] = o["id"]
    now = iso(NOW)
    results, status = {}, []
    if not LOCAL:
        for name in local_ok & local_names:
            results[name] = loc["results"].get(name, [])
            src_ = next((x for x in cfg["sources"] if x["name"] == name), {})
            if src_.get("dedupe"):  # relevé du Mac fait avant le tri des doublons (CIBC) : on trie aussi ici, sans toucher aux offres suivies
                garde = sans_doublon(src_, results[name])
                suivies = tracked_ids()
                en_trop = {o["id"] for o in results[name]} - {o["id"] for o in garde} - suivies
                results[name] = [o for o in results[name] if o["id"] not in en_trop]
                for i in en_trop:
                    old.pop(i, None)
            st = next(st for st in loc["status"] if st["company"] == name)
            status.append({**st, "via": "mac", "checked": st.get("checked") or loc["updated"]})

    t0 = time.monotonic()
    DEADLINE = 13 * 60  # au-delà, on saute les sociétés restantes pour toujours enregistrer le résultat

    user_back = []
    REPORTE = "reporté : Mac utilisé, réessai au prochain passage"

    prev_n = {}
    for o in old.values():
        if not o.get("missing"):
            prev_n[o["company"]] = prev_n.get(o["company"], 0) + 1

    async def handle(src, coro, limit=240, again=None):
        name = src["name"]
        t1 = time.monotonic()
        if user_back:
            coro.close()
            status.append({"company": name, "ok": False, "found": 0, "kept": 0, "error": REPORTE})
            return
        if t1 - t0 > DEADLINE:
            coro.close()
            status.append({"company": name, "ok": False, "found": 0, "kept": 0, "error": "temps dépassé, réessai au prochain passage"})
            print(f"[SAUTÉ]  {name}")
            return
        try:
            raw = await asyncio.wait_for(coro, timeout=limit)
            if user_back and src["type"] in BROWSER:
                raise RuntimeError(REPORTE)  # fenêtre fermée en pleine lecture : liste coupée, jamais enregistrée comme complète
            if again and prev_n.get(name, 0) >= 8 and len(raw) < 0.75 * prev_n[name] and not user_back:
                print(f"[RELU]   {name:28} {len(raw)} offres au lieu de {prev_n[name]} : deuxième lecture")
                try:
                    seen_u = {r["url"] for r in raw}
                    raw = list(raw) + [r for r in await asyncio.wait_for(again(), timeout=limit) if r["url"] not in seen_u]
                except Exception as e:
                    print(f"         deuxième lecture impossible : {str(e)[:80]}")
            kept = []
            for r in raw:
                title = clean(r["title"])
                if not title or not (is_internship(title, r.get("extra", ""), src.get("all_internships", False)) or is_event_title(title)
                                      or (src.get("intern_re") and re.search(src["intern_re"], title, re.I))):
                    continue
                if name == "Société Générale":
                    r["location"] = lieu_sg(title, r.get("location", ""))
                c = classify(title, r.get("extra", ""), r.get("location", ""))
                if r.get("city"):
                    c["city"] = r["city"]
                cid = offer_id(r["url"])
                ct = contract_type(src, r.get("extra", ""))
                if ct == "emploi" and not STAGE_TITLE_RE.search(title):
                    continue  # CDI, CDD… : pas un stage
                kept.append({"id": cid if cid in old else alias.get(cid, cid), "title": title, "url": r["url"],
                             "company": name, "structure": src["structure"], **({"ct": ct} if ct else {}),
                             "published": r.get("published") or find_date(r.get("extra", "")), **c,
                             **({"pub30": True} if r.get("pub30") else {}), **({"pub_rel": True} if r.get("pub_rel") else {})})
            results[name] = kept
            vide_ok = bool(src.get("allow_empty") or src.get("_zero"))
            st_ = {"company": name, "ok": len(raw) > 0 or vide_ok, "found": len(raw), "kept": len(kept)}
            if src.get("_zero") and not raw:
                st_["zero"] = True  # le site annonce lui-même 0 résultat
            if src.get("_partiel"):
                st_["partial"] = True  # liste incomplète : aucune offre n'est déclarée retirée sur cette base
                print(f"[PARTIEL] {name} : {len(raw)} offres lues, liste incomplète")
            if not raw and not vide_ok:
                st_["error"] = ("site fermé temporairement (en maintenance chez la société)" if src.get("_maint")
                                else "le site n'a renvoyé aucune offre (page vide, bloquée ou changée)")
            status.append(st_)
            print(f"[OK]     {name:28} {len(raw):4} offres, {len(kept):3} stages  ({time.monotonic()-t1:.0f}s)")
        except Exception as e:
            if src["type"] == "oracle_hcm" and getattr(e, "code", None) == 302:
                e = RuntimeError("site en panne chez la société (page « Unplanned Outage » d'Oracle)")
            err = "trop long" if isinstance(e, asyncio.TimeoutError) else (str(e) or type(e).__name__)[:200]
            if user_back:
                err = REPORTE
            status.append({"company": name, "ok": False, "found": 0, "kept": 0, "error": err})
            print(f"[ERREUR] {name:28} {err}  ({time.monotonic()-t1:.0f}s)")

    # 1) API en parallèle
    api_src = [s for s in sources if s["type"] in API and s["type"] not in BROWSER]
    await asyncio.gather(*(handle(s, asyncio.to_thread(API[s["type"]], s, cfg), limit=480 if s["name"] == "UniCredit" else 240, again=lambda s=s: asyncio.to_thread(API[s["type"]], s, cfg)) for s in api_src))

    # 2) sites à ouvrir dans un navigateur
    async def browser_chain(noms=None, headed=LOCAL and os.environ.get("MAC_HEADED") == "1"):
        br_src = [s for s in sources if s["type"] in BROWSER and (noms is None or s["name"] in noms)]
        if not FULL and not only:
            names = {s["name"] for s in br_src}
            status.extend({**st, "carried": True} for st in prev.get("status", []) if st["company"] in names)
            return
        if not br_src:
            return
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            # fenêtre placée hors de l'écran : rien de visible même quand elle est ouverte
            args = ["--window-size=420,320", "--window-position=-3000,-3000", "--disable-features=CalculateNativeWinOcclusion"]
            if LOCAL:  # sur le Mac : une vraie fenêtre Chrome, comme une visite normale
                try:
                    browser = await p.chromium.launch(channel="chrome", headless=not headed, args=args)
                except Exception:
                    browser = await p.chromium.launch(headless=not headed, args=args)
            else:
                browser = await p.chromium.launch()
            ctx = await browser.new_context(locale="fr-FR", viewport={"width": 1366, "height": 900})

            async def guard():
                """Dès que tu touches la souris ou le clavier, on ferme la fenêtre et on arrête : le reste attendra."""
                while True:
                    await asyncio.sleep(1.5)
                    if mac_idle() < 20:
                        user_back.append(1)
                        print("Mac utilisé : fenêtre fermée, la suite sans fenêtre.")
                        try:
                            await browser.close()
                        except Exception:
                            pass
                        return
            guard_task = asyncio.create_task(guard()) if headed else None

            async def chain(items):
                for s in items:
                    await handle(s, BROWSER[s["type"]](ctx, s, cfg), limit=600 if s.get("detail_city") or (s.get("pages") or 0) >= 25 else 300 if len(s.get("urls", [])) > 10 or s.get("pages") else 180,
                                 again=lambda s=s: BROWSER[s["type"]](ctx, s, cfg))
            # quatre files en parallèle (deux Workday, deux pour les autres sites) : passage ~2x plus court sur le Mac
            wd = [s for s in br_src if s["type"] == "workday"]
            ot = [s for s in br_src if s["type"] != "workday"]
            n = 2 if LOCAL else 1
            await asyncio.gather(*(chain(wd[i::n]) for i in range(n)), *(chain(ot[i::n]) for i in range(n)))
            if guard_task:
                guard_task.cancel()
            try:
                await browser.close()
            except Exception:
                pass

    await browser_chain()
    if LOCAL and user_back:  # tu es revenu pendant la lecture : les sites restants sont lus sans aucune fenêtre
        reste = {st["company"] for st in status if st.get("error") == REPORTE}
        status[:] = [st for st in status if st.get("error") != REPORTE]
        user_back.clear()
        await browser_chain(reste, headed=False)
    print(f"Durée totale : {time.monotonic()-t0:.0f}s")

    if LOCAL:
        for o in (o for v in results.values() for o in v):  # ce qu'on sait déjà de l'offre (date de début, sales…)
            p = old.get(o["id"]) or {}
            for k in ("date_tries", "date_src", "page_checked", "page_role", "page_start", "sales_checked", "sales_page",
                      "start_v", "start_src", "start_fail", "sales_fail", "detail_v", "lect_v", "duration", "dur_m", "langs", "page_city", "city_checked", "ai", "ai_v", "ai_err", "deadline", "dl_notified", "starts", "skills", "visa", "pub_fixed", "missions", "profil", "fav_dl_notified", "fav30_notified", "title_fr", "title_lang", "tr_v", "deadline_src", "dl_v", "fiche_v", "no_notif", "gone410", "alive_checked", "dur_est", "missions_fr", "profil_fr", "sec_tr", "desk_desc", "detail_err", "fail_retry", "rd", "ct"):
                if p.get(k) and not o.get(k):
                    o[k] = p[k]
        await enrich_dates([o for v in results.values() for o in v])
        await check_sales([o for v in results.values() for o in v])
        await refine_starts([o for v in results.values() for o in v])
        for v in results.values():
            fix_roles(v)
        # sites non lus ou refusés à ce passage : on garde le dernier relevé réussi (avec son heure)
        try:
            prev_loc = json.loads(local_file.read_text(encoding="utf-8"))
        except Exception:
            prev_loc = {}
        p_st = {st["company"]: st for st in prev_loc.get("status", [])}
        cur = {st["company"]: st for st in status}
        for st in status:
            if st.get("ok"):
                st["checked"] = iso(NOW)
        for name in all_local:
            c, p = cur.get(name), p_st.get(name)
            if c and c.get("ok"):
                continue
            if p and p.get("ok"):
                results[name] = prev_loc.get("results", {}).get(name, [])
                keep = {**p, "checked": p.get("checked") or prev_loc.get("updated")}
                if c:
                    keep["last_error"], keep["tried"] = c.get("error"), iso(NOW)
                if c:
                    status[status.index(c)] = keep
                else:
                    status.append(keep)
            elif not c and p:
                results[name] = prev_loc.get("results", {}).get(name, [])
                status.append(p)
        out = {"updated": iso(NOW), "results": results, "status": status}
        local_file.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        print(f"{sum(len(v) for v in results.values())} stages enregistrés dans {local_file.name}")
        return 0

    # cause d'échec : pour les sites lus par le Mac, son message (ex. « site protégé contre les robots ») est plus parlant
    mac_err = {st["company"]: st.get("error") for st in (loc.get("status", []) if not LOCAL else []) if st.get("error")}
    for st in status:
        if not st.get("ok") and st["company"] in mac_err:
            st["error"] = "Mac : " + mac_err[st["company"]] + (" · GitHub : " + st["error"] if st.get("error") else "")
    # 3) fusion avec l'historique
    offers, seen, new = [], set(), []
    known = {k: v for k, v in {**KNOWN_SEED, **(prev.get("known") or {})}.items() if v >= (NOW - timedelta(days=240)).isoformat()}
    ok_companies = {s["company"] for s in status if s["ok"] and not s.get("carried")}
    prev_count = {}
    for o in old.values():
        if not o.get("missing"):
            prev_count[o["company"]] = prev_count.get(o["company"], 0) + 1
    dropped, accepted = [], []
    prev_st = {p["company"]: p for p in prev.get("status", [])}
    for st in status:
        if st.get("partial"):
            ok_companies.discard(st["company"])
    for st in status:  # une source qui perd d'un coup plus de la moitié de ses offres : on garde les anciennes et on prévient (une seule fois)
        n_prev, n_now = prev_count.get(st["company"], 0), len(results.get(st["company"], []))
        if st["company"] in ok_companies and not st.get("zero") and ((n_prev >= 6 and n_now < 0.5 * n_prev) or (n_prev >= 8 and n_now < 0.75 * n_prev)):
            since = prev_st.get(st["company"], {}).get("drop_since")
            if since and since < (NOW - timedelta(hours=24)).isoformat():  # baisse confirmée depuis 24 h : c'est réel, on l'accepte
                accepted.append((st["company"], n_now, n_prev))
                continue
            ok_companies.discard(st["company"])
            st["drop"] = f"{n_now} offres au lieu de {n_prev}"
            st["drop_since"] = since or now
            if not since:
                dropped.append((st["company"], n_now, n_prev))
    if dropped:
        print("Chute brutale (anciennes offres gardées) : " + ", ".join(f"{c} {a}/{b}" for c, a, b in dropped))
    companies_known = {o["company"] for o in old.values()}
    for o in old.values():  # anciennes versions : date inventée = date de repérage
        if o.get("published") == o.get("first_seen") and "baseline" not in o:
            o["published"], o["baseline"] = None, True
    for name, items in results.items():
        for o in items:
            if o["id"] in seen:
                continue
            p = old.get(o["id"])
            if not p and alias.get(offer_id(o["url"])) in old:  # même offre, adresse un peu différente : on garde son identifiant
                o["id"] = alias[offer_id(o["url"])]
                p = old[o["id"]]
            seen.add(o["id"])
            back = known.get(o["id"]) if not p else None  # déjà connue, retirée puis remise en ligne : jamais « Nouveau »
            o["first_seen"] = p["first_seen"] if p else back or now
            if p and p.get("published") and (o.get("pub30") or o.get("pub_rel")):  # dates relatives (« Posted Today », « 30+ jours ») : la 1re date reste
                o["published"] = p["published"]
            o["published"] = o["published"] or (p or {}).get("published")
            if p:
                for k in ("date_tries", "date_src", "page_checked", "page_role", "page_start", "sales_checked", "sales_page", "start_v", "start_src", "start_fail", "sales_fail", "detail_v", "lect_v", "duration", "dur_m", "langs", "page_city", "city_checked", "ai", "ai_v", "ai_err", "deadline", "dl_notified", "starts", "skills", "visa", "pub_fixed", "missions", "profil", "fav_dl_notified", "fav30_notified", "title_fr", "title_lang", "tr_v", "deadline_src", "dl_v", "fiche_v", "no_notif", "gone410", "alive_checked", "dur_est", "missions_fr", "profil_fr", "sec_tr", "detail_err", "fail_retry", "rd", "ct"):
                    if p.get(k):
                        o[k] = p[k]
            # offre déjà en ligne au tout premier passage sur cette société : on ne connaît pas sa vraie date
            o["baseline"] = p.get("baseline", False) if p else (name not in companies_known)
            # liste lue plus largement qu'avant (Société Générale, 25/12) : les offres déjà en ligne ne sont pas des nouveautés
            lim = ELARGI.get(name)
            if not p and lim and now[:10] <= lim and (o.get("published") or "")[:10] < lim[:8] + "24":
                o["baseline"] = True
            o["missing"] = 0
            if not p and not o["baseline"] and not back:
                new.append(o)
            offers.append(o)
    gone = []
    # doublons d'une même offre (adresse « ?page=12 » puis « ?page=13 ») : une seule fiche, avec la 1re date de repérage
    grp = {}
    for o in list(old.values()):
        grp.setdefault(offer_id(o["url"]), []).append(o)
    for g in grp.values():
        if len(g) < 2:
            continue
        g.sort(key=lambda o: (o["id"] not in seen, o.get("missing") or 0))
        keep = g[0]
        fs = min(x.get("first_seen") or "9" for x in g)
        pubs = [x.get("published") for x in g if x.get("published")]
        cur = next((x for x in offers if x["id"] == keep["id"]), keep)
        cur["first_seen"] = fs
        if pubs and not cur.get("pub_fixed"):
            cur["published"] = min(pubs)
        cur["baseline"] = any(x.get("baseline") for x in g) or cur.get("baseline", False)
        for x in g[1:]:
            seen.add(x["id"])  # l'ancien doublon disparaît sans être compté comme « offre retirée »
            old.pop(x["id"], None)
        new[:] = [x for x in new if x["id"] != keep["id"] or fs >= (x.get("first_seen") or "")]
    # Sites lus par le Mac : un même relevé du Mac ne compte qu'une fois (sinon chaque passage GitHub ajoutait une absence),
    # et avant de déclarer une offre « plus en ligne », on ouvre sa page pour vérifier qu'elle a vraiment disparu.
    src_chk = {st["company"]: st.get("checked") for st in status if st.get("via") == "mac"}
    cands = [o for oid, o in old.items() if oid not in seen and o["company"] in ok_companies and not (only and o["company"] not in only)
             and o.get("missing", 0) + 1 == 2 and not (src_chk.get(o["company"]) and o.get("miss_chk") == src_chk.get(o["company"]))]
    sem_ = asyncio.Semaphore(16)

    async def _alive(o):
        async with sem_:
            try:
                return await asyncio.wait_for(asyncio.to_thread(still_online, o), 20)
            except Exception:
                return False
    alive = dict(zip([o["id"] for o in cands[:60]], await asyncio.gather(*(_alive(o) for o in cands[:60]))))
    for oid, o in list(old.items()):
        if oid in seen or (only and o["company"] not in only):
            if oid not in seen:
                offers.append(o)
            continue
        if o["company"] in ok_companies:
            ck = src_chk.get(o["company"])
            if ck and o.get("miss_chk") == ck:  # relevé du Mac déjà compté
                offers.append(o)
                continue
            if ck:
                o["miss_chk"] = ck
            o["missing"] = o.get("missing", 0) + 1
            if o["missing"] == 2 and alive.get(o["id"]):  # absente de la liste mais la page de l'offre marche : on la garde
                o["missing"] = 1
                o["alive_checked"] = now
            o.setdefault("gone_since", now)
            if o["missing"] == 2:  # absente deux passages de suite : on considère qu'elle a été retirée
                gone.append(o)
                start = o.get("published") or (None if o.get("baseline") else o.get("first_seen"))
                if start:
                    try:
                        d = (datetime.fromisoformat(o["gone_since"]) - datetime.fromisoformat(start)).days
                        if 0 <= d <= 365:
                            LIFE.setdefault(o["company"], []).append(d)
                    except Exception:
                        pass
            if o["missing"] >= MISSING_RUNS_BEFORE_REMOVAL:
                known[oid] = o.get("first_seen") or now
                continue
        offers.append(o)
    await enrich_dates(offers)
    await check_sales(offers, first=new)
    await refine_starts(offers)
    fix_roles(offers)
    await ai_enrich(offers, new)
    await asyncio.to_thread(translate_titles, offers, new)
    for o in offers:  # missions / profil : seulement des tâches et critères fiables
        for k in ("missions", "profil"):
            if o.get(k):
                c = clean_section(o[k]) or (o[k] if (o.get("company") in FICHE_SOC and len(o[k]) == 1 and k == "missions") or o.get("company") == "BBVA" else None)
                if c:
                    if c != o[k]:
                        o.pop(k + "_fr", None)  # texte nettoyé : l'ancienne traduction ne correspond plus
                    o[k] = c
                else:
                    o.pop(k, None); o.pop(k + "_fr", None)
    await asyncio.to_thread(translate_sections, offers)
    for o in offers:
        for k in ("missions", "profil"):
            if o.get(k + "_fr") and len(o[k + "_fr"]) != len(o.get(k) or []):
                o.pop(k + "_fr", None)
    for o in offers:  # glossaire appliqué partout, y compris aux textes déjà traduits
        if o.get("title_fr"):
            o["title_fr"] = fix_fr(o["title_fr"], cap=True)
            if o["title_fr"].lower() == strip_gender(o.get("title", "")).lower():
                o.pop("title_fr", None)
        for k in ("missions_fr", "profil_fr"):
            if o.get(k):
                o[k] = [fix_fr(x) for x in o[k]]
        v = VERIFIED.get(o.get("id")) or next((v for key, v in VERIFIED.items() if key.startswith("http") and o.get("url", "").startswith(key)), None)
        if v:  # relu à la main dans l'annonce (23 déc. 2026)
            if "start" in v:
                o.pop("start_p", None); o.pop("start_m", None)
            for k2, val in v.items():
                o[k2] = val
    fixes = user_alerts().get("fixes") or {}
    for o in offers:
        confirm_stage(o)
        a = o.get("ai") or {}
        if a.get("sales"):
            o["role"] = "Sales"
        o["zone"] = zone_of(o)
        if o.get("company") in NO_PUB_DATE:
            o["published"] = None if o.get("baseline") else o.get("first_seen")
        if o.get("company") == "UBS" and o.get("city") not in ZONE_OF and o.get("city") not in ("Non précisée", "Plusieurs villes") and \
                (re.fullmatch(r"(?i)united states|usa|switzerland|suisse|france|germany|united kingdom|uk|india|china|japan|brazil|poland|"
                              r"philippines|singapore|hong kong|australia|canada|mexico|spain|italy|luxembourg|monaco|netherlands|"
                              r"[a-z ]+ (?:risk|compliance|research|client advisory|information technology|technology|operations)", o["city"] or "")
                 or re.search(r"(?i)\b(risk|compliance|research|criterion|advisory|technology|operations|controlling|audit|treasury)\b", o["city"] or "")):
            o["city"] = "Non précisée"  # UBS met souvent un pays ou un métier à la place de la ville
        if o.get("company") == "UniCredit" and "/AT-EXT-" in o["url"] and o.get("city") in ("Working Student", "Non précisée", "", None):
            o["city"] = "Vienne"  # UniCredit Bank Austria (annonces relues le 28/12)
        if o.get("city") in VILLES_A_CORRIGER:
            o["city"] = VILLES_A_CORRIGER[o["city"]]
        garde_ville(o, old.get(o["id"]))
        if o.get("zone") == "Non précisée":
            o["zone"] = zone_of(o)
            av = old.get(o["id"]) or {}
            if o["zone"] == "Non précisée" and av.get("zone") and av.get("city") == o.get("city"):  # une zone connue ne se perd pas non plus
                o["zone"] = av["zone"]
        if is_true_sales(o.get("title", "")) and o.get("role") in (None, "", "Autre", "Recherche", "Structuration", "Trading", "Gestion d'actifs", "Banque privée / Wealth", "Marchés de capitaux"):
            o["role"] = "Sales" if not re.search(r"trad", o.get("title", ""), re.I) else "Sales & Trading"
            o["front_office"], o["metier"] = True, "Front office"
        if "&" in o.get("title", "") or o.get("title", "").lower().startswith("job posting title"):
            o["title"] = clean(o["title"])
        ty = [int(y) for y in re.findall(r"\b(20[2-3]\d)\b", o.get("title", ""))]
        # début très lointain sans l'année dans le titre (ex. « Summer Student » → nov. 2028) : date non fiable
        if o.get("start") and o["start"] != "asap" and int(o["start"][:4]) > NOW.year + 1 and str(o["start"][:4]) not in o.get("title", ""):
            o["start_doubt"] = o["start"]
            o["start"] = ""
            o.pop("page_start", None); o.pop("start_p", None); o.pop("start_m", None)
            o["starts"] = [x for x in (o.get("starts") or []) if x == "asap" or int(x[:4]) <= NOW.year + 1] or None
        # programme d'une année passée (ex. « 2026 | … » en décembre 2026) : fermé, on ne l'affiche plus
        cur_m = NOW.strftime("%Y-%m")
        fut = [x for x in start_months(o) if (x == "asap" or x >= cur_m)]
        o["past_prog"] = bool(ty) and not fut and (max(ty) < NOW.year or (max(ty) == NOW.year and NOW.month >= 9))
        if not o["past_prog"]:
            o.pop("past_prog")
        if ty and o.get("start") and o["start"] != "asap":  # début après l'année du titre : souvent la date de diplôme ou d'embauche
            lim = str(max(ty))
            keep = [x for x in (o.get("starts") or [o["start"]]) if x == "asap" or x[:4] <= lim]
            if o["start"][:4] > lim:
                o["start_doubt"] = o["start"]
                o["start"] = keep[0] if keep else ""
                o.pop("page_start", None); o.pop("start_p", None); o.pop("start_m", None)
            if o.get("starts"):
                if len(keep) >= 2:
                    o["starts"] = keep
                else:
                    o.pop("starts", None)
        lvl = sales_level(o)
        o["sales_level"] = lvl
        if lvl == "sales":
            o["role"] = "Sales & Trading" if re.search(r"trad", o.get("title", ""), re.I) else "Sales"
            o["front_office"], o["metier"] = True, "Front office"
        elif lvl == "probable":
            o["role"] = "Sales probable"
            o["front_office"], o["metier"] = True, "Front office"
        elif o.get("role") in ("Sales", "Sales & Trading", "Sales probable"):
            o["role"] = fallback_role(o.get("title", ""))
        o["desks"] = find_desks(" ".join([o.get("title", ""), o.get("division") or ""])) or \
            (o.get("desk_desc") if o.get("role") in MARKET_ROLES and not IB_TITLE_RE.search(o.get("title", "")) else None) or []
        # banque de détail et back-office ne sont pas du front office (ex. SG « Conseiller clientèle particulier », « Transfer Agent »)
        never_ = NEVER_FO_RE.search(o.get("title", ""))  # AML, KYC, conformité, RH : jamais du front office, même avec « sales » dans le titre
        if o.get("company") in ("RBC", "TD", "BMO", "Scotiabank", "CIBC") and CA_RETAIL_RE.search(o.get("title", "")):
            o["front_office"], o["metier"], o["excluded"] = False, "Banque de détail", "réseau d'agences / PME (banque de détail canadienne)"
            if o.get("role") in FO_ROLES or o.get("role") in ("Sales", "Sales & Trading", "Sales probable"):
                o["role"] = "Autre"
            o.pop("sales_level", None)
        elif never_ or (NOT_FO_RE.search(o.get("title", "")) and lvl != "sales" and not re.search(r"(?i)entreprises|corporate|institutionn", o.get("title", ""))):
            o["front_office"] = False
            o["metier"] = ("Conformité / RH / Audit" if never_ else "Banque de détail" if RETAIL_RE.search(o.get("title", "")) else "Middle / Back office")
            if o.get("role") in FO_ROLES:
                o["role"] = "Autre"
            o.pop("sales_level", None)
            o["excluded"] = o["metier"]
        else:
            o.pop("excluded", None)
        regles_titre(o)
        role_page(o)
        classement_relu(o)
        fiche_goldman(o)
        marque_pas_stage(o)
        if o.get("pas_stage") and o.get("contrat_lu"):
            o.pop("unconf", None)
        apply_user_fix(o, fixes.get(o["id"]))
        if o["id"] in niv_avant and o.get("sales_level") and niv_avant[o["id"]] != o["sales_level"]:
            o["no_notif"] = 1  # offre déjà connue, seulement reclassée : jamais de notif
        if o["id"] in old and old[o["id"]].get("role") != o.get("role") and (o.get("first_seen") or "") < iso(NOW - timedelta(hours=6)):
            o["no_notif"] = 1  # offre connue dont le métier vient d'être corrigé : pas de notif non plus pour les alertes par métier
        if is_event_title(o.get("title", "")):
            o["is_event"] = True  # journée découverte, webinaire… : montré dans l'onglet Événements, pas dans les offres
        else:
            o.pop("is_event", None)
        if o.get("published") and o.get("first_seen") and o["published"] > o["first_seen"] and not o.get("baseline"):
            o["published"] = o["first_seen"]  # une offre ne peut pas être publiée après qu'on l'a repérée
    nettoie_fiches(offers)
    marque_fermees_et_copies(offers)
    offers.sort(key=lambda o: o.get("published") or "", reverse=True)

    if only:
        status += [s for s in prev.get("status", []) if s["company"] not in only]
    meta = {s["name"]: {"structure": s["structure"], "domain": s.get("domain", ""), "careers": s.get("careers", ""),
                        "region": s.get("region", "")}
            for s in cfg["sources"]}
    for s in status:
        s.update(meta.get(s["company"], {}))
    status.sort(key=lambda s: s["company"])
    newly_broken = track_health(status, prev.get("status", []), now)
    prev_life = {p["company"]: p.get("life", []) for p in prev.get("status", [])}
    for s in status:  # durée de vie des offres de chaque société (en jours), 40 dernières valeurs
        life = (prev_life.get(s["company"], []) + LIFE.get(s["company"], []))[-40:]
        if life:
            s["life"] = life
    try:
        mac_updated = json.loads(local_file.read_text(encoding="utf-8")).get("updated")
    except Exception:
        mac_updated = None
    if old:
        notify_deadlines(offers)  # avant l'enregistrement, pour ne prévenir qu'une fois
        notify_favs(offers)
    OFFERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    OFFERS_FILE.write_text(json.dumps({"updated": now, "mac_updated": mac_updated, "status": status, "direct": cfg.get("direct", []), "known": known, "offers": offers},
                                      ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    try:
        write_home(offers, status)
    except Exception as e:
        print(f"Aperçu de l'entrée : {e}")
    print(f"\n{len(offers)} offres, dont {sum(bool(o.get('front_office')) for o in offers)} front office, {len(new)} nouvelles.")
    if old:
        notify_journal(offers)
        try:
            notify_guests(offers)
        except Exception as e:
            print(f"Invités : {type(e).__name__}")
        notify_gone(gone)
        notify_broken(newly_broken)
        notify_drops(dropped, accepted)
        check_witnesses(offers)
    return 0


# --- lecture des offres par une IA (GitHub Models, gratuit avec le jeton du dépôt) ------------------------------
AI_URL = "https://models.github.ai/inference/chat/completions"
AI_MODEL = os.environ.get("AI_MODEL", "openai/gpt-4.1-mini")
AI_VERSION = 1
AI_BATCH = 6
AI_REQ_PER_RUN = 60 if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch" else (12 if FULL else 3)
PROFILE = os.environ.get("STAGE_PROFILE", "").strip()  # ton profil : secret GitHub, jamais écrit dans le dépôt public
AI_SYSTEM = ("Tu analyses des offres de stage en finance pour un étudiant. Pour CHAQUE offre, réponds en JSON strict. "
             "« sales » = true seulement si le poste est réellement un poste de vente / relation client en salle des marchés ou "
             "en distribution de produits financiers (sales, assistant sales, sales-trader, sales produits structurés, coverage "
             "investisseurs) ; false pour trading pur, structuration, quant, recherche, risque, opérations, M&A, banque privée, etc. "
             "Champs : id, sales (bool), poste (5 mots max, en français), desk (ex. FX, Taux, Crédit, Actions, Dérivés actions, "
             "Matières premières, Multi-actifs, Gestion d'actifs, ou « - »), clients (Institutionnels, Corporates, Particuliers, "
             "Interne, ou « - »), niveau (ex. « Bac+5, césure ou fin d'études »), resume (une phrase de 25 mots max, en français), "
             + ("atouts (2 ou 3 points concrets du profil de l'étudiant à mettre en avant pour CE poste, 12 mots max chacun), " if PROFILE else "atouts ([]), ") +
             "mots_cles (3 à 5 mots-clés de l'annonce à reprendre dans la lettre), deadline (date limite de candidature AAAA-MM-JJ "
             "si l'annonce en donne une, sinon null). " + ("Profil de l'étudiant : " + PROFILE if PROFILE else "") +
             " Réponds uniquement : {\"offres\": [ ... ]}.")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_NO_REDIRECT = urllib.request.build_opener(_NoRedirect)


def ai_call(messages, max_tokens=2500):
    tok = os.environ.get("GITHUB_TOKEN")
    if not tok:
        raise RuntimeError("pas de jeton")
    body = json.dumps({"model": AI_MODEL, "messages": messages, "temperature": 0.1, "max_tokens": max_tokens,
                       "response_format": {"type": "json_object"}}).encode()
    hdr = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json",
           "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
           "User-Agent": "stage-tracker/1.0 (+github-actions)"}
    url = AI_URL
    for _ in range(4):  # l'API peut rediriger : on renvoie la requête POST complète (urllib la transformerait en GET vide)
        try:
            with _NO_REDIRECT.open(urllib.request.Request(url, data=body, method="POST", headers=hdr), timeout=90) as r:
                raw = r.read().decode("utf-8", "replace")
                info = f"{r.status} {r.headers.get('Content-Type', '')}"
            break
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location")
            if e.code in (301, 302, 303, 307, 308) and loc:
                url = urllib.parse.urljoin(url, loc)
                continue
            raise
    try:
        d = json.loads(raw)
        txt = d["choices"][0]["message"].get("content") or ""
    except Exception:
        raise RuntimeError(f"réponse illisible ({info}, {url}) : " + raw[:150].replace("\n", " "))
    m = re.search(r"\{.*\}", txt, re.S)  # tolère ```json … ``` autour de la réponse
    if not m:
        raise RuntimeError("pas de JSON : " + (txt[:120] or str(d)[:150]).replace("\n", " "))
    return json.loads(m.group(0))


async def ai_enrich(offers, new=()):
    """Fiche IA pour chaque offre (une fois) : vrai poste, desk, clients, niveau, résumé, atouts à mettre en avant, date limite."""
    if not os.environ.get("AI_API_KEY"):  # GitHub Models a fermé le 30/07/2026 : il faut une autre clé d'IA (secret AI_API_KEY)
        print("IA : pas de clé d'IA configurée, étape sautée")
        return
    tracked = tracked_ids()
    newids = {id(o) for o in new}
    todo = [o for o in offers if not o.get("missing") and o.get("ai_v", 0) < AI_VERSION and o.get("ai_err", 0) < 2]
    todo.sort(key=lambda o: (id(o) not in newids, o["id"] not in tracked, not is_sales_offer(o),
                             not o.get("front_office"), o.get("first_seen", "")))
    todo = todo[:AI_REQ_PER_RUN * AI_BATCH]
    if not todo:
        return
    sem = asyncio.Semaphore(16)

    async def text(o):
        async with sem:
            try:
                desc, _ = await asyncio.wait_for(asyncio.to_thread(detail_text, o), 25)
            except Exception:
                desc = ""
            return (desc or "")[:2600]
    texts = await asyncio.gather(*(text(o) for o in todo))
    done = calls = 0
    for i in range(0, len(todo), AI_BATCH):
        chunk = list(zip(todo[i:i + AI_BATCH], texts[i:i + AI_BATCH]))
        payload = "\n\n".join(f"### id={o['id']}\nSociété : {o['company']}\nIntitulé : {o['title']}\nLieu : {o.get('city', '')}\n"
                              f"Annonce : {t or '(texte indisponible : se baser sur l intitulé)'}" for o, t in chunk)
        try:
            res = await asyncio.to_thread(ai_call, [{"role": "system", "content": AI_SYSTEM}, {"role": "user", "content": payload}])
            calls += 1
        except urllib.error.HTTPError as e:
            print(f"IA : arrêt ({e.code}) après {calls} appels")
            break
        except Exception as e:
            print(f"IA : erreur {str(e)[:200]}")
            for o, _ in chunk:
                o["ai_err"] = o.get("ai_err", 0) + 1
            continue
        got = {str(r.get("id")): r for r in (res.get("offres") or []) if isinstance(r, dict)}
        for o, _ in chunk:
            r = got.get(o["id"])
            if not r:
                o["ai_err"] = o.get("ai_err", 0) + 1
                continue
            o["ai"] = {k: r.get(k) for k in ("sales", "poste", "desk", "clients", "niveau", "resume", "atouts", "mots_cles")}
            o["ai"]["sales"] = bool(r.get("sales"))
            dl = str(r.get("deadline") or "")
            if re.fullmatch(r"20\d\d-\d\d-\d\d", dl):
                o["deadline"] = dl
            o["ai_v"] = AI_VERSION
            done += 1
    print(f"IA : {done} offres lues en {calls} appels")


DEADLINE_RE = re.compile(r"(?:date limite(?: de candidature)?|deadline|closing date|apply by|application deadline|candidatures? (?:jusqu'au|avant le)|"
                         r"bewerbungsschluss|scadenza)\D{0,25}?(\d{1,2})[/.-](\d{1,2})[/.-](20\d\d)", re.I)


_DL_KW = (r"(?:application deadline|deadline(?: for applications)?|closing date|apply by|applications? (?:close|closes|will close)(?: on)?|"
          r"date limite(?: de (?:candidature|dépôt))?|candidatures? (?:jusqu.au|avant le|ouvertes jusqu.au)|clôture des candidatures|"
          r"bewerbungsfrist|bewerbungsschluss|bewerbungen bis|scadenza|fecha l[íi]mite|plazo)")
_MONTHS_RX = "|".join(sorted(START_MONTHS, key=len, reverse=True))
DEADLINE_TXT_RE = re.compile(_DL_KW + r"\W{0,25}?(?:le |on |the |am |il |el )?(?:\w+day,? )?(\d{1,2})(?:st|nd|rd|th|er|\.)?\s+(" + _MONTHS_RX + r")\.?,?\s+(20\d\d)", re.I)
DEADLINE_TXT2_RE = re.compile(_DL_KW + r"\W{0,25}?(?:on |the )?(?:\w+day,? )?(" + _MONTHS_RX + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)", re.I)


META_DL_RE = re.compile(r'<meta name="description" content="[^"]*?Application Deadline:\s*(\d{1,2})/(\d{1,2})/((?:20)?\d\d),?\s*(\d{1,2}:\d\d\s*(?:[AP]M)?)', re.I)


def deadline_meta(html):
    """Date limite cachée dans l'en-tête de la page (plateforme tal.net : Nomura, Evercore, Moelis…), jamais affichée au candidat.
    « 07/01/2027, 23:55 » = jour/mois ; « 1/29/27, 9:00 AM » = format américain, mois/jour."""
    m = META_DL_RE.search(html or "")
    if not m:
        return None
    a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    us = bool(re.search(r"(?i)[ap]m", m.group(4)))
    try:
        return datetime(y if y > 99 else 2000 + y, a if us else b, b if us else a).strftime("%Y-%m-%d")
    except ValueError:
        return None


def find_deadline(desc, full, html):
    """Date limite écrite dans l'annonce (chiffres ou en toutes lettres), sinon « validThrough » des données de la page
    quand elle est plausible (entre aujourd'hui et 5 mois). Renvoie (AAAA-MM-JJ, source) ou None."""
    d = deadline_meta(html)
    if d:
        return d, "annonce"
    for txt in (desc, full):
        if not txt:
            continue
        try:
            m = DEADLINE_RE.search(txt)
            if m:
                return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1))).strftime("%Y-%m-%d"), "annonce"
            m = DEADLINE_TXT_RE.search(txt)
            if m:
                return datetime(int(m.group(3)), START_MONTHS[m.group(2).lower()], int(m.group(1))).strftime("%Y-%m-%d"), "annonce"
            m = DEADLINE_TXT2_RE.search(txt)
            if m:
                return datetime(int(m.group(3)), START_MONTHS[m.group(1).lower()], int(m.group(2))).strftime("%Y-%m-%d"), "annonce"
        except (ValueError, KeyError):
            pass
    m = re.search(r'"validThrough"\s*:\s*"(20\d\d-\d\d-\d\d)', html or "")
    if m:
        try:
            d = datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc)
            if NOW <= d <= NOW + timedelta(days=150):
                return m.group(1), "site"
        except ValueError:
            pass
    return None


def notify_deadlines(offers):
    """Offre suivie dont la date limite approche (3 jours) : une notification, une seule fois."""
    ids = tracked_ids() - set(user_alerts().get("fav_open") or [])  # favoris non postulés : voir notify_favs
    n = 0
    for o in offers:
        dl = o.get("deadline")
        if not dl or o["id"] not in ids or o.get("dl_notified") or o.get("missing"):
            continue
        try:
            days = (datetime.fromisoformat(dl).replace(tzinfo=timezone.utc) - NOW).days
        except Exception:
            continue
        if 0 <= days <= 3:
            ntfy(f"Date limite dans {days} j : {o['title']}", f"{o['company']} · {o.get('city') or ''}\nCandidatures jusqu'au "
                 f"{datetime.fromisoformat(dl).strftime('%d/%m/%Y')}.", click=o["url"], tags="hourglass")
            o["dl_notified"] = iso(NOW)
            n += 1
    print(f"Rappels de date limite : {n}")


def mac_idle():
    """Secondes depuis la dernière action souris/clavier sur le Mac (très grand nombre si inconnu)."""
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True, timeout=5).stdout
        return int(out.split('"HIDIdleTime" = ')[1].split()[0]) / 1e9
    except Exception:
        return 1e9


BROKEN_AFTER_H = 48


def track_health(status, prev_status, now):
    """Pour chaque société : dernière fois qu'elle a remonté des offres (last_ok) et depuis quand elle n'en remonte
    plus (ko_since). Au-delà de 48 h sans rien, la société est « en panne » (bandeau sur le site + une notification).
    Les sites fermés temporairement (maintenance, campagne close) ne comptent pas."""
    before = {p["company"]: p for p in prev_status}
    newly = []
    for s in status:
        p = before.get(s["company"], {})
        for k in ("last_ok", "ko_since", "broken_notified"):
            if p.get(k) and not s.get(k):
                s[k] = p[k]
        if s.get("carried"):
            continue
        if s.get("ok") and (s.get("found", 0) > 0 or not s.get("error")):  # lue sans erreur, même sans aucune offre (Capza)
            s["last_ok"] = s.get("checked") or now
            s.pop("ko_since", None)
            s.pop("broken_notified", None)
        else:
            s.setdefault("ko_since", now)
        ref = s.get("ko_since")
        down_h = (NOW - datetime.fromisoformat(ref)).total_seconds() / 3600 if ref else 0
        s["broken"] = bool(ref) and down_h >= BROKEN_AFTER_H and not re.search(r"fermé temporairement|fermé par la société|en panne chez la société", s.get("error") or "")
        if s["broken"] and not s.get("broken_notified"):
            s["broken_notified"] = now
            newly.append(s)
    return newly


SITE_URL = os.environ.get("SITE_URL", "")  # adresse du site perso, gardée en secret GitHub


def ntfy(title, body, click=None, tags="warning"):
    click = click or SITE_URL
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        return
    req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=body.encode(), method="POST",
                                 headers={"Title": ntfy_title(title),
                                          "Tags": tags, **({"Click": click} if click else {}), **quiet_headers()})
    try:
        urllib.request.urlopen(req, timeout=20)
    except Exception as e:
        print(f"ntfy : {e}")


# --- titres traduits en français (MyMemory : gratuit, sans clé) ----------------------------------------------
TR_VERSION = 4  # 2 : glossaire fixe ; 3 : titres anglais / français non traduits
TR_PER_RUN = 160
TITLE_LANG_RX = [("de", r"praktik|werkstud|\bim bereich\b|\bfür\b|\bund\b|abschluss|studierende|wirtschaft|bereich|mitarbeit"),
                 ("es", r"becari|prácticas|practicas|\bpara\b|\bbecas?\b|\bdel área\b|\bgestión\b|españa"),
                 ("it", r"tirocin|stagista|stage curriculare|\bper il\b|\bdella\b|\bnell'|\bdi supporto\b|gestione"),
                 ("nl", r"\bstagiair\b|\(m/v\)|\bafstudeer|\bmeewerk|\bvoor\b|\bmet\b|\bbij\b"),
                 ("pt", r"estágio|estagi[aá]ri|\bpara o\b|\bda área\b|\bgestão\b"), ("pl", r"praktyk|staż|stażyst")]
GENDER_RE = re.compile(r"\s*[\(\[]\s*(?:[mwfdhvx]\s*/\s*){1,3}[mwfdhvx]\s*[\)\]]|\s*[\(\[]\s*(?:all genders?|gn|d/f/m|div\.?)\s*[\)\]]|"
                       r"\s*[-–]?\s*\b(?:m/w/d|w/m/d|m/f/d|h/f|f/h)\b|\s*\(all genders\)", re.I)
# Glossaire fixe : toujours traduit de la même façon (titres, missions, profil)
GLOSSARY = {"Equity Derivatives": "produits dérivés actions", "Derivatives": "produits dérivés", "Derivate": "produits dérivés",
            "Wholesale Banking": "banque de financement et d'investissement", "Werkstudentin": "job étudiant", "Werkstudent": "job étudiant",
            "Werkstudierende": "job étudiant", "Working Student": "job étudiant", "Becaria": "stage", "Becario": "stage", "Becas": "stages",
            "Beca": "stage", "Internship": "stage", "Interns": "stagiaires", "Intern": "stagiaire", "Praktikantin": "stagiaire",
            "Praktikant": "stagiaire", "Praktikum": "stage", "Stagiair": "stagiaire",
            "Transaction Services": "Transaction Services", "Transaction Service": "Transaction Services"}
# anciennes traductions à remplacer partout (titres, missions, profil déjà traduits)
FR_FIX = [(r"(?i)\b[ée]tudiant(?:\(e\)|e)?s (?:salari[ée]e?s|employ[ée]e?s|travailleu(?:r|se)s|en alternance|travaillant)(?!\w)", "jobs étudiants"),
          (r"(?i)\b[ée]tudiant(?:\(e\)|e)?(?:/[ée]tudiante)? (?:salari[ée]e?(?:\(e\))?|employ[ée]e?(?:\(e\))?|travailleu(?:r|se)(?:\(-?se\))?|en alternance|travaillant)(?!\w)", "job étudiant"),
          (r"(?i)\bservices? de transactions?\b", "Transaction Services"),
          (r"(?i)\bjobs étudiants, stagiaires\b", "Jobs étudiants, stages"),
          (r"(?i)\bbanque de gros\b|\bbanque en gros\b|\bservices bancaires de gros\b|\bbanque de d[ée]tail en gros\b", "banque de financement et d'investissement"),
          (r"(?i)(?<!produits )(?<!instruments )(?<!contrats )\bd[ée]riv[ée]s\b", "produits dérivés"),
          (r"(?i)\bd[ée]veloppement interne\b", "stagiaire développement"), (r"(?i)\bbourse\b(?= (?:de |en |d'))", "stage")]


VERIFIED = {
    # relu le 29/12 : « in the twelve months ending June 2025 » parlait des ventes de l'équipe, pas du stage
    "https://hl.wd1.myworkdayjobs.com/en-US/Campus/job/New-York-NY-USA/XMLNAME-2028-Summer-Financial-Analyst---Capital-Solutions": {"duration": "", "dur_m": None},
    # relu le 29/12 : « able to start as soon as possible » (mai 2026 n'était qu'un exemple de lettre)
    "https://www.werkenbijabnamro.nl/en/vacancy/8582/": {"start": "asap", "starts": ["asap"], "start_src": "page"},
    "https://job-boards.greenhouse.io/galaxydigitalservices/jobs/6242350004": {"start": "2027-06", "starts": ["2027-06"], "duration": "9 sem.", "dur_m": 2.1,
        "start_src": "page", "start_note": "Programme du 7 juin au 6 août 2027 (annonce)"},
    "https://jobs.commerzbank.com/index.php?ac=jobad&id=63456": {"start": "2027-04", "starts": ["2027-04"], "start_src": "page",
        "contrat_lu": "CDI", "start_note": "Poste de trainee en CDI, premier jour le 1er avril 2027 (annonce) : pas un stage"},
    "https://jobs.commerzbank.com/index.php?ac=jobad&id=63258": {"start": "2027-02", "starts": ["2027-02"], "start_src": "page", "contrat_lu": "CDI",
        "start_note": "Poste de trainee en CDI à partir du 1er février 2027 (annonce) : pas un stage"},
    # dates et dates limites des offres sales relues le 28/12 (rien n'est rempli quand l'annonce ne le dit pas)
    "https://ekbq.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_2/job/2610": {"start": "asap", "starts": ["asap"], "start_src": "title"},
    "https://db.recsolu.com/external/requisitions/peMNnhnvhIBj-AzUqy2KPQ": {"duration": "10 sem.", "dur_m": 2.3, "deadline": "2026-12-28",
        "start_note": "Programme 2028 de 10 semaines, mois non précisé (annonce)"},
    "https://mufgub.wd3.myworkdayjobs.com/en-US/MUFG-Careers/job/Seoul-Branch---Grand-Central-Bldg/Global-Markets-Department---Global-Corporate-Sales-team-Intern": {"duration": "6-12 mois", "dur_m": 12.0},
    "https://nomuracampus.tal.net/vx/lang-en-GB/mobile-0/appcentre-1/brand-4/candidate/so/pm/1/pl/1/opp/1587-": {
        "start_note": "Dates à proposer dans ta candidature (annonce)"},
    "https://group.bnpparibas/emploi-carriere/offre-emploi/2027-apac-long-internship-programme-global-markets-": {"start_note": "Début selon les besoins de l'équipe (annonce)"},
    "https://search.jobs.barclays/job/london/sales-trading-and-structuring-off-cycle-internship-programme-2027": {"start_note": "Mois de début non indiqué dans l'annonce"},
    "https://search.jobs.barclays/job/dubai/sales-trading-and-structuring-off-cycle-internship-programme-2027": {"start_note": "Mois de début non indiqué dans l'annonce"},
    "https://search.jobs.barclays/job/frankfurt-am-main/sales-trading-and-structuring-off-cycle-internship-programme-2027": {"start_note": "Mois de début non indiqué dans l'annonce"},
    "https://morganstanley.tal.net/vx/candidate/so/pm/1/pl/1/opp/21623": {"start_note": "Mois de début non indiqué ; ouvert aux diplômés récents et aux diplômés 2027 (annonce)"},
    "https://jefferies.tal.net/vx/mobile-0/appcentre-ext/brand-4/candidate/so/pm/1/pl/2/opp/2061": {"gone410": 1},  # « closed to applications »
    "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/210813506": {"start": "2027-03", "starts": ["2027-03"], "start_src": "page",
        "duration": "12-24 mois", "dur_m": 24.0, "start_note": "Job étudiant à temps partiel dès mars 2027, pendant un ou deux ans (annonce)"},
    "https://recrutement.altays-progiciels.com/oddo/fr/offres/intern-product-development-client-solutions-mwd-2903058": {"duration": "6 mois", "dur_m": 6.0,
        "start_note": "Date de début non indiquée dans l'annonce (durée : 6 mois)"},
    "https://ing.wd3.myworkdayjobs.com/en-US/ICSGBLCOR/job/Frankfurt/Praktikant-Transaction-Service-Sales": {"duration": "6 mois", "dur_m": 6.0,
        "start_note": "Début au choix : l'annonce demande d'indiquer la période dans la lettre"},
    "https://db.wd3.myworkdayjobs.com/en-US/DBWebsite/job/Zrich-Uraniastrasse-9/Internship---Fixed-Income-Sales-and-Trading": {"duration": "3-6 mois", "dur_m": 6.0,
        "start_note": "Date de début non indiquée dans l'annonce (durée : 3 à 6 mois)"},
}


def fix_fr(t, cap=False):
    if not t:
        return t
    for rx, rep_ in FR_FIX:
        t = re.sub(rx, rep_, t)
    return t[:1].upper() + t[1:] if cap else t
GLOSSARY_V = 3
KEEP_TERMS = ["Transaction Banking", "Private Equity", "Sales & Trading", "Sales and Trading", "Sales", "Trading", "Structuring", "Global Markets", "Fixed Income",
              "Private Wealth Management", "Wealth Management", "Asset Management", "Private Banking", "Investment Banking", "Corporate Finance",
              "Capital Markets", "Debt Capital Markets", "Equity Capital Markets", "M&A", "FX", "Rates", "Credit", "Commodities",
              "Treasury", "Risk Management", "Compliance", "Research", "Equity", "Equities", "Portfolio Management", "Client Solutions",
              "Corporate Banking", "Trade Finance", "Product Control", "Middle Office", "Back Office", "Front Office", "Fund", "ESG", "IT", "Data"]


def title_lang(t):
    tl = " " + strip_gender(t or "").lower() + " "
    for c, rx in TITLE_LANG_RX:
        if re.search(rx, tl):
            return c
    return None


def strip_gender(t):
    t = re.sub(r"(?<=[a-zäöü])(?:\*|:|_|/)in(?:nen)?\b", "", GENDER_RE.sub("", t or ""))  # Praktikant*in, Praktikant:in → Praktikant
    return re.sub(r"\s{2,}", " ", t).strip(" -–")


def mymemory(text, src):
    u = "https://api.mymemory.translated.net/get?" + urllib.parse.urlencode({"q": text, "langpair": f"{src}|fr"})
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA}), timeout=12) as r:
        j = json.loads(r.read().decode("utf-8", "replace"))
    if j.get("quotaFinished"):
        raise RuntimeError("quota")
    out = _html.unescape((j.get("responseData") or {}).get("translatedText") or "")
    if not out or "MYMEMORY WARNING" in out.upper() or int(j.get("responseStatus") or 0) != 200:
        raise RuntimeError(out[:80] or "vide")
    return out


# Mots courants en anglais : gardés tels quels dans un titre, traduits quand ils sont en minuscules dans une phrase
# (sinon « market research » devenait « marché research » et « support it » « soutenir it »)
MOTS_COURANTS = {"Rates", "Credit", "Commodities", "Treasury", "Compliance", "Research", "Equity", "Equities", "Fund", "IT", "Data"}
GLOSSAIRE_TITRES = {"Internship", "Interns", "Intern", "Derivatives"}


def tr_prepare(t, phrase=False):
    work, keep = strip_gender(t), {}
    for i, term in enumerate(sorted(GLOSSARY, key=len, reverse=True)):  # glossaire d'abord (Equity Derivatives avant Derivatives)
        if phrase and term in GLOSSAIRE_TITRES:
            continue
        rx = re.compile(r"(?<![\w])" + re.escape(term) + r"(?![\w])", re.I)
        if rx.search(work):
            tok = f"QZ{chr(65 + i % 26)}{i}Q"
            keep[tok] = GLOSSARY[term]
            work = rx.sub(tok, work)
    for i, term in enumerate(sorted(KEEP_TERMS, key=len, reverse=True)):
        rx = re.compile(r"(?<![\w])" + re.escape(term) + r"(?![\w])", 0 if phrase and term in MOTS_COURANTS else re.I)
        mm = rx.search(work, 1 if phrase and term in MOTS_COURANTS else 0)  # en début de phrase, la majuscule ne veut rien dire
        if mm:
            tok = f"QX{chr(65 + i % 26)}{i}Q"
            keep[tok] = mm.group(0)
            work = rx.sub(tok, work)
    return work, keep


def tr_finish(fr, keep):
    for tok, term in keep.items():
        fr = re.sub(re.escape(tok), term, fr, flags=re.I)
    fr = strip_gender(re.sub(r"\s{2,}", " ", fr)).strip()
    return fr[:1].upper() + fr[1:] if fr else ""


def translate_title(t, src):
    """Titre en français ; les termes de métier (Sales, Trading, Global Markets…) restent tels quels, sans (m/w/d)."""
    work, keep = tr_prepare(t)
    return tr_finish(mymemory(work, src), keep)


def translate_titles(offers, first=()):
    firstids = {id(o) for o in first}
    todo = []
    for o in offers:
        if o.get("missing") or o.get("tr_v", 0) >= TR_VERSION:
            continue
        lg = title_lang(o.get("title", ""))
        if not lg:
            o.pop("title_fr", None); o.pop("title_lang", None); o["tr_v"] = TR_VERSION
            continue
        todo.append((o, lg))
    todo.sort(key=lambda x: (id(x[0]) not in firstids, not x[0].get("front_office")))
    n = 0
    for o, lg in todo[:TR_PER_RUN]:
        try:
            fr = translate_title(o["title"], lg)
        except Exception as e:
            print(f"Traduction : arrêt ({str(e)[:80]})")
            break
        if fr and fr.lower() != strip_gender(o["title"]).lower():
            o["title_fr"], o["title_lang"] = fr, lg
        o["tr_v"] = TR_VERSION
        n += 1
    print(f"Titres traduits : {n} (reste {max(0, len(todo) - n)})")


try:
    TRADUCTIONS = json.loads((Path(__file__).resolve().parent / "traductions.json").read_text(encoding="utf-8"))
except Exception:
    TRADUCTIONS = {}
FR_WORDS = re.compile(r"\b(?:le|la|les|des|du|vous|votre|vos|et|une|un|pour|dans|avec|au|aux|sur)\b", re.I)


def ligne_fr(l):
    """Ligne déjà en français, ou traduite et relue à la main (scraper/traductions.json) ; sinon None."""
    if l in TRADUCTIONS:
        return TRADUCTIONS[l]
    return l if len(FR_WORDS.findall(l)) >= 2 or re.search(r"[éèàùç]", l) else None


def translate_sections(offers, budget=160):
    """Missions et profil en français (une seule fois par texte, gardé ensuite) ; les offres sales d'abord."""
    todo = []
    for o in offers:  # les traductions relues remplacent celles de la machine
        for k in ("missions", "profil"):
            src, fr = o.get(k) or [], o.get(k + "_fr") or []
            if src and len(src) == len(fr) and any(l in TRADUCTIONS for l in src):
                o[k + "_fr"] = [TRADUCTIONS.get(l, f) for l, f in zip(src, fr)]
    for o in offers:
        if o.get("missing"):
            continue
        src = json.dumps([o.get("missions") or [], o.get("profil") or [], GLOSSARY_V], ensure_ascii=False)
        key = hashlib.sha1(src.encode()).hexdigest()[:10]
        if o.get("sec_tr") == key:
            continue
        todo.append((o, key))
    todo.sort(key=lambda x: (x[0].get("sales_level") not in ("sales", "probable"), not x[0].get("front_office")))
    used = 0
    for o, key in todo:
        out = {}
        ok = True
        for k in ("missions", "profil"):
            lines = o.get(k) or []
            res = []
            for l in lines:
                deja = ligne_fr(l)
                if deja is not None:
                    res.append(deja)
                    continue
                if used >= budget:
                    ok = False
                    break
                try:
                    w, keep = tr_prepare(l[:480], phrase=True)
                    res.append(tr_finish(mymemory(w, o.get("title_lang") or "en"), keep))
                    used += 1
                except Exception as e:
                    print(f"Traduction missions : arrêt ({str(e)[:60]})")
                    return
            if not ok:
                break
            out[k] = res
        if not ok:
            break
        for k in ("missions", "profil"):
            if out.get(k):
                o[k + "_fr"] = out[k]
            else:
                o.pop(k + "_fr", None)
        o["sec_tr"] = key
    print(f"Lignes missions/profil traduites : {used}")


NO_LONGER_RE = re.compile(r"no longer (?:available|accepting|open)|position has been filled|job (?:is )?(?:not found|expired|closed)|"
                          r"n.est plus disponible|offre (?:n.existe plus|expirée|pourvue)|nicht mehr verfügbar|this job has expired|page not found", re.I)


def still_online(o):
    """La page de l'offre répond encore et parle de cette offre (sert à ne pas afficher « Plus en ligne » à tort)."""
    desc, full = detail_text(o)
    txt = (full or desc or "")
    if len(txt) < 200 or NO_LONGER_RE.search(txt[:5000]):
        return False
    key = re.sub(r"[^a-z0-9]+", " ", strip_gender(o.get("title", "")).lower()).split()[:4]
    low = re.sub(r"[^a-z0-9]+", " ", txt.lower())
    return all(w in low for w in key) if key else True


# Annonces de sales relues à la main le 28/12/2026
VERIFIED.update({
    "https://db.wd3.myworkdayjobs.com/en-US/DBWebsite/job/Hong-Kong-Intl-Commerce-Ctr/XMLNAME-2027-Summer-Internship---Client-Coverage--Xtrackers": {
        "start": "2027-06", "starts": ["2027-06"], "start_src": "page", "duration": "10 sem.", "dur_m": 2.3, "start_note": "Du 22 juin au 28 août 2027, chez DWS (annonce)",
        "langs": ["Chinois"], "visa": "droit",
        "missions": ["Support the Xtrackers (ETF) and Private Wealth sales team in its daily work, with colleagues in London, Frankfurt and the US", "Prepare client pitches, product and strategy materials",
            "Follow competitors, market trends and ETF flows", "Join client calls and meetings, and present industry research to the team"],
        "missions_fr": ["Aider l'équipe sales Xtrackers (ETF) et Private Wealth au quotidien, avec Londres, Francfort et les États-Unis", "Préparer les pitchs clients et les supports produits et stratégie",
            "Suivre les concurrents, les tendances de marché et les flux sur les ETF", "Participer aux appels et réunions, et présenter des recherches sectorielles à l'équipe"],
        "profil": ["Bachelor's or Master's degree ending between December 2027 and July 2028", "Economics, finance, mathematics or related field", "Excellent English and Chinese, written and spoken",
            "Right to work in Hong Kong for the whole internship", "Bloomberg or Morningstar Direct is a plus"],
        "profil_fr": ["Bachelor ou master terminé entre décembre 2027 et juillet 2028", "Études d'économie, de finance, de mathématiques ou proches", "Excellent anglais et chinois, à l'écrit comme à l'oral",
            "Droit de travailler à Hong Kong pendant tout le stage", "Bloomberg ou Morningstar Direct : un plus"]},
    # début écrit par erreur par la société : l'offre est récente et ouverte, la date est à confirmer
    "https://nomuracampus.tal.net/vx/lang-en-GB/mobile-0/appcentre-1/brand-4/candidate/so/pm/1/pl/1/opp/1583-": {"start": "", "starts": None, "start_doubt": "2026-07",
        "start_note": "L'annonce écrit « juillet 2026 », mais c'est l'offre 2027, ouverte jusqu'au 29 janvier 2027 : date à confirmer"},
    "https://www.euronext.com/en/about/careers/job-offers/r28679-ireland-business-development-analyst-intern": {"start": "", "starts": None, "start_doubt": "2026-01",
        "start_note": "L'annonce écrit « janvier à juin 2026 », mais elle a été publiée en septembre 2026 : date à confirmer"},
    "https://jobs.citi.com/job/sao-paulo/markets-sales-and-trading-internship-sao-paulo-brazil-2027/": {
        "missions": ["Join the Markets team in a rotational internship", "Support financing solutions for corporations, governments and institutional investors", "Learn about a range of market products and services"],
        "missions_fr": ["Rejoindre l'équipe Markets dans un stage en rotation", "Participer aux solutions de financement proposées aux entreprises, aux États et aux investisseurs institutionnels", "Découvrir une gamme de produits et services de marché"],
        "profil": ["Graduating by December 2028", "Strong analytical and problem-solving skills", "Proficient in Word, Access, Excel and PowerPoint"],
        "profil_fr": ["Diplôme prévu au plus tard en décembre 2028", "Esprit d'analyse et de résolution de problèmes", "Maîtrise de Word, Access, Excel et PowerPoint"]},
    "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/210811687": {
        "start": "2027-06", "starts": ["2027-06"], "start_src": "page", "deadline": "2026-12-31",
        "missions": ["Support senior colleagues with market research and client meeting preparation", "Follow markets and their impact on clients", "Help develop trade ideas and review client portfolios", "Research products suited to corporate and institutional clients"],
        "missions_fr": ["Aider les sales seniors : recherche de marché et préparation des rendez-vous clients", "Suivre les marchés et leur impact sur les clients", "Participer aux idées de trade et à la revue des portefeuilles clients", "Étudier les produits adaptés aux entreprises et aux institutionnels"],
        "profil": ["Bachelor's degree ending December 2028 to June 2029, or Master's within two years of the Bachelor's", "Strong quantitative and analytical skills", "Work authorization in the United States: no visa sponsorship"],
        "profil_fr": ["Bachelor terminé entre décembre 2028 et juin 2029, ou master dans les deux ans après le bachelor", "Solides capacités quantitatives et d'analyse", "Droit de travailler aux États-Unis : aucun parrainage de visa"]},
    "https://careers.blackrock.com/job/chicago/2027-quantitative-masters-internship-program-sales-and-relationship-management-institutional-wealth/": {
        "missions": ["Create and present investment solutions for clients, including options-based strategies (SpiderRock team)", "Develop relationships with distributors of the firm's products", "Contribute to marketing strategies for new business"],
        "missions_fr": ["Construire et présenter des solutions d'investissement aux clients, dont des stratégies à base d'options (équipe SpiderRock)", "Développer les relations avec les distributeurs des produits de la société", "Contribuer aux stratégies marketing pour gagner de nouveaux clients"]},
    "https://santander.wd3.myworkdayjobs.com/en-US/SantanderCareers/job/Madison-Ave-Corp/XMLNAME-2028-Markets--Sales---Trading--Summer-Analyst-Program_Req1638400": {
        "missions": ["Training on Santander CIB, then practice with the Markets (Sales & Trading) team in New York", "Learn global markets strategies and client solutions", "Provide and analyse information used to build client solutions"],
        "missions_fr": ["Formation à Santander CIB, puis pratique dans l'équipe Markets (Sales & Trading) à New York", "Découvrir les stratégies de marché et les solutions pour les clients", "Fournir et analyser les informations utiles aux solutions proposées aux clients"]},
    "https://jefferies.tal.net/vx/mobile-0/appcentre-ext/brand-4/candidate/so/pm/1/pl/2/opp/1781-": {
        "missions": ["Work with the Equity Sales team in São Paulo and support the US team", "Take part in projects and share ideas with the team", "Discover the range of equity products"],
        "missions_fr": ["Travailler avec l'équipe Equity Sales à São Paulo et aider l'équipe américaine", "Participer aux projets et proposer des idées à l'équipe", "Découvrir la gamme de produits actions"]},
    "https://db.recsolu.com/external/requisitions/WQ55rW9XfufTj1AF-IiiPw": {
        "missions": ["Placement in Sales, Trading or Structuring within Fixed Income & Currencies (rates, FX, credit)", "Explore and pitch your own business ideas", "Exposure to products, clients and market trends"],
        "missions_fr": ["Placement en sales, trading ou structuration au sein de Fixed Income & Currencies (taux, change, crédit)", "Explorer et présenter tes propres idées", "Contact avec les produits, les clients et les tendances de marché"],
        "start_note": "Période à convenir avec la banque (annonce)"},
})
VERIFIED["https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/210813506"].update({
    "missions": ["Support Sales executives in all aspects of the business", "Reporting, client requests and mailings", "Maintain CRM tools and mailing lists", "Prepare product presentations and help with events"],
    "missions_fr": ["Aider les sales dans toute leur activité", "Reporting, demandes clients et envois d'informations", "Tenir à jour le CRM et les listes de diffusion", "Préparer les présentations produits et aider pour les événements"],
    "profil": ["Enrolled in a Bachelor's or Master's degree for the whole contract, graduating March 2028 at the earliest", "Fluent in English and French", "Comfortable with Microsoft Office, organised and precise"],
    "deadline": "2027-01-31", "profil_fr": ["Inscrit en bachelor ou master pendant tout le contrat, diplôme en mars 2028 au plus tôt", "Anglais et français courants", "À l'aise avec Microsoft Office, organisé et rigoureux"], "langs": ["Français"]})

# Fiches BBVA relues à la main dans les annonces le 25/12/2026 (le site limite les lectures du robot)
VERIFIED.update({
    # annonces relues à la main le 27/12 : page en prose ou refusée au robot (429)
    "https://jefferies.tal.net/vx/mobile-0/appcentre-ext/brand-4/candidate/so/pm/1/pl/2/opp/2061-": {
        "missions": ["Desk rotations which may include: Sales Trading, Trading, Research Sales, Derivatives, Prime Brokerage, Electronic Trading, Convertibles, Event Driven, and Desk Strategy", "Working on projects that incorporate research, analysis and recommendations"],
        "missions_fr": ["Rotations entre desks, par exemple : sales trading, trading, research sales, dérivés, prime brokerage, trading électronique, convertibles, event driven, desk strategy", "Projets de recherche, d'analyse et de recommandation"],
        "profil": ["Strong academic background, completing the junior year of a four-year Bachelor's degree or equivalent program", "Able to multitask and manage a variety of projects simultaneously",
            "Professionalism and relationship management skills, with strong technical, written and verbal communication skills", "Able to work under pressure and tight deadlines, independently and as part of a team"],
        "profil_fr": ["Bon dossier scolaire, avant-dernière année d'un bachelor en quatre ans ou équivalent", "Capable de gérer plusieurs projets en même temps",
            "Professionnalisme, sens de la relation, bonnes compétences techniques, bonne communication écrite et orale", "Capable de travailler sous pression et avec des délais courts, seul et en équipe"]},
    "https://jefferies.tal.net/vx/mobile-0/appcentre-ext/brand-4/candidate/so/pm/1/pl/2/opp/2059-": {
        "missions": ["Weekly desk rotations which may include: Capital Markets, High Yield, Investment Grade, Leveraged Loans, Rates, Emerging Markets, Distressed and Special Situations, Municipals, or Securitized Products and Structured Products", "Working on projects that incorporate research, analysis and recommendations"],
        "missions_fr": ["Rotations chaque semaine entre desks, par exemple : capital markets, high yield, investment grade, leveraged loans, taux, marchés émergents, distressed, obligations municipales, titrisation et produits structurés", "Projets de recherche, d'analyse et de recommandation"],
        "profil": ["Strong academic background, completing the junior year of a four-year Bachelor's degree or equivalent program", "Able to multitask and manage a variety of projects simultaneously",
            "Professionalism and relationship management skills, with strong technical, written and verbal communication skills", "Able to work under pressure and tight deadlines, independently and as part of a team"],
        "profil_fr": ["Bon dossier scolaire, avant-dernière année d'un bachelor en quatre ans ou équivalent", "Capable de gérer plusieurs projets en même temps",
            "Professionnalisme, sens de la relation, bonnes compétences techniques, bonne communication écrite et orale", "Capable de travailler sous pression et avec des délais courts, seul et en équipe"]},
    "https://mufgub.wd3.myworkdayjobs.com/en-US/MUFG-Careers/job/Paris/XMLNAME-6-month-Internship---Fixed-Income-Credit-Sales--Jan---June-2027": {
        "missions": ["Programme pricing sheets and produce daily market updates", "Work with sales colleagues on KYC and related compliance documentation", "Work on client data bases", "Prepare reports and client pitch books and presentations", "Support the Paris-based Credit Sales team in primary and secondary market activities"],
        "missions_fr": ["Programmer des feuilles de pricing et préparer les points de marché du jour", "Travailler avec les sales sur le KYC et les documents de conformité", "Travailler sur les bases de données clients", "Préparer des rapports, des pitch books et des présentations clients", "Aider l'équipe Credit Sales de Paris sur le primaire et le secondaire"],
        "profil": ["At least one internship of 6 months or more in a fixed income sales & trading role with a global investment bank", "Strong interest in financial markets and sound knowledge of economic and financial theories", "Outstanding analytical, quantitative and interpersonal skills", "High attention to detail and accuracy"],
        "profil_fr": ["Au moins un stage de 6 mois ou plus en sales & trading fixed income dans une grande banque d'investissement", "Fort intérêt pour les marchés et bonnes connaissances en économie et en finance", "Excellentes capacités d'analyse, quantitatives et relationnelles", "Grande attention aux détails et à la précision"]},
 "https://bbva.wd3.myworkdayjobs.com/en-US/BBVA/job/28050-MADRID-Madrid/Prcticas-en-Supervisin---Depositara": {
  "missions": [
   "Realizar la conciliación de títulos y la valoración de activos.",
   "Manejar y transformar ficheros procedentes de Bloomberg y otras fuentes en la aplicación de supervisión.",
   "Ejecutar el contraste de datos con las entidades gestoras.",
   "Participar en procesos de auditoría para los fondos de inversión y pensiones."
  ],
  "profil": [
   "Perfil financiero, preferiblemente cursando ADE, Economía o titulaciones afines.",
   "Conocimientos de productos y mercados financieros.",
   "Imprescindible manejo de Microsoft Office a nivel usuario avanzado (especialmente Excel).",
   "Inglés al menos nivel B2."
  ],
  "missions_fr": [
   "Rapprocher les titres et valoriser les actifs.",
   "Traiter des fichiers venant de Bloomberg et d'autres sources dans l'application de supervision.",
   "Comparer les données avec les sociétés de gestion.",
   "Participer aux audits des fonds d'investissement et de pension."
  ],
  "profil_fr": [
   "Profil financier, de préférence en gestion, économie ou formation proche.",
   "Connaissance des produits et des marchés financiers.",
   "Maîtrise avancée de Microsoft Office indispensable (surtout Excel).",
   "Anglais : au moins B2."
  ]
 },
 "https://bbva.wd3.myworkdayjobs.com/en-US/BBVA/job/28050-MADRID-Madrid/XMLNAME----Prcticas-Educativas-BBVA-rea-de-Auditora-Interna": {
  "profil": [
   "Estudiantes o recién titulados de grado o postgrado en economía, finanzas, empresa, tecnología, matemáticas, data o similar.",
   "Disponibilidad para incorporarse a finales de enero de 2027.",
   "Nivel de inglés equivalente a un B2 o superior."
  ],
  "profil_fr": [
   "Étudiants ou jeunes diplômés (licence ou master) en économie, finance, gestion, technologie, maths, data ou équivalent.",
   "Disponible fin janvier 2027.",
   "Anglais : B2 ou plus."
  ]
 },
 "https://bbva.wd3.myworkdayjobs.com/en-US/BBVA/job/28050-MADRID-Madrid/BECA-EN-CONTROL-INTERNO-DE-RIESGOS": {
  "missions": [
   "Construir nuevos indicadores de riesgos y control, así como automatizar los ya existentes.",
   "Desarrollar asistentes de IA orientados a evaluar el marco de control de Riesgos España."
  ],
  "profil": [
   "Perfil tecnológico, preferiblemente cursando Ingeniería de Software, Data Science o titulaciones técnicas afines.",
   "Conocimientos en lenguajes de programación: Python, PySpark y SQL.",
   "Conocimientos en herramientas de AWS (S3, Athena, SageMaker) y uso de repositorios de código (GitHub).",
   "Conocimientos de IA aplicada al desarrollo, análisis y validación de datos.",
   "Inglés: nivel B2 valorable (no imprescindible)."
  ],
  "missions_fr": [
   "Créer de nouveaux indicateurs de risque et de contrôle, et automatiser ceux qui existent.",
   "Développer des assistants IA pour évaluer le dispositif de contrôle des risques en Espagne."
  ],
  "profil_fr": [
   "Profil technologique, de préférence en génie logiciel, data science ou formation technique proche.",
   "Langages de programmation : Python, PySpark et SQL.",
   "Outils AWS (S3, Athena, SageMaker) et dépôts de code (GitHub).",
   "Connaissances en IA appliquée au développement, à l'analyse et à la validation de données.",
   "Anglais B2 apprécié (pas indispensable)."
  ]
 },
 "https://bbva.wd3.myworkdayjobs.com/en-US/BBVA/job/28050-MADRID-Madrid/BECA-EN-ASSET-AND-LIABILITY-MANAGEMENT": {
  "missions": [
   "Colaborar en el análisis y optimización de la sensibilidad del balance (margen financiero y valor económico).",
   "Realizar seguimiento de curvas de tipos de interés, spreads soberanos, pendientes de curvas y previsiones de políticas monetarias.",
   "Apoyar en la valoración de carteras de bonos y productos derivados de cobertura.",
   "Participar activamente en la automatización de procesos de cálculo y generación de reportes."
  ],
  "profil": [
   "Estudiantes de últimos cursos en Finanzas, Matemáticas (con minor en Finanzas), ADE, Economía o titulaciones cuantitativas/financieras afines.",
   "Base en productos financieros de renta fija (bonos, sensibilidad, duración) e interés por productos derivados de cobertura (swaps, FRAs).",
   "Dominio de Excel avanzado y conocimientos de Python.",
   "Se valorará muy positivamente experiencia o conocimiento de Bloomberg.",
   "Inglés nivel B2–C1."
  ],
  "missions_fr": [
   "Aider à analyser et à optimiser la sensibilité du bilan (marge financière et valeur économique).",
   "Suivre les courbes de taux, les spreads souverains et les prévisions de politique monétaire.",
   "Aider à valoriser les portefeuilles d'obligations et les dérivés de couverture.",
   "Participer à l'automatisation des calculs et des reportings."
  ],
  "profil_fr": [
   "Étudiants en fin de cursus en finance, maths (mineure finance), gestion, économie ou formation quantitative proche.",
   "Bases en produits de taux (obligations, sensibilité, duration) et intérêt pour les dérivés de couverture (swaps, FRA).",
   "Excel avancé et notions de Python.",
   "Bloomberg : connaissance très appréciée.",
   "Anglais : B2 à C1."
  ]
 }
})


def user_alerts():
    try:
        return json.loads((OFFERS_FILE.parent / "alerts.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def apply_user_fix(o, f):
    """Tes corrections faites sur le site (début, durée, ville, sales / pas sales) passent avant celles du robot."""
    if not f:
        o.pop("user_fix", None)
        return
    if f.get("start"):
        o["start"], o["start_src"] = f["start"], "toi"
        o.pop("start_p", None); o.pop("start_m", None)
        o.pop("starts", None); o.pop("start_doubt", None)
    if f.get("dur"):
        o["duration"] = f["dur"]
        m = re.search(r"(\d+)", f["dur"])
        if m:
            o["dur_m"] = int(m.group(1))
    if f.get("city"):
        o["city"] = f["city"]
        o["zone"] = zone_of(o)
    if f.get("sales") == "yes":
        o["sales_level"], o["front_office"], o["metier"] = "sales", True, "Front office"
        o["role"] = "Sales & Trading" if re.search(r"trad", o.get("title", ""), re.I) else "Sales"
        o.pop("excluded", None)
    elif f.get("sales") == "no":
        o["sales_level"] = None
        if o.get("role") in ("Sales", "Sales & Trading", "Sales probable"):
            o["role"] = fallback_role(o.get("title", ""))
    if f.get("fo") is True:
        o["front_office"], o["metier"] = True, "Front office"
        o.pop("excluded", None)
    o["user_fix"] = True


def notify_favs(offers):
    """Favori pas encore postulé : rappel 3 jours avant la date limite, ou après 30 jours en ligne s'il n'y en a pas."""
    al = user_alerts()
    ids = set(al.get("fav_open") or [])
    n = 0
    for o in offers:
        if o["id"] not in ids or o.get("missing"):
            continue
        dl = o.get("deadline")
        if dl:
            try:
                days = (datetime.fromisoformat(dl).replace(tzinfo=timezone.utc) - NOW).days
            except Exception:
                continue
            if 0 <= days <= 3 and not o.get("fav_dl_notified"):
                ntfy(f"⏳ Favori : plus que {days} j pour postuler", f"{o['title']}\n{o['company']} · {o.get('city') or ''}\n"
                     f"Date limite le {datetime.fromisoformat(dl).strftime('%d/%m')} et tu n'as pas encore postulé.", click=o["url"], tags="hourglass")
                o["fav_dl_notified"] = iso(NOW); n += 1
        else:
            since = o.get("published") or o.get("first_seen")
            try:
                age = (NOW - datetime.fromisoformat(since)).days
            except Exception:
                continue
            if age >= 30 and not o.get("fav30_notified"):
                ntfy(f"⏳ Favori en ligne depuis {age} j", f"{o['title']}\n{o['company']} · {o.get('city') or ''}\n"
                     "Pas de date limite connue et tu n'as pas encore postulé : elle peut fermer à tout moment.", click=o["url"], tags="hourglass")
                o["fav30_notified"] = iso(NOW); n += 1
    print(f"Rappels favoris non postulés : {n}")


def tracked_ids():
    try:
        return set(json.loads((OFFERS_FILE.parent / "alerts.json").read_text(encoding="utf-8")).get("tracked", []))
    except Exception:
        return set()


def notify_gone(gone):
    """Une offre que tu suis (favori ou candidature) n'est plus en ligne : les candidatures sont sans doute closes."""
    ids = tracked_ids()
    for o in [o for o in gone if o["id"] in ids][:8]:
        ntfy(f"Offre retirée : {o['title']}", f"{o['company']} · {o.get('city') or ''}\nCette offre que tu suis n'est plus en ligne : "
             "les candidatures sont sans doute closes.", click=o["url"], tags="no_entry")
    print(f"Offres suivies retirées : {sum(o['id'] in ids for o in gone)}")


def notify_broken(broken):
    if broken:
        names = ", ".join(s["company"] for s in broken)
        ntfy("Stage Radar : site en panne", f"Plus aucune offre récupérée depuis 2 jours chez : {names}. "
             "Le site a sans doute changé ; détails dans le bandeau rouge du tracker.")
    print(f"Sites en panne (nouveaux) : {len(broken)}")


def alert_match(o, f):
    """Même logique que les filtres du site (recherche, société, métier, structure, ville, division, programme, année, FO)."""
    q = (f.get("q") or "").lower().split()
    hay = " ".join(str(o.get(k) or "") for k in ("title", "company", "city", "division", "programme", "year", "structure", "role")).lower()
    if any(w not in hay for w in q):
        return False
    if f.get("fDesk") and f["fDesk"] not in (o.get("desks") or []):
        return False
    co = f.get("fCo") or ""
    if co and o["company"] != co and co.lower() not in o["company"].lower():
        return False
    for key, field in (("fMetier", "metier"), ("fStruct", "structure"), ("fCity", "city"), ("fDiv", "division"),
                       ("fProg", "programme"), ("fYear", "year"), ("fRole", "role"), ("fStart", "start"), ("fZone", "zone")):
        vals = (start_months(o) or [""]) if key == "fStart" else [str(o.get(field) or ("Non précisée" if key == "fZone" else ""))]
        if key == "fStart" and vals == [""] and f.get("tStartNone"):
            continue
        if f.get(key) and not set(vals) & set(str(f[key]).split("|")):  # plusieurs choix possibles (« Paris|Londres »)
            return False
    m, d = o.get("dur_m"), f.get("fDur")
    if d and not {"none": not m, "6": bool(m) and 5.5 <= m <= 6.5, "lt6": bool(m) and m < 5.5, "gt6": bool(m) and m > 6.5}.get(d, True):
        return False
    if f.get("tSales") and o.get("sales_level") != "sales" or f.get("tNoLang") and o.get("langs"):
        return False
    v = f.get("fVisa")
    if v and (o.get("visa") == "droit" if v == "nodroit" else o.get("visa") != v):
        return False
    return not (f.get("tFO") and not o.get("front_office"))


SALES_TITLE_RE = re.compile(r"\bsales\b|\bsales?[- ]desk\b|\bsalesperson\b|\bsales-?trad|\bventes?\b|\bvendeu(?:r|se)s?\b", re.I)
NOT_SALES_RE = re.compile(r"salesforce|sales credits? (?:management|control|analysis)|pre-?sales|presales|sales tax|sales operations|sales ops\b|sales engineer|inside sales|"
                          r"sales enablement|sales excellence|sales planning|after[- ]sales|sales admin|points? de vente|"
                          r"ventes? (en )?magasin|vente à distance|conseill\w* de vente|h[ôo]te\w* de vente|"
                          r"administration des ventes|\badv\b|force de vente|sales analytics|avant-vente|\bquant|\bstrats\b", re.I)


# postes de sales qui ne s'appellent pas « sales » (relation client, coverage, distribution, programmes Global Markets…)
SALES_LIKE_TITLE_RE = re.compile(
    r"client solutions?|client service|institutional (client|sales|distribution)|client coverage|investor coverage|\bcoverage\b|"
    r"\bdistribution\b|relationship manag|client relationship|third[- ]party (wealth|distribution)|capital formation|"
    r"global markets?\b.*\b(off[- ]?cycle|long|internship|intern|summer|programme|program)|\b(off[- ]?cycle|long|summer)\b.*\bglobal markets?\b|\bmarkets?\b.*off[- ]?cycle|"
    r"\bbroker\b|brokerage|courtier|charg[ée] d.affaires (institutionnels|investisseurs)", re.I)
SALES_LIKE_EXCLUDE = re.compile(r"\bquant|\bstrats?\b|engineer|developer|technolog|operations|op[ée]rations|middle|back[- ]office|"
                                r"risk|risque|complian|audit|legal|juridique|\bhr\b|data|cyber|corporate coverage|banking coverage|"
                                r"coverage (banking|team)|\bm&a\b|advisory|investment banking", re.I)


def is_true_sales(title):
    """Vrai poste de sales (sales, assistant sales, sales-trader, vente/vendeur en salle…), quel que soit le desk."""
    t = title or ""
    if NOT_SALES_RE.search(t):
        return False
    return bool(SALES_TITLE_RE.search(t)) or (bool(SALES_LIKE_TITLE_RE.search(t)) and not SALES_LIKE_EXCLUDE.search(t))


# --- postes de sales repérés dans le texte de l'offre (quand l'intitulé ne dit pas « sales »)
SALES_STRONG = re.compile(
    r"\bsales[- ](desk|team|teams|people|coverage|assistant|trader|trading desk)s?\b|\b(assist|support|help)(s|ing)? (the |our )?(\w+ )?sales\b|"
    r"\bwork(ing)? (closely )?(with|alongside) (the |our )?(\w+ )?sales\b|\bjoin(ing)? (the |our )?(\w+ )?sales\b|"
    r"[ée]quipes? (de |des )?(sales|vente|vendeurs)\b|\bdesk (de |des )?(sales|vente)\b|\bvendeurs?\b|\b(assister|accompagner|aider|appuyer|soutenir) (les |l'[ée]quipe )?(\w+ )?(sales|vendeurs)\b|"
    r"\bclient coverage\b|\bcouverture (des |de la )?client|\bsales\b.{0,40}\b(institutional|corporate|hedge funds?|asset managers?)\b", re.I)
SALES_WEAK = re.compile(
    r"\binstitutional (clients|investors)\b|\bclients? institutionnels?\b|\binvestisseurs institutionnels\b|\btrade ideas\b|"
    r"\bmarket (commentar|updates?|colou?r)|\bcommentaires? de march[ée]|\bid[ée]es? (de trading|d'investissement)|\bpitch(es|ing)?\b|"
    r"\bclient (relationships?|requests?|enquiries|inquiries|meetings?)\b|\brelations? clients?\b|\bdemandes? (des )?clients?\b|\bdistribution\b|\bcross[- ]sell", re.I)
NOT_SALES_DESC = re.compile(
    r"\b(assist|support)(s|ing)? (the |our )?traders?\b|\bstructur(er|ers|eur|eurs|ing team)\b|\bquantitative (analyst|research|developer|model)|"
    r"\bpricing (models?|librar)|\bstrats?\b|\bc\+\+|\bmiddle[- ]office|\bback[- ]office|\bmergers\b|\bM&A\b|\bKYC\b|\baudit\b", re.I)
SALES_CANDIDATE_TITLE = re.compile(
    r"market|march[ée]s|fixed income|equit|\bFX\b|forex|\bcommodit|\brates?\b|credit|deriv|d[ée]riv|global (banking|markets)|"
    r"\bS&T\b|cib\b|client|distribution|coverage|financial products|produits|brokerage|broking|courtage|\bbroker|front[- ]office|investment bank", re.I)
SALES_EXCLUDE_TITLE = re.compile(
    r"structur|quant|\btrader\b|\bstrats?\b|develop|engineer|ing[ée]nieur|research|recherche|\brisk|risque|complian|conformit|"
    r"operations|op[ée]rations|middle|back[- ]office|\bm&a\b|audit|\bit\b|data|technolog|cyber|legal|juridique|\bhr\b|rh\b|marketing|communication|"
    r"investment banking|banque d.affaires|advisory|private equity|conseill|particulier|client[eè]le|banque priv|private bank|wealth|"
    r"real estate|immobilier|business management|\bcoo\b|\bdcm\b|\becm\b|leveraged|engagement|intelligence|\bpm\b|"
    r"debt capital|equity capital|corporate finance|\bkyc\b|lifecycle|implementation|exp[ée]rience client|support|networking|\btrading\b|breakfast", re.I)


def sales_from_text(txt):
    """Vrai si le texte de l'offre décrit clairement un poste de sales."""
    strong = len(SALES_STRONG.findall(txt or ""))
    weak = len(SALES_WEAK.findall(txt or ""))
    neg = len(NOT_SALES_DESC.findall(txt or ""))
    return strong >= 1 and strong + weak >= 2 and neg <= strong // 2


# --- deux niveaux : « Sales » (vrai poste de vente en marchés / gestion d'actifs) et « Sales probable » (à confirmer)
SALES_EXCL_RE = re.compile(
    r"research|recherche|equity analyst|sell[- ]side analyst|\bm&a\b|mergers|advisory|corporate finance|investment banking|banque d.affaires|"
    r"\bibd\b|\becm\b|\bdcm\b|leveraged|coverage team|(?:healthcare|tmt|industrials?|fig|financial institutions|consumer|energy|power|infra\w*|"
    r"real estate|dutch|french|german|nordic|benelux|italian|spanish|uk|sector|industry|country|corporate|banking|sponsor|technology|media|telecom)\s+coverage|"
    r"marketing|communication|retail|banque de d[ée]tail|r[ée]seau|agences?\b|particuliers|conseill\w* (client|bancaire|en patrimoine)|"
    r"private equity|capital markets origination|commercial banking|corporate banking|real estate banking|\bcoo\b|transformation|"
    r"global capital markets|global banking|corporate bank|\bstrats?\b|quantitative strat|tech coverage|attach[ée]\w* commercia|assistant\w* commercia|d[ée]veloppement commercial|financial planner|client advisor|branch", re.I)
SALES_STRICT_RE = re.compile(
    r"\bsales\b|\bsales?[- ]desk\b|sales-?trad|\bsalesperson\b|\bventes?\b|\bvendeu(?:r|se)s?\b|client solutions?|institutional (?:client|sales|distribution|investors?)|"
    r"(?:fx|rates|fixed income|equit\w*|global markets|markets|derivatives|commodit\w*|investor|client|institutional)\s+coverage|"
    r"third[- ]party (?:wealth|distribution)|capital formation|\bclient group\b|fund distribution|wholesale distribution|"
    r"charg[ée] d.affaires (?:institutionnels|investisseurs)", re.I)
SALES_PROBABLE_RE = re.compile(
    r"global markets?|\bbroker|brokerage|courtier|courtage|relationship manag|client relationship|business development|"
    r"\bcoverage\b|\bdistribution\b|client service|\bs&t\b", re.I)


_VERTRIEB_OUI = re.compile(r"(?i)pitch|kunden(?:meeting|termin|veranstaltung|betreuung|pr[äa]sentation)|investoren|institutionell|vertriebs(?:team|unterst)|client")
_VERTRIEB_CADRE = re.compile(r"(?i)asset management|fonds|\betf|kapitalmarkt|zertifikat|investmentprodukt|derivat|markets")
_VERTRIEB_NON = re.compile(r"(?i)privatkunden|filial|retail|versicherung|bauspar|baufinanz|gesch[äa]ftsstelle|online[- ]?vertrieb")


def vertrieb_marches(o):
    """« Vertrieb » (vente) : un poste de sales seulement si les missions parlent de clients et de produits de marché ou d'asset management, jamais en banque de détail."""
    t, m = o.get("title", "") or "", " ".join(o.get("missions") or [])
    return bool(re.search(r"(?i)\bvertrieb", t) and _VERTRIEB_OUI.search(m) and _VERTRIEB_CADRE.search(t + " " + m) and not _VERTRIEB_NON.search(t + " " + m))


def sales_level(o):
    t = o.get("title", "") or ""
    if vertrieb_marches(o):
        return "sales"
    if NOT_SALES_RE.search(t) and not re.search(r"sales (?:assistant|trader|& trading|and trading)", t, re.I):
        return None
    if re.search(r"assistant\w* sales|sales assistant", t, re.I):  # « Assistant Sales » : toujours un vrai sales
        return "sales"
    if SALES_EXCL_RE.search(t):  # recherche, M&A, marketing, banque de détail… sauf « Assistant Sales – Marketing produits structurés »
        return "probable" if re.search(r"\bsales\b", t, re.I) and re.search(r"marketing", t, re.I) and not re.search(r"research|recherche|coverage|m&a|advisory", t, re.I) else None
    if SALES_STRICT_RE.search(t):
        if SALES_LIKE_EXCLUDE.search(t):
            return "probable"
        # vente hors marchés et hors gestion d'actifs (origination de grains, directeur commercial, réseau de distribution…)
        if re.search(r"origination|\bgrain|chief sales officer|sales (?:and|&) distribution", t, re.I) and not \
                re.search(r"market|trading|equit|fixed income|\bfx\b|rates|derivativ|asset management|investment management|\bfunds?\b|wealth", t, re.I):
            return "probable"
        return "sales"
    if re.search(r"\bdistribution\b", t, re.I) and o.get("structure") == "Asset manager" and not SALES_LIKE_EXCLUDE.search(t):
        return "sales"
    a = o.get("ai") or {}
    if (SALES_PROBABLE_RE.search(t) and not SALES_LIKE_EXCLUDE.search(t)) or o.get("sales_page") or a.get("sales"):
        return "probable"
    return None


def fallback_role(t):
    if re.search(r"research|recherche|analyst.*equit|sell[- ]side", t, re.I):
        return "Recherche"
    if re.search(r"\bm&a\b|mergers|advisory|corporate finance|coverage|investment banking|banque d.affaires|\becm\b|\bdcm\b|leveraged", t, re.I):
        return "M&A / Advisory"
    if re.search(r"marketing|communication", t, re.I):
        return "RH / Communication"
    for n, rx in ROLES_RE:
        if n not in ("Sales", "Sales & Trading") and rx.search(t):
            return n
    return "Autre"


DESKS = [
    ("Dérivés actions", r"equity derivatives|d[ée]riv[ée]s (?:sur )?actions|\beqd\b|equity (?:exotics|flow derivatives)"),
    ("Actions", r"cash equit|\bequit(?:y|ies)\b(?! research| capital| derivatives)|\bactions\b(?! de )|\bdelta one\b"),
    ("Taux", r"\brates\b|\btaux\b|fixed income|\bficc?\b|obligat|\bbonds?\b|govies|interest rates?|\bsovereign"),
    ("Crédit", r"\bcredit\b(?! analys| risk)|\bcr[ée]dit\b(?! agricole| mutuel| risk)|high yield|investment grade|\bcds\b|\babs\b|securiti[sz]ation"),
    ("Change (FX)", r"\bfx\b|forex|foreign exchange|march[ée] des changes|desk de change|\bdevises\b"),
    ("Matières premières", r"commodit|mati[èe]res premi|energy trading|power trading|\boil\b|\bgas\b|\bmetals?\b|\bagri\w*|\blng\b|\bcarbon\b"),
    ("Produits structurés", r"structured (?:products|solutions?|notes|investment)|produits structur|solutions structur|\bsps\b"),
    ("Cross-asset / multi-actifs", r"cross[- ]asset|multi[- ]asset|multi[- ]actifs"),
    ("Monétaire / repo", r"\brepo\b|money markets?|march[ée] mon[ée]taire|short[- ]term interest"),
    ("Financement de titres / prime", r"prime (?:brokerage|services|finance)|securities (?:lending|financing)|financement de titres"),
    ("Crypto / actifs numériques", r"crypto|digital assets?|actifs num[ée]riques|bitcoin|blockchain"),
    ("Dérivés (autres)", r"\bderivatives\b|d[ée]riv[ée]s|\boptions\b|\bswaps?\b|\bfutures\b"),
]
DESKS_RE = [(n, re.compile(rx, re.I)) for n, rx in DESKS]


def find_desks(text):
    found = [n for n, rx in DESKS_RE if rx.search(text or "")]
    if "Dérivés actions" in found and "Actions" in found:
        found.remove("Actions")
    if len(found) > 1 and "Dérivés (autres)" in found:
        found.remove("Dérivés (autres)")
    return found


def is_sales_offer(o):
    a = o.get("ai")
    if a and "sales" in a:  # l'IA a lu l'annonce : c'est elle qui tranche
        return bool(a["sales"])
    return is_true_sales(o.get("title", "")) or bool(o.get("sales_page"))


SALES_CHECKS_PER_RUN = 150


async def check_sales(offers, first=()):
    """Ouvre la page des offres « marchés » dont l'intitulé ne dit pas sales, pour repérer les vrais postes de sales
    écrits autrement (ex. « Global Markets – Fixed Income Intern » avec « assister l'équipe sales » dans le texte)."""
    first = {id(o) for o in first}
    todo = [o for o in offers if not o.get("sales_checked") and not o.get("missing") and o.get("sales_fail", 0) < 3 and not is_true_sales(o.get("title", ""))
            and SALES_CANDIDATE_TITLE.search(o.get("title", "")) and not SALES_EXCLUDE_TITLE.search(o.get("title", ""))]
    todo.sort(key=lambda o: (id(o) not in first, not o.get("front_office"), o.get("first_seen", "")))
    todo = todo[:100000 if MANUAL else SALES_CHECKS_PER_RUN]
    sem = asyncio.Semaphore(16)
    hits = 0

    async def one(o):
        nonlocal hits
        async with sem:
            try:
                desc, _ = await asyncio.wait_for(asyncio.to_thread(detail_text, o), 25)
            except Exception:
                o["sales_fail"] = o.get("sales_fail", 0) + 1
                return
            o["sales_checked"] = 1
            if desc and sales_from_text(desc):
                o["sales_page"], hits = True, hits + 1
    await asyncio.gather(*(one(o) for o in todo))
    print(f"Pages lues pour repérer les postes de sales : {len(todo)} — sales trouvés : {hits}")


QUIET_START, QUIET_END = 23, 7  # pas de notification la nuit : elles arrivent à 7 h


def quiet_headers():
    """En-tête ntfy « At » qui retarde la livraison à 7 h (heure de Paris) si on est entre 23 h et 7 h."""
    from zoneinfo import ZoneInfo
    paris = NOW.astimezone(ZoneInfo("Europe/Paris"))
    if QUIET_END <= paris.hour < QUIET_START:
        return {}
    wake = paris.replace(hour=QUIET_END, minute=0, second=0, microsecond=0)
    if paris.hour >= QUIET_START:
        wake += timedelta(days=1)
    return {"At": str(int(wake.timestamp()))}


NOTIFIED_FILE = ROOT / "site" / "notified.json"
WITNESSES = [  # offres témoins : doivent toujours être dans le tracker tant qu'elles sont en ligne
    {"name": "Nomura – Structured Solution Sales Paris", "company": "Nomura", "pattern": r"structured solution sales.*paris"},
    {"name": "Morgan Stanley – IM Off-cycle Global Sales Amsterdam", "company": "Morgan Stanley", "pattern": r"off[- ]?cycle.*global sales.*amsterdam", "url": "https://morganstanley.tal.net/vx/candidate/so/pm/1/pl/1/opp/22242"},
]


def is_cesure_start(o):
    """Peut débuter entre juillet et septembre 2027 (une des sessions suffit), quel que soit le pays."""
    return any(re.match(r"2027-0[789]$", x or "") for x in (o.get("starts") or [o.get("start")]))


def ntfy_title(t, default="Stage Radar"):
    """Titre de notification en UTF-8 (les en-têtes HTTP bruts cassent les accents : « source � vérifier »)."""
    t = (t or "")[:120] or default
    try:
        t.encode("ascii")
        return t
    except UnicodeEncodeError:
        return "=?UTF-8?B?" + base64.b64encode(t.encode("utf-8")).decode() + "?="


def offer_link(o):
    """Lien de notif : la fiche de l'offre sur le site perso (sinon l'annonce)."""
    return f"{SITE_URL.rstrip('/')}/#o={o['id']}" if SITE_URL else o["url"]


def ntfy_send(topic, title, body, click=None, priority=None, tags="briefcase", actions=None):
    hdr = {"Title": ntfy_title(title), "Tags": tags, **quiet_headers()}
    if click:
        hdr["Click"] = click
    if actions:
        hdr["Actions"] = actions
    if priority:
        hdr["Priority"] = str(priority)
    req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=body.encode(), method="POST", headers=hdr)
    with urllib.request.urlopen(req, timeout=20) as r:
        return 200 <= r.status < 300


VILLES_A_CORRIGER = {"Mehrere Standorte": "Plusieurs villes", "deutschlandweit Deutschland": "Plusieurs villes", "Montral": "Montréal", "Nijmegen\\": "Nijmegen", "Les ARCS": "Les Arcs", "China": "Chine", "Colombia": "Colombie", "United Kingdom": "Royaume-Uni",
                     "United States": "États-Unis", "US Company": "États-Unis", "North Carolina": "Caroline du Nord",
                     # métier, service ou code de bâtiment lu à la place de la ville
                     **dict.fromkeys(("Mufg", "Act", "Cdr", "Wp", "Bois", "Anti Financial Crime", "Financial Sanctions", "Rendicontazione ALM", "Quality Food Safety",
                                      "Gestion de patrimoine", "Services bancaires canadiens", "Digital"), "Non précisée")}
ELARGI = {"Société Générale": "2026-12-31", "UniCredit": "2026-12-29"}
RELU_AVANT = "2026-12-24T23:26:00+00:00"  # offres repérées avant la relecture générale des dates : déjà traitées
NOTIF_ERREUR = {"b948036d356d"}  # BNP « Sales Support Officer » (CDD) : n'aurait jamais dû être notifiée
SNAP_KEYS = ("title", "title_fr", "company", "city", "url", "start", "starts", "start_p", "duration", "role", "structure", "first_seen", "published")
# offres notifiées puis retirées avant que le journal ne garde leur fiche (relues dans l'historique du dépôt)
NOTIF_SEED = {
    "42f95632e8e5": {"title": "Internship – Fixed Income Sales and Trading (f/m/x)", "company": "Deutsche Bank", "city": "Zurich", "duration": "3-6 mois",
                     "url": "https://db.wd3.myworkdayjobs.com/en-US/DBWebsite/job/Zrich-Uraniastrasse-9/Internship---Fixed-Income-Sales-and-Trading--f-m-x-_R0457690",
                     "first_seen": "2026-12-21T18:31:44+00:00"},
    "c8367690dd3b": {"title": "2028 Summer Analyst Program – Global Markets Sales, Trading (New York)", "company": "TD", "city": "New York",
                     "url": "https://td.wd3.myworkdayjobs.com/en-US/TD_Bank_Careers/job/New-York-New-York/XMLNAME-2028-Summer-Analyst-Program---Global-Markets-Sales--Trading--New-York-_R_1526976-1",
                     "first_seen": "2026-12-23T15:59:04+00:00"},
}


def journal_entries(journal, offers):
    """Chaque notif : {"t": date d'envoi, "o": fiche courte}. La fiche suit l'offre tant qu'elle est là, puis reste telle quelle."""
    by = {o["id"]: o for o in offers}
    out = {}
    for k, v in journal.items():
        if k in NOTIF_ERREUR:
            continue
        v = {"t": v} if isinstance(v, str) else dict(v)
        if v["t"].startswith("2026-12-22T00:26:03"):
            v["old"] = 1  # envoyées par l'ancien système : date exacte non gardée
        if k in by:
            v["o"] = {x: by[k][x] for x in SNAP_KEYS if by[k].get(x)}
        elif not v.get("o") and k in NOTIF_SEED:
            v["o"] = NOTIF_SEED[k]
        out[k] = v
    return out


def hors_cesure(o):
    """Ma césure finit en juin 2028 : pas de notif perso pour un stage qui commence en juin 2028 ou après, ni pour un titre « 2028 » sans date."""
    st_ = [x for x in (o.get("starts") or [o.get("start")]) if x and x != "asap"]
    t = o.get("title", "")
    return min(st_) >= "2028-06" if st_ else bool(re.search(r"\b20(?:2[89]|3\d)\b", t) and not re.search(r"\b2027\b", t))


def notify_journal(offers):
    """Notifie après l'enregistrement, d'après un journal (site/notified.json) : une seule notif par offre,
    réessai au passage suivant si l'envoi échoue. Les sales qui peuvent débuter en juillet-septembre 2027 passent en priorité haute."""
    from zoneinfo import ZoneInfo
    topic = os.environ.get("NTFY_TOPIC")
    try:
        journal = json.loads(NOTIFIED_FILE.read_text(encoding="utf-8"))
    except Exception:
        journal = None
    try:
        al = json.loads((OFFERS_FILE.parent / "alerts.json").read_text(encoding="utf-8"))
    except Exception:
        al = {}
    recent = (NOW - timedelta(days=4)).isoformat()
    cand = []
    for o in offers:
        if o.get("no_notif") or o.get("dup_of") or o.get("closed") or o.get("unconf") or o.get("baseline") or o.get("missing") or (o.get("first_seen") or "") < max(recent, RELU_AVANT):
            continue
        if o.get("past_prog") or o.get("is_event") or hors_cesure(o):
            continue
        why = None
        st_all = [x for x in start_months(o) if x != "asap"]
        if re.search(r"new analyst|full[- ]time|\bcdi\b|permanent", o.get("title", ""), re.I) or \
                (st_all and max(st_all) < NOW.strftime("%Y-%m")):  # emploi, ou stage qui a déjà commencé : pas de notif
            continue
        if o.get("sales_level") == "sales":
            a = o.get("ai") or {}
            why = "poste de sales" + (f" · {a.get('desk')}" if a.get("desk") and a.get("desk") != "-" else "")
        elif not al.get("sales_only", True):
            if o["company"] in al.get("companies", []):
                why = o["company"]
            else:
                why = next((f.get("name", "alerte") for f in al.get("filters", []) if alert_match(o, f.get("s", {}))), None)
            if not why and al.get("all_fo") and o.get("front_office"):
                why = "front office"
        if why:
            cand.append((o, why))
    if journal is None:  # premier passage avec le journal : on considère comme déjà envoyées les offres déjà notifiées par l'ancien système
        journal = {o["id"]: iso(NOW) for o, _ in cand}
        cand = []
    todo = [(o, w) for o, w in cand if o["id"] not in journal]
    todo.sort(key=lambda x: not (is_cesure_start(x[0]) and "sales" in x[1]))
    sent = failed = 0
    for o, why in todo[:25]:
        if not topic:
            break
        prio = is_cesure_start(o) and "sales" in why
        pub = o.get("published")
        when = "publiée le " + datetime.fromisoformat(pub).strftime("%d/%m") if pub else "date de publication inconnue"
        start = " / ".join(o.get("start_p") or o.get("starts") or ([o["start"]] if o.get("start") else []))
        langs_ = ", ".join(o.get("langs") or [])
        body = ((f"({strip_gender(o['title'])})\n" if o.get("title_fr") else "") + f"{o['company']} · {o.get('city') or ''}" + (f" · début {start}" if start else "") +
                (f"\n⚠ {langs_} requis" if langs_ else "") +
                f"\n{when} · repérée à {NOW.astimezone(ZoneInfo('Europe/Paris')).strftime('%H:%M')}\nAlerte : {why}" +
                ("\n★ Peut débuter entre juillet et septembre 2027" if prio else ""))
        try:
            ntfy_send(topic, ("★ " if prio else "") + (o.get("title_fr") or o["title"]), body, click=offer_link(o),
                      actions=f"view, Annonce, {o['url']}" if SITE_URL else None,
                      priority=5 if prio else None, tags="rotating_light,moneybag" if prio else "briefcase")
            journal[o["id"]] = {"t": iso(NOW), "why": why}
            sent += 1
        except Exception as e:
            failed += 1
            print(f"ntfy : {e} (réessai au prochain passage)")
    journal = journal_entries(journal, offers)  # historique gardé en entier (bouton « Alertes » du site)
    NOTIFIED_FILE.write_text(json.dumps(journal, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Notifications : {sent} envoyées, {failed} en échec, {max(0, len(todo) - 25)} reportées" + (" (livrées à 7 h)" if quiet_headers() else ""))


MARCHE = {"Sales", "Sales probable", "Sales & Trading", "Trading", "Structuration", "Quant / Strats", "Recherche", "Marchés de capitaux"}
ENTREPRISE = {"M&A / Advisory", "Financement / Crédit", "Private equity / Dette privée", "Finance / Contrôle"}


def write_home(offers, status):
    """site/accueil.json : les compteurs affichés sur la page d'entrée (stages ouverts par mois de début et par famille)."""
    vis = [o for o in offers if not (o.get("closed") or o.get("dup_of") or o.get("unconf") or o.get("past_prog") or o.get("is_event") or o.get("missing"))]
    fam = lambda o: 0 if o.get("role") in MARCHE else 1 if o.get("role") in ENTREPRISE else 2
    y, m, mois = NOW.year, NOW.month, {}
    for k in range(12):
        m += 1
        if m > 12:
            y, m = y + 1, 1
        mois[f"{y}-{m:02d}"] = [0, 0, 0]
    cat = [0, 0, 0]
    for o in vis:
        cat[fam(o)] += 1
        if o.get("start") in mois:
            mois[o["start"]][fam(o)] += 1
    out = {"total": len(vis), "societes": len(status), "cat": cat, "gestion": sum(o.get("role") in ("Banque privée / Wealth", "Gestion d'actifs") for o in vis), "maj": iso(NOW), "mois": [[k, *v] for k, v in mois.items()]}
    (OFFERS_FILE.parent / "accueil.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")


def notify_guests(offers):
    """Notifs des personnes invitées : chacune ses filtres et son canal. Rien de personnel n'est écrit dans le dépôt ni dans le journal du robot."""
    base, ask, key = os.environ.get("ACCES_URL"), os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL"), os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not (base and ask and key):
        return
    from zoneinfo import ZoneInfo
    base = base.strip().rstrip("/")
    try:  # GitHub signe un jeton qui prouve que c'est bien ce robot (aucune clé à garder)
        req = urllib.request.Request(ask + "&audience=stage-radar", headers={"Authorization": "Bearer " + key})
        tok = json.loads(urllib.request.urlopen(req, timeout=20).read())["value"]
        hdr = {"Authorization": "Bearer " + tok, "User-Agent": "sync-utils", "Content-Type": "application/json"}
        people = json.loads(urllib.request.urlopen(urllib.request.Request(base + "/robot", headers=hdr), timeout=30).read())
    except Exception as e:
        print(f"Invités : alertes illisibles ({type(e).__name__} {getattr(e, 'code', '')})")
        return
    recent, sent, n = (NOW - timedelta(days=4)).isoformat(), {}, 0
    essais, lus = [], []
    try:  # avis laissés par les invités : notif sur le téléphone de l'administrateur (rien dans le journal)
        for a in json.loads(urllib.request.urlopen(urllib.request.Request(base + "/robot?avis=1", headers=hdr), timeout=30).read()):
            if os.environ.get("NTFY_TOPIC"):
                ntfy_send(os.environ["NTFY_TOPIC"], f"Avis de {a['de']}", a["x"][:1500], click=base + "/gestion#avis", tags="speech_balloon")
                lus.append(a["t"])
    except Exception as e:
        print(f"Avis : lecture ou envoi raté ({type(e).__name__}), réessai au prochain passage")
    for g in people:
        since = datetime.fromtimestamp(g.get("depuis", 0) / 1000, timezone.utc).isoformat()
        done = set(g.get("deja") or [])
        if g.get("essai"):  # la personne a cliqué sur « Envoyer un essai »
            try:
                ntfy_send(g["canal"], "Tes notifs marchent", "Tu recevras ici les nouvelles offres qui correspondent à tes alertes.", click=base, tags="white_check_mark")
                essais.append(g["id"])
            except Exception as e:
                print(f"Invités : essai raté ({type(e).__name__}), réessai au prochain passage")
        for o in offers:
            if o["id"] in done or o.get("no_notif") or o.get("dup_of") or o.get("closed") or o.get("unconf") or o.get("past_prog") or o.get("is_event") or o.get("baseline") or o.get("missing") \
                    or (o.get("first_seen") or "") < max(recent, RELU_AVANT, since):
                continue
            why = o["company"] if o["company"] in g["companies"] else next(
                (str(f.get("name") or "alerte") for f in g["filters"] if alert_match(o, f.get("s") or {})), None)
            if not why or len(sent.get(g["id"], {})) >= 15:
                continue
            start = " / ".join(o.get("start_p") or o.get("starts") or ([o["start"]] if o.get("start") else []))
            pub = o.get("published")
            body = f"{o['company']} · {o.get('city') or ''}" + (f" · début {start}" if start else "") + (f" · {o['duration']}" if o.get("duration") else "") + \
                   "\n" + ("publiée le " + datetime.fromisoformat(pub).strftime("%d/%m") if pub else "date de publication inconnue") + \
                   f" · repérée à {NOW.astimezone(ZoneInfo('Europe/Paris')).strftime('%H:%M')}\nAlerte : {why}"
            try:
                ntfy_send(g["canal"], o.get("title_fr") or o["title"], body, click=f"{base}/#o={o['id']}", actions=f"view, Annonce, {o['url']}", tags="briefcase")
            except Exception as e:
                print(f"Invités : envoi raté ({type(e).__name__}), réessai au prochain passage")
                continue
            sent.setdefault(g["id"], {})[o["id"]] = {"t": iso(NOW), "why": why, "o": {x: o[x] for x in SNAP_KEYS if o.get(x)}}
            n += 1
    if sent or essais or lus:
        for k in range(3):
            try:
                urllib.request.urlopen(urllib.request.Request(base + "/robot", data=json.dumps({**sent, "_essais": essais, "_avis": lus}).encode(), method="POST", headers=hdr), timeout=30)
                break
            except Exception as e:
                print(f"Invités : historique non enregistré ({type(e).__name__})")
                time.sleep(3)
    print(f"Invités : {len(people)} avec alertes, {n} notifs envoyées, {len(essais)} essais")


def notify_drops(dropped, accepted=()):
    topic = os.environ.get("NTFY_TOPIC")
    if not topic or not (dropped or accepted):
        return
    lines = [f"{c} : {a} offres lues au lieu de {b} — anciennes offres gardées 24 h" for c, a, b in dropped]
    lines += [f"{c} : baisse confirmée ({a} au lieu de {b}), liste mise à jour" for c, a, b in accepted]
    # plus de notification pour ça (c'était du bruit) : les anciennes offres restent 24 h et le détail est dans « Sociétés »
    print("Baisse de source (sans notification) : " + " ; ".join(lines))


def check_witnesses(offers):
    """Offres témoins : alerte si l'une manque au tracker alors que sa page est encore en ligne."""
    topic = os.environ.get("NTFY_TOPIC")
    for w in WITNESSES:
        rx = re.compile(w["pattern"], re.I)
        hits = [o for o in offers if o["company"] == w["company"] and rx.search(o.get("title", ""))]
        live = [o for o in hits if not o.get("missing")]
        if live:
            print(f"Témoin présent : {w['name']}")
            continue
        url = (hits[0]["url"] if hits else w.get("url"))
        online = False
        if url:
            try:
                html = fetch_page(url) or ""
                online = bool(html) and not re.search(r"no longer (available|accepting)|job not found|position (has been )?filled|closed|expired", html, re.I)
            except Exception:
                online = False
        print(f"Témoin absent : {w['name']} — page {'encore en ligne' if online else 'fermée ou inconnue'}")
        if online and topic:
            try:
                ntfy_send(topic, "Offre témoin absente du tracker", f"{w['name']} n'est plus dans le tracker alors que l'annonce est en ligne.",
                          click=url, priority=4, tags="warning")
            except Exception as e:
                print(f"ntfy : {e}")


def notify(new):
    from zoneinfo import ZoneInfo
    """Notification téléphone (appli gratuite ntfy) pour chaque nouvelle offre qui correspond à une alerte du site.
    Le topic est dans le secret GitHub NTFY_TOPIC ; les alertes dans site/alerts.json (réglées depuis le site)."""
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        return
    try:
        al = json.loads((OFFERS_FILE.parent / "alerts.json").read_text(encoding="utf-8"))
    except Exception:
        al = {}
    sel = []
    for o in new:
        if o.get("baseline") or o.get("past_prog") or o.get("is_event") or o.get("unconf"):
            continue
        if hors_cesure(o):
            continue
        if al.get("sales_only", True):  # réglage par défaut : uniquement les vrais postes de sales
            if is_sales_offer(o):
                a = o.get("ai") or {}
                why = "poste de sales" + (f" · {a.get('desk')}" if a.get("desk") and a.get("desk") != "-" else "")
                sel.append((o, why))
            continue
        why = None
        if o["company"] in al.get("companies", []):
            why = o["company"]
        else:
            why = next((f.get("name", "alerte") for f in al.get("filters", []) if alert_match(o, f.get("s", {}))), None)
        if not why and al.get("all_fo") and o.get("front_office"):
            why = "front office"
        if why:
            sel.append((o, why))
    cap = 25 if al.get("sales_only", True) else 8
    for o, why in sel[:cap]:
        pub = o.get("published")
        when = "publiée le " + datetime.fromisoformat(pub).strftime("%d/%m") if pub else "date de publication inconnue"
        body = f"{o['company']} · {o.get('city') or ''}\n{when} · repérée à {NOW.astimezone(ZoneInfo('Europe/Paris')).strftime('%H:%M')}\nAlerte : {why}"
        req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=body.encode(), method="POST",
                                     headers={"Title": ntfy_title(o["title"], "Nouvelle offre"),
                                              "Click": o["url"], "Tags": "briefcase", **quiet_headers()})
        try:
            urllib.request.urlopen(req, timeout=20)
        except Exception as e:
            print(f"ntfy : {e}")
    if len(sel) > cap:
        req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=f"… et {len(sel) - cap} autres offres sur le site".encode(),
                                     method="POST", headers={"Title": "Autres nouvelles offres", **({"Click": SITE_URL} if SITE_URL else {}), **quiet_headers()})
        try:
            urllib.request.urlopen(req, timeout=20)
        except Exception as e:
            print(f"ntfy : {e}")
    print(f"Notifications envoyées : {min(len(sel), cap)}" + (" (livrées à 7 h)" if quiet_headers() else ""))


if __name__ == "__main__":
    code = asyncio.run(run())
    if FULL and not LOCAL:
        try:  # contrôle automatique : ne modifie rien, écrit site/drive/controle.json
            import controle
            sys.argv = sys.argv[:1]
            controle.main()
        except Exception as e:
            print("Contrôle ignoré :", e)
    sys.exit(code)
