"""Exploration (à la demande) : pages d'annonces brutes pour corriger la lecture. N'écrit rien sur le site. (rendered_html)"""
import sys, json, re, time, asyncio
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, str(Path(__file__).parent))
import scrape as S, events as E
ROOT = Path(__file__).parent.parent
OUT = Path("/tmp/essai"); OUT.mkdir(exist_ok=True)
D = json.loads((ROOT / "site/offers.json").read_text())["offers"]
N = ("Bloomberg", "Rabobank", "Schroders", "Allianz GI", "DWS", "Pictet", "Evercore", "Moelis", "Vontobel", "Société Générale", "BBVA")
R = {}
def one(o):
    r = {"title": o["title"], "company": o["company"], "city": o["city"]}
    try:
        d, f = S.detail_text(o); r["desc"], r["full"] = d, f
        r["html"] = S._DESC_HTML.get(o["url"]) or re.sub(r"(?is)<(style|svg|noscript)[^>]*>.*?</\1>", "", S._PAGE_CACHE.get(o["url"], ""))[:250000]
    except Exception as e: r["err"] = str(e)[:200]
    R[o["url"]] = r
L = [o for o in D if o["company"] in N]
# Société Générale : liste complète avec la source corrigée
async def sg():
    import yaml
    from playwright.async_api import async_playwright
    cfg = yaml.safe_load((Path(__file__).parent / "essai_sources.yaml").read_text())
    src = next(c for c in cfg["sources"] if c["name"] == "Société Générale")
    async with async_playwright() as p:
        br = await p.chromium.launch(); ctx = await br.new_context(locale="fr-FR", viewport={"width": 1366, "height": 900})
        r = await S.fetch_links(ctx, src, cfg); await br.close(); return r
try:
    G = asyncio.run(sg())
except Exception as e:
    G = []; print("SG", e)
SG = []
for r in G:
    c = S.classify(r["title"], r.get("extra", ""), r.get("location", ""))
    SG.append({**r, "c": c, "pub": S.find_date(r.get("extra", ""))})
    if r["url"] not in {o["url"] for o in L}: L.append({"company": "Société Générale", "title": r["title"], "url": r["url"], "city": c["city"]})
(OUT / "sg.json").write_text(json.dumps(SG, ensure_ascii=False, default=str))
with ThreadPoolExecutor(8) as x: list(x.map(one, [o for o in L if "myworkdayjobs" not in o["url"]]))
for o in L:
    if "myworkdayjobs" in o["url"]: one(o); time.sleep(12)
(OUT / "pages.json").write_text(json.dumps(R, ensure_ascii=False))
# Schroders : toute la liste + recherches
b = []
h = "https://ekbq.fa.em2.oraclecloud.com"
for kw in ("", "Sales Activation", "Zurich", "Sales", "2356"):
    for off in range(0, 200, 25):
        try:
            d = S.http_json(f"{h}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList&finder=findReqs;siteNumber=CX_2{',keyword=' + kw.replace(' ', '%20') if kw else ''},limit=25,offset={off},sortBy=POSTING_DATES_DESC")["items"][0]
            q = d.get("requisitionList", []); b.append(f"[{kw}] offset {off} total {d.get('TotalJobsCount')} : " + " ; ".join(f"{j['Id']} {j['Title']} ({j.get('PrimaryLocation')})" for j in q))
            if len(q) < 25: break
        except Exception as e: b.append(f"[{kw}] {e}"); break
for i in ("2356", "2275"):
    for u in (f"{h}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true&finder=ById;Id=%22{i}%22,siteNumber=CX_2",):
        try: b.append(f"fiche {i} : " + json.dumps(S.http_json(u), ensure_ascii=False)[:700])
        except Exception as e: b.append(f"fiche {i} : {e}")
b.append("Capza : " + S.clean(S.fetch_page("https://capza.taleez.com/"))[:1500])
(OUT / "schroders.txt").write_text("\n".join(b))
# événements à vérifier : texte des pages
T = {}
for e in json.loads((ROOT / "site/events.json").read_text())["events"]:
    if e.get("profile_ok") is None or e["company"] == "Rothschild & Co":
        try: T[e["url"]] = E.rendered_html(e["url"])
        except Exception as x: T[e["url"]] = "ERR " + str(x)[:200]
        T[e["url"]] = e["company"] + " | " + e["title"] + "\n" + "\n".join(S.html_lines(T[e["url"]]))[:14000]
(OUT / "ev.json").write_text(json.dumps(T, ensure_ascii=False))
