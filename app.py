from flask import Flask, jsonify, request, render_template, session, redirect, url_for, abort
from cryptography.fernet import Fernet
import requests
import re
import os
import logging
import threading
import json
import ipaddress
import hashlib
import secrets
import time
import unicodedata
import base64
import uuid
import hmac
from urllib.parse import urlparse
from werkzeug.security import generate_password_hash, check_password_hash

APP_VERSION = "1.9.0"

DATA_DIR = os.environ.get("DATA_DIR", "/data")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
logger.info(f"Removarr v{APP_VERSION} starting")


def _load_or_create_secret_key():
    """
    SECRET_KEY from env if set. Otherwise generate one ONCE and keep it in
    /data/secret_key, so sessions and encrypted API keys survive restarts.
    """
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key:
        return env_key
    path = os.path.join(DATA_DIR, "secret_key")
    try:
        if os.path.exists(path):
            with open(path) as f:
                key = f.read().strip()
            if key:
                return key
        os.makedirs(DATA_DIR, exist_ok=True)
        key = secrets.token_hex(32)
        with open(path, "w") as f:
            f.write(key)
        os.chmod(path, 0o600)
        logger.info("Generated a persistent SECRET_KEY in /data/secret_key")
        return key
    except Exception as e:
        logger.warning(f"Could not persist SECRET_KEY ({e}) — using a temporary one, "
                       "settings encryption will not survive a restart")
        return secrets.token_hex(32)


app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.config["SECRET_KEY"] = _load_or_create_secret_key()
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


# ─── Encryption for sensitive fields ─────────────────────────────────────────

# Derive a stable Fernet key from SECRET_KEY (Fernet needs 32 url-safe base64 bytes)
_fernet_key = base64.urlsafe_b64encode(hashlib.sha256(app.config["SECRET_KEY"].encode()).digest())
_fernet = Fernet(_fernet_key)

# Fields that are encrypted at rest in settings.json
ENCRYPTED_FIELDS = {
    "radarr_api_key", "sonarr_api_key", "qbit_password", "qbit_api_key",
    "tmdb_api_key", "seerr_api_key", "tautulli_api_key", "plex_token", "jellyfin_api_key",
}

def _encrypt(value):
    """Encrypt a string value. Returns prefixed encrypted string."""
    if not value or value.startswith("ENC:"):
        return value
    return "ENC:" + _fernet.encrypt(value.encode()).decode()

def _decrypt(value):
    """Decrypt a value. Returns plain text. Handles unencrypted legacy values."""
    if not value:
        return value
    if not value.startswith("ENC:"):
        return value  # Legacy unencrypted value — return as-is
    try:
        return _fernet.decrypt(value[4:].encode()).decode()
    except Exception:
        logger.warning("Failed to decrypt a field — SECRET_KEY may have changed")
        return ""


@app.after_request
def set_cache_headers(response):
    """Prevent browser from caching HTML pages (forces fresh load after deploy)."""
    if response.content_type and "text/html" in response.content_type:
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


# ─── Auth & IP whitelist ──────────────────────────────────────────────────────

def _get_auth_username():
    """Return configured username, or 'admin' as default."""
    # Settings file > env var > default
    u = _runtime_settings.get("removarr_username") or os.environ.get("REMOVARR_USERNAME", "").strip()
    return u if u else "admin"

def _get_password():
    """Return configured password (plain or hash), or None if auth disabled."""
    # Settings file takes priority (stored as hash)
    pw_hash = _runtime_settings.get("removarr_password_hash", "").strip()
    if pw_hash:
        return pw_hash
    # Fallback to env var (plain text)
    pw = os.environ.get("REMOVARR_PASSWORD", "").strip()
    return pw if pw else None

def _get_allowed_ips():
    """Return list of allowed IP networks, or None if whitelist disabled."""
    raw = (_runtime_settings.get("removarr_allowed_ips") or os.environ.get("REMOVARR_ALLOWED_IPS", "")).strip()
    if not raw:
        return None
    networks = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            networks.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            logger.warning(f"Invalid IP/CIDR in REMOVARR_ALLOWED_IPS: {part}")
    return networks if networks else None

TRUST_PROXY = os.environ.get("TRUST_PROXY", "").strip().lower() in ("1", "true", "yes")

def _get_client_ip():
    """
    Client IP. X-Forwarded-For is only trusted when TRUST_PROXY=true (i.e. Removarr
    sits behind a reverse proxy you control) — otherwise anyone could spoof it to
    bypass the IP whitelist.
    """
    if TRUST_PROXY:
        forwarded = request.headers.get("X-Forwarded-For", "").split(",")
        if forwarded and forwarded[0].strip():
            return forwarded[0].strip()
    return request.remote_addr or "127.0.0.1"

def _ip_allowed():
    """Check if client IP is in the whitelist (always True if no whitelist configured)."""
    networks = _get_allowed_ips()
    if networks is None:
        return True
    try:
        client = ipaddress.ip_address(_get_client_ip())
        return any(client in net for net in networks)
    except ValueError:
        return False

def _hash_password(pw):
    """Salted, slow hash (werkzeug scrypt/pbkdf2)."""
    return generate_password_hash(pw)

_LEGACY_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

def _verify_password(submitted):
    """
    Check a submitted password against the configured one.
    Handles: werkzeug hash (current), legacy unsalted SHA-256 (auto-upgraded on
    success), and REMOVARR_PASSWORD env var (plain text). Constant-time compares.
    """
    global _runtime_settings
    stored = _runtime_settings.get("removarr_password_hash", "").strip()
    if stored:
        if _LEGACY_SHA256_RE.match(stored):
            ok = hmac.compare_digest(hashlib.sha256(submitted.encode()).hexdigest(), stored)
            if ok:
                upgraded = dict(_runtime_settings)
                upgraded["removarr_password_hash"] = _hash_password(submitted)
                if save_settings(upgraded):
                    _runtime_settings = upgraded
                    logger.info("Upgraded legacy password hash")
            return ok
        try:
            return check_password_hash(stored, submitted)
        except Exception:
            return False
    env_pw = os.environ.get("REMOVARR_PASSWORD", "").strip()
    if env_pw:
        return hmac.compare_digest(submitted.encode(), env_pw.encode())
    return False

# ─── Login rate limiting (in memory, per IP) ─────────────────────────────────
_LOGIN_MAX_FAILS = 5
_LOGIN_WINDOW    = 15 * 60
_login_fails = {}
_login_lock  = threading.Lock()

def _login_blocked(ip):
    now = time.time()
    with _login_lock:
        fails = [t for t in _login_fails.get(ip, []) if now - t < _LOGIN_WINDOW]
        _login_fails[ip] = fails
        return len(fails) >= _LOGIN_MAX_FAILS

def _login_failed(ip):
    with _login_lock:
        _login_fails.setdefault(ip, []).append(time.time())

def _login_succeeded(ip):
    with _login_lock:
        _login_fails.pop(ip, None)

def _safe_next(url):
    """Only allow local redirects after login (no open redirect)."""
    if not url:
        return None
    p = urlparse(url)
    if p.scheme or p.netloc or not url.startswith("/") or url.startswith("//") or "\\" in url:
        return None
    return url

def _auth_required():
    """Return True if auth is enabled."""
    return _get_password() is not None

def _is_authenticated():
    """Check if current session is authenticated."""
    if not _auth_required():
        return True
    return session.get("authenticated") is True

def _check_access():
    """Combined IP + auth check. Returns error response or None if OK."""
    if not _ip_allowed():
        logger.warning(f"Blocked request from {_get_client_ip()} (not in whitelist)")
        abort(403)
    if not _is_authenticated():
        if request.path.startswith("/api/"):
            return jsonify({"error": "Unauthorized", "login_required": True}), 401
        return redirect(url_for("login_page"))
    return None


# ─── Settings (override env vars at runtime) ──────────────────────────────────

SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
_settings_lock = threading.Lock()
_settings_corrupt = False

def load_settings():
    """Load settings from disk. A corrupt file is flagged (never treated as 'no setup')."""
    global _settings_corrupt
    try:
        if os.path.exists(SETTINGS_FILE):
            with open(SETTINGS_FILE, "r") as f:
                return json.load(f)
    except Exception as e:
        _settings_corrupt = True
        logger.error(f"Could not load settings ({e}) — setup stays locked; fix or delete {SETTINGS_FILE}")
    return {}

def save_settings(data):
    """Atomic write: temp file + rename, so a crash never leaves a half-written file."""
    global _settings_corrupt
    try:
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        tmp = SETTINGS_FILE + ".tmp"
        with _settings_lock:
            with open(tmp, "w") as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, SETTINGS_FILE)
            try:
                os.chmod(SETTINGS_FILE, 0o600)
            except Exception:
                pass
        _settings_corrupt = False
        return True
    except Exception as e:
        logger.warning(f"Could not save settings: {e}")
        return False

def _cfg(key, env_key, default=""):
    """Get config value: settings file > env var > default. Auto-decrypts encrypted fields."""
    val = _runtime_settings.get(key) or os.environ.get(env_key, default)
    if key in ENCRYPTED_FIELDS and val:
        return _decrypt(val)
    return val

# Load settings once at startup, store in memory
_runtime_settings = load_settings()

def get_radarr_url():     return _cfg("radarr_url",     "RADARR_URL",     "http://localhost:7878")
def get_radarr_key():     return _cfg("radarr_api_key", "RADARR_API_KEY", "")
def get_sonarr_url():     return _cfg("sonarr_url",     "SONARR_URL",     "http://localhost:8989")
def get_sonarr_key():     return _cfg("sonarr_api_key", "SONARR_API_KEY", "")
def get_qbit_url():       return _cfg("qbit_url",       "QBIT_URL",       "http://localhost:8080")
def get_qbit_username():  return _cfg("qbit_username",  "QBIT_USERNAME",  "admin")
def get_qbit_password():  return _cfg("qbit_password",  "QBIT_PASSWORD",  "")
def get_qbit_api_key():   return _cfg("qbit_api_key",   "QBIT_API_KEY",   "")
def get_tmdb_key():       return _cfg("tmdb_api_key",   "TMDB_API_KEY",   "")
def get_seerr_url():      return _cfg("seerr_url",      "SEERR_URL",      "")
def get_seerr_key():      return _cfg("seerr_api_key",  "SEERR_API_KEY",  "")

# ─── TMDB ─────────────────────────────────────────────────────────────────────

CACHE_FILE   = os.environ.get("CACHE_FILE", "/data/tmdb_cache.json")
POSTERS_DIR  = os.path.join(os.path.dirname(os.environ.get("CACHE_FILE", "/data/tmdb_cache.json")), "posters")
_tmdb_cache = {}
_tmdb_lock  = threading.Lock()

def _load_cache():
    global _tmdb_cache
    try:
        if os.path.exists(CACHE_FILE):
            with open(CACHE_FILE, "r") as f:
                raw = json.load(f)
            # Discard stale entries that have no titles key at all (built before alt_titles support)
            _tmdb_cache = {k: v for k, v in raw.items() if "titles" in v}
            discarded = len(raw) - len(_tmdb_cache)
            logger.info(f"TMDB cache loaded: {len(_tmdb_cache)} entries ({discarded} stale discarded)")
    except Exception as e:
        logger.warning(f"Could not load TMDB cache: {e}")

