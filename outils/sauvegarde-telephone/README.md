# Sauvegarde du téléphone avant réinitialisation

Outil en ligne de commande qui prépare un téléphone Android (pensé pour le Nothing Phone (3)) avant une réinitialisation d'usine. Il tourne sur l'ordinateur, dialogue avec le téléphone en USB via adb, et ne demande que Python 3.8 ou plus récent, sans aucune dépendance.

Il copie les photos, vidéos, captures d'écran, téléchargements, documents, enregistrements, la musique et les médias WhatsApp, puis vérifie chaque fichier (taille, et SHA-256 avec `--hash`). La copie est incrémentale : une relance ne recopie que ce qui manque ou ce qui est abîmé. Il lance ensuite la sauvegarde Google d'Android (`bmgr backupnow --all`) et ouvre l'écran Google One pour la confirmer. Pour Proton, il ouvre Proton Pass pour l'export chiffré, récupère le fichier exporté et vérifie avec toi les codes de récupération. Il termine par un rapport (`rapport.txt` et `rapport.json`) avec la liste de contrôle avant réinitialisation.

L'outil ne réinitialise jamais le téléphone : cette dernière étape reste manuelle.

## Préparer le téléphone

Dans Paramètres → À propos du téléphone, appuie sept fois sur « Numéro de build » pour activer les options pour les développeurs. Puis, dans Paramètres → Système → Options pour les développeurs, active « Débogage USB ». Branche le téléphone avec un câble de données et accepte « Autoriser le débogage USB » sur l'écran.

## Lancer

```bash
python3 sauvegarde_telephone.py
```

Sous Windows, utilise `py sauvegarde_telephone.py`. Si adb n'est pas installé, l'outil télécharge les platform-tools officiels de Google à côté du script.

Options utiles :

```bash
python3 sauvegarde_telephone.py --dest /chemin/vers/disque-externe   # choisir le dossier de sauvegarde
python3 sauvegarde_telephone.py --hash                               # vérification SHA-256, plus lente
python3 sauvegarde_telephone.py --photos-seulement                   # uniquement la copie des fichiers
python3 sauvegarde_telephone.py --oui                                # sans questions (copie + sauvegarde Google)
```

Par défaut, la sauvegarde va dans `~/Sauvegarde-telephone-AAAA-MM-JJ`. Code de sortie : 0 si tout est copié, 1 si des fichiers ont échoué, 2 en cas d'arrêt (pas de téléphone, pas de place…).

## Ce qui reste manuel

Ces points ne peuvent pas être automatisés et figurent dans la liste de contrôle du rapport : les codes de récupération 2FA et la phrase de récupération Proton (sur account.proton.me), l'export Proton Pass lui-même dans l'app, le contenu d'Essential Space, et la réinitialisation (Paramètres → Système → Options de réinitialisation → Effacer toutes les données).

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Les tests simulent un téléphone avec un faux adb (`tests/faux_adb.py`) : copie complète, relance incrémentale, fichier abîmé recopié, vérification SHA-256, échec de copie signalé, téléphone non autorisé.
