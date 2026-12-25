"""Exploration (à la demande) : teste des sources candidates. N'écrit rien sur le site. (rendered_html)"""
import asyncio, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scrape as S, events as E
from playwright.async_api import async_playwright
OUT = Path("/tmp/essai"); OUT.mkdir(exist_ok=True); R = []
def p(*a): R.append(" ".join(str(x) for x in a)); (OUT / "essai2.txt").write_text("\n".join(R), encoding="utf-8")
C = []
def show(n, k):
    p(f"\n### {n} : {len(k)}")
    for x in k[:140]: p("  ", x)
def schroders():
    h = "https://ekbq.fa.em2.oraclecloud.com"; seen = {}
    for kw in ("", "internship"):
        for off in range(0, 400, 25):
            q = f"findReqs;siteNumber=CX_2" + (f",keyword={kw}" if kw else "") + f",limit=25,offset={off},sortBy=POSTING_DATES_DESC"
            d = S.http_json(f"{h}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList&finder={S.urllib.parse.quote(q, safe=';=,')}")
            it = d.get("items", [{}])[0]; L = it.get("requisitionList", [])
            if off == 0: p("schroders", repr(kw), "total", it.get("TotalJobsCount"), "1re page", len(L))
            for j in L: seen[str(j["Id"])] = f"{j['Id']} {j.get('Title')} | {j.get('PrimaryLocation')} | {j.get('PostedDate')}"
            if len(L) < 25: break
    show("Schroders tout", sorted(seen.values()))
def pictet():
    for u in ("https://career012.successfactors.eu/career?company=banquepict&career_ns=job_listing_summary&resultType=XML", "https://career012.successfactors.eu/career?company=banquepict&career_ns=job_listing_summary&navBarLevel=JOB_SEARCH&resultType=XML"):
        t = S.fetch_page(u, timeout=60, accept="*/*"); p("pictet xml", len(t), t[:1500].replace("\n", " ")); T = re.findall(r"<(?:JobTitle|title|Job-Title)[^>]*>(.*?)</", t, re.S); show("Pictet titres", [S.clean(x)[:120] for x in T])
        if T: break
def allianz():
    import json
    for kw in ("allianz global investors", "allianzgi"):
        h = S.fetch_page(f"https://careers.allianz.com/global/en/search-results?keywords={S.urllib.parse.quote(kw)}&from=0&s=1", timeout=40)
        d, _ = json.JSONDecoder().raw_decode(h[h.find("phApp.ddo = ") + 12:]); r = d["eagerLoadRefineSearch"]; J = r["data"]["jobs"]
        p("allianz", kw, r.get("totalHits"), json.dumps(J[0])[:1800]); show("aggs", [json.dumps(a)[:700] for a in r["data"].get("aggregations", [])])
        show("jobs", [f"{x.get('title')} | {x.get('companyName')} | {x.get('company')} | {x.get('entity')} | {x.get('location')}" for x in J])
def rabo():
    h = S.fetch_page("https://rabobank.jobs/en/jobs/", timeout=40); show("rabo filtres", sorted(set(re.findall(r'(?:name|value|href)="([^"]*(?:intern|stage|experience|level|type|page|student)[^"]*)"', h, re.I)))[:60])
    for q in ("?query=stage", "?keyword=stage", "?s=stage", "?page=2", "?experience=stage", "?experienceLevel=internship", "?careerLevel=internship", "?experience=student", "?experience=starter"):
        try: x = S.fetch_page("https://rabobank.jobs/en/jobs/" + q, timeout=40); p("rabo", q, len(x), len(set(re.findall(r'/en/job/[^"]+', x))), sorted(set(re.findall(r'/en/job/([^"/]+)', x)))[:4], S.clean(" ".join(re.findall(r"(\d+ (?:jobs|results|vacancies|vacatures))", x)[:3])))
        except Exception as e: p("rabo", q, str(e)[:80])
def xmldb():
    x = S.fetch_page("https://project-ouroboros-p-pub.s3.amazonaws.com/db/feeds/events.xml", timeout=40, accept="*/*"); p("db events", len(x), x[:6000])
def tal():
    for h in ("rothschildandco", "nomuracampus", "morganstanley", "jefferies", "fidelityinternational", "evercore", "moelis-careers", "lazard", "macquarie", "hsbccampus", "rbccm", "blackstone", "perella", "pwp", "centerview", "guggenheim", "bnpparibas", "smbc", "mufg", "standardchartered", "santander", "ubs", "db", "pictet", "mgprudential", "abrdn", "invesco"):
        for v in (1, 2):
            try:
                t = S.fetch_page(f"https://{h}.tal.net/vx/candidate/jobboard/vacancy/{v}/feed", timeout=20, accept="*/*")
                p("tal", h, v, len(t), " || ".join(S.clean(x)[:90] for x in re.findall(r"<title[^>]*>(.*?)</title>", t, re.S)[:30]))
            except Exception as e: p("tal", h, v, str(e)[:60])
