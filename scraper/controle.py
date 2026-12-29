"""Contrôle automatique : repère les erreurs déjà rencontrées (et celles qui leur ressemblent) après chaque passage complet.
Ne modifie jamais les offres et n'envoie aucune notif. Résultat : site/drive/controle.json et le journal du passage.
Avant de publier scrape.py : « python scraper/controle.py --cas » doit dire « 0 cas raté »."""
import json, re, sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scrape as S

SORTIE = S.ROOT / "site" / "drive" / "controle.json"
SANS_STAGE_OK = {"Capital Group", "Trafigura", "Northern Trust", "Janus Henderson"}  # sites comparés à la main le 28/12/2026 : aucun stage, c'est normal

# (société, intitulé, missions, niveau sales attendu) : chaque erreur corrigée devient un cas à ne plus jamais rater
CAS_SALES = [
    ("Société Générale", "Stage PFE – Business Analyst Finance de Marché (Sales Credit Management)", [], None),
    ("MUFG", "6 month Internship - Fixed Income Credit Sales: Jan - June 2027", [], "sales"),
    ("BNP Paribas", "Praktikum (all genders) - Vertrieb Asset Management", ["Erstellung von Pitchbooks für Kundenmeetings"], "sales"),
    ("Commerzbank", "Praktikum Vertrieb Privatkunden", ["Kundenbetreuung in der Filiale, Fonds"], None),
    ("HSBC", "Stage Assistant(e) Sale desk Derivatives Clearing Services (DCS)", [], "sales"),
    ("UniCredit", "Werkstudent Daily Banking & Sales Affairs im Team Account & Master Data (m/w/d)", [], None),
    ("Nomura", "2027 - Global Markets - Structured Solution Sales - Off Cycle Internship – Paris", [], "sales"),
    ("UBS", "2027 Internship – Institutional Client Service Switzerland – ZH", [], "sales"),
    ("DWS", "2027 Fall Internship - Client Coverage (Central) - Frankfurt", [], "sales"),
    ("Standard Chartered", "Markets Intern US 2027", [], "probable"),
]
# (société, intitulé, métier lu dans la page, métier attendu)
CAS_METIER = [
    ("Oddo BHF", "Stage Juridique Corporate & Regulatory (Juillet 2027)", "Structuration", "Autre"),
    ("BNP Paribas", "Werkstudent iOS Development (all genders)", "Structuration", "Tech / Data"),
    ("BNP Paribas", "HOME BANKING CLIENT SUPPORT INTERN", "Structuration", "Middle / Back office"),
    ("Barclays", "Banking Analyst Summer Internship Program 2028 Houston", "Structuration", "M&A / Advisory"),
    ("TD", "Actuarial Intern/Co-op (Fall 2027)", "Trading", "Autre"),
    ("UniCredit", "Praktikant Unternehmenskommunikation - interne Kommunikationsmedien (m/w/d)", "Trading", "RH / Communication"),
    ("Ardian", "Secondaries & Primaries Intern - July 2027 / Frankfurt (M/F)", "Structuration", "Private equity / Dette privée"),
    ("Natixis", "Internship - 6 months - Alternative Credit Structuring F/M", "Structuration", "Structuration"),
    ("Morgan Stanley", "2027 Fixed Income Off-Cycle Internship (Copenhagen)", "Autre", "Sales & Trading"),
    ("Jefferies", "2027 Fixed Income Off-Cycle Internship Programme - Dubai, MENA (January/February 2027)", "Autre", "Sales & Trading"),
    ("Tikehau Capital", "Internship - Fixed Income (H/F) - March 2027", "Autre", "Gestion d'actifs"),
    ("BPCE", "Stage - 6 mois - Assistant Investissements Fixed Income F/H", "Autre", "Gestion d'actifs"),
    ("Natixis", "Internship - 6 months - FO Controls on Equity and Fixed income products F/M", "Autre", "Risques"),
]
# (intitulé, débuts, bloquée pour mes notifs)
CAS_NOTIF = [("Summer Analyst", ["2028-06"], True), ("2028 Sales Summer Analyst", [], True), ("Sales Intern", ["2027-07"], False), ("2027/2028 Sales Internship", [], False)]
CAS_EVENEMENT = [("Women in Global Banking & FIC Networking Breakfast Lisbon", True), ("UK Pioneer Work Experience Programme – Summer 2027", True), ("Event Webinars and Webcast Associate", False)]
# (adresse de l'offre, ville attendue) : code de bureau devant la ville
CAS_VILLE = [("https://ing.wd3.myworkdayjobs.com/en-US/ICSGBLCOR/job/KQB-Amsterdam---Herengracht-578-58/x", "Amsterdam"), ("https://ing.wd3.myworkdayjobs.com/en-US/ICSGBLCOR/job/CDR-Amsterdam---Cedar/x", "Amsterdam"),
             ("https://ing.wd3.myworkdayjobs.com/en-US/ICSGBLCOR/job/ACT-Amsterdam---Acanthus/x", "Amsterdam"), ("https://ing.wd3.myworkdayjobs.com/en-US/ICSGBLCOR/job/WP-Rotterdam---Wilgenplas/x", "Rotterdam"),
             ("https://rbc.wd3.myworkdayjobs.com/en-US/RBC/job/BAIE-COMEAU-Quebec-Canada/x", "Baie-Comeau")]
