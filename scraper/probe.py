"""Exploration (à la demande) : quelles plateformes et pages événements officielles sont lisibles. N'écrit rien sur le site."""
import concurrent.futures as F, json, re, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scrape as S, events as E
OUT = Path("/tmp/essai"); OUT.mkdir(exist_ok=True)
ATS = re.compile(r"https?://[^\"'\\<> ]*(?:myworkdayjobs|greenhouse\.io|tal\.net|oraclecloud|successfactors|smartrecruiters|avature|lever\.co|ashbyhq|icims|umantis|refline|personio|teamtailor|phenom|recsolu|workable|bamboohr|jobvite|eightfold|taleo|softgarden|prospective|beesite|csod|cornerstone|dualoo|abacus|join\.com|jobs2web)[^\"'\\<> ]*")
CO = {
 "Bloomberg": ["https://careers.bloomberg.com/job/search?el=Internships", "https://bloomberg.avature.net/careers/SearchJobs/intern", "https://bloomberg.avature.net/careers/SearchJobs/?3_56_3=1"],
 "BBVA": ["https://careers.bbva.com/", "https://careers.bbva.com/en/", "https://bbva.wd3.myworkdayjobs.com/BBVA"],
 "Rabobank": ["https://rabobank.jobs/en/", "https://rabobank.jobs/en/vacancies/", "https://rabobank.jobs/en/jobs/?experience=internship"],
 "CIBC": ["https://www.cibc.com/en/about-cibc/careers/students.html", "https://cibc.wd3.myworkdayjobs.com/campus", "https://cibc.wd3.myworkdayjobs.com/search"],
 "Leonteq": ["https://www.leonteq.com/careers", "https://www.leonteq.com/careers/open-positions", "https://www.leonteq.com/about-us/careers", "https://career.leonteq.com"],
 "Schroders": ["https://www.schroders.com/en/global/individual/careers/", "https://www.schroders.com/en/careers/", "https://careers.schroders.com/", "https://schroders.wd3.myworkdayjobs.com/Schroders"],
 "Pictet": ["https://www.pictet.com/ch/en/careers", "https://www.pictet.com/ch/en/careers/job-opportunities", "https://www.pictet.com/ch/en/careers/intership-programmes", "https://career.pictet.com"],
 "DWS": ["https://careers.dws.com/", "https://group.dws.com/careers/", "https://dws.wd3.myworkdayjobs.com/DWS"],
 "Allianz GI": ["https://careers.allianz.com/global/en/search-results?keywords=allianz%20global%20investors%20intern", "https://careers.allianz.com/en_EN.html", "https://www.allianzgi.com/en/our-firm/careers"],
 "Mercuria": ["https://mercuria.com/careers/", "https://mercuria.com/vacancies/", "https://mercuria.com/job/"],
 "Evercore": ["https://www.evercore.com/careers/students-graduates/students-graduates-europe-asia/", "https://evercore.tal.net/candidate/jobboard/vacancy/1/adv/", "https://evercore.tal.net/vx/candidate/jobboard/vacancy/2/feed"],
 "Moelis": ["https://www.moelis.com/careers/", "https://www.moelis.com/careers/students/", "https://moelis-careers.tal.net/candidate/jobboard/vacancy/1/adv/", "https://moelis.tal.net/candidate/jobboard/vacancy/1/adv/"],
 "PJT Partners": ["https://www.pjtpartners.com/careers/students", "https://www.pjtpartners.com/careers", "https://pjtpartners.wd1.myworkdayjobs.com/Students"],
 "Kepler Cheuvreux": ["https://keplercheuvreux.teamtailor.com/jobs", "https://keplercheuvreux.teamtailor.com/jobs.rss"],
 "Tradition": ["https://api.smartrecruiters.com/v1/companies/tradition/postings?limit=100", "https://www.tradition.com/careers", "https://careers.smartrecruiters.com/Tradition"],
 "Vontobel": ["https://www.vontobel.com/en/about-vontobel/careers/open-positions/", "https://www.vontobel.com/en-ch/about-vontobel/careers/open-positions/"],
}
WD = [("pjtpartners.wd1", ["Students", "Careers", "PJT_Careers"]), ("cibc.wd3", ["campus", "search"]), ("bbva.wd3", ["BBVA", "BBVACareers"]), ("schroders.wd3", ["Schroders", "External", "schroders"]),
      ("dws.wd3", ["DWS", "DWSCareers", "External"]), ("pictet.wd3", ["Pictet", "External", "careers"]), ("pictet.wd103", ["Pictet", "External"]), ("db.wd3", ["DWS", "DBWebsite"]), ("rabobank.wd3", ["jobs", "External"]), ("mercuria.wd3", ["Mercuria"])]
