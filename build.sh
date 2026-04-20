#!/usr/bin/env bash
set -o errexit

echo "[build] 1/5 Install deps..."
pip install -r requirements.txt

echo "[build] 2/5 Collect static (verbose)..."
python manage.py collectstatic --no-input --verbosity 2
# Vérif explicite : si STATIC_ROOT est vide, on log un warning (non fatal).
if [ ! -d "staticfiles" ] || [ -z "$(ls -A staticfiles 2>/dev/null)" ]; then
    echo "[build][WARN] staticfiles/ absent ou vide après collectstatic !"
else
    echo "[build] staticfiles OK : $(ls staticfiles | wc -l) entrées."
fi

echo "[build] 3/5 Migrate..."
python manage.py migrate --no-input

echo "[build] 4/5 Create cache table (idempotent)..."
python manage.py createcachetable || echo "[build] Table cache déjà existante."

echo "[build] 5/5 Warm cache KoboToolbox (non-fatal)..."
python manage.py warm_cache || echo "[build] warm_cache échoué — cache chargé à la première requête."

echo "[build] Done."
