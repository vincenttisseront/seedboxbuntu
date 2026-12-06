#!/usr/bin/env python3
"""Garde-fous visuels de la console : chaque page est ouverte dans un vrai navigateur (Playwright) avec de
fausses données (tests/ui_mock.py), en clair, en sombre et sur téléphone.

Contrôles, pour chaque page et chaque variante :
  - aucune erreur JavaScript ni débordement horizontal ;
  - aucun tableau resté en « chargement » ;
  - tous les boutons utilisent les classes autorisées (btn, tab, seg, icon-btn, tabbar-item) ;
  - contraste AA (4,5 : 1) mesuré sur les couleurs réellement affichées, en clair, sombre et contraste élevé ;
  - la capture est comparée à la référence de tests/visual/baseline/ (écart toléré : 1,5 % des pixels).
Parcours : notification, tiroir, confirmation, réglages d'affichage (mémorisés après rechargement), barre mobile.

    python3 tests/visual_test.py            vérifie
    python3 tests/visual_test.py --update   remplace les références (après un changement voulu du rendu)
    python3 tests/visual_test.py --only guests
VISUAL_COMPARE=off : ne compare pas les captures (les autres contrôles restent actifs).
Sans Playwright ou Pillow installés, le test est ignoré (code 0) : pip install playwright pillow.
"""
import os
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from playwright.sync_api import sync_playwright
    from PIL import Image, ImageChops
except ImportError as error:
    print(f"visual_test : ignoré ({error.name} absent)")
    sys.exit(0)
import ui_mock

WEB = ROOT / "rootfs/usr/local/lib/seedboxbuntu/console/web"
BASELINE = ROOT / "tests/visual/baseline"
CURRENT = ROOT / "tests/visual/current"
TOLERANCE = 0.015
VARIANTS = (("d", "dark", 1180), ("l", "light", 1180), ("m", "dark", 390))
BUTTON_OK = {"btn", "tab", "seg", "icon-btn", "tabbar-item", "agg-toggle"}
UPDATE = "--update" in sys.argv
COMPARE = os.environ.get("VISUAL_COMPARE") != "off"   # CI : les captures dépendent des polices et du moteur du poste
ONLY = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
failures = []


def fail(text):
    failures.append(text)
    print("  ÉCHEC", text)


def views():
    ui = (WEB / "ui.js").read_text()
    return re.findall(r"view: '([a-z]+)'", ui)


def settle(page, view):
    page.wait_for_function(f"!document.getElementById('view-{view}').hasAttribute('aria-busy')", timeout=8000)
    page.wait_for_timeout(350)


def compare(name, path):
    if not COMPARE and not UPDATE:
        return
    ref = BASELINE / name
    if UPDATE or not ref.exists():
        if not UPDATE:
            fail(f"{name} : pas de référence (lancez avec --update)")
            return
        BASELINE.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, ref)
        return
    a, b = Image.open(ref).convert("RGB"), Image.open(path).convert("RGB")
    if a.size != b.size:
        fail(f"{name} : taille différente ({a.size} -> {b.size})")
        return
    diff = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > 40 else 0)
    ratio = diff.histogram()[255] / (a.size[0] * a.size[1])
    if ratio > TOLERANCE:
        fail(f"{name} : {ratio:.1%} des pixels ont changé (tolérance {TOLERANCE:.1%}) ; voir tests/visual/current/{name}")


