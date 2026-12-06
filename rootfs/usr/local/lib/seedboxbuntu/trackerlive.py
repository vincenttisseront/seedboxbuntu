"""SeedBoxBuntu - état en direct des trackers : le vrai ratio, tel que le tracker l'affiche, et la disponibilité.

Le ratio de qBittorrent n'est qu'une estimation : après un import, un nettoyage ou une réinstallation il ne dit plus ce que le tracker
a compté. Ici la console se connecte à chaque tracker, comme vous le faites dans votre navigateur, et lit le ratio, l'envoyé et le reçu
qu'il affiche une fois connecté. Cinq façons de se connecter, selon ce que le site propose :
  - tr4ker : identifiant et mot de passe (la session est ouverte puis renouvelée toute seule) ;
  - C411 : cookie de session collé depuis le navigateur ;
  - Torr9 : jeton (JWT) collé depuis le navigateur ; sa date d'expiration est lue et annoncée ;
  - UNIT3D (/api/user) et Gazelle (ajax.php?action=index) : jeton d'API du site ;
  - autre tracker : cookie et adresse de la page qui affiche le ratio (JSON ou HTML).
Un site protégé par Cloudflare est lu avec les cookies obtenus par FlareSolverr, comme le fait Prowlarr.

La disponibilité vient de trois sources indépendantes : une sonde du site depuis la boîte (réponse, délai), l'état réel des annonces dans
qBittorrent (c'est le chemin qu'emprunte le seed, VPN compris) et l'état « suspendu » des indexeurs de Prowlarr. Chaque passage garde
sept jours de sondes : disponibilité sur 24 h, depuis quand le tracker est hors ligne.

Secrets : identifiants, cookies et jetons sont dans /etc/seedboxbuntu/trackeraccounts.json (lisible par root seul) et les sessions
ouvertes dans /var/lib/seedboxbuntu/trackerlive-sessions.json (idem). Ils ne sont jamais renvoyés à la console ni écrits au journal.
Limite assumée : les formats des sites changent sans préavis ; la console montre alors la cause exacte (session expirée, identifiants
refusés, protection Cloudflare, réponse inconnue) et garde le dernier ratio lu, daté.
    seedboxctl trackerlive show | run | read MOT-CLÉ | remove MOT-CLÉ
"""
import base64
import concurrent.futures
import fcntl
import gzip
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import time
import urllib.parse
from collections import namedtuple

import seedboxctl as ctl

ACCOUNTS_FILE = ctl.ETC / "trackeraccounts.json"
STATE_FILE = ctl.STATE / "trackerlive.json"
SESSIONS_FILE = ctl.STATE / "trackerlive-sessions.json"
LOCK_FILE = ctl.STATE / "trackerlive.lock"
EVERY = 900                  # le minuteur passe toutes les 15 minutes
MIN_READ = 600               # un tracker n'est pas relu plus d'une fois toutes les 10 minutes (sauf demande explicite)
RATIO_POINT = 1500           # un point d'historique du ratio toutes les 25 minutes au plus
KEEP_RATIO = 14 * 86400
KEEP_PROBES = 7 * 86400
SLOW_MS = 3000
DOWN_RUNS = 3                # sondes ratées d'affilée avant l'alerte (45 minutes)
EXPIRY_ALERT = 3 * 86400
BUCKETS = 48                 # bandeau de 24 h en cases de 30 minutes
CLOUDFLARE_TTL = 1500
KEYWORD = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MAX_ACCOUNTS = 40
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
Reply = namedtuple("Reply", "status headers text cookies")

KINDS = {
    "tr4ker": {"label": "tr4ker : identifiant et mot de passe", "origin": "https://tr4ker.net", "fields": ["username", "password"],
               "help": "La console ouvre la session elle-même et la renouvelle. Si le site demande un code de double authentification, "
                       "la lecture est impossible : désactivez-le pour ce compte."},
    "c411": {"label": "C411 : cookie de session", "origin": "https://c411.org", "fields": ["secret"], "secret_label": "Cookie de session",
             "help": "Dans votre navigateur connecté au site : F12, onglet Réseau, cliquez une requête vers le site, copiez la valeur de l'en-tête « Cookie »."},
    "torr9": {"label": "Torr9 : jeton", "origin": "https://api.torr9.net", "fields": ["secret"], "secret_label": "Jeton",
              "help": "Dans votre navigateur connecté au site : F12, onglet Application (ou Stockage), Stockage local, copiez la valeur de « token »."},
    "unit3d": {"label": "UNIT3D : jeton d'API", "origin": "", "fields": ["secret"], "secret_label": "Jeton d'API",
               "help": "Adresse du site (https://…). Le jeton se trouve dans les paramètres de votre profil sur le site."},
    "gazelle": {"label": "Gazelle : jeton d'API", "origin": "", "fields": ["secret"], "secret_label": "Jeton d'API",
                "help": "Adresse du site (https://…). Créez un jeton d'accès dans les paramètres de votre profil, avec le droit « User »."},
    "page": {"label": "Autre tracker : cookie et page du ratio", "origin": "", "fields": ["secret"], "secret_label": "Cookie de session",
             "help": "Adresse complète de la page qui affiche votre ratio (profil ou accueil) ; cookie copié comme pour C411."},
}
UNITS = {"o": 1, "b": 1, "byte": 1, "bytes": 1, "octet": 1, "octets": 1, "ko": 1 << 10, "kb": 1 << 10, "kib": 1 << 10, "kio": 1 << 10,
         "mo": 1 << 20, "mb": 1 << 20, "mib": 1 << 20, "mio": 1 << 20, "go": 1 << 30, "gb": 1 << 30, "gib": 1 << 30, "gio": 1 << 30,
         "to": 1 << 40, "tb": 1 << 40, "tib": 1 << 40, "tio": 1 << 40, "po": 1 << 50, "pb": 1 << 50, "pib": 1 << 50, "pio": 1 << 50}
