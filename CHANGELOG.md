# Changelog

All notable changes to Removarr are documented here.

---

## v1.9.0 (2026-12-08)

**Features**
- **Plex watch history**: when Tautulli isn't configured, watch badges, "never watched" filter and suggestions use Plex's own history (matched by TMDB/TVDB id; Plex only records completed plays)
- **Jellyfin — BETA, untested**: library filter/sort and watch history for all users, configurable in the setup wizard and settings. Written from the Jellyfin API documentation and tested with mocked responses only — never run against a real Jellyfin server. Feedback welcome
- Watch history priority: Tautulli > Plex > Jellyfin; libraries from Plex and Jellyfin are merged when both are configured
- Plex and Jellyfin now shown in the services dropdown

## v1.8.0 (2026-12-08)

**Features**
- **Trash**: media go to a trash and are deleted automatically after a delay (Settings → Deletion, 7 days by default, 0 = immediate). Restore, delete now or empty the trash from the new Activity page. Trashed media are hidden from the library
- **Hit & run warnings**: ratio and seed time shown for every torrent; warning when a torrent reached neither the minimum seed time nor the minimum ratio (global rule + per-tracker rules), or is still downloading. Deletion stays possible
- **Activity page** (`/activity`): trash, full deletion history grouped by month, totals (space freed, media deleted, this month, in the trash)
- **Cleanup suggestions**: new sort that ranks big, old, never/rarely watched media first, with the reason on each card
- **Quality**: 4K / 1080p / 720p / SD and HDR / Dolby Vision badge on movies (from Radarr), quality filter, duplicates filter (same media in several Plex libraries)
- **Season deletion**: delete one season of a series from the torrent panel (Sonarr episode files, season unmonitored so it isn't downloaded again, and that season's torrents)

**Improvements**
- Bulk delete preview grouped by media, showing every torrent (was limited to the first 8)
- Seerr requests of movies are now cleaned up server-side (also for trash deletions)
- Fixed the bulk delete dialog showing only a "Close" button after a first deletion

## v1.7.0 (2026-12-08)

Full review of the project: security hardening, safer torrent matching, qBittorrent API key.

**Safety**
- Torrent matching is now strict: the release name must **start** with the title, followed by the year (movies) or a season tag / year / "saison" / "complete" (series). Fixes false positives such as the series "Lost" matching a `…-LOST` release group, or "Dark" matching "The Dark Knight" — which could delete unrelated files
- Torrents and files are no longer deleted if Radarr/Sonarr refused the deletion

**Security**
- Setup can no longer be reopened without authentication (settings from versions before 1.4, or a corrupted settings file, keep it locked)
- A password (8+ characters) is now required in the setup wizard; clearing the field in Settings no longer disables authentication
- Passwords stored with a salted hash (werkzeug scrypt/PBKDF2); legacy SHA-256 hashes are upgraded at next login
- Login: empty username rejected, constant-time comparisons, 5 failures per IP → 15 min lockout, no more open redirect via `?next=`
- `X-Forwarded-For` is only trusted with `TRUST_PROXY=true` (it could be spoofed to bypass the IP whitelist)
- All titles, torrent names, trackers and Seerr data are HTML-escaped in the UI (XSS)
- The Settings "Test" button never sends a stored secret to a URL other than the saved one
- Settings API only accepts known keys
- Removed the `/api/seerr/debug` endpoint and the unused CORS layer
- Session cookie set to `HttpOnly` + `SameSite=Lax`; `settings.json` written with `0600` permissions

**Reliability**
- `SECRET_KEY` auto-generated once and kept in `/data/secret_key` (no more lost settings after a restart)
- `settings.json` written atomically (temp file + rename)
- TMDB network/server errors are no longer cached forever (missing posters now retry)
- Plex libraries matched by TMDB/TVDB id instead of title (localized titles, same film in several libraries)
- Tautulli watch history matched on the exact title only ("Lost" no longer gets "Lost in Translation" stats)

**Features**
- qBittorrent 5.2+ API key authentication (Bearer), in setup wizard, settings and env (`QBIT_API_KEY`); username/password still supported

