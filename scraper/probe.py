"""Exploration (à la demande) : teste des sources candidates. N'écrit rien sur le site. (rendered_html)"""
import asyncio, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scrape as S, events as E
from playwright.async_api import async_playwright
OUT = Path("/tmp/essai"); OUT.mkdir(exist_ok=True); R = []
def p(*a): R.append(" ".join(str(x) for x in a)); (OUT / "essai2.txt").write_text("\n".join(R), encoding="utf-8")
C = [
 dict(g=1, name="Bloomberg", type="html", link_pattern="/careers/JobDetail/", urls=["https://bloomberg.avature.net/careers/SearchJobs/intern", "https://bloomberg.avature.net/careers/SearchJobs/internship"], offset_param="jobOffset", offset_step=12, max_pages=20),
 dict(g=1, name="Rabobank", type="html", link_pattern="^/en/job/", urls=["https://rabobank.jobs/en/jobs/?experience=internship", "https://rabobank.jobs/en/jobs/?search=internship", "https://rabobank.jobs/en/jobs/?q=stage", "https://rabobank.jobs/en/expertise/student-and-starter/"]),
 dict(g=1, name="Rabobank nav", type="links", link_pattern="^/en/job/", urls=["https://rabobank.jobs/en/jobs/?experience=internship"]),
 dict(g=1, name="Leonteq", type="links", link_pattern=".", urls=["https://www.leonteq.com/careers"]),
 dict(g=1, name="BBVA nav", type="links", link_pattern="/job/", urls=["https://bbva.wd3.myworkdayjobs.com/es/BBVA?q=becas"]),
 dict(g=1, name="CIBC nav", type="links", link_pattern="/job/", urls=["https://cibc.wd3.myworkdayjobs.com/campus"]),
 dict(g=2, name="Schroders", type="oracle_hcm", host="https://ekbq.fa.em2.oraclecloud.com", site_number="CX_2", keywords=["intern", "internship", "working student", "summer", "placement", "insight"]),
 dict(g=2, name="Pictet", type="links", link_pattern=".", urls=["https://career012.successfactors.eu/career?company=banquepict&career_ns=job_listing_summary&navBarLevel=JOB_SEARCH"]),
 dict(g=2, name="Allianz GI", type="phenom", base="https://careers.allianz.com/global/en", keywords=["allianz global investors intern", "allianzgi internship", "allianz global investors praktikum", "allianz global investors working student"]),
 dict(g=2, name="DWS nav", type="links", link_pattern="(career|job)", urls=["https://group.dws.com/en/careers/", "https://group.dws.com/careers"]),
 dict(g=3, name="Mercuria", type="links", link_pattern="/(job|vacanc|career)", urls=["https://mercuria.com/careers/"]),
 dict(g=3, name="Mercuria jobs", type="links", link_pattern="/job/", urls=["https://mercuria.com/vacancies/", "https://mercuria.com/careers/current-vacancies/"]),
 dict(g=3, name="Evercore", type="atom", urls=["https://evercore.tal.net/vx/candidate/jobboard/vacancy/2/feed"]),
 dict(g=3, name="Evercore évén.", type="atom", urls=["https://evercore.tal.net/vx/mobile-0/appcentre-1/candidate/jobboard/vacancy/1/feed"]),
 dict(g=3, name="Moelis", type="atom", urls=["https://moelis-careers.tal.net/vx/mobile-0/appcentre-1/brand-4/candidate/jobboard/vacancy/2/feed"]),
 dict(g=3, name="Moelis évén.", type="atom", urls=["https://moelis-careers.tal.net/vx/mobile-0/appcentre-1/brand-4/candidate/jobboard/vacancy/1/feed"]),
 dict(g=3, name="PJT nav", type="links", link_pattern="/job/", urls=["https://pjtpartners.wd1.myworkdayjobs.com/Students", "https://pjtpartners.wd1.myworkdayjobs.com/Studentevents"]),
 dict(g=4, name="Vontobel", type="links", link_pattern=r"/careers/open-positions/\d+-", urls=["https://www.vontobel.com/en/about-vontobel/careers/open-positions/"]),
 dict(g=4, name="Tradition", type="links", link_pattern=r"/careers", urls=["https://www.tradition.com/careers/launching-your-career.aspx", "https://www.tradition.com/careers/human-resources.aspx"]),
]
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
        for u in ["https://www.leonteq.com/careers", "https://group.dws.com/en/careers/", "https://mercuria.com/careers/", "https://www.tradition.com/careers/launching-your-career.aspx", "https://careers.cib.bnpparibas/spring-insight/",
                  "https://careers.cib.bnpparibas/students-graduates/", "https://em-lyon.com/fr/agenda", "https://www.imc.com/eu/events", "https://www.imc.com/eu/careers/students-graduates/programs/launchpad",
                  "https://www.rothschildandco.com/en/careers/students-and-graduates/events/", "https://career012.successfactors.eu/career?company=banquepict", "https://careers.db.com/students-graduates/events/", "https://optiver.com/recruitment-events/",
                  "https://www.optiver.com/join-us/jobs/trading/amsterdam/futurefocus-quants-2027/", "https://www.imc.com/eu/careers/students-graduates/programs", "https://ritc.rotman.utoronto.ca/", "https://www.flowtraders.com/careers/", "https://careers.societegenerale.com/en/students-graduates"]:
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
