# Removarr

<p align="center">
  <img src="assets/banner.svg" alt="Removarr" width="600">
</p>

<p align="center">
  <b>Clean up your media library — one click to delete movies, series, torrents, and files.</b>
</p>

<p align="center">
  <a href="https://github.com/Matt-uSk/removarr/releases/latest"><img src="https://img.shields.io/github/v/release/Matt-uSk/removarr?label=Release&color=2ea44f" alt="Release"></a>
  <a href="https://github.com/Matt-uSk/removarr/stargazers"><img src="https://img.shields.io/github/stars/Matt-uSk/removarr?label=Stars&color=f5a623&logo=github&logoColor=white" alt="Stars"></a>
  <a href="#installation"><img src="https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white" alt="Docker"></a>
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/Changelog-view-6f42c1" alt="Changelog"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0075ca" alt="MIT"></a>
  <a href="https://ko-fi.com/mattusk"><img src="https://img.shields.io/badge/Ko--fi-Buy%20me%20a%20coffee-FF5E5B?logo=ko-fi&logoColor=white" alt="Ko-fi"></a>
</p>

<p align="center">
  🇬🇧 English · <a href="README.fr.md">🇫🇷 Français</a>
</p>

<p align="center">
  <img src="assets/screenshot.jpg" alt="Removarr screenshot" width="900">
</p>

---

> [!IMPORTANT]
> This project was built primarily using **AI-assisted development** (vibe-coded with Claude by Anthropic). It is a personal homelab tool, not a product.

> [!WARNING]
> A basic security review has been performed (Huntarr vulnerability checklist), but **no formal security audit** has been conducted. **Do NOT expose this to the internet** — local network use only.

> [!CAUTION]
> Provided **as-is**, no warranty, no support, no feature requests. Use at your own risk and responsibility. There are probably bugs — I do my best.

---

## Features

