"""Lecture d'une courte liste d'annonces à contrôler ; résultat sur la branche « relecture », jamais sur main."""
import concurrent.futures as cf, json, random, re, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scrape as S
OK = re.compile(r"(?i)\bintern|\bstag|altern(?:an|ie)|apprenti|\bv\.?i\.?e\b|\bbec|pr[áa]cticas|praktik|werkstud|student|[ée]tudiant|tiroc|est[áa]gi|\bsummer\b|off[- ]?cycle|placement|co-?op\b|spring|insight|ausbildung|c[ée]sure|стаж")

if __name__ == "__main__":
    O = [o for o in json.loads(S.OFFERS_FILE.read_text(encoding="utf-8"))["offers"] if not o.get("missing") and not o.get("past_prog")]
    A = [o for o in O if not OK.search(o["title"])]
    random.seed(20262412)
    B = random.sample([o for o in O if not o.get("start") and o.get("rd")], 20)
    res = {"douteuses": {}, "sans_date": {}}

    def one(x):
        k, o = x
        for i in range(8 if "workday" in o["url"] else 2):
            try:
                d, f = S.detail_text(o)
                raw = S._PAGE_CACHE.get(o["url"], "")
                return k, o["id"], {"u": o["url"], "d": d[:7000], "f": (S.page_no_links(raw) if raw else f or "")[:7000],
                                    "et": re.findall(r'employmentType"\s*:\s*\[?\s*"([^"]+)', raw)[:3]}
            except Exception as e:
                r = {"u": o["url"], "e": str(e)[:100]}
                time.sleep(7)
        return k, o["id"], r
    with cf.ThreadPoolExecutor(8) as ex:
        for k, i, r in ex.map(one, [("douteuses", o) for o in A] + [("sans_date", o) for o in B]):
            res[k][i] = r
    Path("/tmp/relecture.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    print(len(A), len(B), sum("e" in r for v in res.values() for r in v.values()), "erreurs")