EV = """emlyon|https://em-lyon.com/fr/agenda
emlyon|https://em-lyon.com/agenda
emlyon|https://em-lyon.com/entreprises/employabilite/evenements-recrutement
emlyon|https://em-lyon.com/entreprises/employabilite/evenements-recrutement/evenements-recrutement-finance-conseil
emlyon|https://em-lyon.com/entreprises/employabilite/evenements-recrutement/evenements-recrutement-tous-secteurs
emlyon|https://em-lyon.com/fr/agenda/forum-paris
emlyon|https://em-lyon.com/fr/agenda/working-abroad-jobdating
emlyon|https://em-lyon.com/fr/agenda/semaine-de-lapprentissage
Euronext|https://www.euronext.com/en/trading-game
Euronext|https://www.euronext.com/en/euronext-trading-game
Euronext|https://tradinggame.euronext.com
Optiver|https://optiver.com/working-at-optiver/students-and-graduates/
Optiver|https://optiver.com/working-at-optiver/events/
Optiver|https://optiver.com/recruitment-events/
IMC|https://www.imc.com/eu/careers/students-and-graduates
IMC|https://www.imc.com/eu/events
IMC|https://www.imc.com/eu/careers/events
IMC|https://prosperity.imc.com/
BNP Paribas|https://careers.cib.bnpparibas/students-graduates/
BNP Paribas|https://careers.cib.bnpparibas/spring-insight/
BNP Paribas|https://group.bnpparibas/en/careers/students-graduates
BNP Paribas|https://group.bnpparibas/emploi-carriere/evenements
Rothschild & Co|https://www.rothschildandco.com/en/careers/students-and-graduates/
Rothschild & Co|https://www.rothschildandco.com/en/careers/students-and-graduates/insight-programmes/
Rothschild & Co|https://www.rothschildandco.com/en/careers/students-and-graduates/events/
Rothschild & Co|https://www.rothschildandco.com/en/careers/students-and-graduates/opportunities/
Flow Traders|https://www.flowtraders.com/careers/students-graduates
Flow Traders|https://www.flowtraders.com/careers/events
Jane Street|https://www.janestreet.com/join-jane-street/programs-and-events/
Citadel|https://www.citadel.com/careers/programs-and-events/
Citadel Securities|https://www.citadelsecurities.com/careers/programs-and-events/
Hudson River Trading|https://www.hudsonrivertrading.com/student-opportunities/
Hudson River Trading|https://www.hudsonrivertrading.com/events/
Jump Trading|https://www.jumptrading.com/careers/campus
DRW|https://www.drw.com/work-at-drw/campus
Five Rings|https://fiverings.com/programs/
Akuna Capital|https://akunacapital.com/events
Point72|https://careers.point72.com/events
Point72|https://point72.com/academy/
Squarepoint Capital|https://www.squarepoint-capital.com/events
Millennium|https://www.mlp.com/careers/students/
Nomura|https://www.nomura.com/europe/careers/early-careers/
Deutsche Bank|https://careers.db.com/students-graduates/events/
Deutsche Bank|https://careers.db.com/students-graduates/
HSBC|https://www.hsbc.com/careers/students-and-graduates/events
Société Générale|https://careers.societegenerale.com/en/events
Société Générale|https://careers.societegenerale.com/en/students-graduates
Natixis|https://recrutement.natixis.com/en/events
Crédit Agricole CIB|https://www.ca-cib.com/en/careers/events
Crédit Agricole CIB|https://jobs.ca-cib.com/pages/evenements
BPCE|https://recrutement.bpce.fr/evenements
Lazard|https://www.lazard.com/careers/students/
Evercore|https://www.evercore.com/careers/students-graduates/
Evercore|https://www.evercore.com/careers/students-graduates/students-graduates-europe-asia/
Moelis|https://www.moelis.com/careers/events/
Houlihan Lokey|https://hl.com/careers/students/
Jefferies|https://www.jefferies.com/careers/students-and-graduates/
Barclays|https://search.jobs.barclays/events
Bank of America|https://careers.bankofamerica.com/en-us/students/events
Bank of America|https://campus.bankofamerica.com/events.html
Citi|https://careers.citigroup.com/students/events
BlackRock|https://careers.blackrock.com/early-careers/
Fidelity International|https://careers.fidelityinternational.com/early-careers
Macquarie|https://www.macquarie.com/au/en/careers/graduates-and-interns.html
RBC|https://jobs.rbc.com/ca/en/campus-events
UniCredit|https://careers.unicredit.eu/en_GB/events
ING|https://www.ing.jobs/netherlands/students-and-graduates/events.htm
ABN AMRO|https://www.werkenbijabnamro.nl/en/events
Rabobank|https://rabobank.jobs/en/events/
Commerzbank|https://www.commerzbank.de/group/careers/events/
UBS|https://www.ubs.com/global/en/careers/early-careers/events.html
Julius Baer|https://www.juliusbaer.com/en/careers/students-and-graduates/
Standard Chartered|https://www.sc.com/en/careers/early-careers/
Schroders|https://www.schroders.com/en/global/individual/careers/early-careers/
Bloomberg|https://www.bloomberg.com/company/careers/early-career/
Bloomberg|https://www.bloomberg.com/professional/insights/education/global-trading-challenge/
Trafigura|https://www.trafigura.com/careers/graduates/
Vitol|https://www.vitol.com/careers/
TotalEnergies|https://totalenergies.com/careers/events
Engie|https://jobs.engie.com/content/Evenements/
CFA Institute|https://www.cfainstitute.org/societies/challenge
Rotman|https://ritc.rotman.utoronto.ca/
AFG|https://www.afg.asso.fr/evenements/
AMF|https://www.amf-france.org/fr/actualites-publications/evenements-de-lamf
Forum HEC|https://www.carrefourshec.com
Efma|https://www.finance-innovation.org/evenements/
Barclays|https://search.jobs.barclays/insight-days
Goldman Sachs|https://www.goldmansachs.com/careers/students/programs-and-internships
J.P. Morgan|https://www.jpmorganchase.com/careers/explore-opportunities/programs
Morgan Stanley|https://www.morganstanley.com/careers/events-aggregate""".split("\n")
def page(u):
    try:
        t = time.time(); h = S.fetch_page(u, timeout=25)
        return h, f"OK {len(h)} o {time.time()-t:.1f}s"
    except Exception as e: return "", "ERR " + str(e)[:120]