# (phrase de l'annonce, durée en mois attendue)
CAS_DUREE = [("Enrolled in a Ph.D. or 2-year Master’s degree program in math, science, engineering", None), ("Pursuing a two-year Master's degree program in finance", None),
             ("Approximately $9bn raised in the program over twelve months ending June 2025", None),
             ("Contract type: Apprenticeship (2 years)", 24.0), ("Internship duration: 6 months", 6.0)]
# (phrase de l'annonce, début attendu) : un exemple entre parenthèses n'est pas une date
CAS_DEBUT = [("Always mention your availability period (e.g. from May 2026 to October 2026) and the purpose of your internship", None), ("Start date: January 2027", "2027-01")]
CAS_PAS_STAGE = [("Trainee", 24.0, True), ("V.I.E. - 12 months - Sales Assistant F/M - Milan", 12.0, True), ("Trainee Sales Intern", 6.0, False), ("Sales Trainee", 6.0, False)]


# points relus à la main dans l'annonce : date vraiment écrite par la société, rien à corriger
DEJA_RELU = {"ca4c0b1cc43a", "6f18aa33c96a", "54ee9828b07d", "fff3ca38ccdd", "803b94279693", "6a14abbd7404", "a44bc6eb4b1c", "368f1f1d395b", "eaca8bece0f4", "c321c1780f46",
             "368f21df33b0", "9c6eed8d43ce", "41d2e8dcf814",
             # relus le 29/12 : l'ancienne date est bien écrite dans l'annonce, encore ouverte
             "19477227e630", "c801d4d33702", "e7318271653b", "fe8ad7ff3c96", "6442af6d453a", "e2c4835bf7e2", "9ac6946151e5", "add18cee1494", "d227b62ea4b0"}


def relu(o):
    """Classement déjà décidé à la main (table CLASSEMENT_RELU)."""
    return any(o.get("company") == co and rx.search(o.get("title", "")) for co, rx, *_ in S.CLASSEMENT_RELU)