_load_cache()  # Load cache at startup

def _save_cache():
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with _tmdb_lock:
            with open(CACHE_FILE, "w") as f:
                json.dump(_tmdb_cache, f)
    except Exception as e:
        logger.warning(f"Could not save TMDB cache: {e}")

def _tmdb_get(url):
    key = get_tmdb_key().strip('"').strip("'")
    if len(key) > 40:
        clean = re.sub(r'[?&]api_key=[^&]*', '', url).rstrip('?').rstrip('&')
        return requests.get(clean, headers={"Authorization": f"Bearer {key}"}, timeout=8)
    return requests.get(url, timeout=8)

def fetch_tmdb_data(media_id, media_type):
    if not get_tmdb_key() or not media_id:
        return {"poster": None, "titles": []}
    cache_key = f"{media_type}-{media_id}"
    with _tmdb_lock:
        if cache_key in _tmdb_cache:
            return _tmdb_cache[cache_key]
    result = {"poster": None, "titles": []}
    key = get_tmdb_key().strip('"').strip("'")
    cacheable = False
    try:
        if media_type == "movie":
            r = _tmdb_get(f"https://api.themoviedb.org/3/movie/{media_id}?api_key={key}&append_to_response=alternative_titles&language=fr-FR")
            if r.status_code == 404:
                cacheable = True
                raise LookupError("not found on TMDB")
            r.raise_for_status()
            data = r.json()
            result["poster"] = f"https://image.tmdb.org/t/p/w300{data['poster_path']}" if data.get("poster_path") else None
            titles = set()
            titles.add(data.get("title", "").lower())
            titles.add(data.get("original_title", "").lower())
            for t in data.get("alternative_titles", {}).get("titles", []):
                titles.add(t.get("title", "").lower())
            result["titles"] = [t for t in titles if t]
        else:
            r = _tmdb_get(f"https://api.themoviedb.org/3/find/{media_id}?api_key={key}&external_source=tvdb_id")
            r.raise_for_status()
            tv_list = r.json().get("tv_results", [])
            if tv_list:
                tv = tv_list[0]
                tmdb_tv_id = tv["id"]
                result["poster"] = f"https://image.tmdb.org/t/p/w300{tv['poster_path']}" if tv.get("poster_path") else None
                r2 = _tmdb_get(f"https://api.themoviedb.org/3/tv/{tmdb_tv_id}/alternative_titles?api_key={key}")
                titles = set()
                titles.add(tv.get("name", "").lower())
                titles.add(tv.get("original_name", "").lower())
                if r2.ok:
                    for t in r2.json().get("results", []):
                        titles.add(t.get("title", "").lower())
                result["titles"] = [t for t in titles if t]
        cacheable = True
    except LookupError:
        pass
    except Exception as e:
        # Don't log the URL: it may contain the API key
        logger.warning(f"TMDB fetch failed for {cache_key}: {type(e).__name__} — will retry later")
    if cacheable:
        with _tmdb_lock:
            _tmdb_cache[cache_key] = result
        _save_cache()
    return result

# ─── Poster cache (serve posters as local files) ──────────────────────────────

def get_poster_path(media_type, media_id):
    return os.path.join(POSTERS_DIR, f"{media_type}_{media_id}.jpg")

def poster_cached(media_type, media_id):
    return os.path.exists(get_poster_path(media_type, media_id))

def save_poster(media_type, media_id, url):
    try:
        os.makedirs(POSTERS_DIR, exist_ok=True)
        r = requests.get(url, timeout=10)
        if r.status_code == 200 and r.headers.get("content-type","").startswith("image"):
            with open(get_poster_path(media_type, media_id), "wb") as f:
                f.write(r.content)
            return True
    except Exception as e:
        logger.warning(f"Failed to save poster {media_type}_{media_id}: {e}")
    return False

# ─── Matching ─────────────────────────────────────────────────────────────────

def _slugify(s):
    if not s:
        return ""
    s = str(s).lower()
    # Normalize unicode: strip diacritics (é→e, ï→i, ü→u, etc.)
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return s

_LEADING_TAG_RE = re.compile(r'^\s*(?:[\[\(\{][^\]\)\}]*[\]\)\}]|www\.\S+)\s*[-_.:|]*\s*', re.I)
_YEAR_RE   = re.compile(r'^(19|20)\d{2}$')
_SEASON_RE = re.compile(r'^(s\d{1,2}(e\d{1,3})?|\d{1,2}x\d{1,3})$')
_SERIES_MARKERS = {"season", "saison", "seasons", "saisons", "complete", "integrale", "integral", "intégrale"}

def _clean_release_name(name):
    """Strip leading tags like '[Site.com] - ' or '(Group)' from a release name."""
    prev = None
    while prev != name:
        prev = name
        name = _LEADING_TAG_RE.sub("", name, count=1)
    return name

def _prepare_torrents(all_torrents):
    """Pre-compute tokens for all torrents. Call once per request."""
    result = []
    for t in all_torrents:
        tokens = _slugify(_clean_release_name(t.get("name") or "")).split()
        result.append({**t, "_tokens": tokens})
    return result

def _build_word_index(prepared_torrents):
    """Index torrents by the first token of their (cleaned) name: titles always come first."""
    idx = {}
    for i, t in enumerate(prepared_torrents):
        if t["_tokens"]:
            idx.setdefault(t["_tokens"][0], []).append(i)
    return idx

def _title_matches(title_tokens, tokens, year):
    """
    Strict match: the release name must START with the title, and what follows
    the title must look like a release marker:
      - movies: a year (equal to the media's year) within the next 4 tokens
      - series: end of name, a season/episode tag (S01, S01E02, 1x02), a year,
                or a word like 'saison' / 'complete' / 'integrale'
    This avoids matching 'Lost' against 'Movie.2025.1080p-LOST' or 'Lost in Space'.
    """
    n = len(title_tokens)
    if tokens[:n] != title_tokens:
        return False
    rest = tokens[n:]
    if year:
        for tok in rest[:4]:
            if _YEAR_RE.match(tok):
                return tok == str(year)
        return False
    if not rest:
        return True
    nxt = rest[0]
    return bool(_SEASON_RE.match(nxt) or _YEAR_RE.match(nxt) or nxt in _SERIES_MARKERS)

def find_matching_torrents(title, year=None, all_torrents=None, alt_titles=None, _word_index=None):
    if all_torrents is None:
        all_torrents = get_qbit_torrents()
    if all_torrents and "_tokens" not in all_torrents[0]:
        all_torrents = _prepare_torrents(all_torrents)
    if _word_index is None:
        _word_index = _build_word_index(all_torrents)

    searches = [title] + [t for t in (alt_titles or []) if t]
    seen_slugs, seen_hashes, matches = set(), set(), []
    for raw in searches:
        slug = _slugify(raw)
        if len(slug) < 2 or slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        title_tokens = slug.split()
        for i in _word_index.get(title_tokens[0], ()):
            t = all_torrents[i]
            h = t.get("hash", "")
            if h in seen_hashes:
                continue
            if _title_matches(title_tokens, t["_tokens"], year):
                matches.append(t)
                seen_hashes.add(h)
    return matches

# ─── qBittorrent ──────────────────────────────────────────────────────────────

qbit_session = requests.Session()

def _qbit_auth_headers(api_key=None):
    """qBittorrent >= 5.2.0 API key (Bearer). Stateless: no cookie, no login."""
    key = api_key if api_key is not None else get_qbit_api_key()
    return {"Authorization": f"Bearer {key}"} if key else {}

def _qbit_login_ok(r):
    # qBit < 5.2.0 returns 200 "Ok.", qBit >= 5.2.0 returns 204 with empty body
    return r.status_code in (200, 204) and r.text.strip() != "Fails."

def qbit_check(url, username="", password="", api_key=""):
    """Test qBittorrent credentials (API key preferred, username/password otherwise)."""
    url = url.rstrip("/")
    if api_key:
        r = requests.get(f"{url}/api/v2/app/version", headers=_qbit_auth_headers(api_key), timeout=5)
        return r.status_code == 200, r.status_code
    r = requests.post(f"{url}/api/v2/auth/login",
                      data={"username": username, "password": password}, timeout=5)
    return _qbit_login_ok(r), r.status_code

def qbit_login():
    """Open a session (username/password), or just verify the API key."""
    try:
        if get_qbit_api_key():
            r = qbit_session.get(f"{get_qbit_url()}/api/v2/app/version",
                                 headers=_qbit_auth_headers(), timeout=5)
            return r.status_code == 200
        r = qbit_session.post(f"{get_qbit_url()}/api/v2/auth/login",
                              data={"username": get_qbit_username(), "password": get_qbit_password()},
                              timeout=5)
        return _qbit_login_ok(r)
    except Exception as e:
        logger.error(f"qBittorrent login failed: {type(e).__name__}")
        return False

def qbit_request(method, path, **kwargs):
    """Call the qBittorrent WebAPI with the right auth; re-login once on 403 (cookie mode)."""
    url = f"{get_qbit_url()}{path}"
    headers = {**kwargs.pop("headers", {}), **_qbit_auth_headers()}
    r = qbit_session.request(method, url, headers=headers, **kwargs)
    if r.status_code == 403 and not get_qbit_api_key():
        qbit_login()
        r = qbit_session.request(method, url, headers=headers, **kwargs)
    return r

