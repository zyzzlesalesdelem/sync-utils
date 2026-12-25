"""Exploration (à la demande) : teste des sources candidates. N'écrit rien sur le site. (rendered_html)"""
import asyncio, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import essai_scrape as S, yaml
from playwright.async_api import async_playwright
OUT = Path("/tmp/essai"); OUT.mkdir(exist_ok=True); R = []
def p(*a): R.append(" ".join(str(x) for x in a)); (OUT / "essai2.txt").write_text("\n".join(R), encoding="utf-8")
C = [{**c, "g": 1} for c in yaml.safe_load((Path(__file__).parent / "essai_sources.yaml").read_text(encoding="utf-8"))["sources"] if c["name"] in ("Bloomberg", "Rabobank", "Schroders", "Evercore", "Moelis", "Pictet", "DWS", "Allianz GI", "Vontobel")]
def show(n, k):
    p(f"\n### {n} : {len(k)}")
    for x in k[:140]: p("  ", x)
def schro():
    import json
    h = "https://ekbq.fa.em2.oraclecloud.com"
    for site in ("CX_2", "CX_1", "CX_1001", "CX_2001"):
        for i in (2356, 2275):
            try:
                d = S.http_json(f"{h}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true&finder=ById;Id=%22{i}%22,siteNumber={site}")
                for x in d.get("items", []): p("schro", site, i, json.dumps({k: (v if len(str(v)) < 200 else str(v)[:200]) for k, v in x.items() if re.search(r"(?i)title|date|locat|status|posting|sched", k)}, ensure_ascii=False))
                if not d.get("items"): p("schro", site, i, "vide")
            except Exception as e: p("schro", site, i, str(e)[:80])
        try:
            d = S.http_json(f"{h}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList&finder=findReqs;siteNumber={site},keyword=Sales%20Activation,limit=25"); it = d["items"][0]
            p("schro", site, "Sales Activation", it.get("TotalJobsCount"), [f"{j['Id']} {j['Title']}" for j in it.get("requisitionList", [])][:12])
        except Exception as e: p("schro", site, str(e)[:80])
def jpm():
    for h, s in (("https://jpmc.fa.oraclecloud.com", "CX_1001"), ("https://icbpjb.fa.ocs.oraclecloud.com", "LazardStudentCareers"), ("https://evht.fa.ocs.oraclecloud.eu", "CX_2001")):
        for kw in ("", "intern", "internship", "off-cycle"):
            d = S.http_json(f"{h}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList&finder=findReqs;siteNumber={s}{',keyword=' + kw if kw else ''},limit=200,sortBy=POSTING_DATES_DESC"); it = d["items"][0]
            p("oracle", s, repr(kw), "total", it.get("TotalJobsCount"), "reçu", len(it.get("requisitionList", [])))
def pxml():
    t = S.fetch_page("https://career012.successfactors.eu/career?company=banquepict&career_ns=job_listing_summary&resultType=XML", timeout=60, accept="*/*")
    a = t.split("<Job>")[1]; p("pictet champs", re.findall(r"<([A-Za-z_-]+)>", a), S.clean(re.sub(r"<Job-Description>.*?</Job-Description>", "", a, flags=re.S))[:1500])
