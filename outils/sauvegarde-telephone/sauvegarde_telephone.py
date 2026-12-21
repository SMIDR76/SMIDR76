#!/usr/bin/env python3
"""Sauvegarde d'un téléphone Android (pensé pour le Nothing Phone (3)) avant réinitialisation.

Ce que fait l'outil, depuis l'ordinateur et via USB (adb) :
  1. trouve adb, ou télécharge les platform-tools officiels de Google ;
  2. détecte le téléphone et vérifie qu'il a autorisé l'ordinateur ;
  3. copie photos, vidéos, captures, téléchargements, documents, enregistrements
     et médias WhatsApp, de façon incrémentale (une relance ne recopie que ce qui manque) ;
  4. vérifie chaque fichier copié (taille, et SHA-256 en option) ;
  5. lance la sauvegarde Google d'Android et ouvre l'écran pour la confirmer ;
  6. guide l'export chiffré de Proton Pass et récupère le fichier exporté ;
  7. écrit un rapport et une liste de contrôle finale avant la réinitialisation.

L'outil ne réinitialise jamais le téléphone lui-même : cette étape reste manuelle.
Seule la bibliothèque standard de Python 3.8+ est utilisée.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import shlex
import shutil
import stat
import subprocess
import sys
import time
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ICI = Path(__file__).resolve().parent

# Dossiers du stockage interne à sauvegarder : (chemin sur le téléphone, nom local).
DOSSIERS = [
    ("/sdcard/DCIM", "DCIM"),
    ("/sdcard/Pictures", "Pictures"),
    ("/sdcard/Movies", "Movies"),
    ("/sdcard/Download", "Download"),
    ("/sdcard/Documents", "Documents"),
    ("/sdcard/Recordings", "Recordings"),
    ("/sdcard/Music", "Music"),
    ("/sdcard/Android/media/com.whatsapp/WhatsApp/Media", "WhatsApp"),
]

# Fichiers ou dossiers techniques à ignorer (miniatures, corbeille Android, fichiers en cours).
IGNORES_DOSSIERS = {".thumbnails", ".Statuses", ".trash", ".Trash"}
IGNORES_PREFIXES = (".trashed-", ".pending-", ".nomedia")

PROTON = {
    "proton.android.pass": "Proton Pass",
    "ch.protonmail.android": "Proton Mail",
    "me.proton.android.drive": "Proton Drive",
}

URL_PLATFORM_TOOLS = "https://dl.google.com/android/repository/platform-tools-latest-{os}.zip"

# Longueur maximale d'une ligne de commande pour un lot de fichiers (Windows limite à ~32 000).
LONGUEUR_LOT = 20_000


# --------------------------------------------------------------------------- affichage

def _couleurs_actives() -> bool:
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        return False
    if os.name == "nt":
        os.system("")  # active les séquences ANSI dans la console Windows
    return True


COULEUR = _couleurs_actives()


def _c(code: str, texte: str) -> str:
    return f"\033[{code}m{texte}\033[0m" if COULEUR else texte


def titre(texte: str) -> None:
    print("\n" + _c("1;36", f"━━ {texte} ━━"))


def ok(texte: str) -> None:
    print(_c("32", "  ✔ ") + texte)


def info(texte: str) -> None:
    print("  • " + texte)


def alerte(texte: str) -> None:
    print(_c("33", "  ⚠ ") + texte)


def erreur(texte: str) -> None:
    print(_c("31", "  ✘ ") + texte)


def taille_lisible(octets: float) -> str:
    for unite in ("o", "Ko", "Mo", "Go"):
        if octets < 1024:
            return f"{octets:.0f} {unite}" if unite == "o" else f"{octets:.1f} {unite}"
        octets /= 1024
    return f"{octets:.1f} To"


class Arret(Exception):
    """Arrêt propre avec un message pour l'utilisateur."""


# --------------------------------------------------------------------------- adb

def _os_platform_tools() -> str:
    systeme = platform.system()
    if systeme == "Windows":
        return "windows"
    if systeme == "Darwin":
        return "darwin"
    if systeme == "Linux":
        return "linux"
    raise Arret(f"Système {systeme} non pris en charge pour le téléchargement automatique d'adb.")