REFUSED = (301, 302, 303, 307, 308, 401, 403)   # session absente ou expirée (une redirection mène à la page de connexion)
INFINITE = 999.0             # « ∞ » : rien reçu, le JSON n'a pas d'infini


class ReadError(Exception):
    """Lecture impossible ; kind : auth, expired, cloudflare, network, format."""

    def __init__(self, message, kind="format"):
        super().__init__(message)
        self.kind = kind


def say(message):
    print(f"[seedboxctl] {message}", flush=True)


# --- fichiers ----------------------------------------------------------------------------------------
def _read_json(path, default):
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def _write_json(path, value, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as handle:
        handle.write(json.dumps(value, ensure_ascii=False, indent=1))
    os.chmod(temp, mode)
    os.replace(temp, path)


def load_accounts():
    return _read_json(ACCOUNTS_FILE, {})


def load_state():
    return _read_json(STATE_FILE, {})


def load_sessions():
    return _read_json(SESSIONS_FILE, {})


# --- analyse des volumes et du ratio ------------------------------------------------------------------
def _number(text):
    """« 1 234,5 », « 1,234.5 », « 12.5 » : un nombre, ou None."""
    text = re.sub(r"[\s  ]", "", str(text))
    if "," in text and "." in text:
        text = text.replace(",", "")
    else:
        text = text.replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        return None
    return value if 0 <= value < 1e30 else None


def parse_bytes(raw, bare=True):
    """Octets d'un nombre (déjà en octets) ou d'un texte « 500.25 GiB », « 1,5 To ». Sans unité : octets si bare, sinon refusé."""
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        return int(raw) if 0 <= raw < 1e30 else None
    text = str(raw).strip().lower()
    match = re.fullmatch(r"(\d[\d\s  .,]*)\s*([a-zé]+)?", text)
    if not match:
        found = re.search(r"(\d[\d.,]*)\s*(kib|mib|gib|tib|pib|kio|mio|gio|tio|pio|ko|mo|go|to|po|kb|mb|gb|tb|pb|octets?|bytes?|o|b)\b", text)
        if not found:
            return None
        match = found
    value = _number(match.group(1))
    unit = match.group(2)
    if value is None:
        return None
    if not unit:
        return int(value) if bare else None
    return int(value * UNITS[unit]) if unit in UNITS else None


def parse_ratio(raw):
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        return round(float(raw), 3) if 0 <= raw < 1e9 else None
    text = str(raw).strip()
    if text.lower() in ("∞", "inf", "infinity", "infini"):
        return INFINITE
    match = re.search(r"\d[\d.,]*", text)
    value = _number(match.group(0)) if match else None
    return None if value is None else round(value, 3)


def make_stats(uploaded, downloaded, ratio=None):
    """Volumes et ratio ; le ratio du site prime, sinon il est calculé. None si rien d'exploitable."""
    if ratio is None and uploaded is not None and downloaded is not None:
        ratio = round(uploaded / downloaded, 3) if downloaded > 0 else (INFINITE if uploaded > 0 else None)
    if ratio is None and uploaded is None and downloaded is None:
        return None
    return {"ratio": ratio, "uploaded": uploaded, "downloaded": downloaded}


def stats_from_json(payload):
    """Cherche envoyé, reçu et ratio dans un JSON de profil (à plat ou sous user, data, response, userstats...)."""
    seen, queue = [], [(payload, 0)]
    while queue:
        item, depth = queue.pop(0)
        if not isinstance(item, dict) or depth > 3:
            continue
        seen.append(item)
        queue += [(item[k], depth + 1) for k in ("user", "data", "response", "stats", "userstats", "me") if isinstance(item.get(k), dict)]
    for item in seen:
        def first(*names):
            return next((item[n] for n in names if item.get(n) not in (None, "")), None)
        uploaded = parse_bytes(first("uploaded", "upload", "up", "total_uploaded_bytes", "totalUploaded", "uploaded_human"))
        downloaded = parse_bytes(first("downloaded", "download", "down", "total_downloaded_bytes", "totalDownloaded", "downloaded_human"))
        ratio = parse_ratio(first("ratio", "share_ratio", "actualratio", "shareRatio"))
        found = make_stats(uploaded, downloaded, ratio)
        if found:
            return found
    return None


HTML_PATTERNS = {
    "uploaded": [r">\s*UPLOAD\s*<[\s\S]{0,600}?(\d[\d.,]+\s*(?:[KMGT]i?B|[KMGT]o|o|bytes?)?)",
                 r"(?:upload(?:ed)?|envoy[ée]s?)\s*[:=]\s*(\d[\d.,]*\s*(?:[KMGT]i?B|[KMGT]o|o|bytes?)?)",
                 r'data-upload(?:ed)?="([^"]*\d[^"]*)"', r'id="uploaded"[^>]*>([^<]*\d[^<]*)<'],
    "downloaded": [r">\s*DOWNLOAD\s*<[\s\S]{0,600}?(\d[\d.,]+\s*(?:[KMGT]i?B|[KMGT]o|o|bytes?)?)",
                   r"(?:download(?:ed)?|t[ée]l[ée]charg[ée]s?)\s*[:=]\s*(\d[\d.,]*\s*(?:[KMGT]i?B|[KMGT]o|o|bytes?)?)",
                   r'data-download(?:ed)?="([^"]*\d[^"]*)"', r'id="downloaded"[^>]*>([^<]*\d[^<]*)<'],
    "ratio": [r">\s*RATIO\s*<[\s\S]{0,600}?(\d[\d.,]*|∞|inf)", r"\bratio\s*[:=]\s*(\d[\d.,]*|∞)",
              r'data-ratio="(\d[\d.,]*)"', r'id="ratio"[^>]*>(\d[\d.,]*)<'],
}


def stats_from_html(text):
    text = text[:600_000]
    found = {}
    for field, patterns in HTML_PATTERNS.items():
        for pattern in patterns:
            match = re.search(pattern, text, re.I)
            if not match:
                continue
            value = parse_ratio(match.group(1)) if field == "ratio" else parse_bytes(match.group(1), bare=False)
            if value is not None:
                found[field] = value
                break
    return make_stats(found.get("uploaded"), found.get("downloaded"), found.get("ratio"))


# --- réseau --------------------------------------------------------------------------------------------
def call(method, url, headers=None, body=None, timeout=20):
    """Requête HTTPS vérifiée, sans suivi des redirections. Remplaçable par les tests."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https":
        connection = http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=timeout, context=ssl.create_default_context())
    else:
        connection = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=timeout)
    try:
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        connection.request(method, path, body, dict(headers or {}))
        response = connection.getresponse()
        data = response.read(2 << 20)
        pairs = response.getheaders()
        if response.getheader("content-encoding", "").lower() == "gzip":
            try:
                data = gzip.decompress(data)
            except (OSError, EOFError):
                pass
        cookies = "; ".join(v.split(";", 1)[0] for k, v in pairs if k.lower() == "set-cookie")
        return Reply(response.status, {k.lower(): v for k, v in pairs}, data.decode("utf-8", "replace"), cookies)
    finally:
        connection.close()


def human(error):
    if isinstance(error, socket.gaierror):
        return "nom de domaine introuvable"
    if isinstance(error, ssl.SSLCertVerificationError):
        return "certificat du site invalide"
    if isinstance(error, ssl.SSLError):
        return "connexion sécurisée refusée"
    if isinstance(error, (socket.timeout, TimeoutError)):
        return "délai dépassé"
    if isinstance(error, ConnectionRefusedError):
        return "connexion refusée"
    if isinstance(error, (ConnectionResetError, http.client.HTTPException)):
        return "connexion interrompue"
    return (str(error) or error.__class__.__name__)[:80]


NETWORK_ERRORS = (OSError, http.client.HTTPException, ssl.SSLError, ValueError)


def cloudflare_blocked(reply):
    if reply.status not in (403, 429, 503):
        return False
    text = reply.text[:20000]
    return "cf-mitigated" in reply.headers or "Just a moment" in text or "challenge-platform" in text or "cf-chl" in text


def merge_cookies(*cookies):
    jar = {}
    for text in cookies:
        for piece in (text or "").split(";"):
            name, sep, value = piece.strip().partition("=")
            if sep and name:
                jar[name] = value
    return "; ".join(f"{k}={v}" for k, v in jar.items())


def clearance(url, sessions, fresh=False):
    """Cookies et agent utilisateur obtenus de FlareSolverr pour passer le contrôle Cloudflare d'un site (gardés 25 minutes)."""
    host = urllib.parse.urlsplit(url).hostname
    cached = (sessions.get("cloudflare") or {}).get(host)
    if cached and not fresh and time.time() - cached["at"] < CLOUDFLARE_TTL:
        return cached
    try:
        if not ctl.container_running("flaresolverr"):
            raise ReadError("site protégé par Cloudflare et FlareSolverr n'est pas démarré", "cloudflare")
        answer = ctl.request("POST", ctl.svc("flaresolverr", 8191) + "/v1", timeout=90,
                             body={"cmd": "request.get", "url": f"https://{host}/", "maxTimeout": 60000}).json() or {}
    except NETWORK_ERRORS + (ctl.SeedboxError,) as error:
        raise ReadError(f"site protégé par Cloudflare, FlareSolverr injoignable ({human(error)})", "cloudflare")
    solution = answer.get("solution") or {}
    if answer.get("status") != "ok" or not solution:
        raise ReadError("site protégé par Cloudflare : FlareSolverr n'a pas passé le contrôle", "cloudflare")
    cookie = "; ".join(f"{c['name']}={c['value']}" for c in solution.get("cookies", [])
                       if isinstance(c, dict) and c.get("name") and not re.search(r"[;\r\n]", str(c.get("value", ""))))
    entry = {"cookie": cookie, "agent": str(solution.get("userAgent") or UA)[:300], "at": time.time()}
    sessions.setdefault("cloudflare", {})[host] = entry
    return entry


def fetch(method, url, sessions, headers=None, body=None, timeout=20):
    """Requête d'un lecteur : passe le contrôle Cloudflare si besoin (une seule fois), erreurs réseau en ReadError."""
    headers = {"User-Agent": UA, "Accept": "application/json, text/html;q=0.8", **(headers or {})}
    host = urllib.parse.urlsplit(url).hostname
    cached = (sessions.get("cloudflare") or {}).get(host)
    if cached and time.time() - cached["at"] < CLOUDFLARE_TTL:
        headers = {**headers, "User-Agent": cached["agent"], "Cookie": merge_cookies(headers.get("Cookie"), cached["cookie"])}
    try:
        reply = call(method, url, headers, body, timeout)
        if cloudflare_blocked(reply):
            solved = clearance(url, sessions, fresh=True)
            headers = {**headers, "User-Agent": solved["agent"], "Cookie": merge_cookies(headers.get("Cookie"), solved["cookie"])}
            reply = call(method, url, headers, body, timeout)
            if cloudflare_blocked(reply):
                raise ReadError("site protégé par Cloudflare : le contrôle n'est pas passé", "cloudflare")
        return reply
    except NETWORK_ERRORS as error:
        raise ReadError(f"site injoignable ({human(error)})", "network")


def json_of(reply, what):
    try:
        return json.loads(reply.text)
    except ValueError:
        raise ReadError(f"{what} : réponse inattendue (ce n'est pas du JSON, HTTP {reply.status})", "format")


def jwt_expiry(token):
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        return int(json.loads(base64.urlsafe_b64decode(part)).get("exp") or 0) or None
    except (IndexError, ValueError, TypeError):
        return None


# --- lecteurs : un par type de tracker ------------------------------------------------------------------
def read_tr4ker(account, origin, session, sessions):
    def login():
        reply = fetch("POST", origin + "/api/auth/login", sessions, {
            "Content-Type": "application/json", "Origin": origin, "Referer": origin + "/login"},
            json.dumps({"identifier": account["username"], "password": account["password"]}).encode())
        try:
            payload = json.loads(reply.text) if reply.text.strip().startswith("{") else {}
        except ValueError:
            payload = {}
        if payload.get("totp_required"):
            raise ReadError("le site demande un code de double authentification : désactivez-le pour ce compte", "auth")
        if reply.status in (401, 403):
            raise ReadError("identifiant ou mot de passe refusé par le site", "auth")
        if reply.status >= 400:
            raise ReadError(f"connexion refusée par le site (HTTP {reply.status})", "auth")
        bearer = next((payload[k] for k in ("access_token", "token") if isinstance(payload.get(k), str)), "")
        if not reply.cookies and not bearer:
            raise ReadError("le site n'a ouvert aucune session après la connexion", "format")
        return {"cookie": reply.cookies, "bearer": bearer}

    reply = None
    for attempt in (0, 1):
        auth = session.get("auth") or session.setdefault("auth", login())
        headers = {"Accept": "application/json"}
        if auth.get("cookie"):
            headers["Cookie"] = auth["cookie"]
        if auth.get("bearer"):
            headers["Authorization"] = "Bearer " + auth["bearer"]
        reply = fetch("GET", origin + "/api/me", sessions, headers)
        if reply.status in REFUSED and attempt == 0:
            session.pop("auth", None)          # session expirée : une seule nouvelle connexion
            continue
        break
    if reply.status in REFUSED:
        raise ReadError("session refusée par le site après une nouvelle connexion", "auth")
    if reply.status >= 400:
        raise ReadError(f"le site répond HTTP {reply.status}", "format")
    payload = json_of(reply, "/api/me")
    if not isinstance(payload, dict):
        raise ReadError("/api/me : réponse inattendue", "format")
    up, down = parse_bytes(payload.get("uploaded")), parse_bytes(payload.get("downloaded"))
    up_bonus, down_bonus = parse_bytes(payload.get("bonus_upload")) or 0, parse_bytes(payload.get("bonus_download")) or 0
    stats = make_stats(None if up is None and not up_bonus else (up or 0) + up_bonus,
                       None if down is None and not down_bonus else (down or 0) + down_bonus)
    return stats or stats_from_json(payload)


def read_cookie_json(account, origin, session, sessions):
    reply = fetch("GET", origin + "/api/auth/me", sessions, {"Accept": "application/json", "Cookie": account["secret"]})
    if reply.status in REFUSED:
        raise ReadError("session expirée : collez un nouveau cookie", "expired")
    if reply.status >= 400:
        raise ReadError(f"le site répond HTTP {reply.status}", "format")
    payload = json_of(reply, "/api/auth/me")
    if isinstance(payload, dict) and payload.get("authenticated") is False:
        raise ReadError("session expirée : collez un nouveau cookie", "expired")
    return stats_from_json(payload)


def read_torr9(account, origin, session, sessions):
    token = account["secret"]
    expires = jwt_expiry(token)
    if expires and expires < time.time():
        raise ReadError("le jeton a expiré : collez un nouveau jeton", "expired")
    reply = fetch("GET", origin + "/api/v1/users/me", sessions, {"Accept": "application/json", "Authorization": "Bearer " + token})
    if reply.status in (401, 403):
        raise ReadError("jeton refusé : collez un nouveau jeton", "expired")
    if reply.status >= 400:
        raise ReadError(f"le site répond HTTP {reply.status}", "format")
    payload = json_of(reply, "/users/me")
    stats = None
    if isinstance(payload, dict) and ("total_uploaded_bytes" in payload or "total_downloaded_bytes" in payload):
        stats = make_stats((parse_bytes(payload.get("total_uploaded_bytes")) or 0) + (parse_bytes(payload.get("bonus_uploaded")) or 0),
                           (parse_bytes(payload.get("total_downloaded_bytes")) or 0) + (parse_bytes(payload.get("bonus_downloaded")) or 0))
    stats = stats or stats_from_json(payload)
    if stats and expires:
        stats["expires"] = expires
    return stats


def read_unit3d(account, origin, session, sessions):
    token = account["secret"]
    reply = fetch("GET", f"{origin}/api/user?api_token={urllib.parse.quote(token, safe='')}", sessions, {"Accept": "application/json"})
    if reply.status in (401, 403):
        reply = fetch("GET", origin + "/api/user", sessions, {"Accept": "application/json", "Authorization": "Bearer " + token})
    if reply.status in (401, 403):
        raise ReadError("jeton d'API refusé par le site", "auth")
    if reply.status >= 400:
        raise ReadError(f"le site répond HTTP {reply.status}", "format")
    return stats_from_json(json_of(reply, "/api/user"))


def read_gazelle(account, origin, session, sessions):
    token = account["secret"]
    url = origin + "/ajax.php?action=index"
    reply = fetch("GET", url, sessions, {"Accept": "application/json", "Authorization": "token " + token})
    if reply.status in (401, 403):
        reply = fetch("GET", url, sessions, {"Accept": "application/json", "Authorization": token})   # certains sites n'attendent pas « token »
    if reply.status in (401, 403):
        raise ReadError("jeton d'API refusé par le site", "auth")
    if reply.status >= 400:
        raise ReadError(f"le site répond HTTP {reply.status}", "format")
    payload = json_of(reply, "ajax.php")
    if isinstance(payload, dict) and payload.get("status") == "failure":
        raise ReadError("le site refuse : " + str(payload.get("error") or "jeton invalide")[:80], "auth")
    return stats_from_json(payload)


def read_page(account, origin, session, sessions):
    reply = fetch("GET", origin, sessions, {"Cookie": account["secret"]})
    if reply.status in (301, 302, 303, 307, 308, 401, 403):
        raise ReadError("session expirée : collez un nouveau cookie", "expired")
    if reply.status >= 400:
        raise ReadError(f"le site répond HTTP {reply.status}", "format")
    kind = reply.headers.get("content-type", "")
    stats = None
    if "json" in kind or reply.text.lstrip().startswith(("{", "[")):
        try:
            stats = stats_from_json(json.loads(reply.text))
        except ValueError:
            stats = None
    stats = stats or stats_from_html(reply.text)
    if not stats and re.search(r'type=["\']password', reply.text, re.I):
        raise ReadError("la page demande de se connecter : collez un nouveau cookie", "expired")
    return stats


READERS = {"tr4ker": read_tr4ker, "c411": read_cookie_json, "torr9": read_torr9, "unit3d": read_unit3d, "gazelle": read_gazelle, "page": read_page}


def read_account(keyword, account, sessions):
    kind = account.get("kind")
    if kind not in READERS:
        raise ReadError("type de tracker inconnu", "format")
    origin = account.get("origin") or KINDS[kind]["origin"]
    session = sessions.setdefault("accounts", {}).setdefault(keyword, {})
    stats = READERS[kind](account, origin, session, sessions)
    if not stats:
        raise ReadError("la réponse du site ne contient ni ratio ni volumes : format inconnu", "format")
    return stats


# --- comptes ------------------------------------------------------------------------------------------------
def public_origin(url, whole=False):
    """URL https d'un site public, sans identifiants ; adresse locale refusée. Renvoie l'origine (ou l'URL entière si whole)."""
    parts = urllib.parse.urlsplit(str(url or "").strip())
    host = parts.hostname or ""
    if parts.scheme != "https" or parts.username or parts.password or "." not in host:
        raise ctl.SeedboxError("adresse du site : https://nom.exemple attendue (https obligatoire, le secret ne circule jamais en clair)")
    try:
        address = ipaddress.ip_address(host)
        if not address.is_global:
            raise ctl.SeedboxError("adresse du site : une adresse locale n'est pas un tracker")
    except ValueError:
        pass
    if whole:
        return urllib.parse.urlunsplit(("https", parts.netloc, parts.path or "/", parts.query, ""))
    return f"https://{parts.netloc}"


def clean_secret(value, prefixes):
    value = str(value or "").strip()
    for prefix in prefixes:
        if value.lower().startswith(prefix):
            value = value[len(prefix):].strip()
    if re.search(r"[\x00-\x1f\x7f]", value) or len(value) > 4000:
        raise ctl.SeedboxError("secret invalide : une seule ligne de 4000 caractères au plus")
    try:
        value.encode("latin-1")
    except UnicodeEncodeError:
        raise ctl.SeedboxError("secret invalide : caractères non admis dans un en-tête")
    return value


def save_account(data):
    """Enregistre la connexion d'un tracker. Un secret laissé vide conserve celui d'avant. Aucun secret n'est renvoyé."""
    keyword = str(data.get("keyword", "")).strip().lower()
    kind = str(data.get("kind", ""))
    if not KEYWORD.match(keyword):
        raise ctl.SeedboxError("nom du tracker : lettres minuscules, chiffres et tirets (40 au plus)")
    if kind not in KINDS:
        raise ctl.SeedboxError("type de tracker inconnu")
    spec = KINDS[kind]
    accounts = load_accounts()
    if keyword not in accounts and len(accounts) >= MAX_ACCOUNTS:
        raise ctl.SeedboxError(f"{MAX_ACCOUNTS} trackers connectés au plus")
    old = accounts.get(keyword, {}) if accounts.get(keyword, {}).get("kind") == kind else {}
    origin = str(data.get("origin", "")).strip() or spec["origin"]
    if not origin:
        raise ctl.SeedboxError("adresse du site obligatoire pour ce type de tracker")
    account = {"kind": kind, "origin": public_origin(origin, whole=kind == "page")}
    if "username" in spec["fields"]:
        username = str(data.get("username", "")).strip() or old.get("username", "")
        password = str(data.get("password", "")) or old.get("password", "")
        if not username or not password:
            raise ctl.SeedboxError("identifiant et mot de passe obligatoires")
        for value in (username, password):
            if re.search(r"[\x00-\x1f\x7f]", value) or len(value) > 200:
                raise ctl.SeedboxError("identifiant ou mot de passe invalide (200 caractères au plus, une seule ligne)")
        account.update(username=username, password=password)
    else:
        prefixes = ("bearer ",) if kind == "torr9" else ("cookie:",) if kind in ("c411", "page") else ()
        secret = clean_secret(data.get("secret"), prefixes) or old.get("secret", "")
        if not secret:
            raise ctl.SeedboxError(f"{spec['secret_label'].lower()} obligatoire")
        account["secret"] = secret
    accounts[keyword] = account
    _write_json(ACCOUNTS_FILE, accounts, 0o600)
    sessions = load_sessions()
    (sessions.get("accounts") or {}).pop(keyword, None)
    _write_json(SESSIONS_FILE, sessions, 0o600)
    say(f"tracker {keyword} : connexion enregistrée ({kind})")
    return keyword


def remove_account(keyword):
    keyword = str(keyword or "").strip().lower()
    accounts = load_accounts()
    if keyword not in accounts:
        raise ctl.SeedboxError("aucune connexion pour ce tracker")
    del accounts[keyword]
    _write_json(ACCOUNTS_FILE, accounts, 0o600)
    sessions = load_sessions()
    (sessions.get("accounts") or {}).pop(keyword, None)
    _write_json(SESSIONS_FILE, sessions, 0o600)
    state = load_state()
    for table in ("live", "ratio_hist"):
        (state.get(table) or {}).pop(keyword, None)
    _write_json(STATE_FILE, state, 0o644)
    say(f"tracker {keyword} : connexion supprimée")


# --- sonde de disponibilité ---------------------------------------------------------------------------------
def probe(url):
    """Le site répond-il, et en combien de temps ? Toute réponse HTTP < 500 prouve que le serveur est là."""
    start = time.monotonic()
    url = url if urllib.parse.urlsplit(url).path else url + "/"
    try:
        reply = call("GET", url, {"User-Agent": UA, "Accept": "*/*"}, None, 10)
    except NETWORK_ERRORS as error:
        return {"state": "down", "ms": None, "code": None, "msg": human(error), "protected": False}
    ms = int((time.monotonic() - start) * 1000)
    if cloudflare_blocked(reply):
        return {"state": "up", "ms": ms, "code": reply.status, "msg": "protégé par Cloudflare", "protected": True}
    if reply.status in (521, 522, 523, 524):
        return {"state": "down", "ms": ms, "code": reply.status, "msg": f"Cloudflare ne joint pas le serveur du tracker (HTTP {reply.status})", "protected": False}
    if reply.status >= 500:
        return {"state": "down", "ms": ms, "code": reply.status, "msg": f"erreur du serveur (HTTP {reply.status})", "protected": False}
    return {"state": "up", "ms": ms, "code": reply.status, "msg": "", "protected": False}


def host_keyword(host):
    return ctl.tracker_keyword({"name": host, "indexerUrls": [f"https://{host}"]})


def site_of(indexer):
    """Adresse publique du site d'un indexeur Prowlarr ; rien pour un relais local (Jackett) dont l'adresse n'est pas celle du site."""
    urls = indexer.get("indexerUrls") or []
    if not urls:
        urls = [f.get("value") for f in indexer.get("fields", []) if isinstance(f, dict) and f.get("name") == "baseUrl" and f.get("value")]
    for url in urls:
        try:
            return public_origin(url)
        except ctl.SeedboxError:
            continue
    return ""


def indexers():
    """Indexeurs de Prowlarr : {mot-clé: {name, site, private, suspended}}. Vide si Prowlarr est arrêté."""
    found = {}
    try:
        listing = ctl.prowlarr_indexers()
        status = {}
        if listing:
            answer = ctl.arr_api("prowlarr", "GET", "/indexerstatus")
            status = {s.get("indexerId"): s for s in (answer.json() or [])} if answer.ok else {}
    except Exception:  # noqa: BLE001 - Prowlarr arrêté ou injoignable : la sonde continue avec le reste
        return found
    for item in listing:
        if item.get("protocol") not in (None, "torrent"):
            continue
        keyword = ctl.tracker_keyword(item)
        if not KEYWORD.match(keyword or ""):
            continue
        until = str((status.get(item.get("id")) or {}).get("disabledTill") or "")
        suspended = until if until and until > time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) else ""
        found.setdefault(keyword, {"name": item.get("name", keyword), "site": site_of(item),
                                   "private": item.get("privacy") not in ("public",), "suspended": suspended})
    return found


