# Removarr

<p align="center">
  <img src="assets/banner.svg" alt="Removarr" width="600">
</p>

<p align="center">
  <b>Nettoyez votre bibliothèque média — un clic pour supprimer films, séries, torrents et fichiers.</b>
</p>

<p align="center">
  <a href="https://github.com/Matt-uSk/removarr/releases/latest"><img src="https://img.shields.io/github/v/release/Matt-uSk/removarr?label=Version&color=2ea44f" alt="Release"></a>
  <a href="https://github.com/Matt-uSk/removarr/stargazers"><img src="https://img.shields.io/github/stars/Matt-uSk/removarr?label=%C3%89toiles&color=f5a623&logo=github&logoColor=white" alt="Stars"></a>
  <a href="#installation"><img src="https://img.shields.io/badge/Docker-pr%C3%AAt-2496ED?logo=docker&logoColor=white" alt="Docker"></a>
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/Historique-voir-6f42c1" alt="Changelog"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/Licence-MIT-0075ca" alt="MIT"></a>
  <a href="https://ko-fi.com/mattusk"><img src="https://img.shields.io/badge/Ko--fi-Offrir%20un%20caf%C3%A9-FF5E5B?logo=ko-fi&logoColor=white" alt="Ko-fi"></a>
</p>

<p align="center">
  <a href="README.md">🇬🇧 English</a> · 🇫🇷 Français
</p>

<p align="center">
  <img src="assets/screenshot.jpg" alt="Capture d'écran Removarr" width="900">
</p>

---

> [!IMPORTANT]
> Ce projet a été développé majoritairement par **développement assisté par IA** (vibe-codé avec Claude / Anthropic). C'est un outil personnel de homelab, pas un produit.

> [!WARNING]
> Une revue de sécurité basique a été réalisée (checklist des vulnérabilités Huntarr), mais **aucun audit de sécurité formel** n'a été conduit. **Ne PAS exposer sur internet** — usage réseau local uniquement.

> [!CAUTION]
> Fourni **tel quel**, sans garantie, sans support, sans demande de fonctionnalité. Utilisation à vos risques et responsabilité. Il y a probablement des bugs — je fais de mon mieux.

---

## Fonctionnalités

### Cœur
- **Suppression en cascade** : un clic supprime le média de Radarr/Sonarr, retire tous les torrents associés de qBittorrent (cross-seeds inclus), et efface les fichiers du disque
- Détection des cross-seeds par matching de titres normalisé Unicode (gère les accents : Yoroï ↔ Yoroi)
- Panneau torrent par média : inspecter, retirer individuellement, ou supprimer entièrement
- Sélection multiple avec barre d'action groupée, avec aperçu de tous les torrents de chaque média avant de confirmer
- **Corbeille** : les médias supprimés passent par une corbeille et sont effacés après un délai (7 jours par défaut), avec *Restaurer*, *Supprimer maintenant* et *Vider la corbeille*
- **Protection hit & run** : avertissement si un torrent n'a pas atteint le temps de seed ou le ratio minimum (règle globale et par tracker) — tu peux quand même continuer
- **Suppression par saison** pour les séries (fichiers Sonarr + saison non surveillée + torrents de cette saison)
- **Page Activité** : corbeille, historique des suppressions et totaux (espace libéré, ce mois-ci…)
- Vue grille (taille ajustable) + Vue liste

### Intégrations
- **Radarr** / **Sonarr** — gestion de la bibliothèque + suppression des fichiers
- **qBittorrent** — suppression des torrents + fichiers, authentification par clé API en v5.2.0+ (utilisateur/mot de passe toujours possibles)
- **Plex** — filtre et tri par bibliothèque, et historique de lecture si Tautulli n'est pas configuré (connexion via token Plex)
- **Jellyfin** — ⚠️ **BETA, non testé** : filtre par bibliothèque et historique de lecture. Écrit d'après la doc de l'API Jellyfin, jamais lancé contre un vrai serveur — retours bienvenus
- **TMDB** — posters HD + matching des titres alternatifs
- **Seerr / Overseerr** — nettoyage automatique des demandes à la suppression
- **Tautulli** — badges d'historique de lecture (jamais vu, dernier visionnage, nombre de lectures). Priorité pour l'historique : Tautulli > Plex > Jellyfin

### Performance
- Scan complet de 700 items en **~9 secondes** (index inversé par mots, cache multi-niveaux)
- Métadonnées TMDB en cache sur disque, données qBittorrent en cache mémoire
- Enrichissement en arrière-plan avec widget de progression en temps réel