### Core
- **Cascade delete**: one click removes the media from Radarr/Sonarr, deletes all matching torrents in qBittorrent (cross-seeds included), and removes files from disk
- Cross-seed detection via Unicode-normalized title matching (handles accents: Yoroï ↔ Yoroi)
- Torrent panel per media: inspect, remove individual torrents, or full delete
- Multi-select with bulk action bar, with a per-media preview of every torrent before confirming
- **Trash**: deleted media go to a trash and are removed after a delay (7 days by default), with *Restore*, *Delete now* and *Empty trash*
- **Hit & run protection**: warns when a torrent hasn't reached the minimum seed time or ratio (global and per-tracker rules) — you can still continue
- **Season deletion** for series (Sonarr episode files + season unmonitored + that season's torrents)
- **Activity page**: trash, deletion history and totals (space freed, this month…)
- Grid view (adjustable card size) + List view

### Integrations
- **Radarr** / **Sonarr** — library management + file deletion
- **qBittorrent** — torrent + file deletion, API key authentication on v5.2.0+ (username/password still supported)
- **Plex** — library filter and sort, and watch history when Tautulli isn't configured (connect with your Plex token)
- **Jellyfin** — ⚠️ **BETA, untested**: library filter and watch history. Written from the Jellyfin API docs, never run against a real Jellyfin server — feedback welcome
- **TMDB** — HD posters + alternate title matching
- **Seerr / Overseerr** — automatic request cleanup on delete
- **Tautulli** — watch history badges (never watched, last watched, play count). Priority for watch history: Tautulli > Plex > Jellyfin

### Performance
- Full library scan of 700 items in **~9 seconds** (inverted word index, multi-level caching)
- TMDB metadata cached on disk, qBittorrent data cached in memory
- Background enrichment with real-time progress widget

### UI/UX
- Setup wizard on first launch (no config files needed)
- Search, filters (Movies / Series / Plex library / quality 4K-1080p-720p / duplicates / Hide no torrent / Never watched), multi-criteria sort (title, size, year, torrents, watch date, added date, library)
- **Cleanup suggestions**: a sort that puts big, old, never or rarely watched media first, with the reason on each card
- Quality badge on movies (4K / 1080p, HDR / Dolby Vision) from Radarr
- Multilingual (FR / EN + extensible), auto-detects browser language
- Mobile responsive
- Service status indicators with live connectivity checks

### Security
- **Setup wizard** creates admin account on first launch
- Username + password required at setup, changeable in Settings (salted scrypt/PBKDF2 hash)
- Login protection: 5 failed attempts per IP → 15 min lockout
- All API keys and tokens **encrypted at rest** (Fernet/AES-128-CBC) in `settings.json`
- IP whitelist (CIDR support; `X-Forwarded-For` only trusted with `TRUST_PROXY=true`)
- All sensitive fields masked with eye toggle in the UI
- Setup endpoints locked after initial configuration (prevents SSRF and account takeover)
- All titles and torrent names HTML-escaped in the UI
- Basic security review performed against known *arr stack vulnerabilities

---

## Quick start

```bash
# Create a docker-compose.yml and start
docker compose up -d

# → http://<your-ip>:5999
# The setup wizard will guide you through configuration
```

That's it. No environment variables needed — the setup wizard handles everything.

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
      - removarr-data:/data    # settings, TMDB cache, posters
    environment:
      - SECRET_KEY=your_random_string   # optional — auto-generated in /data/secret_key if not set

volumes:
  removarr-data:
```

> **Note**: `SECRET_KEY` encrypts API keys at rest and signs sessions. If you don't set it, Removarr generates one on first launch and keeps it in `/data/secret_key`, so it survives restarts and rebuilds as long as the `/data` volume is kept.

### First launch

1. Open `http://<your-ip>:5999`
2. The setup wizard appears with 3 steps:
   - **Step 1** — Create admin account (username + password, 8 characters minimum)
   - **Step 2** — Configure Radarr, Sonarr, qBittorrent (with live connection test)
   - **Step 3** — Optional services: TMDB (posters), Seerr (requests), Tautulli (watch history), Plex (library filter)
3. Done — you're logged in and the library loads

### Update

Each release is published as a Docker image on `ghcr.io/matt-usk/removarr` (`:latest` and `:X.Y.Z`, amd64 + arm64), so update tools like Dockhand or Watchtower detect new versions. Manually:

```bash
docker compose pull && docker compose up -d
```

Your settings, cache, and posters are in the `/data` volume — nothing is lost on update. To pin a version, use `ghcr.io/matt-usk/removarr:1.7.0` instead of `:latest`.

### Advanced: environment variables

All settings can also be passed as env vars (useful for automation). The setup wizard / Settings page takes priority over env vars.

| Variable | Description |
|---|---|
| `RADARR_URL` / `RADARR_API_KEY` | Radarr connection |
| `SONARR_URL` / `SONARR_API_KEY` | Sonarr connection |
| `QBIT_URL` / `QBIT_API_KEY` | qBittorrent connection with API key (v5.2.0+, recommended) |
| `QBIT_USERNAME` / `QBIT_PASSWORD` | qBittorrent username/password (older versions) |
| `TMDB_API_KEY` | TMDB API key or Bearer v4 token |
| `SEERR_URL` / `SEERR_API_KEY` | Seerr/Overseerr connection |
| `TAUTULLI_URL` / `TAUTULLI_API_KEY` | Tautulli connection |
| `PLEX_URL` / `PLEX_TOKEN` | Plex connection (library filter, watch history fallback) |
| `JELLYFIN_URL` / `JELLYFIN_API_KEY` | Jellyfin connection — BETA, untested |
| `REMOVARR_PASSWORD` | Login password (fallback if not set via UI) |
| `REMOVARR_ALLOWED_IPS` | IP whitelist, e.g. `192.168.0.0/24,10.0.0.1` |
| `SECRET_KEY` | Encryption + session key (auto-generated in `/data/secret_key` if not set) |
| `TRUST_PROXY` | `true` to trust `X-Forwarded-For` — only behind a reverse proxy you control |
| `CACHE_FILE` | TMDB cache path (default: `/data/tmdb_cache.json`) |

---

## Security

### How credentials are stored

| Data | Method | Reversible |
|---|---|---|
| Removarr password | Salted hash (werkzeug scrypt/PBKDF2) | No (compare only) |
| API keys, tokens & service passwords | Fernet encryption (AES-128-CBC) | Yes (decrypted at runtime) |

All sensitive data in `/data/settings.json` is either hashed or encrypted. Nothing is stored in plain text.

The encryption key is derived from `SECRET_KEY`. If you change or lose it, re-enter your API keys in Settings. Passwords stored with the old unsalted SHA-256 format (before v1.7.0) are upgraded automatically at your next login.

### Security measures

- Authentication with username/password (configurable in setup wizard or Settings)
- IP whitelist support (CIDR ranges)
- Login rate limiting and constant-time comparisons
- All sensitive fields masked in the UI with eye toggle
- Settings API never returns actual values — only `••••••••` placeholders
- Setup endpoints (`/api/setup/*`) locked after initial configuration, even for settings created by older versions or a corrupted settings file
- The "Test" button never sends a stored key to a URL different from the saved one
- Basic review performed against the [Huntarr security vulnerability checklist](https://github.com/rfsbraz/huntarr-security-review)

---

## Plex integration

Connect Plex with your `X-Plex-Token` to enable:
- **Library filter** — dropdown to filter media by Plex library (e.g. "Films 4K", "Séries", "Anime")
- **Library sort** — sort your media by library name

To find your Plex token: [Plex support article](https://support.plex.tv/articles/204059436-finding-an-authentication-token-x-plex-token/)

Configure in the setup wizard (step 3) or in Settings → Plex.

---

## Adding a language

1. Copy `template.json` → `locales/de.json`
2. Set `_meta.lang` and `_meta.label` (e.g. `"de"` and `"Deutsch"`)
3. Translate all values (keys must stay identical)
4. Copy into the container: `docker cp locales/de.json removarr:/app/locales/de.json`
5. The language appears automatically in Settings → Language

---

## Persistent data

Mount a volume on `/data`:

| Path | Content |
|---|---|
| `/data/settings.json` | All configuration (encrypted API keys, auth, service URLs) |
| `/data/tmdb_cache.json` | TMDB metadata cache (titles, poster URLs) |
| `/data/posters/` | Downloaded poster images (JPG) |
| `/data/trash.json` | Items waiting in the trash |
| `/data/history.json` | Deletion history |
| `/data/secret_key` | Auto-generated secret key (if `SECRET_KEY` is not set) |

---

## Tech stack

- **Backend**: Python 3.12 / Flask / Gunicorn (1 worker + 4 threads)
- **Frontend**: Vanilla HTML/CSS/JS — zero external JS dependencies
- **Encryption**: cryptography (Fernet)
- **Fonts**: Inter + JetBrains Mono (Google Fonts)
- **Port**: 5000 internal (mapped to 5999 by default)

---

## API

| Endpoint | Method | Description |
|---|---|---|
| `/api/version` | GET | `{"version": "x.y.z"}` |
| `/api/status` | GET | Service connectivity |
| `/api/config-status` | GET | Setup state |
| `/api/libraries` | GET | Plex library names |
| `/api/media` | GET | Full library from Radarr/Sonarr |
| `/api/media/enrich` | POST | Batch enrichment (posters, torrents, Tautulli, Plex) |
| `/api/delete` | POST | Immediate cascade delete (media + torrents + files + Seerr) |
| `/api/trash` | GET/POST | List / add items to the trash |
| `/api/trash/<id>/restore` · `/delete-now` | POST | Restore or delete one trash item |
| `/api/trash/empty` | POST | Delete everything in the trash now |
| `/api/history` | GET | Deletion history and totals |
| `/api/season/delete` | POST | Delete one season of a series |
| `/api/settings` | GET/POST | Read/write configuration |
| `/api/setup` | POST | Initial setup (first launch only) |
| `/api/setup/test` | POST | Test service connectivity during setup |
| `/api/seerr/requests` | POST | Seerr requests for a media |

---

## Changelog

See [CHANGELOG.md](CHANGELOG.md) for full version history.

---

## Support the project

Removarr is free. If it helps you, you can buy me a coffee on **[Ko-fi](https://ko-fi.com/mattusk)** ☕ — thanks!

## License

MIT