async def main():
    async with async_playwright() as pw:
        b = await pw.chromium.launch(); ctx = await b.new_context(user_agent=S.UA, locale="en-GB")
        for c in C:
            try:
                r = await asyncio.wait_for(S.BROWSER[c["type"]](ctx, c, {"keywords": []}), 120) if c["type"] in S.BROWSER else await asyncio.to_thread(S.API[c["type"]], c, {"keywords": []})
                k = [x for x in r if S.is_internship(S.clean(x["title"]), x.get("extra", ""), False)]
                p(f"\n### G{c['g']} {c['name']} : lu {len(r)}, stages {len(k)}")
                for x in (k[:60] or r[:25]): p("  ", S.clean(x["title"])[:110], "|", S.clean(x.get("location") or "")[:60], "|", (x.get("published") or "")[:10], "|", x["url"][:150])
            except Exception as e: p(f"\n### G{c['g']} {c['name']} ERR {type(e).__name__} {str(e)[:200]}")
        for f in (schroders, pictet, allianz, rabo, xmldb, tal):
            try: await asyncio.to_thread(f)
            except Exception as e: p(f"\n### {f.__name__} ERR {type(e).__name__} {str(e)[:300]}")
        for u in ["https://www.dws-earlycareers.groupgti.com/", "https://www.dws-earlycareers.groupgti.com/roles", "https://retc.luiss.it/", "https://ritc.rotman.utoronto.ca/registration.asp", "https://morganstanley.tal.net/vx/lang-en-GB/mobile-0/brand-2/candidate/jobboard/vacancy/2/adv/", "https://careers.db.com/students-graduates/search-programmes/", "https://www.edhec.edu/en/agenda/edhec-forum-2027", "https://sig.com/campus-programs-events/", "https://www.optiver.com/join-us/students/programs/", "https://www.imc.com/eu/careers/students-graduates", "https://www.imc.com/eu/careers/students-graduates/programs/accelerate", "https://www.imc.com/eu/careers/students-graduates/programs/women-in-trading-and-technology",
                  "https://careers.db.com/explore-the-bank/business-overview/dws", "https://www.dws.com/careers/", "https://group.dws.com/careers-at-dws/", "https://www.allianzgi.com/en/about-us/careers", "https://rabobank.jobs/en/expertise/student-and-starter/",
                  "https://rabobank.jobs/en/events/", "https://www.commerzbank.de/group/careers/events/", "https://www.carrefourshec.com", "https://ritc.rotman.utoronto.ca/", "https://jobs.engie.com/content/Evenements/", "https://www.jpmorganchase.com/careers/events",
                  "https://www.flowtraders.com/careers/early-careers/", "https://recrutement.natixis.com/en/events", "https://www.barclays.com/careers", "https://careers.societegenerale.com/en/students-graduates", "https://www.hsbc.com/careers/students-and-graduates/events", "https://www.nomura.com/careers/", "https://www.euronext.com/en/euronext-trading-game"]:
            pg = await ctx.new_page(); net = []
            pg.on("request", lambda q: net.append(q.url) if q.resource_type in ("xhr", "fetch", "document") else None)
            try:
                rs = await pg.goto(u, wait_until="domcontentloaded", timeout=40000); await pg.wait_for_timeout(5000)
                tx = await pg.inner_text("body"); hs = [f.url for f in pg.frames][1:6]
                ln = await pg.eval_on_selector_all("a[href]", "e=>e.map(a=>[a.innerText.trim().slice(0,70),a.href.slice(0,150)])")
                p(f"\n\n@@@@ {u} -> {rs.status} {pg.url[:120]}\nCADRES {hs}\nRESEAU", *[x[:160] for x in net if re.search(r"job|career|vacan|posit|event|umantis|refline|api", x, re.I)][:14], sep="")
            except TypeError:
                p(f"\n\n@@@@ {u} -> {rs.status} {pg.url[:120]}\nCADRES {hs}\nRESEAU " + "\n  ".join([x[:160] for x in net if re.search(r"job|career|vacan|posit|event|umantis|refline|api", x, re.I)][:14]))
                p(re.sub(r"\n\s*\n+", "\n", tx)[:5000]); p("LIENS", " ; ".join(f"{a}<{h}>" for a, h in ln if re.search(r"(?i)job|career|event|program|insight|intern|posit|vacan|agenda", a + h))[:3500])
            except Exception as e: p(f"\n\n@@@@ {u} ERR {str(e)[:150]}")
            finally: await pg.close()
        await b.close()
asyncio.run(main())
