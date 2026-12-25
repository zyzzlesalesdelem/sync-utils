"""Exploration (à la demande) : teste des sources candidates. N'écrit rien sur le site. (rendered_html)"""
import sys, traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import essai_events as E
OUT = Path("/tmp/essai"); OUT.mkdir(exist_ok=True)
E.OUT = OUT / "events.json"
try: E.main(); r = "ok"
except Exception: r = traceback.format_exc()
h = E.rendered_html("https://em-lyon.com/fr/agenda"); i = h.find("/fr/agenda/")
(OUT / "essai2.txt").write_text(r + "\n" + h[max(0, i - 1500):i + 6000], encoding="utf-8")