**Maintenance**
- Docker image published on `ghcr.io/matt-usk/removarr` (`:latest` + `:X.Y.Z`, amd64/arm64) and GitHub release created automatically on each version bump
- Dependencies updated: Flask 3.1.2, requests 2.32.5, gunicorn 23.0.0; flask-cors removed
- Docker: healthcheck, `.dockerignore`, `docker-compose.yml` aligned with the README, full `docker-compose.example.yml`
- Locale template synced with all keys

## v1.6.0 (2026-05-17)

**Features**
- **Plex integration**: connect directly with your Plex token to get library names for every media
- Filter by Plex library (dropdown populated from Plex `/library/sections` API)
- Sort by library name
- Plex service: configurable in setup wizard and settings page, with connection test
- Plex token encrypted at rest like all other API keys
- New `/api/libraries` endpoint returns available Plex library names

**Changes**
- Library mapping now uses Plex API directly (replaces Tautulli-based approach which only covered watched titles)

## v1.5.4 (2026-05-16)

**Fixes**
- qBittorrent 5.2.0 compatibility: login API now returns HTTP 204 instead of 200 with empty body (was causing "error 204" on all qBit operations)
- Fix applied to main login, setup test, and settings test endpoints

## v1.5.3 (2026-03-20)

**Features**
- Sort by "Recently added" / "Oldest added" — uses the date the media was added to Radarr/Sonarr
- Banner logo on GitHub README with centered trash icon

**Fixes**
- Trash icon properly centered in banner SVG

## v1.5.2 (2026-03-17)

**Security**
- `/api/setup/*` endpoints now locked after setup completion (prevented potential SSRF via test endpoint)
- Security audit against Huntarr vulnerabilities checklist — all points addressed

## v1.5.1 (2026-03-16)

**Fixes**
- Setup wizard: favicon on all pages, test buttons on all services (TMDB/Seerr/Tautulli), TMDB warning banner

## v1.5.0 (2026-03-16)

**Security**
- All API keys and service passwords encrypted at rest (Fernet/AES-128-CBC)
- Backward compatible with legacy plain-text settings

## v1.4.0 (2026-03-15)

**Features**
- Setup wizard on first launch (3-step guided configuration)
- Username/password configurable from Settings UI
- Eye toggle on all sensitive fields (API keys, passwords)
- Login page with username + password
- "Hide no torrent" filter in toolbar
- IP whitelist configurable from Settings page

**Fixes**
- Sticky header/toolbar restored (broken by overflow-x fix)

## v1.3.1 (2026-03-15)

**Performance**
- TMDB cache loaded at startup (was never called — 688 HTTP calls saved)
- Inverted word index for torrent matching (~2.5 min → ~9s for 688 items)
- qBittorrent torrent list cached 30s across enrichment batches (14 HTTP calls → 1)
- Batch size increased from 20 to 50 items

**Bug fixes**
- Files not deleted from disk on cascade delete (`delete_torrent_files` hardcoded to `false`)
- Unicode normalization for accented title matching (Yoroï ↔ Yoroi)
- TMDB cache filter discarded entries with empty title lists
- Refresh button didn't force reload
- Variable shadowing: `t` as parameter masked i18n `t()` function in 4 places
- Tautulli test button returned "unknown service"
- Gunicorn 2 workers → 1 worker + 4 threads (shared state issues)
- Session cache: ghost entries after delete, re-scan on navigation

**UI/UX**
- Card click opens torrent panel, checkbox (bottom-right) toggles selection
- Scan progress widget with real-time progress bar
- All hardcoded French strings replaced with i18n keys (~20 strings)
- Better error messages (timeout vs network error distinction)
- Fresh data on every page load (cache only for settings↔home navigation)
- Version number in settings page and logo tooltip

**Mobile**
- Complete responsive rewrite for screens < 768px
- Compact header, icon-only buttons, touch event handlers

**Infrastructure**
- No-cache HTTP headers on HTML responses
- Request and timing logs on enrichment and delete endpoints
- Version constant `APP_VERSION`, exposed via `/api/version`
