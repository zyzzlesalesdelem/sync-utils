"""Relecture des annonces Workday pas encore relues, lentement ; résultat sur la branche « relecture », jamais sur main."""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import scrape as S

if __name__ == "__main__":
    O = [o for o in json.loads(S.OFFERS_FILE.read_text(encoding="utf-8"))["offers"] if "myworkdayjobs" in o["url"] and not o.get("rd") and not o.get("missing")]
    t0, res, how = time.time(), {}, {}
    for i, o in enumerate(O):
        if time.time() - t0 > 1500:
            break
        for k in range(2):
            try:
                d, f = S.detail_text(o)
                st = S.read_start(o["title"], d, f, S.first_ref(o), S.zone_of(o) == "Amérique du Nord")
                res[o["id"]] = {"v": S.DATES_V, "s": st, "d": list(S.read_duration(o["title"], d, f, st)), "ld": len(d), "html": o["url"] in S._PAGE_CACHE}
                break
            except Exception as e:
                how[str(e)[:60]] = how.get(str(e)[:60], 0) + 1
                time.sleep(6)
        time.sleep(1.5)
        if i % 20 == 0:
            print(i, len(res), how, int(time.time() - t0), "s", flush=True)
    Path("/tmp/relecture.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    print(len(O), "à lire,", len(res), "lues", how)
