"""Relecture à blanc : ouvre chaque annonce et garde de courts extraits autour des dates et durées, pour régler la lecture
sans toucher aux données du site. Résultat envoyé sur la branche « relecture », jamais sur main."""
import concurrent.futures as cf, json, re, sys, threading, time, urllib.error, urllib.parse
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scrape as S

KEY = re.compile(r"(?i)\b(?:" + S._MON + r")\b\.?|\b(?:mois|months?|monate?n?|mesi|meses|weeks?|semaines|wochen|settimane|semanas|quarter|quartal|trimestre|semestre|"
                 r"[qths][1-4]|summer|spring|autumn|fall|winter|été|printemps|automne|hiver|rentrée|sommer|herbst|frühjahr|estate|verano|"
                 r"start date|date de début|starttermin|eintritt|duration|durée|dauer|durata|duración|asap|as soon as|dès que|ab sofort|half|"
                 r"early 20\d\d|mid[- ]20\d\d|late 20\d\d|20\d\d-\d\d-\d\d|\d\d[./]\d\d[./]20\d\d)\b")
locks, last = defaultdict(threading.Lock), {}


def snips(t, n=30, w=90):
    out, end = [], -1
    for m in KEY.finditer(t or ""):
        a, b = max(0, m.start() - w), min(len(t), m.end() + w)
        if out and a <= end:
            out[-1][1] = b
        elif len(out) < n:
            out.append([a, b])
        else:
            break
        end = b
    return [t[a:b][:700] for a, b in out]


def one(o):
    host = urllib.parse.urlparse(o["url"]).netloc
    grp = "workday" if "myworkdayjobs" in host else host
    r = {"u": o["url"]}
    for k in range(4):
        with locks[grp]:
            w = last.get(grp, 0) + (1.2 if grp == "workday" else 0.25) - time.time()
            if w > 0:
                time.sleep(w)
            last[grp] = time.time()
        try:
            d, f = S.detail_text(o)
            raw = S._PAGE_CACHE.get(o["url"], "")
            r.update(ld=len(d or ""), lf=len(f or ""), lr=len(raw), d=snips(d), head=(d or "")[:120])
            if f != d:
                r["f"] = snips(f, 25)
            if raw and "__NEXT_DATA__" in raw and len(d or "") < 900:
                r["n"] = snips(S.clean(raw.split("__NEXT_DATA__", 1)[1]), 25)
            r.pop("e", None)
            return o["id"], r
        except Exception as e:
            r["e"] = (type(e).__name__ + " " + str(e))[:120]
            if "429" in r["e"]:
                time.sleep(15 * (k + 1))
            elif "404" in r["e"] or "410" in r["e"] or "403" in r["e"]:
                break
    return o["id"], r


if __name__ == "__main__":
    O = json.loads(S.OFFERS_FILE.read_text(encoding="utf-8"))["offers"]
    t0, res = time.time(), {}
    by = defaultdict(list)
    for o in O:
        h = urllib.parse.urlparse(o["url"]).netloc
        by["workday" if "myworkdayjobs" in h else h].append(o)
    order = [l[i] for i in range(max(map(len, by.values()))) for l in by.values() if i < len(l)]
    with cf.ThreadPoolExecutor(24) as ex:
        for i, (k, r) in enumerate(ex.map(one, order)):
            res[k] = r
            if i % 200 == 0:
                print(i, int(time.time() - t0), "s", flush=True)
    Path("/tmp/relecture.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    print(len(res), "lues", sum("e" in r for r in res.values()), "en erreur", int(time.time() - t0), "s")
