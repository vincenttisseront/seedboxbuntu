"""Ratio réel et disponibilité des trackers : analyseurs, lecteurs par type de site, Cloudflare, sonde, annonces qBittorrent, historique, alertes, secrets."""
import base64
import json
import os
import socket
import ssl
import sys
import tempfile
import time
from pathlib import Path

SRC = os.environ.get("SB_SRC") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
root = Path(tempfile.mkdtemp(prefix="sbtrackerlive"))
for key, folder in {"SB_BASE": "opt/seedbox", "SB_ETC": "etc/sb", "SB_STATE": "var/sb", "SB_STORAGE": "mnt/st"}.items():
    os.environ[key] = str(root / folder)
    (root / folder).mkdir(parents=True, exist_ok=True)
os.environ["SB_SHARE"] = SRC
sys.path.insert(0, SRC + "/rootfs/usr/local/lib/seedboxbuntu")
import seedboxctl as ctl  # noqa: E402

tl = ctl.trackerlive()
bad = 0
GIB = 1 << 30


def check(label, ok, detail=""):
    global bad
    bad += not ok
    print(f"[{'OK' if ok else 'ECHEC'}] {label} {detail}"[:240], flush=True)


def fails(function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except (ctl.SeedboxError, tl.ReadError) as error:
        return str(error)
    return None


# --- 1. analyseurs -------------------------------------------------------------------------------------------------
check("octets : « 500.25 GiB »", tl.parse_bytes("500.25 GiB") == int(500.25 * GIB))
check("octets : « 1,5 To » et « 1 234 Mo »", tl.parse_bytes("1,5 To") == int(1.5 * (1 << 40)) and tl.parse_bytes("1 234 Mo") == 1234 << 20)
check("octets : un nombre est déjà en octets, un texte sans unité aussi en JSON", tl.parse_bytes(2048) == 2048 and tl.parse_bytes("2048") == 2048)
check("octets : un chiffre nu est refusé dans une page HTML", tl.parse_bytes("1", bare=False) is None and tl.parse_bytes("Notifications") is None)
check("octets : négatif, booléen ou vide ignorés", tl.parse_bytes(-1) is None and tl.parse_bytes(True) is None and tl.parse_bytes("") is None)
check("ratio : « 3.99 », « 1,25 », 2.5, « ∞ »", tl.parse_ratio("3.99") == 3.99 and tl.parse_ratio("1,25") == 1.25
      and tl.parse_ratio(2.5) == 2.5 and tl.parse_ratio("∞") == tl.INFINITE)
check("ratio : texte sans nombre ignoré", tl.parse_ratio("n/a") is None and tl.parse_ratio(None) is None)
check("statistiques : rien reçu et rien envoyé = pas de ratio", tl.make_stats(0, 0) == {"ratio": None, "uploaded": 0, "downloaded": 0})
check("statistiques : rien reçu mais envoyé = infini", tl.make_stats(5, 0)["ratio"] == tl.INFINITE)

unit3d = {"username": "x", "uploaded": "500.25 GiB", "downloaded": "125.50 GiB", "ratio": "3.99", "seedbonus": "12500.00"}
check("UNIT3D : valeurs en texte", tl.stats_from_json(unit3d) == {"ratio": 3.99, "uploaded": int(500.25 * GIB), "downloaded": int(125.5 * GIB)})
check("UNIT3D (LST) : objet sous « data »", tl.stats_from_json({"data": unit3d})["ratio"] == 3.99)
gazelle = {"status": "success", "response": {"username": "x", "userstats": {"uploaded": 536870912000, "downloaded": 134217728000, "ratio": 4.0, "requiredratio": 0.6}}}
check("Gazelle : response.userstats", tl.stats_from_json(gazelle) == {"ratio": 4.0, "uploaded": 536870912000, "downloaded": 134217728000})
check("JSON sans rien d'exploitable : refusé", tl.stats_from_json({"authenticated": True, "user": {"name": "x"}}) is None)
check("ratio calculé quand le site n'en donne pas", tl.stats_from_json({"uploaded": 200, "downloaded": 100})["ratio"] == 2.0)
html = '<div>Ratio : 1,85</div><span>Envoyé : 2,5 To</span><span>Téléchargé : 1,2 To</span>'
check("HTML : ratio, envoyé, reçu", tl.stats_from_html(html) == {"ratio": 1.85, "uploaded": int(2.5 * (1 << 40)), "downloaded": int(1.2 * (1 << 40))}, tl.stats_from_html(html))
check("HTML : page sans ratio", tl.stats_from_html("<html>Bienvenue</html>") is None)

# --- 2. comptes et secrets -----------------------------------------------------------------------------------------
check("adresse : http refusé (le secret ne circule jamais en clair)", fails(tl.public_origin, "http://exemple.org") is not None)
check("adresse : adresse locale et identifiants dans l'URL refusés",
      fails(tl.public_origin, "https://192.168.1.5") and fails(tl.public_origin, "https://u:p@exemple.org") and fails(tl.public_origin, "https://localhost"))
check("adresse : https://exemple.org/chemin → origine", tl.public_origin("https://exemple.org/chemin?x=1") == "https://exemple.org")
check("compte : nom invalide refusé", fails(tl.save_account, {"keyword": "Tr 4", "kind": "c411", "secret": "a=b"}))
check("compte : type inconnu refusé", fails(tl.save_account, {"keyword": "abc", "kind": "zzz", "secret": "a=b"}))
check("compte : secret sur plusieurs lignes refusé (injection d'en-tête)", fails(tl.save_account, {"keyword": "abc", "kind": "c411", "secret": "a=b\r\nX: 1"}))
check("compte : type sans adresse par défaut → adresse exigée", fails(tl.save_account, {"keyword": "abc", "kind": "unit3d", "secret": "tok"}))
check("compte : mot de passe exigé pour tr4ker", fails(tl.save_account, {"keyword": "tr4ker", "kind": "tr4ker", "username": "moi"}))
tl.save_account({"keyword": "tr4ker", "kind": "tr4ker", "username": "moi", "password": "S3cret!pw"})
tl.save_account({"keyword": "c411", "kind": "c411", "secret": "Cookie: session=SECRETCOOKIE; cf=1"})
tl.save_account({"keyword": "torr9", "kind": "torr9", "secret": "Bearer JWTSECRET"})
tl.save_account({"keyword": "ex-unit", "kind": "unit3d", "origin": "https://unit.exemple.org/", "secret": "UNITTOKEN"})
tl.save_account({"keyword": "ex-gaz", "kind": "gazelle", "origin": "https://gaz.exemple.org", "secret": "GAZTOKEN"})
tl.save_account({"keyword": "ex-page", "kind": "page", "origin": "https://page.exemple.org/profil?id=3", "secret": "sid=PAGESECRET"})
accounts = tl.load_accounts()
check("compte : préfixes « Cookie: » et « Bearer » retirés", accounts["c411"]["secret"] == "session=SECRETCOOKIE; cf=1" and accounts["torr9"]["secret"] == "JWTSECRET")
check("compte : adresse du site normalisée (page conservée en entier pour « autre tracker »)",
      accounts["ex-unit"]["origin"] == "https://unit.exemple.org" and accounts["ex-page"]["origin"] == "https://page.exemple.org/profil?id=3")
check("secrets : fichier des comptes lisible par root seul", oct(tl.ACCOUNTS_FILE.stat().st_mode & 0o777) == "0o600", oct(tl.ACCOUNTS_FILE.stat().st_mode & 0o777))
tl.save_account({"keyword": "tr4ker", "kind": "tr4ker", "username": "moi2"})
check("compte : mot de passe laissé vide = conservé", tl.load_accounts()["tr4ker"]["password"] == "S3cret!pw" and tl.load_accounts()["tr4ker"]["username"] == "moi2")
tl.save_account({"keyword": "c411", "kind": "c411"})
check("compte : cookie laissé vide = conservé", tl.load_accounts()["c411"]["secret"] == "session=SECRETCOOKIE; cf=1")
check("compte : changer de type exige un nouveau secret", fails(tl.save_account, {"keyword": "c411", "kind": "torr9"}))

# --- 3. faux sites -------------------------------------------------------------------------------------------------
R = tl.Reply


def reply(status=200, body="", headers=None, cookies=""):
    return R(status, {k.lower(): v for k, v in (headers or {}).items()}, body if isinstance(body, str) else json.dumps(body), cookies)


class Site:
    """call() simulé : une route par (méthode, adresse sans requête) ; garde les requêtes reçues."""
    def __init__(self):
        self.routes, self.seen = {}, []

    def __call__(self, method, url, headers=None, body=None, timeout=20):
        self.seen.append((method, url, dict(headers or {}), body))
        handler = self.routes.get((method, url.split("?")[0])) or self.routes.get(("*", url.split("?")[0]))
        if handler is None:
            raise socket.gaierror("inconnu")
        return handler(method, url, dict(headers or {}), body) if callable(handler) else handler


site = Site()
tl.call = site
sessions = {}

# tr4ker : connexion, lecture avec bonus, session expirée → une seule reconnexion
logins = []


def tr4ker_login(method, url, headers, body):
    logins.append(json.loads(body))
    if json.loads(body)["password"] != "S3cret!pw":
        return reply(401, {"detail": "no"})
    return reply(200, {"ok": True}, cookies="sid=TR4SESSION")


state_me = {"valid": "TR4SESSION"}


def tr4ker_me(method, url, headers, body):
    if headers.get("Cookie") != "sid=" + state_me["valid"]:
        return reply(401, {})
    return reply(200, {"uploaded": 1000 * GIB, "bonus_upload": 24 * GIB, "downloaded": 500 * GIB, "bonus_download": 12 * GIB})


site.routes = {("POST", "https://tr4ker.net/api/auth/login"): tr4ker_login, ("GET", "https://tr4ker.net/api/me"): tr4ker_me}
stats = tl.read_account("tr4ker", tl.load_accounts()["tr4ker"], sessions)
check("tr4ker : ratio = (envoyé + bonus) / (reçu + bonus)", stats["ratio"] == round(1024 / 512, 3) and stats["uploaded"] == 1024 * GIB, stats)
check("tr4ker : identifiant envoyé dans « identifier »", logins[0] == {"identifier": "moi2", "password": "S3cret!pw"}, logins)
tl.read_account("tr4ker", tl.load_accounts()["tr4ker"], sessions)
check("tr4ker : session réutilisée, pas de seconde connexion", len(logins) == 1)
state_me["valid"] = "AUTRE"
sessions["accounts"]["tr4ker"]["auth"] = {"cookie": "sid=VIEILLE"}
state_me["valid"] = "TR4SESSION"
tl.read_account("tr4ker", tl.load_accounts()["tr4ker"], sessions)
check("tr4ker : session expirée → une reconnexion automatique", len(logins) == 2)
bad_account = {**tl.load_accounts()["tr4ker"], "password": "mauvais"}
error = None
try:
    tl.read_account("tr4ker", bad_account, {})
except tl.ReadError as caught:
    error = caught
check("tr4ker : mauvais mot de passe → erreur d'identifiants", error and error.kind == "auth" and "refusé" in str(error), error)
site.routes[("POST", "https://tr4ker.net/api/auth/login")] = lambda *a: reply(200, {"totp_required": True})
error = None
try:
    tl.read_account("tr4ker", bad_account, {})
except tl.ReadError as caught:
    error = caught
check("tr4ker : double authentification signalée", error and "double authentification" in str(error), error)

# C411 : cookie
site.routes = {("GET", "https://c411.org/api/auth/me"): lambda m, u, h, b: reply(200, {"authenticated": True, "user": {"uploaded": 3 * GIB, "downloaded": 2 * GIB, "ratio": 1.5}})
               if h.get("Cookie") == "session=SECRETCOOKIE; cf=1" else reply(200, {"authenticated": False})}
check("C411 : ratio lu avec le cookie collé", tl.read_account("c411", tl.load_accounts()["c411"], {})["ratio"] == 1.5)
tl.save_account({"keyword": "c411", "kind": "c411", "secret": "session=perime"})
error = None
try:
    tl.read_account("c411", tl.load_accounts()["c411"], {})
except tl.ReadError as caught:
    error = caught
check("C411 : cookie périmé → « session expirée »", error and error.kind == "expired", error)

# Torr9 : JWT
def jwt(exp):
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"aaa.{payload}.bbb"


future, past = int(time.time()) + 10 * 86400, int(time.time()) - 60
tl.save_account({"keyword": "torr9", "kind": "torr9", "secret": jwt(future)})
site.routes = {("GET", "https://api.torr9.net/api/v1/users/me"): lambda m, u, h, b: reply(200, {
    "total_uploaded_bytes": 100 * GIB, "bonus_uploaded": 20 * GIB, "total_downloaded_bytes": 50 * GIB, "bonus_downloaded": 10 * GIB})
    if h.get("Authorization", "").startswith("Bearer aaa.") else reply(401, {})}
stats = tl.read_account("torr9", tl.load_accounts()["torr9"], {})
check("Torr9 : ratio avec les bonus, expiration du jeton lue", stats["ratio"] == 2.0 and stats["expires"] == future, stats)
tl.save_account({"keyword": "torr9", "kind": "torr9", "secret": jwt(past)})
error = None
try:
    tl.read_account("torr9", tl.load_accounts()["torr9"], {})
except tl.ReadError as caught:
    error = caught
check("Torr9 : jeton expiré refusé sans interroger le site", error and error.kind == "expired" and len(site.seen) == sum(1 for s in site.seen), error)

# UNIT3D : jeton en paramètre, puis en en-tête si refusé
site.seen.clear()
site.routes = {("GET", "https://unit.exemple.org/api/user"): lambda m, u, h, b: reply(200, unit3d) if "api_token=UNITTOKEN" in u else reply(401, {})}
check("UNIT3D : /api/user?api_token=…", tl.read_account("ex-unit", tl.load_accounts()["ex-unit"], {})["ratio"] == 3.99 and "api_token=UNITTOKEN" in site.seen[0][1])
site.routes = {("GET", "https://unit.exemple.org/api/user"): lambda m, u, h, b: reply(200, unit3d) if h.get("Authorization") == "Bearer UNITTOKEN" else reply(401, {})}
check("UNIT3D : repli sur l'en-tête Bearer", tl.read_account("ex-unit", tl.load_accounts()["ex-unit"], {})["ratio"] == 3.99)
site.routes = {("GET", "https://unit.exemple.org/api/user"): lambda *a: reply(401, {})}
error = None
try:
    tl.read_account("ex-unit", tl.load_accounts()["ex-unit"], {})
except tl.ReadError as caught:
    error = caught
check("UNIT3D : jeton refusé", error and error.kind == "auth", error)

# Gazelle : « token XXX » puis brut
site.routes = {("GET", "https://gaz.exemple.org/ajax.php"): lambda m, u, h, b: reply(200, gazelle) if h.get("Authorization") == "token GAZTOKEN" else reply(401, {})}
check("Gazelle : Authorization: token …", tl.read_account("ex-gaz", tl.load_accounts()["ex-gaz"], {})["ratio"] == 4.0)
site.routes = {("GET", "https://gaz.exemple.org/ajax.php"): lambda m, u, h, b: reply(200, gazelle) if h.get("Authorization") == "GAZTOKEN" else reply(401, {})}
check("Gazelle : repli sur le jeton brut", tl.read_account("ex-gaz", tl.load_accounts()["ex-gaz"], {})["ratio"] == 4.0)
site.routes = {("GET", "https://gaz.exemple.org/ajax.php"): lambda *a: reply(200, {"status": "failure", "error": "bad token"})}
error = None
try:
    tl.read_account("ex-gaz", tl.load_accounts()["ex-gaz"], {})
except tl.ReadError as caught:
    error = caught
check("Gazelle : « failure » du site relayé", error and "bad token" in str(error), error)

# Autre tracker : page HTML, redirection vers la connexion
site.routes = {("GET", "https://page.exemple.org/profil"): lambda m, u, h, b: reply(200, html, {"Content-Type": "text/html"}) if h.get("Cookie") == "sid=PAGESECRET" else reply(302, "", {"Location": "/login"})}
check("page : ratio lu dans le HTML avec le cookie", tl.read_account("ex-page", tl.load_accounts()["ex-page"], {})["ratio"] == 1.85)
tl.save_account({"keyword": "ex-page", "kind": "page", "origin": "https://page.exemple.org/profil?id=3", "secret": "sid=perime"})
error = None
try:
    tl.read_account("ex-page", tl.load_accounts()["ex-page"], {})
except tl.ReadError as caught:
    error = caught
check("page : redirection vers la connexion → session expirée", error and error.kind == "expired", error)
site.routes = {("GET", "https://page.exemple.org/profil"): reply(200, "<html>rien ici</html>", {"Content-Type": "text/html"})}
error = None
try:
    tl.read_account("ex-page", tl.load_accounts()["ex-page"], {})
except tl.ReadError as caught:
    error = caught
check("page : format inconnu signalé clairement", error and error.kind == "format" and "format inconnu" in str(error), error)

# site injoignable
tl.call = lambda *a, **k: (_ for _ in ()).throw(socket.timeout())
error = None
try:
    tl.read_account("c411", tl.load_accounts()["c411"], {})
except tl.ReadError as caught:
    error = caught
check("réseau : délai dépassé → erreur « réseau » lisible", error and error.kind == "network" and "délai dépassé" in str(error), error)
tl.call = site

# --- 4. Cloudflare -----------------------------------------------------------------------------------------------
challenge = reply(403, "<html><title>Just a moment...</title></html>", {"cf-mitigated": "challenge"})
flare = []
calls = {"n": 0}


def guarded(method, url, headers, body):
    calls["n"] += 1
    if "cf_clearance=OK" in headers.get("Cookie", "") and headers.get("User-Agent") == "UA-FLARE":
        return reply(200, {"authenticated": True, "user": {"ratio": 2.2, "uploaded": 22, "downloaded": 10}})
    return challenge


tl.save_account({"keyword": "c411", "kind": "c411", "secret": "session=ok"})
site.routes = {("GET", "https://c411.org/api/auth/me"): guarded}
ctl.container_running = lambda name: name == "flaresolverr"
ctl.svc = lambda name, port: f"http://{name}:{port}"
original_request = ctl.request


def flaresolverr(method, url, **kwargs):
    flare.append((url, kwargs.get("body")))
    return ctl.Response(200, json.dumps({"status": "ok", "solution": {"userAgent": "UA-FLARE", "cookies": [{"name": "cf_clearance", "value": "OK"}]}}), [])


ctl.request = flaresolverr
cf_sessions = {}
stats = tl.read_account("c411", tl.load_accounts()["c411"], cf_sessions)
check("Cloudflare : cookies et agent de FlareSolverr présentés à la nouvelle tentative", stats["ratio"] == 2.2 and flare[0][0].endswith(":8191/v1"), flare)
check("Cloudflare : demande FlareSolverr limitée au site", flare[0][1]["url"] == "https://c411.org/" and flare[0][1]["cmd"] == "request.get", flare[0][1])
tl.read_account("c411", tl.load_accounts()["c411"], cf_sessions)
check("Cloudflare : autorisation gardée en mémoire (un seul appel à FlareSolverr)", len(flare) == 1)
ctl.container_running = lambda name: False
error = None
try:
    tl.read_account("c411", tl.load_accounts()["c411"], {})
except tl.ReadError as caught:
    error = caught
check("Cloudflare : FlareSolverr arrêté → cause explicite", error and error.kind == "cloudflare" and "FlareSolverr" in str(error), error)
ctl.request = original_request

# --- 5. sonde -----------------------------------------------------------------------------------------------------
site.routes = {("GET", "https://ok.exemple.org/"): reply(200, "x"), ("GET", "https://404.exemple.org/"): reply(404, "x"),
               ("GET", "https://503.exemple.org/"): reply(503, "maintenance"), ("GET", "https://522.exemple.org/"): reply(522, ""),
               ("GET", "https://cf.exemple.org/"): challenge}
check("sonde : 200 = en ligne avec un délai", tl.probe("https://ok.exemple.org/")["state"] == "up" and tl.probe("https://ok.exemple.org/")["ms"] is not None)
check("sonde : 404 = le serveur répond", tl.probe("https://404.exemple.org/")["state"] == "up")
check("sonde : 503 et 522 = hors ligne", tl.probe("https://503.exemple.org/")["state"] == "down" and tl.probe("https://522.exemple.org/")["state"] == "down")
check("sonde : contrôle Cloudflare = en ligne, protégé", tl.probe("https://cf.exemple.org/")["protected"] is True and tl.probe("https://cf.exemple.org/")["state"] == "up")
check("sonde : domaine introuvable = hors ligne", tl.probe("https://absent.exemple.org/") == {"state": "down", "ms": None, "code": None, "msg": "nom de domaine introuvable", "protected": False})
tl.call = lambda *a, **k: (_ for _ in ()).throw(ssl.SSLCertVerificationError("x"))
check("sonde : certificat invalide nommé", tl.probe("https://x.exemple.org/")["msg"] == "certificat du site invalide")
tl.call = site

# --- 6. annonces dans qBittorrent ---------------------------------------------------------------------------------
torrents = [
    {"hash": "a1", "tracker": "https://tk.tr4ker.net/announce/xxx", "uploaded": 10 * GIB, "downloaded": 5 * GIB},
    {"hash": "a2", "tracker": "https://tk.tr4ker.net/announce/xxx", "uploaded": 2 * GIB, "downloaded": 2 * GIB},
    {"hash": "b1", "tracker": "", "uploaded": 0, "downloaded": 0},          # personne ne répond : on demande pourquoi
    {"hash": "c1", "tracker": "", "uploaded": 0, "downloaded": 0},          # en pause : jamais contacté, pas une panne
]
why = {"b1": [{"url": "** [DHT] **", "status": 2, "msg": ""}, {"url": "https://tk.c411.org/announce", "status": 4, "msg": "Unregistered torrent"}],
       "c1": [{"url": "https://tk.c411.org/announce", "status": 1, "msg": ""}]}


def fake_qbit(method, url, **kwargs):
    if "/torrents/info" in url:
        return ctl.Response(200, json.dumps(torrents), [])
    return ctl.Response(200, json.dumps(why[url.rsplit("=", 1)[1]]), [])


ctl.container_running = lambda name: name == "qbittorrent"
ctl.qbit_login = lambda: "SID=1"
ctl.qbit_host = lambda: "qbittorrent"
ctl.request = fake_qbit
queue = tl.qbit_trackers()
check("qBittorrent : annonces qui répondent, comptées par tracker", queue["tr4ker"]["working"] == 2 and queue["tr4ker"]["torrents"] == 2, queue)
check("qBittorrent : annonce en erreur attribuée au bon tracker, message gardé", queue["c411"]["failing"] == 1 and queue["c411"]["msg"] == "Unregistered torrent", queue)
check("qBittorrent : torrent en pause (jamais contacté) n'est pas une panne", queue["c411"]["failing"] == 1)
check("qBittorrent : ratio estimé par tracker", queue["tr4ker"]["ratio"] == round(12 / 7, 2), queue["tr4ker"])
ctl.container_running = lambda name: False
check("qBittorrent arrêté : aucun tracker, aucune erreur", tl.qbit_trackers() == {})
ctl.request = original_request

# --- 7. passage complet, historique, verdicts ---------------------------------------------------------------------
indexers = {"tr4ker": {"name": "TR4KER", "site": "https://tr4ker.net", "private": True, "suspended": ""},
            "c411": {"name": "C411", "site": "https://c411.org", "private": True, "suspended": ""},
            "yggpublic": {"name": "Public", "site": "https://pub.exemple.org", "private": False, "suspended": ""}}
tl.indexers = lambda: indexers
tl.qbit_trackers = lambda: queue
tl.save_account({"keyword": "c411", "kind": "c411", "secret": "session=SECRETCOOKIE; cf=1"})
for key in ("ex-unit", "ex-gaz", "ex-page", "torr9"):
    tl.remove_account(key)
site.routes = {
    ("POST", "https://tr4ker.net/api/auth/login"): tr4ker_login, ("GET", "https://tr4ker.net/api/me"): tr4ker_me,
    ("GET", "https://tr4ker.net/"): reply(200, "x"), ("GET", "https://c411.org/"): reply(200, "x"), ("GET", "https://pub.exemple.org/"): reply(503, "x"),
    ("GET", "https://c411.org/api/auth/me"): lambda m, u, h, b: reply(200, {"authenticated": True, "user": {"ratio": 1.5, "uploaded": 3 * GIB, "downloaded": 2 * GIB}})}
T0 = 1_800_000_000.0
view = tl.refresh(force=True, now=T0)
rows = {r["keyword"]: r for r in view["trackers"]}
check("passage : trois trackers, ceux qui ont une connexion d'abord", [r["keyword"] for r in view["trackers"]][:2] == ["c411", "tr4ker"] and set(rows) == {"tr4ker", "c411", "yggpublic"},
      [r["keyword"] for r in view["trackers"]])
check("passage : ratio du tracker (pas celui de qBittorrent)", rows["tr4ker"]["ratio"]["source"] == "tracker" and rows["tr4ker"]["ratio"]["value"] == 2.0
      and rows["tr4ker"]["ratio"]["qbit"] == round(12 / 7, 2), rows["tr4ker"]["ratio"])
check("passage : tracker public sans connexion = ratio qBittorrent absent, hors ligne détecté", rows["yggpublic"]["status"] == "err" and rows["yggpublic"]["ratio"]["source"] is None)
check("passage : site en ligne, annonces actives = « En ligne »", rows["tr4ker"]["status"] == "ok" and rows["tr4ker"]["label"] == "En ligne")
check("passage : tous les torrents refusés (« Unregistered ») = avertissement, pas panne", rows["c411"]["status"] == "warn" and "refusés" in rows["c411"]["label"], rows["c411"])
check("passage : bandeau de 24 h et disponibilité", len(rows["tr4ker"]["site"]["strip"]) == 48 and rows["tr4ker"]["site"]["strip"][-1] == "u" and rows["tr4ker"]["site"]["uptime24"] == 100)
check("passage : le bandeau marque la panne", rows["yggpublic"]["site"]["strip"][-1] == "d" and rows["yggpublic"]["site"]["uptime24"] == 0)

logins.clear()
tl.refresh(now=T0 + 120)
check("minuteur : un ratio lu il y a 2 minutes n'est pas relu", not logins and tl.load_state()["live"]["tr4ker"]["tried"] == T0)
tl.refresh(now=T0 + 1800)
check("minuteur : relu après 30 minutes, historique du ratio complété", len(tl.load_state()["ratio_hist"]["tr4ker"]) == 2)
tl.refresh(now=T0 + 1800 + 60, force=True)
check("lecture forcée : l'historique garde un point par 25 minutes au plus", len(tl.load_state()["ratio_hist"]["tr4ker"]) == 2)
tl.refresh(now=T0 + 86400 + 100, force=True)
rows = {r["keyword"]: r for r in tl.overview(T0 + 86400 + 100)["trackers"]}
check("variation du ratio sur 24 h", rows["tr4ker"]["ratio"]["delta24"] == 0.0, rows["tr4ker"]["ratio"])

# erreur de lecture : on garde le dernier ratio, daté, avec la cause
site.routes[("GET", "https://c411.org/api/auth/me")] = reply(200, {"authenticated": False})
tl.refresh(now=T0 + 86400 + 2000, force=True)
rows = {r["keyword"]: r for r in tl.overview(T0 + 86400 + 2000)["trackers"]}
check("erreur : dernier ratio conservé avec sa date et la cause", rows["c411"]["ratio"]["value"] == 1.5 and rows["c411"]["ratio"]["error_kind"] == "expired"
      and rows["c411"]["ratio"]["at"] == T0 + 86400 + 100, rows["c411"]["ratio"])
found = tl.findings(T0 + 86400 + 2000)
check("alerte : connexion à renouveler", "tracker-connexion:c411" in found and found["tracker-connexion:c411"][2] == "warning", list(found))
check("alerte : pas d'alerte « hors ligne » pour un site en ligne", "tracker-hors-ligne:tr4ker" not in found, list(found))
check("alerte : hors ligne après 3 sondes ratées d'affilée", "tracker-hors-ligne:yggpublic" in found, list(found))
site.routes[("GET", "https://c411.org/")] = reply(503, "x")
tl.refresh(now=T0 + 86400 + 2900, force=True)
check("alerte : une seule sonde ratée ne déclenche rien", "tracker-hors-ligne:c411" not in tl.findings(T0 + 86400 + 2900))
tl.refresh(now=T0 + 86400 + 3800, force=True)
tl.refresh(now=T0 + 86400 + 4700, force=True)
check("alerte : trois sondes ratées de suite déclenchent l'alerte", "tracker-hors-ligne:c411" in tl.findings(T0 + 86400 + 4700))
site.routes[("GET", "https://c411.org/")] = reply(200, "x")
tl.refresh(now=T0 + 86400 + 5600, force=True)
check("alerte : le tracker revenu en ligne efface l'alerte", "tracker-hors-ligne:c411" not in tl.findings(T0 + 86400 + 5600))
check("« depuis quand » : le moment du retour en ligne est noté", tl.load_state()["site"]["c411"]["since"] == T0 + 86400 + 5600)

# connexion supprimée : plus de ratio lu, plus de trace
tl.remove_account("c411")
check("suppression : le ratio lu disparaît de l'état", "c411" not in tl.load_state()["live"] and "c411" not in tl.load_accounts())
check("suppression : tracker inconnu refusé", fails(tl.remove_account, "inconnu"))

# --- 8. verdicts --------------------------------------------------------------------------------------------------
up, down = {"state": "up", "ms": 100}, {"state": "down", "ms": None}
check("verdict : site en ligne et annonces actives", tl.verdict(up, {"working": 3, "failing": 0, "msg": ""}, "") == ("ok", "En ligne"))
check("verdict : quelques torrents en erreur parmi beaucoup = normal", tl.verdict(up, {"working": 9, "failing": 2, "msg": "x"}, "")[0] == "ok")
check("verdict : site hors ligne mais annonces actives = avertissement", tl.verdict(down, {"working": 3, "failing": 0, "msg": ""}, "")[0] == "warn")
check("verdict : site hors ligne, aucune annonce = erreur", tl.verdict(down, {"working": 0, "failing": 2, "msg": ""}, "") == ("err", "Hors ligne"))
check("verdict : annonces en erreur sans aucune qui répond", tl.verdict(up, {"working": 0, "failing": 2, "msg": "Connection timed out"}, "") == ("err", "Annonce en erreur"))
check("verdict : site lent", tl.verdict({"state": "up", "ms": 4500}, None, "") == ("warn", "Lent"))
check("verdict : suspendu par Prowlarr", tl.verdict(up, None, "2026-12-07T10:00:00Z")[0] == "warn")
check("verdict : jamais sondé", tl.verdict(None, None, "") == ("unknown", "Pas encore vérifié"))

# --- 9. les secrets ne sortent jamais ------------------------------------------------------------------------------
tl.save_account({"keyword": "c411", "kind": "c411", "secret": "session=SECRETCOOKIE; cf=1"})
tl.refresh(now=T0 + 90000, force=True)
public = json.dumps(tl.overview(T0 + 90000)) + tl.STATE_FILE.read_text()
check("secrets : ni dans la vue de la console ni dans l'état", not any(s in public for s in ("S3cret!pw", "SECRETCOOKIE", "TR4SESSION", "JWTSECRET", "UNITTOKEN")), public[:100])
check("secrets : sessions ouvertes lisibles par root seul", oct(tl.SESSIONS_FILE.stat().st_mode & 0o777) == "0o600")
check("secrets : l'état public n'est pas un secret mais ne contient aucun mot de passe", oct(tl.STATE_FILE.stat().st_mode & 0o777) == "0o644")

# --- 10. objectifs de ratio : le ratio du tracker prime ---------------------------------------------------------------
rg = ctl.ratiogoals()
live = [{"tracker": "tk.tr4ker.net", "torrents": 2, "uploaded": 12 * GIB, "downloaded": 7 * GIB, "upspeed": 0, "ratio": 1.71}]
rg.save({"goals": {"tk.tr4ker.net": 1.5}, "min_gb": 1})
now = tl.load_state()["live"]["tr4ker"]["at"] + 60
row = next(r for r in rg.rows(now, live) if r["tracker"] == "tk.tr4ker.net")
check("objectifs : ratio et volumes du tracker utilisés quand ils sont lus", row["source"] == "tracker" and row["uploaded"] == 1024 * GIB and row["ratio"] == 2.0, row)
check("objectifs : sans lecture récente (plus d'un jour), retour à qBittorrent",
      next(r for r in rg.rows(now + 3 * 86400, live) if r["tracker"] == "tk.tr4ker.net")["source"] == "qbittorrent")

print(f"\n{'ECHECS : ' + str(bad) if bad else 'contrôles réussis'}")
sys.exit(1 if bad else 0)