def qbit_trackers():
    """Par tracker (mot-clé) : torrents, envoyé, reçu, annonces qui répondent ou échouent. Vide si qBittorrent est arrêté."""
    try:
        if not ctl.container_running("qbittorrent"):
            return {}
        cookie = ctl.qbit_login()
        base = ctl.svc(ctl.qbit_host(), 8080) + "/api/v2"
        torrents = ctl.request("GET", base + "/torrents/info", headers={"Cookie": cookie}, timeout=30).json() or []
    except NETWORK_ERRORS + (ctl.SeedboxError,):
        return {}
    found, silent = {}, []

    def slot(host):
        return found.setdefault(host_keyword(host), {"torrents": 0, "uploaded": 0, "downloaded": 0, "working": 0, "failing": 0, "msg": "", "hosts": []})

    for torrent in torrents:
        host = urllib.parse.urlsplit(torrent.get("tracker") or "").hostname
        if not host:
            silent.append(torrent.get("hash"))
            continue
        entry = slot(host)
        entry["working"] += 1
        entry["torrents"] += 1
        entry["uploaded"] += torrent.get("uploaded", 0)
        entry["downloaded"] += torrent.get("downloaded", 0)
        if host not in entry["hosts"]:
            entry["hosts"].append(host)

    def why(ident):
        try:
            return ctl.request("GET", f"{base}/torrents/trackers?hash={ident}", headers={"Cookie": cookie}, timeout=15).json() or []
        except NETWORK_ERRORS:
            return []

    # Aucun tracker ne répond pour ces torrents : qBittorrent dit lequel échoue et pourquoi (60 au plus)
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        for entries in pool.map(why, [h for h in silent if h][:60]):
            for item in entries:
                host = urllib.parse.urlsplit(str(item.get("url", ""))).hostname
                if host and item.get("status") == 4:        # 4 : ne fonctionne pas ; DHT, PeX et LSD n'ont pas d'hôte
                    entry = slot(host)
                    entry["failing"] += 1
                    entry["msg"] = entry["msg"] or str(item.get("msg") or "")[:100]
    for entry in found.values():
        entry["ratio"] = round(entry["uploaded"] / entry["downloaded"], 2) if entry["downloaded"] else None
    return found


