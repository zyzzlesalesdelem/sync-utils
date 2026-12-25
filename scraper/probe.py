"""Exploration (à la demande) : pages d'annonces brutes. N'écrit rien sur le site."""
import sys, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scrape as S
OUT = Path("/tmp/essai"); OUT.mkdir(exist_ok=True)
D = json.loads((Path(__file__).parent.parent / "site/offers.json").read_text())["offers"]
R = {}
for o in D:
    if o["company"] in ("Schroders", "BBVA", "Rabobank"):
        r = {"title": o["title"], "company": o["company"]}
        try:
            d, f = S.detail_text(o); r["desc"] = d
            r["html"] = S._DESC_HTML.get(o["url"]) or S._PAGE_CACHE.get(o["url"], "")[:250000]
        except Exception as e: r["err"] = str(e)[:200]
        R[o["url"]] = r
        time.sleep(15 if o["company"] == "BBVA" else 2)
(OUT / "p2.json").write_text(json.dumps(R, ensure_ascii=False))
