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
]
# (intitulé, débuts, bloquée pour mes notifs)
CAS_NOTIF = [("Summer Analyst", ["2028-06"], True), ("2028 Sales Summer Analyst", [], True), ("Sales Intern", ["2027-07"], False), ("2027/2028 Sales Internship", [], False)]
CAS_EVENEMENT = [("Women in Global Banking & FIC Networking Breakfast Lisbon", True), ("UK Pioneer Work Experience Programme – Summer 2027", True), ("Event Webinars and Webcast Associate", False)]
CAS_PAS_STAGE = [("Trainee", 24.0, True), ("V.I.E. - 12 months - Sales Assistant F/M - Milan", 12.0, True), ("Trainee Sales Intern", 6.0, False), ("Sales Trainee", 6.0, False)]


# points relus à la main dans l'annonce : date vraiment écrite par la société, rien à corriger
DEJA_RELU = {"ca4c0b1cc43a", "6f18aa33c96a", "54ee9828b07d", "fff3ca38ccdd", "803b94279693", "6a14abbd7404", "a44bc6eb4b1c", "368f1f1d395b", "eaca8bece0f4", "c321c1780f46",
             "368f21df33b0", "9c6eed8d43ce", "41d2e8dcf814"}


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
