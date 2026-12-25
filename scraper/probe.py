"""Exploration (à la demande) : teste la recherche web de la semaine. N'écrit rien sur le site."""
import sys, json, traceback, io, contextlib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import events_web as W
OUT = Path("/tmp/essai"); OUT.mkdir(exist_ok=True)
b = io.StringIO(); L = []
_o = W.officiel
def off(u, d):
    r = _o(u, d); L.append(f"{r} {u}"); return r
W.officiel = off
with contextlib.redirect_stdout(b):
    try: r = W.main(); print(json.dumps(r, ensure_ascii=False, indent=1))
    except Exception: print(traceback.format_exc())
(OUT / "essai2.txt").write_text(b.getvalue() + "\n" + "\n".join(L), encoding="utf-8")