# --- passage -------------------------------------------------------------------------------------------------
def due(state, keyword, now):
    return now - (state.get("live", {}).get(keyword, {}).get("tried") or 0) >= MIN_READ


def refresh(only=None, force=False, now=None):
    """Sonde chaque tracker et relit le ratio de ceux qui ont une connexion. Un seul passage à la fois."""
    now = time.time() if now is None else now
    ctl.STATE.mkdir(parents=True, exist_ok=True)
    with open(LOCK_FILE, "w") as handle:
        try:       # le minuteur passe son tour si un passage est en cours ; une demande de la console attend son tour
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if force or only else fcntl.LOCK_NB))
        except BlockingIOError:
            return overview(now)
        _refresh(only, force, now)
    return overview(now)


def _refresh(only, force, now):
    accounts, state, sessions = load_accounts(), load_state(), load_sessions()
    indexed, queue = indexers(), qbit_trackers()
    names = set(indexed) | set(accounts) | set(queue)
    previous, state["trackers"] = state.get("trackers") or {}, {}
    for keyword in sorted(names):
        index, qb = indexed.get(keyword, {}), queue.get(keyword, {})
        site = index.get("site") or (previous.get(keyword) or {}).get("site") or ""
        if not site and accounts.get(keyword):
            account = accounts[keyword]
            site = account.get("origin") or KINDS[account["kind"]]["origin"]
            site = urllib.parse.urlunsplit(urllib.parse.urlsplit(site)[:2] + ("/", "", "")) if site else ""
        if not site and qb.get("hosts"):
            site = f"https://{qb['hosts'][0]}"
        state["trackers"][keyword] = {
            "name": index.get("name") or keyword, "site": site, "private": index.get("private"), "suspended": index.get("suspended", ""),
            "qbit": {k: qb[k] for k in ("torrents", "uploaded", "downloaded", "ratio") if k in qb} if qb else None,
            "announce": {"working": qb.get("working", 0), "failing": qb.get("failing", 0), "msg": qb.get("msg", "")} if qb else None}
    targets = [k for k in state["trackers"] if only in (None, k)]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        probed = dict(zip(targets, pool.map(lambda k: probe(state["trackers"][k]["site"]) if state["trackers"][k]["site"] else None, targets)))
    site_state = state.setdefault("site", {})
    probes = state.setdefault("probe_hist", {})
    for keyword, result in probed.items():
        if result is None:
            continue
        previous = site_state.get(keyword) or {}
        result["at"] = now
        result["since"] = previous.get("since", now) if previous.get("state") == result["state"] else now
        site_state[keyword] = result
        history = probes.setdefault(keyword, [])
        history.append([int(now), 1 if result["state"] == "up" else 0, result["ms"]])
        probes[keyword] = [p for p in history if now - p[0] <= KEEP_PROBES]
    live, hist = state.setdefault("live", {}), state.setdefault("ratio_hist", {})
    todo = [k for k in targets if k in accounts and (force or only == k or due(state, k, now))]

    def read(keyword):
        try:
            return keyword, read_account(keyword, accounts[keyword], sessions), None
        except ReadError as error:
            return keyword, None, error

    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        for keyword, stats, error in pool.map(read, todo):
            entry = live.setdefault(keyword, {})
            entry["tried"] = now
            if error:
                entry.update(error=str(error), error_kind=error.kind)
                say(f"tracker {keyword} : lecture du ratio impossible ({error})")
                continue
            entry.update({k: stats.get(k) for k in ("ratio", "uploaded", "downloaded")}, at=now, error="", error_kind="", expires=stats.get("expires"))
            points = hist.setdefault(keyword, [])
            if not points or now - points[-1][0] >= RATIO_POINT:
                points.append([int(now), stats["ratio"], stats["uploaded"], stats["downloaded"]])
            hist[keyword] = [p for p in points if now - p[0] <= KEEP_RATIO]
    for keyword in list(live):
        if keyword not in accounts:
            live.pop(keyword, None)
            hist.pop(keyword, None)
    for table in ("site", "probe_hist"):
        for keyword in list(state.get(table) or {}):
            if keyword not in state["trackers"]:
                state[table].pop(keyword)
    state["updated"] = now
    _write_json(STATE_FILE, state, 0o644)
    _write_json(SESSIONS_FILE, sessions, 0o600)


