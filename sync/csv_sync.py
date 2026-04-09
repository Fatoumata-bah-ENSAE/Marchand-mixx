"""
Génère pull_marchand.csv depuis l'API KoBoToolbox (formulaire Marchands)
et le téléverse dans les médias du formulaire Opener sur KoBoToolbox,
afin que les enquêteurs obtiennent les données à jour via pulldata().
"""
import csv
import io
import logging
import os
import requests
from datetime import datetime
from django.conf import settings

logger = logging.getLogger('sync')

CSV_COLUMNS = [
    'num_marchand_pull', 'equipe', 'num_opener', 'nom_structure_marchand',
    'type_structure_marchand', 'profil_marchand', 'region', 'departement',
    'adresse', 'latitude', 'longitude', 'cni_passeport', 'date_remontee_marchand',
]

# Mapping champs KoBoToolbox → colonnes CSV (plusieurs variantes possibles)
FIELD_MAP = {
    'num_marchand_pull':       ['grp_info/num_marchand_pull',    'num_marchand_pull'],
    'equipe':                  ['grp_info/equipe',               'equipe'],
    'num_opener':              ['grp_info/num_opener',           'num_opener'],
    'nom_structure_marchand':  ['grp_info/nom_structure_marchand','nom_structure_marchand'],
    'type_structure_marchand': ['grp_info/type_structure_marchand','type_structure_marchand'],
    'profil_marchand':         ['grp_info/profil_marchand',      'profil_marchand'],
    'region':                  ['grp_localisation/region',       'region'],
    'departement':             ['grp_localisation/departement',  'departement'],
    'adresse':                 ['grp_localisation/adresse',      'adresse'],
    'latitude':                ['grp_localisation/latitude',     'latitude'],
    'longitude':               ['grp_localisation/longitude',    'longitude'],
    'cni_passeport':           ['grp_identification/cni_passeport','cni_passeport'],
    'date_remontee_marchand':  ['grp_info/date_remontee_marchand','date_remontee_marchand'],
}


def _headers():
    return {
        'Authorization': f"Token {settings.KOBO_API_TOKEN}",
        'Accept': 'application/json',
    }


def _get_field(key, row):
    """Récupère une valeur en testant les variantes de noms de champ."""
    for k in FIELD_MAP.get(key, [key]):
        if k in row:
            val = row[k]
            return val if val is not None else ''
    return ''


def fetch_marchand_rows(limit=10000):
    """Récupère toutes les soumissions du formulaire Marchand."""
    base = settings.KOBO_BASE_URL.rstrip('/')
    uid  = settings.KOBO_MARCHAND_ASSET_UID
    if not uid:
        logger.error("KOBO_MARCHAND_ASSET_UID non configuré.")
        return []
    url = f"{base}/api/v2/assets/{uid}/data/?format=json&limit={limit}"
    try:
        resp = requests.get(url, headers=_headers(), timeout=30)
        resp.raise_for_status()
        results = resp.json().get('results', [])
        logger.info("Marchand : %d soumissions récupérées.", len(results))
        return results
    except Exception as e:
        logger.error("Erreur fetch Marchand : %s", e)
        return []


def build_csv_content(submissions):
    """Construit le contenu CSV (séparateur ;) depuis les soumissions."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=';', quoting=csv.QUOTE_MINIMAL)
    writer.writerow(CSV_COLUMNS)

    for sub in submissions:
        # Coordonnées GPS : champ _geolocation ou champs séparés
        lat = _get_field('latitude', sub)
        lng = _get_field('longitude', sub)
        if not lat or not lng:
            geo = sub.get('_geolocation')
            if geo and len(geo) == 2:
                lat, lng = geo[0], geo[1]

        row = []
        for col in CSV_COLUMNS:
            if col == 'latitude':
                row.append(lat if lat else '')
            elif col == 'longitude':
                row.append(lng if lng else '')
            else:
                row.append(_get_field(col, sub))
        writer.writerow(row)

    return buf.getvalue()


def save_csv_locally(csv_content):
    """Sauvegarde le CSV dans media/pull_data/pull_marchand.csv."""
    path = settings.PULL_MARCHAND_CSV_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        f.write(csv_content)
    logger.info("CSV sauvegardé : %s", path)


def upload_csv_to_kobo(csv_content):
    """
    Téléverse pull_marchand.csv dans les médias du formulaire Opener
    sur KoBoToolbox (remplace le fichier existant si présent).
    """
    base = settings.KOBO_BASE_URL.rstrip('/')
    uid  = settings.KOBO_OPENER_ASSET_UID
    if not uid:
        logger.warning("KOBO_OPENER_ASSET_UID non configuré — upload ignoré.")
        return False

    files_url = f"{base}/api/v2/assets/{uid}/files/"
    headers   = _headers()

    # 1. Supprimer l'ancien fichier pull_marchand.csv s'il existe
    try:
        resp = requests.get(files_url, headers=headers, timeout=15)
        if resp.ok:
            for item in resp.json().get('results', []):
                fname = item.get('metadata', {}).get('filename', '')
                if fname == 'pull_marchand.csv':
                    del_url = item.get('url', '')
                    if del_url:
                        requests.delete(del_url, headers=headers, timeout=10)
                        logger.info("Ancien pull_marchand.csv supprimé de KoBoToolbox.")
    except Exception as e:
        logger.warning("Impossible de lister/supprimer l'ancien fichier : %s", e)

    # 2. Uploader le nouveau fichier
    try:
        csv_bytes = csv_content.encode('utf-8-sig')
        files  = {'content': ('pull_marchand.csv', csv_bytes, 'text/csv')}
        data   = {'file_type': 'form_media', 'filename': 'pull_marchand.csv'}
        resp   = requests.post(files_url, headers=headers, files=files, data=data, timeout=30)
        if resp.status_code in (200, 201):
            logger.info("pull_marchand.csv uploadé sur KoBoToolbox (Opener uid=%s).", uid)
            return True
        else:
            logger.error("Échec upload KoBoToolbox : HTTP %s — %s", resp.status_code, resp.text[:200])
            return False
    except Exception as e:
        logger.error("Erreur upload KoBoToolbox : %s", e)
        return False


def sync_pull_marchand_csv():
    """
    Point d'entrée principal du scheduler.
    1. Récupère les soumissions Marchand depuis Kobo
    2. Génère le CSV
    3. Sauvegarde localement
    4. Téléverse sur KoboToolbox (formulaire Opener)
    Retourne un dict avec le statut du sync.
    """
    started = datetime.now()
    logger.info("=== Début sync pull_marchand.csv (%s) ===", started.strftime('%Y-%m-%d %H:%M:%S'))

    submissions = fetch_marchand_rows()
    nb = len(submissions)

    if nb == 0:
        logger.warning("Aucune soumission trouvée — CSV non mis à jour.")
        return {'status': 'warning', 'records': 0, 'message': 'Aucune soumission trouvée.', 'uploaded': False}

    csv_content = build_csv_content(submissions)
    save_csv_locally(csv_content)
    uploaded = upload_csv_to_kobo(csv_content)

    elapsed = (datetime.now() - started).total_seconds()
    logger.info("=== Sync terminé : %d marchands, upload=%s, durée=%.1fs ===", nb, uploaded, elapsed)

    return {
        'status':   'success',
        'records':  nb,
        'uploaded': uploaded,
        'elapsed':  round(elapsed, 1),
        'timestamp': started.strftime('%Y-%m-%d %H:%M:%S'),
    }