def trouver_adb(telecharger: bool = True) -> str:
    """Renvoie le chemin d'adb : variable ADB, PATH, copie locale, sinon téléchargement officiel."""
    if os.environ.get("ADB"):
        return os.environ["ADB"]
    dans_path = shutil.which("adb")
    if dans_path:
        return dans_path
    exe = "adb.exe" if os.name == "nt" else "adb"
    local = ICI / "platform-tools" / exe
    if local.exists():
        return str(local)
    if not telecharger:
        raise Arret("adb introuvable. Installe les platform-tools Android ou relance sans --sans-telechargement.")

    url = URL_PLATFORM_TOOLS.format(os=_os_platform_tools())
    info(f"adb introuvable : téléchargement des platform-tools officiels de Google\n    {url}")
    archive = ICI / "platform-tools.zip"
    try:
        urllib.request.urlretrieve(url, archive)
        with zipfile.ZipFile(archive) as z:
            z.extractall(ICI)
    except Exception as exc:  # réseau, archive corrompue…
        raise Arret(f"Téléchargement d'adb impossible : {exc}") from exc
    finally:
        archive.unlink(missing_ok=True)
    if os.name != "nt":
        for nom in ("adb", "fastboot"):
            f = ICI / "platform-tools" / nom
            if f.exists():
                f.chmod(f.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    ok("platform-tools installés dans " + str(ICI / "platform-tools"))
    return str(local)


class Adb:
    def __init__(self, exe: str, serie: str | None = None):
        self.exe = exe
        self.serie = serie

    def _base(self) -> list[str]:
        return [self.exe] + (["-s", self.serie] if self.serie else [])

    def brut(self, *args: str, timeout: float | None = 120, verifier: bool = True) -> subprocess.CompletedProcess:
        try:
            res = subprocess.run(
                self._base() + list(args),
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise Arret(f"Impossible de lancer adb ({self.exe}).") from exc
        except subprocess.TimeoutExpired as exc:
            raise Arret(f"adb ne répond plus (commande : {' '.join(args[:3])}…).") from exc
        if verifier and res.returncode != 0:
            raise Arret(f"adb a échoué ({' '.join(args[:3])}…) : {(res.stderr or res.stdout).strip()}")
        return res

    def shell(self, commande: str, timeout: float | None = 120, verifier: bool = True) -> str:
        return self.brut("shell", commande, timeout=timeout, verifier=verifier).stdout


def choisir_appareil(adb: Adb, attente: int) -> str:
    """Attend un téléphone autorisé et renvoie son numéro de série."""
    adb.brut("start-server", timeout=60, verifier=False)
    fin = time.time() + attente
    deja_signale: set[str] = set()
    while True:
        lignes = adb.brut("devices", timeout=30).stdout.splitlines()[1:]
        appareils = [l.split()[:2] for l in lignes if l.strip() and len(l.split()) >= 2]
        prets = [s for s, etat in appareils if etat == "device"]
        for s, etat in appareils:
            if etat == "unauthorized" and "unauth" not in deja_signale:
                alerte("Le téléphone attend ton accord : déverrouille-le et accepte « Autoriser le débogage USB »"
                       " (coche « Toujours autoriser »).")
                deja_signale.add("unauth")
        if len(prets) == 1:
            return prets[0]
        if len(prets) > 1:
            raise Arret("Plusieurs téléphones branchés : relance avec --serie <numéro> parmi " + ", ".join(prets))
        if time.time() > fin:
            raise Arret("Aucun téléphone détecté. Vérifie le câble (données, pas seulement charge), le mode de "
                        "connexion USB « Transfert de fichiers » et le débogage USB dans les options pour développeurs.")
        if "attente" not in deja_signale:
            info("En attente du téléphone… (câble USB + débogage USB activé)")
            deja_signale.add("attente")
        time.sleep(2)


# --------------------------------------------------------------------------- inventaire

@dataclass
class Fichier:
    distant: str
    relatif: str  # chemin relatif local, séparateurs POSIX
    taille: int


@dataclass
class Bilan:
    nom: str
    distant: str
    total: int = 0
    octets: int = 0
    copies: int = 0
    deja_la: int = 0
    echecs: list[str] = field(default_factory=list)


def _ignorer(rel: PurePosixPath) -> bool:
    if any(p in IGNORES_DOSSIERS for p in rel.parts[:-1]):
        return True
    return rel.name.startswith(IGNORES_PREFIXES)


def inventaire(adb: Adb, distant: str, nom_local: str) -> list[Fichier] | None:
    """Liste les fichiers d'un dossier du téléphone avec leur taille. None si le dossier n'existe pas."""
    q = shlex.quote(distant)
    if adb.shell(f"[ -d {q} ] && echo OUI", verifier=False).strip() != "OUI":
        return None
    sortie = adb.shell(f"find {q} -type f -exec stat -c '%s|%n' {{}} + 2>/dev/null", timeout=600, verifier=False)
    fichiers = []
    for ligne in sortie.splitlines():
        taille, sep, chemin = ligne.partition("|")
        if not sep or not taille.isdigit() or not chemin.startswith(distant + "/"):
            continue
        rel = PurePosixPath(chemin[len(distant) + 1:])
        if _ignorer(rel):
            continue
        fichiers.append(Fichier(chemin, str(PurePosixPath(nom_local) / rel), int(taille)))
    return fichiers


def sha256_local(chemin: Path) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def sha256_distant(adb: Adb, chemin: str) -> str | None:
    sortie = adb.shell(f"sha256sum {shlex.quote(chemin)}", timeout=900, verifier=False).split()
    return sortie[0] if sortie and len(sortie[0]) == 64 else None


# --------------------------------------------------------------------------- copie

def _lots(fichiers: list[Fichier]):
    """Regroupe les fichiers par dossier de destination, en lots de taille de ligne raisonnable."""
    par_dossier: dict[str, list[Fichier]] = {}
    for f in fichiers:
        par_dossier.setdefault(str(PurePosixPath(f.relatif).parent), []).append(f)
    for dossier, liste in par_dossier.items():
        lot, longueur = [], 0
        for f in liste:
            if lot and longueur + len(f.distant) + 3 > LONGUEUR_LOT:
                yield dossier, lot
                lot, longueur = [], 0
            lot.append(f)
            longueur += len(f.distant) + 3
        if lot:
            yield dossier, lot


def copier(adb: Adb, fichiers: list[Fichier], dest: Path, bilan: Bilan, avec_hash: bool) -> None:
    a_copier = []
    for f in fichiers:
        local = dest / f.relatif
        if local.is_file() and local.stat().st_size == f.taille:
            bilan.deja_la += 1
        else:
            a_copier.append(f)

    fait, total_octets = 0, sum(f.taille for f in a_copier)
    for dossier, lot in _lots(a_copier):
        cible = dest / dossier
        cible.mkdir(parents=True, exist_ok=True)
        adb.brut("pull", "-a", *[f.distant for f in lot], str(cible), timeout=None, verifier=False)
        fait += sum(f.taille for f in lot)
        if total_octets:
            print(f"\r    copie {bilan.nom} : {fait * 100 // total_octets:3d} % "
                  f"({taille_lisible(fait)} / {taille_lisible(total_octets)})", end="", flush=True)
    if a_copier:
        print()

    # Vérification de chaque fichier, avec une nouvelle tentative individuelle si besoin.
    for f in a_copier:
        local = dest / f.relatif
        for essai in range(2):
            if local.is_file() and local.stat().st_size == f.taille:
                if not avec_hash or sha256_local(local) == sha256_distant(adb, f.distant):
                    bilan.copies += 1
                    break
            if essai == 0:
                local.parent.mkdir(parents=True, exist_ok=True)
                adb.brut("pull", "-a", f.distant, str(local), timeout=None, verifier=False)
        else:
            bilan.echecs.append(f.distant)

    if avec_hash:  # les fichiers déjà présents sont contrôlés aussi
        copies_ids = {id(f) for f in a_copier}
        for f in fichiers:
            if id(f) in copies_ids:
                continue
            local = dest / f.relatif
            if sha256_local(local) != sha256_distant(adb, f.distant):
                bilan.deja_la -= 1
                adb.brut("pull", "-a", f.distant, str(local), timeout=None, verifier=False)
                if sha256_local(local) == sha256_distant(adb, f.distant):
                    bilan.copies += 1
                else:
                    bilan.echecs.append(f.distant)


# --------------------------------------------------------------------------- étapes

def demander(question: str, auto: bool, defaut: bool = True) -> bool:
    if auto:
        return defaut
    suffixe = " [O/n] " if defaut else " [o/N] "
    while True:
        try:
            r = input(_c("1", "  ? ") + question + suffixe).strip().lower()
        except EOFError:
            return defaut
        if not r:
            return defaut
        if r in ("o", "oui", "y", "yes"):
            return True
        if r in ("n", "non", "no"):
            return False


def etape_appareil(adb: Adb) -> dict:
    titre("Téléphone")
    props = {}
    for cle, prop in (("marque", "ro.product.brand"), ("modele", "ro.product.model"),
                      ("android", "ro.build.version.release"), ("version", "ro.build.display.id")):
        props[cle] = adb.shell(f"getprop {prop}", verifier=False).strip()
    ok(f"{props['marque']} {props['modele']} — Android {props['android']} ({props['version']})")
    if props["marque"].lower() != "nothing":
        alerte("Ce n'est pas un téléphone Nothing : l'outil fonctionne quand même sur tout Android.")
    batterie = adb.shell("dumpsys battery", verifier=False)
    for ligne in batterie.splitlines():
        if ligne.strip().startswith("level:"):
            niveau = int(ligne.split(":")[1])
            (ok if niveau >= 30 else alerte)(f"Batterie : {niveau} %"
                                             + ("" if niveau >= 30 else " — branche-le sur un chargeur."))
    return props


def etape_photos(adb: Adb, dest: Path, avec_hash: bool, auto: bool) -> list[Bilan]:
    titre("Photos, vidéos et fichiers")
    plan: list[tuple[Bilan, list[Fichier]]] = []
    for distant, nom in DOSSIERS:
        fichiers = inventaire(adb, distant, nom)
        if fichiers is None:
            continue
        b = Bilan(nom, distant, len(fichiers), sum(f.taille for f in fichiers))
        plan.append((b, fichiers))
        info(f"{nom:<11} {b.total:>6} fichiers  {taille_lisible(b.octets):>10}")

    total = sum(b.octets for b, _ in plan)
    dest.mkdir(parents=True, exist_ok=True)
    deja = sum((dest / f.relatif).stat().st_size for _, fs in plan for f in fs if (dest / f.relatif).is_file())
    libre = shutil.disk_usage(dest).free
    info(f"Total : {taille_lisible(total)} — espace libre sur l'ordinateur : {taille_lisible(libre)}")
    if total - deja > libre:
        raise Arret(f"Pas assez de place dans {dest} : il manque {taille_lisible(total - deja - libre)}.")
    if not plan or not demander(f"Copier dans {dest} ?", auto):
        return [b for b, _ in plan]

    for b, fichiers in plan:
        copier(adb, fichiers, dest, b, avec_hash)
        if b.echecs:
            erreur(f"{b.nom} : {len(b.echecs)} fichier(s) non copié(s) (voir le rapport)")
        else:
            ok(f"{b.nom} : {b.total} fichiers vérifiés ({b.copies} copiés, {b.deja_la} déjà présents)")
    return [b for b, _ in plan]


def etape_google(adb: Adb, auto: bool) -> dict:
    titre("Sauvegarde Google (applis, réglages, SMS, journal d'appels)")
    etat = {"lancee": False, "detail": ""}
    actif = adb.shell("bmgr enabled", verifier=False).strip()
    if "enabled" not in actif.lower() or "disabled" in actif.lower():
        alerte("La sauvegarde Android est désactivée : active-la dans Paramètres → Google → Sauvegarde.")
    elif demander("Lancer la sauvegarde Google maintenant ? (quelques minutes, Wi-Fi conseillé)", auto):
        info("Sauvegarde en cours…")
        sortie = adb.shell("bmgr backupnow --all", timeout=1800, verifier=False)
        if "unknown" in sortie.lower() or "usage" in sortie.lower():
            sortie = adb.shell("bmgr run", timeout=1800, verifier=False)
        par_appli = [l for l in sortie.splitlines() if l.strip().startswith("Package ")]
        reussites = sum("Success" in l for l in par_appli)
        echecs = [l for l in par_appli if "Success" not in l
                  and "not allowed" not in l.lower() and "not eligible" not in l.lower()]
        etat.update(lancee=True, detail=f"{reussites} applis sauvegardées, {len(echecs)} en erreur")
        ok("Sauvegarde Google lancée : " + etat["detail"])

    # Ouvre l'écran Google One / Sauvegarde pour confirmer la date de la dernière sauvegarde.
    ouvert = adb.shell("am start -n com.google.android.gms/.backup.component.BackupSettingsActivity",
                       verifier=False)
    if "Error" in ouvert:
        adb.shell("am start -a android.settings.SETTINGS", verifier=False)
        info("Ouvre Paramètres → Google → Sauvegarde sur le téléphone.")
    info("Sur le téléphone, appuie sur « Sauvegarder maintenant » et attends que la date indique « à l'instant ».")
    etat["confirmee"] = demander("La sauvegarde Google affiche-t-elle une date récente ?", auto, defaut=not auto)
    return etat


def _paquets(adb: Adb) -> set[str]:
    sortie = adb.shell("pm list packages", verifier=False)
    return {l.split(":", 1)[1].strip() for l in sortie.splitlines() if l.startswith("package:")}


def _exports_proton(adb: Adb) -> list[str]:
    sortie = adb.shell("ls -1 /sdcard/Download /sdcard/Documents 2>/dev/null", verifier=False)
    return [n.strip() for n in sortie.splitlines()
            if "pass" in n.lower() and n.strip().lower().endswith((".pgp", ".zip", ".csv"))]


def etape_proton(adb: Adb, dest: Path, auto: bool) -> dict:
    titre("Proton")
    installes = _paquets(adb)
    etat = {"applis": [nom for p, nom in PROTON.items() if p in installes]}
    for p, nom in PROTON.items():
        (ok if p in installes else info)(f"{nom} : {'installé' if p in installes else 'absent'}")
    info("Tes mails et ton coffre Proton sont sur les serveurs de Proton : la réinitialisation ne les efface pas.")
    info("Le risque est de ne plus pouvoir te reconnecter.")

    if "proton.android.pass" in installes and not auto:
        avant = set(_exports_proton(adb))
        if demander("Ouvrir Proton Pass pour faire un export chiffré de secours ?", auto):
            adb.shell("monkey -p proton.android.pass -c android.intent.category.LAUNCHER 1", verifier=False)
            info("Dans Proton Pass : Paramètres → Exporter → format PGP chiffré → enregistre dans Téléchargements.")
            input(_c("1", "  ? ") + "Appuie sur Entrée une fois l'export enregistré… ")
        nouveaux = [n for n in _exports_proton(adb) if n not in avant] or _exports_proton(adb)
        cible = dest / "Proton"
        for nom in nouveaux:
            for dossier in ("/sdcard/Download", "/sdcard/Documents"):
                distant = f"{dossier}/{nom}"
                if adb.shell(f"[ -f {shlex.quote(distant)} ] && echo OUI", verifier=False).strip() == "OUI":
                    cible.mkdir(parents=True, exist_ok=True)
                    adb.brut("pull", "-a", distant, str(cible), timeout=None, verifier=False)
                    if (cible / nom).is_file():
                        ok(f"Export Proton Pass récupéré : {cible / nom}")
                        etat.setdefault("exports", []).append(str(cible / nom))
                        if nom.lower().endswith(".csv"):
                            alerte("Export CSV non chiffré : garde-le en lieu sûr et supprime-le du téléphone.")
        if not etat.get("exports"):
            alerte("Aucun export Proton Pass trouvé dans Téléchargements ou Documents.")

    questions = {
        "codes_2fa": "As-tu noté tes codes de récupération 2FA Proton (account.proton.me → Sécurité) ?",
        "phrase": "As-tu noté ta phrase de récupération Proton ?",
        "connexion_pc": "Arrives-tu à te connecter à Proton depuis l'ordinateur ?",
    }
    for cle, q in questions.items():
        etat[cle] = demander(q, auto, defaut=not auto)
    return etat


def etape_rapport(dest: Path, props: dict, bilans: list[Bilan], google: dict, proton: dict) -> Path:
    titre("Rapport")
    maintenant = dt.datetime.now()
    donnees = {
        "date": maintenant.isoformat(timespec="seconds"),
        "telephone": props,
        "dossiers": [{"nom": b.nom, "chemin_telephone": b.distant, "fichiers": b.total, "octets": b.octets,
                      "copies": b.copies, "deja_presents": b.deja_la, "echecs": b.echecs} for b in bilans],
        "google": google,
        "proton": proton,
    }
    (dest / "rapport.json").write_text(json.dumps(donnees, ensure_ascii=False, indent=2), encoding="utf-8")

    echecs = sum(len(b.echecs) for b in bilans)
    copies_ok = all(not b.echecs and b.copies + b.deja_la == b.total for b in bilans)
    controles = [
        ("Photos et fichiers copiés et vérifiés", copies_ok and bool(bilans)),
        ("Sauvegarde Google confirmée", bool(google.get("confirmee"))),
        ("Codes de récupération 2FA Proton notés", bool(proton.get("codes_2fa"))),
        ("Phrase de récupération Proton notée", bool(proton.get("phrase"))),
        ("Connexion à Proton testée depuis l'ordinateur", bool(proton.get("connexion_pc"))),
    ]
    lignes = [f"Sauvegarde du {maintenant:%d/%m/%Y à %H:%M} — {props.get('marque', '')} {props.get('modele', '')}", ""]
    for b in bilans:
        lignes.append(f"{b.nom:<11} {b.total:>6} fichiers  {taille_lisible(b.octets):>10}  "
                      f"{'OK' if not b.echecs else str(len(b.echecs)) + ' échec(s)'}")
        lignes += [f"    non copié : {e}" for e in b.echecs]
    lignes += ["", "Liste de contrôle avant réinitialisation :"]
    lignes += [f"  [{'x' if fait else ' '}] {texte}" for texte, fait in controles]
    lignes += ["  [ ] Contenu d'Essential Space exporté (si tu en as)",
               "  [ ] Quelques photos ouvertes sur l'ordinateur pour vérifier qu'elles s'affichent",
               "", "Réinitialisation : Paramètres → Système → Options de réinitialisation → Effacer toutes les données.",
               "Garde ton compte Google connecté pour restaurer la sauvegarde au redémarrage."]
    rapport = dest / "rapport.txt"
    rapport.write_text("\n".join(lignes) + "\n", encoding="utf-8")

    for texte, fait in controles:
        (ok if fait else alerte)(texte)
    print()
    if echecs:
        erreur(f"{echecs} fichier(s) non copié(s) : relance l'outil, il ne recopiera que ce qui manque.")
    elif all(fait for _, fait in controles):
        print(_c("1;32", "  Tout est prêt. Tu peux réinitialiser le téléphone."))
    else:
        print(_c("1;33", "  Pas encore prêt : termine les points marqués ⚠ avant de réinitialiser."))
    info(f"Rapport : {rapport}")
    return rapport


# --------------------------------------------------------------------------- programme

def analyser_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    defaut = Path.home() / f"Sauvegarde-telephone-{dt.date.today():%Y-%m-%d}"
    p = argparse.ArgumentParser(description="Sauvegarde un téléphone Android avant réinitialisation.")
    p.add_argument("--dest", type=Path, default=defaut, help=f"dossier de sauvegarde (défaut : {defaut})")
    p.add_argument("--serie", help="numéro de série adb si plusieurs téléphones sont branchés")
    p.add_argument("--hash", action="store_true", help="vérifier aussi chaque fichier par SHA-256 (plus lent)")
    p.add_argument("--photos-seulement", action="store_true", help="ne faire que la copie des fichiers")
    p.add_argument("--sans-google", action="store_true", help="ne pas lancer la sauvegarde Google")
    p.add_argument("--oui", action="store_true", help="répondre oui à tout, sans questions (copie + Google)")
    p.add_argument("--sans-telechargement", action="store_true", help="ne jamais télécharger adb")
    p.add_argument("--attente", type=int, default=120, help="secondes d'attente du téléphone (défaut : 120)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = analyser_arguments(argv)
    print(_c("1", "Sauvegarde du téléphone avant réinitialisation"))
    try:
        adb = Adb(trouver_adb(not args.sans_telechargement))
        adb.serie = args.serie or choisir_appareil(adb, args.attente)
        props = etape_appareil(adb)
        dest = args.dest.expanduser().resolve()
        bilans = etape_photos(adb, dest, args.hash, args.oui)
        google: dict = {}
        proton: dict = {}
        if not args.photos_seulement:
            if not args.sans_google:
                google = etape_google(adb, args.oui)
            proton = etape_proton(adb, dest, args.oui)
        etape_rapport(dest, props, bilans, google, proton)
        return 1 if any(b.echecs for b in bilans) else 0
    except Arret as exc:
        erreur(str(exc))
        return 2
    except KeyboardInterrupt:
        print()
        alerte("Interrompu. Relance l'outil : il reprendra là où il s'est arrêté.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
