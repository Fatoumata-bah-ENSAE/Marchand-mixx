#!/usr/bin/env bash
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate

# Créer la table de cache si elle n'existe pas encore
python manage.py createcachetable || echo "[build] Table cache déjà existante."

# Préchauffer le cache KoboToolbox AVANT le démarrage du serveur.
# Non fatal : si KoboToolbox est inaccessible, le serveur démarre quand même.
echo "[build] Préchauffage du cache KoboToolbox..."
python manage.py warm_cache || echo "[build] warm_cache échoué — cache chargé à la première requête."