def co(name, urls):
    r = [f"\n######## {name}"]
    for u in urls:
        h, st = page(u); tt = re.search(r"<title[^>]*>(.*?)</title>", h, re.S)
        r.append(f"## {u} -> {st} | {S.clean(tt.group(1))[:90] if tt else ''}")
        r += ["   ATS " + x for x in sorted({m.split('?')[0][:170] for m in ATS.findall(h)})[:12]] if False else ["   ATS " + x for x in sorted({m.group(0)[:170] for m in ATS.finditer(h)})[:12]]
        links = sorted({(S.clean(re.sub('<[^>]+>', ' ', b))[:90], a[:150]) for a, b in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', h, re.S) if re.search(r"(?i)job|career|vacanc|intern|student|position|stage|trainee|praktik", a + b)})
        r += [f"   {b} <{a}>" for b, a in links[:45]]
        if "smartrecruiters.com/v1" in u or u.endswith(".rss"): r.append(h[:3500])
    return "\n".join(r)
def wd(t, site):
    u = f"https://{t}.myworkdayjobs.com/{site}"
    try:
        d = S.http_json(f"https://{t}.myworkdayjobs.com/wday/cxs/{t.split('.')[0]}/{site}/jobs", {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "intern"}, retries=1)
        return f"WD OK {u} total={d.get('total')} " + " ; ".join(f"{j.get('title')} ({j.get('locationsText')})" for j in d.get("jobPostings", [])[:12])
    except Exception as e: return f"WD ERR {u} {str(e)[:90]}"
def ev(l):
    c, u = l.split("|"); h, st = page(u); r = [f"\n######## {c} {u} -> {st}"]
    if h:
        L = S.html_lines(h); k = []
        for i, x in enumerate(L):
            if E.parse_dates(x) or re.search(r"(?i)\b(event|webinar|insight|spring|jobdating|forum|challenge|competition|trading game|deadline|register|open day|discovery|2027|eligib|penultimate|first[- ]year)\b", x): k.append(x[:230])
        r += ["  - " + x for x in list(dict.fromkeys(k))[:45]]
    return "\n".join(r)
with F.ThreadPoolExecutor(8) as p:
    a = list(p.map(lambda kv: co(*kv), CO.items())); b = list(p.map(lambda x: wd(*x), [(t, s) for t, ss in WD for s in ss])); c = list(p.map(ev, EV))
(OUT / "societes.txt").write_text("\n".join(a + b), encoding="utf-8"); (OUT / "evenements.txt").write_text("\n".join(c), encoding="utf-8")
