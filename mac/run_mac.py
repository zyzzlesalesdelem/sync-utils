"""Lancé par le Mac une fois par heure, de 7 h à 23 h : relit les sites qui bloquent les serveurs (BNP, Rothschild…)
puis envoie le résultat sur GitHub (site/offers_local.json). Rien ne s'affiche : fenêtre hors écran si le Mac est inactif,
aucune fenêtre s'il est utilisé. Un site qui échoue est réessayé au passage suivant."""
import base64, fcntl, json, os, re, subprocess, sys, time, urllib.request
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


IDLE_MIN = 180          # Mac inutilisé depuis 3 min : fenêtre Chrome hors écran ; sinon, lecture sans aucune fenêtre
EVERY = 3600            # un passage par heure
TICK = 600              # le Mac relance ce script toutes les 10 min : après une longue veille, macOS attendait jusqu'à une heure de plus
START_H, END_H = 7, 23  # jamais la nuit
WAKE_WAIT = 180         # après un réveil ou un démarrage, on attend 3 min que le Mac et le réseau soient prêts
LAST = HOME / "last_pass"
LOCK = HOME / "lock"


def loaded_interval():
    """Rythme réellement appliqué par le Mac, en secondes (None si illisible)."""
    try:
        out = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/com.sync-utils.mac"], capture_output=True, text=True, timeout=5).stdout
        return int(re.search(r"run interval = (\d+)", out).group(1))
    except Exception:
        return None


def tune_launchd():
    """Règle la tâche automatique du Mac (réveil du script toutes les 10 min, un seul passage par heure). Vrai si elle vient d'être changée (elle se relance alors toute seule)."""
    try:
        t = PLIST.read_text()
        new = re.sub(r"<key>StartInterval</key>\s*<integer>\d+</integer>", f"<key>StartInterval</key><integer>{TICK}</integer>", t)
        # téléchargement du robot : limité à 60 s (sans limite, une coupure au moment de la mise en veille le bloquait pour toujours,
        # et macOS ne relance pas une tâche encore en cours) ; le fichier n'est remplacé que s'il est arrivé entier
        new = re.sub(r'curl -fsSL (https://\S+/run_mac\.py) -o "([^"]+/run_mac\.py)";',
                     r'curl -fsSL --connect-timeout 20 --max-time 60 \1 -o "\2.new" &amp;&amp; mv -f "\2.new" "\2";', new)
        real = loaded_interval()
        if new == t and real in (None, TICK):
            return False
        mark = HOME / "relance"  # au plus une relance par heure : la lecture n'est jamais bloquée par ce réglage
        if mark.exists() and time.time() - mark.stat().st_mtime < EVERY:
            return False
        mark.write_text("")
        PLIST.write_text(new)
        subprocess.Popen(["/bin/sh", "-c", f"sleep 5; launchctl unload '{PLIST}'; launchctl load '{PLIST}'"],
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("Tâche automatique réglée.")
        return True
    except Exception as e:
        print("Réglage launchd ignoré :", e)
        return False


def woke_at():
    """Heure du dernier réveil ou démarrage du Mac."""
    best = 0
    for k in ("kern.waketime", "kern.boottime"):
        try:
            out = subprocess.run(["sysctl", "-n", k], capture_output=True, text=True, timeout=5).stdout
            best = max(best, int(re.search(r"sec = (\d+)", out).group(1)))
        except Exception:
            pass
    return best


def last_pass():
    try:
        return float(LAST.read_text())
    except Exception:
        return 0


def wait_s(now, last, woke):
    """Secondes à attendre avant le passage ; 0 = maintenant ; None = nuit, on ne fait rien."""
    if last > now:
        last = 0  # horloge du Mac remise à l'heure
    t = max(now, last + EVERY, woke + WAKE_WAIT)
    d = datetime.fromtimestamp(t)
    if d.hour < START_H:
        t = d.replace(hour=START_H, minute=0, second=0, microsecond=0).timestamp()
    elif d.hour >= END_H:
        return None
    return t - now if t - now <= EVERY else None


def wait_turn():
    """Attend l'heure du passage. Les passages manqués (Mac éteint ou en veille) ne sont pas rattrapés : un seul au réveil."""
    while True:
        w = wait_s(time.time(), last_pass(), woke_at())
        if w is None:
            return False
        if w <= 0:
            return True
        time.sleep(min(w + 0.5, 30))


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


def main():
    if tune_launchd():
        return
    force = "--force" in sys.argv
    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # jamais deux passages en même temps
    except OSError:
        return
    if not force and not wait_turn():
        return
    LAST.write_text(str(time.time()))  # noté dès le départ : même raté, le suivant est dans une heure
    debut = time.strftime("%Y-%m-%d %H:%M")
    idle, watching = idle_state()
    libre = idle >= IDLE_MIN and not watching
    (WORK / "scraper").mkdir(parents=True, exist_ok=True)
    (WORK / "site").mkdir(parents=True, exist_ok=True)
    for f in ("scraper/scrape.py", "scraper/sources.yaml", "site/offers.json", "site/offers_local.json"):
        try:
            (WORK / f).write_bytes(raw(f))
        except Exception as e:
            print("Téléchargement raté :", f, e)
    import yaml
    names = [s["name"] for s in yaml.safe_load((WORK / "scraper/sources.yaml").read_text())["sources"] if s.get("local")]
    env = {**os.environ, "LOCAL": "1", "FULL": "1", "MAC_HEADED": "1" if libre else "0"}
    print(f"{time.strftime('%d/%m %H:%M')} lecture de {len(names)} site(s) " + ("(fenêtre hors écran)" if libre else "(Mac utilisé : sans fenêtre)"))
    subprocess.run([sys.executable, "-u", str(WORK / "scraper/scrape.py"), *names], cwd=WORK, env=env, check=True, timeout=1800)
    out = json.loads((WORK / "site/offers_local.json").read_text())
    out["mac"] = {"passage": debut, "fenetre": libre, "rythme": EVERY}  # pour contrôler le robot à distance
    content = json.dumps(out, ensure_ascii=False).encode()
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
