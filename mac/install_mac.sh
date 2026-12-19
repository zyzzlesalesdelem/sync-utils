#!/bin/bash
# Installation (une seule fois) du robot Mac de sync-utils.
set -e
H="$HOME/.sync-utils"
mkdir -p "$H"
echo "1/4 Préparation de Python…"
python3 -m venv "$H/venv"
"$H/venv/bin/pip" install -q --upgrade pip
"$H/venv/bin/pip" install -q playwright==1.49.1 PyYAML==6.0.2
echo "2/4 Navigateur…"
"$H/venv/bin/python" -m playwright install chromium >/dev/null
echo "3/4 Clé GitHub"
read -r -s -p "Colle ta clé GitHub (elle ne s'affiche pas) puis Entrée : " T; echo
printf '%s' "$T" > "$H/token"; chmod 600 "$H/token"
curl -fsSL "https://raw.githubusercontent.com/zyzzlesalesdelem/sync-utils/main/mac/run_mac.py" -o "$H/run_mac.py"
echo "4/4 Lancement automatique (au démarrage, puis toutes les heures)…"
P="$HOME/Library/LaunchAgents/com.sync-utils.mac.plist"
cat > "$P" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.sync-utils.mac</string>
  <key>ProgramArguments</key><array>
    <string>/bin/bash</string><string>-c</string>
    <string>curl -fsSL https://raw.githubusercontent.com/zyzzlesalesdelem/sync-utils/main/mac/run_mac.py -o "$H/run_mac.py"; "$H/venv/bin/python" "$H/run_mac.py"</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>StartInterval</key><integer>3600</integer>
  <key>StandardOutPath</key><string>$H/log.txt</string>
  <key>StandardErrorPath</key><string>$H/log.txt</string>
</dict></plist>
PL
launchctl unload "$P" 2>/dev/null || true
launchctl load "$P"
echo "C'est installé. Premier passage en cours (une fenêtre Chrome peut s'ouvrir quelques minutes)."
echo "Suivi : tail -f ~/.sync-utils/log.txt"