def cas():
    rates = []
    for co, t, m, att in CAS_SALES:
        o = {"id": "x", "company": co, "title": t, "missions": m, "role": "Autre", "url": "https://x"}
        o["sales_level"] = S.sales_level(o)
        S.regles_titre(o); S.classement_relu(o)
        if o.get("sales_level") != att:
            rates.append(f"sales : {co} « {t} » → {o.get('sales_level')} au lieu de {att}")
    for co, t, page, att in CAS_METIER:
        o = {"id": "x", "company": co, "title": t, "role": page, "role_src": "page", "metier": "Front office", "front_office": True, "missions": [], "url": "https://x"}
        S.regles_titre(o); S.role_page(o); S.classement_relu(o)
        if o["role"] != att:
            rates.append(f"métier : {co} « {t} » → {o['role']} au lieu de {att}")
    for t, st, att in CAS_NOTIF:
        if S.hors_cesure({"title": t, "starts": st, "start": st[0] if st else ""}) != att:
            rates.append(f"notif 2028 : « {t} » {st}")
    for t, att in CAS_EVENEMENT:
        if S.is_event_title(t) != att:
            rates.append(f"événement : « {t} »")
    for u, att in CAS_VILLE:
        if S.wd_city(u) != att:
            rates.append(f"ville : {u.split('/job/')[1]} → {S.wd_city(u)} au lieu de {att}")
    o = {"city": "Non précisée", "page_city": "Genève"}
    S.garde_ville(o)
    p = {"city": "Non précisée"}
    S.garde_ville(p, {"city": "Amsterdam"})
    if (o["city"], p["city"]) != ("Genève", "Amsterdam"):
        rates.append("ville : une ville connue est remplacée par « Non précisée »")
    if S.zone_of({"city": "Colombie", "title": "Prospecting Intern"}) != "Amérique latine":
        rates.append("zone : la Colombie n'est plus en Amérique latine")
    for t, att in CAS_DUREE:
        d = S.read_duration("Internship", t, "")
        if d[1] != att:
            rates.append(f"durée : « {t[:60]} » → {d[0] or 'rien'}")
    for t, att in CAS_DEBUT:
        d = (S.read_start("Internship", t, "") or {}).get("start")
        if d != att:
            rates.append(f"début : « {t[:60]} » → {d}")
    o = {"title": "Human Resources - Full-Time Analyst, Belfast, 2027 (2026 Summer Intern Converts Only)"}
    S.confirm_stage(o)
    if not o.get("unconf"):
        rates.append("pas un stage : embauche réservée aux anciens stagiaires")
    page = (S.ROOT / "site" / "index.html").read_text(encoding="utf-8")  # chiffres des filtres : le vrai test est scraper/test_filtres.py
    if "function compteurs(" not in page or "function railSync(s,n){poseCompteurs(s)" not in page:
        rates.append("filtres : les chiffres ne suivent plus les filtres actifs (index.html)")
    for t, d, att in CAS_PAS_STAGE:
        o = {"title": t, "dur_m": d, "sales_level": "sales"}
        S.marque_pas_stage(o)
        if bool(o.get("pas_stage")) != att:
            rates.append(f"pas un stage : « {t} »")
    return rates


def avant(heures=20):
    """Offres enregistrées il y a environ un jour, si l'historique est là."""
    try:
        f = json.loads(SORTIE.read_text(encoding="utf-8"))
        return f.get("comptes_ref") or {}, f.get("ref_le") or "", {(a["regle"], a["offre"]): a["depuis"] for a in f.get("anomalies", [])}
    except Exception:
        return {}, "", {}


