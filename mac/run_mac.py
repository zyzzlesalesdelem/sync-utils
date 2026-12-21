"""Lancé automatiquement sur le Mac (au démarrage puis toutes les heures).
Récupère les offres des sites qui bloquent les serveurs (BNP, Rothschild…), au plus une fois par heure,
puis envoie le résultat sur GitHub (site/offers_local.json)."""
import base64, json, os, subprocess, sys, time, urllib.request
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
EVERY_H = 0.4  # un passage toutes les ~30 min au plus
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


def tune_launchd():
    """Passe le lancement automatique du Mac de 1 h à 30 min (une seule fois)."""
    try:
        t = PLIST.read_text()
        if "<key>StartInterval</key><integer>3600</integer>" not in t:
            return
        PLIST.write_text(t.replace("<key>StartInterval</key><integer>3600</integer>", "<key>StartInterval</key><integer>1800</integer>"))
        subprocess.Popen(["/bin/sh", "-c", f"sleep 20; launchctl unload '{PLIST}'; launchctl load '{PLIST}'"],
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("Lancement automatique passé à toutes les 30 min.")
    except Exception as e:
        print("Réglage launchd ignoré :", e)


def main():
    if STATE.exists() and time.time() - STATE.stat().st_mtime < EVERY_H * 3600 and "--force" not in sys.argv:
        print("Déjà fait il y a moins d'une heure.")
        return
    (WORK / "scraper").mkdir(parents=True, exist_ok=True)
    (WORK / "site").mkdir(parents=True, exist_ok=True)
    for f in ("scraper/scrape.py", "scraper/sources.yaml", "site/offers.json"):
        (WORK / f).write_bytes(raw(f))
    env = {**os.environ, "LOCAL": "1", "FULL": "1"}
    # Fenêtre (nécessaire pour BNP & co), placée hors écran, seulement si le Mac est inutilisé depuis 20 min ; sinon invisible.
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True).stdout
        idle = int(out.split('"HIDIdleTime" = ')[1].split()[0]) / 1e9
    except Exception:
        idle = 0
    # Une vidéo/un film en cours (l'écran est empêché de se mettre en veille) = tu es devant : on reste invisible.
    try:
        asr = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True, timeout=5).stdout
        watching = any(l.split()[:2] == ["PreventUserIdleDisplaySleep", "1"] for l in asr.splitlines())
    except Exception:
        watching = False
    headed = idle >= 600 and not watching  # 10 min sans toucher le Mac (fenêtre hors écran, fermée dès que tu reviens)
    if headed:
        env["MAC_HEADED"] = "1"
    print(f"Inactif depuis {int(idle)} s, vidéo : {watching} -> {'fenêtre hors écran' if headed else 'invisible'}")
    subprocess.run([sys.executable, "-u", str(WORK / "scraper/scrape.py")], cwd=WORK, env=env, check=True, timeout=1800)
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
    tune_launchd()


if __name__ == "__main__":
    import urllib.error
    main()