# --- lecture pour la console, les alertes et les objectifs de ratio ---------------------------------------
def strip(history, now):
    """24 h en 48 cases de 30 minutes : « u » (en ligne), « d » (hors ligne), « n » (pas de sonde)."""
    cells = ["n"] * BUCKETS
    for stamp, ok, _ms in history:
        age = now - stamp
        if 0 <= age < BUCKETS * 1800:
            index = BUCKETS - 1 - int(age // 1800)
            cells[index] = "d" if not ok else ("u" if cells[index] != "d" else "d")
    return "".join(cells)


def uptime(history, now):
    recent = [ok for stamp, ok, _ms in history if now - stamp < 86400]
    return round(100 * sum(recent) / len(recent)) if recent else None


def verdict(site, announce, suspended):
    """(état, libellé) global d'un tracker : ok, warn, err ou unknown."""
    working, failing = (announce or {}).get("working", 0), (announce or {}).get("failing", 0)
    if site and site["state"] == "down":
        return ("warn", "Site hors ligne, annonces actives") if working else ("err", "Hors ligne")
    if announce and failing and not working:
        msg = (announce.get("msg") or "").lower()
        return ("warn", "Torrents refusés par le tracker") if "unregistered" in msg or "not registered" in msg else ("err", "Annonce en erreur")
    if suspended:
        return "warn", "Suspendu par Prowlarr"
    if site and site["state"] == "up":
        if site.get("ms") and site["ms"] > SLOW_MS:
            return "warn", "Lent"
        return ("ok", "En ligne") if failing <= working else ("warn", "Annonces en erreur")
    return ("ok", "Annonces actives") if working else ("unknown", "Pas encore vérifié")


def delta24(points, now):
    """Variation du ratio sur environ 24 h, d'après l'historique (rien sans point de plus de 3 h)."""
    old = [p for p in points if now - p[0] >= 3 * 3600 and p[1] is not None]
    if not old or not points or points[-1][1] is None:
        return None
    reference = min(old, key=lambda p: abs(now - 86400 - p[0]))
    return round(points[-1][1] - reference[1], 2)


def row(keyword, state, accounts, now):
    info = (state.get("trackers") or {}).get(keyword) or {"name": keyword, "site": "", "private": None, "suspended": "", "qbit": None, "announce": None}
    account = accounts.get(keyword)
    site = (state.get("site") or {}).get(keyword)
    history = (state.get("probe_hist") or {}).get(keyword, [])
    live = (state.get("live") or {}).get(keyword) or {}
    status, label = verdict(site, info.get("announce"), info.get("suspended"))
    qbit = info.get("qbit") or {}
    real = live.get("at") and live.get("ratio") is not None
    return {"keyword": keyword, "name": info.get("name") or keyword, "private": info.get("private"), "url": info.get("site", ""),
            "kind": account["kind"] if account else "", "origin": (account or {}).get("origin", ""),
            "username": (account or {}).get("username", ""), "configured": bool(account),
            "ratio": {"value": live.get("ratio") if real else qbit.get("ratio"), "source": "tracker" if real else "qbittorrent" if qbit.get("ratio") is not None else None,
                      "uploaded": live.get("uploaded") if real else qbit.get("uploaded"), "downloaded": live.get("downloaded") if real else qbit.get("downloaded"),
                      "at": live.get("at"), "delta24": delta24((state.get("ratio_hist") or {}).get(keyword, []), now) if real else None,
                      "error": live.get("error", ""), "error_kind": live.get("error_kind", ""), "expires": live.get("expires"),
                      "qbit": qbit.get("ratio")},
            "site": {**site, "uptime24": uptime(history, now), "strip": strip(history, now)} if site else None,
            "announce": info.get("announce"), "suspended": info.get("suspended", ""), "status": status, "label": label}


def overview(now=None):
    now = time.time() if now is None else now
    state, accounts = load_state(), load_accounts()
    keywords = set(state.get("trackers") or {}) | set(accounts)
    order = {"err": 0, "warn": 1, "unknown": 2, "ok": 3}
    rows = sorted((row(k, state, accounts, now) for k in keywords),
                  key=lambda r: (not r["configured"], r["private"] is False, order[r["status"]], r["name"].lower()))
    kinds = [{"id": k, "label": v["label"], "origin": v["origin"], "fields": v["fields"], "secret_label": v.get("secret_label", ""), "help": v["help"]}
             for k, v in KINDS.items()]
    return {"updated": state.get("updated", 0), "every": EVERY, "now": now, "kinds": kinds, "trackers": rows}


def real(now=None, max_age=86400):
    """Ratio lu sur le site, par mot-clé de tracker (cache, aucun accès réseau) : {mot-clé: {ratio, uploaded, downloaded, at}}.
    Une lecture de plus d'un jour n'est plus présentée comme le ratio du moment."""
    now = time.time() if now is None else now
    return {k: v for k, v in (load_state().get("live") or {}).items() if v.get("at") and v.get("ratio") is not None and now - v["at"] <= max_age}


def findings(now=None):
    """Alertes : tracker hors ligne depuis 3 sondes, connexion à renouveler (session ou jeton expiré, bientôt expiré)."""
    now = time.time() if now is None else now
    found = {}
    state = load_state()
    for keyword in load_accounts().keys() | set((state.get("trackers") or {})):
        name = ((state.get("trackers") or {}).get(keyword) or {}).get("name") or keyword
        recent = (state.get("probe_hist") or {}).get(keyword, [])[-DOWN_RUNS:]
        if len(recent) == DOWN_RUNS and not any(ok for _s, ok, _m in recent):
            site = (state.get("site") or {}).get(keyword) or {}
            found[f"tracker-hors-ligne:{keyword}"] = (
                f"Tracker hors ligne : {name}", f"Le site ne répond plus depuis {DOWN_RUNS} sondes de suite ({site.get('msg') or 'aucune réponse'}). "
                "Les torrents de ce tracker ne reçoivent plus d'annonce tant que le serveur est arrêté : rien à faire de votre côté.", "warning")
        live = (state.get("live") or {}).get(keyword) or {}
        if live.get("error_kind") in ("auth", "expired"):
            found[f"tracker-connexion:{keyword}"] = (
                f"Connexion à renouveler : {name}", f"Le ratio de {name} n'est plus lu : {live['error']}. "
                "Page Trackers, « Connexion à un tracker ».", "warning")
        elif live.get("expires") and 0 < live["expires"] - now < EXPIRY_ALERT:
            days = max(1, round((live["expires"] - now) / 86400))
            found[f"tracker-connexion:{keyword}"] = (
                f"Jeton bientôt expiré : {name}", f"Le jeton de {name} expire dans {days} jour(s) : collez-en un nouveau (page Trackers).", "warning")
    return found