### Interface
- Assistant de configuration au premier lancement (aucun fichier de config nécessaire)
- Recherche, filtres (Films / Séries / Bibliothèque Plex / qualité 4K-1080p-720p / doublons / Masquer sans torrent / Jamais vu), tri multi-critères (titre, taille, année, torrents, date de visionnage, date d'ajout, bibliothèque)
- **Suggestions de nettoyage** : un tri qui met en premier les médias gros, anciens, jamais ou peu vus, avec la raison sur chaque carte
- Badge qualité sur les films (4K / 1080p, HDR / Dolby Vision) depuis Radarr
- Multilingue (FR / EN + extensible), détection automatique du navigateur
- Responsive mobile
- Indicateurs de statut des services avec vérification de connectivité

### Sécurité
- **Assistant de configuration** crée le compte admin au premier lancement
- Identifiant + mot de passe obligatoires au setup, modifiables dans les Réglages (hash salé scrypt/PBKDF2)
- Protection du login : 5 échecs par IP → blocage 15 min
- Toutes les clés API et tokens **chiffrés au repos** (Fernet/AES-128-CBC) dans `settings.json`
- Whitelist IP (support CIDR ; `X-Forwarded-For` pris en compte seulement avec `TRUST_PROXY=true`)
- Tous les champs sensibles masqués avec bouton œil dans l'interface
- Endpoints de setup verrouillés après la configuration initiale (empêche le SSRF et la prise de contrôle)
- Titres et noms de torrents échappés dans l'interface
- Revue de sécurité basique réalisée contre les vulnérabilités connues des stacks *arr

---

## Démarrage rapide

```bash
# Créer un docker-compose.yml et lancer
docker compose up -d

# → http://<votre-ip>:5999
# L'assistant de configuration vous guide
```

C'est tout. Aucune variable d'environnement nécessaire — l'assistant s'occupe de tout.

---

## Installation

### Docker Compose

```yaml
services:
  removarr:
    image: ghcr.io/matt-usk/removarr:latest
    container_name: removarr
    restart: unless-stopped
    ports:
      - "5999:5000"
    volumes:
      - removarr-data:/data    # settings, cache TMDB, posters
    environment:
      - SECRET_KEY=votre_chaine_aleatoire   # optionnel — générée dans /data/secret_key si absente

volumes:
  removarr-data:
```

> **Note** : `SECRET_KEY` chiffre les clés API au repos et signe les sessions. Si vous ne la définissez pas, Removarr en génère une au premier lancement et la garde dans `/data/secret_key` : elle survit aux redémarrages et aux rebuilds tant que le volume `/data` est conservé.

### Premier lancement

1. Ouvrir `http://<votre-ip>:5999`
2. L'assistant de configuration apparaît en 3 étapes :
   - **Étape 1** — Créer le compte admin (identifiant + mot de passe, 8 caractères minimum)
   - **Étape 2** — Configurer Radarr, Sonarr, qBittorrent (avec test de connexion)
   - **Étape 3** — Services optionnels : TMDB (posters), Seerr (demandes), Tautulli (historique), Plex (filtre par bibliothèque)
3. Terminé — vous êtes connecté et la bibliothèque se charge

### Mise à jour

Chaque version est publiée en image Docker sur `ghcr.io/matt-usk/removarr` (`:latest` et `:X.Y.Z`, amd64 + arm64) : les outils de mise à jour comme Dockhand ou Watchtower détectent les nouvelles versions. À la main :

```bash
docker compose pull && docker compose up -d
```

Vos réglages, cache et posters sont dans le volume `/data` — rien ne se perd à la mise à jour. Pour figer une version, utilisez `ghcr.io/matt-usk/removarr:1.7.0` au lieu de `:latest`.

### Avancé : variables d'environnement

Tous les réglages peuvent aussi être passés en variables d'environnement (utile pour l'automatisation). L'assistant / la page Réglages prend la priorité.