def controler(J):
    O = J["offers"]
    now = datetime.now(timezone.utc)
    mois = now.strftime("%Y-%m")
    vis = [o for o in O if not (o.get("closed") or o.get("dup_of") or o.get("unconf") or o.get("past_prog") or o.get("is_event") or o.get("missing", 0) >= 2)]
    A = []

    def note(regle, o, detail=""):
        if o["id"] in DEJA_RELU:
            return
        A.append({"regle": regle, "offre": o["id"], "societe": o["company"], "titre": o["title"][:110], "detail": detail, "url": o["url"]})
    for o in vis:
        t, niv, st = o.get("title", ""), o.get("sales_level"), [x for x in S.start_months(o) if x != "asap"]
        if o.get("role") in ("Structuration", "Trading") and o.get("role_src") == "page" and not S._PAGE_TITRE_OK.search(t) and not relu(o):
            note("métier déduit de la page, intitulé sans rapport", o, o["role"])
        if niv and not o.get("missions"):
            note("sales sans missions", o, o.get("detail_err") or "")
        if not niv and re.search(r"(?i)\bsales\b|\bvertrieb|\bvente\b|\bventas\b|vendit[ae]", t) and o.get("front_office") and not S.NOT_SALES_RE.search(t) and not relu(o):
            note("intitulé de vente non classé sales", o, o.get("role") or "")
        if niv == "sales" and re.search(r"(?i)control|contr[ôo]le|operations|reporting|p&l|middle|back office|data|engineer", t) and not relu(o):
            note("sales douteux", o)
        if niv and not o.get("pas_stage") and ((o.get("dur_m") or 0) >= 18 or re.search(r"(?i)\btrainee\b|graduate program", t) and not re.search(r"(?i)intern|stage", t)):
            note("sales qui n'est peut-être pas un stage", o, o.get("duration") or "")
        if st and o.get("published") and max(st) < o["published"][:7]:
            note("début avant la publication", o, f"{max(st)} / publiée {o['published'][:10]}")
        an = re.findall(r"\b20[2-3]\d\b", t)
        if st and an and max(st)[:4] < min(an):
            note("début avant l'année de l'intitulé", o, max(st))
        c = o.get("city") or ""
        if c and c not in S.CITIES and re.search(r"(?i)\b(standorte|student|deutschland|remote|office|various|multiple|locations?|risk|sales|bank|intern)\b|\d", c):
            note("ville douteuse", o, c)
        if c in ("", "Non précisée") and (o.get("page_city") in S.CITIES or S.wd_city(o["url"]) in S.CITIES):
            note("ville connue mais affichée « Non précisée »", o, o.get("page_city") or S.wd_city(o["url"]))
        if re.fullmatch(r"[A-Z][a-z]{1,3}", c) and c not in S.CITIES and f"/{c.upper()}-" in o["url"]:  # code de bureau pris pour une ville
            note("ville douteuse", o, c)
        if o.get("role") == "Autre" and o.get("front_office") and re.search(r"(?i)fixed[- ]income|\bequit(?:y|ies)\b|global markets", t) and not relu(o):
            note("intitulé de marchés classé « Autre »", o)
        if (o.get("dur_m") or 0) >= 12 and re.search(r"(?i)\bsummer\b", t) and not re.search(r"(?i)\b(?:1[2-8]|24)\b.{0,3}(?:month|mois)|co-?op", t):
            note("durée trop longue pour un stage d'été", o, o.get("duration") or "")
        if o.get("deadline") and o["deadline"] > (now + timedelta(days=400)).strftime("%Y-%m-%d"):
            note("date limite douteuse", o, o["deadline"])
        if re.search(r"(?i)breakfast|networking|open day|insight day|webinar", t) and not S.EVENT_JOB_RE.search(t):
            note("événement affiché comme une offre", o)
    src = []
    for s in J.get("status", []):
        if s.get("ok") and s.get("found", 0) >= 30 and not s.get("kept") and s["company"] not in SANS_STAGE_OK:
            src.append(f"{s['company']} : {s['found']} annonces lues, aucun stage retenu")
        elif not s.get("ok") and s.get("ko_since") and not re.search(r"ferm[ée]", s.get("error") or ""):
            src.append(f"{s['company']} : illisible depuis le {s['ko_since'][:10]} ({(s.get('error') or '')[:60]})")
    if J.get("mac_updated") and now - datetime.fromisoformat(J["mac_updated"]) > timedelta(hours=14):
        src.append("Robot du Mac : rien reçu depuis plus de 14 h")
    cnt = {"total": len(vis), "sales": sum(bool(o.get("sales_level")) for o in vis), **{"société " + k: v for k, v in Counter(o["company"] for o in vis).items()}}
    ref, le, vues = avant()
    ecarts = [f"{k} : {ref[k]} → {cnt.get(k, 0)}" for k in ref if ref[k] >= 10 and abs(cnt.get(k, 0) - ref[k]) > 0.1 * ref[k]]
    for a in A:
        a["depuis"] = vues.get((a["regle"], a["offre"]), now.strftime("%Y-%m-%d"))
    if not le or now - datetime.fromisoformat(le) > timedelta(hours=20):
        ref, le = cnt, now.isoformat(timespec="seconds")
    return {"maj": now.isoformat(timespec="seconds"), "cas_rates": cas(), "resume": dict(Counter(a["regle"] for a in A).most_common()), "sources": src,
            "ecarts_depuis_la_veille": ecarts, "anomalies": A, "ref_le": le, "comptes_ref": ref}


def main():
    if "--cas" in sys.argv:
        r = cas()
        print("\n".join(r + [f"{len(r)} cas raté(s)"]))
        return 1 if r else 0
    R = controler(json.loads(S.OFFERS_FILE.read_text(encoding="utf-8")))
    SORTIE.parent.mkdir(parents=True, exist_ok=True)
    SORTIE.write_text(json.dumps(R, ensure_ascii=False, indent=1), encoding="utf-8")
    print("Contrôle :", len(R["cas_rates"]), "cas raté(s),", len(R["anomalies"]), "point(s) à relire", R["resume"], "| sources :", len(R["sources"]), "| écarts :", len(R["ecarts_depuis_la_veille"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