def evs():
    import json
    x = S.fetch_page("https://project-ouroboros-p-pub.s3.amazonaws.com/db/feeds/events.xml", timeout=40, accept="*/*")
    for e in x.split("<event>")[1:]:
        g = lambda k: (re.search(rf"<{k}>(.*?)</{k}>", e, re.S) or [0, ""])[1]
        p("DB", g("event_id"), "|", g("event_name"), "|", g("event_start_date_time"), "|", g("location_location"), "|", g("country"), "|", g("event_classification"), "|", g("shown_externally"), "|", re.sub(r"<[^>]+>|\s+", " ", __import__("html").unescape(__import__("html").unescape(g("external_description"))))[:900])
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
        for f in (schro, jpm, pxml, evs):
            try: await asyncio.to_thread(f)
            except Exception as e: p(f"\n### {f.__name__} ERR {type(e).__name__} {str(e)[:300]}")
        for u in ['https://www.rotman.utoronto.ca/faculty-and-research/education-labs/bmo-financial-group-finance-research-and-trading-lab/rotman-international-trading-competition/registration/', 'https://www.rotman.utoronto.ca/faculty-and-research/education-labs/bmo-financial-group-finance-research-and-trading-lab/rotman-international-trading-competition/overview/', 'https://retc.luiss.it/registration/', 'https://retc.luiss.it/info/', 'https://www.citadel.com/careers/events/', 'https://www.citadel.com/careers/open-opportunities/?experience-filter=students&selected-job-sections=events', 'https://www.citadelsecurities.com/careers/events/', 'https://www.nomura.com/careers/early-careers/', 'https://www.nomuracampus.com/', 'https://www.cfainstitute.org/societies/challenge', 'https://www.bloomberg.com/professional/solutions/education/trading-challenge/', 'https://prosperity.imc.com/', 'https://www.janestreet.com/join-jane-street/programs-and-events/', 'https://www.sig.com/careers/fellowships/', 'https://www.hudsonrivertrading.com/student-opportunities/', 'https://drw.com/work-at-drw/campus', 'https://www.flowtraders.com/careers/', 'https://www.davincitrading.com/events', 'https://www.maven.com/careers/', 'https://careers.jefferies.com/students-and-graduates/', 'https://www.lazard.com/careers/students/', 'https://www.barclays.co.uk/careers/', 'https://search.jobs.barclays/insight-days', 'https://www.ubs.com/global/en/careers/early-careers/events.html', 'https://www.efinancialcareers.com/events', 'https://www.finance-innovation.org/evenements/', 'https://www.sfaf.com/evenements/', 'https://www.amundi.com/globaldistributor/careers', 'https://www.forumhorizonchine.com/', 'https://forum-trium.com/', 'https://www.student-career.fr/', 'https://careers.point72.com/', 'https://www.point72.com/academy/', 'https://www.blackrock.com/corporate/careers/students', 'https://careers.bankofamerica.com/en-us/students/events', 'https://campus.bankofamerica.com/events.html', 'https://group.bnpparibas/emploi-carriere/evenements', 'https://jobs.ca-cib.com/events', 'https://careers.societegenerale.com/en/events', 'https://www.hsbc.com/careers/students-and-graduates/events', 'https://www.rothschildandco.com/en/careers/students-and-graduates/opportunities/2027-uk-global-advisory-spring-insight-programme/', 'https://em-lyon.com/fr/entreprises/recruter/evenements/forums']:
            pg = await ctx.new_page(); net = []
            pg.on("request", lambda q: net.append(q.url) if q.resource_type in ("xhr", "fetch", "document") else None)
            try:
                rs = await pg.goto(u, wait_until="domcontentloaded", timeout=40000); await pg.wait_for_timeout(4000)
                tx = await pg.inner_text("body"); hs = [f.url for f in pg.frames][1:6]
                ln = await pg.eval_on_selector_all("a[href]", "e=>e.map(a=>[a.innerText.trim().slice(0,70),a.href.slice(0,150)])")
                p(f"\n\n@@@@ {u} -> {rs.status} {pg.url[:120]}\nCADRES {hs}\nRESEAU", *[x[:160] for x in net if re.search(r"job|career|vacan|posit|event|umantis|refline|api", x, re.I)][:14], sep="")
            except TypeError:
                p(f"\n\n@@@@ {u} -> {rs.status} {pg.url[:120]}\nCADRES {hs}\nRESEAU " + "\n  ".join([x[:160] for x in net if re.search(r"job|career|vacan|posit|event|umantis|refline|api", x, re.I)][:14]))
                p(re.sub(r"\n\s*\n+", "\n", tx)[:4500]); p("LIENS", " ; ".join(f"{a}<{h}>" for a, h in ln if re.search(r"(?i)job|career|event|program|insight|intern|posit|vacan|agenda", a + h))[:3500])
            except Exception as e: p(f"\n\n@@@@ {u} ERR {str(e)[:150]}")
            finally: await pg.close()
        await b.close()
asyncio.run(main())
