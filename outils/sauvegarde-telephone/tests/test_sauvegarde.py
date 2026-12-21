"""Tests de bout en bout avec un faux adb. Lancer : python3 -m unittest discover -s tests"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI.parent))
import sauvegarde_telephone as st  # noqa: E402

FICHIERS = {
    "DCIM/Camera/IMG_20261201_101010.jpg": b"photo" * 1000,
    "DCIM/Camera/VID 2026 vacances été.mp4": b"video" * 5000,
    "DCIM/Camera/l'apostrophe.jpg": b"x" * 10,
    "DCIM/Screenshots/Screenshot_1.png": b"capture",
    "DCIM/.thumbnails/123.jpg": b"miniature",
    "DCIM/Camera/.trashed-1700000000-IMG_1.jpg": b"corbeille",
    "Pictures/Instagram/insta.jpg": b"insta",
    "Download/Proton Pass_export_2026-12-21.pgp": b"-----BEGIN PGP MESSAGE-----",
    "Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Images/IMG-1.jpg": b"wa",
}
ATTENDUS = 7  # sans miniature ni corbeille


class TestSauvegarde(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.sdcard = base / "sdcard"
        self.dest = base / "sauvegarde"
        for rel, contenu in FICHIERS.items():
            f = self.sdcard / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(contenu)
        os.environ.update(ADB=str(ICI / "faux_adb.py"), FAUX_SDCARD=str(self.sdcard), NO_COLOR="1")
        os.environ.pop("FAUX_ECHEC_PULL", None)
        os.environ.pop("FAUX_ETAT", None)

    def tearDown(self):
        self.tmp.cleanup()

    def lancer(self, *extra):
        sortie = io.StringIO()
        with redirect_stdout(sortie):
            code = st.main(["--dest", str(self.dest), "--oui", "--attente", "3", *extra])
        return code, sortie.getvalue()

    def copies(self):
        return sorted(str(p.relative_to(self.dest)).replace(os.sep, "/") for p in self.dest.rglob("*")
                      if p.is_file() and p.parent != self.dest)

    def test_copie_complete_et_rapport(self):
        code, sortie = self.lancer()
        self.assertEqual(code, 0, sortie)
        attendus = sorted(r.replace("Android/media/com.whatsapp/WhatsApp/Media", "WhatsApp")
                          for r in FICHIERS if ".thumbnails" not in r and ".trashed" not in r)
        self.assertEqual(self.copies(), attendus)
        for rel in attendus:
            src = rel.replace("WhatsApp/", "Android/media/com.whatsapp/WhatsApp/Media/", 1) \
                if rel.startswith("WhatsApp/") else rel
            self.assertEqual((self.dest / rel).read_bytes(), FICHIERS[src])
        rapport = json.loads((self.dest / "rapport.json").read_text(encoding="utf-8"))
        self.assertEqual(sum(d["fichiers"] for d in rapport["dossiers"]), ATTENDUS)
        self.assertEqual(rapport["telephone"]["marque"], "Nothing")
        self.assertTrue(rapport["google"]["lancee"])
        self.assertIn("2 applis sauvegardées, 1 en erreur", rapport["google"]["detail"])
        self.assertEqual(rapport["proton"]["applis"], ["Proton Pass", "Proton Mail"])
        self.assertTrue((self.dest / "rapport.txt").read_text(encoding="utf-8").startswith("Sauvegarde du"))

    def test_relance_incrementale(self):
        self.lancer()
        nouvelle = self.sdcard / "DCIM/Camera/IMG_nouvelle.jpg"
        nouvelle.write_bytes(b"nouvelle")
        code, _ = self.lancer("--photos-seulement")
        self.assertEqual(code, 0)
        dcim = next(d for d in json.loads((self.dest / "rapport.json").read_text())["dossiers"] if d["nom"] == "DCIM")
        self.assertEqual((dcim["copies"], dcim["deja_presents"]), (1, 4))
        self.assertEqual((self.dest / "DCIM/Camera/IMG_nouvelle.jpg").read_bytes(), b"nouvelle")

    def test_fichier_tronque_recopie(self):
        self.lancer("--photos-seulement")
        cible = self.dest / "DCIM/Camera/IMG_20261201_101010.jpg"
        cible.write_bytes(b"abime")
        code, _ = self.lancer("--photos-seulement")
        self.assertEqual(code, 0)
        self.assertEqual(cible.read_bytes(), FICHIERS["DCIM/Camera/IMG_20261201_101010.jpg"])

    def test_verification_hash(self):
        self.lancer("--photos-seulement")
        cible = self.dest / "DCIM/Screenshots/Screenshot_1.png"
        cible.write_bytes(b"CAPTURE")  # même taille, contenu différent
        code, sortie = self.lancer("--photos-seulement", "--hash")
        self.assertEqual(code, 0, sortie)
        self.assertEqual(cible.read_bytes(), b"capture")

    def test_echec_signale(self):
        os.environ["FAUX_ECHEC_PULL"] = "insta.jpg"
        code, sortie = self.lancer("--photos-seulement")
        self.assertEqual(code, 1)
        self.assertIn("non copié", sortie)
        self.assertIn("/sdcard/Pictures/Instagram/insta.jpg",
                      (self.dest / "rapport.txt").read_text(encoding="utf-8"))

    def test_telephone_non_autorise(self):
        os.environ["FAUX_ETAT"] = "unauthorized"
        code, sortie = self.lancer()
        self.assertEqual(code, 2)
        self.assertIn("Autoriser le débogage USB", sortie)


if __name__ == "__main__":
    unittest.main()