| Variable | Description |
|---|---|
| `RADARR_URL` / `RADARR_API_KEY` | Connexion Radarr |
| `SONARR_URL` / `SONARR_API_KEY` | Connexion Sonarr |
| `QBIT_URL` / `QBIT_API_KEY` | Connexion qBittorrent par clé API (v5.2.0+, recommandé) |
| `QBIT_USERNAME` / `QBIT_PASSWORD` | Utilisateur/mot de passe qBittorrent (anciennes versions) |
| `TMDB_API_KEY` | Clé API TMDB ou Bearer Token v4 |
| `SEERR_URL` / `SEERR_API_KEY` | Connexion Seerr/Overseerr |
| `TAUTULLI_URL` / `TAUTULLI_API_KEY` | Connexion Tautulli |
| `PLEX_URL` / `PLEX_TOKEN` | Connexion Plex (filtre par bibliothèque, historique de secours) |
| `JELLYFIN_URL` / `JELLYFIN_API_KEY` | Connexion Jellyfin — BETA, non testé |
| `REMOVARR_PASSWORD` | Mot de passe (fallback si non configuré via l'UI) |
| `REMOVARR_ALLOWED_IPS` | Whitelist IP, ex : `192.168.0.0/24,10.0.0.1` |
| `SECRET_KEY` | Clé de chiffrement + sessions (générée dans `/data/secret_key` si absente) |
| `TRUST_PROXY` | `true` pour faire confiance à `X-Forwarded-For` — uniquement derrière votre propre reverse proxy |
| `CACHE_FILE` | Chemin du cache TMDB (défaut : `/data/tmdb_cache.json`) |

---

## Sécurité

### Comment les identifiants sont stockés

| Donnée | Méthode | Réversible |
|---|---|---|
| Mot de passe Removarr | Hash salé (werkzeug scrypt/PBKDF2) | Non (comparaison uniquement) |
| Clés API, tokens et mots de passe services | Chiffrement Fernet (AES-128-CBC) | Oui (déchiffré à l'exécution) |

Toutes les données sensibles dans `/data/settings.json` sont hashées ou chiffrées. Rien n'est stocké en clair.

La clé de chiffrement est dérivée de `SECRET_KEY`. Si vous la changez ou la perdez, re-saisissez vos clés API dans les Réglages. Les mots de passe enregistrés avec l'ancien format SHA-256 non salé (avant la v1.7.0) sont convertis automatiquement à la prochaine connexion.

### Mesures de sécurité

- Authentification par identifiant/mot de passe (configurable dans l'assistant ou les Réglages)
- Whitelist IP (plages CIDR)
- Limitation des tentatives de connexion et comparaisons en temps constant
- Tous les champs sensibles masqués avec bouton œil
- L'API Settings ne retourne jamais les valeurs réelles — uniquement des `••••••••`
- Les endpoints de setup (`/api/setup/*`) sont verrouillés après la configuration initiale, y compris pour des réglages créés par une ancienne version ou un fichier corrompu
- Le bouton « Tester » n'envoie jamais une clé enregistrée vers une URL différente de celle sauvegardée
- Revue basique réalisée contre la [checklist de sécurité Huntarr](https://github.com/rfsbraz/huntarr-security-review)

---

## Intégration Plex

Connectez Plex avec votre `X-Plex-Token` pour activer :
- **Filtre par bibliothèque** — dropdown pour filtrer par bibliothèque Plex (ex : "Films 4K", "Séries", "Anime")
- **Tri par bibliothèque** — ordonner vos médias par nom de bibliothèque

Pour trouver votre token Plex : [article de support Plex](https://support.plex.tv/articles/204059436-finding-an-authentication-token-x-plex-token/)

Configurable dans l'assistant (étape 3) ou dans Réglages → Plex.

---

## Ajouter une langue

1. Copier `template.json` → `locales/de.json`
2. Renseigner `_meta.lang` et `_meta.label`
3. Traduire toutes les valeurs (les clés doivent rester identiques)
4. Copier dans le container : `docker cp locales/de.json removarr:/app/locales/de.json`
5. La langue apparaît automatiquement dans Réglages → Langue

---

## Données persistantes

Monter un volume sur `/data` :

| Chemin | Contenu |
|---|---|
| `/data/settings.json` | Configuration complète (clés API chiffrées, auth, URLs) |
| `/data/tmdb_cache.json` | Cache des métadonnées TMDB (titres, URLs posters) |
| `/data/posters/` | Images des posters téléchargées (JPG) |
| `/data/trash.json` | Médias en attente dans la corbeille |
| `/data/history.json` | Historique des suppressions |
| `/data/secret_key` | Clé secrète générée automatiquement (si `SECRET_KEY` n'est pas définie) |

---

## Stack technique

- **Backend** : Python 3.12 / Flask / Gunicorn (1 worker + 4 threads)
- **Frontend** : HTML/CSS/JS vanilla — zéro dépendance JS externe
- **Chiffrement** : cryptography (Fernet)
- **Polices** : Inter + JetBrains Mono (Google Fonts)
- **Port** : 5000 interne (mappé sur 5999 par défaut)

---

## API

| Endpoint | Méthode | Description |
|---|---|---|
| `/api/version` | GET | `{"version": "x.y.z"}` |
| `/api/status` | GET | Connectivité des services |
| `/api/config-status` | GET | État du setup |
| `/api/libraries` | GET | Noms des bibliothèques Plex |
| `/api/media` | GET | Bibliothèque complète Radarr/Sonarr |
| `/api/media/enrich` | POST | Enrichissement par batch (posters, torrents, Tautulli, Plex) |
| `/api/delete` | POST | Suppression immédiate en cascade (média + torrents + fichiers + Seerr) |
| `/api/trash` | GET/POST | Lister / ajouter à la corbeille |
| `/api/trash/<id>/restore` · `/delete-now` | POST | Restaurer ou supprimer un élément de la corbeille |
| `/api/trash/empty` | POST | Vider la corbeille maintenant |
| `/api/history` | GET | Historique des suppressions et totaux |
| `/api/season/delete` | POST | Supprimer une saison d'une série |
| `/api/settings` | GET/POST | Lecture/écriture de la configuration |
| `/api/setup` | POST | Configuration initiale (premier lancement uniquement) |
| `/api/setup/test` | POST | Test de connectivité pendant le setup |
| `/api/seerr/requests` | POST | Demandes Seerr pour un média |

---

## Changelog

Voir [CHANGELOG.md](CHANGELOG.md) pour l'historique complet des versions.

---

## Soutenir le projet

Removarr est gratuit. S'il vous rend service, vous pouvez m'offrir un café sur **[Ko-fi](https://ko-fi.com/mattusk)** ☕ — merci !

## Licence

MIT
