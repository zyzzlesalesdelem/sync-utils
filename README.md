# Stage Radar

Tracker des offres de stage en finance de marché (banques, brokers, boutiques, traders commodities).
Un robot GitHub passe toutes les 2 heures (7h-23h) sur les pages carrières, et le site sur Cloudflare Pages se met à jour tout seul.

## Mise en ligne (15 min, gratuit)

### 1. Mettre le projet sur GitHub
1. Crée un compte sur github.com si tu n'en as pas.
2. En haut à droite : **+ → New repository**. Nom : `stage-radar`. Coche **Private** (ou Public), puis **Create repository**.
3. Sur la page du dépôt vide : **uploading an existing file**. Dézippe le projet et glisse **tout le contenu du dossier** (dont le dossier `.github`, qui est caché sur Mac : appuie sur Cmd+Maj+. dans le Finder pour l'afficher). Clique sur **Commit changes**.

### 2. Lancer le robot une première fois
1. Onglet **Actions** du dépôt. Si GitHub le demande, clique sur **I understand my workflows, go ahead and enable them**.
2. Clique sur **Scraper les offres** à gauche, puis **Run workflow → Run workflow**.
3. Attends 3 à 5 minutes. Le rond doit devenir vert. Le fichier `site/offers.json` contient alors les offres.
Ensuite il tourne tout seul toutes les heures.

### 3. Mettre le site en ligne sur Cloudflare Pages
1. Sur dash.cloudflare.com : **Workers & Pages → Create → Pages → Connect to Git**.
2. Choisis le dépôt `stage-radar`.
3. Réglages : Framework preset **None**, Build command **vide**, Build output directory **`site`**.
4. **Save and Deploy**. Ton site est en ligne sur `stage-radar-xxx.pages.dev`, et il se republie à chaque mise à jour des offres.

### 4. (Optionnel) Alertes sur ton téléphone
1. Installe l'appli gratuite **ntfy** (iOS / Android).
2. Abonne-toi à un nom de « topic » difficile à deviner, ex. `stage-radar-mathis-8k2p`.
3. Sur GitHub : **Settings → Secrets and variables → Actions → New repository secret**. Nom `NTFY_TOPIC`, valeur : ton topic.
Tu reçois une notification à chaque nouvelle offre front office.

## Ajouter ou réparer une société
Tout se passe dans `scraper/sources.yaml`, une ligne par société. Le bouton **Sociétés** du site montre en rouge celles qui n'ont rien renvoyé.

Les cas les plus courants :
- La page carrière est sur `boards.greenhouse.io/xxx` ou `job-boards.greenhouse.io/xxx` → `type: greenhouse, board: xxx`
- Sur `jobs.lever.co/xxx` → `type: lever, board: xxx`
- Sur `xxx.wd3.myworkdayjobs.com/NomDuSite` → `type: workday, url: "https://xxx.wd3.myworkdayjobs.com/NomDuSite"`
- Autre site → `type: links` avec l'URL de recherche et un morceau d'URL commun aux offres (`link_pattern`)

Les sources marquées `verified: false` n'ont pas encore été testées : si l'une reste rouge, envoie à Claude le log de l'onglet Actions pour la corriger.

## Tester sur ton ordinateur (facultatif)
```
pip install -r requirements.txt
python -m playwright install chromium
python scraper/scrape.py              # toutes les sociétés
python scraper/scrape.py "Natixis CIB" # une seule
```
Puis ouvre `site/index.html` via un petit serveur : `python -m http.server -d site`.
