#!/usr/bin/env python3
"""Faux adb pour les tests : simule un téléphone dont /sdcard est le dossier FAUX_SDCARD."""
import os, shutil, subprocess, sys

RACINE = os.environ["FAUX_SDCARD"]
ETAT = os.environ.get("FAUX_ETAT", "device")
ECHEC_PULL = os.environ.get("FAUX_ECHEC_PULL", "")  # nom de fichier que pull refuse de copier

args = sys.argv[1:]
if args[:1] == ["-s"]:
    args = args[2:]
cmd = args[0]

def local(chemin):
    return RACINE + chemin[len("/sdcard"):] if chemin.startswith("/sdcard") else chemin

if cmd == "start-server":
    sys.exit(0)
if cmd == "devices":
    print("List of devices attached")
    print(f"FAUX123\t{ETAT}")
    sys.exit(0)
if cmd == "pull":
    srcs = [a for a in args[1:-1] if a != "-a"]
    dst = args[-1]
    for s in srcs:
        if ECHEC_PULL and os.path.basename(s) == ECHEC_PULL:
            print(f"adb: error: failed to copy '{s}'", file=sys.stderr)
            continue
        cible = os.path.join(dst, os.path.basename(s)) if os.path.isdir(dst) else dst
        shutil.copy2(local(s), cible)
    sys.exit(0)
if cmd == "shell":
    c = args[1]
    reponses = {
        "getprop ro.product.brand": "Nothing", "getprop ro.product.model": "A024",
        "getprop ro.build.version.release": "16", "getprop ro.build.display.id": "Nothing OS 4.0",
        "dumpsys battery": "Current Battery Service state:\n  level: 82",
        "bmgr enabled": "Backup Manager currently enabled",
        "bmgr backupnow --all": "Running incremental backup for 3 requested packages.\n"
            "Package com.android.providers.settings with result: Success\n"
            "Package proton.android.pass with result: Success\n"
            "Package com.example.app with result: Transport error\nBackup finished with result: Success",
        "pm list packages": "package:proton.android.pass\npackage:ch.protonmail.android\npackage:com.android.settings",
    }
    if c in reponses:
        print(reponses[c]); sys.exit(0)
    if c.startswith(("am start", "monkey")):
        print("Starting: Intent"); sys.exit(0)
    res = subprocess.run(["sh", "-c", c.replace("/sdcard", RACINE)], capture_output=True, text=True)
    sys.stdout.write(res.stdout.replace(RACINE, "/sdcard"))
    sys.exit(res.returncode)
print(f"faux adb : commande inconnue {args}", file=sys.stderr)
sys.exit(1)