def shrink(path):
    """Références légères : un tiers de la taille, 32 couleurs."""
    image = Image.open(path).convert("RGB")
    image = image.resize((max(1, image.width // 3), max(1, image.height // 3)), Image.LANCZOS)
    image.quantize(32).convert("RGB").save(path, optimize=True)


def check_page(page, view, tag, errors):
    over = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
    if over:
        fail(f"{tag}-{view} : débordement horizontal")
    if page.locator(f"#view-{view} .skeleton-row").count():
        fail(f"{tag}-{view} : lignes de chargement restantes")
    bad = page.evaluate("""(allowed) => [...document.querySelectorAll('button, a.btn')]
        .filter((b) => ![...b.classList].some((c) => allowed.includes(c))).map((b) => b.id || b.textContent.trim().slice(0, 30))""", sorted(BUTTON_OK))
    if bad:
        fail(f"{tag}-{view} : boutons hors classes autorisées : {bad}")
    if errors:
        fail(f"{tag}-{view} : erreurs JavaScript : {errors[:3]}")
        errors.clear()


def check_extra(page, tag, errors):
    """Pages hors console (invitation, erreur Traefik) : mêmes jetons, donc mêmes couleurs que la console."""
    if page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1"):
        fail(f"{tag} : débordement horizontal")
    back = page.evaluate("getComputedStyle(document.body).backgroundColor")
    if back not in ("rgb(7, 9, 15)", "rgb(245, 246, 250)"):
        fail(f"{tag} : fond {back} différent de celui de la console")
    if errors:
        fail(f"{tag} : erreurs JavaScript : {errors[:3]}")
        errors.clear()


def contrast_modes(page):
    """Mesure le contraste réel dans chaque combinaison de thème et de contraste."""
    for scheme in ("dark", "light"):
        for contrast in ("normal", "high"):
            page.evaluate("([s, c]) => Display.set({ theme: s, contrast: c })", [scheme, contrast])
            rows = page.evaluate("contrastReport()")
            for row in rows:
                if not row["ok"]:
                    fail(f"contraste {scheme}/{contrast} : {row['fg']} sur {row['bg']} = {row['ratio']:.2f}")
    page.evaluate("Display.reset()")


def journeys(page, base):
    page.goto(base + "#styleguide")
    settle(page, "styleguide")
    page.click("#sg-toast")
    if not page.locator("#toasts .toast.ok").count():
        fail("parcours : la notification n'apparaît pas")
    page.click("#sg-drawer")
    if page.locator("#drawer").evaluate("e => e.classList.contains('hidden')"):
        fail("parcours : le tiroir ne s'ouvre pas")
    page.keyboard.press("Escape")
    if not page.locator("#drawer").evaluate("e => e.classList.contains('hidden')"):
        fail("parcours : Échap ne ferme pas le tiroir")
    page.click("#sg-confirm")
    if not page.locator("#dialog[open]").count():
        fail("parcours : la confirmation ne s'ouvre pas")
    page.click("#dialog-no")
    if page.locator("#dialog[open]").count():
        fail("parcours : Annuler ne ferme pas la confirmation")
    # réglages d'affichage mémorisés
    page.click("#sg-display")
    page.click(".display-controls .seg:has-text('Clair')")
    page.click(".display-controls .seg:has-text('Compacte')")
    page.click(".display-controls .seg:has-text('Élevé')")
    page.click("#display-close")
    page.reload()
    page.wait_for_timeout(400)
    got = page.evaluate("[document.documentElement.dataset.scheme, document.documentElement.dataset.density, document.documentElement.dataset.contrast]")
    if got != ["light", "compact", "high"]:
        fail(f"parcours : réglages d'affichage non mémorisés ({got})")
    page.evaluate("Display.reset()")


def journeys_extra(page, base):
    """Recherche Ctrl+K, notifications, personnalisation de la vue d'ensemble avec annulation, mode kiosque, anglais."""
    page.goto(base + "#overview")
    settle(page, "overview")
    page.keyboard.press("Control+k")
    page.wait_for_selector("#palette[open]")
    page.fill("#palette-input", "sauveg")
    if not page.locator("#palette-list [role=option]").count():
        fail("parcours : la recherche ne propose rien pour « sauveg »")
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    if "backup" not in page.url or page.locator("#palette[open]").count():
        fail(f"parcours : la recherche n'ouvre pas la page Sauvegardes ({page.url})")
    page.goto(base + "#overview")
    settle(page, "overview")
    page.locator("[data-notif-open]:visible").first.click()
    page.wait_for_selector("#notif-dialog[open]")
    if not page.locator("#notif-list li").count():
        fail("parcours : le centre de notifications est vide")
    page.keyboard.press("Escape")
    # personnalisation : masquer une tuile, puis défaire
    page.click("#overview-customize")
    page.click("[data-tile-act=hide-backup]")
    if not page.evaluate("document.getElementById('tile-backup').hasAttribute('data-hidden')"):
        fail("parcours : la tuile Sauvegardes n'est pas marquée masquée après « masquer »")
    page.click("#toasts .toast button")
    page.wait_for_timeout(300)
    if page.evaluate("document.getElementById('tile-backup').hasAttribute('data-hidden')"):
        fail("parcours : « Défaire » ne réaffiche pas la tuile")
    page.click("#overview-customize")
    # kiosque
    page.click("#overview-kiosk")
    try:
        page.wait_for_function("document.body.classList.contains('kiosk')", timeout=3000)
        if page.locator("#kiosk-bar:visible").count() != 1:
            fail("parcours : la barre du mode kiosque n'est pas affichée")
        page.click("#kiosk-exit")
        page.wait_for_function("!document.body.classList.contains('kiosk')", timeout=3000)
    except Exception:  # noqa: BLE001
        fail("parcours : le mode kiosque ne s'active ou ne se quitte pas")
    # anglais, puis retour
    page.evaluate("Display.set({ lang: 'en' })")
    page.reload()                                                    # la langue s'applique au chargement de la page
    settle(page, "overview")
    if page.evaluate("document.querySelector('h1').textContent.trim()") != "Overview":
        fail("parcours : la page ne passe pas en anglais")
    page.evaluate("Display.reset()")
    page.reload()


def journeys_ops(page, base):
    """Vérification d'une sauvegarde, import de réglages, fenêtre de maintenance, vacances, diagnostic réseau, push."""
    page.goto(base + "#backup")
    settle(page, "backup")
    page.click("#sandbox-run")
    try:
        page.wait_for_selector("#sandbox-result:not(.hidden) .notice.err", timeout=4000)
    except Exception:  # noqa: BLE001
        fail("parcours : la vérification d'une sauvegarde n'affiche pas son verdict")
    if not page.locator("#sandbox-result li").count():
        fail("parcours : la vérification n'énumère pas ses problèmes")
    page.set_input_files("#config-file", {"name": "reglages.json", "mimeType": "application/json", "buffer": b'{"format": "seedboxbuntu-console", "version": 1, "sections": {}}'})
    page.click("#config-plan")
    page.wait_for_selector("#config-plan-box:not(.hidden)")
    if page.locator("#config-plan-list tr").count() != 3 or page.locator("#config-plan-list input[type=checkbox]").count() != 1:
        fail("parcours : le plan d'import doit lister 3 sections dont une seule applicable")
    ui_mock.CALLS.clear()
    page.click("#config-apply")
    page.wait_for_timeout(400)
    sent = [body for path, body in ui_mock.CALLS if path.endswith("/api/config/import")]
    if not sent or sent[-1].get("apply") is not True or sent[-1].get("only") != ["alerts"]:
        fail(f"parcours : l'import n'envoie que les sections cochées ({sent})")
    page.goto(base + "#settings")
    settle(page, "settings")
    if page.locator("#window-days input").count() != 7 or not page.inner_text("#window-state").strip():
        fail("parcours : la fenêtre de maintenance n'affiche ni ses jours ni son état")
    ui_mock.CALLS.clear()
    page.click("#window-card button[type=submit]")
    page.wait_for_timeout(400)
    sent = [body for path, body in ui_mock.CALLS if path.endswith("/api/window/settings")]
    if not sent or sent[-1].get("days") != [0, 3] or sent[-1].get("start") != "03:00":
        fail(f"parcours : la fenêtre n'envoie pas ses réglages ({sent})")
    page.goto(base + "#vacation")
    settle(page, "vacation")
    page.fill("#vacation-form input[name=until]", "2026-12-20")
    ui_mock.CALLS.clear()
    page.click("#vacation-form button[type=submit]")
    page.wait_for_timeout(400)
    if not [b for path, b in ui_mock.CALLS if path.endswith("/api/vacation/start") and b.get("until") == "2026-12-20"]:
        fail("parcours : le mode vacances n'envoie pas sa date de reprise")
    page.goto(base + "#netcheck")
    settle(page, "netcheck")
    if page.locator("#netcheck-list li").count() < 4 or not page.locator("#netcheck-list .pill.err").count():
        fail("parcours : le diagnostic réseau n'affiche pas ses contrôles et son erreur")
    page.goto(base + "#alerts")
    settle(page, "alerts")
    if not page.inner_text("#push-state").strip() or page.locator("#msglang-select").input_value() != "fr":
        fail("parcours : la carte des notifications push ou la langue des messages est vide")
    page.goto(base + "#system")
    settle(page, "system")
    if page.locator("#resources-list tr").count() != 3 or not page.locator("#resources-list .pill.warn").count():
        fail("parcours : les ressources par conteneur n'affichent pas 3 lignes dont une dérive")


def journeys_ops2(page, base):
    """Santé des disques, débit, ratio, lots, comparaison, dépannage, accès de secours, liste des médias, télécommande."""
    page.goto(base + "#disks")
    settle(page, "disks")
    if page.locator("#disks-list tr").count() != 2 or not page.locator("#disks-list .pill.warn").count() or not page.locator("#disks-list svg.spark").count():
        fail("parcours : la santé des disques n'affiche pas 2 disques dont un à surveiller avec sa tendance")
    page.goto(base + "#bandwidth")
    settle(page, "bandwidth")
    if page.locator("#bandwidth-slots .slot").count() != 1 or not page.inner_text("#bandwidth-state").strip():
        fail("parcours : le débit n'affiche pas sa plage et son état")
    page.click("#bandwidth-add")
    ui_mock.CALLS.clear()
    page.click("#bandwidth-form button[type=submit]")
    page.wait_for_timeout(400)
    sent = [b for path, b in ui_mock.CALLS if path.endswith("/api/bandwidth/settings")]
    if not sent or len(sent[-1].get("slots", [])) != 2 or sent[-1]["slots"][0].get("days") != [0, 1, 2, 3, 4] or sent[-1]["slots"][0].get("up") != 1000:
        fail(f"parcours : le débit n'envoie pas ses plages ({sent})")
    page.goto(base + "#trackers")
    settle(page, "trackers")
    page.wait_for_timeout(300)
    if page.locator("#ratio-list tr").count() != 3 or not page.locator("#ratio-list .pill.err").count():
        fail("parcours : les objectifs de ratio n'affichent pas 3 trackers dont un sous l'objectif")
    tiles = page.locator("#live-grid .trk")
    if tiles.count() != 4 or "2,41" not in tiles.nth(0).inner_text() or "Hors ligne" not in page.locator("#live-grid .trk.err").inner_text():
        fail("parcours : les tuiles des trackers n'affichent pas le ratio du site et la disponibilité")
    if "session expirée" not in tiles.nth(1).inner_text() or tiles.nth(0).locator(".trk-strip i").count() != 48:
        fail("parcours : une lecture en échec doit afficher sa cause, et chaque tuile 48 cases de disponibilité")
    tiles.nth(2).get_by_role("button", name="Connecter").click()
    page.wait_for_timeout(200)
    if page.input_value("#live-form [name=keyword]") != "exemple" or page.is_visible("#live-form [data-field=username]") or page.input_value("#live-kind") != "":
        fail("parcours : « Connecter » ne préremplit pas le formulaire (nom du tracker, aucun champ avant le choix du type)")
    page.select_option("#live-kind", "unit3d")
    if page.input_value("#live-form [name=origin]") != "https://exemple.org" or not page.is_visible("#live-form [data-field=secret]"):
        fail("parcours : un type qui demande une adresse doit reprendre celle du site et afficher son jeton")
    page.select_option("#live-kind", "tr4ker")
    if page.input_value("#live-form [name=origin]") != "":
        fail("parcours : un type à adresse fixe ne doit pas garder l'adresse d'un autre site (l'identifiant partirait ailleurs)")
    page.fill("#live-form [name=username]", "moi")
    page.fill("#live-form [name=password]", "motdepasse")
    ui_mock.CALLS.clear()
    page.click("#live-form button[type=submit]")
    page.wait_for_timeout(400)
    sent = [b for path, b in ui_mock.CALLS if path.endswith("/api/trackerlive/account")]
    if not sent or sent[-1].get("keyword") != "exemple" or sent[-1].get("kind") != "tr4ker" or sent[-1].get("username") != "moi" or "secret" in sent[-1] or sent[-1].get("origin"):
        fail(f"parcours : le formulaire de connexion n'envoie pas les bons champs ({sent})")
    if page.input_value("#live-form [name=password]") != "":
        fail("parcours : le mot de passe doit être effacé du formulaire après l'envoi")
    page.goto(base + "#apps")
    settle(page, "apps")
    page.wait_for_timeout(300)
    if page.locator("#rollout-list tr").count() != 2 or "traefik" not in page.inner_text("#rollout-apart"):
        fail("parcours : la mise à jour par lots n'affiche pas son lot et les services à part")
    page.goto(base + "#backup")
    settle(page, "backup")
    page.wait_for_timeout(300)
    page.click("#backupdiff-run")
    page.wait_for_selector("#backupdiff-result:not(.hidden) details")
    if "[masqué:" not in page.inner_text("#backupdiff-result") and page.locator("#backupdiff-result details").first.evaluate("(d) => { d.open = true; return d.textContent; }").find("[masqué:") < 0:
        fail("parcours : la comparaison de sauvegardes n'affiche pas de valeur masquée")
    page.goto(base + "#diagnose")
    settle(page, "diagnose")
    page.click("#diagnose-run")
    page.wait_for_selector("#diagnose-result:not(.hidden)")
    if page.locator("#diagnose-steps li").count() != 2 or page.locator("#diagnose-actions li").count() != 2:
        fail("parcours : le dépannage n'affiche pas ses vérifications et ses actions")
    page.goto(base + "#users")
    settle(page, "users")
    page.wait_for_timeout(300)
    ui_mock.CALLS.clear()
    page.click("#emergency-init")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_selector("#emergency-code:not(.hidden)")
    if "ABCD-" not in page.inner_text("#emergency-code-text"):
        fail("parcours : le code de secours n'est pas affiché")
    page.goto(base + "#medialist")
    settle(page, "medialist")
    page.wait_for_timeout(300)
    page.click("#medialist-list button")
    page.wait_for_selector("#medialist-plan-card:not(.hidden)")
    if "12 à ajouter" not in page.inner_text("#medialist-plan") or page.locator("#medialist-apply").is_disabled():
        fail("parcours : la simulation du réimport n'affiche pas ce qui serait ajouté")
    page.goto(base + "#telecommande")
    settle(page, "telecommande")
    ui_mock.CALLS.clear()
    page.click("#remote-pause")
    page.wait_for_timeout(400)
    if not [1 for path, _ in ui_mock.CALLS if path.endswith("/api/remote-control/pause")]:
        fail("parcours : la télécommande n'envoie pas la pause générale")
    # --- dix nouveautés : journal, qualité, liens, partage d'un titre, secrets ---
    page.goto(base + "#changes")
    settle(page, "changes")
    page.wait_for_timeout(300)
    page.click("#changes-list tr:first-child button")
    page.wait_for_selector("#changes-detail-card:not(.hidden)")
    if "masqué" not in page.inner_text("#changes-detail") or "token" not in page.inner_text("#changes-detail"):
        fail("parcours : le détail d'un changement n'affiche pas les lignes modifiées (secrets masqués)")
    ui_mock.CALLS.clear()
    page.click("#changes-list tr:first-child button:has-text('Revenir')")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/changelog/undo") and body.get("id") == "e2"]:
        fail("parcours : « Revenir » n'envoie pas l'entrée du journal")
    page.goto(base + "#quality")
    settle(page, "quality")
    page.wait_for_timeout(300)
    if "Alien" not in page.inner_text("#quality-radarr-list") or "Fargo" not in page.inner_text("#quality-sonarr-list"):
        fail("parcours : la qualité des médias n'affiche pas les titres signalés")
    ui_mock.CALLS.clear()
    page.click("#quality-radarr-upgrade")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/mediaquality/upgrade") and body.get("app") == "radarr"]:
        fail("parcours : la recherche d'une meilleure version n'est pas envoyée")
    page.goto(base + "#netcheck")
    settle(page, "netcheck")
    page.click("#linkcheck-run")
    page.wait_for_selector("#linkcheck-list li strong")
    if "Unable to connect" not in page.inner_text("#linkcheck-list") or "À faire" not in page.inner_text("#linkcheck-list"):
        fail("parcours : le contrôle des liens n'affiche pas l'erreur et le conseil")
    page.goto(base + "#guests")
    settle(page, "guests")
    page.wait_for_timeout(300)
    page.fill("#titleshare-form [name=q]", "dune")
    page.click("#titleshare-search")
    page.wait_for_function("document.querySelectorAll('#titleshare-results option').length === 2")
    ui_mock.CALLS.clear()
    page.click("#titleshare-form button[type=submit]")
    page.wait_for_selector("#titleshare-link:not(.hidden)")
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/titleshare/create") and body.get("id") == 12 and body.get("kind") == "movie"] or "/invite/" not in page.inner_text("#titleshare-link-text"):
        fail("parcours : la création d'un partage n'envoie pas le titre choisi ou n'affiche pas le lien")
    if "Marie" not in page.inner_text("#peoplereport-list") and "marie" not in page.inner_text("#peoplereport-list"):
        fail("parcours : le bilan mensuel n'affiche pas les comptes")
    page.goto(base + "#bans")
    settle(page, "bans")
    page.wait_for_timeout(300)
    if page.locator("#bans-list tr").count() != 2 or "203.0.113.7" not in page.inner_text("#bans-list"):
        fail("parcours : la page Bannissements doit lister les adresses bannies")
    if page.locator("#bans-me").evaluate("e => e.classList.contains('hidden')") or "192.168.1.20" not in page.inner_text("#bans-me"):
        fail("parcours : votre adresse bannie doit être signalée avec le bouton « Ne jamais bannir mon adresse »")
    page.click("#bans-list tr >> nth=1 >> button:has-text('Débannir') >> nth=0")
    page.wait_for_timeout(300)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/bans/unban") and body.get("address") == "203.0.113.7" and body.get("jail") == "sshd"]:
        fail("parcours : « Débannir » doit transmettre l'adresse et le jail")
    page.fill("#bans-add [name=address]", "198.51.100.9")
    page.click("#bans-add button[type=submit]")
    page.wait_for_timeout(300)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/bans/ban") and body.get("address") == "198.51.100.9"]:
        fail("parcours : « Bannir » doit transmettre l'adresse saisie")
    page.click("#bans-settings button[type=submit]")
    page.wait_for_timeout(300)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/bans/settings") and body.get("retries") == 5 and body.get("ban_minutes") == 60]:
        fail("parcours : les seuils doivent être envoyés")
    if "192.168.1.0/24" not in page.inner_text("#bans-ignored") or "toujours ignorée" not in page.inner_text("#bans-ignored"):
        fail("parcours : les adresses ignorées (dont 127.0.0.1) doivent être listées")
    page.goto(base + "#cleanup")
    settle(page, "cleanup")
    page.wait_for_selector("#space-volumes .space-volume")
    space_text = page.inner_text("#space-volumes")
    if "Téléchargements" not in space_text or "Médiathèque locale" not in space_text or "Non identifié" not in space_text or "radarr" not in space_text:
        fail("parcours : la page Nettoyage doit montrer ce qui prend de la place (dont le non identifié et le détail)")
    if page.locator("#space-volumes .space-remedy").count() != 6:
        fail("parcours : six remèdes attendus (correctifs sûrs, listes du nettoyage et conseils)")
    if page.locator("#space-volumes .space-remedy >> nth=0 >> .btn").inner_text() != "Voir la liste":
        fail("parcours : un remède de l'assistant doit renvoyer vers la liste du nettoyage")
    if page.locator("#space-volumes a[href='#shares']").count() != 1 or page.locator("#space-volumes a[href='#seeds']").count() != 1:
        fail("parcours : les conseils doivent ouvrir Partages et Optimisation des seeds")
    ui_mock.CALLS.clear()
    page.click("#space-volumes .space-remedy >> nth=1 >> button:has-text('Libérer')")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/space/fix") and body.get("id") == "docker"]:
        fail("parcours : « Libérer » doit lancer le correctif choisi, après confirmation")
    ui_mock.CALLS.clear()
    page.click("#space-scan")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/space/scan")]:
        fail("parcours : « Mesurer l'occupation » doit lancer la mesure")
    page.goto(base + "#aggregator")
    settle(page, "aggregator")
    page.wait_for_timeout(300)
    if page.locator("#agg-list .agg-work").count() != 3 or "The Matrix" not in page.inner_text("#agg-list"):
        fail("parcours : l'agrégateur doit lister les œuvres du catalogue")
    if page.locator("#agg-periods .seg").count() != 3 or page.locator("#agg-categories .seg").count() != 8:
        fail("parcours : l'agrégateur doit proposer 3 périodes et 7 catégories plus « Toutes »")
    if page.locator("#agg-list .agg-work >> nth=0 >> .agg-row").bounding_box()["height"] > 48:
        fail("parcours : une œuvre doit tenir sur une ligne compacte")
    if page.locator("#agg-list .agg-body:visible").count() != 0:
        fail("parcours : les versions doivent être repliées au départ")
    page.click("#agg-list .agg-work >> nth=1 >> .agg-toggle")
    if "Saison 2" not in page.inner_text("#agg-list") or "S01E02" not in page.inner_text("#agg-list"):
        fail("parcours : une série doit se déplier par saison et par épisode")
    if page.locator("#agg-list .agg-work >> nth=1 >> .agg-row button:has-text('Envoyer')").count() != 0:
        fail("parcours : une série n'a pas d'envoi direct (plusieurs saisons et épisodes)")
    if page.locator("#agg-list .agg-work >> nth=1 >> .agg-body button:has-text('Envoyer')").count() != 3:
        fail("parcours : chaque épisode d'une série doit avoir son bouton « Envoyer »")
    if page.locator("#agg-list .agg-work >> nth=1 >> a:has-text('Page')").count() != 0:
        fail("parcours : sans page de tracker connue, aucun lien ne doit être affiché")
    link = page.locator("#agg-list .agg-work >> nth=0 >> .agg-row a:has-text('Page')")
    if link.count() != 1 or link.get_attribute("href") != "https://tracker-b.exemple/torrent/2" or link.get_attribute("target") != "_blank" or "noopener" not in (link.get_attribute("rel") or ""):
        fail("parcours : le lien vers la page du torrent doit s'ouvrir dans un nouvel onglet, sans lien avec la console")
    page.click("#agg-list .agg-work >> nth=0 >> .agg-toggle")
    if page.locator("#agg-list .agg-work >> nth=0 >> .agg-body a:has-text('Page')").count() != 3:
        fail("parcours : chaque version d'un film doit proposer la page du tracker")
    ui_mock.CALLS.clear()
    page.click("#agg-list .agg-work >> nth=0 >> .agg-row button:has-text('Envoyer')")
    page.wait_for_timeout(300)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/aggregator/send") and body.get("id") == 2]:
        fail("parcours : « Envoyer » doit transmettre la meilleure version")
    if page.locator("#agg-list .agg-work >> nth=0 >> .agg-body:visible").count() != 1 or page.locator("#agg-list .agg-work >> nth=1 >> .agg-body:visible").count() != 1:
        fail("parcours : après un envoi, les œuvres dépliées doivent le rester")
    if "null" in page.inner_text("#agg-state"):
        fail("parcours : l'état de la collecte ne doit pas afficher « null »")
    page.click("#agg-categories .seg:has-text('Séries')")
    page.wait_for_timeout(300)
    page.fill("#agg-form [name=q]", "matrix")
    page.click("#agg-form button[type=submit]")
    page.wait_for_timeout(300)
    if "Jackett" not in page.inner_text("#agg-sources") or "3 collectes en échec" not in page.inner_text("#agg-sources"):
        fail("parcours : une source en échec doit être signalée")
    if page.locator("#agg-sources tr").count() != 3 or page.locator("#agg-timeline tr").count() != 7:
        fail("parcours : l'agrégateur doit montrer 3 sources et la chronologie de 7 jours")
    page.click("#agg-sources tr >> nth=0 >> button:has-text('Tester')")
    page.wait_for_timeout(300)
    page.click("#agg-settings button[type=submit]")
    page.wait_for_timeout(300)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/aggregator/settings") and body.get("interval") == 60 and body.get("retention") == 7]:
        fail("parcours : les réglages de collecte doivent être envoyés")
    page.goto(base + "#secrets")
    settle(page, "secrets")
    page.wait_for_timeout(300)
    if page.locator("#rotation-list button:not([disabled])").count() != 3:
        fail("parcours : la rotation doit proposer 3 secrets renouvelables (le service arrêté est désactivé)")
    if page.locator("#apppass-app option").count() != 3 or page.locator("#apppass-login option").all_inner_texts() != ["vincent", "papa"]:
        fail("parcours : la réinitialisation d'un mot de passe doit lister les applications et les comptes Jellyfin")
    if not page.locator("#apppass-form [name=password]").evaluate("e => e.required"):
        fail("parcours : le mot de passe de Jellyfin doit être obligatoire")
    page.select_option("#apppass-app", "qbittorrent")
    if page.locator("#apppass-form [name=password]").evaluate("e => e.required") or page.locator("#apppass-login option").all_inner_texts() != ["admin"]:
        fail("parcours : qBittorrent doit proposer son compte et un mot de passe facultatif")
    page.select_option("#apppass-app", "jellyfin")
    page.goto(base + "#backup")
    settle(page, "backup")
    page.wait_for_timeout(300)
    if "pas de réponse" not in page.inner_text("#restoredrill-list"):
        fail("parcours : la simulation de restauration n'affiche pas le détail de l'échec")
    page.goto(base + "#maison")
    settle(page, "maison")
    page.wait_for_timeout(300)
    if not page.evaluate("document.body.classList.contains('kiosk')") or page.locator("#maison-tiles .tile").count() != 6:
        fail("parcours : la page maison doit s'ouvrir en mode kiosque avec 6 tuiles")
    # --- bibliothèques par partage, remplacements, seeds, connecteur Ollama ---
    page.goto(base + "#library")
    settle(page, "library")
    page.wait_for_timeout(500)
    page.locator("[data-jobs-open]:visible").first.click()
    page.wait_for_selector("#drawer:not(.hidden)")
    page.wait_for_timeout(400)
    if "Liens durs" not in page.inner_text("#drawer-log") or "1 en cours" not in page.inner_text("#drawer-state"):
        fail("parcours : le bouton « Tâches en cours » n'affiche pas les tâches de la console")
    if page.locator("#drawer-log .job-item").count() != 2:
        fail("parcours : chaque tâche doit former un bloc lisible dans le panneau")
    if page.locator("#jobs-badge").count() and page.locator("#jobs-badge").is_visible() and page.inner_text("#jobs-badge").strip() != "1":
        fail("parcours : le badge du bouton « Tâches en cours » doit compter les tâches en cours")
    page.click("#drawer-close")
    if "nas" not in page.inner_text("#library-volumes") or "Dune" not in page.inner_text("#multiver-list"):
        fail("parcours : la carte des bibliothèques n'affiche pas les volumes et les versions multiples")
    ui_mock.CALLS.clear()
    page.check('input[aria-label="Relier Dune"]')
    page.click("#copyaudit-relink")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/copyaudit/relink") and body.get("paths")]:
        fail("parcours : « Relier la sélection » n'envoie pas les copies cochées")
    if not page.is_disabled('input[aria-label="Relier Alien"]'):
        fail("parcours : une copie sur deux disques ne doit pas pouvoir être reliée")
    ui_mock.CALLS.clear()
    page.click("#copyaudit-relink-all")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/copyaudit/relink") and body.get("all") is True]:
        fail("parcours : « Tout relier » n'envoie pas la demande en masse")
    page.check("#copyaudit-all")
    if not page.is_checked('input[aria-label="Relier Dune"]') or page.is_checked('input[aria-label="Relier Alien"]'):
        fail("parcours : la case de l'en-tête doit cocher les copies reliables et laisser les autres")
    ui_mock.CALLS.clear()
    page.check('input[aria-label="Déplacer Metropolis"]')
    page.click("#relocate-move")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/relocate/move") and body.get("app") == "radarr" and body.get("ids") == [3] and body.get("to") == "nas"]:
        fail("parcours : le déplacement n'envoie pas le titre coché vers le volume d'arrivée")
    page.goto(base + "#upgrades")
    settle(page, "upgrades")
    page.wait_for_timeout(500)
    if "Alien" not in page.inner_text("#replacer-list") or not page.is_disabled('input[aria-label="Remplacer Heat"]'):
        fail("parcours : un remplacement hors budget doit être listé mais non cochable")
    if "Simulation" not in page.inner_text("#replacer-sim"):
        fail("parcours : la simulation d'espace n'est pas affichée")
    ui_mock.CALLS.clear()
    page.click("#replacer-apply")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/replacer/apply") and body.get("ids") == ["radarr:2"]]:
        fail("parcours : le remplacement n'envoie que les propositions cochées")
    ui_mock.CALLS.clear()
    page.check('input[aria-label="Alléger Gladiator"]')
    page.click("#mediaslim-add")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/mediaslim/add") and body.get("kind") == "recompress" and len(body.get("paths", [])) == 1]:
        fail("parcours : l'ajout à la file d'allègement n'envoie pas le fichier coché")
    page.goto(base + "#seeds")
    settle(page, "seeds")
    page.wait_for_timeout(500)
    trackers_text = page.inner_text("#seeds-trackers").lower()      # les titres de carte sont mis en capitales par la feuille de style
    if "prive.exemple" not in trackers_text or "public.exemple" not in trackers_text:
        fail("parcours : l'analyse des seeds n'affiche pas une carte par tracker")
    if page.locator("#seeddiag-list .diag-item").count() != 2 or "Critique" not in page.inner_text("#seeddiag-list"):
        fail("parcours : le diagnostic du partage doit lister les constats, le plus grave en premier")
    ui_mock.CALLS.clear()
    page.click("#seeddiag-list .diag-item >> text=Utiliser le port 51413")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/seeddiag/apply") and body.get("id") == "port-forward"]:
        fail("parcours : le remède en un clic n'envoie pas l'identifiant du constat")
    ui_mock.CALLS.clear()
    page.check('input[aria-label^="Réannoncer"]')
    page.click("#seeds-reannounce")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/seedopt/reannounce") and len(body.get("hashes", [])) == 1]:
        fail("parcours : la réannonce n'envoie pas le torrent coché")
    ui_mock.CALLS.clear()
    page.check('input[aria-label^="Retirer Sample.Torrent.5"]')
    page.click("#seeds-retire")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/seedopt/retire") and len(body.get("hashes", [])) == 1 and body.get("delete_files") is False]:
        fail("parcours : le retrait n'envoie pas le torrent coché sans suppression de fichiers par défaut")
    ui_mock.CALLS.clear()
    page.click("#seeddiag-ai")
    page.wait_for_timeout(500)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/llm/explain") and body.get("topic") == "diag"]:
        fail("parcours : le bouton d'avis de l'IA n'envoie pas le sujet « seeds »")
    # --- entretien des médias, quotas des invités, ratios réels des trackers ---
    page.goto(base + "#care")
    settle(page, "care")
    page.wait_for_timeout(600)
    care = page.inner_text("#view-care").lower()
    for needle in ("alpha", "charlie", "delta", "echo", "foxtrot", "nas"):
        if needle not in care:
            fail(f"parcours : la page entretien n'affiche pas « {needle} »")
    ui_mock.CALLS.clear()
    page.check('input[aria-label="Ne plus suivre Alpha"]')
    page.click("#dormant-unmonitor")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/dormant/unmonitor") and body.get("app") == "radarr" and body.get("ids") == [1]]:
        fail("parcours : « Ne plus suivre » n'envoie pas le titre coché")
    ui_mock.CALLS.clear()
    page.check('input[aria-label="Renommer Echo"]')
    page.click("#renamer-apply")
    page.wait_for_selector("#dialog[open]")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/renamer/apply") and body.get("app") == "sonarr" and body.get("ids") == [9]]:
        fail("parcours : le renommage n'envoie pas le titre coché")
    page.goto(base + "#shares")
    settle(page, "shares")
    page.wait_for_timeout(500)
    page.fill("#share-host", "192.168.1.10")
    page.fill('#share-form input[name="username"]', "seedbox")
    page.fill('#share-form input[name="password"]', "secret")
    ui_mock.CALLS.clear()
    page.click("#share-discover")
    page.wait_for_function("document.querySelectorAll('#share-pick option').length === 3")
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/shares/discover") and body.get("host") == "192.168.1.10" and body.get("username") == "seedbox" and body.get("kind") == "smb"]:
        fail("parcours : la recherche des partages n'envoie pas le serveur et l'identifiant")
    page.select_option("#share-pick", "1")
    if page.input_value("#share-source") != "//192.168.1.10/Films 4K" or page.input_value('#share-form input[name="name"]') != "films4k":
        fail("parcours : le partage choisi ne remplit pas l'adresse et le nom court")
    # Emplacements : le sous-dossier d'un partage vient d'une liste des dossiers présents
    page.select_option('select[aria-label="Emplacement : Téléchargements"]', "usb")
    page.wait_for_function("document.querySelectorAll('select[aria-label=\"Sous-dossier : Téléchargements\"] option').length >= 4")
    folder_options = page.eval_on_selector_all('select[aria-label="Sous-dossier : Téléchargements"] option', "nodes => nodes.map(n => n.value)")
    if "Films/HD" not in folder_options or "__new__" not in folder_options:
        fail(f"parcours : la liste des sous-dossiers est incomplète : {folder_options}")
    page.select_option('select[aria-label="Sous-dossier : Téléchargements"]', "__new__")
    page.fill('input[aria-label="Nouveau dossier : Téléchargements"]', "telechargements")
    ui_mock.CALLS.clear()
    page.click('tr:has(select[aria-label="Emplacement : Téléchargements"]) button:has-text("Appliquer")')
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/shares/role") and body.get("share") == "usb" and body.get("path") == "telechargements"]:
        fail("parcours : « Appliquer » n'envoie pas le nouveau dossier saisi")
    page.fill("#share-host", "absent")
    page.click("#share-discover")
    page.wait_for_function("document.getElementById('share-discover-state').textContent.includes('injoignable')")
    if not page.is_hidden("#share-found"):
        fail("parcours : la liste des partages reste affichée après un échec de recherche")
    page.goto(base + "#domain")
    settle(page, "domain")
    page.wait_for_timeout(500)
    if "172.24.0.230/24" not in page.inner_text("#network-state"):
        fail("parcours : la carte réseau n'affiche pas l'adresse actuelle")
    page.select_option('#network-form select[name="mode"]', "static")
    page.fill('#network-form input[name="address"]', "172.24.0.231/24")
    page.fill('#network-form input[name="gateway"]', "172.24.0.1")
    page.fill('#network-form input[name="dns"]', "1.1.1.1 9.9.9.9")
    ui_mock.CALLS.clear()
    page.click('#network-form button[type="submit"]')
    page.wait_for_timeout(500)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/network/apply") and body.get("mode") == "static" and body.get("address") == "172.24.0.231/24" and body.get("dns") == ["1.1.1.1", "9.9.9.9"]]:
        fail("parcours : « Appliquer » n'envoie pas la configuration réseau saisie")
    if "https://172.24.0.231/console/#domain" not in page.inner_text("#network-pending"):
        fail("parcours : le changement en attente n'indique pas la nouvelle adresse à ouvrir")
    page.wait_for_selector("#sub-list tr")
    if page.locator("#sub-list tr").count() != 4 or "radarr.ar-systems.fr" not in page.inner_text("#sub-list"):
        fail("parcours : la page Adresse doit lister une adresse par application")
    sub_text = page.inner_text("#sub-list")
    if "DNS correct" not in sub_text or "autre adresse" not in sub_text or "absent du DNS" not in sub_text:
        fail("parcours : l'état DNS de chaque sous-domaine doit être affiché")
    if "CNAME" not in page.inner_text("#sub-zone") or "vmdmz-seedbox01.ar-systems.fr" not in page.inner_text("#sub-zone") or "dockge.ar-systems.fr" in page.inner_text("#sub-zone"):
        fail("parcours : la liste des enregistrements DNS doit viser l'adresse principale et ignorer les applications retirées")
    ui_mock.CALLS.clear()
    page.click("#sub-list tr >> nth=3 >> button:has-text('Remettre')")
    page.wait_for_timeout(500)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/subdomains/toggle") and body.get("app") == "dockge" and body.get("enabled") is True]:
        fail("parcours : « Remettre » doit activer le sous-domaine de l'application")
    page.select_option("#sub-rename select[name=app]", "seerr")
    page.fill("#sub-rename input[name=name]", "overseerr")
    page.click("#sub-rename button[type=submit]")
    page.wait_for_timeout(500)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/subdomains/rename") and body.get("app") == "seerr" and body.get("name") == "overseerr"]:
        fail("parcours : « Renommer » doit envoyer l'application et le nouveau nom")
    page.fill("#sub-form input[name=domain]", "exemple.fr")
    page.click("#sub-form button[type=submit]")
    page.wait_for_timeout(500)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/subdomains/set") and body.get("domain") == "exemple.fr"]:
        fail("parcours : « Changer de domaine » doit envoyer le domaine saisi")
    page.goto(base + "#guests")
    settle(page, "guests")
    page.wait_for_timeout(500)
    if "invite-b" not in page.inner_text("#guestquota-list") or "suspendue" not in page.inner_text("#guestquota-list"):
        fail("parcours : les quotas des invités ne montrent pas la lecture suspendue")
    ui_mock.CALLS.clear()
    page.click('#guestquota-list button:has-text("Rétablir")')
    page.wait_for_timeout(300)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/guestquota/resume") and body.get("login") == "invite-b"]:
        fail("parcours : « Rétablir » n'envoie pas le compte suspendu")
    page.goto(base + "#trackers")
    settle(page, "trackers")
    page.wait_for_timeout(500)
    page.goto(base + "#settings")
    settle(page, "settings")
    page.wait_for_timeout(400)
    ui_mock.CALLS.clear()
    page.click("#llm-test")
    page.wait_for_timeout(500)
    if not [1 for path, _ in ui_mock.CALLS if path.endswith("/api/llm/test")]:
        fail("parcours : « Tester » ne contacte pas le serveur Ollama")
    if page.locator("#llm-model option").all_inner_texts() != ["llama3.1:8b (3,7 Go)", "mistral:latest (2,8 Go)"] and \
            not {"llama3.1:8b", "mistral:latest"} <= {o.split(" (")[0] for o in page.locator("#llm-model option").all_inner_texts()}:
        fail("parcours : la liste des modèles Ollama doit se remplir après la validation de la connexion")
    page.fill('#llm-card [name=url]', "https://ia.exemple:11434")
    if page.locator("#llm-cert-row").is_hidden():
        fail("parcours : la ligne du certificat doit apparaître pour une adresse https")
    ui_mock.CALLS.clear()
    page.click("#llm-cert-show")
    page.wait_for_selector("#dialog[open]")
    if "ab:ab:ab" not in page.inner_text("#dialog-text").lower() or "auto-signé" not in page.inner_text("#dialog-text"):
        fail("parcours : la boîte du certificat doit afficher l'empreinte et signaler un certificat auto-signé")
    page.click("#dialog-yes")
    page.wait_for_timeout(400)
    if not [1 for path, body in ui_mock.CALLS if path.endswith("/api/llm/certificate/trust") and body.get("sha256") == "ab" * 32]:
        fail("parcours : « Faire confiance à ce certificat » n'envoie pas l'empreinte affichée")
    page.fill('#llm-card [name=url]', "http://192.168.1.50:11434")
    if "Connexion validée" not in page.inner_text("#llm-test-state"):
        fail("parcours : « Tester la connexion » doit afficher le résultat à côté du formulaire")


def observer_run(browser):
    """Compte « observateur » : navigation réduite, aucun bouton d'action actif, aucune erreur."""
    server = ui_mock.serve(8774, background=True, role="observer")
    base = "http://127.0.0.1:8774/console/"
    try:
        context = browser.new_context(viewport={"width": 1180, "height": 900}, color_scheme="dark", locale="fr-FR", reduced_motion="reduce")
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        allowed = ["overview", "maison", "apps", "system", "alerts", "report"]
        page.goto(base + "#overview")
        page.reload()
        settle(page, "overview")
        shown = page.evaluate("[...document.querySelectorAll('#nav a[data-view]')].map((a) => a.dataset.view)")
        if sorted(shown) != sorted(allowed):
            fail(f"observateur : navigation {shown}, attendu {allowed}")
        for view in allowed:
            page.goto(base + "#" + view)
            page.reload()
            settle(page, view)
            active = page.evaluate(f"""[...document.querySelectorAll('#view-{view} .actions button, #view-{view} form button[type=submit]')]
                .filter((b) => b.getBoundingClientRect().width > 0 && !b.disabled && !['overview-refresh', 'overview-customize', 'overview-kiosk'].includes(b.id)
                  && !/Actualiser|Rafraîchir|Voir/.test(b.textContent)).map((b) => b.id || b.textContent.trim().slice(0, 25))""")
            if active:
                fail(f"observateur : {view} garde des boutons d'action actifs : {active}")
            check_page(page, view, "obs", errors)
        page.goto(base + "#alerts")
        settle(page, "alerts")
        if not page.locator("#push-card").is_visible() or page.locator("#msglang-form").is_visible():
            fail("observateur : la carte push doit être visible et la langue des messages masquée")
        page.goto(base + "#system")
        settle(page, "system")
        if page.locator("#resources-card").is_visible():
            fail("observateur : les ressources par conteneur sont réservées aux administrateurs")
        page.goto(base + "#users")                                     # page interdite : retour à la vue d'ensemble, sans erreur
        page.wait_for_timeout(500)
        if page.evaluate("document.getElementById('view-users') && !document.getElementById('view-users').classList.contains('hidden')"):
            fail("observateur : la page Comptes reste accessible")
        context.close()
    finally:
        server.shutdown()


def journey_mobile(page, base):
    page.goto(base + "#overview")
    settle(page, "overview")
    page.click(".tabbar-item[data-group=services]")
    if page.locator("#sheet a").count() < 4:
        fail("parcours mobile : la feuille de navigation n'affiche pas les pages du groupe")
    page.click("#sheet a[data-view=catalog]")
    page.wait_for_timeout(300)
    if "catalog" not in page.url or page.locator("#sheet:not(.hidden)").count():
        fail("parcours mobile : la navigation ne ferme pas la feuille")


def main():
    shutil.rmtree(CURRENT, ignore_errors=True)
    CURRENT.mkdir(parents=True)
    server = ui_mock.serve(8767, background=True)
    base = "http://127.0.0.1:8767/console/"
    pages = [v for v in views() if not ONLY or v == ONLY]
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for tag, scheme, width in VARIANTS:
                context = browser.new_context(viewport={"width": width, "height": 900}, color_scheme=scheme, locale="fr-FR",
                                              timezone_id="Europe/Paris", reduced_motion="reduce", device_scale_factor=1)
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "favicon" not in m.text else None)
                page.clock.set_fixed_time("2026-11-06T12:00:00+01:00")
                for view in pages:
                    print(f"{tag}-{view}")
                    page.goto(base + "#" + view)
                    page.reload()
                    settle(page, view)
                    check_page(page, view, tag, errors)
                    name = f"{tag}-{view}.png"
                    path = CURRENT / name
                    page.screenshot(path=path, full_page=True)
                    shrink(path)
                    compare(name, path)
                if not ONLY:
                    for extra, route in (("invite", "invite/TOKEN"), ("erreur", "errors/503"), ("moi", "me/")):
                        print(f"{tag}-{extra}")
                        page.goto(base.replace("console/", route))
                        page.wait_for_timeout(500)
                        page.wait_for_selector("#me-content:not(.hidden)" if extra == "moi" else "main.invite .card:not(.hidden)")
                        check_extra(page, f"{tag}-{extra}", errors)
                        path = CURRENT / f"{tag}-{extra}.png"
                        page.screenshot(path=path, full_page=True)
                        shrink(path)
                        compare(f"{tag}-{extra}.png", path)
                if tag == "d" and not ONLY:
                    page.goto(base + "#overview")
                    settle(page, "overview")
                    contrast_modes(page)
                    journeys(page, base)
                    journeys_extra(page, base)
                    journeys_ops(page, base)
                    journeys_ops2(page, base)
                if tag == "m" and not ONLY:
                    journey_mobile(page, base)
                context.close()
            if not ONLY:
                observer_run(browser)
            browser.close()
    finally:
        server.shutdown()
    print(f"visual_test : {len(failures)} échec(s)" if failures else "visual_test : tous les contrôles réussis")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
