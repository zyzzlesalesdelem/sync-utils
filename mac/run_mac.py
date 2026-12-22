"""Lancé par le Mac toutes les 5 min. Ne fait rien tant que tu utilises le Mac. Dès qu'il est inactif (3 min),
relit les sites qui bloquent les serveurs (BNP, Rothschild…) pas lus depuis 1 h ; un site qui refuse est mis en pause,
puis envoie le résultat sur GitHub (site/offers_local.json)."""
import base64, json, os, re, subprocess, sys, time, urllib.request
from datetime import datetime
from pathlib import Path

# Python de python.org sur Mac n'a pas les certificats racine : on utilise ceux de certifi.
try:
    import certifi
except ImportError:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "certifi"], check=True)
    import certifi
os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

REPO = "zyzzlesalesdelem/sync-utils"
HOME = Path.home() / ".sync-utils"
WORK = HOME / "work"
TOKEN = (HOME / "token").read_text().strip()
STATE = HOME / "last_ok"
PLIST = Path.home() / "Library/LaunchAgents/com.sync-utils.mac.plist"


def gh(path, data=None, method=None):
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/{path}", method=method,
                                 data=json.dumps(data).encode() if data else None,
                                 headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json",
                                          "User-Agent": "sync-utils-mac"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def raw(path):
    with urllib.request.urlopen(f"https://raw.githubusercontent.com/{REPO}/main/{path}?t={int(time.time())}", timeout=60) as r:
        return r.read()


IDLE_MIN = 180          # le Mac doit être inutilisé depuis 3 min avant d'ouvrir quoi que ce soit
DUE_H = 0.5             # un site déjà lu il y a moins de 30 min n'est pas relu
BACKOFF = HOME / "backoff.json"


def tune_launchd():
    """Le Mac regarde toutes les 5 min s'il est inactif (avant : un essai fixe toutes les 30 min)."""
    try:
        t = PLIST.read_text()
        new = re.sub(r"<key>StartInterval</key>\s*<integer>\d+</integer>", "<key>StartInterval</key><integer>300</integer>", t)
        if new == t:
            return
        PLIST.write_text(new)
        subprocess.Popen(["/bin/sh", "-c", f"sleep 20; launchctl unload '{PLIST}'; launchctl load '{PLIST}'"],
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("Vérification d'inactivité toutes les 5 min.")
    except Exception as e:
        print("Réglage launchd ignoré :", e)


def idle_state():
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True).stdout
        idle = int(out.split('"HIDIdleTime" = ')[1].split()[0]) / 1e9
    except Exception:
        idle = 0
    try:  # vidéo en cours (écran empêché de se mettre en veille) = tu es devant
        asr = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True, timeout=5).stdout
        watching = any(l.split()[:2] == ["PreventUserIdleDisplaySleep", "1"] for l in asr.splitlines())
    except Exception:
        watching = False
    return idle, watching


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return default


def main():
    tune_launchd()
    force = "--force" in sys.argv
    idle, watching = idle_state()
    if (idle < IDLE_MIN or watching) and not force:
        print(f"Mac utilisé (inactif depuis {int(idle)} s, vidéo : {watching}) : rien ne s'ouvre.")
        return
    (WORK / "scraper").mkdir(parents=True, exist_ok=True)
    (WORK / "site").mkdir(parents=True, exist_ok=True)
    for f in ("scraper/scrape.py", "scraper/sources.yaml", "site/offers.json", "site/offers_local.json"):
        try:
            (WORK / f).write_bytes(raw(f))
        except Exception as e:
            print("Téléchargement raté :", f, e)
    import yaml
    names = [s["name"] for s in yaml.safe_load((WORK / "scraper/sources.yaml").read_text())["sources"] if s.get("local")]
    prev = {st["company"]: st for st in load_json(WORK / "site/offers_local.json", {}).get("status", [])}
    back = load_json(BACKOFF, {})
    now = time.time()

    def ts(x):
        try:
            return datetime.fromisoformat(x).timestamp()
        except Exception:
            return 0
    due = []
    for n in names:
        p = prev.get(n, {})
        if p.get("ok") and now - ts(p.get("checked", "")) < DUE_H * 3600 and not force:
            continue  # lu il y a moins d'1 h
        if back.get(n, {}).get("next", 0) > now and not force:
            continue  # ce site a refusé : on attend avant de réessayer (1 h, 2 h, 4 h… jusqu'à 12 h)
        due.append(n)
    if not due:
        print("Rien à relire pour l'instant.")
        return
    env = {**os.environ, "LOCAL": "1", "FULL": "1", "MAC_HEADED": "1"}
    print(f"Mac inactif depuis {int(idle)} s : lecture de {len(due)} site(s) (fenêtre hors écran, fermée dès que tu reviens)")
    subprocess.run([sys.executable, "-u", str(WORK / "scraper/scrape.py"), *due], cwd=WORK, env=env, check=True, timeout=1800)
    out = json.loads((WORK / "site/offers_local.json").read_text())
    for st in out.get("status", []):
        n = st["company"]
        if n not in due:
            continue
        err = st.get("last_error") if st.get("tried") else (None if st.get("ok") else st.get("error"))
        if st.get("ok") and not st.get("tried"):
            back.pop(n, None)
        elif err and "reporté" not in err and "temps dépassé" not in err:
            f = back.get(n, {}).get("fails", 0) + 1
            back[n] = {"fails": f, "next": now + min(2 ** (f - 1), 12) * 3600, "error": err}
    BACKOFF.write_text(json.dumps(back))
    content = (WORK / "site/offers_local.json").read_bytes()
    path = "site/offers_local.json"
    try:
        sha = gh(f"contents/{path}").get("sha")
    except urllib.error.HTTPError:
        sha = None
    body = {"message": "Offres (Mac) [CF-Pages-Skip]", "content": base64.b64encode(content).decode(), "branch": "main"}
    if sha:
        body["sha"] = sha
    gh(f"contents/{path}", body, method="PUT")
    STATE.write_text(time.strftime("%Y-%m-%d %H:%M"))
    print("Envoyé sur GitHub.")


if __name__ == "__main__":
    import urllib.error
    main()