def get_qbit_torrents():
    try:
        r = qbit_request("GET", "/api/v2/torrents/info", timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        logger.error(f"Failed to get torrents: {type(e).__name__}")
        return []

# Short-lived cache for enrichment batches (avoid re-fetching qbit torrents 14 times)
_qbit_cache = {"data": None, "prepared": None, "word_index": None, "ts": 0}
QBIT_CACHE_TTL = 30  # seconds

def get_qbit_torrents_cached():
    """Get qbit torrents with 30s cache — used by enrich batches."""
    now = time.time()
    if _qbit_cache["data"] is not None and now - _qbit_cache["ts"] < QBIT_CACHE_TTL:
        return _qbit_cache["data"]
    data = get_qbit_torrents()
    prepared = _prepare_torrents(data)
    _qbit_cache["data"] = data
    _qbit_cache["prepared"] = prepared
    _qbit_cache["word_index"] = _build_word_index(prepared)
    _qbit_cache["ts"] = now
    return data

def get_prepared_torrents_cached():
    """Get pre-processed torrents with 30s cache."""
    now = time.time()
    if _qbit_cache["prepared"] is not None and now - _qbit_cache["ts"] < QBIT_CACHE_TTL:
        return _qbit_cache["prepared"]
    get_qbit_torrents_cached()  # populates all caches
    return _qbit_cache["prepared"] or []

def get_word_index_cached():
    """Get word index with 30s cache."""
    now = time.time()
    if _qbit_cache["word_index"] is not None and now - _qbit_cache["ts"] < QBIT_CACHE_TTL:
        return _qbit_cache["word_index"]
    get_qbit_torrents_cached()
    return _qbit_cache["word_index"] or {}

def delete_torrents(hashes, delete_files=False):
    if not hashes:
        return True
    try:
        r = qbit_request("POST", "/api/v2/torrents/delete",
                         data={"hashes": "|".join(hashes), "deleteFiles": str(bool(delete_files)).lower()},
                         timeout=10)
        return r.status_code == 200
    except Exception as e:
        logger.error(f"Failed to delete torrents: {type(e).__name__}")
        return False

# ─── Radarr ───────────────────────────────────────────────────────────────────

def get_radarr_movies():
    if not get_radarr_url() or not get_radarr_key():
        return []
    try:
        r = requests.get(f"{get_radarr_url()}/api/v3/movie",
                         headers={"X-Api-Key": get_radarr_key()}, timeout=10)
        return r.json()
    except Exception as e:
        logger.error(f"Radarr error: {e}")
        return []

def delete_radarr_movie(movie_id, delete_files=True):
    try:
        r = requests.delete(f"{get_radarr_url()}/api/v3/movie/{movie_id}",
                            params={"deleteFiles": delete_files, "addImportExclusion": False},
                            headers={"X-Api-Key": get_radarr_key()}, timeout=10)
        return r.status_code == 200
    except Exception as e:
        logger.error(f"Failed to delete movie {movie_id}: {e}")
        return False

# ─── Sonarr ───────────────────────────────────────────────────────────────────

def get_sonarr_series():
    if not get_sonarr_url() or not get_sonarr_key():
        return []
    try:
        r = requests.get(f"{get_sonarr_url()}/api/v3/series",
                         headers={"X-Api-Key": get_sonarr_key()}, timeout=10)
        return r.json()
    except Exception as e:
        logger.error(f"Sonarr error: {e}")
        return []

def delete_sonarr_series(series_id, delete_files=True):
    try:
        r = requests.delete(f"{get_sonarr_url()}/api/v3/series/{series_id}",
                            params={"deleteFiles": delete_files},
                            headers={"X-Api-Key": get_sonarr_key()}, timeout=10)
        return r.status_code == 200
    except Exception as e:
        logger.error(f"Failed to delete series {series_id}: {e}")
        return False

# ─── Seerr ────────────────────────────────────────────────────────────────────

def seerr_get_requests(tmdb_id, media_type):
    """Find all requests in Seerr for a given tmdbId."""
    if not get_seerr_url() or not get_seerr_key():
        return []
    headers = {"X-Api-Key": get_seerr_key()}
    status_map = {1: "pending", 2: "approved", 3: "declined", 4: "processing", 5: "available"}

    def parse_req(req):
        return {
            "id":           req.get("id"),
            "status":       status_map.get(req.get("status"), "unknown"),
            "status_code":  req.get("status"),
            "created_at":   req.get("createdAt", ""),
            "requested_by": req.get("requestedBy", {}).get("displayName", "?"),
            "seasons":      [s.get("seasonNumber") for s in req.get("seasons", [])],
        }

    results = []
    seen_ids = set()
    tmdb_id_int = int(tmdb_id) if tmdb_id else None

    try:
        # Strategy: scan /api/v1/request?filter=all and match by tmdbId
        # This works for ALL statuses including "available"
        skip = 0
        take = 100
        while True:
            r = requests.get(
                f"{get_seerr_url()}/api/v1/request",
                params={"filter": "all", "take": take, "skip": skip},
                headers=headers, timeout=10
            )
            if r.status_code != 200:
                break
            data = r.json()
            page_results = data.get("results", [])
            if not page_results:
                break
            for req in page_results:
                req_media = req.get("media", {})
                # Match by tmdbId (stored as tmdbId or id depending on Seerr version)
                req_tmdb = req_media.get("tmdbId") or req_media.get("externalServiceId")
                req_type = req.get("type", "")  # "movie" or "tv"
                expected_type = "movie" if media_type == "movie" else "tv"
                if (req_tmdb == tmdb_id_int or str(req_tmdb) == str(tmdb_id))                         and req_type == expected_type                         and req.get("id") not in seen_ids:
                    results.append(parse_req(req))
                    seen_ids.add(req.get("id"))
            # Check pagination
            total = data.get("pageInfo", {}).get("results", len(page_results))
            skip += take
            if skip >= total or len(page_results) < take:
                break
    except Exception as e:
        logger.warning(f"Seerr lookup failed for tmdb:{tmdb_id}: {e}")

    # Fallback: also check mediaInfo.requests directly
    if not results:
        try:
            media_endpoint = "movie" if media_type == "movie" else "tv"
            r = requests.get(
                f"{get_seerr_url()}/api/v1/{media_endpoint}/{tmdb_id}",
                headers=headers, timeout=8
            )
            if r.status_code == 200:
                media_info = r.json().get("mediaInfo") or {}
                for req in media_info.get("requests", []):
                    if req.get("id") not in seen_ids:
                        results.append(parse_req(req))
                        seen_ids.add(req.get("id"))
        except Exception as e:
            logger.warning(f"Seerr mediaInfo fallback failed: {e}")

    logger.info(f"Seerr: found {len(results)} requests for tmdb:{tmdb_id}")
    return results


def seerr_delete_request(request_id):
    """Delete a specific request from Seerr."""
    if not get_seerr_url() or not get_seerr_key():
        return False
    try:
        r = requests.delete(
            f"{get_seerr_url()}/api/v1/request/{request_id}",
            headers={"X-Api-Key": get_seerr_key()}, timeout=8
        )
        return r.status_code in (200, 204)
    except Exception as e:
        logger.warning(f"Seerr delete request {request_id} failed: {e}")
        return False


def _setup_completed():
    """
    Setup is considered done (and /setup + /api/setup are locked) when:
      - settings.json says so, or
      - a Radarr/Sonarr is already configured (settings.json from an older version, or env vars), or
      - settings.json exists but is unreadable (never reopen an unauthenticated setup on corruption)
    """
    if _settings_corrupt or _runtime_settings.get("setup_completed"):
        return True
    return bool((get_radarr_url() and get_radarr_key()) or (get_sonarr_url() and get_sonarr_key()))


# ─── Seed rules (hit & run warnings) ──────────────────────────────────────────

def _num(key, default):
    try:
        v = _runtime_settings.get(key)
        return float(v) if v not in (None, "") else float(default)
    except (TypeError, ValueError):
        return float(default)

def get_seed_rules():
    """
    Global minimum (hours, ratio) + per-tracker overrides.
    Custom rules: one per line, 'tracker hours ratio' (e.g. 'sharewood 72 1').
    A torrent is safe once it reached the hours OR the ratio (usual private-tracker rule).
    """
    rules = []
    for line in str(_runtime_settings.get("seed_rules_custom") or "").splitlines():
        parts = line.replace(",", ".").split()
        if len(parts) >= 2:
            try:
                rules.append({"tracker": parts[0].lower(), "hours": float(parts[1]),
                              "ratio": float(parts[2]) if len(parts) > 2 else 0.0})
            except ValueError:
                continue
    return {"hours": _num("seed_min_hours", 72), "ratio": _num("seed_min_ratio", 1.0), "custom": rules}

def seed_status(torrent, tracker_domains):
    """Returns {'warn': bool, 'warn_reason': str, 'rule_hours', 'rule_ratio'} for a qBittorrent torrent."""
    rules = get_seed_rules()
    hours, ratio = rules["hours"], rules["ratio"]
    for r in rules["custom"]:
        if any(r["tracker"] in d.lower() for d in tracker_domains):
            hours, ratio = r["hours"], r["ratio"]
            break
    progress = float(torrent.get("progress") or 0)
    seeded_h = int(torrent.get("seeding_time") or 0) / 3600
    t_ratio  = float(torrent.get("ratio") or 0)
    if progress < 1:
        return {"warn": True, "warn_reason": "incomplete", "rule_hours": hours, "rule_ratio": ratio}
    if hours <= 0 and ratio <= 0:
        return {"warn": False, "warn_reason": "", "rule_hours": hours, "rule_ratio": ratio}
    hours_ok = hours > 0 and seeded_h >= hours
    ratio_ok = ratio > 0 and t_ratio >= ratio
    if hours_ok or ratio_ok:
        return {"warn": False, "warn_reason": "", "rule_hours": hours, "rule_ratio": ratio}
    return {"warn": True, "warn_reason": "seed", "rule_hours": hours, "rule_ratio": ratio}


# ─── Seasons (series) ─────────────────────────────────────────────────────────

_SEASON_TOKEN_RE = re.compile(r'^s(\d{1,2})(?:e\d{1,3})*$')

def _torrent_seasons(name):
    """Season numbers named in a release ('Show.S02.MULTi' → {2}, 'Show.S01E03' → {1})."""
    found = set()
    for tok in _slugify(_clean_release_name(name)).split():
        m = _SEASON_TOKEN_RE.match(tok)
        if m:
            found.add(int(m.group(1)))
    return found

def delete_sonarr_season(series_id, season_number):
    """Delete all episode files of one season in Sonarr and unmonitor it (no re-download)."""
    headers = {"X-Api-Key": get_sonarr_key()}
    base = get_sonarr_url()
    r = requests.get(f"{base}/api/v3/episodefile", params={"seriesId": series_id}, headers=headers, timeout=15)
    r.raise_for_status()
    ids = [f["id"] for f in r.json() if f.get("seasonNumber") == season_number]
    if ids:
        r = requests.delete(f"{base}/api/v3/episodefile/bulk", json={"episodeFileIds": ids},
                            headers=headers, timeout=30)
        if r.status_code not in (200, 202, 204):
            return False, 0
    # Unmonitor the season so Sonarr doesn't grab it again
    r = requests.get(f"{base}/api/v3/series/{series_id}", headers=headers, timeout=10)
    if r.ok:
        series = r.json()
        for se in series.get("seasons", []):
            if se.get("seasonNumber") == season_number:
                se["monitored"] = False
        requests.put(f"{base}/api/v3/series/{series_id}", json=series, headers=headers, timeout=15)
    return True, len(ids)


# ─── History ──────────────────────────────────────────────────────────────────

HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
TRASH_FILE   = os.path.join(DATA_DIR, "trash.json")
_store_lock  = threading.Lock()
HISTORY_MAX  = 2000

def _load_json_list(path):
    try:
        if os.path.exists(path):
            with open(path) as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception as e:
        logger.warning(f"Could not read {path}: {e}")
    return []

def _save_json_list(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)

def add_history(entry):
    with _store_lock:
        hist = _load_json_list(HISTORY_FILE)
        hist.insert(0, entry)
        _save_json_list(HISTORY_FILE, hist[:HISTORY_MAX])

def load_trash():
    with _store_lock:
        return _load_json_list(TRASH_FILE)


# ─── Cascade delete (shared by immediate delete, trash and season delete) ────

def perform_delete(data, source="immediate"):
    """
    data: {id, type, title, year, size, tmdb_id, torrent_hashes, torrent_names}
    Order matters: Radarr/Sonarr first; torrents and files only if that succeeded.
    """
    media_id   = data.get("id")
    media_type = data.get("type")
    hashes     = [h for h in (data.get("torrent_hashes") or []) if isinstance(h, str)]
    results = {"arr_deleted": False, "torrents_deleted": False, "seerr_deleted": 0, "errors": []}

    if media_type == "movie":
        results["arr_deleted"] = delete_radarr_movie(media_id, delete_files=True)
    elif media_type == "series":
        results["arr_deleted"] = delete_sonarr_series(media_id, delete_files=True)
    if not results["arr_deleted"]:
        results["errors"].append("Échec suppression dans Radarr/Sonarr — torrents conservés")
        results["success"] = False
        return results

    results["torrents_deleted"] = delete_torrents(hashes, delete_files=True) if hashes else True
    if not results["torrents_deleted"]:
        results["errors"].append("Échec suppression torrents qBittorrent")

    tmdb_id = data.get("tmdb_id")
    if tmdb_id and get_seerr_url() and get_seerr_key():
        try:
            for req in seerr_get_requests(tmdb_id, media_type):
                if req.get("id") and seerr_delete_request(req["id"]):
                    results["seerr_deleted"] += 1
        except Exception as e:
            logger.warning(f"Seerr cleanup failed: {type(e).__name__}")

    try:
        path = get_poster_path(media_type, media_id)
        if os.path.exists(path):
            os.remove(path)
    except Exception:
        pass

    results["success"] = True
    add_history({
        "ts": int(time.time()), "source": source,
        "type": media_type, "id": media_id,
        "title": data.get("title", ""), "year": data.get("year"),
        "size": int(data.get("size") or 0),
        "torrents": [n for n in (data.get("torrent_names") or []) if isinstance(n, str)][:50],
        "torrent_count": len(hashes),
        "season": data.get("season"),
    })
    _qbit_cache["ts"] = 0  # torrent list changed
    return results


# ─── Trash (delayed deletion) ────────────────────────────────────────────────

def arr_media_exists(media_type, media_id):
    """True / False (404) / None (could not tell)."""
    try:
        if media_type == "movie":
            r = requests.get(f"{get_radarr_url()}/api/v3/movie/{media_id}",
                             headers={"X-Api-Key": get_radarr_key()}, timeout=10)
        else:
            r = requests.get(f"{get_sonarr_url()}/api/v3/series/{media_id}",
                             headers={"X-Api-Key": get_sonarr_key()}, timeout=10)
        if r.status_code == 404:
            return False
        return True if r.ok else None
    except Exception:
        return None

def trash_days():
    return max(0.0, _num("trash_days", 7))

def _run_trash_due(force_ids=None, force_all=False):
    """Execute deletions that are due (or forced). Returns list of results."""
    now = time.time()
    with _store_lock:
        trash = _load_json_list(TRASH_FILE)
    due = [e for e in trash if force_all or (force_ids and e["entry_id"] in force_ids)
           or (not force_ids and e["delete_at"] <= now)]
    done, out = set(), []
    for e in due:
        res = perform_delete(e, source="trash")
        out.append({"entry_id": e["entry_id"], "title": e.get("title"), **res})
        if res.get("success") or arr_media_exists(e.get("type"), e.get("id")) is False:
            # deleted, or already gone from Radarr/Sonarr → drop it from the trash
            # (on a temporary error, e.g. Radarr down, it stays and is retried later)
            done.add(e["entry_id"])
    if done:
        with _store_lock:
            trash = [e for e in _load_json_list(TRASH_FILE) if e["entry_id"] not in done]
            _save_json_list(TRASH_FILE, trash)
    return out

def _trash_worker():
    time.sleep(30)  # let the app finish starting
    while True:
        try:
            if _setup_completed():
                for r in _run_trash_due():
                    logger.info(f"Trash: deleted {r.get('title')} (success={r.get('success')})")
        except Exception as e:
            logger.warning(f"Trash worker error: {type(e).__name__}: {e}")
        time.sleep(300)

threading.Thread(target=_trash_worker, daemon=True, name="trash-worker").start()


# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    if not _setup_completed():
        return redirect(url_for("setup_page"))
    response = app.make_response(render_template("index.html"))
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

@app.route("/setup")
def setup_page():
    if _setup_completed():
        return redirect(url_for("index"))
    return render_template("setup.html")

# ─── Auth routes ─────────────────────────────────────────────────────────────

@app.before_request
def enforce_access():
    """Enforce IP whitelist and auth on every request except login/setup endpoints."""
    # Always allow login, logout
    if request.path in ("/login", "/logout"):
        return None
    # Setup pages: only accessible before setup is completed
    if request.path == "/setup" or request.path.startswith("/api/setup"):
        if _setup_completed():
            if request.path.startswith("/api/"):
                return jsonify({"error": "Setup already completed"}), 403
            return redirect(url_for("index"))
        return None
    # Public read-only endpoints (no sensitive data)
    if request.path == "/api/config-status":
        return None
    if request.path == "/api/version":
        return None
    # Always allow static files
    if request.path.startswith("/static/"):
        return None
    err = _check_access()
    if err is not None:
        return err

@app.route("/login", methods=["GET"])
def login_page():
    if not _auth_required():
        return redirect(url_for("index"))
    if _is_authenticated():
        return redirect(url_for("index"))
    error = request.args.get("error", "")
    return render_template("login.html", error=error)

@app.route("/login", methods=["POST"])
def login_post():
    if not _ip_allowed():
        abort(403)
    if not _auth_required():
        return redirect(url_for("index"))
    ip = _get_client_ip()
    if _login_blocked(ip):
        logger.warning(f"Login blocked for {ip}: too many failed attempts")
        return redirect(url_for("login_page") + "?error=locked")
    submitted_user = request.form.get("username", "").strip()
    submitted_pw = request.form.get("password", "")
    user_ok = hmac.compare_digest(submitted_user.encode(), _get_auth_username().encode())
    pw_ok = _verify_password(submitted_pw)
    if user_ok and pw_ok:
        _login_succeeded(ip)
        session.clear()
        session["authenticated"] = True
        session.permanent = True
        return redirect(_safe_next(request.args.get("next")) or url_for("index"))
    _login_failed(ip)
    logger.warning(f"Failed login from {ip}")
    return redirect(url_for("login_page") + "?error=1")

@app.route("/logout")
def logout():
    session.clear()
    if _auth_required():
        return redirect(url_for("login_page"))
    return redirect(url_for("index"))



# ─── Tautulli ─────────────────────────────────────────────────────────────────

def get_tautulli_url():
    return _cfg("tautulli_url", "TAUTULLI_URL", "").rstrip("/")

def get_tautulli_key():
    return _cfg("tautulli_api_key", "TAUTULLI_API_KEY", "")

def tautulli_configured():
    return bool(get_tautulli_url() and get_tautulli_key())

def fetch_tautulli_history():
    """Fetch full watch history from Tautulli. Returns dict keyed by title_lower -> {last_watched, play_count}."""
    if not tautulli_configured():
        return {}
    try:
        url = get_tautulli_url() + "/api/v2"
        # Fetch up to 10000 records to cover full library
        params = {
            "apikey": get_tautulli_key(),
            "cmd": "get_history",
            "length": 10000,
            "media_type": "movie,episode",
        }
        r = requests.get(url, params=params, timeout=15)
        data = r.json()
        records = data.get("response", {}).get("data", {}).get("data", [])

        history = {}
        for rec in records:
            title = (rec.get("title") or "").lower().strip()
            # For episodes, use grandparent_title (show name)
            if rec.get("media_type") == "episode":
                title = (rec.get("grandparent_title") or rec.get("title") or "").lower().strip()
            year = rec.get("year") or rec.get("grandparent_year")
            watched_at = rec.get("date") or rec.get("started")  # unix timestamp

            key = title
            if key not in history:
                history[key] = {"last_watched": watched_at, "play_count": 0}
            history[key]["play_count"] += 1
            if watched_at and watched_at > history[key].get("last_watched", 0):
                history[key]["last_watched"] = watched_at

        logger.info(f"Tautulli: loaded history for {len(history)} titles")
        return history
    except Exception as e:
        logger.warning(f"Tautulli history fetch failed: {e}")
        return {}


# ─── Plex integration (library mapping) ──────────────────────────────────────

def get_plex_url():
    return _cfg("plex_url", "PLEX_URL", "").rstrip("/")

def get_plex_token():
    return _cfg("plex_token", "PLEX_TOKEN", "")

def plex_configured():
    return bool(get_plex_url() and get_plex_token())

def _plex_headers():
    return {"X-Plex-Token": get_plex_token(), "Accept": "application/json"}

def fetch_plex_libraries():
    """Fetch Plex library sections. Returns dict {section_id: section_name}."""
    if not plex_configured():
        return {}
    try:
        r = requests.get(f"{get_plex_url()}/library/sections",
                         headers=_plex_headers(), timeout=10)
        data = r.json().get("MediaContainer", {}).get("Directory", [])
        libs = {}
        for lib in data:
            key = str(lib.get("key", ""))
            title = lib.get("title", "")
            lib_type = lib.get("type", "")
            if key and title and lib_type in ("movie", "show"):
                libs[key] = title
        logger.info(f"Plex: loaded {len(libs)} libraries: {', '.join(libs.values())}")
        return libs
    except Exception as e:
        logger.warning(f"Plex libraries fetch failed: {e}")
        return {}

_PLEX_LEGACY_GUID_RE = re.compile(r'(themoviedb|thetvdb)://(\d+)')

def _plex_ids(m):
    """Extract ('tmdb'|'tvdb', id) pairs from a Plex item (new 'Guid' list and legacy agents)."""
    ids = set()
    for g in m.get("Guid") or []:
        gid = g.get("id", "")
        if "://" in gid:
            src, val = gid.split("://", 1)
            if src in ("tmdb", "tvdb") and val.isdigit():
                ids.add((src, val))
    for src, val in _PLEX_LEGACY_GUID_RE.findall(m.get("guid") or ""):
        ids.add(("tmdb" if src == "themoviedb" else "tvdb", val))
    return ids

def fetch_plex_library_media(section_id):
    """Fetch all items of a Plex library section with their TMDB/TVDB ids."""
    if not plex_configured():
        return []
    try:
        r = requests.get(f"{get_plex_url()}/library/sections/{section_id}/all",
                         params={"includeGuids": 1},
                         headers=_plex_headers(), timeout=60)
        r.raise_for_status()
        data = r.json().get("MediaContainer", {}).get("Metadata", [])
        return [{"title": m.get("title", ""), "ids": _plex_ids(m), "rating_key": str(m.get("ratingKey", ""))}
                for m in data]
    except Exception as e:
        logger.warning(f"Plex library {section_id} fetch failed: {type(e).__name__}")
        return []

# Plex library mapping caches
_plex_map = {"by_id": {}, "by_title": {}, "by_rk": {}}
_plex_map_ts = 0
_plex_map_lock = threading.Lock()
_plex_libs = {}
_plex_libs_ts = 0
PLEX_CACHE_TTL = 600  # 10 minutes

def get_plex_libraries_cached():
    global _plex_libs, _plex_libs_ts
    if not plex_configured():
        return {}
    now = time.time()
    if now - _plex_libs_ts > PLEX_CACHE_TTL:
        _plex_libs = fetch_plex_libraries()
        _plex_libs_ts = now
    return _plex_libs

def get_plex_library_map_cached():
    """
    Returns {"by_id": {(src, id): [libs]}, "by_title": {slug: [libs]}}.
    Matching by TMDB/TVDB id is reliable (localized titles, same film in 4K + HD libraries);
    the title map is only a fallback for items without ids.
    """
    global _plex_map, _plex_map_ts
    if not plex_configured():
        return {"by_id": {}, "by_title": {}, "by_rk": {}}
    with _plex_map_lock:
        if time.time() - _plex_map_ts > PLEX_CACHE_TTL:
            by_id, by_title, by_rk = {}, {}, {}
            for section_id, lib_name in get_plex_libraries_cached().items():
                for m in fetch_plex_library_media(section_id):
                    if m["rating_key"]:
                        by_rk[m["rating_key"]] = m["ids"]
                    for key in m["ids"]:
                        libs = by_id.setdefault(key, [])
                        if lib_name not in libs:
                            libs.append(lib_name)
                    slug = _slugify(m["title"])
                    if slug:
                        libs = by_title.setdefault(slug, [])
                        if lib_name not in libs:
                            libs.append(lib_name)
            _plex_map = {"by_id": by_id, "by_title": by_title, "by_rk": by_rk}
            _plex_map_ts = time.time()
            logger.info(f"Plex: mapped {len(by_id)} ids / {len(by_title)} titles to libraries")
        return _plex_map

def _media_id_key(item):
    """('tmdb', id) for movies, ('tvdb', id) for series — how media servers are matched."""
    if item.get("type") == "movie" and item.get("tmdb_id"):
        return ("tmdb", str(item["tmdb_id"]))
    if item.get("type") == "series" and item.get("tvdb_id"):
        return ("tvdb", str(item["tvdb_id"]))
    return None

def _libs_from_map(pm, item):
    key = _media_id_key(item)
    if key and pm["by_id"].get(key):
        return pm["by_id"][key]
    return pm["by_title"].get(_slugify(item.get("title", "")), [])

def plex_libraries_for(item):
    """Plex library names containing this Radarr/Sonarr item."""
    return _libs_from_map(get_plex_library_map_cached(), item)

def _add_watch(agg, key, ts):
    e = agg.setdefault(key, {"last_watched": 0, "play_count": 0})
    e["play_count"] += 1
    if ts and ts > e["last_watched"]:
        e["last_watched"] = ts

def fetch_plex_history():
    """
    Watch history from Plex itself (fallback when Tautulli isn't configured).
    Only completed plays are recorded by Plex. Returns {('tmdb'|'tvdb', id): {last_watched, play_count}}.
    """
    if not plex_configured():
        return {}
    by_rk = get_plex_library_map_cached()["by_rk"]
    agg, start, size = {}, 0, 1000
    try:
        while start < 50000:
            r = requests.get(f"{get_plex_url()}/status/sessions/history/all",
                             params={"sort": "viewedAt:desc",
                                     "X-Plex-Container-Start": start, "X-Plex-Container-Size": size},
                             headers=_plex_headers(), timeout=30)
            r.raise_for_status()
            items = r.json().get("MediaContainer", {}).get("Metadata", []) or []
            for h in items:
                if h.get("type") == "episode":
                    rk = str(h.get("grandparentRatingKey") or (h.get("grandparentKey") or "").rsplit("/", 1)[-1])
                else:
                    rk = str(h.get("ratingKey") or "")
                for key in by_rk.get(rk, ()):
                    _add_watch(agg, key, int(h.get("viewedAt") or 0))
            if len(items) < size:
                break
            start += size
        logger.info(f"Plex: watch history for {len(agg)} ids")
    except Exception as e:
        logger.warning(f"Plex history fetch failed: {type(e).__name__}")
    return agg


# ─── Jellyfin (BETA — not tested on a real server) ───────────────────────────

def get_jellyfin_url():
    return _cfg("jellyfin_url", "JELLYFIN_URL", "").rstrip("/")

def get_jellyfin_key():
    return _cfg("jellyfin_api_key", "JELLYFIN_API_KEY", "")

def jellyfin_configured():
    return bool(get_jellyfin_url() and get_jellyfin_key())

def _jf_headers(key=None):
    return {"X-Emby-Token": key if key is not None else get_jellyfin_key(), "Accept": "application/json"}

def _jf_get(path, params=None, timeout=30):
    r = requests.get(f"{get_jellyfin_url()}{path}", params=params, headers=_jf_headers(), timeout=timeout)
    r.raise_for_status()
    return r.json()

def _jf_ids(item):
    ids = set()
    for src, val in (item.get("ProviderIds") or {}).items():
        s = src.lower()
        if s in ("tmdb", "tvdb") and str(val).isdigit():
            ids.add((s, str(val)))
    return ids

_jf_map = {"by_id": {}, "by_title": {}, "by_item": {}, "libs": {}}
_jf_map_ts = 0
_jf_lock = threading.Lock()

def get_jellyfin_map_cached():
    """Jellyfin libraries and their items (TMDB/TVDB ids), refreshed every 10 min."""
    global _jf_map, _jf_map_ts
    empty = {"by_id": {}, "by_title": {}, "by_item": {}, "libs": {}}
    if not jellyfin_configured():
        return empty
    with _jf_lock:
        if time.time() - _jf_map_ts > PLEX_CACHE_TTL:
            by_id, by_title, by_item, libs = {}, {}, {}, {}
            try:
                for lib in _jf_get("/Library/VirtualFolders", timeout=10) or []:
                    if lib.get("CollectionType") not in ("movies", "tvshows", None):
                        continue
                    lib_id, lib_name = lib.get("ItemId"), lib.get("Name", "")
                    if not lib_id or not lib_name:
                        continue
                    libs[lib_id] = lib_name
                    data = _jf_get("/Items", {"ParentId": lib_id, "Recursive": "true",
                                              "IncludeItemTypes": "Movie,Series", "Fields": "ProviderIds",
                                              "EnableImages": "false", "EnableUserData": "false"}, timeout=60)
                    for it in data.get("Items", []):
                        ids = _jf_ids(it)
                        by_item[it.get("Id")] = ids
                        for key in ids:
                            names = by_id.setdefault(key, [])
                            if lib_name not in names:
                                names.append(lib_name)
                        slug = _slugify(it.get("Name", ""))
                        if slug:
                            names = by_title.setdefault(slug, [])
                            if lib_name not in names:
                                names.append(lib_name)
                logger.info(f"Jellyfin: {len(libs)} libraries, {len(by_item)} items")
            except Exception as e:
                logger.warning(f"Jellyfin libraries fetch failed: {type(e).__name__}")
            _jf_map = {"by_id": by_id, "by_title": by_title, "by_item": by_item, "libs": libs}
            _jf_map_ts = time.time()
        return _jf_map

def jellyfin_libraries_for(item):
    return _libs_from_map(get_jellyfin_map_cached(), item)

def _iso_to_ts(s):
    """'2024-05-01T20:15:30.1234567Z' → unix timestamp (UTC). Jellyfin dates are UTC."""
    try:
        import calendar
        return int(calendar.timegm(time.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S")))
    except Exception:
        return 0

def fetch_jellyfin_history():
    """Played movies/episodes for every Jellyfin user. Returns {('tmdb'|'tvdb', id): {last_watched, play_count}}."""
    if not jellyfin_configured():
        return {}
    jm = get_jellyfin_map_cached()
    agg = {}
    try:
        for user in _jf_get("/Users", timeout=10) or []:
            uid = user.get("Id")
            if not uid:
                continue
            for item_type in ("Movie", "Episode"):
                data = _jf_get(f"/Users/{uid}/Items", {
                    "Recursive": "true", "IncludeItemTypes": item_type, "Filters": "IsPlayed",
                    "Fields": "ProviderIds", "EnableImages": "false"}, timeout=60)
                for it in data.get("Items", []):
                    ud = it.get("UserData") or {}
                    ts = _iso_to_ts(ud.get("LastPlayedDate")) if ud.get("LastPlayedDate") else 0
                    plays = max(1, int(ud.get("PlayCount") or 1))
                    keys = _jf_ids(it) if item_type == "Movie" else jm["by_item"].get(it.get("SeriesId"), set())
                    for key in keys:
                        for _ in range(plays):
                            _add_watch(agg, key, ts)
        logger.info(f"Jellyfin: watch history for {len(agg)} ids")
    except Exception as e:
        logger.warning(f"Jellyfin history fetch failed: {type(e).__name__}")
    return agg


# ─── Media server facade: libraries + watch history from whatever is configured ─

def library_names_for(item):
    names = []
    for n in plex_libraries_for(item) + jellyfin_libraries_for(item):
        if n not in names:
            names.append(n)
    return names

def all_library_names():
    names = set(get_plex_libraries_cached().values()) | set(get_jellyfin_map_cached()["libs"].values())
    return sorted(names)

def watch_source():
    """Priority: Tautulli (richest) > Plex > Jellyfin."""
    if tautulli_configured():
        return "tautulli"
    if plex_configured():
        return "plex"
    if jellyfin_configured():
        return "jellyfin"
    return None

_server_hist = {"data": {}, "ts": 0, "source": None}
_server_hist_lock = threading.Lock()

def get_server_history_cached(source):
    with _server_hist_lock:
        if _server_hist["source"] != source or time.time() - _server_hist["ts"] > 300:
            _server_hist["data"] = fetch_plex_history() if source == "plex" else fetch_jellyfin_history()
            _server_hist["ts"] = time.time()
            _server_hist["source"] = source
        return _server_hist["data"]

def watch_info_for(item):
    src = watch_source()
    if src == "tautulli":
        return lookup_tautulli(item.get("title", ""), get_tautulli_history_cached())
    if src in ("plex", "jellyfin"):
        key = _media_id_key(item)
        return get_server_history_cached(src).get(key) if key else None
    return None

# Module-level cache for Tautulli history (refreshed with media enrichment)
_tautulli_cache = {}
_tautulli_cache_ts = 0
TAUTULLI_CACHE_TTL = 300  # 5 minutes

def get_tautulli_history_cached():
    global _tautulli_cache, _tautulli_cache_ts
    if not tautulli_configured():
        return {}
    now = time.time()
    if now - _tautulli_cache_ts > TAUTULLI_CACHE_TTL:
        _tautulli_cache = fetch_tautulli_history()
        _tautulli_cache_ts = now
    return _tautulli_cache

def lookup_tautulli(title, history):
    """
    Look up a media title in the Tautulli history dict.
    Exact match on the normalized title only: 'Lost' must not pick up 'Lost in Translation'.
    """
    if not title:
        return None
    key = title.lower().strip()
    if key in history:
        return history[key]
    slug = _slugify(title)
    for k, v in history.items():
        if _slugify(k) == slug:
            return v
    return None

@app.route("/api/status")
def status():
    results = {}
    try:
        r = requests.get(f"{get_radarr_url()}/api/v3/system/status",
                         headers={"X-Api-Key": get_radarr_key()}, timeout=5)
        results["radarr"] = {"ok": r.status_code == 200, "version": r.json().get("version", "?")}
    except:
        results["radarr"] = {"ok": False}
    try:
        r = requests.get(f"{get_sonarr_url()}/api/v3/system/status",
                         headers={"X-Api-Key": get_sonarr_key()}, timeout=5)
        results["sonarr"] = {"ok": r.status_code == 200, "version": r.json().get("version", "?")}
    except:
        results["sonarr"] = {"ok": False}
    results["qbittorrent"] = {"ok": qbit_login()}
    # Tautulli (optional)
    if tautulli_configured():
        try:
            r = requests.get(get_tautulli_url() + "/api/v2",
                           params={"apikey": get_tautulli_key(), "cmd": "get_server_info"},
                           timeout=5)
            results["tautulli"] = {"ok": r.status_code == 200, "configured": True}
        except Exception:
            results["tautulli"] = {"ok": False, "configured": True}
    else:
        results["tautulli"] = {"ok": False, "configured": False}
    # Plex
    if plex_configured():
        try:
            r = requests.get(f"{get_plex_url()}/identity",
                             headers=_plex_headers(), timeout=5)
            results["plex"] = {"ok": r.status_code == 200, "configured": True}
        except:
            results["plex"] = {"ok": False, "configured": True}
    else:
        results["plex"] = {"ok": False, "configured": False}
    # Jellyfin (BETA)
    if jellyfin_configured():
        try:
            r = requests.get(f"{get_jellyfin_url()}/System/Info", headers=_jf_headers(), timeout=5)
            results["jellyfin"] = {"ok": r.status_code == 200, "configured": True}
        except Exception:
            results["jellyfin"] = {"ok": False, "configured": True}
    else:
        results["jellyfin"] = {"ok": False, "configured": False}
    results["watch_source"] = watch_source()
    return jsonify(results)


@app.route("/api/config-status")
def config_status():
    """Returns whether any configuration exists (env vars or settings file)."""
    has_radarr  = bool(get_radarr_url() and get_radarr_key())
    has_sonarr  = bool(get_sonarr_url() and get_sonarr_key())
    has_qbit    = bool(get_qbit_url())
    configured  = has_radarr or has_sonarr
    return jsonify({
        "configured": configured,
        "setup_required": not _setup_completed(),
        "has_radarr": has_radarr,
        "has_sonarr": has_sonarr,
        "has_qbit":   has_qbit,
    })


@app.route("/api/setup", methods=["POST"])
def run_setup():
    """Initial setup: save all config at once and mark setup as completed."""
    global _runtime_settings
    if _setup_completed():
        return jsonify({"success": False, "error": "Setup already completed"}), 400

    data = request.json or {}
    merged = {}

    # Auth
    username = data.get("removarr_username", "admin").strip()
    password = data.get("removarr_password", "").strip()
    if len(password) < 8:
        return jsonify({"success": False, "error": "Password must be at least 8 characters"}), 400
    merged["removarr_username"] = username or "admin"
    merged["removarr_password_hash"] = _hash_password(password)

    # Services — encrypt sensitive fields
    for key in ["radarr_url", "radarr_api_key", "sonarr_url", "sonarr_api_key",
                "qbit_url", "qbit_username", "qbit_password", "qbit_api_key",
                "tmdb_api_key", "seerr_url", "seerr_api_key",
                "tautulli_url", "tautulli_api_key",
                "plex_url", "plex_token", "jellyfin_url", "jellyfin_api_key"]:
        val = data.get(key, "").strip()
        if val:
            if key in ENCRYPTED_FIELDS:
                merged[key] = _encrypt(val)
            else:
                merged[key] = val

    merged["setup_completed"] = True

    if save_settings(merged):
        _runtime_settings = merged
        logger.info(f"Setup completed: {len(merged)} settings saved")
        try:
            qbit_login()
        except:
            pass
        # Auto-login the user who just set up
        session["authenticated"] = True
        session.permanent = True
        return jsonify({"success": True})
    return jsonify({"success": False, "error": "Could not save settings"}), 500


@app.route("/api/setup/test", methods=["POST"])
def setup_test_service():
    """Test a service during setup (before settings are saved)."""
    data = request.json or {}
    service = data.get("service", "")
    try:
        if service == "radarr":
            url = data.get("url", "").rstrip("/")
            key = data.get("api_key", "")
            r = requests.get(f"{url}/api/v3/system/status", headers={"X-Api-Key": key}, timeout=5)
            return jsonify({"ok": r.status_code == 200})
        elif service == "sonarr":
            url = data.get("url", "").rstrip("/")
            key = data.get("api_key", "")
            r = requests.get(f"{url}/api/v3/system/status", headers={"X-Api-Key": key}, timeout=5)
            return jsonify({"ok": r.status_code == 200})
        elif service == "qbit":
            ok, _ = qbit_check(data.get("url", ""), data.get("username", "admin"),
                               data.get("password", ""), data.get("api_key", ""))
            return jsonify({"ok": ok})
        elif service == "tmdb":
            key = data.get("api_key", "").strip('"').strip("'")
            r = requests.get(
                "https://api.themoviedb.org/3/configuration",
                headers={"Authorization": f"Bearer {key}"} if len(key) > 40 else {},
                params={} if len(key) > 40 else {"api_key": key},
                timeout=5
            )
            return jsonify({"ok": r.status_code == 200})
        elif service == "seerr":
            url = data.get("url", "").rstrip("/")
            key = data.get("api_key", "")
            r = requests.get(f"{url}/api/v1/settings/public", headers={"X-Api-Key": key}, timeout=5)
            return jsonify({"ok": r.status_code == 200})
        elif service == "tautulli":
            url = data.get("url", "").rstrip("/")
            key = data.get("api_key", "")
            r = requests.get(f"{url}/api/v2",
                             params={"apikey": key, "cmd": "get_server_info"}, timeout=5)
            return jsonify({"ok": r.status_code == 200})
        elif service == "plex":
            url = data.get("url", "").rstrip("/")
            token = data.get("token", "")
            r = requests.get(f"{url}/identity",
                             headers={"X-Plex-Token": token, "Accept": "application/json"}, timeout=5)
            return jsonify({"ok": r.status_code == 200})
        elif service == "jellyfin":
            url = data.get("url", "").rstrip("/")
            r = requests.get(f"{url}/System/Info", headers=_jf_headers(data.get("api_key", "")), timeout=5)
            return jsonify({"ok": r.status_code == 200})
        else:
            return jsonify({"ok": False, "error": "Unknown service"})
    except requests.exceptions.ConnectionError:
        return jsonify({"ok": False, "error": "Connexion refusée"})
    except requests.exceptions.Timeout:
        return jsonify({"ok": False, "error": "Timeout"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/version")
def get_version():
    return jsonify({"version": APP_VERSION})


@app.route("/api/libraries")
def get_libraries():
    """Library names from Plex and/or Jellyfin."""
    return jsonify({"libraries": all_library_names()})


@app.route("/api/locales")
def list_locales():
    """List available locale files."""
    import glob
    locales_dir = os.path.join(os.path.dirname(__file__), "locales")
    result = []
    for path in sorted(glob.glob(os.path.join(locales_dir, "*.json"))):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            meta = data.get("_meta", {})
            result.append({
                "lang":  meta.get("lang", os.path.basename(path).replace(".json", "")),
                "label": meta.get("label", os.path.basename(path).replace(".json", "")),
            })
        except Exception as e:
            logger.warning(f"Could not read locale {path}: {e}")
    return jsonify(result)

@app.route("/api/locales/<lang>")
def get_locale(lang):
    """Return a specific locale JSON file."""
    import re
    if not re.match(r'^[a-zA-Z0-9_-]+$', lang):
        return jsonify({"error": "invalid lang"}), 400
    locales_dir = os.path.join(os.path.dirname(__file__), "locales")
    path = os.path.join(locales_dir, f"{lang}.json")
    if not os.path.exists(path):
        return jsonify({"error": "not found"}), 404
    with open(path, "r", encoding="utf-8") as f:
        return app.response_class(f.read(), mimetype="application/json")


@app.route("/api/media")
def get_media():
    movies = get_radarr_movies()
    series = get_sonarr_series()
    logger.info(f"Loaded {len(movies)} movies, {len(series)} series")
    media_list = []

    for m in movies:
        if not m.get("hasFile"):
            continue
        native_titles = [t["title"] for t in m.get("alternateTitles", []) if t.get("title")]
        mid = m["id"]
        mf = m.get("movieFile") or {}
        q  = (mf.get("quality") or {}).get("quality") or {}
        mi = mf.get("mediaInfo") or {}
        media_list.append({
            "id": mid, "type": "movie",
            "title": m["title"], "year": m.get("year"),
            "size": m.get("sizeOnDisk", 0),
            "resolution": q.get("resolution") or 0,
            "quality": q.get("name", ""),
            "codec": mi.get("videoCodec", ""),
            "hdr": mi.get("videoDynamicRangeType", "") or mi.get("videoDynamicRange", ""),
            "added": m.get("added", ""),
            "poster": f"/api/poster/movie/{mid}" if poster_cached("movie", mid) else None,
            "genres": m.get("genres", []),
            "tmdb_id": m.get("tmdbId"),
            "native_titles": native_titles,
            "torrent_count": 0,
            "torrent_hashes": [],
        })

    for s in series:
        if not s.get("statistics", {}).get("episodeFileCount", 0):
            continue
        native_titles = [t["title"] for t in s.get("alternateTitles", []) if t.get("title")]
        sid = s["id"]
        media_list.append({
            "id": sid, "type": "series",
            "title": s["title"], "year": s.get("year"),
            "size": s.get("statistics", {}).get("sizeOnDisk", 0),
            "added": s.get("added", ""),
            "poster": f"/api/poster/series/{sid}" if poster_cached("series", sid) else None,
            "genres": s.get("genres", []),
            "tvdb_id": s.get("tvdbId"),
            "native_titles": native_titles,
            "seasons": s.get("statistics", {}).get("seasonCount", 0),
            "season_list": [
                {"number": se.get("seasonNumber"),
                 "size": (se.get("statistics") or {}).get("sizeOnDisk", 0),
                 "files": (se.get("statistics") or {}).get("episodeFileCount", 0)}
                for se in s.get("seasons", [])
                if (se.get("statistics") or {}).get("episodeFileCount", 0)
            ],
            "torrent_count": 0,
            "torrent_hashes": [],
        })

    # Hide media waiting in the trash
    trashed = {(e["type"], e["id"]): e for e in load_trash()}
    for item in media_list:
        e = trashed.get((item["type"], item["id"]))
        if e:
            item["in_trash"] = True
            item["trash_delete_at"] = e["delete_at"]

    media_list.sort(key=lambda x: x["title"].lower())
    return jsonify(media_list)

@app.route("/api/poster/<media_type>/<int:media_id>")
def serve_poster(media_type, media_id):
    """Serve cached poster JPG from disk."""
    from flask import send_file
    path = get_poster_path(media_type, media_id)
    if os.path.exists(path):
        return send_file(path, mimetype="image/jpeg")
    return "", 404


@app.route("/api/media/enrich", methods=["POST"])
def enrich_media():
    t0 = time.time()
    items = request.json
    all_torrents = get_prepared_torrents_cached()
    word_index = get_word_index_cached()
    t_qbit = time.time() - t0

    t_tmdb_total = 0
    t_poster_total = 0
    t_match_total = 0
    tmdb_hits = 0
    tmdb_misses = 0
    poster_downloads = 0

    results = []
    for item in items:
        media_type = item.get("type")
        media_id   = item["id"]
        tmdb_id    = item.get("tmdb_id") or item.get("tvdb_id")

        t1 = time.time()
        cache_key = f"{media_type}-{tmdb_id}"
        was_cached = cache_key in _tmdb_cache
        tmdb_data  = fetch_tmdb_data(tmdb_id, media_type)
        t_tmdb = time.time() - t1
        t_tmdb_total += t_tmdb
        if was_cached:
            tmdb_hits += 1
        else:
            tmdb_misses += 1

        # Save poster to disk if we have a URL and it's not cached yet
        poster_url = None
        if tmdb_data.get("poster"):
            if not poster_cached(media_type, media_id):
                t2 = time.time()
                save_poster(media_type, media_id, tmdb_data["poster"])
                t_poster_total += time.time() - t2
                poster_downloads += 1
            if poster_cached(media_type, media_id):
                poster_url = f"/api/poster/{media_type}/{media_id}"

        # Merge native titles from Radarr/Sonarr + TMDB alt titles
        native_titles = item.get("native_titles") or []
        all_alt_titles = list(dict.fromkeys(native_titles + (tmdb_data["titles"] or [])))
        t3 = time.time()
        torrents = find_matching_torrents(
            item["title"],
            item.get("year") if media_type == "movie" else None,
            all_torrents,
            all_alt_titles,
            _word_index=word_index
        )
        t_match_total += time.time() - t3

        # Tautulli watch history
        # Watch history (Tautulli > Plex > Jellyfin) and media server libraries
        watch_info = watch_info_for(item)
        lib_names = library_names_for(item)

        results.append({
            "id":             media_id,
            "type":           media_type,
            "poster":         poster_url,
            "torrent_count":  len(torrents),
            "torrent_hashes": [t["hash"] for t in torrents],
            "last_watched":   watch_info["last_watched"] if watch_info else None,
            "play_count":     watch_info["play_count"] if watch_info else 0,
            "library_names":  lib_names,
            "library_name":   ", ".join(lib_names),
        })

    total = time.time() - t0
    logger.info(f"Enrich {len(items)} items in {total:.1f}s — "
                f"qbit:{t_qbit:.2f}s tmdb:{t_tmdb_total:.2f}s({tmdb_hits}hit/{tmdb_misses}miss) "
                f"match:{t_match_total:.2f}s posters:{t_poster_total:.2f}s({poster_downloads}dl)")
    return jsonify(results)

def get_torrent_trackers(torrent_hash):
    """Fetch trackers for a single torrent from qBittorrent."""
    try:
        r = qbit_request("GET", "/api/v2/torrents/trackers", params={"hash": torrent_hash}, timeout=5)
        trackers = r.json()
        # Filter real trackers (skip DHT/PeX/LSD)
        real = [t["url"] for t in trackers
                if t.get("url", "").startswith("http") and t.get("status") != 0]
        # Extract clean domain from tracker URL
        domains = []
        for url in real:
            m = re.search(r'https?://([^/:]+)', url)
            if m:
                domain = m.group(1)
                # Strip common subdomains
                parts = domain.split('.')
                if len(parts) >= 2:
                    domain = '.'.join(parts[-2:])
                if domain not in domains:
                    domains.append(domain)
        return domains
    except Exception as e:
        logger.warning(f"Failed to get trackers for {torrent_hash}: {e}")
        return []


@app.route("/api/torrents/preview", methods=["POST"])
def preview_torrents():
    try:
        data = request.json or {}
        title      = data.get("title")
        year       = data.get("year")
        media_type = data.get("type")
        tmdb_id    = data.get("tmdb_id")
        hashes     = set(data.get("torrent_hashes") or [])
        raw_torrents = get_qbit_torrents()
        prepared     = _prepare_torrents(raw_torrents)

        # Merge native titles (from Radarr/Sonarr) + TMDB alt titles
        tmdb_data     = fetch_tmdb_data(tmdb_id, media_type) if tmdb_id else {"poster": None, "titles": []}
        native_titles = data.get("native_titles") or []
        all_alt_titles = list(dict.fromkeys(native_titles + (tmdb_data["titles"] or [])))

        matched = find_matching_torrents(
            title,
            year if media_type == "movie" else None,
            prepared,
            all_alt_titles
        )
        matched_hashes = {t["hash"] for t in matched}

        # Union: matched + previously known hashes
        all_hashes = matched_hashes | hashes

        # Filter from raw (no _slug/_words pollution in JSON)
        torrents = [t for t in raw_torrents if t.get("hash") in all_hashes]

        result = []
        for t in torrents:
            trackers = get_torrent_trackers(t["hash"])
            seed = seed_status(t, trackers)
            result.append({
                "hash":         t["hash"],
                "name":         t["name"],
                "size":         t["size"],
                "state":        t["state"],
                "trackers":     trackers,
                "ratio":        round(float(t.get("ratio") or 0), 2),
                "seeding_time": int(t.get("seeding_time") or 0),
                "progress":     float(t.get("progress") or 0),
                "seasons":      sorted(_torrent_seasons(t.get("name", ""))),
                **seed,
            })
        return jsonify(result)
    except Exception as e:
        logger.exception(f"preview_torrents error: {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/api/torrents/delete-one", methods=["POST"])
def delete_one_torrent():
    data = request.json
    torrent_hash  = data.get("hash")
    delete_files  = data.get("delete_files", False)
    if not torrent_hash:
        return jsonify({"success": False, "error": "Missing hash"}), 400
    ok = delete_torrents([torrent_hash], delete_files=delete_files)
    return jsonify({"success": ok})

@app.route("/api/delete", methods=["POST"])
def delete_media():
    """Immediate cascade delete (Radarr/Sonarr + torrents + files + Seerr), logged in history."""
    data = request.json or {}
    logger.info(f"DELETE request: {data.get('type')} id={data.get('id')} torrents={len(data.get('torrent_hashes') or [])}")
    results = perform_delete(data, source="immediate")
    return jsonify(results)

def _clean_media_payload(d):
    return {
        "id": int(d["id"]), "type": d["type"] if d.get("type") in ("movie", "series") else "movie",
        "title": str(d.get("title", ""))[:300], "year": d.get("year"),
        "size": int(d.get("size") or 0),
        "tmdb_id": d.get("tmdb_id"), "tvdb_id": d.get("tvdb_id"),
        "torrent_hashes": [h for h in (d.get("torrent_hashes") or []) if isinstance(h, str)][:200],
        "torrent_names": [n for n in (d.get("torrent_names") or []) if isinstance(n, str)][:200],
    }

@app.route("/api/trash", methods=["GET"])
def trash_list():
    return jsonify({"days": trash_days(), "items": load_trash()})

@app.route("/api/trash", methods=["POST"])
def trash_add():
    """Put media in the trash: they are deleted automatically after `trash_days`."""
    items = (request.json or {}).get("items") or []
    now = time.time()
    delay = trash_days() * 86400
    added = []
    with _store_lock:
        trash = _load_json_list(TRASH_FILE)
        existing = {(e["type"], e["id"]) for e in trash}
        for raw in items:
            try:
                e = _clean_media_payload(raw)
            except (KeyError, TypeError, ValueError):
                continue
            if (e["type"], e["id"]) in existing:
                continue
            e.update({"entry_id": uuid.uuid4().hex, "trashed_at": int(now), "delete_at": int(now + delay)})
            trash.append(e)
            added.append(e)
        _save_json_list(TRASH_FILE, trash)
    logger.info(f"Trash: added {len(added)} item(s), deletion in {trash_days():g} day(s)")
    return jsonify({"success": True, "added": len(added), "items": added})

@app.route("/api/trash/<entry_id>/restore", methods=["POST"])
def trash_restore(entry_id):
    with _store_lock:
        trash = _load_json_list(TRASH_FILE)
        new = [e for e in trash if e["entry_id"] != entry_id]
        _save_json_list(TRASH_FILE, new)
    return jsonify({"success": len(new) != len(trash)})

@app.route("/api/trash/<entry_id>/delete-now", methods=["POST"])
def trash_delete_now(entry_id):
    res = _run_trash_due(force_ids={entry_id})
    return jsonify({"success": bool(res) and all(r.get("success") for r in res), "results": res})

@app.route("/api/trash/empty", methods=["POST"])
def trash_empty():
    res = _run_trash_due(force_all=True)
    return jsonify({"success": all(r.get("success") for r in res), "results": res})

@app.route("/api/history")
def history_list():
    with _store_lock:
        hist = _load_json_list(HISTORY_FILE)
    now = time.time()
    month_start = time.mktime(time.localtime(now)[:2] + (1, 0, 0, 0, 0, 0, -1))
    return jsonify({
        "items": hist,
        "total_size": sum(h.get("size", 0) for h in hist),
        "total_count": len(hist),
        "month_size": sum(h.get("size", 0) for h in hist if h.get("ts", 0) >= month_start),
        "month_count": sum(1 for h in hist if h.get("ts", 0) >= month_start),
    })

@app.route("/api/season/delete", methods=["POST"])
def season_delete():
    """Delete one season of a series: Sonarr episode files (+ unmonitor) and that season's torrents."""
    d = request.json or {}
    try:
        series_id, season = int(d["id"]), int(d["season"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"success": False, "error": "id and season required"}), 400
    hashes = [h for h in (d.get("torrent_hashes") or []) if isinstance(h, str)]
    try:
        ok, n_files = delete_sonarr_season(series_id, season)
    except Exception as e:
        logger.warning(f"Season delete failed: {type(e).__name__}")
        ok, n_files = False, 0
    if not ok:
        return jsonify({"success": False, "errors": ["Échec suppression dans Sonarr — torrents conservés"]})
    t_ok = delete_torrents(hashes, delete_files=True) if hashes else True
    _qbit_cache["ts"] = 0
    add_history({
        "ts": int(time.time()), "source": "season", "type": "series", "id": series_id,
        "title": str(d.get("title", ""))[:300], "year": d.get("year"), "season": season,
        "size": int(d.get("size") or 0),
        "torrents": [n for n in (d.get("torrent_names") or []) if isinstance(n, str)][:50],
        "torrent_count": len(hashes),
    })
    return jsonify({"success": True, "files_deleted": n_files, "torrents_deleted": t_ok})

@app.route("/activity")
def activity_page():
    return render_template("activity.html")

@app.route("/api/stats")
def get_stats():
    movies   = [m for m in get_radarr_movies() if m.get("hasFile")]
    series   = [s for s in get_sonarr_series() if s.get("statistics", {}).get("episodeFileCount", 0)]
    torrents = get_qbit_torrents()
    total_size  = sum(m.get("sizeOnDisk", 0) for m in movies)
    total_size += sum(s.get("statistics", {}).get("sizeOnDisk", 0) for s in series)
    return jsonify({
        "movie_count": len(movies), "series_count": len(series),
        "torrent_count": len(torrents), "total_size": total_size,
    })

@app.route("/api/seerr/requests", methods=["POST"])
def get_seerr_requests():
    """Get Seerr requests for a media item."""
    data = request.json
    tmdb_id    = data.get("tmdb_id")
    media_type = data.get("type")
    if not tmdb_id:
        return jsonify([])
    reqs = seerr_get_requests(tmdb_id, media_type)
    return jsonify(reqs)


@app.route("/api/seerr/request/<int:request_id>/delete", methods=["POST"])
def delete_seerr_request(request_id):
    ok = seerr_delete_request(request_id)
    return jsonify({"success": ok})


@app.route("/api/seerr/status")
def seerr_status():
    """Check if Seerr is configured and reachable."""
    if not get_seerr_url() or not get_seerr_key():
        return jsonify({"configured": False, "ok": False})
    try:
        r = requests.get(f"{get_seerr_url()}/api/v1/settings/public",
                         headers={"X-Api-Key": get_seerr_key()}, timeout=5)
        if r.status_code == 200:
            data = r.json()
            return jsonify({
                "configured": True, "ok": True,
                "app_name": data.get("applicationTitle", "Seerr")
            })
        return jsonify({"configured": True, "ok": False})
    except:
        return jsonify({"configured": True, "ok": False})


@app.route("/api/settings", methods=["GET"])
def get_settings():
    """Return current settings, always masking sensitive fields."""
    MASKED = "••••••••"  # Never expose actual key values
    def has_val(key, env_key):
        return bool(_cfg(key, env_key, ""))
    return jsonify({
        "radarr_url":     _cfg("radarr_url",     "RADARR_URL",     "http://localhost:7878"),
        "radarr_api_key": MASKED if has_val("radarr_api_key", "RADARR_API_KEY") else "",
        "sonarr_url":     _cfg("sonarr_url",     "SONARR_URL",     "http://localhost:8989"),
        "sonarr_api_key": MASKED if has_val("sonarr_api_key", "SONARR_API_KEY") else "",
        "qbit_url":       _cfg("qbit_url",       "QBIT_URL",       "http://localhost:8080"),
        "qbit_username":  _cfg("qbit_username",  "QBIT_USERNAME",  "admin"),
        "qbit_password":  MASKED if has_val("qbit_password",  "QBIT_PASSWORD")  else "",
        "qbit_api_key":   MASKED if has_val("qbit_api_key",   "QBIT_API_KEY")   else "",
        "tmdb_api_key":   MASKED if has_val("tmdb_api_key",   "TMDB_API_KEY")   else "",
        "seerr_url":      _cfg("seerr_url",      "SEERR_URL",      ""),
        "seerr_api_key":  MASKED if has_val("seerr_api_key",  "SEERR_API_KEY")  else "",
        "tautulli_url":     _cfg("tautulli_url",     "TAUTULLI_URL",     ""),
        "tautulli_api_key": MASKED if has_val("tautulli_api_key", "TAUTULLI_API_KEY") else "",
        "plex_url":         _cfg("plex_url",         "PLEX_URL",         ""),
        "plex_token":       MASKED if has_val("plex_token", "PLEX_TOKEN") else "",
        "jellyfin_url":     _cfg("jellyfin_url",     "JELLYFIN_URL",     ""),
        "jellyfin_api_key": MASKED if has_val("jellyfin_api_key", "JELLYFIN_API_KEY") else "",
        "removarr_username": _get_auth_username(),
        "removarr_password": MASKED if _get_password() else "",
        "removarr_allowed_ips": _runtime_settings.get("removarr_allowed_ips") or os.environ.get("REMOVARR_ALLOWED_IPS", ""),
        "trash_days":        trash_days(),
        "seed_min_hours":    get_seed_rules()["hours"],
        "seed_min_ratio":    get_seed_rules()["ratio"],
        "seed_rules_custom": _runtime_settings.get("seed_rules_custom", ""),
        "source": "file" if _runtime_settings else "env",
        "auth_enabled": _auth_required(),
    })


@app.route("/api/settings", methods=["POST"])
def update_settings():
    """Save settings to disk and reload runtime config."""
    global _runtime_settings
    data = request.json or {}

    ALLOWED = {
        "radarr_url", "radarr_api_key", "sonarr_url", "sonarr_api_key",
        "qbit_url", "qbit_username", "qbit_password", "qbit_api_key",
        "tmdb_api_key", "seerr_url", "seerr_api_key",
        "tautulli_url", "tautulli_api_key", "plex_url", "plex_token",
        "jellyfin_url", "jellyfin_api_key",
        "removarr_username", "removarr_allowed_ips",
        "trash_days", "seed_min_hours", "seed_min_ratio", "seed_rules_custom",
    }
    merged = dict(_runtime_settings)
    for key, val in data.items():
        if key not in ALLOWED:
            continue  # never let the client write arbitrary keys (hash, setup flag…)
        val_str = str(val).strip() if val is not None else ""
        if "••••" in val_str:
            continue  # masked placeholder — keep existing value
        if key in ENCRYPTED_FIELDS:
            if not val_str:
                continue  # empty secret — keep existing value
            merged[key] = _encrypt(val_str)
        elif key in ("trash_days", "seed_min_hours", "seed_min_ratio"):
            try:
                merged[key] = max(0.0, float(val_str.replace(",", "."))) if val_str else 0.0
            except ValueError:
                return jsonify({"success": False, "error": f"Invalid number for {key}"}), 400
        else:
            merged[key] = val_str[:5000]

    # Password: empty or masked = unchanged (auth can no longer be disabled by accident)
    pw_val = str(data.get("removarr_password") or "")
    if pw_val and "••••" not in pw_val:
        if len(pw_val) < 8:
            return jsonify({"success": False, "error": "Password must be at least 8 characters"}), 400
        merged["removarr_password_hash"] = _hash_password(pw_val)
    merged.pop("removarr_password", None)

    if save_settings(merged):
        _runtime_settings = merged
        # Re-login to qBit with new credentials
        try:
            qbit_login()
        except:
            pass
        return jsonify({"success": True})
    return jsonify({"success": False, "error": "Could not save settings"}), 500


@app.route("/api/settings/test/<service>", methods=["POST"])
def test_service(service):
    """Test connectivity to a service with provided or current credentials."""
    data = request.json or {}

    def val(key, env_key, default=""):
        v = str(data.get(key, "") or "").strip()
        if v and "••••" not in v:
            return v
        if key in ENCRYPTED_FIELDS:
            # Never send a STORED secret to a URL that differs from the stored one:
            # otherwise "Test" could be abused to leak the key to another server.
            url_key = key.split("_")[0] + "_url"
            sent_url = str(data.get(url_key, "") or "").strip().rstrip("/")
            stored_url = str(_runtime_settings.get(url_key) or os.environ.get(url_key.upper(), "")).strip().rstrip("/")
            if sent_url and sent_url != stored_url:
                return ""
        return _cfg(key, env_key, default)

    try:
        if service == "radarr":
            url = val("radarr_url", "RADARR_URL", "http://localhost:7878").rstrip("/")
            key = val("radarr_api_key", "RADARR_API_KEY")
            r = requests.get(f"{url}/api/v3/system/status", headers={"X-Api-Key": key}, timeout=5)
            ok = r.status_code == 200
            name = r.json().get("appName", "Radarr") if ok else None
            return jsonify({"ok": ok, "name": name, "status": r.status_code})

        elif service == "sonarr":
            url = val("sonarr_url", "SONARR_URL", "http://localhost:8989").rstrip("/")
            key = val("sonarr_api_key", "SONARR_API_KEY")
            r = requests.get(f"{url}/api/v3/system/status", headers={"X-Api-Key": key}, timeout=5)
            ok = r.status_code == 200
            name = r.json().get("appName", "Sonarr") if ok else None
            return jsonify({"ok": ok, "name": name, "status": r.status_code})

        elif service == "qbit":
            url = val("qbit_url", "QBIT_URL", "http://localhost:8080")
            ok, status = qbit_check(url,
                                    val("qbit_username", "QBIT_USERNAME", "admin"),
                                    val("qbit_password", "QBIT_PASSWORD", ""),
                                    val("qbit_api_key", "QBIT_API_KEY", ""))
            return jsonify({"ok": ok, "status": status})

        elif service == "tmdb":
            key = val("tmdb_api_key", "TMDB_API_KEY").strip('"').strip("'")
            r = requests.get(
                "https://api.themoviedb.org/3/configuration",
                headers={"Authorization": f"Bearer {key}"} if len(key) > 40 else {},
                params={} if len(key) > 40 else {"api_key": key},
                timeout=5
            )
            ok = r.status_code == 200
            return jsonify({"ok": ok, "status": r.status_code})

        elif service == "seerr":
            url = val("seerr_url", "SEERR_URL", "").rstrip("/")
            key = val("seerr_api_key", "SEERR_API_KEY")
            if not url:
                return jsonify({"ok": False, "error": "URL non configurée"})
            r = requests.get(f"{url}/api/v1/settings/main", headers={"X-Api-Key": key}, timeout=5)
            ok = r.status_code == 200
            name = r.json().get("applicationTitle", "Overseerr") if ok else None
            return jsonify({"ok": ok, "name": name, "status": r.status_code})

        elif service == "tautulli":
            url = val("tautulli_url", "TAUTULLI_URL", "").rstrip("/")
            key = val("tautulli_api_key", "TAUTULLI_API_KEY")
            if not url:
                return jsonify({"ok": False, "error": "URL non configurée"})
            r = requests.get(f"{url}/api/v2",
                             params={"apikey": key, "cmd": "get_server_info"},
                             timeout=5)
            ok = r.status_code == 200
            server_name = None
            if ok:
                try:
                    server_name = r.json().get("response", {}).get("data", {}).get("pms_name")
                except Exception:
                    pass
            return jsonify({"ok": ok, "name": server_name, "status": r.status_code})

        elif service == "jellyfin":
            url = val("jellyfin_url", "JELLYFIN_URL", "").rstrip("/")
            key = val("jellyfin_api_key", "JELLYFIN_API_KEY")
            if not url:
                return jsonify({"ok": False, "error": "URL non configurée"})
            r = requests.get(f"{url}/System/Info", headers=_jf_headers(key), timeout=5)
            ok = r.status_code == 200
            name = None
            if ok:
                try:
                    name = r.json().get("ServerName")
                except Exception:
                    pass
            return jsonify({"ok": ok, "name": name, "status": r.status_code})

        elif service == "plex":
            url = val("plex_url", "PLEX_URL", "").rstrip("/")
            token = val("plex_token", "PLEX_TOKEN")
            if not url:
                return jsonify({"ok": False, "error": "URL non configurée"})
            r = requests.get(f"{url}/identity",
                             headers={"X-Plex-Token": token, "Accept": "application/json"}, timeout=5)
            ok = r.status_code == 200
            server_name = None
            if ok:
                try:
                    server_name = r.json().get("MediaContainer", {}).get("machineIdentifier", "OK")
                except Exception:
                    pass
            return jsonify({"ok": ok, "name": server_name, "status": r.status_code})

        else:
            return jsonify({"ok": False, "error": "Service inconnu"}), 400

    except requests.exceptions.ConnectionError:
        return jsonify({"ok": False, "error": "Connexion refusée"})
    except requests.exceptions.Timeout:
        return jsonify({"ok": False, "error": "Timeout"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/settings")
def settings_page():
    from flask import render_template
    return render_template("settings.html")


@app.route("/api/settings/reset", methods=["POST"])
def reset_settings():
    """Delete settings.json and revert to env vars."""
    global _runtime_settings
    try:
        if os.path.exists(SETTINGS_FILE):
            os.remove(SETTINGS_FILE)
        _runtime_settings = {}
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@app.route("/api/cache/clear", methods=["POST"])
def clear_tmdb_cache():
    """Clear TMDB cache to force re-fetch of all posters and titles."""
    global _tmdb_cache
    with _tmdb_lock:
        _tmdb_cache = {}
    try:
        if os.path.exists(CACHE_FILE):
            os.remove(CACHE_FILE)
    except:
        pass
    # Also clear poster files
    import shutil
    try:
        if os.path.exists(POSTERS_DIR):
            shutil.rmtree(POSTERS_DIR)
    except:
        pass
    return jsonify({"success": True, "message": "Cache TMDB et posters effacés"})


if __name__ == "__main__":
    qbit_login()
    app.run(host="0.0.0.0", port=5000, debug=False)
