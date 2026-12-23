"""Notification de test (bouton « Run workflow » de « Notif de test ») : ouvre la fiche Nomura sur le site perso."""
import json, os, pathlib, re, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import scrape as S

offers = json.loads((pathlib.Path(__file__).parent.parent / "site" / "offers.json").read_text(encoding="utf-8"))["offers"]
o = next(o for o in offers if o.get("company") == "Nomura" and re.search(r"Structured Solution Sales.*Paris", o.get("title", "")))
topic = os.environ["NTFY_TOPIC"]
ok = S.ntfy_send(topic, "Test Stage Radar — " + o["title"][:70], f"{o['company']} · {o.get('city') or ''}\nNotification de test : touche-la pour ouvrir la fiche de l'offre sur ton site.",
                 click=S.offer_link(o), actions=f"view, Annonce, {o['url']}")
print("Notification de test envoyée :", ok, "· lien vers le site :", bool(S.SITE_URL), "· id", o["id"])
